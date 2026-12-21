"""通用 CLI 子进程后端单测：输出流式上报 / stdin 关闭 / 超长行 / 超时终止。"""
from __future__ import annotations

import asyncio
import sys
import time

from voicework.workbench.backends.cli_backend import CliBackend
from voicework.workbench.backends.cli_profiles import CliProfile


def _profile(code: str, parser: str = "plain") -> CliProfile:
    return CliProfile(
        key="test", display="Test", command=sys.executable,
        args_template=["-c", code], parser=parser, terminal_only=False,
    )


def test_cli_backend_streams_output_and_done(tmp_path):
    backend = CliBackend(_profile("print('hello'); print('world')"))
    events: list[tuple[str, dict]] = []
    res = asyncio.run(backend.start("p", str(tmp_path), on_event=lambda k, p: events.append((k, p))))
    assert res.status == "done" and res.exit_code == 0
    text = "".join(str(p.get("delta", "")) for k, p in events if k == "assistant_delta")
    assert "hello" in text and "world" in text


def test_cli_backend_closes_stdin_for_non_terminal(tmp_path):
    """非交互模板下 stdin 应为 DEVNULL：读取 stdin 立即得到 EOF，不会等待。"""
    code = "import sys; data = sys.stdin.read(); print('LEN', len(data))"
    backend = CliBackend(_profile(code))
    events: list[tuple[str, dict]] = []
    t0 = time.time()
    res = asyncio.run(backend.start("p", str(tmp_path), on_event=lambda k, p: events.append((k, p))))
    elapsed = time.time() - t0
    assert res.status == "done" and elapsed < 5
    text = "".join(str(p.get("delta", "")) for k, p in events if k == "assistant_delta")
    assert "LEN 0" in text


def test_cli_backend_handles_huge_single_line(tmp_path):
    """单行超过默认 64KB 的 StreamReader limit 也不应报 LimitOverrunError。"""
    backend = CliBackend(_profile("print('x' * 200000)"))
    events: list[tuple[str, dict]] = []
    res = asyncio.run(backend.start("p", str(tmp_path), on_event=lambda k, p: events.append((k, p))))
    assert res.status == "done" and res.exit_code == 0
    text = "".join(str(p.get("delta", "")) for k, p in events if k == "assistant_delta")
    assert len(text) >= 200000


def test_cli_backend_timeout_kills_process(tmp_path):
    code = "import time; print('started', flush=True); time.sleep(30)"
    backend = CliBackend(_profile(code), timeout_s=0.8)
    events: list[tuple[str, dict]] = []
    t0 = time.time()
    res = asyncio.run(backend.start("p", str(tmp_path), on_event=lambda k, p: events.append((k, p))))
    elapsed = time.time() - t0
    assert res.status == "failed" and "超时" in res.error
    assert elapsed < 8
    assert any(k == "error" and "超时" in str(p.get("message", "")) for k, p in events)
