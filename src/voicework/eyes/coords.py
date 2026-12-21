"""视觉 grounding 的坐标换算与截图编码。

关键事实（易错）：
- Qwen3-VL 系列返回的 grounding 坐标是「归一化到 [0, 999] 的相对坐标」，
  不是像素。Qwen2.5-VL 才是绝对像素。本模块只按 Qwen3-VL 处理。
- 坐标归一化是相对于「送入模型的那张图」的左上角。
  若该图是裁切出来的局部区域，必须加回裁切偏移。
"""
from __future__ import annotations

import base64
import io
from dataclasses import dataclass

from PIL import Image

COORD_MAX = 999.0


@dataclass(frozen=True)
class CropBox:
    """送入模型的图像相对于整屏的矩形（屏幕物理像素）。整屏时 left=top=0。"""
    left: int
    top: int
    width: int
    height: int


def norm_to_pixel(nx: float, ny: float, width: int, height: int) -> tuple[int, int]:
    """把归一化 [0,999] 坐标转为图像像素坐标（相对传入图像本身）。"""
    px = round(nx / COORD_MAX * width)
    py = round(ny / COORD_MAX * height)
    px = min(max(px, 0), width - 1)
    py = min(max(py, 0), height - 1)
    return px, py


def pixel_to_screen(px: int, py: int, crop: CropBox) -> tuple[int, int]:
    """把「模型所见图像」上的像素坐标换算回整屏物理像素坐标。"""
    return crop.left + px, crop.top + py


def norm_to_screen(nx: float, ny: float, crop: CropBox) -> tuple[int, int]:
    """一步到位：归一化坐标 → 整屏物理像素坐标（含裁切偏移）。"""
    px, py = norm_to_pixel(nx, ny, crop.width, crop.height)
    return pixel_to_screen(px, py, crop)


def crop_array_to_png_b64(
    screen_rgb,
    crop: CropBox,
    upscale_to: int | None = None,
    jpeg_quality: int = 80,
) -> str:
    """把整屏截图的裁切区域编码成 data URL（JPEG base64）。

    screen_rgb: np.ndarray, shape (H, W, 3) 或 (H, W, 4)，RGB(A)。
    """
    left, top, w, h = crop.left, crop.top, crop.width, crop.height
    img = Image.fromarray(screen_rgb)
    if img.mode != "RGB":
        img = img.convert("RGB")
    img = img.crop((left, top, left + w, top + h))
    if upscale_to and img.width < upscale_to:
        ratio = upscale_to / img.width
        new_size = (upscale_to, max(1, round(img.height * ratio)))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=jpeg_quality)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def full_screen_crop(width: int, height: int) -> CropBox:
    return CropBox(left=0, top=0, width=width, height=height)
