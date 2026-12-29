"""确认 / 提示 / 输入对话框（Codex 风格：圆角卡片、中性色、主操作深色胶囊按钮）。

所有弹窗使用 FramelessDialog（无系统标题栏，自带可拖拽 TitleBar + 关闭按钮）。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
)

from . import theme as T
from .title_bar import FramelessDialog


def _label(text: str, px: int = 14, weight: int = 400, family: str = T.SANS,
           color: str = T.TEXT, wrap: bool = True) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, family))
    lb.setStyleSheet(f"color: {color}; background: transparent;")
    lb.setWordWrap(wrap)
    return lb


def dialog_button_qss(primary: bool = False) -> str:
    """弹窗底部操作按钮的统一 QSS：主按钮实心（18px 内边距），次按钮描边（16px 内边距）。

    统一规格：高 36、圆角 9px、字号 13px（对话框与工作台弹窗共用）。
    """
    if primary:
        return (
            f"QPushButton {{ background: {T.PRIMARY}; color: {T.ON_PRIMARY}; border: none; "
            f"border-radius: 9px; padding: 0 18px; font-family: {T.SANS_QSS}; font-size: 13px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {T.PRIMARY_HOVER}; }}"
        )
    return (
        f"QPushButton {{ background: transparent; color: {T.TEXT}; border: 1px solid {T.LINE_STRONG}; "
        f"border-radius: 9px; padding: 0 16px; font-family: {T.SANS_QSS}; font-size: 13px; }}"
        f"QPushButton:hover {{ background: {T.BG_HOVER}; }}"
    )


def _dialog_button(text: str, primary: bool = False, default: bool = False) -> QPushButton:
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedHeight(36)
    b.setFocusPolicy(Qt.NoFocus)
    b.setStyleSheet(dialog_button_qss(primary))
    if default:
        b.setDefault(True)
    return b


def ask_yes_no(
    parent,
    title: str,
    text: str,
    informative: str = "",
    *,
    yes_text: str = "确定",
    no_text: str = "取消",
    default_yes: bool = True,
) -> bool:
    """「是 / 否」确认框；返回是否点了 yes。"""
    dlg = FramelessDialog(parent, title=title)
    dlg.setMinimumWidth(430)
    dlg.body_layout.setContentsMargins(24, 18, 24, 20)
    dlg.body_layout.setSpacing(10)
    dlg.body_layout.addWidget(_label(text, 14, 400, T.SANS, T.TEXT, wrap=True))
    if informative:
        dlg.body_layout.addWidget(_label(informative, 12.5, 400, T.SANS, T.TEXT_2, wrap=True))
    row = QHBoxLayout()
    row.setContentsMargins(0, 8, 0, 0)
    row.setSpacing(8)
    row.addStretch(1)
    btn_no = _dialog_button(no_text, primary=False, default=not default_yes)
    btn_no.clicked.connect(dlg.reject)
    row.addWidget(btn_no)
    btn_yes = _dialog_button(yes_text, primary=True, default=default_yes)
    btn_yes.clicked.connect(dlg.accept)
    row.addWidget(btn_yes)
    dlg.body_layout.addLayout(row)
    return dlg.exec() == QDialog.Accepted


def ask_text(
    parent,
    title: str,
    label: str,
    default: str = "",
    *,
    ok_text: str = "保存",
    cancel_text: str = "取消",
) -> str | None:
    """文本输入框；取消返回 None。"""
    dlg = FramelessDialog(parent, title=title)
    dlg.setMinimumWidth(430)
    dlg.body_layout.setContentsMargins(24, 18, 24, 20)
    dlg.body_layout.setSpacing(10)
    dlg.body_layout.addWidget(_label(label, 12.5, 400, T.SANS, T.TEXT_2, wrap=True))

    le = QLineEdit(default)
    le.setFixedHeight(38)
    le.setFont(T.qfont(13.5, 400, T.SANS))
    le.setStyleSheet(
        f"QLineEdit {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; "
        f"border-radius: 10px; padding: 0 12px; color: {T.TEXT}; }}"
        f"QLineEdit:focus {{ border-color: {T.TEXT_3}; }}"
    )
    le.selectAll()
    dlg.body_layout.addWidget(le)
    dlg.body_layout.addSpacing(2)

    row = QHBoxLayout()
    row.setContentsMargins(0, 6, 0, 0)
    row.setSpacing(8)
    row.addStretch(1)
    cancel = _dialog_button(cancel_text, primary=False)
    cancel.clicked.connect(dlg.reject)
    row.addWidget(cancel)
    ok = _dialog_button(ok_text, primary=True, default=True)
    ok.clicked.connect(dlg.accept)
    row.addWidget(ok)
    dlg.body_layout.addLayout(row)

    le.returnPressed.connect(dlg.accept)
    if dlg.exec() != QDialog.Accepted:
        return None
    return le.text().strip()


def info(parent, title: str, text: str) -> None:
    """提示框（单一「好的」按钮）。"""
    dlg = FramelessDialog(parent, title=title)
    dlg.setMinimumWidth(400)
    dlg.body_layout.setContentsMargins(24, 18, 24, 20)
    dlg.body_layout.setSpacing(10)
    dlg.body_layout.addWidget(_label(text, 14, 400, T.SANS, T.TEXT, wrap=True))
    row = QHBoxLayout()
    row.setContentsMargins(0, 8, 0, 0)
    row.addStretch(1)
    ok = _dialog_button("好的", primary=True, default=True)
    ok.clicked.connect(dlg.accept)
    row.addWidget(ok)
    dlg.body_layout.addLayout(row)
    dlg.exec()
