"""对话页「交给 Agent 重做」按钮单测（offscreen）。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from voicework.history import HistoryEntry, HistoryStore
from voicework.ui.chat_page import ChatPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _buttons(page: ChatPage, text: str) -> list[QPushButton]:
    return [b for b in page.findChildren(QPushButton) if b.text() == text]


def test_reassign_button_on_chat_turn_without_tools(tmp_path, qapp):
    store = HistoryStore(tmp_path / "history.jsonl")
    store.append(HistoryEntry(ts=100.0, user="今天珠海的天气怎么样？", assistant="我这边没法实时查天气。", thread_id="ta"))
    store.append(HistoryEntry(
        ts=200.0, user="打开记事本", assistant="已打开", thread_id="tb",
        tools=[{"text": "打开记事本", "ok": True}],
    ))
    page = ChatPage(store)

    page._active_thread_id = "ta"
    page.reload()
    btns = _buttons(page, "交给 Agent 重做")
    assert len(btns) == 1 and btns[0].isEnabled()

    received: list[tuple[str, float]] = []
    page.reassignRequested.connect(lambda t, s: received.append((t, s)))
    btns[0].click()
    assert received == [("ta", 100.0)]

    # 处理中（非 idle 状态）按钮禁用
    page.set_device_state("acting")
    assert btns[0].isEnabled() is False
    page.set_device_state("idle")
    assert btns[0].isEnabled() is True

    # 已调用过工具的回复不显示改派按钮
    page._active_thread_id = "tb"
    page.reload()
    assert _buttons(page, "交给 Agent 重做") == []
