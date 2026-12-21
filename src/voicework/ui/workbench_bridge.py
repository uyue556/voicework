"""工作台编排器事件 → Qt 信号桥（跨线程安全：信号自动排队到主线程）。"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class WorkbenchBridge(QObject):
    eventReceived = Signal(str, str, object)  # task_id, kind, payload

    def __init__(self, orchestrator=None, parent=None):
        super().__init__(parent)
        self._orch = orchestrator
        if orchestrator is not None:
            try:
                orchestrator.add_listener(self._on_event)
            except Exception:  # noqa: BLE001
                pass

    def _on_event(self, task_id: str, kind: str, payload: dict) -> None:
        try:
            self.eventReceived.emit(str(task_id), str(kind), dict(payload or {}))
        except Exception:  # noqa: BLE001
            pass
