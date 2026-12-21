"""审查与提交辅助：行内批注拼接反馈、提交说明、任务 diff、本地 commit。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from . import git_ops
from .models import Annotation


def build_feedback_text(annotations: list[Annotation]) -> str:
    lines = ["请根据以下代码审查意见修改："]
    for a in annotations:
        lines.append(f"- {a.file_path}:{a.line_no}  {a.note}")
    return "\n".join(lines)


def draft_commit_message(task_title: str, changed_files: list[str] | None = None) -> str:
    head = f"voicework: {(task_title or '').strip() or '任务变更'}"
    if changed_files:
        body = "\n".join(f"- {f}" for f in changed_files[:30])
        return f"{head}\n\n{body}"
    return head


def task_diff(store, task_id: str, context: int = 3) -> dict[str, Any]:
    """返回任务的 worktree diff：{ok, diff, files, stat, error}。"""
    task = store.get_task(task_id)
    if task is None:
        return {"ok": False, "diff": "", "files": [], "stat": "", "error": "任务不存在"}
    wt = store.get_worktree(task.worktree_id) if task.worktree_id else None
    if wt is None or wt.status != "active":
        return {"ok": True, "diff": "", "files": [], "stat": "", "error": ""}
    if not wt.path or not Path(wt.path).is_dir():
        return {"ok": False, "diff": "", "files": [], "stat": "", "error": "工作树目录不存在"}
    try:
        files = git_ops.changed_files(wt.path, wt.base_ref)
        stat = git_ops.diff_stat(wt.path, wt.base_ref)
        diff = git_ops.diff_unified(wt.path, wt.base_ref, context=context)
    except git_ops.GitError as e:
        return {"ok": False, "diff": "", "files": [], "stat": "", "error": str(e)}
    return {"ok": True, "diff": diff, "files": files, "stat": stat, "error": ""}


def send_feedback(orchestrator, store, task_id: str) -> dict[str, Any]:
    """把该任务的全部行内批注拼成反馈，作为 follow_up 追加给任务。"""
    anns = store.list_annotations(task_id)
    if not anns:
        return {"ok": False, "error": "暂无批注"}
    text = build_feedback_text(anns)
    task = orchestrator.follow_up(task_id, text)
    if task is None:
        return {"ok": False, "error": "任务不存在"}
    return {"ok": True, "text": text}


def commit_task(store, task_id: str, message: str) -> dict[str, Any]:
    """在工作树上 stage 全部改动并本地提交（不 push）。"""
    task = store.get_task(task_id)
    if task is None:
        return {"ok": False, "error": "任务不存在"}
    wt = store.get_worktree(task.worktree_id) if task.worktree_id else None
    if wt is None or wt.status != "active":
        return {"ok": False, "error": "该任务没有可提交的工作树"}
    if not (message or "").strip():
        return {"ok": False, "error": "提交说明不能为空"}
    try:
        files = git_ops.changed_files(wt.path, wt.base_ref)
        git_ops.stage_all(wt.path)
        commit_hash = git_ops.commit(wt.path, message.strip())
    except git_ops.GitError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "commit": commit_hash, "files": files}
