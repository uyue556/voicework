"""Agent 接入页排序单测：已接入 voicework 的 Agent 默认排前。"""
from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _info(key, name, installed=False, connected=False):
    return SimpleNamespace(key=key, name=name, installed=installed, voicework_connected=connected,
                           exe="", mcp_count=0, config_exists=False, note="", vendor="")


def test_sort_agent_infos_connected_first_then_installed_then_rest():
    from voicework.ui.pages import sort_agent_infos

    infos = [
        _info("claude", "Claude Code"),
        _info("codex", "Codex", installed=True),               # 已安装但不在 MCP 可写名单
        _info("opencode", "opencode", installed=True, connected=True),
        _info("cursor", "Cursor"),
        _info("workbuddy", "WorkBuddy", installed=True),        # 已安装可接入
        _info("dsh", "DeepSeek Harness", installed=True, connected=True),
    ]
    out = sort_agent_infos(infos)
    assert [a.key for a in out] == ["opencode", "dsh", "workbuddy", "codex", "claude", "cursor"]
    # 同级保持原顺序、不修改原列表
    assert [a.key for a in infos] == ["claude", "codex", "opencode", "cursor", "workbuddy", "dsh"]
    assert sort_agent_infos([]) == []


def test_agents_page_renders_connected_first():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from voicework.ui.pages import AgentsPage

    page = AgentsPage()
    page.set_agents([
        _info("claude", "Claude Code"),
        _info("opencode", "opencode", installed=True, connected=True),
        _info("workbuddy", "WorkBuddy", installed=True),
        _info("cursor", "Cursor"),
    ])
    app.processEvents()
    # _cards 按渲染顺序插入，dict 保序
    assert list(page._cards.keys()) == ["opencode", "workbuddy", "claude", "cursor"]
    page.deleteLater()


def test_agent_action_buttons_same_outline_style():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from voicework.ui import theme as T
    from voicework.ui.pages import AgentsPage

    T.set_mode("light")
    page = AgentsPage()
    page.set_agents([
        _info("claude", "Claude Code"),
        _info("opencode", "opencode", installed=True, connected=True),
        _info("workbuddy", "WorkBuddy", installed=True),
        _info("codex", "Codex", installed=True),
    ])
    app.processEvents()
    try:
        connect = page._cards["workbuddy"]["btn"]
        remove = page._cards["opencode"]["btn"]
        unsupported = page._cards["codex"]["btn"]
        disabled = page._cards["claude"]["btn"]
        # 统一尺寸
        for b in (connect, remove, unsupported, disabled):
            assert (b.width(), b.height()) == (72, 32)
        # 接入 / 移除 基础样式完全一致（同为描边），仅 hover 反馈不同
        base = lambda b: b.styleSheet().split("QPushButton:hover")[0]
        assert base(connect) == base(remove)
        assert "border-radius: 9px" in connect.styleSheet() and "background: transparent" in connect.styleSheet()
        assert f"background: {T.TEXT}" in connect.styleSheet()          # 接入 hover 变深色实心
        assert f"color: {T.ERR}" in remove.styleSheet()                   # 移除 hover 变警示红
        assert connect.isEnabled() and remove.isEnabled()
        assert connect.cursor().shape().name == "PointingHandCursor"
        assert remove.cursor().shape().name == "PointingHandCursor"
        # 未安装 / 暂不支持：禁用浅描边
        assert not disabled.isEnabled() and not unsupported.isEnabled()
        assert "disabled" not in disabled.text() and "暂不支持" in unsupported.text()
    finally:
        page.deleteLater()
