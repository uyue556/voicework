"""opencode 后端：复用既有 OpencodeClient / SessionManager / OpencodeRunner。"""
from __future__ import annotations

import asyncio
import shutil
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from ... import proc
from ...agent import events as ev
from ...agent.events import EventBus
from ...opencode import OpencodeClient, OpencodeRunner, SessionManager
from ...opencode.client import DEFAULT_BASE_URL
from .base import AgentBackend, BackendRunResult


def _parse_host_port(base_url: str) -> tuple[str, int]:
    u = urlparse(base_url)
    return (u.hostname or "127.0.0.1"), int(u.port or (443 if u.scheme == "https" else 80))


async def _port_reachable(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass
        return True
    except Exception:  # noqa: BLE001
        return False


async def ensure_service(base_url: str = DEFAULT_BASE_URL, wait_s: float = 12.0) -> tuple[bool, str]:
    """确认 opencode 本机服务可连接；本机地址且未运行时尝试自动 `opencode service start`。"""
    host, port = _parse_host_port(base_url)
    if await _port_reachable(host, port):
        return True, ""
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False, f"无法连接 opencode 服务 {base_url}"
    exe = shutil.which("opencode")
    if exe:
        from ...settings import DATA_DIR

        # 后台静默启动：无窗口、stdin 接 DEVNULL、输出只进日志文件（不走管道，避免守护进程继承句柄卡超时）
        log_path = Path(DATA_DIR) / "logs" / "opencode_service.log"
        try:
            await asyncio.to_thread(
                proc.spawn_daemon, [exe, "service", "start"],
                log_path=log_path, timeout=20,
            )
        except Exception:  # noqa: BLE001
            pass
        deadline = time.time() + wait_s
        while time.time() < deadline:
            if await _port_reachable(host, port):
                return True, ""
            await asyncio.sleep(0.4)
    return False, f"opencode 本机服务未运行（{base_url}）。请先执行 `opencode service start`，然后重试该任务。"


class OpencodeBackend(AgentBackend):
    def __init__(self, settings: Any):
        self._settings = settings
        self._bus = EventBus()
        self._client: OpencodeClient | None = None
        self._sessions: SessionManager | None = None
        self._runner: OpencodeRunner | None = None
        self._on_event: Callable[[str, dict[str, Any]], None] | None = None
        self._error_msg = ""
        self._cancelled = False
        self._session_id = ""

        self._bus.on(ev.EVT_ASSISTANT_DELTA, lambda e: self._emit("assistant_delta", {"delta": e.get("delta", "")}))
        self._bus.on(ev.EVT_TOOL_CALL, lambda e: self._emit("tool_call", {"id": e.get("id", ""), "text": e.get("text", "")}))
        self._bus.on(ev.EVT_TOOL_RESULT, lambda e: self._emit(
            "tool_result", {"id": e.get("id", ""), "text": e.get("text", ""), "ok": bool(e.get("ok", False))}
        ))
        self._bus.on(ev.EVT_CONFIRM, lambda e: self._emit("confirm", {"id": e.get("id", ""), "message": e.get("message", "")}))
        self._bus.on(ev.EVT_ERROR, self._on_error)
        self._bus.on(ev.EVT_STATE, lambda e: self._emit("state", {"state": e.get("state", "")}))

    def _on_error(self, e) -> None:
        msg = str(e.get("message", ""))
        if msg:
            self._error_msg = msg
        self._emit("error", {"message": msg})

    def _emit(self, kind: str, payload: dict[str, Any]) -> None:
        if self._on_event is not None:
            try:
                self._on_event(kind, payload)
            except Exception:  # noqa: BLE001
                pass

    async def start(self, prompt: str, cwd: str, *, session_id: str = "", model: str = "",
                    on_event=None) -> BackendRunResult:
        self._on_event = on_event
        self._error_msg = ""
        self._cancelled = False
        self._session_id = session_id or ""
        model = (model or "").strip()
        if model:
            from ..model_catalog import parse_model_ref

            try:
                prov, mid, variant = parse_model_ref(model)
            except ValueError as e:
                msg = f"模型格式不正确（{model}）：{e}"
                self._error_msg = msg
                self._emit("error", {"message": msg})
                return BackendRunResult("failed", error=msg)
        else:
            prov = mid = variant = ""
        oc = self._settings.get("opencode") or {}
        base_url = str(oc.get("base_url") or DEFAULT_BASE_URL)
        ok, msg = await ensure_service(base_url)
        if not ok:
            self._error_msg = msg
            self._emit("error", {"message": msg})
            return BackendRunResult("failed", error=msg)
        client = OpencodeClient(
            base_url=base_url,
            password_file=oc.get("password_file") or None,
        )
        sessions = SessionManager(
            client,
            workdir=cwd,
            idle_timeout_s=float(oc.get("idle_timeout_s", 300)),
            state_file=None,
        )
        runner = OpencodeRunner(
            client,
            sessions,
            self._bus,
            on_sentence=None,
            permission_timeout_s=1800.0,
        )
        self._client, self._sessions, self._runner = client, sessions, runner
        try:
            if session_id:
                sessions.resume(session_id)
                sid = session_id
            else:
                sid = await sessions.new_session(title=prompt[:40])
            if model:
                try:
                    await client.switch_model(sid, prov, mid, variant)
                except Exception as e:  # noqa: BLE001
                    err = f"设置模型失败（{model}）：{e}"
                    self._error_msg = err
                    self._emit("error", {"message": err})
                    return BackendRunResult("failed", session_id=sid, error=err)
            self._session_id = sid
            await runner.run_with_session(sid, prompt, timeout_s=float(oc.get("task_timeout_s", 3600)))
        except Exception as e:  # noqa: BLE001
            self._error_msg = self._error_msg or f"opencode: {type(e).__name__}: {e}"
            self._emit("error", {"message": self._error_msg})
        finally:
            self._session_id = sessions.session_id or self._session_id
            try:
                await runner.stop()
            except Exception:  # noqa: BLE001
                pass
            self._runner = None
        if self._cancelled:
            return BackendRunResult("cancelled", session_id=self._session_id)
        if self._error_msg:
            return BackendRunResult("failed", session_id=self._session_id, error=self._error_msg)
        return BackendRunResult("done", session_id=self._session_id)

    async def send(self, text: str) -> None:
        if self._client is not None and self._sessions is not None and self._sessions.session_id:
            try:
                await self._client.prompt(self._sessions.session_id, text)
            except Exception:  # noqa: BLE001
                pass

    async def cancel(self) -> None:
        self._cancelled = True
        if self._runner is not None:
            try:
                await self._runner.cancel()
            except Exception:  # noqa: BLE001
                pass

    async def answer_permission(self, request_id: str, decision: str = "once") -> None:
        approved = decision != "reject"
        if self._runner is not None:
            try:
                self._runner.answer_permission(request_id, approved)
            except Exception:  # noqa: BLE001
                pass
        if self._client is not None and self._sessions is not None and self._sessions.session_id:
            try:
                await self._client.reply_permission(self._sessions.session_id, request_id, decision or "once")
            except Exception:  # noqa: BLE001
                pass

    async def close(self) -> None:
        self._runner = None
        self._client = None
        self._sessions = None
