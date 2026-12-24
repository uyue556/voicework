"""工作台页：项目工作区 / 任务列表 / 事件流 + 权限确认 / Diff 审查与 Workers 看板。

Codex 风格视觉：中性表面、圆角卡片、细描边、浅/深主题（颜色实时读取 theme 当前色板）。
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..workbench import git_ops, model_catalog, review
from ..workbench import models as M
from . import dialogs
from . import theme as T
from .diff_view import DiffView
from .f_widgets import IconButton
from .title_bar import FramelessDialog

_STATUS_TEXT = {
    M.QUEUED: "排队中", M.PREPARING: "准备中", M.RUNNING: "运行中",
    M.NEEDS_INPUT: "等待确认", M.DONE: "已完成", M.FAILED: "失败", M.CANCELLED: "已取消",
}
def _status_token(status: str) -> str:
    if status == M.RUNNING:
        return "ACCENT"
    if status == M.DONE:
        return "OK"
    if status == M.FAILED:
        return "ERR"
    if status == M.NEEDS_INPUT:
        return "WARN"
    if status == M.PREPARING:
        return "ACCENT"
    return "TEXT_3"


def _label(text: str, px: int = 13, weight: int = 400, family: str = T.SANS,
           color: str = "TEXT", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, family))
    tok = T.token_of(color)
    if tok:
        T.style(lb, lambda w, tok=tok: f"color: {T.c(tok)}; background: transparent;")
    else:
        lb.setStyleSheet(f"color: {color}; background: transparent;")
    lb.setWordWrap(wrap)
    return lb


def _btn_qss(mode: str = "ghost", small: bool = False) -> str:
    pad = "0 10px" if small else "0 14px"
    radius = "8px" if small else "999px"
    if mode in ("primary", "red"):
        return (
            f"QPushButton {{ background: {T.PRIMARY}; color: {T.ON_PRIMARY}; border: none; padding: {pad}; "
            f"border-radius: {radius}; font-family: {T.SANS_QSS}; font-size: 12.5px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {T.PRIMARY_HOVER}; }}"
            f"QPushButton:disabled {{ background: transparent; color: {T.TEXT_3}; border: 1px solid {T.LINE}; }}"
        )
    return (
        f"QPushButton {{ background: transparent; color: {T.TEXT}; border: 1px solid {T.LINE_STRONG}; "
        f"padding: {pad}; border-radius: {radius}; font-family: {T.SANS_QSS}; font-size: 12.5px; }}"
        f"QPushButton:hover {{ background: {T.BG_HOVER}; }}"
        f"QPushButton:checked {{ background: {T.BG_ACTIVE}; border-color: {T.LINE}; font-weight: 600; }}"
        f"QPushButton:disabled {{ color: {T.TEXT_3}; border: 1px solid {T.LINE}; }}"
    )


def _btn(text: str, mode: str = "ghost", small: bool = False) -> QPushButton:
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    b.setFixedHeight(28 if small else 32)
    T.style(b, lambda w, mode=mode, small=small: _btn_qss(mode, small))
    return b


def _scroll(inner: QWidget, widget_resizable: bool = True) -> QScrollArea:
    sa = QScrollArea()
    sa.setObjectName("WbScroll")
    sa.setWidgetResizable(widget_resizable)
    sa.setFrameShape(QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    sa.setStyleSheet("QScrollArea#WbScroll { border: none; }")
    T.bg(sa, "BG")
    sa.setWidget(inner)
    return sa


def _group_title(text: str) -> QWidget:
    w = QWidget()
    w.setStyleSheet("background: transparent;")
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(0)
    lb = _label(text, 12, 600, T.SANS, T.TEXT_3)
    lb.setContentsMargins(0, 8, 0, 4)
    v.addWidget(lb)
    return w


def _style_combo(combo: QComboBox) -> None:
    combo.setFixedHeight(32)
    T.style(
        combo,
        lambda w: (
            f"QComboBox {{ background: {T.BG_ELEV}; color: {T.TEXT}; border: 1px solid {T.LINE_STRONG}; "
            f"border-radius: 8px; padding: 0 10px; font-family: {T.SANS_QSS}; font-size: 12.5px; }}"
            f"QComboBox:hover {{ border-color: {T.TEXT_3}; }}"
            f"QComboBox QAbstractItemView {{ background: {T.BG_ELEV}; color: {T.TEXT}; "
            f"selection-background-color: {T.BG_ACTIVE}; border: 1px solid {T.LINE_STRONG}; outline: none; }}"
        ),
    )


def _fill_model_combo(combo: QComboBox, agent_key: str, settings, selected: str = "") -> str:
    """填充可编辑模型下拉：首项“跟随 Agent 默认”，其后为候选模型；返回提示文本。"""
    options, hint = model_catalog.list_models_sync(agent_key, settings)
    combo.blockSignals(True)
    combo.clear()
    combo.addItem(model_catalog.DEFAULT_MODEL_LABEL, "")
    for opt in options:
        combo.addItem(opt.label, opt.value)
    combo.setCurrentIndex(0)
    combo.setEditText(model_catalog.DEFAULT_MODEL_LABEL)
    if selected:
        idx = combo.findData(selected)
        if idx >= 0:
            combo.setCurrentIndex(idx)
        else:
            combo.setEditText(selected)
    combo.blockSignals(False)
    return hint


def _combo_model_value(combo: QComboBox) -> str:
    text = combo.currentText().strip()
    if not text or text == model_catalog.DEFAULT_MODEL_LABEL:
        return ""
    idx = combo.currentIndex()
    if idx >= 0 and combo.itemText(idx) == text:
        return str(combo.itemData(idx) or "")
    return text


class _TaskRow(QFrame):
    clicked = Signal(str)

    def __init__(self, task, selected: bool = False, parent=None):
        super().__init__(parent)
        self.task_id = task.id
        self._selected = bool(selected)
        self._hover = False
        self.setCursor(Qt.PointingHandCursor)
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 8, 8, 8)
        h.setSpacing(9)
        dot = QLabel()
        dot.setFixedSize(7, 7)
        tok = _status_token(task.status)
        T.style(dot, lambda w, tok=tok: f"background: {T.c(tok)}; border-radius: 3px; border: none;")
        h.addWidget(dot, 0, Qt.AlignTop)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        fm = QFontMetrics(T.qfont(13, 550, T.SANS))
        title = fm.elidedText(task.title, Qt.ElideRight, 186)
        tl = _label(title, 13, 550, T.SANS, T.TEXT)
        tl.setToolTip(task.title)
        col.addWidget(tl)
        tag = f"{task.agent_key} · {_STATUS_TEXT.get(task.status, task.status)}"
        if task.parent_id:
            tag = "子任务 · " + tag
        col.addWidget(_label(tag, 11, 400, T.SANS, T.TEXT_3))
        h.addLayout(col, 1)
        T.bind(self, lambda w: w._apply_style())

    def _apply_style(self) -> None:
        if self._selected:
            bg = T.BG_ACTIVE
        elif self._hover:
            bg = T.BG_HOVER
        else:
            bg = "transparent"
        self.setStyleSheet(f"QFrame {{ background: {bg}; border: none; border-radius: 9px; }}")

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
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
        self.clicked.emit(self.task_id)
        super().mousePressEvent(event)


class NewTaskDialog(FramelessDialog):
    def __init__(self, parent=None, agents: list[tuple[str, str]] | None = None,
                 default_agent: str = "opencode", git_ok: bool = True,
                 default_model: str = "", settings=None):
        super().__init__(parent, title="新建任务", subtitle="任务会在独立 worktree 中交给所选 Agent 执行。")
        self._settings = settings
        self._pending_default_model = default_model or ""
        self._model_by_value: dict[str, model_catalog.ModelOption] = {}
        self.setMinimumWidth(620)
        root = self.body_layout
        root.setContentsMargins(28, 12, 28, 22)
        root.setSpacing(8)
        root.addWidget(_label("标题", 12, 400, T.MONO, T.MUTED))
        self._title = QLineEdit()
        self._title.setFixedHeight(36)
        self._title.setPlaceholderText("例如：修复登录接口 500")
        self._title.setFont(T.qfont(13, 400, T.SANS))
        self._title.setStyleSheet(
            f"QLineEdit {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; border-radius: 9px; "
            f"padding: 0 12px; color: {T.TEXT}; font-size: 13.5px; }}"
            f"QLineEdit:focus {{ border-color: {T.TEXT_3}; }}"
        )
        root.addWidget(self._title)
        root.addSpacing(4)
        root.addWidget(_label("Prompt", 12, 400, T.MONO, T.MUTED))
        self._prompt = QPlainTextEdit()
        self._prompt.setFixedHeight(120)
        self._prompt.setPlaceholderText("描述任务目标、约束与验收标准…")
        self._prompt.setFont(T.qfont(13, 400, T.SANS))
        self._prompt.setStyleSheet(
            f"QPlainTextEdit {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; border-radius: 10px; "
            f"padding: 8px 10px; color: {T.TEXT}; font-size: 13px; selection-background-color: {T.ACCENT}; }}"
            f"QPlainTextEdit:focus {{ border-color: {T.TEXT_3}; }}"
        )
        root.addWidget(self._prompt)
        row = QHBoxLayout()
        row.setContentsMargins(0, 6, 0, 0)
        row.setSpacing(10)
        row.addWidget(_label("Agent", 12, 400, T.MONO, T.MUTED))
        self._agent = QComboBox()
        self._agent.setFixedHeight(32)
        _style_combo(self._agent)
        agents = agents or [("opencode", "opencode")]
        for key, name in agents:
            self._agent.addItem(f"{name}  ({key})", key)
        idx = self._agent.findData(default_agent)
        if idx >= 0:
            self._agent.setCurrentIndex(idx)
        row.addWidget(self._agent, 1)
        root.addLayout(row)
        # 模型行
        mrow = QHBoxLayout()
        mrow.setContentsMargins(0, 4, 0, 0)
        mrow.setSpacing(10)
        mrow.addWidget(_label("模型", 12, 400, T.MONO, T.MUTED))
        self._model_combo = QComboBox()
        _style_combo(self._model_combo)
        self._model_combo.setEditable(True)
        self._model_combo.setInsertPolicy(QComboBox.NoInsert)
        self._model_combo.setMinimumWidth(280)
        mrow.addWidget(self._model_combo, 1)
        self._variant_lbl = _label("档位", 12, 400, T.MONO, T.MUTED)
        mrow.addWidget(self._variant_lbl)
        self._variant_combo = QComboBox()
        _style_combo(self._variant_combo)
        self._variant_combo.setMinimumWidth(110)
        mrow.addWidget(self._variant_combo)
        root.addLayout(mrow)
        self._model_hint = _label("", 11, 400, T.MONO, T.MUTED, wrap=True)
        root.addWidget(self._model_hint)
        self._agent.currentIndexChanged.connect(self._on_agent_changed)
        self._model_combo.currentTextChanged.connect(self._on_model_text_changed)
        self._wt = QCheckBox("创建独立 git worktree（隔离运行）")
        self._wt.setFont(T.qfont(12, 400, T.SANS))
        self._wt.setStyleSheet(f"QCheckBox {{ color: {T.TEXT}; background: transparent; font-size: 13px; }}")
        if git_ok:
            self._wt.setChecked(True)
        else:
            self._wt.setChecked(False)
            self._wt.setEnabled(False)
            self._wt.setText("非 git 项目：不创建 worktree（无隔离）")
        root.addWidget(self._wt)
        self._err = _label("", 12, 400, T.SANS, T.RED_DEEP)
        root.addWidget(self._err)
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 6, 0, 0)
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        cancel = _btn("取消", "ghost")
        cancel.clicked.connect(self.reject)
        btn_row.addWidget(cancel)
        ok = _btn("创建任务", "primary")
        ok.clicked.connect(self._on_ok)
        btn_row.addWidget(ok)
        root.addLayout(btn_row)
        self._reload_models()

    def _on_agent_changed(self, _idx: int) -> None:
        self._pending_default_model = ""
        self._reload_models()

    def _reload_models(self) -> None:
        agent = str(self._agent.currentData() or "opencode")
        options, hint = model_catalog.list_models_sync(agent, self._settings)
        self._model_by_value = {o.value: o for o in options}
        self._model_combo.blockSignals(True)
        self._model_combo.clear()
        self._model_combo.addItem(model_catalog.DEFAULT_MODEL_LABEL, "")
        for opt in options:
            self._model_combo.addItem(opt.label, opt.value)
        self._model_combo.setCurrentIndex(0)
        self._model_combo.setEditText(model_catalog.DEFAULT_MODEL_LABEL)
        want = self._pending_default_model
        self._pending_default_model = ""
        if want:
            idx = self._model_combo.findData(want)
            if idx >= 0:
                self._model_combo.setCurrentIndex(idx)
            else:
                self._model_combo.setEditText(want)
        self._model_combo.blockSignals(False)
        self._model_hint.setText(hint or "可手动输入模型名；留空跟随 Agent 默认")
        self._refresh_variants()

    def _on_model_text_changed(self, _text: str) -> None:
        self._refresh_variants()

    def _refresh_variants(self) -> None:
        value = _combo_model_value(self._model_combo)
        opt = self._model_by_value.get(value)
        variants = list(opt.variants) if opt is not None else []
        agent = str(self._agent.currentData() or "opencode")
        self._variant_combo.blockSignals(True)
        self._variant_combo.clear()
        self._variant_combo.addItem("默认档位", "")
        for v in variants:
            self._variant_combo.addItem(v, v)
        self._variant_combo.setCurrentIndex(0)
        enabled = agent == "opencode" and bool(variants)
        self._variant_combo.setVisible(enabled)
        self._variant_combo.setEnabled(enabled)
        self._variant_lbl.setVisible(enabled)
        self._variant_combo.blockSignals(False)

    def _selected_model(self) -> str:
        value = _combo_model_value(self._model_combo)
        if not value:
            return ""
        variant = str(self._variant_combo.currentData() or "") if self._variant_combo.isEnabled() else ""
        if variant:
            return f"{value}#{variant}"
        return value

    def _on_ok(self) -> None:
        if not self._prompt.toPlainText().strip():
            self._err.setText("请填写 Prompt")
            return
        self.accept()

    def data(self) -> dict[str, Any]:
        return {
            "title": self._title.text().strip() or self._prompt.toPlainText().strip()[:40],
            "prompt": self._prompt.toPlainText().strip(),
            "agent_key": str(self._agent.currentData() or "opencode"),
            "create_worktree": bool(self._wt.isChecked() and self._wt.isEnabled()),
            "model": self._selected_model(),
        }


class WorkbenchPage(QWidget):
    taskSelected = Signal(str)
    opencodeSynced = Signal(str, int)
    listenRequested = Signal()
    stopRequested = Signal()

    def __init__(self, store=None, orchestrator=None, parent=None):
        super().__init__(parent)
        self.setObjectName("WorkbenchPage")
        T.bg(self, "BG")
        self.setAutoFillBackground(True)
        self._store = store
        self._orch = orchestrator
        self._current_ws_id = ""
        self._current_task_id = ""
        self._listening = False
        self._send_mode = "send"  # send | stop（输入栏单按钮当前模式）
        self._rows: dict[str, _TaskRow] = {}
        self._pending_perm_id = ""
        self._pending_perm_msg = ""
        self._last_assistant_lbl: QLabel | None = None
        self._diff_files: list[str] = []
        self._commit_msg = ""
        self._sync = False
        self._ws_model_syncing = False
        self._oc_syncing: set[str] = set()
        self.opencodeSynced.connect(self._on_opencode_synced)
        self._build_ui()
        self.reload()
        self._sync_send_btn()

    # ── UI 构建 ──────────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 12)
        root.setSpacing(10)

        # 顶部
        head = QHBoxLayout()
        head.setSpacing(16)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(4)
        left.addWidget(_label("工作台", 24, 620, T.SANS, T.TEXT))
        left.addWidget(_label("把任务交给多个 Agent 并行执行，每个任务一个隔离的 git worktree。", 13, 400, T.SANS, T.TEXT_2))
        head.addLayout(left)
        head.addStretch(1)
        head.addWidget(_label("默认 Agent", 12, 400, T.SANS, T.TEXT_3), 0, Qt.AlignVCenter)
        self._combo_agent = QComboBox()
        self._combo_agent.setFixedHeight(32)
        self._combo_agent.setMinimumWidth(150)
        _style_combo(self._combo_agent)
        head.addWidget(self._combo_agent, 0, Qt.AlignVCenter)
        self._status_lbl = _label("活动 0", 11.5, 400, T.MONO, T.TEXT_3)
        head.addWidget(self._status_lbl, 0, Qt.AlignVCenter)
        self._btn_new = _btn("+ 新建任务", "primary")
        self._btn_new.clicked.connect(self._on_new_task)
        head.addWidget(self._btn_new, 0, Qt.AlignVCenter)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        root.addLayout(body, 1)

        # 左栏
        left_col = QVBoxLayout()
        left_col.setSpacing(8)
        left_col.addWidget(_group_title("工作区"))
        ws_row = QHBoxLayout()
        ws_row.setSpacing(6)
        self._combo_ws = QComboBox()
        self._combo_ws.setFixedHeight(32)
        _style_combo(self._combo_ws)
        self._combo_ws.currentIndexChanged.connect(self._on_workspace_changed)
        ws_row.addWidget(self._combo_ws, 1)
        add_ws = _btn("添加项目", "ghost", small=True)
        add_ws.clicked.connect(self._add_workspace)
        ws_row.addWidget(add_ws)
        left_col.addLayout(ws_row)
        ws_model_row = QHBoxLayout()
        ws_model_row.setSpacing(6)
        ws_model_row.addWidget(_label("默认模型", 12, 400, T.SANS, T.TEXT_3))
        self._combo_ws_model = QComboBox()
        _style_combo(self._combo_ws_model)
        self._combo_ws_model.setEditable(True)
        self._combo_ws_model.setInsertPolicy(QComboBox.NoInsert)
        self._combo_ws_model.activated.connect(self._on_ws_model_activated)
        self._combo_ws_model.lineEdit().editingFinished.connect(self._on_ws_model_edited)
        ws_model_row.addWidget(self._combo_ws_model, 1)
        left_col.addLayout(ws_model_row)
        left_col.addSpacing(6)
        left_col.addWidget(_group_title("任务"))
        actions = QHBoxLayout()
        actions.setSpacing(4)
        self._btn_retry = _btn("重试", "ghost", small=True)
        self._btn_retry.clicked.connect(self._on_retry)
        self._btn_cancel = _btn("取消", "ghost", small=True)
        self._btn_cancel.clicked.connect(self._on_cancel)
        self._btn_split = _btn("拆分", "ghost", small=True)
        self._btn_split.setToolTip("调用 LLM 把当前任务拆分为多个子任务并行执行")
        self._btn_split.clicked.connect(self._on_split)
        self._btn_rmwt = _btn("删工作树", "ghost", small=True)
        self._btn_rmwt.clicked.connect(self._on_remove_worktree)
        self._btn_delete = _btn("删除", "ghost", small=True)
        self._btn_delete.setToolTip("删除任务（取消运行、移除工作树、级联删除子任务）")
        self._btn_delete.clicked.connect(self._on_delete_task)
        for b in (self._btn_retry, self._btn_cancel, self._btn_split, self._btn_rmwt, self._btn_delete):
            actions.addWidget(b)
        actions.addStretch(1)
        left_col.addLayout(actions)
        self._task_host = QWidget()
        self._task_host.setStyleSheet("background: transparent;")
        self._task_box = QVBoxLayout(self._task_host)
        self._task_box.setContentsMargins(0, 4, 0, 4)
        self._task_box.setSpacing(0)
        self._task_box.setAlignment(Qt.AlignTop)
        left_col.addWidget(_scroll(self._task_host), 1)
        left_wrap = QWidget()
        left_wrap.setFixedWidth(300)
        left_wrap.setLayout(left_col)
        body.addWidget(left_wrap)

        # 中栏
        center_col = QVBoxLayout()
        center_col.setSpacing(6)
        # 详情页顶部不显示任务标题（标题已由左侧任务列表承担，避免与首条提示词重复）
        self._task_title = _label("", 15, 600, T.SANS, T.INK, wrap=True)
        self._task_title.hide()
        self._task_meta = _label("", 11, 400, T.MONO, T.MUTED, wrap=True)
        center_col.addWidget(self._task_meta)
        self._feed_host = QWidget()
        self._feed_host.setStyleSheet("background: transparent;")
        self._feed_box = QVBoxLayout(self._feed_host)
        self._feed_box.setContentsMargins(4, 6, 10, 6)
        self._feed_box.setSpacing(6)
        self._feed_box.setAlignment(Qt.AlignTop)
        self._feed_scroll = _scroll(self._feed_host)
        center_col.addWidget(self._feed_scroll, 1)

        # 权限确认条
        self._perm_bar = QFrame()
        self._perm_bar.setObjectName("PermBar")
        T.style(
            self._perm_bar,
            lambda w: f"QFrame#PermBar {{ background: {T.BG_SUBTLE}; border: 1px solid {T.LINE}; border-radius: 10px; }}",
        )
        pv = QVBoxLayout(self._perm_bar)
        pv.setContentsMargins(12, 8, 12, 8)
        pv.setSpacing(6)
        self._perm_lbl = _label("", 12, 600, T.SANS, T.INK, wrap=True)
        pv.addWidget(self._perm_lbl)
        ph = QHBoxLayout()
        ph.setSpacing(8)
        self._perm_once = _btn("仅本次批准", "primary", small=True)
        self._perm_always = _btn("始终批准", "ghost", small=True)
        self._perm_reject = _btn("拒绝", "ghost", small=True)
        self._perm_once.clicked.connect(lambda: self._answer_permission("once"))
        self._perm_always.clicked.connect(lambda: self._answer_permission("always"))
        self._perm_reject.clicked.connect(lambda: self._answer_permission("reject"))
        for b in (self._perm_once, self._perm_always, self._perm_reject):
            ph.addWidget(b)
        ph.addStretch(1)
        pv.addLayout(ph)
        self._perm_bar.hide()
        center_col.addWidget(self._perm_bar)

        # 输入栏
        in_row = QHBoxLayout()
        in_row.setSpacing(8)
        # 左侧麦克风：提示并触发语音输入（与对话页输入卡片一致）
        self._mic = IconButton("mic", size=36, icon_size=18, tip="语音输入（Ctrl+Alt+Space）")
        self._mic.clicked.connect(self._on_mic_clicked)
        in_row.addWidget(self._mic, 0, Qt.AlignVCenter)
        self._input = QLineEdit()
        self._input.setFixedHeight(36)
        self._input.setPlaceholderText("给当前任务追加指示，或直接输入以新建任务…")
        self._input.setFont(T.qfont(13, 400, T.SANS))
        T.style(
            self._input,
            lambda w: (
                f"QLineEdit {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; border-radius: 18px; "
                f"padding: 0 14px; color: {T.TEXT}; }}"
                f"QLineEdit:focus {{ border-color: {T.TEXT_3}; }}"
            ),
        )
        self._input.returnPressed.connect(self._on_send)
        self._input.textChanged.connect(self._sync_send_btn)
        in_row.addWidget(self._input, 1)
        # 发送 / 停止合并为一个主按钮：有文字=发送（新建任务或追加指示），
        # 空文字且当前任务运行中=停止（取消当前任务），其余情况=发送（禁用）
        self._send_btn = _btn("发送", "primary")
        T.style(self._send_btn, lambda w: _btn_qss("ghost" if self._send_mode == "stop" else "primary"))
        self._send_btn.clicked.connect(self._on_primary_clicked)
        in_row.addWidget(self._send_btn)
        center_col.addLayout(in_row)
        center_wrap = QWidget()
        center_wrap.setLayout(center_col)
        center_wrap.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        body.addWidget(center_wrap, 3)

        # 右栏
        right_col = QVBoxLayout()
        right_col.setSpacing(8)
        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        self._tab_diff = _btn("Diff", "primary", small=True)
        self._tab_diff.setCheckable(True)
        self._tab_diff.setChecked(True)
        self._tab_workers = _btn("Workers", "ghost", small=True)
        self._tab_workers.setCheckable(True)
        for _b in (self._tab_diff, self._tab_workers):
            T.style(_b, lambda w: _btn_qss("primary" if w.isChecked() else "ghost", True))
        self._tab_diff.clicked.connect(lambda: self._switch_right(0))
        self._tab_workers.clicked.connect(lambda: self._switch_right(1))
        tabs.addWidget(self._tab_diff)
        tabs.addWidget(self._tab_workers)
        tabs.addStretch(1)
        right_col.addLayout(tabs)
        self._right = QStackedWidget()

        # Diff 页
        diff_page = QWidget()
        dv = QVBoxLayout(diff_page)
        dv.setContentsMargins(0, 0, 0, 0)
        dv.setSpacing(6)
        self._diff_info = _label("暂无改动", 11, 400, T.MONO, T.MUTED, wrap=True)
        dv.addWidget(self._diff_info)
        diff_btns = QHBoxLayout()
        diff_btns.setSpacing(6)
        b_draft = _btn("生成提交说明", "ghost", small=True)
        b_draft.clicked.connect(self._on_draft_commit)
        b_commit = _btn("提交到本地", "primary", small=True)
        b_commit.clicked.connect(self._on_commit)
        b_fb = _btn("发送批注反馈", "ghost", small=True)
        b_fb.clicked.connect(self._on_send_feedback)
        for b in (b_draft, b_commit, b_fb):
            diff_btns.addWidget(b)
        diff_btns.addStretch(1)
        dv.addLayout(diff_btns)
        self._commit_hint = _label("", 11, 400, T.MONO, T.MUTED, wrap=True)
        dv.addWidget(self._commit_hint)
        self._diff_view = DiffView()
        self._diff_view.lineClicked.connect(self._on_diff_line_clicked)
        self._diff_scroll = _scroll(self._diff_view)
        dv.addWidget(self._diff_scroll, 1)
        self._right.addWidget(diff_page)

        # Workers 页
        workers_page = QWidget()
        wv = QVBoxLayout(workers_page)
        wv.setContentsMargins(0, 0, 0, 0)
        wv.setSpacing(0)
        self._workers_host = QWidget()
        self._workers_host.setStyleSheet("background: transparent;")
        self._workers_box = QVBoxLayout(self._workers_host)
        self._workers_box.setContentsMargins(0, 4, 6, 4)
        self._workers_box.setSpacing(8)
        self._workers_box.setAlignment(Qt.AlignTop)
        wv.addWidget(_scroll(self._workers_host))
        self._right.addWidget(workers_page)
        right_col.addWidget(self._right, 1)
        right_wrap = QWidget()
        right_wrap.setFixedWidth(372)
        right_wrap.setLayout(right_col)
        body.addWidget(right_wrap)

        self._refresh_agents_combo()

    # ── 基础刷新 ────────────────────────────────────────────────
    def _wb_cfg(self) -> dict:
        try:
            return self._orch._wb() if self._orch is not None else {}
        except Exception:  # noqa: BLE001
            return {}

    def _settings_obj(self):
        try:
            return getattr(self._orch, "_settings", None) if self._orch is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _current_ws(self):
        if self._store is None or not self._current_ws_id:
            return None
        return self._store.get_workspace(self._current_ws_id)

    def _default_agent(self) -> str:
        return str(self._wb_cfg().get("default_agent") or "opencode")

    def _refresh_ws_model_combo(self) -> None:
        ws = self._current_ws()
        self._ws_model_syncing = True
        try:
            if ws is None:
                self._combo_ws_model.blockSignals(True)
                self._combo_ws_model.clear()
                self._combo_ws_model.blockSignals(False)
                self._combo_ws_model.setEnabled(False)
                return
            agent = ws.default_agent or self._default_agent()
            hint = _fill_model_combo(self._combo_ws_model, agent, self._settings_obj(), ws.default_model)
            self._combo_ws_model.setEnabled(True)
            self._combo_ws_model.setToolTip(hint or f"工作区默认模型（Agent: {agent}）")
        finally:
            self._ws_model_syncing = False

    def _save_ws_model(self, value: str) -> None:
        if self._store is None or not self._current_ws_id or self._ws_model_syncing:
            return
        ws = self._current_ws()
        if ws is None:
            return
        value = (value or "").strip()
        if value == (ws.default_model or ""):
            return
        self._store.update_workspace(ws.id, default_model=value)

    def _on_ws_model_activated(self, _idx: int) -> None:
        if self._ws_model_syncing:
            return
        self._save_ws_model(_combo_model_value(self._combo_ws_model))

    def _on_ws_model_edited(self) -> None:
        if self._ws_model_syncing:
            return
        self._save_ws_model(_combo_model_value(self._combo_ws_model))

    def _refresh_agents_combo(self) -> None:
        cur = self._combo_agent.currentData() if self._combo_agent.count() else None
        agents: list[tuple[str, str]] = []
        try:
            from ..agents import detect_agents

            for a in detect_agents():
                if a.installed:
                    agents.append((a.key, a.name))
        except Exception:  # noqa: BLE001
            pass
        if not any(k == "opencode" for k, _ in agents):
            agents.insert(0, ("opencode", "opencode"))
        self._combo_agent.blockSignals(True)
        self._combo_agent.clear()
        for key, name in agents:
            self._combo_agent.addItem(f"{name} ({key})", key)
        want = cur or self._default_agent()
        idx = self._combo_agent.findData(want)
        self._combo_agent.setCurrentIndex(idx if idx >= 0 else 0)
        self._combo_agent.blockSignals(False)

    def _available_agents(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for i in range(self._combo_agent.count()):
            out.append((str(self._combo_agent.itemData(i)), self._combo_agent.itemText(i).split("  (")[0].split(" (")[0]))
        return out or [("opencode", "opencode")]

    def reload(self) -> None:
        """刷新工作区下拉与任务列表。"""
        if self._store is None:
            self._render_empty("工作台未初始化")
            return
        self._refresh_agents_combo()
        workspaces = self._store.list_workspaces()
        self._combo_ws.blockSignals(True)
        self._combo_ws.clear()
        for ws in workspaces:
            self._combo_ws.addItem(ws.name, ws.id)
        last = self._store.get_meta("last_workspace_id", "")
        if workspaces:
            idx = self._combo_ws.findData(self._current_ws_id or last)
            if idx < 0:
                idx = 0
            self._combo_ws.setCurrentIndex(idx)
            self._current_ws_id = str(self._combo_ws.itemData(idx))
            self._combo_ws.setEnabled(True)
            self._btn_new.setEnabled(True)
        else:
            self._current_ws_id = ""
            self._combo_ws.setEnabled(False)
            self._btn_new.setEnabled(False)
        self._combo_ws.blockSignals(False)
        self._refresh_ws_model_combo()
        self._refresh_tasks()

    def _on_workspace_changed(self, idx: int) -> None:
        if idx < 0 or self._store is None:
            return
        wid = str(self._combo_ws.itemData(idx) or "")
        if wid == self._current_ws_id:
            return
        self._current_ws_id = wid
        self._current_task_id = ""
        self._store.set_meta("last_workspace_id", wid)
        self._refresh_ws_model_combo()
        self._refresh_tasks()

    def _add_workspace(self) -> None:
        if self._store is None:
            return
        start = str(self._wb_cfg().get("default_cwd") or Path.home())
        path = QFileDialog.getExistingDirectory(self, "选择项目目录", start)
        if not path:
            return
        name = Path(path).name or path
        agent = str(self._combo_agent.currentData() or self._default_agent())
        ws = self._store.add_workspace(name, path, default_agent=agent)
        self._current_ws_id = ws.id
        self._store.set_meta("last_workspace_id", ws.id)
        self._current_task_id = ""
        self.reload()

    def _clear_layout(self, layout) -> None:
        while layout.count():
            it = layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _refresh_tasks(self) -> None:
        if self._store is None:
            return
        self._rows.clear()
        self._clear_layout(self._task_box)
        if not self._current_ws_id:
            self._task_box.addWidget(_label("还没有工作区。点击「添加项目」选择一个项目目录。", 12, 400, T.SANS, T.MUTED, wrap=True))
            self._current_task_id = ""
            self._render_empty("请先添加项目工作区")
            self._refresh_status()
            return
        tasks = self._store.list_tasks(self._current_ws_id)
        if not tasks:
            self._task_box.addWidget(_label("还没有任务。点击右上角「+ 新建任务」开始。", 12, 400, T.SANS, T.MUTED, wrap=True))
            self._current_task_id = ""
            self._render_empty("暂无任务")
            self._refresh_status()
            return
        ids = [t.id for t in tasks]
        if self._current_task_id not in ids:
            self._current_task_id = tasks[0].id
        for t in tasks:
            row = _TaskRow(t, selected=(t.id == self._current_task_id))
            row.clicked.connect(self._on_task_row_clicked)
            self._task_box.addWidget(row)
            self._rows[t.id] = row
        self._render_task(self._current_task_id)
        self._refresh_status()

    def _refresh_status(self) -> None:
        if self._store is None:
            return
        tasks = self._store.list_tasks(self._current_ws_id) if self._current_ws_id else []
        active = sum(1 for t in tasks if t.status in (M.PREPARING, M.RUNNING, M.NEEDS_INPUT))
        waiting = sum(1 for t in tasks if t.status == M.NEEDS_INPUT)
        limit = int(self._wb_cfg().get("max_parallel", 2) or 2)
        txt = f"活动 {active} / 上限 {limit}"
        if waiting:
            txt += f" · 待确认 {waiting}"
        self._status_lbl.setText(txt)

    def _on_task_row_clicked(self, task_id: str) -> None:
        self.select_task(task_id)

    def select_task(self, task_id: str) -> None:
        if not task_id or self._store is None:
            return
        self._current_task_id = task_id
        for tid, row in self._rows.items():
            row.set_selected(tid == task_id)
        self._render_task(task_id)
        self._schedule_opencode_sync(task_id)
        self.taskSelected.emit(task_id)

    # ── 渲染任务 ────────────────────────────────────────────────
    # ── opencode 消息回填 ────────────────────────────────────────
    def _schedule_opencode_sync(self, task_id: str) -> None:
        """打开任务后，后台拉取该任务 opencode 会话的历史消息并回填到时间线。"""
        if not task_id or self._store is None or task_id in self._oc_syncing:
            return
        try:
            task = self._store.get_task(task_id)
        except Exception:  # noqa: BLE001
            return
        if task is None or (task.agent_key or "") != "opencode":
            return
        oc: dict = {}
        try:
            s = self._settings_obj()
            if s is not None:
                oc = s.get("opencode") or {}
        except Exception:  # noqa: BLE001
            oc = {}
        base_url = str(oc.get("base_url") or "http://127.0.0.1:28894")
        password_file = oc.get("password_file") or None
        store = self._store
        self._oc_syncing.add(task_id)

        def _worker() -> None:
            appended = 0
            try:
                from ..workbench import opencode_sync

                res = opencode_sync.sync_task_messages(
                    store, task_id, base_url=base_url, password_file=password_file,
                )
                appended = int(res.get("appended") or 0)
            except Exception:  # noqa: BLE001
                appended = 0
            finally:
                self._oc_syncing.discard(task_id)
            if appended > 0:
                self.opencodeSynced.emit(task_id, appended)

        threading.Thread(target=_worker, name=f"oc-sync-{task_id[:8]}", daemon=True).start()

    def _on_opencode_synced(self, task_id: str, _appended: int) -> None:
        if task_id == self._current_task_id and self._store is not None:
            self._render_task(task_id)

    def _render_empty(self, msg: str) -> None:
        self._task_meta.setText("")
        self._perm_bar.hide()
        self._pending_perm_id = ""
        self._clear_feed()
        self._feed_box.addWidget(_label(msg, 13, 400, T.SANS, T.MUTED))
        self._diff_files = []
        self._diff_info.setText("暂无改动")
        self._diff_view.set_diff("")
        self._diff_view.set_empty_text(msg)
        self._last_assistant_lbl = None
        self._update_action_buttons(None)
        self._refresh_workers()

    def _clear_feed(self) -> None:
        self._clear_layout(self._feed_box)
        self._last_assistant_lbl = None

    def _render_task(self, task_id: str) -> None:
        if self._store is None:
            return
        task = self._store.get_task(task_id)
        if task is None:
            self._render_empty("任务不存在")
            return
        self._clear_feed()
        events = self._store.list_events(task_id)
        last_confirm = None
        resolved: set[str] = set()
        for ev in events:
            if ev.kind == "state":
                continue
            self._append_event_widget(ev.kind, ev.payload, event_id=ev.id)
            if ev.kind == M.EV_CONFIRM:
                last_confirm = (str(ev.payload.get("id", "")), str(ev.payload.get("message", "")))
            elif ev.kind == M.EV_CONFIRM_RESULT:
                resolved.add(str(ev.payload.get("id", "")))
        if not events:
            self._feed_box.addWidget(_label("（暂无事件）", 12, 400, T.SANS, T.MUTED))
        if last_confirm and last_confirm[0] not in resolved:
            self._pending_perm_id, self._pending_perm_msg = last_confirm
            self._perm_lbl.setText("权限请求：" + (self._pending_perm_msg or "Agent 请求执行操作"))
            self._perm_bar.show()
        else:
            self._pending_perm_id = ""
            self._perm_bar.hide()
        self._update_header(task)
        self._update_action_buttons(task)
        self._refresh_diff(task)
        self._refresh_workers()
        QTimer.singleShot(0, self._scroll_feed_bottom)

    def _scroll_feed_bottom(self) -> None:
        try:
            bar = self._feed_scroll.verticalScrollBar()
            bar.setValue(bar.maximum())
        except Exception:  # noqa: BLE001
            pass

    def _update_header(self, task) -> None:
        # 任务标题仅用于左侧列表；详情页顶部只保留元信息行
        wt = self._store.get_worktree(task.worktree_id) if task.worktree_id else None
        loc = ""
        if wt is not None:
            loc = f" · 分支 {wt.branch}" + ("" if wt.status == "active" else "（已移除）")
        elif task.status != M.QUEUED:
            loc = " · 非 git / 无隔离工作树"
        model_txt = ""
        if (task.model or "").strip():
            model_txt = f" · 模型 {task.model.strip()}"
        else:
            ws = self._current_ws()
            if ws is not None and ws.default_model and task.agent_key == ws.default_agent:
                model_txt = f" · 模型 {ws.default_model}（继承工作区）"
        self._task_meta.setText(
            f"{task.agent_key} · {_STATUS_TEXT.get(task.status, task.status)}{loc}{model_txt}"
            + (f" · {task.error}" if task.error else "")
        )

    def _update_action_buttons(self, task) -> None:
        if task is None:
            for b in (self._btn_retry, self._btn_cancel, self._btn_split, self._btn_rmwt, self._btn_delete):
                b.setEnabled(False)
            self._sync_send_btn()
            return
        self._btn_retry.setEnabled(task.status in (M.DONE, M.FAILED, M.CANCELLED))
        self._btn_cancel.setEnabled(task.status in (M.QUEUED, M.PREPARING, M.RUNNING, M.NEEDS_INPUT))
        self._btn_split.setEnabled(task.status in (M.DONE, M.FAILED, M.CANCELLED) and not task.parent_id)
        wt = self._store.get_worktree_for_task(task.id) if self._store else None
        self._btn_rmwt.setEnabled(wt is not None)
        self._btn_delete.setEnabled(self._orch is not None and self._store is not None)
        self._sync_send_btn()

    def _append_event_widget(self, kind: str, payload: dict, event_id: int | None = None) -> None:
        """把单个事件追加为 feed 控件；assistant_delta 合并到上一段。"""
        if kind != "assistant_delta":
            self._last_assistant_lbl = None
        if kind == "user_text":
            card = QFrame()
            T.style(card, lambda w: f"QFrame {{ background: {T.BUBBLE}; border: none; border-radius: 12px; }}")
            v = QVBoxLayout(card)
            v.setContentsMargins(12, 8, 12, 9)
            v.setSpacing(3)
            text = str(payload.get("text", ""))
            hdr = QHBoxLayout()
            hdr.setContentsMargins(0, 0, 0, 0)
            hdr.setSpacing(6)
            hdr.addWidget(_label("你", 11.5, 600, T.SANS, T.TEXT_3))
            if payload.get("source") == "opencode_sync":
                hdr.addWidget(_label("同步自 opencode", 11, 400, T.MONO, T.MUTED))
            hdr.addStretch(1)
            if event_id is not None and self._orch is not None and not payload.get("backfill"):
                rb = QPushButton("回撤")
                rb.setCursor(Qt.PointingHandCursor)
                rb.setFixedHeight(22)
                rb.setToolTip("回撤此提示词及其之后的输出，并放回输入框")
                T.style(
                    rb,
                    lambda w: (
                        f"QPushButton {{ background: transparent; color: {T.TEXT_3}; border: none; "
                        f"border-radius: 6px; padding: 0 7px; font-family: {T.SANS_QSS}; font-size: 11.5px; }}"
                        f"QPushButton:hover {{ background: {T.BG_HOVER}; color: {T.TEXT}; }}"
                    ),
                )
                eid = int(event_id)
                rb.clicked.connect(lambda _=False, i=eid, t=text: self._on_retract_prompt(i, t))
                hdr.addWidget(rb, 0, Qt.AlignVCenter)
            v.addLayout(hdr)
            lb = _label(text, 13.5, 400, T.SANS, T.TEXT, wrap=True)
            lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
            v.addWidget(lb)
            self._feed_box.addWidget(card)
        elif kind == "assistant_delta":
            delta = str(payload.get("delta", ""))
            if not delta:
                return
            if self._last_assistant_lbl is not None:
                self._last_assistant_lbl.setText(self._last_assistant_lbl.text() + delta)
            else:
                lb = _label(delta, 14, 400, T.SANS, T.TEXT, wrap=True)
                lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
                self._feed_box.addWidget(lb)
                self._last_assistant_lbl = lb
        elif kind == "tool_call":
            self._feed_box.addWidget(_label(f"工具  {payload.get('text', '')}", 11.5, 400, T.MONO, T.TEXT_3, wrap=True))
        elif kind == "tool_result":
            ok = bool(payload.get("ok"))
            txt = f"工具结果  {'成功' if ok else '失败'}  {payload.get('text', '')}".strip()
            self._feed_box.addWidget(_label(txt, 11.5, 400, T.MONO, T.OK if ok else T.ERR, wrap=True))
        elif kind == "log":
            self._feed_box.addWidget(_label(str(payload.get("text", "")), 11, 400, T.MONO, T.MUTED, wrap=True))
        elif kind == "error":
            self._feed_box.addWidget(_label("错误  " + str(payload.get("message", "")), 12.5, 500, T.SANS, T.ERR, wrap=True))
        elif kind == "confirm":
            card = QFrame()
            T.style(card, lambda w: f"QFrame {{ background: {T.BG_SUBTLE}; border: 1px solid {T.LINE}; border-radius: 10px; }}")
            v = QVBoxLayout(card)
            v.setContentsMargins(12, 8, 12, 9)
            v.setSpacing(3)
            v.addWidget(_label("权限请求", 11.5, 600, T.SANS, T.WARN))
            v.addWidget(_label(str(payload.get("message", "")), 13, 400, T.SANS, T.TEXT, wrap=True))
            self._feed_box.addWidget(card)
        elif kind == "confirm_result":
            d = str(payload.get("decision", ""))
            txt = {"once": "已批准（仅本次）", "always": "已始终批准", "reject": "已拒绝"}.get(d, d or "已回复")
            self._feed_box.addWidget(_label("权限结果  " + txt, 11, 400, T.MONO, T.MUTED))
        elif kind == "done":
            st = str(payload.get("status", "done"))
            txt = {"done": "任务完成", "failed": "任务失败", "cancelled": "任务已取消"}.get(st, st)
            err = str(payload.get("error", "") or "")
            if err:
                txt += f"：{err}"
            self._feed_box.addWidget(
                _label(txt, 11.5, 500, T.SANS, T.ERR if st == "failed" else T.TEXT_3, wrap=True)
            )
        elif kind == "split":
            self._feed_box.addWidget(_label(f"已拆分为 {payload.get('count', 0)} 个子任务", 11, 400, T.MONO, T.MUTED))

    def _refresh_diff(self, task) -> None:
        if self._store is None or task is None:
            return
        anns = self._store.list_annotations(task.id)
        res = review.task_diff(self._store, task.id)
        self._diff_files = list(res.get("files") or [])
        if res.get("error"):
            self._diff_info.setText("Diff 不可用：" + str(res.get("error")))
            self._diff_view.set_empty_text(str(res.get("error")))
            self._diff_view.set_diff("", anns)
            return
        files = self._diff_files
        if files:
            self._diff_info.setText(f"{len(files)} 个变更文件：" + "、".join(files[:4]) + ("…" if len(files) > 4 else ""))
        elif res.get("diff"):
            self._diff_info.setText("有未提交改动")
        else:
            self._diff_info.setText("暂无改动")
        self._diff_view.set_empty_text("暂无改动")
        self._diff_view.set_diff(str(res.get("diff") or ""), anns)

    def _refresh_workers(self) -> None:
        self._clear_layout(self._workers_box)
        if self._store is None or not self._current_ws_id:
            self._workers_box.addWidget(_label("暂无任务", 12, 400, T.SANS, T.MUTED))
            return
        tasks = self._store.list_tasks(self._current_ws_id)
        if not tasks:
            self._workers_box.addWidget(_label("暂无任务", 12, 400, T.SANS, T.MUTED))
            return
        order = [M.NEEDS_INPUT, M.RUNNING, M.PREPARING, M.QUEUED, M.FAILED, M.DONE, M.CANCELLED]
        for st in order:
            group = [t for t in tasks if t.status == st]
            if not group:
                continue
            self._workers_box.addWidget(_group_title(f"{_STATUS_TEXT.get(st, st)}  {len(group)}"))
            for t in group:
                card = QFrame()
                T.style(
                    card,
                    lambda w: f"QFrame {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE}; border-radius: 10px; }}",
                )
                v = QVBoxLayout(card)
                v.setContentsMargins(12, 8, 12, 8)
                v.setSpacing(2)
                v.addWidget(_label(t.title, 13, 550, T.SANS, T.TEXT, wrap=True))
                wt = self._store.get_worktree(t.worktree_id) if t.worktree_id else None
                info = f"{t.agent_key} · {_STATUS_TEXT.get(t.status, t.status)}"
                if wt is not None:
                    info += f" · {wt.path}"
                v.addWidget(_label(info, 11.5, 400, T.MONO, T.TEXT_3, wrap=True))
                self._workers_box.addWidget(card)

    def _switch_right(self, idx: int) -> None:
        self._right.setCurrentIndex(idx)
        self._tab_diff.setChecked(idx == 0)
        self._tab_workers.setChecked(idx == 1)
        # 切换按钮样式（按选中状态重算，换肤时也沿用同一规则）
        T.restyle(self._tab_diff)
        T.restyle(self._tab_workers)

    # ── 实时事件 ────────────────────────────────────────────────
    def on_orchestrator_event(self, task_id: str, kind: str, payload: dict) -> None:
        if self._store is None:
            return
        if kind == M.EV_TASK_DELETED:
            ids = list(payload.get("ids") or [task_id])
            if self._current_task_id in ids:
                self._current_task_id = ""
            self._refresh_tasks()
            self._refresh_status()
            return
        self._refresh_tasks_keep()
        self._refresh_status()
        if task_id != self._current_task_id:
            return
        task = self._store.get_task(task_id)
        if kind == "state":
            if task is not None:
                self._update_header(task)
                self._update_action_buttons(task)
            return
        if kind == M.EV_USER_TEXT:
            # 新提示词出现：整段重渲染以带上事件 id 与「回撤」按钮
            self._render_task(task_id)
            return
        self._append_event_widget(kind, payload)
        if kind in (M.EV_CONFIRM, M.EV_CONFIRM_RESULT):
            events = self._store.list_events(task_id)
            last_confirm = None
            resolved: set[str] = set()
            for ev in events:
                if ev.kind == M.EV_CONFIRM:
                    last_confirm = (str(ev.payload.get("id", "")), str(ev.payload.get("message", "")))
                elif ev.kind == M.EV_CONFIRM_RESULT:
                    resolved.add(str(ev.payload.get("id", "")))
            if last_confirm and last_confirm[0] not in resolved:
                self._pending_perm_id, self._pending_perm_msg = last_confirm
                self._perm_lbl.setText("权限请求：" + (self._pending_perm_msg or "Agent 请求执行操作"))
                self._perm_bar.show()
            else:
                self._pending_perm_id = ""
                self._perm_bar.hide()
        if kind == M.EV_DONE and task is not None:
            self._refresh_diff(task)
            self._refresh_workers()
        if task is not None:
            self._update_header(task)
            self._update_action_buttons(task)
        QTimer.singleShot(0, self._scroll_feed_bottom)

    def _refresh_tasks_keep(self) -> None:
        """刷新左侧任务列表但保留当前任务与任务流内容（不重建 feed）。"""
        if self._store is None or not self._current_ws_id:
            return
        tasks = self._store.list_tasks(self._current_ws_id)
        if not tasks:
            return
        if self._current_task_id and self._current_task_id not in [t.id for t in tasks]:
            self._current_task_id = tasks[0].id
        self._rows.clear()
        self._clear_layout(self._task_box)
        for t in tasks:
            row = _TaskRow(t, selected=(t.id == self._current_task_id))
            row.clicked.connect(self._on_task_row_clicked)
            self._task_box.addWidget(row)
            self._rows[t.id] = row

    # ── 语音输入 ────────────────────────────────────────────────
    def _on_mic_clicked(self) -> None:
        if self._listening:
            self.stopRequested.emit()
        else:
            self.listenRequested.emit()

    def set_device_state(self, state: str, detail: str = "") -> None:
        """语音运行时状态：活跃时麦克风切换为停止图标（Esc 可终止）。"""
        active = state in ("listening", "thinking", "acting", "speaking")
        if active == self._listening:
            return
        self._listening = active
        self._mic.set_icon("stop" if active else "mic")
        self._mic.setToolTip("停止聆听（Esc）" if active else "语音输入（Ctrl+Alt+Space）")

    # ── 交互动作 ────────────────────────────────────────────────
    def _on_new_task(self) -> None:
        if self._store is None or self._orch is None or not self._current_ws_id:
            return
        ws = self._store.get_workspace(self._current_ws_id)
        if ws is None:
            return
        dialog_agent = str(self._combo_agent.currentData() or self._default_agent())
        prefill_model = ws.default_model if dialog_agent == ws.default_agent else ""
        dlg = NewTaskDialog(
            self, self._available_agents(),
            default_agent=dialog_agent,
            git_ok=git_ops.is_git_repo(ws.repo_path),
            default_model=prefill_model,
            settings=self._settings_obj(),
        )
        if dlg.exec() != QDialog.Accepted:
            return
        d = dlg.data()
        try:
            task = self._orch.create_task(
                ws.id, d["title"], d["prompt"], d["agent_key"], model=str(d.get("model") or ""),
            )
        except Exception as e:  # noqa: BLE001
            dialogs.info(self, "创建任务失败", f"{type(e).__name__}: {e}")
            return
        self._current_task_id = task.id
        self._refresh_tasks()
        self.select_task(task.id)

    def _on_send(self) -> None:
        text = self._input.text().strip()
        if not text or self._store is None or self._orch is None:
            return
        task = self._store.get_task(self._current_task_id) if self._current_task_id else None
        if task is not None:
            self._orch.follow_up(task.id, text)
            self._input.clear()
            return
        if not self._current_ws_id:
            return
        ws = self._current_ws()
        agent = str(self._combo_agent.currentData() or self._default_agent())
        model = (ws.default_model or "") if ws is not None and agent == ws.default_agent else ""
        try:
            new_task = self._orch.create_task(self._current_ws_id, text[:40], text, agent, model=model)
        except Exception as e:  # noqa: BLE001
            dialogs.info(self, "创建任务失败", f"{type(e).__name__}: {e}")
            return
        self._input.clear()
        self._current_task_id = new_task.id
        self._refresh_tasks()
        self.select_task(new_task.id)

    def _on_stop(self) -> None:
        if self._orch is not None and self._current_task_id:
            self._orch.cancel_task(self._current_task_id)

    def _current_task_active(self) -> bool:
        if self._store is None or not self._current_task_id:
            return False
        task = self._store.get_task(self._current_task_id)
        return task is not None and task.status in M.ACTIVE_STATUSES

    def _sync_send_btn(self) -> None:
        """输入栏单按钮状态：有文字→发送；空文字且当前任务活跃→停止；否则发送（禁用）。"""
        has_text = bool(self._input.text().strip())
        stop = (not has_text) and self._current_task_active()
        mode = "stop" if stop else "send"
        if mode != self._send_mode:
            self._send_mode = mode
            T.restyle(self._send_btn)
        self._send_btn.setText("停止" if stop else "发送")
        self._send_btn.setEnabled(True if stop else has_text)
        self._send_btn.setToolTip(
            "停止当前任务" if stop else ("发送（Enter）" if has_text else "")
        )

    def _on_primary_clicked(self) -> None:
        if self._send_mode == "stop":
            self._on_stop()
        else:
            self._on_send()

    def _on_retry(self) -> None:
        if self._orch is not None and self._current_task_id:
            self._orch.retry_task(self._current_task_id)

    def _on_cancel(self) -> None:
        self._on_stop()

    def _on_split(self) -> None:
        if self._orch is None or not self._current_task_id:
            return
        res = self._orch.split_task(self._current_task_id)
        if not res.get("ok"):
            dialogs.info(self, "拆分失败", str(res.get("error") or "未知错误"))
            return
        self._refresh_tasks()
        dialogs.info(self, "已拆分", f"已创建 {len(res.get('tasks') or [])} 个子任务并行排队。")

    def _on_remove_worktree(self) -> None:
        if self._orch is None or not self._current_task_id:
            return
        ok = dialogs.ask_yes_no(
            self, "移除工作树", "从该任务移除独立 worktree？\n未提交的改动会丢失。", yes_text="移除", no_text="取消",
            default_yes=False,
        )
        if not ok:
            return
        res = self._orch.remove_worktree(self._current_task_id, force=False)
        if not res.get("ok") and res.get("needs_force"):
            ok2 = dialogs.ask_yes_no(
                self, "强制移除", f"{res.get('error')}\n\n仍要强制移除（丢弃未提交改动）？",
                yes_text="强制移除", no_text="取消", default_yes=False,
            )
            if not ok2:
                return
            res = self._orch.remove_worktree(self._current_task_id, force=True)
        if not res.get("ok"):
            dialogs.info(self, "移除失败", str(res.get("error") or "未知错误"))
        self._render_task(self._current_task_id)

    def _on_retract_prompt(self, event_id: int, text: str) -> None:
        if self._store is None or self._orch is None or not self._current_task_id:
            return
        ok = dialogs.ask_yes_no(
            self, "回撤提示词",
            f"回撤这条提示词及其之后的全部输出？\n\n「{text[:120]}」\n\n"
            "提示词会放回输入框，可修改后重新发送；工作树中的文件改动不会自动撤销。",
            yes_text="回撤", no_text="取消", default_yes=False,
        )
        if not ok:
            return
        task_id = self._current_task_id
        res = self._orch.retract_prompt(task_id, event_id)
        if not res.get("ok"):
            dialogs.info(self, "回撤失败", str(res.get("error") or "未知错误"))
            return
        restored = str(res.get("text") or text)
        self._input.setText(restored)
        self._input.setFocus()
        self._input.setCursorPosition(len(restored))
        self._pending_perm_id = ""
        self._refresh_tasks_keep()
        self._refresh_status()
        if self._store.get_task(task_id) is not None:
            self._render_task(task_id)

    def _on_delete_task(self) -> None:
        if self._store is None or self._orch is None or not self._current_task_id:
            return
        task = self._store.get_task(self._current_task_id)
        if task is None:
            return
        tree = self._store.task_tree(task.id)
        ids = {t.id for t in tree}
        has_active_wt = any(
            wt.task_id in ids and wt.status == "active" and bool(wt.path) and Path(wt.path).exists()
            for wt in self._store.list_worktrees()
        )
        lines = [f"删除任务「{task.title}」？（{task.agent_key} · {_STATUS_TEXT.get(task.status, task.status)}）"]
        if task.status in M.ACTIVE_STATUSES:
            lines.append(f"任务正在{_STATUS_TEXT.get(task.status, task.status)}，删除前会先取消执行。")
        if has_active_wt:
            lines.append("将同时强制删除工作树（含未提交改动）。")
        if len(tree) > 1:
            lines.append(f"将同时删除其 {len(tree) - 1} 个子任务及其工作树。")
        lines.append("任务的事件、运行记录与批注将一并删除，且不可恢复。")
        ok = dialogs.ask_yes_no(
            self, "删除任务", "\n".join(lines), yes_text="删除", no_text="取消", default_yes=False,
        )
        if not ok:
            return
        res = self._orch.delete_task(task.id)
        if not res.get("ok"):
            dialogs.info(self, "删除失败", str(res.get("error") or "未知错误"))
            return
        self._current_task_id = ""
        self._refresh_tasks()
        self._refresh_status()

    def _on_diff_line_clicked(self, file_path: str, line_no: int) -> None:
        if self._store is None or not self._current_task_id:
            return
        text = dialogs.ask_text(
            self, "添加行内批注", f"{file_path}:{line_no}", "", ok_text="保存批注", cancel_text="取消"
        )
        if text is None or not text.strip():
            return
        self._store.add_annotation(self._current_task_id, file_path, line_no, text.strip())
        task = self._store.get_task(self._current_task_id)
        self._refresh_diff(task)

    def _on_draft_commit(self) -> None:
        task = self._store.get_task(self._current_task_id) if self._store else None
        if task is None:
            return
        self._commit_msg = review.draft_commit_message(task.title, self._diff_files)
        first = self._commit_msg.splitlines()[0] if self._commit_msg else ""
        self._commit_hint.setText("提交说明草稿：" + first)

    def _on_commit(self) -> None:
        if self._store is None or not self._current_task_id:
            return
        task = self._store.get_task(self._current_task_id)
        if task is None:
            return
        wt = self._store.get_worktree(task.worktree_id) if task.worktree_id else None
        if wt is None:
            dialogs.info(self, "无法提交", "该任务没有活动工作树")
            return
        default = self._commit_msg or review.draft_commit_message(task.title, self._diff_files)
        msg = dialogs.ask_text(
            self, "提交到本地", f"工作树：{wt.path}\n提交说明：", default, ok_text="提交", cancel_text="取消"
        )
        if msg is None:
            return
        res = review.commit_task(self._store, task.id, msg)
        if not res.get("ok"):
            dialogs.info(self, "提交失败", str(res.get("error") or "未知错误"))
            return
        self._commit_msg = ""
        self._commit_hint.setText("")
        dialogs.info(self, "已提交", f"commit {str(res.get('commit'))[:8]}\n文件：{len(res.get('files') or [])} 个")
        self._refresh_diff(task)

    def _on_send_feedback(self) -> None:
        if self._store is None or self._orch is None or not self._current_task_id:
            return
        res = review.send_feedback(self._orch, self._store, self._current_task_id)
        if not res.get("ok"):
            dialogs.info(self, "无法发送反馈", str(res.get("error") or "未知错误"))
            return
        dialogs.info(self, "已发送", "已把行内批注作为反馈追加给该任务。")

    def _answer_permission(self, decision: str) -> None:
        req_id = self._pending_perm_id
        if not req_id or self._orch is None or not self._current_task_id:
            self._perm_bar.hide()
            return
        self._orch.answer_permission(self._current_task_id, req_id, decision)
        self._pending_perm_id = ""
        self._perm_bar.hide()
