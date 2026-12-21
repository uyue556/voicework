"""主窗口（方向 F「几何声场」）：顶部报头 + 对话 / Agent / 设置 / 关于四页。

视觉：米纸底 #EDE7DA + 墨黑 #1A1816 + 朱红 #B02A12 + 芥黄 #E5A81E + 钢蓝 #2E5C7A；
方角、1px 墨线、无卡片阴影；Noto Serif SC 粗宋标题 / Noto Sans SC 正文 / Cascadia Mono 读数。

对外接口（app.py 依赖）保持不变：
  MainWindow(history=None)；_chat.submitted；show_page()；set_status()；
  set_close_to_tray()；append_live()；refresh_agents()；closeEvent。
新增：
  listenRequested / stopRequested 信号（对话页「开始聆听」与麦克风钮）；
  set_device_state(state, detail)（HUD 状态同步到几何装置与状态栏）。
"""
from __future__ import annotations

import datetime
from typing import Any

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractScrollArea,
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
from .f_widgets import BrandButton, GeomMark, NavButton, StatChip
from .pages import AboutPage, AgentsPage, SettingsPage
from .title_bar import WindowControls, hit_test_frameless, install_drag
from .workbench_page import WorkbenchPage

APP_VERSION = "0.1.0"
_WEEKDAYS = ("一", "二", "三", "四", "五", "六", "日")


def _today_text() -> str:
    d = datetime.date.today()
    return f"{d.month} 月 {d.day} 日 / 星期{_WEEKDAYS[d.weekday()]}"


class MainWindow(QMainWindow):
    listenRequested = Signal()
    stopRequested = Signal()
    settingsSaved = Signal()
    conversationSelected = Signal(str)
    newConversationRequested = Signal()
    conversationRetractRequested = Signal(str, float)
    conversationReassignRequested = Signal(str, float)

    def __init__(self, history: HistoryStore | None = None, parent=None, workbench=None):
        super().__init__(parent)
        self.setWindowTitle("voice&work")
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setMinimumSize(1160, 760)
        self._frameless_resizable = True
        self.setStyleSheet(self._qss())

        self._history = history or HistoryStore(DATA_DIR / "history.jsonl")
        self._close_to_tray = True
        self._nav_buttons: dict[str, NavButton] = {}

        # ══ 报头 ══
        masthead = QFrame()
        masthead.setObjectName("Masthead")
        masthead.setFixedHeight(58)
        masthead.setStyleSheet(
            f"QFrame#Masthead {{ background: {T.PAPER}; border: none; border-bottom: 1px solid {T.INK}; }}"
        )
        ml = QHBoxLayout(masthead)
        ml.setContentsMargins(28, 0, 12, 0)
        ml.setSpacing(16)
        ml.setAlignment(Qt.AlignVCenter)

        brand = BrandButton()
        brand.setFixedWidth(196)
        bl = QHBoxLayout(brand)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(10)
        bl.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        bl.addWidget(GeomMark(24), 0, Qt.AlignVCenter)
        bl.addWidget(self._text("voice&work", 18, 900, T.SERIF_BLACK, T.INK), 0, Qt.AlignVCenter)
        ver = self._text(APP_VERSION, 12, 400, T.MONO, T.MUTED)
        ver.setContentsMargins(0, 5, 0, 0)
        bl.addWidget(ver, 0, Qt.AlignVCenter)
        brand.clicked.connect(lambda: self.show_page("chat"))
        ml.addWidget(brand, 0, Qt.AlignVCenter)

        date_lb = self._text(_today_text(), 12, 400, T.SANS, T.MUTED)
        date_lb.setStyleSheet(
            f"color: {T.MUTED}; background: transparent; border-left: 1px solid {T.LINE}; padding-left: 18px;"
        )
        self._date_lb = date_lb
        ml.addWidget(date_lb, 0, Qt.AlignVCenter)

        nav_wrap = QWidget()
        nl = QHBoxLayout(nav_wrap)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(2)
        for key, text in (("workbench", "工作台"), ("chat", "对话"), ("agents", "Agent"), ("settings", "设置"), ("about", "关于")):
            b = NavButton(text)
            b.clicked.connect(lambda _=False, k=key: self.show_page(k))
            nl.addWidget(b)
            self._nav_buttons[key] = b
        ml.addWidget(nav_wrap, 0, Qt.AlignBottom)
        ml.addStretch(1)

        stats = QWidget()
        sl = QHBoxLayout(stats)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(12)
        sl.setAlignment(Qt.AlignVCenter)
        self._chip_opencode = StatChip("opencode 等待探测")
        self._chip_hotkey = StatChip("热键 等待探测")
        self._chip_models = StatChip("模型 等待探测")
        for c in (self._chip_opencode, self._chip_hotkey, self._chip_models):
            c.set_stat("off", c._text)
            sl.addWidget(c, 0, Qt.AlignVCenter)
        ml.addWidget(stats, 0, Qt.AlignVCenter)

        # 自绘窗口控制（去原生标题栏后融入报头右侧）
        sep = QFrame()
        sep.setFixedSize(1, 22)
        sep.setStyleSheet(f"background: {T.LINE}; border: none;")
        ml.addSpacing(4)
        ml.addWidget(sep, 0, Qt.AlignVCenter)
        ml.addSpacing(2)
        self._controls = WindowControls()
        self._controls.minimizeClicked.connect(self.showMinimized)
        self._controls.maximizeClicked.connect(self.toggle_maximize)
        self._controls.closeClicked.connect(self.close)
        ml.addWidget(self._controls, 0, Qt.AlignVCenter)
        install_drag(self, masthead, double_click_maximize=True)

        # ══ 页面 ══
        self._stack = QStackedWidget()
        wb_store, wb_orch = workbench if workbench else (None, None)
        self._workbench_page = WorkbenchPage(wb_store, wb_orch)
        self._chat = ChatPage(self._history)
        self._chat.listenRequested.connect(self.listenRequested.emit)
        self._chat.stopRequested.connect(self.stopRequested.emit)
        self._chat.conversationSelected.connect(self.conversationSelected.emit)
        self._chat.newConversationRequested.connect(self.newConversationRequested.emit)
        self._chat.retractRequested.connect(self.conversationRetractRequested.emit)
        self._chat.reassignRequested.connect(self.conversationReassignRequested.emit)
        self._agents_page = AgentsPage(on_reprobe=self.refresh_agents)
        self._settings_page = SettingsPage(on_saved=self._on_settings_saved)
        self._settings_page.wizardRequested.connect(self._open_model_setup)
        self._about = AboutPage()
        self._stack.addWidget(self._workbench_page)
        self._stack.addWidget(self._chat)
        self._stack.addWidget(self._agents_page)
        self._stack.addWidget(self._settings_page)
        self._stack.addWidget(self._about)

        central = QWidget()
        central.setObjectName("CentralBody")
        central.setStyleSheet(f"QWidget#CentralBody {{ background: {T.PAPER}; border: 1px solid {T.INK}; }}")
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(masthead)
        cl.addWidget(self._stack, 1)
        self.setCentralWidget(central)

        self.show_page("workbench")
        self._apply_backgrounds()

    # ── 小工具 ──────────────────────────────────────────────────
    @staticmethod
    def _text(text: str, px: int, weight: int, family: str, color: str) -> QLabel:
        lb = QLabel(text)
        lb.setFont(T.qfont(px, weight, family))
        lb.setStyleSheet(f"color: {color}; background: transparent;")
        return lb

    def _qss(self) -> str:
        return f"""
        QMainWindow {{ background: {T.PAPER}; }}
        QWidget {{ font-family: '{T.SANS}'; color: {T.INK}; }}
        QToolTip {{ background: {T.INK}; color: {T.PAPER}; border: none; padding: 4px 8px; font-size: 12px; }}
        QStackedWidget {{ background: {T.PAPER}; }}
        """

    def _apply_backgrounds(self) -> None:
        bg = QColor(T.PAPER)
        for page in (self._workbench_page, self._chat, self._agents_page, self._settings_page, self._about):
            page.setAutoFillBackground(True)
            pal = page.palette()
            pal.setColor(QPalette.Window, bg)
            pal.setColor(QPalette.Base, bg)
            page.setPalette(pal)
            for sa in page.findChildren(QAbstractScrollArea):
                sa.viewport().setAutoFillBackground(True)
                vp = sa.viewport().palette()
                vp.setColor(QPalette.Window, bg)
                vp.setColor(QPalette.Base, bg)
                sa.viewport().setPalette(vp)

    # ── 导航 ────────────────────────────────────────────────────
    def show_page(self, name: str) -> None:
        idx = {"workbench": 0, "chat": 1, "agents": 2, "settings": 3, "about": 4}.get(name, 0)
        self._stack.setCurrentIndex(idx)
        for k, b in self._nav_buttons.items():
            b.setChecked(k == name)
        if name == "workbench":
            self._workbench_page.reload()
        elif name == "chat":
            self._chat.reload()
        elif name == "agents":
            self.refresh_agents()
        elif name == "settings":
            self._settings_page.reload()

    # ── Agent 页 ────────────────────────────────────────────────
    def refresh_agents(self) -> None:
        """探测本机 agent + 读 CC Switch 状态，刷新 Agent 页。"""
        try:
            from ..agents import detect_agents, read_ccswitch_status

            infos = detect_agents()
            cc = read_ccswitch_status()
            self._agents_page.set_agents(infos, cc)
            self._agent_infos = infos
        except Exception:
            pass

    # ── 外部注入 ────────────────────────────────────────────────
    def set_status(self, *, opencode: tuple[str, str] | None = None,
                   hotkey: tuple[str, str] | None = None,
                   models: tuple[str, str] | None = None) -> None:
        if opencode:
            self._chip_opencode.set_stat(opencode[0], f"opencode {opencode[1]}")
        if hotkey:
            self._chip_hotkey.set_stat(hotkey[0], f"热键 {hotkey[1]}")
        if models:
            self._chip_models.set_stat(models[0], f"模型 {models[1]}")
        self._chat.set_status(opencode=opencode, hotkey=hotkey, models=models)

    def set_device_state(self, state: str, detail: str = "") -> None:
        """把语音运行时状态同步到几何装置 / 状态栏 / 电平条。"""
        self._chat.set_device_state(state, detail)

    def set_close_to_tray(self, enabled: bool) -> None:
        self._close_to_tray = bool(enabled)

    def append_live(self, entry: dict[str, Any]) -> None:
        self._chat.append_live(entry)

    def _on_settings_saved(self) -> None:
        self._close_to_tray = bool(sio.get_path(sio.load_yaml_raw(), "ui.close_to_tray", True))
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

    def resizeEvent(self, event) -> None:  # noqa: N802
        date_lb = getattr(self, "_date_lb", None)
        if date_lb is not None:
            date_lb.setVisible(self.width() >= 1240)
        super().resizeEvent(event)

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
        else:
            event.accept()
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is not None:
                app.quit()
