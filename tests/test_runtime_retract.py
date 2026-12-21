"""对话运行时回撤单测：截断历史、重建上下文、失效在途旧轮、清空 opencode 会话。"""
from __future__ import annotations

from voicework.agent.events import EventBus
from voicework.agent.runtime import AgentRuntime
from voicework.history import HistoryEntry, HistoryStore
from voicework.settings import Settings


class _FakeSessions:
    def __init__(self):
        self.resumed: list[str] = []
        self.forgot = 0

    def resume(self, sid: str) -> None:
        self.resumed.append(sid)

    def forget(self) -> None:
        self.forgot += 1


def _make_runtime(tmp_path, entries):
    store = HistoryStore(tmp_path / "history.jsonl")
    for e in entries:
        assert store.append(e)
    rt = AgentRuntime(Settings({"tts": {"enabled": False}}), EventBus())
    rt._history = store
    return rt


def _rows():
    return [
        HistoryEntry(ts=100.0, user="你好", assistant="你好呀", thread_id="ta"),
        HistoryEntry(ts=101.0, user="我叫小明", assistant="记住了", thread_id="ta", session_id="s1"),
        HistoryEntry(ts=102.0, user="第三问", assistant="第三答", thread_id="ta", session_id="s2"),
        HistoryEntry(ts=103.0, user="别的对话", assistant="另一个回答", thread_id="tb", session_id="s9"),
    ]


def test_retract_turn_truncates_and_rebuilds_context(tmp_path):
    rt = _make_runtime(tmp_path, _rows())
    fake = _FakeSessions()
    rt._opencode_sessions = fake
    assert rt.switch_conversation("ta")["ok"] is True
    rt._session_id = "s2"
    assert len(rt._chat_history) == 6

    res = rt.retract_turn("ta", 102.0)
    assert res["ok"] is True
    assert res["text"] == "第三问"
    assert res["removed"] == 1 and res["remaining"] == 2
    assert res["thread_id"] == "ta"
    # 历史截断：保留更早两轮，其它会话不受影响
    assert [e.user for e in rt._history.messages("ta")] == ["你好", "我叫小明"]
    assert [e.user for e in rt._history.messages("tb")] == ["别的对话"]
    # 上下文按剩余历史重建
    assert rt._chat_history == [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好呀"},
        {"role": "user", "content": "我叫小明"},
        {"role": "assistant", "content": "记住了"},
    ]
    assert rt._thread_id == "ta" and rt._round_thread_id == "ta"
    # opencode 会话重置：下次用新会话
    assert rt._resume_session_id == "" and rt._session_id == ""
    assert fake.forgot >= 1


def test_retract_all_turns_resets_current_thread(tmp_path):
    rt = _make_runtime(tmp_path, _rows())
    fake = _FakeSessions()
    rt._opencode_sessions = fake
    assert rt.switch_conversation("ta")["ok"] is True

    res = rt.retract_turn("ta", 100.0)
    assert res["ok"] is True and res["text"] == "你好"
    assert res["removed"] == 3 and res["remaining"] == 0 and res["thread_id"] == ""
    assert rt._history.messages("ta") == []
    assert rt._chat_history == []
    assert rt._thread_id == "" and rt._round_thread_id == ""
    assert rt._resume_session_id == "" and rt._session_id == ""
    assert fake.forgot >= 1


def test_retract_other_thread_keeps_current_context(tmp_path):
    rt = _make_runtime(tmp_path, _rows())
    assert rt.switch_conversation("tb")["ok"] is True
    before = list(rt._chat_history)
    res = rt.retract_turn("ta", 101.0)
    assert res["ok"] is True and res["remaining"] == 1
    assert rt._thread_id == "tb"
    assert rt._chat_history == before
    assert [e.user for e in rt._history.messages("ta")] == ["你好"]


def test_retract_turn_missing_entry(tmp_path):
    rt = _make_runtime(tmp_path, _rows())
    res = rt.retract_turn("ta", 999.0)
    assert res["ok"] is False and "不存在" in res["error"]
    assert len(rt._history.messages("ta")) == 3
    assert rt.retract_turn("", 100.0)["ok"] is False


def test_retract_invalidates_inflight_record_round(tmp_path):
    rt = _make_runtime(tmp_path, _rows())
    rt._reset_round("进行中")
    rt._cur_assistant = ["旧回答"]
    res = rt.retract_turn("ta", 102.0)
    assert res["ok"] is True and res["remaining"] == 2
    # 被回撤轮次对应的在途写入失效
    rt._record_round("进行中")
    assert [e.user for e in rt._history.messages("ta")] == ["你好", "我叫小明"]

    # 新的轮次正常落盘
    rt._reset_round("新一轮")
    rt._cur_assistant = ["新回答"]
    rt._record_round("新一轮")
    entries = rt._history.load()
    assert entries[-1].user == "新一轮" and entries[-1].assistant == "新回答"
