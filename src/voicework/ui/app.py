"""应用入口：托盘 + HUD + 全局热键 + 语音运行时。

    python -m voicework                # 或 .venv/Scripts/python.exe -m voicework
    python -m voicework --self-test    # 不接麦克风：HUD 按顺序演一遍状态
"""
from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ..agent.events import EventBus
from ..hotkey import GlobalHotkey
from ..settings import load_settings
from .bridge import EventBridge
from .controller import HudController
from .hud import HudWindow
from .main_window import MainWindow
from .tray import TrayIcon


class VoiceworkApp:
    def __init__(self, self_test: bool = False):
        self._self_test = self_test
        self._write_boot("QApplication 创建前")
        self._app = QApplication(sys.argv)
        self._app.setQuitOnLastWindowClosed(False)
        self._app.setApplicationName("voicework")
        self._write_boot("QApplication 创建后")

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

        self._hud = HudWindow()
        self._bridge = EventBridge(self._bus, self._hud)
        self._controller = HudController(self._hud)
        self._controller.bind(self._bridge)

        # 权限确认卡片 → 回传给 opencode（HUD 按钮）
        self._hud.confirmAnswered.connect(self._on_confirm_answered)

        # 全局热键（后台线程 GetMessage 循环，不阻塞主线程）；读 hotkey.speak，非法值回退默认
        hotkey_spec = str((self._settings.get("hotkey") or {}).get("speak") or "Ctrl+Alt+Space").strip()
        try:
            self._hotkey = GlobalHotkey(hotkey_spec or "Ctrl+Alt+Space")
        except ValueError:
            hotkey_spec = "Ctrl+Alt+Space"
            self._hotkey = GlobalHotkey(hotkey_spec)
        self._hotkey_spec = hotkey_spec
        self._hotkey.pressed.connect(self.start_listening)
        self._hotkey.start()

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
    def _open_main_window(self, page: str = "workbench") -> None:
        if self._main_window is None:
            from .main_window import MainWindow

            self._main_window = MainWindow(workbench=(self._workbench_store, self._workbench_orch))
            if self._workbench_bridge is not None:
                self._workbench_bridge.eventReceived.connect(self._main_window._workbench_page.on_orchestrator_event)
            self._main_window.set_close_to_tray(
                bool(self._settings.get("ui", {}).get("close_to_tray", True))
            )
            self._main_window._chat.submitted.connect(self._on_chat_submit)
            self._main_window.listenRequested.connect(self.start_listening)
            self._main_window.stopRequested.connect(self.stop_listening)
            self._main_window.settingsSaved.connect(self._on_config_changed)
            self._main_window.conversationSelected.connect(self._on_select_conversation)
            self._main_window.newConversationRequested.connect(self._on_new_conversation)
            self._main_window.conversationRetractRequested.connect(self._on_retract_chat_turn)
            self._main_window.conversationReassignRequested.connect(self._on_reassign_chat_turn)
            self._main_window.set_device_state(*self._last_state)
        self._main_window.show_page(page)
        self._main_window.show()
        self._main_window.raise_()
        self._main_window.activateWindow()
        self._refresh_status()

    def _on_tray_activated(self, reason) -> None:
        from PySide6.QtWidgets import QSystemTrayIcon

        if reason == QSystemTrayIcon.DoubleClick:
            self._open_main_window("chat")

    def _on_history_saved(self, entry) -> None:
        if self._main_window is not None and isinstance(entry, dict):
            self._main_window.append_live(entry)

    def _on_state_changed(self, state: str, detail: str) -> None:
        """语音运行时状态 → 主窗口几何装置 / 状态栏。"""
        self._last_state = (state, detail)
        if self._main_window is not None:
            self._main_window.set_device_state(state, detail)

    def _on_chat_submit(self, text: str) -> None:
        """主窗口输入框提交 → 与语音同一条链路（打字入口）。"""
        rt = self._get_runtime()
        rt.submit_text(text)

    def _on_select_conversation(self, thread_id: str) -> None:
        """从会话列表切换到某段历史会话继续。"""
        rt = self._get_runtime()
        rt.cancel()
        res = rt.switch_conversation(thread_id)
        if not res.get("ok"):
            from . import dialogs

            dialogs.info(self._main_window, "无法打开会话", str(res.get("error") or "会话不存在或已被删除"))

    def _on_new_conversation(self) -> None:
        rt = self._get_runtime()
        rt.cancel()
        rt.start_new_conversation()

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

    def _on_reassign_chat_turn(self, thread_id: str, ts: float) -> None:
        """对话页点击「交给 Agent 重做」：把该轮原样交给本机 opencode 重新执行并回写结果。"""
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

        # 模型配置：四类服务 API Key 是否非空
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
        if self._workbench_orch is not None:
            try:
                self._workbench_orch.update_settings(self._settings)
            except Exception:  # noqa: BLE001
                pass
        if self._runtime is not None:
            try:
                self._runtime.cancel()
            except Exception:
                pass
            self._runtime = None
            self._last_state = ("idle", "")
            if self._main_window is not None:
                self._main_window.set_device_state("idle", "")
        if self._main_window is not None:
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
    def _get_runtime(self):
        if self._runtime is None:
            from ..agent.runtime import AgentRuntime

            self._runtime = AgentRuntime(self._settings, self._bus)
            self._runtime.set_level_callback(self._hud.push_level)
        return self._runtime

    def start_listening(self) -> None:
        rt = self._get_runtime()
        threading.Thread(target=rt.start_listening, daemon=True).start()

    def stop_listening(self) -> None:
        if self._runtime is not None:
            self._runtime.cancel()

    def _on_confirm_answered(self, approved: bool) -> None:
        """HUD 确认卡片按钮 → 回传 opencode 权限决定。"""
        self._hud.hide_confirm()
        if self._runtime is not None:
            self._runtime.answer_confirm(approved)

    def quit(self) -> None:
        self._hotkey.stop()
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="voicework")
    ap.add_argument("--self-test", action="store_true", help="走场景自检：不接麦克风，演示 HUD 状态流转")
    ap.add_argument("--mcp", action="store_true", help="启动 voicework MCP server（stdio，供 agent 调用）")
    args = ap.parse_args(argv)

    if args.mcp:
        from ..mcp_server import main as mcp_main

        return mcp_main()

    _write_boot_log("main() 开始, self_test=%s, frozen=%s" % (args.self_test, getattr(sys, "frozen", False)))
    app = VoiceworkApp(self_test=args.self_test)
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
