"""全局热键（Windows RegisterHotKey）。

- ``GlobalHotkey``：语音唤醒热键（默认 Ctrl+Alt+Space，可配），独立线程跑 GetMessage 循环，
  收到 WM_HOTKEY 后通过 Qt 信号发回主线程；
- ``GlobalEscHotkey``：按需武装的全局 Esc（仅在聆听/思考/执行/播报期间注册，空闲即注销），
  用于打断录音与任务；独立线程 PeekMessage 轮询 + set_armed() 开关。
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
VK_ESCAPE = 0x1B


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


class GlobalEscHotkey(QObject):
    """按需武装的全局 Esc 监听（Windows RegisterHotKey，不带修饰键）。

    只在语音 / 任务活动期间（聆听、思考、执行、播报）注册全局 Esc，空闲时立刻注销，
    把 Esc 原样还给系统和其他应用；收到 Esc 时发出 ``pressed`` 信号。

    实现：独立线程 PeekMessage 轮询——``set_armed(True/False)`` 只是翻一个事件标志，
    真正的 RegisterHotKey / UnregisterHotKey 都发生在持消息循环的同一线程里。
    """

    pressed = Signal()

    def __init__(self, hotkey_id: int = 0xBEF0, parent=None):
        super().__init__(parent)
        self._id = hotkey_id
        self._want_armed = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._registered = False

    @property
    def armed(self) -> bool:
        return self._registered

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="voicework-esc-hotkey")
        self._thread.start()
        import time

        for _ in range(50):
            if self._thread_id is not None:
                break
            time.sleep(0.02)

    def stop(self) -> None:
        self._want_armed.clear()
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def set_armed(self, armed: bool) -> None:
        """线程安全：活动开始=True 时注册全局 Esc，空闲=False 时注销。"""
        if armed:
            self._want_armed.set()
        else:
            self._want_armed.clear()

    def _run(self) -> None:
        import time

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        msg = wt.MSG()
        registered = False
        last_try = 0.0
        try:
            while True:
                # 取出本线程消息队列里的全部消息（无窗口消息循环：只关心 WM_HOTKEY / WM_QUIT）
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                    if msg.message == WM_QUIT:
                        return
                    if msg.message == WM_HOTKEY and msg.wParam == self._id and self._want_armed.is_set():
                        self.pressed.emit()
                want = self._want_armed.is_set()
                if want and not registered:
                    now = time.time()
                    if now - last_try >= 0.5:  # 被别的程序占用时每 0.5s 重试，不空转
                        last_try = now
                        registered = bool(user32.RegisterHotKey(None, self._id, 0, VK_ESCAPE))
                        self._registered = registered
                elif registered and not want:
                    user32.UnregisterHotKey(None, self._id)
                    registered = False
                    self._registered = False
                time.sleep(0.01)
        finally:
            if registered:
                user32.UnregisterHotKey(None, self._id)
            self._registered = False


class GlobalHoldHotkey(QObject):
    """按住说话热键（keyboard 低层钩子，支持按下/松开两个边沿）。

    tap 模式继续用 GlobalHotkey（RegisterHotKey）；hold 模式用本类：
    按下发出 pressed，松开发出 released；start() 失败（钩子不可用/热键非法）返回 False。
    """

    pressed = Signal()
    released = Signal()

    def __init__(self, spec: str = "Ctrl+Alt+Space", parent=None):
        super().__init__(parent)
        self._spec = _to_keyboard_spec(spec)
        self._h_press = None
        self._h_release = None
        self._ok = False

    @property
    def ok(self) -> bool:
        return self._ok

    def start(self) -> bool:
        try:
            import keyboard

            self._h_press = keyboard.add_hotkey(self._spec, lambda: self.pressed.emit(), suppress=False)
            self._h_release = keyboard.add_hotkey(
                self._spec, lambda: self.released.emit(), trigger_on_release=True, suppress=False,
            )
            self._ok = True
        except Exception:  # noqa: BLE001
            self._ok = False
        return self._ok

    def stop(self) -> None:
        try:
            import keyboard

            for h in (self._h_press, self._h_release):
                if h is not None:
                    try:
                        keyboard.remove_hotkey(h)
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass
        self._h_press = self._h_release = None
        self._ok = False


def _to_keyboard_spec(spec: str) -> str:
    parse_hotkey(spec)  # 复用校验；非法时抛 ValueError
    parts = [p.strip().lower() for p in str(spec).split("+") if p.strip()]
    mapping = {"control": "ctrl", "win": "windows", "meta": "windows", "super": "windows"}
    return "+".join(mapping.get(p, p) for p in parts)
