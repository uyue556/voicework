"""改派（「交给 Agent 重做」）单测：历史原位更新 + runtime 改派流程。"""
from __future__ import annotations

import time

from voicework.agent import events as ev
from voicework.agent.events import Event, EventBus
from voicework.agent.runtime import AgentRuntime
from voicework.history import HistoryEntry, HistoryStore
from voicework.settings import Settings


def _wait_idle(rt: AgentRuntime, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while rt._busy and time.time() < deadline:
        time.sleep(0.01)


# ── HistoryStore.update_entry ───────────────────────────────────
def test_update_entry_updates_in_place(tmp_path):
    store = HistoryStore(tmp_path / "history.jsonl")
    store.append(HistoryEntry(ts=100.0, user="今天珠海的天气怎么样？", assistant="我这边没法实时查天气", thread_id="ta"))
    store.append(HistoryEntry(ts=101.0, user="你好", assistant="你好呀", thread_id="tb"))
    # 混入坏行，更新后应原样保留
    with store.path.open("a", encoding="utf-8") as f:
        f.write("{bad json\n")

    updated = store.update_entry(
        "ta", 100.0,
        assistant="今天珠海晴到多云",
        tools=[{"text": "curl wttr.in", "ok": True}],
        session_id="ses_new",
        error="",
    )
    assert updated is not None
    assert updated.assistant == "今天珠海晴到多云"
    assert updated.session_id == "ses_new"

    rows = store.load()
    assert [r.user for r in rows] == ["今天珠海的天气怎么样？", "你好"]
    assert rows[0].assistant == "今天珠海晴到多云"
    assert rows[0].tools == [{"text": "curl wttr.in", "ok": True}]
    assert rows[1].assistant == "你好呀"  # 其它会话不受影响
    assert "{bad json" in store.path.read_text(encoding="utf-8")
    # 找不到 / 非法参数
    assert store.update_entry("ta", 999.0, assistant="x") is None
    assert store.update_entry("ta", 100.0) is None
    assert store.update_entry("", 100.0, assistant="x") is None


# ── runtime.reassign_to_agent ───────────────────────────────────
class _FakeSessions:
    def __init__(self):
        self.session_id = "ses_reassigned"
        self.resumed: list[str] = []
        self.forgot = 0

    def resume(self, sid: str) -> None:
        self.resumed.append(sid)

    def forget(self) -> None:
        self.forgot += 1


class _FakeRunner:
    def __init__(self, bus: EventBus, reply="今天（12月21日）珠海晴到多云，气温 15~23℃。", fail=""):
        self._bus = bus
        self._reply = reply
        self._fail = fail
        self.prompts: list[str] = []

    async def run(self, text: str) -> None:
        self.prompts.append(text)
        if self._fail:
            msg = f"opencode 不可用或执行失败：ConnectionError: {self._fail}"
            self._bus.emit(Event(ev.EVT_ERROR, {"message": msg}))
            raise ConnectionError(self._fail)
        self._bus.emit(Event(ev.EVT_TOOL_CALL, {"id": "t1", "text": "curl wttr.in"}))
        self._bus.emit(Event(ev.EVT_TOOL_RESULT, {"id": "t1", "text": "curl wttr.in", "ok": True}))
        for ch in self._reply:
            self._bus.emit(Event(ev.EVT_ASSISTANT_DELTA, {"delta": ch}))


def _make_runtime(tmp_path, bus, runner, sessions):
    store = HistoryStore(tmp_path / "history.jsonl")
    rt = AgentRuntime(Settings({"llm": {"api_key": "k"}, "tts": {"enabled": False}}), bus)
    rt._history = store
    rt._opencode_runner = runner
    rt._opencode_sessions = sessions
    rt._wire_history_hooks()
    return rt, store


def test_reassign_updates_entry_and_emits_history_saved(tmp_path):
    bus = EventBus()
    saved: list[dict] = []
    bus.on(ev.EVT_HISTORY_SAVED, lambda e: saved.append(e.get("entry", {})))
    runner = _FakeRunner(bus)
    sessions = _FakeSessions()
    rt, store = _make_runtime(tmp_path, bus, runner, sessions)
    store.append(HistoryEntry(ts=100.0, user="今天珠海的天气怎么样？", assistant="我这边没法实时查天气", thread_id="ta"))
    rt._thread_id = "ta"  # 当前活动会话即该会话

    res = rt.reassign_to_agent("ta", 100.0)
    assert res == {"ok": True}
    _wait_idle(rt)

    assert runner.prompts == ["今天珠海的天气怎么样？"]
    assert sessions.forgot >= 1  # 前面没有 opencode 会话 → 新会话
    rows = store.messages("ta")
    assert len(rows) == 1  # 原位更新，没有新增一轮
    assert rows[0].assistant == "今天（12月21日）珠海晴到多云，气温 15~23℃。"
    assert rows[0].tools == [{"text": "curl wttr.in", "ok": True}]
    assert rows[0].session_id == "ses_reassigned"
    assert rows[0].error == ""
    # 界面收到更新后的记录；当前会话记住新的 opencode 会话
    assert saved and saved[-1]["assistant"].startswith("今天（12月21日）")
    assert rt._resume_session_id == "ses_reassigned"
    # 上下文按更新后的历史重建
    assert rt._chat_history[-1]["content"].startswith("今天（12月21日）")
    # 完成后不再忙
    assert rt._busy is False


def test_reassign_reuses_previous_opencode_session(tmp_path):
    bus = EventBus()
    runner = _FakeRunner(bus)
    sessions = _FakeSessions()
    rt, store = _make_runtime(tmp_path, bus, runner, sessions)
    store.append(HistoryEntry(ts=99.0, user="打开记事本", assistant="已打开", thread_id="ta", session_id="ses_prev"))
    store.append(HistoryEntry(ts=100.0, user="今天珠海的天气怎么样？", assistant="查不了", thread_id="ta"))
    rt._thread_id = "ta"

    assert rt.reassign_to_agent("ta", 100.0)["ok"] is True
    _wait_idle(rt)
    assert sessions.resumed == ["ses_prev"]
    rows = store.messages("ta")
    assert len(rows) == 2 and rows[0].session_id == "ses_prev" and rows[1].session_id == "ses_reassigned"


def test_reassign_failure_records_error(tmp_path):
    bus = EventBus()
    runner = _FakeRunner(bus, fail="connection refused")
    sessions = _FakeSessions()
    rt, store = _make_runtime(tmp_path, bus, runner, sessions)
    store.append(HistoryEntry(ts=100.0, user="今天珠海的天气怎么样？", assistant="查不了", thread_id="ta"))

    assert rt.reassign_to_agent("ta", 100.0)["ok"] is True
    _wait_idle(rt)
    row = store.messages("ta")[0]
    assert "connection refused" in row.error
    assert row.assistant == "" and row.tools == []


def test_reassign_rejects_missing_or_busy(tmp_path):
    bus = EventBus()
    rt, store = _make_runtime(tmp_path, bus, _FakeRunner(bus), _FakeSessions())
    store.append(HistoryEntry(ts=100.0, user="你好", assistant="你好呀", thread_id="ta"))
    assert rt.reassign_to_agent("ta", 999.0)["ok"] is False
    assert rt.reassign_to_agent("", 100.0)["ok"] is False
    rt._busy = True
    res = rt.reassign_to_agent("ta", 100.0)
    assert res["ok"] is False and "正在处理" in res["error"]
    rt._busy = False
