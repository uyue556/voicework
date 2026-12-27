"""MCP 配置通用读写：覆盖 20 种受支持 Agent 的用户级配置文件。

格式分类与 mcp_install.py 保持一致：
  - JSON 顶层 mcpServers：claude / cursor / workbuddy / claude_desktop / gemini / pi / mcode /
    agy / omp / copilot / kimi / codebuddy / qwen / qoder / iflow
  - JSON opencode：mcp 平铺（兼容旧 mcp.servers）
  - JSON zcode：mcp.servers
  - YAML map：hermes（mcp_servers）、dsh（mcpServers）
  - YAML 列表：trae（mcp_servers: [{name, ...}]）
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..config_io import read_json, read_yaml, write_json, write_yaml
from ..registry import SUPPORTED_MCP_AGENTS, config_path_for
from .base import KIND_MCP, AssetItem

_JSON_TOP = (
    "claude", "cursor", "workbuddy", "claude_desktop", "gemini", "pi", "mcode", "agy", "omp", "copilot",
    "kimi", "codebuddy", "qwen", "qoder", "iflow",
)
_YAML_MAP = {"hermes": "mcp_servers", "dsh": "mcpServers"}
_TYPED = ("claude", "codebuddy", "copilot")


def _fmt(agent: str) -> str:
    if agent in _JSON_TOP:
        return "json_top"
    if agent in _YAML_MAP:
        return "yaml_map"
    return {"opencode": "opencode", "zcode": "zcode", "trae": "trae"}.get(agent, "")


def supported(agent: str) -> bool:
    return agent in SUPPORTED_MCP_AGENTS and bool(_fmt(agent))


def _cfg_path(agent: str, config_path: str | os.PathLike | None = None) -> Path:
    return Path(config_path) if config_path else config_path_for(agent)


def _read(agent: str, path: Path) -> dict[str, Any]:
    fmt = _fmt(agent)
    if not path.exists():
        return {}
    if fmt in ("yaml_map", "trae"):
        data = read_yaml(path)
    else:
        data = read_json(path)
    return data if isinstance(data, dict) else {}


def _servers_dict(agent: str, data: dict[str, Any], create: bool = False) -> dict[str, Any]:
    fmt = _fmt(agent)
    if fmt == "json_top":
        cur = data.get("mcpServers")
        if not isinstance(cur, dict) and create:
            cur = {}
            data["mcpServers"] = cur
        return cur if isinstance(cur, dict) else {}
    if fmt in ("yaml_map", "opencode"):
        key = "mcp" if fmt == "opencode" else _YAML_MAP[agent]
        cur = data.get(key)
        if not isinstance(cur, dict) and create:
            cur = {}
            data[key] = cur
        return cur if isinstance(cur, dict) else {}
    if fmt == "zcode":
        cur = data
        for k in ("mcp", "servers"):
            nxt = cur.get(k)
            if not isinstance(nxt, dict):
                if not create:
                    return {}
                nxt = {}
                cur[k] = nxt
            cur = nxt
        return cur
    return {}


def _enabled(agent: str, entry: Any) -> bool:
    if not isinstance(entry, dict):
        return True
    if agent == "opencode":
        return entry.get("enabled", True) is not False and not entry.get("disabled")
    if entry.get("disabled") is True:
        return False
    if entry.get("enabled") is False:
        return False
    return True


def _set_enabled_flag(agent: str, entry: dict[str, Any], enabled: bool) -> None:
    if agent == "opencode":
        entry["enabled"] = bool(enabled)
        entry.pop("disabled", None)
    elif "enabled" in entry and "disabled" not in entry:
        entry["enabled"] = bool(enabled)
    else:
        if enabled:
            entry.pop("disabled", None)
            entry.pop("enabled", None) if entry.get("enabled") is False else None
        else:
            entry["disabled"] = True


def _normalize(agent: str, name: str, entry: Any) -> dict[str, Any]:
    e = entry if isinstance(entry, dict) else {}
    out: dict[str, Any] = {
        "name": name, "transport": "stdio", "command": "", "args": [], "env": {}, "url": "", "headers": {},
        "enabled": _enabled(agent, e), "raw": e,
    }
    if agent == "opencode":
        typ = str(e.get("type") or "local").lower()
        if typ in ("remote", "http", "sse"):
            out.update(transport=typ if typ in ("http", "sse") else "http", url=str(e.get("url") or ""),
                       headers=dict(e.get("headers") or {}))
        else:
            cmd = e.get("command")
            if isinstance(cmd, list) and cmd:
                out["command"], out["args"] = str(cmd[0]), [str(x) for x in cmd[1:]]
            elif isinstance(cmd, str):
                out["command"] = cmd
            out["env"] = dict(e.get("environment") or {})
        return out
    typ = str(e.get("type") or "").lower()
    url = str(e.get("url") or e.get("serverUrl") or "")
    if typ in ("http", "sse", "streamable-http", "streamablehttp") or url:
        out.update(transport="sse" if typ == "sse" else "http", url=url or str(e.get("serverUrl") or ""),
                   headers=dict(e.get("headers") or {}))
        return out
    out["command"] = str(e.get("command") or "")
    out["args"] = [str(a) for a in (e.get("args") or [])] if isinstance(e.get("args"), list) else []
    env = e.get("env") if isinstance(e.get("env"), dict) else e.get("environment")
    out["env"] = dict(env or {}) if isinstance(env, dict) else {}
    return out


def _build_entry(agent: str, existing: Any, f: dict[str, Any]) -> dict[str, Any]:
    """把表单字段写回各家条目格式；保留已有条目中未涉及的未知字段。"""
    transport = str(f.get("transport") or "stdio").lower()
    enabled = bool(f.get("enabled", True))
    base: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
    if agent == "opencode":
        if transport in ("http", "sse", "remote"):
            entry: dict[str, Any] = {"type": "remote" if transport == "remote" else transport,
                                     "url": str(f.get("url") or ""), "headers": dict(f.get("headers") or {}),
                                     "enabled": enabled}
        else:
            args = [str(a) for a in (f.get("args") or []) if str(a).strip()]
            entry = {"type": "local", "command": [str(f.get("command") or ""), *args],
                     "environment": dict(f.get("env") or {}), "enabled": enabled}
        base.update(entry)
        return base
    if transport in ("http", "sse"):
        entry = {"type": transport, "url": str(f.get("url") or "")}
        if f.get("headers"):
            entry["headers"] = dict(f.get("headers") or {})
        if agent in _TYPED or "type" in base:
            entry["type"] = transport
        base.update(entry)
        _set_enabled_flag(agent, base, enabled)
        return base
    args = [str(a) for a in (f.get("args") or []) if str(a).strip()]
    env = {str(k): str(v) for k, v in (f.get("env") or {}).items()}
    entry = {"command": str(f.get("command") or ""), "args": args}
    if agent in _TYPED:
        entry = {"type": "stdio", **entry}
    if env or agent in _TYPED or "env" in base:
        entry["env"] = env
    base = {"type": base.get("type")} if "type" in base and agent in _TYPED else base
    base.pop("url", None) if transport == "stdio" and agent in _TYPED else None
    if transport == "stdio" and "type" in base and agent not in _TYPED:
        base.pop("type", None)
    base.update(entry)
    _set_enabled_flag(agent, base, enabled)
    return base


def list_servers(agent: str, config_path: str | os.PathLike | None = None) -> dict[str, Any]:
    """返回 {ok, path, exists, items:[AssetItem], error}。"""
    path = _cfg_path(agent, config_path)
    if not supported(agent):
        return {"ok": False, "path": str(path), "exists": path.exists(), "items": [], "error": "该 Agent 暂不支持 MCP 写入"}
    try:
        data = _read(agent, path)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "path": str(path), "exists": path.exists(), "items": [], "error": f"配置解析失败：{e}"}
    items: list[AssetItem] = []
    if _fmt(agent) == "trae":
        lst = data.get("mcp_servers") if isinstance(data.get("mcp_servers"), list) else []
        for it in lst:
            if isinstance(it, dict) and it.get("name"):
                n = str(it["name"])
                info = _normalize(agent, n, it)
                items.append(AssetItem(agent, KIND_MCP, n, description=_summary(info), path=str(path),
                                      enabled=info["enabled"], readonly=False,
                                      meta={**info, "source": "trae"}))
    else:
        servers = _servers_dict(agent, data)
        # opencode 旧格式 mcp.servers 合并展示（平铺优先）
        if agent == "opencode" and isinstance(servers.get("servers"), dict):
            nested = servers.get("servers") or {}
            merged = {**nested, **{k: v for k, v in servers.items() if k != "servers"}}
            servers = merged
        for n, entry in servers.items():
            info = _normalize(agent, str(n), entry)
            items.append(AssetItem(agent, KIND_MCP, str(n), description=_summary(info), path=str(path),
                                   enabled=info["enabled"], readonly=False,
                                   meta={**info, "source": "map", "aliases": ["voicework"] if n == "voicework" else []}))
    items.sort(key=lambda x: (not x.enabled, x.name.lower()))
    return {"ok": True, "path": str(path), "exists": path.exists(), "items": items, "error": ""}


def _summary(info: dict[str, Any]) -> str:
    if info.get("transport") in ("http", "sse") or info.get("url"):
        return f"{info.get('transport', 'http')} · {info.get('url', '')}"
    cmd = info.get("command") or ""
    args = " ".join(info.get("args") or [])
    return ("stdio · " + (cmd + (" " + args if args else ""))).strip(" ·")


def save_server(agent: str, name: str, fields: dict[str, Any], original_name: str = "",
                config_path: str | os.PathLike | None = None,
                backup_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    from .base import safe_rel_name

    if not supported(agent):
        return {"ok": False, "error": "该 Agent 暂不支持 MCP 写入"}
    try:
        new_name = safe_rel_name(name)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    info = _build_entry_fields(agent, fields)
    if info["transport"] == "stdio" and not info["command"]:
        return {"ok": False, "error": "stdio 类型需要填写启动命令"}
    if info["transport"] in ("http", "sse") and not info["url"]:
        return {"ok": False, "error": "远程类型需要填写 URL"}
    if agent == "opencode":
        cmd = fields.get("command")
        if not isinstance(cmd, str):
            info["command"] = ""
    path = _cfg_path(agent, config_path)
    try:
        data = _read(agent, path)
        old_name = (original_name or new_name).strip()
        fmt = _fmt(agent)
        if fmt == "trae":
            lst = data.get("mcp_servers")
            if not isinstance(lst, list):
                lst = []
                data["mcp_servers"] = lst
            idx = next((i for i, it in enumerate(lst) if isinstance(it, dict) and it.get("name") == old_name), None)
            if idx is None and any(isinstance(it, dict) and it.get("name") == new_name for it in lst):
                return {"ok": False, "error": f"已存在同名 MCP：{new_name}"}
            existing = lst[idx] if idx is not None else None
            entry = _build_entry(agent, existing, {**info, "name": new_name})
            if agent == "trae":
                entry = _build_trae_entry(agent, existing, info, new_name)
            if idx is None:
                lst.append(entry)
            else:
                lst[idx] = entry
            backup = write_yaml(path, data, backup_dir=backup_dir)
            return {"ok": True, "backup": backup, "path": str(path)}
        servers = _servers_dict(agent, data, create=True)
        if old_name != new_name:
            if new_name in servers and new_name != old_name:
                return {"ok": False, "error": f"已存在同名 MCP：{new_name}"}
            existing = servers.pop(old_name, None)
        else:
            existing = servers.get(new_name)
        entry = _build_entry(agent, existing, info)
        if agent == "trae":
            entry = _build_trae_entry(agent, existing, info, new_name)
        servers[new_name] = entry
        backup = write_json(path, data, backup_dir=backup_dir) if fmt not in ("yaml_map", "trae") else write_yaml(
            path, data, backup_dir=backup_dir)
        return {"ok": True, "backup": backup, "path": str(path)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _build_entry_fields(agent: str, fields: dict[str, Any]) -> dict[str, Any]:
    out = dict(fields)
    out["transport"] = str(out.get("transport") or "stdio").lower()
    out["args"] = [str(a) for a in (out.get("args") or []) if str(a).strip()]
    out["env"] = {str(k): str(v) for k, v in (out.get("env") or {}).items() if str(k).strip()}
    out["headers"] = {str(k): str(v) for k, v in (out.get("headers") or {}).items() if str(k).strip()}
    return out


def _build_trae_entry(agent: str, existing: Any, info: dict[str, Any], name: str) -> dict[str, Any]:
    base = dict(existing) if isinstance(existing, dict) else {}
    base.update({"name": name, "type": info["transport"] if info["transport"] != "stdio" else "stdio"})
    if info["transport"] == "stdio":
        base.update({"command": info["command"], "args": info["args"], "env": info["env"]})
        base.pop("url", None)
        base.pop("headers", None)
    else:
        base.update({"url": info["url"]})
        if info.get("headers"):
            base["headers"] = info["headers"]
        base.pop("command", None)
        base.pop("args", None)
        base.pop("env", None)
    if not info.get("enabled", True):
        base["disabled"] = True
    else:
        base.pop("disabled", None)
        base.pop("enabled", None)
    return base


def delete_server(agent: str, name: str, config_path: str | os.PathLike | None = None,
                  backup_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    if not supported(agent):
        return {"ok": False, "error": "该 Agent 暂不支持 MCP 写入"}
    path = _cfg_path(agent, config_path)
    try:
        data = _read(agent, path)
        fmt = _fmt(agent)
        if fmt == "trae":
            lst = data.get("mcp_servers")
            if not isinstance(lst, list):
                return {"ok": False, "error": "配置中没有 MCP 列表"}
            kept = [it for it in lst if not (isinstance(it, dict) and it.get("name") == name)]
            if len(kept) == len(lst):
                return {"ok": False, "error": f"未找到 MCP：{name}"}
            data["mcp_servers"] = kept
            return {"ok": True, "backup": write_yaml(path, data, backup_dir=backup_dir)}
        servers = _servers_dict(agent, data)
        if name not in servers:
            return {"ok": False, "error": f"未找到 MCP：{name}"}
        del servers[name]
        backup = write_yaml(path, data, backup_dir=backup_dir) if fmt == "yaml_map" else write_json(
            path, data, backup_dir=backup_dir)
        return {"ok": True, "backup": backup}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def set_enabled(agent: str, name: str, enabled: bool, config_path: str | os.PathLike | None = None,
                backup_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    if not supported(agent):
        return {"ok": False, "error": "该 Agent 暂不支持 MCP 写入"}
    path = _cfg_path(agent, config_path)
    try:
        data = _read(agent, path)
        fmt = _fmt(agent)
        if fmt == "trae":
            lst = data.get("mcp_servers") if isinstance(data.get("mcp_servers"), list) else []
            target = next((it for it in lst if isinstance(it, dict) and it.get("name") == name), None)
            if target is None:
                return {"ok": False, "error": f"未找到 MCP：{name}"}
            if enabled:
                target.pop("disabled", None)
                target.pop("enabled", None)
            else:
                target["disabled"] = True
            return {"ok": True, "backup": write_yaml(path, data, backup_dir=backup_dir)}
        servers = _servers_dict(agent, data)
        entry = servers.get(name)
        if not isinstance(entry, dict):
            return {"ok": False, "error": f"未找到 MCP：{name}"}
        _set_enabled_flag(agent, entry, enabled)
        backup = write_yaml(path, data, backup_dir=backup_dir) if fmt == "yaml_map" else write_json(
            path, data, backup_dir=backup_dir)
        return {"ok": True, "backup": backup}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
