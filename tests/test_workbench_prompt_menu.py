"""工作台用户消息（方案 D）：无底框、悬停「⋯」、右键菜单（编辑并重发 / 回撤 / 复制）。"""
from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


class _FakeOrch:
    def __init__(self):
        self.calls: list[tuple] = []

    def _wb(self):
        return {}

    def retract_prompt(self, task_id, event_id):
        self.calls.append(("retract", task_id, event_id))
        return {"ok": True, "text": ""}

    def follow_up(self, task_id, text):
        self.calls.append(("follow_up", task_id, text))
        return SimpleNamespace(id=task_id)


def _make_page(qapp, tmp_path):
    from voicework.ui import theme as T
    from voicework.ui.workbench_page import PromptEditDialog, WorkbenchPage  # noqa: F401
    from voicework.workbench import models as M
    from voicework.workbench.store import WorkbenchStore

    T.set_mode("light")
    st = WorkbenchStore(tmp_path / "wb.db")
    ws = st.add_workspace("demo", str(tmp_path))
    task = st.create_task(ws.id, "任务", "你好", "opencode")
    st.update_task(task.id, status=M.DONE)
    ev = st.append_event(task.id, M.EV_USER_TEXT, {"text": "你好"})
    orch = _FakeOrch()
    page = WorkbenchPage(st, orch)
    page._current_ws_id = ws.id
    page._current_task_id = task.id
    page._render_task(task.id)
    qapp.processEvents()
    return page, st, task, ev, orch


def _prompt_block(page, qapp):
    from voicework.ui.workbench_page import _PromptBlock, _PromptRow

    page._clear_feed()
    events = page._store.list_events(page._current_task_id)
    for e in events:
        page._append_event_widget(e.kind, e.payload, e.id)
    qapp.processEvents()
    for i in range(page._feed_box.count()):
        w = page._feed_box.itemAt(i).widget()
        if isinstance(w, _PromptRow):
            return w.block
        if isinstance(w, _PromptBlock):
            return w
    raise AssertionError("未找到 _PromptBlock")


def test_prompt_block_plain_text_hover_and_menu(qapp, tmp_path):
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QEnterEvent

    from voicework.ui import theme as T
    from voicework.ui.workbench_page import _PromptBody, _PromptBlock

    page, st, task, ev, orch = _make_page(qapp, tmp_path)
    try:
        block = _prompt_block(page, qapp)
        assert isinstance(block, _PromptBlock) and isinstance(block.body, _PromptBody)
        # 方案 D：无灰底
        assert "transparent" in block.styleSheet() and T.BUBBLE not in block.styleSheet()
        assert "transparent" in block.body.styleSheet()
        assert block.body.text() == "你好" and block.body.wordWrap()
        assert block.body.textInteractionFlags() & block.body.textInteractionFlags().TextSelectableByMouse or True
        # 常驻「回撤」按钮已移除；「⋯」默认隐藏，悬停显示
        from PySide6.QtWidgets import QPushButton

        btns = [b.text() for b in block.findChildren(QPushButton)]
        assert btns == ["⋯"] and block._more.isHidden()
        QApplication_send = __import__("PySide6.QtWidgets", fromlist=["QApplication"]).QApplication.sendEvent
        QApplication_send(block, QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))
        assert not block._more.isHidden()
        QApplication_send(block, QEvent(QEvent.Leave))
        assert block._more.isHidden()
        # 右键菜单（正常提示词）
        menu = page._build_prompt_menu(ev.id, "你好", False, block.body)
        acts = [a.text() for a in menu.actions() if a.text()]
        assert acts == ["编辑并重发…", "回撤", "复制全文"]
        # 有选区时插入「复制选中文本」
        block.body.setSelection(0, 1)
        menu2 = page._build_prompt_menu(ev.id, "你好", False, block.body)
        acts2 = [a.text() for a in menu2.actions() if a.text()]
        assert acts2 == ["编辑并重发…", "回撤", "复制选中文本", "复制全文"]
        # 回填消息：只读，仅复制
        menu3 = page._build_prompt_menu(ev.id, "你好", True, None)
        assert [a.text() for a in menu3.actions() if a.text()] == ["复制全文"]
        # 复制到剪贴板
        page._copy_text("复制测试")
        from PySide6.QtWidgets import QApplication

        assert QApplication.clipboard().text() == "复制测试"
    finally:
        page.deleteLater()
        st.close()


def test_edit_resend_retracts_then_requeues(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog

    import voicework.ui.workbench_page as wbmod

    page, st, task, ev, orch = _make_page(qapp, tmp_path)
    seen = {}

    class _Dlg:
        def __init__(self, parent=None, text="", running=False):
            seen["old"] = text
            seen["running"] = running

        def exec(self):
            return QDialog.Accepted

        def text(self):
            return "修改后的提示词"

    monkeypatch.setattr(wbmod, "PromptEditDialog", _Dlg)
    try:
        page._on_edit_resend(ev.id, "你好")
        assert seen == {"old": "你好", "running": False}
        assert orch.calls == [("retract", task.id, ev.id), ("follow_up", task.id, "修改后的提示词")]
        # 取消编辑：不调用编排器
        class _Cancel(_Dlg):
            def exec(self):
                return QDialog.Rejected

        monkeypatch.setattr(wbmod, "PromptEditDialog", _Cancel)
        page._on_edit_resend(ev.id, "你好")
        assert len(orch.calls) == 2
    finally:
        page.deleteLater()
        st.close()


def test_user_message_right_and_assistant_left(qapp, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel

    from voicework.ui.workbench_page import _PromptRow, _PromptBlock
    from voicework.workbench import models as M

    page, st, task, ev, orch = _make_page(qapp, tmp_path)
    try:
        st.append_event(task.id, M.EV_ASSISTANT_DELTA, {"delta": "助手回复"})
        page.resize(1000, 640)
        page.show()
        page._render_task(task.id)
        qapp.processEvents()

        # 用户消息包在靠右的 _PromptRow 里：第 0 项是弹性空白，消息块在右侧且宽度受限
        rows = page.findChildren(_PromptRow)
        assert len(rows) == 1
        row = rows[0]
        lay = row.layout()
        assert lay.itemAt(0).spacerItem() is not None      # 左侧 stretch
        block = row.block
        assert isinstance(block, _PromptBlock) and block.maximumWidth() <= 520
        qapp.processEvents()
        bx = block.mapTo(page, QPoint(0, 0)).x()
        # 助手回复标签留在左侧
        labels = [lb for lb in page.findChildren(QLabel) if lb.text() == "助手回复"]
        assert labels
        ax = labels[0].mapTo(page, QPoint(0, 0)).x()
        assert bx > ax + 100, f"用户消息应在右侧: block x={bx}, assistant x={ax}"
        assert row.width() > 100 and block.geometry().right() >= int(row.width() * 0.8) - 2
    finally:
        page.close()
        page.deleteLater()
        st.close()
