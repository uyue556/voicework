"""细线矢量图标（24×24 网格，QPainter 绘制，无 emoji、无外链资源）。

``paint_icon(painter, name, rect, color, stroke=1.6)`` 把图标画进任意矩形。
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen

NAMES = (
    "plus", "mic", "board", "search", "gear", "plug", "info", "folder", "chev", "chev_dn",
    "moon", "sun", "panel", "arrow_up", "route", "spark", "copy", "speaker", "redo",
    "check", "x", "alert", "clock", "terminal", "file", "more", "dot", "send", "stop",
)


def paint_icon(p: QPainter, name: str, rect: QRectF, color, stroke: float = 1.6) -> None:
    """在 rect 内绘制名为 name 的线条图标（图形在 24×24 坐标系内定义）。"""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.translate(rect.x(), rect.y())
    s = min(rect.width(), rect.height()) / 24.0
    p.scale(s, s)
    pen = QPen(QColor(color))
    pen.setWidthF(float(stroke))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    def line(x1, y1, x2, y2):
        p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

    def poly(points, close=False):
        path = QPainterPath()
        path.moveTo(*points[0])
        for pt in points[1:]:
            path.lineTo(*pt)
        if close:
            path.closeSubpath()
        p.drawPath(path)

    def circle(cx, cy, r):
        p.drawEllipse(QPointF(cx, cy), r, r)

    def rrect(x, y, w, h, r):
        p.drawRoundedRect(QRectF(x, y, w, h), r, r)

    if name == "plus":
        line(12, 5, 12, 19)
        line(5, 12, 19, 12)
    elif name == "mic":
        rrect(8.8, 2.8, 6.4, 11.2, 3.2)
        path = QPainterPath()
        path.arcMoveTo(QRectF(5, 8.4, 14, 11.2), 180)
        path.arcTo(QRectF(5, 8.4, 14, 11.2), 180, 180)
        p.drawPath(path)
        line(12, 19.6, 12, 22)
        line(8.6, 22, 15.4, 22)
    elif name == "board":
        rrect(3, 4, 7, 16, 2)
        rrect(14, 4, 7, 10, 2)
    elif name == "search":
        circle(10.8, 10.8, 6.6)
        line(15.8, 15.8, 20.4, 20.4)
    elif name == "gear":
        pts = []
        for i in range(16):
            a = math.radians(i * 22.5 - 90)
            r = 8.6 if i % 2 == 0 else 6.4
            pts.append((12 + r * math.cos(a), 12 + r * math.sin(a)))
        poly(pts, close=True)
        circle(12, 12, 2.7)
    elif name == "plug":
        line(9, 3, 9, 8)
        line(15, 3, 15, 8)
        path = QPainterPath()
        path.moveTo(6.5, 8)
        path.lineTo(17.5, 8)
        path.lineTo(17.5, 12)
        path.arcTo(QRectF(6.5, 9, 11, 9), 0, -180)
        path.closeSubpath()
        p.drawPath(path)
        line(12, 18, 12, 21.5)
    elif name == "info":
        circle(12, 12, 8.6)
        line(12, 11, 12, 16)
        dot = QPen(QColor(color), float(stroke) + 1.2, Qt.SolidLine, Qt.RoundCap)
        p.setPen(dot)
        line(12, 7.6, 12, 7.7)
    elif name == "folder":
        path = QPainterPath()
        path.moveTo(3, 7.5)
        path.lineTo(3, 18.5)
        path.quadTo(3, 20, 4.5, 20)
        path.lineTo(19.5, 20)
        path.quadTo(21, 20, 21, 18.5)
        path.lineTo(21, 9.5)
        path.quadTo(21, 8, 19.5, 8)
        path.lineTo(12, 8)
        path.lineTo(10, 5.5)
        path.quadTo(9.6, 5, 9, 5)
        path.lineTo(4.5, 5)
        path.quadTo(3, 5, 3, 7.5)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "chev":
        poly([(9.5, 6), (15.5, 12), (9.5, 18)])
    elif name == "chev_dn":
        poly([(6.5, 9.5), (12, 15), (17.5, 9.5)])
    elif name == "moon":
        path = QPainterPath()
        path.moveTo(20, 14.2)
        path.cubicTo(19, 18.6, 15.2, 21, 11.4, 20.4)
        path.cubicTo(7.2, 19.8, 4, 16.2, 4, 12)
        path.cubicTo(4, 7.6, 7.4, 4, 11.8, 4)
        path.cubicTo(8.8, 8, 9.6, 13.4, 14.2, 15.4)
        path.cubicTo(16, 16.2, 18.2, 16, 20, 14.2)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "sun":
        circle(12, 12, 3.8)
        for k in range(8):
            a = math.radians(k * 45)
            line(12 + 7.2 * math.cos(a), 12 + 7.2 * math.sin(a),
                 12 + 9.6 * math.cos(a), 12 + 9.6 * math.sin(a))
    elif name == "panel":
        rrect(3, 4, 18, 16, 3)
        line(15, 4, 15, 20)
    elif name == "arrow_up":
        line(12, 19, 12, 5.5)
        poly([(6.2, 11.3), (12, 5.5), (17.8, 11.3)])
    elif name == "send":
        line(12, 19, 12, 5.5)
        poly([(6.2, 11.3), (12, 5.5), (17.8, 11.3)])
    elif name == "route":
        path = QPainterPath()
        path.moveTo(3, 7)
        path.lineTo(7, 7)
        path.cubicTo(11, 7, 12.5, 17, 16.5, 17)
        path.lineTo(21, 17)
        p.drawPath(path)
        poly([(17.5, 5), (20.5, 7), (17.5, 9)])
        poly([(17.5, 14.6), (20.5, 17), (17.5, 19.4)])
    elif name == "spark":
        path = QPainterPath()
        path.moveTo(12, 3)
        path.quadTo(12.8, 9.4, 14.6, 11)
        path.quadTo(16.6, 12, 20.5, 12)
        path.quadTo(16.2, 12.6, 14.6, 13.6)
        path.quadTo(12.9, 14.8, 12, 21)
        path.quadTo(11.3, 14.8, 9.6, 13.6)
        path.quadTo(8, 12.6, 3.5, 12)
        path.quadTo(7.8, 11.6, 9.5, 10.6)
        path.quadTo(11.2, 9.4, 12, 3)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "copy":
        rrect(9, 9, 11, 11, 2.4)
        path = QPainterPath()
        path.moveTo(5.5, 15)
        path.lineTo(5.5, 6.5)
        path.quadTo(5.5, 4.8, 7.2, 4.8)
        path.lineTo(15.5, 4.8)
        p.drawPath(path)
    elif name == "speaker":
        poly([(4, 9.5), (7.5, 9.5), (12.5, 5.5), (12.5, 18.5), (7.5, 14.5), (4, 14.5)], close=True)
        path = QPainterPath()
        path.arcMoveTo(QRectF(9.2, 8.4, 7, 7.2), -55)
        path.arcTo(QRectF(9.2, 8.4, 7, 7.2), -55, 110)
        p.drawPath(path)
        path2 = QPainterPath()
        path2.arcMoveTo(QRectF(8, 5, 11.5, 14), -55)
        path2.arcTo(QRectF(8, 5, 11.5, 14), -55, 110)
        p.drawPath(path2)
    elif name == "redo":
        path = QPainterPath()
        path.arcMoveTo(QRectF(4, 5, 15, 15), 50)
        path.arcTo(QRectF(4, 5, 15, 15), 50, 290)
        p.drawPath(path)
        poly([(15.6, 4.2), (19, 7.4), (15.4, 10.4)])
    elif name == "check":
        poly([(5, 12.6), (9.8, 17.4), (19, 7.4)])
    elif name == "x":
        line(6.4, 6.4, 17.6, 17.6)
        line(17.6, 6.4, 6.4, 17.6)
    elif name == "alert":
        poly([(12, 3.8), (21, 19.5), (3, 19.5)], close=True)
        line(12, 9.5, 12, 14.2)
        dot = QPen(QColor(color), float(stroke) + 1.2, Qt.SolidLine, Qt.RoundCap)
        p.setPen(dot)
        line(12, 17, 12, 17.1)
    elif name == "clock":
        circle(12, 12, 8.6)
        poly([(12, 7.4), (12, 12.2), (15.2, 14.2)])
    elif name == "terminal":
        poly([(5, 8), (9.2, 12), (5, 16)])
        line(12, 16.4, 19, 16.4)
    elif name == "file":
        path = QPainterPath()
        path.moveTo(6, 3.5)
        path.lineTo(13.6, 3.5)
        path.lineTo(18.5, 8.4)
        path.lineTo(18.5, 20.5)
        path.lineTo(6, 20.5)
        path.closeSubpath()
        p.drawPath(path)
        poly([(13.6, 3.5), (13.6, 8.4), (18.5, 8.4)])
    elif name == "more":
        for cx in (5.5, 12, 18.5):
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(cx, 12), 1.25, 1.25)
        p.setBrush(Qt.NoBrush)
    elif name == "dot":
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(12, 12), 4.5, 4.5)
    elif name == "stop":
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(6.5, 6.5, 11, 11), 2.4, 2.4)
    p.restore()
