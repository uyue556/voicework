"""对话页（Codex 风格）：欢迎页 + 会话流 + 悬浮输入框。

- 首页：居中标题「今天要我做点什么？」+ 圆角输入卡片 + 建议词条；
- 会话：用户气泡右对齐，助手正文 + 可折叠工具卡片 + 元信息操作行（复制 / 交给 Agent 重做）；
- 会话列表已移到主窗口左侧栏（``ui/sidebar.py``），本页只负责当前会话的展示与输入。
"""
from __future__ import annotations

import datetime
from typing import Any

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..chat_prefs import (
    CAPTION_AGENT_TAGS,
    DEFAULT_AGENT,
    ROUTE_AGENT,
    ROUTE_AUTO,
    ROUTE_CAPTIONS,
    ROUTE_CHIP_LABELS,
    ROUTE_MENU,
    ROUTE_MODES,
    ROUTE_TOOLTIPS,
    normalize_route,
)
from ..history import HistoryEntry, HistoryStore
from . import theme as T
from .f_widgets import (
    ChipButton,
    IconButton,
    SendButton,
    icon_label,
    icon_pixmap,
)

# 状态提示文案（首页副标题会随语音状态变化）
STATE_HINT: dict[str, str] = {
    "idle": "说一句话，或直接输入。需要工具和实时信息的事交给 Agent，其余直接回答。",
    "listening": "正在聆听… 说完一句自动停下，按 Esc 可立即停止。",
    "thinking": "正在理解你的意思…",
    "acting": "Agent 正在执行，过程会显示在对话里，Esc 可中止。",
    "speaking": "正在播报回复，按 Esc 可打断。",
    "done": "完成。",
    "error": "出错了，查看对话里的错误信息。",
}
ACTIVE_STATES = ("listening", "thinking", "acting", "speaking")

_SUGGESTIONS = [
    ("整理桌面文件", "帮我整理一下桌面，把图片和文档分开放"),
    ("今天珠海的天气怎么样？", "今天珠海的天气怎么样？"),
    ("打开记事本输入一行字", "打开记事本，输入 hello 123"),
    ("把设置页改成立即保存", "把设置页的开关改成立即保存"),
]


def _lab(text: str, px: int = 13, weight: int = 400, family: str = T.SANS,
         color: str = "TEXT", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, family))
    tok = T.token_of(color)
    if tok:
        T.style(lb, lambda w, tok=tok: f"color: {T.c(tok)}; background: transparent; border: none;")
    else:
        lb.setStyleSheet(f"color: {color}; background: transparent; border: none;")
    if wrap:
        lb.setWordWrap(True)
    return lb


def _fmt_time(ts: float) -> str:
    dt = datetime.datetime.fromtimestamp(ts)
    return dt.strftime("%H:%M") if dt.date() == datetime.date.today() else dt.strftime("%m-%d %H:%M")


def _selectable(text: str, px: int = 14, weight: int = 400, family: str = T.SANS,
                color: str = "TEXT") -> QLabel:
    lb = _lab(text, px, weight, family, color, wrap=True)
    lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
    lb.setAlignment(Qt.AlignTop | Qt.AlignLeft)
    lb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    return lb


# ── 工具卡片（可折叠）──────────────────────────────────────────
class ToolCard(QFrame):
    def __init__(self, tools: list[dict], parent=None):
        super().__init__(parent)
        self.setObjectName("ToolCard")
        T.style(
            self,
            lambda w: f"QFrame#ToolCard {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE}; border-radius: 12px; }}",
        )
        n = len(tools)
        ok = sum(1 for t in tools if t.get("ok") is True)
        bad = sum(1 for t in tools if t.get("ok") is False)
        self._expanded = n <= 4

        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self._head = QPushButton()
        self._head.setCursor(Qt.PointingHandCursor)
        self._head.setFocusPolicy(Qt.NoFocus)
        self._head.setFixedHeight(36)
        T.style(
            self._head,
            lambda w: (
                f"QPushButton {{ background: transparent; border: none; border-radius: 11px; text-align: left; }}"
                f"QPushButton:hover {{ background: {T.BG_SUBTLE}; }}"
            ),
        )
        hl = QHBoxLayout(self._head)
        hl.setContentsMargins(10, 0, 12, 0)
        hl.setSpacing(7)
        self._chev = icon_label("chev_dn" if self._expanded else "chev", 13, T.TEXT_3)
        hl.addWidget(self._chev, 0, Qt.AlignVCenter)
        hl.addWidget(icon_label("terminal", 15, T.TEXT_3), 0, Qt.AlignVCenter)
        title = _lab(f"执行了 {n} 项工具", 13, 500, T.SANS, T.TEXT)
        title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        hl.addWidget(title, 0, Qt.AlignVCenter)
        hl.addStretch(1)
        summary = f"{ok} 项成功" + (f" · {bad} 项失败" if bad else "")
        sl = _lab(summary, 11, 400, T.MONO, T.TEXT_3)
        sl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        hl.addWidget(sl, 0, Qt.AlignVCenter)
        self._head.clicked.connect(self._toggle)
        v.addWidget(self._head)

        self._body = QWidget()
        bl = QVBoxLayout(self._body)
        bl.setContentsMargins(0, 0, 0, 6)
        bl.setSpacing(0)
        line = QFrame()
        line.setFixedHeight(1)
        T.style(line, lambda w: f"background: {T.LINE}; border: none;")
        bl.addWidget(line)
        for t in tools:
            ok_v = t.get("ok")
            mark_txt = "✓" if ok_v is True else ("✗" if ok_v is False else "·")
            mark_color = T.OK if ok_v is True else (T.ERR if ok_v is False else T.TEXT_3)
            row = QWidget()
            rh = QHBoxLayout(row)
            rh.setContentsMargins(12, 6, 12, 2)
            rh.setSpacing(8)
            mk = _lab(mark_txt, 11.5, 600, T.MONO, mark_color)
            mk.setFixedWidth(12)
            mk.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            rh.addWidget(mk, 0, Qt.AlignTop)
            tx = _selectable(str(t.get("text", "")).strip() or "—", 12.5, 400, T.MONO, T.TEXT_2)
            rh.addWidget(tx, 1)
            bl.addWidget(row)
        self._body.setVisible(self._expanded)
        v.addWidget(self._body)
        # 换肤时同步折叠箭头的图标颜色（按当前展开状态取箭头）
        T.bind(self, lambda w: w._sync_chev())

    def _sync_chev(self) -> None:
        self._chev.setPixmap(icon_pixmap("chev_dn" if self._expanded else "chev", 13, T.TEXT_3))

    def _toggle(self) -> None:
        self._expanded = not self._expanded
        self._body.setVisible(self._expanded)
        self._sync_chev()


# ── 悬浮输入卡片 ───────────────────────────────────────────────
class Composer(QFrame):
    submitted = Signal(str)
    listenRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Composer")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        T.style(
            self,
            lambda w: f"QFrame#Composer {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; border-radius: 20px; }}",
        )
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(30)
        shadow.setOffset(0, 8)
        self._shadow = shadow
        T.bind(self, lambda w: w._shadow.setColor(QColor(0, 0, 0, 28 if T.current_mode() == "light" else 110)))
        self.setGraphicsEffect(shadow)

        v = QVBoxLayout(self)
        v.setContentsMargins(14, 8, 12, 10)
        v.setSpacing(2)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(2)
        self._proj = ChipButton("folder", "voicework", chevron=True, interactive=True, height=26, icon_size=14)
        self._proj.setToolTip("工作区：当前 Agent 任务的工作目录")
        top.addWidget(self._proj, 0, Qt.AlignVCenter)
        self._agent = ChipButton("terminal", "opencode", chevron=True, interactive=True, height=26, icon_size=14)
        self._agent.setToolTip("本会话交给哪个 Agent 工具执行（点击切换）")
        top.addWidget(self._agent, 0, Qt.AlignVCenter)
        top.addStretch(1)
        v.addLayout(top)

        self._input = QLineEdit()
        self._input.setObjectName("ChatInput")
        self._input.setPlaceholderText("输入指令，或按 Ctrl+Alt+Space 说话…")
        self._input.setFixedHeight(40)
        self._input.setFont(T.qfont(15, 400, T.SANS))
        T.style(
            self._input,
            lambda w: (
                f"QLineEdit#ChatInput {{ background: transparent; border: none; color: {T.TEXT}; "
                f"padding: 0 2px; selection-background-color: {T.ACCENT}; }}"
            ),
        )
        self._input.returnPressed.connect(self._submit)
        self._input.textChanged.connect(self._sync)
        v.addWidget(self._input)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 2, 0, 0)
        bar.setSpacing(4)
        self._route = ChipButton("route", "自动分流", chevron=True, interactive=True, height=30)
        self._route.setToolTip(ROUTE_TOOLTIPS[ROUTE_AUTO])
        bar.addWidget(self._route, 0, Qt.AlignVCenter)
        self._mic = IconButton("mic", size=30, icon_size=17, tip="开始聆听（Ctrl+Alt+Space）")
        self._mic.clicked.connect(self.listenRequested.emit)
        bar.addWidget(self._mic, 0, Qt.AlignVCenter)
        bar.addStretch(1)
        self._model = ChipButton("spark", "DeepSeek V4.1 Flash", chevron=True, interactive=True, height=30)
        self._model.setToolTip("对话模型：DeepSeek V4.1 Flash · 语音合成：MiMo")
        bar.addWidget(self._model, 0, Qt.AlignVCenter)
        self._send = SendButton()
        self._send.clicked.connect(self._submit)
        self._send.setEnabled(False)
        bar.addWidget(self._send, 0, Qt.AlignVCenter)
        v.addLayout(bar)

    def _submit(self) -> None:
        text = self._input.text().strip()
        if text:
            self.submitted.emit(text)

    def _sync(self, *_args) -> None:
        self._send.setEnabled(bool(self._input.text().strip()))

    def text(self) -> str:
        return self._input.text()

    def set_text(self, text: str) -> None:
        self._input.setText(text)

    def clear(self) -> None:
        self._input.clear()

    def set_active(self, active: bool) -> None:
        self._mic.set_icon("stop" if active else "mic")
        self._mic.setToolTip("停止（Esc）" if active else "开始聆听（Ctrl+Alt+Space）")


# ── 对话页 ────────────────────────────────────────────────────
class ChatPage(QWidget):
    submitted = Signal(str)
    listenRequested = Signal()
    stopRequested = Signal()
    conversationSelected = Signal(str)
    newConversationRequested = Signal()
    retractRequested = Signal(str, float)
    reassignRequested = Signal(str, float)
    titleChanged = Signal(str, str)
    prefsChanged = Signal(dict)
    prefsMenuOpening = Signal(str)
    modelsManageRequested = Signal()

    def __init__(self, history: HistoryStore, parent=None):
        super().__init__(parent)
        self.setObjectName("ChatPage")
        self._history = history
        self._state = "idle"
        self._st: dict[str, tuple[str, str]] = {}
        self._active_thread_id: str | None = None
        self._conv_convs: list = []
        self._reassign_btns: list[QPushButton] = []
        # 会话偏好的界面状态与候选项（由 app 通过 set_prefs / set_chat_options 注入）
        self._prefs: dict[str, str] = {
            "workspace": "", "route": ROUTE_AUTO, "agent": DEFAULT_AGENT, "chat_model": "", "agent_model": "",
        }
        self._workspace_options: list[dict[str, str]] = []
        self._agent_options: list[dict] = []
        self._chat_model_options: list[dict[str, str]] = []
        self._agent_model_options: list[dict[str, str]] = []
        self._agent_model_hint: str = ""
        self._model_picker = None
        self._model_tab = "chat"
        self._model_recent: list[str] | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._stack = QStackedWidget()

        # ── 首页 ──
        self._home = QWidget()
        T.bg(self._home, "BG")
        hv = QVBoxLayout(self._home)
        hv.setContentsMargins(32, 16, 32, 28)
        hv.setSpacing(0)
        hv.addStretch(4)
        inner = QWidget()
        inner.setMaximumWidth(720)
        inner.setStyleSheet("background: transparent;")
        il = QVBoxLayout(inner)
        il.setContentsMargins(0, 0, 0, 0)
        il.setSpacing(0)
        self._h_title = _lab("今天要我做点什么？", 28, 620, T.SANS, T.TEXT)
        self._h_title.setAlignment(Qt.AlignCenter)
        il.addWidget(self._h_title)
        self._lead = _lab(STATE_HINT["idle"], 14, 400, T.SANS, T.TEXT_2, wrap=True)
        self._lead.setAlignment(Qt.AlignCenter)
        self._lead.setContentsMargins(0, 8, 0, 0)
        il.addWidget(self._lead)
        self._home_slot = QVBoxLayout()
        self._home_slot.setContentsMargins(0, 26, 0, 0)
        self._home_slot.setSpacing(0)
        il.addLayout(self._home_slot)
        sugg_wrap = QWidget()
        sugg_wrap.setStyleSheet("background: transparent;")
        sv = QVBoxLayout(sugg_wrap)
        sv.setContentsMargins(0, 16, 0, 0)
        sv.setSpacing(8)
        self._sugg_btns: list[QPushButton] = []
        for pair in (_SUGGESTIONS[:2], _SUGGESTIONS[2:]):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            row.addStretch(1)
            for label, prompt in pair:
                b = QPushButton(label)
                b.setCursor(Qt.PointingHandCursor)
                b.setFocusPolicy(Qt.NoFocus)
                T.style(
                    b,
                    lambda w: (
                        f"QPushButton {{ background: {T.BG}; color: {T.TEXT_2}; border: 1px solid {T.LINE}; "
                        f"border-radius: 16px; padding: 0 12px; height: 32px; font-family: {T.SANS_QSS}; font-size: 13px; }}"
                        f"QPushButton:hover {{ background: {T.BG_SUBTLE}; color: {T.TEXT}; border-color: {T.LINE_STRONG}; }}"
                    ),
                )
                b.clicked.connect(lambda _=False, p=prompt: self.submitted.emit(p))
                self._sugg_btns.append(b)
                row.addWidget(b, 0, Qt.AlignVCenter)
            row.addStretch(1)
            sv.addLayout(row)
        il.addWidget(sugg_wrap)
        hwrap = QHBoxLayout()
        hwrap.setContentsMargins(0, 0, 0, 0)
        hwrap.addStretch(1)
        hwrap.addWidget(inner, 100)
        hwrap.addStretch(1)
        hv.addLayout(hwrap)
        hv.addStretch(6)

        # ── 会话 ──
        self._thread = QWidget()
        T.bg(self._thread, "BG")
        tv = QVBoxLayout(self._thread)
        tv.setContentsMargins(0, 0, 0, 0)
        tv.setSpacing(0)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("MsgScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setStyleSheet("QScrollArea#MsgScroll { border: none; }")
        T.bg(self._scroll, "BG")
        host = QWidget()
        T.bg(host, "BG")
        hh = QHBoxLayout(host)
        hh.setContentsMargins(24, 0, 20, 0)
        hh.setSpacing(0)
        col = QWidget()
        col.setMaximumWidth(780)
        col.setStyleSheet("background: transparent;")
        self._list_lay = QVBoxLayout(col)
        self._list_lay.setContentsMargins(0, 20, 0, 8)
        self._list_lay.setSpacing(0)
        self._list_lay.addStretch(1)
        hh.addStretch(1)
        hh.addWidget(col, 100)
        hh.addStretch(1)
        self._scroll.setWidget(host)
        tv.addWidget(self._scroll, 1)

        self._thread_slot_host = QWidget()
        self._thread_slot_host.setStyleSheet("background: transparent;")
        th = QHBoxLayout(self._thread_slot_host)
        th.setContentsMargins(24, 4, 24, 14)
        th.setSpacing(0)
        _tcol = QWidget()
        _tcol.setMaximumWidth(780)
        _tcol.setStyleSheet("background: transparent;")
        self._thread_slot_lay = QVBoxLayout(_tcol)
        self._thread_slot_lay.setContentsMargins(0, 0, 0, 0)
        self._thread_slot_lay.setSpacing(0)
        th.addStretch(1)
        th.addWidget(_tcol, 100)
        th.addStretch(1)
        tv.addWidget(self._thread_slot_host, 0)

        self._stack.addWidget(self._home)
        self._stack.addWidget(self._thread)
        root.addWidget(self._stack)

        # 共用输入卡片
        self.composer = Composer()
        self.composer.submitted.connect(self._on_composer_submitted)
        self.composer.listenRequested.connect(self._on_listen_clicked)
        self.composer._proj.clicked.connect(lambda: self._open_prefs_menu("workspace"))
        self.composer._agent.clicked.connect(lambda: self._open_prefs_menu("agent"))
        self.composer._route.clicked.connect(lambda: self._open_prefs_menu("route"))
        self.composer._model.clicked.connect(lambda: self._open_prefs_menu("model"))
        self._input = self.composer._input
        self._send = self.composer._send
        self._mic = self.composer._mic
        self._place_composer(thread=False)

        self._update_pref_chips()
        self._render_new()

    # ── 会话偏好（工作区 / 路由 / 模型）────────────────────────
    def prefs(self) -> dict[str, str]:
        return dict(self._prefs)

    def set_prefs(self, prefs: dict | None) -> None:
        src = prefs if isinstance(prefs, dict) else {}
        route = normalize_route(src.get("route") or ROUTE_AUTO) or ROUTE_AUTO
        self._prefs = {
            "workspace": str(src.get("workspace") or "").strip(),
            "route": route,
            "agent": str(src.get("agent") or "").strip() or DEFAULT_AGENT,
            "chat_model": str(src.get("chat_model") or "").strip(),
            "agent_model": str(src.get("agent_model") or "").strip(),
        }
        self._update_pref_chips()

    def set_chat_options(self, workspaces: list[dict] | None = None,
                         chat_models: list[dict] | None = None,
                         agent_models: list[dict] | None = None,
                         agent_hint: str = "",
                         agents: list[dict] | None = None) -> None:
        self._workspace_options = [dict(x) for x in (workspaces or [])]
        self._agent_options = [dict(x) for x in (agents or [])]
        self._chat_model_options = [dict(x) for x in (chat_models or [])]
        self._agent_model_options = [dict(x) for x in (agent_models or [])]
        self._agent_model_hint = str(agent_hint or "")
        self._update_pref_chips()

    def _workspace_label(self, path: str) -> str:
        for opt in self._workspace_options:
            if str(opt.get("value") or "") == path and str(opt.get("label") or "").strip():
                return str(opt["label"]).strip()
        base = path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        return base or "工作区"

    def _chat_model_label(self, model_id: str) -> str:
        for opt in self._chat_model_options:
            if str(opt.get("value") or "") == model_id:
                return str(opt.get("label") or opt.get("value") or "").strip() or model_id
        if not model_id:
            return "默认模型"
        return model_id

    def _agent_label(self, key: str) -> str:
        """Agent key → 展示名（优先候选项 label，其次 key 本身）。"""
        k = str(key or "").strip() or DEFAULT_AGENT
        for opt in self._agent_options:
            if str(opt.get("key") or "") == k:
                return str(opt.get("label") or k).strip() or k
        return k

    def _agent_model_label(self, ref: str) -> str:
        if not ref:
            return f"跟随 {self._agent_label(self._prefs.get('agent', ''))} 默认"
        for opt in self._agent_model_options:
            if str(opt.get("value") or "") == ref:
                return str(opt.get("label") or ref)
        return ref

    def _update_pref_chips(self) -> None:
        composer = getattr(self, "composer", None)
        if composer is None:
            return
        ws = self._prefs.get("workspace", "")
        composer._proj.set_text(self._workspace_label(ws) if ws else "默认目录")
        composer._proj.setToolTip(f"工作区：{ws}" if ws else "工作区：默认目录（设置 → opencode.workdir）")
        agent_key = self._prefs.get("agent", "") or DEFAULT_AGENT
        agent_label = self._agent_label(agent_key)
        composer._agent.set_text(agent_label)
        agent_opt = next((o for o in self._agent_options if str(o.get("key") or "") == agent_key), None)
        agent_detail = str((agent_opt or {}).get("detail") or "").strip()
        composer._agent.setToolTip(
            f"本会话 Agent：{agent_label}" + (f"（{agent_detail}）" if agent_detail else "")
            + "\n点击切换本会话使用的 Agent 工具（自动分流与「仅交给 Agent」都走它）"
        )
        route = self._prefs.get("route", ROUTE_AUTO)
        composer._route.set_text(ROUTE_CHIP_LABELS.get(route, "自动分流"))
        composer._route.setToolTip(ROUTE_TOOLTIPS.get(route, ROUTE_TOOLTIPS[ROUTE_AUTO]))
        chat_label = self._chat_model_label(self._prefs.get("chat_model", ""))
        composer._model.set_text(chat_label)
        agent_model_label = self._agent_model_label(self._prefs.get("agent_model", ""))
        composer._model.setToolTip(
            f"对话模型：{chat_label}\nAgent：{agent_label} · 模型：{agent_model_label}\n语音合成：MiMo"
        )

    def _emit_prefs_changed(self) -> None:
        self.prefsChanged.emit(dict(self._prefs))

    def _apply_pref(self, key: str, value: str) -> None:
        """以代码方式修改某条会话偏好（菜单 / 测试共用），有变化才发信号。"""
        if key not in ("workspace", "route", "agent", "chat_model", "agent_model"):
            return
        val = str(value or "").strip()
        if key == "route":
            norm = normalize_route(val)
            if not norm:
                return
            val = norm
        elif key == "agent":
            if not val:
                return
        if self._prefs.get(key) == val:
            return
        self._prefs[key] = val
        self._update_pref_chips()
        self._emit_prefs_changed()

    def _menu_qss(self) -> str:
        return (
            f"QMenu {{ background: {T.BG_ELEV}; color: {T.TEXT}; border: 1px solid {T.LINE_STRONG}; "
            f"border-radius: 10px; padding: 6px; font-family: {T.SANS_QSS}; font-size: 13px; }}"
            f"QMenu::item {{ padding: 7px 24px 7px 26px; border-radius: 6px; }}"
            f"QMenu::item:selected {{ background: {T.BG_HOVER}; color: {T.TEXT}; }}"
            f"QMenu::item:disabled {{ color: {T.TEXT_3}; }}"
            f"QMenu::separator {{ height: 1px; background: {T.LINE}; margin: 5px 6px; }}"
            f"QMenu::indicator {{ width: 14px; height: 14px; left: 7px; }}"
        )

    @staticmethod
    def _menu_action(menu: QMenu, text: str, checked: bool = False, data: str = "") -> QAction:
        act = QAction(text, menu)
        act.setCheckable(True)
        act.setChecked(bool(checked))
        act.setData(data)
        menu.addAction(act)
        return act

    def _exec_chip_menu(self, menu: QMenu, chip: QWidget) -> QAction | None:
        """从 chip 上方弹出菜单（顶部空间不足时向下），返回选中的 action。"""
        menu.setStyleSheet(self._menu_qss())
        menu.adjustSize()
        pos = chip.mapToGlobal(QPoint(0, 0))
        hint = menu.sizeHint()
        x = pos.x()
        y = pos.y() - hint.height() - 6
        screen = QGuiApplication.screenAt(pos)
        if screen is not None:
            geo = screen.availableGeometry()
            x = max(geo.left() + 4, min(x, geo.right() - hint.width() - 4))
            if y < geo.top() + 4:
                y = chip.mapToGlobal(QPoint(0, chip.height())).y() + 4
        return menu.exec(QPoint(x, y))

    def _open_prefs_menu(self, kind: str) -> None:
        self.prefsMenuOpening.emit(kind)  # 让 app 同步刷新候选项（工作区 / 模型列表）
        if kind == "model":
            self._open_model_picker()
            return
        menu = QMenu(self)
        if kind == "workspace":
            self._build_workspace_menu(menu)
        elif kind == "agent":
            self._build_agent_menu(menu)
        elif kind == "route":
            self._build_route_menu(menu)

    # ── 模型选择面板（可搜索 Popover）───────────────────────────
    @staticmethod
    def _recent_path():
        from ..settings import DATA_DIR

        return DATA_DIR / "model_recents.json"

    def _get_recent(self) -> list[str]:
        if self._model_recent is None:
            from .model_picker import load_recent

            self._model_recent = load_recent(self._recent_path())
        return list(self._model_recent)

    def _remember_agent_model(self, value: str) -> None:
        from .model_picker import push_recent, save_recent

        cur = self._get_recent()
        new = push_recent(cur, value)
        if new != cur:
            self._model_recent = new
            save_recent(self._recent_path(), new)

    def _open_model_picker(self) -> None:
        from .model_picker import ModelPickerPopup

        old = self._model_picker
        if old is not None:
            try:
                old.close()
                old.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        pop = ModelPickerPopup(
            self,
            chat_options=self._chat_model_options,
            agent_options=self._agent_model_options,
            current_chat=self._prefs.get("chat_model", ""),
            current_agent=self._prefs.get("agent_model", ""),
            agent_hint=self._agent_model_hint,
            recent=self._get_recent(),
            tab=self._model_tab,
        )
        pop.chosen.connect(self._on_model_picked)
        pop.manageRequested.connect(self.modelsManageRequested.emit)
        self._model_picker = pop
        pop.show_for(self.composer._model)

    def _on_model_picked(self, kind: str, value: str) -> None:
        self._model_tab = "agent" if kind == "agent" else "chat"
        if kind == "chat":
            self._apply_pref("chat_model", value)
        elif kind == "agent":
            if value:
                self._remember_agent_model(value)
            self._apply_pref("agent_model", value)

    def _build_workspace_menu(self, menu: QMenu) -> None:
        current = self._prefs.get("workspace", "")
        seen: set[str] = set()
        for opt in self._workspace_options:
            val = str(opt.get("value") or "")
            if not val or val in seen:
                continue
            seen.add(val)
            act = self._menu_action(menu, str(opt.get("label") or val), val == current, val)
            if opt.get("hint"):
                act.setToolTip(str(opt["hint"]))
        if current and current not in seen:
            self._menu_action(menu, f"{self._workspace_label(current)}（当前）", True, current)
        menu.addSeparator()
        pick = menu.addAction("选择文件夹…")
        pick.setData("__pick__")
        chosen = self._exec_chip_menu(menu, self.composer._proj)
        if chosen is None:
            return
        value = str(chosen.data() or "")
        if value == "__pick__":
            from PySide6.QtWidgets import QFileDialog

            picked = QFileDialog.getExistingDirectory(self, "选择工作区目录", current or "")
            if not picked:
                return
            value = picked
        if value and value != current:
            self._apply_pref("workspace", value)

    def _build_agent_menu(self, menu: QMenu) -> None:
        """Agent 选择菜单：可用（可选中）/ 未安装 / 仅终端交互（置灰说明原因）。"""
        current = self._prefs.get("agent", "") or DEFAULT_AGENT
        options = list(self._agent_options)
        if current and not any(str(o.get("key") or "") == current for o in options):
            options.insert(0, {"key": current, "label": current, "executable": False, "detail": "当前会话所选"})
        ready = [o for o in options if o.get("executable")]
        blocked = [o for o in options if not o.get("executable")]
        if ready:
            head = menu.addAction("本会话交给哪个 Agent 执行")
            head.setEnabled(False)
            for opt in ready:
                key = str(opt.get("key") or "")
                label = str(opt.get("label") or key)
                act = self._menu_action(menu, label, key == current, key)
                detail = str(opt.get("detail") or "").strip()
                if detail:
                    act.setToolTip(detail)
        if blocked:
            if ready:
                menu.addSeparator()
            head2 = menu.addAction("以下工具当前不可用")
            head2.setEnabled(False)
            for opt in blocked:
                key = str(opt.get("key") or "")
                label = str(opt.get("label") or key)
                detail = str(opt.get("detail") or "").strip()
                act = self._menu_action(menu, f"{label}  ·  {detail}" if detail else label, False, "")
                act.setCheckable(False)
                act.setEnabled(False)
                act.setToolTip(detail)
            hint = menu.addAction("无头模板可在 settings.yaml → workbench.cli_profiles 配置")
            hint.setEnabled(False)
        chosen = self._exec_chip_menu(menu, self.composer._agent)
        if chosen is None:
            return
        key = str(chosen.data() or "")
        if key and key != current and any(
            str(o.get("key") or "") == key and o.get("executable") for o in self._agent_options
        ):
            self._apply_pref("agent", key)

    def _build_route_menu(self, menu: QMenu) -> None:
        current = self._prefs.get("route", ROUTE_AUTO)
        agent_label = self._agent_label(self._prefs.get("agent", "") or DEFAULT_AGENT)
        for key, label, desc in ROUTE_MENU:
            if key == ROUTE_AGENT:
                label = f"仅交给 Agent（{agent_label}）"
            self._menu_action(menu, f"{label}  ·  {desc}", key == current, key)
        chosen = self._exec_chip_menu(menu, self.composer._route)
        if chosen is None:
            return
        key = str(chosen.data() or "")
        if key in ROUTE_MODES and key != current:
            self._apply_pref("route", key)

    def _build_model_menu(self, menu: QMenu) -> None:
        current_chat = self._prefs.get("chat_model", "")
        current_agent = self._prefs.get("agent_model", "")
        h1 = menu.addAction("对话模型（直接回答与意图分类）")
        h1.setEnabled(False)
        for opt in self._chat_model_options:
            val = str(opt.get("value") or "")
            label = str(opt.get("label") or val or "默认模型")
            hint = str(opt.get("hint") or "").strip()
            text = f"{label}  ·  {hint}" if hint and hint.lower() != label.lower() else label
            self._menu_action(menu, text, val == current_chat, "chat:" + val)
        menu.addSeparator()
        agent_label = self._agent_label(self._prefs.get("agent", "") or DEFAULT_AGENT)
        h2 = menu.addAction(f"Agent 模型（{agent_label} 执行）")
        h2.setEnabled(False)
        self._menu_action(menu, f"跟随 {agent_label} 默认", current_agent == "", "agent:")
        for opt in self._agent_model_options:
            val = str(opt.get("value") or "")
            if not val:
                continue
            label = str(opt.get("label") or val)
            self._menu_action(menu, label, val == current_agent, "agent:" + val)
        if self._agent_model_hint:
            h = menu.addAction(self._agent_model_hint[:64] + ("…" if len(self._agent_model_hint) > 64 else ""))
            h.setEnabled(False)
        menu.addSeparator()
        manage = menu.addAction("管理自定义模型…")
        manage.setData("__manage__")
        chosen = self._exec_chip_menu(menu, self.composer._model)
        if chosen is None:
            return
        data = str(chosen.data() or "")
        if data == "__manage__":
            self.modelsManageRequested.emit()
            return
        if data.startswith("chat:"):
            self._apply_pref("chat_model", data[5:])
        elif data.startswith("agent:"):
            self._apply_pref("agent_model", data[6:])

    # ── 输入卡片位置 ────────────────────────────────────────────
    def _place_composer(self, thread: bool) -> None:
        self.composer.setMaximumWidth(780 if thread else 720)
        if thread:
            self._thread_slot_lay.addWidget(self.composer)
        else:
            self._home_slot.addWidget(self.composer)
        self.composer.show()

    # ── 状态 ────────────────────────────────────────────────────
    def set_device_state(self, state: str, detail: str = "") -> None:
        st = state if state in STATE_HINT else "idle"
        self._state = st
        hint = STATE_HINT[st]
        if st == "error" and detail:
            hint = detail[:100]
        self._lead.setText(hint)
        active = st in ACTIVE_STATES
        self.composer.set_active(active)
        for b in self._reassign_btns:
            try:
                b.setEnabled(not active)
            except Exception:  # noqa: BLE001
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
        md = self._st.get("models")
        agent_label = self._agent_label(self._prefs.get("agent", "") or DEFAULT_AGENT)
        tip = f"对话模型：DeepSeek · Agent：{agent_label} · 语音合成：MiMo"
        if md:
            tip += f"\n模型服务已配置 {md[1]}"
        self.composer._model.setToolTip(tip)

    # ── 会话标题 ────────────────────────────────────────────────
    def _conversation_by_id(self, cid: str):
        for c in self._history.conversations(""):
            if c.id == cid:
                return c
        return None

    def _scroll_bottom(self) -> None:
        self._scroll.verticalScrollBar().setValue(self._scroll.verticalScrollBar().maximum())
        QTimer.singleShot(0, lambda: self._scroll.verticalScrollBar().setValue(
            self._scroll.verticalScrollBar().maximum()))

    # ── 渲染：首页 / 会话 ───────────────────────────────────────
    def _clear_messages(self) -> None:
        self._reassign_btns = []
        while self._list_lay.count() > 1:  # 保留末尾 stretch
            it = self._list_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _render_new(self) -> None:
        self._clear_messages()
        self._stack.setCurrentIndex(0)
        self._place_composer(thread=False)
        self.titleChanged.emit("新对话", "")
        self._scroll.verticalScrollBar().setValue(0)

    def _render_active(self, preserve_scroll: bool = False,
                       extra_entry: HistoryEntry | None = None) -> None:
        cid = self._active_thread_id
        entries = self._history.messages(cid) if cid else []
        if extra_entry is not None and not any(abs(x.ts - extra_entry.ts) < 1e-6 for x in entries):
            entries = sorted(entries + [extra_entry], key=lambda x: x.ts)
        if not entries:
            self._active_thread_id = None
            self._render_new()
            return
        conv = self._conversation_by_id(cid) if cid else None
        self._clear_messages()
        for e in entries:
            self._add_turn(e)
        self._stack.setCurrentIndex(1)
        self._place_composer(thread=True)
        self.titleChanged.emit(conv.title if conv else "对话", f"{len(entries)} 轮对话")
        if not preserve_scroll:
            self._scroll_bottom()

    def restore_after_retract(self, thread_id: str, remaining: bool, text: str) -> None:
        """回撤成功后刷新对话页并把被回撤的文本放回输入框（不自动发送）。"""
        if remaining and thread_id:
            self._active_thread_id = thread_id
            self._render_active()
        else:
            self._active_thread_id = None
            self._render_new()
        if text:
            self.composer.set_text(text)
            self._input.setFocus()
            self._input.setCursorPosition(len(text))

    def reload(self) -> None:
        if self._active_thread_id:
            if self._history.messages(self._active_thread_id):
                self._render_active()
            else:
                self._active_thread_id = None
                self._render_new()
        else:
            self._render_new()

    def open_conversation(self, cid: str) -> None:
        if not cid:
            return
        self._active_thread_id = cid
        self._render_active()

    def reset_after_delete(self) -> None:
        self._active_thread_id = None
        self._render_new()

    def append_live(self, entry: dict[str, Any]) -> None:
        e = HistoryEntry.from_dict(entry)
        cid = e.thread_key()
        if self._active_thread_id is None:
            self._active_thread_id = cid
            self._render_active(extra_entry=e)
        elif cid == self._active_thread_id:
            self._render_active(extra_entry=e)

    # ── 单轮渲染 ────────────────────────────────────────────────
    def _meta_btn(self, text: str, tip: str = "", primary: bool = False) -> QPushButton:
        b = QPushButton(text)
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)
        b.setFixedHeight(26)
        key = "TEXT" if primary else "TEXT_3"
        T.style(
            b,
            lambda w, key=key: (
                f"QPushButton {{ background: transparent; border: none; border-radius: 7px; padding: 0 8px; "
                f"color: {T.c(key)}; font-family: {T.SANS_QSS}; font-size: 12px; }}"
                f"QPushButton:hover {{ background: {T.BG_HOVER}; color: {T.TEXT}; }}"
                f"QPushButton:disabled {{ color: {T.LINE_STRONG}; }}"
            ),
        )
        if tip:
            b.setToolTip(tip)
        return b

    def _tag(self, text: str) -> QLabel:
        lb = QLabel(text)
        lb.setFont(T.qfont(11, 400, T.MONO))
        T.style(
            lb,
            lambda w: (
                f"color: {T.TEXT_2}; background: {T.BG_SUBTLE}; border: 1px solid {T.LINE}; "
                f"border-radius: 5px; padding: 1px 6px;"
            ),
        )
        return lb

    def _add_turn(self, e: HistoryEntry) -> None:
        tid = e.thread_key()
        ets = float(e.ts)
        turn = QWidget()
        turn.setStyleSheet("background: transparent;")
        tv = QVBoxLayout(turn)
        tv.setContentsMargins(0, 0, 0, 22)
        tv.setSpacing(0)

        # 用户消息：右对齐圆角气泡
        user_row = QWidget()
        user_row.setStyleSheet("background: transparent;")
        uh = QHBoxLayout(user_row)
        uh.setContentsMargins(0, 0, 0, 0)
        uh.setSpacing(0)
        uh.addStretch(1)
        ucol = QVBoxLayout()
        ucol.setContentsMargins(0, 0, 0, 0)
        ucol.setSpacing(3)
        bubble = QFrame()
        bubble.setObjectName("UserBubble")
        T.style(bubble, lambda w: f"QFrame#UserBubble {{ background: {T.BUBBLE}; border: none; border-radius: 16px; }}")
        bubble.setMaximumWidth(580)
        bv = QVBoxLayout(bubble)
        bv.setContentsMargins(14, 9, 14, 10)
        bv.setSpacing(0)
        ub = _selectable(e.user.strip() or "（空消息）", 14, 400, T.SANS, T.TEXT)
        bv.addWidget(ub)
        ucol.addWidget(bubble, 0, Qt.AlignRight)
        urow = QHBoxLayout()
        urow.setContentsMargins(0, 0, 2, 0)
        urow.setSpacing(2)
        urow.addStretch(1)
        tm = _lab(_fmt_time(e.ts), 11, 400, T.MONO, T.TEXT_3)
        urow.addWidget(tm, 0, Qt.AlignVCenter)
        rbtn = self._meta_btn("回撤", "回撤此条及之后的消息，并放回输入框")
        rbtn.clicked.connect(lambda _=False, t=tid, s=ets: self.retractRequested.emit(t, s))
        urow.addWidget(rbtn, 0, Qt.AlignVCenter)
        ucol.addLayout(urow)
        uh.addLayout(ucol)
        tv.addWidget(user_row)

        # 助手区域
        reply = QWidget()
        reply.setStyleSheet("background: transparent;")
        rv = QVBoxLayout(reply)
        rv.setContentsMargins(0, 14, 0, 0)
        rv.setSpacing(8)

        # 说明行：直接回答 / 交给 Agent
        cap = QHBoxLayout()
        cap.setContentsMargins(0, 0, 0, 0)
        cap.setSpacing(6)
        has_tools = bool(e.tools)
        route_tag = (getattr(e, "route", "") or "").strip()
        if route_tag not in ROUTE_CAPTIONS:
            route_tag = "auto_agent" if has_tools else "auto_chat"
        entry_agent = (getattr(e, "agent", "") or "").strip()
        cap_icon, cap_text, cap_tag = ROUTE_CAPTIONS[route_tag]
        if route_tag in CAPTION_AGENT_TAGS:
            cap_tag = self._agent_label(entry_agent or DEFAULT_AGENT)
        cap.addWidget(icon_label(cap_icon, 13, T.TEXT_3), 0, Qt.AlignVCenter)
        cap.addWidget(_lab(cap_text, 12, 400, T.SANS, T.TEXT_3), 0, Qt.AlignVCenter)
        cap.addWidget(self._tag(cap_tag), 0, Qt.AlignVCenter)
        cap.addStretch(1)
        rv.addLayout(cap)

        if has_tools:
            rv.addWidget(ToolCard(e.tools))

        if e.assistant.strip():
            rv.addWidget(_selectable(e.assistant.strip(), 14.5, 400, T.SANS, T.TEXT))
        elif not e.error:
            rv.addWidget(_lab("（没有回复内容）", 13.5, 400, T.SANS, T.TEXT_3))
        if e.error:
            rv.addWidget(_selectable(f"错误 / {e.error.strip()}", 12.5, 400, T.SANS, T.ERR))

        # 元信息 + 操作
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 2, 0, 0)
        meta_row.setSpacing(2)
        parts = []
        session = (e.session_id or "").strip()
        turn_agent = entry_agent or DEFAULT_AGENT
        turn_agent_label = self._agent_label(turn_agent)
        if has_tools or session or route_tag in CAPTION_AGENT_TAGS:
            parts.append(turn_agent_label)
        else:
            parts.append("DeepSeek")
        if session:
            parts.append(f"会话 {session}")
        if has_tools:
            parts.append(f"{len(e.tools)} 项工具")
        meta_row.addWidget(_lab(" · ".join(parts), 11.5, 400, T.MONO, T.TEXT_3), 0, Qt.AlignVCenter)
        meta_row.addSpacing(6)

        copy_btn = self._meta_btn("复制", "复制回复内容")
        copy_text = e.assistant.strip()

        def _copy(_=False, btn=copy_btn, txt=copy_text):
            try:
                cb = QGuiApplication.clipboard()
                if cb is not None:
                    cb.setText(txt)
            except Exception:  # noqa: BLE001
                pass
            btn.setText("已复制")
            QTimer.singleShot(1200, lambda b=btn: b.setText("复制"))

        copy_btn.clicked.connect(_copy)
        meta_row.addWidget(copy_btn, 0, Qt.AlignVCenter)

        # 未调用工具的回答 → 提供「交给 Agent 重做」改派入口（走当前会话所选 Agent）
        if not has_tools and e.user.strip():
            cur_agent_label = self._agent_label(self._prefs.get("agent", "") or DEFAULT_AGENT)
            rebtn = self._meta_btn(
                "交给 Agent 重做",
                f"这句话交给本会话 Agent（{cur_agent_label}）重新处理（需要 {cur_agent_label} 可用）",
                primary=True,
            )
            T.style(
                rebtn,
                lambda w: (
                    f"QPushButton {{ background: transparent; border: 1px solid {T.LINE}; border-radius: 7px; "
                    f"padding: 0 8px; color: {T.TEXT}; font-family: {T.SANS_QSS}; font-size: 11.5px; }}"
                    f"QPushButton:hover {{ background: {T.BG_HOVER}; border-color: {T.LINE_STRONG}; }}"
                    f"QPushButton:disabled {{ color: {T.TEXT_3}; border-color: {T.LINE}; }}"
                ),
            )
            rebtn.clicked.connect(lambda _=False, t=tid, s=ets: self.reassignRequested.emit(t, s))
            rebtn.setEnabled(self._state not in ACTIVE_STATES)
            self._reassign_btns.append(rebtn)
            meta_row.addWidget(rebtn, 0, Qt.AlignVCenter)
        meta_row.addStretch(1)
        rv.addLayout(meta_row)
        tv.addWidget(reply)
        self._list_lay.insertWidget(self._list_lay.count() - 1, turn)

    # ── 提交 ────────────────────────────────────────────────────
    def _on_composer_submitted(self, text: str) -> None:
        self.composer.clear()
        self.submitted.emit(text)
