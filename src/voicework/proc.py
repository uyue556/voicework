"""统一子进程启动：项目拉起的所有子进程默认后台静默（不弹控制台 / 不闪窗 / 不抢焦点）。

项目硬约束：
  - ``src/voicework`` 下除本模块外，不允许直接调用 ``subprocess.run / Popen / call``
    或 ``asyncio.create_subprocess_exec / shell``（由 ``tests/test_proc.py`` 静态守护）；
  - Windows 下统一附加 ``CREATE_NO_WINDOW`` 与 ``STARTUPINFO(SW_HIDE)``；
  - npm 全局安装的 CLI agent 多为 ``.cmd`` / ``.bat`` shim（claude.cmd / codex.cmd 等）：
    显式经 ``cmd.exe /d /s /c`` 执行并逐参数加双引号，避免 ``& | < > ^`` 等被 cmd 当语法；
  - 守护型进程（如 ``opencode service start``）用 :func:`spawn_daemon` 把输出写入
    ``DATA_DIR/logs/<name>.log``，stdin 接 DEVNULL，避免管道被后台子进程继承而卡住。
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping, Sequence

_MAX_LOG_BYTES = 2 * 1024 * 1024  # 单个子进程日志上限，超出后轮转一份 .old


# ── Windows 隐藏窗口参数 ───────────────────────────────────────
def hidden_kwargs(*, new_group: bool = False) -> dict[str, Any]:
    """返回让子进程在后台静默启动的平台相关参数（可直接展开进 Popen / run）。"""
    kwargs: dict[str, Any] = {"close_fds": True}
    if os.name == "nt":
        flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if new_group:
            flags |= int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        kwargs["creationflags"] = flags
        si = subprocess.STARTUPINFO()
        si.dwFlags |= int(getattr(subprocess, "STARTF_USESHOWWINDOW", 0))
        si.wShowWindow = int(getattr(subprocess, "SW_HIDE", 0))
        kwargs["startupinfo"] = si
    elif new_group:
        kwargs["start_new_session"] = True
    return kwargs


# ── 命令解析与 .cmd/.bat shim 处理 ─────────────────────────────
def resolve_command(command: str) -> str:
    """把命令名解析成可执行文件完整路径（按 PATH / PATHEXT）；找不到时原样返回。"""
    cmd = str(command or "")
    if not cmd:
        return cmd
    p = Path(cmd)
    try:
        if p.is_file():
            return str(p)
    except OSError:
        pass
    found = shutil.which(cmd)
    return found or cmd


def is_batch(exe: str) -> bool:
    """是否为 .cmd / .bat 脚本（需要 cmd.exe 解释执行）。"""
    return os.name == "nt" and str(exe).lower().endswith((".cmd", ".bat"))


def _quote_cmd_arg(arg: str) -> str:
    """cmd.exe 语境下的参数引用：始终加双引号，内部双引号写成 ``\\"``。"""
    return '"' + str(arg).replace('"', '\\"') + '"'


def _shim_tokens(exe: str, args: Sequence[str]) -> str:
    """逐参数加引号拼成 ``"exe" "arg1" "arg2"``（供 cmd /s /c 使用）。"""
    return " ".join(_quote_cmd_arg(t) for t in [exe, *args])


def _comspec() -> str:
    return os.environ.get("COMSPEC") or (
        r"C:\Windows\System32\cmd.exe" if os.name == "nt" else "cmd.exe"
    )


def build_sync_command(argv: Sequence[str | os.PathLike[str]]) -> list[str] | str:
    """同步启动（run / Popen）用的命令：shim 转成完整 cmd.exe 命令行字符串，其余解析成 argv。"""
    args = [str(a) for a in argv]
    if not args:
        return args
    if os.name != "nt":
        return args
    exe = resolve_command(args[0])
    if is_batch(exe):
        return f'{_quote_cmd_arg(_comspec())} /d /s /c "{_shim_tokens(exe, args[1:])}"'
    return [exe, *args[1:]]


# ── 同步启动 ──────────────────────────────────────────────────
def run_hidden(
    cmd: Sequence[str | os.PathLike[str]] | str,
    *,
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
    new_group: bool = False,
    log_path: str | os.PathLike[str] | None = None,
    **kwargs: Any,
) -> subprocess.CompletedProcess:
    """隐藏窗口运行一个短命令并等待结束。

    - 默认 ``capture_output=True`` + UTF-8 文本（与原先 ``subprocess.run(..., capture_output=True, text=True)`` 一致）；
    - 传 ``log_path`` 时改为把 stdout/stderr 追加写入该日志文件（不走管道，后台子进程继承句柄也不会卡住），
      此时返回的 ``CompletedProcess.stdout`` 为 ``None``。
    """
    resolved: list[str] | str = cmd if isinstance(cmd, str) else build_sync_command(cmd)
    opts: dict[str, Any] = {
        "cwd": str(cwd) if cwd else None,
        "env": dict(env) if env is not None else None,
        "timeout": timeout,
        "stdin": subprocess.DEVNULL,
    }
    opts.update(hidden_kwargs(new_group=new_group))

    if log_path:
        lp = Path(log_path)
        lp.parent.mkdir(parents=True, exist_ok=True)
        _rotate_log(lp)
        with lp.open("ab") as lf:
            header = f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] $ {cmd}\n"
            try:
                lf.write(header.encode("utf-8"))
                lf.flush()
            except Exception:  # noqa: BLE001
                pass
            opts.update({"stdout": lf, "stderr": subprocess.STDOUT})
            opts.update(kwargs)
            return subprocess.run(resolved, **opts)

    opts.update({"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace"})
    opts.update(kwargs)
    return subprocess.run(resolved, **opts)


def spawn_daemon(
    cmd: Sequence[str | os.PathLike[str]] | str,
    *,
    log_path: str | os.PathLike[str],
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess:
    """后台静默启动守护型/常驻型命令：无窗口、stdin=DEVNULL、输出只进日志文件。"""
    return run_hidden(
        cmd, cwd=cwd, env=env, timeout=timeout, new_group=True, log_path=log_path,
    )


def popen_hidden(
    cmd: Sequence[str | os.PathLike[str]] | str,
    *,
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    stdin: Any = subprocess.DEVNULL,
    stdout: Any = subprocess.PIPE,
    stderr: Any = subprocess.PIPE,
    new_group: bool = False,
    **kwargs: Any,
) -> subprocess.Popen:
    """隐藏窗口启动一个长生命周期子进程（需要 stdio 协议时保留 PIPE，由调用方管理）。"""
    resolved: list[str] | str = cmd if isinstance(cmd, str) else build_sync_command(cmd)
    opts: dict[str, Any] = {
        "cwd": str(cwd) if cwd else None,
        "env": dict(env) if env is not None else None,
        "stdin": stdin,
        "stdout": stdout,
        "stderr": stderr,
    }
    opts.update(hidden_kwargs(new_group=new_group))
    opts.update(kwargs)
    return subprocess.Popen(resolved, **opts)


# ── 异步启动（asyncio）────────────────────────────────────────
async def async_exec_hidden(
    cmd: Sequence[str | os.PathLike[str]],
    *,
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    stdin: Any = subprocess.DEVNULL,
    stdout: Any = subprocess.PIPE,
    stderr: Any = subprocess.PIPE,
    limit: int | None = None,
    new_group: bool = False,
) -> asyncio.subprocess.Process:
    """隐藏窗口异步启动子进程（替代 ``asyncio.create_subprocess_exec``）。

    Windows 下命令解析后若是 ``.cmd`` / ``.bat`` shim，改用一次 cmd.exe 解释执行
    （``create_subprocess_shell`` 的 cmd 包装即 ``cmd.exe /c ...``，参数已在内部逐项加引号）。
    """
    args = [str(a) for a in cmd]
    opts: dict[str, Any] = {}
    if cwd is not None:
        opts["cwd"] = str(cwd)
    if env is not None:
        opts["env"] = dict(env)
    if limit is not None:
        opts["limit"] = limit
    opts.update(hidden_kwargs(new_group=new_group))

    exe = resolve_command(args[0]) if args else args
    if is_batch(exe):
        return await asyncio.create_subprocess_shell(
            _shim_tokens(exe, args[1:]),
            stdin=stdin, stdout=stdout, stderr=stderr, **opts,
        )
    return await asyncio.create_subprocess_exec(
        exe, *args[1:],
        stdin=stdin, stdout=stdout, stderr=stderr, **opts,
    )


# ── 内部小工具 ────────────────────────────────────────────────
def _rotate_log(lp: Path) -> None:
    """日志超过上限时轮转一份 .old，避免长期运行无限增长。"""
    try:
        if lp.is_file() and lp.stat().st_size > _MAX_LOG_BYTES:
            os.replace(lp, lp.with_name(lp.name + ".old"))
    except Exception:  # noqa: BLE001
        pass
