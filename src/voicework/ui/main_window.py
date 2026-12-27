"""主窗口（Codex 风格）：左侧栏 + 顶栏 + 页面栈 + 可收起右侧面板。

骨架：
  ┌──────────┬──────────────────────────────────────────────┐
  │ Sidebar  │ TopBar：标题 / 副标题       主题 · 面板 · 窗口键 │
  │ 264px    ├──────────────────────────────┬───────────────┤
  │ 导航      │ QStackedWidget               │ Inspector     │
  │ 最近对话  │ 工作台 / 对话 / 设置 / …      │ 环境 / 最近    │
  │ 环境状态  │                              │ 344px（可收起）│
  └──────────┴──────────────────────────────┴───────────────┘

对外接口（app.py 依赖）保持不变：
  MainWindow(history=None, workbench=(store, orch) [, active_thread, page])；
  _chat.submitted；show_page()；set_status()；set_close_to_tray()；append_live()；
  refresh_agents()；closeEvent；以及 listenRequested / stopRequested / settingsSaved /
  conversationSelected / newConversationRequested / conversationRetractRequested /
  conversationReassignRequested / hiddenToTray 信号。
"""
from __future__ import annotations

import datetime
from typing import Any

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..history import HistoryStore
from ..settings import DATA_DIR
from . import settings_io as sio
from . import theme as T
from .chat_page import ChatPage
from .f_widgets import IconButton
from .inspector import Inspector
from .pages import AboutPage, AgentsPage, SettingsPage
from .sidebar import Sidebar
from .title_bar import WindowControls, hit_test_frameless, install_drag
from .agent_assets_page import AgentAssetsPage
from .workbench_page import WorkbenchPage

APP_VERSION = "0.1.0"
_WEEKDAYS = ("一", "二", "三", "四", "五", "六", "日")


def _today_text() -> str:
    d = datetime.date.today()
    return f"{d.month} 月 {d.day} 日 · 星期{_WEEKDAYS[d.weekday()]}"


class MainWindow(QMainWindow):
    listenRequested = Signal()
    stopRequested = Signal()
    settingsSaved = Signal()
    conversationSelected = Signal(str)
    newConversationRequested = Signal()
    conversationRetractRequested = Signal(str, float)
    conversationReassignRequested = Signal(str, float)
    conversationPrefsChanged = Signal(dict)
    conversationPrefsMenuOpening = Signal(str)
    modelsManageRequested = Signal()
    hiddenToTray = Signal()

    def __init__(self, history: HistoryStore | None = None, parent=None, workbench=None,
                 active_thread: str | None = None, page: str = "workbench",
                 insp_open: bool = True):
        super().__init__(parent)
        self.setWindowTitle("voice&work")
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setMinimumSize(1160, 720)
        self.resize(1380, 880)
        self._frameless_resizable = True
        # 基础 QSS 只在构造时套用一次；动态配色由各控件自身的主题绑定负责，
        # 避免换肤时对整窗（数百控件）重新解析父级样式表（那一趟要 100ms+）。
        self.setStyleSheet(T.base_qss() + f" QMainWindow {{ background: {T.BG}; }}")
        self.setAutoFillBackground(True)

        self._history = history or HistoryStore(DATA_DIR / "history.jsonl")
        self._close_to_tray = True
        self._insp_open = bool(insp_open)
        self._st: dict[str, tuple[str, str]] = {}

        # ══ 左侧栏 ══
        self._sidebar = Sidebar(self._history)
        self._sidebar.newChatRequested.connect(self._on_new_chat)
        self._sidebar.pageRequested.connect(self.show_page)
        self._sidebar.conversationSelected.connect(self._open_conversation)
        self._sidebar.historyEdited.connect(self._on_sidebar_history_edited)

        # ══ 顶栏 ══
        topbar = QFrame()
        topbar.setObjectName("TopBar")
        topbar.setFixedHeight(52)
        T.style(topbar, lambda w: f"QFrame#TopBar {{ background: {T.BG}; border: none; border-bottom: 1px solid {T.LINE}; }}")
        tl = QHBoxLayout(topbar)
        tl.setContentsMargins(22, 0, 8, 0)
        tl.setSpacing(8)
        self._tb_title = QLabel("voicework")
        self._tb_title.setFont(T.qfont(14, 600, T.SANS))
        T.style(self._tb_title, lambda w: f"color: {T.TEXT}; background: transparent; border: none;")
        tl.addWidget(self._tb_title, 0, Qt.AlignVCenter)
        self._tb_sub = QLabel("")
        self._tb_sub.setFont(T.qfont(12.5, 400, T.SANS))
        T.style(self._tb_sub, lambda w: f"color: {T.TEXT_3}; background: transparent; border: none;")
        tl.addWidget(self._tb_sub, 0, Qt.AlignVCenter)
        tl.addStretch(1)

        self._insp_btn = IconButton("panel", tip="显示 / 隐藏右侧面板", checkable=True)
        self._insp_btn.setChecked(self._insp_open)
        self._insp_btn.clicked.connect(self._toggle_inspector_btn)
        tl.addWidget(self._insp_btn, 0, Qt.AlignVCenter)
        self._controls = WindowControls()
        self._controls.minimizeClicked.connect(self.showMinimized)
        self._controls.maximizeClicked.connect(self.toggle_maximize)
        self._controls.closeClicked.connect(self.close)
        tl.addWidget(self._controls, 0, Qt.AlignVCenter)

        # ══ 页面栈 ══
        self._stack = QStackedWidget()
        T.bg(self._stack, "BG")
        wb_store, wb_orch = workbench if workbench else (None, None)
        self._workbench_page = WorkbenchPage(wb_store, wb_orch)
        self._workbench_page.listenRequested.connect(self.listenRequested.emit)
        self._workbench_page.stopRequested.connect(self.stopRequested.emit)
        self._chat = ChatPage(self._history)
        self._chat.listenRequested.connect(self.listenRequested.emit)
        self._chat.stopRequested.connect(self.stopRequested.emit)
        self._chat.retractRequested.connect(self.conversationRetractRequested.emit)
        self._chat.reassignRequested.connect(self.conversationReassignRequested.emit)
        self._chat.prefsChanged.connect(self.conversationPrefsChanged.emit)
        self._chat.prefsMenuOpening.connect(self.conversationPrefsMenuOpening.emit)
        self._chat.modelsManageRequested.connect(self.modelsManageRequested.emit)
        self._chat.titleChanged.connect(self._on_chat_title)
        self._agents_page = AgentsPage(on_reprobe=self.refresh_agents)
        self._settings_page = SettingsPage(on_saved=self._on_settings_saved)
        self._settings_page.wizardRequested.connect(self._open_model_setup)
        self._about = AboutPage()
        self._assets_pages = {
            "mcp": AgentAssetsPage("mcp"),
            "skills": AgentAssetsPage("skill"),
            "plugins": AgentAssetsPage("plugin"),
        }
        self._stack.addWidget(self._workbench_page)
        self._stack.addWidget(self._chat)
        self._stack.addWidget(self._agents_page)
        self._stack.addWidget(self._settings_page)
        self._stack.addWidget(self._about)
        for _p in self._assets_pages.values():
            self._stack.addWidget(_p)

        # ══ 右侧面板 ══
        self._inspector = Inspector(self._history)
        self._inspector.conversationSelected.connect(self._open_conversation)
        self._inspector.closeRequested.connect(lambda: self._set_inspector_open(False))

        workspace = QWidget()
        workspace.setStyleSheet("background: transparent;")
        wl = QHBoxLayout(workspace)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(0)
        wl.addWidget(self._stack, 1)
        wl.addWidget(self._inspector, 0)

        right = QWidget()
        right.setStyleSheet("background: transparent;")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addWidget(topbar, 0)
        rl.addWidget(workspace, 1)

        central = QWidget()
        central.setObjectName("CentralBody")
        T.bg(central, "BG")
        cl = QHBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self._sidebar, 0)
        cl.addWidget(right, 1)
        self.setCentralWidget(central)

        install_drag(self, topbar, self._sidebar.brand_area, double_click_maximize=True)

        # 初始会话 / 页面
        if active_thread:
            self._chat.open_conversation(active_thread)
            self._sidebar.set_active_conversation(active_thread)
        self.show_page(page)

    # ── 顶栏 ────────────────────────────────────────────────────
    def _set_topbar(self, title: str, sub: str = "") -> None:
        self._tb_title.setText(title)
        self._tb_sub.setText(f"· {sub}" if sub else "")

    def _on_chat_title(self, title: str, sub: str) -> None:
        if self._stack.currentWidget() is self._chat:
            self._set_topbar(title, sub)

    def _toggle_theme(self) -> None:
        new_mode = "dark" if T.current_mode() == "light" else "light"
        try:
            data = sio.load_yaml_raw()
            sio.set_path(data, "ui.theme", new_mode)
            sio.save_yaml_raw(data)
        except Exception:  # noqa: BLE001
            pass
        self._on_settings_saved()

    # ── 原地换肤 ────────────────────────────────────────────────
    def apply_theme(self) -> None:
        """按当前主题原地重算全部已登记样式并刷新自绘控件（不重建窗口）。"""
        T.retheme()
        self._style_scrollbars()
        try:
            from PySide6.QtWidgets import QToolTip

            pal = QToolTip.palette()
            pal.setColor(pal.Color.Text, QColor(T.BG))
            pal.setColor(pal.Color.Window, QColor(T.TEXT))
            QToolTip.setPalette(pal)
        except Exception:  # noqa: BLE001
            pass
        for w in self.findChildren(QWidget):
            w.update()
        self.update()

    def _style_scrollbars(self) -> None:
        """滚动条单独着色：直接设在滚动条上，避免动整窗样式表触发全局重刷。"""
        from PySide6.QtWidgets import QScrollBar

        qss = T.scrollbar_qss()
        for sb in self.findChildren(QScrollBar):
            sb.setStyleSheet(qss)

    # ── 右侧面板 ────────────────────────────────────────────────
    def _inspector_allowed(self) -> bool:
        # 右侧检查面板只在对话页出现；工作台自带 Diff / Workers 审阅列
        return self._stack.currentWidget() is self._chat

    def _sync_inspector(self) -> None:
        allowed = self._inspector_allowed()
        self._inspector.setVisible(self._insp_open and allowed)
        self._insp_btn.setVisible(allowed)
        self._insp_btn.setChecked(self._insp_open)

    def _toggle_inspector_btn(self) -> None:
        self._set_inspector_open(not self._insp_open)

    def _set_inspector_open(self, open_: bool) -> None:
        self._insp_open = bool(open_)
        self._sync_inspector()

    def _insp_open_state(self) -> bool:
        return self._insp_open

    # ── 页面导航 ────────────────────────────────────────────────
    def show_page(self, name: str) -> None:
        idx = {"workbench": 0, "chat": 1, "agents": 2, "settings": 3, "about": 4,
               "mcp": 5, "skills": 6, "plugins": 7}.get(name, 0)
        self._stack.setCurrentIndex(idx)
        self._sidebar.set_active_page(name)
        self._sync_inspector()
        if name in self._assets_pages:
            page = self._assets_pages[name]
            page.reload()
            self._set_topbar({"mcp": "MCP", "skills": "技能", "plugins": "插件"}.get(name, name), "Agent 资产")
        if name == "workbench":
            self._workbench_page.reload()
            self._set_topbar("工作台", "多 Agent 编排")
        elif name == "chat":
            self._chat.reload()
        elif name == "agents":
            self.refresh_agents()
            self._set_topbar("Agent 接入", "")
        elif name == "settings":
            self._settings_page.reload()
            self._set_topbar("设置", "")
        elif name == "about":
            self._set_topbar("关于", f"voicework {APP_VERSION}")

    def _on_new_chat(self) -> None:
        self._chat._active_thread_id = None
        self._sidebar.set_active_conversation(None)
        self.show_page("chat")
        self.newConversationRequested.emit()

    def _open_conversation(self, cid: str) -> None:
        if not cid:
            return
        self._sidebar.set_active_conversation(cid)
        self._stack.setCurrentWidget(self._chat)
        self._sidebar.set_active_page("chat")
        self._sync_inspector()
        self._chat.open_conversation(cid)
        self.conversationSelected.emit(cid)

    def _on_sidebar_history_edited(self, msg: str) -> None:
        kind, _, cid = (msg or "").partition(":")
        if kind == "delete" and self._chat._active_thread_id == cid:
            self._chat.reset_after_delete()
            self._sidebar.set_active_conversation(None)
            self.show_page("chat")
            self.newConversationRequested.emit()
        else:
            self._chat.reload()
        self._inspector.refresh()

    # ── Agent 页 ────────────────────────────────────────────────
    def refresh_agents(self) -> None:
        """探测本机 agent + 读 CC Switch 状态，刷新 Agent 页。"""
        try:
            from ..agents import detect_agents, read_ccswitch_status

            infos = detect_agents()
            cc = read_ccswitch_status()
            self._agents_page.set_agents(infos, cc)
            self._agent_infos = infos
        except Exception:  # noqa: BLE001
            pass

    # ── 外部注入 ────────────────────────────────────────────────
    def set_status(self, *, opencode: tuple[str, str] | None = None,
                   hotkey: tuple[str, str] | None = None,
                   models: tuple[str, str] | None = None) -> None:
        kw: dict[str, tuple[str, str]] = {}
        if opencode:
            kw["opencode"] = opencode
        if hotkey:
            kw["hotkey"] = hotkey
        if models:
            kw["models"] = models
        if kw:
            self._sidebar.set_status(**kw)
            self._inspector.set_status(**kw)
        self._chat.set_status(opencode=opencode, hotkey=hotkey, models=models)

    def set_device_state(self, state: str, detail: str = "") -> None:
        """把语音运行时状态同步到对话页与工作台（欢迎页/输入区麦克风与设备状态）。"""
        self._chat.set_device_state(state, detail)
        self._workbench_page.set_device_state(state, detail)

    def set_close_to_tray(self, enabled: bool) -> None:
        self._close_to_tray = bool(enabled)

    def append_live(self, entry: dict[str, Any]) -> None:
        self._chat.append_live(entry)
        self._sidebar.set_active_conversation(self._chat._active_thread_id)
        self._inspector.refresh()

    def _on_settings_saved(self) -> None:
        try:
            self._close_to_tray = bool(sio.get_path(sio.load_yaml_raw(), "ui.close_to_tray", True))
        except Exception:  # noqa: BLE001
            pass
        self.settingsSaved.emit()

    def _open_model_setup(self) -> None:
        from .model_setup import ModelSetupDialog

        dlg = ModelSetupDialog(self)
        dlg.saved.connect(self._on_model_setup_saved)
        dlg.exec()

    def _on_model_setup_saved(self) -> None:
        self._settings_page.reload()
        self._on_settings_saved()

    # ── 无边框窗口行为 ──────────────────────────────────────────
    def toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() == QEvent.WindowStateChange and hasattr(self, "_controls"):
            self._controls.set_maximized(self.isMaximized())
        super().changeEvent(event)

    def nativeEvent(self, eventType, message):  # noqa: N802
        res = hit_test_frameless(self, eventType, message, border=6)
        if res is not None:
            return res
        return super().nativeEvent(eventType, message)

    # ── 关闭行为 ────────────────────────────────────────────────
    def closeEvent(self, event) -> None:  # noqa: N802
        if self._close_to_tray:
            event.ignore()
            self.hide()
            self.hiddenToTray.emit()
        else:
            event.accept()
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is not None:
                app.quit()
