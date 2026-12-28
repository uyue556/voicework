"""设置页「恢复默认值」测试（offscreen，临时配置副本，不碰真实配置）。"""
from __future__ import annotations

import os
import shutil

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from voicework.ui import settings_io as sio

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def temp_settings(tmp_path, monkeypatch):
    import voicework.settings as st

    (tmp_path / "config").mkdir()
    shutil.copy2(ROOT / "config" / "settings.yaml", tmp_path / "config" / "settings.yaml")
    shutil.copy2(ROOT / "config" / "settings.default.yaml", tmp_path / "config" / "settings.default.yaml")
    (tmp_path / ".env").write_text("DEEPSEEK_API_KEY=dk\nMIMO_API_KEY=mk\nVOLC_ASR_API_KEY=ak\n", encoding="utf-8")
    monkeypatch.setattr(st, "APP_HOME", tmp_path)
    monkeypatch.setattr(st, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(sio, "CONFIG_DIR", tmp_path / "config")
    return tmp_path


def test_reset_button_label_and_confirm_cancel(temp_settings, qapp, monkeypatch):
    from voicework.ui import dialogs
    from voicework.ui.pages import SettingsPage

    page = SettingsPage()
    assert page._reset_btn.text() == "恢复默认值"
    assert "出厂默认" in page._reset_btn.toolTip()
    # 改成非默认值
    data = sio.load_yaml_raw()
    sio.set_path(data, "ui.theme", "dark")
    sio.set_path(data, "ui.close_to_tray", False)
    sio.save_yaml_raw(data)

    seen = {}

    def _no(parent, title, text, informative="", **kw):
        seen.update(title=title, text=text, info=informative, **kw)
        return False

    monkeypatch.setattr(dialogs, "ask_yes_no", _no)
    before = (temp_settings / "config" / "settings.yaml").read_text(encoding="utf-8")
    page._on_reset()
    # 确认框文案与按钮
    assert seen["title"] == "恢复默认值" and seen["yes_text"] == "恢复默认值" and seen["no_text"] == "取消"
    assert "chat.models" in seen["text"] and ".env" in seen["text"] and seen["default_yes"] is False
    # 取消：配置不变、无备份
    assert (temp_settings / "config" / "settings.yaml").read_text(encoding="utf-8") == before
    assert not (temp_settings / "data" / "server_backups").exists()
    page.deleteLater()


def test_reset_restores_defaults_keeps_models_env_and_backs_up(temp_settings, qapp, monkeypatch):
    from voicework.ui import dialogs
    from voicework.ui.pages import SettingsPage

    models = [{"id": "my-model", "label": "我的模型", "base_url": "https://x/v1", "api_key": "${CUSTOM_MODEL_1_API_KEY}", "model": "m"}]
    data = sio.load_yaml_raw()
    sio.set_path(data, "ui.theme", "dark")
    sio.set_path(data, "ui.close_to_tray", False)
    sio.set_path(data, "asr.hotwords", "voicework, 错=>对")
    sio.set_path(data, "chat.models", models)
    sio.set_path(data, "hooks.approve_tools", True)
    sio.save_yaml_raw(data)
    env_before = (temp_settings / ".env").read_text(encoding="utf-8")

    saved: list[int] = []
    page = SettingsPage(on_saved=lambda: saved.append(1))
    monkeypatch.setattr(dialogs, "ask_yes_no", lambda *a, **k: True)
    page._on_reset()

    after = sio.load_yaml_raw()
    defaults = sio.load_default_yaml()
    # 保留 chat.models，其余与默认基线一致
    assert sio.get_path(after, "chat.models") == models
    sio.set_path(defaults, "chat.models", models)
    assert after == defaults
    assert sio.get_path(after, "ui.theme") == "light" and sio.get_path(after, "ui.close_to_tray") is True
    assert sio.get_path(after, "asr.hotwords") == "" and sio.get_path(after, "hooks.approve_tools") is False
    # .env 密钥不受影响
    assert (temp_settings / ".env").read_text(encoding="utf-8") == env_before
    # 旧配置已备份
    backups = list((temp_settings / "data" / "server_backups").glob("settings.*.yaml"))
    assert len(backups) == 1 and "dark" in backups[0].read_text(encoding="utf-8")
    # 状态提示 + 界面已刷新 + 通知回调
    assert "已恢复默认值" in page._status.text()
    assert page._close_to_tray.isChecked() is True
    assert page._fields["asr.hotwords"].text() == ""
    assert page._hook_approve_toggle.isChecked() is False
    assert saved == [1]
    page.deleteLater()


def test_reset_missing_default_reports_error(temp_settings, qapp, monkeypatch):
    from voicework.ui import dialogs
    from voicework.ui.pages import SettingsPage

    data = sio.load_yaml_raw()
    sio.set_path(data, "ui.theme", "dark")
    sio.save_yaml_raw(data)
    (temp_settings / "config" / "settings.default.yaml").unlink()
    before = (temp_settings / "config" / "settings.yaml").read_text(encoding="utf-8")
    page = SettingsPage()
    monkeypatch.setattr(dialogs, "ask_yes_no", lambda *a, **k: True)
    page._on_reset()
    assert "恢复失败" in page._status.text() and "默认配置缺失或损坏" in page._status.text()
    assert (temp_settings / "config" / "settings.yaml").read_text(encoding="utf-8") == before
    page.deleteLater()
