"""工作台任务详情页：顶部不再重复显示任务标题（标题由左侧任务列表承担）。"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from voicework.workbench.store import WorkbenchStore


def _app() -> QApplication:
    return QApplication.instance() or QApplication(sys.argv[:1])


def test_task_detail_hides_title_and_shows_meta(tmp_path):
    _app()
    from voicework.ui.workbench_page import WorkbenchPage

    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path), default_agent="opencode")
        t = st.create_task(ws.id, "你好", "你好", "opencode", model="opencode/hy4-flash-free")
        st.append_event(t.id, "user_text", {"text": "你好"})

        page = WorkbenchPage(store=st)
        page._current_ws_id = ws.id
        page.select_task(t.id)

        # 顶部标题控件始终隐藏，不进入布局
        assert page._task_title.isHidden()
        assert page.layout().indexOf(page._task_title) == -1
        # 元信息行照常显示
        assert "opencode" in page._task_meta.text()
        assert "opencode/hy4-flash-free" in page._task_meta.text()

        # 切换/清空选择时也不应把标题重新显示出来
        page._render_empty("任务不存在")
        assert page._task_title.isHidden()
        assert page._task_meta.text() == ""
    finally:
        st.close()
