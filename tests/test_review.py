"""审查/提交辅助单测。"""
from __future__ import annotations

import shutil
import subprocess

import pytest

from voicework.workbench import git_ops, review
from voicework.workbench import models as M
from voicework.workbench.store import WorkbenchStore


def test_feedback_and_commit_message_helpers():
    anns = [
        M.Annotation(id=1, task_id="t", file_path="a.py", line_no=3, note="变量名改清晰"),
        M.Annotation(id=2, task_id="t", file_path="b.py", line_no=9, note="补单测"),
    ]
    text = review.build_feedback_text(anns)
    assert "a.py:3" in text and "变量名改清晰" in text and "b.py:9" in text
    msg = review.draft_commit_message("修复 bug", ["a.py", "b.py"])
    assert msg.startswith("voicework: 修复 bug") and "- a.py" in msg
    assert review.draft_commit_message("") == "voicework: 任务变更"


def test_send_feedback_calls_follow_up(tmp_path):
    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        task = st.create_task(ws.id, "t", "p", "opencode")
        st.add_annotation(task.id, "a.py", 1, "请修改这里")
        calls = []

        class FakeOrch:
            def follow_up(self, task_id, text):
                calls.append((task_id, text))
                return task

        res = review.send_feedback(FakeOrch(), st, task.id)
        assert res["ok"] is True
        assert calls and calls[0][0] == task.id and "a.py:1" in calls[0][1]
        # 没有批注时
        res2 = review.send_feedback(FakeOrch(), st, task.id)
        assert res2["ok"] is True  # 同批注仍存在；换一个新任务验证空批注
        task2 = st.create_task(ws.id, "t2", "p", "opencode")
        res3 = review.send_feedback(FakeOrch(), st, task2.id)
        assert res3["ok"] is False
    finally:
        st.close()


@pytest.mark.skipif(not shutil.which("git"), reason="本机未安装 git")
def test_task_diff_and_commit_task(tmp_path):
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
    try:
        ws = st.add_workspace("demo", str(repo))
        task = st.create_task(ws.id, "改文件", "改 a.txt", "opencode")
        wt_path = tmp_path / "wt"
        git_ops.create_worktree(repo, wt_path, "voicework/t1", git_ops.base_ref(repo))
        wt = st.add_worktree(ws.id, task.id, str(wt_path), "voicework/t1", git_ops.base_ref(repo))
        st.update_task(task.id, worktree_id=wt.id)
        (wt_path / "a.txt").write_text("base\nchanged\n", encoding="utf-8")

        d = review.task_diff(st, task.id)
        assert d["ok"] is True and "changed" in d["diff"] and "a.txt" in d["files"]

        res = review.commit_task(st, task.id, "fix: update a")
        assert res["ok"] is True and len(res["commit"]) == 40
        assert "a.txt" in res["files"]
        # 已无改动，再提交失败
        res2 = review.commit_task(st, task.id, "again")
        assert res2["ok"] is False
        # 空消息失败
        res3 = review.commit_task(st, task.id, "  ")
        assert res3["ok"] is False
    finally:
        st.close()
