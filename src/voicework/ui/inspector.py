"""右侧检查面板（Codex 式 340px 侧栏）：运行环境 / 最近执行，可收起。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..history import HistoryStore
from . import theme as T
from .f_widgets import IconButton, Pill
from .sidebar import rel_time


class Inspector(QFrame):
    conversationSelected = Signal(str)
    closeRequested = Signal()

    def __init__(self, history: HistoryStore, parent=None):
        super().__init__(parent)
        self.setObjectName("Inspector")
        self.setFixedWidth(340)
        T.style(
            self,
            lambda w: f"QFrame#Inspector {{ background: {T.BG}; border: none; border-left: 1px solid {T.LINE}; }}",
        )
        self._history = history
        self._status: dict[str, tuple[str, str]] = {}
        self._tab = "env"
        self._tab_btns: dict[str, QPushButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        head = QFrame()
        head.setObjectName("InspHead")
        head.setFixedHeight(46)
        T.style(
            head,
            lambda w: f"QFrame#InspHead {{ background: transparent; border: none; border-bottom: 1px solid {T.LINE}; }}",
        )
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 0, 8, 0)
        hl.setSpacing(6)
        tabs = QWidget()
        tabs.setAttribute(Qt.WA_StyledBackground, True)
        T.style(tabs, lambda w: f"background: {T.BG_SUBTLE}; border-radius: 9px;")
        tl = QHBoxLayout(tabs)
        tl.setContentsMargins(3, 3, 3, 3)
        tl.setSpacing(2)
        for key, label in (("env", "环境"), ("recent", "最近")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedHeight(25)
            T.style(
                b,
                lambda w: (
                    f"QPushButton {{ background: transparent; border: none; border-radius: 7px; "
                    f"padding: 0 11px; color: {T.TEXT_2}; font-family: {T.SANS_QSS}; font-size: 12.5px; }}"
                    f"QPushButton:hover {{ color: {T.TEXT}; }}"
                    f"QPushButton:checked {{ background: {T.BG_ELEV}; color: {T.TEXT}; font-weight: 600; }}"
                ),
            )
            b.clicked.connect(lambda _=False, k=key: self.set_tab(k))
            tl.addWidget(b)
            self._tab_btns[key] = b
        hl.addWidget(tabs, 0, Qt.AlignVCenter)
        hl.addStretch(1)
        close_btn = IconButton("x", size=28, icon_size=15, tip="收起面板")
        close_btn.clicked.connect(self.closeRequested.emit)
        hl.addWidget(close_btn, 0, Qt.AlignVCenter)
        root.addWidget(head)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("InspScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setStyleSheet("QScrollArea#InspScroll { border: none; }")
        T.bg(self._scroll, "BG")
        self._host = QWidget()
        T.bg(self._host, "BG")
        self._lay = QVBoxLayout(self._host)
        self._lay.setContentsMargins(16, 14, 16, 20)
        self._lay.setSpacing(0)
        self._lay.setAlignment(Qt.AlignTop)
        self._scroll.setWidget(self._host)
        root.addWidget(self._scroll, 1)

        self._tab_btns["env"].setChecked(True)
        T.bind(self, lambda w: w._retheme_render())

    # ── 数据入口 ────────────────────────────────────────────────
    def set_status(self, *, opencode: tuple[str, str] | None = None,
                   hotkey: tuple[str, str] | None = None,
                   models: tuple[str, str] | None = None) -> None:
        if opencode:
            self._status["opencode"] = opencode
        if hotkey:
            self._status["hotkey"] = hotkey
        if models:
            self._status["models"] = models
        if self._tab == "env":
            self._render()

    def refresh(self) -> None:
        self._render()

    def _retheme_render(self) -> None:
        """换肤后重渲染内容（保持当前页签与滚动位置）。"""
        try:
            pos = self._scroll.verticalScrollBar().value()
        except Exception:  # noqa: BLE001
            pos = 0
        self._render()
        try:
            self._scroll.verticalScrollBar().setValue(pos)
        except Exception:  # noqa: BLE001
            pass

    def set_tab(self, key: str) -> None:
        self._tab = key if key in ("env", "recent") else "env"
        for k, b in self._tab_btns.items():
            b.setChecked(k == self._tab)
        self._render()

    # ── 渲染 ────────────────────────────────────────────────────
    def _clear(self) -> None:
        while self._lay.count():
            it = self._lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _sec(self, text: str) -> QLabel:
        lb = QLabel(text)
        lb.setFont(T.qfont(11, 600, T.SANS))
        lb.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; padding: 14px 0 6px 0;")
        return lb

    def _row(self, title: str, sub: str, right: QWidget | None = None) -> QFrame:
        row = QFrame()
        row.setStyleSheet(
            f"QFrame {{ background: transparent; border: none; border-bottom: 1px solid {T.LINE}; }}"
        )
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 9, 0, 9)
        h.setSpacing(10)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        t = QLabel(title)
        t.setFont(T.qfont(13, 500, T.SANS))
        t.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        col.addWidget(t)
        if sub:
            s = QLabel(sub)
            s.setFont(T.qfont(11.5, 400, T.SANS))
            s.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; border: none;")
            s.setWordWrap(True)
            col.addWidget(s)
        h.addLayout(col, 1)
        if right is not None:
            h.addWidget(right, 0, Qt.AlignVCenter)
        return row

    def _render(self) -> None:
        self._clear()
        if self._tab == "env":
            self._lay.addWidget(self._sec("运行环境"))
            oc = self._status.get("opencode")
            if oc is None:
                oc_pill = Pill("等待探测", "neutral")
            elif oc[0] == "ok":
                oc_pill = Pill("在线", "ok")
            else:
                oc_pill = Pill("离线", "err")
            self._lay.addWidget(self._row("opencode", "127.0.0.1:28894 · 对话与工作台", oc_pill))
            self._lay.addWidget(self._row("电脑操控", "dsh-skydive · 按需启动 Node sidecar", Pill("按需启动", "neutral")))
            md = self._status.get("models")
            if md:
                m_pill = Pill(md[1], "ok" if md[0] == "ok" else "warn")
            else:
                m_pill = Pill("—", "neutral")
            self._lay.addWidget(self._row("模型服务", "DeepSeek · 火山 ASR · MiMo TTS", m_pill))
            hk = self._status.get("hotkey")
            hk_lb = QLabel(hk[1] if hk else "等待探测")
            hk_lb.setFont(T.qfont(11.5, 400, T.MONO))
            hk_lb.setStyleSheet(
                f"color: {T.TEXT_2}; background: {T.BG_SUBTLE}; border: 1px solid {T.LINE}; "
                f"border-radius: 6px; padding: 3px 7px;"
            )
            self._lay.addWidget(self._row("语音热键", "活动时 Esc 立即停止", hk_lb))
            self._lay.addWidget(self._sec("说明"))
            tip = QLabel("语音、打字与工作台共用同一套能力：闲聊直接回答，工具与实时信息交给 opencode，界面操作交给电脑操控。")
            tip.setWordWrap(True)
            tip.setFont(T.qfont(12, 400, T.SANS))
            tip.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; line-height: 1.6;")
            self._lay.addWidget(tip)
        else:
            self._lay.addWidget(self._sec("最近执行"))
            convs = self._history.conversations("")[:8]
            if not convs:
                empty = QLabel("还没有会话记录")
                empty.setFont(T.qfont(12, 400, T.SANS))
                empty.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; padding: 8px 0;")
                self._lay.addWidget(empty)
                return
            for c in convs:
                b = QPushButton()
                b.setCursor(Qt.PointingHandCursor)
                b.setFocusPolicy(Qt.NoFocus)
                b.setFixedHeight(34)
                b.setStyleSheet(
                    f"QPushButton {{ background: transparent; border: none; border-radius: 8px; "
                    f"text-align: left; padding: 0 8px; color: {T.TEXT}; font-family: {T.SANS_QSS}; font-size: 13px; }}"
                    f"QPushButton:hover {{ background: {T.BG_HOVER}; }}"
                )
                row = QHBoxLayout(b)
                row.setContentsMargins(8, 0, 8, 0)
                row.setSpacing(8)
                tl = QLabel(c.title)
                tl.setFont(T.qfont(13, 400, T.SANS))
                tl.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
                tl.setToolTip(c.title)
                tl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                row.addWidget(tl, 1)
                rl = QLabel(rel_time(c.updated_at))
                rl.setFont(T.qfont(11, 400, T.MONO))
                rl.setStyleSheet(f"color: {T.TEXT_3}; background: transparent; border: none;")
                rl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
                row.addWidget(rl, 0)
                b.clicked.connect(lambda _=False, cid=c.id: self.conversationSelected.emit(cid))
                self._lay.addWidget(b)
