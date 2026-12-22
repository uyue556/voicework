"""GUI 单实例守卫：Windows 命名互斥体 + Qt 本地套接字（QLocalServer / QLocalSocket）。

- 首个 GUI 实例：``try_acquire()`` 创建命名互斥体成功并持有；创建 QApplication 后
  ``start_server(cb)`` 监听本地管道，收到重复启动实例发来的 ``show`` 就唤起已有主窗口；
- 重复启动：互斥体已存在 → ``try_acquire()`` 返回 False → ``notify_existing("show")``
  通知首个实例把窗口调到前台，自己直接退出（不建托盘 / HUD / 热键 / sidecar）；
- 以下场景不走此守卫（避免误伤正常多进程）：
  * ``--mcp``：agent 通过 stdio 调用的 MCP server，可同时存在多个；
  * ``--self-test``：HUD 自检演示，跑完即退；
  * ``--allow-multi`` 或环境变量 ``VOICEWORK_ALLOW_MULTI=1``：开发调试并行实例。
"""

from __future__ import annotations

import ctypes
import sys
import time
from typing import Any, Callable

ERROR_ALREADY_EXISTS = 183

DEFAULT_MUTEX_NAME = r"Local\voicework-gui-instance-v1"
DEFAULT_PIPE_NAME = "voicework-gui-instance-v1"

_K32: Any = None
if sys.platform == "win32":
    _K32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _K32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    _K32.CreateMutexW.restype = ctypes.c_void_p
    _K32.CloseHandle.argtypes = [ctypes.c_void_p]
    _K32.CloseHandle.restype = ctypes.c_bool


class SingleInstanceGuard:
    """跨进程单实例守卫（互斥体判重 + 本地管道唤起已有窗口）。"""

    def __init__(self, mutex_name: str = DEFAULT_MUTEX_NAME, pipe_name: str = DEFAULT_PIPE_NAME):
        self._mutex_name = mutex_name
        self.pipe_name = pipe_name
        self._handle: Any = None
        self._server: Any = None
        self._sockets: set[Any] = set()
        self._buffers: dict[Any, str] = {}
        self._callback: Callable[[str], None] | None = None

    # ── 互斥体 ──────────────────────────────────────────────────
    def try_acquire(self) -> bool:
        """尝试成为唯一 GUI 实例；返回 False 表示已有实例在运行。"""
        if sys.platform != "win32" or _K32 is None:
            return True  # 仅 Windows 发布；其它平台退化为不拦截
        ctypes.set_last_error(0)
        handle = _K32.CreateMutexW(None, False, self._mutex_name)
        err = ctypes.get_last_error()
        if not handle:
            # 创建失败（极端权限问题）时保守放行，避免应用完全无法启动
            return True
        if err == ERROR_ALREADY_EXISTS:
            _K32.CloseHandle(handle)
            return False
        self._handle = handle
        return True

    # ── 通知已有实例 ────────────────────────────────────────────
    def notify_existing(self, message: str = "show", timeout: float = 2.5) -> bool:
        """把消息（如 ``show`` / ``show:chat``）发给已运行实例；连不上返回 False。

        首个实例可能还在初始化（QApplication / 窗口创建需要时间），因此会重试到 timeout。
        """
        from PySide6.QtNetwork import QLocalSocket

        deadline = time.time() + max(0.2, float(timeout))
        payload = (message or "show").strip().encode("utf-8") + b"\n"
        while True:
            sock = QLocalSocket()
            sock.connectToServer(self.pipe_name)
            if sock.waitForConnected(250):
                wrote = sock.write(payload)
                sock.flush()
                if wrote == len(payload):
                    # 小包已写入本地管道（首实例的 QLocalServer 事件循环会取走）；不等对端 ACK
                    try:
                        sock.waitForBytesWritten(300)
                    except Exception:
                        pass
                    try:
                        sock.disconnectFromServer()
                    except Exception:
                        pass
                    return True
            try:
                sock.abort()
            except Exception:
                pass
            if time.time() >= deadline:
                return False
            time.sleep(0.1)

    # ── 首个实例：监听管道 ──────────────────────────────────────
    def start_server(self, on_message: Callable[[str], None]) -> bool:
        """在 QApplication 创建之后调用：监听本地管道，收到整行消息回调 ``on_message(text)``。"""
        from PySide6.QtNetwork import QLocalServer

        self._callback = on_message
        server = QLocalServer()
        # 上次异常退出可能残留同名管道：先清理再监听
        try:
            QLocalServer.removeServer(self.pipe_name)
        except Exception:
            pass
        if not server.listen(self.pipe_name):
            self._server = None
            return False
        server.newConnection.connect(self._on_new_connection)
        self._server = server
        return True

    def _on_new_connection(self) -> None:
        server = self._server
        if server is None:
            return
        while server.hasPendingConnections():
            sock = server.nextPendingConnection()
            if sock is None:
                continue
            self._sockets.add(sock)
            self._buffers[sock] = ""
            sock.readyRead.connect(lambda s=sock: self._on_ready(s))
            sock.disconnected.connect(lambda s=sock: self._drop(s))

    def _on_ready(self, sock: Any) -> None:
        try:
            chunk = bytes(sock.readAll()).decode("utf-8", "ignore")
        except Exception:
            chunk = ""
        if not chunk:
            return
        buf = self._buffers.get(sock, "") + chunk
        lines = buf.splitlines(keepends=True)
        rest = ""
        for line in lines:
            if line.endswith(("\n", "\r")):
                msg = line.strip()
                if msg and self._callback is not None:
                    try:
                        self._callback(msg)
                    except Exception:
                        pass
            else:
                rest = line  # 半包：等下一次 readyRead
        self._buffers[sock] = rest

    def _drop(self, sock: Any) -> None:
        # 对端写完即断且未带换行时，把残余缓冲当作一条消息处理
        rest = (self._buffers.pop(sock, "") or "").strip()
        if rest and self._callback is not None:
            try:
                self._callback(rest)
            except Exception:
                pass
        self._sockets.discard(sock)
        try:
            sock.deleteLater()
        except Exception:
            pass

    # ── 释放 ────────────────────────────────────────────────────
    def release(self) -> None:
        """退出时释放：关闭管道与互斥体（崩溃时操作系统也会自动回收）。"""
        server, self._server = self._server, None
        if server is not None:
            try:
                server.close()
            except Exception:
                pass
        try:
            from PySide6.QtNetwork import QLocalServer

            QLocalServer.removeServer(self.pipe_name)
        except Exception:
            pass
        for sock in list(self._sockets):
            try:
                sock.close()
            except Exception:
                pass
        self._sockets.clear()
        self._buffers.clear()
        handle, self._handle = self._handle, None
        if handle and sys.platform == "win32" and _K32 is not None:
            try:
                _K32.CloseHandle(handle)
            except Exception:
                pass
