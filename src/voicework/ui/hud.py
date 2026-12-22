"""无边框悬浮语音条（HUD，Codex 风格圆角卡片）。

结构：麦克风圆点 + 状态/读数/文本 + 圆角电平条 + 「Esc 停止」；下方可展开工具时间线与权限确认卡片。
状态机：idle（隐藏）→ listening → thinking → acting → speaking → done / error（停留 2.6s 自动隐藏）。
位置：屏幕底部居中，距下沿 T.HUD_MARGIN_BOTTOM。
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import theme as T
from .icons import paint_icon


class Orb(QWidget):
    """状态圆点：聆听时深色实心 + 麦克风，其余为浅底图标。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(36, 36)
        self._active = False

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.SEND_BG if self._active else T.BG_SUBTLE))
        p.drawEllipse(QRectF(1, 1, 34, 34))
        if self._active:
            paint_icon(p, "stop", QRectF(10, 10, 16, 16), T.SEND_FG, 1.6)
        else:
            paint_icon(p, "mic", QRectF(10, 10, 16, 16), T.TEXT_2, 1.6)
        p.end()


class Waveform(QWidget):
    """圆角电平条：活动状态自动起伏，也可由 push(level) 驱动。"""

    def __init__(self, bars: int = 7, parent=None):
        super().__init__(parent)
        self._bars = bars
        self._levels = [0.0] * bars
        self._active = False
        self._t0 = time.monotonic()
        self.setFixedSize(bars * 4 + (bars - 1) * 3, 24)
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self.update)

    def set_active(self, active: bool) -> None:
        self._active = bool(active)
        if self._active:
            self._t0 = time.monotonic()
        self.update()

    def push(self, level: float) -> None:
        self._levels.pop(0)
        self._levels.append(max(0.0, min(1.0, level)))
        self.update()

    def reset(self) -> None:
        self._levels = [0.0] * self._bars
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._timer.stop()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        t = time.monotonic() - self._t0
        has_level = any(v > 0.02 for v in self._levels)
        p.setPen(Qt.NoPen)
        for i in range(self._bars):
            v = self._levels[i] if has_level else 0.0
            if self._active:
                ph = ((t + i * 0.09) % 0.7) / 0.7
                wave = 0.5 - 0.5 * math.cos(2 * math.pi * ph)
                v = max(v * 0.9, wave * 0.8)
            h = 4.0 + 18.0 * max(0.0, min(1.0, v))
            x = i * 7
            color = T.TEXT if self._active else T.LINE_STRONG
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x, self.height() - h, 4, h), 2, 2)
        p.end()


class HudWindow(QWidget):
    """悬浮语音条主类。信号用于把用户动作（停止 / 确认）交给上层。"""

    stopRequested = Signal()
    confirmAnswered = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("HudWindow")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.Tool
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedWidth(T.HUD_WIDTH)
        self.setStyleSheet(T.stylesheet())

        self._orb = Orb()
        self._status = QLabel("")
        self._status.setObjectName("HudStatus")
        self._meta = QLabel("")
        self._meta.setObjectName("HudMeta")
        self._wave = Waveform()
        self._stop_btn = QPushButton("Esc 停止")
        self._stop_btn.setObjectName("StopButton")
        self._stop_btn.setCursor(Qt.PointingHandCursor)
        self._stop_btn.setFocusPolicy(Qt.NoFocus)
        self._stop_btn.setFixedHeight(28)
        self._stop_btn.clicked.connect(self.stopRequested.emit)

        self._text = QLabel("")
        self._text.setObjectName("HudText")
        self._text.setWordWrap(True)
        self._text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._text.setTextInteractionFlags(Qt.NoTextInteraction)
        self._text.hide()

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(10)
        head.addWidget(self._status, 0, Qt.AlignVCenter)
        head.addWidget(self._meta, 0, Qt.AlignVCenter)
        head.addStretch(1)

        main_col = QVBoxLayout()
        main_col.setContentsMargins(0, 0, 0, 0)
        main_col.setSpacing(2)
        main_col.addLayout(head)
        main_col.addWidget(self._text)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.setAlignment(Qt.AlignVCenter)
        row.addWidget(self._orb, 0, Qt.AlignVCenter)
        row.addLayout(main_col, 1)
        row.addWidget(self._wave, 0, Qt.AlignVCenter)
        row.addWidget(self._stop_btn, 0, Qt.AlignVCenter)

        # 工具时间线
        self._tools = QListWidget()
        self._tools.setObjectName("HudTools")
        self._tools.setSelectionMode(QAbstractItemView.NoSelection)
        self._tools.setFocusPolicy(Qt.NoFocus)
        self._tools.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._tools.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._tools.setVisible(False)
        self._tools.setMaximumHeight(110)
        self._tools.setStyleSheet(
            f"QListWidget#HudTools {{ background: transparent; border: none; "
            f"border-top: 1px solid {T.LINE}; color: {T.TEXT_2}; "
            f"font-family: {T.MONO_QSS}; font-size: 11.5px; padding-top: 6px; outline: none; }}"
            f"QListWidget#HudTools::item {{ min-height: 20px; padding: 2px 2px; border: none; }}"
        )

        # 确认卡片
        self._confirm = QFrame()
        self._confirm.setObjectName("ConfirmCard")
        self._confirm.setStyleSheet(
            f"QFrame#ConfirmCard {{ background: {T.BG_SUBTLE}; border: 1px solid {T.LINE}; border-radius: 12px; }}"
        )
        self._confirm.setVisible(False)
        cl = QHBoxLayout(self._confirm)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(8)
        self._confirm_text = QLabel("")
        self._confirm_text.setWordWrap(True)
        self._confirm_text.setFont(T.qfont(13, 400, T.SANS))
        self._confirm_text.setStyleSheet(f"color: {T.TEXT}; background: transparent; border: none;")
        self._confirm_text.setObjectName("HudConfirmText")
        self._yes_btn = QPushButton("确认")
        self._yes_btn.setObjectName("PrimaryButton")
        self._yes_btn.setCursor(Qt.PointingHandCursor)
        self._yes_btn.setFocusPolicy(Qt.NoFocus)
        self._no_btn = QPushButton("取消")
        self._no_btn.setObjectName("GhostButton")
        self._no_btn.setCursor(Qt.PointingHandCursor)
        self._no_btn.setFocusPolicy(Qt.NoFocus)
        self._yes_btn.clicked.connect(lambda: self.confirmAnswered.emit(True))
        self._no_btn.clicked.connect(lambda: self.confirmAnswered.emit(False))
        cl.addWidget(self._confirm_text, 1)
        cl.addWidget(self._yes_btn, 0, Qt.AlignVCenter)
        cl.addWidget(self._no_btn, 0, Qt.AlignVCenter)

        self._body = QVBoxLayout()
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(8)
        self._body.addLayout(row)
        self._body.addWidget(self._tools)
        self._body.addWidget(self._confirm)

        card = QFrame()
        card.setObjectName("HudCard")
        card.setStyleSheet(
            f"QFrame#HudCard {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; border-radius: 18px; }}"
        )
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(34)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 26 if T.current_mode() == "light" else 110))
        card.setGraphicsEffect(shadow)
        self._card = card
        self._shadow = shadow
        cl2 = QVBoxLayout(card)
        cl2.setContentsMargins(14, 12, 14, 12)
        cl2.setSpacing(0)
        cl2.addLayout(self._body)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(0)
        root.addWidget(card)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

        self._state = "idle"
        self._state_at = 0.0
        self._assistant_mode = False
        self._text_muted = False

    # ── 主题刷新（浅色 <-> 深色切换时由 app 调用）──────────────────
    def refresh_theme(self) -> None:
        self.setStyleSheet(T.stylesheet())
        self._card.setStyleSheet(
            f"QFrame#HudCard {{ background: {T.BG_ELEV}; border: 1px solid {T.LINE_STRONG}; border-radius: 18px; }}"
        )
        self._shadow.setColor(QColor(0, 0, 0, 26 if T.current_mode() == "light" else 110))
        self._confirm.setStyleSheet(
            f"QFrame#ConfirmCard {{ background: {T.BG_SUBTLE}; border: 1px solid {T.LINE}; border-radius: 12px; }}"
        )
        self._confirm_text.setStyleSheet(
            f"color: {T.TEXT}; background: transparent; border: none; font-size: 13px;"
        )
        self._tools.setStyleSheet(
            f"QListWidget#HudTools {{ background: transparent; border: none; "
            f"border-top: 1px solid {T.LINE}; color: {T.TEXT_2}; "
            f"font-family: {T.MONO_QSS}; font-size: 11.5px; padding-top: 6px; outline: none; }}"
            f"QListWidget#HudTools::item {{ min-height: 20px; padding: 2px 2px; border: none; }}"
        )
        self._apply_text_style(self._text_muted)
        self._orb.update()
        self._wave.update()
        self.update()

    def _apply_text_style(self, muted: bool) -> None:
        self._text_muted = bool(muted)
        color = T.TEXT_3 if muted else T.TEXT
        self._text.setStyleSheet(
            f"color: {color}; font-size: 13.5px; background: transparent; border: none;"
        )

    # ── 定位 ────────────────────────────────────────────────────
    def reposition(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        h = min(max(self.height(), T.HUD_MIN_HEIGHT), T.HUD_MAX_HEIGHT)
        self.resize(T.HUD_WIDTH, h)
        x = geo.left() + (geo.width() - T.HUD_WIDTH) // 2
        y = geo.bottom() - h - T.HUD_MARGIN_BOTTOM + 1
        self.move(QPoint(x, y))

    # ── 状态切换 ────────────────────────────────────────────────
    def set_state(self, state: str, detail: str = "") -> None:
        self._state = state
        self._state_at = time.monotonic()
        labels = {
            "listening": "正在聆听…",
            "thinking": "正在理解…",
            "acting": "正在执行…",
            "speaking": "正在播报…",
            "done": "完成",
            "error": "出错了",
            "idle": "空闲",
        }
        self._status.setText(labels.get(state, state))
        self._meta.setText(detail)
        active = state in ("listening", "thinking", "acting", "speaking")
        self._stop_btn.setVisible(active)
        self._orb.set_active(state == "listening")
        self._wave.set_active(state in ("listening", "thinking", "speaking"))
        if state == "idle":
            self.hide()
            return
        self._hide_timer.stop()
        if state in ("done", "error"):
            self._hide_timer.start(2600)
        self.reposition()
        if not self.isVisible():
            self.show()

    # ── 文本更新 ────────────────────────────────────────────────
    def set_asr_partial(self, text: str) -> None:
        self._apply_text_style(True)
        self._text.setText(text)
        self._text.show()
        self.reposition()

    def set_asr_final(self, text: str) -> None:
        self._apply_text_style(False)
        self._text.setText(text)
        self._text.show()
        self.reposition()

    def append_assistant_delta(self, delta: str) -> None:
        cur = self._text.text() if self._assistant_active() else ""
        self._assistant_mode = True
        self._apply_text_style(False)
        self._text.setText(cur + delta)
        self._text.show()
        self.reposition()

    def _assistant_active(self) -> bool:
        return getattr(self, "_assistant_mode", False)

    def reset_assistant(self) -> None:
        self._assistant_mode = False

    # ── 工具时间线 ──────────────────────────────────────────────
    def add_tool(self, text: str, state: str = "run") -> None:
        icon = {"run": "…", "ok": "✓", "fail": "✗"}.get(state, "•")
        item = QListWidgetItem(f"{icon}  {text}")
        self._tools.addItem(item)
        self._tools.setVisible(True)
        self._tools.setFixedHeight(min(110, 26 * self._tools.count() + 12))
        self.reposition()

    def clear_tools(self) -> None:
        self._tools.clear()
        self._tools.setVisible(False)

    # ── 确认 ────────────────────────────────────────────────────
    def ask_confirm(self, message: str) -> None:
        self._confirm_text.setText(f"需要确认  {message}")
        self._confirm.setVisible(True)
        self.reposition()

    def hide_confirm(self) -> None:
        self._confirm.setVisible(False)
        self.reposition()

    # ── 音量 ────────────────────────────────────────────────────
    def push_level(self, level: float) -> None:
        self._wave.push(level)

    def paintEvent(self, _event) -> None:  # noqa: N802
        # 背景透明，由内部卡片绘制圆角与阴影
        pass
