"""新建对话可选 Agent（顶栏 Agent chip）单测：候选探测、CLI 执行桥接、路由分派与改派。"""
from __future__ import annotations

import asyncio
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from voicework.agent import events as ev
from voicework.agent import chat_agents as ca
from voicework.agent.chat_cli import ChatCliRunner, compose_prompt
from voicework.agent.events import Event, EventBus
from voicework.agent.runtime import AgentRuntime
from voicework.agents.registry import AgentInfo
from voicework.history import HistoryEntry, HistoryStore
from voicework.settings import Settings
from voicework.workbench.backends.base import BackendRunResult


def _settings() -> Settings:
    return Settings({
        "llm": {"api_key": "k", "model": "deepseek-flash"},
        "tts": {"enabled": False},
        "opencode": {"workdir": "C:/default"},
        "chat": {},
    })


# ── 候选清单与可用性 ──────────────────────────────────────────────
def test_list_chat_agents_groups_ready_missing_and_terminal_only():
    detected = [
        AgentInfo(key="opencode", name="opencode", command="opencode", installed=True),
        AgentInfo(key="claude", name="Claude Code", command="claude", installed=False),
        AgentInfo(key="dsh", name="DeepSeek Harness", command="dsh", installed=True),
        AgentInfo(key="cursor", name="Cursor", command="cursor-agent", installed=True),
    ]
    settings = Settings({"workbench": {"cli_profiles": {
        "myagent": {"display": "My Agent", "command": "mycli", "args_template": ["run", "{prompt}"], "parser": "plain"},
    }}})
    have = {"opencode", "mycli", "dsh", "cursor-agent"}  # 已安装/可执行命令；claude、codex 未安装
    which = lambda cmd: f"C:/bin/{cmd}.exe" if cmd in have else ""  # noqa: E731
    opts = ca.list_chat_agents(settings, detected=detected, which=which)
    by_key = {o.key: o for o in opts}
    assert opts[0].key == "opencode" and opts[0].executable and opts[0].kind == "opencode"
    # 内置模板未安装：仍列出但不可选
    assert by_key["claude"].executable is False and by_key["claude"].status == "missing"
    assert by_key["codex"].executable is False and by_key["codex"].status == "missing"
    # 自定义无头模板 + 命令存在 → 可选
    assert by_key["myagent"].executable and by_key["myagent"].status == "ready"
    assert by_key["myagent"].label == "My Agent"
    # 本机已装但无无头模板 → 置灰并说明原因
    assert by_key["dsh"].executable is False and by_key["dsh"].status == "terminal_only"
    assert "未配置无头模板" in by_key["dsh"].detail
    assert by_key["cursor"].executable is False and by_key["cursor"].status == "terminal_only"
    # 未安装且无内置模板的探测项不列出
    assert "workbuddy" not in by_key


def test_agent_executable_and_display_name():
    settings = Settings({"workbench": {"cli_profiles": {
        "myagent": {"display": "My Agent", "command": "mycli", "args_template": ["{prompt}"]},
        "onlyterm": {"display": "Only Term", "command": "mycli", "args_template": ["{prompt}"], "terminal_only": True},
    }}})
    assert ca.agent_executable("opencode", settings) is True
    assert ca.agent_executable("myagent", settings, which=lambda c: "C:/bin/mycli.exe") is True
    assert ca.agent_executable("myagent", settings, which=lambda c: "") is False
    assert ca.agent_executable("onlyterm", settings, which=lambda c: "C:/bin/mycli.exe") is False
    assert ca.agent_executable("claude", settings, which=lambda c: "") is False
    assert ca.agent_display_name("opencode", settings) == "opencode"
    assert ca.agent_display_name("myagent", settings) == "My Agent"


def test_compose_prompt_keeps_recent_turns_with_limits():
    assert compose_prompt("直接问", []) == "直接问"
    history = []
    for i in range(8):
        history.append({"role": "user", "content": f"问题{i}"})
        history.append({"role": "assistant", "content": f"回答{i}"})
    history.append({"role": "user", "content": "长" * 1000})
    prompt = compose_prompt("当前问题", history)
    assert prompt.endswith("当前请求：\n当前问题")
    assert "之前的上下文" in prompt
    assert "问题0" not in prompt  # 只保留最近 6 条
    assert "回答7" in prompt
    assert "长" * 301 not in prompt  # 单条 300 字截断
    assert "当前问题" in prompt


# ── ChatCliRunner 事件桥接 ────────────────────────────────────────
class _FakeBackend:
    def __init__(self, result: BackendRunResult | None = None, emit: list | None = None):
        self.result = result or BackendRunResult("done", session_id="cli-ses")
        self.emit = emit if emit is not None else [
            ("assistant_delta", {"delta": "你好"}),
            ("tool_call", {"id": "t", "text": "Bash ls"}),
            ("tool_result", {"id": "t", "text": "ok", "ok": True}),
            ("log", {"text": "stderr noise"}),
            ("assistant_delta", {"delta": "，世界"}),
        ]
        self.kwargs: dict = {}
        self.cancelled = False

    async def start(self, prompt, cwd, *, session_id="", model="", on_event=None):
        self.kwargs = {"prompt": prompt, "cwd": cwd, "session_id": session_id, "model": model}
        for kind, payload in self.emit:
            on_event(kind, payload)
        return self.result

    async def cancel(self):
        self.cancelled = True


def test_cli_runner_bridges_events_and_speaks_result():
    bus = EventBus()
    seen: list[tuple[str, dict]] = []
    bus.on_all(lambda e: seen.append((e.kind, dict(e.data))))
    backend = _FakeBackend()
    spoken: list[str] = []

    async def _speak(text):
        spoken.append(text)

    runner = ChatCliRunner(bus, _settings(), on_sentence=_speak, backend_factory=lambda key, s: backend)
    ok = asyncio.run(runner.run("查天气", agent_key="claude", cwd="C:/proj"))
    assert ok is True and runner.error == "" and runner.session_id == "cli-ses"
    assert backend.kwargs["prompt"] == "查天气" and backend.kwargs["cwd"] == "C:/proj"
    kinds = [k for k, _ in seen]
    assert ev.EVT_STATE in kinds and ev.EVT_TOOL_CALL in kinds and ev.EVT_TOOL_RESULT in kinds
    assert "".join(d["delta"] for k, d in seen if k == ev.EVT_ASSISTANT_DELTA) == "你好，世界"
    assert not any(k == ev.EVT_ERROR for k in kinds)
    assert spoken == ["你好，世界"]


def test_cli_runner_failure_reports_error_and_skips_speaking():
    bus = EventBus()
    seen: list[str] = []
    bus.on(ev.EVT_ERROR, lambda e: seen.append(e.get("message", "")))
    backend = _FakeBackend(
        result=BackendRunResult("failed", error="boom"),
        emit=[("assistant_delta", {"delta": "半截"}), ("error", {"message": "boom"})],
    )
    spoken: list[str] = []

    async def _speak(text):
        spoken.append(text)

    runner = ChatCliRunner(bus, _settings(), on_sentence=_speak, backend_factory=lambda key, s: backend)
    ok = asyncio.run(runner.run("跑一下", agent_key="codex", cwd="C:/p"))
    assert ok is False and runner.error == "boom"
    assert seen == ["boom"] and spoken == []

    # 后端工厂抛错（未知 agent）→ 不崩溃，发 error 事件
    def _bad_factory(key, s):
        raise ValueError("未知 agent 或未配置 CLI 模板: ghost")

    bus2 = EventBus()
    errs: list[str] = []
    bus2.on(ev.EVT_ERROR, lambda e: errs.append(e.get("message", "")))
    r2 = ChatCliRunner(bus2, _settings(), backend_factory=_bad_factory)
    assert asyncio.run(r2.run("x", agent_key="ghost", cwd="C:/p")) is False
    assert errs and "未知 agent" in errs[0]


def test_cli_runner_cancel_forwards_to_backend():
    class _SlowBackend:
        def __init__(self):
            self.cancelled = False
            self._ev = None

        async def start(self, prompt, cwd, *, session_id="", model="", on_event=None):
            self._ev = asyncio.Event()
            await self._ev.wait()
            return BackendRunResult("cancelled" if self.cancelled else "done")

        async def cancel(self):
            self.cancelled = True
            if self._ev is not None:
                self._ev.set()

    backend = _SlowBackend()
    runner = ChatCliRunner(EventBus(), _settings(), backend_factory=lambda key, s: backend)

    async def _go():
        task = asyncio.create_task(runner.run("长任务", agent_key="claude", cwd="C:/p"))
        await asyncio.sleep(0.02)
        await runner.cancel()
        return await task

    ok = asyncio.run(_go())
    assert backend.cancelled is True and ok is False


# ── runtime 分派：所选 Agent 与多轮上下文 ─────────────────────────
_CALLS: list[dict] = []


class _FakeCliRunner:
    def __init__(self, bus, settings, *, on_sentence=None, backend_factory=None):
        self._bus = bus
        self._on_sentence = on_sentence

    async def run(self, prompt, *, agent_key, cwd):
        _CALLS.append({"prompt": prompt, "agent": agent_key, "cwd": cwd})
        self._bus.emit(Event(ev.EVT_TOOL_CALL, {"id": "t1", "text": "ls"}))
        self._bus.emit(Event(ev.EVT_TOOL_RESULT, {"id": "t1", "text": "ls", "ok": True}))
        self._bus.emit(Event(ev.EVT_ASSISTANT_DELTA, {"delta": f"由{agent_key}完成"}))
        if callable(self._on_sentence):
            await self._on_sentence(f"由{agent_key}完成")
        return True

    async def cancel(self):
        return None


def _runtime(tmp_path) -> AgentRuntime:
    rt = AgentRuntime(_settings(), EventBus())
    rt._history = HistoryStore(tmp_path / "history.jsonl")
    return rt


def test_runtime_dispatches_selected_cli_agent_and_keeps_context(tmp_path, monkeypatch):
    _CALLS.clear()
    monkeypatch.setattr("voicework.agent.chat_cli.ChatCliRunner", _FakeCliRunner)
    rt = _runtime(tmp_path)
    rt.set_prefs({"workspace": "C:/proj", "route": "agent", "agent": "claude",
                  "chat_model": "", "agent_model": ""})

    async def _no_classify(*a, **k):
        raise AssertionError("仅交给 Agent 不应调用意图分类器")

    monkeypatch.setattr("voicework.opencode.intent.classify_route", _no_classify)
    asyncio.run(rt._reply("帮我看看项目"))
    assert _CALLS[0] == {"prompt": "帮我看看项目", "agent": "claude", "cwd": "C:/proj"}
    row = rt._get_history().load()[-1]
    assert row.agent == "claude" and row.route == "agent" and row.assistant == "由claude完成"
    assert row.tools == [{"text": "ls", "ok": True}]
    assert row.session_id == ""  # CLI 会话不写入 opencode 会话字段

    # 第二轮：把最近对话拼进 prompt 前缀
    asyncio.run(rt._reply("继续"))
    prompt = _CALLS[1]["prompt"]
    assert "之前的上下文" in prompt and "帮我看看项目" in prompt and "由claude完成" in prompt
    assert prompt.endswith("当前请求：\n继续")
    rows = rt._get_history().load()
    assert [r.agent for r in rows] == ["claude", "claude"]


def test_runtime_auto_route_uses_selected_agent(tmp_path, monkeypatch):
    _CALLS.clear()
    monkeypatch.setattr("voicework.agent.chat_cli.ChatCliRunner", _FakeCliRunner)

    async def _classify_agent(text, llm=None):
        return "agent"

    monkeypatch.setattr("voicework.opencode.intent.classify_route", _classify_agent)
    rt = _runtime(tmp_path)
    rt.set_prefs({"workspace": "C:/proj", "route": "auto", "agent": "claude",
                  "chat_model": "", "agent_model": ""})
    asyncio.run(rt._reply("今天珠海天气怎么样"))
    assert _CALLS[-1]["agent"] == "claude"
    row = rt._get_history().load()[-1]
    assert row.route == "auto_agent" and row.agent == "claude"


def _wait_idle(rt: AgentRuntime, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while rt._busy and time.time() < deadline:
        time.sleep(0.01)


def test_reassign_uses_conversation_agent(tmp_path, monkeypatch):
    _CALLS.clear()
    monkeypatch.setattr("voicework.agent.chat_cli.ChatCliRunner", _FakeCliRunner)
    rt = _runtime(tmp_path)
    store = rt._get_history()
    store.append(HistoryEntry(ts=100.0, user="今天珠海天气", assistant="我没法查天气", thread_id="ta"))
    store.set_prefs("ta", {"agent": "claude", "workspace": "C:/proj", "route": "auto"})
    rt._thread_id = "ta"
    res = rt.reassign_to_agent("ta", 100.0)
    assert res == {"ok": True}
    _wait_idle(rt)
    assert _CALLS and _CALLS[-1]["agent"] == "claude" and _CALLS[-1]["cwd"] == "C:/proj"
    row = store.messages("ta")[0]
    assert row.agent == "claude" and row.assistant == "由claude完成"
    assert row.tools == [{"text": "ls", "ok": True}]
    assert row.session_id == ""  # CLI 改派不写 opencode 会话


def test_reassign_falls_back_to_opencode_for_legacy_conversation(tmp_path):
    """旧会话 meta 没有 agent 字段 → 默认 opencode，仍走原有 runner。"""

    class _FakeSessions:
        def __init__(self):
            self.session_id = "ses_reassigned"
            self.resumed: list[str] = []
            self.forgot = 0

        def resume(self, sid: str) -> None:
            self.resumed.append(sid)

        def forget(self) -> None:
            self.forgot += 1

    class _FakeOpencodeRunner:
        def __init__(self, bus):
            self._bus = bus
            self.prompts: list[str] = []

        async def run(self, text: str) -> None:
            self.prompts.append(text)
            self._bus.emit(Event(ev.EVT_ASSISTANT_DELTA, {"delta": "旧通道完成"}))

    bus = EventBus()
    runner = _FakeOpencodeRunner(bus)
    sessions = _FakeSessions()
    rt = AgentRuntime(_settings(), bus)
    rt._history = HistoryStore(tmp_path / "history.jsonl")
    rt._opencode_runner = runner
    rt._opencode_sessions = sessions
    rt._wire_history_hooks()
    rt._history.append(HistoryEntry(ts=100.0, user="问天气", assistant="旧回答", thread_id="ta"))
    rt._thread_id = "ta"
    assert rt.reassign_to_agent("ta", 100.0) == {"ok": True}
    _wait_idle(rt)
    assert runner.prompts == ["问天气"]
    row = rt._history.messages("ta")[0]
    assert row.agent == "opencode" and row.assistant == "旧通道完成"

    # 新会话（无 meta）：默认 Agent 为 opencode 时同样走旧通道
    rt._history.append(HistoryEntry(ts=200.0, user="再问", assistant="旧回答", thread_id="tb"))
    rt._thread_id = "tb"
    assert rt.reassign_to_agent("tb", 200.0) == {"ok": True}
    _wait_idle(rt)
    assert rt._history.messages("tb")[0].agent == "opencode"
