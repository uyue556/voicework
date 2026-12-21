"""safety 确认机制：危险行为需要用户显式确认（语音"确认"或 GUI 按钮）。

暂时是纯内存实现；后续可接 HUD 的确认卡片。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field


@dataclass
class ConfirmRequest:
    id: str
    message: str
    timeout_s: float = 8.0
    answered: bool = False
    approved: bool = False
    _evt: threading.Event = field(default_factory=threading.Event)

    def wait(self) -> bool:
        """阻塞等待答复；超时返回 False。"""
        self._evt.wait(self.timeout_s)
        return self.approved

    def answer(self, approved: bool) -> None:
        if not self.answered:
            self.answered = True
            self.approved = approved
            self._evt.set()


class ConfirmManager:
    """极简：保存当前未决确认，供 HUD 展示与答复。"""

    def __init__(self) -> None:
        self._current: ConfirmRequest | None = None

    def create(self, message: str, timeout_s: float = 8.0) -> ConfirmRequest:
        import uuid

        req = ConfirmRequest(id=str(uuid.uuid4())[:8], message=message, timeout_s=timeout_s)
        self._current = req
        return req

    @property
    def current(self) -> ConfirmRequest | None:
        return self._current

    def answer(self, approved: bool) -> None:
        if self._current is not None:
            self._current.answer(approved)
