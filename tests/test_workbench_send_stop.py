"""工作台输入栏单按钮（发送/停止合并）：按文本与任务状态切换文案与行为。"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from voicework.workbench import models as M
from voicework.workbench.store import WorkbenchStore


def _app() -> QApplication:
    return QApplication.instance() or QApplication(sys.argv[:1])


class _FakeOrch:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def cancel_task(self, task_id: str) -> None:
        self.calls.append(("cancel", task_id))

    def follow_up(self, task_id: str, text: str):
        self.calls.append(("follow_up", task_id, text))
        return None


def test_send_stop_merged_button(tmp_path):
    _app()
    from voicework.ui.workbench_page import WorkbenchPage

    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path), default_agent="opencode")
        orch = _FakeOrch()
        page = WorkbenchPage(store=st, orchestrator=orch)
        btn = page._send_btn

        # 1) 无任务 + 空文本 → 发送（禁用）
        assert btn.text() == "发送" and not btn.isEnabled()

        # 2) 输入文字 → 发送（启用），点击走发送
        page._input.setText("hello")
        assert btn.text() == "发送" and btn.isEnabled()
        sent: list[str] = []
        orig_send = page._on_send
        page._on_send = lambda: sent.append(page._input.text())  # type: ignore[method-assign]
        btn.click()
        assert sent == ["hello"]
        page._on_send = orig_send  # type: ignore[method-assign]
        page._input.clear()
        assert not btn.isEnabled()

        # 3) 当前任务活跃 + 空文本 → 停止，点击取消任务
        task = st.create_task(ws.id, "t", "p", "opencode")
        page._current_ws_id = ws.id
        page._current_task_id = task.id
        page._update_action_buttons(task)
        assert btn.text() == "停止" and btn.isEnabled()
        btn.click()
        assert orch.calls[-1] == ("cancel", task.id)

        # 4) 活跃任务 + 有文字 → 发送（追加指示走 follow_up）
        page._input.setText("继续")
        assert btn.text() == "发送" and btn.isEnabled()
        btn.click()
        assert orch.calls[-1] == ("follow_up", task.id, "继续")

        # 5) 任务结束 + 空文本 → 回到发送（禁用）
        st.update_task(task.id, status=M.DONE)
        page._update_action_buttons(st.get_task(task.id))
        assert btn.text() == "发送" and not btn.isEnabled()
    finally:
        st.close()
