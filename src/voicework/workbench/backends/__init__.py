"""工作台 Agent 后端工厂。"""
from __future__ import annotations

from typing import Any

from .base import AgentBackend, BackendEvent, BackendRunResult
from .cli_backend import CliBackend
from .cli_profiles import CliProfile, build_args, parse_stream_json_line, resolve_profile
from .opencode_backend import OpencodeBackend


def create_backend(agent_key: str, settings: Any) -> AgentBackend:
    """按 agent key 创建后端：opencode 走 HTTP/SSE；其余走通用 CLI 适配层。"""
    key = (agent_key or "").strip() or "opencode"
    if key == "opencode":
        return OpencodeBackend(settings)
    wb = (settings.get("workbench") or {}) if settings is not None else {}
    timeout_s = float(wb.get("cli_timeout_s", 600) or 600)
    return CliBackend(resolve_profile(key, settings), timeout_s=timeout_s)


__all__ = [
    "AgentBackend",
    "BackendEvent",
    "BackendRunResult",
    "CliBackend",
    "CliProfile",
    "OpencodeBackend",
    "build_args",
    "create_backend",
    "parse_stream_json_line",
    "resolve_profile",
]
