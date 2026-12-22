"""电脑操控（dsh-skydive sidecar）接入单测：配置、事件映射、审批、取消与历史落库。"""
from __future__ import annotations

import asyncio

import pytest

from voicework.agent import events as ev
from voicework.agent.events import EventBus
from voicework.agent.runtime import AgentRuntime
from voicework.computer.sidecar import (
    SkydiveUnavailable,
    build_skydive_config,
)
from voicework.history import HistoryStore
from voicework.settings import Settings


# ── 配置 ────────────────────────────────────────────────────────
def test_build_config_reuses_llm_and_allows_override():
    s = Settings({
        "llm": {"base_url": "https://api.deepseek.com", "api_key": "k1", "model": "deepseek-flash"},
        "skydive": {"max_width": 1024, "safety_brake": False},
    })
    llm, flags = build_skydive_config(s)
    assert llm == {"baseUrl": "https://api.deepseek.com", "apiKey": "k1", "model": "deepseek-flash"}
    assert flags["maxWidth"] == 1024 and flags["safetyBrake"] is False

    s2 = Settings({
        "llm": {"base_url": "https://api.deepseek.com", "api_key": "k1", "model": "deepseek-flash"},
        "skydive": {"base_url": "https://vision.example/v1", "api_key": "k2", "model": "my-vision-model"},
    })
    llm2, _ = build_skydive_config(s2)
    assert llm2 == {"baseUrl": "https://vision.example/v1", "apiKey": "k2", "model": "my-vision-model"}


def test_build_config_missing_key_raises():
    with pytest.raises(SkydiveUnavailable) as ei:
        build_skydive_config(Settings({"llm": {}, "skydive": {}}))
    assert "DEEPSEEK_API_KEY" in str(ei.value)


def test_sidecar_disabled_raises():
    from voicework.computer.sidecar import SkydiveSidecar

    sc = SkydiveSidecar(Settings({"skydive": {"enabled": False}}))
    with pytest.raises(SkydiveUnavailable) as ei:
        sc.ensure_started()
    assert "关闭" in str(ei.value)


# ── Fake sidecar 客户端 ──────────────────────────────────────────
class FakeSkydiveClient:
    """按脚本回放事件的假客户端；approve() 后继续吐出 after_approval 事件。"""

    def __init__(self, script, after_approval=None, after_abort=None, run_error: str = ""):
        self._script = list(script)
        self._after_approval = list(after_approval or [])
        self._after_abort = list(after_abort or [])
        self._run_error = run_error
        self._queue: asyncio.Queue = asyncio.Queue()
        self.approvals: list[str] = []
        self.stops: list[str] = []
        self.goals: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def events(self):
        for e in self._script:
            yield e
        while True:
            e = await self._queue.get()
            if e is None:
                break
            yield e

    async def run(self, goal, overrides=None):
        self.goals.append(goal)
        if self._run_error:
            raise RuntimeError(self._run_error)
        return {"ok": True, "runId": "sd-test"}

    async def approve(self, decision="abort"):
        self.approvals.append(decision)
        for e in (self._after_approval if decision == "approve" else self._after_abort):
            self._queue.put_nowait(e)
        return {"ok": True}

    async def stop(self, reason="voicework_stop"):
        self.stops.append(reason)
        self._queue.put_nowait({"type": "state", "data": {"status": "stopped", "runId": "sd-test", "summary": ""}})
        return {"ok": True}


def _snapshot():
    return {"type": "snapshot", "data": {"status": "idle"}}


def _make_rt(tmp_path, bus=None):
    bus = bus or EventBus()
    store = HistoryStore(tmp_path / "history.jsonl")
    rt = AgentRuntime(Settings({"llm": {"api_key": "k"}, "tts": {"enabled": False}}), bus)
    rt._history = store
    rt._wire_history_hooks()
    rt._reset_round("帮我点击屏幕上的保存按钮")
    return rt, store, bus


def test_drive_skydive_success_maps_tools_say_and_summary(tmp_path):
    bus = EventBus()
    rt, store, bus = _make_rt(tmp_path, bus)
    deltas: list[str] = []
    done: list[str] = []
    bus.on(ev.EVT_ASSISTANT_DELTA, lambda e: deltas.append(e.get("delta", "")))
    bus.on(ev.EVT_ASSISTANT_DONE, lambda e: done.append(e.get("text", "")))
    script = [
        _snapshot(),
        {"type": "state", "data": {"status": "running", "runId": "sd-test"}},
        {"type": "log", "data": {"kind": "plan_built", "plan": ["打开设置", "关闭通知"]}},
        {"type": "log", "data": {"kind": "act", "step": 1, "action": "c #3 设置按钮"}},
        {"type": "say", "data": {"step": 1, "text": "正在打开设置"}},
        {"type": "log", "data": {"kind": "act", "step": 2, "action": "k ctrl+s"}},
        {"type": "log", "data": {"kind": "reflect_audit", "step": 2, "completed": True, "reason": "通知已关闭"}},
        {"type": "log", "data": {"kind": "done", "step": 2, "summary": "已打开设置并关闭通知"}},
        {"type": "state", "data": {"status": "completed", "runId": "sd-test", "summary": "已打开设置并关闭通知"}},
    ]
    fake = FakeSkydiveClient(script)

    final, err = asyncio.run(rt._drive_skydive(fake, "打开设置帮我关掉通知"))

    assert final == "已打开设置并关闭通知" and err == ""
    assert fake.goals == ["打开设置帮我关掉通知"]
    texts = [t["text"] for t in rt._cur_tools]
    assert any("规划：打开设置 → 关闭通知" in t for t in texts)
    assert any("第1步 c #3 设置按钮" in t for t in texts)
    assert any("第2步 k ctrl+s" in t for t in texts)
    assert any("完工自审通过" in t for t in texts)
    assert all(t.get("ok") is True for t in rt._cur_tools)
    assert any("正在打开设置" in d for d in deltas)
    assert r_tools_all_ok(rt._cur_tools)
    assert rt._cur_error == ""


def r_tools_all_ok(tools: list[dict]) -> bool:
    return bool(tools) and all(t.get("ok") is True for t in tools)


def test_drive_skydive_approval_approve_and_abort(tmp_path):
    bus = EventBus()
    rt, store, bus = _make_rt(tmp_path, bus)
    confirms: list[str] = []
    results: list[str] = []
    bus.on(ev.EVT_CONFIRM, lambda e: confirms.append(e.get("message", "")))
    bus.on(ev.EVT_CONFIRM_RESULT, lambda e: results.append(e.get("decision", "")))

    script = [
        _snapshot(),
        {"type": "state", "data": {"status": "running", "runId": "sd-test"}},
        {"type": "log", "data": {"kind": "act", "step": 1, "action": "c #9 支付"}},
        {"type": "approval", "data": {
            "id": "apr-1", "label": "高危支付/资金交易操作", "actionText": "c #9 支付",
            "reason": "按钮命中支付", "foreground": "收银台",
        }},
        {"type": "state", "data": {"status": "awaiting_approval", "runId": "sd-test"}},
    ]
    after_approve = [
        {"type": "state", "data": {"status": "running", "runId": "sd-test"}},
        {"type": "log", "data": {"kind": "act", "step": 2, "action": "k ctrl+w"}},
        {"type": "log", "data": {"kind": "done", "step": 2, "summary": "已完成支付"}},
        {"type": "state", "data": {"status": "completed", "runId": "sd-test", "summary": "已完成支付"}},
    ]
    after_abort = [
        {"type": "state", "data": {"status": "stopped", "runId": "sd-test", "summary": "已手动停止 (abort)"}},
    ]

    # 两个场景共用一个答复处理器（按需切换 True/False）
    answer = {"value": True}

    def _answer(_e):
        asyncio.get_running_loop().call_later(0.02, rt.answer_confirm, answer["value"])

    bus.on(ev.EVT_CONFIRM, _answer)

    # 场景 1：用户确认 → approve
    fake = FakeSkydiveClient(script, after_approval=after_approve, after_abort=after_abort)
    rt._reset_round("帮我点支付按钮")
    rt._cur_tools = []
    confirms.clear(); results.clear()
    answer["value"] = True
    final, err = asyncio.run(rt._drive_skydive(fake, "帮我点支付按钮"))
    assert final == "已完成支付" and err == ""
    assert fake.approvals == ["approve"]
    assert confirms and "高危支付/资金交易操作" in confirms[0] and "c #9 支付" in confirms[0]
    assert results == ["approve"]
    assert any("等待确认" in t["text"] for t in rt._cur_tools)

    # 场景 2：用户拒绝 → abort
    fake2 = FakeSkydiveClient(script, after_approval=after_approve, after_abort=after_abort)
    rt._reset_round("帮我点支付按钮")
    rt._cur_tools = []
    results.clear()
    answer["value"] = False
    final2, err2 = asyncio.run(rt._drive_skydive(fake2, "帮我点支付按钮"))
    assert fake2.approvals == ["abort"]
    assert final2 == "电脑操控任务已停止。" and err2 == ""
    assert results == ["abort"]


def test_run_skydive_records_history_with_error_when_unavailable(tmp_path, monkeypatch):
    bus = EventBus()
    rt, store, bus = _make_rt(tmp_path, bus)
    errors: list[str] = []
    bus.on(ev.EVT_ERROR, lambda e: errors.append(e.get("message", "")))

    class _BadSidecar:
        def ensure_started(self, timeout=45.0):
            raise SkydiveUnavailable("未检测到 Node.js")

    rt._skydive_sidecar = _BadSidecar()
    asyncio.run(rt._run_skydive("帮我点击屏幕上的保存按钮"))

    rows = store.load()
    assert len(rows) == 1
    assert "电脑操控不可用" in rows[0].error and "未检测到 Node.js" in rows[0].error
    assert errors and "电脑操控不可用" in errors[0]


def test_run_skydive_full_round_writes_assistant_and_tools(tmp_path, monkeypatch):
    bus = EventBus()
    rt, store, bus = _make_rt(tmp_path, bus)
    done_events: list[str] = []
    bus.on(ev.EVT_ASSISTANT_DONE, lambda e: done_events.append(e.get("text", "")))

    class _OkSidecar:
        base_url = "http://127.0.0.1:1"
        token = "t"

        def ensure_started(self, timeout=45.0):
            return self.base_url

    script = [
        _snapshot(),
        {"type": "state", "data": {"status": "running", "runId": "sd-test"}},
        {"type": "log", "data": {"kind": "act", "step": 1, "action": "c #3 设置按钮"}},
        {"type": "say", "data": {"step": 1, "text": "正在打开设置"}},
        {"type": "log", "data": {"kind": "done", "step": 1, "summary": "设置页面已打开"}},
        {"type": "state", "data": {"status": "completed", "runId": "sd-test", "summary": "设置页面已打开"}},
    ]
    fake = FakeSkydiveClient(script)
    rt._skydive_sidecar = _OkSidecar()
    monkeypatch.setattr("voicework.computer.sidecar.SkydiveClient", lambda _sc: fake)

    asyncio.run(rt._run_skydive("帮我打开设置页面"))

    rows = store.load()
    assert len(rows) == 1
    assert rows[0].user == "帮我打开设置页面"
    assert rows[0].assistant == "设置页面已打开"
    assert rows[0].tools and rows[0].tools[0]["ok"] is True and "设置按钮" in rows[0].tools[0]["text"]
    assert rows[0].error == ""
    assert done_events == ["设置页面已打开"]
    assert rt._skydive_client is None and rt._skydive_approval is None
