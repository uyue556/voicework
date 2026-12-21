"""方向 F「几何声场」的自绘控件。

  - GeometricDevice：方形几何装置（田中一光式平面构成），随语音状态在
    待机 / 聆听 / 思考 / 执行 / 播报 / 完成 之间插值变形；
  - MeterWidget：底部 8 根方形电平条；
  - GeomMark：品牌四格几何标记；
  - VerticalText：竖排粗宋标题 / 竖排等宽副题；
  - ListenButton / MicButton / ToggleSwitch / NavButton / BrandButton / StatChip。

全部方角、无阴影、无 emoji；动画用 33ms 定时器按时间驱动。
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QAbstractButton, QPushButton, QWidget

from . import theme as T

GEOM_STATES = ("idle", "listening", "thinking", "acting", "speaking", "done")
# 装置视觉状态：done / error 回到待机构成
_DEVICE_ALIAS = {"done": "idle", "error": "idle"}


def _ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _mix_box(a: tuple, b: tuple, t: float) -> tuple:
    return tuple(_lerp(a[i], b[i], t) for i in range(4))


def _lerp_corner(a: str, b: str, t: float) -> str:
    return a if t < 0.5 else b


def _disc_path(cx: float, cy: float, rx: float, ry: float, a0: float, a1: float) -> QPainterPath:
    """扇形路径（屏幕坐标：0° 右、90° 下）。"""
    path = QPainterPath()
    path.moveTo(cx, cy)
    steps = 28
    for i in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        path.lineTo(cx + rx * math.cos(a), cy + ry * math.sin(a))
    path.closeSubpath()
    return path


def _quadrant_path(box: tuple, corner: str) -> QPainterPath:
    """CSS border-radius:100% 单圆角 → 以对角为圆心的四分之一椭圆。"""
    x, y, w, h = box
    if corner == "BL":      # 圆角在左下 → 圆心右上，覆盖左下
        return _disc_path(x + w, y, w, h, 90, 180)
    if corner == "TR":      # 圆角在右上 → 圆心左下，覆盖右上
        return _disc_path(x, y + h, w, h, 270, 360)
    if corner == "TL":      # 圆角在左上 → 圆心右下，覆盖左上
        return _disc_path(x + w, y + h, w, h, 180, 270)
    return _disc_path(x, y, w, h, 0, 90)   # BR


def _rounded_rect_path(box: tuple) -> QPainterPath:
    x, y, w, h = box
    path = QPainterPath()
    path.addRect(QRectF(x, y, w, h))
    return path


# ── 装置构成（单位坐标 0..1）──────────────────────────────────
_BASE = {
    "pa": (0.0, 0.0, 0.5, 0.5),
    "pb": (0.5, 0.0, 0.5, 0.5),
    "pc": (0.0, 0.5, 0.5, 0.5),
    "pd": (0.5, 0.5, 0.5, 0.5),
    "eye": (0.125, 0.125, 0.25, 0.25),
    "pn": (0.375, 0.375, 0.125, 0.125),
    "reel": (0.25, 0.25, 0.5, 0.5),
}

_CORNERS = {"pb": "BL", "pc": "TR", "pn": "BL", "dr": "TR", "db": "TL"}


_DEFAULT_OP = {k: (0.0 if k == "reel" else 1.0) for k in _BASE}


def _targets(state: str) -> dict[str, tuple[tuple, float, str]]:
    """每个视觉状态：[name][(geom, opacity, corner)]。"""
    g = {k: v for k, v in _BASE.items()}
    op = dict(_DEFAULT_OP)
    pn_corner = "BL"
    if state == "listening":
        g["pa"] = (0.0, 0.0, 0.5, 1.0)
        g["eye"] = (0.07, 0.32, 0.36, 0.36)
        op["pc"] = 0.0
    elif state == "thinking":
        g["pa"] = (0.0, 0.0, 0.25, 0.25)
        g["pb"] = (0.25, 0.0, 0.75, 0.75)
        g["pd"] = (0.0, 0.75, 0.25, 0.25)
        op["eye"] = 0.0
        op["pc"] = 0.0
        op["pn"] = 0.0
        op["reel"] = 1.0
    elif state == "acting":
        g["pa"] = (0.0, 0.0, 0.25, 0.25)
        g["pn"] = (0.25, 0.25, 0.25, 0.25)
        op["eye"] = 0.0
        pn_corner = "RECT"
    out = {}
    for k in _BASE:
        corner = "RECT" if (k == "pn" and pn_corner == "RECT") else _CORNERS.get(k, "RECT")
        out[k] = (g[k], op[k], corner)
    return out


class GeometricDevice(QWidget):
    """方形几何装置：方 / 圆 / 四分之一圆 / 风车。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("GeometricDevice")
        self.setMinimumSize(240, 240)
        self._state = "idle"
        self._t0 = time.monotonic()
        self._cur: dict[str, list] = {k: list(v) for k, v in _BASE.items()}
        self._from: dict[str, list] = {k: list(v) for k, v in _BASE.items()}
        self._to: dict[str, list] = {k: list(v) for k, v in _BASE.items()}
        self._gt: dict[str, float] = {k: 1.0 for k in _BASE}
        self._op: dict[str, float] = dict(_DEFAULT_OP)
        self._op_from: dict[str, float] = dict(_DEFAULT_OP)
        self._op_to: dict[str, float] = dict(_DEFAULT_OP)
        self._op_t: dict[str, float] = {k: 1.0 for k in _BASE}
        self._corner_from: dict[str, str] = {k: _CORNERS.get(k, "RECT") for k in _BASE}
        self._corner_to: dict[str, str] = dict(self._corner_from)
        self._cur_corner: dict[str, str] = dict(self._corner_from)
        self._pn_scale = 1.0
        self._pn_t = 1.0
        self._last = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    # ── 状态 ────────────────────────────────────────────────────
    def set_state(self, state: str) -> None:
        state = _DEVICE_ALIAS.get(state, state)
        if state not in GEOM_STATES:
            state = "idle"
        if state == self._state:
            return
        prev = self._state
        self._state = state
        self._t0 = time.monotonic()
        tgt = _targets(state)
        for k, (geom, op, corner) in tgt.items():
            self._from[k] = list(self._cur[k])
            self._to[k] = list(geom)
            self._gt[k] = 0.0
            self._op_from[k] = self._op[k]
            self._op_to[k] = op
            self._op_t[k] = 0.0
            self._corner_from[k] = self._cur_corner.get(k, corner)
            self._corner_to[k] = corner
        self._cur_corner = dict(self._corner_to)
        if state == "acting" and prev != "acting":
            self._pn_scale = 0.45
            self._pn_t = 0.0
        elif state != "acting":
            self._pn_scale = 1.0
            self._pn_t = 1.0
        self.update()

    @property
    def state(self) -> str:
        return self._state

    # ── 生命周期 ────────────────────────────────────────────────
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._last = time.monotonic()
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._timer.stop()

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.1, max(0.0, now - self._last))
        self._last = now
        changed = False
        for k in self._cur:
            if self._gt[k] < 1.0:
                self._gt[k] = min(1.0, self._gt[k] + dt / 0.55)
                self._cur[k] = list(_mix_box(self._from[k], self._to[k], _ease_out(self._gt[k])))
                changed = True
            if self._op_t[k] < 1.0:
                self._op_t[k] = min(1.0, self._op_t[k] + dt / 0.35)
                self._op[k] = _lerp(self._op_from[k], self._op_to[k], self._op_t[k])
                changed = True
        if self._pn_t < 1.0:
            self._pn_t = min(1.0, self._pn_t + dt / 0.55)
            self._pn_scale = _lerp(0.45, 1.0, _ease_out(self._pn_t))
            changed = True
        if changed or self._state in ("listening", "thinking", "acting", "speaking"):
            self.update()

    # ── 绘制 ────────────────────────────────────────────────────
    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(T.PAPER))
        S = min(self.width(), self.height())
        ox = (self.width() - S) / 2.0
        oy = (self.height() - S) / 2.0
        now = time.monotonic()
        t_state = now - self._t0

        def px(box):
            return (ox + box[0] * S, oy + box[1] * S, box[2] * S, box[3] * S)

        def solid(geom, color, alpha, corner="RECT"):
            b = px(geom)
            c = QColor(color)
            c.setAlphaF(max(0.0, min(1.0, alpha)))
            p.setPen(Qt.NoPen)
            p.setBrush(c)
            if corner == "RECT":
                p.drawRect(QRectF(*b))
            elif corner == "CIRCLE":
                p.drawEllipse(QRectF(*b))
            else:
                p.drawPath(_quadrant_path(b, corner))

        # pa 红块
        solid(self._cur["pa"], T.RED, self._op["pa"])
        # pb / pc 大黑扇
        solid(self._cur["pb"], T.INK, self._op["pb"], _CORNERS["pb"])
        solid(self._cur["pc"], T.INK, self._op["pc"], _CORNERS["pc"])
        # pd 黄块 + 内部红扇 / 黑扇（随 pd 缩放）
        pd = self._cur["pd"]
        solid(pd, T.YELLOW, self._op["pd"])
        dr = (pd[0], pd[1], pd[2] * 0.5, pd[3] * 0.5)
        db = (pd[0] + pd[2] * 0.5, pd[1] + pd[3] * 0.5, pd[2] * 0.5, pd[3] * 0.5)
        solid(dr, T.RED, self._op["pd"], _CORNERS["dr"])
        solid(db, T.INK, self._op["pd"], _CORNERS["db"])
        # eye 纸色圆（聆听 / 播报时呼吸缩放）
        eye = list(self._cur["eye"])
        pulse = 0.0
        if self._state == "listening":
            pulse = 0.03 * (0.5 - 0.5 * math.cos(2 * math.pi * t_state / 1.4))
        elif self._state == "speaking":
            pulse = 0.03 * (0.5 - 0.5 * math.cos(2 * math.pi * t_state / 0.8))
        if pulse > 0.0 and eye[2] > 0.01:
            cx, cy = eye[0] + eye[2] / 2, eye[1] + eye[3] / 2
            eye[2] *= 1 + pulse
            eye[3] *= 1 + pulse
            eye[0], eye[1] = cx - eye[2] / 2, cy - eye[3] / 2
        if self._op["eye"] > 0.0:
            solid(eye, T.PAPER, self._op["eye"], "CIRCLE")
        # pn 钢蓝小块（执行中落位缩放）
        pn = list(self._cur["pn"])
        corner = _lerp_corner(self._corner_from.get("pn", "BL"), self._corner_to.get("pn", "BL"), self._gt["pn"])
        if self._pn_scale != 1.0:
            cx, cy = pn[0] + pn[2] / 2, pn[1] + pn[3] / 2
            w2, h2 = pn[2] * self._pn_scale, pn[3] * self._pn_scale
            pn = [cx - w2 / 2, cy - h2 / 2, w2, h2]
        if self._op["pn"] > 0.0:
            solid(pn, T.BLUE, self._op["pn"], corner)
        # reel 旋转四色风车（思考中）
        reel_op = self._op["reel"]
        if reel_op > 0.01:
            b = px(self._cur["reel"])
            cx, cy = b[0] + b[2] / 2, b[1] + b[3] / 2
            angle = -(now * 360.0 / 6.5) % 360.0
            grad = QConicalGradient(QPointF(cx, cy), angle)
            grad.setColorAt(0.0, QColor(T.INK))
            grad.setColorAt(0.2499, QColor(T.INK))
            grad.setColorAt(0.25, QColor(T.PAPER))
            grad.setColorAt(0.4999, QColor(T.PAPER))
            grad.setColorAt(0.5, QColor(T.RED))
            grad.setColorAt(0.7499, QColor(T.RED))
            grad.setColorAt(0.75, QColor(T.YELLOW))
            grad.setColorAt(1.0, QColor(T.YELLOW))
            path = QPainterPath()
            path.addEllipse(QRectF(*b))
            p.save()
            p.setOpacity(max(0.0, min(1.0, reel_op)))
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawPath(path)
            p.restore()
        # pulses 播报：纸色圆眼向外送两圈声波
        if self._state == "speaking":
            cx, cy = ox + 0.25 * S, oy + 0.25 * S
            pen_w = max(2.0, 5.0 * S / 400.0)
            for k, color in ((0, T.YELLOW), (1, T.RED)):
                ph = ((t_state + k * 0.85) % 1.7) / 1.7
                scale = 0.86 + (3.3 - 0.86) * _ease_out(ph)
                alpha = 0.95 * (1.0 - ph)
                r = 0.125 * S * scale
                c = QColor(color)
                c.setAlphaF(max(0.0, alpha))
                p.setPen(QPen(c, pen_w))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(QPointF(cx, cy), r, r)
        p.end()


# ── 底部 8 根方形电平条 ────────────────────────────────────────
class MeterWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MeterWidget")
        self._bars = 8
        self._state = "idle"
        self._t0 = time.monotonic()
        self.setFixedSize(self._bars * 11 + (self._bars - 1) * 7, 30)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self.update)

    def set_state(self, state: str) -> None:
        self._state = state
        self._t0 = time.monotonic()
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._state in ("listening", "thinking", "acting", "speaking") and not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._timer.stop()

    def _height(self, i: int, t: float) -> float:
        st = self._state
        if st in ("listening", "speaking"):
            dur = 0.55 if st == "listening" else 0.42
            delay = -0.09 * i if st == "listening" else -0.07 * i
            ph = ((t + delay) % dur) / dur
            ping = 0.5 - 0.5 * math.cos(2 * math.pi * ph)
            return 6.0 + 24.0 * ping
        if st == "thinking":
            delay = -0.16 * i
            ph = ((t + delay) % 2.0) / 2.0
            ping = 0.5 - 0.5 * math.cos(2 * math.pi * ph)
            return 8.0 + 10.0 * ping
        if st == "acting":
            ph = ((t - 0.12 * i) % 1.2) / 1.2
            if ph < 0.15:
                return 6.0 + 24.0 * (ph / 0.15)
            if ph < 0.60:
                return 30.0
            if ph < 0.75:
                return 30.0 - 24.0 * ((ph - 0.60) / 0.15)
            return 6.0
        return 12.0

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        t = time.monotonic() - self._t0
        color = {
            "listening": T.RED_DEEP,
            "speaking": T.RED_DEEP,
            "acting": T.BLUE,
        }.get(self._state, T.INK)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        for i in range(self._bars):
            h = self._height(i, t)
            x = i * (11 + 7)
            p.drawRect(QRectF(x, self.height() - h, 11, h))
        p.end()


# ── 品牌四格几何标记 ──────────────────────────────────────────
class GeomMark(QWidget):
    def __init__(self, size: int = 24, on_dark: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("GeomMark")
        self._size = size
        self._on_dark = on_dark
        self.setFixedSize(size, size)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        S = float(self._size)
        gap = max(2.0, S / 12.0)
        c = (S - gap) / 2.0
        ink = T.PAPER if self._on_dark else T.INK
        boxes = [
            ((0.0, 0.0, c, c), T.RED, "RECT"),
            ((c + gap, 0.0, c, c), ink, "BL"),
            ((0.0, c + gap, c, c), ink, "TR"),
            ((c + gap, c + gap, c, c), T.YELLOW, "RECT"),
        ]
        p.setPen(Qt.NoPen)
        for box, color, corner in boxes:
            p.setBrush(QColor(color))
            if corner == "RECT":
                p.drawRect(QRectF(*box))
            else:
                p.drawPath(_quadrant_path(box, corner))
        p.end()


# ── 竖排文字 ──────────────────────────────────────────────────
class VerticalText(QWidget):
    """竖排：中文正立，西文旋转 90°（等同 CSS writing-mode: vertical-rl）。"""

    def __init__(self, text: str, px: int = 82, weight: int = 900, family: str = T.SERIF_BLACK,
                 color: str = T.INK, spacing: float = 1.12, tracking: float = 0.05, parent=None):
        super().__init__(parent)
        self.setObjectName("VerticalText")
        self._text = text
        self._font = T.qfont(px, weight, family)
        self._color = QColor(color)
        self._step = px * spacing
        self._char_step = px * (1.0 + tracking)
        self.setFixedSize(px + 6, int(len(text) * self._step) + 6)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setFont(self._font)
        p.setPen(self._color)
        fm = p.fontMetrics()
        cx = self.width() / 2.0
        y = 4.0
        for ch in self._text:
            cy = y + self._step / 2.0
            if ch == " ":
                y += self._char_step * 0.6
                continue
            if ord(ch) < 128:
                # 西文 / 符号：顺时针旋转 90°
                p.save()
                p.translate(cx, cy)
                p.rotate(90)
                p.drawText(QRectF(-self._step, -self._char_step / 2, self._step, self._char_step),
                           Qt.AlignCenter, ch)
                p.restore()
                y += self._char_step
            else:
                p.drawText(QRectF(0, y, self.width(), self._step), Qt.AlignCenter, ch)
                y += self._char_step
        p.end()


# ── 按钮：开始聆听（红底方块 + 文字）──────────────────────────
class ListenButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ListenButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(48)
        self._text = "开始聆听"
        self._stop = False
        self._hover = False
        self.setFlat(True)
        self.setStyleSheet("QPushButton#ListenButton { border: none; background: transparent; }")
        self.setMinimumWidth(170)

    def set_stop(self, stop: bool, text: str | None = None) -> None:
        self._stop = bool(stop)
        self._text = text or ("停止聆听" if stop else "开始聆听")
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(190, 48)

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
        p.setRenderHint(QPainter.Antialiasing)
        if self._stop:
            bg = "#000000" if self._hover else T.INK
        else:
            bg = T.RED_HOVER if self._hover else T.RED_DEEP
        p.fillRect(self.rect(), QColor(bg))
        # 左侧 9×9 纸色方块
        p.fillRect(QRectF(26, (self.height() - 9) / 2.0, 9, 9), QColor(T.PAPER))
        p.setPen(QColor(T.PAPER))
        p.setFont(T.qfont(15, 600, T.SANS))
        p.drawText(QRectF(45, 0, self.width() - 55, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self._text)
        p.end()


# ── 方形麦克风按钮（自绘线性话筒）──────────────────────────────
class MicButton(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MicButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(40, 40)
        self._active = False
        self._hover = False

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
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
        p.setRenderHint(QPainter.Antialiasing)
        if self._active:
            bg = T.INK
        else:
            bg = T.RED_HOVER if self._hover else T.RED_DEEP
        p.fillRect(self.rect(), QColor(bg))
        pen = QPen(QColor(T.PAPER), 2.0)
        pen.setCapStyle(Qt.FlatCap)
        pen.setJoinStyle(Qt.MiterJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        # 话筒：矩形 + 弧 + 立杆 + 底座（18×18 居中，方头）
        s = 1.0
        x0 = self.width() / 2.0
        y0 = self.height() / 2.0 - 9 * s
        p.drawRoundedRect(QRectF(x0 - 3.2 * s, y0 + 0.5 * s, 6.4 * s, 10.5 * s), 2.4, 2.4)
        p.drawArc(QRectF(x0 - 6.5 * s, y0 + 3.5 * s, 13 * s, 11.5 * s), 180 * 16, 180 * 16)
        p.drawLine(QPointF(x0, y0 + 13.0 * s), QPointF(x0, y0 + 16.5 * s))
        p.drawLine(QPointF(x0 - 4.0 * s, y0 + 16.5 * s), QPointF(x0 + 4.0 * s, y0 + 16.5 * s))
        p.end()


# ── 方角开关（墨色）───────────────────────────────────────────
class ToggleSwitch(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ToggleSwitch")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(46, 26)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        if self.isChecked():
            p.setPen(QPen(QColor(T.INK), 1.5))
            p.setBrush(QColor(T.INK))
            p.drawRect(r)
            p.fillRect(QRectF(24, 5, 16, 16), QColor(T.PAPER))
        else:
            p.setPen(QPen(QColor(T.INK), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)
            p.fillRect(QRectF(5, 5, 16, 16), QColor(T.INK))
        p.end()


# ── 报头导航 / 品牌按钮 / 状态指示灯 ───────────────────────────
class NavButton(QPushButton):
    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName("NavButton")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(58)
        self.setStyleSheet(
            f"QPushButton#NavButton {{ background: transparent; border: none; padding: 0 18px; "
            f"color: {T.MUTED}; font-family: '{T.SANS}'; font-size: 14px; font-weight: 500; }}"
            f"QPushButton#NavButton:hover {{ color: {T.INK}; }}"
            f"QPushButton#NavButton:checked {{ color: {T.INK}; font-weight: 700; }}"
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self.isChecked():
            p = QPainter(self)
            p.fillRect(QRectF(18, self.height() - 4, self.width() - 36, 4), QColor(T.RED))
            p.end()


class BrandButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("BrandButton")
        self.setCursor(Qt.PointingHandCursor)
        self.setFlat(True)
        self.setStyleSheet("QPushButton#BrandButton { border: none; background: transparent; }")
        self.setFixedHeight(58)
        self.setMinimumWidth(210)


class StatChip(QWidget):
    """报头右侧状态：8×8 色块 + 文案。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("StatChip")
        self._text = text
        self._state = "off"
        self.setStyleSheet("background: transparent;")

    def set_stat(self, state: str, text: str) -> None:
        self._state = state
        self._text = text
        self.updateGeometry()
        self.update()

    def _color(self) -> str:
        return {"ok": T.BLUE, "warn": T.YELLOW, "error": T.RED}.get(self._state, T.LINE)

    def sizeHint(self) -> QSize:  # noqa: N802
        fm = self.fontMetrics()
        return QSize(8 + 7 + fm.horizontalAdvance(self._text) + 2, 24)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(QRectF(0, (self.height() - 8) / 2.0, 8, 8), QColor(self._color()))
        p.setPen(QColor(T.INK_2))
        p.setFont(T.qfont(13, 400, T.SANS))
        p.drawText(QRectF(15, 0, self.width() - 15, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self._text)
        p.end()
