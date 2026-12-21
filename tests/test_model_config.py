"""模型配置读写、预设/自定义判定与客户端兼容测试。"""
from __future__ import annotations

import os

from voicework.brain.llm import LLMClient
from voicework.eyes.grounding import Grounder
from voicework.settings import Settings
from voicework.ui import settings_io as sio


def test_load_defaults_when_env_empty():
    cfg = sio.load_model_config(env={})
    assert set(cfg) == {"asr", "tts", "llm", "vlm"}
    assert cfg["asr"]["endpoint"].startswith("wss://openspeech.bytedance.com")
    assert cfg["asr"]["resource_id"] == "volc.seedasr.sauc.duration"
    assert cfg["llm"]["base_url"] == "https://api.deepseek.com"
    assert cfg["llm"]["model"] == "deepseek-flash"
    assert cfg["tts"]["model"] == "mimo-v2.5-tts"
    assert cfg["vlm"]["model"] == "qwen3-vl-plus"
    assert all(cfg[k]["api_key"] == "" for k in cfg)
    assert sio.configured_service_count(cfg) == 0
    assert sio.missing_services(cfg) == ["asr", "tts", "llm", "vlm"]


def test_service_is_custom():
    preset = sio.load_model_config(env={})
    assert not sio.service_is_custom("llm", preset["llm"])
    assert not sio.service_is_custom("asr", preset["asr"])
    custom = dict(preset["llm"], base_url="https://my-llm.example/v1")
    assert sio.service_is_custom("llm", custom)
    custom_asr = dict(preset["asr"], endpoint="wss://asr.example/ws")
    assert sio.service_is_custom("asr", custom_asr)


def test_save_model_config_writes_env_and_providers(tmp_path):
    env_file = tmp_path / ".env"
    yaml_file = tmp_path / "settings.yaml"
    env_file.write_text(
        "UNRELATED=1\nDEEPSEEK_API_KEY=old\nMIMO_API_KEY=keep\n",
        encoding="utf-8",
    )
    yaml_file.write_text("llm: {}\nvlm: {}\ntts: {}\nasr: {}\n", encoding="utf-8")

    defaults = sio.load_model_config(env={})
    cfg = {
        "asr": {"api_key": "asr-key", "endpoint": "wss://asr.example/ws", "resource_id": "res-x"},
        "tts": {
            "api_key": "",
            "base_url": defaults["tts"]["base_url"],
            "model": defaults["tts"]["model"],
        },
        "llm": {"api_key": "llm-key", "base_url": "https://my-llm.example/v1", "model": "my-model"},
        "vlm": {
            "api_key": "vlm-key",
            "base_url": defaults["vlm"]["base_url"],
            "model": defaults["vlm"]["model"],
        },
    }
    sio.save_model_config(cfg, env_file=env_file, settings_file=yaml_file)

    env = sio.load_env_values(env_file)
    assert env["UNRELATED"] == "1"
    assert env["VOLC_ASR_API_KEY"] == "asr-key"
    assert env["VOLC_ASR_ENDPOINT"] == "wss://asr.example/ws"
    assert env["VOLC_ASR_RESOURCE_ID"] == "res-x"
    assert env["DEEPSEEK_API_KEY"] == "llm-key"
    assert env["DEEPSEEK_BASE_URL"] == "https://my-llm.example/v1"
    assert env["DEEPSEEK_MODEL"] == "my-model"
    assert env["DASHSCOPE_API_KEY"] == "vlm-key"
    assert env["DASHSCOPE_BASE_URL"] == defaults["vlm"]["base_url"]
    assert env["VLM_MODEL"] == "qwen3-vl-plus"
    assert env["MIMO_BASE_URL"] == defaults["tts"]["base_url"]
    assert env["MIMO_TTS_MODEL"] == "mimo-v2.5-tts"
    assert env["MIMO_API_KEY"] == "keep"  # 空 Key 不覆盖已有值

    data = sio.load_yaml_raw(yaml_file)
    assert sio.get_path(data, "asr.provider") == "volcano"
    assert sio.get_path(data, "tts.provider") == "mimo"
    assert sio.get_path(data, "llm.provider") == "custom"
    assert sio.get_path(data, "vlm.provider") == "dashscope"

    loaded = sio.load_model_config(env_file=env_file)
    assert loaded["tts"]["api_key"] == "keep"
    assert sio.configured_service_count(loaded) == 4
    assert sio.missing_services(loaded) == []


def test_apply_env_to_process(monkeypatch):
    monkeypatch.delenv("FOO_MODEL_FOR_TEST", raising=False)
    monkeypatch.delenv("EMPTY_FOR_TEST", raising=False)
    sio.apply_env_to_process({"FOO_MODEL_FOR_TEST": "m1", "EMPTY_FOR_TEST": ""})
    assert os.environ["FOO_MODEL_FOR_TEST"] == "m1"
    assert "EMPTY_FOR_TEST" not in os.environ


def test_llm_client_provider_aware_extra():
    deepseek = LLMClient(Settings({
        "llm": {"provider": "deepseek", "thinking": "disabled", "model": "deepseek-flash", "api_key": "k"},
    }))
    assert deepseek._extra_body() == {"thinking": {"type": "disabled"}}
    custom = LLMClient(Settings({
        "llm": {"provider": "custom", "thinking": "disabled", "model": "my-model",
                "base_url": "https://my-llm.example/v1", "api_key": "k"},
    }))
    assert custom._extra_body() is None
    assert custom.model == "my-model"


def test_first_run_model_setup_shows_once(tmp_path, monkeypatch):
    import types

    import voicework.settings as st
    from voicework.ui import model_setup
    from voicework.ui.app import VoiceworkApp

    monkeypatch.setattr(st, "DATA_DIR", tmp_path)
    monkeypatch.setattr(st, "APP_HOME", tmp_path)
    monkeypatch.setattr(sio, "load_model_config", lambda *a, **k: {
        "asr": {"api_key": ""}, "tts": {"api_key": ""}, "llm": {"api_key": ""}, "vlm": {"api_key": ""},
    })
    made = []

    class _Sig:
        def connect(self, cb):
            pass

    class FakeDlg:
        def __init__(self, parent=None, first_run=False):
            self.saved = _Sig()
            made.append(first_run)

        def exec(self):
            return 1

    monkeypatch.setattr(model_setup, "ModelSetupDialog", FakeDlg)
    fake_app = VoiceworkApp.__new__(VoiceworkApp)
    fake_app._main_window = None
    fake_app._self_test = False
    fake_app._maybe_first_run_model_setup()
    assert made == [True]
    assert (tmp_path / ".model_setup_shown").exists()
    VoiceworkApp._maybe_first_run_model_setup(fake_app)
    assert made == [True]


def test_first_run_model_setup_skipped_when_configured(tmp_path, monkeypatch):
    import types

    import voicework.settings as st
    from voicework.ui import model_setup
    from voicework.ui.app import VoiceworkApp

    monkeypatch.setattr(st, "DATA_DIR", tmp_path)
    monkeypatch.setattr(st, "APP_HOME", tmp_path)
    monkeypatch.setattr(sio, "load_model_config", lambda *a, **k: {
        "asr": {"api_key": "k"}, "tts": {"api_key": ""}, "llm": {"api_key": ""}, "vlm": {"api_key": ""},
    })
    made = []

    class FakeDlg:
        def __init__(self, *a, **k):
            made.append(1)

    monkeypatch.setattr(model_setup, "ModelSetupDialog", FakeDlg)
    fake_app = VoiceworkApp.__new__(VoiceworkApp)
    fake_app._main_window = None
    fake_app._self_test = False
    fake_app._maybe_first_run_model_setup()
    assert made == []  # 已填写过 API，不再弹窗
    assert (tmp_path / ".model_setup_shown").exists()


def test_grounder_provider_aware_extra_and_model_fallback(monkeypatch):
    monkeypatch.delenv("VLM_MODEL", raising=False)
    ds = Grounder(Settings({
        "vlm": {"provider": "dashscope", "model": "", "api_key": "k", "high_resolution": True},
    }))
    assert ds._model == "qwen3-vl-plus"
    extra = ds._extra_body(False)
    assert extra == {"enable_thinking": False, "vl_high_resolution_images": True}

    custom = Grounder(Settings({
        "vlm": {"provider": "custom", "model": "my-vlm", "base_url": "https://my-vlm.example/v1", "api_key": "k"},
    }))
    assert custom._model == "my-vlm"
    assert custom._extra_body(False) is None
