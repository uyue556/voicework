"""Codex 风格视觉 token（主窗口 / 对话 / 设置 / 工作台 / HUD / 弹窗共用）。

两套主题：light（默认）与 dark，由 ``set_mode()`` 切换；颜色通过本模块的模块级
``__getattr__`` 动态解析，因此 ``T.TEXT`` / ``T.BG`` 等引用永远返回当前主题的值。

原地换肤：界面里所有依赖主题的样式都在构造时通过 ``T.style()`` / ``T.bind()`` 登记，
切换主题时调用 ``T.retheme()`` 按新色板重算这些样式并刷新自绘控件，同一窗口原地变色，
不再重建整个窗口（见 ``ui/app.py``）。
"""
from __future__ import annotations

import weakref
from typing import Any, Callable

from PySide6.QtGui import QColor, QFont, QPalette

# ── 主题色板 ──────────────────────────────────────────────────
LIGHT: dict[str, str] = {
    "BG": "#FFFFFF",
    "BG_SIDEBAR": "#F6F5F2",
    "BG_ELEV": "#FFFFFF",
    "BG_SUBTLE": "#F3F2EF",
    "BG_HOVER": "#F0EFEB",
    "BG_ACTIVE": "#E9E8E3",
    "LINE": "#E9E7E2",
    "LINE_STRONG": "#D9D6CF",
    "TEXT": "#1B1A18",
    "TEXT_2": "#63615B",
    "TEXT_3": "#908D85",
    "ACCENT": "#2F6FED",
    "ACCENT_HOVER": "#2459C9",
    "ACCENT_SOFT": "#EAF1FE",
    "OK": "#2C9A5E",
    "OK_SOFT": "#E8F5ED",
    "WARN": "#C4861C",
    "WARN_SOFT": "#FBF2E2",
    "ERR": "#CE453B",
    "ERR_SOFT": "#FBEAE8",
    "BUBBLE": "#F1F0EC",
    "CODE_BG": "#FAF9F7",
    "ADD_BG": "#E8F5ED",
    "ADD_FG": "#1E7648",
    "DEL_BG": "#FBEAE8",
    "DEL_FG": "#AC372E",
    "SEND_BG": "#1B1A18",
    "SEND_FG": "#FFFFFF",
    "PRIMARY": "#1B1A18",
    "PRIMARY_HOVER": "#33312D",
    "ON_PRIMARY": "#FFFFFF",
    "SHADOW": "#241C14",
}

DARK: dict[str, str] = {
    "BG": "#1B1B1A",
    "BG_SIDEBAR": "#151514",
    "BG_ELEV": "#232322",
    "BG_SUBTLE": "#252523",
    "BG_HOVER": "#222220",
    "BG_ACTIVE": "#2C2C2A",
    "LINE": "#2B2B29",
    "LINE_STRONG": "#3A3A37",
    "TEXT": "#ECE9E3",
    "TEXT_2": "#A6A29A",
    "TEXT_3": "#7C7870",
    "ACCENT": "#6E9DFF",
    "ACCENT_HOVER": "#8AB0FF",
    "ACCENT_SOFT": "#1E2A40",
    "OK": "#4DB67B",
    "OK_SOFT": "#1C3227",
    "WARN": "#DDA23E",
    "WARN_SOFT": "#33291A",
    "ERR": "#E46C61",
    "ERR_SOFT": "#3A2320",
    "BUBBLE": "#2A2A28",
    "CODE_BG": "#20201F",
    "ADD_BG": "#1E3329",
    "ADD_FG": "#74D29E",
    "DEL_BG": "#3A2421",
    "DEL_FG": "#F09388",
    "SEND_BG": "#ECE9E3",
    "SEND_FG": "#171716",
    "PRIMARY": "#ECE9E3",
    "PRIMARY_HOVER": "#FFFFFF",
    "ON_PRIMARY": "#171716",
    "SHADOW": "#000000",
}

# 旧名 → 新语义键
_ALIAS = {
    "PAPER": "BG",
    "PAPER_2": "BG_SUBTLE",
    "INK": "TEXT",
    "INK_2": "TEXT_2",
    "MUTED": "TEXT_3",
    "LINE_2": "LINE",
    "RED": "ACCENT",
    "RED_DEEP": "ACCENT",
    "RED_HOVER": "ACCENT_HOVER",
    "YELLOW": "WARN",
    "BLUE": "ACCENT",
    "BLUE_DEEP": "ACCENT",
    "ON_INK": "TEXT",
    "ON_INK_MUTED": "TEXT_2",
    "ON_INK_LINE": "LINE_STRONG",
}

_mode = "light"


def set_mode(mode: str) -> None:
    """切换当前主题（light / dark）。界面通过 ``retheme()`` 原地换肤后生效。"""
    global _mode
    _mode = "dark" if str(mode or "").strip().lower() in ("dark", "深色", "night") else "light"


def current_mode() -> str:
    return _mode


def normalize_mode(mode: str | None) -> str:
    return "dark" if str(mode or "").strip().lower() in ("dark", "深色", "night") else "light"


def palette() -> dict[str, str]:
    return DARK if _mode == "dark" else LIGHT


def c(key: str) -> str:
    """按语义键取当前主题颜色。"""
    k = str(key).upper()
    if k in _ALIAS:
        k = _ALIAS[k]
    return palette().get(k, "#FF00FF")


def __getattr__(name: str) -> str:
    if name in _ALIAS:
        return palette()[_ALIAS[name]]
    if name in LIGHT:
        return palette()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# ── 原地换肤：样式/绑定登记 ───────────────────────────────────────
# 每个条目是 (控件弱引用, 类型, 回调)；类型 "style" 的回调返回样式表字符串，
# 类型 "bind" 的回调自行更新控件（改调色板、换图标 pixmap、改文案等）。
# 控件销毁后弱引用失效，条目在下一次 retheme() 时自动清理。
_bindings: list[tuple[weakref.ref, str, Callable[[Any], Any]]] = []

# 文本类优先：同一个色值若同时属于多个语义键（如白色 = BG / ON_PRIMARY），
# 反查 token 时优先归到文字色，避免标签颜色在换肤后被映射错。
_TEXT_TOKENS = ("TEXT", "TEXT_2", "TEXT_3", "ACCENT", "OK", "WARN", "ERR")


def token_of(color: str | None) -> str | None:
    """把当前色板里的色值（或语义键名）反查为语义键；无法识别返回 None。"""
    if not color:
        return None
    raw = str(color).strip()
    if not raw:
        return None
    key = raw.upper()
    if key in _ALIAS:
        return _ALIAS[key]
    if key in LIGHT:
        return key
    up = raw.upper()
    if not up.startswith("#"):
        return None
    pal = palette()
    for k in _TEXT_TOKENS:
        if pal[k].upper() == up:
            return k
    for k, val in pal.items():
        if val.upper() == up:
            return k
    return None


def _drop(widget: Any, kind: str | None = None) -> None:
    kept: list[tuple[weakref.ref, str, Callable[[Any], Any]]] = []
    for ref, k, fn in _bindings:
        try:
            w = ref()
        except Exception:  # noqa: BLE001
            w = None
        if w is None:
            continue
        if w is widget and (kind is None or k == kind):
            continue
        kept.append((ref, k, fn))
    _bindings[:] = kept


def style(widget: Any, builder: Callable[[Any], str]) -> Any:
    """立即应用 ``builder(widget)`` 返回的样式表，并在换肤时自动重算。

    同一控件重复调用会替换旧的 style 回调（bind 回调保留），便于随状态切换样式。
    """
    _drop(widget, "style")
    widget.setStyleSheet(builder(widget))
    try:
        ref = weakref.ref(widget)
    except TypeError:
        return widget
    _bindings.append((ref, "style", builder))
    return widget


def bind(widget: Any, fn: Callable[[Any], None]) -> Any:
    """登记换肤时要执行的更新（fn(widget)，同时立即执行一次）。

    用于样式表之外的主题相关状态：调色板、图标 pixmap、动态文案等。
    """
    fn(widget)
    try:
        ref = weakref.ref(widget)
    except TypeError:
        return widget
    _bindings.append((ref, "bind", fn))
    return widget


def bg(widget: Any, key: str = "BG") -> Any:
    """用调色板给容器铺不透明背景（不写样式表）。

    大容器若用 setStyleSheet 换背景，Qt 会连带重刷整棵子树（几十到上百毫秒）；
    用 autoFillBackground + Window 调色板只重绘自身，换肤时几乎零成本。
    """
    def _apply(w: Any) -> None:
        targets = [w]
        vp = getattr(w, "viewport", None)
        try:
            if callable(vp):
                v = vp()
                if v is not None:
                    targets.append(v)
        except Exception:  # noqa: BLE001
            pass
        for t in targets:
            pal = t.palette()
            pal.setColor(QPalette.Window, QColor(c(key)))
            t.setPalette(pal)
            t.setAutoFillBackground(True)
    return bind(widget, _apply)


def restyle(widget: Any) -> None:
    """只重算某个控件已登记的样式/绑定（用于状态变化后刷新它自己）。"""
    for ref, _kind, fn in list(_bindings):
        if ref() is not widget:
            continue
        try:
            if _kind == "style":
                widget.setStyleSheet(fn(widget))
            else:
                fn(widget)
        except RuntimeError:
            pass


def _depth(widget: Any) -> int:
    n = 0
    try:
        p = widget.parentWidget()
        while p is not None and n < 200:
            n += 1
            p = p.parentWidget()
    except Exception:  # noqa: BLE001
        pass
    return n


def retheme() -> int:
    """按当前色板重算所有登记控件；清理已销毁的条目。返回重算数量。"""
    entries: list[tuple[weakref.ref, str, Callable[[Any], Any]]] = []
    for ref, kind, fn in list(_bindings):
        if ref() is None:
            continue
        entries.append((ref, kind, fn))
    # 先父后子：容器先套新样式，叶子再覆盖自身样式，避免父级重刷把已换好的叶子又刷一遍
    def _key(item: tuple[weakref.ref, str, Callable[[Any], Any]]):
        w = item[0]()
        return (1 if item[1] == "bind" else 0, _depth(w) if w is not None else 0)

    entries.sort(key=_key)
    count = 0
    for _ref, kind, fn in entries:
        w = _ref()
        if w is None:
            continue
        try:
            if kind == "style":
                w.setStyleSheet(fn(w))
            else:
                fn(w)
            count += 1
        except RuntimeError:
            continue  # 底层 C++ 对象已销毁
    # 重算完成后清理已销毁条目（bind 期间可能新增控件，保留它们）
    _bindings[:] = [it for it in _bindings if it[0]() is not None]
    return count


# ── 字体 ──────────────────────────────────────────────────────
SANS = "Segoe UI Variable Text"
SANS_FAMILIES = [
    "Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei",
    "PingFang SC", "Noto Sans SC",
]
SANS_QSS = '"Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif'
MONO = "Cascadia Mono"
MONO_FAMILIES = ["Cascadia Mono", "Consolas", "Courier New"]
MONO_QSS = '"Cascadia Mono", "Consolas", monospace'
# 兼容旧名（新界面不再使用衬线）
SERIF = SANS
SERIF_BLACK = SANS

# ── HUD 尺寸 ──────────────────────────────────────────────────
HUD_WIDTH = 620
HUD_MIN_HEIGHT = 76
HUD_MAX_HEIGHT = 380
HUD_MARGIN_BOTTOM = 72
HUD_PADDING = 14

TRAY_ICON_SIZE = 32
TRAY_TOOLTIP = "voice&work / Ctrl+Alt+Space 说话"


def qfont(px: int, weight: int = 400, family: str | None = None) -> QFont:
    f = QFont()
    if family in (None, "", SANS, SERIF, SERIF_BLACK):
        f.setFamilies(SANS_FAMILIES)
    elif family == MONO:
        f.setFamilies(MONO_FAMILIES)
    else:
        f.setFamily(str(family))
    f.setPixelSize(max(1, int(px)))
    try:
        f.setWeight(QFont.Weight(int(weight)))
    except Exception:  # noqa: BLE001
        f.setWeight(QFont.Weight.Medium)
    return f


def base_qss() -> str:
    """主窗口 / 弹窗共用基础 QSS（滚动条、提示、下拉框等）。"""
    return f"""
    * {{ outline: none; }}
    QMainWindow, QDialog {{ background: {c('BG')}; }}
    QWidget {{ font-family: {SANS_QSS}; color: {c('TEXT')}; }}
    QToolTip {{
        background: {c('TEXT')}; color: {c('BG')}; border: none;
        padding: 5px 9px; font-size: 12px;
    }}
    QScrollBar:vertical {{ width: 10px; background: transparent; margin: 0; border: none; }}
    QScrollBar::handle:vertical {{
        background: {c('LINE_STRONG')}; min-height: 28px; border-radius: 4px;
        margin: 2px 2px 2px 3px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {c('TEXT_3')}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; background: none; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    QScrollBar:horizontal {{ height: 10px; background: transparent; border: none; }}
    QScrollBar::handle:horizontal {{
        background: {c('LINE_STRONG')}; min-width: 28px; border-radius: 4px;
        margin: 3px 2px 2px 2px;
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; background: none; }}
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
    QComboBox {{
        background: {c('BG_ELEV')}; color: {c('TEXT')}; border: 1px solid {c('LINE_STRONG')};
        border-radius: 8px; padding: 0 10px; min-height: 30px; font-size: 12.5px;
    }}
    QComboBox:hover {{ border-color: {c('TEXT_3')}; }}
    QComboBox:focus {{ border-color: {c('ACCENT')}; }}
    QComboBox::drop-down {{ border: none; width: 22px; }}
    QComboBox QAbstractItemView {{
        background: {c('BG_ELEV')}; color: {c('TEXT')}; border: 1px solid {c('LINE_STRONG')};
        selection-background-color: {c('BG_ACTIVE')}; selection-color: {c('TEXT')}; outline: none;
        padding: 4px;
    }}
    QCheckBox {{ color: {c('TEXT')}; spacing: 8px; font-size: 13px; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; }}
    QSplitter::handle {{ background: {c('LINE')}; }}
    """


def scrollbar_qss() -> str:
    """滚动条 QSS（由 MainWindow 单独套在每个 QScrollBar 上，换肤时逐个更新）。"""
    return f"""
    QScrollBar:vertical {{ width: 10px; background: transparent; margin: 0; border: none; }}
    QScrollBar::handle:vertical {{
        background: {c('LINE_STRONG')}; min-height: 28px; border-radius: 4px;
        margin: 2px 2px 2px 3px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {c('TEXT_3')}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; background: none; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    QScrollBar:horizontal {{ height: 10px; background: transparent; border: none; }}
    QScrollBar::handle:horizontal {{
        background: {c('LINE_STRONG')}; min-width: 28px; border-radius: 4px;
        margin: 3px 2px 2px 2px;
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; background: none; }}
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
    """


def stylesheet() -> str:
    """HUD 组件 QSS（浅/深跟随当前主题；HUD 卡片圆角在 paintEvent 里绘制）。"""
    return f"""
    * {{ font-family: {SANS_QSS}; outline: none; }}
    QLabel {{ color: {c('TEXT')}; font-size: 13px; background: transparent; }}
    QLabel#HudStatus {{ font-size: 14px; font-weight: 600; }}
    QLabel#HudMeta {{ font-family: {MONO_QSS}; font-size: 12px; color: {c('TEXT_3')}; }}
    QLabel#HudText {{ font-size: 13.5px; color: {c('TEXT')}; }}
    QPushButton#StopButton {{
        background: transparent; color: {c('TEXT_2')}; border: 1px solid {c('LINE')};
        border-radius: 7px; padding: 0 9px; font-family: {MONO_QSS}; font-size: 11.5px;
    }}
    QPushButton#StopButton:hover {{ background: {c('BG_HOVER')}; color: {c('TEXT')}; }}
    QPushButton#PrimaryButton {{
        background: {c('PRIMARY')}; color: {c('ON_PRIMARY')}; border: none; border-radius: 8px;
        padding: 6px 14px; font-size: 12.5px; font-weight: 600;
    }}
    QPushButton#PrimaryButton:hover {{ background: {c('PRIMARY_HOVER')}; }}
    QPushButton#GhostButton {{
        background: transparent; color: {c('TEXT')}; border: 1px solid {c('LINE_STRONG')};
        border-radius: 8px; padding: 6px 14px; font-size: 12.5px;
    }}
    QPushButton#GhostButton:hover {{ background: {c('BG_HOVER')}; }}
    """
