"""工作树清理：先预览、再执行，未合并分支默认保留。

规则（`workbench.cleanup`）：
  enabled: false                  # 仅控制是否自动定时清理；手动预览/执行总是可用
  statuses: [done, cancelled]     # 任务处于这些状态才纳入清理
  older_than_days: 7              # 任务最近更新距今超过 N 天
  keep_dirty: true                # 工作树有未提交改动时跳过
  auto_run: false                 # 预留：应用启动/定时触发时自动执行
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from . import git_ops

DEFAULT_RULES: dict[str, Any] = {
    "enabled": False,
    "statuses": ["done", "cancelled"],
    "older_than_days": 7,
    "keep_dirty": True,
    "auto_run": False,
}


def normalize_rules(raw: Any) -> dict[str, Any]:
    rules = dict(DEFAULT_RULES)
    if isinstance(raw, dict):
        for k in DEFAULT_RULES:
            if k in raw:
                rules[k] = raw[k]
    try:
        rules["older_than_days"] = max(0, int(rules.get("older_than_days") or 0))
    except (TypeError, ValueError):
        rules["older_than_days"] = 7
    st = rules.get("statuses")
    if not isinstance(st, (list, tuple)):
        rules["statuses"] = list(DEFAULT_RULES["statuses"])
    rules["keep_dirty"] = bool(rules.get("keep_dirty", True))
    rules["enabled"] = bool(rules.get("enabled", False))
    return rules


def _candidate(store, wt, rules: dict[str, Any], now: float) -> dict[str, Any] | None:
    task = store.get_task(wt.task_id)
    if task is None:
        return None
    if task.status not in rules["statuses"]:
        return None
    age_days = max(0.0, (now - float(task.updated_at or 0.0)) / 86400.0)
    if age_days < rules["older_than_days"]:
        return None
    ws = store.get_workspace(wt.workspace_id)
    repo = ws.repo_path if ws is not None else wt.path
    exists = bool(wt.path) and Path(wt.path).is_dir()
    dirty = False
    merged = True
    size = 0
    error = ""
    if exists:
        try:
            dirty = bool(git_ops.status_short(wt.path))
        except Exception as e:  # noqa: BLE001
            error = str(e)
        try:
            merged = git_ops.branch_merged(repo, wt.branch, wt.base_ref or "")
        except Exception:  # noqa: BLE001
            merged = False
        try:
            size = git_ops.dir_size(wt.path)
        except Exception:  # noqa: BLE001
            size = 0
    deletable = bool(exists) and not error
    reason = ""
    if not exists:
        reason = "目录已不存在"
    elif error:
        reason = error[:160]
    elif dirty and rules["keep_dirty"]:
        deletable = False
        reason = "有未提交改动，已跳过"
    return {
        "task_id": task.id,
        "title": task.title,
        "status": task.status,
        "worktree_id": wt.id,
        "path": wt.path,
        "branch": wt.branch,
        "repo": repo,
        "size": size,
        "dirty": dirty,
        "merged": merged,
        "age_days": round(age_days, 1),
        "deletable": deletable,
        "reason": reason,
    }


def preview_cleanup(store, raw_rules: Any = None, now: float | None = None) -> dict[str, Any]:
    rules = normalize_rules(raw_rules)
    now = time.time() if now is None else float(now)
    items: list[dict[str, Any]] = []
    for wt in store.list_worktrees():
        if wt.status != "active":
            continue
        item = _candidate(store, wt, rules, now)
        if item is not None:
            items.append(item)
    items.sort(key=lambda x: x["size"], reverse=True)
    return {
        "ok": True,
        "rules": rules,
        "items": items,
        "deletable_ids": [x["task_id"] for x in items if x["deletable"]],
        "total_bytes": sum(x["size"] for x in items if x["deletable"]),
        "preserved_branches": [x["branch"] for x in items if x["deletable"] and not x["merged"] and x["branch"]],
    }


def run_cleanup(store, raw_rules: Any = None, now: float | None = None, keep_branches: bool = True) -> dict[str, Any]:
    """执行清理：删除可删的工作树目录；已合并分支删除，未合并分支保留。"""
    preview = preview_cleanup(store, raw_rules, now=now)
    removed: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    preserved: list[str] = []
    freed = 0
    for item in preview["items"]:
        if not item["deletable"]:
            continue
        try:
            git_ops.remove_worktree(item["repo"], item["path"], force=not bool(preview["rules"]["keep_dirty"]))
        except git_ops.GitError as e:
            errors.append({"task_id": item["task_id"], "error": str(e)})
            continue
        store.update_worktree(item["worktree_id"], status="removed")
        if item["branch"]:
            if item["merged"] or not keep_branches:
                try:
                    git_ops.delete_branch(item["repo"], item["branch"], force=not item["merged"])
                except git_ops.GitError:
                    preserved.append(item["branch"])
            else:
                preserved.append(item["branch"])
        removed.append(item)
        freed += int(item["size"] or 0)
    return {
        "ok": not errors,
        "removed": removed,
        "removed_ids": [x["task_id"] for x in removed],
        "freed_bytes": freed,
        "preserved_branches": preserved,
        "errors": errors,
    }
