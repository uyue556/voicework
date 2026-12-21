"""agent 适配层：探测本机 Claude Code / opencode / Codex / Cursor 与国产 Kimi Code / CodeBuddy Code /
Qwen Code / Qoder CN CLI / iFlow CLI / TRAE CLI，读取 CC Switch 配置，并把 voicework 接入各 agent 的 MCP。

模块：
  - registry.py  探测本机 agent（which + 配置目录）
  - ccswitch.py  只读 CC Switch 的 cc-switch.db（provider 列表 / live-state）
  - config_io.py 读写各 agent 原生配置（JSON / YAML）+ 备份
  - mcp_install.py 把 voicework 作为 MCP server 写入各 agent 配置（幂等）
"""
from .ccswitch import CCStatus, read_ccswitch_status
from .config_io import backup_file, read_json, read_yaml, write_json, write_yaml
from .mcp_install import MCP_SERVER_NAME, install_voicework_mcp, uninstall_voicework_mcp
from .registry import SUPPORTED_MCP_AGENTS, AgentInfo, config_path_for, detect_agents, detect_one

__all__ = [
    "AgentInfo",
    "CCStatus",
    "MCP_SERVER_NAME",
    "SUPPORTED_MCP_AGENTS",
    "backup_file",
    "config_path_for",
    "detect_agents",
    "detect_one",
    "install_voicework_mcp",
    "read_ccswitch_status",
    "read_json",
    "read_yaml",
    "uninstall_voicework_mcp",
    "write_json",
    "write_yaml",
]
