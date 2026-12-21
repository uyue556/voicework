"""把 voicework 作为 MCP server 写入各 agent 的原生配置（幂等，可卸载）。

写入位置（已核实）：
  - Claude Code:      ~/.claude.json → mcpServers["voicework"] = {type:"stdio", command, args}
  - Claude Desktop:   %APPDATA%\\Claude\\claude_desktop_config.json → mcpServers["voicework"] = {command, args, env}
  - opencode:         ~/.config/opencode/opencode.json → mcp["voicework"] = {type:"local", command:[...], environment:{...}}
  - Cursor:           ~/.cursor/mcp.json → mcpServers["voicework"] = {command, args}
  - Gemini CLI:       ~/.gemini/settings.json → mcpServers["voicework"] = {command, args, env}
  - Hermes Agent:     ~/.hermes/config.yaml → mcp_servers["voicework"] = {command, args, env}
  - Pi CLI:           ~/.pi/agent/mcp.json → mcpServers["voicework"] = {command, args, env}
  - Antigravity:      ~/.gemini/config/mcp_config.json → mcpServers["voicework"] = {command, args, env}
  - Oh My Pi:         ~/.omp/agent/mcp.json → mcpServers["voicework"] = {command, args, env}
  - GitHub Copilot:   ~/.copilot/mcp-config.json → mcpServers["voicework"] = {type:"stdio", command, args, env}
  - WorkBuddy:        ~/.workbuddy/mcp.json → mcpServers["voicework"] = {command, args, env}
  - Kimi Code:        ~/.kimi-code/mcp.json（旧版 ~/.kimi/mcp.json）→ mcpServers["voicework"] = {command, args, env}
  - CodeBuddy:        ~/.codebuddy/mcp.json → mcpServers["voicework"] = {type:"stdio", command, args, env}
  - Qwen Code:        ~/.qwen/settings.json → mcpServers["voicework"] = {command, args, env}
  - Qoder CLI:        ~/.qoder-cn/settings.json 或 ~/.qoder/settings.json → mcpServers["voicework"] = {command, args, env}
  - iFlow CLI:        ~/.iflow/settings.json → mcpServers["voicework"] = {command, args, env}
  - TRAE CLI:         %APPDATA%\\trae_cli\\trae_cli.yaml → mcp_servers 列表追加 {name:"voicework", type:"stdio", ...}
  - MiniMax Code:     ~/.minimax/mcp.json → mcpServers["voicework"] = {command, args, env}
  - DeepSeek Harness: ~/.dsh/settings.yaml → mcpServers["voicework"] = {command, args, env}
  - ZCode:            ~/.zcode/cli/config.json → mcp.servers["voicework"] = {command, args, env}
  - Codex / Grok Build / OpenClaw: 仅检测，暂不自动写入

voicework MCP server 启动命令：
  源码态：python -m voicework.mcp_server
  打包态：<voicework.exe> --mcp
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .config_io import read_json, read_yaml, write_json, write_yaml
from .registry import SUPPORTED_MCP_AGENTS, config_path_for

MCP_SERVER_NAME = "voicework"

HOME = Path(os.path.expanduser("~"))

# JSON 顶层 mcpServers 配置
_JSON_MCP_SERVERS_AGENTS = (
    "claude", "cursor", "workbuddy", "claude_desktop", "gemini", "pi", "mcode", "agy", "omp", "copilot",
    "kimi", "codebuddy", "qwen", "qoder", "iflow",
)
# YAML map 形 MCP 表：agent -> 顶层键
_YAML_MAP_AGENTS = {"hermes": "mcp_servers", "dsh": "mcpServers"}


def server_launch_spec() -> dict:
    """返回 voicework MCP server 的启动方式（command + args + env）。"""
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        return {"command": exe, "args": ["--mcp"], "env": {}}
    # 源码态：用当前解释器（.venv python）
    return {"command": sys.executable, "args": ["-m", "voicework.mcp_server"], "env": {}}


def _claude_entry() -> dict:
    spec = server_launch_spec()
    return {"type": "stdio", "command": spec["command"], "args": spec["args"]}


def _opencode_entry() -> dict:
    spec = server_launch_spec()
    return {
        "type": "local",
        "command": [spec["command"], *spec["args"]],
        "environment": spec.get("env") or {},
        "enabled": True,
    }


def _cursor_entry() -> dict:
    spec = server_launch_spec()
    return {"command": spec["command"], "args": spec["args"]}


def _standard_stdio_entry() -> dict:
    spec = server_launch_spec()
    return {"command": spec["command"], "args": spec["args"], "env": spec.get("env") or {}}


def _typed_stdio_entry() -> dict:
    spec = server_launch_spec()
    return {"type": "stdio", "command": spec["command"], "args": spec["args"], "env": spec.get("env") or {}}


def _trae_entry() -> dict:
    spec = server_launch_spec()
    return {
        "name": MCP_SERVER_NAME,
        "type": "stdio",
        "command": spec["command"],
        "args": spec["args"],
        "env": spec.get("env") or {},
    }


def _json_entry(agent: str) -> dict:
    if agent == "claude":
        return _claude_entry()
    if agent == "cursor":
        return _cursor_entry()
    if agent in ("codebuddy", "copilot"):
        return _typed_stdio_entry()
    if agent in (
        "kimi", "qwen", "qoder", "iflow", "workbuddy", "claude_desktop", "gemini", "pi", "mcode", "agy", "omp",
    ):
        return _standard_stdio_entry()
    raise ValueError(f"暂不支持自动写入: {agent}")


def _target_config(agent: str) -> Path:
    if agent not in SUPPORTED_MCP_AGENTS:
        raise ValueError(f"暂不支持自动写入: {agent}")
    return config_path_for(agent)


def _install_trae(cfg_path: Path, backup_dir: str | os.PathLike | None) -> dict:
    data = read_yaml(cfg_path) if cfg_path.exists() else {}
    items = data.get("mcp_servers")
    if not isinstance(items, list):
        items = []
        data["mcp_servers"] = items
    entry = _trae_entry()
    idx = next(
        (i for i, it in enumerate(items) if isinstance(it, dict) and it.get("name") == MCP_SERVER_NAME),
        None,
    )
    if idx is not None and items[idx] == entry:
        return {"path": str(cfg_path), "changed": False, "backup": ""}
    if idx is None:
        items.append(entry)
    else:
        items[idx] = entry
    backup = write_yaml(cfg_path, data, backup_dir=backup_dir)
    return {"path": str(cfg_path), "changed": True, "backup": backup}


def _uninstall_trae(cfg_path: Path, backup_dir: str | os.PathLike | None) -> dict:
    data = read_yaml(cfg_path)
    items = data.get("mcp_servers")
    if not isinstance(items, list):
        return {"path": str(cfg_path), "changed": False, "backup": ""}
    kept = [it for it in items if not (isinstance(it, dict) and it.get("name") == MCP_SERVER_NAME)]
    if len(kept) == len(items):
        return {"path": str(cfg_path), "changed": False, "backup": ""}
    data["mcp_servers"] = kept
    backup = write_yaml(cfg_path, data, backup_dir=backup_dir)
    return {"path": str(cfg_path), "changed": True, "backup": backup}


def _nested_dict(data: dict, keys: tuple[str, ...]) -> dict:
    """取/建嵌套 dict（ZCode 的 mcp.servers）。"""
    cur: dict = data
    for k in keys:
        nxt = cur.get(k)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[k] = nxt
        cur = nxt
    return cur


def install_voicework_mcp(agent: str, *, backup_dir: str | os.PathLike | None = None, config_path: str | os.PathLike | None = None) -> dict:
    """把 voicework 写入指定 agent 的 MCP 配置；返回 {path, changed, backup}。

    agent: SUPPORTED_MCP_AGENTS 中的任意 key；config_path 可覆盖默认路径（测试用）。
    """
    if agent not in SUPPORTED_MCP_AGENTS:
        raise ValueError(f"暂不支持自动写入: {agent}")
    cfg_path = Path(config_path) if config_path else _target_config(agent)
    if agent == "trae":
        return _install_trae(cfg_path, backup_dir)

    if agent in _YAML_MAP_AGENTS:
        top = _YAML_MAP_AGENTS[agent]
        data = read_yaml(cfg_path) if cfg_path.exists() else {}
        servers = data.get(top)
        if not isinstance(servers, dict):
            servers = {}
            data[top] = servers
        entry = _standard_stdio_entry()
        if servers.get(MCP_SERVER_NAME) == entry:
            return {"path": str(cfg_path), "changed": False, "backup": ""}
        servers[MCP_SERVER_NAME] = entry
        backup = write_yaml(cfg_path, data, backup_dir=backup_dir)
        return {"path": str(cfg_path), "changed": True, "backup": backup}

    data = read_json(cfg_path) if cfg_path.exists() else {}
    if agent == "opencode":
        root = data.get("mcp")
        if not isinstance(root, dict):
            root = {}
            data["mcp"] = root
        entry = _opencode_entry()
        if root.get(MCP_SERVER_NAME) == entry:
            return {"path": str(cfg_path), "changed": False, "backup": ""}
        root[MCP_SERVER_NAME] = entry
    elif agent == "zcode":
        servers = _nested_dict(data, ("mcp", "servers"))
        entry = _standard_stdio_entry()
        if servers.get(MCP_SERVER_NAME) == entry:
            return {"path": str(cfg_path), "changed": False, "backup": ""}
        servers[MCP_SERVER_NAME] = entry
    else:
        servers = data.get("mcpServers")
        if not isinstance(servers, dict):
            servers = {}
            data["mcpServers"] = servers
        entry = _json_entry(agent)
        if servers.get(MCP_SERVER_NAME) == entry:
            return {"path": str(cfg_path), "changed": False, "backup": ""}
        servers[MCP_SERVER_NAME] = entry

    backup = write_json(cfg_path, data, backup_dir=backup_dir)
    return {"path": str(cfg_path), "changed": True, "backup": backup}


def uninstall_voicework_mcp(agent: str, *, backup_dir: str | os.PathLike | None = None, config_path: str | os.PathLike | None = None) -> dict:
    """从指定 agent 的 MCP 配置里移除 voicework；返回 {path, changed, backup}。"""
    if agent not in SUPPORTED_MCP_AGENTS:
        raise ValueError(f"暂不支持自动写入: {agent}")
    cfg_path = Path(config_path) if config_path else _target_config(agent)
    if not cfg_path.exists():
        return {"path": str(cfg_path), "changed": False, "backup": ""}
    if agent == "trae":
        return _uninstall_trae(cfg_path, backup_dir)

    if agent in _YAML_MAP_AGENTS:
        data = read_yaml(cfg_path)
        servers = data.get(_YAML_MAP_AGENTS[agent])
        if not isinstance(servers, dict) or MCP_SERVER_NAME not in servers:
            return {"path": str(cfg_path), "changed": False, "backup": ""}
        del servers[MCP_SERVER_NAME]
        backup = write_yaml(cfg_path, data, backup_dir=backup_dir)
        return {"path": str(cfg_path), "changed": True, "backup": backup}

    data = read_json(cfg_path)
    changed = False
    if agent == "opencode":
        root = data.get("mcp")
        if isinstance(root, dict):
            # 现行格式：mcp.voicework（平铺）；同时清理旧格式/其它工具可能写入的 mcp.servers.voicework
            if MCP_SERVER_NAME in root:
                del root[MCP_SERVER_NAME]
                changed = True
            nested = root.get("servers")
            if isinstance(nested, dict) and MCP_SERVER_NAME in nested:
                del nested[MCP_SERVER_NAME]
                changed = True
    elif agent == "zcode":
        mcp = data.get("mcp")
        servers = mcp.get("servers") if isinstance(mcp, dict) else None
        if isinstance(servers, dict) and MCP_SERVER_NAME in servers:
            del servers[MCP_SERVER_NAME]
            changed = True
    elif agent in _JSON_MCP_SERVERS_AGENTS:
        servers = data.get("mcpServers")
        if isinstance(servers, dict) and MCP_SERVER_NAME in servers:
            del servers[MCP_SERVER_NAME]
            changed = True
    else:
        raise ValueError(f"暂不支持自动写入: {agent}")
    if not changed:
        return {"path": str(cfg_path), "changed": False, "backup": ""}
    backup = write_json(cfg_path, data, backup_dir=backup_dir)
    return {"path": str(cfg_path), "changed": True, "backup": backup}
