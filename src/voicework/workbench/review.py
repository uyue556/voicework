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
    files: list[str] = []
    try:
        files = git_ops.changed_files(wt.path, wt.base_ref)
        git_ops.stage_all(wt.path)
        commit_hash = git_ops.commit(wt.path, message.strip())
    except git_ops.GitError as e:
        return {"ok": False, "error": str(e), "stage": "commit", "files": files, "message": message.strip()}
    return {"ok": True, "commit": commit_hash, "files": files}


# ── 提交失败 → Fix with AI ──────────────────────────────────────
def fix_commit_with_ai(orchestrator, store, task_id: str, message: str, error: str) -> dict[str, Any]:
    """把失败输出、暂存文件与提交说明交给 Agent 修复（只让修复，不绕过 hook、不自动提交推送）。"""
    task = store.get_task(task_id)
    if task is None:
        return {"ok": False, "error": "任务不存在"}
    wt = store.get_worktree(task.worktree_id) if task.worktree_id else None
    if wt is None or wt.status != "active":
        return {"ok": False, "error": "该任务没有活动工作树"}
    try:
        files = git_ops.changed_files(wt.path, wt.base_ref)
    except git_ops.GitError:
        files = []
    prompt = (
        "上次提交失败了。请修复导致提交失败的问题（例如 pre-commit hook 报错、格式/类型检查未通过），"
        "不要绕过或禁用 hook，不要自行执行 git commit / git push。修好后简要说明改了什么。\n\n"
        f"原提交说明：{message or '(空)'}\n"
        f"失败输出：\n{(error or '').strip()[:3000]}\n\n"
        f"当前变更文件：{', '.join(files[:40]) or '(无)'}"
    )
    t = orchestrator.follow_up(task_id, prompt)
    if t is None:
        return {"ok": False, "error": "任务不存在"}
    return {"ok": True, "task_id": task_id, "prompt": prompt}


# ── 推送 / PR ───────────────────────────────────────────────────
def _task_wt(store, task_id: str):
    task = store.get_task(task_id)
    if task is None:
        return None, None, "任务不存在"
    wt = store.get_worktree(task.worktree_id) if task.worktree_id else None
    if wt is None or wt.status != "active":
        return task, None, "该任务没有活动工作树"
    if not Path(wt.path).is_dir():
        return task, None, "工作树目录不存在"
    return task, wt, ""


def push_task(store, task_id: str, force_with_lease: bool = False) -> dict[str, Any]:
    task, wt, err = _task_wt(store, task_id)
    if err:
        return {"ok": False, "error": err}
    try:
        info = git_ops.push_branch(wt.path, force_with_lease=force_with_lease)
    except git_ops.GitError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, **info}


def _gh(args: list[str], cwd: str, timeout: float = 60.0):
    import shutil

    from .. import proc

    if not shutil.which("gh"):
        return None, "未找到 GitHub CLI（gh）。请安装 gh 并执行 gh auth login"
    try:
        res = proc.run_hidden(["gh", *args], cwd=cwd, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        return None, f"调用 gh 失败：{type(e).__name__}: {e}"
    return res, ""


def draft_pr_details(store, task_id: str) -> dict[str, Any]:
    """用任务标题 + 提交摘要 + diff 统计生成 PR 标题/描述草稿（不调用 LLM，稳定可预期）。"""
    task, wt, err = _task_wt(store, task_id)
    if err:
        return {"ok": False, "error": err}
    title = (task.title or "").strip() or f"voicework: {wt.branch}"
    try:
        stat = git_ops.diff_stat(wt.path, wt.base_ref)
    except git_ops.GitError:
        stat = ""
    body = (
        f"## 做了什么\n{task.prompt.strip()[:800]}\n\n"
        f"## 分支\n`{wt.branch}`\n\n"
        f"## 变更统计\n```\n{stat[:1500] or '(无)'}\n```\n\n"
        "由 voicework 工作台生成。"
    )
    return {"ok": True, "title": title[:120], "body": body, "branch": wt.branch, "base": wt.base_ref or ""}


def create_pr_task(store, task_id: str, title: str = "", body: str = "", draft: bool = True,
                   base: str = "") -> dict[str, Any]:
    task, wt, err = _task_wt(store, task_id)
    if err:
        return {"ok": False, "error": err}
    if not git_ops.has_upstream(wt.path):
        return {"ok": False, "error": "分支尚未推送，请先点击「推送分支」"}
    details = draft_pr_details(store, task_id)
    title = (title or "").strip() or str(details.get("title") or wt.branch)
    if not (body or "").strip():
        body = str(details.get("body") or "")
    args = ["pr", "create", "--title", title, "--body", body, "--head", wt.branch]
    base_ref = (base or wt.base_ref or "").strip()
    if base_ref and git_ops.branch_exists(wt.path, base_ref):
        args += ["--base", base_ref]
    if draft:
        args.append("--draft")
    res, gerr = _gh(args, wt.path, timeout=90)
    if res is None:
        return {"ok": False, "error": gerr}
    if res.returncode != 0:
        return {"ok": False, "error": (res.stderr or res.stdout or "创建 PR 失败").strip()[:400]}
    return {"ok": True, "url": (res.stdout or "").strip().splitlines()[-1] if res.stdout.strip() else "",
            "title": title, "draft": bool(draft)}


def pr_feedback_text(store, task_id: str) -> dict[str, Any]:
    """读取当前分支 PR 的失败 checks 与评审意见，拼成给 Agent 的反馈文本。"""
    task, wt, err = _task_wt(store, task_id)
    if err:
        return {"ok": False, "error": err}
    res, gerr = _gh(
        ["pr", "view", "--json", "number,url,state,reviewDecision,statusCheckRollup,reviews,comments"],
        wt.path, timeout=60,
    )
    if res is None:
        return {"ok": False, "error": gerr}
    if res.returncode != 0:
        return {"ok": False, "error": (res.stderr or res.stdout or "读取 PR 失败").strip()[:400]}
    import json

    try:
        data = json.loads(res.stdout or "{}")
    except Exception:  # noqa: BLE001
        return {"ok": False, "error": "无法解析 gh 输出"}
    lines: list[str] = [f"PR #{data.get('number', '?')} 的检查/评审反馈（{data.get('url', '')}）："]
    checks = data.get("statusCheckRollup") or []
    failed = []
    for c in checks:
        concl = str(c.get("conclusion") or c.get("state") or "").upper()
        if concl in ("FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED"):
            name = c.get("name") or c.get("context") or "check"
            detail = str(c.get("detailsUrl") or c.get("targetUrl") or c.get("description") or "")[:200]
            failed.append(f"- [失败] {name} {detail}".strip())
    if failed:
        lines.append("失败的检查：")
        lines.extend(failed[:20])
    for c in data.get("comments") or []:
        body = str(c.get("body") or "").strip()
        if body:
            lines.append(f"- 评论（{c.get('author', {}).get('login', '?') if isinstance(c.get('author'), dict) else '?'}）：{body[:500]}")
    for r in data.get("reviews") or []:
        state = str(r.get("state") or "")
        body = str(r.get("body") or "").strip()
        if body and state in ("CHANGES_REQUESTED", "COMMENTED"):
            lines.append(f"- 评审（{state}，{r.get('author', {}).get('login', '?') if isinstance(r.get('author'), dict) else '?'}）：{body[:500]}")
    if len(lines) == 1:
        return {"ok": True, "text": "", "url": data.get("url", ""), "state": data.get("state", ""),
                "message": "PR 当前没有失败的检查或新评审意见"}
    return {"ok": True, "text": "\n".join(lines), "url": data.get("url", ""), "state": data.get("state", "")}


def send_pr_feedback(orchestrator, store, task_id: str) -> dict[str, Any]:
    info = pr_feedback_text(store, task_id)
    if not info.get("ok"):
        return info
    text = str(info.get("text") or "").strip()
    if not text:
        return {"ok": False, "error": info.get("message") or "没有可发送的反馈"}
    prompt = "以下是 PR 的 CI 失败与评审意见，请逐条修复并说明处理结果：\n\n" + text
    t = orchestrator.follow_up(task_id, prompt)
    if t is None:
        return {"ok": False, "error": "任务不存在"}
    return {"ok": True, "text": prompt, "url": info.get("url", "")}
