#!/usr/bin/env python3
"""生成 assets/icon.ico（exe + 托盘图标）：深底 + 钴蓝圆 + 声波。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets"
OUT.mkdir(exist_ok=True)

ACCENT = (122, 162, 247, 255)
BG = (14, 17, 22, 255)
LIGHT = (11, 16, 32, 255)


def make(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = max(1, int(size * 0.08))
    d.rounded_rectangle((m, m, size - m, size - m), radius=int(size * 0.22), fill=BG, outline=(35, 40, 51, 255), width=max(1, size // 32))
    # 圆
    c = size // 2
    r = int(size * 0.28)
    d.ellipse((c - r, c - r, c + r, c + r), fill=ACCENT)
    # 声波：三条竖弧（用简单的竖线表示）
    w = max(2, size // 16)
    for i, h in enumerate((0.10, 0.20, 0.28)):
        x = c - r // 2 + i * (r // 2)
        y0 = c - int(size * h / 2)
        y1 = c + int(size * h / 2)
        d.line((x, y0, x, y1), fill=LIGHT, width=w)
    return img


def main() -> None:
    sizes = [16, 24, 32, 48, 64, 128, 256]
    imgs = [make(s) for s in sizes]
    big = imgs[-1]
    big.save(OUT / "icon.ico", format="ICO", sizes=[(s, s) for s in sizes])
    big.save(OUT / "icon.png")
    print("written:", OUT / "icon.ico", "and", OUT / "icon.png")


if __name__ == "__main__":
    main()
