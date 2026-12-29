"""应用入口：托盘 + HUD + 全局热键 + 语音运行时。

    python -m voicework                # 或 .venv/Scripts/python.exe -m voicework
    python -m voicework --self-test    # 不接麦克风：HUD 按顺序演一遍状态
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from ..agent.events import EventBus
from ..hotkey import GlobalEscHotkey, GlobalHoldHotkey, GlobalHotkey
from ..settings import load_settings
from ..single_instance import SingleInstanceGuard
from . import theme as T
from .bridge import EventBridge
from .controller import HudController
from .hud import HudWindow
from .main_window import MainWindow
from .tray import TrayIcon


class _ServiceBridge(QObject):
    """后台线程 → Qt 主线程的信号桥（通知变化 / 新通知 / 用量刷新）。"""

    notifyChanged = Signal()
    notified = Signal(object)
    usageReady = Signal(object)


class VoiceworkApp:
    def __init__(self, self_test: bool = False, single_instance=None):
        self._self_test = self_test
        self._single_instance = single_instance
        self._write_boot("QApplication 创建前")
        self._app = QApplication(sys.argv)
        self._app.setQuitOnLastWindowClosed(False)
        self._app.setApplicationName("voicework")
        self._write_boot("QApplication 创建后")
        # 单实例守卫：首个实例在本地管道上监听重复启动实例发来的唤起请求
        if self._single_instance is not None:
            try:
                ok = self._single_instance.start_server(self._on_instance_message)
                self._write_boot(f"单实例管道监听: {ok}")
            except Exception as e:  # noqa: BLE001
                self._write_boot(f"单实例管道启动失败: {type(e).__name__}: {e}")

        # 托盘图标必须先创建并 show，App 才在托盘区可见
        self._write_boot("创建托盘前")
        self._tray = TrayIcon()
        self._tray.speakRequested.connect(self.start_listening)
        self._tray.workbenchRequested.connect(self._on_workbench)
        self._tray.historyRequested.connect(self._on_history)
        self._tray.settingsRequested.connect(self._on_settings)
        self._tray.quitRequested.connect(self.quit)
        self._tray.show()
        self._write_boot(f"托盘已 show, visible={self._tray.isVisible()}, available={self._tray.isSystemTrayAvailable()}")

        # 托盘可用性诊断（写日志 + 弹提示）
        if not self._tray.isSystemTrayAvailable():
            print("[voicework] 警告：系统托盘不可用（Explorer 未运行或托盘被策略禁用）")
        elif not self._tray.isVisible():
            print("[voicework] 警告：托盘图标未能显示")

        self._settings = load_settings()
        T.set_mode(str((self._settings.get("ui") or {}).get("theme") or "light"))
        self._applied_theme = T.current_mode()
        # 对话输入卡片：当前会话偏好（工作区 / 路由 / 对话模型 / Agent 模型）与新建草稿默认值
        from ..chat_prefs import defaults_from_settings, normalize_prefs

        self._draft_prefs = normalize_prefs(defaults_from_settings(self._settings), self._settings)
        self._current_prefs = dict(self._draft_prefs)
        self._chat_cfg_sig = json.dumps(self._settings.get("chat") or {}, sort_keys=True, ensure_ascii=False, default=str)
        self._last_page = "workbench"
        self._bus = EventBus()
        self._runtime = None
        self._pending_status = None
        self._main_window: MainWindow | None = None
        self._last_state: tuple[str, str] = ("idle", "")
        # 编排工作台：存储 + 调度器 + 事件桥（非自检模式才启动后台线程）
        self._workbench_store = None
        self._workbench_orch = None
        self._workbench_bridge = None
        try:
            if not self._self_test:
                from ..workbench.orchestrator import WorkbenchOrchestrator
                from ..workbench.store import WorkbenchStore
                from .workbench_bridge import WorkbenchBridge

                self._workbench_store = WorkbenchStore()
                self._workbench_orch = WorkbenchOrchestrator(self._workbench_store, self._settings)
                self._workbench_orch.start()
                self._workbench_bridge = WorkbenchBridge(self._workbench_orch, self)
        except Exception:  # noqa: BLE001
            pass

        # 通知中心 / Hook 服务 / 定时自动化 / 用量（非自检模式、工作台可用时）
        self._notify_center = None
        self._hook_server = None
        self._automation_service = None
        self._usage_service = None
        self._usage_alerted = False
        self._svc_bridge = _ServiceBridge()
        self._svc_bridge.notifyChanged.connect(self._on_notifications_changed)
        self._svc_bridge.notified.connect(self._on_notification)
        self._svc_bridge.usageReady.connect(self._on_usage_ready)
        if not self._self_test and self._workbench_store is not None and self._workbench_orch is not None:
            try:
                from ..notifications import NotificationCenter

                self._notify_center = NotificationCenter(
                    self._workbench_store, self._settings,
                    on_change=self._svc_bridge.notifyChanged.emit,
                    on_notify=self._svc_bridge.notified.emit,
                )
                self._workbench_orch.add_listener(self._notify_center.handle_event)
            except Exception:  # noqa: BLE001
                self._notify_center = None
            try:
                from ..agents import hooks as hook_mod

                hooks_cfg = self._settings.get("hooks") or {}
                if bool(hooks_cfg.get("enabled", True)):
                    token = hook_mod.load_or_create_token()
                    srv = hook_mod.HookServer(
                        token, port=int(hooks_cfg.get("port", hook_mod.DEFAULT_PORT) or hook_mod.DEFAULT_PORT),
                        approve_tools=bool(hooks_cfg.get("approve_tools", False)),
                    )
                    srv.start()
                    self._workbench_orch.attach_hook_server(srv)
                    self._hook_server = srv
                    self._write_boot(f"Hook 服务已启动：127.0.0.1:{srv.port}")
            except Exception as e:  # noqa: BLE001
                self._write_boot(f"Hook 服务启动失败: {type(e).__name__}: {e}")
            try:
                from ..workbench.usage import UsageService

                self._usage_service = UsageService(self._settings, self._workbench_store)
                QTimer.singleShot(2500, self._refresh_usage)
            except Exception:  # noqa: BLE001
                self._usage_service = None
            try:
                from ..workbench.automations import AutomationService

                auto_cfg = self._settings.get("automations") or {}
                if bool(auto_cfg.get("enabled", True)):
                    self._automation_service = AutomationService(self._workbench_store, self._workbench_orch, self._settings)
                    self._automation_service.start()
            except Exception:  # noqa: BLE001
                self._automation_service = None

        self._hud = HudWindow()
        self._bridge = EventBridge(self._bus, self._hud)
        self._controller = HudController(self._hud)
        self._controller.bind(self._bridge)

        # 权限确认卡片 → 回传给 opencode（HUD 按钮）
        self._hud.confirmAnswered.connect(self._on_confirm_answered)

        # 全局热键（后台线程 GetMessage 循环，不阻塞主线程）；读 hotkey.speak，非法值回退默认
        hotkey_spec = str((self._settings.get("hotkey") or {}).get("speak") or "Ctrl+Alt+Space").strip()
        hotkey_mode = str((self._settings.get("hotkey") or {}).get("mode") or "tap").strip().lower()
        self._hotkey = None
        try:
            parse_spec = hotkey_spec or "Ctrl+Alt+Space"
            if hotkey_mode == "hold":
                hold = GlobalHoldHotkey(parse_spec)
                if hold.start():
                    self._hotkey = hold
                    self._hotkey.pressed.connect(self.start_listening)
                    self._hotkey.released.connect(self._finish_listening)
            if self._hotkey is None:
                self._hotkey = GlobalHotkey(parse_spec)
                hotkey_mode = "tap"
        except ValueError:
            hotkey_spec = "Ctrl+Alt+Space"
            hotkey_mode = "tap"
            self._hotkey = GlobalHotkey(hotkey_spec)
        self._hotkey_spec = hotkey_spec
        self._hotkey_mode = hotkey_mode
        if hotkey_mode != "hold":
            self._hotkey.pressed.connect(self.start_listening)
        self._hotkey.start()

        # 全局 Esc：只在语音 / 任务活动期间注册，空闲即注销（不抢占其它程序的 Esc）
        self._esc_hotkey = GlobalEscHotkey()
        self._esc_hotkey.pressed.connect(self._on_esc_pressed)
        self._esc_hotkey.start()

        # 主窗口（点托盘打开；启动不弹）
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.openWindowRequested.connect(lambda: self._open_main_window("chat"))
        self._hud.stopRequested.connect(self.stop_listening)

        # 主窗口的输入框 → runtime 打字入口（首次打开窗口时挂接）
        self._input_hooked = False

        # 实时刷新：任务落盘 → 主窗口追加
        self._bridge.historySaved.connect(self._on_history_saved)
        # 语音状态 → 主窗口几何装置
        self._bridge.stateChanged.connect(self._on_state_changed)

        # 启动后弹一下托盘通知，让用户知道点哪里
        QTimer.singleShot(1500, self._notify_started)
        # 启动时打开主窗口（可在设置页用 ui.show_on_start 关闭；ui.start_page 可改启动页）
        if not self._self_test and bool(self._settings.get("ui", {}).get("show_on_start", True)):
            start_page = str((self._settings.get("ui") or {}).get("start_page") or "workbench")
            QTimer.singleShot(0, lambda p=start_page: self._open_main_window(p))

        # 首次启动：先弹「模型配置向导」，再探测本机 agent 接入（都只自动一次）
        if not self._self_test:
            QTimer.singleShot(700, self._startup_first_run)

    # ── 启动诊断 ────────────────────────────────────────────────
    @staticmethod
    def _write_boot(msg: str) -> None:
        try:
            from ..settings import DATA_DIR
            import datetime

            with (DATA_DIR / "boot.log").open("a", encoding="utf-8") as f:
                f.write(f"{datetime.datetime.now().strftime('%H:%M:%S')} [init] {msg}\n")
        except Exception:
            pass

    # ── 托盘动作 ────────────────────────────────────────────────
    def _notify_started(self) -> None:
        try:
            self._tray.showMessage(
                "voice&work",
                f"已启动。按 {getattr(self, '_hotkey_spec', 'Ctrl+Alt+Space')} 或点托盘图标开始说话。",
                self._tray.MessageIcon.Information, 3000,
            )
        except Exception:
            pass

    def _on_workbench(self) -> None:
        self._open_main_window("workbench")

    def _on_history(self) -> None:
        self._open_main_window("chat")

    def _on_settings(self) -> None:
        self._open_main_window("settings")

    # ── 主窗口 ──────────────────────────────────────────────────
    def _wire_main_window(self, mw) -> None:
        if self._workbench_bridge is not None:
            self._workbench_bridge.eventReceived.connect(mw._workbench_page.on_orchestrator_event)
        if getattr(self, "_notify_center", None) is not None:
            try:
                mw._workbench_page.set_notification_center(self._notify_center)
            except Exception:  # noqa: BLE001
                pass
        if getattr(self, "_automation_service", None) is not None:
            try:
                mw._workbench_page.set_automation_service(self._automation_service)
            except Exception:  # noqa: BLE001
                pass
        mw.set_close_to_tray(bool(self._settings.get("ui", {}).get("close_to_tray", True)))
        mw._chat.submitted.connect(self._on_chat_submit)
        mw.listenRequested.connect(self.start_listening)
        mw.stopRequested.connect(self.stop_listening)
        mw.settingsSaved.connect(self._on_config_changed)
        mw.conversationSelected.connect(self._on_select_conversation)
        mw.newConversationRequested.connect(self._on_new_conversation)
        mw.conversationRetractRequested.connect(self._on_retract_chat_turn)
        mw.conversationReassignRequested.connect(self._on_reassign_chat_turn)
        mw.conversationPrefsChanged.connect(self._on_chat_prefs_changed)
        mw.conversationPrefsMenuOpening.connect(self._on_chat_prefs_menu_opening)
        mw.modelsManageRequested.connect(self._on_manage_models)
        mw.set_device_state(*self._last_state)

    def _create_main_window(self, page: str, active_thread=None, insp_open: bool = True, history=None):
        from .main_window import MainWindow

        mw = MainWindow(
            history=history,
            workbench=(self._workbench_store, self._workbench_orch),
            active_thread=active_thread, page=page, insp_open=insp_open,
        )
        self._wire_main_window(mw)
        return mw

    def _open_main_window(self, page: str = "workbench") -> None:
        # 主题可能在主窗口关闭期间被改写；打开前先同步
        want = T.normalize_mode(str((self._settings.get("ui") or {}).get("theme") or "light"))
        if want != T.current_mode():
            T.set_mode(want)
            self._applied_theme = want
            if self._main_window is not None:
                try:
                    self._main_window.apply_theme()
                except Exception:  # noqa: BLE001
                    pass
            try:
                self._hud.refresh_theme()
            except Exception:  # noqa: BLE001
                pass
            try:
                from .tray import make_tray_icon

                self._tray.setIcon(make_tray_icon())
            except Exception:  # noqa: BLE001
                pass
        if self._main_window is None:
            self._main_window = self._create_main_window(page)
        try:
            self._main_window._chat.set_prefs(self._current_prefs)
        except Exception:  # noqa: BLE001
            pass
        self._refresh_chat_options()
        self._last_page = page
        self._main_window.show_page(page)
        self._main_window.show()
        self._main_window.raise_()
        self._main_window.activateWindow()
        self._refresh_status()

    def _on_tray_activated(self, reason) -> None:
        from PySide6.QtWidgets import QSystemTrayIcon

        # 单击（Trigger）或双击都打开主窗口，方便从托盘找回隐藏的窗口
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._open_main_window("chat")

    def _on_hidden_to_tray(self) -> None:
        """主窗口隐藏到托盘：静默处理，不弹系统通知气泡。"""
        return

    def _on_instance_message(self, msg: str) -> None:
        """重复启动的实例被单实例守卫拦截后，通过本地管道通知：把已有主窗口叫到前台。"""
        page = "workbench"
        if msg.startswith("show:"):
            cand = msg.split(":", 1)[1].strip()
            if cand in ("workbench", "chat", "agents", "settings", "about"):
                page = cand
        try:
            self._open_main_window(page)
            if self._main_window is not None and self._main_window.isMinimized():
                self._main_window.showNormal()
        except Exception:
            pass
        try:
            self._tray.showMessage(
                "voice&work",
                "voice&work 已在运行，已切换到现有窗口（不会重复启动）。",
                self._tray.MessageIcon.Information, 2500,
            )
        except Exception:
            pass

    def _on_history_saved(self, entry) -> None:
        if self._main_window is not None and isinstance(entry, dict):
            self._main_window.append_live(entry)

    def _on_state_changed(self, state: str, detail: str) -> None:
        """语音运行时状态 → 主窗口几何装置 / 状态栏；活动期间武装全局 Esc 急停。"""
        self._last_state = (state, detail)
        esc = getattr(self, "_esc_hotkey", None)
        if esc is not None:
            esc.set_armed(state in ("listening", "thinking", "acting", "speaking"))
        if self._main_window is not None:
            self._main_window.set_device_state(state, detail)

    def _on_esc_pressed(self) -> None:
        """活动期间（聆听 / 思考 / 执行 / 播报）按下全局 Esc → 立即取消当前会话 / 任务。"""
        if self._last_state[0] in ("listening", "thinking", "acting", "speaking"):
            self.stop_listening()

    # ── 对话输入卡片：偏好（工作区 / 路由 / 模型）──────────────────
    def _workspace_options(self) -> list[dict[str, str]]:
        opts: list[dict[str, str]] = []
        seen: set[str] = set()

        def _add(path: str, label: str) -> None:
            p = str(path or "").strip()
            if not p:
                return
            key = os.path.normcase(os.path.normpath(p))
            if key in seen:
                return
            seen.add(key)
            opts.append({"value": p, "label": label or p, "hint": p})

        default_dir = str((self._settings.get("opencode") or {}).get("workdir") or "").strip()
        if default_dir:
            _add(default_dir, "默认目录")
        store = self._workbench_store
        if store is not None:
            try:
                for ws in store.list_workspaces():
                    _add(str(getattr(ws, "repo_path", "") or ""), str(getattr(ws, "name", "") or ""))
            except Exception:  # noqa: BLE001
                pass
        return opts

    def _refresh_chat_options(self) -> None:
        """刷新输入卡片菜单候选项：工作区列表、对话模型档案、opencode 模型列表。"""
        mw = self._main_window
        if mw is None:
            return
        try:
            from ..brain.llm import list_chat_models
            from ..workbench import model_catalog
        except Exception:  # noqa: BLE001
            return
        workspaces = self._workspace_options()
        cur_ws = str((self._current_prefs or {}).get("workspace") or "").strip()
        if cur_ws and cur_ws not in {o["value"] for o in workspaces}:
            base = cur_ws.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            workspaces.insert(0, {"value": cur_ws, "label": base or cur_ws, "hint": cur_ws})
        chat_models = [
            {"value": str(m.get("id") or ""), "label": str(m.get("label") or m.get("model") or ""),
             "hint": str(m.get("model") or "")}
            for m in list_chat_models(self._settings)
        ]
        agent_models: list[dict[str, str]] = []
        agent_hint = ""
        try:
            opts, hint = model_catalog.list_models_sync("opencode", self._settings)
            agent_models = [{"value": str(o.value), "label": str(o.label)} for o in opts]
            agent_hint = str(hint or "")
        except Exception as e:  # noqa: BLE001
            agent_hint = f"无法获取 opencode 模型列表：{type(e).__name__}: {e}"
        cur_agent = str((self._current_prefs or {}).get("agent_model") or "").strip()
        if cur_agent and cur_agent not in {o["value"] for o in agent_models}:
            agent_models.insert(0, {"value": cur_agent, "label": f"{cur_agent}（当前）"})
        agents: list[dict] = []
        try:
            from ..agent.chat_agents import list_chat_agents

            agents = [o.as_dict() for o in list_chat_agents(self._settings)]
        except Exception:  # noqa: BLE001
            agents = []
        try:
            mw._chat.set_chat_options(workspaces, chat_models, agent_models, agent_hint, agents=agents)
        except Exception:  # noqa: BLE001
            pass

    def _sanitize_chat_prefs(self, prefs: dict) -> dict:
        """自定义对话模型被删除后回退默认模型；所选 Agent 不可用（未安装/无无头模板）时回退 opencode。"""
        out = dict(prefs or {})
        cm = str(out.get("chat_model") or "").strip()
        if cm:
            try:
                from ..brain.llm import find_chat_model

                if find_chat_model(self._settings, cm) is None:
                    out["chat_model"] = ""
            except Exception:  # noqa: BLE001
                pass
        ag = str(out.get("agent") or "").strip()
        if ag:
            try:
                from ..agent.chat_agents import agent_executable

                if not agent_executable(ag, self._settings):
                    out["agent"] = "opencode"
            except Exception:  # noqa: BLE001
                pass
        return out

    def _on_chat_prefs_menu_opening(self, _kind: str) -> None:
        self._refresh_chat_options()

    def _on_chat_prefs_changed(self, prefs: dict) -> None:
        """输入卡片上改了工作区 / 路由 / 模型：更新运行时与当前会话 meta。"""
        from ..chat_prefs import normalize_prefs

        new_prefs = normalize_prefs(self._sanitize_chat_prefs(dict(prefs or {})), self._settings)
        old_ws = str(self._current_prefs.get("workspace") or "")
        self._current_prefs = dict(new_prefs)
        mw = self._main_window
        if mw is not None:
            try:
                mw._chat.set_prefs(new_prefs)
            except Exception:  # noqa: BLE001
                pass
        if self._runtime is not None:
            try:
                self._runtime.set_prefs(new_prefs)
            except Exception:  # noqa: BLE001
                pass
        tid = None
        if mw is not None:
            tid = getattr(mw._chat, "_active_thread_id", None)
        if tid:
            try:
                history = mw._chat._history
                history.set_prefs(tid, new_prefs)
                if old_ws and new_prefs["workspace"] != old_ws:
                    has_session = any((e.session_id or "").strip() for e in history.messages(tid))
                    if has_session:
                        from . import dialogs

                        dialogs.info(
                            mw,
                            "切换工作区",
                            "当前会话已有 opencode 会话。\n切换工作区后，下一条 Agent 任务将在新目录新建会话（已有对话历史保留）。",
                        )
            except Exception:  # noqa: BLE001
                pass
        else:
            self._draft_prefs = dict(new_prefs)

    def _on_manage_models(self) -> None:
        from .model_manager import CustomModelsDialog

        dlg = CustomModelsDialog(self._main_window)
        dlg.saved.connect(self._on_config_changed)
        dlg.exec()

    def _on_chat_submit(self, text: str) -> None:
        """主窗口输入框提交 → 与语音同一条链路（打字入口）。"""
        rt = self._get_runtime()
        rt.set_prefs(self._current_prefs)
        rt.submit_text(text)

    def _on_select_conversation(self, thread_id: str) -> None:
        """从会话列表切换到某段历史会话继续。"""
        from ..chat_prefs import normalize_prefs

        rt = self._get_runtime()
        rt.cancel()
        res = rt.switch_conversation(thread_id)
        if not res.get("ok"):
            from . import dialogs

            dialogs.info(self._main_window, "无法打开会话", str(res.get("error") or "会话不存在或已被删除"))
            return
        loaded = normalize_prefs(self._sanitize_chat_prefs(dict(res.get("prefs") or {})), self._settings)
        self._current_prefs = dict(loaded)
        rt.set_prefs(loaded)
        if self._main_window is not None:
            try:
                self._main_window._chat.set_prefs(loaded)
                self._main_window._chat._history.set_prefs(thread_id, loaded)
            except Exception:  # noqa: BLE001
                pass
        self._refresh_chat_options()

    def _on_new_conversation(self) -> None:
        from ..chat_prefs import defaults_from_settings, normalize_prefs

        self._draft_prefs = normalize_prefs(defaults_from_settings(self._settings), self._settings)
        self._current_prefs = dict(self._draft_prefs)
        rt = self._get_runtime()
        rt.cancel()
        rt.start_new_conversation(prefs=self._current_prefs)
        if self._main_window is not None:
            try:
                self._main_window._chat.set_prefs(self._current_prefs)
            except Exception:  # noqa: BLE001
                pass
        self._refresh_chat_options()

    def _on_retract_chat_turn(self, thread_id: str, ts: float) -> None:
        """对话页点击某轮「回撤」：确认后截断该轮及之后内容，并把文本放回输入框。"""
        from . import dialogs

        history = self._main_window._chat._history if self._main_window is not None else None
        if history is None:
            return
        entries = history.messages(thread_id)
        target = next((e for e in entries if abs(float(e.ts) - float(ts)) < 1e-3), None)
        if target is None:
            return
        text = target.user.strip()
        n = len([e for e in entries if e.ts >= target.ts - 1e-6])
        ok = dialogs.ask_yes_no(
            self._main_window,
            "回撤消息",
            f"回撤这条消息及其之后的 {n} 轮对话？\n\n「{text[:120]}」\n\n"
            "内容会放回输入框，可修改后重新发送；后续对话将基于更早的历史继续。",
            yes_text="回撤",
            no_text="取消",
            default_yes=False,
        )
        if not ok:
            return
        rt = self._get_runtime()
        res = rt.retract_turn(thread_id, ts)
        if not res.get("ok"):
            dialogs.info(self._main_window, "回撤失败", str(res.get("error") or "未知错误"))
            return
        self._main_window._chat.restore_after_retract(
            thread_id, bool(res.get("remaining")), str(res.get("text") or text),
        )
        if not res.get("remaining"):
            from ..chat_prefs import defaults_from_settings, normalize_prefs

            self._draft_prefs = normalize_prefs(defaults_from_settings(self._settings), self._settings)
            self._current_prefs = dict(self._draft_prefs)
            try:
                rt.set_prefs(self._current_prefs)
                self._main_window._chat.set_prefs(self._current_prefs)
            except Exception:  # noqa: BLE001
                pass
            self._refresh_chat_options()

    def _on_reassign_chat_turn(self, thread_id: str, ts: float) -> None:
        """对话页点击「交给 Agent 重做」：把该轮原样交给该会话所选 Agent 重新执行并回写结果。"""
        from . import dialogs

        rt = self._get_runtime()
        res = rt.reassign_to_agent(thread_id, ts)
        if not res.get("ok"):
            dialogs.info(self._main_window, "无法交给 Agent", str(res.get("error") or "未知错误"))

    def _refresh_status(self) -> None:
        """刷新侧边栏服务状态（opencode 在线 / 热键注册 / 模型配置）。"""
        if self._main_window is None:
            return
        # 热键
        try:
            hk_ok = bool(getattr(self._hotkey, "ok", False))
        except Exception:
            hk_ok = False
        self._main_window.set_status(hotkey=("ok" if hk_ok else "error", "已注册" if hk_ok else "未注册"))

        # 模型配置：三类服务（ASR / LLM / TTS）API Key 是否非空
        try:
            from . import settings_io as sio

            cfg = sio.load_model_config()
            have = sio.configured_service_count(cfg)
            total = len(sio.MODEL_SERVICES)
            self._main_window.set_status(
                models=("ok" if have == total else "warn", f"{have}/{total}")
            )
        except Exception:
            pass

        # opencode 在线探测（后台线程，避免卡界面；结果用 QTimer 轮询取回）
        import threading

        def _probe():
            ok, text = False, "离线"
            try:
                import base64
                import urllib.request

                oc = self._settings.get("opencode") or {}
                url = (oc.get("base_url") or "http://127.0.0.1:28894").rstrip("/") + "/api/agent"
                from ..opencode.client import read_password

                pw = read_password(oc.get("password_file") or None)
                token = base64.b64encode(f"opencode:{pw}".encode()).decode()
                req = urllib.request.Request(url, headers={"Authorization": f"Basic {token}"})
                with urllib.request.urlopen(req, timeout=2) as resp:
                    ok = resp.status == 200
                    text = "在线" if ok else f"HTTP {resp.status}"
            except Exception:  # noqa: BLE001
                text = "离线"
            self._pending_status = ("ok" if ok else "error", text)

        threading.Thread(target=_probe, daemon=True).start()
        QTimer.singleShot(800, self._apply_pending_status)

    def _apply_pending_status(self) -> None:
        st = getattr(self, "_pending_status", None)
        if st and self._main_window is not None:
            self._main_window.set_status(opencode=st)
            self._pending_status = None

    # ── 首次运行：模型配置向导 + Agent 接入提示 ─────────────────
    def _startup_first_run(self) -> None:
        self._maybe_first_run_model_setup()
        self._maybe_first_run_agent_prompt()

    @staticmethod
    def _model_setup_markers() -> list[Path]:
        from ..settings import APP_HOME, DATA_DIR

        return [DATA_DIR / ".model_setup_shown", APP_HOME / ".model_setup_shown"]

    def _model_setup_done(self) -> bool:
        return any(p.exists() for p in self._model_setup_markers())

    def _mark_model_setup_done(self) -> None:
        for p in self._model_setup_markers():
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("done", encoding="utf-8")
            except Exception:
                pass

    def _maybe_first_run_model_setup(self) -> None:
        """安装后首次启动自动弹出模型配置向导；填好模型 API 或跳过过后不再自动弹。"""
        if self._self_test or self._model_setup_done():
            return
        # 只要已经填写过任意模型 API Key，就视为已完成引导，不再自动弹窗
        try:
            from . import settings_io as sio

            configured = sio.configured_service_count()
        except Exception:
            configured = 0
        self._mark_model_setup_done()
        if configured > 0:
            return
        try:
            from .model_setup import ModelSetupDialog

            parent = self._main_window if self._main_window is not None else None
            dlg = ModelSetupDialog(parent, first_run=True)
            dlg.saved.connect(self._on_config_changed)
            dlg.exec()
        except Exception:
            pass

    def _on_config_changed(self) -> None:
        """向导或设置页保存后：更新进程环境、重载配置并重建运行时。"""
        self._mark_model_setup_done()
        try:
            from . import settings_io as sio

            sio.apply_env_to_process()
        except Exception:
            pass
        self._settings = load_settings()
        # chat 段（默认偏好 / 自定义模型列表）是否变化：仅变化时才重置草稿默认值，主题切换不影响
        new_chat_sig = json.dumps(self._settings.get("chat") or {}, sort_keys=True, ensure_ascii=False, default=str)
        chat_cfg_changed = new_chat_sig != getattr(self, "_chat_cfg_sig", None)
        self._chat_cfg_sig = new_chat_sig
        if chat_cfg_changed:
            try:
                from ..chat_prefs import defaults_from_settings, normalize_prefs

                mw = self._main_window
                tid = getattr(mw._chat, "_active_thread_id", None) if mw is not None else None
                if not tid:
                    self._draft_prefs = normalize_prefs(defaults_from_settings(self._settings), self._settings)
                    self._current_prefs = dict(self._draft_prefs)
                else:
                    self._current_prefs = normalize_prefs(
                        self._sanitize_chat_prefs(self._current_prefs), self._settings,
                    )
                    try:
                        mw._chat._history.set_prefs(tid, self._current_prefs)
                    except Exception:  # noqa: BLE001
                        pass
                if mw is not None:
                    mw._chat.set_prefs(self._current_prefs)
                self._refresh_chat_options()
            except Exception:  # noqa: BLE001
                pass
        if self._workbench_orch is not None:
            try:
                self._workbench_orch.update_settings(self._settings)
            except Exception:  # noqa: BLE001
                pass
        for _name in ("_notify_center", "_automation_service", "_usage_service"):
            svc = getattr(self, _name, None)
            if svc is not None:
                try:
                    svc.update_settings(self._settings)
                except Exception:  # noqa: BLE001
                    pass
        _hook_srv = getattr(self, "_hook_server", None)
        if _hook_srv is not None:
            try:
                _hook_srv.approve_tools = bool((self._settings.get("hooks") or {}).get("approve_tools", False))
            except Exception:  # noqa: BLE001
                pass
        if self._runtime is not None:
            try:
                self._runtime.close()
            except Exception:
                pass
            self._runtime = None
            self._last_state = ("idle", "")
            if self._main_window is not None:
                self._main_window.set_device_state("idle", "")
        # 主题切换：原地换肤（同一窗口重算样式）+ 旧画面盖住换肤过程后淡出，不重建窗口
        new_theme = T.normalize_mode(str((self._settings.get("ui") or {}).get("theme") or self._applied_theme))
        if new_theme != self._applied_theme:
            mw = self._main_window
            fade = None
            old_pix = None
            if mw is not None and mw.isVisible():
                try:
                    old_pix = mw.grab()
                except Exception:  # noqa: BLE001
                    old_pix = None
            if old_pix is not None and mw is not None:
                try:
                    from .fade import ThemeFade

                    fade = ThemeFade.mask(mw, old_pix)
                except Exception:  # noqa: BLE001
                    fade = None
            try:
                T.set_mode(new_theme)
                self._applied_theme = new_theme
                if mw is not None:
                    try:
                        mw.apply_theme()
                        mw._settings_page.reload()
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    self._hud.refresh_theme()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    from .tray import make_tray_icon

                    self._tray.setIcon(make_tray_icon())
                except Exception:  # noqa: BLE001
                    pass
            finally:
                if fade is not None:
                    try:
                        fade.start_fade()
                    except Exception:  # noqa: BLE001
                        pass
        elif self._main_window is not None:
            try:
                self._main_window._settings_page.reload()
            except Exception:
                pass
        self._refresh_status()

    # ── 首次运行的 Agent 接入提示 ───────────────────────────────
    def _maybe_first_run_agent_prompt(self) -> None:
        """首次启动探测本机 agent；只提示一次（安装后首次打开），之后不再弹。"""
        from ..settings import DATA_DIR

        if not bool((self._settings.get("agents") or {}).get("auto_probe", True)):
            return
        marker = DATA_DIR / ".agents_probed"
        if marker.exists():
            return
        # 先落标记：无论用户取消、关闭窗口还是中途出错，本次安装都只提示这一次
        try:
            marker.write_text("done", encoding="utf-8")
        except Exception:
            pass
        try:
            from ..agents import SUPPORTED_MCP_AGENTS, detect_agents, install_voicework_mcp

            infos = detect_agents()
            candidates = [
                a for a in infos if a.installed and not a.voicework_connected and a.key in SUPPORTED_MCP_AGENTS
            ]
            if not candidates:
                return
            from . import dialogs

            lines = "\n".join(f"  - {a.name}  ({a.config_file})" for a in candidates)
            parent = self._main_window if self._main_window is not None else None
            ok = dialogs.ask_yes_no(
                parent,
                "接入 voice&work",
                f"发现 {len(candidates)} 个已安装的 agent：\n{lines}\n\n是否把 voice&work 接入它们的 MCP？",
                "会先自动备份原配置文件；之后新开终端 / 重启 agent 生效。",
                yes_text="接入",
                no_text="暂不",
            )
            if ok:
                backup_dir = DATA_DIR / "server_backups"
                ok_lines = []
                for a in candidates:
                    try:
                        res = install_voicework_mcp(a.key, backup_dir=backup_dir)
                    except Exception as e:  # noqa: BLE001
                        ok_lines.append(f"{a.name} 失败: {type(e).__name__}")
                        continue
                    if res.get("changed"):
                        ok_lines.append(f"{a.name} ✓")
                if ok_lines:
                    dialogs.info(
                        parent, "已接入", "\n".join(ok_lines) + "\n\n新开终端后生效。"
                    )
            if self._main_window is not None:
                self._main_window.refresh_agents()
        except Exception:
            pass

    # ── 语音运行时 ──────────────────────────────────────────────
    # ── 通知 / 用量 / 工作台语音审批 ────────────────────────────
    def _on_notifications_changed(self) -> None:
        mw = self._main_window
        if mw is not None:
            try:
                mw._workbench_page.refresh_notifications()
            except Exception:  # noqa: BLE001
                pass

    def _on_notification(self, rec: dict) -> None:
        """新通知：桌面气泡 + 可选语音播报（被静音的工作区只记未读）。"""
        if not isinstance(rec, dict) or rec.get("muted"):
            return
        cfg = self._settings.get("notifications") or {}
        if not bool(cfg.get("enabled", True)):
            return
        level = str(rec.get("level") or "done")
        title = str(rec.get("title") or "voicework")
        text = str(rec.get("text") or "")
        label = {"needs_input": "需要你处理", "done": "已完成", "failed": "执行失败"}.get(level, level)
        try:
            self._tray.showMessage(f"{title} · {label}", text[:180], self._tray.icon(), 6000)
        except Exception:  # noqa: BLE001
            pass
        if not bool(cfg.get("voice", True)):
            return
        phrase = {
            "needs_input": f"{title} 需要你处理。{text[:60]}",
            "done": f"{title} 已完成",
            "failed": f"{title} 执行失败",
        }.get(level)
        if not phrase:
            return
        try:
            rt = self._get_runtime()
            rt.speak_text(phrase)
        except Exception:  # noqa: BLE001
            pass

    def _refresh_usage(self) -> None:
        svc = self._usage_service
        if svc is None:
            return
        svc.refresh_async(on_done=lambda res: self._svc_bridge.usageReady.emit(res))

    def _on_usage_ready(self, res: dict) -> None:
        svc = self._usage_service
        if svc is None:
            return
        mw = self._main_window
        if mw is not None:
            try:
                mw._workbench_page.set_usage_summary(svc.summary())
            except Exception:  # noqa: BLE001
                pass
        alert = svc.alert_text()
        if alert and not self._usage_alerted:
            self._usage_alerted = True
            try:
                self._tray.showMessage("余额提醒", alert, self._tray.icon(), 8000)
                self._get_runtime().speak_text(alert)
            except Exception:  # noqa: BLE001
                pass

    def _answer_workbench_confirm(self, approved: bool) -> None:
        """语音「确认 / 取消」→ 工作台当前待审批的 Hook/权限请求。"""
        mw = self._main_window
        if mw is None:
            return
        page = getattr(mw, "_workbench_page", None)
        if page is None:
            return
        try:
            if getattr(page, "_pending_perm_id", ""):
                page._answer_permission("once" if approved else "reject")
        except Exception:  # noqa: BLE001
            pass

    def _get_runtime(self):
        if self._runtime is None:
            from ..agent.runtime import AgentRuntime
            from ..chat_prefs import normalize_prefs

            self._runtime = AgentRuntime(self._settings, self._bus)
            self._runtime.set_level_callback(self._hud.push_level)
            self._runtime.on_workbench_confirm = self._answer_workbench_confirm
            try:
                self._runtime.set_prefs(normalize_prefs(self._current_prefs, self._settings))
            except Exception:  # noqa: BLE001
                pass
        return self._runtime

    def start_listening(self) -> None:
        from ..chat_prefs import normalize_prefs

        rt = self._get_runtime()
        try:
            rt.set_prefs(normalize_prefs(self._current_prefs, self._settings))
        except Exception:  # noqa: BLE001
            pass
        threading.Thread(target=rt.start_listening, daemon=True).start()

    def stop_listening(self) -> None:
        if self._runtime is not None:
            self._runtime.cancel()

    def _finish_listening(self) -> None:
        """按住说话热键松开：结束录音并提交（不取消）。"""
        if self._runtime is not None:
            self._runtime.finish_listening()

    def _on_confirm_answered(self, approved: bool) -> None:
        """HUD 确认卡片按钮 → 回传 opencode 权限决定。"""
        self._hud.hide_confirm()
        if self._runtime is not None:
            self._runtime.answer_confirm(approved)

    def quit(self) -> None:
        self._hotkey.stop()
        if getattr(self, "_esc_hotkey", None) is not None:
            self._esc_hotkey.stop()
        if self._runtime is not None:
            try:
                self._runtime.close()
            except Exception:  # noqa: BLE001
                pass
        if getattr(self, "_hook_server", None) is not None:
            try:
                self._hook_server.stop()
            except Exception:  # noqa: BLE001
                pass
        if getattr(self, "_automation_service", None) is not None:
            try:
                self._automation_service.stop()
            except Exception:  # noqa: BLE001
                pass
        if self._workbench_orch is not None:
            try:
                self._workbench_orch.stop()
            except Exception:  # noqa: BLE001
                pass
        if self._workbench_store is not None:
            try:
                self._workbench_store.close()
            except Exception:  # noqa: BLE001
                pass
        self._tray.hide()
        if getattr(self, "_single_instance", None) is not None:
            try:
                self._single_instance.release()
            except Exception:  # noqa: BLE001
                pass
        self._app.quit()

    def run(self) -> int:
        if self._self_test:
            QTimer.singleShot(300, self._run_self_test)
        return self._app.exec()

    def _run_self_test(self) -> None:
        h = self._hud
        steps = [
            lambda: h.set_state("listening"),
            lambda: h.set_asr_partial("今天天气真不错，帮我把"),
            lambda: h.set_asr_final("今天天气真不错，帮我把桌面上的文件整理一下"),
            lambda: h.set_state("thinking"),
            lambda: h.add_tool("查找「桌面文件夹」  UIA", "ok"),
            lambda: h.set_state("acting"),
            lambda: h.add_tool("点击「排序方式」  视觉定位", "ok"),
            lambda: h.set_state("speaking"),
            lambda: (h.reset_assistant(), h.append_assistant_delta("好的，已把桌面上的文件按类型整理完毕。")),
            lambda: h.set_state("done"),
        ]
        delay = 700
        for i, fn in enumerate(steps):
            QTimer.singleShot(200 + i * delay, fn)
        if self._self_test:
            def _shot():
                try:
                    from ..settings import DATA_DIR

                    out = DATA_DIR / "debug"
                    out.mkdir(parents=True, exist_ok=True)
                    h.grab().save(str(out / "hud_selftest.png"))
                    print("[self-test] 截图已保存:", out / "hud_selftest.png")
                except Exception as e:  # noqa: BLE001
                    print("[self-test] 截图失败:", e)

            QTimer.singleShot(200 + len(steps) * delay - 700, _shot)
        QTimer.singleShot(200 + len(steps) * delay + 1800, self._app.quit)


def _allow_multi_instance(flag: bool = False) -> bool:
    if flag:
        return True
    return str(os.environ.get("VOICEWORK_ALLOW_MULTI") or "").strip().lower() in ("1", "true", "yes", "on")


def _warn_already_running() -> None:
    """已在运行的实例收到通知但无法唤起窗口时的兜底提示。"""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(
            None,
            "voice&work 已经在运行了，请在系统托盘区找到它的图标。\n本次启动已退出。",
            "voice&work",
            0x40,  # MB_ICONINFORMATION
        )
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="voicework")
    ap.add_argument("--self-test", action="store_true", help="走场景自检：不接麦克风，演示 HUD 状态流转")
    ap.add_argument("--mcp", action="store_true", help="启动 voicework MCP server（stdio，供 agent 调用）")
    ap.add_argument("--allow-multi", action="store_true", help="允许同时运行多个 GUI 实例（开发调试用）")
    args = ap.parse_args(argv)

    if args.mcp:
        from ..mcp_server import main as mcp_main

        return mcp_main()

    _write_boot_log("main() 开始, self_test=%s, frozen=%s" % (args.self_test, getattr(sys, "frozen", False)))

    # 单实例守卫：重复启动只唤起已有窗口，不再新建托盘 / HUD / 热键 / sidecar
    guard = None
    if not args.self_test and not _allow_multi_instance(args.allow_multi):
        guard = SingleInstanceGuard()
        if not guard.try_acquire():
            ok = guard.notify_existing("show")
            _write_boot_log(f"检测到已有实例，通知结果={ok}，本次启动退出")
            if not ok:
                _warn_already_running()
            return 0

    app = VoiceworkApp(self_test=args.self_test, single_instance=guard)
    _write_boot_log("VoiceworkApp 构造完成")
    rc = app.run()
    _write_boot_log("app.run 退出, rc=%s" % rc)
    return rc


def _write_boot_log(msg: str) -> None:
    """启动诊断日志：写到 data/boot.log（用于排查打包后启动失败）。"""
    try:
        from ..settings import DATA_DIR
        import datetime

        p = DATA_DIR / "boot.log"
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().strftime('%H:%M:%S')} {msg}\n")
    except Exception:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
