"""工作台模型目录：从各 Agent 工具本地配置/接口获取可选模型。

- opencode：GET {base_url}/api/model（Basic 鉴权），返回 ``provider/model`` 值；
- Claude Code：读取 ~/.claude/settings.json 的模型映射 + 常见别名；
- 其它 CLI：通过 workbench.cli_profiles.<agent>.models 自定义候选项；
- 统一用 ``ModelOption.value`` 作为保存到任务/工作区的模型字符串；
  opencode 变体以 ``provider/model#variant`` 表示，空串 = 跟随 Agent 默认。
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..opencode.client import DEFAULT_BASE_URL, read_password

DEFAULT_MODEL_LABEL = "跟随 Agent 默认"
_CACHE_TTL_S = 30.0
_cache: dict[tuple[str, str], tuple[float, list["ModelOption"], str]] = {}


@dataclass
class ModelOption:
    value: str
    label: str
    provider: str = ""
    model_id: str = ""
    variants: list[str] = field(default_factory=list)


def clear_cache() -> None:
    _cache.clear()


def parse_model_ref(value: str) -> tuple[str, str, str]:
    """解析 opencode 模型引用 ``provider/model#variant`` → (provider, model, variant)。

    非法（无 provider/model 分隔）抛 ValueError；空串返回 ("", "", "")。
    """
    raw = (value or "").strip()
    if not raw:
        return "", "", ""
    variant = ""
    if "#" in raw:
        raw, variant = raw.split("#", 1)
        variant = variant.strip()
    if "/" not in raw:
        raise ValueError(f"模型格式应为 provider/model 或 provider/model#variant：{value}")
    provider, model_id = raw.split("/", 1)
    provider, model_id = provider.strip(), model_id.strip()
    if not provider or not model_id:
        raise ValueError(f"模型格式应为 provider/model 或 provider/model#variant：{value}")
    return provider, model_id, variant


def format_model_ref(provider_id: str, model_id: str, variant: str = "") -> str:
    base = f"{provider_id}/{model_id}"
    return f"{base}#{variant}" if variant else base


def _model_cache_get(key: tuple[str, str]) -> tuple[list[ModelOption], str] | None:
    hit = _cache.get(key)
    if hit is None:
        return None
    ts, options, hint = hit
    if time.time() - ts > _CACHE_TTL_S:
        _cache.pop(key, None)
        return None
    return options, hint


def _model_cache_put(key: tuple[str, str], options: list[ModelOption], hint: str) -> None:
    _cache[key] = (time.time(), options, hint)


def _opencode_get_json(base_url: str, password: str, path: str, timeout: float) -> Any:
    token = base64.b64encode(f"opencode:{password}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}",
        headers={"Authorization": f"Basic {token}", "Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read().decode("utf-8", "replace")
    return json.loads(data) if data else None


_PRIORITY = {"ds": 0, "deepseek": 1, "workbuddy": 2, "opencode": 3}


def _opencode_models(settings: Any, timeout: float = 2.5) -> tuple[list[ModelOption], str]:
    oc = (settings.get("opencode") or {}) if settings is not None else {}
    base_url = str(oc.get("base_url") or DEFAULT_BASE_URL)
    password = read_password(oc.get("password_file") or None)
    key = ("opencode", f"{base_url}|{password}")
    cached = _model_cache_get(key)
    if cached is not None:
        return cached
    try:
        payload = _opencode_get_json(base_url, password, "/api/model", timeout)
        items = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            raise RuntimeError("响应格式异常")
        options: list[ModelOption] = []
        seen: set[tuple[str, str]] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            if not bool(item.get("enabled", True)):
                continue
            status = str(item.get("status") or "").lower()
            if status not in ("", "active"):
                continue
            provider = str(item.get("providerID") or "").strip()
            model_id = str(item.get("modelID") or item.get("id") or "").strip()
            if not provider or not model_id or (provider, model_id) in seen:
                continue
            seen.add((provider, model_id))
            name = str(item.get("name") or model_id).strip()
            value = format_model_ref(provider, model_id)
            variants: list[str] = []
            for v in item.get("variants") or []:
                if isinstance(v, dict) and v.get("id"):
                    variants.append(str(v["id"]))
            options.append(ModelOption(
                value=value, label=f"{name}  ·  {value}", provider=provider,
                model_id=model_id, variants=variants,
            ))
        options.sort(key=lambda o: (_PRIORITY.get(o.provider.lower(), 10), o.provider.lower(), o.label.lower()))
        default_hint = ""
        try:
            dpayload = _opencode_get_json(base_url, password, "/api/model/default", timeout)
            ddata = dpayload.get("data") if isinstance(dpayload, dict) else None
            if isinstance(ddata, dict):
                dp = str(ddata.get("providerID") or "")
                dm = str(ddata.get("modelID") or ddata.get("id") or "")
                if dp and dm:
                    default_hint = f"默认模型：{dp}/{dm}"
        except Exception:  # noqa: BLE001
            default_hint = ""
        hint = default_hint
        if not options and not hint:
            hint = "未获取到可用模型，可保持默认或手动输入模型名"
        _model_cache_put(key, options, hint)
        return options, hint
    except Exception as e:  # noqa: BLE001
        hint = f"无法获取 opencode 模型列表：{type(e).__name__}: {e}"
        _model_cache_put(key, [], hint)
        return [], hint


def _claude_settings_file() -> Path:
    return Path.home() / ".claude" / "settings.json"


_CLAUDE_ENV_MODEL_KEYS = (
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "ANTHROPIC_DEFAULT_FABLE_MODEL",
    "CLAUDE_CODE_SUBAGENT_MODEL",
)
_CLAUDE_ALIASES = ("sonnet", "opus", "haiku")


def _claude_models(settings: Any = None) -> tuple[list[ModelOption], str]:
    path = _claude_settings_file()
    if not path.exists():
        return [], "未发现 Claude 配置模型，可手动输入模型名"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return [], "未发现 Claude 配置模型，可手动输入模型名"
    values: list[str] = []
    if isinstance(data, dict):
        top = data.get("model")
        if isinstance(top, str) and top.strip():
            values.append(top.strip())
        env = data.get("env") if isinstance(data.get("env"), dict) else {}
        for key in _CLAUDE_ENV_MODEL_KEYS:
            val = env.get(key)
            if isinstance(val, str) and val.strip():
                values.append(val.strip())
    for alias in _CLAUDE_ALIASES:
        values.append(alias)
    seen: set[str] = set()
    options: list[ModelOption] = []
    for v in values:
        if v in seen:
            continue
        seen.add(v)
        options.append(ModelOption(value=v, label=v, model_id=v))
    return options, ""


def _custom_cli_models(agent_key: str, settings: Any) -> tuple[list[ModelOption], str]:
    from .backends.cli_profiles import resolve_profile

    try:
        profile = resolve_profile(agent_key, settings)
    except Exception:  # noqa: BLE001
        return [], "未知 Agent，无法获取模型列表"
    options: list[ModelOption] = []
    for m in profile.models or []:
        if isinstance(m, str) and m.strip():
            options.append(ModelOption(value=m.strip(), label=m.strip(), model_id=m.strip()))
        elif isinstance(m, dict) and str(m.get("value") or "").strip():
            val = str(m.get("value")).strip()
            options.append(ModelOption(
                value=val, label=str(m.get("label") or val).strip(), model_id=val,
            ))
    if options:
        return options, ""
    if profile.terminal_only:
        return [], "该 Agent 暂不支持自动获取模型，可保持默认或手动输入"
    if not profile.model_args_template:
        return [], "该 Agent 未配置模型参数模板，模型选择可能不生效，可手动输入"
    return [], "该 Agent 无预设模型，可手动输入模型名"


def list_models_sync(agent_key: str, settings: Any) -> tuple[list[ModelOption], str]:
    """同步获取某 Agent 的候选模型列表 → (options, hint)。任何异常都不抛出。"""
    key = (agent_key or "").strip() or "opencode"
    try:
        if key == "opencode":
            return _opencode_models(settings)
        if key == "claude":
            return _claude_models(settings)
        return _custom_cli_models(key, settings)
    except Exception as e:  # noqa: BLE001
        return [], f"获取模型列表失败：{type(e).__name__}: {e}"
