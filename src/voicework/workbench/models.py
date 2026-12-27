"""工作台领域模型（dataclass）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# 任务状态
QUEUED = "queued"
PREPARING = "preparing"
RUNNING = "running"
NEEDS_INPUT = "needs_input"
DONE = "done"
FAILED = "failed"
CANCELLED = "cancelled"

TASK_STATUSES = (QUEUED, PREPARING, RUNNING, NEEDS_INPUT, DONE, FAILED, CANCELLED)
ACTIVE_STATUSES = (QUEUED, PREPARING, RUNNING, NEEDS_INPUT)

# 事件类型
EV_STATE = "state"
EV_USER_TEXT = "user_text"
EV_ASSISTANT_DELTA = "assistant_delta"
EV_TOOL_CALL = "tool_call"
EV_TOOL_RESULT = "tool_result"
EV_CONFIRM = "confirm"
EV_CONFIRM_RESULT = "confirm_result"
EV_ERROR = "error"
EV_DONE = "done"
EV_LOG = "log"
EV_SPLIT = "split"
EV_TASK_DELETED = "task_deleted"  # 仅通知监听者，不写入 task_events
EV_WORKTREE_PROGRESS = "worktree_progress"
EV_HOOK_STATUS = "hook_status"    # 外部 agent hook 上报的统一状态（working/blocked/done/error）


@dataclass
class Workspace:
    id: str
    name: str
    repo_path: str
    default_agent: str = "opencode"
    branch_base: str = ""
    created_at: float = 0.0
    default_model: str = ""


@dataclass
class Worktree:
    id: str
    workspace_id: str
    task_id: str
    path: str
    branch: str
    base_ref: str = ""
    status: str = "active"  # active | removed
    created_at: float = 0.0


@dataclass
class Task:
    id: str
    workspace_id: str
    title: str
    prompt: str
    agent_key: str
    status: str = QUEUED
    worktree_id: str = ""
    parent_id: str = ""
    priority: int = 0
    error: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    model: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    base_ref: str = ""


@dataclass
class Run:
    id: str
    task_id: str
    agent_key: str
    session_id: str = ""
    status: str = "running"
    exit_code: int | None = None
    started_at: float = 0.0
    ended_at: float = 0.0


@dataclass
class TaskEvent:
    id: int
    task_id: str
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)
    ts: float = 0.0


@dataclass
class Annotation:
    id: int
    task_id: str
    file_path: str
    line_no: int
    note: str
    created_at: float = 0.0
