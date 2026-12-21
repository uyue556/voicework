"""历史持久化、对话续聊上下文与 opencode 会话恢复测试。"""
from __future__ import annotations

import asyncio

from voicework.agent.events import EventBus
from voicework.agent.runtime import AgentRuntime
from voicework.history import HistoryEntry, HistoryStore, new_entry
from voicework.opencode.session import SessionManager
from voicework.settings import Settings


def test_history_thread_roundtrip(tmp_path):
    store = HistoryStore(tmp_path / "history.jsonl")
    e1 = new_entry("第一问", assistant="第一答", thread_id="t1")
    e2 = new_entry("第二问", assistant="第二答", thread_id="t1", session_id="ses_x")
    assert store.append(e1) is True
    assert store.append(e2) is True
    assert (tmp_path / "history.jsonl").exists()
    loaded = store.load()
    assert [x.thread_id for x in loaded] == ["t1", "t1"]
    assert loaded[1].session_id == "ses_x"
    assert loaded[0].thread_key() == "t1"
    # 旧记录无 thread_id 时按 session_id / legacy 回退
    assert HistoryEntry(ts=1.0, user="u", session_id="ses_y").thread_key() == "session:ses_y"
    assert HistoryEntry(ts=1.0, user="u").thread_key() == "legacy"


def _make_runtime(tmp_path, entries):
    store = HistoryStore(tmp_path / "history.jsonl")
    for e in entries:
        store.append(e)
    rt = AgentRuntime(Settings({"tts": {"enabled": False}}), EventBus())
    rt._history = store
    return rt


def test_runtime_resume_conversation_restores_context(tmp_path):
    entries = [
        HistoryEntry(ts=100.0, user="你好", assistant="你好呀", thread_id="ta"),
        HistoryEntry(ts=101.0, user="我叫小明", assistant="记住了", thread_id="ta"),
        HistoryEntry(ts=102.0, user="别的对话", assistant="另一个回答", thread_id="tb"),
        HistoryEntry(ts=103.0, user="帮我列目录", assistant="已列出", thread_id="tc", session_id="ses_abc"),
    ]
    rt = _make_runtime(tmp_path, entries)
    res = rt.resume_conversation(101.0, "ta")
    assert res["ok"] is True
    assert res["thread_id"] == "ta"
    assert res["turns"] == 2
    assert rt._thread_id == "ta"
    assert rt._chat_history == [
        {"role": "user", "content": "你好"},
        {"role": "assistant", "content": "你好呀"},
        {"role": "user", "content": "我叫小明"},
        {"role": "assistant", "content": "记住了"},
    ]

    # 续聊 opencode 记录：恢复 session_id
    res2 = rt.resume_conversation(103.0, "tc")
    assert res2["ok"] and res2["session_id"] == "ses_abc"
    assert rt._resume_session_id == "ses_abc"

    # 新对话清空上下文
    rt.start_new_conversation()
    assert rt._chat_history == []
    assert rt._resume_session_id == ""
    assert rt._thread_id and rt._thread_id not in ("ta", "tc")

    assert rt.resume_conversation(99999.0, "x")["ok"] is False


class _FakeClient:
    def __init__(self):
        self.created = 0

    async def create_session(self, directory=None, title=None):
        self.created += 1
        return f"ses_new_{self.created}"


def test_session_manager_resume_reuses_session(tmp_path):
    state = tmp_path / "session.json"
    sm = SessionManager(_FakeClient(), workdir="C:\\", idle_timeout_s=300, state_file=state)
    sm.resume("ses_old")

    async def run():
        sid = await sm.ensure_session("你好，接着刚才的")  # 没有续做词也沿用
        assert sid == "ses_old"
        assert sm.session_id == "ses_old"
        sid2 = await sm.ensure_session("新任务：换个话题")
        assert sid2 == "ses_new_1"
        assert sm.session_id == "ses_new_1"

    asyncio.run(run())
    assert state.exists()
