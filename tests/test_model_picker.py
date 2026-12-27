"""模型选择 Popover 单测：尺寸上限、搜索、分组折叠、键盘选择、最近使用与 ChatPage 接入。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def _agent_opts():
    opts = []
    for prov, n in (("workbuddy", 12), ("opencode", 20), ("alibaba", 30), ("ds", 6)):
        for i in range(n):
            name = "DeepSeek V4.1 Flash" if i == 0 and prov == "ds" else f"Model {prov}-{i}"
            opts.append({"value": f"{prov}/{name.lower().replace(' ', '-')}", "label": name})
    return opts


def _chat_opts():
    return [
        {"value": "", "label": "默认模型", "hint": "deepseek-flash"},
        {"value": "m1", "label": "我的模型", "hint": "my-model"},
    ]


def test_helpers():
    from voicework.ui.model_picker import provider_of, push_recent

    assert provider_of({"value": "ds/deepseek-flash"}) == "ds"
    assert provider_of({"value": "x", "provider": "P"}) == "P"
    assert push_recent(["a", "b"], "c") == ["c", "a", "b"]
    assert push_recent(["a", "b"], "a") == ["a", "b"]
    assert push_recent(["a", "b", "c", "d", "e"], "f") == ["f", "a", "b", "c", "d"]


def test_popup_size_tabs_search_and_fold(qapp):
    from voicework.ui.model_picker import MAX_HEIGHT, POPUP_WIDTH, ModelPickerPopup

    opts = _agent_opts()
    pop = ModelPickerPopup(chat_options=_chat_opts(), agent_options=opts,
                           current_chat="", current_agent="ds/deepseek-v4.1-flash",
                           recent=["opencode/model-opencode-0"], agent_hint="默认模型 · 共 68 个")
    try:
        # 默认对话模型页：只有两项，不显示搜索
        assert pop.tab == "chat" and not pop._search.isVisibleTo(pop)
        chats = [r for r in pop._rows if r.kind == "chat"]
        assert [r.value for r in chats] == ["", "m1"] and chats[0]._current is True
        # 尺寸限制
        assert pop.width() == POPUP_WIDTH and pop.height() <= MAX_HEIGHT
        # 切到 Agent 模型页：搜索框出现；默认只展开当前/最近所在分组，不会把 68 项全铺开
        pop.set_tab("agent")
        assert pop._search.isVisibleTo(pop)
        agent_rows = [r for r in pop._rows if r.kind == "agent"]
        total_agent_opts = len(opts)
        assert any(r.value == "" for r in agent_rows)          # 跟随默认
        assert len(agent_rows) < total_agent_opts               # 有折叠
        assert "ds" in pop._expanded and "opencode" in pop._expanded and "alibaba" not in pop._expanded
        cur_rows = [r for r in agent_rows if r.value == "ds/deepseek-v4.1-flash"]
        assert cur_rows and cur_rows[0]._current is True
        assert any(r.value == "opencode/model-opencode-0" for r in agent_rows)  # 最近使用置顶
        assert pop.height() <= MAX_HEIGHT
        # 折叠展开
        n_before = len([r for r in pop._rows if r.kind == "agent"])
        pop._toggle_group("workbuddy")
        assert len([r for r in pop._rows if r.kind == "agent"]) > n_before
        # 搜索过滤（名称 / provider / id）
        pop._search.setText("alibaba")
        vals = [r.value for r in pop._rows if r.kind == "agent"]
        assert any(v.startswith("alibaba/") for v in vals) and not any(v.startswith("opencode/") for v in vals)
        pop._search.setText("deepseek v4.1")
        vals = [r.value for r in pop._rows if r.kind == "agent" and r.value]
        assert vals == ["ds/deepseek-v4.1-flash"]  # 固定的「跟随默认」仍置顶
        assert [r.value for r in pop._rows if r.kind == "agent"][0] == ""
        pop._search.setText("zzz-no-match")
        assert [r.value for r in pop._rows if r.kind == "agent"] == [""]  # 只剩固定的跟随默认
        assert pop.height() <= MAX_HEIGHT
    finally:
        pop.close()


def test_popup_keyboard_selection_and_manage(qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from voicework.ui.model_picker import ModelPickerPopup

    pop = ModelPickerPopup(chat_options=_chat_opts(), agent_options=_agent_opts(),
                           current_chat="m1", current_agent="", recent=[], tab="agent")
    got = []
    managed = []
    pop.chosen.connect(lambda k, v: got.append((k, v)))
    pop.manageRequested.connect(lambda: managed.append(1))
    try:
        pop.show()
        qapp.processEvents()
        # 初始高亮在当前项（跟随默认，第 0 行）
        assert pop._rows[pop._hi].value == ""
        QTest.keyClick(pop._search, Qt.Key_Down)
        assert pop._hi == 1
        QTest.keyClick(pop._search, Qt.Key_Up)
        assert pop._hi == 0
        QTest.keyClick(pop._search, Qt.Key_Return)
        qapp.processEvents()
        assert got == [("agent", "")]
        # Esc 关闭不选中；管理按钮发信号
        pop.show()
        qapp.processEvents()
        QTest.keyClick(pop._search, Qt.Key_Escape)
        assert not pop.isVisible()
        pop._manage.click()
        assert managed == [1]
    finally:
        pop.close()


def test_chat_page_integration_and_recents(qapp, tmp_path):
    from voicework.history import HistoryStore
    from voicework.ui.chat_page import ChatPage

    page = ChatPage(HistoryStore(tmp_path / "h.jsonl"))
    page._recent_path = lambda: tmp_path / "model_recents.json"  # type: ignore[method-assign]
    page.set_prefs({"workspace": "", "route": "auto", "chat_model": "", "agent_model": ""})
    page.set_chat_options(chat_models=_chat_opts(), agent_models=_agent_opts(), agent_hint="hint")
    try:
        page._open_prefs_menu("model")
        pop = page._model_picker
        assert pop is not None and pop.isVisible()
        assert pop.tab == "chat" and pop.width() <= 440
        # 选对话模型
        page._on_model_picked("chat", "m1")
        assert page.prefs()["chat_model"] == "m1"
        # 选 Agent 模型 → 记录最近使用并记住页签
        page._on_model_picked("agent", "opencode/model-opencode-3")
        assert page.prefs()["agent_model"] == "opencode/model-opencode-3"
        assert page._get_recent()[0] == "opencode/model-opencode-3"
        page._open_prefs_menu("model")
        pop2 = page._model_picker
        assert pop2.tab == "agent"
        # 再次打开时最近使用置顶且不在展开分组里重复展开全部
        agent_rows = [r.value for r in pop2._rows if r.kind == "agent"]
        assert "opencode/model-opencode-3" in agent_rows[:3]
        assert pop2.height() <= 420
        pop2.close()
    finally:
        page.deleteLater()
