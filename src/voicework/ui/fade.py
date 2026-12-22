"""换肤淡入过渡：旧画面截图覆盖在新界面上做短暂交叉淡出，避免颜色硬切。"""
from __future__ import annotations

from PySide6.QtCore import Property, QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget

FADE_MS = 160


class ThemeFade(QWidget):
    """盖在主窗口内容区上的一层旧画面，透明度 1 → 0 后自动销毁。"""

    def __init__(self, parent: QWidget, pixmap: QPixmap, duration: int = FADE_MS):
        super().__init__(parent)
        self._pix = pixmap
        self._alpha = 1.0
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setGeometry(parent.rect())
        self._anim = QPropertyAnimation(self, b"alpha", self)
        self._anim.setDuration(max(60, int(duration)))
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._done)

    def start(self) -> None:
        self.show()
        self.raise_()
        self._anim.start()

    def start_fade(self) -> None:
        """开始淡出（可先 mask() 盖住换肤过程，换完再调用）。"""
        self.raise_()
        self._anim.start()

    def _done(self) -> None:
        self.hide()
        self.deleteLater()

    def _get_alpha(self) -> float:
        return self._alpha

    def _set_alpha(self, value: float) -> None:
        self._alpha = max(0.0, min(1.0, float(value)))
        self.update()

    alpha = Property(float, _get_alpha, _set_alpha)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setOpacity(self._alpha)
        p.drawPixmap(self.rect(), self._pix)
        p.end()

    @classmethod
    def _host(cls, parent: QWidget) -> QWidget:
        if hasattr(parent, "centralWidget") and parent.centralWidget() is not None:
            return parent.centralWidget()
        return parent

    @classmethod
    def _clear(cls, host: QWidget) -> None:
        for old in host.findChildren(cls):
            try:
                old.hide()
                old.deleteLater()
            except Exception:  # noqa: BLE001
                pass

    @classmethod
    def mask(cls, parent: QWidget, pixmap: QPixmap) -> "ThemeFade":
        """先用旧画面截图盖住窗口（换肤前调用），返回覆盖层实例。"""
        host = cls._host(parent)
        cls._clear(host)
        layer = cls(host, pixmap)
        layer.show()
        layer.raise_()
        layer.repaint()
        return layer

    @classmethod
    def play(cls, parent: QWidget, pixmap: QPixmap, duration: int = FADE_MS) -> "ThemeFade":
        """盖住并立即播淡化；同父窗口下只保留最新一层。"""
        layer = cls.mask(parent, pixmap)
        layer._anim.setDuration(max(60, int(duration)))
        layer.start_fade()
        return layer
