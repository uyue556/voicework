"""语音助手的核心事件总线（与界面无关，可单测）。

设计：AgentRuntime 产出一串 Event；GUI 层订阅这些事件即可（bridge.py 把它们转成 Qt 信号）。
任何一条事件都不应阻塞；文本事件是「增量」，done 事件才是「完成」。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

# ── 事件类型 ────────────────────────────────────────────────
STATE_LISTENING = "listening"     # 开始聆听
STATE_THINKING = "thinking"       # 识别完成，思考中
STATE_ACTING = "acting"           # 执行工具
STATE_SPEAKING = "speaking"       # 播报中
STATE_DONE = "done"               # 本轮结束
STATE_ERROR = "error"             # 出错了
STATE_IDLE = "idle"               # 空闲

# ASR / 对话文本
EVT_ASR_PARTIAL = "asr_partial"   # 草稿文本（可能被后续覆盖）
EVT_ASR_FINAL = "asr_final"       # 定稿文本
EVT_USER_TEXT = "user_text"       # 用户输入（文字或语音定稿后的最终文本）
EVT_ASSISTANT_DELTA = "assistant_delta"  # AI 回复增量
EVT_ASSISTANT_DONE = "assistant_done"    # AI 回复完成

# 状态 / 工具
EVT_STATE = "state"               # 状态变化（载荷是 STATE_*）
EVT_TOOL_CALL = "tool_call"       # 工具开始调用
EVT_TOOL_RESULT = "tool_result"   # 工具返回
EVT_CONFIRM = "confirm"           # 请求确认（危险操作）
EVT_CONFIRM_RESULT = "confirm_result"
EVT_ERROR = "error"
EVT_DONE = "done"
EVT_HISTORY_SAVED = "history_saved"  # 一轮任务已写入历史（载荷：entry）


@dataclass
class Event:
    kind: str
    data: dict[str, Any] = field(default_factory=dict)

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)


class EventBus:
    """轻量同步事件总线：handler 可以是同步函数；异步版本由 GUI 自己用队列搬运。"""

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable[[Event], None]]] = {}
        self._all: list[Callable[[Event], None]] = []

    def on(self, kind: str, handler: Callable[[Event], None]) -> None:
        self._handlers.setdefault(kind, []).append(handler)

    def on_all(self, handler: Callable[[Event], None]) -> None:
        self._all.append(handler)

    def off(self, kind: str, handler: Callable[[Event], None]) -> None:
        """移除某个事件处理器（不存在时静默忽略）。"""
        handlers = self._handlers.get(kind)
        if handlers:
            try:
                handlers.remove(handler)
            except ValueError:
                pass

    def emit(self, event: Event) -> None:
        for h in self._all:
            h(event)
        for h in self._handlers.get(event.kind, []):
            h(event)
