"""语音会话运行时：按住热键录一句 → ASR → LLM → TTS 播报（可打断）。

与 GUI 完全解耦：通过 EventBus 发事件；上层（HUD）订阅即可。
"""
from __future__ import annotations

import asyncio
import threading
import time

from ..asr.volcano import AsrResult, VolcanoASR, build_request
from ..audio.mic import BLOCK_FRAMES, SAMPLE_RATE, MicRecorder
from ..audio.player import Player
from ..settings import Settings
from . import events as ev
from .events import Event, EventBus

# 语音确认词表：命中则直接答复当前权限请求
_CONFIRM_YES = ("确认", "确定", "可以", "好的", "好", "执行", "是的", "是", "同意", "允许", "行", "没问题", "干吧")
_CONFIRM_NO = ("取消", "不", "别", "不要", "算了", "拒绝", "不行", "停", "不用", "不执行")


def _confirm_word_verdict(text: str) -> bool | None:
    """把一句话判成「批准 / 拒绝 / 不是确认」。"""
    t = text.strip()
    if not t:
        return None
    # 先判否定（「不可以」里也有「可以」，必须先看否定词）
    if any(w in t for w in _CONFIRM_NO):
        return False
    if any(w in t for w in _CONFIRM_YES):
        return True
    return None


class AgentRuntime:
    """一次「按热键说话 → 识别 → 思考 → 播报」的生命周期；支持取消（Esc）。"""

    def __init__(self, settings: Settings, bus: EventBus):
        self._s = settings
        self._bus = bus
        try:
            _dev = (settings.asr or {}).get("input_device")
            _dev = int(_dev) if str(_dev).strip() not in ("", "None", "-1") else None
        except Exception:  # noqa: BLE001
            _dev = None
        self._mic = MicRecorder(sample_rate=SAMPLE_RATE, block_frames=BLOCK_FRAMES, device=_dev)
        self.on_workbench_confirm = None  # set by app: 工作台 Hook 审批的语音确认回调 (approved: bool) -> None
        self._player = Player()
        self._session: VolcanoASR | None = None
        self._cancel = threading.Event()
        self._hold_finish = threading.Event()
        self._final_text: str = ""
        # opencode 桥接（延迟初始化：只有真正执行任务时才连）
        self._opencode_client = None
        self._opencode_sessions = None
        self._opencode_runner = None
        self._loop: asyncio.AbstractEventLoop | None = None
        # 当前待答复的权限请求 id（HUD/语音确认入口用）
        self._current_permission_id: str | None = None
        # 当前轮的记录（结束时写入历史）
        self._cur_user: str = ""
        self._cur_tools: list[dict] = []
        self._cur_assistant: list[str] = []
        self._cur_error: str = ""
        self._history = None
        self._session_id: str = ""
        # 对话线程：同一 thread_id 的轮次互相有上下文；可从历史记录跳回继续
        self._thread_id: str = ""
        self._round_thread_id: str = ""
        self._chat_history: list[dict[str, str]] = []
        self._resume_session_id: str = ""
        # 会话级偏好：工作区 / 路由模式 / 对话模型 / Agent 模型（输入卡片可改）
        from ..chat_prefs import defaults_from_settings

        self._prefs: dict[str, str] = defaults_from_settings(settings)
        self._session_workspace: str = ""   # 当前 opencode 会话所属工作区
        self._cur_route: str = ""           # 本轮实际路由标记（写入历史）
        self._cur_agent: str = ""           # 本轮 Agent 通道实际使用的工具 key（opencode / claude / ...）
        self._cli_runner = None             # 当前在跑的 CLI Agent 执行器（非 opencode 通道）
        # 轮次回撤：epoch 使在途旧轮次失效；锁保护历史写入与截断的临界区
        self._record_epoch: int = 0
        self._round_epoch: int = 0
        self._record_lock = threading.RLock()
        # 播报串行锁（opencode 多句 on_sentence 并发调用 _speak 时按顺序播）
        self._speak_lock: asyncio.Lock | None = None
        self._speak_lock_loop: asyncio.AbstractEventLoop | None = None
        # 是否有一轮对话/任务在执行（含语音聆听、打字回复、改派重做），防止并发改派
        self._busy: bool = False
        # 电脑操控（dsh-skydive sidecar）：按需拉起；任务期间记录客户端与待审批状态
        self._skydive_sidecar = None
        self._skydive_client = None
        self._skydive_approval: dict | None = None

    # ── 外部 ────────────────────────────────────────────────────
    def set_level_callback(self, cb) -> None:
        self._mic.set_level_callback(cb)

    def prefs(self) -> dict[str, str]:
        return dict(self._prefs)

    def set_prefs(self, prefs: dict | None) -> dict[str, str]:
        """更新当前会话偏好（工作区 / 路由 / 对话模型 / Agent 模型）。"""
        from ..chat_prefs import normalize_prefs

        self._prefs = normalize_prefs(prefs if isinstance(prefs, dict) else self._prefs, self._s)
        return dict(self._prefs)

    def _get_history(self):
        """延迟加载历史存储（data/history.jsonl）。"""
        if self._history is None:
            from ..history import HistoryStore
            from ..settings import DATA_DIR

            self._history = HistoryStore(DATA_DIR / "history.jsonl")
        return self._history

    def _ensure_thread_id(self) -> str:
        if not self._thread_id:
            import uuid

            self._thread_id = uuid.uuid4().hex[:12]
        return self._thread_id

    def _sync_opencode_session(self, session_id: str) -> None:
        """让 opencode SessionManager 与当前对话的 session_id 对齐。"""
        sessions = self._opencode_sessions
        if sessions is None:
            return
        try:
            if session_id:
                sessions.resume(session_id)
            else:
                sessions.forget()
        except Exception:
            pass

    def switch_conversation(self, conversation_id: str) -> dict:
        """切换到指定历史会话：恢复 LLM 上下文、会话偏好与 opencode 会话。"""
        from ..chat_prefs import default_workspace, prefs_from_meta

        cid = (conversation_id or "").strip()
        entries = self._get_history().messages(cid) if cid else []
        if not entries:
            return {"ok": False, "error": "会话不存在或已删除"}
        chat: list[dict[str, str]] = []
        for e in entries:
            u = e.user.strip()
            a = e.assistant.strip()
            if u:
                chat.append({"role": "user", "content": u})
            if a:
                chat.append({"role": "assistant", "content": a})
        self._chat_history = chat[-20:]
        self._thread_id = cid
        self._prefs = prefs_from_meta(self._get_history().get_prefs(cid), self._s)
        sid = next((e.session_id.strip() for e in reversed(entries) if e.session_id.strip()), "")
        self._session_workspace = ""
        if sid:
            sw = self._get_history().get_session_workspace(cid) or default_workspace(self._s)
            if sw and sw != self._prefs["workspace"]:
                sid = ""  # 工作区已变更：旧 opencode 会话不复用，下一条 Agent 任务新建
            else:
                self._session_workspace = sw
        self._resume_session_id = sid
        self._session_id = sid
        self._sync_opencode_session(sid)
        return {"ok": True, "thread_id": cid, "session_id": sid, "turns": len(entries),
                "prefs": dict(self._prefs)}

    def resume_conversation(self, ts: float, thread_hint: str = "") -> dict:
        """从历史记录跳回某段对话：恢复 LLM 上下文、会话偏好与 opencode 会话。"""
        import uuid

        from ..chat_prefs import default_workspace, prefs_from_meta

        entries = self._get_history().load()
        target = next((e for e in entries if abs(e.ts - float(ts)) < 1e-3), None)
        if target is None:
            return {"ok": False, "error": "记录不存在"}
        key = target.thread_key()
        prefix = [e for e in entries if e.thread_key() == key and e.ts <= target.ts + 1e-3]
        chat: list[dict[str, str]] = []
        for e in prefix:
            u = e.user.strip()
            a = e.assistant.strip()
            if u:
                chat.append({"role": "user", "content": u})
            if a:
                chat.append({"role": "assistant", "content": a})
        self._chat_history = chat[-20:]
        self._thread_id = target.thread_id.strip() or uuid.uuid4().hex[:12]
        self._prefs = prefs_from_meta(self._get_history().get_prefs(self._thread_id), self._s)
        sid = next((e.session_id.strip() for e in reversed(prefix) if e.session_id.strip()), "")
        self._session_workspace = ""
        if sid:
            sw = self._get_history().get_session_workspace(self._thread_id) or default_workspace(self._s)
            if sw and sw != self._prefs["workspace"]:
                sid = ""
            else:
                self._session_workspace = sw
        self._resume_session_id = sid
        self._session_id = sid
        self._sync_opencode_session(sid)
        return {
            "ok": True,
            "thread_id": self._thread_id,
            "session_id": sid,
            "turns": len(prefix),
            "entry": target.to_dict(),
            "prefs": dict(self._prefs),
        }

    def start_new_conversation(self, prefs: dict | None = None) -> None:
        """开始新对话：清空上下文与 opencode 会话沿用状态；可选重置会话偏好。"""
        import uuid

        from ..chat_prefs import defaults_from_settings, normalize_prefs

        self._thread_id = uuid.uuid4().hex[:12]
        self._round_thread_id = ""
        self._chat_history = []
        self._resume_session_id = ""
        self._session_id = ""
        self._session_workspace = ""
        self._cur_route = ""
        src = prefs if isinstance(prefs, dict) else defaults_from_settings(self._s)
        self._prefs = normalize_prefs(src, self._s)
        self._sync_opencode_session("")

    def _record_round(self, user_text: str) -> None:
        """把当前轮写入历史（用户文本 + 工具时间线 + 助手回复）。"""
        if not user_text:
            return
        if getattr(self, "_round_epoch", 0) != getattr(self, "_record_epoch", 0):
            return  # 本轮已被回撤/作废
        lock = getattr(self, "_record_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._record_lock = lock
        with lock:
            if self._round_epoch != self._record_epoch:
                return
            try:
                from ..history import new_entry

                entry = new_entry(
                    user_text,
                    assistant="".join(self._cur_assistant).strip(),
                    tools=list(self._cur_tools),
                    session_id=self._session_id,
                    error=self._cur_error,
                    thread_id=self._round_thread_id or self._ensure_thread_id(),
                    route=self._cur_route,
                    agent=self._cur_agent,
                )
                store = self._get_history()
                store.append(entry)
                # 会话偏好随首轮 / 每轮落库（旧会话缺字段时由读取方合并默认值）
                try:
                    store.set_prefs(entry.thread_id, self._prefs)
                    if self._session_id and self._cur_route in ("auto_agent", "opencode", "agent"):
                        store.set_session_workspace(
                            entry.thread_id,
                            self._session_workspace or self._prefs.get("workspace", ""),
                        )
                except Exception:
                    pass
                self._bus.emit(Event(ev.EVT_HISTORY_SAVED, {"entry": entry.to_dict()}))
            except Exception:
                pass

    def _reset_round(self, user_text: str = "") -> None:
        self._cur_user = user_text
        self._cur_tools = []
        self._cur_assistant = []
        self._cur_error = ""
        self._cur_route = ""
        self._cur_agent = ""
        self._round_epoch = getattr(self, "_record_epoch", 0)
        # 记录本轮所属会话；中途切换会话也不会把结果写错地方
        self._round_thread_id = self._ensure_thread_id()

    def _chat_context_from_entries(self, entries) -> list[dict[str, str]]:
        chat: list[dict[str, str]] = []
        for e in entries:
            u = e.user.strip()
            a = e.assistant.strip()
            if u:
                chat.append({"role": "user", "content": u})
            if a:
                chat.append({"role": "assistant", "content": a})
        return chat[-20:]

    def retract_turn(self, thread_id: str, ts: float) -> dict:
        """回撤指定会话中 ts 对应的那一轮及之后所有轮次。

        - 先取消当前聆听/播报/opencode 打断，并递增 epoch 让在途旧轮不再落盘；
        - 截断历史（history.jsonl）；
        - 若回撤的是当前活动会话：用剩余历史重建 LLM 上下文，并清空 opencode 会话（下次新会话）；
        - 返回被回撤的用户文本，供 UI 放回输入框。
        """
        cid = (thread_id or "").strip()
        if not cid:
            return {"ok": False, "error": "会话不存在"}
        self._record_epoch = getattr(self, "_record_epoch", 0) + 1
        try:
            self.cancel()
        except Exception:  # noqa: BLE001
            pass
        self._current_permission_id = None
        lock = getattr(self, "_record_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._record_lock = lock
        with lock:
            store = self._get_history()
            removed = store.truncate_from(cid, float(ts))
            if not removed:
                return {"ok": False, "error": "记录不存在或已被删除"}
            text = removed[0].user
            remaining = store.messages(cid)
            if (getattr(self, "_thread_id", "") or "") == cid:
                if remaining:
                    self._chat_history = self._chat_context_from_entries(remaining)
                    self._thread_id = cid
                    self._round_thread_id = cid
                else:
                    self._chat_history = []
                    self._thread_id = ""
                    self._round_thread_id = ""
                self._resume_session_id = ""
                self._session_id = ""
                self._session_workspace = ""
                self._sync_opencode_session("")
            return {
                "ok": True,
                "text": text,
                "removed": len(removed),
                "remaining": len(remaining),
                "thread_id": cid if remaining else "",
            }

    def cancel(self) -> None:
        """Esc / 停止：取消当前聆听或播报，并打断 opencode / 电脑操控任务。"""
        self._cancel.set()
        self._player.stop()
        # 打断 opencode 会话（在事件循环线程里跑）
        runner = self._opencode_runner
        loop = self._loop
        if runner is not None and loop is not None and not loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(runner.cancel(), loop)
            except Exception:
                pass
        # 打断 CLI Agent 子进程（非 opencode 通道）
        cli_runner = getattr(self, "_cli_runner", None)
        if cli_runner is not None and loop is not None and not loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(cli_runner.cancel(), loop)
            except Exception:
                pass
        # 打断电脑操控任务（POST /stop → 引擎释放键鼠并停手）
        sd_client = self._skydive_client
        if sd_client is not None and loop is not None and not loop.is_closed():
            try:
                asyncio.run_coroutine_threadsafe(sd_client.stop("user_cancel"), loop)
            except Exception:
                pass
        # 未答复的电脑操控审批按中止处理
        sa = self._skydive_approval
        if sa is not None:
            try:
                sa["loop"].call_soon_threadsafe(sa["queue"].put_nowait, "abort")
            except Exception:
                pass
        # 未答复的权限请求一律按拒绝
        if self._current_permission_id and runner is not None and loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(runner.answer_permission, self._current_permission_id, False)
            except Exception:
                pass
        self._current_permission_id = None
        self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_IDLE}))

    def answer_confirm(self, approved: bool) -> None:
        """HUD 确认卡片 / 语音「确认」「取消」的入口（线程安全）。"""
        sa = self._skydive_approval
        if sa is not None:
            self._current_permission_id = None
            try:
                sa["loop"].call_soon_threadsafe(sa["queue"].put_nowait, "approve" if approved else "abort")
            except Exception:
                pass
            return
        req_id = self._current_permission_id
        if not req_id:
            cb = self.on_workbench_confirm
            if callable(cb):
                try:
                    cb(bool(approved))
                except Exception:  # noqa: BLE001
                    pass
            return
        runner = self._opencode_runner
        loop = self._loop
        if runner is None or loop is None or loop.is_closed():
            return
        self._current_permission_id = None
        try:
            loop.call_soon_threadsafe(runner.answer_permission, req_id, approved)
        except Exception:
            pass

    def speak_text(self, text: str) -> None:
        """主动播报一句短文本（通知提醒用，不影响对话历史）。"""
        t = (text or "").strip()
        if not t:
            return
        tts_cfg = self._s.get("tts") or {}
        if not bool(tts_cfg.get("enabled", True)) or not str(tts_cfg.get("api_key") or "").strip():
            return

        def _worker() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                loop.run_until_complete(self._speak(t))
            except Exception:  # noqa: BLE001
                pass
            finally:
                loop.close()

        import threading

        threading.Thread(target=_worker, daemon=True, name="voicework-notify-tts").start()

    @property
    def speaking(self) -> bool:
        return self._player.playing

    # ── 主入口（在后台线程里跑）──────────────────────────────────
    def start_listening(self) -> None:
        self._cancel.clear()
        self._hold_finish.clear()
        self._final_text = ""
        self._busy = True
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._listen_cycle())
        finally:
            self._loop = None
            self._busy = False
            loop.close()

    def stop_listening(self) -> None:
        self.cancel()

    def finish_listening(self) -> None:
        """按住说话松开：正常结束录音并提交已识别内容（不取消回复）。"""
        self._hold_finish.set()

    async def _listen_cycle(self) -> None:
        self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_LISTENING}))
        self._mic.start()
        asr: VolcanoASR | None = None
        try:
            asr_cfg = self._s.asr or {}
            endpoint = (asr_cfg.get("endpoint") or "").strip()
            api_key = (asr_cfg.get("api_key") or "").strip()
            resource_id = (asr_cfg.get("resource_id") or "").strip()
            if not (endpoint and api_key and resource_id):
                raise RuntimeError("ASR API 未配置，请在设置 → 模型服务 或配置向导填写")
            asr = VolcanoASR(
                endpoint=endpoint,
                api_key=api_key,
                resource_id=resource_id,
                request=build_request(asr_cfg),
            )
            await asr.connect()
            self._session = asr

            run_loop = asyncio.get_running_loop()
            started_at = time.monotonic()
            got_audio = False
            # 静音自动停止：只统计「已开口之后」的连续静音
            try:
                silence_stop_s = float(asr_cfg.get("silence_stop_s", 30) or 0)
                silence_thr = float(asr_cfg.get("silence_threshold", 0.012) or 0.012)
            except (TypeError, ValueError):
                silence_stop_s, silence_thr = 30.0, 0.012
            last_voice_at = 0.0
            while not self._cancel.is_set() and not self._hold_finish.is_set():
                chunk = await run_loop.run_in_executor(None, self._mic.read, 0.1)
                if chunk is None:
                    if not got_audio and time.monotonic() - started_at > 8.0:
                        break
                    continue
                got_audio = True
                if silence_stop_s > 0:
                    try:
                        import numpy as _np

                        _arr = _np.frombuffer(chunk, dtype="<i2").astype(_np.float32) / 32768.0
                        _rms = float(_np.sqrt(_np.mean(_arr * _arr))) if _arr.size else 0.0
                    except Exception:  # noqa: BLE001
                        _rms = 1.0
                    now_m = time.monotonic()
                    if _rms >= silence_thr:
                        last_voice_at = now_m
                    elif last_voice_at > 0 and now_m - last_voice_at >= silence_stop_s:
                        break
                    elif last_voice_at == 0:
                        last_voice_at = now_m
                results = await asr.send_frame(chunk)
                for r in results:
                    self._handle_asr_result(r)
                    if r.definite:
                        self._final_text = self._postprocess(r.text)
                if self._final_text:
                    # 定稿：收尾 → 回复
                    break
            else:
                # 被取消
                pass
            if not self._cancel.is_set() and not self._final_text:
                tail = await asr.finish()
                for r in tail:
                    self._handle_asr_result(r)
                    if r.definite:
                        self._final_text = self._postprocess(r.text)

            if self._final_text and not self._cancel.is_set():
                await self._reply(self._final_text)
        except Exception as e:  # noqa: BLE001
            if not self._cancel.is_set():
                self._bus.emit(Event(ev.EVT_ERROR, {"message": f"{type(e).__name__}: {e}"}))
        finally:
            self._mic.stop()
            if self._session is not None:
                try:
                    await self._session.close()
                except Exception:
                    pass
                self._session = None
            self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_IDLE}))

    def _postprocess(self, text: str) -> str:
        try:
            from ..asr.textproc import postprocess_text

            return postprocess_text(text, self._s.asr or {})
        except Exception:  # noqa: BLE001
            return text

    def _handle_asr_result(self, r: AsrResult) -> None:
        text = self._postprocess(r.text)
        if r.definite:
            self._bus.emit(Event(ev.EVT_ASR_FINAL, {"text": text}))
        else:
            self._bus.emit(Event(ev.EVT_ASR_PARTIAL, {"text": text}))

    # ── 文字 → 回复 ─────────────────────────────────────────────
    def submit_text(self, text: str) -> None:
        """打字输入入口（主窗口）：与语音走同一条链路。"""
        t = (text or "").strip()
        if not t:
            return
        import threading

        self._cancel.clear()
        self._busy = True
        threading.Thread(target=self._run_text, args=(t,), daemon=True).start()

    def _run_text(self, text: str) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._reply(text))
        finally:
            self._loop = None
            self._busy = False
            loop.close()
            # 打字路径没有 _listen_cycle 的 finally，这里把状态收回待命
            self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_IDLE}))

    async def _reply(self, user_text: str) -> None:
        from ..brain.llm import LLMClient
        from ..opencode.intent import ROUTE_AGENT, ROUTE_CHAT, ROUTE_COMPUTER, classify_route

        self._bus.emit(Event(ev.EVT_USER_TEXT, {"text": user_text}))
        self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_THINKING}))
        self._reset_round(user_text)
        self._wire_history_hooks()

        # 0) 语音确认词表：当前有未答复的权限请求时，先看这句是不是「确认/取消」
        if self._current_permission_id is not None:
            verdict = _confirm_word_verdict(user_text)
            if verdict is not None:
                self.answer_confirm(verdict)
                self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_DONE}))
                return

        if not ((self._s.llm or {}).get("api_key") or "").strip():
            if (self._prefs.get("route") or "auto") in ("auto", "chat", "opencode") and not self._prefs.get("chat_model"):
                self._bus.emit(Event(ev.EVT_ERROR, {"message": "LLM API Key 未配置，请在设置 → 模型服务 或配置向导填写"}))
                self._record_round(user_text)
                return
        # 0) 当前会话偏好：路由模式 / 对话模型档案
        from ..brain.llm import find_chat_model, list_chat_models

        route_pref = (self._prefs.get("route") or "auto").strip().lower()
        if route_pref == "opencode":
            route_pref = "agent"  # 旧值兼容：仅交给 opencode → 仅交给所选 Agent
        if route_pref not in ("auto", "chat", "agent", "computer"):
            route_pref = "auto"
        llm = None
        if route_pref in ("auto", "chat"):
            profile_id = (self._prefs.get("chat_model") or "").strip()
            profile = find_chat_model(self._s, profile_id) if profile_id else None
            if profile_id and profile is None:
                # 自定义模型已被删除：提示并回退默认模型
                self._bus.emit(Event(ev.EVT_ERROR, {"message": f"自定义模型「{profile_id}」已不存在，已回退默认模型"}))
                profile = None
            if profile is None and not ((self._s.llm or {}).get("api_key") or "").strip():
                self._bus.emit(Event(ev.EVT_ERROR, {"message": "LLM API Key 未配置，请在设置 → 模型服务 或配置向导填写"}))
                self._record_round(user_text)
                return
            try:
                llm = LLMClient(self._s, profile=profile)
            except Exception as e:  # noqa: BLE001
                self._cur_error = f"LLM: {type(e).__name__}: {e}"[:500]
                self._bus.emit(Event(ev.EVT_ERROR, {"message": self._cur_error}))
                self._record_round(user_text)
                return
        # 1) 意图分流 / 手动路由：操作电脑界面 → 电脑操控；动手 / 需工具 → 所选 Agent；闲聊 → LLM 直接回答
        if route_pref == "chat":
            verdict = ROUTE_CHAT
            self._cur_route = "chat"
        elif route_pref == "agent":
            verdict = ROUTE_AGENT
            self._cur_route = "agent"
        elif route_pref == "computer":
            verdict = ROUTE_COMPUTER
            self._cur_route = "computer"
        else:
            verdict = await classify_route(user_text, llm)
            self._cur_route = {
                ROUTE_CHAT: "auto_chat",
                ROUTE_AGENT: "auto_agent",
                ROUTE_COMPUTER: "auto_computer",
            }.get(verdict, "auto_chat")
        if verdict == ROUTE_COMPUTER:
            await self._run_skydive(user_text)
            return
        if verdict == ROUTE_AGENT:
            await self._run_agent(user_text)
            return

        messages = [
            {"role": "system", "content": "你是 Windows 桌面语音助手。回答简短、直接，像口播一样，不要用 Markdown。"},
            *self._chat_history[-12:],
            {"role": "user", "content": user_text},
        ]
        full: list[str] = []
        try:
            async for delta in llm.chat_stream(messages):
                if self._cancel.is_set():
                    self._record_round(user_text)
                    return
                full.append(delta)
                self._bus.emit(Event(ev.EVT_ASSISTANT_DELTA, {"delta": delta}))
        except Exception as e:  # noqa: BLE001
            self._bus.emit(Event(ev.EVT_ERROR, {"message": f"LLM: {type(e).__name__}: {e}"}))
            self._record_round(user_text)
            return
        text = "".join(full)
        self._cur_assistant = [text]
        if text.strip():
            self._chat_history.append({"role": "user", "content": user_text})
            self._chat_history.append({"role": "assistant", "content": text})
            self._chat_history = self._chat_history[-20:]
        self._bus.emit(Event(ev.EVT_ASSISTANT_DONE, {"text": text}))
        if text and not self._cancel.is_set():
            await self._speak(text)
        self._record_round(user_text)

    # ── opencode 执行 ───────────────────────────────────────────
    def _get_opencode_runner(self):
        if self._opencode_runner is not None:
            return self._opencode_runner
        from ..opencode import OpencodeClient, OpencodeRunner, SessionManager
        from ..settings import DATA_DIR

        oc = self._s.get("opencode") or {}
        client = OpencodeClient(
            base_url=oc.get("base_url", "http://127.0.0.1:28894"),
            password_file=oc.get("password_file") or None,
        )
        sessions = SessionManager(
            client,
            workdir=oc.get("workdir", "C:\\Users\\Administrator"),
            idle_timeout_s=float(oc.get("idle_timeout_s", 300)),
            state_file=DATA_DIR / "opencode_last_session.json",
        )
        self._opencode_client = client
        self._opencode_sessions = sessions
        self._sync_opencode_session(self._resume_session_id)
        self._opencode_runner = OpencodeRunner(
            client,
            sessions,
            self._bus,
            on_sentence=self._speak,
            permission_timeout_s=float((self._s.get("safety") or {}).get("confirm_timeout_s", 8)),
            on_permission=self._register_permission,
        )
        self._wire_history_hooks()
        return self._opencode_runner

    def _wire_history_hooks(self) -> None:
        """挂一次全局钩子：记录工具时间线/回复增量，供历史落盘。"""
        if getattr(self, "_history_hooks", False):
            return
        self._history_hooks = True

        def _on_tool_call(e: Event) -> None:
            self._cur_tools.append({"text": e.get("text", ""), "ok": None})

        def _on_tool_result(e: Event) -> None:
            for item in reversed(self._cur_tools):
                if item["ok"] is None:
                    item["text"] = e.get("text", item["text"])
                    item["ok"] = bool(e.get("ok", False))
                    break

        def _on_delta(e: Event) -> None:
            self._cur_assistant.append(e.get("delta", ""))

        def _on_error(e: Event) -> None:
            msg = str(e.get("message", "")).strip()
            if msg:
                self._cur_error = msg[:500]

        self._bus.on(ev.EVT_TOOL_CALL, _on_tool_call)
        self._bus.on(ev.EVT_TOOL_RESULT, _on_tool_result)
        self._bus.on(ev.EVT_ASSISTANT_DELTA, _on_delta)
        self._bus.on(ev.EVT_ERROR, _on_error)

    def _register_permission(self, request_id: str, message: str) -> None:
        """runner 弹确认卡片前登记：记下当前请求，等 HUD 按钮或语音回答。

        注意：EVT_CONFIRM 事件已由 runner 自己发出，这里只登记 id。
        """
        self._current_permission_id = request_id

    async def _run_opencode(self, user_text: str) -> None:
        from ..chat_prefs import default_workspace

        workspace = (self._prefs.get("workspace") or "").strip() or default_workspace(self._s)
        model_ref = (self._prefs.get("agent_model") or "").strip()
        try:
            runner = self._get_opencode_runner()
            sessions = self._opencode_sessions
            default_ws = str((self._s.get("opencode") or {}).get("workdir") or "").strip()
            # 工作区变更：已有 opencode 会话位于其它目录 → 不复用，下一条任务新建会话
            if self._resume_session_id and workspace:
                cur_ws = self._session_workspace or default_ws
                if cur_ws and cur_ws != workspace:
                    try:
                        if sessions is not None:
                            sessions.forget()
                    except Exception:  # noqa: BLE001
                        pass
                    self._resume_session_id = ""
                    self._session_id = ""
                    self._session_workspace = ""
            if sessions is not None and hasattr(sessions, "set_workdir"):
                try:
                    sessions.set_workdir(workspace)
                except Exception:  # noqa: BLE001
                    pass
            if self._resume_session_id:
                self._sync_opencode_session(self._resume_session_id)
            if model_ref:
                await runner.run(user_text, model=model_ref)
            else:
                await runner.run(user_text)
            self._session_workspace = workspace
        except Exception as e:  # noqa: BLE001
            msg = f"opencode 不可用或执行失败：{type(e).__name__}: {e}"
            self._cur_error = msg[:500]
            self._bus.emit(Event(ev.EVT_ERROR, {"message": msg}))
            self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_ERROR}))
        finally:
            self._session_id = getattr(self._opencode_sessions, "session_id", "") or ""
            if self._session_id:
                self._resume_session_id = self._session_id
            self._record_round(user_text)

    # ── Agent 分派：opencode（内置通道）/ 其它 CLI Agent ──────────
    async def _run_agent(self, user_text: str) -> None:
        agent = (self._prefs.get("agent") or "opencode").strip() or "opencode"
        self._cur_agent = agent
        if agent == "opencode":
            await self._run_opencode(user_text)
            return
        await self._run_cli_agent(user_text, agent)

    async def _run_cli_agent(self, user_text: str, agent_key: str, *, context=None) -> None:
        """非 opencode 的 Agent：复用工作台 CliBackend 执行本轮（多轮上下文拼进 prompt）。"""
        from ..chat_prefs import default_workspace
        from .chat_agents import agent_display_name
        from .chat_cli import ChatCliRunner, compose_prompt

        workspace = (self._prefs.get("workspace") or "").strip() or default_workspace(self._s)
        self._cur_agent = agent_key
        prompt = compose_prompt(user_text, self._chat_history if context is None else context)
        runner = ChatCliRunner(self._bus, self._s, on_sentence=self._speak)
        self._cli_runner = runner
        prev_sid = self._session_id
        self._session_id = ""  # CLI 会话不写入 opencode 会话字段（v1 不做跨轮续接）
        try:
            ok = await runner.run(prompt, agent_key=agent_key, cwd=workspace)
            if not ok:
                if not self._cur_error:
                    self._cur_error = (runner.error or f"{agent_display_name(agent_key, self._s)} 执行失败")[:500]
                self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_ERROR}))
            else:
                # CLI 单轮无状态：把本轮问答记入对话上下文，下一轮会拼进 prompt 前缀
                assistant_text = "".join(self._cur_assistant).strip()
                if assistant_text:
                    self._chat_history.append({"role": "user", "content": user_text})
                    self._chat_history.append({"role": "assistant", "content": assistant_text})
                    self._chat_history = self._chat_history[-20:]
        except Exception as e:  # noqa: BLE001
            msg = f"{agent_display_name(agent_key, self._s)} 执行失败：{type(e).__name__}: {e}"
            self._cur_error = msg[:500]
            self._bus.emit(Event(ev.EVT_ERROR, {"message": msg}))
            self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_ERROR}))
        finally:
            self._cli_runner = None
            self._session_id = prev_sid
            self._record_round(user_text)

    # ── 电脑操控：dsh-skydive sidecar ────────────────────────────
    def _get_skydive_sidecar(self):
        if self._skydive_sidecar is None:
            from ..computer.sidecar import SkydiveSidecar

            self._skydive_sidecar = SkydiveSidecar(self._s)
        return self._skydive_sidecar

    def close(self) -> None:
        """释放资源：中断当前任务并关闭常驻的电脑操控 sidecar（应用退出 / 重建运行时前调用）。"""
        try:
            self.cancel()
        except Exception:
            pass
        sc, self._skydive_sidecar = self._skydive_sidecar, None
        self._skydive_client = None
        self._skydive_approval = None
        if sc is not None:
            try:
                sc.stop()
            except Exception:
                pass

    async def _run_skydive(self, user_text: str) -> None:
        """电脑操控任务：把目标交给 dsh-skydive sidecar，事件经 EventBus 驱动 HUD / 播报 / 历史。"""
        from ..computer.sidecar import SkydiveClient

        sidecar = self._get_skydive_sidecar()
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(None, sidecar.ensure_started)
        except Exception as e:  # noqa: BLE001
            msg = f"电脑操控不可用：{e}"
            self._cur_error = msg[:500]
            self._bus.emit(Event(ev.EVT_ERROR, {"message": msg}))
            self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_ERROR}))
            self._record_round(user_text)
            return

        final_text, err_text = "", ""
        try:
            async with SkydiveClient(sidecar) as cli:
                self._skydive_client = cli
                final_text, err_text = await self._drive_skydive(cli, user_text)
        except Exception as e:  # noqa: BLE001
            err_text = f"电脑操控失败：{type(e).__name__}: {e}"
            self._cur_error = err_text[:500]
            self._bus.emit(Event(ev.EVT_ERROR, {"message": err_text}))
            self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_ERROR}))
        finally:
            self._skydive_client = None
            self._skydive_approval = None
            self._current_permission_id = None

        if err_text:
            self._cur_error = err_text[:500]
        if final_text:
            self._cur_assistant = [final_text]
            self._bus.emit(Event(ev.EVT_ASSISTANT_DONE, {"text": final_text}))
        self._record_round(user_text)
        self._bus.emit(Event(ev.EVT_DONE, {}))
        self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_ERROR if err_text else ev.STATE_DONE}))

    async def _drive_skydive(self, cli, goal: str) -> tuple[str, str]:
        """跑一轮电脑操控：订阅 SSE → POST /run → 等终态事件，过程中把事件翻译成 EVT_*。

        返回 ``(最终回复文本, 错误文本)``。
        """
        loop = asyncio.get_running_loop()
        cfg = self._s.get("skydive") or {}
        task_timeout = float(cfg.get("task_timeout_s", 900) or 900)
        approval_timeout = float(cfg.get("approval_timeout_s", 120) or 120)

        state: dict = {
            "run_id": "",
            "status": "",
            "summary": "",
            "error": "",
            "says": [],
            "connected": asyncio.Event(),
            "finished": asyncio.Event(),
        }
        approval_task: list[asyncio.Task | None] = [None]

        def _emit_tool(text: str, ok: bool = True) -> None:
            tid = f"sd-{len(self._cur_tools)}"
            self._bus.emit(Event(ev.EVT_TOOL_CALL, {"id": tid, "text": text}))
            self._bus.emit(Event(ev.EVT_TOOL_RESULT, {"id": tid, "text": text, "ok": bool(ok)}))

        def _on_approval(approval: dict) -> None:
            aid = str(approval.get("id") or "approval")
            label = str(approval.get("label") or "高危操作").strip() or "高危操作"
            action_text = str(approval.get("actionText") or "").strip()
            reason = str(approval.get("reason") or "").strip()
            fg = str(approval.get("foreground") or "").strip()
            msg = f"{label}：{action_text}" if action_text else label
            extra = "，".join(x for x in (reason, f"窗口: {fg}" if fg else "") if x)
            if extra:
                msg = f"{msg}（{extra}）"
            q: asyncio.Queue[str] = asyncio.Queue()
            self._skydive_approval = {"id": aid, "queue": q, "loop": loop}
            self._current_permission_id = aid
            self._bus.emit(Event(ev.EVT_CONFIRM, {"id": aid, "message": msg}))
            _emit_tool(f"等待确认：{msg}", True)

            async def _decide() -> None:
                try:
                    decision = await asyncio.wait_for(q.get(), timeout=approval_timeout)
                except asyncio.TimeoutError:
                    decision = "abort"
                if decision not in ("approve", "skip", "abort"):
                    decision = "abort"
                try:
                    await cli.approve(decision)
                except Exception as e:  # noqa: BLE001
                    self._bus.emit(Event(ev.EVT_ERROR, {"message": f"审批答复失败：{type(e).__name__}: {e}"}))
                finally:
                    if self._current_permission_id == aid:
                        self._current_permission_id = None
                    self._skydive_approval = None
                    self._bus.emit(Event(ev.EVT_CONFIRM_RESULT, {"id": aid, "decision": decision}))

            approval_task[0] = asyncio.create_task(_decide())

        def _handle_log(data: dict) -> None:
            kind = str(data.get("kind") or "")
            if kind == "act":
                text = str(data.get("action") or "").strip() or "执行动作"
                step = data.get("step")
                _emit_tool(f"第{step}步 {text}" if step else text, True)
            elif kind == "batch_held":
                action = str(data.get("action") or "").strip() or "动作"
                _emit_tool(f"跳过：{action}（{data.get('error') or '未执行'}）", False)
            elif kind == "plan_built":
                items = data.get("plan")
                if isinstance(items, list) and items:
                    _emit_tool("规划：" + " → ".join(str(x) for x in items[:6]), True)
            elif kind == "milestone_done":
                item = str(data.get("item") or "").strip()
                if item:
                    _emit_tool(f"完成阶段：{item}", True)
            elif kind == "reflect_audit":
                note = str(data.get("reason") or "").strip()
                if data.get("completed") is False:
                    _emit_tool(f"完工自审未通过：{note or '需要补做'}", False)
                else:
                    _emit_tool("完工自审通过" + (f"：{note}" if note else ""), True)
            elif kind == "stuck_abort":
                _emit_tool(f"连续 {data.get('stuckSteps', '?')} 步无进展，任务中止", False)
            elif kind == "error":
                state["error"] = str(data.get("error") or "执行失败").strip()
            elif kind == "done":
                summary = str(data.get("summary") or "").strip()
                if summary:
                    state["summary"] = summary

        async def _handle_state(data: dict) -> None:
            status = str(data.get("status") or "")
            run_id = str(data.get("runId") or "")
            if state["run_id"] and run_id and run_id != state["run_id"]:
                return
            summary = str(data.get("summary") or "").strip()
            if summary:
                state["summary"] = summary
            if status == "running":
                self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_ACTING}))
            elif status == "paused_takeover":
                _emit_tool("检测到人工接管鼠标，已暂停并停止任务", False)
                try:
                    await cli.stop("manual_takeover")
                except Exception:
                    pass
                state["status"] = "stopped"
                state["summary"] = "检测到人工接管鼠标，电脑操控任务已停止。"
                state["finished"].set()
            elif status in ("completed", "failed", "stopped", "preempted"):
                state["status"] = status
                if status == "failed" and summary:
                    state["error"] = state["error"] or summary
                state["finished"].set()

        async def _consume() -> None:
            try:
                async for evt in cli.events():
                    etype = str(evt.get("type") or "")
                    data = evt.get("data") or {}
                    if not isinstance(data, dict):
                        data = {}
                    if etype == "snapshot":
                        state["connected"].set()
                    elif etype == "log":
                        _handle_log(data)
                    elif etype == "say":
                        text = str(data.get("text") or "").strip()
                        if text:
                            state["says"].append(text)
                            delta = text if text.endswith(("。", "！", "？", ".", "!", "?")) else text + "。"
                            self._bus.emit(Event(ev.EVT_ASSISTANT_DELTA, {"delta": delta}))
                            try:
                                asyncio.get_running_loop().create_task(self._speak(text))
                            except Exception:
                                pass
                    elif etype == "approval":
                        _on_approval(data)
                    elif etype == "state":
                        await _handle_state(data)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                if not state["finished"].is_set():
                    state["error"] = state["error"] or f"事件流中断：{type(e).__name__}: {e}"
                    state["finished"].set()

        consumer = asyncio.create_task(_consume())
        try:
            try:
                await asyncio.wait_for(state["connected"].wait(), timeout=8.0)
            except asyncio.TimeoutError:
                return "", "电脑操控事件流连接超时"
            try:
                run = await cli.run(goal)
                state["run_id"] = str(run.get("runId") or "")
            except Exception as e:  # noqa: BLE001
                return "", f"启动电脑操控任务失败：{e}"
            try:
                await asyncio.wait_for(state["finished"].wait(), timeout=task_timeout)
            except asyncio.TimeoutError:
                state["error"] = state["error"] or f"电脑操控任务超时（超过 {int(task_timeout)} 秒），已停止"
                state["status"] = "failed"
                try:
                    await cli.stop("timeout")
                except Exception:
                    pass
        finally:
            if not consumer.done():
                consumer.cancel()
            try:
                await asyncio.gather(consumer, return_exceptions=True)
            except Exception:
                pass
            pending = approval_task[0]
            if pending is not None and not pending.done():
                pending.cancel()
                try:
                    await asyncio.gather(pending, return_exceptions=True)
                except Exception:
                    pass

        status = state["status"]
        err = state["error"]
        says = state["says"]
        summary = state["summary"] or (says[-1] if says else "")
        if status == "completed" and not err:
            final = summary or "电脑操控任务已完成。"
        elif status in ("stopped", "preempted"):
            final = "电脑操控任务已停止。"
        else:
            err = err or "电脑操控执行失败"
            final = summary or ""
        if final and not self._cancel.is_set() and (not says or says[-1] != final):
            try:
                await self._speak(final)
            except Exception:
                pass
        if err:
            self._bus.emit(Event(ev.EVT_ERROR, {"message": err}))
        return final, err

    # ── 改派：把已落库的一轮对话交给 opencode 重做 ───────────────
    def reassign_to_agent(self, thread_id: str, ts: float) -> dict:
        """把某会话里 ts 对应的一轮原样交给 opencode 重新执行，完成后原位更新历史。

        供对话页「交给 Agent 重做」按钮调用（线程安全）。同一时间只允许一轮在跑。
        返回 ``{"ok": True}`` 或 ``{"ok": False, "error": "..."}``。
        """
        import threading

        cid = (thread_id or "").strip()
        if not cid:
            return {"ok": False, "error": "会话不存在"}
        if self._busy:
            return {"ok": False, "error": "正在处理上一件事，请先停止或稍候再试"}
        store = self._get_history()
        try:
            target_ts = float(ts)
        except Exception:
            return {"ok": False, "error": "记录时间无效"}
        entries = store.messages(cid)
        idx = next((i for i, e in enumerate(entries) if abs(e.ts - target_ts) < 1e-3), None)
        if idx is None:
            return {"ok": False, "error": "记录不存在或已被删除"}
        text = entries[idx].user.strip()
        if not text:
            return {"ok": False, "error": "这条记录没有可改派的用户消息"}
        # 续接该会话此前最近一次 opencode 会话（没有就用新会话）
        prev_sid = next((x.session_id.strip() for x in reversed(entries[:idx]) if x.session_id.strip()), "")
        # 改派给该会话当前选定的 Agent（旧会话无此字段 → 默认 opencode）
        from ..chat_prefs import default_workspace, prefs_from_meta

        conv_prefs = prefs_from_meta(store.get_prefs(cid), self._s)
        agent_key = (conv_prefs.get("agent") or "opencode").strip() or "opencode"
        workspace = (conv_prefs.get("workspace") or "").strip() or default_workspace(self._s)
        self._cancel.clear()
        self._busy = True
        threading.Thread(
            target=self._run_reassign,
            args=(cid, target_ts, text, prev_sid, agent_key, workspace),
            daemon=True,
        ).start()
        return {"ok": True}

    def _run_reassign(self, thread_id: str, ts: float, text: str, prev_sid: str,
                      agent_key: str = "opencode", workspace: str = "") -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._reassign_reply(thread_id, ts, text, prev_sid, agent_key, workspace))
        except Exception as e:  # noqa: BLE001
            try:
                self._finish_reassign(thread_id, ts, error=f"改派失败：{type(e).__name__}: {e}", agent=agent_key)
            except Exception:
                pass
        finally:
            self._loop = None
            self._busy = False
            loop.close()
            self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_IDLE}))

    async def _reassign_reply(self, thread_id: str, ts: float, text: str, prev_sid: str,
                              agent_key: str = "opencode", workspace: str = "") -> None:
        """在后台线程的事件循环里跑所选 Agent，并把结果原位回写到历史记录。"""
        agent_key = (agent_key or "opencode").strip() or "opencode"
        is_active_thread = thread_id == (getattr(self, "_thread_id", "") or "")
        self._reset_round(text)
        self._round_thread_id = thread_id
        self._cur_agent = agent_key
        self._wire_history_hooks()

        errors: list[str] = []

        def _on_error(e: Event) -> None:
            msg = str(e.get("message", "")).strip()
            if msg:
                errors.append(msg)

        self._bus.on(ev.EVT_ERROR, _on_error)
        self._bus.emit(Event(ev.EVT_USER_TEXT, {"text": text}))
        self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_THINKING}))
        sid = ""
        try:
            if agent_key == "opencode":
                runner = self._get_opencode_runner()
                self._sync_opencode_session(prev_sid)
                self._resume_session_id = prev_sid
                await runner.run(text)
                sid = getattr(self._opencode_sessions, "session_id", "") or ""
            else:
                from ..chat_prefs import default_workspace
                from .chat_agents import agent_display_name
                from .chat_cli import ChatCliRunner, compose_prompt

                store = self._get_history()
                entries = store.messages(thread_id)
                idx = next((i for i, e in enumerate(entries) if abs(e.ts - float(ts)) < 1e-3), None)
                context = self._chat_context_from_entries(entries[:idx] if idx is not None else [])
                prompt = compose_prompt(text, context)
                runner = ChatCliRunner(self._bus, self._s, on_sentence=None)
                ok = await runner.run(prompt, agent_key=agent_key, cwd=workspace or default_workspace(self._s))
                if not ok and not errors:
                    errors.append(runner.error or f"{agent_display_name(agent_key, self._s)} 执行失败")
        except Exception as e:  # noqa: BLE001
            label = "opencode" if agent_key == "opencode" else agent_key
            msg = f"{label} 不可用或执行失败：{type(e).__name__}: {e}"
            errors.append(msg)
            self._bus.emit(Event(ev.EVT_ERROR, {"message": msg}))
            self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_ERROR}))
        finally:
            self._bus.off(ev.EVT_ERROR, _on_error)

        assistant = "".join(self._cur_assistant).strip()
        self._finish_reassign(
            thread_id,
            ts,
            active=is_active_thread,
            assistant=assistant,
            tools=list(self._cur_tools),
            session_id=sid,
            error=errors[-1] if errors else "",
            agent=agent_key,
        )

    def _finish_reassign(self, thread_id: str, ts: float, active: bool = False, **fields) -> None:
        """把改派结果原位写回历史，并发出 history_saved 让界面刷新。"""
        store = self._get_history()
        updated = store.update_entry(thread_id, ts, **fields)
        if updated is None:
            return
        # 若改派的是当前活动会话：重建 LLM 上下文并记住 opencode 会话
        if active:
            try:
                remaining = store.messages(thread_id)
                self._chat_history = self._chat_context_from_entries(remaining)
                sid = str(fields.get("session_id") or "")
                if sid:
                    self._resume_session_id = sid
                    self._session_id = sid
            except Exception:
                pass
        self._bus.emit(Event(ev.EVT_HISTORY_SAVED, {"entry": updated.to_dict()}))

    def _get_speak_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._speak_lock is None or self._speak_lock_loop is not loop:
            self._speak_lock = asyncio.Lock()
            self._speak_lock_loop = loop
        return self._speak_lock

    async def _speak_stream_pcm(self, tts, text: str, sample_rate: int, collected: list[bytes]) -> None:
        """流式 PCM 边收边播；把收到的块同时记到 collected 供兜底。"""
        from ..tts.mimo import STREAM_CHANNELS

        loop = asyncio.get_running_loop()
        self._player.open_pcm(sample_rate=sample_rate, channels=STREAM_CHANNELS)
        try:
            async for pcm in tts.stream_pcm(text):
                if self._cancel.is_set():
                    self._player.stop()
                    break
                collected.append(pcm)
                self._player.feed_pcm(pcm)
        except Exception:
            self._player.stop()
            await loop.run_in_executor(None, self._player.finish_pcm)
            raise
        ok, err = await loop.run_in_executor(None, self._player.finish_pcm)
        if self._cancel.is_set():
            return
        if not collected:
            raise RuntimeError("流式 TTS 未返回音频")
        if not ok:
            raise RuntimeError(err or "PCM 播放失败")

    async def _speak(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        tts_cfg = self._s.get("tts") or {}
        if not bool(tts_cfg.get("enabled", True)):
            return
        if not ((tts_cfg.get("api_key") or "").strip()):
            self._bus.emit(Event(ev.EVT_ERROR, {"message": "TTS API Key 未配置，请在设置 → 模型服务 或配置向导填写"}))
            return
        self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_SPEAKING}))
        async with self._get_speak_lock():
            if self._cancel.is_set():
                return
            from ..tts.mimo import STREAM_CHANNELS, STREAM_SAMPLE_RATE, MimmoTTS

            loop = asyncio.get_running_loop()
            tts = MimmoTTS(self._s)
            sample_rate = int(tts_cfg.get("sample_rate") or STREAM_SAMPLE_RATE)
            errors: list[str] = []
            collected: list[bytes] = []
            if bool(tts_cfg.get("stream", True)):
                try:
                    await self._speak_stream_pcm(tts, text, sample_rate, collected)
                    return
                except Exception as e:  # noqa: BLE001
                    if self._cancel.is_set():
                        return
                    errors.append(f"流式 {type(e).__name__}: {e}")
                # 输出流失败但已收到 PCM：先用 WAV 兜底播放
                if collected:
                    try:
                        wav = self._player.pcm_to_wav(b"".join(collected), sample_rate, STREAM_CHANNELS)
                        ok = await loop.run_in_executor(None, self._player.play, wav)
                        if ok:
                            return
                        if self._cancel.is_set():
                            return
                        errors.append(f"WAV 播放 {self._player.last_error or '失败'}")
                    except Exception as e:  # noqa: BLE001
                        if self._cancel.is_set():
                            return
                        errors.append(f"WAV 兜底 {type(e).__name__}: {e}")
            # 非流式合成兜底（也用于 tts.stream=false）
            try:
                if self._cancel.is_set():
                    return
                wav = await tts.synthesize(text)
                ok = await loop.run_in_executor(None, self._player.play, wav)
                if ok or self._cancel.is_set():
                    return
                errors.append(f"播放 {self._player.last_error or '失败'}")
            except Exception as e:  # noqa: BLE001
                if self._cancel.is_set():
                    return
                errors.append(f"非流式 {type(e).__name__}: {e}")
            self._bus.emit(Event(ev.EVT_ERROR, {"message": "TTS: " + " / ".join(errors)[:160]}))


