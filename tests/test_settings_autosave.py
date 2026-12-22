"""设置页「修改即自动保存」测试（offscreen，临时配置副本，不碰真实配置）。"""
from __future__ import annotations

import os
import shutil
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from voicework.ui import settings_io as sio

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def _wait_events(qapp, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)


@pytest.fixture
def temp_settings(tmp_path, monkeypatch):
    """把 settings_io 的配置目录与 APP_HOME 指向临时副本。"""
    import voicework.settings as st

    (tmp_path / "config").mkdir()
    shutil.copy2(ROOT / "config" / "settings.yaml", tmp_path / "config" / "settings.yaml")
    (tmp_path / ".env").write_text(
        "DEEPSEEK_API_KEY=dk\nMIMO_API_KEY=mk\nVOLC_ASR_API_KEY=ak\n", encoding="utf-8"
    )
    monkeypatch.setattr(st, "APP_HOME", tmp_path)
    monkeypatch.setattr(sio, "CONFIG_DIR", tmp_path / "config")
    return tmp_path


def _yaml(tmp_path, path):
    return sio.get_path(sio.load_yaml_raw(tmp_path / "config" / "settings.yaml"), path)


def test_no_save_button_and_toggle_autosaves_immediately(temp_settings, qapp):
    from PySide6.QtWidgets import QPushButton

    from voicework.ui.pages import SettingsPage

    saved: list[int] = []
    page = SettingsPage(on_saved=lambda: saved.append(1))
    assert not hasattr(page, "_save_btn")
    assert [b.text() for b in page.findChildren(QPushButton) if "保存" in b.text()] == []

    page._close_to_tray.setChecked(False)
    assert len(saved) == 1
    assert _yaml(temp_settings, "ui.close_to_tray") is False
    assert "已自动保存" in page._status.text()

    page._tts_enabled.setChecked(False)
    assert len(saved) == 2
    assert _yaml(temp_settings, "tts.enabled") is False


def test_fields_and_secrets_autosave_on_editing_finished(temp_settings, qapp):
    from voicework.ui.pages import SettingsPage

    saved: list[int] = []
    page = SettingsPage(on_saved=lambda: saved.append(1))

    # 字面值 yaml 字段
    le = page._fields["tts.voice"]
    le.setText("nova")
    le.editingFinished.emit()
    assert _yaml(temp_settings, "tts.voice") == "nova"

    # .env 连接字段
    le2 = page._fields["llm.model"]
    le2.setText("deepseek-custom")
    le2.editingFinished.emit()
    assert sio.load_env_values(temp_settings / ".env")["DEEPSEEK_MODEL"] == "deepseek-custom"

    # 密钥字段
    sec = page._secret_fields["MIMO_API_KEY"]
    sec.setText("mk-new")
    sec.editingFinished.emit()
    assert sio.load_env_values(temp_settings / ".env")["MIMO_API_KEY"] == "mk-new"

    # 占位符未被破坏
    raw = sio.load_yaml_raw(temp_settings / "config" / "settings.yaml")
    assert raw["llm"]["api_key"] == "${DEEPSEEK_API_KEY}"
    assert raw["skydive"]["base_url"] == "${SKYDIVE_LLM_BASE_URL}"


def test_spinbox_autosaves_after_debounce(temp_settings, qapp):
    from voicework.ui.pages import SettingsPage

    saved: list[int] = []
    page = SettingsPage(on_saved=lambda: saved.append(1))
    page._idle.setValue(123)
    assert len(saved) == 0 and _yaml(temp_settings, "opencode.idle_timeout_s") == 300
    _wait_events(qapp, 0.8)
    assert _yaml(temp_settings, "opencode.idle_timeout_s") == 123
    assert len(saved) == 1


def test_mainwindow_close_to_tray_updates_without_save_button(temp_settings, qapp):
    from voicework.history import HistoryStore
    from voicework.ui.main_window import MainWindow

    mw = MainWindow(history=HistoryStore(temp_settings / "history.jsonl"))
    assert mw._close_to_tray is True
    sp = mw._settings_page
    sp._close_to_tray.setChecked(False)
    assert mw._close_to_tray is False
    assert _yaml(temp_settings, "ui.close_to_tray") is False
    mw.deleteLater()
