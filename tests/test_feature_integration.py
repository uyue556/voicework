"""新增能力的集成测试：orchestrator worktree 初始化、记忆注入、Hook 事件与审批放行。"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import time

import pytest

from voicework.workbench import git_ops, memory
from voicework.workbench import models as M
from voicework.workbench.backends.base import BackendRunResult
from voicework.workbench.orchestrator import WorkbenchOrchestrator
from voicework.workbench.store import WorkbenchStore


class _Settings:
    def __init__(self, wb=None):
        self._wb = wb or {}

    def get(self, key, default=None):
        if key == "workbench":
            return self._wb
        if key == "llm":
            return {}
        return default


class _FakeBackend:
    def __init__(self, holder):
        self._holder = holder

    async def start(self, prompt, cwd, *, session_id="", model="", on_event=None):
        self._holder["prompt"] = prompt
        self._holder["cwd"] = cwd
        self._holder["env"] = getattr(self, "extra_env", None)
        if on_event:
            on_event("assistant_delta", {"delta": "done"})
        return BackendRunResult("done", exit_code=0)

    async def cancel(self):
        return None

    async def close(self):
        return None


class _FakeHookServer:
    def __init__(self):
        self.on_event = None
        self.resolved = []

    def resolve(self, request_id, allow):
        self.resolved.append((request_id, allow))
        return True

    def hook_url(self, agent):
        return f"http://127.0.0.1:1/h/tok/{agent}"


def test_orchestrator_prepare_worktree_applies_setup_and_runs_with_memory(tmp_path):
    if not shutil.which("git"):
        pytest.skip("no git")
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (["git", "init"], ["git", "config", "user.email", "t@e.com"], ["git", "config", "user.name", "T"]):
        subprocess.run(cmd, cwd=repo, capture_output=True, check=True)
    (repo / ".gitignore").write_text(".env\nnode_modules/\n", encoding="utf-8")
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    (repo / ".env").write_text("K=V\n", encoding="utf-8")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "x.js").write_text("1\n", encoding="utf-8")
    (repo / ".worktreeinclude").write_text(".env\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, capture_output=True, check=True)

    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(repo))
        memory.write_memory(st, ws.id, "- 构建命令用 pnpm build")
        holder = {}
        orch = WorkbenchOrchestrator(
            st, _Settings({"auto_create_worktree": True, "worktree_root": str(tmp_path / "wts")}),
            backend_factory=lambda k, s: _FakeBackend(holder),
        )
        hook = _FakeHookServer()
        orch.attach_hook_server(hook)
        orch.start()
        try:
            task = orch.create_task(ws.id, "t", "原始任务", "claude")
            done = orch.wait_for(task.id, (M.DONE, M.FAILED), timeout=10)
            assert done is not None and done.status == M.DONE
            assert "pnpm build" in holder["prompt"] and "原始任务" in holder["prompt"]
            assert holder["env"]["VOICEWORK_TASK_ID"] == task.id and "VOICEWORK_HOOK_URL" in holder["env"]
            wt = st.get_worktree_for_task(task.id)
            assert wt is not None and (tmp_path / "wts" / task.id / ".env").read_text(encoding="utf-8") == "K=V\n"
            kinds = [e.kind for e in st.list_events(task.id)]
            assert M.EV_WORKTREE_PROGRESS in kinds

            # Hook：blocked → NEEDS_INPUT + confirm 事件；审批放行 → resolve 被调用
            orch._on_hook_event(task.id, "hook", {
                "state": "blocked", "blocked_kind": "permission", "message": "批准 Bash", "request_id": "hk-1",
            })
            assert st.get_task(task.id).status == M.NEEDS_INPUT
            evs = st.list_events(task.id)
            assert any(e.kind == M.EV_CONFIRM and e.payload.get("id") == "hk-1" for e in evs)
            asyncio.run(orch._answer_permission(task.id, "hk-1", "once"))
            assert hook.resolved == [("hk-1", True)]
            assert st.get_task(task.id).status != M.NEEDS_INPUT
            # working → 回到 RUNNING 并记录 hook_status
            orch._on_hook_event(task.id, "hook", {"state": "working", "message": "继续", "request_id": "hk-2"})
            assert any(e.kind == M.EV_HOOK_STATUS for e in st.list_events(task.id))
        finally:
            orch.stop()
    finally:
        st.close()
