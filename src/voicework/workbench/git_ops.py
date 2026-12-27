"""Git worktree 管理：纯 subprocess 封装（不引入 GitPython）。

约定：
  - 所有函数失败抛 GitError（带 stderr 摘要），不吞错；
  - 不自动 push、不自动改主分支；commit 仅在用户显式操作时调用。
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .. import proc


class GitError(RuntimeError):
    """git 操作失败。"""


def _git(args: list[str], cwd: str | Path, timeout: float = 60.0) -> subprocess.CompletedProcess:
    if not shutil.which("git"):
        raise GitError("未找到 git 命令，请先安装 Git")
    try:
        # 统一经 proc 隐藏窗口启动：打包版 console=False 下 git 不会闪黑框
        return proc.run_hidden(
            ["git", *args], cwd=str(cwd), timeout=timeout,
        )
    except FileNotFoundError as e:  # pragma: no cover
        raise GitError("未找到 git 命令，请先安装 Git") from e
    except subprocess.TimeoutExpired as e:
        raise GitError(f"git {' '.join(args[:2])} 超时") from e


def _check(res: subprocess.CompletedProcess, what: str) -> str:
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        raise GitError(f"{what}失败: {err[:300]}")
    return res.stdout.strip()


def is_git_repo(path: str | Path) -> bool:
    p = Path(path)
    if not p.is_dir() or not shutil.which("git"):
        return False
    try:
        res = _git(["rev-parse", "--is-inside-work-tree"], p, timeout=15)
    except GitError:
        return False
    return res.returncode == 0 and res.stdout.strip().lower() == "true"


def repo_root(path: str | Path) -> Path:
    out = _check(_git(["rev-parse", "--show-toplevel"], path, timeout=15), "获取仓库根目录")
    return Path(out)


def current_branch(repo: str | Path) -> str:
    res = _git(["rev-parse", "--abbrev-ref", "HEAD"], repo, timeout=15)
    return res.stdout.strip() if res.returncode == 0 else ""


def base_ref(repo: str | Path) -> str:
    """优先 main，其次 master，最后 HEAD。"""
    for ref in ("main", "master"):
        res = _git(["rev-parse", "--verify", "--quiet", f"refs/heads/{ref}"], repo, timeout=15)
        if res.returncode == 0:
            return ref
    return "HEAD"


def _branch_exists(repo: str | Path, branch: str) -> bool:
    res = _git(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], repo, timeout=15)
    return res.returncode == 0


def create_worktree(repo: str | Path, worktree_path: str | Path, branch: str, base: str = "") -> Path:
    """在 worktree_path 创建隔离工作树（新分支 branch，基于 base）。"""
    wt = Path(worktree_path)
    if wt.exists() and any(wt.iterdir()):
        raise GitError(f"工作树目录已存在且非空: {wt}")
    base_commit = base or base_ref(repo)
    if _branch_exists(repo, branch):
        args = ["worktree", "add", str(wt), branch]
    else:
        args = ["worktree", "add", "-b", branch, str(wt), base_commit]
    _check(_git(args, repo, timeout=120), "创建工作树")
    return wt


def list_worktrees(repo: str | Path) -> list[dict]:
    res = _git(["worktree", "list", "--porcelain"], repo, timeout=15)
    if res.returncode != 0:
        return []
    items: list[dict] = []
    cur: dict = {}
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            if cur:
                items.append(cur)
                cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = line[len("worktree "):].strip()
        elif line.startswith("branch "):
            cur["branch"] = line[len("branch "):].strip().replace("refs/heads/", "")
        elif line.startswith("HEAD "):
            cur["head"] = line[len("HEAD "):].strip()
    if cur:
        items.append(cur)
    return items


def remove_worktree(repo: str | Path, worktree_path: str | Path, force: bool = False) -> None:
    args = ["worktree", "remove", str(worktree_path)]
    if force:
        args.append("--force")
    _check(_git(args, repo, timeout=60), "移除工作树")


def status_short(worktree: str | Path) -> list[str]:
    res = _git(["status", "--porcelain"], worktree, timeout=30)
    if res.returncode != 0:
        raise GitError(f"读取工作树状态失败: {(res.stderr or '').strip()[:200]}")
    return [line for line in res.stdout.splitlines() if line.strip()]


def changed_files(worktree: str | Path, base: str = "") -> list[str]:
    """相对 base 的变更文件（含未提交改动与未跟踪文件）。"""
    wt = Path(worktree)
    files: set[str] = set()
    ref = base or "HEAD"
    res = _git(["diff", "--name-only", ref], wt, timeout=30)
    if res.returncode == 0:
        files.update(line.strip() for line in res.stdout.splitlines() if line.strip())
    for line in status_short(wt):
        try:
            path = line[3:].strip()
        except Exception:  # noqa: BLE001
            continue
        if " -> " in path:
            path = path.split(" -> ")[-1]
        if path:
            files.add(path.strip('"'))
    return sorted(files)


def diff_stat(worktree: str | Path, base: str = "") -> str:
    ref = base or "HEAD"
    res = _git(["diff", "--stat", ref], worktree, timeout=30)
    return res.stdout.strip() if res.returncode == 0 else ""


def _untracked_diff(worktree: Path) -> str:
    """给未跟踪文件拼出简单的 unified diff，便于前端审查。"""
    chunks: list[str] = []
    for line in status_short(worktree):
        if not line.startswith("??"):
            continue
        rel = line[3:].strip().strip('"')
        if " -> " in rel:
            rel = rel.split(" -> ")[-1]
        p = worktree / rel
        if not p.is_file() or p.stat().st_size > 512 * 1024:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        lines = text.splitlines()
        body = "\n".join("+" + ln for ln in lines)
        chunks.append(
            f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n--- /dev/null\n+++ b/{rel}\n"
            f"@@ -0,0 +1,{max(len(lines), 1)} @@\n{body}\n"
        )
    return "\n".join(chunks)


def diff_unified(worktree: str | Path, base: str = "", context: int = 3) -> str:
    wt = Path(worktree)
    ref = base or "HEAD"
    res = _git(["diff", f"-U{int(context)}", "--no-color", ref], wt, timeout=60)
    text = res.stdout if res.returncode == 0 else ""
    untracked = _untracked_diff(wt)
    if untracked:
        text = (text.rstrip("\n") + "\n" + untracked) if text.strip() else untracked
    return text


def stage_all(worktree: str | Path) -> None:
    _check(_git(["add", "-A"], worktree, timeout=60), "暂存改动")


def commit(worktree: str | Path, message: str) -> str:
    wt = Path(worktree)
    msg = (message or "").strip()
    if not msg:
        raise GitError("提交说明不能为空")
    if not status_short(wt):
        raise GitError("没有可提交的改动")
    _check(_git(["commit", "-m", msg], wt, timeout=120), "提交")
    res = _git(["rev-parse", "HEAD"], wt, timeout=15)
    return res.stdout.strip()


def list_branches(repo: str | Path, include_remote: bool = True) -> list[str]:
    """本地分支 + （可选）远程分支名，用于「起始分支」选择。"""
    res = _git(["for-each-ref", "--format=%(refname:short)", "refs/heads"], repo, timeout=15)
    out = [x.strip() for x in res.stdout.splitlines() if x.strip()] if res.returncode == 0 else []
    if include_remote:
        res2 = _git(["for-each-ref", "--format=%(refname:short)", "refs/remotes"], repo, timeout=15)
        if res2.returncode == 0:
            out += [x.strip() for x in res2.stdout.splitlines() if x.strip() and not x.strip().endswith("/HEAD")]
    return out


def branch_exists(repo: str | Path, branch: str) -> bool:
    return _branch_exists(repo, branch)


def branch_merged(repo: str | Path, branch: str, base: str = "") -> bool:
    """分支是否已并入 base（默认仓库基准分支）；分支不存在视为无需保留。"""
    if not branch:
        return True
    if _git(["rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], repo, timeout=15).returncode != 0:
        return True
    target = base or base_ref(repo)
    res = _git(["merge-base", "--is-ancestor", f"refs/heads/{branch}", target], repo, timeout=15)
    return res.returncode == 0


def delete_branch(repo: str | Path, branch: str, force: bool = False) -> None:
    flag = "-D" if force else "-d"
    _check(_git(["branch", flag, branch], repo, timeout=30), "删除分支")


def has_upstream(worktree: str | Path) -> bool:
    res = _git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], worktree, timeout=15)
    return res.returncode == 0


def ahead_behind(worktree: str | Path) -> tuple[int, int] | None:
    """与上游的 (ahead, behind)；无上游返回 None。"""
    if not has_upstream(worktree):
        return None
    res = _git(["rev-list", "--left-right", "--count", "HEAD...@{u}"], worktree, timeout=15)
    if res.returncode != 0:
        return None
    parts = res.stdout.split()
    if len(parts) != 2:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


def push_branch(worktree: str | Path, force_with_lease: bool = False) -> dict:
    """推送当前分支到 origin；force_with_lease 必须显式指定，绝不静默强推。"""
    wt = Path(worktree)
    branch = current_branch(wt)
    if not branch or branch == "HEAD":
        raise GitError("工作树处于游离 HEAD，无法推送")
    args = ["push"]
    if force_with_lease:
        args.append("--force-with-lease")
    if has_upstream(wt):
        args += ["origin", branch]
    else:
        args += ["-u", "origin", branch]
    res = _git(args, wt, timeout=180)
    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        raise GitError(f"推送失败: {err[:400]}")
    return {"branch": branch, "remote": "origin", "force_with_lease": bool(force_with_lease)}


def remote_url(worktree: str | Path) -> str:
    res = _git(["remote", "get-url", "origin"], worktree, timeout=15)
    return res.stdout.strip() if res.returncode == 0 else ""


def dir_size(path: str | Path) -> int:
    """目录占用字节数（跳过符号链接/联接，避免把共享的 node_modules 重复计入）。"""
    total = 0
    root = Path(path)
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(base) / d).is_symlink()]
        for f in files:
            try:
                p = Path(base) / f
                if p.is_symlink():
                    continue
                total += p.stat().st_size
            except OSError:
                continue
    return total
