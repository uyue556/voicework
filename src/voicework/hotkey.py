"""全局热键（Windows RegisterHotKey）。

只用一个全局热键：Ctrl+Alt+Space（可配）。
实现：独立线程跑 GetMessage 循环，收到 WM_HOTKEY 后通过 Qt 信号发回主线程。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading

from PySide6.QtCore import QObject, Signal

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012


def parse_hotkey(spec: str) -> tuple[int, int]:
    """把 'Ctrl+Alt+Space' 转成 (modifiers, vk)（Windows）。"""
    mods = 0
    vk = 0
    parts = [p.strip() for p in spec.split("+") if p.strip()]
    for p in parts:
        low = p.lower()
        if low in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif low == "alt":
            mods |= MOD_ALT
        elif low == "shift":
            mods |= MOD_SHIFT
        elif low in ("win", "meta", "super"):
            mods |= MOD_WIN
        elif low == "space":
            vk = 0x20
        elif low in ("enter", "return"):
            vk = 0x0D
        elif low == "tab":
            vk = 0x09
        elif len(p) == 1:
            vk = ord(p.upper())
        elif low.startswith("f") and low[1:].isdigit():
            vk = 0x70 + int(low[1:]) - 1
        else:
            raise ValueError(f"无法解析热键部分: {p!r}")
    if vk == 0:
        raise ValueError("热键缺少按键（例如 Space）")
    return mods, vk


class GlobalHotkey(QObject):
    """Windows 全局热键。信号在 Qt 主线程发出。"""

    pressed = Signal()

    def __init__(self, spec: str = "Ctrl+Alt+Space", hotkey_id: int = 0xBEEF, parent=None):
        super().__init__(parent)
        self._mods, self._vk = parse_hotkey(spec)
        self._id = hotkey_id
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ok = False

    @property
    def ok(self) -> bool:
        return self._ok

    def start(self) -> bool:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        # 等注册结果
        for _ in range(50):
            if self._thread_id is not None:
                break
            import time

            time.sleep(0.02)
        return self._ok

    def stop(self) -> None:
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        # 确保本线程注册/注销一致
        self._ok = bool(user32.RegisterHotKey(None, self._id, self._mods, self._vk))
        if not self._ok:
            return
        try:
            msg = wt.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == self._id:
                    self.pressed.emit()
        finally:
            user32.UnregisterHotKey(None, self._id)
