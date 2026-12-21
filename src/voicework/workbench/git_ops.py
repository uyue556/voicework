"""Git worktree 管理：纯 subprocess 封装（不引入 GitPython）。

约定：
  - 所有函数失败抛 GitError（带 stderr 摘要），不吞错；
  - 不自动 push、不自动改主分支；commit 仅在用户显式操作时调用。
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class GitError(RuntimeError):
    """git 操作失败。"""


def _git(args: list[str], cwd: str | Path, timeout: float = 60.0) -> subprocess.CompletedProcess:
    if not shutil.which("git"):
        raise GitError("未找到 git 命令，请先安装 Git")
    try:
        return subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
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
