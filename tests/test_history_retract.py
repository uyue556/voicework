"""历史回撤（HistoryStore.truncate_from）单测：截断中间/末尾、保留其它线程、标题与元数据。"""
from __future__ import annotations

from voicework.history import HistoryEntry, HistoryStore


def _seed(path):
    store = HistoryStore(path)
    rows = [
        HistoryEntry(ts=10.0, user="开场白", assistant="开场答", thread_id="ta"),
        HistoryEntry(ts=11.0, user="第二问", assistant="第二答", thread_id="ta", session_id="s1"),
        HistoryEntry(ts=12.0, user="第三问", assistant="第三答", thread_id="ta", session_id="s2"),
        HistoryEntry(ts=20.0, user="别处消息", assistant="别处回答", thread_id="tb"),
        HistoryEntry(ts=30.0, user="第四问", assistant="第四答", thread_id="ta"),
    ]
    for e in rows:
        assert store.append(e)
    return store


def test_truncate_from_middle_keeps_earlier_and_other_threads(tmp_path):
    path = tmp_path / "history.jsonl"
    store = _seed(path)
    # 混入一行坏数据，截断后应原样保留
    with path.open("a", encoding="utf-8") as f:
        f.write("not json\n")

    removed = store.truncate_from("ta", 12.0)
    assert [(e.ts, e.user) for e in removed] == [(12.0, "第三问"), (30.0, "第四问")]
    assert [e.user for e in store.messages("ta")] == ["开场白", "第二问"]
    assert [e.user for e in store.messages("tb")] == ["别处消息"]
    assert "not json" in path.read_text(encoding="utf-8")
    # 元数据同步：计数与更新时间回退
    convs = {c.id: c for c in store.conversations()}
    assert convs["ta"].count == 2 and convs["ta"].updated_at == 11.0
    assert convs["ta"].created_at == 10.0
    assert convs["tb"].count == 1

    # 截断最后一轮
    removed2 = store.truncate_from("ta", 11.0)
    assert [e.user for e in removed2] == ["第二问"]
    assert [e.user for e in store.messages("ta")] == ["开场白"]


def test_truncate_from_all_removes_conversation_meta(tmp_path):
    path = tmp_path / "history.jsonl"
    store = _seed(path)
    removed = store.truncate_from("ta", 10.0)
    assert len(removed) == 4
    assert store.messages("ta") == []
    assert [c.id for c in store.conversations()] == ["tb"]
    assert [e.thread_key() for e in store.load()] == ["tb"]
    # 会话已删空后再次截断返回空
    assert store.truncate_from("ta", 10.0) == []


def test_truncate_from_missing_or_invalid(tmp_path):
    store = _seed(tmp_path / "history.jsonl")
    assert store.truncate_from("ta", 999.0) == []
    assert store.truncate_from("missing", 10.0) == []
    assert store.truncate_from("", 10.0) == []
    assert len(store.messages("ta")) == 4


def test_truncate_from_keeps_manual_title_and_updates_auto_title(tmp_path):
    store = _seed(tmp_path / "history.jsonl")
    assert store.rename_conversation("ta", "手动标题") is True
    store.truncate_from("ta", 30.0)
    conv = next(c for c in store.conversations() if c.id == "ta")
    assert conv.title == "手动标题"
    assert conv.updated_at == 12.0

    auto = HistoryStore(tmp_path / "auto.jsonl")
    auto.append(HistoryEntry(ts=1.0, user="第一句默认标题", assistant="a", thread_id="t1"))
    auto.append(HistoryEntry(ts=2.0, user="第二句", assistant="b", thread_id="t1"))
    auto.truncate_from("t1", 2.0)
    conv2 = next(c for c in auto.conversations() if c.id == "t1")
    assert conv2.title == "第一句默认标题"
    assert conv2.updated_at == 1.0 and conv2.count == 1
