"""CLI 后端配置与输出解析单测。"""
from __future__ import annotations

import pytest

from voicework.workbench.backends.cli_profiles import (
    build_args,
    extract_session_id,
    parse_stream_json_line,
    resolve_profile,
)


def test_builtin_claude_and_codex_profiles():
    p = resolve_profile("claude", None)
    assert p.command == "claude" and p.parser == "stream-json" and not p.terminal_only
    assert build_args(p, "修复 bug") == ["-p", "修复 bug", "--output-format", "stream-json", "--verbose"]

    c = resolve_profile("codex", None)
    assert c.command == "codex" and c.parser == "plain"
    assert build_args(c, "do it") == ["exec", "do it"]


def test_build_args_with_model_and_without_model():
    p = resolve_profile("claude", None)
    assert build_args(p, "修复 bug", "deepseek-flash[1m]") == [
        "--model", "deepseek-flash[1m]", "-p", "修复 bug", "--output-format", "stream-json", "--verbose",
    ]
    assert build_args(p, "修复 bug", "") == ["-p", "修复 bug", "--output-format", "stream-json", "--verbose"]

    c = resolve_profile("codex", None)
    assert build_args(c, "do it", "gpt-5") == ["exec", "-m", "gpt-5", "do it"]
    assert build_args(c, "do it") == ["exec", "do it"]


def test_custom_profile_model_args_and_models():
    settings = {
        "workbench": {
            "cli_profiles": {
                "myagent": {
                    "command": "myagent",
                    "args_template": ["run", "{model_args}", "{prompt}"],
                    "model_args": ["--model", "{model}"],
                    "models": ["m1", {"value": "m2", "label": "模型二"}],
                }
            }
        }
    }
    p = resolve_profile("myagent", settings)
    assert p.model_args_template == ["--model", "{model}"]
    assert p.models == ["m1", {"value": "m2", "label": "模型二"}]
    assert build_args(p, "go", "m2") == ["run", "--model", "m2", "go"]
    assert build_args(p, "go", "") == ["run", "go"]


def test_custom_profile_override_and_unknown_agent():
    settings = {
        "workbench": {
            "cli_profiles": {
                "myagent": {"command": "python", "args_template": ["-c", "{prompt}"], "env": {"A": "1"}},
            }
        }
    }
    p = resolve_profile("myagent", settings)
    assert p.command == "python" and p.terminal_only is False and p.env == {"A": "1"}
    assert build_args(p, "print(1)") == ["-c", "print(1)"]

    with pytest.raises(ValueError):
        resolve_profile("definitely-not-an-agent", settings)


def test_other_known_agent_falls_back_to_terminal_only():
    p = resolve_profile("qwen", None)
    assert p.terminal_only is True and p.command == "qwen"
    assert build_args(p, "任意 prompt") == []


def test_parse_stream_json_line():
    line = (
        '{"type":"assistant","message":{"content":['
        '{"type":"text","text":"你好"},'
        '{"type":"tool_use","id":"t1","name":"Bash","input":{"command":"ls -la"}}]}}'
    )
    events = parse_stream_json_line(line)
    assert ("assistant_delta", {"delta": "你好"}) in events
    assert any(k == "tool_call" and "Bash" in v.get("text", "") for k, v in events)

    res = parse_stream_json_line('{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"t1","is_error":false}]}}')
    assert res == [("tool_result", {"id": "t1", "text": "", "ok": True})]

    assert parse_stream_json_line("not json") == [("log", {"text": "not json"})]
    assert parse_stream_json_line('{"type":"result","is_error":true,"result":"boom"}') == [("error", {"message": "boom"})]
    assert extract_session_id('{"type":"result","session_id":"sess-9"}') == "sess-9"
    assert extract_session_id("nope") == ""
