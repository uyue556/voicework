"""通知中心单测：事件归并、去重、未读、静音。"""
from __future__ import annotations

from voicework.notifications import NotificationCenter, LEVEL_DONE, LEVEL_FAILED, LEVEL_NEEDS_INPUT
from voicework.workbench import models as M
from voicework.workbench.store import WorkbenchStore


def _center(tmp_path):
    st = WorkbenchStore(tmp_path / "wb.db")
    ws = st.add_workspace("demo", str(tmp_path))
    task = st.create_task(ws.id, "修复登录", "p", "opencode")
    return st, ws, task, NotificationCenter(st)


def test_event_mapping_and_unread(tmp_path):
    st, ws, task, nc = _center(tmp_path)
    try:
        rec = nc.handle_event(task.id, M.EV_CONFIRM, {"message": "需要批准 Bash"})
        assert rec and rec["level"] == LEVEL_NEEDS_INPUT and rec["title"] == "修复登录"
        # 紧随其后的 state=needs_input 不重复
        assert nc.handle_event(task.id, M.EV_STATE, {"state": M.NEEDS_INPUT}) is None
        assert nc.unread_count() == 1
        assert nc.handle_event(task.id, M.EV_DONE, {"status": M.DONE})["level"] == LEVEL_DONE
        assert nc.handle_event(task.id, M.EV_DONE, {"status": M.FAILED, "error": "boom"})["level"] == LEVEL_FAILED
        assert nc.unread_count() == 3
        # 已完成后收到 hook done 不重复堆积
        assert nc.handle_event(task.id, M.EV_HOOK_STATUS, {"state": "done"}) is None
        # 取消不通知
        assert nc.handle_event(task.id, M.EV_DONE, {"status": M.CANCELLED}) is None
        nc.mark_read(task_id=task.id)
        assert nc.unread_count() == 0
        assert len(nc.list()) == 3
    finally:
        st.close()


def test_mute_workspace(tmp_path):
    st, ws, task, nc = _center(tmp_path)
    try:
        seen = []
        nc._on_notify = seen.append
        nc.set_muted(ws.id, True)
        assert nc.is_muted(ws.id) is True
        rec = nc.handle_event(task.id, M.EV_DONE, {"status": M.DONE})
        assert rec["muted"] is True and seen and seen[0]["muted"] is True
        nc.set_muted(ws.id, False)
        assert nc.is_muted(ws.id) is False
        rec2 = nc.handle_event(task.id, M.EV_DONE, {"status": M.FAILED, "error": "x"})
        assert rec2["level"] == LEVEL_FAILED and rec2["muted"] is False
    finally:
        st.close()
