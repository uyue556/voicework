"""工作台存储层单测：SQLite CRUD / 状态流转 / 事件 / 批注 / 并发写。"""
from __future__ import annotations

import threading

from voicework.workbench import models as M
from voicework.workbench.store import WorkbenchStore


def test_workspace_task_run_events_annotations(tmp_path):
    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path / "repo"), default_agent="claude")
        assert ws.id and st.get_workspace(ws.id).name == "demo"
        t = st.create_task(ws.id, "标题", "prompt", "claude")
        assert t.status == M.QUEUED
        assert [x.id for x in st.queued_tasks()] == [t.id]
        t2 = st.update_task(t.id, status=M.RUNNING)
        assert t2.status == M.RUNNING and t2.updated_at >= t.updated_at

        run = st.add_run(t.id, "claude", session_id="")
        st.update_run(run.id, status=M.DONE, exit_code=0, session_id="s1", ended_at=1.0)
        lr = st.latest_run(t.id)
        assert lr is not None and lr.session_id == "s1" and lr.status == M.DONE and lr.exit_code == 0

        e1 = st.append_event(t.id, M.EV_USER_TEXT, {"text": "hi"})
        e2 = st.append_event(t.id, M.EV_ASSISTANT_DELTA, {"delta": "ok"})
        assert [e.id for e in st.list_events(t.id)] == [e1.id, e2.id]
        assert [e.kind for e in st.list_events(t.id, after_id=e1.id)] == [M.EV_ASSISTANT_DELTA]

        a = st.add_annotation(t.id, "a.py", 12, "改成 x")
        assert [x.note for x in st.list_annotations(t.id)] == ["改成 x"]
        assert st.delete_annotation(a.id) is True
        assert st.list_annotations(t.id) == []

        st.set_meta("last_workspace_id", ws.id)
        assert st.get_meta("last_workspace_id") == ws.id
    finally:
        st.close()


def test_workspace_default_model_and_task_model(tmp_path):
    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path), default_agent="opencode", default_model="ds/deepseek-flash")
        assert st.get_workspace(ws.id).default_model == "ds/deepseek-flash"
        assert st.update_workspace(ws.id, default_model="ds/deepseek-flash#high").default_model == "ds/deepseek-flash#high"
        t = st.create_task(ws.id, "t", "p", "opencode", model="ds/deepseek-flash#low")
        assert st.get_task(t.id).model == "ds/deepseek-flash#low"
        assert st.update_task(t.id, model="sonnet").model == "sonnet"
    finally:
        st.close()


def test_migrate_old_schema_adds_model_columns(tmp_path):
    import sqlite3

    db = tmp_path / "old.db"
    con = sqlite3.connect(str(db))
    con.executescript(
        """
        CREATE TABLE workspaces (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, repo_path TEXT NOT NULL,
            default_agent TEXT NOT NULL DEFAULT 'opencode', branch_base TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL
        );
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, title TEXT NOT NULL, prompt TEXT NOT NULL,
            agent_key TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued', worktree_id TEXT NOT NULL DEFAULT '',
            parent_id TEXT NOT NULL DEFAULT '', priority INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL, updated_at REAL NOT NULL
        );
        INSERT INTO workspaces(id, name, repo_path, default_agent, branch_base, created_at)
            VALUES('w1', 'old', 'C:/old', 'opencode', '', 1.0);
        INSERT INTO tasks(id, workspace_id, title, prompt, agent_key, status, created_at, updated_at)
            VALUES('t1', 'w1', 'old task', 'p', 'opencode', 'done', 1.0, 1.0);
        """
    )
    con.commit()
    con.close()
    st = WorkbenchStore(db)
    try:
        ws = st.get_workspace("w1")
        t = st.get_task("t1")
        assert ws is not None and ws.default_model == ""
        assert t is not None and t.model == "" and t.title == "old task"
        st.update_workspace("w1", default_model="ds/deepseek-flash")
        st.update_task("t1", model="sonnet")
        assert st.get_workspace("w1").default_model == "ds/deepseek-flash"
        assert st.get_task("t1").model == "sonnet"
    finally:
        st.close()


def test_task_tree_and_delete_tasks_cascade(tmp_path):
    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        parent = st.create_task(ws.id, "p", "p", "opencode")
        c1 = st.create_task(ws.id, "c1", "p", "opencode", parent_id=parent.id)
        c2 = st.create_task(ws.id, "c2", "p", "opencode", parent_id=c1.id)
        other = st.create_task(ws.id, "other", "p", "opencode")
        for t in (parent, c1, c2, other):
            st.add_run(t.id, "opencode")
            st.append_event(t.id, M.EV_LOG, {"text": "x"})
            st.add_annotation(t.id, "a.py", 1, "n")
        st.add_worktree(ws.id, parent.id, str(tmp_path / "wt"), "voicework/x", "main")

        tree = st.task_tree(parent.id)
        assert {t.id for t in tree} == {parent.id, c1.id, c2.id}
        ids = [t.id for t in tree]
        assert st.delete_tasks(ids) == 3
        for tid in ids:
            assert st.get_task(tid) is None
            assert st.list_events(tid) == []
            assert st.list_runs(tid) == []
            assert st.list_annotations(tid) == []
        assert st.list_worktrees() == []
        # 无关任务不受影响
        assert st.get_task(other.id) is not None
        assert st.list_events(other.id) and st.latest_run(other.id) is not None and st.list_annotations(other.id)
        assert st.delete_task("no-such") is False
        assert st.task_tree("no-such") == []
        assert st.delete_tasks([]) == 0
    finally:
        st.close()


def test_delete_events_from_and_trim_runs(tmp_path):
    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        t = st.create_task(ws.id, "t", "p", "opencode")
        other = st.create_task(ws.id, "o", "p", "opencode")
        e1 = st.append_event(t.id, M.EV_USER_TEXT, {"text": "p1"})
        e2 = st.append_event(t.id, M.EV_ASSISTANT_DELTA, {"delta": "d1"})
        st.append_event(t.id, M.EV_USER_TEXT, {"text": "p2"})
        st.append_event(t.id, M.EV_DONE, {"status": "done"})
        o1 = st.append_event(other.id, M.EV_USER_TEXT, {"text": "other"})
        # 从 e2 起全部删除，只保留更早事件；其它任务不受影响
        assert st.delete_events_from(t.id, e2.id) == 3
        assert [e.id for e in st.list_events(t.id)] == [e1.id]
        assert [e.id for e in st.list_events(other.id)] == [o1.id]
        assert st.delete_events_from(t.id, 999999) == 0

        for i in range(4):
            r = st.add_run(t.id, "opencode", session_id=f"s{i}")
            st.update_run(r.id, status=M.DONE, exit_code=0, session_id=f"s{i}")
        assert len(st.list_runs(t.id)) == 4
        # 只保留最早 2 条 run，并清空其 session_id（避免复用被回撤轮的会话）
        assert st.trim_runs(t.id, 2) == 2
        runs = st.list_runs(t.id)
        assert len(runs) == 2
        assert all(r.session_id == "" and r.status == M.DONE for r in runs)
        # keep=0 删除全部 run
        assert st.trim_runs(t.id, 0) == 2
        assert st.list_runs(t.id) == []
    finally:
        st.close()


def test_children_and_concurrent_event_appends(tmp_path):
    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        parent = st.create_task(ws.id, "p", "p", "opencode")
        children = [st.create_task(ws.id, f"c{i}", f"p{i}", "opencode", parent_id=parent.id) for i in range(3)]
        assert len(st.list_tasks(ws.id, parent_id=parent.id)) == 3

        def work(tid: str) -> None:
            for i in range(10):
                st.append_event(tid, M.EV_LOG, {"text": str(i)})

        threads = [threading.Thread(target=work, args=(c.id,)) for c in children]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        for c in children:
            assert len(st.list_events(c.id)) == 10
    finally:
        st.close()
