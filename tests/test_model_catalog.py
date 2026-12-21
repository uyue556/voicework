"""工作台模型目录单测：解析/opencode 列表过滤/Claude 配置/自定义 CLI 模板。"""
from __future__ import annotations

import json

import pytest

from voicework.workbench import model_catalog as mc

_SAMPLE_MODELS = {
    "data": [
        {"id": "deepseek-flash", "modelID": "deepseek-flash", "providerID": "ds", "name": "DeepSeek V4.1 Flash",
         "enabled": True, "status": "active", "variants": [{"id": "low"}, {"id": "high"}]},
        {"id": "gpt-x", "modelID": "gpt-x", "providerID": "openai", "name": "GPT X", "enabled": True, "status": "active"},
        {"id": "disabled-m", "modelID": "disabled-m", "providerID": "openai", "name": "Disabled", "enabled": False},
        {"id": "old-m", "modelID": "old-m", "providerID": "openai", "name": "Old", "enabled": True, "status": "deprecated"},
        {"id": "deepseek-flash", "modelID": "deepseek-flash", "providerID": "deepseek", "name": "DeepSeek Official",
         "enabled": True, "status": "active"},
    ]
}
_SAMPLE_DEFAULT = {"data": {"id": "deepseek-flash", "modelID": "deepseek-flash", "providerID": "workbuddy"}}


@pytest.fixture(autouse=True)
def _clear_model_cache():
    mc.clear_cache()
    yield
    mc.clear_cache()


def test_parse_and_format_model_ref():
    assert mc.parse_model_ref("ds/deepseek-flash#high") == ("ds", "deepseek-flash", "high")
    assert mc.parse_model_ref("alibaba-cn/qwen/qwen3.8-flash") == ("alibaba-cn", "qwen/qwen3.8-flash", "")
    assert mc.parse_model_ref("") == ("", "", "")
    assert mc.format_model_ref("ds", "deepseek-flash", "high") == "ds/deepseek-flash#high"
    assert mc.format_model_ref("ds", "deepseek-flash") == "ds/deepseek-flash"
    with pytest.raises(ValueError):
        mc.parse_model_ref("no-provider")
    with pytest.raises(ValueError):
        mc.parse_model_ref("ds/")


def test_opencode_models_filter_sort_hint_and_cache(monkeypatch):
    calls: list[str] = []

    def fake_get(base_url, password, path, timeout):
        calls.append(path)
        if path == "/api/model":
            return _SAMPLE_MODELS
        if path == "/api/model/default":
            return _SAMPLE_DEFAULT
        raise RuntimeError("unexpected")

    monkeypatch.setattr(mc, "_opencode_get_json", fake_get)
    settings = {"opencode": {"base_url": "http://127.0.0.1:28894"}}
    options, hint = mc.list_models_sync("opencode", settings)
    values = [o.value for o in options]
    assert values == ["ds/deepseek-flash", "deepseek/deepseek-flash", "openai/gpt-x"]
    assert options[0].variants == ["low", "high"]
    assert options[0].provider == "ds" and options[0].model_id == "deepseek-flash"
    assert "默认模型：workbuddy/deepseek-flash" in hint
    assert calls == ["/api/model", "/api/model/default"]
    # 第二次命中缓存，不再请求
    options2, hint2 = mc.list_models_sync("opencode", settings)
    assert [o.value for o in options2] == values and calls == ["/api/model", "/api/model/default"]


def test_opencode_models_service_error_gives_hint(monkeypatch):
    def boom(*_a, **_k):
        raise ConnectionRefusedError("refused")

    monkeypatch.setattr(mc, "_opencode_get_json", boom)
    options, hint = mc.list_models_sync("opencode", {"opencode": {}})
    assert options == []
    assert "无法获取 opencode 模型列表" in hint


def test_claude_models_from_settings_and_aliases(monkeypatch, tmp_path):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({
        "model": "top-model",
        "env": {
            "ANTHROPIC_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_SONNET_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_OPUS_MODEL": "deepseek-flash[1m]",
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": "haiku-custom",
        },
    }), encoding="utf-8")
    monkeypatch.setattr(mc, "_claude_settings_file", lambda: f)
    options, hint = mc.list_models_sync("claude", None)
    values = [o.value for o in options]
    assert values == ["top-model", "deepseek-flash[1m]", "haiku-custom", "sonnet", "opus", "haiku"]
    assert hint == ""

    monkeypatch.setattr(mc, "_claude_settings_file", lambda: tmp_path / "missing.json")
    options2, hint2 = mc.list_models_sync("claude", None)
    assert options2 == [] and "可手动输入模型名" in hint2


def test_custom_cli_profile_models_and_terminal_only():
    settings = {
        "workbench": {
            "cli_profiles": {
                "myagent": {
                    "command": "myagent",
                    "args_template": ["run", "{model_args}", "{prompt}"],
                    "model_args_template": ["--model", "{model}"],
                    "models": ["m1", {"value": "m2", "label": "模型二"}],
                }
            }
        }
    }
    options, hint = mc.list_models_sync("myagent", settings)
    assert [o.value for o in options] == ["m1", "m2"]
    assert options[1].label == "模型二" and hint == ""

    # 终端模式的已知 Agent：无自动列表，但可手动输入提示
    opts, hint2 = mc.list_models_sync("qwen", None)
    assert opts == [] and "暂不支持自动获取模型" in hint2

    opts3, hint3 = mc.list_models_sync("definitely-not-an-agent", None)
    assert opts3 == [] and "未知 Agent" in hint3
