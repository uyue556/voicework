"""工作台 Agent 后端抽象。

统一约定（均由 workbench 后台事件循环线程调用，除 answer_permission 可由任意线程调度）：
  - ``await start(prompt, cwd, session_id="", on_event=None)``：跑一轮，过程中通过
    ``on_event(kind, payload)`` 上报增量事件，结束时返回 ``BackendRunResult``；
  - ``await cancel()``：取消当前运行；
  - ``await answer_permission(request_id, decision)``：decision ∈ once | always | reject；
  - ``await send(text)``：向仍在运行的会话追加输入（可选）；
  - ``await close()``：释放资源。

事件 kind 与 models 的 EV_* 对齐：
  assistant_delta / tool_call / tool_result / confirm / error / log / state
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

EventCallback = Callable[[str, dict[str, Any]], None]


@dataclass
class BackendEvent:
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class BackendRunResult:
    status: str = "done"  # done | failed | cancelled
    exit_code: int | None = None
    session_id: str = ""
    error: str = ""


class AgentBackend:
    """后端基类。"""

    async def start(self, prompt: str, cwd: str, *, session_id: str = "", model: str = "",
                    on_event: EventCallback | None = None) -> BackendRunResult:
        raise NotImplementedError

    async def send(self, text: str) -> None:
        return None

    async def cancel(self) -> None:
        return None

    async def answer_permission(self, request_id: str, decision: str = "once") -> None:
        return None

    async def close(self) -> None:
        return None
