"""对话通道的通用 CLI Agent 执行器：复用工作台的 CliBackend，把事件桥接到对话事件总线。

与 opencode 通道的差异（v1）：
- CLI Agent 单轮无状态：多轮上下文通过 ``compose_prompt`` 把最近几轮对话拼进 prompt 前缀；
- 没有 opencode 的权限确认卡片 / 会话续接；子进程输出与工具调用通过事件桥接进时间线；
- 取消通过 ``CliBackend.cancel()``（Windows 下 taskkill /T /F）终止整棵进程树。
"""
from __future__ import annotations

from typing import Any

from . import events as ev
from .events import Event, EventBus
from ..workbench.backends import create_backend

MAX_CONTEXT_TURNS = 6
MAX_CONTEXT_CHARS = 300
MAX_CONTEXT_TOTAL = 1800


def compose_prompt(user_text: str, history: list[dict[str, str]] | None) -> str:
    """把最近若干轮对话拼进 prompt 前缀，让无状态的 CLI Agent 获得基本多轮上下文。"""
    turns = [
        m for m in (history or [])
        if isinstance(m, dict) and str(m.get("content") or "").strip()
    ]
    if not turns:
        return user_text
    lines: list[str] = []
    total = 0
    for m in turns[-MAX_CONTEXT_TURNS:]:
        role = "用户" if str(m.get("role") or "") == "user" else "助手"
        content = " ".join(str(m.get("content") or "").split())
        if len(content) > MAX_CONTEXT_CHARS:
            content = content[:MAX_CONTEXT_CHARS] + "…"
        line = f"{role}：{content}"
        if total + len(line) > MAX_CONTEXT_TOTAL:
            break
        lines.append(line)
        total += len(line)
    if not lines:
        return user_text
    return "以下是本对话之前的上下文（供参考）：\n" + "\n".join(lines) + "\n\n当前请求：\n" + user_text


class ChatCliRunner:
    """一次 CLI Agent 轮次的执行器（与 opencode Runner 的 run()/cancel() 用法对齐）。"""

    def __init__(self, bus: EventBus, settings: Any, *, on_sentence=None, backend_factory=None):
        self._bus = bus
        self._s = settings
        self._on_sentence = on_sentence
        self._backend_factory = backend_factory or create_backend
        self._backend = None
        self._cancelled = False
        self.session_id = ""
        self.error = ""

    async def run(self, prompt: str, *, agent_key: str, cwd: str) -> bool:
        self._cancelled = False
        self.error = ""
        self.session_id = ""
        chunks: list[str] = []

        def _on_event(kind: str, payload: dict[str, Any]) -> None:
            data = payload or {}
            if kind == "assistant_delta":
                delta = str(data.get("delta") or "")
                if delta:
                    chunks.append(delta)
                    self._bus.emit(Event(ev.EVT_ASSISTANT_DELTA, {"delta": delta}))
            elif kind == "tool_call":
                self._bus.emit(Event(ev.EVT_TOOL_CALL, {"id": data.get("id", ""), "text": data.get("text", "")}))
            elif kind == "tool_result":
                self._bus.emit(Event(ev.EVT_TOOL_RESULT, {
                    "id": data.get("id", ""), "text": data.get("text", ""), "ok": bool(data.get("ok", False)),
                }))
            elif kind == "error":
                msg = str(data.get("message") or "").strip()
                if msg:
                    self.error = msg
                    self._bus.emit(Event(ev.EVT_ERROR, {"message": msg}))
            # log / state / confirm：CLI 无确认卡片，其余忽略

        try:
            backend = self._backend_factory(agent_key, self._s)
        except Exception as e:  # noqa: BLE001
            msg = f"{agent_key} 不可用：{type(e).__name__}: {e}"
            self.error = msg
            self._bus.emit(Event(ev.EVT_ERROR, {"message": msg}))
            return False
        self._backend = backend
        self._bus.emit(Event(ev.EVT_STATE, {"state": ev.STATE_ACTING}))
        try:
            result = await backend.start(prompt, cwd, session_id="", model="", on_event=_on_event)
        except Exception as e:  # noqa: BLE001
            msg = self.error or f"{agent_key} 执行失败：{type(e).__name__}: {e}"
            self.error = msg
            self._bus.emit(Event(ev.EVT_ERROR, {"message": msg}))
            return False
        finally:
            self._backend = None

        self.session_id = str(getattr(result, "session_id", "") or "")
        status = str(getattr(result, "status", "") or "")
        if status == "failed" and not self.error:
            self.error = str(getattr(result, "error", "") or f"{agent_key} 执行失败")
            self._bus.emit(Event(ev.EVT_ERROR, {"message": self.error}))
        text = "".join(chunks).strip()
        if text and status == "done" and not self._cancelled and callable(self._on_sentence):
            try:
                await self._on_sentence(text)
            except Exception:  # noqa: BLE001
                pass
        return status == "done"

    async def cancel(self) -> None:
        self._cancelled = True
        backend = self._backend
        if backend is not None:
            try:
                await backend.cancel()
            except Exception:  # noqa: BLE001
                pass
