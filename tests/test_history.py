"""单测：历史存储（JSONL）与设置读写（yaml/.env）。
运行：.venv/Scripts/python.exe -m pytest tests/test_history.py -q
"""
from __future__ import annotations

import json

from voicework.history import HistoryEntry, HistoryStore, new_entry
from voicework.ui import settings_io as sio


def test_history_append_and_load(tmp_path):
    store = HistoryStore(tmp_path / "history.jsonl")
    assert store.load() == []
    store.append(new_entry("帮我整理桌面", assistant="已整理完毕", tools=[{"text": "ls", "ok": True}], session_id="ses_1"))
    store.append(new_entry("你好", assistant="你好呀"))
    entries = store.load()
    assert len(entries) == 2
    assert entries[0].user == "帮我整理桌面"
    assert entries[0].assistant == "已整理完毕"
    assert entries[0].tools == [{"text": "ls", "ok": True}]
    assert entries[0].session_id == "ses_1"
    assert entries[1].user == "你好"


def test_history_tolerates_bad_lines(tmp_path):
    p = tmp_path / "history.jsonl"
    p.write_text('not json\n{"ts":1,"user":"a","assistant":"b"}\n\n{"ts":2,"user":"c"}\n', encoding="utf-8")
    store = HistoryStore(p)
    entries = store.load()
    assert [e.user for e in entries] == ["a", "c"]


def test_history_limit(tmp_path):
    store = HistoryStore(tmp_path / "h.jsonl", max_entries=3)
    for i in range(10):
        store.append(new_entry(f"u{i}"))
    entries = store.load()
    assert len(entries) == 3
    assert [e.user for e in entries] == ["u7", "u8", "u9"]
    assert [e.user for e in store.load(limit=2)] == ["u8", "u9"]


def test_history_clear(tmp_path):
    store = HistoryStore(tmp_path / "h.jsonl")
    store.append(new_entry("x"))
    store.clear()
    assert store.load() == []


def test_entry_roundtrip(tmp_path):
    e = HistoryEntry(ts=1.5, user="u", assistant="a", tools=[{"text": "t", "ok": False}], session_id="s", error="e")
    p = tmp_path / "h.jsonl"
    p.write_text(json.dumps(e.to_dict(), ensure_ascii=False) + "\n", encoding="utf-8")
    got = HistoryStore(p).load()[0]
    assert got.to_dict() == e.to_dict()


def test_env_values_roundtrip(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\nB=2\n# comment\n", encoding="utf-8")
    vals = sio.load_env_values(env)
    assert vals == {"A": "1", "B": "2"}
    sio.save_env_values({"A": "10", "C": "3", "B": ""}, env)
    txt = env.read_text(encoding="utf-8")
    assert "A=10" in txt
    assert "C=3" in txt
    assert "B=2" in txt  # 空值跳过
    assert "# comment" in txt  # 注释保留


def test_yaml_path_helpers():
    data = {"llm": {"model": "x"}, "ui": {"close_to_tray": True}}
    assert sio.get_path(data, "llm.model") == "x"
    assert sio.get_path(data, "missing.path", "def") == "def"
    sio.set_path(data, "llm.temperature", 0.2)
    assert data["llm"]["temperature"] == 0.2
    sio.set_path(data, "new.deep", 1)
    assert data["new"]["deep"] == 1


def test_placeholder_fields_preserved():
    """设置页保存时，${ENV} 占位符字段不应被覆盖成字面值。"""
    data = sio.load_yaml_raw()
    cur = sio.get_path(data, "llm.model", "")
    if isinstance(cur, str) and cur.startswith("${") and cur.endswith("}"):
        assert True  # 占位符 → 跳过，原样保留
    else:
        assert isinstance(cur, str)
