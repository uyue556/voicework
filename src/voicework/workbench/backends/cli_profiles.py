"""通用 CLI 后端配置与输出解析。

内置仅收录已验证 headless 模板（claude / codex）；其余 agent 默认终端交互模式
（terminal_only=True，不自动注入 prompt）。可在 config/settings.yaml 的
workbench.cli_profiles 中覆盖或新增任意命令模板：

    workbench:
      cli_profiles:
        myagent:
          command: myagent
          args_template: ["run", "{prompt}"]
          parser: plain              # plain | stream-json
          env: {}
          terminal_only: false
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class CliProfile:
    key: str
    display: str
    command: str
    args_template: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    parser: str = "plain"  # plain | stream-json
    terminal_only: bool = False
    model_args_template: list[str] = field(default_factory=list)
    models: list[Any] = field(default_factory=list)


_BUILTIN: dict[str, CliProfile] = {
    "claude": CliProfile(
        key="claude", display="Claude Code", command="claude",
        args_template=["{model_args}", "-p", "{prompt}", "--output-format", "stream-json", "--verbose"],
        parser="stream-json",
        model_args_template=["--model", "{model}"],
    ),
    "codex": CliProfile(
        key="codex", display="Codex", command="codex",
        args_template=["exec", "{model_args}", "{prompt}"],
        parser="plain",
        model_args_template=["-m", "{model}"],
    ),
}


def builtin_profile_keys() -> tuple[str, ...]:
    """内置无头 CLI 模板的 agent key（claude / codex）。"""
    return tuple(_BUILTIN.keys())


def resolve_profile(agent_key: str, settings: Any = None) -> CliProfile:
    wb = (settings.get("workbench") or {}) if settings is not None else {}
    custom = wb.get("cli_profiles") or {}
    if isinstance(custom, dict) and isinstance(custom.get(agent_key), dict):
        c = custom[agent_key]
        args = c.get("args_template") or c.get("args") or []
        mason = c.get("model_args_template") or c.get("model_args") or []
        return CliProfile(
            key=agent_key,
            display=str(c.get("display") or agent_key),
            command=str(c.get("command") or agent_key),
            args_template=[str(x) for x in args],
            env={str(k): str(v) for k, v in (c.get("env") or {}).items()},
            parser=str(c.get("parser") or "plain"),
            terminal_only=bool(c.get("terminal_only", False)),
            model_args_template=[str(x) for x in mason] if isinstance(mason, list) else [],
            models=list(c.get("models") or []) if isinstance(c.get("models"), list) else [],
        )
    if agent_key in _BUILTIN:
        p = _BUILTIN[agent_key]
        return CliProfile(
            key=p.key, display=p.display, command=p.command,
            args_template=list(p.args_template), env=dict(p.env),
            parser=p.parser, terminal_only=p.terminal_only,
            model_args_template=list(p.model_args_template), models=list(p.models),
        )
    from ...agents.registry import detect_one

    try:
        info = detect_one(agent_key)
    except KeyError as e:
        raise ValueError(f"未知 agent 或未配置 CLI 模板: {agent_key}") from e
    return CliProfile(
        key=agent_key, display=info.name or agent_key, command=info.command or agent_key,
        args_template=[], parser="plain", terminal_only=True,
    )


def build_args(profile: CliProfile, prompt: str, model: str = "") -> list[str]:
    """生成 CLI 参数：展开 {model_args}（模型为空则移除占位）并替换 {prompt}。"""
    if profile.terminal_only:
        return []
    model = (model or "").strip()
    model_args: list[str] = []
    if model and profile.model_args_template:
        model_args = [a.replace("{model}", model) for a in profile.model_args_template]
    out: list[str] = []
    for token in profile.args_template:
        if token == "{model_args}":
            out.extend(model_args)
        else:
            out.append(token.replace("{prompt}", prompt))
    return out


def parse_stream_json_line(line: str) -> list[tuple[str, dict[str, Any]]]:
    """解析 Claude Code `--output-format stream-json` 的单行输出为 (kind, payload) 列表。"""
    text = (line or "").strip()
    if not text:
        return []
    try:
        obj = json.loads(text)
    except Exception:  # noqa: BLE001
        return [("log", {"text": text})]
    if not isinstance(obj, dict):
        return [("log", {"text": text})]
    typ = str(obj.get("type") or "")
    out: list[tuple[str, dict[str, Any]]] = []
    if typ == "assistant":
        msg = obj.get("message") or {}
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                bt = block.get("type")
                if bt == "text":
                    t = str(block.get("text") or "")
                    if t:
                        out.append(("assistant_delta", {"delta": t}))
                elif bt == "tool_use":
                    inp = block.get("input") if isinstance(block.get("input"), dict) else {}
                    desc = ""
                    for key in ("description", "command", "file_path", "path", "pattern", "query", "url", "prompt"):
                        v = inp.get(key)
                        if isinstance(v, str) and v.strip():
                            desc = " ".join(v.split())[:80]
                            break
                    name = str(block.get("name") or "tool")
                    out.append(("tool_call", {"id": str(block.get("id") or ""), "text": f"{name} {desc}".strip()}))
    elif typ == "user":
        msg = obj.get("message") or {}
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    out.append(("tool_result", {
                        "id": str(block.get("tool_use_id") or ""),
                        "text": "",
                        "ok": not bool(block.get("is_error")),
                    }))
    elif typ == "result":
        if obj.get("is_error"):
            out.append(("error", {"message": str(obj.get("result") or obj.get("subtype") or "执行失败")[:500]}))
    return out


def extract_session_id(line: str) -> str:
    try:
        obj = json.loads((line or "").strip())
    except Exception:  # noqa: BLE001
        return ""
    if isinstance(obj, dict) and obj.get("session_id"):
        return str(obj.get("session_id"))
    return ""
