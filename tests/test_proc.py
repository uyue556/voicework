"""统一隐藏窗口子进程工具（voicework.proc）单测 + 源码静态守护。"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from pathlib import Path

import pytest

from voicework import proc

WINDOWS = os.name == "nt"


# ── 隐藏参数 ──────────────────────────────────────────────────
@pytest.mark.skipif(not WINDOWS, reason="Windows 专用参数")
def test_hidden_kwargs_windows_flags():
    kw = proc.hidden_kwargs()
    assert kw["creationflags"] & proc.subprocess.CREATE_NO_WINDOW
    assert kw["close_fds"] is True
    si = kw["startupinfo"]
    assert si.dwFlags & proc.subprocess.STARTF_USESHOWWINDOW
    assert si.wShowWindow == proc.subprocess.SW_HIDE
    kw2 = proc.hidden_kwargs(new_group=True)
    assert kw2["creationflags"] & proc.subprocess.CREATE_NEW_PROCESS_GROUP


def test_hidden_kwargs_posix_branch(monkeypatch):
    monkeypatch.setattr(proc.os, "name", "posix")
    kw = proc.hidden_kwargs()
    assert kw == {"close_fds": True}
    kw2 = proc.hidden_kwargs(new_group=True)
    assert kw2 == {"close_fds": True, "start_new_session": True}


# ── 命令解析 / shim 引用 ───────────────────────────────────────
def test_quote_cmd_arg_and_shim_tokens():
    assert proc._quote_cmd_arg("a b") == '"a b"'
    assert proc._quote_cmd_arg('say "hi" & bye') == '"say \\"hi\\" & bye"'
    line = proc._shim_tokens(r"C:\Program Files\x\claude.cmd", ["-p", "a&b"])
    assert line == r'"C:\Program Files\x\claude.cmd" "-p" "a&b"'


def test_build_sync_command_shim_vs_exe(monkeypatch):
    def fake_resolve(cmd: str) -> str:
        return {"claude": r"C:\npm\claude.cmd", "codex": r"C:\bin\codex.exe"}.get(cmd, cmd)

    monkeypatch.setattr(proc, "resolve_command", fake_resolve)
    monkeypatch.setattr(proc, "is_batch", lambda exe: exe.lower().endswith((".cmd", ".bat")))
    monkeypatch.setattr(proc.os, "name", "nt")
    monkeypatch.setenv("COMSPEC", r"C:\Windows\system32\cmd.exe")

    shim = proc.build_sync_command(["claude", "-p", "hello world"])
    assert isinstance(shim, str)
    assert shim.startswith(r'"C:\Windows\system32\cmd.exe" /d /s /c "')
    assert r'"C:\npm\claude.cmd" "-p" "hello world"' in shim

    plain = proc.build_sync_command(["codex", "exec"])
    assert plain == [r"C:\bin\codex.exe", "exec"]


def test_resolve_command_existing_file(tmp_path):
    exe = tmp_path / "my tool.exe"
    exe.write_text("x", encoding="utf-8")
    assert Path(proc.resolve_command(str(exe))) == exe


# ── 同步运行 ──────────────────────────────────────────────────
def test_run_hidden_captures_output():
    res = proc.run_hidden(
        [sys.executable, "-c", "import sys; print('hello'); sys.stderr.write('warn')"],
        timeout=20,
    )
    assert res.returncode == 0
    assert res.stdout == "hello\n"
    assert res.stderr == "warn"


def test_run_hidden_log_path_and_rotation(tmp_path):
    log = tmp_path / "logs" / "child.log"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"x" * (proc._MAX_LOG_BYTES + 1))  # 超过上限，触发轮转
    res = proc.spawn_daemon(
        [sys.executable, "-c", "import sys; print('out1'); sys.stderr.write('err1')"],
        log_path=log, timeout=20,
    )
    assert res.returncode == 0 and res.stdout is None
    old = log.with_name(log.name + ".old")
    assert old.is_file() and old.stat().st_size > proc._MAX_LOG_BYTES
    text = log.read_text(encoding="utf-8", errors="replace")
    assert "out1" in text and "err1" in text


@pytest.mark.skipif(not WINDOWS, reason="需要 Windows cmd shim")
def test_run_hidden_cmd_shim_metachars(tmp_path):
    shim = tmp_path / "hello shim.cmd"
    shim.write_text("@echo off\r\necho ARGS: %*\r\nexit /b 0\r\n", encoding="ascii")
    res = proc.run_hidden([str(shim), "hello world", "x&y"], timeout=20)
    assert res.returncode == 0
    assert '"hello world"' in res.stdout and '"x&y"' in res.stdout


# ── 长生命周期 / 异步 ─────────────────────────────────────────
def test_popen_hidden_pipe_roundtrip(tmp_path):
    code = (
        "import sys\n"
        "for line in sys.stdin:\n"
        "    print('ECHO:' + line.strip(), flush=True)\n"
    )
    p = proc.popen_hidden(
        [sys.executable, "-u", "-c", code], cwd=tmp_path, stdin=proc.subprocess.PIPE,
        text=True, encoding="utf-8", bufsize=1,
    )
    try:
        assert p.stdin is not None and p.stdout is not None
        p.stdin.write("ping\n")
        p.stdin.flush()
        line = p.stdout.readline().strip()
        assert line == "ECHO:ping"
        p.stdin.close()
        assert p.wait(timeout=15) == 0
    finally:
        if p.poll() is None:
            p.kill()


def test_async_exec_hidden_roundtrip(tmp_path):
    code = "import sys; data = sys.stdin.read(); print('LEN', len(data)); print('x' * 200000)"
    async def run():
        p = await proc.async_exec_hidden(
            [sys.executable, "-u", "-c", code], cwd=tmp_path, limit=10 * 1024 * 1024,
        )
        out, err = await p.communicate(b"")
        return p.returncode, out.decode("utf-8"), err.decode("utf-8")

    rc, out, err = asyncio.run(run())
    assert rc == 0 and err == ""
    assert "LEN 0" in out and len(out) > 200000


@pytest.mark.skipif(not WINDOWS, reason="需要 Windows cmd shim")
def test_async_exec_hidden_cmd_shim(tmp_path):
    shim = tmp_path / "async shim.cmd"
    shim.write_text("@echo off\r\necho ARGS: %*\r\nexit /b 0\r\n", encoding="ascii")

    async def run():
        p = await proc.async_exec_hidden([str(shim), "a&b", "two words"])
        out, err = await p.communicate()
        return p.returncode, out.decode("ascii", "replace"), err.decode("ascii", "replace")

    rc, out, err = asyncio.run(run())
    assert rc == 0
    assert '"a&b"' in out and '"two words"' in out


# ── 静态守护：禁止在 proc.py 之外直接拉起子进程 ────────────────
_FORBIDDEN = (
    re.compile(r"subprocess\.(?:run|Popen|call|check_call|check_output|getoutput|getstatusoutput)\s*\("),
    re.compile(r"asyncio\.create_subprocess_(?:exec|shell)\s*\("),
    re.compile(r"os\.(?:system|popen|startfile)\s*\("),
)


def test_no_raw_subprocess_outside_proc_module():
    pkg_dir = Path(proc.__file__).resolve().parent
    offenders: list[str] = []
    for py in sorted(pkg_dir.rglob("*.py")):
        if py.name == "proc.py":
            continue
        text = py.read_text(encoding="utf-8", errors="replace")
        for pat in _FORBIDDEN:
            for m in pat.finditer(text):
                line_no = text.count("\n", 0, m.start()) + 1
                offenders.append(f"{py.relative_to(pkg_dir)}:{line_no}: {m.group(0)}")
    assert not offenders, "必须通过 voicework.proc 启动子进程：\n" + "\n".join(offenders)
