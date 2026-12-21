"""系统托盘图标与菜单（PySide6 QSystemTrayIcon）。"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import theme
from .f_widgets import _quadrant_path


def make_tray_icon(color: str = theme.RED, size: int = theme.TRAY_ICON_SIZE) -> QIcon:
    """方向 F 四格几何标记图标（朱红 / 纸色 / 芥黄），免外部素材。"""
    pm = QPixmap(size, size)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    span = size - 2.0
    gap = max(2.0, span / 12.0)
    c = (span - gap) / 2.0
    x0 = y0 = 1.0
    cells = [
        ((x0, y0, c, c), theme.RED, "RECT"),
        ((x0 + c + gap, y0, c, c), theme.PAPER, "BL"),
        ((x0, y0 + c + gap, c, c), theme.PAPER, "TR"),
        ((x0 + c + gap, y0 + c + gap, c, c), theme.YELLOW, "RECT"),
    ]
    p.setPen(0 if False else QColor(0, 0, 0, 0))
    for box, col, corner in cells:
        p.setBrush(QColor(col))
        if corner == "RECT":
            p.drawRect(QRectF(*box))
        else:
            p.drawPath(_quadrant_path(box, corner))
    p.end()
    return QIcon(pm)


class TrayIcon(QSystemTrayIcon):
    speakRequested = Signal()
    workbenchRequested = Signal()
    historyRequested = Signal()
    settingsRequested = Signal()
    quitRequested = Signal()
    openWindowRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(make_tray_icon(), parent)
        self.setToolTip("voice&work / Ctrl+Alt+Space 说话")

        menu = QMenu(parent)

        def add(text: str, slot, shortcut: str = "") -> None:
            act = QAction(text, menu)
            if shortcut:
                act.setShortcut(shortcut)
            act.triggered.connect(slot)
            menu.addAction(act)

        add("打开主窗口", self._on_open_window)
        add("说话", self.speakRequested.emit)
        menu.addSeparator()
        add("工作台", self.workbenchRequested.emit)
        add("历史", self.historyRequested.emit)
        add("设置", self.settingsRequested.emit)
        menu.addSeparator()
        add("退出", self.quitRequested.emit)

        self.setContextMenu(menu)
        self._menu = menu

    def _on_open_window(self) -> None:
        self.openWindowRequested.emit()
