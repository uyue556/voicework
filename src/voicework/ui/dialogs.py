"""方向 F 的确认 / 提示 / 输入对话框（米纸底、方角、朱红主按钮、F 风格无边框标题栏）。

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
           color: str = T.INK, wrap: bool = True) -> QLabel:
    lb = QLabel(text)
    lb.setFont(T.qfont(px, weight, family))
    lb.setStyleSheet(f"color: {color}; background: transparent;")
    lb.setWordWrap(wrap)
    return lb


def _dialog_button(text: str, primary: bool = False, default: bool = False) -> QPushButton:
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedHeight(38)
    if primary:
        b.setStyleSheet(
            f"QPushButton {{ background: {T.RED_DEEP}; color: {T.PAPER}; border: none; "
            f"padding: 0 22px; font-family: '{T.SANS}'; font-size: 13px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {T.RED_HOVER}; }}"
        )
    else:
        b.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {T.INK}; border: 1px solid {T.INK}; "
            f"padding: 0 18px; font-family: '{T.SANS}'; font-size: 13px; }}"
            f"QPushButton:hover {{ background: {T.PAPER_2}; }}"
        )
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
    """F 风格「是 / 否」确认框；返回是否点了 yes。"""
    dlg = FramelessDialog(parent, title=title)
    dlg.setMinimumWidth(440)
    dlg.body_layout.addWidget(_label(text, 14, 400, T.SANS, T.INK, wrap=True))
    if informative:
        dlg.body_layout.addWidget(_label(informative, 12, 400, T.SANS, T.MUTED, wrap=True))
    row = QHBoxLayout()
    row.setContentsMargins(0, 6, 0, 0)
    row.setSpacing(12)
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
    """F 风格文本输入框；取消返回 None。"""
    dlg = FramelessDialog(parent, title=title)
    dlg.setMinimumWidth(440)
    dlg.body_layout.addWidget(_label(label, 13, 400, T.SANS, T.MUTED, wrap=True))

    le = QLineEdit(default)
    le.setFixedHeight(40)
    le.setFont(T.qfont(14, 400, T.SANS))
    le.setStyleSheet(
        f"QLineEdit {{ background: transparent; border: none; border-bottom: 1px solid {T.INK}; "
        f"border-radius: 0; padding: 0 2px; color: {T.INK}; }}"
    )
    le.selectAll()
    dlg.body_layout.addWidget(le)
    dlg.body_layout.addSpacing(4)

    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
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
    """F 风格提示框（单一「好的」按钮）。"""
    dlg = FramelessDialog(parent, title=title)
    dlg.setMinimumWidth(400)
    dlg.body_layout.addWidget(_label(text, 14, 400, T.SANS, T.INK, wrap=True))
    row = QHBoxLayout()
    row.setContentsMargins(0, 6, 0, 0)
    row.addStretch(1)
    ok = _dialog_button("好的", primary=True, default=True)
    ok.clicked.connect(dlg.accept)
    row.addWidget(ok)
    dlg.body_layout.addLayout(row)
    dlg.exec()
