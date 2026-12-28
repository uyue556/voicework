"""设置读写辅助：settings.yaml 与 .env 的可视化编辑（主窗口设置页用）。

设计约束（不破坏现有格式）：
  - settings.yaml 里的 ${ENV_VAR} 占位符原样保留；只改「字面值」字段；
  - .env 只覆盖已有键的值（没有就追加到末尾），绝不把密钥写进 yaml；
  - 读 .env 时用 dotenv 解析（不修改进程环境变量，只返回 dict）。
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

from ..settings import CONFIG_DIR, load_env

ENV_FILE = None  # 由调用方传入（源码态 BASE_DIR/.env；打包态 exe 同级）

# 可在设置页编辑的 yaml 字段（点路径）
EDITABLE_PATHS = [
    "llm.base_url",
    "llm.model",
    "llm.temperature",
    "llm.max_tokens",
    "asr.endpoint",
    "asr.resource_id",
    "asr.sample_rate",
    "asr.end_window_size",
    "asr.enable_nonstream",
    "tts.base_url",
    "tts.model",
    "tts.voice",
    "tts.enabled",
    "opencode.base_url",
    "opencode.workdir",
    "opencode.idle_timeout_s",
    "hotkey.speak",
    "safety.confirm_timeout_s",
    "ui.close_to_tray",
]

# 设置页暴露的密钥键（.env）
SECRET_KEYS = [
    "VOLC_ASR_API_KEY",
    "DEEPSEEK_API_KEY",
    "MIMO_API_KEY",
]

# 三类模型服务：预设默认值 + env 映射 + yaml provider 同步
MODEL_SERVICES: list[dict[str, Any]] = [
    {
        "id": "asr",
        "title": "ASR 语音识别",
        "preset": "火山引擎豆包 · 双向流式识别",
        "protocol": "自定义需兼容火山引擎双向流式识别协议",
        "api_key_env": "VOLC_ASR_API_KEY",
        "conn": [
            {"key": "endpoint", "label": "Endpoint", "env": "VOLC_ASR_ENDPOINT", "path": "asr.endpoint"},
            {"key": "resource_id", "label": "Resource ID", "env": "VOLC_ASR_RESOURCE_ID", "path": "asr.resource_id"},
        ],
        "defaults": {
            "endpoint": "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async",
            "resource_id": "volc.seedasr.sauc.duration",
        },
        "yaml_provider": "asr.provider",
        "provider_preset": "volcano",
        "provider_custom": "volcano",
    },
    {
        "id": "tts",
        "title": "TTS 语音合成",
        "preset": "小米 MiMo · 流式语音合成",
        "protocol": "自定义需兼容 MiMo chat audio 接口",
        "api_key_env": "MIMO_API_KEY",
        "conn": [
            {"key": "base_url", "label": "Base URL", "env": "MIMO_BASE_URL", "path": "tts.base_url"},
            {"key": "model", "label": "模型名", "env": "MIMO_TTS_MODEL", "path": "tts.model"},
        ],
        "defaults": {
            "base_url": "https://api.xiaomimimo.com/v1",
            "model": "mimo-v2.5-tts",
        },
        "yaml_provider": "tts.provider",
        "provider_preset": "mimo",
        "provider_custom": "mimo",
    },
    {
        "id": "llm",
        "title": "LLM 对话模型",
        "preset": "DeepSeek · OpenAI 兼容",
        "protocol": "自定义需兼容 OpenAI Chat Completions 接口",
        "api_key_env": "DEEPSEEK_API_KEY",
        "conn": [
            {"key": "base_url", "label": "Base URL", "env": "DEEPSEEK_BASE_URL", "path": "llm.base_url"},
            {"key": "model", "label": "模型名", "env": "DEEPSEEK_MODEL", "path": "llm.model"},
        ],
        "defaults": {
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-flash",
        },
        "yaml_provider": "llm.provider",
        "provider_preset": "deepseek",
        "provider_custom": "custom",
    },
]

# path -> 环境变量 / 预设默认值（设置页模型字段用）
MODEL_FIELD_ENV: dict[str, str] = {}
MODEL_FIELD_DEFAULTS: dict[str, str] = {}
for _svc in MODEL_SERVICES:
    for _f in _svc["conn"]:
        MODEL_FIELD_ENV[_f["path"]] = _f["env"]
        MODEL_FIELD_DEFAULTS[_f["path"]] = _svc["defaults"].get(_f["key"], "")


def model_service(service_id: str) -> dict[str, Any]:
    for svc in MODEL_SERVICES:
        if svc["id"] == service_id:
            return svc
    raise KeyError(service_id)


def load_model_config(env: dict[str, str] | None = None, env_file: str | Path | None = None) -> dict[str, dict[str, str]]:
    """读取三类模型服务的当前有效配置；缺失的连接项回退预设默认值。"""
    vals = load_env_values(env_file) if env is None else env
    out: dict[str, dict[str, str]] = {}
    for svc in MODEL_SERVICES:
        item: dict[str, str] = {"api_key": vals.get(svc["api_key_env"], "")}
        for f in svc["conn"]:
            item[f["key"]] = vals.get(f["env"]) or svc["defaults"].get(f["key"], "")
        out[svc["id"]] = item
    return out


def service_is_custom(service_id: str, values: dict[str, str]) -> bool:
    """连接项（地址 / 模型 / resource）与预设默认值不同即视为自定义。"""
    svc = model_service(service_id)
    for f in svc["conn"]:
        cur = (values.get(f["key"]) or svc["defaults"].get(f["key"], "")).strip()
        if cur != svc["defaults"].get(f["key"], ""):
            return True
    return False


def save_model_config(cfg: dict[str, dict[str, str]], env_file: str | Path | None = None,
                      settings_file: str | Path | None = None) -> None:
    """把三类服务配置写入 .env，并按预设/自定义同步 yaml 的 provider 字段。"""
    env_updates: dict[str, str] = {}
    normalized: dict[str, dict[str, str]] = {}
    for svc in MODEL_SERVICES:
        vals = cfg.get(svc["id"]) or {}
        api_key = (vals.get("api_key") or "").strip()
        if api_key:
            env_updates[svc["api_key_env"]] = api_key
        item: dict[str, str] = {"api_key": api_key}
        for f in svc["conn"]:
            cur = (vals.get(f["key"]) or "").strip() or svc["defaults"].get(f["key"], "")
            item[f["key"]] = cur
            if cur:
                env_updates[f["env"]] = cur
        normalized[svc["id"]] = item
    save_env_values(env_updates, env_file)

    data = load_yaml_raw(settings_file)
    for svc in MODEL_SERVICES:
        custom = service_is_custom(svc["id"], normalized[svc["id"]])
        provider = svc["provider_custom"] if custom else svc["provider_preset"]
        set_path(data, svc["yaml_provider"], provider)
    save_yaml_raw(data, settings_file)


def configured_service_count(cfg: dict[str, dict[str, str]] | None = None) -> int:
    vals = cfg if cfg is not None else load_model_config()
    return sum(1 for svc in MODEL_SERVICES if (vals.get(svc["id"], {}).get("api_key") or "").strip())


def missing_services(cfg: dict[str, dict[str, str]] | None = None) -> list[str]:
    vals = cfg if cfg is not None else load_model_config()
    return [svc["id"] for svc in MODEL_SERVICES if not (vals.get(svc["id"], {}).get("api_key") or "").strip()]


def apply_env_to_process(values: dict[str, str] | None = None) -> None:
    """把 .env 的非空键值写回 os.environ，让当前进程立即使用新配置。"""
    vals = load_env_values() if values is None else values
    for k, v in vals.items():
        if v:
            os.environ[k] = v


def _env_file() -> Path:
    load_env()  # 确保 BASE_DIR/APP_HOME 已初始化（不影响返回值）
    from ..settings import APP_HOME

    p = APP_HOME / ".env"
    if p.exists():
        return p
    from ..settings import BASE_DIR

    return BASE_DIR / ".env"


def load_env_values(env_file: str | Path | None = None) -> dict[str, str]:
    """读取 .env 的键值对（不修改 os.environ）。"""
    path = Path(env_file) if env_file else _env_file()
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def save_env_values(values: dict[str, str], env_file: str | Path | None = None) -> None:
    """把键值写回 .env：已有键覆盖，没有的追加到末尾；空值跳过。"""
    path = Path(env_file) if env_file else _env_file()
    lines: list[str] = []
    existing: dict[str, int] = {}
    if path.exists():
        lines = path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                existing[s.split("=", 1)[0].strip()] = i
    for key, val in values.items():
        if not val:
            continue
        newline = f"{key}={val}"
        if key in existing:
            lines[existing[key]] = newline
        else:
            lines.append(newline)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ── yaml ────────────────────────────────────────────────────────
def _settings_path(settings_file: str | Path | None = None) -> Path:
    return Path(settings_file) if settings_file else (CONFIG_DIR / "settings.yaml")


def current_settings_path(settings_file: str | Path | None = None) -> Path:
    """当前生效的 settings.yaml 路径（可注入测试路径）。"""
    return _settings_path(settings_file)


def default_settings_path(settings_file: str | Path | None = None) -> Path:
    """出厂默认基线 settings.default.yaml 路径（与当前配置同目录）。"""
    cur = _settings_path(settings_file)
    return cur.with_name("settings.default.yaml")


def load_default_yaml(settings_file: str | Path | None = None) -> dict[str, Any]:
    """读取出厂默认配置；文件缺失或解析失败返回 {}（调用方据此提示“默认配置缺失或损坏”）。"""
    path = default_settings_path(settings_file)
    if not path.is_file():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_yaml_raw(settings_file: str | Path | None = None) -> dict[str, Any]:
    path = _settings_path(settings_file)
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_yaml_raw(data: dict[str, Any], settings_file: str | Path | None = None) -> None:
    path = _settings_path(settings_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)
    path.write_text(text, encoding="utf-8")


def get_path(data: dict[str, Any], dotted: str, default: Any = None) -> Any:
    cur: Any = data
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def set_path(data: dict[str, Any], dotted: str, value: Any) -> None:
    parts = dotted.split(".")
    cur = data
    for p in parts[:-1]:
        if not isinstance(cur.get(p), dict):
            cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value
