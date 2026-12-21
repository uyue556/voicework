"""无边框悬浮语音条（HUD，方向 F 几何声场）。

墨色方角条：左侧四格几何标记 + 衬线状态 + 等宽读数 + 文本；右侧方形电平条 + 「停止 Esc」。
状态机：idle（隐藏）→ listening → thinking → acting → speaking → done / error（停留 2.6s 自动隐藏）。
位置：屏幕底部居中、距下沿 88px。
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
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
from .f_widgets import GeomMark


class Waveform(QWidget):
    """9 根方形电平条：活动状态自动起伏，也可由 push(level) 驱动。"""

    def __init__(self, bars: int = 9, parent=None):
        super().__init__(parent)
        self._bars = bars
        self._levels = [0.0] * bars
        self._active = False
        self._t0 = time.monotonic()
        self.setFixedSize(bars * 4 + (bars - 1) * 3, 26)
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
        t = time.monotonic() - self._t0
        has_level = any(v > 0.02 for v in self._levels)
        for i in range(self._bars):
            v = self._levels[i] if has_level else 0.0
            if self._active:
                ph = ((t + i * 0.09) % 0.7) / 0.7
                wave = 0.5 - 0.5 * math.cos(2 * math.pi * ph)
                v = max(v * 0.9, wave * 0.8)
            h = 5.0 + 19.0 * max(0.0, min(1.0, v))
            x = i * 7
            color = T.YELLOW if (i % 3 == 2) else T.ON_INK_MUTED
            p.fillRect(QRectF(x, self.height() - h, 4, h), QColor(color))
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

        self._mark = GeomMark(26, on_dark=True)
        self._status = QLabel("")
        self._status.setObjectName("HudStatus")
        self._meta = QLabel("")
        self._meta.setObjectName("HudMeta")
        self._wave = Waveform()
        self._stop_btn = QPushButton("停止 Esc")
        self._stop_btn.setObjectName("StopButton")
        self._stop_btn.setCursor(Qt.PointingHandCursor)
        self._stop_btn.setFixedHeight(34)
        self._stop_btn.clicked.connect(self.stopRequested.emit)

        # 文本（草稿 / 定稿 / 回复）
        self._text = QLabel("")
        self._text.setObjectName("HudText")
        self._text.setWordWrap(True)
        self._text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._text.setTextInteractionFlags(Qt.NoTextInteraction)
        self._text.hide()

        top_line = QHBoxLayout()
        top_line.setContentsMargins(0, 0, 0, 0)
        top_line.setSpacing(10)
        top_line.addWidget(self._status, 0, Qt.AlignVCenter)
        top_line.addWidget(self._meta, 0, Qt.AlignVCenter)
        top_line.addStretch(1)

        main_col = QVBoxLayout()
        main_col.setContentsMargins(0, 0, 0, 0)
        main_col.setSpacing(2)
        main_col.addLayout(top_line)
        main_col.addWidget(self._text)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        row.setAlignment(Qt.AlignTop)
        row.addWidget(self._mark, 0, Qt.AlignTop)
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
        self._tools.setMaximumHeight(120)
        self._tools.setStyleSheet(
            f"QListWidget#HudTools {{ background: transparent; border: none; "
            f"border-top: 1px solid {T.ON_INK_LINE}; color: {T.ON_INK_MUTED}; "
            f"font-family: '{T.MONO}'; font-size: 12px; padding-top: 6px; }}"
            f"QListWidget#HudTools::item {{ min-height: 22px; padding: 2px 2px; }}"
        )

        # 确认卡片
        self._confirm = QFrame()
        self._confirm.setObjectName("ConfirmCard")
        self._confirm.setVisible(False)
        cl = QHBoxLayout(self._confirm)
        cl.setContentsMargins(12, 10, 12, 10)
        cl.setSpacing(10)
        self._confirm_text = QLabel("")
        self._confirm_text.setWordWrap(True)
        self._confirm_text.setStyleSheet(f"color: {T.PAPER}; font-size: 14px; background: transparent;")
        self._yes_btn = QPushButton("确认")
        self._yes_btn.setObjectName("PrimaryButton")
        self._yes_btn.setCursor(Qt.PointingHandCursor)
        self._no_btn = QPushButton("取消")
        self._no_btn.setObjectName("GhostButton")
        self._no_btn.setCursor(Qt.PointingHandCursor)
        self._yes_btn.clicked.connect(lambda: self.confirmAnswered.emit(True))
        self._no_btn.clicked.connect(lambda: self.confirmAnswered.emit(False))
        cl.addWidget(self._confirm_text, 1)
        cl.addWidget(self._yes_btn, 0, Qt.AlignVCenter)
        cl.addWidget(self._no_btn, 0, Qt.AlignVCenter)

        self._body = QVBoxLayout()
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(10)
        self._body.addLayout(row)
        self._body.addWidget(self._tools)
        self._body.addWidget(self._confirm)

        root = QVBoxLayout(self)
        root.setContentsMargins(T.HUD_PADDING, 13, T.HUD_PADDING, 13)
        root.setSpacing(0)
        root.addLayout(self._body)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

        self._state = "idle"
        self._state_at = 0.0
        self._assistant_mode = False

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
            "listening": "聆听中",
            "thinking": "思考中",
            "acting": "执行中",
            "speaking": "播报中",
            "done": "完成",
            "error": "出错了",
            "idle": "空闲",
        }
        self._status.setText(labels.get(state, state))
        self._meta.setText(detail)
        self._stop_btn.setVisible(state in ("listening", "thinking", "acting", "speaking"))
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
        self._text.setStyleSheet(f"color: {T.ON_INK_MUTED}; font-size: 14px; background: transparent;")
        self._text.setText(text)
        self._text.show()
        self.reposition()

    def set_asr_final(self, text: str) -> None:
        self._text.setStyleSheet(f"color: {T.PAPER}; font-size: 14px; background: transparent;")
        self._text.setText(text)
        self._text.show()
        self.reposition()

    def append_assistant_delta(self, delta: str) -> None:
        cur = self._text.text() if self._assistant_active() else ""
        self._assistant_mode = True
        self._text.setStyleSheet(f"color: {T.PAPER}; font-size: 14px; background: transparent;")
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
        self._tools.setMaximumHeight(min(120, 26 * self._tools.count() + 12))
        self.reposition()

    def clear_tools(self) -> None:
        self._tools.clear()
        self._tools.setVisible(False)

    # ── 确认 ────────────────────────────────────────────────────
    def ask_confirm(self, message: str) -> None:
        self._confirm_text.setText(f"需要确认 / {message}")
        self._confirm.setVisible(True)
        self.reposition()

    def hide_confirm(self) -> None:
        self._confirm.setVisible(False)
        self.reposition()

    # ── 音量 ────────────────────────────────────────────────────
    def push_level(self, level: float) -> None:
        self._wave.push(level)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.INK))
        p.setPen(QColor(T.ON_INK_LINE))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.end()
