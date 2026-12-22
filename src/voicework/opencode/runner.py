"""opencode 事件执行器：把 SSE 事件翻译成 voicework 的 EventBus 事件。

职责：
  1. 订阅 opencode 的 /api/event（后台常驻任务，带断线重连）；
  2. 按 sessionID 过滤事件，只处理当前任务的会话；
  3. 维护当前任务的文本缓冲（按句切分，给 TTS 边收边播）；
  4. 把工具调用 / 权限请求 / 完成 / 失败 / 打断 翻译成 EVT_* 事件。

与 runtime.py 的耦合点只有两个回调：
  - ``on_sentence(text)``：凑满一句（标点/换行）或任务结束时调用，用于 TTS 播报；
  - 通过 EventBus 发事件，HUD 层照旧订阅。
"""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Awaitable, Callable

from ..agent import events as ev
from ..agent.events import Event, EventBus
from .client import EVENT_TYPES, OpencodeClient, OpencodeError
from .session import SessionManager

# 句子切分：中英文句末标点（保留标点）
_SENTENCE_RE = re.compile(r"[^。！？!?；;\n]*[。！？!?；;\n]+")
MAX_SENTENCE_CHARS = 120


class _ToolTracker:
    """工具调用 id → 展示文本 的映射（tool.called 时记下，success/failed 时回填）。"""

    def __init__(self) -> None:
        self._names: dict[str, str] = {}

    def called(self, tool_id: str, text: str) -> None:
        self._names[tool_id] = text

    def pop(self, tool_id: str) -> str:
        return self._names.pop(tool_id, "")


def _tool_display(input_data: dict[str, Any] | None) -> str:
    """把 tool.called 的 input 压成一行人类可读的描述。"""
    if not isinstance(input_data, dict):
        return ""
    for key in ("description", "command", "filePath", "path", "pattern", "query", "url", "prompt"):
        val = input_data.get(key)
        if isinstance(val, str) and val.strip():
            s = " ".join(val.split())
            return s[:80]
    # 兜底：取第一个字符串值
    for v in input_data.values():
        if isinstance(v, str) and v.strip():
            return " ".join(v.split())[:80]
    return ""


class OpencodeRunner:
    """驱动 opencode 完成一次语音任务，并把过程映射为 EventBus 事件。"""

    def __init__(
        self,
        client: OpencodeClient,
        sessions: SessionManager,
        bus: EventBus,
        on_sentence: Callable[[str], Awaitable[None]] | None = None,
        permission_timeout_s: float = 8.0,
        on_permission: Callable[[str, str], None] | None = None,
    ):
        self._client = client
        self._sessions = sessions
        self._bus = bus
        self._on_sentence = on_sentence
        self._permission_timeout_s = permission_timeout_s
        self._on_permission = on_permission  # (request_id, message) → 让 HUD 弹确认卡片

        self._active_session: str | None = None
        self._text_buf: str = ""
        self._tools = _ToolTracker()
        self._pending_perms: dict[str, tuple[str, asyncio.Future[bool]]] = {}
        self._done_event: asyncio.Event | None = None
        self._error: str | None = None
        self._subscriber: asyncio.Task | None = None
        self._interrupted = False

    # ── 事件流订阅 ──────────────────────────────────────────────
    def start(self) -> None:
        """启动常驻订阅任务（幂等）。"""
        if self._subscriber is None or self._subscriber.done():
            self._subscriber = asyncio.create_task(self._subscribe_loop())

    async def stop(self) -> None:
        if self._subscriber is not None:
            self._subscriber.cancel()
            try:
                await self._subscriber
            except (asyncio.CancelledError, Exception):
                pass
            self._subscriber = None

    async def _subscribe_loop(self) -> None:
        """断线重连：服务端事件流是 volatile 的，断开期间会丢事件。"""
        backoff = 0.5
        while True:
            try:
                async for ev_type, data in self._client.subscribe(EVENT_TYPES):
                    backoff = 0.5
                    self._dispatch(ev_type, data)
            except asyncio.CancelledError:
                raise
            except OpencodeError as e:
                self._bus.emit(Event(ev.EVT_ERROR, {"message": f"opencode 事件流: {e}"}))
            except Exception as e:  # noqa: BLE001
                self._bus.emit(Event(ev.EVT_ERROR, {"message": f"opencode 事件流: {type(e).__name__}: {e}"}))
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 5.0)

    # ── 事件翻译 ────────────────────────────────────────────────
    def _dispatch(self, ev_type: str, data: dict[str, Any]) -> None:
        sid = data.get("sessionID")
        if self._active_session is None or sid != self._active_session:
            return  # 不是当前任务的会话，忽略
        if ev_type == "session.text.delta":
            self._on_text_delta(str(data.get("delta", "")))
        elif ev_type == "session.tool.called":
            self._on_tool_called(data)
        elif ev_type == "session.tool.success":
            self._on_tool_finished(data, ok=True)
        elif ev_type == "session.tool.failed":
            self._on_tool_finished(data, ok=False)
        elif ev_type == "permission.asked":
            self._on_permission_asked(data)
        elif ev_type == "permission.replied":
            self._on_permission_replied(data)
        elif ev_type == "session.execution.failed":
            err = data.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            self._error = msg or "执行失败"
            self._finish("error", msg=self._error)
        elif ev_type in ("session.idle", "session.execution.succeeded", "session.execution.interrupted"):
            if ev_type == "session.execution.interrupted":
                self._interrupted = True
            self._finish("done")

    def _on_text_delta(self, delta: str) -> None:
        if not delta:
            return
        self._bus.emit(Event(ev.EVT_ASSISTANT_DELTA, {"delta": delta}))
        self._text_buf += delta
        self._flush_sentences(final=False)

    def _flush_sentences(self, final: bool) -> None:
        """把缓冲里凑满的句子交给 TTS；final=True 时把剩余尾巴也交出去。"""
        if not self._text_buf:
            return
        while True:
            m = _SENTENCE_RE.match(self._text_buf)
            if not m:
                break
            sentence = m.group(0).strip()
            self._text_buf = self._text_buf[m.end():]
            if sentence:
                self._emit_sentence(sentence)
        # 长句无标点兜底
        while len(self._text_buf) >= MAX_SENTENCE_CHARS:
            part, self._text_buf = self._text_buf[:MAX_SENTENCE_CHARS], self._text_buf[MAX_SENTENCE_CHARS:]
            self._emit_sentence(part)
        if final and self._text_buf.strip():
            self._emit_sentence(self._text_buf.strip())
            self._text_buf = ""

    def _emit_sentence(self, sentence: str) -> None:
        if self._on_sentence is None:
            return
        try:
            asyncio.get_running_loop().create_task(self._on_sentence(sentence))
        except RuntimeError:
            # 不在事件循环线程里（极少见）：直接同步调用
            import inspect

            res = self._on_sentence(sentence)
            if inspect.isawaitable(res):
                asyncio.run(res)

    def _on_tool_called(self, data: dict[str, Any]) -> None:
        tool_id = str(data.get("id", ""))
        desc = _tool_display(data.get("input"))
        text = desc or "执行工具"
        self._tools.called(tool_id, text)
        self._bus.emit(Event(ev.EVT_TOOL_CALL, {"id": tool_id, "text": text}))
        self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_ACTING}))

    def _on_tool_finished(self, data: dict[str, Any], ok: bool) -> None:
        tool_id = str(data.get("id", ""))
        text = self._tools.pop(tool_id) or "工具"
        self._bus.emit(Event(ev.EVT_TOOL_RESULT, {"id": tool_id, "text": text, "ok": ok}))

    # ── 权限确认 ────────────────────────────────────────────────
    def _on_permission_asked(self, data: dict[str, Any]) -> None:
        req_id = str(data.get("id", ""))
        action = str(data.get("action", ""))
        resources = data.get("resources") or []
        res = ", ".join(str(r) for r in resources[:3]) if isinstance(resources, list) else str(resources)
        message = str(data.get("message") or f"{action}: {res}").strip() or f"{action}: {res}"
        fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pending_perms[req_id] = (action, fut)
        self._bus.emit(Event(ev.EVT_CONFIRM, {"id": req_id, "message": message}))
        if self._on_permission is not None:
            self._on_permission(req_id, message)
        # 超时默认拒绝
        asyncio.get_running_loop().create_task(self._auto_reject(req_id))

    async def _auto_reject(self, req_id: str) -> None:
        await asyncio.sleep(self._permission_timeout_s)
        fut = self._pending_perms.get(req_id, (None, None))[1]
        if fut is not None and not fut.done():
            fut.set_result(False)

    def _on_permission_replied(self, data: dict[str, Any]) -> None:
        req_id = str(data.get("id", ""))
        self._pending_perms.pop(req_id, None)

    def answer_permission(self, request_id: str, approved: bool) -> None:
        """HUD 确认卡片 / 语音确认 的入口：批准或拒绝当前权限请求。"""
        fut = self._pending_perms.get(request_id, (None, None))[1]
        if fut is not None and not fut.done():
            fut.set_result(approved)

    # ── 任务执行 ────────────────────────────────────────────────
    async def run(self, text: str, timeout_s: float = 600.0, model: str = "") -> None:
        """跑一次任务：建/取会话 →（可选）切换模型 → 发 prompt → 等 session.idle。"""
        sid = await self._sessions.ensure_session(text)
        ref = (model or "").strip()
        if ref:
            from ..workbench.model_catalog import parse_model_ref

            try:
                prov, mid, variant = parse_model_ref(ref)
            except ValueError as e:
                raise ValueError(f"Agent 模型格式不正确（{ref}）：{e}") from e
            await self._client.switch_model(sid, prov, mid, variant)
        await self.run_with_session(sid, text, timeout_s=timeout_s)

    async def run_with_session(self, sid: str, text: str, timeout_s: float = 600.0) -> None:
        """在指定会话上发 prompt 并等待 idle（工作台后端先建会话/切模型后调用）。"""
        self.start()
        self._error = None
        self._interrupted = False
        self._text_buf = ""
        self._tools = _ToolTracker()
        self._pending_perms.clear()
        self._done_event = asyncio.Event()

        # 状态回调：有文本增量 → speaking；有工具调用 → acting
        def _on_delta(e: Event) -> None:
            self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_SPEAKING}))

        self._bus.on(ev.EVT_ASSISTANT_DELTA, _on_delta)

        self._active_session = sid
        self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_THINKING}))
        await self._client.prompt(sid, text)

        try:
            await asyncio.wait_for(self._done_event.wait(), timeout=timeout_s)
        except asyncio.TimeoutError:
            self._error = "任务超时"
            await self._client.interrupt(sid)
        finally:
            self._flush_sentences(final=True)
            self._active_session = None
            # 未答复的权限请求全部按拒绝处理
            for req_id, (_a, fut) in list(self._pending_perms.items()):
                if not fut.done():
                    fut.set_result(False)
            self._pending_perms.clear()
            self._unsubscribe_delta(_on_delta)

        if self._error and not self._interrupted:
            self._bus.emit(Event(ev.EVT_ERROR, {"message": self._error}))
        self._bus.emit(Event(ev.EVT_DONE, {}))
        self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_DONE if not self._error else ev.STATE_ERROR}))

    def _unsubscribe_delta(self, handler) -> None:
        """从 EventBus 移除本次任务注册的临时 handler。"""
        try:
            handlers = self._bus._handlers.get(ev.EVT_ASSISTANT_DELTA)
            if handlers and handler in handlers:
                handlers.remove(handler)
        except Exception:
            pass

    def _finish(self, reason: str, msg: str | None = None) -> None:
        if self._done_event is not None and not self._done_event.is_set():
            self._done_event.set()

    async def cancel(self) -> None:
        """Esc / 停止：打断当前会话执行。"""
        self._interrupted = True
        if self._active_session:
            await self._client.interrupt(self._active_session)
        self._finish("cancelled")
