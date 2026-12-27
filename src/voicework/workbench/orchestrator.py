"""工作台编排调度器：任务队列 + 并发池 + Agent 后端驱动 + 事件持久化。

所有后端/任务执行在独立 asyncio 事件循环线程中运行；公开方法线程安全，
可被 Qt 主线程直接调用。事件通过 on_event(task_id, kind, payload) 回调通知外部。
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import git_ops
from . import models as M
from . import worktree_setup
from .backends import BackendRunResult, create_backend


def _parse_subtasks(raw: str) -> list[dict[str, Any]]:
    text = (raw or "").strip()
    if not text:
        return []
    if "[" in text and "]" in text:
        text = text[text.index("["): text.rindex("]") + 1]
    try:
        data = json.loads(text)
    except Exception:  # noqa: BLE001
        return []
    if isinstance(data, dict):
        data = data.get("tasks") or data.get("subtasks") or []
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict) and (item.get("title") or item.get("prompt")):
            out.append(item)
    return out


class WorkbenchOrchestrator:
    def __init__(
        self,
        store,
        settings,
        on_event: Callable[[str, str, dict[str, Any]], None] | None = None,
        backend_factory: Callable[[str, Any], Any] | None = None,
    ):
        self._store = store
        self._settings = settings
        self._listeners: list[Callable[[str, str, dict[str, Any]], None]] = []
        if on_event is not None:
            self._listeners.append(on_event)
        self._backend_factory = backend_factory or create_backend
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._running: dict[str, asyncio.Task] = {}
        self._backends: dict[str, Any] = {}
        self._deleting: set[str] = set()
        self._retracting: set[str] = set()
        self._stopping = False
        self.hook_server = None  # agents.hooks.HookServer（由 app 注入）

    def attach_hook_server(self, server) -> None:
        self.hook_server = server
        if server is not None:
            server.on_event = self._on_hook_event

    def _on_hook_event(self, task_id: str, _kind: str, info: dict[str, Any]) -> None:
        """Hook 服务线程回调：把外部 agent 状态映射进任务时间线。"""
        task = self._store.get_task(task_id)
        if task is None:
            return
        state = str(info.get("state") or "")
        base = {"state": state, "message": info.get("message") or "", "tool": info.get("tool") or "",
                "agent": info.get("agent") or "", "blocked_kind": info.get("blocked_kind") or "",
                "request_id": info.get("request_id") or "", "source": "hook"}
        if state == "blocked":
            self._store.update_task(task_id, status=M.NEEDS_INPUT)
            self._emit(task_id, M.EV_CONFIRM, {
                "id": info.get("request_id") or "", "message": info.get("message") or "Agent 在等你确认",
                "source": "hook", "agent": info.get("agent") or "", "tool": info.get("tool") or "",
                "blocked_kind": info.get("blocked_kind") or "",
            })
            self._emit(task_id, M.EV_STATE, {"state": M.NEEDS_INPUT})
            return
        if state == "working" and task.status == M.NEEDS_INPUT:
            self._store.update_task(task_id, status=M.RUNNING)
            self._emit(task_id, M.EV_STATE, {"state": M.RUNNING})
        if state in ("working", "done", "error"):
            self._emit(task_id, M.EV_HOOK_STATUS, base)

    # ── 生命周期 ────────────────────────────────────────────────
    def add_listener(self, fn: Callable[[str, str, dict[str, Any]], None]) -> None:
        self._listeners.append(fn)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopping = False
        self._ready.clear()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop_main, daemon=True, name="workbench-loop")
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def _loop_main(self) -> None:
        assert self._loop is not None
        asyncio.set_event_loop(self._loop)
        self._ready.set()
        self._loop.run_forever()
        try:
            pending = [t for t in asyncio.all_tasks(self._loop) if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        except Exception:  # noqa: BLE001
            pass
        try:
            self._loop.close()
        except Exception:  # noqa: BLE001
            pass

    def stop(self) -> None:
        loop = self._loop
        if loop is None or not loop.is_running():
            self._loop = None
            self._thread = None
            return
        try:
            asyncio.run_coroutine_threadsafe(self._shutdown(), loop).result(timeout=2.0)
        except Exception:  # noqa: BLE001
            pass
        try:
            loop.call_soon_threadsafe(loop.stop)
        except Exception:  # noqa: BLE001
            pass
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._loop = None
        self._thread = None

    async def _shutdown(self) -> None:
        self._stopping = True
        for b in list(self._backends.values()):
            try:
                await b.cancel()
            except Exception:  # noqa: BLE001
                pass
        for t in list(self._running.values()):
            t.cancel()
        await asyncio.sleep(0.05)

    def update_settings(self, settings) -> None:
        self._settings = settings

    # ── 配置/工具 ───────────────────────────────────────────────
    def _wb(self) -> dict[str, Any]:
        try:
            cfg = self._settings.get("workbench") if self._settings is not None else None
        except Exception:  # noqa: BLE001
            cfg = None
        return cfg if isinstance(cfg, dict) else {}

    def _notify(self, task_id: str, kind: str, payload: dict[str, Any] | None = None) -> None:
        """仅通知监听者（不写入 task_events）。"""
        data = payload or {}
        for fn in list(self._listeners):
            try:
                fn(task_id, kind, data)
            except Exception:  # noqa: BLE001
                pass

    def _emit(self, task_id: str, kind: str, payload: dict[str, Any] | None = None) -> None:
        data = payload or {}
        try:
            self._store.append_event(task_id, kind, data)
        except Exception:  # noqa: BLE001
            pass
        self._notify(task_id, kind, data)

    def _loop_alive(self) -> bool:
        return self._loop is not None and self._loop.is_running()

    def _schedule_pump(self) -> None:
        if not self._loop_alive():
            return
        try:
            self._loop.call_soon_threadsafe(self._kick_pump)
        except Exception:  # noqa: BLE001
            pass

    def _kick_pump(self) -> None:
        if self._loop is None:
            return
        asyncio.ensure_future(self._pump())

    # ── 公开任务 API（线程安全）──────────────────────────────────
    def create_task(self, workspace_id: str, title: str, prompt: str, agent_key: str = "",
                    parent_id: str = "", priority: int = 0, model: str = "", base_ref: str = ""):
        ws = self._store.get_workspace(workspace_id)
        if ws is None:
            raise ValueError("工作区不存在")
        key = (agent_key or "").strip() or ws.default_agent or str(self._wb().get("default_agent") or "opencode")
        task = self._store.create_task(
            workspace_id, title, prompt, key, parent_id=parent_id, priority=priority, model=model or "",
            base_ref=base_ref or "",
        )
        self._emit(task.id, M.EV_STATE, {"state": M.QUEUED})
        self._schedule_pump()
        return task

    def cancel_task(self, task_id: str) -> None:
        if not self._loop_alive():
            return
        asyncio.run_coroutine_threadsafe(self._cancel_task(task_id), self._loop)

    def answer_permission(self, task_id: str, request_id: str, decision: str = "once") -> None:
        if not self._loop_alive():
            return
        asyncio.run_coroutine_threadsafe(self._answer_permission(task_id, request_id, decision), self._loop)

    def retry_task(self, task_id: str):
        task = self._store.get_task(task_id)
        if task is None:
            return None
        if task.status in M.ACTIVE_STATUSES:
            return task
        self._store.update_task(task_id, status=M.QUEUED, error="")
        self._emit(task_id, M.EV_STATE, {"state": M.QUEUED})
        self._schedule_pump()
        return self._store.get_task(task_id)

    def follow_up(self, task_id: str, text: str):
        task = self._store.get_task(task_id)
        if task is None or not (text or "").strip():
            return None
        self._store.update_task(task_id, prompt=text.strip(), status=M.QUEUED, error="")
        self._emit(task_id, M.EV_STATE, {"state": M.QUEUED})
        self._schedule_pump()
        return self._store.get_task(task_id)

    def remove_worktree(self, task_id: str, force: bool = False) -> dict[str, Any]:
        task = self._store.get_task(task_id)
        if task is None:
            return {"ok": False, "error": "任务不存在"}
        wt = self._store.get_worktree_for_task(task_id)
        if wt is None:
            return {"ok": False, "error": "该任务没有活动工作树"}
        ws = self._store.get_workspace(task.workspace_id)
        repo = ws.repo_path if ws else wt.path
        if Path(wt.path).exists():
            try:
                git_ops.remove_worktree(repo, wt.path, force=force)
            except git_ops.GitError as e:
                return {"ok": False, "error": str(e), "needs_force": not force}
        self._store.update_worktree(wt.id, status="removed")
        self._emit(task_id, M.EV_LOG, {"text": f"已移除工作树：{wt.path}"})
        return {"ok": True}

    def delete_task(self, task_id: str, timeout: float = 15.0) -> dict[str, Any]:
        """删除任务（一键清理）：先取消运行中任务、强制移除活动 worktree，再级联删除记录。"""
        if self._store.get_task(task_id) is None:
            return {"ok": False, "error": "任务不存在"}
        if not self._loop_alive():
            ids = [t.id for t in self._store.task_tree(task_id)]
            err = self._remove_task_worktrees(ids)
            if err:
                return {"ok": False, "error": err}
            self._store.delete_tasks(ids)
            self._notify(task_id, M.EV_TASK_DELETED, {"ids": ids})
            return {"ok": True, "deleted_ids": ids}
        try:
            fut = asyncio.run_coroutine_threadsafe(self._delete_task(task_id), self._loop)
            return fut.result(timeout=timeout)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def _remove_task_worktrees(self, ids: list[str]) -> str:
        """强制移除这些任务的活动 worktree；失败返回错误文本（此时不删库）。"""
        id_set = set(ids)
        for wt in self._store.list_worktrees():
            if wt.task_id not in id_set or wt.status != "active":
                continue
            if not wt.path or not Path(wt.path).exists():
                continue
            task = self._store.get_task(wt.task_id)
            ws = self._store.get_workspace(task.workspace_id) if task is not None else None
            repo = ws.repo_path if ws is not None else wt.path
            try:
                git_ops.remove_worktree(repo, wt.path, force=True)
            except git_ops.GitError as e:
                return f"移除工作树失败（{wt.path}）：{e}"
        return ""

    async def _delete_task(self, task_id: str) -> dict[str, Any]:
        tasks = self._store.task_tree(task_id)
        if not tasks:
            return {"ok": False, "error": "任务不存在"}
        ids = [t.id for t in tasks]
        self._deleting.update(ids)
        try:
            for tid in ids:
                task = self._store.get_task(tid)
                if task is None or task.status not in M.ACTIVE_STATUSES:
                    continue
                await self._cancel_task(tid)
                at = self._running.get(tid)
                if at is not None and not at.done():
                    try:
                        await asyncio.wait({at}, timeout=5.0)
                    except Exception:  # noqa: BLE001
                        pass
                self._running.pop(tid, None)
                self._backends.pop(tid, None)
            err = self._remove_task_worktrees(ids)
            if err:
                return {"ok": False, "error": err}
            self._store.delete_tasks(ids)
            self._notify(task_id, M.EV_TASK_DELETED, {"ids": ids})
            return {"ok": True, "deleted_ids": ids}
        finally:
            self._deleting.difference_update(ids)

    def retract_prompt(self, task_id: str, event_id: int, timeout: float = 10.0) -> dict[str, Any]:
        """回撤工作台某条用户提示词及之后的全部输出；运行中先取消，不撤销工作树文件改动。"""
        if self._store.get_task(task_id) is None:
            return {"ok": False, "error": "任务不存在"}
        if not self._loop_alive():
            return self._apply_prompt_retract(task_id, event_id)
        try:
            fut = asyncio.run_coroutine_threadsafe(self._retract_prompt(task_id, event_id), self._loop)
            return fut.result(timeout=timeout)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def _apply_prompt_retract(self, task_id: str, event_id: int) -> dict[str, Any]:
        """存储层回撤：截断事件、裁剪 runs、恢复 task.prompt 与状态。"""
        store = self._store
        task = store.get_task(task_id)
        if task is None:
            return {"ok": False, "error": "任务不存在"}
        events = store.list_events(task_id)
        target = next((e for e in events if e.id == int(event_id)), None)
        if target is None:
            return {"ok": False, "error": "提示词事件不存在"}
        if target.kind != M.EV_USER_TEXT or target.payload.get("backfill"):
            return {"ok": False, "error": "只能回撤用户提示词"}
        text = str(target.payload.get("text", ""))
        store.delete_events_from(task_id, target.id)
        remaining_events = store.list_events(task_id)
        prompts = [
            e for e in remaining_events
            if e.kind == M.EV_USER_TEXT and not e.payload.get("backfill")
        ]
        store.trim_runs(task_id, len(prompts), clear_session=True)
        status_map = {"done": M.DONE, "failed": M.FAILED, "cancelled": M.CANCELLED}
        new_status = M.CANCELLED
        for e in reversed(remaining_events):
            if e.kind == M.EV_DONE:
                st = str(e.payload.get("status", ""))
                if st in status_map:
                    new_status = status_map[st]
                break
        new_prompt = str(prompts[-1].payload.get("text", "")) if prompts else ""
        store.update_task(task_id, status=new_status, error="", prompt=new_prompt)
        return {
            "ok": True,
            "task_id": task_id,
            "event_id": target.id,
            "text": text,
            "remaining_prompts": len(prompts),
            "status": new_status,
        }

    async def _retract_prompt(self, task_id: str, event_id: int) -> dict[str, Any]:
        task = self._store.get_task(task_id)
        if task is None:
            return {"ok": False, "error": "任务不存在"}
        self._retracting.add(task_id)
        try:
            if task.status in M.ACTIVE_STATUSES:
                await self._cancel_task(task_id)
                at = self._running.get(task_id)
                if at is not None and not at.done():
                    try:
                        await asyncio.wait({at}, timeout=5.0)
                    except Exception:  # noqa: BLE001
                        pass
                self._running.pop(task_id, None)
                self._backends.pop(task_id, None)
            return self._apply_prompt_retract(task_id, event_id)
        finally:
            self._retracting.discard(task_id)

    def split_task(self, task_id: str, timeout: float = 60.0) -> dict[str, Any]:
        if not self._loop_alive():
            return {"ok": False, "error": "工作台调度器未启动"}
        try:
            fut = asyncio.run_coroutine_threadsafe(self._split_task(task_id), self._loop)
            return fut.result(timeout=timeout)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def wait_for(self, task_id: str, statuses: tuple[str, ...], timeout: float = 10.0):
        deadline = time.time() + timeout
        task = self._store.get_task(task_id)
        while time.time() < deadline:
            task = self._store.get_task(task_id)
            if task is not None and task.status in statuses:
                return task
            time.sleep(0.02)
        return task

    # ── 调度核心 ────────────────────────────────────────────────
    async def _pump(self) -> None:
        if self._stopping or self._loop is None:
            return
        limit = max(1, int(self._wb().get("max_parallel", 2) or 2))
        for tid in [t for t, at in self._running.items() if at.done()]:
            self._running.pop(tid, None)
        while len(self._running) < limit:
            queued = [
                t for t in self._store.queued_tasks()
                if t.id not in self._running and t.id not in self._deleting and t.id not in self._retracting
            ]
            if not queued:
                break
            task = queued[0]
            self._store.update_task(task.id, status=M.PREPARING)
            self._emit(task.id, M.EV_STATE, {"state": M.PREPARING})
            atask = asyncio.ensure_future(self._run_task(task.id))
            self._running[task.id] = atask
            atask.add_done_callback(lambda _t: self._schedule_pump())

    async def _prepare_worktree(self, task):
        """在工作线程里创建 worktree 并铺设共享/拷贝文件，期间推送进度事件。"""
        return await asyncio.to_thread(self._prepare_worktree_sync, task)

    def _prepare_worktree_sync(self, task):
        ws = self._store.get_workspace(task.workspace_id)
        if ws is None:
            raise RuntimeError("工作区不存在")
        wb = self._wb()
        cwd = ws.repo_path
        if not bool(wb.get("auto_create_worktree", True)):
            return "", cwd
        if not git_ops.is_git_repo(ws.repo_path):
            return "", cwd
        wt = self._store.get_worktree_for_task(task.id)
        if wt is not None and Path(wt.path).is_dir():
            return wt.id, wt.path
        base = (getattr(task, "base_ref", "") or "").strip() or ws.branch_base or git_ops.base_ref(ws.repo_path)
        prefix = str(wb.get("branch_prefix") or "voicework/")
        branch = f"{prefix}{task.id[:8]}"
        root = wb.get("worktree_root") or ""
        if root:
            root_path = Path(root)
        else:
            from ..settings import DATA_DIR

            root_path = DATA_DIR / "worktrees"
        wt_path = root_path / task.id
        self._emit(task.id, M.EV_WORKTREE_PROGRESS, {"stage": "creating", "text": f"正在创建 worktree（基于 {base}）…"})
        git_ops.create_worktree(ws.repo_path, wt_path, branch, base)
        try:
            shared = wb.get("shared_directories") or []
            if isinstance(shared, str):
                shared = [s.strip() for s in shared.split(",") if s.strip()]
            setup = worktree_setup.apply_worktree_setup(ws.repo_path, wt_path, extra_shared=shared)
            n_copy, n_link = len(setup.get("copied") or []), len(setup.get("linked") or [])
            if n_copy or n_link or setup.get("errors"):
                self._emit(task.id, M.EV_WORKTREE_PROGRESS, {
                    "stage": "setup",
                    "text": f"已应用 worktree 初始化：拷贝 {n_copy} 项，共享 {n_link} 项"
                            + (f"，{len(setup['errors'])} 项失败" if setup.get("errors") else ""),
                    "summary": setup,
                })
        except Exception as e:  # noqa: BLE001
            self._emit(task.id, M.EV_WORKTREE_PROGRESS, {"stage": "setup", "text": f"worktree 初始化设置失败：{e}"})
        wt = self._store.add_worktree(ws.id, task.id, str(wt_path), branch, base)
        self._store.update_task(task.id, worktree_id=wt.id)
        self._emit(task.id, M.EV_WORKTREE_PROGRESS, {"stage": "ready", "text": f"worktree 就绪：{branch}"})
        return wt.id, wt.path

    def _compose_prompt(self, task) -> str:
        """把工作区长期记忆作为参考前置到任务提示词（不改动任务记录里的原始 prompt）。"""
        try:
            mem = (self._store.get_memory(task.workspace_id) or "").strip()
        except Exception:  # noqa: BLE001
            mem = ""
        if not mem:
            return task.prompt
        return f"## 项目长期记忆（由 voicework 维护，仅供参考）\n{mem}\n\n## 任务\n{task.prompt}"

    async def _run_task(self, task_id: str) -> None:
        store = self._store
        run = None
        backend = None
        result: BackendRunResult
        try:
            task = store.get_task(task_id)
            if task is None or task.status != M.PREPARING:
                return
            _, cwd = await self._prepare_worktree(task)
            task = store.get_task(task_id)
            assert task is not None
            agent_key = task.agent_key
            ws = store.get_workspace(task.workspace_id)
            effective_model = (task.model or "").strip()
            if not effective_model and ws is not None and task.agent_key == ws.default_agent:
                effective_model = (ws.default_model or "").strip()
            prev = store.latest_run(task_id)
            session_id = ""
            if prev is not None and prev.agent_key == agent_key and prev.session_id:
                session_id = prev.session_id
            run = store.add_run(task_id, agent_key, session_id=session_id)
            store.update_task(task_id, status=M.RUNNING, error="")
            self._emit(task_id, M.EV_STATE, {"state": M.RUNNING, "model": effective_model})
            self._emit(task_id, M.EV_USER_TEXT, {"text": task.prompt})
            backend = self._backend_factory(agent_key, self._settings)
            extra = {"VOICEWORK_TASK_ID": task_id}
            try:
                if self.hook_server is not None and hasattr(self.hook_server, "hook_url"):
                    extra["VOICEWORK_HOOK_URL"] = self.hook_server.hook_url(agent_key)
            except Exception:  # noqa: BLE001
                pass
            try:
                backend.extra_env = extra
            except Exception:  # noqa: BLE001
                pass
            self._backends[task_id] = backend

            def _on_event(kind: str, payload: dict[str, Any]) -> None:
                self._handle_backend_event(task_id, kind, payload)

            result = await backend.start(
                self._compose_prompt(task), cwd, session_id=session_id, model=effective_model, on_event=_on_event,
            )
        except asyncio.CancelledError:
            result = BackendRunResult("cancelled")
        except Exception as e:  # noqa: BLE001
            result = BackendRunResult("failed", error=f"{type(e).__name__}: {e}")
            if task_id not in self._deleting and task_id not in self._retracting:
                try:
                    self._emit(task_id, M.EV_ERROR, {"message": result.error})
                except Exception:  # noqa: BLE001
                    pass

        # 收尾
        self._backends.pop(task_id, None)
        if backend is not None:
            try:
                await backend.close()
            except Exception:  # noqa: BLE001
                pass
        if task_id in self._deleting or task_id in self._retracting or store.get_task(task_id) is None:
            return  # 任务已被删除/回撤：不回写任何记录/事件
        final_status = {"done": M.DONE, "failed": M.FAILED, "cancelled": M.CANCELLED}.get(result.status, M.FAILED)
        try:
            if run is not None:
                store.update_run(
                    run.id, status=final_status, exit_code=result.exit_code,
                    session_id=result.session_id or run.session_id, ended_at=time.time(),
                )
            store.update_task(task_id, status=final_status, error=result.error or "")
            self._emit(task_id, M.EV_DONE, {
                "status": final_status,
                "exit_code": result.exit_code,
                "error": result.error or "",
                "session_id": result.session_id or "",
            })
            self._emit(task_id, M.EV_STATE, {"state": final_status})
        except Exception:  # noqa: BLE001
            pass

    def _handle_backend_event(self, task_id: str, kind: str, payload: dict[str, Any]) -> None:
        if task_id in self._deleting or task_id in self._retracting or self._store.get_task(task_id) is None:
            return
        if kind == "confirm":
            self._store.update_task(task_id, status=M.NEEDS_INPUT)
            self._emit(task_id, M.EV_CONFIRM, payload)
            self._emit(task_id, M.EV_STATE, {"state": M.NEEDS_INPUT})
        elif kind == "error":
            self._emit(task_id, M.EV_ERROR, payload)
        elif kind == "state":
            return  # 状态由编排器统一流转
        else:
            self._emit(task_id, kind, payload)

    async def _cancel_task(self, task_id: str) -> None:
        task = self._store.get_task(task_id)
        if task is None:
            return
        backend = self._backends.get(task_id)
        if backend is not None:
            try:
                await backend.cancel()
            except Exception:  # noqa: BLE001
                pass
            return
        at = self._running.get(task_id)
        if at is not None and not at.done():
            at.cancel()
            return
        if task.status in (M.QUEUED, M.PREPARING):
            self._store.update_task(task_id, status=M.CANCELLED)
            self._emit(task_id, M.EV_DONE, {"status": M.CANCELLED, "exit_code": None, "error": ""})
            self._emit(task_id, M.EV_STATE, {"state": M.CANCELLED})

    async def _answer_permission(self, task_id: str, request_id: str, decision: str) -> None:
        backend = self._backends.get(task_id)
        if backend is not None:
            try:
                await backend.answer_permission(request_id, decision)
            except Exception:  # noqa: BLE001
                pass
        # Hook 服务里阻塞等待的请求：用语音/HUD 的决定放行
        if self.hook_server is not None and request_id:
            try:
                self.hook_server.resolve(request_id, decision in ("once", "always", "allow"))
            except Exception:  # noqa: BLE001
                pass
        task = self._store.get_task(task_id)
        if task is not None and task.status == M.NEEDS_INPUT:
            self._store.update_task(task_id, status=M.RUNNING)
            self._emit(task_id, M.EV_STATE, {"state": M.RUNNING})
        self._emit(task_id, M.EV_CONFIRM_RESULT, {"id": request_id, "decision": decision})

    async def _split_task(self, task_id: str) -> dict[str, Any]:
        task = self._store.get_task(task_id)
        if task is None:
            return {"ok": False, "error": "任务不存在"}
        if task.status in M.ACTIVE_STATUSES:
            return {"ok": False, "error": "任务尚未结束，请等待完成或先取消后再拆分"}
        llm_cfg = {}
        try:
            llm_cfg = self._settings.llm if self._settings is not None else {}
        except Exception:  # noqa: BLE001
            llm_cfg = {}
        if not ((llm_cfg or {}).get("api_key") or os.environ.get("DEEPSEEK_API_KEY")):
            return {"ok": False, "error": "LLM API Key 未配置，请在 设置 → 模型服务 填写"}
        ask = (
            "你是任务规划助手。把下面的开发任务拆分为 2 到 5 个可并行执行的子任务，"
            "每个子任务要有清晰标题和可直接交给 coding agent 的完整提示词。"
            "只输出 JSON 数组，不要输出其它文字，格式："
            '[{"title": "…", "prompt": "…", "agent_key": "可选"}]。\n\n'
            f"原任务标题：{task.title}\n原任务描述：{task.prompt}"
        )
        try:
            raw = await self._ask_llm([{"role": "user", "content": ask}])
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"调用 LLM 失败：{type(e).__name__}: {e}"}
        items = _parse_subtasks(raw)
        if not items:
            return {"ok": False, "error": "模型返回无法解析为子任务列表"}
        children = []
        for it in items[:5]:
            title = str(it.get("title") or "").strip() or "子任务"
            prompt = str(it.get("prompt") or "").strip() or title
            agent = str(it.get("agent_key") or task.agent_key or "opencode").strip()
            child = self._store.create_task(
                task.workspace_id, title, prompt, agent, parent_id=task_id, model=task.model or "",
            )
            self._emit(child.id, M.EV_STATE, {"state": M.QUEUED})
            children.append(child)
        self._emit(task_id, M.EV_SPLIT, {"count": len(children), "child_ids": [c.id for c in children]})
        self._schedule_pump()
        return {"ok": True, "tasks": [c.id for c in children]}

    async def _ask_llm(self, messages: list[dict[str, Any]]) -> str:
        """可被子类/测试覆写的 LLM 调用。"""
        from ..brain.llm import LLMClient

        client = LLMClient(self._settings)
        parts: list[str] = []
        async for delta in client.chat_stream(messages):
            parts.append(delta)
        return "".join(parts)
