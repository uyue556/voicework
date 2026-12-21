"""方向 F「几何声场」视觉 token（主窗口 / HUD / 对话框 / 托盘共用）。

米纸底 + 墨黑 + 朱红 + 芥黄 + 钢蓝；方角、1px 墨线、无阴影、无 emoji。
小字在纸底上用深朱 #B02A12 保对比度；红底上只用纸色文字。
"""
from __future__ import annotations

from PySide6.QtGui import QFont

# ── 纸面与墨色 ────────────────────────────────────────────────
PAPER = "#EDE7DA"
PAPER_2 = "#E4DDCC"
INK = "#1A1816"
INK_2 = "#37332C"
MUTED = "#5E584C"
LINE = "#C4BBAA"
LINE_2 = "#D5CDBD"

# ── 强调色 ────────────────────────────────────────────────────
RED = "#D9381E"
RED_DEEP = "#B02A12"
RED_HOVER = "#96220E"
YELLOW = "#E5A81E"
BLUE = "#2E5C7A"
BLUE_DEEP = "#234A63"

# ── 墨底（HUD）上的文字 ───────────────────────────────────────
ON_INK = PAPER
ON_INK_MUTED = "#C9C1B0"
ON_INK_LINE = "#4A443A"

# ── 字体 ──────────────────────────────────────────────────────
SERIF = "Noto Serif SC"
SERIF_BLACK = "Noto Serif SC Black"
SANS = "Noto Sans SC"
MONO = "Cascadia Mono"

# ── HUD 尺寸 ──────────────────────────────────────────────────
HUD_WIDTH = 660
HUD_MIN_HEIGHT = 68
HUD_MAX_HEIGHT = 380
HUD_MARGIN_BOTTOM = 88   # 距屏幕下沿（原型 HUD bottom: 88px）
HUD_PADDING = 16

TRAY_ICON_SIZE = 32

TRAY_TOOLTIP = "voice&work / Ctrl+Alt+Space 说话"


def qfont(px: int, weight: int = 400, family: str = SANS) -> QFont:
    f = QFont(family)
    f.setPixelSize(px)
    f.setWeight(QFont.Weight(weight))
    return f


def stylesheet() -> str:
    """HUD 组件 QSS（墨底方角条）。"""
    return f"""
    * {{
        font-family: "{SANS}";
        outline: none;
    }}
    QWidget#HudWindow {{
        background: {INK};
    }}
    QLabel {{ color: {ON_INK}; font-size: 14px; background: transparent; }}
    QLabel#HudStatus {{ font-family: "{SERIF}"; font-size: 15px; font-weight: 700; }}
    QLabel#HudMeta {{ font-family: "{MONO}"; font-size: 12px; color: {ON_INK_MUTED}; }}
    QLabel#HudText {{ font-size: 14px; color: {ON_INK}; }}
    QPushButton#StopButton {{
        background: transparent;
        color: {ON_INK};
        border: 1px solid rgba(237, 231, 218, 0.45);
        border-radius: 0;
        padding: 0 12px;
        font-family: "{MONO}";
        font-size: 12px;
    }}
    QPushButton#StopButton:hover {{ border-color: {PAPER}; }}
    QPushButton#PrimaryButton {{
        background: {RED_DEEP};
        color: {PAPER};
        border: none;
        border-radius: 0;
        padding: 6px 16px;
        font-size: 13px;
        font-weight: 600;
    }}
    QPushButton#PrimaryButton:hover {{ background: {RED_HOVER}; }}
    QPushButton#GhostButton {{
        background: transparent;
        color: {ON_INK};
        border: 1px solid rgba(237, 231, 218, 0.45);
        border-radius: 0;
        padding: 6px 14px;
        font-size: 13px;
    }}
    QPushButton#GhostButton:hover {{ border-color: {PAPER}; }}
    QFrame#ConfirmCard {{
        background: #221E19;
        border: none;
        border-left: 3px solid {YELLOW};
    }}
    QListWidget {{
        background: transparent;
        border: none;
        color: {ON_INK_MUTED};
        font-family: "{MONO}";
        font-size: 12px;
    }}
    QListWidget::item {{ padding: 3px 2px; }}
    QScrollBar:vertical {{ width: 6px; background: transparent; }}
    QScrollBar::handle:vertical {{ background: {ON_INK_LINE}; border-radius: 0; }}
    """
