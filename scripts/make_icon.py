#!/usr/bin/env python3
"""生成应用图标（assets/icon.ico + shortcut_icon.ico 及 PNG）。

品牌标记：圆角深色方块 + 三道声波竖条（与界面侧栏 / 弹窗标题栏 / 托盘一致），
超采样后逐尺寸 LANCZOS 缩放，保证 16px 任务栏与 256px 大图标都清晰。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets"
OUT.mkdir(exist_ok=True)

TILE = (27, 26, 24, 255)       # #1B1A18 墨色
TILE_EDGE = (58, 56, 51, 255)  # 细内描边
BAR = (246, 244, 239, 255)     # 近纸白

SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
MASTER = 1024


def _master() -> Image.Image:
    s = MASTER
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = int(s * 0.035)
    radius = int(s * 0.225)
    d.rounded_rectangle((m, m, s - m, s - m), radius=radius, fill=TILE)
    # 细内描边（大尺寸才看得出，增强立体感）
    edge = max(2, int(s * 0.012))
    d.rounded_rectangle((m + edge, m + edge, s - m - edge, s - m - edge),
                        radius=max(1, radius - edge), outline=TILE_EDGE, width=max(2, int(s * 0.006)))
    # 三道圆角竖条（中间最高）
    bw = s * 0.125
    gap = s * 0.09
    heights = (0.40, 0.64, 0.40)
    total = bw * 3 + gap * 2
    x0 = (s - total) / 2.0
    for i, hf in enumerate(heights):
        h = s * hf
        x = x0 + i * (bw + gap)
        y = (s - h) / 2.0
        d.rounded_rectangle((x, y, x + bw, y + h), radius=bw / 2.0, fill=BAR)
    return img


def main() -> None:
    master = _master()
    frames = {s: master.resize((s, s), Image.LANCZOS) for s in SIZES}

    ico_path = OUT / "icon.ico"
    png_path = OUT / "icon.png"
    big = frames[256]
    big.save(ico_path, format="ICO", sizes=[(s, s) for s in SIZES], append_images=[frames[s] for s in SIZES[:-1]])
    big.save(png_path)

    # 桌面快捷方式专用图标：同一标记（同名覆盖，快捷方式无需改路径即可刷新）
    (OUT / "shortcut_icon.ico").write_bytes(ico_path.read_bytes())
    (OUT / "shortcut_icon.png").write_bytes(png_path.read_bytes())

    print("written:", ico_path, "and", png_path, "sizes:", SIZES)


if __name__ == "__main__":
    main()
