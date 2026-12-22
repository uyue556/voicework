"""原地换肤 + 淡入过渡测试（offscreen，临时配置副本，不碰真实配置）。"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from voicework.ui import settings_io as sio

ROOT = Path(__file__).resolve().parents[1]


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
    (tmp_path / ".env").write_text(
        "DEEPSEEK_API_KEY=dk\nMIMO_API_KEY=mk\nVOLC_ASR_API_KEY=ak\n", encoding="utf-8"
    )
    monkeypatch.setattr(st, "APP_HOME", tmp_path)
    monkeypatch.setattr(st, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(sio, "CONFIG_DIR", tmp_path / "config")
    monkeypatch.setattr(sio, "apply_env_to_process", lambda: None)
    return tmp_path


def _wait(qapp, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)


def _make_window(tmp_path):
    from voicework.history import HistoryEntry, HistoryStore
    from voicework.ui.main_window import MainWindow

    store = HistoryStore(tmp_path / "history.jsonl")
    store.append(HistoryEntry(ts=1766400000.0, user="你好", assistant="你好呀", thread_id="t1"))
    store.append(HistoryEntry(ts=1766400100.0, user="第二条", assistant="收到", thread_id="t1"))
    mw = MainWindow(history=store, page="chat", active_thread="t1")
    mw.set_status(opencode=("ok", "在线"), hotkey=("ok", "已注册"), models=("ok", "3/3"))
    mw.show()
    return mw


def _fake_app(mw):
    """只装配 _on_config_changed 需要的字段，验证应用层换肤路径。"""
    from voicework.ui.app import VoiceworkApp
    from voicework.ui.hud import HudWindow
    from voicework.settings import load_settings

    class _Tray:
        icon = None

        def setIcon(self, icon):  # noqa: N802
            self.icon = icon

    vo = object.__new__(VoiceworkApp)
    vo._self_test = True
    vo._settings = load_settings()
    vo._applied_theme = "light"
    vo._workbench_store = None
    vo._workbench_orch = None
    vo._workbench_bridge = None
    vo._runtime = None
    vo._last_state = ("idle", "")
    vo._pending_status = None
    vo._single_instance = None
    vo._hotkey = None
    vo._hud = HudWindow()
    vo._tray = _Tray()
    vo._main_window = mw
    vo._refresh_status = lambda: None
    vo._mark_model_setup_done = lambda: None
    mw.settingsSaved.connect(vo._on_config_changed)
    return vo


def test_apply_theme_restyles_in_place_and_keeps_state(temp_settings, qapp):
    from voicework.ui import theme as T

    T.set_mode("light")
    mw = _make_window(temp_settings)
    qapp.processEvents()
    try:
        mw._open_conversation("t1")
        mw._chat.composer.set_text("还没发出去的草稿")
        mw.show_page("settings")
        qapp.processEvents()

        # 切深色：同一窗口、同一控件实例原地换色
        T.set_mode("dark")
        mw.apply_theme()
        qapp.processEvents()
        assert T.DARK["BG_ELEV"] in mw._chat.composer.styleSheet()
        assert T.DARK["BG_SIDEBAR"] in mw._sidebar.styleSheet()
        assert T.DARK["TEXT"] in mw._tb_title.styleSheet()
        assert mw._theme_btn._icon == "sun"
        assert mw._settings_page._about_theme_chip.text() == "当前 深色"
        # 状态保留：当前页面 / 会话 / 输入草稿
        assert mw._stack.currentWidget() is mw._settings_page
        assert mw._chat._active_thread_id == "t1"
        assert mw._chat.composer.text() == "还没发出去的草稿"

        # 切回浅色
        T.set_mode("light")
        mw.apply_theme()
        qapp.processEvents()
        assert T.LIGHT["BG_ELEV"] in mw._chat.composer.styleSheet()
        assert mw._theme_btn._icon == "moon"
        assert mw._settings_page._about_theme_chip.text() == "当前 浅色"
    finally:
        mw.close()


def test_toggle_theme_switches_in_place_with_fade(temp_settings, qapp):
    from voicework.ui import theme as T
    from voicework.ui.fade import ThemeFade

    T.set_mode("light")
    mw = _make_window(temp_settings)
    vo = _fake_app(mw)
    qapp.processEvents()
    try:
        mw._open_conversation("t1")
        mw._chat.composer.set_text("草稿")
        qapp.processEvents()

        # 顶栏主题按钮：写 yaml → settingsSaved → app._on_config_changed
        mw._theme_btn.click()
        qapp.processEvents()
        assert T.current_mode() == "dark"
        assert vo._applied_theme == "dark"
        assert vo._main_window is mw  # 没有重建主窗口
        assert mw._chat._active_thread_id == "t1"
        assert mw._chat.composer.text() == "草稿"
        fades = mw.centralWidget().findChildren(ThemeFade)
        assert len(fades) == 1
        assert fades[0].geometry() == mw.centralWidget().rect()
        _wait(qapp, 0.55)
        assert mw.centralWidget().findChildren(ThemeFade) == []  # 动画结束后自动销毁

        # 设置页「外观」分段切回浅色：auto-save → 同一原地换肤路径
        mw.show_page("settings")
        page = mw._settings_page
        page._theme.set_value("light")
        page._on_theme_changed("light")
        qapp.processEvents()
        assert T.current_mode() == "light"
        assert vo._main_window is mw
        assert page._theme.value() == "light"
        assert mw.centralWidget().findChildren(ThemeFade)
    finally:
        mw.close()


def test_theme_fade_mask_covers_parent(qapp):
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QWidget

    from voicework.ui.fade import ThemeFade

    host = QWidget()
    host.resize(320, 200)
    host.show()
    qapp.processEvents()
    try:
        pm = QPixmap(320, 200)
        pm.fill()
        layer = ThemeFade.mask(host, pm)
        assert layer.isVisible()
        assert layer.geometry() == host.rect()
        assert layer.alpha == 1.0
        layer._set_alpha(0.25)
        assert layer.alpha == pytest.approx(0.25)
        layer.start_fade()
        _wait(qapp, 0.45)
        assert host.findChildren(ThemeFade) == []
    finally:
        host.close()
