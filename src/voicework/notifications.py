"""通知中心：把工作台任务事件归并为「需要你 / 完成了 / 失败了」三类通知。

- 持久化到 workbench.db 的 notifications 表（重启后未读仍在）；
- 工作区静音只影响桌面通知 / 语音播报，不影响未读计数；
- 通过回调 on_change()（任何变化）与 on_notify(record)（新通知）通知 UI 层。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .workbench import models as M

LEVEL_NEEDS_INPUT = "needs_input"
LEVEL_DONE = "done"
LEVEL_FAILED = "failed"
LEVELS = (LEVEL_NEEDS_INPUT, LEVEL_DONE, LEVEL_FAILED)

LEVEL_LABEL = {LEVEL_NEEDS_INPUT: "需要你", LEVEL_DONE: "已完成", LEVEL_FAILED: "失败"}

_DEDUPE_SECONDS = 5.0


class NotificationCenter:
    def __init__(
        self,
        store,
        settings=None,
        on_change: Callable[[], None] | None = None,
        on_notify: Callable[[dict[str, Any]], None] | None = None,
    ):
        self._store = store
        self._settings = settings
        self._on_change = on_change
        self._on_notify = on_notify
        self._lock = threading.Lock()
        self._last: dict[tuple[str, str], float] = {}

    def update_settings(self, settings) -> None:
        self._settings = settings

    def _cfg(self) -> dict[str, Any]:
        try:
            cfg = self._settings.get("notifications") if self._settings is not None else None
            if cfg is None and hasattr(self._settings, "__getitem__"):
                cfg = self._settings["notifications"]  # type: ignore[index]
        except Exception:  # noqa: BLE001
            cfg = None
        return cfg if isinstance(cfg, dict) else {}

    def _muted_file(self):
        from pathlib import Path

        try:
            return Path(self._store.db_path).parent / "notifications_muted.json"
        except Exception:  # noqa: BLE001
            return None

    def _muted_workspaces(self) -> set[str]:
        raw = self._cfg().get("muted_workspaces") or []
        out = {str(x) for x in raw} if isinstance(raw, (list, tuple, set)) else set()
        fp = self._muted_file()
        if fp is not None and fp.is_file():
            try:
                import json

                data = json.loads(fp.read_text(encoding="utf-8") or "[]")
                if isinstance(data, list):
                    out.update(str(x) for x in data)
            except Exception:  # noqa: BLE001
                pass
        return out

    def is_muted(self, workspace_id: str) -> bool:
        return bool(workspace_id) and workspace_id in self._muted_workspaces()

    def set_muted(self, workspace_id: str, muted: bool) -> None:
        """静音/取消静音工作区（持久化到数据目录 notifications_muted.json）。"""
        if not workspace_id:
            return
        current = self._muted_workspaces()
        (current.add if muted else current.discard)(workspace_id)
        fp = self._muted_file()
        if fp is not None:
            try:
                import json

                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(json.dumps(sorted(current), ensure_ascii=False), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
        if self._on_change is not None:
            self._on_change()

    # ── 事件入口 ────────────────────────────────────────────────
    def handle_event(self, task_id: str, kind: str, payload: dict[str, Any] | None = None) -> dict[str, Any] | None:
        payload = payload or {}
        level = ""
        text = ""
        if kind == M.EV_CONFIRM:
            level = LEVEL_NEEDS_INPUT
            text = str(payload.get("message") or payload.get("title") or "需要你确认或补充输入")
        elif kind == M.EV_STATE:
            if str(payload.get("state") or "") == M.NEEDS_INPUT:
                level = LEVEL_NEEDS_INPUT
                text = "需要你确认或补充输入"
        elif kind == M.EV_HOOK_STATUS:
            st = str(payload.get("state") or "")
            if st == "blocked":
                level = LEVEL_NEEDS_INPUT
                text = str(payload.get("message") or payload.get("blocked_kind") or "Agent 在等你确认")
            elif st in ("done", "idle"):
                kind_stop = True  # noqa: F841
                level = LEVEL_DONE
                text = "Agent 已完成这一轮"
            elif st == "error":
                level = LEVEL_FAILED
                text = str(payload.get("message") or "Agent 报告错误")
        elif kind == M.EV_DONE:
            st = str(payload.get("status") or "")
            if st == M.DONE:
                level = LEVEL_DONE
                text = "任务完成"
            elif st == M.FAILED:
                level = LEVEL_FAILED
                text = str(payload.get("error") or "任务失败")
        if not level:
            return None
        return self.notify_task(task_id, level, text)

    def notify_task(self, task_id: str, level: str, text: str = "") -> dict[str, Any] | None:
        store = self._store
        if store is None or level not in LEVELS:
            return None
        task = store.get_task(task_id) if task_id else None
        title = task.title if task is not None else "voicework"
        ws_id = task.workspace_id if task is not None else ""
        now = time.time()
        key = (task_id, level)
        with self._lock:
            last = self._last.get(key, 0.0)
            is_dup = (now - last) < _DEDUPE_SECONDS
            if is_dup:
                return None
            self._last[key] = now
        # 同一任务同一级别已有未读时不再重复堆积
        try:
            for n in store.list_notifications(limit=20, unread_only=True):
                if n.get("task_id") == task_id and n.get("level") == level:
                    return None
            nid = store.add_notification(task_id, ws_id, level, title, text)
        except Exception:  # noqa: BLE001
            return None
        rec = {"id": nid, "task_id": task_id, "workspace_id": ws_id, "level": level,
               "title": title, "text": text, "ts": now, "read": 0, "muted": self.is_muted(ws_id)}
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception:  # noqa: BLE001
                pass
        if self._on_notify is not None:
            try:
                self._on_notify(rec)
            except Exception:  # noqa: BLE001
                pass
        return rec

    # ── 查询/已读 ───────────────────────────────────────────────
    def unread_count(self, workspace_id: str | None = None) -> int:
        try:
            return int(self._store.unread_notification_count(workspace_id))
        except Exception:  # noqa: BLE001
            return 0

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        try:
            rows = self._store.list_notifications(limit=limit)
        except Exception:  # noqa: BLE001
            return []
        muted = self._muted_workspaces()
        for r in rows:
            r["muted"] = bool(r.get("workspace_id")) and r["workspace_id"] in muted
        return rows

    def mark_read(self, ids: list[int] | None = None, task_id: str = "", all_: bool = False) -> int:
        try:
            n = self._store.mark_notifications_read(ids=ids, task_id=task_id, all_=all_)
        except Exception:  # noqa: BLE001
            return 0
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception:  # noqa: BLE001
                pass
        return n
