"""单纯测试：归一化坐标换算。运行：python -m pytest tests/test_coords.py -q"""
from voicework.eyes.coords import (
    COORD_MAX,
    CropBox,
    norm_to_pixel,
    norm_to_screen,
    pixel_to_screen,
)


def test_norm_to_pixel_full_screen():
    assert norm_to_pixel(0, 0, 1920, 1080) == (0, 0)
    assert norm_to_pixel(999, 999, 1920, 1080) == (1919, 1079)
    assert norm_to_pixel(500, 500, 1920, 1080) == (round(500 / 999 * 1920), round(500 / 999 * 1080))


def test_norm_to_pixel_clamped():
    assert norm_to_pixel(-5, 1200, 1000, 800) == (0, 799)


def test_crop_offset_added():
    crop = CropBox(left=100, top=200, width=640, height=440)
    # 图像中心 500/999 → 图内像素 ≈ (320, 220) → 屏幕 (420, 420)
    px, py = norm_to_pixel(500, 500, crop.width, crop.height)
    sx, sy = pixel_to_screen(px, py, crop)
    assert (sx, sy) == (420, 420)
    assert norm_to_screen(500, 500, crop) == (420, 420)


def test_crop_corners():
    crop = CropBox(left=50, top=60, width=300, height=200)
    assert norm_to_screen(0, 0, crop) == (50, 60)
    assert norm_to_screen(999, 999, crop) == (349, 259)


def test_coord_max_constant():
    assert COORD_MAX == 999.0
