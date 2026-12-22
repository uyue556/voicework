"""voicework ↔ opencode 桥接层。

模块：
  - client.py   opencode v2 HTTP API + SSE 客户端
  - intent.py   意图分流（chat / agent / uncertain 三分类，见模块文档）
  - session.py  会话管理（每任务新会话 / 续聊 / 空闲过期）
  - runner.py   事件翻译（SSE → EventBus）+ 权限确认 + 任务执行
"""
from .client import OpencodeClient, OpencodeError, parse_sse_lines, read_password
from .intent import (
    ROUTE_AGENT,
    ROUTE_CHAT,
    ROUTE_COMPUTER,
    ROUTE_UNCERTAIN,
    classify,
    classify_route,
    looks_like_action,
    route,
)
from .runner import OpencodeRunner
from .session import SessionManager

__all__ = [
    "OpencodeClient",
    "OpencodeError",
    "OpencodeRunner",
    "SessionManager",
    "ROUTE_AGENT",
    "ROUTE_CHAT",
    "ROUTE_COMPUTER",
    "ROUTE_UNCERTAIN",
    "classify",
    "classify_route",
    "looks_like_action",
    "parse_sse_lines",
    "read_password",
    "route",
]
