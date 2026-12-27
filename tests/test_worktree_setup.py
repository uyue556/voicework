"""Worktree 初始化（.worktreeinclude / voicework.yaml 共享目录）与清理规则单测。"""
from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from voicework.workbench import cleanup, git_ops, worktree_setup
from voicework.workbench.store import WorkbenchStore
from voicework.workbench import models as M

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="本机未安装 git")


def _git(cwd, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                         encoding="utf-8", errors="replace", check=True)
    return res.stdout.strip()


def _init_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "Tester")
    (repo / ".gitignore").write_text(".env\nnode_modules/\n.vscode/\n*.local\n", encoding="utf-8")
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    (repo / "app.local").write_text("x\n", encoding="utf-8")
    (repo / ".env").write_text("DEEPSEEK_API_KEY=secret\n", encoding="utf-8")
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "node_modules" / "pkg" / "index.js").write_text("1\n", encoding="utf-8")
    (repo / ".vscode").mkdir()
    (repo / ".vscode" / "settings.json").write_text("{}", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    return repo


def test_parse_include_and_config(tmp_path):
    assert worktree_setup.parse_worktreeinclude("# c\n.env\n\n .vscode/settings.json ") == [".env", ".vscode/settings.json"]
    repo = tmp_path / "r"
    repo.mkdir()
    (repo / "voicework.yaml").write_text(
        "worktree:\n  sharedDirectories:\n    - node_modules\n  copy:\n    - .env\n", encoding="utf-8",
    )
    d = worktree_setup.load_config_directives(repo)
    assert d == {"shared": ["node_modules"], "copy": [".env"]}


def test_apply_worktree_setup_copies_and_links(tmp_path):
    repo = _init_repo(tmp_path)
    (repo / ".worktreeinclude").write_text(".env\n.vscode/settings.json\n*.local\na.txt\n../escape\n", encoding="utf-8")
    _git(repo, "add", ".worktreeinclude")
    _git(repo, "commit", "-m", "include")
    (repo / "voicework.yaml").write_text("worktree:\n  sharedDirectories:\n    - node_modules\n", encoding="utf-8")
    _git(repo, "add", "voicework.yaml")
    _git(repo, "commit", "-m", "cfg")

    wt = tmp_path / "wt"
    git_ops.create_worktree(repo, wt, "voicework/t1", git_ops.base_ref(repo))
    summary = worktree_setup.apply_worktree_setup(repo, wt)
    assert ".env" in summary["copied"]
    assert ".vscode/settings.json" in summary["copied"]
    assert "app.local" in summary["copied"]
    assert "a.txt" not in summary["copied"]          # 被跟踪文件不处理
    assert any(x["path"] == "node_modules" for x in summary["linked"])
    assert (wt / ".env").read_text(encoding="utf-8").startswith("DEEPSEEK")
    # 共享目录可读取原内容；且以后在原仓库新增文件能直接看到
    (repo / "node_modules" / "pkg" / "new.js").write_text("2\n", encoding="utf-8")
    assert (wt / "node_modules" / "pkg" / "new.js").read_text(encoding="utf-8") == "2\n"
    # 再次执行：已存在的跳过，不覆盖
    again = worktree_setup.apply_worktree_setup(repo, wt)
    assert again["copied"] == [] and ".env" in again["skipped"]
    # 手动拆掉目录联接/软链，避免测试结束清理临时目录时跟随链接
    try:
        os.rmdir(wt / "node_modules")
    except OSError:
        pass


def test_resolve_sources_rejects_untracked_or_bad(tmp_path):
    repo = _init_repo(tmp_path)
    assert worktree_setup.resolve_sources(repo, ["../x", "/etc/passwd", ".git/config", "missing.txt"]) == []
    assert worktree_setup.resolve_sources(repo, [".env"]) == [".env"]


def test_cleanup_preview_and_run(tmp_path):
    repo = _init_repo(tmp_path)
    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(repo))
        old = 1_000_000.0
        now = old + 20 * 86400

        # 任务 A：完成、干净、无新提交（已合并）→ 可删且分支删除
        ta = st.create_task(ws.id, "A", "p", "opencode")
        wta = tmp_path / "wt_a"
        git_ops.create_worktree(repo, wta, f"voicework/{ta.id[:8]}", git_ops.base_ref(repo))
        st.add_worktree(ws.id, ta.id, str(wta), f"voicework/{ta.id[:8]}", git_ops.base_ref(repo))
        st.update_task(ta.id, status=M.DONE)
        st._con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (old, ta.id))
        st._con.commit()

        # 任务 B：完成、有未提交改动 → keep_dirty 跳过
        tb = st.create_task(ws.id, "B", "p", "opencode")
        wtb = tmp_path / "wt_b"
        git_ops.create_worktree(repo, wtb, f"voicework/{tb.id[:8]}", git_ops.base_ref(repo))
        st.add_worktree(ws.id, tb.id, str(wtb), f"voicework/{tb.id[:8]}", git_ops.base_ref(repo))
        (wtb / "new.txt").write_text("dirty\n", encoding="utf-8")
        st.update_task(tb.id, status=M.DONE)
        st._con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (old, tb.id))
        st._con.commit()

        # 任务 C：完成、有未合并提交 → 可删目录但保留分支
        tc = st.create_task(ws.id, "C", "p", "opencode")
        wtc = tmp_path / "wt_c"
        git_ops.create_worktree(repo, wtc, f"voicework/{tc.id[:8]}", git_ops.base_ref(repo))
        st.add_worktree(ws.id, tc.id, str(wtc), f"voicework/{tc.id[:8]}", git_ops.base_ref(repo))
        (wtc / "c.txt").write_text("committed\n", encoding="utf-8")
        _git(wtc, "add", "-A")
        _git(wtc, "commit", "-m", "c")
        st.update_task(tc.id, status=M.DONE)
        st._con.execute("UPDATE tasks SET updated_at=? WHERE id=?", (old, tc.id))
        st._con.commit()

        # 任务 D：最近完成 → 不满足时间条件
        td = st.create_task(ws.id, "D", "p", "opencode")
        wtd = tmp_path / "wt_d"
        git_ops.create_worktree(repo, wtd, f"voicework/{td.id[:8]}", git_ops.base_ref(repo))
        st.add_worktree(ws.id, td.id, str(wtd), f"voicework/{td.id[:8]}", git_ops.base_ref(repo))
        st.update_task(td.id, status=M.DONE)

        rules = {"statuses": ["done"], "older_than_days": 7, "keep_dirty": True}
        prev = cleanup.preview_cleanup(st, {**rules, "enabled": True}, now=now)
        ids = {x["task_id"] for x in prev["items"]}
        assert ta.id in ids and tb.id in ids and tc.id in ids and td.id not in ids
        by_id = {x["task_id"]: x for x in prev["items"]}
        assert by_id[tb.id]["deletable"] is False
        assert by_id[tc.id]["merged"] is False
        assert set(prev["deletable_ids"]) == {ta.id, tc.id}

        out = cleanup.run_cleanup(st, rules, now=now)
        assert out["ok"] is True
        assert set(out["removed_ids"]) == {ta.id, tc.id}
        assert not wta.exists() and not wtc.exists()
        assert wtb.exists() and wtd.exists()
        assert f"voicework/{tc.id[:8]}" in out["preserved_branches"]
        assert git_ops.branch_exists(repo, f"voicework/{ta.id[:8]}") is False
        assert git_ops.branch_exists(repo, f"voicework/{tc.id[:8]}") is True
        assert st.get_worktree_for_task(ta.id) is None
    finally:
        st.close()


def test_git_ops_branch_merge_push_and_size(tmp_path):
    repo = _init_repo(tmp_path)
    wt = tmp_path / "wt"
    branch = "voicework/xyz"
    git_ops.create_worktree(repo, wt, branch, git_ops.base_ref(repo))
    assert branch in git_ops.list_branches(repo)
    assert git_ops.branch_merged(repo, branch, git_ops.base_ref(repo)) is True
    assert git_ops.ahead_behind(wt) is None
    assert git_ops.dir_size(wt) > 0
    # 本地 bare 仓库模拟 origin
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", str(bare))
    _git(repo, "remote", "add", "origin", str(bare))
    info = git_ops.push_branch(wt)
    assert info["branch"] == branch
    assert git_ops.has_upstream(wt) is True
    assert git_ops.ahead_behind(wt) == (0, 0)
    assert git_ops.remote_url(wt) == str(bare)
    # 新提交后未合并
    (wt / "b.txt").write_text("b\n", encoding="utf-8")
    _git(wt, "add", "-A")
    _git(wt, "commit", "-m", "b")
    assert git_ops.branch_merged(repo, branch, git_ops.base_ref(repo)) is False
