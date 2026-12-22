"""Codex 风格基础控件（全部实时读取 theme 当前色板，无 emoji、无外链图片）。"""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from . import theme as T
from .icons import paint_icon


def icon_pixmap(name: str, size: int = 16, color: str | None = None, stroke: float = 1.6):
    """把矢量图标渲染成 QPixmap（供 QLabel / QPushButton 使用）。"""
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QPixmap

    dpr = 2.0
    pm = QPixmap(QSize(int(size * dpr), int(size * dpr)))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    paint_icon(p, name, QRectF(0, 0, size, size), color or T.TEXT_2, stroke)
    p.end()
    return pm


def icon_label(name: str, size: int = 16, color: str | None = None, stroke: float = 1.6) -> QLabel:
    lb = QLabel()
    lb.setFixedSize(size, size)
    tok = T.token_of(color or T.TEXT_2)
    if tok:
        T.bind(lb, lambda w: w.setPixmap(icon_pixmap(name, size, T.c(tok), stroke)))
    else:
        lb.setPixmap(icon_pixmap(name, size, color, stroke))
    lb.setStyleSheet("background: transparent; border: none;")
    lb.setAttribute(Qt.WA_TransparentForMouseEvents, True)
    return lb


class IconButton(QAbstractButton):
    """32×32 图标按钮：透明底、hover 圆角浅底；可 checkable（用于面板开关 / 主题等）。"""

    def __init__(self, icon: str = "plus", size: int = 32, icon_size: int = 17,
                 tip: str = "", checkable: bool = False, parent=None):
        super().__init__(parent)
        self._icon = icon
        self._icon_size = icon_size
        self.setObjectName("IconButton")
        self.setFixedSize(size, size)
        self.setCheckable(checkable)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        if tip:
            self.setToolTip(tip)
        self._hover = False

    def set_icon(self, icon: str) -> None:
        self._icon = icon
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect())
        if self.isEnabled() and (self._hover or self.isChecked()):
            bg = T.BG_ACTIVE if self.isChecked() else T.BG_HOVER
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 8, 8)
        color = T.TEXT if (self._hover or self.isChecked()) else T.TEXT_2
        if not self.isEnabled():
            color = T.TEXT_3
        s = self._icon_size
        ir = QRectF((self.width() - s) / 2.0, (self.height() - s) / 2.0, s, s)
        paint_icon(p, self._icon, ir, color, 1.6)
        p.end()


class SendButton(QAbstractButton):
    """圆形主发送按钮（32×32）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("SendButton")
        self.setFixedSize(32, 32)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip("发送（Enter）")
        self._hover = False

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setOpacity(1.0 if self.isEnabled() else 0.30)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.SEND_BG))
        p.drawEllipse(QRectF(1, 1, self.width() - 2, self.height() - 2))
        paint_icon(p, "arrow_up", QRectF(8, 8, 16, 16), T.SEND_FG, 1.9)
        p.end()


class SidebarButton(QAbstractButton):
    """侧栏导航项：图标 + 文案 + 可选右侧快捷键提示；可 checkable。"""

    def __init__(self, icon: str, text: str, hint: str = "", checkable: bool = False, parent=None):
        super().__init__(parent)
        self._icon = icon
        self._text = text
        self._hint = hint
        self.setObjectName("SidebarButton")
        self.setCheckable(checkable)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedHeight(34)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._hover = False

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(220, 34)

    def setText(self, text: str) -> None:  # noqa: N802
        self._text = text
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        r = QRectF(self.rect())
        if self.isChecked():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.BG_ACTIVE))
            p.drawRoundedRect(r.adjusted(0, 1, 0, -1), 9, 9)
        elif self._hover:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T.BG_HOVER))
            p.drawRoundedRect(r.adjusted(0, 1, 0, -1), 9, 9)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.TEXT if (self._hover or self.isChecked()) else T.TEXT_2))
        paint_icon(p, self._icon, QRectF(9, (self.height() - 17) / 2.0, 17, 17),
                   T.TEXT if (self._hover or self.isChecked()) else T.TEXT_2, 1.6)
        p.setPen(QColor(T.TEXT))
        p.setFont(T.qfont(13, 600 if self.isChecked() else 500))
        fm = p.fontMetrics()
        text_rect = QRectF(35, 0, self.width() - 42, self.height())
        p.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, fm.elidedText(self._text, Qt.ElideRight, int(text_rect.width())))
        if self._hint:
            p.setPen(QColor(T.TEXT_3))
            p.setFont(T.qfont(11, 400, T.MONO))
            p.drawText(QRectF(0, 0, self.width() - 8, self.height()), Qt.AlignVCenter | Qt.AlignRight, self._hint)
        p.end()


class ToggleSwitch(QAbstractButton):
    """胶囊开关 38×22：开=主文字色，关=描边灰。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ToggleSwitch")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFixedSize(38, 22)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.TEXT if self.isChecked() else T.LINE_STRONG))
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2.0, h / 2.0)
        knob = 18.0
        x = (w - knob - 2) if self.isChecked() else 2.0
        p.setBrush(QColor(T.BG if self.isChecked() else "#FFFFFF"))
        p.drawEllipse(QRectF(x, 2, knob, knob))
        p.end()


class SegmentedControl(QWidget):
    """分段选择器（浅底槽 + 白块选中）。"""

    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], parent=None):
        super().__init__(parent)
        self.setObjectName("Segmented")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._keys: list[str] = []
        self._value = ""
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        T.style(self, lambda w: f"QWidget#Segmented {{ background: {T.BG_SUBTLE}; border-radius: 10px; }}")
        self._btns: dict[str, QPushButton] = {}
        for key, label in options:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(28)
            b.setFocusPolicy(Qt.NoFocus)
            T.style(
                b,
                lambda w: (
                    f"QPushButton {{ background: transparent; border: none; border-radius: 8px; "
                    f"padding: 0 13px; color: {T.TEXT_2}; font-family: {T.SANS_QSS}; font-size: 12.5px; }}"
                    f"QPushButton:hover {{ color: {T.TEXT}; }}"
                    f"QPushButton:checked {{ background: {T.BG_ELEV}; color: {T.TEXT}; font-weight: 600; }}"
                ),
            )
            b.clicked.connect(lambda _=False, k=key: self._on_click(k))
            self._group.addButton(b)
            lay.addWidget(b)
            self._keys.append(key)
            self._btns[key] = b

    def _on_click(self, key: str) -> None:
        if key != self._value:
            self._value = key
            self.changed.emit(key)

    def value(self) -> str:
        return self._value

    def set_value(self, key: str, emit: bool = False) -> None:
        if key not in self._btns:
            return
        changed = key != self._value
        self._value = key
        for k, b in self._btns.items():
            b.blockSignals(True)
            b.setChecked(k == key)
            b.blockSignals(False)
        if emit and changed:
            self.changed.emit(key)


class GeomMark(QWidget):
    """voicework 标记：圆角方块内三道声波竖条。"""

    def __init__(self, size: int = 24, on_dark: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("GeomMark")
        self._size = int(size)
        self._on_dark = bool(on_dark)
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        s = float(self._size)
        r = max(5.0, s * 0.28)
        bg = T.BG if self._on_dark else T.TEXT
        fg = T.TEXT if self._on_dark else T.BG
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(bg))
        p.drawRoundedRect(QRectF(0, 0, s, s), r, r)
        # 三道圆角竖条（中间最高，形似声波）
        bw = max(1.8, s * 0.11)
        gap = max(1.6, s * 0.10)
        heights = (0.40, 0.62, 0.40)
        total_w = bw * 3 + gap * 2
        x0 = (s - total_w) / 2.0
        p.setBrush(QColor(fg))
        for i, hf in enumerate(heights):
            h = s * hf
            x = x0 + i * (bw + gap)
            y = (s - h) / 2.0
            p.drawRoundedRect(QRectF(x, y, bw, h), bw / 2.0, bw / 2.0)
        p.end()


class ChipButton(QAbstractButton):
    """小胶囊按钮：可选前置图标 + 文案 + 可选右箭头；interactive=False 时仅作展示。"""

    def __init__(self, icon: str = "", text: str = "", chevron: bool = False,
                 interactive: bool = True, height: int = 30, icon_size: int = 14, parent=None):
        super().__init__(parent)
        self._icon = icon
        self._text = text
        self._chevron = chevron
        self._interactive = interactive
        self._icon_size = icon_size
        self._hover = False
        self.setObjectName("ChipButton")
        self.setFixedHeight(height)
        self.setFocusPolicy(Qt.NoFocus)
        if interactive:
            self.setCursor(Qt.PointingHandCursor)
        self._recalc()
        self._sync_tip()

    def _sync_tip(self) -> None:
        self.setToolTip(self._text)

    def set_text(self, text: str) -> None:
        self._text = text
        self._recalc()
        self._sync_tip()
        self.update()

    def _recalc(self) -> None:
        fm = self.fontMetrics()
        w = 20
        if self._icon:
            w += self._icon_size + 6
        w += QFontMetrics(T.qfont(12, 500, T.SANS)).horizontalAdvance(self._text)
        if self._chevron:
            w += 15
        self.setFixedWidth(max(36, w))

    def enterEvent(self, event) -> None:  # noqa: N802
        if self._interactive:
            self._hover = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self._interactive:
            if self._hover:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(T.BG_HOVER))
                p.drawRoundedRect(r, r.height() / 2.0, r.height() / 2.0)
            else:
                p.setPen(QPen(QColor(T.LINE), 1))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r, r.height() / 2.0, r.height() / 2.0)
        color = T.TEXT if self._hover else T.TEXT_2
        x = 10.0
        cy = self.height() / 2.0
        if self._icon:
            paint_icon(p, self._icon, QRectF(x, cy - self._icon_size / 2.0, self._icon_size, self._icon_size),
                       color, 1.6)
            x += self._icon_size + 6
        p.setPen(QColor(color))
        p.setFont(T.qfont(12, 500, T.SANS))
        p.drawText(QRectF(x, 0, self.width() - x - (14 if self._chevron else 8), self.height()),
                   Qt.AlignVCenter | Qt.AlignLeft, self._text)
        if self._chevron:
            paint_icon(p, "chev_dn", QRectF(self.width() - 20, cy - 5.5, 11, 11), T.TEXT_3, 1.6)
        p.end()


class Pill(QLabel):
    """小号胶囊标签（状态 / 元信息）。"""

    def __init__(self, text: str = "", tone: str = "neutral", parent=None):
        super().__init__(text, parent)
        self._tone = tone
        self.setObjectName("Pill")
        self.setAlignment(Qt.AlignCenter)
        T.bind(self, lambda w: w._apply_tone())

    def _apply_tone(self) -> None:
        bg, fg = {
            "ok": (T.OK_SOFT, T.OK),
            "warn": (T.WARN_SOFT, T.WARN),
            "err": (T.ERR_SOFT, T.ERR),
            "accent": (T.ACCENT_SOFT, T.ACCENT),
        }.get(self._tone, (T.BG_SUBTLE, T.TEXT_2))
        self.setStyleSheet(
            f"QLabel#Pill {{ background: {bg}; color: {fg}; border: none; border-radius: 9px; "
            f"padding: 2px 8px; font-family: {T.SANS_QSS}; font-size: 11.5px; }}"
        )

    def set_tone(self, tone: str) -> None:
        self._tone = tone
        if self.objectName() == "Pill":
            T.restyle(self)


def dot_label(color_key: str = "OK", size: int = 7) -> QLabel:
    """圆形状态点。"""
    lb = QLabel()
    lb.setFixedSize(size, size)
    lb.setStyleSheet(f"background: {T.c(color_key)}; border-radius: {size / 2.0}px; border: none;")
    return lb
