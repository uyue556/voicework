"""事件桥：AgentRuntime 的 EventBus（在后台线程发出）→ Qt 主线程信号。"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from ..agent.events import Event, EventBus


class EventBridge(QObject):
    """把 EventBus 的事件统一转成 Qt 信号（跨线程安全）。"""

    stateChanged = Signal(str, str)       # state, detail
    asrPartial = Signal(str)             # 草稿文本
    asrFinal = Signal(str)               # 定稿文本
    userText = Signal(str)               # 用户文本（语音定稿或打字）
    assistantDelta = Signal(str)         # AI 回复增量
    assistantDone = Signal(str)          # AI 回复完成
    toolCall = Signal(str)               # 工具调用描述
    toolResult = Signal(str, bool)       # 工具结果文本, 是否成功
    confirmRequested = Signal(str)       # 需要确认的文本
    errorOccurred = Signal(str)          # 错误信息
    done = Signal()
    historySaved = Signal(object)        # 一轮任务已写入历史（entry dict）

    def __init__(self, bus: EventBus, parent=None):
        super().__init__(parent)
        from ..agent import events as ev

        def on(kind, fn):
            bus.on(kind, lambda e: fn(e))

        on(ev.EVT_STATE, lambda e: self.stateChanged.emit(e.get("state", ""), e.get("detail", "")))
        on(ev.EVT_ASR_PARTIAL, lambda e: self.asrPartial.emit(e.get("text", "")))
        on(ev.EVT_ASR_FINAL, lambda e: self.asrFinal.emit(e.get("text", "")))
        on(ev.EVT_USER_TEXT, lambda e: self.userText.emit(e.get("text", "")))
        on(ev.EVT_ASSISTANT_DELTA, lambda e: self.assistantDelta.emit(e.get("delta", "")))
        on(ev.EVT_ASSISTANT_DONE, lambda e: self.assistantDone.emit(e.get("text", "")))
        on(ev.EVT_TOOL_CALL, lambda e: self.toolCall.emit(e.get("text", "")))
        on(ev.EVT_TOOL_RESULT, lambda e: self.toolResult.emit(e.get("text", ""), bool(e.get("ok", False))))
        on(ev.EVT_CONFIRM, lambda e: self.confirmRequested.emit(e.get("message", "")))
        on(ev.EVT_ERROR, lambda e: self.errorOccurred.emit(e.get("message", "")))
        on(ev.EVT_DONE, lambda e: self.done.emit())
        on(ev.EVT_HISTORY_SAVED, lambda e: self.historySaved.emit(e.get("entry", {})))
