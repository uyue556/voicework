"""探测本机 agent 工具（Claude Code / Claude Desktop / opencode / Codex / Cursor / Gemini CLI / Grok Build /
OpenClaw / Hermes / Pi / Antigravity / Oh My Pi / GitHub Copilot CLI / Kimi Code / CodeBuddy Code / Qwen Code /
Qoder CLI / iFlow CLI / TRAE CLI / WorkBuddy / MiniMax Code / DeepSeek Harness / ZCode）。

纯函数、只读：不写任何文件，不执行任何 agent。
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HOME = Path(os.path.expanduser("~"))

# 支持「一键接入 / 移除 voicework MCP」的 agent（codex / grokbuild / openclaw 仅探测）
SUPPORTED_MCP_AGENTS = (
    "claude", "claude_desktop", "opencode", "cursor", "gemini", "hermes", "pi", "agy", "omp", "copilot",
    "workbuddy", "kimi", "codebuddy", "qwen", "qoder", "iflow", "trae", "mcode", "dsh", "zcode",
)


@dataclass
class AgentInfo:
    key: str
    name: str
    command: str
    installed: bool = False
    exe: str = ""
    config_file: str = ""
    config_exists: bool = False
    mcp_count: int = 0
    voicework_connected: bool = False
    note: str = ""
    vendor: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _which(cmd: str) -> str:
    return shutil.which(cmd) or shutil.which(cmd + ".exe") or shutil.which(cmd + ".cmd") or ""


def _which_any(*cmds: str, exclude: tuple[str, ...] = ()) -> str:
    for cmd in cmds:
        exe = _which(cmd)
        if exe and not any(x in exe.lower() for x in exclude):
            return exe
    return ""


def _env_dir(name: str, default: Path) -> Path:
    val = os.environ.get(name)
    return Path(val) if val else default


def _appdata(home: Path, env_name: str, fallback_rel: str) -> Path:
    val = os.environ.get(env_name)
    return Path(val) if val else home / fallback_rel


def config_path_for(agent: str, home: Path | None = None) -> Path:
    """返回各 agent 的用户级 MCP 配置文件路径（不创建文件）；未知 agent 抛 KeyError。"""
    h = Path(home) if home is not None else HOME
    if agent == "claude":
        return h / ".claude.json"
    if agent == "claude_desktop":
        return _appdata(h, "APPDATA", "AppData/Roaming") / "Claude" / "claude_desktop_config.json"
    if agent == "opencode":
        return h / ".config" / "opencode" / "opencode.json"
    if agent == "cursor":
        return h / ".cursor" / "mcp.json"
    if agent == "kimi":
        if os.environ.get("KIMI_CODE_HOME"):
            return Path(os.environ["KIMI_CODE_HOME"]) / "mcp.json"
        new_path = h / ".kimi-code" / "mcp.json"
        old_path = h / ".kimi" / "mcp.json"
        if new_path.exists():
            return new_path
        if old_path.exists():
            return old_path
        if (h / ".kimi-code").is_dir() or not (h / ".kimi").is_dir():
            return new_path
        return old_path
    if agent == "codebuddy":
        primary = h / ".codebuddy" / "mcp.json"
        alt = h / ".codebuddy" / ".mcp.json"
        if primary.exists():
            return primary
        if alt.exists():
            return alt
        return primary
    if agent == "qwen":
        return h / ".qwen" / "settings.json"
    if agent == "qoder":
        cn = h / ".qoder-cn" / "settings.json"
        glob = h / ".qoder" / "settings.json"
        if cn.exists():
            return cn
        if glob.exists():
            return glob
        if (h / ".qoder-cn").is_dir() or not (h / ".qoder").is_dir():
            return cn
        return glob
    if agent == "iflow":
        return h / ".iflow" / "settings.json"
    if agent == "trae":
        return _appdata(h, "APPDATA", "AppData/Roaming") / "trae_cli" / "trae_cli.yaml"
    if agent == "workbuddy":
        return h / ".workbuddy" / "mcp.json"
    if agent == "gemini":
        return h / ".gemini" / "settings.json"
    if agent == "grokbuild":
        return h / ".grok" / "config.toml"
    if agent == "openclaw":
        return h / ".openclaw" / "openclaw.json"
    if agent == "hermes":
        return h / ".hermes" / "config.yaml"
    if agent == "pi":
        return _env_dir("PI_CODING_AGENT_DIR", h / ".pi" / "agent") / "mcp.json"
    if agent == "mcode":
        return _env_dir("MINIMAX_DATA_DIR", h / ".minimax") / "mcp.json"
    if agent == "dsh":
        return _env_dir("DSH_HOME", h / ".dsh") / "settings.yaml"
    if agent == "agy":
        return h / ".gemini" / "config" / "mcp_config.json"
    if agent == "omp":
        return h / ".omp" / "agent" / "mcp.json"
    if agent == "copilot":
        return _env_dir("COPILOT_HOME", h / ".copilot") / "mcp-config.json"
    if agent == "zcode":
        return h / ".zcode" / "cli" / "config.json"
    raise KeyError(f"未知 agent: {agent}")


def _is_disabled(entry: Any) -> bool:
    return isinstance(entry, dict) and (bool(entry.get("disabled")) or entry.get("enabled") is False)


def _scan_json_mcp_servers(cfg: Path) -> tuple[int, bool, str]:
    """读 JSON 配置里的 mcpServers：返回 (live 数, voicework 已接入, note)。"""
    if not cfg.exists():
        return 0, False, ""
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict):
            return 0, False, ""
        live = {k: v for k, v in servers.items() if not _is_disabled(v)}
        return len(live), "voicework" in live, ""
    except Exception as e:  # noqa: BLE001
        return 0, False, f"配置读取失败: {type(e).__name__}"


def _scan_nested_json(cfg: Path, keys: tuple[str, ...]) -> tuple[int, bool, str]:
    """读 JSON 配置里的嵌套 server 表（如 ZCode 的 mcp.servers）：返回 (live 数, voicework 已接入, note)。"""
    if not cfg.exists():
        return 0, False, ""
    try:
        data: Any = json.loads(cfg.read_text(encoding="utf-8"))
        for k in keys:
            if not isinstance(data, dict):
                return 0, False, ""
            data = data.get(k)
        if not isinstance(data, dict):
            return 0, False, ""
        live = {k: v for k, v in data.items() if not _is_disabled(v)}
        return len(live), "voicework" in live, ""
    except Exception as e:  # noqa: BLE001
        return 0, False, f"配置读取失败: {type(e).__name__}"


def _scan_yaml_map(cfg: Path, top_key: str) -> tuple[int, bool, str]:
    """读 YAML 配置里的 map 形 MCP 表（Hermes 的 mcp_servers / dsh 的 mcpServers）。"""
    if not cfg.exists():
        return 0, False, ""
    try:
        import yaml

        data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
        items = data.get(top_key) if isinstance(data, dict) else None
        if not isinstance(items, dict):
            return 0, False, ""
        live = {k: v for k, v in items.items() if not _is_disabled(v)}
        return len(live), "voicework" in live, ""
    except Exception as e:  # noqa: BLE001
        return 0, False, f"配置读取失败: {type(e).__name__}"


def _scan_trae_yaml(cfg: Path) -> tuple[int, bool, str]:
    """读 TRAE CLI 的 YAML（mcp_servers 列表）：返回 (live 数, voicework 已接入, note)。"""
    if not cfg.exists():
        return 0, False, ""
    try:
        import yaml

        data = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
        items = data.get("mcp_servers") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return 0, False, ""
        live = [it for it in items if isinstance(it, dict) and it.get("name") and not _is_disabled(it)]
        return len(live), any(it.get("name") == "voicework" for it in live), ""
    except Exception as e:  # noqa: BLE001
        return 0, False, f"配置读取失败: {type(e).__name__}"


def _scan_toml_mcp_servers(cfg: Path) -> tuple[int, bool, str]:
    """读 TOML 配置里的 mcp_servers 表（Grok Build 的 config.toml）。"""
    if not cfg.exists():
        return 0, False, ""
    try:
        import tomllib

        data = tomllib.loads(cfg.read_text(encoding="utf-8"))
        items = data.get("mcp_servers") if isinstance(data, dict) else None
        if not isinstance(items, dict):
            return 0, False, ""
        live = {k: v for k, v in items.items() if not _is_disabled(v)}
        return len(live), "voicework" in live, ""
    except Exception as e:  # noqa: BLE001
        return 0, False, f"配置读取失败: {type(e).__name__}"


def _claude_info() -> AgentInfo:
    info = AgentInfo(key="claude", name="Claude Code", command="claude")
    exe = _which("claude")
    info.installed = bool(exe)
    info.exe = exe or ""
    cfg = HOME / ".claude.json"
    info.config_file = str(cfg)
    info.config_exists = cfg.exists()
    if cfg.exists():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            servers = data.get("mcpServers") or {}
            if isinstance(servers, dict):
                live = {k: v for k, v in servers.items() if not (isinstance(v, dict) and v.get("disabled"))}
                info.mcp_count = len(live)
                info.voicework_connected = "voicework" in live
        except Exception as e:  # noqa: BLE001
            info.note = f"配置读取失败: {type(e).__name__}"
    return info


def _opencode_info() -> AgentInfo:
    info = AgentInfo(key="opencode", name="opencode", command="opencode")
    exe = _which("opencode")
    info.installed = bool(exe)
    info.exe = exe or ""
    cfg = HOME / ".config" / "opencode" / "opencode.json"
    info.config_file = str(cfg)
    info.config_exists = cfg.exists()
    if cfg.exists():
        try:
            data = json.loads(cfg.read_text(encoding="utf-8"))
            mcp_root = data.get("mcp") or {}
            if isinstance(mcp_root, dict):
                # opencode 现行格式把 server 平铺在 mcp 下（mcp.context7 等）；旧格式/其它工具可能写在 mcp.servers。
                # 两种同时存在时取并集（平铺条目覆盖同名嵌套条目），否则会漏掉真正已接入的 server。
                servers: dict = {}
                nested = mcp_root.get("servers")
                if isinstance(nested, dict):
                    servers.update(nested)
                servers.update({k: v for k, v in mcp_root.items() if k != "servers"})
                live = {k: v for k, v in servers.items() if not _is_disabled(v)}
                info.mcp_count = len(live)
                info.voicework_connected = "voicework" in live
            prov = data.get("provider") or {}
            if isinstance(prov, dict) and prov:
                info.extra["provider"] = ", ".join(str(k) for k in prov.keys())
        except Exception as e:  # noqa: BLE001
            info.note = f"配置读取失败: {type(e).__name__}"
    return info


def _codex_info() -> AgentInfo:
    info = AgentInfo(key="codex", name="Codex", command="codex")
    exe = _which("codex")
    info.installed = bool(exe)
    info.exe = exe or ""
    cfg = HOME / ".codex" / "config.toml"
    info.config_file = str(cfg)
    info.config_exists = cfg.exists()
    return info


def _cursor_info() -> AgentInfo:
    info = AgentInfo(key="cursor", name="Cursor", command="cursor-agent")
    exe = _which("cursor-agent") or _which("cursor")
    info.installed = bool(exe)
    info.exe = exe or ""
    cfg = HOME / ".cursor" / "mcp.json"
    info.config_file = str(cfg)
    info.config_exists = cfg.exists()
    return info


def _app_installed(key: str, cfg: Path) -> bool:
    """桌面应用类 agent：按真实应用安装目录 / 配置是否存在判断已安装（仅存数据目录不算）。"""
    if cfg.exists():
        return True
    if key == "claude_desktop":
        appdata = _appdata(HOME, "APPDATA", "AppData/Roaming")
        localappdata = _appdata(HOME, "LOCALAPPDATA", "AppData/Local")
        return (appdata / "Claude").is_dir() or (localappdata / "AnthropicClaude").is_dir()
    if key == "workbuddy":
        localappdata = _appdata(HOME, "LOCALAPPDATA", "AppData/Local")
        return (localappdata / "Programs" / "WorkBuddy").is_dir() or (localappdata / "Programs" / "WorkBuddyAI").is_dir()
    if key == "agy":
        return (HOME / ".gemini" / "config").is_dir()
    return False


def _agent_info(
    key: str,
    name: str,
    command: str,
    vendor: str = "",
    *,
    cmds: tuple[str, ...] | None = None,
    exclude: tuple[str, ...] = (),
    scan: str = "json",
    app_installed: bool = False,
) -> AgentInfo:
    """通用探测：which + 读用户级 MCP 配置（只读）。scan: json | zcode | yaml_hermes | yaml_dsh | yaml_trae | toml | none。"""
    info = AgentInfo(key=key, name=name, command=command, vendor=vendor)
    exe = _which_any(*(cmds or (command,)), exclude=exclude)
    info.exe = exe or ""
    cfg = config_path_for(key)
    info.config_file = str(cfg)
    info.config_exists = cfg.exists()
    info.installed = bool(exe) or (app_installed and _app_installed(key, cfg))
    if not cfg.exists():
        return info
    if scan == "json":
        count, connected, note = _scan_json_mcp_servers(cfg)
    elif scan == "zcode":
        count, connected, note = _scan_nested_json(cfg, ("mcp", "servers"))
    elif scan == "yaml_hermes":
        count, connected, note = _scan_yaml_map(cfg, "mcp_servers")
    elif scan == "yaml_dsh":
        count, connected, note = _scan_yaml_map(cfg, "mcpServers")
    elif scan == "yaml_trae":
        count, connected, note = _scan_trae_yaml(cfg)
    elif scan == "toml":
        count, connected, note = _scan_toml_mcp_servers(cfg)
    elif scan == "none":
        count, connected, note = 0, False, "无原生 MCP 同步"
    else:
        count, connected, note = 0, False, ""
    info.mcp_count = count
    info.voicework_connected = connected
    info.note = note
    return info


_DETECTORS = {
    # 国外工具
    "claude": _claude_info,
    "claude_desktop": lambda: _agent_info("claude_desktop", "Claude Desktop", "claude-desktop", "Anthropic", app_installed=True),
    "opencode": _opencode_info,
    "codex": _codex_info,
    "cursor": _cursor_info,
    "gemini": lambda: _agent_info("gemini", "Gemini CLI", "gemini", "Google"),
    "grokbuild": lambda: _agent_info("grokbuild", "Grok Build", "grok", "xAI", scan="toml"),
    "openclaw": lambda: _agent_info("openclaw", "OpenClaw", "openclaw", "开源", scan="none"),
    "hermes": lambda: _agent_info("hermes", "Hermes Agent", "hermes", "Nous Research", scan="yaml_hermes"),
    "pi": lambda: _agent_info("pi", "Pi CLI", "pi", "开源"),
    "agy": lambda: _agent_info("agy", "Antigravity", "agy", "Google", cmds=("agy", "antigravity"), app_installed=True),
    "omp": lambda: _agent_info("omp", "Oh My Pi", "omp", "开源"),
    "copilot": lambda: _agent_info(
        "copilot", "GitHub Copilot CLI", "copilot", "GitHub",
        exclude=("copilot-shim", "microsoft vs code"),
    ),
    # 国产工具
    "kimi": lambda: _agent_info("kimi", "Kimi Code", "kimi", "月之暗面"),
    "codebuddy": lambda: _agent_info("codebuddy", "CodeBuddy Code", "codebuddy", "腾讯"),
    "qwen": lambda: _agent_info("qwen", "Qwen Code", "qwen", "阿里"),
    "qoder": lambda: _agent_info("qoder", "Qoder CLI", "qoderclicn", "阿里", cmds=("qoderclicn", "qoder")),
    "iflow": lambda: _agent_info("iflow", "iFlow CLI", "iflow", "心流"),
    "trae": lambda: _agent_info("trae", "TRAE CLI", "traecli", "字节跳动", scan="yaml_trae"),
    "workbuddy": lambda: _agent_info("workbuddy", "WorkBuddy", "workbuddy", "腾讯", cmds=("workbuddy", "buddy"), app_installed=True),
    "mcode": lambda: _agent_info("mcode", "MiniMax Code", "mcode", "MiniMax"),
    "dsh": lambda: _agent_info("dsh", "DeepSeek Harness", "dsh", "DeepSeek", scan="yaml_dsh"),
    "zcode": lambda: _agent_info("zcode", "ZCode", "zcode", "智谱", scan="zcode"),
}

ALL_KEYS = tuple(_DETECTORS.keys())


def detect_one(key: str) -> AgentInfo:
    fn = _DETECTORS.get(key)
    if fn is None:
        raise KeyError(f"未知 agent: {key}")
    return fn()


def detect_agents() -> list[AgentInfo]:
    """按固定顺序返回本机全部 agent 的探测结果（国外在前，国产在后）。"""
    return [fn() for fn in _DETECTORS.values()]
