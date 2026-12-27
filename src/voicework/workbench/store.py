"""工作台持久化：SQLite（标准库 sqlite3，WAL）。

默认落在 DATA_DIR/workbench/workbench.db；所有写操作加锁并 commit。
表：workspaces / worktrees / tasks / runs / task_events / annotations / meta。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import models as M
from .models import Annotation, Run, Task, TaskEvent, Workspace, Worktree

_SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    repo_path TEXT NOT NULL,
    default_agent TEXT NOT NULL DEFAULT 'opencode',
    branch_base TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    default_model TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS worktrees (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    path TEXT NOT NULL,
    branch TEXT NOT NULL,
    base_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL,
    title TEXT NOT NULL,
    prompt TEXT NOT NULL,
    agent_key TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    worktree_id TEXT NOT NULL DEFAULT '',
    parent_id TEXT NOT NULL DEFAULT '',
    priority INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    base_ref TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    agent_key TEXT NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'running',
    exit_code INTEGER,
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, id);
CREATE TABLE IF NOT EXISTS annotations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    note TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL DEFAULT '',
    workspace_id TEXT NOT NULL DEFAULT '',
    level TEXT NOT NULL DEFAULT 'done',
    title TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL,
    read INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS automations (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    prompt TEXT NOT NULL,
    schedule TEXT NOT NULL DEFAULT 'daily',
    time_of_day TEXT NOT NULL DEFAULT '09:00',
    weekdays TEXT NOT NULL DEFAULT '1,2,3,4,5',
    workspace_id TEXT NOT NULL DEFAULT '',
    agent_key TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    precheck TEXT NOT NULL DEFAULT '',
    precheck_timeout INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    last_run_at REAL NOT NULL DEFAULT 0,
    next_run_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS automation_runs (
    id TEXT PRIMARY KEY,
    automation_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    started_at REAL NOT NULL,
    ended_at REAL NOT NULL DEFAULT 0,
    task_id TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS memories (
    workspace_id TEXT PRIMARY KEY,
    content TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL DEFAULT 0
);
"""


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


def _now() -> float:
    return time.time()


def _ws(row: sqlite3.Row) -> Workspace:
    return Workspace(
        id=row["id"], name=row["name"], repo_path=row["repo_path"],
        default_agent=row["default_agent"], branch_base=row["branch_base"], created_at=row["created_at"],
        default_model=row["default_model"] if "default_model" in row.keys() else "",
    )


def _wt(row: sqlite3.Row) -> Worktree:
    return Worktree(
        id=row["id"], workspace_id=row["workspace_id"], task_id=row["task_id"], path=row["path"],
        branch=row["branch"], base_ref=row["base_ref"], status=row["status"], created_at=row["created_at"],
    )


def _task(row: sqlite3.Row) -> Task:
    return Task(
        id=row["id"], workspace_id=row["workspace_id"], title=row["title"], prompt=row["prompt"],
        agent_key=row["agent_key"], status=row["status"], worktree_id=row["worktree_id"],
        parent_id=row["parent_id"], priority=row["priority"], error=row["error"],
        created_at=row["created_at"], updated_at=row["updated_at"],
        model=row["model"] if "model" in row.keys() else "",
        base_ref=row["base_ref"] if "base_ref" in row.keys() else "",
    )


def _run(row: sqlite3.Row) -> Run:
    return Run(
        id=row["id"], task_id=row["task_id"], agent_key=row["agent_key"], session_id=row["session_id"],
        status=row["status"], exit_code=row["exit_code"], started_at=row["started_at"], ended_at=row["ended_at"],
    )


def _event(row: sqlite3.Row) -> TaskEvent:
    try:
        payload = json.loads(row["payload"] or "{}")
    except Exception:  # noqa: BLE001
        payload = {}
    return TaskEvent(id=row["id"], task_id=row["task_id"], kind=row["kind"],
                     payload=payload if isinstance(payload, dict) else {}, ts=row["ts"])


def _ann(row: sqlite3.Row) -> Annotation:
    return Annotation(id=row["id"], task_id=row["task_id"], file_path=row["file_path"],
                      line_no=row["line_no"], note=row["note"], created_at=row["created_at"])


class WorkbenchStore:
    def __init__(self, db_path: str | Path | None = None):
        if db_path is None:
            from ..settings import DATA_DIR

            db_path = DATA_DIR / "workbench" / "workbench.db"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._con = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10.0)
        self._con.row_factory = sqlite3.Row
        with self._lock:
            self._con.execute("PRAGMA journal_mode=WAL")
            self._con.executescript(_SCHEMA)
            self._migrate_columns()
            self._con.commit()

    def _migrate_columns(self) -> None:
        """兼容旧库：缺列自动 ALTER TABLE 补列（不丢历史数据）。"""
        self._ensure_column("workspaces", "default_model", "default_model TEXT NOT NULL DEFAULT ''")
        self._ensure_column("tasks", "model", "model TEXT NOT NULL DEFAULT ''")
        self._ensure_column("tasks", "base_ref", "base_ref TEXT NOT NULL DEFAULT ''")

    def _ensure_column(self, table: str, column: str, ddl: str) -> None:
        cols = {r["name"] for r in self._con.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            self._con.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")

    def close(self) -> None:
        with self._lock:
            try:
                self._con.close()
            except Exception:  # noqa: BLE001
                pass

    # ── meta ────────────────────────────────────────────────────
    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._con.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            self._con.commit()

    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    # ── workspaces ──────────────────────────────────────────────
    def add_workspace(self, name: str, repo_path: str, default_agent: str = "opencode", branch_base: str = "",
                      default_model: str = "") -> Workspace:
        ws = Workspace(id=_new_id(), name=name.strip() or Path(repo_path).name or repo_path,
                       repo_path=str(repo_path), default_agent=default_agent or "opencode",
                       branch_base=branch_base or "", created_at=_now(), default_model=default_model or "")
        with self._lock:
            self._con.execute(
                "INSERT INTO workspaces(id, name, repo_path, default_agent, branch_base, created_at, default_model) "
                "VALUES(?,?,?,?,?,?,?)",
                (ws.id, ws.name, ws.repo_path, ws.default_agent, ws.branch_base, ws.created_at, ws.default_model),
            )
            self._con.commit()
        return ws

    def get_workspace(self, workspace_id: str) -> Workspace | None:
        with self._lock:
            row = self._con.execute("SELECT * FROM workspaces WHERE id=?", (workspace_id,)).fetchone()
            return _ws(row) if row else None

    def list_workspaces(self) -> list[Workspace]:
        with self._lock:
            rows = self._con.execute("SELECT * FROM workspaces ORDER BY created_at ASC").fetchall()
            return [_ws(r) for r in rows]

    def update_workspace(self, workspace_id: str, **fields: Any) -> Workspace | None:
        allowed = {"name", "repo_path", "default_agent", "branch_base", "default_model"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if sets:
            with self._lock:
                cols = ", ".join(f"{k}=?" for k in sets)
                self._con.execute(f"UPDATE workspaces SET {cols} WHERE id=?", (*sets.values(), workspace_id))
                self._con.commit()
        return self.get_workspace(workspace_id)

    # ── worktrees ───────────────────────────────────────────────
    def add_worktree(self, workspace_id: str, task_id: str, path: str, branch: str, base_ref: str = "") -> Worktree:
        wt = Worktree(id=_new_id(), workspace_id=workspace_id, task_id=task_id, path=str(path),
                      branch=branch, base_ref=base_ref or "", status="active", created_at=_now())
        with self._lock:
            self._con.execute(
                "INSERT INTO worktrees(id, workspace_id, task_id, path, branch, base_ref, status, created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (wt.id, wt.workspace_id, wt.task_id, wt.path, wt.branch, wt.base_ref, wt.status, wt.created_at),
            )
            self._con.commit()
        return wt

    def get_worktree(self, worktree_id: str) -> Worktree | None:
        with self._lock:
            row = self._con.execute("SELECT * FROM worktrees WHERE id=?", (worktree_id,)).fetchone()
            return _wt(row) if row else None

    def get_worktree_for_task(self, task_id: str) -> Worktree | None:
        with self._lock:
            row = self._con.execute(
                "SELECT * FROM worktrees WHERE task_id=? AND status='active' ORDER BY created_at DESC LIMIT 1",
                (task_id,),
            ).fetchone()
            return _wt(row) if row else None

    def update_worktree(self, worktree_id: str, **fields: Any) -> Worktree | None:
        allowed = {"path", "branch", "base_ref", "status"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if sets:
            with self._lock:
                cols = ", ".join(f"{k}=?" for k in sets)
                self._con.execute(f"UPDATE worktrees SET {cols} WHERE id=?", (*sets.values(), worktree_id))
                self._con.commit()
        return self.get_worktree(worktree_id)

    def list_worktrees(self, workspace_id: str | None = None) -> list[Worktree]:
        with self._lock:
            if workspace_id:
                rows = self._con.execute(
                    "SELECT * FROM worktrees WHERE workspace_id=? ORDER BY created_at DESC", (workspace_id,)
                ).fetchall()
            else:
                rows = self._con.execute("SELECT * FROM worktrees ORDER BY created_at DESC").fetchall()
            return [_wt(r) for r in rows]

    # ── tasks ───────────────────────────────────────────────────
    def create_task(self, workspace_id: str, title: str, prompt: str, agent_key: str,
                    parent_id: str = "", priority: int = 0, model: str = "", base_ref: str = "") -> Task:
        now = _now()
        t = Task(id=_new_id(), workspace_id=workspace_id, title=title.strip() or prompt.strip()[:40] or "未命名任务",
                 prompt=prompt, agent_key=agent_key or "opencode", status=M.QUEUED,
                 parent_id=parent_id or "", priority=int(priority), created_at=now, updated_at=now,
                 model=(model or "").strip(), base_ref=(base_ref or "").strip())
        with self._lock:
            self._con.execute(
                "INSERT INTO tasks(id, workspace_id, title, prompt, agent_key, status, worktree_id, parent_id, "
                "priority, error, created_at, updated_at, model, base_ref) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (t.id, t.workspace_id, t.title, t.prompt, t.agent_key, t.status, t.worktree_id,
                 t.parent_id, t.priority, t.error, t.created_at, t.updated_at, t.model, t.base_ref),
            )
            self._con.commit()
        return t

    def get_task(self, task_id: str) -> Task | None:
        with self._lock:
            row = self._con.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return _task(row) if row else None

    def list_tasks(self, workspace_id: str | None = None, parent_id: str | None = None) -> list[Task]:
        sql = "SELECT * FROM tasks"
        conds: list[str] = []
        args: list[Any] = []
        if workspace_id:
            conds.append("workspace_id=?")
            args.append(workspace_id)
        if parent_id is not None:
            conds.append("parent_id=?")
            args.append(parent_id)
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY created_at DESC"
        with self._lock:
            rows = self._con.execute(sql, args).fetchall()
            return [_task(r) for r in rows]

    def queued_tasks(self) -> list[Task]:
        with self._lock:
            rows = self._con.execute(
                "SELECT * FROM tasks WHERE status=? ORDER BY priority DESC, created_at ASC", (M.QUEUED,)
            ).fetchall()
            return [_task(r) for r in rows]

    def active_task_count(self) -> int:
        with self._lock:
            row = self._con.execute(
                "SELECT COUNT(*) AS c FROM tasks WHERE status IN (?,?,?,?)", M.ACTIVE_STATUSES
            ).fetchone()
            return int(row["c"]) if row else 0

    def update_task(self, task_id: str, **fields: Any) -> Task | None:
        allowed = {"title", "prompt", "agent_key", "status", "worktree_id", "parent_id", "priority", "error", "model",
                   "base_ref"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if sets:
            sets["updated_at"] = _now()
            with self._lock:
                cols = ", ".join(f"{k}=?" for k in sets)
                self._con.execute(f"UPDATE tasks SET {cols} WHERE id=?", (*sets.values(), task_id))
                self._con.commit()
        return self.get_task(task_id)

    def task_tree(self, task_id: str) -> list[Task]:
        """返回任务本身 + 递归全部子孙任务（BFS 顺序）；任务不存在返回 []。"""
        root = self.get_task(task_id)
        if root is None:
            return []
        out: list[Task] = [root]
        seen: set[str] = {root.id}
        queue: list[str] = [root.id]
        while queue:
            pid = queue.pop(0)
            for child in self.list_tasks(parent_id=pid):
                if child.id not in seen:
                    seen.add(child.id)
                    out.append(child)
                    queue.append(child.id)
        return out

    def delete_tasks(self, task_ids: list[str]) -> int:
        """删除任务及其 runs / task_events / annotations / worktrees 记录（单事务）。"""
        ids = [str(x) for x in task_ids if x]
        if not ids:
            return 0
        q = ",".join("?" for _ in ids)
        with self._lock:
            self._con.execute(f"DELETE FROM task_events WHERE task_id IN ({q})", ids)
            self._con.execute(f"DELETE FROM annotations WHERE task_id IN ({q})", ids)
            self._con.execute(f"DELETE FROM runs WHERE task_id IN ({q})", ids)
            self._con.execute(f"DELETE FROM worktrees WHERE task_id IN ({q})", ids)
            cur = self._con.execute(f"DELETE FROM tasks WHERE id IN ({q})", ids)
            self._con.commit()
            return int(cur.rowcount or 0)

    def delete_task(self, task_id: str) -> bool:
        return self.delete_tasks([task_id]) > 0

    def delete_events_from(self, task_id: str, event_id: int) -> int:
        """删除任务中 id >= event_id 的所有事件（回撤提示词及其后续输出）。"""
        with self._lock:
            cur = self._con.execute(
                "DELETE FROM task_events WHERE task_id=? AND id>=?", (task_id, int(event_id))
            )
            self._con.commit()
            return int(cur.rowcount or 0)

    def trim_runs(self, task_id: str, keep_count: int, clear_session: bool = True) -> int:
        """只保留最早的 keep_count 条 run，删除其余；保留的 run 清空 session_id（避免复用旧会话）。"""
        keep = max(0, int(keep_count))
        with self._lock:
            rows = self._con.execute(
                "SELECT id FROM runs WHERE task_id=? ORDER BY started_at ASC, rowid ASC", (task_id,)
            ).fetchall()
            ids = [str(r["id"]) for r in rows]
            removed = 0
            if len(ids) > keep:
                for rid in ids[keep:]:
                    cur = self._con.execute("DELETE FROM runs WHERE id=?", (rid,))
                    removed += int(cur.rowcount or 0)
            if keep > 0 and ids[:keep] and clear_session:
                self._con.execute("UPDATE runs SET session_id='' WHERE task_id=?", (task_id,))
            self._con.commit()
            return removed

    # ── runs ────────────────────────────────────────────────────
    def add_run(self, task_id: str, agent_key: str, session_id: str = "") -> Run:
        r = Run(id=_new_id(), task_id=task_id, agent_key=agent_key, session_id=session_id or "", status="running",
                started_at=_now())
        with self._lock:
            self._con.execute(
                "INSERT INTO runs(id, task_id, agent_key, session_id, status, exit_code, started_at, ended_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (r.id, r.task_id, r.agent_key, r.session_id, r.status, r.exit_code, r.started_at, r.ended_at),
            )
            self._con.commit()
        return r

    def update_run(self, run_id: str, **fields: Any) -> Run | None:
        allowed = {"session_id", "status", "exit_code", "ended_at"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if sets:
            with self._lock:
                cols = ", ".join(f"{k}=?" for k in sets)
                self._con.execute(f"UPDATE runs SET {cols} WHERE id=?", (*sets.values(), run_id))
                self._con.commit()
        with self._lock:
            row = self._con.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            return _run(row) if row else None

    def latest_run(self, task_id: str) -> Run | None:
        with self._lock:
            row = self._con.execute(
                "SELECT * FROM runs WHERE task_id=? ORDER BY started_at DESC, rowid DESC LIMIT 1", (task_id,)
            ).fetchone()
            return _run(row) if row else None

    def list_runs(self, task_id: str) -> list[Run]:
        with self._lock:
            rows = self._con.execute("SELECT * FROM runs WHERE task_id=? ORDER BY started_at ASC", (task_id,)).fetchall()
            return [_run(r) for r in rows]

    # ── events ──────────────────────────────────────────────────
    def append_event(self, task_id: str, kind: str, payload: dict[str, Any] | None = None) -> TaskEvent:
        ts = _now()
        text = json.dumps(payload or {}, ensure_ascii=False)
        with self._lock:
            cur = self._con.execute(
                "INSERT INTO task_events(task_id, kind, payload, ts) VALUES(?,?,?,?)", (task_id, kind, text, ts)
            )
            self._con.commit()
            eid = int(cur.lastrowid)
        return TaskEvent(id=eid, task_id=task_id, kind=kind, payload=dict(payload or {}), ts=ts)

    def list_events(self, task_id: str, after_id: int = 0, limit: int | None = None) -> list[TaskEvent]:
        sql = "SELECT * FROM task_events WHERE task_id=? AND id>? ORDER BY id ASC"
        args: list[Any] = [task_id, int(after_id)]
        if limit:
            sql += " LIMIT ?"
            args.append(int(limit))
        with self._lock:
            rows = self._con.execute(sql, args).fetchall()
            return [_event(r) for r in rows]

    # ── annotations ─────────────────────────────────────────────
    def add_annotation(self, task_id: str, file_path: str, line_no: int, note: str) -> Annotation:
        ts = _now()
        with self._lock:
            cur = self._con.execute(
                "INSERT INTO annotations(task_id, file_path, line_no, note, created_at) VALUES(?,?,?,?,?)",
                (task_id, file_path, int(line_no), note.strip(), ts),
            )
            self._con.commit()
            aid = int(cur.lastrowid)
        return Annotation(id=aid, task_id=task_id, file_path=file_path, line_no=int(line_no),
                          note=note.strip(), created_at=ts)

    def list_annotations(self, task_id: str) -> list[Annotation]:
        with self._lock:
            rows = self._con.execute(
                "SELECT * FROM annotations WHERE task_id=? ORDER BY file_path, line_no, id", (task_id,)
            ).fetchall()
            return [_ann(r) for r in rows]

    def delete_annotation(self, annotation_id: int) -> bool:
        with self._lock:
            cur = self._con.execute("DELETE FROM annotations WHERE id=?", (int(annotation_id),))
            self._con.commit()
            return cur.rowcount > 0

    # ── notifications ───────────────────────────────────────────
    def add_notification(self, task_id: str, workspace_id: str, level: str, title: str, text: str) -> int:
        with self._lock:
            cur = self._con.execute(
                "INSERT INTO notifications(task_id, workspace_id, level, title, text, ts, read) VALUES(?,?,?,?,?,?,0)",
                (task_id or "", workspace_id or "", level or "done", title or "", text or "", _now()),
            )
            self._con.commit()
            return int(cur.lastrowid)

    def list_notifications(self, limit: int = 100, unread_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM notifications"
        if unread_only:
            sql += " WHERE read=0"
        sql += " ORDER BY id DESC LIMIT ?"
        with self._lock:
            rows = self._con.execute(sql, (int(limit),)).fetchall()
            return [dict(r) for r in rows]

    def unread_notification_count(self, workspace_id: str | None = None) -> int:
        sql = "SELECT COUNT(*) AS c FROM notifications WHERE read=0"
        args: list[Any] = []
        if workspace_id:
            sql += " AND workspace_id=?"
            args.append(workspace_id)
        with self._lock:
            row = self._con.execute(sql, args).fetchone()
            return int(row["c"]) if row else 0

    def mark_notifications_read(self, ids: list[int] | None = None, task_id: str = "", all_: bool = False) -> int:
        with self._lock:
            if all_:
                cur = self._con.execute("UPDATE notifications SET read=1 WHERE read=0")
            elif ids:
                q = ",".join("?" for _ in ids)
                cur = self._con.execute(f"UPDATE notifications SET read=1 WHERE id IN ({q})", [int(i) for i in ids])
            elif task_id:
                cur = self._con.execute("UPDATE notifications SET read=1 WHERE task_id=?", (task_id,))
            else:
                return 0
            self._con.commit()
            return int(cur.rowcount or 0)

    # ── automations ─────────────────────────────────────────────
    def add_automation(self, name: str, prompt: str, schedule: str = "daily", time_of_day: str = "09:00",
                       weekdays: str = "1,2,3,4,5", workspace_id: str = "", agent_key: str = "",
                       model: str = "", precheck: str = "", precheck_timeout: int = 60,
                       enabled: bool = False, next_run_at: float = 0.0) -> dict[str, Any]:
        aid = _new_id()
        now = _now()
        with self._lock:
            self._con.execute(
                "INSERT INTO automations(id, name, prompt, schedule, time_of_day, weekdays, workspace_id, agent_key, "
                "model, precheck, precheck_timeout, enabled, created_at, last_run_at, next_run_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (aid, name.strip() or "未命名自动化", prompt, schedule, time_of_day, weekdays, workspace_id,
                 agent_key, model, precheck, int(precheck_timeout), 1 if enabled else 0, now, 0.0, float(next_run_at)),
            )
            self._con.commit()
        return self.get_automation(aid) or {}

    def get_automation(self, automation_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._con.execute("SELECT * FROM automations WHERE id=?", (automation_id,)).fetchone()
            return dict(row) if row else None

    def list_automations(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._con.execute("SELECT * FROM automations ORDER BY created_at DESC").fetchall()
            return [dict(r) for r in rows]

    def update_automation(self, automation_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {"name", "prompt", "schedule", "time_of_day", "weekdays", "workspace_id", "agent_key", "model",
                   "precheck", "precheck_timeout", "enabled", "last_run_at", "next_run_at"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if "enabled" in sets:
            sets["enabled"] = 1 if sets["enabled"] else 0
        if sets:
            with self._lock:
                cols = ", ".join(f"{k}=?" for k in sets)
                self._con.execute(f"UPDATE automations SET {cols} WHERE id=?", (*sets.values(), automation_id))
                self._con.commit()
        return self.get_automation(automation_id)

    def delete_automation(self, automation_id: str) -> bool:
        with self._lock:
            self._con.execute("DELETE FROM automation_runs WHERE automation_id=?", (automation_id,))
            cur = self._con.execute("DELETE FROM automations WHERE id=?", (automation_id,))
            self._con.commit()
            return int(cur.rowcount or 0) > 0

    def add_automation_run(self, automation_id: str, status: str = "running", task_id: str = "",
                           detail: str = "") -> dict[str, Any]:
        rid = _new_id()
        now = _now()
        with self._lock:
            self._con.execute(
                "INSERT INTO automation_runs(id, automation_id, status, started_at, ended_at, task_id, detail) "
                "VALUES(?,?,?,?,?,?,?)",
                (rid, automation_id, status, now, 0.0, task_id, detail),
            )
            self._con.commit()
        return {"id": rid, "automation_id": automation_id, "status": status, "started_at": now, "ended_at": 0.0,
                "task_id": task_id, "detail": detail}

    def update_automation_run(self, run_id: str, **fields: Any) -> None:
        allowed = {"status", "ended_at", "task_id", "detail"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if sets:
            with self._lock:
                cols = ", ".join(f"{k}=?" for k in sets)
                self._con.execute(f"UPDATE automation_runs SET {cols} WHERE id=?", (*sets.values(), run_id))
                self._con.commit()

    def list_automation_runs(self, automation_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._con.execute(
                "SELECT * FROM automation_runs WHERE automation_id=? ORDER BY started_at DESC LIMIT ?",
                (automation_id, int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]

    # ── long-term memory ────────────────────────────────────────
    def get_memory(self, workspace_id: str) -> str:
        with self._lock:
            row = self._con.execute("SELECT content FROM memories WHERE workspace_id=?", (workspace_id,)).fetchone()
            return str(row["content"]) if row else ""

    def set_memory(self, workspace_id: str, content: str) -> None:
        with self._lock:
            self._con.execute(
                "INSERT INTO memories(workspace_id, content, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(workspace_id) DO UPDATE SET content=excluded.content, updated_at=excluded.updated_at",
                (workspace_id, content or "", _now()),
            )
            self._con.commit()
