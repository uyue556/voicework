"""opencode 消息回填单测：去重幂等、工具映射、活动态/非 opencode 跳过、客户端翻页。"""
from __future__ import annotations

import asyncio

from voicework.opencode.client import OpencodeClient
from voicework.workbench import models as M
from voicework.workbench import opencode_sync as sync
from voicework.workbench.store import WorkbenchStore


def _seed(tmp_path, *, agent="opencode", status=M.DONE, session_id="ses_test"):
    st = WorkbenchStore(tmp_path / "wb.db")
    ws = st.add_workspace("demo", str(tmp_path / "repo"), default_agent="opencode")
    task = st.create_task(ws.id, "你好", "你好", agent)
    st.update_task(task.id, status=status)
    if session_id:
        st.add_run(task.id, agent, session_id=session_id)
    return st, task


def _live_first_turn(st, task_id):
    """模拟工作台实时采集到的第一轮事件（无 source 标记）。"""
    st.append_event(task_id, M.EV_USER_TEXT, {"text": "你好"})
    st.append_event(task_id, M.EV_ASSISTANT_DELTA, {"delta": "你好！有什么可以帮你的吗？"})
    st.append_event(task_id, M.EV_DONE, {"status": "done"})


def _messages_with_second_turn():
    return [
        {"id": "m0", "type": "model-switched", "time": {"created": 1}},
        {"id": "m1", "type": "user", "text": "你好", "time": {"created": 2}},
        {"id": "m2", "type": "assistant", "time": {"created": 3, "completed": 4},
         "content": [{"type": "reasoning", "text": "思考"}, {"type": "text", "text": "你好！有什么可以帮你的吗？"}]},
        {"id": "m3", "type": "idle", "outcome": "succeeded", "time": {"created": 5}},
        {"id": "m4", "type": "user", "text": "在吗？", "time": {"created": 6}},
        {"id": "m5", "type": "assistant", "time": {"created": 7, "completed": 8},
         "content": [{"type": "text", "text": "在的，请说。"}]},
        {"id": "m6", "type": "idle", "outcome": "succeeded", "time": {"created": 9}},
    ]


def test_merge_backfills_later_turns_without_duplicating_live_turn(tmp_path):
    st, task = _seed(tmp_path)
    try:
        _live_first_turn(st, task.id)
        n = sync.merge_messages_into_task(st, task.id, _messages_with_second_turn())
        assert n == 2  # 只补第二轮的 user + assistant，第一轮已由实时事件记录

        events = st.list_events(task.id)
        users = [e.payload["text"] for e in events if e.kind == M.EV_USER_TEXT]
        deltas = [e.payload["delta"] for e in events if e.kind == M.EV_ASSISTANT_DELTA]
        assert users == ["你好", "在吗？"]
        assert deltas == ["你好！有什么可以帮你的吗？", "在的，请说。"]
        extra = [e for e in events if e.payload.get("source") == sync.SYNC_SOURCE]
        assert len(extra) == 2 and all(e.payload.get("backfill") for e in extra)

        # 幂等：再次回填不追加
        assert sync.merge_messages_into_task(st, task.id, _messages_with_second_turn()) == 0
        assert len(st.list_events(task.id)) == len(events)
    finally:
        st.close()


def test_merge_maps_tools_and_dedupes_live_tool_ids(tmp_path):
    st, task = _seed(tmp_path)
    try:
        st.append_event(task.id, M.EV_USER_TEXT, {"text": "查一下目录"})
        st.append_event(task.id, M.EV_TOOL_CALL, {"id": "call-live", "text": "read C:\\"})
        st.append_event(task.id, M.EV_TOOL_RESULT, {"id": "call-live", "text": "read C:\\", "ok": True})
        st.append_event(task.id, M.EV_ASSISTANT_DELTA, {"delta": "目录如下"})
        msgs = [
            {"id": "u1", "type": "user", "text": "查一下目录", "time": {"created": 1}},
            {"id": "a1", "type": "assistant", "time": {"created": 2, "completed": 3}, "content": [
                {"type": "tool", "id": "call-live", "name": "read",
                 "state": {"status": "completed", "input": {"path": "C:\\"}}},
                {"type": "tool", "id": "call-new-ok", "name": "bash",
                 "state": {"status": "completed", "input": {"command": "ls -la"}}},
                {"type": "tool", "id": "call-new-err", "name": "read",
                 "state": {"status": "error", "input": {"path": "C:\\nope"}}},
                {"type": "tool", "id": "call-running", "name": "bash",
                 "state": {"status": "running", "input": {"command": "sleep 1"}}},
                {"type": "text", "text": "目录如下"},
            ]},
        ]
        n = sync.merge_messages_into_task(st, task.id, msgs)
        events = st.list_events(task.id)
        calls = [(e.payload.get("id"), e.payload.get("text")) for e in events if e.kind == M.EV_TOOL_CALL]
        results = [(e.payload.get("id"), bool(e.payload.get("ok"))) for e in events if e.kind == M.EV_TOOL_RESULT]
        # call-live 实时已记录不重复；running 只记调用不记结果
        assert [c[0] for c in calls] == ["call-live", "call-new-ok", "call-new-err", "call-running"]
        assert "bash ls -la" in dict(calls)["call-new-ok"]
        assert results == [("call-live", True), ("call-new-ok", True), ("call-new-err", False)]
        # 文本与实时 assistant_delta 相同 → 不重复
        assert [e.payload["delta"] for e in events if e.kind == M.EV_ASSISTANT_DELTA] == ["目录如下"]
        assert n == 5  # 2 个新 tool_call + 2 个 tool_result（running 无 result）+? 文本被去重
        # 再跑一次：全部按 backfill_key 幂等跳过
        assert sync.merge_messages_into_task(st, task.id, msgs) == 0
    finally:
        st.close()


def test_merge_skips_incomplete_assistant_message(tmp_path):
    st, task = _seed(tmp_path)
    try:
        msgs = [{"id": "a1", "type": "assistant", "time": {"created": 1}, "content": [{"type": "text", "text": "半截"}]}]
        assert sync.merge_messages_into_task(st, task.id, msgs) == 0
    finally:
        st.close()


def test_sync_task_messages_guards_and_fake_client(tmp_path):
    class FakeClient:
        def __init__(self, msgs):
            self.msgs = msgs
            self.calls = []

        async def list_messages(self, sid):
            self.calls.append(sid)
            return self.msgs

    class ErrClient:
        async def list_messages(self, sid):
            raise RuntimeError("offline")

    # 活动态：不拉取
    st, task = _seed(tmp_path / "a", status=M.RUNNING)
    try:
        fc = FakeClient(_messages_with_second_turn())
        res = sync.sync_task_messages(st, task.id, client=fc)
        assert res["ok"] is True and res["appended"] == 0 and fc.calls == []
    finally:
        st.close()

    # 非 opencode Agent：不拉取
    st, task = _seed(tmp_path / "b", agent="claude", session_id="")
    try:
        fc = FakeClient(_messages_with_second_turn())
        assert sync.sync_task_messages(st, task.id, client=fc)["appended"] == 0 and fc.calls == []
    finally:
        st.close()

    # 已完成任务：用 session_id 拉取并回填
    st, task = _seed(tmp_path / "c")
    try:
        _live_first_turn(st, task.id)
        fc = FakeClient(_messages_with_second_turn())
        res = sync.sync_task_messages(st, task.id, client=fc)
        assert res["ok"] is True and res["appended"] == 2 and fc.calls == ["ses_test"]
        # 拉取失败：返回错误但不抛异常
        res2 = sync.sync_task_messages(st, task.id, client=ErrClient())
        assert res2["ok"] is False and res2["appended"] == 0 and "offline" in res2["error"]
    finally:
        st.close()


def test_client_list_messages_paginates_with_cursor():
    c = OpencodeClient(base_url="http://127.0.0.1:1", password="x", timeout_s=1)
    seen_paths = []

    async def fake_request(method, path, payload=None):
        seen_paths.append((method, path))
        if "cursor=" not in path:
            return {"data": [{"id": "m1"}], "cursor": {"next": "cur-1", "previous": None}}
        return {"data": [{"id": "m2"}], "cursor": {"next": None, "previous": "x"}}

    c._request_json = fake_request  # type: ignore[method-assign]
    msgs = asyncio.run(c.list_messages("ses_x", limit=10, order="asc"))
    assert [m["id"] for m in msgs] == ["m1", "m2"]
    assert "order=asc" in seen_paths[0][1] and "limit=10" in seen_paths[0][1]
    assert "cursor=cur-1" in seen_paths[1][1] and "order=" not in seen_paths[1][1]
    assert all(m[0] == "GET" for m in seen_paths)
