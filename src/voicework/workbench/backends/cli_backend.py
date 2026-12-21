"""通用 CLI 子进程后端：按 CliProfile 启动命令并流式上报输出。"""
from __future__ import annotations

import asyncio
import os
import subprocess
from typing import Any, Callable

from .base import AgentBackend, BackendRunResult
from .cli_profiles import CliProfile, build_args, extract_session_id, parse_stream_json_line


class CliBackend(AgentBackend):
    MAX_LINE_BYTES = 10 * 1024 * 1024

    def __init__(self, profile: CliProfile, timeout_s: float = 600.0):
        self.profile = profile
        self.timeout_s = float(timeout_s or 600.0)
        self._proc: asyncio.subprocess.Process | None = None
        self._on_event: Callable[[str, dict[str, Any]], None] | None = None
        self._cancelled = False
        self._session_id = ""
        self._stderr_tail: list[str] = []

    def _emit(self, kind: str, payload: dict[str, Any]) -> None:
        if self._on_event is not None:
            try:
                self._on_event(kind, payload)
            except Exception:  # noqa: BLE001
                pass

    async def start(self, prompt: str, cwd: str, *, session_id: str = "", model: str = "",
                    on_event=None) -> BackendRunResult:
        self._on_event = on_event
        self._cancelled = False
        self._session_id = session_id or ""
        self._stderr_tail = []
        args = build_args(self.profile, prompt, model)
        env = os.environ.copy()
        env.update(self.profile.env)
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        # 非交互模板的 prompt 已通过参数传入：stdin 直接给 DEVNULL，避免 claude 等 CLI 等待 stdin 3 秒
        stdin = asyncio.subprocess.PIPE if self.profile.terminal_only else asyncio.subprocess.DEVNULL
        try:
            proc = await asyncio.create_subprocess_exec(
                self.profile.command, *args,
                cwd=str(cwd) if cwd else None,
                stdin=stdin,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                limit=self.MAX_LINE_BYTES,
                **kwargs,
            )
        except FileNotFoundError:
            err = f"未找到 {self.profile.command} 命令"
            self._emit("error", {"message": err})
            return BackendRunResult("failed", error=err)
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
            self._emit("error", {"message": err})
            return BackendRunResult("failed", error=err)
        self._proc = proc
        if self.profile.terminal_only:
            self._emit("log", {
                "text": f"[终端交互模式] 已启动 {self.profile.command}；自动注入 prompt 需在 workbench.cli_profiles 配置命令模板",
            })

        async def read_stdout() -> None:
            assert proc.stdout is not None
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if self.profile.parser == "stream-json":
                    sid = extract_session_id(line)
                    if sid:
                        self._session_id = sid
                    for kind, payload in parse_stream_json_line(line):
                        self._emit(kind, payload)
                elif line.strip():
                    self._emit("assistant_delta", {"delta": line + "\n"})

        async def read_stderr() -> None:
            assert proc.stderr is not None
            while True:
                raw = await proc.stderr.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.strip():
                    self._stderr_tail.append(line)
                    self._stderr_tail = self._stderr_tail[-20:]
                    self._emit("log", {"text": line})

        exit_code: int | None = None
        try:
            await asyncio.wait_for(asyncio.gather(read_stdout(), read_stderr()), timeout=self.timeout_s)
            exit_code = await proc.wait()
        except asyncio.TimeoutError:
            try:
                await self.cancel()
            except Exception:  # noqa: BLE001
                pass
            err = f"{self.profile.command} 执行超时（{int(self.timeout_s)}s），已终止进程"
            self._emit("error", {"message": err})
            return BackendRunResult("failed", session_id=self._session_id, error=err)
        except asyncio.CancelledError:
            try:
                await self.cancel()
            except Exception:  # noqa: BLE001
                pass
            raise
        except Exception:
            try:
                await self.cancel()
            except Exception:  # noqa: BLE001
                pass
            raise
        finally:
            self._proc = None
        if self._cancelled:
            return BackendRunResult("cancelled", exit_code=exit_code, session_id=self._session_id)
        if exit_code != 0:
            tail = " / ".join(self._stderr_tail[-3:]) if self._stderr_tail else ""
            err = f"{self.profile.command} 退出码 {exit_code}" + (f": {tail[:300]}" if tail else "")
            self._emit("error", {"message": err})
            return BackendRunResult("failed", exit_code=exit_code, session_id=self._session_id, error=err)
        return BackendRunResult("done", exit_code=0, session_id=self._session_id)

    async def send(self, text: str) -> None:
        proc = self._proc
        if proc is not None and proc.stdin is not None and proc.returncode is None:
            try:
                proc.stdin.write((text.rstrip("\n") + "\n").encode("utf-8"))
                await proc.stdin.drain()
            except Exception:  # noqa: BLE001
                pass

    async def cancel(self) -> None:
        self._cancelled = True
        proc = self._proc
        if proc is None or proc.returncode is not None:
            return
        try:
            if os.name == "nt":
                killer = await asyncio.create_subprocess_exec(
                    "taskkill", "/PID", str(proc.pid), "/T", "/F",
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                await killer.wait()
            else:
                proc.terminate()
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    async def close(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            await self.cancel()
