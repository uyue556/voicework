"""意图三分类与对话路由单测（规则 + LLM 兜底 + runtime 分流）。"""
from __future__ import annotations

import asyncio

import pytest

from voicework.agent import events as ev
from voicework.agent.events import Event, EventBus
from voicework.agent.runtime import AgentRuntime
from voicework.brain.llm import LLMClient
from voicework.history import HistoryStore
from voicework.opencode.intent import (
    ROUTE_AGENT,
    ROUTE_CHAT,
    ROUTE_COMPUTER,
    ROUTE_UNCERTAIN,
    classify_route,
    route,
)
from voicework.settings import Settings


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # 实时信息 / 工具需求 → agent（之前被「怎么样」误判为闲聊的典型句子）
        ("今天珠海的天气怎么样？", ROUTE_AGENT),
        ("今天天气怎么样", ROUTE_AGENT),
        ("帮我查一下明天的汇率", ROUTE_AGENT),
        ("现在几点了", ROUTE_AGENT),
        ("看看今天的新闻", ROUTE_AGENT),
        ("帮我修复一下这个报错", ROUTE_AGENT),
        # 明确动手 → agent
        ("帮我打开记事本", ROUTE_AGENT),
        ("能帮我打开记事本吗", ROUTE_AGENT),
        ("把桌面上的文件整理一下", ROUTE_AGENT),
        # 纯闲聊 / 常识 → chat
        ("你好", ROUTE_CHAT),
        ("讲个笑话", ROUTE_CHAT),
        ("你是谁", ROUTE_CHAT),
        ("什么是量子力学", ROUTE_CHAT),
        ("", ROUTE_CHAT),
        # 拿不准 → uncertain（交给 LLM 分类）
        ("这个东西挺好", ROUTE_UNCERTAIN),
        ("推荐一部电影", ROUTE_UNCERTAIN),
        # 直接操作电脑界面 → computer（dsh-skydive）
        ("帮我点击屏幕上的保存按钮", ROUTE_COMPUTER),
        ("在浏览器里打开设置页面", ROUTE_COMPUTER),
        ("把输入框里的内容清空并填上 hello", ROUTE_COMPUTER),
        ("拖拽这个文件到桌面上", ROUTE_COMPUTER),
        ("打开当前窗口的下拉框选第二项", ROUTE_COMPUTER),
    ],
)
def test_route_rules(text, expected):
    assert route(text) == expected


def test_classify_route_can_return_computer():
    assert asyncio.run(classify_route("推荐一部电影", _FakeLLM("C"))) == ROUTE_COMPUTER
    assert asyncio.run(classify_route("推荐一部电影", _FakeLLM("B"))) == ROUTE_AGENT
    assert asyncio.run(classify_route("推荐一部电影", _FakeLLM("A"))) == ROUTE_CHAT


class _FakeLLM:
    def __init__(self, answer: str = "A", fail: bool = False):
        self.answer = answer
        self.fail = fail
        self.calls: list[list[dict]] = []

    async def chat_stream(self, messages, tools=None):
        self.calls.append(messages)
        if self.fail:
            raise RuntimeError("llm down")
        yield self.answer


def test_classify_route_uses_rules_without_llm():
    llm = _FakeLLM("B")
    assert asyncio.run(classify_route("你好", llm)) == ROUTE_CHAT
    assert asyncio.run(classify_route("今天珠海的天气怎么样？", llm)) == ROUTE_AGENT
    assert llm.calls == []  # 规则已判定，不调用 LLM


def test_classify_route_llm_fallback():
    assert asyncio.run(classify_route("推荐一部电影", _FakeLLM("B"))) == ROUTE_AGENT
    assert asyncio.run(classify_route("推荐一部电影", _FakeLLM("A"))) == ROUTE_CHAT
    assert asyncio.run(classify_route("推荐一部电影", _FakeLLM("B", fail=True))) == ROUTE_CHAT
    assert asyncio.run(classify_route("推荐一部电影", None)) == ROUTE_CHAT
    # 分类调用带上了新的三分类提示词
    llm = _FakeLLM("A")
    asyncio.run(classify_route("推荐一部电影", llm))
    assert "调用工具" in llm.calls[0][0]["content"]


class _FakeSessions:
    def __init__(self):
        self.session_id = "ses_fake"
        self.resumed: list[str] = []
        self.forgot = 0

    def resume(self, sid: str) -> None:
        self.resumed.append(sid)

    def forget(self) -> None:
        self.forgot += 1


class _FakeRunner:
    def __init__(self, bus: EventBus, reply: str = "今天珠海晴到多云，气温 15~23℃。"):
        self._bus = bus
        self._reply = reply
        self.prompts: list[str] = []

    async def run(self, text: str) -> None:
        self.prompts.append(text)
        self._bus.emit(Event(ev.EVT_TOOL_CALL, {"id": "t1", "text": "curl wttr.in"}))
        self._bus.emit(Event(ev.EVT_TOOL_RESULT, {"id": "t1", "text": "curl wttr.in", "ok": True}))
        for ch in self._reply:
            self._bus.emit(Event(ev.EVT_ASSISTANT_DELTA, {"delta": ch}))


@pytest.fixture
def patched_llm(monkeypatch):
    """替换 LLMClient.chat_stream：分类提示词返回 A，普通对话返回固定文本。"""
    state = {"chat_calls": 0}

    async def fake_chat_stream(self, messages, tools=None):
        sysmsg = str((messages[0] or {}).get("content") or "")
        if "该由谁处理" in sysmsg:
            yield "A"
            return
        state["chat_calls"] += 1
        yield "你好呀，有什么可以帮你？"

    monkeypatch.setattr(LLMClient, "chat_stream", fake_chat_stream)
    return state


def _make_runtime(tmp_path, bus=None):
    store = HistoryStore(tmp_path / "history.jsonl")
    rt = AgentRuntime(Settings({"llm": {"api_key": "test-key", "model": "m"}, "tts": {"enabled": False}}), bus or EventBus())
    rt._history = store
    return rt, store


def test_reply_routes_realtime_weather_question_to_agent(tmp_path, patched_llm):
    bus = EventBus()
    rt, store = _make_runtime(tmp_path, bus)
    runner = _FakeRunner(bus)
    rt._opencode_runner = runner
    rt._opencode_sessions = _FakeSessions()

    asyncio.run(rt._reply("今天珠海的天气怎么样？"))

    assert runner.prompts == ["今天珠海的天气怎么样？"]
    assert patched_llm["chat_calls"] == 0  # 没有走纯文本闲聊
    entries = store.load()
    assert len(entries) == 1
    assert entries[0].user == "今天珠海的天气怎么样？"
    assert "晴到多云" in entries[0].assistant
    assert entries[0].tools and entries[0].tools[0]["ok"] is True
    assert entries[0].session_id == "ses_fake"


def test_reply_routes_greeting_to_plain_chat(tmp_path, patched_llm):
    bus = EventBus()
    rt, store = _make_runtime(tmp_path, bus)
    runner = _FakeRunner(bus)
    rt._opencode_runner = runner
    rt._opencode_sessions = _FakeSessions()

    asyncio.run(rt._reply("你好"))

    assert runner.prompts == []
    assert patched_llm["chat_calls"] == 1
    entries = store.load()
    assert len(entries) == 1 and "你好呀" in entries[0].assistant and entries[0].tools == []


def test_reply_uncertain_question_uses_llm_classifier(tmp_path, patched_llm):
    bus = EventBus()
    rt, store = _make_runtime(tmp_path, bus)
    runner = _FakeRunner(bus)
    rt._opencode_runner = runner
    rt._opencode_sessions = _FakeSessions()

    asyncio.run(rt._reply("推荐一部电影"))
    # LLM 分类回 A → 闲聊
    assert runner.prompts == []
    assert patched_llm["chat_calls"] == 1


def test_reply_routes_computer_goal_to_skydive(tmp_path, patched_llm):
    bus = EventBus()
    rt, store = _make_runtime(tmp_path, bus)
    runner = _FakeRunner(bus)
    rt._opencode_runner = runner
    rt._opencode_sessions = _FakeSessions()
    calls: list[str] = []

    async def fake_skydive(text: str) -> None:
        calls.append(text)

    rt._run_skydive = fake_skydive  # type: ignore[method-assign]
    asyncio.run(rt._reply("帮我点击屏幕上的保存按钮"))

    assert calls == ["帮我点击屏幕上的保存按钮"]
    assert runner.prompts == []
    assert patched_llm["chat_calls"] == 0
