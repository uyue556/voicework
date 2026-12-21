"""无边框窗口与弹窗的 F 风格公共组件：自绘窗口按钮、标题栏、FramelessDialog、拖拽与边缘缩放。"""
from __future__ import annotations

import ctypes

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from . import theme as T
from .f_widgets import GeomMark

# Win32 WM_NCHITTEST 返回值
HT_LEFT = 10
HT_RIGHT = 11
HT_TOP = 12
HT_TOPLEFT = 13
HT_TOPRIGHT = 14
HT_BOTTOM = 15
HT_BOTTOMLEFT = 16
HT_BOTTOMRIGHT = 17
WM_NCHITTEST = 0x0084

_TIPS = {"min": "最小化", "max": "最大化", "restore": "还原", "close": "关闭"}


class WindowButton(QAbstractButton):
    """F 风格自绘窗口按钮（线条图标，无 emoji / 无系统样式）。"""

    def __init__(self, kind: str = "close", parent: QWidget | None = None):
        super().__init__(parent)
        self._kind = kind
        self._hover = False
        self.setFixedSize(36, 30)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self._sync_tip()

    @property
    def kind(self) -> str:
        return self._kind

    def set_kind(self, kind: str) -> None:
        self._kind = kind
        self._sync_tip()
        self.update()

    def _sync_tip(self) -> None:
        tip = _TIPS.get(self._kind, "")
        self.setToolTip(tip)
        self.setAccessibleName(tip)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        is_close = self._kind == "close"
        if self._hover:
            bg = T.RED_DEEP if is_close else T.PAPER_2
            p.fillRect(self.rect(), QColor(bg))
            color = T.PAPER if is_close else T.INK
        else:
            color = T.INK
        if self.isDown() and not is_close and not self._hover:
            p.fillRect(self.rect(), QColor(T.PAPER_2))
        pen = QPen(QColor(color))
        pen.setWidthF(1.4)
        pen.setCapStyle(Qt.FlatCap)
        p.setPen(pen)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        if self._kind == "min":
            y = round(cy) + 0.5
            p.drawLine(round(cx - 5), int(y), round(cx + 5), int(y))
        elif self._kind == "max":
            p.drawRect(round(cx - 5), round(cy - 5), 10, 10)
        elif self._kind == "restore":
            # 后层方框（右上）缺左下角 + 前层方框
            p.drawLine(round(cx - 2), round(cy - 5), round(cx + 5), round(cy - 5))
            p.drawLine(round(cx + 5), round(cy - 5), round(cx + 5), round(cy + 2))
            p.drawRect(round(cx - 5), round(cy - 2), 7, 7)
        else:  # close
            d = 4.5
            p.drawLine(round(cx - d), round(cy - d), round(cx + d), round(cy + d))
            p.drawLine(round(cx + d), round(cy - d), round(cx - d), round(cy + d))
        p.end()


class WindowControls(QWidget):
    """窗口控制按钮组：主窗口用 3 个；弹窗仅关闭按钮。"""

    minimizeClicked = Signal()
    maximizeClicked = Signal()
    closeClicked = Signal()

    def __init__(self, show_min: bool = True, show_max: bool = True, show_close: bool = True,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.setStyleSheet("background: transparent; border: none;")
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(2)
        self.min_button: WindowButton | None = None
        self.max_button: WindowButton | None = None
        self.close_button: WindowButton | None = None
        if show_min:
            self.min_button = WindowButton("min", self)
            self.min_button.clicked.connect(self.minimizeClicked.emit)
            h.addWidget(self.min_button)
        if show_max:
            self.max_button = WindowButton("max", self)
            self.max_button.clicked.connect(self.maximizeClicked.emit)
            h.addWidget(self.max_button)
        if show_close:
            self.close_button = WindowButton("close", self)
            self.close_button.clicked.connect(self.closeClicked.emit)
            h.addWidget(self.close_button)

    def set_maximized(self, maximized: bool) -> None:
        if self.max_button is not None:
            self.max_button.set_kind("restore" if maximized else "max")


def edge_at(pos: QPoint, width: int, height: int, border: int = 6) -> int:
    """按局部坐标返回 Win32 HITTEST 值；不是边缘返回 0。"""
    x, y = pos.x(), pos.y()
    if x < 0 or y < 0 or x >= width or y >= height:
        return 0
    left = x < border
    right = x >= width - border
    top = y < border
    bottom = y >= height - border
    if top and left:
        return HT_TOPLEFT
    if top and right:
        return HT_TOPRIGHT
    if bottom and left:
        return HT_BOTTOMLEFT
    if bottom and right:
        return HT_BOTTOMRIGHT
    if left:
        return HT_LEFT
    if right:
        return HT_RIGHT
    if top:
        return HT_TOP
    if bottom:
        return HT_BOTTOM
    return 0


def hit_test_frameless(window: QWidget, event_type, message, border: int = 6):
    """供 nativeEvent 调用：把无边框窗口边缘映射为原生缩放命中；不适用返回 None。"""
    et = event_type
    if isinstance(et, (bytes, bytearray)):
        if bytes(et) != b"windows_generic_MSG":
            return None
    else:
        try:
            if bytes(et) != b"windows_generic_MSG":
                return None
        except Exception:  # noqa: BLE001
            if str(et) != "windows_generic_MSG":
                return None
    if not getattr(window, "_frameless_resizable", False):
        return None
    try:
        if window.isMaximized() or window.isFullScreen():
            return None
        if int(getattr(message, "message", 0)) != WM_NCHITTEST:
            return None
        lp = int(message.lParam)
        x = ctypes.c_short(lp & 0xFFFF).value
        y = ctypes.c_short((lp >> 16) & 0xFFFF).value
        local = window.mapFromGlobal(QPoint(x, y))
        code = edge_at(local, window.width(), window.height(), border)
        if code:
            return True, code
    except Exception:  # noqa: BLE001
        return None
    return None


class _DragFilter(QObject):
    """标题栏/报头空白区域拖拽移动窗口；可选双击最大化。"""

    def __init__(self, window: QWidget, double_click_maximize: bool = False):
        super().__init__(window)
        self._window = window
        self._dbl_max = double_click_maximize
        self._pressed = False
        self._dragging = False
        self._press_global = QPoint()
        self._offset = QPoint()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        et = event.type()
        win = self._window
        if et == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._pressed = True
            self._dragging = False
            self._press_global = event.globalPosition().toPoint()
            self._offset = self._press_global - win.frameGeometry().topLeft()
            return True
        if et == QEvent.MouseMove and self._pressed:
            if not (event.buttons() & Qt.LeftButton):
                self._pressed = False
                self._dragging = False
                return False
            gpos = event.globalPosition().toPoint()
            if not self._dragging:
                if (gpos - self._press_global).manhattanLength() < 4:
                    return True
                self._dragging = True
                if win.isMaximized():
                    # 最大化状态拖动：先还原，并按鼠标在标题栏的水平比例定位
                    ratio = (self._press_global.x() - win.x()) / max(win.width(), 1)
                    off_y = min(max(self._press_global.y() - win.y(), 0), 48)
                    win.showNormal()
                    self._offset = QPoint(int(ratio * win.width()), int(off_y))
            if not win.isMaximized():
                win.move(gpos - self._offset)
            return True
        if et == QEvent.MouseButtonRelease:
            if self._pressed:
                self._pressed = False
                self._dragging = False
                return True
        if et == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            if self._dbl_max and hasattr(win, "toggle_maximize"):
                self._pressed = False
                self._dragging = False
                win.toggle_maximize()
                return True
        return False


def install_drag(window: QWidget, *widgets: QWidget, double_click_maximize: bool = False,
                 include_children: bool = True) -> _DragFilter:
    """为窗口的标题栏/报头区域安装拖拽移动（跳过按钮与窗口控制）。"""
    flt = _DragFilter(window, double_click_maximize=double_click_maximize)
    refs = getattr(window, "_drag_filters", None)
    if refs is None:
        refs = []
        setattr(window, "_drag_filters", refs)
    refs.append(flt)
    targets: list[QWidget] = []
    for w in widgets:
        if w is None:
            continue
        targets.append(w)
        if include_children:
            targets.extend(w.findChildren(QWidget))
    seen: set[int] = set()
    for t in targets:
        if id(t) in seen:
            continue
        seen.add(id(t))
        if isinstance(t, (QAbstractButton, WindowControls)):
            continue
        t.installEventFilter(flt)
    return flt


class DialogTitleBar(QFrame):
    """F 风格弹窗标题栏：GeomMark + 衬线标题 + 可选副标题 + 关闭按钮。"""

    def __init__(self, dialog: QDialog | None, title: str = "", subtitle: str = "",
                 show_close: bool = True, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("DialogTitleBar")
        self.setFixedHeight(54 if not subtitle else 66)
        self.setStyleSheet(
            f"QFrame#DialogTitleBar {{ background: {T.PAPER}; border: none; border-bottom: 1px solid {T.INK}; }}"
        )
        h = QHBoxLayout(self)
        h.setContentsMargins(20, 10, 10, 10)
        h.setSpacing(10)
        h.setAlignment(Qt.AlignVCenter)
        self._icon = GeomMark(18)
        h.addWidget(self._icon, 0, Qt.AlignVCenter)
        v = QVBoxLayout()
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)
        self._title = QLabel(title)
        self._title.setFont(T.qfont(17, 900, T.SERIF_BLACK))
        self._title.setStyleSheet(f"color: {T.INK}; background: transparent;")
        v.addWidget(self._title)
        self._subtitle: QLabel | None = None
        if subtitle:
            self._subtitle = QLabel(subtitle)
            self._subtitle.setFont(T.qfont(11, 400, T.SANS))
            self._subtitle.setStyleSheet(f"color: {T.MUTED}; background: transparent;")
            self._subtitle.setWordWrap(True)
            v.addWidget(self._subtitle)
        h.addLayout(v, 1)
        self._controls = WindowControls(show_min=False, show_max=False, show_close=show_close)
        h.addWidget(self._controls, 0, Qt.AlignTop)
        if dialog is not None and show_close:
            self._controls.closeClicked.connect(dialog.reject)
        if dialog is not None:
            install_drag(dialog, self, double_click_maximize=False)


class FramelessDialog(QDialog):
    """F 风格无边框模态弹窗基类：去掉原生标题栏，自带可拖拽的 DialogTitleBar。"""

    def __init__(self, parent: QWidget | None = None, title: str = "", subtitle: str = "",
                 build_title_bar: bool = True):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        if title:
            self.setWindowTitle(title)
        self.setStyleSheet(f"QDialog {{ background: {T.PAPER}; border: 1px solid {T.INK}; }}")
        self._frameless_resizable = False
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._title_bar: DialogTitleBar | None = None
        if build_title_bar:
            self._title_bar = DialogTitleBar(self, title, subtitle)
            root.addWidget(self._title_bar)
        self.body_layout = QVBoxLayout()
        self.body_layout.setContentsMargins(28, 14, 28, 22) if build_title_bar else self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(12)
        root.addLayout(self.body_layout, 1)

    def center_on_parent(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        pw = parent.window()
        if pw is None:
            return
        self.adjustSize()
        pg = pw.frameGeometry()
        x = pg.x() + (pg.width() - self.width()) // 2
        y = pg.y() + (pg.height() - self.height()) // 2
        self.move(max(0, x), max(0, y))

    def exec(self) -> int:
        self.center_on_parent()
        return super().exec()
