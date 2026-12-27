"""Codex 风格左侧栏：品牌 + 导航 + 最近对话 + 运行环境 + 底部入口。"""
from __future__ import annotations

import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..history import Conversation, HistoryStore
from . import dialogs
from . import theme as T
from .f_widgets import GeomMark, IconButton, SidebarButton


def rel_time(ts: float) -> str:
    try:
        dt = datetime.datetime.fromtimestamp(float(ts))
    except Exception:  # noqa: BLE001
        return ""
    now = datetime.datetime.now()
    delta = now - dt
    sec = delta.total_seconds()
    if sec < 60:
        return "刚刚"
    if sec < 3600:
        return f"{int(sec // 60)} 分钟前"
    if dt.date() == now.date():
        return f"{int(sec // 3600)} 小时前"
    if dt.date() == (now - datetime.timedelta(days=1)).date():
        return "昨天"
    days = (now.date() - dt.date()).days
    if days < 7:
        return f"{days} 天前"
    return dt.strftime("%m-%d")


class ConversationItem(QFrame):
    """最近对话条目：点击切换；hover / 选中时显示「改名 / 删除」。"""

    clicked = Signal(str)
    renameRequested = Signal(str)
    deleteRequested = Signal(str)

    def __init__(self, conv: Conversation, active: bool, parent=None):
        super().__init__(parent)
        self._cid = conv.id
        self._active = bool(active)
        self._hover = False
        self.setObjectName("ConvItem")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{conv.title}\n{conv.count} 轮对话")
        self.setFixedHeight(32)
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 0, 6, 0)
        h.setSpacing(4)
        self._title = QLabel()
        self._title.setFont(T.qfont(13, 500, T.SANS))
        self._title.setStyleSheet("background: transparent;")
        self._title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        fm = self._title.fontMetrics()
        self._title.setText(fm.elidedText(conv.title, Qt.ElideRight, 168))
        h.addWidget(self._title, 1, Qt.AlignVCenter)
        self._time = QLabel(rel_time(conv.updated_at))
        self._time.setFont(T.qfont(11, 400, T.MONO))
        T.style(self._time, lambda w: f"color: {T.TEXT_3}; background: transparent;")
        h.addWidget(self._time, 0, Qt.AlignVCenter)
        self._rename_btn = QPushButton("改名")
        self._delete_btn = QPushButton("删除")
        for b, sig in ((self._rename_btn, self.renameRequested), (self._delete_btn, self.deleteRequested)):
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedHeight(22)
            T.style(
                b,
                lambda w: (
                    f"QPushButton {{ background: transparent; border: none; color: {T.TEXT_3}; "
                    f"padding: 0 4px; font-family: {T.SANS_QSS}; font-size: 11.5px; }}"
                    f"QPushButton:hover {{ color: {T.TEXT}; }}"
                ),
            )
            b.clicked.connect(lambda _=False, cid=conv.id, s=sig: s.emit(cid))
            h.addWidget(b, 0, Qt.AlignVCenter)
        self._rename_btn.setToolTip("重命名会话")
        self._delete_btn.setToolTip("删除会话")
        T.bind(self, lambda w: w._apply_style())

    def _apply_style(self) -> None:
        if self._active:
            bg = T.BG_ACTIVE
        elif self._hover:
            bg = T.BG_HOVER
        else:
            bg = "transparent"
        self.setStyleSheet(f"QFrame#ConvItem {{ background: {bg}; border: none; border-radius: 8px; }}")
        self._title.setStyleSheet(
            f"color: {T.TEXT if self._active else T.TEXT_2}; background: transparent;"
            f"font-family: {T.SANS_QSS}; font-size: 13px; font-weight: {600 if self._active else 500};"
        )
        show_actions = self._active or self._hover
        self._time.setVisible(not show_actions)
        self._rename_btn.setVisible(show_actions)
        self._delete_btn.setVisible(show_actions)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self._apply_style()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._apply_style()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self._cid)
        super().mousePressEvent(event)


class _Dot(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(6, 6)
        self._key = "line"
        T.bind(self, lambda w: w._apply_color())

    def _apply_color(self) -> None:
        color = {"ok": T.OK, "err": T.ERR, "warn": T.WARN, "line": T.TEXT_3}.get(self._key, T.TEXT_3)
        self.setStyleSheet(f"background: {color}; border-radius: 3px; border: none;")

    def set_color(self, key: str) -> None:
        self._key = key
        T.restyle(self)


class Sidebar(QFrame):
    """主窗口左侧栏。"""

    newChatRequested = Signal()
    pageRequested = Signal(str)
    conversationSelected = Signal(str)
    historyEdited = Signal(str)   # "rename:<cid>" / "delete:<cid>"

    def __init__(self, history: HistoryStore, parent=None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(264)
        T.style(
            self,
            lambda w: f"QFrame#Sidebar {{ background: {T.BG_SIDEBAR}; border: none; border-right: 1px solid {T.LINE}; }}",
        )
        self._history = history
        self._active_thread_id: str | None = None
        self._active_page = "chat"
        self._convs: list[Conversation] = []
        self._page_btns: dict[str, SidebarButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 8)
        root.setSpacing(0)

        # ── 品牌行 ──
        self.brand_area = QWidget()
        self.brand_area.setStyleSheet("background: transparent;")
        top = QHBoxLayout(self.brand_area)
        top.setContentsMargins(8, 2, 2, 8)
        top.setSpacing(9)
        top.addWidget(GeomMark(24), 0, Qt.AlignVCenter)
        brand = QLabel("voicework")
        brand.setFont(T.qfont(15, 650, T.SANS))
        T.style(brand, lambda w: f"color: {T.TEXT}; background: transparent;")
        top.addWidget(brand, 0, Qt.AlignVCenter)
        top.addStretch(1)
        self._search_btn = IconButton("search", tip="搜索对话")
        self._search_btn.clicked.connect(self._toggle_search)
        top.addWidget(self._search_btn, 0, Qt.AlignVCenter)
        root.addWidget(self.brand_area)

        # ── 搜索框 ──
        self._search = QLineEdit()
        self._search.setObjectName("SideSearch")
        self._search.setPlaceholderText("搜索对话…")
        self._search.setFixedHeight(32)
        self._search.setFont(T.qfont(13, 400, T.SANS))
        T.style(
            self._search,
            lambda w: (
                f"QLineEdit#SideSearch {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; "
                f"border-radius: 9px; padding: 0 10px; color: {T.TEXT}; font-size: 13px; }}"
                f"QLineEdit#SideSearch:focus {{ border-color: {T.TEXT_3}; }}"
            ),
        )
        self._search.textChanged.connect(lambda _t: self.refresh_conversations())
        self._search.returnPressed.connect(lambda: self._search.clear())
        self._search.hide()
        wrap_search = QHBoxLayout()
        wrap_search.setContentsMargins(2, 0, 2, 8)
        wrap_search.addWidget(self._search)
        root.addLayout(wrap_search)

        # ── 主导航 ──
        self._btn_new = SidebarButton("plus", "新建对话")
        self._btn_new.clicked.connect(self.newChatRequested.emit)
        root.addWidget(self._btn_new)
        self._btn_workbench = SidebarButton("board", "工作台", checkable=True)
        self._btn_workbench.clicked.connect(lambda: self.pageRequested.emit("workbench"))
        root.addWidget(self._btn_workbench)
        self._page_btns["workbench"] = self._btn_workbench
        for _key, _icon, _text in (("mcp", "plug", "MCP"), ("skills", "spark", "技能"), ("plugins", "board", "插件")):
            _b = SidebarButton(_icon, _text, checkable=True)
            _b.clicked.connect(lambda _=False, k=_key: self.pageRequested.emit(k))
            root.addWidget(_b)
            self._page_btns[_key] = _b

        # ── 最近对话 ──
        self._sec_label = QLabel("最近对话")
        self._sec_label.setFont(T.qfont(11, 600, T.SANS))
        T.style(self._sec_label, lambda w: f"color: {T.TEXT_3}; background: transparent;")
        self._sec_label.setContentsMargins(10, 14, 10, 6)
        root.addWidget(self._sec_label)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("SideScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setStyleSheet(
            "QScrollArea#SideScroll { background: transparent; border: none; }"
            "QScrollArea#SideScroll > QWidget, QScrollArea#SideScroll > QWidget > QWidget { background: transparent; }"
        )
        self._host = QWidget()
        self._host.setStyleSheet("background: transparent;")
        self._conv_lay = QVBoxLayout(self._host)
        self._conv_lay.setContentsMargins(0, 0, 2, 0)
        self._conv_lay.setSpacing(1)
        self._conv_lay.addStretch(1)
        self._scroll.setWidget(self._host)
        root.addWidget(self._scroll, 1)

        # ── 底部：环境 + 入口 ──
        bottom = QFrame()
        bottom.setObjectName("SideBottom")
        T.style(
            bottom,
            lambda w: f"QFrame#SideBottom {{ background: transparent; border: none; border-top: 1px solid {T.LINE}; }}",
        )
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 8, 0, 0)
        bl.setSpacing(1)
        env = QHBoxLayout()
        env.setContentsMargins(9, 2, 6, 8)
        env.setSpacing(5)
        self._dot_oc = _Dot()
        self._lb_oc = self._env_label("opencode 等待探测")
        self._lb_models = self._env_label("模型 —")
        self._dot_hk = _Dot()
        self._lb_hk = self._env_label("热键 等待探测")
        env.addWidget(self._dot_oc, 0, Qt.AlignVCenter)
        env.addWidget(self._lb_oc, 0, Qt.AlignVCenter)
        sep1 = self._sep()
        env.addWidget(sep1, 0, Qt.AlignVCenter)
        env.addWidget(self._lb_models, 0, Qt.AlignVCenter)
        env.addWidget(self._dot_hk, 0, Qt.AlignVCenter)
        env.addWidget(self._lb_hk, 0, Qt.AlignVCenter)
        env.addStretch(1)
        bl.addLayout(env)
        for key, icon, text in (("agents", "plug", "Agent 接入"), ("settings", "gear", "设置"), ("about", "info", "关于")):
            b = SidebarButton(icon, text, checkable=True)
            b.clicked.connect(lambda _=False, k=key: self.pageRequested.emit(k))
            bl.addWidget(b)
            self._page_btns[key] = b
        root.addWidget(bottom)

        self.refresh_conversations()

    @staticmethod
    def _env_label(text: str) -> QLabel:
        lb = QLabel(text)
        lb.setFont(T.qfont(11, 400, T.SANS))
        T.style(lb, lambda w: f"color: {T.TEXT_3}; background: transparent;")
        return lb

    @staticmethod
    def _sep() -> QLabel:
        lb = QLabel("·")
        lb.setFont(T.qfont(11, 400, T.SANS))
        T.style(lb, lambda w: f"color: {T.LINE_STRONG}; background: transparent;")
        return lb

    # ── 搜索框 ──────────────────────────────────────────────────
    def _toggle_search(self) -> None:
        show = not self._search.isVisible()
        self._search.setVisible(show)
        if show:
            self._search.setFocus()
        else:
            self._search.blockSignals(True)
            self._search.clear()
            self._search.blockSignals(False)
            self.refresh_conversations()

    # ── 会话列表 ────────────────────────────────────────────────
    def _clear_list(self) -> None:
        while self._conv_lay.count() > 1:
            it = self._conv_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def refresh_conversations(self) -> None:
        query = self._search.text().strip() if hasattr(self, "_search") else ""
        convs = self._history.conversations(query)
        self._convs = convs
        if not hasattr(self, "_conv_lay"):
            return
        self._clear_list()
        self._sec_label.setText(f"最近对话  {len(convs)}" if convs else "最近对话")
        if not convs:
            tip = QLabel("没有匹配的会话" if query else "还没有会话，点上方开始第一句")
            tip.setFont(T.qfont(12, 400, T.SANS))
            tip.setWordWrap(True)
            T.style(tip, lambda w: f"color: {T.TEXT_3}; background: transparent; padding: 8px 10px;")
            self._conv_lay.insertWidget(0, tip)
            return
        for i, c in enumerate(convs):
            item = ConversationItem(c, active=(c.id == self._active_thread_id))
            item.clicked.connect(self._on_item_clicked)
            item.renameRequested.connect(self._on_rename)
            item.deleteRequested.connect(self._on_delete)
            self._conv_lay.insertWidget(i, item)

    def _on_item_clicked(self, cid: str) -> None:
        if not cid or cid == self._active_thread_id:
            return
        self._active_thread_id = cid
        self.refresh_conversations()
        self.conversationSelected.emit(cid)

    def set_active_conversation(self, cid: str | None) -> None:
        self._active_thread_id = cid or None
        self.refresh_conversations()

    def _conversation_by_id(self, cid: str) -> Conversation | None:
        for c in self._convs:
            if c.id == cid:
                return c
        for c in self._history.conversations(""):
            if c.id == cid:
                return c
        return None

    def _on_rename(self, cid: str) -> None:
        conv = self._conversation_by_id(cid)
        default = conv.title if conv else ""
        title = dialogs.ask_text(self.window(), "重命名会话", "输入新的会话标题", default)
        if title is None:
            return
        self._history.rename_conversation(cid, title)
        self.refresh_conversations()
        self.historyEdited.emit("rename:" + cid)

    def _on_delete(self, cid: str) -> None:
        conv = self._conversation_by_id(cid)
        name = conv.title if conv else "该会话"
        ok = dialogs.ask_yes_no(
            self.window(),
            "删除会话",
            f"确定删除「{name}」吗？",
            "删除后该会话的所有对话记录将无法恢复。",
            yes_text="删除",
            no_text="取消",
            default_yes=False,
        )
        if not ok:
            return
        was_active = cid == self._active_thread_id
        self._history.delete_conversation(cid)
        if was_active:
            self._active_thread_id = None
        self.refresh_conversations()
        self.historyEdited.emit("delete:" + cid)

    # ── 状态 ────────────────────────────────────────────────────
    def set_active_page(self, page: str) -> None:
        self._active_page = page
        for key, b in self._page_btns.items():
            b.setChecked(key == page)
            b.update()
        if page == "chat":
            for b in self._page_btns.values():
                b.setChecked(False)
                b.update()

    def set_status(self, *, opencode: tuple[str, str] | None = None,
                   hotkey: tuple[str, str] | None = None,
                   models: tuple[str, str] | None = None) -> None:
        if opencode:
            st, txt = opencode
            self._dot_oc.set_color("ok" if st == "ok" else ("warn" if st == "warn" else "err"))
            self._lb_oc.setText(f"opencode {txt}")
        if hotkey:
            st, txt = hotkey
            self._dot_hk.set_color("ok" if st == "ok" else ("warn" if st == "warn" else "err"))
            self._lb_hk.setText(f"热键{txt}")
        if models:
            st, txt = models
            self._lb_models.setText(f"模型 {txt.replace(' / ', '/')}")
