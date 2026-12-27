"""模型选择面板（Popover）：分段切换对话模型 / Agent 模型，支持搜索、按 Provider 分组与折叠、最近使用、键盘导航。

替代此前把全部模型塞进单个 QMenu 导致 Qt 自动分列铺满屏幕的做法。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtGui import QGuiApplication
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

from . import theme as T

POPUP_WIDTH = 420
MAX_HEIGHT = 420
MAX_RECENT = 5
_RECENT_HEADER = "最近使用"
_DEFAULT_AGENT_LABEL = "跟随 opencode 默认"


def _label(text: str, px: float = 13, weight: int = 400, color: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, T.SANS))
    T.style(lb, lambda w, c=color or T.TEXT: f"color: {c}; background: transparent; border: none;")
    if wrap:
        lb.setWordWrap(True)
    return lb


def provider_of(opt: dict[str, Any]) -> str:
    """从候选项推导 provider 名：优先显式 provider 字段，其次 value 的 `provider/` 前缀。"""
    p = str(opt.get("provider") or "").strip()
    if p:
        return p
    val = str(opt.get("value") or "")
    if "/" in val:
        return val.split("/", 1)[0]
    return "其他"


def load_recent(path: str | Path) -> list[str]:
    try:
        p = Path(path)
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x) for x in data if str(x).strip()][:MAX_RECENT]
    except Exception:  # noqa: BLE001
        pass
    return []


def save_recent(path: str | Path, items: list[str]) -> None:
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(items[:MAX_RECENT], ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def push_recent(items: list[str], value: str, limit: int = MAX_RECENT) -> list[str]:
    v = (value or "").strip()
    if not v:
        return list(items)
    out = [v] + [x for x in items if x and x != v]
    return out[:limit]


class _PickRow(QFrame):
    clicked = Signal(object)

    def __init__(self, kind: str, value: str, label: str, sub: str = "", current: bool = False,
                 searchable: str = "", parent=None):
        super().__init__(parent)
        self.kind = kind
        self.value = value
        self.searchable = searchable or f"{label} {value} {sub}".lower()
        self._current = bool(current)
        self._highlight = False
        self._hover = False
        self.setObjectName("PickRow")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(34)
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 0, 10, 0)
        h.setSpacing(8)
        self._check = _label("✓" if current else "", 13, 700, T.TEXT)
        self._check.setFixedWidth(14)
        h.addWidget(self._check, 0, Qt.AlignVCenter)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        col.setAlignment(Qt.AlignVCenter)
        self._title = _label(label, 13, 550 if current else 450, T.TEXT)
        col.addWidget(self._title)
        if sub and sub.strip().lower() != label.strip().lower():
            col.addWidget(_label(sub, 10.5, 400, T.TEXT_3))
        h.addLayout(col, 1)
        T.bind(self, lambda w: w._apply_style())

    def _apply_style(self) -> None:
        if self._highlight or self._hover:
            bg = T.BG_HOVER
        else:
            bg = "transparent"
        T.style(self, lambda w, b=bg: f"QFrame#PickRow {{ background: {b}; border: none; border-radius: 8px; }}")

    def set_highlight(self, on: bool) -> None:
        if self._highlight != bool(on):
            self._highlight = bool(on)
            self._apply_style()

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
            self.clicked.emit(self)
        super().mousePressEvent(event)


class ModelPickerPopup(QFrame):
    """模型选择 Popover。选中后发出 chosen(kind, value)；点「管理自定义模型…」发出 manageRequested。"""

    chosen = Signal(str, str)   # kind: chat | agent ; value
    manageRequested = Signal()

    def __init__(
        self,
        parent=None,
        *,
        chat_options: list[dict[str, Any]] | None = None,
        agent_options: list[dict[str, Any]] | None = None,
        current_chat: str = "",
        current_agent: str = "",
        agent_hint: str = "",
        recent: list[str] | None = None,
        tab: str = "chat",
    ):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setObjectName("ModelPicker")
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self._chat_options = [dict(x) for x in (chat_options or [])]
        self._agent_options = [dict(x) for x in (agent_options or []) if str(x.get("value") or "").strip()]
        self._current_chat = str(current_chat or "")
        self._current_agent = str(current_agent or "")
        self._agent_hint = str(agent_hint or "")
        self._recent = [r for r in (recent or []) if r]
        self._tab = "agent" if str(tab).lower() == "agent" else "chat"
        self._expanded: set[str] = set()
        self._expanded_init = False
        self._query = ""
        self._rows: list[_PickRow] = []
        self._hi = -1
        self._focus_index = 0

        self.setFixedWidth(POPUP_WIDTH)
        T.style(
            self,
            lambda w: f"QFrame#ModelPicker {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; "
                      f"border-radius: 12px; }}",
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 8)
        root.setSpacing(6)

        # 分段切换
        seg = QHBoxLayout()
        seg.setSpacing(4)
        self._tabs: dict[str, QPushButton] = {}
        for key, text in (("chat", "对话模型"), ("agent", "Agent 模型")):
            b = QPushButton(text)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(28)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.set_tab(k))
            seg.addWidget(b)
            self._tabs[key] = b
        seg.addStretch(1)
        root.addLayout(seg)

        # 搜索框（Agent 页显示）
        self._search = QLineEdit()
        self._search.setFixedHeight(32)
        self._search.setPlaceholderText("搜索模型（名称 / provider / 模型 id）")
        self._search.setClearButtonEnabled(True)
        T.style(
            self._search,
            lambda w: f"QLineEdit {{ background: {T.BG}; border: 1px solid {T.LINE}; border-radius: 8px; "
                      f"padding: 0 10px; color: {T.TEXT}; font-size: 13px; }}"
                      f"QLineEdit:focus {{ border-color: {T.TEXT_3}; }}",
        )
        self._search.textChanged.connect(self._on_query)
        self._search.installEventFilter(self)
        root.addWidget(self._search)

        # 滚动列表
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; } "
                                   "QScrollArea > QWidget > QWidget { background: transparent; }")
        self._host = QWidget()
        self._host.setStyleSheet("background: transparent;")
        self._list = QVBoxLayout(self._host)
        self._list.setContentsMargins(0, 0, 4, 0)
        self._list.setSpacing(1)
        self._list.setAlignment(Qt.AlignTop)
        self._scroll.setWidget(self._host)
        root.addWidget(self._scroll, 1)

        self._hint_lbl = _label("", 11, 400, T.TEXT_3, wrap=True)
        self._hint_lbl.hide()
        root.addWidget(self._hint_lbl)

        self._manage = QPushButton("管理自定义模型…")
        self._manage.setCursor(Qt.PointingHandCursor)
        self._manage.setFixedHeight(30)
        self._manage.setFont(T.qfont(12.5, 500, T.SANS))
        T.style(
            self._manage,
            lambda w: f"QPushButton {{ background: transparent; color: {T.TEXT_2}; border: 1px solid {T.LINE}; "
                      f"border-radius: 8px; padding: 0 10px; text-align: left; }}"
                      f"QPushButton:hover {{ background: {T.BG_HOVER}; color: {T.TEXT}; }}",
        )
        self._manage.clicked.connect(self._on_manage)
        root.addWidget(self._manage)
        self._apply_tab_styles()
        self._rebuild()

    # ── 基础属性 ────────────────────────────────────────────────
    @property
    def tab(self) -> str:
        return self._tab

    def set_tab(self, key: str) -> None:
        key = "agent" if key == "agent" else "chat"
        if key != self._tab:
            self._tab = key
            self._apply_tab_styles()
            self._focus_index = 0
        self._rebuild()

    def _apply_tab_styles(self) -> None:
        for key, b in self._tabs.items():
            active = key == self._tab
            b.setFont(T.qfont(12.5, 600 if active else 450, T.SANS))
            T.style(
                b,
                lambda w, a=active: (
                    f"QPushButton {{ background: {T.TEXT if a else 'transparent'}; color: {T.BG if a else T.TEXT_2}; "
                    f"border: none; border-radius: 8px; padding: 0 12px; }}"
                    if a else
                    f"QPushButton {{ background: transparent; color: {T.TEXT_2}; border: none; border-radius: 8px; "
                    f"padding: 0 12px; }} QPushButton:hover {{ background: {T.BG_HOVER}; color: {T.TEXT}; }}"
                ),
            )

    def _on_query(self, text: str) -> None:
        self._query = (text or "").strip().lower()
        self._focus_index = 0
        self._rebuild()

    def _on_manage(self) -> None:
        self.hide()
        self.manageRequested.emit()

    # ── 数据 ────────────────────────────────────────────────────
    def _agent_label(self, opt: dict[str, Any]) -> tuple[str, str]:
        label = str(opt.get("label") or opt.get("value") or "").strip()
        value = str(opt.get("value") or "").strip()
        sub = str(opt.get("hint") or value or "").strip()
        return label, sub

    def _filtered_agent(self) -> list[dict[str, Any]]:
        q = self._query
        out = []
        for opt in self._agent_options:
            if not q:
                out.append(opt)
                continue
            label = str(opt.get("label") or "").lower()
            val = str(opt.get("value") or "").lower()
            prov = provider_of(opt).lower()
            if q in label or q in val or q in prov:
                out.append(opt)
        return out

    def _group_agent(self, opts: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for opt in opts:
            groups.setdefault(provider_of(opt), []).append(opt)
        # 顺序：含当前项的分组 → 含最近使用的分组 → 首次出现顺序
        names = list(groups.keys())
        cur_prov = provider_of({"value": self._current_agent}) if self._current_agent else ""
        recent_provs = [provider_of({"value": r}) for r in self._recent]
        ordered: list[str] = []
        if cur_prov in groups:
            ordered.append(cur_prov)
        for p in recent_provs:
            if p in groups and p not in ordered:
                ordered.append(p)
        for n in names:
            if n not in ordered:
                ordered.append(n)
        result = [(n, groups[n]) for n in ordered]
        if not self._expanded_init:
            self._expanded_init = True
            for n, _items in result:
                if n == cur_prov or n in recent_provs:
                    self._expanded.add(n)
            if not self._expanded and result:
                self._expanded.add(result[0][0])
        return result

    # ── 渲染 ────────────────────────────────────────────────────
    def _clear(self) -> None:
        while self._list.count():
            it = self._list.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._rows = []

    def _add_row(self, row: _PickRow) -> None:
        row.clicked.connect(self._on_row_clicked)
        self._list.addWidget(row)
        self._rows.append(row)

    def _add_section(self, text: str) -> None:
        lb = _label(text, 11, 600, T.TEXT_3)
        lb.setContentsMargins(8, 8, 8, 2)
        self._list.addWidget(lb)

    def _add_group_header(self, name: str, count: int) -> None:
        expanded = name in self._expanded
        b = QPushButton(f"{'▾' if expanded else '▸'}  {name}（{count}）")
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedHeight(30)
        b.setFont(T.qfont(12, 550, T.SANS))
        T.style(
            b,
            lambda w: f"QPushButton {{ background: transparent; color: {T.TEXT_2}; border: none; border-radius: 7px; "
                      f"padding: 0 8px; text-align: left; }} QPushButton:hover {{ background: {T.BG_HOVER}; color: {T.TEXT}; }}",
        )
        b.clicked.connect(lambda _=False, n=name: self._toggle_group(n))
        self._list.addWidget(b)

    def _toggle_group(self, name: str) -> None:
        if name in self._expanded:
            self._expanded.discard(name)
        else:
            self._expanded.add(name)
        self._rebuild()

    def _rebuild(self) -> None:
        self._clear()
        self._hi = -1
        self._search.setVisible(self._tab == "agent")
        empty = False
        if self._tab == "chat":
            self._hint_lbl.setText("")
            for opt in self._chat_options:
                val = str(opt.get("value") or "")
                label = str(opt.get("label") or val or "默认模型").strip()
                hint = str(opt.get("hint") or "").strip()
                self._add_row(_PickRow("chat", val, label, hint, current=(val == self._current_chat),
                                       searchable=f"{label} {val} {hint}".lower()))
            if not self._chat_options:
                empty = True
        else:
            opts = self._filtered_agent()
            if self._query:
                self._search.setPlaceholderText(f"搜索模型（名称 / provider / 模型 id） · 匹配 {len(opts)} 个")
            else:
                self._search.setPlaceholderText("搜索模型（名称 / provider / 模型 id）")
            # 固定项：跟随 opencode 默认
            self._add_row(_PickRow("agent", "", _DEFAULT_AGENT_LABEL, "",
                                   current=(self._current_agent == ""), searchable="默认 default 跟随 opencode"))
            by_value = {str(o.get("value") or ""): o for o in self._agent_options}
            recent_vals = [r for r in self._recent if r in by_value and any(
                str(o.get("value") or "") == r for o in opts)]
            if recent_vals:
                self._add_section(_RECENT_HEADER)
                for r in recent_vals:
                    label, sub = self._agent_label(by_value[r])
                    self._add_row(_PickRow("agent", r, label, sub, current=(r == self._current_agent)))
            groups = self._group_agent(opts)
            if not groups:
                empty = True
            for gname, items in groups:
                self._add_group_header(gname, len(items))
                # 搜索时自动展开所有匹配分组，便于直接查看结果；清空搜索后恢复原折叠状态
                if gname not in self._expanded and not self._query:
                    continue
                for opt in items:
                    val = str(opt.get("value") or "")
                    label, sub = self._agent_label(opt)
                    self._add_row(_PickRow("agent", val, label, sub, current=(val == self._current_agent)))
            self._hint_lbl.setText(self._agent_hint[:140] + ("…" if len(self._agent_hint) > 140 else "")
                                   if self._agent_hint else "")
        if empty:
            lb = _label("没有匹配的模型" if self._query else "暂无模型候选项", 12.5, 400, T.TEXT_3)
            lb.setContentsMargins(10, 16, 10, 16)
            lb.setAlignment(Qt.AlignCenter)
            self._list.addWidget(lb)
        # 键盘高亮初始落在当前项
        cur_idx = next((i for i, r in enumerate(self._rows) if r._current), 0 if self._rows else -1)
        self._focus_index = max(0, cur_idx)
        self._set_highlight(self._focus_index)
        self._update_geometry()

    def _update_geometry(self) -> None:
        self._host.adjustSize()
        content_h = self._host.sizeHint().height()
        header_h = self._top_height()
        max_h = self._max_height()
        list_h = max(40, min(content_h, max_h - header_h))
        self._scroll.setFixedHeight(list_h)
        self.setFixedHeight(min(max_h, header_h + list_h))
        try:
            self.layout().activate()
            self.adjustSize()
            self.setFixedHeight(min(max_h, header_h + list_h))
        except Exception:  # noqa: BLE001
            pass

    def _top_height(self) -> int:
        h = 10 + 28 + 6 + 30 + 8  # 边距 + 分段 + 间距 + 底部按钮 + 间距
        if self._tab == "agent":
            h += 32 + 6
        if self._agent_hint and self._tab == "agent":
            try:
                h += max(18, self._hint_lbl.sizeHint().height()) + 4
            except Exception:  # noqa: BLE001
                h += 20
        return h

    def _max_height(self) -> int:
        screen = QGuiApplication.screenAt(self.pos()) or QGuiApplication.primaryScreen()
        avail = 800
        if screen is not None:
            avail = int(screen.availableGeometry().height())
        return max(240, min(MAX_HEIGHT, int(avail * 0.6)))

    def _set_highlight(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._rows):
            self._hi = -1
            return
        if 0 <= self._hi < len(self._rows):
            self._rows[self._hi].set_highlight(False)
        self._hi = idx
        self._rows[idx].set_highlight(True)
        try:
            self._scroll.ensureWidgetVisible(self._rows[idx], 0, 24)
        except Exception:  # noqa: BLE001
            pass

    def _on_row_clicked(self, row: _PickRow) -> None:
        self.hide()
        self.chosen.emit(row.kind, row.value)

    # ── 键盘导航 ────────────────────────────────────────────────
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._search and event.type() == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Down:
                if self._rows:
                    self._focus_index = min(len(self._rows) - 1, max(0, self._focus_index) + 1) if self._hi >= 0 else 0
                    self._set_highlight(self._focus_index)
                return True
            if key == Qt.Key_Up:
                if self._rows:
                    self._focus_index = max(0, (self._hi if self._hi >= 0 else 0) - 1)
                    self._set_highlight(self._focus_index)
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                if 0 <= self._hi < len(self._rows):
                    self._on_row_clicked(self._rows[self._hi])
                return True
            if key == Qt.Key_Escape:
                self.hide()
                return True
        return super().eventFilter(obj, event)

    # ── 弹出定位 ────────────────────────────────────────────────
    def show_for(self, anchor: QWidget) -> None:
        self._rebuild()
        pos = anchor.mapToGlobal(QPoint(0, 0))
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        w, h = self.width(), self.height()
        if screen is not None:
            geo = screen.availableGeometry()
            x = max(geo.left() + 4, min(pos.x(), geo.right() - w - 4))
            y = pos.y() - h - 6
            if y < geo.top() + 4:
                y = anchor.mapToGlobal(QPoint(0, anchor.height())).y() + 4
            y = max(geo.top() + 4, min(y, geo.bottom() - h - 4))
        else:
            x, y = pos.x(), pos.y() - h - 6
        self.move(x, y)
        self.show()
        self.raise_()
        if self._tab == "agent":
            self._search.setFocus(Qt.PopupFocusReason)
            self._search.selectAll()
        else:
            self.setFocus(Qt.PopupFocusReason)
