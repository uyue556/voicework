"""无边框标题栏/弹窗组件单测（offscreen）。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QPushButton

from voicework.ui import dialogs
from voicework.ui.title_bar import (
    HT_BOTTOM,
    HT_BOTTOMLEFT,
    HT_BOTTOMRIGHT,
    HT_LEFT,
    HT_RIGHT,
    HT_TOP,
    HT_TOPLEFT,
    HT_TOPRIGHT,
    FramelessDialog,
    WindowControls,
    edge_at,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_edge_at_edges_and_corners():
    w, h, b = 1000, 700, 6
    assert edge_at(QPoint(500, 350), w, h, b) == 0
    assert edge_at(QPoint(2, 350), w, h, b) == HT_LEFT
    assert edge_at(QPoint(998, 350), w, h, b) == HT_RIGHT
    assert edge_at(QPoint(500, 2), w, h, b) == HT_TOP
    assert edge_at(QPoint(500, 698), w, h, b) == HT_BOTTOM
    assert edge_at(QPoint(1, 1), w, h, b) == HT_TOPLEFT
    assert edge_at(QPoint(998, 1), w, h, b) == HT_TOPRIGHT
    assert edge_at(QPoint(1, 698), w, h, b) == HT_BOTTOMLEFT
    assert edge_at(QPoint(998, 698), w, h, b) == HT_BOTTOMRIGHT
    # 边界外/非边缘
    assert edge_at(QPoint(6, 300), w, h, b) == 0
    assert edge_at(QPoint(-1, 300), w, h, b) == 0
    assert edge_at(QPoint(1000, 300), w, h, b) == 0
    # border 参数生效
    assert edge_at(QPoint(4, 50), 100, 100, 5) == HT_LEFT
    assert edge_at(QPoint(5, 50), 100, 100, 5) == 0


def test_window_controls_signals_and_maximize_icon(qapp):
    c = WindowControls()
    emitted: list[str] = []
    c.minimizeClicked.connect(lambda: emitted.append("min"))
    c.maximizeClicked.connect(lambda: emitted.append("max"))
    c.closeClicked.connect(lambda: emitted.append("close"))
    assert c.min_button is not None and c.max_button is not None and c.close_button is not None
    assert c.max_button.toolTip() == "最大化"
    c.min_button.click()
    c.max_button.click()
    c.close_button.click()
    assert emitted == ["min", "max", "close"]
    c.set_maximized(True)
    assert c.max_button.toolTip() == "还原" and c.max_button.kind == "restore"
    c.set_maximized(False)
    assert c.max_button.toolTip() == "最大化" and c.max_button.kind == "max"

    close_only = WindowControls(show_min=False, show_max=False, show_close=True)
    assert close_only.min_button is None and close_only.max_button is None
    assert close_only.close_button is not None


def test_frameless_dialog_structure_and_close(qapp):
    dlg = FramelessDialog(None, title="测试标题", subtitle="测试副标题")
    assert dlg.windowFlags() & Qt.FramelessWindowHint
    assert dlg._title_bar is not None
    assert dlg._title_bar._title.text() == "测试标题"
    assert dlg._title_bar._subtitle is not None
    dlg.show()
    qapp.processEvents()
    dlg._title_bar._controls.close_button.click()
    qapp.processEvents()
    assert dlg.result() == QDialog.Rejected
    dlg.close()

    bare = FramelessDialog(None, build_title_bar=False)
    assert bare._title_bar is None
    assert bare.body_layout is not None
    bare.close()


def _modal_click(button_text: str, *, edit_text: str | None = None) -> None:
    def go() -> None:
        w = QApplication.activeModalWidget()
        if w is None:
            QTimer.singleShot(20, go)
            return
        if edit_text is not None:
            for le in w.findChildren(QLineEdit):
                le.setText(edit_text)
                break
        for b in w.findChildren(QPushButton):
            if b.text() == button_text:
                b.click()
                return

    QTimer.singleShot(40, go)


def test_dialogs_helpers_with_frameless_and_return_values(qapp):
    _modal_click("确定")
    assert dialogs.ask_yes_no(None, "确认", "是否继续？", yes_text="确定", no_text="取消") is True
    _modal_click("取消")
    assert dialogs.ask_yes_no(None, "确认", "是否继续？", yes_text="确定", no_text="取消") is False
    _modal_click("保存", edit_text="新名字")
    assert dialogs.ask_text(None, "输入名称", "名称", "旧名字", ok_text="保存", cancel_text="取消") == "新名字"
    _modal_click("取消")
    assert dialogs.ask_text(None, "输入名称", "名称", "旧名字", ok_text="保存", cancel_text="取消") is None
    _modal_click("好的")
    assert dialogs.info(None, "提示", "完成") is None


def test_new_task_and_model_setup_dialogs_are_frameless(qapp, monkeypatch):
    from voicework.ui import workbench_page
    from voicework.ui.model_setup import ModelSetupDialog

    monkeypatch.setattr(workbench_page.model_catalog, "list_models_sync", lambda *a, **k: ([], ""))
    nd = workbench_page.NewTaskDialog(None, [("opencode", "opencode")], default_agent="opencode")
    assert nd.windowFlags() & Qt.FramelessWindowHint
    assert nd._title_bar is not None and nd._title_bar._title.text() == "新建任务"
    nd.close()

    md = ModelSetupDialog(None)
    assert md.windowFlags() & Qt.FramelessWindowHint
    assert md._title_bar is None and md._frameless_resizable is True
    assert md._controls.close_button is not None
    md.close()
