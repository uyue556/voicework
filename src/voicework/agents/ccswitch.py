"""CC Switch（cc-switch.db）只读接入：取各工具当前 provider 与运行模式。

CC Switch 把配置存在 ~/.cc-switch/cc-switch.db（SQLite）：
  providers(id, app_type, name, is_current, settings_config, ...)
  live-state.json: {"apps": {"claude": {"mode": "direct"|"proxy"}, ...}}

本模块只读、永远不写；读取失败（库不存在/被锁定/结构变化）返回 None 或空。
"""
from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

HOME = Path(os.path.expanduser("~"))


@dataclass
class CCStatus:
    available: bool = False
    db_path: str = ""
    providers: dict[str, list[dict]] = field(default_factory=dict)  # app_type -> providers
    current: dict[str, dict] = field(default_factory=dict)         # app_type -> 当前 provider
    modes: dict[str, str] = field(default_factory=dict)            # app_type -> direct/proxy


def _default_db() -> Path:
    return HOME / ".cc-switch" / "cc-switch.db"


def _default_live_state() -> Path:
    return HOME / ".cc-switch" / "live-state.json"


def _mask(s: str | None) -> str:
    """密钥脱敏：只保留前 6 位和末尾 4 位。"""
    if not s:
        return ""
    if len(s) <= 12:
        return s[:2] + "…"
    return s[:6] + "…" + s[-4:]


def _extract_provider_fields(app_type: str, settings_config: str) -> dict:
    """从 settings_config JSON 里抽脱敏后的关键字段（base_url / model / key）。"""
    out: dict = {}
    try:
        cfg = json.loads(settings_config or "{}")
    except Exception:
        return out
    env = cfg.get("env") if isinstance(cfg, dict) else None
    if isinstance(env, dict):
        for k in ("ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"):
            if env.get(k):
                v = str(env[k])
                out[k] = _mask(v) if "TOKEN" in k or "KEY" in k else v
    # opencode 风格：{"npm": ..., "options": {"baseURL": ..., "apiKey": ...}, "models": {...}}
    opts = cfg.get("options") if isinstance(cfg, dict) else None
    if isinstance(opts, dict):
        if opts.get("baseURL"):
            out["baseURL"] = str(opts["baseURL"])
        if opts.get("apiKey"):
            out["apiKey"] = _mask(str(opts["apiKey"]))
        models = cfg.get("models") if isinstance(cfg.get("models"), dict) else {}
        if models:
            out["models"] = ", ".join(list(models.keys())[:6])
    # codex 风格：{"auth": {...}, "config": "..."}
    if isinstance(cfg, dict) and "config" in cfg and isinstance(cfg.get("config"), str):
        out["config_present"] = bool(cfg["config"])
    return out


def read_ccswitch_status(db_path: str | os.PathLike | None = None) -> CCStatus:
    """读取 CC Switch 的 provider 状态（只读）。"""
    st = CCStatus()
    db = Path(db_path) if db_path else _default_db()
    st.db_path = str(db)
    if not db.exists():
        return st
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1.0)
    except Exception:
        return st
    try:
        cur = con.cursor()
        cur.execute("select id, app_type, name, is_current, settings_config from providers order by app_type, sort_index")
        for pid, app_type, name, is_current, settings_config in cur.fetchall():
            p = {
                "id": str(pid),
                "name": str(name),
                "is_current": bool(is_current),
                "fields": _extract_provider_fields(str(app_type), settings_config),
            }
            st.providers.setdefault(str(app_type), []).append(p)
            if is_current:
                st.current[str(app_type)] = p
    except Exception:
        return st
    finally:
        try:
            con.close()
        except Exception:
            pass
    st.available = True

    # live-state：运行模式
    try:
        live = _default_live_state()
        if live.exists():
            data = json.loads(live.read_text(encoding="utf-8"))
            apps = data.get("apps") or {}
            for k, v in apps.items():
                if isinstance(v, dict) and v.get("mode"):
                    st.modes[str(k)] = str(v["mode"])
    except Exception:
        pass
    return st
