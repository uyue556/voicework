"""编排调度器单测：并发上限 / 权限流转 / 取消 / 重试 / 追问 / 拆分 / worktree。"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import time

import pytest

from voicework.workbench import git_ops
from voicework.workbench import models as M
from voicework.workbench.backends import BackendRunResult
from voicework.workbench.orchestrator import WorkbenchOrchestrator
from voicework.workbench.store import WorkbenchStore


class FakeBackend:
    def __init__(self, counts: dict | None = None, name: str = "fake"):
        self.name = name
        self.counts = counts
        self.calls: list[dict] = []
        self.perms: list[tuple[str, str]] = []
        self._perm_event: asyncio.Event | None = None

    async def start(self, prompt, cwd, *, session_id="", model="", on_event=None):
        if self.counts is not None:
            self.counts["active"] += 1
            self.counts["max"] = max(self.counts["max"], self.counts["active"])
        try:
            self.calls.append({"prompt": prompt, "cwd": cwd, "session_id": session_id, "model": model})
            on_event("assistant_delta", {"delta": f"echo:{prompt}"})
            if "slow" in prompt:
                await asyncio.sleep(0.18)
            if "confirm" in prompt:
                self._perm_event = asyncio.Event()
                on_event("confirm", {"id": "p1", "message": "允许写文件？"})
                await asyncio.wait_for(self._perm_event.wait(), timeout=5.0)
                on_event("assistant_delta", {"delta": "allowed"})
        finally:
            if self.counts is not None:
                self.counts["active"] -= 1
        return BackendRunResult("done", exit_code=0, session_id=session_id or "sess-1")

    async def answer_permission(self, request_id, decision="once"):
        self.perms.append((request_id, decision))
        if self._perm_event is not None:
            self._perm_event.set()

    async def cancel(self):
        if self._perm_event is not None:
            self._perm_event.set()

    async def close(self):
        return None


class SlowBackend:
    def __init__(self):
        self.started = False
        self.cancelled = False
        self._ev: asyncio.Event | None = None

    async def start(self, prompt, cwd, *, session_id="", model="", on_event=None):
        self.started = True
        on_event("assistant_delta", {"delta": "working"})
        self._ev = asyncio.Event()
        await self._ev.wait()
        return BackendRunResult("cancelled" if self.cancelled else "done")

    async def answer_permission(self, request_id, decision="once"):
        return None

    async def cancel(self):
        self.cancelled = True
        if self._ev is not None:
            self._ev.set()

    async def close(self):
        return None


def _make(tmp_path, factory, max_parallel=2, worktree_root=""):
    st = WorkbenchStore(tmp_path / "wb.db")
    settings = {
        "workbench": {
            "max_parallel": max_parallel, "auto_create_worktree": False, "worktree_root": worktree_root,
        }
    }
    received: list[tuple[str, str, dict]] = []
    orch = WorkbenchOrchestrator(
        st, settings, on_event=lambda tid, k, p: received.append((tid, k, p)), backend_factory=factory
    )
    return st, orch, received


def test_parallel_limit_events_and_runs(tmp_path):
    made: list[FakeBackend] = []
    counts = {"active": 0, "max": 0}

    def factory(key, settings):
        b = FakeBackend(counts=counts, name=key)
        made.append(b)
        return b

    st, orch, received = _make(tmp_path, factory, max_parallel=2)
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        tasks = [orch.create_task(ws.id, f"t{i}", f"slow-{i}", "opencode") for i in range(3)]
        for t in tasks:
            got = orch.wait_for(t.id, (M.DONE, M.FAILED), timeout=8)
            assert got is not None and got.status == M.DONE
        assert counts["max"] == 2, f"并发上限应为 2，实际 {counts['max']}"
        assert len(made) == 3
        kinds = [e.kind for e in st.list_events(tasks[0].id)]
        assert M.EV_USER_TEXT in kinds and M.EV_ASSISTANT_DELTA in kinds and M.EV_DONE in kinds
        run = st.latest_run(tasks[0].id)
        assert run is not None and run.status == M.DONE and run.session_id == "sess-1"
        assert any(k == M.EV_DONE and p.get("status") == M.DONE for _, k, p in received)
    finally:
        orch.stop()
        st.close()


def test_permission_flow(tmp_path):
    made: list[FakeBackend] = []

    def factory(key, settings):
        b = FakeBackend(name=key)
        made.append(b)
        return b

    st, orch, _ = _make(tmp_path, factory)
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        task = orch.create_task(ws.id, "需要确认", "confirm now", "opencode")
        got = orch.wait_for(task.id, (M.NEEDS_INPUT, M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.NEEDS_INPUT
        events = st.list_events(task.id)
        confirms = [e for e in events if e.kind == M.EV_CONFIRM]
        assert confirms and confirms[0].payload.get("id") == "p1"

        orch.answer_permission(task.id, "p1", "once")
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE
        assert made[0].perms == [("p1", "once")]
        later = [e for e in st.list_events(task.id) if e.kind == M.EV_CONFIRM_RESULT]
        assert later and later[-1].payload.get("decision") == "once"
    finally:
        orch.stop()
        st.close()


def test_cancel_running_and_queued(tmp_path):
    slow: list[SlowBackend] = []

    def factory(key, settings):
        b = SlowBackend()
        slow.append(b)
        return b

    st, orch, _ = _make(tmp_path, factory, max_parallel=1)
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        t1 = orch.create_task(ws.id, "长任务", "long-running", "opencode")
        got = orch.wait_for(t1.id, (M.RUNNING, M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.RUNNING
        t2 = orch.create_task(ws.id, "排队任务", "queued-task", "opencode")
        assert st.get_task(t2.id).status == M.QUEUED

        # 取消排队任务
        orch.cancel_task(t2.id)
        got2 = orch.wait_for(t2.id, (M.CANCELLED,), timeout=3)
        assert got2 is not None and got2.status == M.CANCELLED

        # 取消运行中任务
        orch.cancel_task(t1.id)
        got1 = orch.wait_for(t1.id, (M.CANCELLED, M.DONE, M.FAILED), timeout=5)
        assert got1 is not None and got1.status == M.CANCELLED
        assert slow and slow[0].cancelled is True
        import time

        done_evs = []
        deadline = time.time() + 2.0
        while time.time() < deadline:
            done_evs = [e for e in st.list_events(t1.id) if e.kind == M.EV_DONE]
            if done_evs:
                break
            time.sleep(0.02)
        assert done_evs and done_evs[-1].payload.get("status") == M.CANCELLED
    finally:
        orch.stop()
        st.close()


def test_delete_queued_task_not_executed(tmp_path):
    slow: list[SlowBackend] = []

    def factory(key, settings):
        b = SlowBackend()
        slow.append(b)
        return b

    st, orch, _ = _make(tmp_path, factory, max_parallel=1)
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        t1 = orch.create_task(ws.id, "长任务", "long-running", "opencode")
        got = orch.wait_for(t1.id, (M.RUNNING, M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.RUNNING
        t2 = orch.create_task(ws.id, "排队任务", "queued-task", "opencode")
        assert st.get_task(t2.id).status == M.QUEUED
        res = orch.delete_task(t2.id)
        assert res["ok"] is True and t2.id in res["deleted_ids"]
        assert st.get_task(t2.id) is None and st.list_events(t2.id) == []
        assert len(slow) == 1  # 排队任务从未创建后端
        orch.cancel_task(t1.id)
        orch.wait_for(t1.id, (M.CANCELLED, M.DONE, M.FAILED), timeout=5)
    finally:
        orch.stop()
        st.close()


def test_delete_running_task_cancels_and_no_resurrection(tmp_path):
    slow: list[SlowBackend] = []
    received: list[tuple[str, str, dict]] = []

    def factory(key, settings):
        b = SlowBackend()
        slow.append(b)
        return b

    st = WorkbenchStore(tmp_path / "wb.db")
    settings = {"workbench": {"max_parallel": 2, "auto_create_worktree": False}}
    orch = WorkbenchOrchestrator(
        st, settings, on_event=lambda tid, k, p: received.append((tid, k, p)), backend_factory=factory,
    )
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        t = orch.create_task(ws.id, "长任务", "long-running", "opencode")
        got = orch.wait_for(t.id, (M.RUNNING, M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.RUNNING
        st.add_annotation(t.id, "a.py", 1, "note")
        res = orch.delete_task(t.id)
        assert res["ok"] is True and t.id in res["deleted_ids"]
        assert slow and slow[0].cancelled is True
        assert st.get_task(t.id) is None
        assert st.list_events(t.id) == [] and st.list_runs(t.id) == [] and st.list_annotations(t.id) == []
        assert any(k == M.EV_TASK_DELETED and t.id in (p or {}).get("ids", []) for _, k, p in received)
        # 再等一段：已删任务不会被收尾逻辑回写
        time.sleep(0.3)
        assert st.get_task(t.id) is None and st.list_events(t.id) == []
    finally:
        orch.stop()
        st.close()


@pytest.mark.skipif(not shutil.which("git"), reason="本机未安装 git")
def test_delete_parent_cascades_children_and_removes_worktrees(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True, text=True)

    git("init")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "Tester")
    (repo / "a.txt").write_text("base\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-m", "init")

    st = WorkbenchStore(tmp_path / "wb.db")
    settings = {
        "workbench": {
            "max_parallel": 2, "auto_create_worktree": True,
            "worktree_root": str(tmp_path / "wts"), "branch_prefix": "voicework/",
        }
    }
    orch = WorkbenchOrchestrator(st, settings, backend_factory=lambda k, s: FakeBackend(name=k))
    orch.start()
    try:
        ws = st.add_workspace("demo", str(repo))
        parent = orch.create_task(ws.id, "父任务", "parent task", "opencode")
        got = orch.wait_for(parent.id, (M.DONE, M.FAILED), timeout=8)
        assert got is not None and got.status == M.DONE
        child = orch.create_task(ws.id, "子任务", "child task", "opencode", parent_id=parent.id)
        got = orch.wait_for(child.id, (M.DONE, M.FAILED), timeout=8)
        assert got is not None and got.status == M.DONE
        unrelated = orch.create_task(ws.id, "无关任务", "other task", "opencode")
        got = orch.wait_for(unrelated.id, (M.DONE, M.FAILED), timeout=8)
        assert got is not None and got.status == M.DONE

        wt_parent = st.get_worktree_for_task(parent.id)
        wt_child = st.get_worktree_for_task(child.id)
        assert wt_parent is not None and wt_child is not None
        from pathlib import Path

        assert Path(wt_parent.path).is_dir() and Path(wt_child.path).is_dir()
        st.add_annotation(parent.id, "a.txt", 1, "note")

        res = orch.delete_task(parent.id)
        assert res["ok"] is True
        assert set(res["deleted_ids"]) == {parent.id, child.id}
        for tid in (parent.id, child.id):
            assert st.get_task(tid) is None
            assert st.list_events(tid) == [] and st.list_runs(tid) == []
            assert st.list_annotations(tid) == []
        assert not Path(wt_parent.path).exists() and not Path(wt_child.path).exists()
        # 无关任务与其 worktree 保留
        assert st.get_task(unrelated.id) is not None
        wt_other = st.get_worktree_for_task(unrelated.id)
        assert wt_other is not None and Path(wt_other.path).is_dir()
    finally:
        orch.stop()
        st.close()


@pytest.mark.skipif(not shutil.which("git"), reason="本机未安装 git")
def test_delete_task_worktree_failure_keeps_records(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True, text=True)

    git("init")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "Tester")
    (repo / "a.txt").write_text("base\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-m", "init")

    st = WorkbenchStore(tmp_path / "wb.db")
    settings = {
        "workbench": {
            "max_parallel": 1, "auto_create_worktree": True,
            "worktree_root": str(tmp_path / "wts"), "branch_prefix": "voicework/",
        }
    }
    orch = WorkbenchOrchestrator(st, settings, backend_factory=lambda k, s: FakeBackend(name=k))
    orch.start()
    try:
        ws = st.add_workspace("demo", str(repo))
        t = orch.create_task(ws.id, "任务", "task", "opencode")
        got = orch.wait_for(t.id, (M.DONE, M.FAILED), timeout=8)
        assert got is not None and got.status == M.DONE
        wt = st.get_worktree_for_task(t.id)
        assert wt is not None

        def boom(*_a, **_k):
            raise git_ops.GitError("目录被占用")

        monkeypatch.setattr(git_ops, "remove_worktree", boom)
        res = orch.delete_task(t.id)
        assert res["ok"] is False and "移除工作树失败" in res["error"]
        # 回滚：记录与工作树登记仍在
        assert st.get_task(t.id) is not None
        assert st.get_worktree_for_task(t.id) is not None
        assert any(e.kind == M.EV_DONE for e in st.list_events(t.id))
    finally:
        orch.stop()
        st.close()


def test_retry_and_follow_up(tmp_path):
    made: list[FakeBackend] = []

    def factory(key, settings):
        b = FakeBackend(name=key)
        made.append(b)
        return b

    st, orch, _ = _make(tmp_path, factory)
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        task = orch.create_task(ws.id, "t", "first", "opencode")
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE

        orch.retry_task(task.id)
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE
        runs = st.list_runs(task.id)
        assert len(runs) == 2 and all(r.status == M.DONE for r in runs)

        orch.follow_up(task.id, "补充要求")
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE
        runs = st.list_runs(task.id)
        assert len(runs) == 3
        # 第三次运行复用了上一次 opencode session
        assert made[2].calls[0]["session_id"] == "sess-1"
        assert made[2].calls[0]["prompt"] == "补充要求"
    finally:
        orch.stop()
        st.close()


def test_retract_prompt_while_running_cancels_and_truncates(tmp_path):
    slow: list[SlowBackend] = []

    def factory(key, settings):
        b = SlowBackend()
        slow.append(b)
        return b

    st, orch, _ = _make(tmp_path, factory, max_parallel=1)
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        t = orch.create_task(ws.id, "长任务", "long-running", "opencode")
        got = orch.wait_for(t.id, (M.RUNNING, M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.RUNNING
        prompts = [e for e in st.list_events(t.id) if e.kind == M.EV_USER_TEXT]
        assert len(prompts) == 1

        res = orch.retract_prompt(t.id, prompts[0].id)
        assert res["ok"] is True and res["text"] == "long-running"
        assert res["remaining_prompts"] == 0 and res["status"] == M.CANCELLED
        assert slow and slow[0].cancelled is True
        task = st.get_task(t.id)
        assert task is not None and task.status == M.CANCELLED and task.prompt == ""
        events = st.list_events(t.id)
        assert all(e.kind == M.EV_STATE for e in events)
        assert not any(e.kind in (M.EV_USER_TEXT, M.EV_ASSISTANT_DELTA, M.EV_DONE) for e in events)
        assert st.list_runs(t.id) == []
        # 取消后的收尾逻辑不会回写被回撤的事件/运行记录
        time.sleep(0.3)
        task = st.get_task(t.id)
        assert task is not None and task.status == M.CANCELLED and task.prompt == ""
        events = st.list_events(t.id)
        assert all(e.kind == M.EV_STATE for e in events)
        assert st.list_runs(t.id) == []
    finally:
        orch.stop()
        st.close()


def test_retract_prompt_after_follow_up_truncates_and_resets_session(tmp_path):
    made: list[FakeBackend] = []

    def factory(key, settings):
        b = FakeBackend(name=key)
        made.append(b)
        return b

    st, orch, _ = _make(tmp_path, factory)
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        task = orch.create_task(ws.id, "t", "first", "opencode")
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE
        orch.follow_up(task.id, "second")
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE

        events = st.list_events(task.id)
        prompts = [e for e in events if e.kind == M.EV_USER_TEXT]
        assert [p.payload["text"] for p in prompts] == ["first", "second"]
        assert len(st.list_runs(task.id)) == 2

        res = orch.retract_prompt(task.id, prompts[1].id)
        assert res["ok"] is True and res["text"] == "second"
        assert res["remaining_prompts"] == 1 and res["status"] == M.DONE
        task2 = st.get_task(task.id)
        assert task2 is not None and task2.status == M.DONE
        assert task2.prompt == "first" and task2.error == ""
        remaining_events = st.list_events(task.id)
        assert [e.payload["text"] for e in remaining_events if e.kind == M.EV_USER_TEXT] == ["first"]
        assert all(e.id < prompts[1].id for e in remaining_events)
        runs = st.list_runs(task.id)
        assert len(runs) == 1 and runs[0].status == M.DONE and runs[0].session_id == ""

        # 后续追问：使用空 session 重新建立，不复用被回撤轮的会话
        orch.follow_up(task.id, "third")
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE
        assert made[-1].calls[0]["prompt"] == "third"
        assert made[-1].calls[0]["session_id"] == ""
    finally:
        orch.stop()
        st.close()


def test_retract_first_prompt_clears_task_outputs(tmp_path):
    st, orch, _ = _make(tmp_path, lambda k, s: FakeBackend(name=k))
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        task = orch.create_task(ws.id, "t", "only-one", "opencode")
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE
        prompt = next(e for e in st.list_events(task.id) if e.kind == M.EV_USER_TEXT)

        res = orch.retract_prompt(task.id, prompt.id)
        assert res["ok"] is True and res["text"] == "only-one"
        assert res["remaining_prompts"] == 0 and res["status"] == M.CANCELLED
        task2 = st.get_task(task.id)
        assert task2 is not None and task2.prompt == "" and task2.status == M.CANCELLED
        assert st.list_runs(task.id) == []
        assert not any(e.kind == M.EV_USER_TEXT for e in st.list_events(task.id))
    finally:
        orch.stop()
        st.close()


def test_retract_prompt_errors(tmp_path):
    st, orch, _ = _make(tmp_path, lambda k, s: FakeBackend(name=k))
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        task = orch.create_task(ws.id, "t", "hello", "opencode")
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE
        events = st.list_events(task.id)
        non_user = next(e for e in events if e.kind == M.EV_ASSISTANT_DELTA)
        res = orch.retract_prompt(task.id, non_user.id)
        assert res["ok"] is False and "提示词" in res["error"]
        assert orch.retract_prompt(task.id, 999999)["ok"] is False
        assert orch.retract_prompt("missing", 1)["ok"] is False
        # 失败调用不改变任务状态与事件
        assert st.get_task(task.id).status == M.DONE
        assert len(st.list_events(task.id)) == len(events)
    finally:
        orch.stop()
        st.close()


def test_retract_prompt_without_loop_uses_store_fallback(tmp_path):
    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        t = st.create_task(ws.id, "t", "first", "opencode")
        e1 = st.append_event(t.id, M.EV_USER_TEXT, {"text": "first"})
        st.append_event(t.id, M.EV_DONE, {"status": "done"})
        e2 = st.append_event(t.id, M.EV_USER_TEXT, {"text": "second"})
        st.append_event(t.id, M.EV_DONE, {"status": "failed"})
        st.update_task(t.id, status=M.FAILED, error="boom")
        st.add_run(t.id, "opencode")
        st.add_run(t.id, "opencode")
        orch = WorkbenchOrchestrator(st, {"workbench": {}}, backend_factory=lambda k, s: FakeBackend(name=k))
        assert not orch._loop_alive()
        res = orch.retract_prompt(t.id, e2.id)
        assert res["ok"] is True and res["remaining_prompts"] == 1 and res["status"] == M.DONE
        task = st.get_task(t.id)
        assert task is not None and task.prompt == "first" and task.status == M.DONE and task.error == ""
        assert [e.id for e in st.list_events(t.id) if e.kind == M.EV_USER_TEXT] == [e1.id]
        assert len(st.list_runs(t.id)) == 1
        assert orch.retract_prompt(t.id, e1.id)["ok"] is True
        task = st.get_task(t.id)
        assert task is not None and task.prompt == "" and task.status == M.CANCELLED
        assert st.list_runs(t.id) == []
    finally:
        st.close()


def test_split_task_creates_children(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    keys: list[str] = []

    def factory(key, settings):
        keys.append(key)
        return FakeBackend(name=key)

    st, orch, _ = _make(tmp_path, factory)
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        parent = orch.create_task(ws.id, "大任务", "做很多事", "opencode")
        got = orch.wait_for(parent.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE

        async def fake_ask(messages):
            return '```json\n[{"title":"A","prompt":"do A"},{"title":"B","prompt":"do B","agent_key":"claude"}]\n```'

        orch._ask_llm = fake_ask  # type: ignore[method-assign]
        res = orch.split_task(parent.id)
        assert res["ok"] is True and len(res["tasks"]) == 2
        children = [st.get_task(tid) for tid in res["tasks"]]
        assert all(c is not None and c.parent_id == parent.id for c in children)
        assert children[1].agent_key == "claude"
        for c in children:
            done = orch.wait_for(c.id, (M.DONE, M.FAILED), timeout=5)
            assert done is not None and done.status == M.DONE
        split_evs = [e for e in st.list_events(parent.id) if e.kind == M.EV_SPLIT]
        assert split_evs and split_evs[-1].payload.get("count") == 2
        assert "claude" in keys
    finally:
        orch.stop()
        st.close()


def test_split_task_without_llm_key(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    st, orch, _ = _make(tmp_path, lambda k, s: FakeBackend(name=k))
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        parent = orch.create_task(ws.id, "大任务", "做很多事", "opencode")
        orch.wait_for(parent.id, (M.DONE, M.FAILED), timeout=5)
        res = orch.split_task(parent.id)
        assert res["ok"] is False and "LLM" in str(res.get("error", ""))
    finally:
        orch.stop()
        st.close()


def test_task_model_and_workspace_default_model_routing(tmp_path):
    made: list[FakeBackend] = []

    def factory(key, settings):
        b = FakeBackend(name=key)
        made.append(b)
        return b

    st, orch, _ = _make(tmp_path, factory)
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path), default_agent="opencode", default_model="ds/deepseek-flash")
        t1 = orch.create_task(ws.id, "a", "p1", "opencode", model="ds/deepseek-flash#high")
        t2 = orch.create_task(ws.id, "b", "p2", "opencode")
        t3 = orch.create_task(ws.id, "c", "p3", "claude")
        for t in (t1, t2, t3):
            got = orch.wait_for(t.id, (M.DONE, M.FAILED), timeout=8)
            assert got is not None and got.status == M.DONE
        models_by_prompt = {c["prompt"]: c["model"] for b in made for c in b.calls}
        assert models_by_prompt["p1"] == "ds/deepseek-flash#high"   # 任务级覆盖
        assert models_by_prompt["p2"] == "ds/deepseek-flash"        # 继承工作区默认（同 agent）
        assert models_by_prompt["p3"] == ""                         # 不同 agent 不继承
    finally:
        orch.stop()
        st.close()


def test_split_children_inherit_parent_model(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    st, orch, _ = _make(tmp_path, lambda k, s: FakeBackend(name=k))
    orch.start()
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        parent = orch.create_task(ws.id, "大任务", "做很多事", "opencode", model="ds/deepseek-flash#low")
        got = orch.wait_for(parent.id, (M.DONE, M.FAILED), timeout=5)
        assert got is not None and got.status == M.DONE

        async def fake_ask(messages):
            return '[{"title":"A","prompt":"do A"},{"title":"B","prompt":"do B"}]'

        orch._ask_llm = fake_ask  # type: ignore[method-assign]
        res = orch.split_task(parent.id)
        assert res["ok"] is True
        for tid in res["tasks"]:
            child = st.get_task(tid)
            assert child is not None and child.model == "ds/deepseek-flash#low"
            orch.wait_for(child.id, (M.DONE, M.FAILED), timeout=5)
    finally:
        orch.stop()
        st.close()


@pytest.mark.skipif(not shutil.which("git"), reason="本机未安装 git")
def test_orchestrator_creates_git_worktree(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True, text=True)

    git("init")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "Tester")
    (repo / "a.txt").write_text("base\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-m", "init")

    made: list[FakeBackend] = []

    def factory(key, settings):
        b = FakeBackend(name=key)
        made.append(b)
        return b

    st = WorkbenchStore(tmp_path / "wb.db")
    settings = {
        "workbench": {
            "max_parallel": 1, "auto_create_worktree": True,
            "worktree_root": str(tmp_path / "wts"), "branch_prefix": "voicework/",
        }
    }
    orch = WorkbenchOrchestrator(st, settings, backend_factory=factory)
    orch.start()
    try:
        ws = st.add_workspace("demo", str(repo))
        task = orch.create_task(ws.id, "改文件", "修改 a.txt", "opencode")
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=8)
        assert got is not None and got.status == M.DONE
        wt = st.get_worktree_for_task(task.id)
        assert wt is not None and wt.path.startswith(str(tmp_path / "wts"))
        assert wt.branch.startswith("voicework/")
        from pathlib import Path

        assert Path(wt.path).is_dir() and (Path(wt.path) / "a.txt").exists()
        assert made[0].calls[0]["cwd"] == wt.path
    finally:
        orch.stop()
        st.close()


@pytest.mark.skipif(not shutil.which("git"), reason="本机未安装 git")
def test_retract_prompt_keeps_worktree_files(tmp_path):
    from pathlib import Path

    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True, text=True)

    git("init")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "Tester")
    (repo / "a.txt").write_text("base\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-m", "init")

    st = WorkbenchStore(tmp_path / "wb.db")
    settings = {
        "workbench": {
            "max_parallel": 1, "auto_create_worktree": True,
            "worktree_root": str(tmp_path / "wts"), "branch_prefix": "voicework/",
        }
    }
    orch = WorkbenchOrchestrator(st, settings, backend_factory=lambda k, s: FakeBackend(name=k))
    orch.start()
    try:
        ws = st.add_workspace("demo", str(repo))
        task = orch.create_task(ws.id, "改文件", "修改 a.txt", "opencode")
        got = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=8)
        assert got is not None and got.status == M.DONE
        wt = st.get_worktree_for_task(task.id)
        assert wt is not None
        changed = Path(wt.path) / "a.txt"
        changed.write_text("changed by agent\n", encoding="utf-8")
        prompt = next(e for e in st.list_events(task.id) if e.kind == M.EV_USER_TEXT)

        res = orch.retract_prompt(task.id, prompt.id)
        assert res["ok"] is True and res["text"] == "修改 a.txt"
        # 回撤只截断记录，不撤销工作树文件改动、不移除工作树
        assert Path(wt.path).is_dir()
        assert changed.read_text(encoding="utf-8") == "changed by agent\n"
        assert st.get_worktree_for_task(task.id) is not None
        assert st.get_task(task.id) is not None
    finally:
        orch.stop()
        st.close()
