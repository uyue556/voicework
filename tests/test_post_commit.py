"""提交后闭环：Fix with AI、push、PR 草稿/创建、PR 反馈回流。"""
from __future__ import annotations

import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from voicework.workbench import git_ops, review
from voicework.workbench import models as M
from voicework.workbench.store import WorkbenchStore

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="本机未安装 git")


def _git(cwd, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                         encoding="utf-8", errors="replace", check=True)
    return res.stdout.strip()


def _setup(tmp_path, with_remote: bool = False):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "Tester")
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    if with_remote:
        bare = tmp_path / "origin.git"
        _git(tmp_path, "init", "--bare", str(bare))
        _git(repo, "remote", "add", "origin", str(bare))
    st = WorkbenchStore(tmp_path / "wb.db")
    ws = st.add_workspace("demo", str(repo))
    task = st.create_task(ws.id, "修复登录", "修复登录接口 500", "opencode")
    wt = tmp_path / "wt"
    branch = f"voicework/{task.id[:8]}"
    git_ops.create_worktree(repo, wt, branch, git_ops.base_ref(repo))
    rec = st.add_worktree(ws.id, task.id, str(wt), branch, git_ops.base_ref(repo))
    st.update_task(task.id, worktree_id=rec.id, status=M.DONE)
    return st, task, wt, repo


class _FakeOrch:
    def __init__(self):
        self.calls = []

    def follow_up(self, task_id, text):
        self.calls.append((task_id, text))
        return SimpleNamespace(id=task_id)


def test_commit_failure_returns_files_and_fix_prompt(tmp_path):
    st, task, wt, repo = _setup(tmp_path)
    try:
        hook = repo / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho 'lint failed: line 1' >&2\nexit 1\n", encoding="utf-8")
        (wt / "b.txt").write_text("change\n", encoding="utf-8")
        res = review.commit_task(st, task.id, "fix: xxx")
        assert res["ok"] is False and res["stage"] == "commit"
        assert "b.txt" in res["files"] and "lint failed" in res["error"]
        orch = _FakeOrch()
        out = review.fix_commit_with_ai(orch, st, task.id, "fix: xxx", res["error"])
        assert out["ok"] is True
        _, prompt = orch.calls[0]
        assert "lint failed" in prompt and "不要绕过" in prompt and "b.txt" in prompt
    finally:
        st.close()


def test_push_and_pr_draft_create_and_feedback(tmp_path, monkeypatch):
    st, task, wt, repo = _setup(tmp_path, with_remote=True)
    try:
        # 未推送前创建 PR 应提示先推送
        assert review.create_pr_task(st, task.id)["ok"] is False
        (wt / "b.txt").write_text("change\n", encoding="utf-8")
        c = review.commit_task(st, task.id, "feat: b")
        assert c["ok"] is True, c
        pushed = review.push_task(st, task.id)
        assert pushed["ok"] is True and pushed["branch"] == f"voicework/{task.id[:8]}"
        draft = review.draft_pr_details(st, task.id)
        assert draft["ok"] and "修复登录" in draft["title"] and "b.txt" in draft["body"]

        calls = []

        def fake_gh(args, cwd, timeout=60.0):
            calls.append(args)
            if args[:2] == ["pr", "create"]:
                return SimpleNamespace(returncode=0, stdout="https://github.com/o/r/pull/7\n", stderr=""), ""
            if args[:2] == ["pr", "view"]:
                data = {
                    "number": 7, "url": "https://github.com/o/r/pull/7", "state": "OPEN",
                    "statusCheckRollup": [{"name": "ci/test", "conclusion": "FAILURE", "detailsUrl": "http://x"}],
                    "reviews": [{"state": "CHANGES_REQUESTED", "body": "请补充单测", "author": {"login": "rev"}}],
                    "comments": [],
                }
                return SimpleNamespace(returncode=0, stdout=json.dumps(data), stderr=""), ""
            return SimpleNamespace(returncode=1, stdout="", stderr="unexpected"), ""

        monkeypatch.setattr(review, "_gh", fake_gh)
        pr = review.create_pr_task(st, task.id, draft=True)
        assert pr["ok"] is True and pr["url"].endswith("/pull/7")
        create_args = calls[0]
        assert "--draft" in create_args and "--head" in create_args
        info = review.pr_feedback_text(st, task.id)
        assert info["ok"] and "ci/test" in info["text"] and "请补充单测" in info["text"]
        orch = _FakeOrch()
        sent = review.send_pr_feedback(orch, st, task.id)
        assert sent["ok"] is True and orch.calls and "请补充单测" in orch.calls[0][1]
    finally:
        st.close()
