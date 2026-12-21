"""Git worktree 管理单测（真实临时仓库，不联网）。"""
from __future__ import annotations

import shutil
import subprocess

import pytest

from voicework.workbench import git_ops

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
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")
    return repo


def test_is_git_repo_and_base_ref(tmp_path):
    repo = _init_repo(tmp_path)
    assert git_ops.is_git_repo(repo) is True
    plain = tmp_path / "plain"
    plain.mkdir()
    assert git_ops.is_git_repo(plain) is False
    assert git_ops.is_git_repo(tmp_path / "missing") is False
    assert git_ops.current_branch(repo) != ""
    assert git_ops.base_ref(repo) in ("main", "master", "HEAD")


def test_worktree_diff_commit_remove(tmp_path):
    repo = _init_repo(tmp_path)
    base = git_ops.base_ref(repo)
    wt = tmp_path / "wt1"
    branch = "voicework/abc12345"
    out = git_ops.create_worktree(repo, wt, branch, base)
    assert out == wt and wt.is_dir() and (wt / "a.txt").exists()
    assert git_ops.current_branch(wt) == branch
    paths = [w.get("path") for w in git_ops.list_worktrees(repo)]
    assert any(p and p.endswith("wt1") for p in paths)

    # 修改 + 新增未跟踪文件
    (wt / "a.txt").write_text("hello\nworld\n", encoding="utf-8")
    (wt / "b.txt").write_text("new file\n", encoding="utf-8")
    files = git_ops.changed_files(wt, base)
    assert "a.txt" in files and "b.txt" in files
    diff = git_ops.diff_unified(wt, base)
    assert "world" in diff and "b.txt" in diff
    assert git_ops.status_short(wt)

    # 提交
    git_ops.stage_all(wt)
    sha = git_ops.commit(wt, "feat: change a & add b")
    assert len(sha) == 40
    assert git_ops.status_short(wt) == []
    assert _git(wt, "log", "-1", "--pretty=%s") == "feat: change a & add b"

    # 没有改动时再次提交报错
    with pytest.raises(git_ops.GitError):
        git_ops.commit(wt, "empty")

    # 正常移除
    git_ops.remove_worktree(repo, wt, force=False)
    assert not wt.exists()

    # 同名分支再次创建（不 -b 重名报错）+ 未提交改动阻止非强制移除
    wt2 = tmp_path / "wt2"
    git_ops.create_worktree(repo, wt2, branch, base)
    (wt2 / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    assert any("dirty.txt" in ln for ln in git_ops.status_short(wt2))
    with pytest.raises(git_ops.GitError):
        git_ops.remove_worktree(repo, wt2, force=False)
    git_ops.remove_worktree(repo, wt2, force=True)
    assert not wt2.exists()


def test_create_worktree_existing_nonempty_path_raises(tmp_path):
    repo = _init_repo(tmp_path)
    wt = tmp_path / "occupied"
    wt.mkdir()
    (wt / "x").write_text("x", encoding="utf-8")
    with pytest.raises(git_ops.GitError):
        git_ops.create_worktree(repo, wt, "voicework/xyz", "HEAD")
