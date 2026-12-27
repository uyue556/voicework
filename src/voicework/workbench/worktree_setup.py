"""Worktree 初始化：对齐 Orca 的 .worktreeinclude / 共享目录机制。

新建的 git worktree 是一份干净检出，被 .gitignore 忽略的 .env、node_modules、.cache
等本地文件都不会带过去。这里提供两种填充方式（都只处理「主检出里存在 且 被 gitignore」的路径）：

  1. 拷贝：仓库根 `.worktreeinclude`（每行一个字面路径或 gitignore 风格通配符，`#` 注释）
     + `voicework.yaml` 的 `worktree.copy`。典型：`.env`、`.vscode/settings.json`。
  2. 共享（软链 / Windows 目录联接）：`voicework.yaml` 的 `worktree.sharedDirectories`
     + 配置 `workbench.shared_directories`。典型：`node_modules`、`.cache`。

非法/受保护的路径（不存在、未被忽略、`.`/`..`/绝对路径、`.git`）一律跳过，不抛错。
"""
from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Iterable

from .. import proc

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

INCLUDE_FILE = ".worktreeinclude"
CONFIG_FILE = "voicework.yaml"


# ── 解析 ────────────────────────────────────────────────────────
def parse_worktreeinclude(text: str) -> list[str]:
    out: list[str] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        p = line.replace("\\", "/")
        while p.startswith("./"):
            p = p[2:]
        out.append(p.lstrip("/"))
    return out


def load_include_patterns(repo: str | Path) -> list[str]:
    p = Path(repo) / INCLUDE_FILE
    try:
        return parse_worktreeinclude(p.read_text(encoding="utf-8", errors="replace")) if p.is_file() else []
    except Exception:  # noqa: BLE001
        return []


def load_config_directives(repo: str | Path) -> dict[str, list[str]]:
    """读取仓库根 voicework.yaml 的 worktree 段。"""
    out: dict[str, list[str]] = {"shared": [], "copy": []}
    p = Path(repo) / CONFIG_FILE
    if not p.is_file() or yaml is None:
        return out
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8", errors="replace")) or {}
    except Exception:  # noqa: BLE001
        return out
    wt = data.get("worktree") if isinstance(data, dict) else None
    if not isinstance(wt, dict):
        return out
    for key, dest in (("sharedDirectories", "shared"), ("copy", "copy")):
        raw = wt.get(key)
        if isinstance(raw, list):
            out[dest] = [str(x).replace("\\", "/").strip().strip("/") for x in raw if str(x).strip()]
    return out


# ── 路径校验与展开 ──────────────────────────────────────────────
def _safe_rel(rel: str) -> str:
    rel = (rel or "").replace("\\", "/").strip().strip("/")
    if not rel or rel.startswith("/") or ":" in rel.split("/")[0]:
        return ""
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts) or parts[0] == ".git":
        return ""
    return "/".join(parts)


def is_gitignored(repo: str | Path, rel: str) -> bool:
    """git check-ignore：路径被忽略（含目录下文件）返回 True。"""
    if not shutil.which("git"):
        return False
    try:
        res = proc.run_hidden(["git", "check-ignore", "-q", "--", rel], cwd=str(repo), timeout=15)
    except Exception:  # noqa: BLE001
        return False
    return res.returncode == 0


def _has_wildcard(s: str) -> bool:
    return any(ch in s for ch in "*?[")


def _match_paths(repo: Path, pattern: str) -> list[str]:
    pat = _safe_rel(pattern)
    if not pat:
        return []
    if not _has_wildcard(pat):
        return [pat] if (repo / pat).exists() else []
    # gitignore 风格：无目录部分的模式匹配任意深度文件名
    if "/" not in pat:
        pat = "**/" + pat
    matches: list[str] = []
    for p in repo.rglob("*"):
        try:
            rel = p.relative_to(repo).as_posix()
        except ValueError:
            continue
        if ".git" in rel.split("/"):
            continue
        if fnmatch.fnmatch(rel, pat) or (pat.startswith("**/") and fnmatch.fnmatch(rel, pat[3:])):
            matches.append(rel)
    # 目录命中后无需再处理其子项
    dirs = [m for m in matches if (repo / m).is_dir()]
    return [m for m in matches if not any(m != d and m.startswith(d + "/") for d in dirs)]


def resolve_sources(repo: str | Path, patterns: Iterable[str]) -> list[str]:
    """把字面路径/通配模式展开为仓库内相对路径（仅保留存在、被忽略、安全的项）。"""
    repo = Path(repo)
    out: list[str] = []
    seen: set[str] = set()
    for pattern in patterns:
        for rel in _match_paths(repo, str(pattern)):
            safe = _safe_rel(rel)
            if not safe or safe in seen:
                continue
            src = repo / safe
            if not src.exists() or not is_gitignored(repo, safe):
                continue
            seen.add(safe)
            out.append(safe)
    return out


# ── 落地：拷贝 / 共享 ───────────────────────────────────────────
def _link_dir(src: Path, dst: Path) -> str:
    """目录共享：优先符号链接，Windows 无权限时退回目录联接（mklink /J）。返回方式。"""
    try:
        os.symlink(str(src), str(dst), target_is_directory=True)
        return "symlink"
    except OSError:
        pass
    if os.name == "nt":
        try:
            res = proc.run_hidden(["cmd", "/c", "mklink", "/J", str(dst), str(src)], timeout=30)
            if res.returncode == 0 and dst.exists():
                return "junction"
        except Exception:  # noqa: BLE001
            pass
    raise OSError(f"无法创建目录共享：{dst}")


def apply_worktree_setup(
    repo: str | Path,
    worktree: str | Path,
    extra_shared: Iterable[str] | None = None,
    extra_copy: Iterable[str] | None = None,
) -> dict[str, Any]:
    """把主检出中 gitignore 的文件/目录按规则铺到新 worktree。

    返回 {"copied": [...], "linked": [...], "skipped": [...], "errors": [...]}。
    """
    repo = Path(repo)
    wt = Path(worktree)
    summary: dict[str, Any] = {"copied": [], "linked": [], "skipped": [], "errors": []}
    if not repo.is_dir() or not wt.is_dir():
        summary["errors"].append("仓库或工作树目录不存在")
        return summary
    try:
        if repo.resolve() == wt.resolve():
            return summary
    except OSError:
        pass

    directives = load_config_directives(repo)
    shared = [*directives["shared"], *(str(x) for x in (extra_shared or []))]
    copy_pats = [*load_include_patterns(repo), *directives["copy"], *(str(x) for x in (extra_copy or []))]

    linked_rel: set[str] = set()
    for rel in resolve_sources(repo, shared):
        src = repo / rel
        dst = wt / rel
        if dst.exists() or dst.is_symlink():
            summary["skipped"].append(rel)
            continue
        if not src.is_dir():
            summary["skipped"].append(rel)
            continue
        if not dst.parent.exists():
            summary["skipped"].append(rel)
            continue
        try:
            how = _link_dir(src, dst)
            linked_rel.add(rel)
            summary["linked"].append({"path": rel, "kind": how})
        except OSError as e:
            summary["errors"].append(f"{rel}: {e}")

    for rel in resolve_sources(repo, copy_pats):
        if any(rel == x or rel.startswith(x + "/") for x in linked_rel):
            summary["skipped"].append(rel)
            continue
        src = repo / rel
        dst = wt / rel
        if dst.exists() or dst.is_symlink():
            summary["skipped"].append(rel)
            continue
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst, symlinks=True)
            else:
                shutil.copy2(src, dst)
            summary["copied"].append(rel)
        except Exception as e:  # noqa: BLE001
            summary["errors"].append(f"{rel}: {e}")
    return summary
