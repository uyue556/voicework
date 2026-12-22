"""系统托盘图标与菜单（PySide6 QSystemTrayIcon）。"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Signal
from PySide6.QtGui import QAction, QIcon, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import theme


def make_tray_icon(color: str = theme.RED, size: int = theme.TRAY_ICON_SIZE) -> QIcon:
    """voicework 标记图标：圆角方块 + 三道声波竖条（浅/深主题自适应），免外部素材。"""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QPainter

    scale = 2
    s = int(size) * scale
    pm = QPixmap(s, s)
    pm.setDevicePixelRatio(scale)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    bg = theme.TEXT
    fg = theme.BG
    p.setPen(0)
    p.setBrush(QColor(bg))
    p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.28, size * 0.28)
    bw = max(2.0, size * 0.11)
    gap = max(2.0, size * 0.10)
    heights = (0.40, 0.62, 0.40)
    total = bw * 3 + gap * 2
    x0 = (size - total) / 2.0
    p.setBrush(QColor(fg))
    for i, hf in enumerate(heights):
        h = size * hf
        p.drawRoundedRect(QRectF(x0 + i * (bw + gap), (size - h) / 2.0, bw, h), bw / 2.0, bw / 2.0)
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
