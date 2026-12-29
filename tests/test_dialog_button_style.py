"""弹窗操作按钮样式一致性：告警/创建任务/编辑重发/模型向导/输入栏发送统一为 9px 圆角规范。

背景：Qt QSS 的 border-radius 超过按钮高度一半时不会收拢成胶囊，而是整条圆角失效画成直角，
所以统一使用具体像素值（高 36、圆角 9px、13px），禁止再出现 999px。
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QPushButton


def _app() -> QApplication:
    return QApplication.instance() or QApplication(sys.argv[:1])


def _no_invalid_radius(qss: str) -> bool:
    return "999px" not in qss and "border-radius: 9px" in qss


def test_new_task_dialog_buttons_match_dialog_spec(monkeypatch):
    _app()
    from voicework.ui import dialogs, workbench_page

    monkeypatch.setattr(workbench_page.model_catalog, "list_models_sync", lambda *a, **k: ([], ""))
    dlg = workbench_page.NewTaskDialog(None, [("opencode", "opencode")], default_agent="opencode")
    try:
        btns = {b.text(): b for b in dlg.findChildren(QPushButton)}
        cancel, ok = btns["取消"], btns["创建任务"]
        # 与 dialogs._dialog_button 完全同款：主/次按钮 QSS 前缀一致，仅追加禁用态
        assert cancel.styleSheet().startswith(dialogs.dialog_button_qss(False))
        assert ok.styleSheet().startswith(dialogs.dialog_button_qss(True))
        assert cancel.height() == ok.height() == 36
        for b in (cancel, ok):
            assert _no_invalid_radius(b.styleSheet())
        assert "padding: 0 16px" in cancel.styleSheet()
        assert "padding: 0 18px" in ok.styleSheet()
        assert "font-size: 13px" in ok.styleSheet()
    finally:
        dlg.close()


def test_prompt_edit_dialog_buttons_use_dialog_spec():
    _app()
    from voicework.ui import dialogs
    from voicework.ui.workbench_page import PromptEditDialog

    dlg = PromptEditDialog(None, text="hi")
    try:
        btns = {b.text(): b for b in dlg.findChildren(QPushButton)}
        cancel, ok = btns["取消"], btns["保存并重发"]
        assert cancel.styleSheet().startswith(dialogs.dialog_button_qss(False))
        assert ok.styleSheet().startswith(dialogs.dialog_button_qss(True))
        assert cancel.height() == ok.height() == 36
        assert _no_invalid_radius(cancel.styleSheet()) and _no_invalid_radius(ok.styleSheet())
    finally:
        dlg.close()


def test_model_setup_save_button_uses_valid_radius():
    _app()
    from voicework.ui.model_setup import ModelSetupDialog

    dlg = ModelSetupDialog(None)
    try:
        assert _no_invalid_radius(dlg._save_btn.styleSheet())
        assert "padding: 0 18px" in dlg._save_btn.styleSheet()
        # 次按钮（稍后填写/取消）本来就是 9px 圆角，两者现在一致
        assert "border-radius: 9px" in dlg._skip_btn.styleSheet()
    finally:
        dlg.close()


def test_workbench_send_button_uses_dialog_spec(tmp_path):
    _app()
    from voicework.ui import dialogs
    from voicework.ui.workbench_page import WorkbenchPage
    from voicework.workbench.store import WorkbenchStore

    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        page = WorkbenchPage(store=st)
        btn = page._send_btn
        assert btn.height() == 36
        assert btn.styleSheet().startswith(dialogs.dialog_button_qss(True))
        assert _no_invalid_radius(btn.styleSheet())
    finally:
        st.close()
