"""对话页（方向 F 几何声场）：左侧方形几何装置 + 竖排粗宋标题 + 展签式记录 + 底部输入条。"""
from __future__ import annotations

import datetime
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPalette
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..history import Conversation, HistoryEntry, HistoryStore
from . import dialogs
from . import settings_io as sio
from . import theme as T
from .f_widgets import (
    GeometricDevice,
    ListenButton,
    MeterWidget,
    MicButton,
    VerticalText,
)

# 状态文案：val（大字）/ hint（说明）/ cap（装置读数）
STATE_TEXT: dict[str, tuple[str, str, str]] = {
    "idle": ("待命中", "按 Ctrl+Alt+Space 说话，或直接输入指令", "01 待机"),
    "listening": ("聆听中", "正在听你说话，说完一句它自己停下", "02 聆听"),
    "thinking": ("思考中", "要动手的事，交给本机 opencode", "04 思考"),
    "acting": ("执行中", "opencode 按步骤执行，HUD 同步进度", "05 执行"),
    "speaking": ("播报中", "MiMo TTS 边收边播，Esc 可打断", "06 播报"),
    "done": ("完成", "结果已写入 data/history.jsonl", "07 完成"),
    "error": ("出错了", "查看 HUD 或下方记录里的错误信息", "08 出错"),
}
ACTIVE_STATES = ("listening", "thinking", "acting", "speaking")


def _lab(text: str, px: int = 13, weight: int = 400, family: str = T.SANS,
         color: str = T.INK, wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, family))
    lb.setStyleSheet(f"color: {color}; background: transparent;")
    if wrap:
        lb.setWordWrap(True)
    return lb


class ConversationItem(QFrame):
    """左侧会话列表项：点击切换；hover/选中时显示「改名 / 删除」。"""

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
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 9, 4, 9)
        h.setSpacing(0)
        v = QVBoxLayout()
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(3)
        title = QLabel()
        fm = QFontMetrics(T.qfont(14, 600, T.SANS))
        title.setText(fm.elidedText(conv.title, Qt.ElideRight, 206))
        title.setFont(T.qfont(14, 600, T.SANS))
        title.setStyleSheet(f"color: {T.INK}; background: transparent;")
        v.addWidget(title)
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(4)
        dt = datetime.datetime.fromtimestamp(conv.updated_at)
        stamp = dt.strftime("%H:%M") if dt.date() == datetime.date.today() else dt.strftime("%m-%d %H:%M")
        meta = _lab(f"{stamp} / {conv.count} 轮", 12, 400, T.MONO, T.MUTED)
        meta.setFixedHeight(18)
        meta_row.addWidget(meta, 0, Qt.AlignVCenter)
        meta_row.addStretch(1)
        self._rename_btn = QPushButton("改名")
        self._delete_btn = QPushButton("删除")
        for b, sig, hover_color in (
            (self._rename_btn, self.renameRequested, T.INK),
            (self._delete_btn, self.deleteRequested, T.RED_DEEP),
        ):
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(18)
            b.setStyleSheet(
                f"QPushButton {{ background: transparent; border: none; color: {T.MUTED}; padding: 0 2px; "
                f"font-family: '{T.SANS}'; font-size: 12px; }}"
                f"QPushButton:hover {{ color: {hover_color}; }}"
            )
            b.clicked.connect(lambda _=False, cid=conv.id, s=sig: s.emit(cid))
            meta_row.addWidget(b, 0, Qt.AlignVCenter)
        v.addLayout(meta_row)
        h.addLayout(v, 1)
        self._apply_style()

    def _apply_style(self) -> None:
        if self._active:
            self.setStyleSheet(
                f"QFrame#ConvItem {{ background: {T.PAPER_2}; border: none; border-left: 3px solid {T.RED}; "
                f"border-bottom: 1px solid {T.LINE}; }}"
            )
        elif self._hover:
            self.setStyleSheet(
                f"QFrame#ConvItem {{ background: {T.PAPER_2}; border: none; border-left: 3px solid transparent; "
                f"border-bottom: 1px solid {T.LINE_2}; }}"
            )
        else:
            self.setStyleSheet(
                f"QFrame#ConvItem {{ background: transparent; border: none; border-left: 3px solid transparent; "
                f"border-bottom: 1px solid {T.LINE_2}; }}"
            )
        show_actions = self._active or self._hover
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


class ChatPage(QWidget):
    submitted = Signal(str)
    listenRequested = Signal()
    stopRequested = Signal()
    conversationSelected = Signal(str)
    newConversationRequested = Signal()
    retractRequested = Signal(str, float)
    reassignRequested = Signal(str, float)

    def __init__(self, history: HistoryStore, parent=None):
        super().__init__(parent)
        self.setObjectName("ChatPage")
        self.setAutoFillBackground(True)
        self._history = history
        self._state = "idle"
        self._st: dict[str, tuple[str, str]] = {}
        self._active_thread_id: str | None = None
        self._conv_convs: list[Conversation] = []
        self._reassign_btns: list[QPushButton] = []

        # ══ 首屏：海报式 hero ══
        hero = QWidget()
        hero.setObjectName("ChatHero")
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(44, 16, 44, 10)
        hl.setSpacing(42)
        hl.setAlignment(Qt.AlignTop)

        # 左：几何装置 + 电平条 + 说明
        artwrap = QWidget()
        artwrap.setFixedWidth(330)
        av = QVBoxLayout(artwrap)
        av.setContentsMargins(0, 0, 0, 0)
        av.setSpacing(0)
        self.device = GeometricDevice()
        self.device.setFixedSize(330, 330)
        av.addWidget(self.device)

        art_foot = QWidget()
        art_foot.setFixedHeight(42)
        af = QHBoxLayout(art_foot)
        af.setContentsMargins(0, 0, 0, 0)
        af.setSpacing(18)
        self.meter = MeterWidget()
        af.addWidget(self.meter, 0, Qt.AlignBottom)

        caption = QFrame()
        caption.setObjectName("ArtCaption")
        caption.setFixedHeight(32)
        caption.setStyleSheet(
            f"QFrame#ArtCaption {{ background: transparent; border: none; border-bottom: 1px solid {T.INK}; }}"
        )
        cap = QHBoxLayout(caption)
        cap.setContentsMargins(0, 0, 0, 5)
        cap.setSpacing(8)
        self._cap_code = _lab("SOUND FIELD", 12, 400, T.MONO, T.MUTED)
        self._cap_state = _lab(STATE_TEXT["idle"][2], 12, 400, T.SANS, T.MUTED)
        cap.addWidget(self._cap_code, 0, Qt.AlignBottom | Qt.AlignLeft)
        cap.addStretch(1)
        cap.addWidget(self._cap_state, 0, Qt.AlignBottom | Qt.AlignRight)
        af.addWidget(caption, 1, Qt.AlignBottom)

        dot_wrap = QWidget()
        dot_wrap.setFixedWidth(12)
        dv = QVBoxLayout(dot_wrap)
        dv.setContentsMargins(0, 0, 0, 4)
        dv.setSpacing(0)
        dot = QLabel()
        dot.setFixedSize(12, 12)
        dot.setStyleSheet(f"background: {T.RED}; border-radius: 6px;")
        dv.addWidget(dot, 0, Qt.AlignBottom)
        af.addWidget(dot_wrap, 0, Qt.AlignBottom)
        av.addWidget(art_foot)
        hl.addWidget(artwrap, 0, Qt.AlignTop)

        # 右：竖排标题 + 信息列
        hero_right = QWidget()
        hr = QHBoxLayout(hero_right)
        hr.setContentsMargins(0, 4, 0, 0)
        hr.setSpacing(40)
        hr.setAlignment(Qt.AlignTop)

        title_col = QWidget()
        tc = QHBoxLayout(title_col)
        tc.setContentsMargins(0, 0, 0, 0)
        tc.setSpacing(10)
        tc.setAlignment(Qt.AlignTop)
        self._vtitle = VerticalText("桌面声场", px=68, weight=900, family=T.SERIF_BLACK,
                                   color=T.INK, spacing=1.10, tracking=0.05)
        self._vsub = VerticalText("VOICE&WORK / 桌面语音助手", px=12, weight=400, family=T.MONO,
                                  color=T.MUTED, spacing=1.0, tracking=0.22)
        tc.addWidget(self._vtitle, 0, Qt.AlignTop)
        tc.addWidget(self._vsub, 0, Qt.AlignTop)
        hr.addWidget(title_col, 0, Qt.AlignTop)

        info_col = QWidget()
        info_col.setMaximumWidth(640)
        ic = QVBoxLayout(info_col)
        ic.setContentsMargins(0, 4, 0, 0)
        ic.setSpacing(0)

        def info_row(label: str) -> tuple[QLabel, QVBoxLayout, QWidget]:
            row = QFrame()
            row.setObjectName("InfoRow")
            row.setStyleSheet(
                f"QFrame#InfoRow {{ background: transparent; border: none; border-bottom: 1px solid {T.LINE}; }}"
            )
            rh = QHBoxLayout(row)
            rh.setContentsMargins(0, 7, 0, 7)
            rh.setSpacing(8)
            rh.setAlignment(Qt.AlignTop)
            lb = _lab(label, 13, 700, T.SERIF, T.RED_DEEP)
            lb.setFixedWidth(76)
            lb.setStyleSheet(f"color: {T.RED_DEEP}; background: transparent;")
            lb.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            content = QWidget()
            cl = QVBoxLayout(content)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(3)
            rh.addWidget(lb, 0, Qt.AlignTop)
            rh.addWidget(content, 1)
            return row, cl, row

        # 状态
        row, cl, w = info_row("状态")
        cl.setContentsMargins(0, -2, 0, 0)
        self._val_state = _lab("待命中", 24, 700, T.SERIF_BLACK, T.INK)
        self._hint_state = _lab(STATE_TEXT["idle"][1], 14, 400, T.SANS, T.MUTED, wrap=True)
        cl.addWidget(self._val_state)
        cl.addWidget(self._hint_state)
        w.layout().setContentsMargins(0, 0, 0, 8)
        ic.addWidget(w)

        # 会话
        row2, cl2, w2 = info_row("会话")
        self._val_session = _lab("（暂无）", 15, 400, T.MONO, T.INK)
        cl2.addWidget(self._val_session)
        ic.addWidget(w2)

        # 工具
        row3, cl3, w3 = info_row("工具")
        self._val_tools = _lab("未调用工具", 15, 600, T.SANS, T.INK)
        self._sub_tools = _lab("闲聊 / 不调用工具", 14, 400, T.SANS, T.MUTED, wrap=True)
        cl3.addWidget(self._val_tools)
        cl3.addWidget(self._sub_tools)
        ic.addWidget(w3)

        # 模型
        row4, cl4, w4 = info_row("模型")
        self._val_model = _lab("等待探测", 15, 600, T.SANS, T.INK)
        self._sub_model = _lab(self._default_model_sub(), 14, 400, T.SANS, T.MUTED, wrap=True)
        cl4.addWidget(self._val_model)
        cl4.addWidget(self._sub_model)
        ic.addWidget(w4)
        ic.addStretch(1)

        # 动作区：开始聆听 + 快捷键提示
        actions = QWidget()
        al = QHBoxLayout(actions)
        al.setContentsMargins(0, 12, 0, 0)
        al.setSpacing(20)
        al.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        self._listen_btn = ListenButton()
        self._listen_btn.clicked.connect(self._on_listen_clicked)
        al.addWidget(self._listen_btn, 0, Qt.AlignVCenter)

        note = QWidget()
        nl = QVBoxLayout(note)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(4)
        line1 = QWidget()
        l1 = QHBoxLayout(line1)
        l1.setContentsMargins(0, 0, 0, 0)
        l1.setSpacing(6)
        keycap = QLabel("Ctrl + Alt + Space")
        keycap.setFont(T.qfont(12, 400, T.MONO))
        keycap.setStyleSheet(
            f"color: {T.INK}; border: 1px solid {T.LINE}; padding: 1px 6px; background: transparent;"
        )
        l1.addWidget(keycap, 0, Qt.AlignVCenter)
        l1.addWidget(_lab("唤起听写", 13, 400, T.SANS, T.MUTED), 0, Qt.AlignVCenter)
        l1.addStretch(1)
        nl.addWidget(line1)
        nl.addWidget(_lab("说完一句自动停下；Esc 打断播报", 13, 400, T.SANS, T.MUTED))
        al.addWidget(note, 0, Qt.AlignVCenter)
        ic.addWidget(actions)
        hr.addWidget(info_col, 1, Qt.AlignTop)
        hl.addWidget(hero_right, 1, Qt.AlignTop)

        # ══ 会话记录：左侧会话列表 + 右侧对话流 ══
        records = QWidget()
        rl = QHBoxLayout(records)
        rl.setContentsMargins(44, 0, 44, 0)
        rl.setSpacing(26)

        # 左：会话侧栏
        side = QFrame()
        side.setObjectName("ConvSide")
        side.setFixedWidth(250)
        side.setStyleSheet(
            f"QFrame#ConvSide {{ background: transparent; border: none; "
            f"border-top: 1px solid {T.INK}; border-right: 1px solid {T.LINE}; }}"
        )
        sl = QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 18, 0)
        sl.setSpacing(10)

        sh = QHBoxLayout()
        sh.setContentsMargins(0, 12, 0, 0)
        sh.setSpacing(8)
        sh.addWidget(_lab("历史会话", 14, 700, T.SERIF, T.RED_DEEP), 0, Qt.AlignVCenter)
        self._conv_count = _lab("共 0 个", 12, 400, T.MONO, T.MUTED)
        sh.addWidget(self._conv_count, 0, Qt.AlignVCenter)
        sh.addStretch(1)
        sl.addLayout(sh)

        self._new_chat_btn = QPushButton("新对话")
        self._new_chat_btn.setObjectName("NewChatButton")
        self._new_chat_btn.setCursor(Qt.PointingHandCursor)
        self._new_chat_btn.setFixedHeight(38)
        self._new_chat_btn.setStyleSheet(
            f"QPushButton#NewChatButton {{ background: {T.INK}; color: {T.PAPER}; border: none; "
            f"padding: 0 14px; font-family: '{T.SANS}'; font-size: 14px; font-weight: 600; }}"
            f"QPushButton#NewChatButton:hover {{ background: {T.RED_DEEP}; }}"
        )
        self._new_chat_btn.clicked.connect(self._on_new_conversation)
        sl.addWidget(self._new_chat_btn)

        self._search = QLineEdit()
        self._search.setObjectName("ConvSearch")
        self._search.setPlaceholderText("搜索会话…")
        self._search.setFixedHeight(34)
        self._search.setStyleSheet(
            f"QLineEdit#ConvSearch {{ background: transparent; border: none; "
            f"border-bottom: 1px solid {T.INK_2}; border-radius: 0; padding: 0 2px; "
            f"color: {T.INK}; font-family: '{T.SANS}'; font-size: 13px; }}"
            f"QLineEdit#ConvSearch:focus {{ border-bottom: 1px solid {T.INK}; }}"
        )
        spal = self._search.palette()
        spal.setColor(QPalette.PlaceholderText, QColor(T.MUTED))
        spal.setColor(QPalette.Text, QColor(T.INK))
        self._search.setPalette(spal)
        self._search.textChanged.connect(self._on_search_changed)
        sl.addWidget(self._search)

        self._conv_scroll = QScrollArea()
        self._conv_scroll.setObjectName("ConvScroll")
        self._conv_scroll.setWidgetResizable(True)
        self._conv_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._conv_scroll.setFrameShape(QFrame.NoFrame)
        self._conv_scroll.setStyleSheet(
            f"QScrollArea#ConvScroll {{ background: {T.PAPER}; border: none; }}"
            f"QScrollBar:vertical {{ width: 6px; background: transparent; border: none; }}"
            f"QScrollBar::handle:vertical {{ background: {T.LINE}; min-height: 24px; border-radius: 0; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}"
        )
        self._conv_host = QWidget()
        self._conv_host.setStyleSheet(f"background: {T.PAPER};")
        self._conv_lay = QVBoxLayout(self._conv_host)
        self._conv_lay.setContentsMargins(0, 0, 4, 0)
        self._conv_lay.setSpacing(0)
        self._conv_lay.addStretch(1)
        self._conv_scroll.setWidget(self._conv_host)
        sl.addWidget(self._conv_scroll, 1)
        rl.addWidget(side, 0)

        # 右：当前会话
        main_pane = QWidget()
        mpl = QVBoxLayout(main_pane)
        mpl.setContentsMargins(0, 0, 0, 0)
        mpl.setSpacing(0)

        conv_head = QFrame()
        conv_head.setObjectName("ConvHead")
        conv_head.setFixedHeight(46)
        conv_head.setStyleSheet(
            f"QFrame#ConvHead {{ background: transparent; border: none; "
            f"border-top: 1px solid {T.INK}; border-bottom: 1px solid {T.LINE}; }}"
        )
        ch = QHBoxLayout(conv_head)
        ch.setContentsMargins(0, 0, 0, 0)
        ch.setSpacing(12)
        self._conv_title = _lab("新对话", 17, 700, T.SERIF, T.INK)
        self._conv_title.setContentsMargins(0, 0, 0, 6)
        ch.addWidget(self._conv_title, 0, Qt.AlignBottom)
        ch.addStretch(1)
        self._conv_meta = _lab("尚未发送消息", 12, 400, T.MONO, T.MUTED)
        self._conv_meta.setContentsMargins(0, 0, 0, 6)
        ch.addWidget(self._conv_meta, 0, Qt.AlignBottom)
        mpl.addWidget(conv_head)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("MsgScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setStyleSheet(
            f"QScrollArea#MsgScroll {{ background: {T.PAPER}; border: none; }}"
            f"QScrollBar:vertical {{ width: 8px; background: transparent; border: none; }}"
            f"QScrollBar::handle:vertical {{ background: {T.LINE}; min-height: 24px; border-radius: 0; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}"
        )
        self._list_host = QWidget()
        self._list_host.setStyleSheet(f"background: {T.PAPER};")
        self._list_lay = QVBoxLayout(self._list_host)
        self._list_lay.setContentsMargins(0, 6, 4, 0)
        self._list_lay.setSpacing(0)
        self._list_lay.addStretch(1)
        self._scroll.setWidget(self._list_host)
        mpl.addWidget(self._scroll, 1)
        rl.addWidget(main_pane, 1)

        # ══ 底部输入条 ══
        composer = QFrame()
        composer.setObjectName("Composer")
        composer.setFixedHeight(74)
        composer.setStyleSheet(
            f"QFrame#Composer {{ background: {T.PAPER}; border: none; border-top: 1px solid {T.INK}; }}"
        )
        cb = QHBoxLayout(composer)
        cb.setContentsMargins(44, 0, 44, 0)
        cb.setSpacing(14)
        self._mic = MicButton()
        self._mic.setToolTip("开始聆听（Ctrl+Alt+Space）")
        self._mic.clicked.connect(self._on_listen_clicked)
        cb.addWidget(self._mic, 0, Qt.AlignVCenter)
        cb.addWidget(_lab("指令", 13, 700, T.SERIF, T.RED_DEEP), 0, Qt.AlignVCenter)

        self._input = QLineEdit()
        self._input.setObjectName("ChatInput")
        self._input.setPlaceholderText("输入指令，或按 Ctrl+Alt+Space 说话…")
        self._input.setFixedHeight(44)
        self._input.setStyleSheet(
            f"QLineEdit#ChatInput {{ background: transparent; border: none; color: {T.INK}; "
            f"font-family: '{T.SANS}'; font-size: 16px; padding: 0 2px; }}"
            f"QLineEdit#ChatInput:focus {{ border: none; }}"
        )
        pal = self._input.palette()
        pal.setColor(QPalette.PlaceholderText, QColor(T.MUTED))
        pal.setColor(QPalette.Text, QColor(T.INK))
        self._input.setPalette(pal)
        self._input.returnPressed.connect(self._on_submit)
        cb.addWidget(self._input, 1)
        self._send = QPushButton("发送")
        self._send.setObjectName("SendButton")
        self._send.setCursor(Qt.PointingHandCursor)
        self._send.setFixedHeight(44)
        self._send.setMinimumWidth(104)
        self._send.setStyleSheet(
            f"QPushButton#SendButton {{ background: {T.INK}; color: {T.PAPER}; border: none; "
            f"padding: 0 28px; font-family: '{T.SANS}'; font-size: 14px; font-weight: 600; }}"
            f"QPushButton#SendButton:hover {{ background: {T.RED_DEEP}; }}"
        )
        self._send.clicked.connect(self._on_submit)
        cb.addWidget(self._send, 0, Qt.AlignVCenter)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(hero, 0)
        root.addWidget(records, 1)
        root.addWidget(composer, 0)

        self.reload()

    # ── 状态 ────────────────────────────────────────────────────
    def _default_model_sub(self) -> str:
        wd = self._workdir()
        return f"opencode 等待探测 / 热键 等待探测 / 工作目录 {wd}"

    @staticmethod
    def _workdir() -> str:
        try:
            return str(sio.get_path(sio.load_yaml_raw(), "opencode.workdir", "") or "—")
        except Exception:
            return "—"

    def set_device_state(self, state: str, detail: str = "") -> None:
        st = state if state in STATE_TEXT else "idle"
        self._state = st
        self.device.set_state(st)
        self.meter.set_state(st)
        val, hint, cap = STATE_TEXT[st]
        if st == "error" and detail:
            hint = detail[:80]
        self._val_state.setText(val)
        self._hint_state.setText(hint)
        self._cap_state.setText(cap)
        active = st in ACTIVE_STATES
        self._listen_btn.set_stop(active)
        self._mic.set_active(active)
        for b in self._reassign_btns:
            try:
                b.setEnabled(not active)
            except Exception:
                pass

    def set_state(self, state: str) -> None:
        self.set_device_state(state)

    def _on_listen_clicked(self) -> None:
        if self._state in ACTIVE_STATES:
            self.stopRequested.emit()
        else:
            self.listenRequested.emit()

    # ── 状态信息（模型 / 热键 / opencode）──────────────────────
    def set_status(self, *, opencode: tuple[str, str] | None = None,
                   hotkey: tuple[str, str] | None = None,
                   models: tuple[str, str] | None = None) -> None:
        if opencode:
            self._st["opencode"] = opencode
        if hotkey:
            self._st["hotkey"] = hotkey
        if models:
            self._st["models"] = models
        self._render_model()

    def _render_model(self) -> None:
        md = self._st.get("models")
        if md:
            txt = md[1].replace("/", " / ")
            self._val_model.setText(f"{txt} 已配置")
        oc = self._st.get("opencode")
        hk = self._st.get("hotkey")
        parts = []
        parts.append(f"opencode {oc[1]}" if oc else "opencode 等待探测")
        parts.append(f"热键 {hk[1]}" if hk else "热键 等待探测")
        parts.append(f"工作目录 {self._workdir()}")
        self._sub_model.setText(" / ".join(parts))

    # ── 会话列表 ────────────────────────────────────────────────
    @staticmethod
    def _fmt_time(ts: float) -> str:
        dt = datetime.datetime.fromtimestamp(ts)
        return dt.strftime("%H:%M") if dt.date() == datetime.date.today() else dt.strftime("%m-%d %H:%M")

    def _clear_conv_list(self) -> None:
        while self._conv_lay.count() > 1:  # 保留末尾 stretch
            it = self._conv_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _refresh_conversations(self) -> None:
        query = self._search.text().strip()
        convs = self._history.conversations(query)
        self._conv_convs = convs
        total = len(self._history.conversations("")) if query else len(convs)
        self._conv_count.setText(f"匹配 {len(convs)} 个" if query else f"共 {total} 个")
        self._clear_conv_list()
        if not convs:
            tip = "没有匹配的会话" if query else "还没有历史会话，发送第一条消息开始"
            lb = _lab(tip, 12, 400, T.SANS, T.MUTED, wrap=True)
            lb.setContentsMargins(2, 14, 2, 14)
            self._conv_lay.insertWidget(self._conv_lay.count() - 1, lb)
            return
        for c in convs:
            item = ConversationItem(c, active=(c.id == self._active_thread_id))
            item.clicked.connect(self._on_conversation_clicked)
            item.renameRequested.connect(self._on_rename_conversation)
            item.deleteRequested.connect(self._on_delete_conversation)
            self._conv_lay.insertWidget(self._conv_lay.count() - 1, item)

    def _on_search_changed(self, _text: str = "") -> None:
        self._refresh_conversations()

    def _conversation_by_id(self, cid: str) -> Conversation | None:
        for c in self._conv_convs:
            if c.id == cid:
                return c
        for c in self._history.conversations(""):
            if c.id == cid:
                return c
        return None

    def _on_conversation_clicked(self, cid: str) -> None:
        if not cid or cid == self._active_thread_id:
            return
        self._active_thread_id = cid
        self._refresh_conversations()
        self._render_active()
        self.conversationSelected.emit(cid)

    def _on_new_conversation(self) -> None:
        self._active_thread_id = None
        self._refresh_conversations()
        self._render_new()
        self.newConversationRequested.emit()

    def _on_rename_conversation(self, cid: str) -> None:
        conv = self._conversation_by_id(cid)
        default = conv.title if conv else ""
        title = dialogs.ask_text(self.window(), "重命名会话", "输入新的会话标题", default)
        if title is None:
            return
        self._history.rename_conversation(cid, title)
        self._refresh_conversations()
        if cid == self._active_thread_id:
            conv = self._conversation_by_id(cid)
            if conv is not None:
                self._conv_title.setText(conv.title)

    def _on_delete_conversation(self, cid: str) -> None:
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
        self._history.delete_conversation(cid)
        if cid == self._active_thread_id:
            self._active_thread_id = None
            self._refresh_conversations()
            self._render_new()
            self.newConversationRequested.emit()
        else:
            self._refresh_conversations()

    # ── 对话流渲染 ──────────────────────────────────────────────
    def _clear_messages(self) -> None:
        self._reassign_btns = []
        while self._list_lay.count() > 1:  # 保留末尾 stretch
            it = self._list_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _scroll_bottom(self) -> None:
        self._scroll.verticalScrollBar().setValue(self._scroll.verticalScrollBar().maximum())
        QTimer.singleShot(0, lambda: self._scroll.verticalScrollBar().setValue(
            self._scroll.verticalScrollBar().maximum()))

    @staticmethod
    def _selectable(text: str, px: int, weight: int, family: str, color: str) -> QLabel:
        lb = _lab(text, px, weight, family, color, wrap=True)
        lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lb.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        return lb

    def _add_new_empty(self) -> None:
        item = QWidget()
        v = QVBoxLayout(item)
        v.setContentsMargins(0, 34, 0, 0)
        v.setSpacing(0)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        sq = QLabel()
        sq.setFixedSize(14, 14)
        sq.setStyleSheet(f"background: transparent; border: 2px solid {T.INK};")
        row.addWidget(sq, 0, Qt.AlignTop)
        tx = QVBoxLayout()
        tx.setContentsMargins(0, 0, 0, 0)
        tx.setSpacing(6)
        tx.addWidget(_lab("开始一段新对话", 24, 700, T.SERIF, T.INK))
        hint = _lab("按 Ctrl+Alt+Space 说话，或在下方输入指令；之前的会话在左侧列表，可随时点开继续。",
                    13, 400, T.SANS, T.MUTED, wrap=True)
        hint.setMaximumWidth(620)
        tx.addWidget(hint)
        row.addLayout(tx, 1)
        row.addStretch(1)
        v.addLayout(row)
        self._list_lay.insertWidget(self._list_lay.count() - 1, item)

    def _add_turn(self, e: HistoryEntry) -> None:
        turn = QWidget()
        tv = QVBoxLayout(turn)
        tv.setContentsMargins(0, 4, 0, 18)
        tv.setSpacing(10)

        # 用户消息：右侧浅纸块
        user_row = QWidget()
        uh = QHBoxLayout(user_row)
        uh.setContentsMargins(0, 0, 0, 0)
        uh.setSpacing(0)
        uh.addStretch(1)
        bubble = QFrame()
        bubble.setObjectName("UserBubble")
        bubble.setStyleSheet(f"QFrame#UserBubble {{ background: {T.PAPER_2}; border: 1px solid {T.LINE}; }}")
        bubble.setMaximumWidth(680)
        bv = QVBoxLayout(bubble)
        bv.setContentsMargins(12, 9, 12, 11)
        bv.setSpacing(4)
        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(8)
        hdr.addWidget(_lab(f"你 / {self._fmt_time(e.ts)}", 12, 600, T.SANS, T.RED_DEEP))
        hdr.addStretch(1)
        rbtn = QPushButton("回撤")
        rbtn.setCursor(Qt.PointingHandCursor)
        rbtn.setFixedHeight(22)
        rbtn.setToolTip("回撤此条及之后的消息，并放回输入框")
        rbtn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {T.MUTED}; border: 1px solid {T.LINE}; "
            f"padding: 0 8px; font-family: '{T.SANS}'; font-size: 11px; }}"
            f"QPushButton:hover {{ background: {T.PAPER}; color: {T.RED_DEEP}; border-color: {T.RED_DEEP}; }}"
        )
        tid = e.thread_key()
        ets = float(e.ts)
        rbtn.clicked.connect(lambda _=False, t=tid, s=ets: self.retractRequested.emit(t, s))
        hdr.addWidget(rbtn, 0, Qt.AlignVCenter)
        bv.addLayout(hdr)
        ub = self._selectable(e.user.strip() or "（空消息）", 15, 400, T.SANS, T.INK)
        ub.setMaximumWidth(640)
        bv.addWidget(ub)
        uh.addWidget(bubble, 0, Qt.AlignRight | Qt.AlignTop)
        tv.addWidget(user_row)

        # voicework 回复：左侧正文 + 工具时间线
        reply = QWidget()
        rv = QVBoxLayout(reply)
        rv.setContentsMargins(2, 0, 0, 0)
        rv.setSpacing(5)
        who = QHBoxLayout()
        who.setContentsMargins(0, 0, 0, 0)
        who.setSpacing(7)
        ysq = QLabel()
        ysq.setFixedSize(8, 8)
        ysq.setStyleSheet(f"background: {T.YELLOW}; border: none;")
        who.addWidget(ysq, 0, Qt.AlignVCenter)
        who.addWidget(_lab("voice&work", 13, 700, T.SERIF, T.RED_DEEP), 0, Qt.AlignVCenter)
        who.addWidget(_lab(self._fmt_time(e.ts), 12, 400, T.MONO, T.MUTED), 0, Qt.AlignVCenter)
        who.addStretch(1)
        # 未调用工具的回答 → 提供「交给 Agent 重做」改派入口（走本机 opencode）
        if not e.tools and e.user.strip():
            rebtn = QPushButton("交给 Agent 重做")
            rebtn.setCursor(Qt.PointingHandCursor)
            rebtn.setFixedHeight(22)
            rebtn.setToolTip("这句话交给本机 opencode 重新处理（需要 opencode 在线）")
            rebtn.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {T.RED_DEEP}; border: 1px solid {T.LINE}; "
                f"padding: 0 8px; font-family: '{T.SANS}'; font-size: 11px; }}"
                f"QPushButton:hover {{ background: {T.PAPER_2}; border-color: {T.RED_DEEP}; }}"
                f"QPushButton:disabled {{ color: {T.MUTED}; border-color: {T.LINE_2}; }}"
            )
            rebtn.clicked.connect(lambda _=False, t=tid, s=ets: self.reassignRequested.emit(t, s))
            rebtn.setEnabled(self._state not in ACTIVE_STATES)
            self._reassign_btns.append(rebtn)
            who.addWidget(rebtn, 0, Qt.AlignVCenter)
        rv.addLayout(who)

        if e.assistant.strip():
            body = self._selectable(e.assistant.strip(), 15, 400, T.SANS, T.INK)
            body.setMaximumWidth(760)
            rv.addWidget(body)
        elif not e.error:
            rv.addWidget(_lab("（没有回复内容）", 14, 400, T.SANS, T.MUTED))
        if e.error:
            err = self._selectable(f"错误 / {e.error.strip()}", 13, 400, T.SANS, T.RED_DEEP)
            err.setMaximumWidth(760)
            rv.addWidget(err)
        if e.tools:
            tools_w = QWidget()
            tw = QVBoxLayout(tools_w)
            tw.setContentsMargins(0, 2, 0, 0)
            tw.setSpacing(4)
            for t in e.tools:
                ok = t.get("ok")
                mark_txt = "✓" if ok is True else ("✗" if ok is False else "—")
                color = T.BLUE_DEEP if ok is True else (T.RED_DEEP if ok is False else T.MUTED)
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(8)
                mk = _lab(mark_txt, 12, 700, T.MONO, color)
                mk.setFixedWidth(14)
                mk.setAlignment(Qt.AlignTop | Qt.AlignLeft)
                tx = self._selectable(str(t.get("text", "")).strip() or "—", 12, 400, T.MONO, T.MUTED)
                tx.setMaximumWidth(720)
                row.addWidget(mk, 0, Qt.AlignTop)
                row.addWidget(tx, 1)
                tw.addLayout(row)
            rv.addWidget(tools_w)
        tv.addWidget(reply)
        self._list_lay.insertWidget(self._list_lay.count() - 1, turn)

    def _render_new(self) -> None:
        self._conv_title.setText("新对话")
        self._conv_meta.setText("尚未发送消息")
        self._clear_messages()
        self._add_new_empty()
        self._update_info([])
        self._scroll.verticalScrollBar().setValue(0)

    def _render_active(self, preserve_scroll: bool = False,
                       extra_entry: HistoryEntry | None = None) -> None:
        cid = self._active_thread_id
        entries = self._history.messages(cid) if cid else []
        if extra_entry is not None and not any(abs(x.ts - extra_entry.ts) < 1e-6 for x in entries):
            entries = sorted(entries + [extra_entry], key=lambda x: x.ts)
        conv = self._conversation_by_id(cid) if cid else None
        self._conv_title.setText(conv.title if conv else "新对话")
        if entries:
            self._conv_meta.setText(f"{len(entries)} 轮 / {self._fmt_time(entries[-1].ts)}")
        else:
            self._conv_meta.setText("尚未发送消息")
        self._clear_messages()
        if not entries:
            self._add_new_empty()
        else:
            for e in entries:
                self._add_turn(e)
        self._update_info(entries)
        if not preserve_scroll:
            self._scroll_bottom()

    def restore_after_retract(self, thread_id: str, remaining: bool, text: str) -> None:
        """回撤成功后刷新对话页并把被回撤的文本放回输入框（不自动发送）。"""
        if remaining and thread_id:
            self._active_thread_id = thread_id
            self._refresh_conversations()
            self._render_active()
        else:
            self._active_thread_id = None
            self._refresh_conversations()
            self._render_new()
        if text:
            self._input.setText(text)
            self._input.setFocus()
            self._input.setCursorPosition(len(text))

    def reload(self) -> None:
        self._refresh_conversations()
        if self._active_thread_id:
            if self._history.messages(self._active_thread_id):
                self._render_active()
            else:
                self._active_thread_id = None
                self._refresh_conversations()
                self._render_new()
        else:
            self._render_new()

    def _update_info(self, entries: list[HistoryEntry]) -> None:
        if not entries:
            self._val_session.setText("（暂无）")
            self._val_tools.setText("未调用工具")
            self._sub_tools.setText("闲聊 / 不调用工具")
            return
        session = next((e.session_id.strip() for e in reversed(entries) if e.session_id.strip()), "")
        self._val_session.setText(session or "（暂无）")
        tools_entry = next((e for e in reversed(entries) if e.tools), None)
        tools = tools_entry.tools if tools_entry else []
        if tools:
            done = sum(1 for t in tools if t.get("ok") is True)
            self._val_tools.setText(f"{done} 项已完成" if done == len(tools) else f"{done} / {len(tools)} 项已完成")
            parts = []
            for t in tools[:4]:
                ok = t.get("ok")
                mark = "✓" if ok is True else ("✗" if ok is False else "—")
                parts.append(f"{str(t.get('text', '')).strip()} {mark}")
            self._sub_tools.setText(" / ".join(parts))
        else:
            self._val_tools.setText("未调用工具")
            self._sub_tools.setText("闲聊 / 不调用工具")

    def append_live(self, entry: dict[str, Any]) -> None:
        e = HistoryEntry.from_dict(entry)
        cid = e.thread_key()
        if self._active_thread_id is None:
            self._active_thread_id = cid
            self._refresh_conversations()
            self._render_active(extra_entry=e)
        elif cid == self._active_thread_id:
            self._refresh_conversations()
            self._render_active(extra_entry=e)
        else:
            self._refresh_conversations()

    def _on_submit(self) -> None:
        text = self._input.text().strip()
        if not text:
            return
        self._input.clear()
        self.submitted.emit(text)
