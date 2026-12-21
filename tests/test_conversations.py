"""会话元数据、搜索/重命名/删除与运行时按会话切换测试。"""
from __future__ import annotations

from voicework.agent.events import EventBus
from voicework.agent.runtime import AgentRuntime
from voicework.history import HistoryEntry, HistoryStore, new_entry
from voicework.settings import Settings


def _seed(path):
    store = HistoryStore(path)
    rows = [
        HistoryEntry(ts=10.0, user="你好，我叫小明", assistant="记住啦", thread_id="ta"),
        HistoryEntry(ts=11.0, user="我叫什么？", assistant="你叫小明", thread_id="ta"),
        HistoryEntry(ts=20.0, user="帮我整理桌面文件", assistant="已整理", thread_id="tb",
                     tools=[{"text": "ls", "ok": True}]),
        HistoryEntry(ts=30.0, user="查一下 Python 教程", assistant="好的", thread_id="tc", session_id="ses_tc"),
    ]
    for e in rows:
        assert store.append(e)
    return store


def test_conversations_auto_metadata_and_persist(tmp_path):
    path = tmp_path / "history.jsonl"
    store = _seed(path)
    convs = store.conversations()
    # 按 updated_at 倒序：tc(30) > tb(20) > ta(11)
    assert [c.id for c in convs] == ["tc", "tb", "ta"]
    ta = convs[2]
    assert ta.title == "你好，我叫小明"
    assert ta.count == 2
    assert ta.created_at == 10.0 and ta.updated_at == 11.0
    # 新实例从磁盘读取仍一致
    again = HistoryStore(path).conversations()
    assert [c.id for c in again] == ["tc", "tb", "ta"]
    assert again[1].title == "帮我整理桌面文件"
    assert (tmp_path / "conversations.json").exists()


def test_title_truncated_and_whitespace(tmp_path):
    store = HistoryStore(tmp_path / "history.jsonl")
    long_text = "  这是一条   非常长的用户消息用于验证会话标题截断与空白折叠功能是否正常工作  "
    store.append(HistoryEntry(ts=1.0, user=long_text, assistant="ok", thread_id="t1"))
    conv = store.conversations()[0]
    assert conv.title.endswith("…")
    assert len(conv.title) <= 25
    assert "  " not in conv.title


def test_messages_and_search(tmp_path):
    store = _seed(tmp_path / "history.jsonl")
    msgs = store.messages("ta")
    assert [m.user for m in msgs] == ["你好，我叫小明", "我叫什么？"]
    assert store.messages("missing") == []
    # 按消息正文搜索
    assert [c.id for c in store.conversations("小明")] == ["ta"]
    # 按标题搜索
    assert [c.id for c in store.conversations("桌面")] == ["tb"]
    # 大小写不敏感
    assert [c.id for c in store.conversations("PYTHON")] == ["tc"]
    assert store.conversations("不存在的关键词") == []
    # 工具描述不参与搜索
    assert store.conversations("ls") == []


def test_rename_and_delete(tmp_path):
    path = tmp_path / "history.jsonl"
    store = _seed(path)
    assert store.rename_conversation("tb", "整理桌面") is True
    convs = store.conversations()
    assert next(c for c in convs if c.id == "tb").title == "整理桌面"
    # 重命名不改动消息内容与其它会话
    assert len(store.messages("tb")) == 1
    assert store.rename_conversation("missing", "x") is False
    assert [c.id for c in HistoryStore(path).conversations()] == ["tc", "tb", "ta"]

    assert store.delete_conversation("tb") is True
    convs = store.conversations()
    assert [c.id for c in convs] == ["tc", "ta"]
    assert store.messages("tb") == []
    assert len(store.messages("ta")) == 2 and len(store.messages("tc")) == 1
    # 从磁盘重读也保持删除
    fresh = HistoryStore(path)
    assert [c.id for c in fresh.conversations()] == ["tc", "ta"]
    assert fresh.delete_conversation("tb") is False
    # 删除重命名过的会话元数据也清理
    store.rename_conversation("ta", "聊天")
    store.delete_conversation("ta")
    assert "ta" not in {c.id for c in HistoryStore(path).conversations()}


def test_legacy_entries_grouped(tmp_path):
    store = HistoryStore(tmp_path / "history.jsonl")
    store.append(HistoryEntry(ts=1.0, user="旧闲聊1", assistant="a"))
    store.append(HistoryEntry(ts=2.0, user="旧闲聊2", assistant="b"))
    store.append(HistoryEntry(ts=3.0, user="旧任务", assistant="c", session_id="ses_1"))
    ids = [c.id for c in store.conversations()]
    assert "legacy" in ids
    assert "session:ses_1" in ids
    legacy = next(c for c in store.conversations() if c.id == "legacy")
    assert legacy.count == 2


class _FakeSessions:
    def __init__(self):
        self.resumed = []
        self.forgot = 0

    def resume(self, sid):
        self.resumed.append(sid)

    def forget(self):
        self.forgot += 1


def test_runtime_switch_conversation_and_session_sync(tmp_path):
    path = tmp_path / "history.jsonl"
    store = _seed(path)
    rt = AgentRuntime(Settings({"tts": {"enabled": False}}), EventBus())
    rt._history = store
    fake = _FakeSessions()
    rt._opencode_sessions = fake

    res = rt.switch_conversation("tc")
    assert res["ok"] is True and res["session_id"] == "ses_tc"
    assert rt._thread_id == "tc"
    assert rt._resume_session_id == "ses_tc"
    assert fake.resumed == ["ses_tc"]
    assert rt._chat_history == [
        {"role": "user", "content": "查一下 Python 教程"},
        {"role": "assistant", "content": "好的"},
    ]
    assert rt.switch_conversation("missing")["ok"] is False

    # 切到无 opencode 会话的会话：应 forget 旧会话
    res2 = rt.switch_conversation("ta")
    assert res2["ok"] and res2["session_id"] == ""
    assert rt._resume_session_id == ""
    assert fake.forgot >= 1
    assert len(rt._chat_history) == 4

    # 新对话清空上下文
    rt.start_new_conversation()
    assert rt._chat_history == []
    assert rt._thread_id and rt._thread_id not in ("ta", "tb", "tc")
    assert fake.forgot >= 2


def test_record_round_uses_round_thread(tmp_path):
    store = HistoryStore(tmp_path / "history.jsonl")
    rt = AgentRuntime(Settings({"tts": {"enabled": False}}), EventBus())
    rt._history = store
    rt._reset_round("第一句")
    old_tid = rt._round_thread_id
    assert old_tid
    # 模拟中途切换会话
    rt._thread_id = "switched_thread"
    rt._cur_assistant = ["回答"]
    rt._record_round("第一句")
    entries = store.load()
    assert entries[-1].thread_id == old_tid
    assert entries[-1].assistant == "回答"
