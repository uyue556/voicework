"""P0-B 关口：视觉 grounding 命中率基准。

用法：
    uv run python scripts/bench_grounding.py --target "保存按钮"          # 截当前屏，单个目标
    uv run python scripts/bench_grounding.py --target "保存按钮" --models qwen3-vl-plus gui-plus
    uv run python scripts/bench_grounding.py --target "保存按钮" --click  # 同时验证坐标能真的点到
    uv run python scripts/bench_grounding.py --debug                      # 保存标注图到 data/debug/
    # 用已有截图批量评测：
    uv run python scripts/bench_grounding.py --image tests/fixtures/screens/xxx.png --target "保存按钮"

说明：
- 默认整屏直传（Qwen3-VL 有 16384 token 图预算，整屏约 2027 token，够用）。
- 坐标是 Qwen3-VL 的 [0,999] 归一化坐标，换算见 src/voicework/eyes/coords.py。
- 本脚本不做人工“对错”判定（那需要你肉眼或点击验证），而是打印坐标、置信度、
  以及可选的 --debug 截图，方便你据此判断是否继续。
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

# 让 ./src 可导入
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image

from voicework.eyes.capture import Capture, enable_dpi_awareness
from voicework.eyes.coords import full_screen_crop
from voicework.eyes.grounding import Grounder
from voicework.settings import DATA_DIR, load_settings


def _save_debug(rgb, pt: tuple[int, int] | None, label: str) -> Path:
    out_dir = DATA_DIR / "debug"
    out_dir.mkdir(parents=True, exist_ok=True)
    img = Image.fromarray(rgb)
    if pt is not None:
        from PIL import ImageDraw

        d = ImageDraw.Draw(img)
        x, y = pt
        r = 12
        d.ellipse((x - r, y - r, x + r, y + r), outline=(255, 0, 0), width=3)
        d.line((x - 20, y, x + 20, y), fill=(255, 0, 0), width=2)
        d.line((x, y - 20, x, y + 20), fill=(255, 0, 0), width=2)
    p = out_dir / f"ground_{label}.png"
    img.save(p)
    return p


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True, help="要定位的界面元素描述")
    ap.add_argument("--models", nargs="+", default=["qwen3-vl-plus", "gui-plus"], help="要对比的模型")
    ap.add_argument("--image", default=None, help="用已有截图（不经 mss）")
    ap.add_argument("--click", action="store_true", help="真的把鼠标移过去并左键点击")
    ap.add_argument("--debug", action="store_true", help="在截图上画点并保存到 data/debug/")
    args = ap.parse_args()

    enable_dpi_awareness()
    settings = load_settings()

    if args.image:
        from voicework.eyes.capture import Capture as _C

        rgb = np.array(Image.open(args.image).convert("RGB"))
        w, h = rgb.shape[1], rgb.shape[0]
        image_b64 = _C.to_b64_jpeg(rgb, max_side=int(settings.vlm.get("max_side", 1920)), quality=int(settings.vlm.get("jpeg_quality", 80)))
    else:
        cap = Capture(settings)
        rgb, w, h = cap.grab()
        image_b64 = Capture.to_b64_jpeg(rgb, max_side=int(settings.vlm.get("max_side", 1920)), quality=int(settings.vlm.get("jpeg_quality", 80)))

    crop = full_screen_crop(w, h)
    print(f"屏幕/图像尺寸: {w}x{h}  目标: {args.target!r}")

    for model in args.models:
        g = Grounder(settings, model=model)
        t0 = time.perf_counter()
        try:
            res = g.ground(image_b64, args.target)
            elapsed = (time.perf_counter() - t0) * 1000
        except Exception as e:  # noqa: BLE001
            print(f"[{model}] 调用失败: {type(e).__name__}: {e}")
            continue
        pt = Grounder.to_screen(res, crop)
        print(f"[{model}] found={res.found} conf={res.confidence:.2f} point_norm={res.point_norm} -> screen={pt} 耗时={elapsed:.0f}ms")
        if res.reason:
            print(f"    reason: {res.reason}")
        if args.debug:
            p = _save_debug(rgb, pt, f"{model}_{int(time.time())}")
            print(f"    debug 图: {p}")
        if args.click and pt is not None:
            import pydirectinput

            pydirectinput.moveTo(*pt)
            pydirectinput.click()
            print(f"    已点击屏幕坐标 {pt}")
    return 0


import numpy as np  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
