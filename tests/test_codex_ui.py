"""Codex 风格新界面（侧栏 / 对话 / 设置 / 主题）单测（offscreen）。"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def temp_settings(tmp_path, monkeypatch):
    import voicework.settings as st
    from voicework.ui import settings_io as sio

    (tmp_path / "config").mkdir()
    shutil.copy2(ROOT / "config" / "settings.yaml", tmp_path / "config" / "settings.yaml")
    (tmp_path / ".env").write_text(
        "DEEPSEEK_API_KEY=dk\nMIMO_API_KEY=mk\nVOLC_ASR_API_KEY=ak\n", encoding="utf-8"
    )
    monkeypatch.setattr(st, "APP_HOME", tmp_path)
    monkeypatch.setattr(sio, "CONFIG_DIR", tmp_path / "config")
    return tmp_path


def test_theme_palette_swaps_with_mode(qapp):
    from voicework.ui import theme as T

    T.set_mode("light")
    light_bg, light_text = T.BG, T.TEXT
    assert T.c("bg") == light_bg and T.PAPER == light_bg
    T.set_mode("dark")
    try:
        assert T.current_mode() == "dark"
        assert T.BG != light_bg and T.TEXT != light_text
        assert T.normalize_mode("深色") == "dark"
    finally:
        T.set_mode("light")


def test_settings_theme_segment_saves_to_yaml(temp_settings, qapp):
    from voicework.ui import settings_io as sio
    from voicework.ui import theme as T
    from voicework.ui.pages import SettingsPage

    T.set_mode("light")
    saved: list[int] = []
    page = SettingsPage(on_saved=lambda: saved.append(1))
    page._switch_category("appearance")
    page._theme.set_value("dark")
    page._on_theme_changed("dark")
    raw = sio.load_yaml_raw(temp_settings / "config" / "settings.yaml")
    assert sio.get_path(raw, "ui.theme") == "dark"
    assert len(saved) == 1
    assert "已自动保存" in page._status.text()
    page.reload()
    assert page._theme.value() == "dark"


def test_mainwindow_theme_button_writes_yaml_and_emits(temp_settings, qapp):
    from voicework.history import HistoryStore
    from voicework.ui import settings_io as sio
    from voicework.ui import theme as T
    from voicework.ui.main_window import MainWindow

    T.set_mode("light")
    mw = MainWindow(history=HistoryStore(temp_settings / "history.jsonl"), page="chat")
    got: list[int] = []
    mw.settingsSaved.connect(lambda: got.append(1))
    mw._theme_btn.click()
    qapp.processEvents()
    raw = sio.load_yaml_raw(temp_settings / "config" / "settings.yaml")
    assert sio.get_path(raw, "ui.theme") == "dark"
    assert got == [1]
    mw.deleteLater()


def test_mainwindow_sidebar_opens_conversation_and_inspector_toggles(temp_settings, qapp):
    from voicework.history import HistoryEntry, HistoryStore
    from voicework.ui import theme as T
    from voicework.ui.main_window import MainWindow

    T.set_mode("light")
    store = HistoryStore(temp_settings / "history.jsonl")
    store.append(HistoryEntry(ts=1766400000.0, user="你好", assistant="你好呀", thread_id="t1"))
    store.append(HistoryEntry(
        ts=1766400100.0, user="今天珠海的天气怎么样？", assistant="22～28℃", thread_id="t2", session_id="ses_1",
        tools=[{"text": "web 搜索", "ok": True}],
    ))
    mw = MainWindow(history=store, page="chat")
    assert len(mw._sidebar._convs) == 2

    # 工作台 / 设置不显示右侧检查面板；对话页显示
    mw.show_page("workbench")
    assert mw._inspector.isHidden() and mw._insp_btn.isHidden()
    mw.show_page("settings")
    assert mw._inspector.isHidden()
    mw.show_page("chat")
    assert not mw._inspector.isHidden() and not mw._insp_btn.isHidden()

    # 侧栏点击会话 → 打开会话流、顶栏标题更新、向 app 发出 conversationSelected
    selected: list[str] = []
    mw.conversationSelected.connect(selected.append)
    mw._sidebar._on_item_clicked("t2")
    qapp.processEvents()
    assert selected == ["t2"]
    assert mw._chat._active_thread_id == "t2"
    assert mw._tb_title.text() == "今天珠海的天气怎么样？"
    assert mw._chat._stack.currentIndex() == 1

    # 收起 / 展开检查面板
    mw._set_inspector_open(False)
    assert mw._inspector.isHidden()
    mw._set_inspector_open(True)
    assert not mw._inspector.isHidden()

    # 新对话 → 回欢迎页
    new_events: list[int] = []
    mw.newConversationRequested.connect(lambda: new_events.append(1))
    mw._on_new_chat()
    qapp.processEvents()
    assert mw._tb_title.text() == "新对话"
    assert mw._chat._stack.currentIndex() == 0
    assert new_events == [1]
    mw.deleteLater()


def test_chat_home_submit_and_composer_state(qapp, tmp_path):
    from voicework.history import HistoryStore
    from voicework.ui.chat_page import ChatPage

    page = ChatPage(HistoryStore(tmp_path / "history.jsonl"))
    got: list[str] = []
    page.submitted.connect(got.append)
    assert page._stack.currentIndex() == 0
    assert page.composer._send.isEnabled() is False
    page.composer.set_text("帮我看一下桌面")
    assert page.composer._send.isEnabled() is True
    page.composer._submit()
    assert got == ["帮我看一下桌面"]
    assert page.composer.text() == ""
    # 点击首页建议词条直接提交
    from PySide6.QtWidgets import QPushButton

    btns = [b for b in page._home.findChildren(QPushButton) if b.text() == "整理桌面文件"]
    assert btns
    btns[0].click()
    assert got[-1].startswith("帮我整理一下桌面")
    # 语音状态：进行中时输入卡片的麦克风切换为停止图标
    page.set_device_state("listening")
    assert page.composer._mic._icon == "stop"
    page.set_device_state("idle")
    assert page.composer._mic._icon == "mic"
