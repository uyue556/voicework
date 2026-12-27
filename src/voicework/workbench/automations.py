"""定时自动化：预设/简易 cron 调度 + precheck + 运行历史 + 错过宽限。

调度只保存在 workbench.db（automations / automation_runs 表）。到点后在工作区
创建一条普通工作台任务（走 workbench 并发池），完成后通知中心会照常提醒。
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable

from .. import proc

WEEKDAY_LABELS = {"1": "周一", "2": "周二", "3": "周三", "4": "周四", "5": "周五", "6": "周六", "7": "周日"}


# ── 调度计算 ────────────────────────────────────────────────────
def _parse_hhmm(text: str) -> tuple[int, int]:
    try:
        h, m = str(text or "09:00").strip().split(":", 1)
        h, m = int(h), int(m)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m
    except Exception:  # noqa: BLE001
        pass
    return 9, 0


def _parse_weekdays(raw: str) -> set[int]:
    out: set[int] = set()
    for part in str(raw or "").replace("，", ",").split(","):
        part = part.strip()
        if part.isdigit() and 1 <= int(part) <= 7:
            out.add(int(part))
    return out or {1, 2, 3, 4, 5}


def _cron_field(expr: str, lo: int, hi: int) -> set[int]:
    vals: set[int] = set()
    for part in expr.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = max(1, int(s))
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            a, b = part.split("-", 1)
            a, b = int(a), int(b)
        else:
            a = b = int(part)
        vals.update(v for v in range(max(lo, a), min(hi, b) + 1) if (v - a) % step == 0)
    return vals


def _cron_next(expr: str, after: float) -> float | None:
    parts = expr.split()
    if len(parts) != 5:
        return None
    try:
        minutes = _cron_field(parts[0], 0, 59)
        hours = _cron_field(parts[1], 0, 23)
        doms = _cron_field(parts[2], 1, 31)
        months = _cron_field(parts[3], 1, 12)
        dows = {d % 7 for d in _cron_field(parts[4], 0, 7)}  # cron: 0/7=周日
    except Exception:  # noqa: BLE001
        return None
    cur = datetime.fromtimestamp(after).replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = cur + timedelta(days=366)
    while cur <= limit:
        if cur.month not in months:
            # 跳到下个月 1 日 0 点
            nxt_month = (cur.replace(day=1) + timedelta(days=32)).replace(day=1, hour=0, minute=0)
            cur = nxt_month
            continue
        if cur.day not in doms:
            cur = (cur + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        py_dow = (cur.weekday() + 1) % 7  # python Mon=0 → cron Sun=0
        if py_dow not in dows:
            cur = (cur + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if cur.hour not in hours:
            cur = (cur + timedelta(hours=1)).replace(minute=0)
            continue
        if cur.minute not in minutes:
            cur = cur + timedelta(minutes=1)
            continue
        return cur.timestamp()
    return None


def compute_next_run(schedule: str, time_of_day: str = "09:00", weekdays: str = "1,2,3,4,5",
                     after: float | None = None) -> float:
    """计算下一次运行时间戳；无法解析时回退为「明天同一时间」。"""
    after = time.time() if after is None else float(after)
    spec = str(schedule or "daily").strip().lower()
    if spec == "hourly":
        dt = datetime.fromtimestamp(after).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        return dt.timestamp()
    if spec in ("daily", "weekdays", "weekly"):
        h, m = _parse_hhmm(time_of_day)
        allowed = {1, 2, 3, 4, 5} if spec == "weekdays" else (
            _parse_weekdays(weekdays) if spec == "weekly" else {1, 2, 3, 4, 5, 6, 7}
        )
        base = datetime.fromtimestamp(after)
        for add_days in range(0, 15):
            cand = (base + timedelta(days=add_days)).replace(hour=h, minute=m, second=0, microsecond=0)
            if cand.timestamp() > after and (cand.weekday() + 1) in allowed:
                return cand.timestamp()
        return (base + timedelta(days=1)).replace(hour=h, minute=m, second=0, microsecond=0).timestamp()
    # 5 段 cron
    nxt = _cron_next(str(schedule), after)
    if nxt is not None:
        return nxt
    dt = datetime.fromtimestamp(after) + timedelta(days=1)
    return dt.replace(hour=9, minute=0, second=0, microsecond=0).timestamp()


def describe_schedule(schedule: str, time_of_day: str = "09:00", weekdays: str = "1,2,3,4,5") -> str:
    spec = str(schedule or "daily").strip().lower()
    if spec == "hourly":
        return "每小时"
    if spec == "daily":
        return f"每天 {time_of_day}"
    if spec == "weekdays":
        return f"工作日 {time_of_day}"
    if spec == "weekly":
        return "、".join(WEEKDAY_LABELS.get(x, x) for x in sorted(_parse_weekdays(weekdays))) + f" {time_of_day}"
    return f"cron: {schedule}"


# ── 服务 ────────────────────────────────────────────────────────
class AutomationService:
    def __init__(self, store, orchestrator, settings=None, on_change: Callable[[], None] | None = None):
        self._store = store
        self._orch = orchestrator
        self._settings = settings
        self._on_change = on_change
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _cfg(self) -> dict[str, Any]:
        try:
            cfg = self._settings.get("automations") if self._settings is not None else None
        except Exception:  # noqa: BLE001
            cfg = None
        return cfg if isinstance(cfg, dict) else {}

    def _tick_s(self) -> float:
        try:
            return max(2.0, float(self._cfg().get("tick_s", 15) or 15))
        except (TypeError, ValueError):
            return 15.0

    def missed_grace_s(self) -> float:
        try:
            return max(0.0, float(self._cfg().get("missed_grace_minutes", 120) or 120) * 60.0)
        except (TypeError, ValueError):
            return 7200.0

    # ── 生命周期 ────────────────────────────────────────────────
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="voicework-automations")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
        self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                pass
            self._stop.wait(self._tick_s())

    def update_settings(self, settings) -> None:
        self._settings = settings

    # ── CRUD ────────────────────────────────────────────────────
    def create(self, name: str, prompt: str, schedule: str = "daily", time_of_day: str = "09:00",
               weekdays: str = "1,2,3,4,5", workspace_id: str = "", agent_key: str = "",
               model: str = "", precheck: str = "", precheck_timeout: int = 60,
               enabled: bool = False) -> dict[str, Any]:
        nxt = compute_next_run(schedule, time_of_day, weekdays) if enabled else 0.0
        a = self._store.add_automation(
            name, prompt, schedule=schedule, time_of_day=time_of_day, weekdays=weekdays,
            workspace_id=workspace_id, agent_key=agent_key, model=model, precheck=precheck,
            precheck_timeout=precheck_timeout, enabled=enabled, next_run_at=nxt,
        )
        self._changed()
        return a

    def update(self, automation_id: str, **fields: Any) -> dict[str, Any] | None:
        cur = self._store.get_automation(automation_id)
        if cur is None:
            return None
        merged = {**cur, **fields}
        if "enabled" in fields and fields["enabled"]:
            fields["next_run_at"] = compute_next_run(
                merged["schedule"], merged["time_of_day"], merged["weekdays"],
            )
        elif any(k in fields for k in ("schedule", "time_of_day", "weekdays")) and merged.get("enabled"):
            fields["next_run_at"] = compute_next_run(
                merged["schedule"], merged["time_of_day"], merged["weekdays"],
            )
        a = self._store.update_automation(automation_id, **fields)
        self._changed()
        return a

    def delete(self, automation_id: str) -> bool:
        ok = self._store.delete_automation(automation_id)
        self._changed()
        return ok

    def list(self) -> list[dict[str, Any]]:
        out = []
        for a in self._store.list_automations():
            item = dict(a)
            item["schedule_text"] = describe_schedule(a.get("schedule", ""), a.get("time_of_day", ""),
                                                      a.get("weekdays", ""))
            runs = self._store.list_automation_runs(a["id"], limit=1)
            item["last_run"] = runs[0] if runs else None
            out.append(item)
        return out

    def _changed(self) -> None:
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception:  # noqa: BLE001
                pass

    # ── 调度 ────────────────────────────────────────────────────
    def tick(self, now: float | None = None) -> list[str]:
        """检查到期任务；返回本次派发的 automation id 列表。"""
        now = time.time() if now is None else float(now)
        fired: list[str] = []
        for a in self._store.list_automations():
            if not a.get("enabled"):
                continue
            aid = a["id"]
            nxt = float(a.get("next_run_at") or 0.0)
            if nxt <= 0:
                self._store.update_automation(aid, next_run_at=compute_next_run(
                    a["schedule"], a["time_of_day"], a["weekdays"], after=now,
                ))
                continue
            if nxt > now:
                continue
            next_after = compute_next_run(a["schedule"], a["time_of_day"], a["weekdays"], after=now)
            if now - nxt > self.missed_grace_s():
                self._store.update_automation(aid, next_run_at=next_after)
                self._store.add_automation_run(aid, status="skipped_missed", detail="错过运行窗口，已跳过")
                self._changed()
                continue
            self._store.update_automation(aid, next_run_at=next_after, last_run_at=now)
            fired.append(aid)
            threading.Thread(target=self._execute, args=(a, True), daemon=True,
                             name=f"voicework-auto-{aid}").start()
        return fired

    def run_now(self, automation_id: str) -> dict[str, Any]:
        a = self._store.get_automation(automation_id)
        if a is None:
            return {"ok": False, "error": "自动化不存在"}
        threading.Thread(target=self._execute, args=(a, False), daemon=True,
                         name=f"voicework-auto-{automation_id}").start()
        return {"ok": True}

    def _execute(self, a: dict[str, Any], scheduled: bool) -> dict[str, Any]:
        aid = a["id"]
        run = self._store.add_automation_run(aid, status="running")
        try:
            ws = self._store.get_workspace(a.get("workspace_id") or "")
            if ws is None:
                all_ws = self._store.list_workspaces()
                ws = all_ws[0] if all_ws else None
            if ws is None:
                self._finish(run["id"], "failed", detail="没有可用的工作区，请先在工作台添加项目")
                return {"ok": False, "error": "没有可用的工作区"}
            precheck = str(a.get("precheck") or "").strip()
            if scheduled and precheck:
                timeout = max(1, int(a.get("precheck_timeout") or 60))
                try:
                    res = proc.run_hidden(precheck, cwd=ws.repo_path, timeout=timeout, shell=True)
                    if res.returncode != 0:
                        out = (res.stderr or res.stdout or "").strip()[:300]
                        self._finish(run["id"], "skipped_precheck", detail=out or f"退出码 {res.returncode}")
                        self._changed()
                        return {"ok": True, "status": "skipped_precheck"}
                except Exception as e:  # noqa: BLE001
                    self._finish(run["id"], "skipped_precheck", detail=f"precheck 失败：{type(e).__name__}: {e}")
                    self._changed()
                    return {"ok": True, "status": "skipped_precheck"}
            if self._orch is None:
                self._finish(run["id"], "failed", detail="工作台调度器未启动")
                return {"ok": False, "error": "工作台调度器未启动"}
            task = self._orch.create_task(
                ws.id, a.get("name") or "定时任务", a.get("prompt") or "", agent_key=a.get("agent_key") or "",
                model=a.get("model") or "",
            )
            self._finish(run["id"], "dispatched", task_id=task.id, detail=f"已创建工作台任务：{task.title}")
            self._changed()
            return {"ok": True, "status": "dispatched", "task_id": task.id}
        except Exception as e:  # noqa: BLE001
            self._finish(run["id"], "failed", detail=f"{type(e).__name__}: {e}")
            self._changed()
            return {"ok": False, "error": str(e)}

    def _finish(self, run_id: str, status: str, task_id: str = "", detail: str = "") -> None:
        fields: dict[str, Any] = {"status": status, "ended_at": time.time(), "detail": detail}
        if task_id:
            fields["task_id"] = task_id
        self._store.update_automation_run(run_id, **fields)
