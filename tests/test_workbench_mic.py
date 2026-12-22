"""工作台输入栏左侧麦克风：提示语音输入，点击按状态发起/停止聆听。"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from voicework.workbench.store import WorkbenchStore


def _app() -> QApplication:
    return QApplication.instance() or QApplication(sys.argv[:1])


def test_workbench_mic_button_emits_and_toggles(tmp_path):
    _app()
    from voicework.ui.workbench_page import WorkbenchPage

    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        page = WorkbenchPage(store=st)
        mic = page._mic
        assert mic.isVisibleTo(page) is False or not page.isVisible()  # 页面未 show 时用 hidden 状态判断
        assert not mic.isHidden()
        assert "语音输入" in mic.toolTip()
        assert "Ctrl+Alt+Space" in mic.toolTip()

        got: list[str] = []
        page.listenRequested.connect(lambda: got.append("listen"))
        page.stopRequested.connect(lambda: got.append("stop"))

        mic.click()
        assert got == ["listen"]

        page.set_device_state("listening")
        assert page._listening is True
        assert "停止" in mic.toolTip()
        mic.click()
        assert got == ["listen", "stop"]

        page.set_device_state("idle")
        assert page._listening is False
        assert "语音输入" in mic.toolTip()
    finally:
        st.close()
