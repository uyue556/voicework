from __future__ import annotations

import sys
from typing import Any

import mss
import numpy as np
from PIL import Image

from ..settings import Settings


class Capture:
    """用 mss 截主屏，返回 RGB numpy 数组。"""

    def __init__(self, settings: Settings | None = None):
        self._monitor_index = 0
        self._quality = 80
        if settings is not None:
            self._monitor_index = int(settings.capture.get("monitor", 0))
            self._quality = int(settings.capture.get("jpeg_quality", 80))

    def grab(self) -> tuple[np.ndarray, int, int]:
        """返回 (rgb_array, width, height)。坐标系为物理像素。"""
        with mss.mss() as sct:
            monitors = sct.monitors
            idx = self._monitor_index + 1 if len(monitors) > 1 else 0
            mon = monitors[idx]
            raw = sct.grab(mon)
            img = np.array(raw)[:, :, :3]  # BGRA -> BGR
        # mss 给出 BGRA，取前 3 通道是 BGR，转 RGB
        rgb = img[:, :, ::-1].copy()
        return rgb, rgb.shape[1], rgb.shape[0]

    @staticmethod
    def to_b64_jpeg(rgb: np.ndarray, max_side: int = 1920, quality: int = 80) -> str:
        import base64
        import io

        img = Image.fromarray(rgb)
        if img.mode != "RGB":
            img = img.convert("RGB")
        if max(img.size) > max_side:
            ratio = max_side / max(img.size)
            img = img.resize((max(1, round(img.width * ratio)), max(1, round(img.height * ratio))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def enable_dpi_awareness() -> None:
    """必须在任何截屏/点击之前调用，否则 125%/150% 缩放下坐标错位。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
