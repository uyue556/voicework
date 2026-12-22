"""对话输入卡片的会话级偏好：工作区 / 路由模式 / 对话模型 / Agent 模型。

- 默认值来自 ``config/settings.yaml`` 的 ``chat`` 段；
- 每个会话的实际选择存进 ``conversations.json`` 的会话 meta（旧会话缺字段时回退默认值）；
- 语音与打字共用同一份当前会话偏好。
"""
from __future__ import annotations

from typing import Any

PREF_KEYS = ("workspace", "route", "chat_model", "agent_model")

ROUTE_AUTO = "auto"
ROUTE_CHAT = "chat"
ROUTE_OPENCODE = "opencode"
ROUTE_COMPUTER = "computer"
ROUTE_MODES = (ROUTE_AUTO, ROUTE_CHAT, ROUTE_OPENCODE, ROUTE_COMPUTER)

# 菜单里的完整文案（带说明）
ROUTE_MENU: tuple[tuple[str, str, str], ...] = (
    (ROUTE_AUTO, "自动分流", "规则判断，不确定时由 LLM 分类"),
    (ROUTE_CHAT, "仅直接回答", "跳过分类，强制用对话模型直接回答"),
    (ROUTE_OPENCODE, "仅交给 opencode", "跳过分类，强制交给 opencode 执行"),
    (ROUTE_COMPUTER, "仅电脑操控", "跳过分类，强制用 dsh-skydive 操作界面"),
)

# 输入卡片上 chip 的短文案
ROUTE_CHIP_LABELS = {
    ROUTE_AUTO: "自动分流",
    ROUTE_CHAT: "直接回答",
    ROUTE_OPENCODE: "交给 opencode",
    ROUTE_COMPUTER: "电脑操控",
}

ROUTE_TOOLTIPS = {
    ROUTE_AUTO: "自动分流：闲聊直接回答 · 实时信息与文件命令交给 opencode · 界面操作交给电脑操控",
    ROUTE_CHAT: "仅直接回答：跳过意图分流，始终用对话模型直接回答",
    ROUTE_OPENCODE: "仅交给 opencode：跳过意图分流，始终交给本机 opencode 执行",
    ROUTE_COMPUTER: "仅电脑操控：跳过意图分流，始终交给 dsh-skydive 操作桌面界面",
}

# 历史 entry.route → 对话流说明行
ROUTE_CAPTIONS: dict[str, tuple[str, str, str]] = {
    "auto_chat": ("spark", "自动分流 · 直接回答", "DeepSeek"),
    "auto_agent": ("route", "自动分流 · 交给 Agent 执行", "opencode"),
    "auto_computer": ("route", "自动分流 · 电脑操控", "dsh-skydive"),
    "chat": ("spark", "仅直接回答", "DeepSeek"),
    "opencode": ("route", "仅交给 opencode", "opencode"),
    "computer": ("route", "仅电脑操控", "dsh-skydive"),
}

# 历史 entry.route（实际执行通道）→ 是否走 opencode
OPENCODE_ROUTE_TAGS = ("auto_agent", "opencode")


def _chat_cfg(settings: Any) -> dict[str, Any]:
    if settings is None:
        return {}
    try:
        cfg = settings.get("chat") or {}
    except Exception:  # noqa: BLE001
        return {}
    return cfg if isinstance(cfg, dict) else {}


def default_route(settings: Any) -> str:
    r = str(_chat_cfg(settings).get("default_route") or ROUTE_AUTO).strip().lower()
    return r if r in ROUTE_MODES else ROUTE_AUTO


def default_workspace(settings: Any) -> str:
    """新会话默认工作区：chat.default_workspace → opencode.workdir。"""
    w = str(_chat_cfg(settings).get("default_workspace") or "").strip()
    if w:
        return w
    if settings is None:
        return ""
    try:
        oc = settings.get("opencode") or {}
        return str(oc.get("workdir") or "").strip() if isinstance(oc, dict) else ""
    except Exception:  # noqa: BLE001
        return ""


def default_chat_model(settings: Any) -> str:
    return str(_chat_cfg(settings).get("default_chat_model") or "").strip()


def default_agent_model(settings: Any) -> str:
    return str(_chat_cfg(settings).get("default_agent_model") or "").strip()


def defaults_from_settings(settings: Any) -> dict[str, str]:
    return {
        "workspace": default_workspace(settings),
        "route": default_route(settings),
        "chat_model": default_chat_model(settings),
        "agent_model": default_agent_model(settings),
    }


def normalize_prefs(prefs: Any, settings: Any = None) -> dict[str, str]:
    """把任意输入规范成四字段字符串字典；缺失/非法项回退默认值。"""
    defaults = defaults_from_settings(settings) if settings is not None else {
        "workspace": "", "route": ROUTE_AUTO, "chat_model": "", "agent_model": "",
    }
    src = prefs if isinstance(prefs, dict) else {}
    out: dict[str, str] = {}
    for k in PREF_KEYS:
        v = src.get(k, defaults.get(k, ""))
        out[k] = str(v if v is not None else "").strip()
    if out["route"] not in ROUTE_MODES:
        out["route"] = defaults.get("route") or ROUTE_AUTO
    if not out["workspace"]:
        out["workspace"] = defaults.get("workspace", "")
    return out


def prefs_from_meta(meta_prefs: Any, settings: Any) -> dict[str, str]:
    """会话 meta 偏好 + 设置默认值合并：meta 里显式保存的键（含空串=跟随默认）优先。"""
    base = defaults_from_settings(settings)
    src = meta_prefs if isinstance(meta_prefs, dict) else {}
    out = dict(base)
    for k in PREF_KEYS:
        if k in src and src[k] is not None:
            out[k] = str(src[k]).strip()
    if out["route"] not in ROUTE_MODES:
        out["route"] = ROUTE_AUTO
    if not out["workspace"]:
        out["workspace"] = base.get("workspace", "")
    return out
