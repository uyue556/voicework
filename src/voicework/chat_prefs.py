"""对话输入卡片的会话级偏好：工作区 / 路由模式 / 执行 Agent / 对话模型 / Agent 模型。

- 默认值来自 ``config/settings.yaml`` 的 ``chat`` 段；
- 每个会话的实际选择存进 ``conversations.json`` 的会话 meta（旧会话缺字段时回退默认值）；
- 语音与打字共用同一份当前会话偏好。
"""
from __future__ import annotations

from typing import Any

PREF_KEYS = ("workspace", "route", "agent", "chat_model", "agent_model")

ROUTE_AUTO = "auto"
ROUTE_CHAT = "chat"
ROUTE_AGENT = "agent"
ROUTE_COMPUTER = "computer"
ROUTE_OPENCODE = "opencode"  # 旧版本「仅交给 opencode」的存储值，读取时兼容映射为 ROUTE_AGENT
ROUTE_MODES = (ROUTE_AUTO, ROUTE_CHAT, ROUTE_AGENT, ROUTE_COMPUTER)
_ROUTE_ALIAS = {ROUTE_OPENCODE: ROUTE_AGENT, "auto_agent": ROUTE_AGENT}

DEFAULT_AGENT = "opencode"

# 菜单里的完整文案（带说明）
ROUTE_MENU: tuple[tuple[str, str, str], ...] = (
    (ROUTE_AUTO, "自动分流", "规则判断，不确定时由 LLM 分类"),
    (ROUTE_CHAT, "仅直接回答", "跳过分类，强制用对话模型直接回答"),
    (ROUTE_AGENT, "仅交给 Agent", "跳过分类，交给当前所选 Agent 执行"),
    (ROUTE_COMPUTER, "仅电脑操控", "跳过分类，强制用 dsh-skydive 操作界面"),
)

# 输入卡片上 chip 的短文案
ROUTE_CHIP_LABELS = {
    ROUTE_AUTO: "自动分流",
    ROUTE_CHAT: "直接回答",
    ROUTE_AGENT: "交给 Agent",
    ROUTE_OPENCODE: "交给 Agent",
    ROUTE_COMPUTER: "电脑操控",
}

ROUTE_TOOLTIPS = {
    ROUTE_AUTO: "自动分流：闲聊直接回答 · 实时信息与文件命令交给所选 Agent · 界面操作交给电脑操控",
    ROUTE_CHAT: "仅直接回答：跳过意图分流，始终用对话模型直接回答",
    ROUTE_AGENT: "仅交给 Agent：跳过意图分流，始终交给当前所选 Agent 执行",
    ROUTE_COMPUTER: "仅电脑操控：跳过意图分流，始终交给 dsh-skydive 操作桌面界面",
}

# 历史 entry.route → 对话流说明行（Agent 通道的 tag 在渲染时替换为实际 Agent 显示名）
CAPTION_AGENT_TAGS = ("auto_agent", ROUTE_AGENT, ROUTE_OPENCODE)
ROUTE_CAPTIONS: dict[str, tuple[str, str, str]] = {
    "auto_chat": ("spark", "自动分流 · 直接回答", "DeepSeek"),
    "auto_agent": ("route", "自动分流 · 交给 Agent 执行", DEFAULT_AGENT),
    "auto_computer": ("route", "自动分流 · 电脑操控", "dsh-skydive"),
    ROUTE_CHAT: ("spark", "仅直接回答", "DeepSeek"),
    ROUTE_AGENT: ("route", "仅交给 Agent", DEFAULT_AGENT),
    ROUTE_OPENCODE: ("route", "仅交给 Agent", DEFAULT_AGENT),
    ROUTE_COMPUTER: ("route", "仅电脑操控", "dsh-skydive"),
}

# 历史 entry.route（实际执行通道）→ 是否走 Agent 通道
OPENCODE_ROUTE_TAGS = CAPTION_AGENT_TAGS


def _chat_cfg(settings: Any) -> dict[str, Any]:
    if settings is None:
        return {}
    try:
        cfg = settings.get("chat") or {}
    except Exception:  # noqa: BLE001
        return {}
    return cfg if isinstance(cfg, dict) else {}


def normalize_route(value: Any) -> str:
    """把路由值规范成 ROUTE_MODES 之一；无法识别返回空串。兼容旧值 ``opencode``。"""
    r = str(value or "").strip().lower()
    r = _ROUTE_ALIAS.get(r, r)
    return r if r in ROUTE_MODES else ""


def default_route(settings: Any) -> str:
    r = normalize_route(_chat_cfg(settings).get("default_route"))
    return r if r in (ROUTE_AUTO, ROUTE_CHAT, ROUTE_AGENT, ROUTE_COMPUTER) else ROUTE_AUTO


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


def default_agent(settings: Any) -> str:
    """新会话默认 Agent 工具：chat.default_agent，缺省 opencode。"""
    a = str(_chat_cfg(settings).get("default_agent") or "").strip()
    return a or DEFAULT_AGENT


def default_chat_model(settings: Any) -> str:
    return str(_chat_cfg(settings).get("default_chat_model") or "").strip()


def default_agent_model(settings: Any) -> str:
    return str(_chat_cfg(settings).get("default_agent_model") or "").strip()


def defaults_from_settings(settings: Any) -> dict[str, str]:
    return {
        "workspace": default_workspace(settings),
        "route": default_route(settings),
        "agent": default_agent(settings),
        "chat_model": default_chat_model(settings),
        "agent_model": default_agent_model(settings),
    }


def normalize_prefs(prefs: Any, settings: Any = None) -> dict[str, str]:
    """把任意输入规范成五字段字符串字典；缺失/非法项回退默认值。"""
    defaults = defaults_from_settings(settings) if settings is not None else {
        "workspace": "", "route": ROUTE_AUTO, "agent": DEFAULT_AGENT, "chat_model": "", "agent_model": "",
    }
    src = prefs if isinstance(prefs, dict) else {}
    out: dict[str, str] = {}
    for k in PREF_KEYS:
        v = src.get(k, defaults.get(k, ""))
        out[k] = str(v if v is not None else "").strip()
    route = normalize_route(out["route"])
    out["route"] = route or defaults.get("route") or ROUTE_AUTO
    if not out["agent"]:
        out["agent"] = defaults.get("agent") or DEFAULT_AGENT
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
    route = normalize_route(out["route"])
    out["route"] = route or ROUTE_AUTO
    if not out["agent"]:
        out["agent"] = base.get("agent") or DEFAULT_AGENT
    if not out["workspace"]:
        out["workspace"] = base.get("workspace", "")
    return out
