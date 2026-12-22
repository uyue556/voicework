"""电脑操控自检：Node 环境 → sidecar 启动 → 引擎健康 → 采屏/UIA 观察。

用法：
    .venv\\Scripts\\python.exe scripts\\check_skydive.py
    .venv\\Scripts\\python.exe scripts\\check_skydive.py --preview   # 额外保存一张当前帧到 data/debug/skydive_observe.jpg
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicework.computer.sidecar import (  # noqa: E402
    SkydiveClient,
    SkydiveSidecar,
    SkydiveUnavailable,
    resolve_node,
)
from voicework.settings import DATA_DIR, load_settings  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="voicework 电脑操控（dsh-skydive sidecar）自检")
    ap.add_argument("--preview", action="store_true", help="保存当前采屏帧到 data/debug/skydive_observe.jpg")
    args = ap.parse_args()

    settings = load_settings()
    sd = settings.get("skydive") or {}
    print("settings.skydive.enabled =", bool(sd.get("enabled", True)))
    try:
        node = resolve_node(str(sd.get("node_path") or ""))
        print("node =", node)
    except SkydiveUnavailable as e:
        print("[FAIL]", e)
        return 1

    sc = SkydiveSidecar(settings)
    t0 = time.time()
    try:
        try:
            url = sc.ensure_started()
        except SkydiveUnavailable as e:
            print("[FAIL] sidecar 启动失败：", e)
            tail = sc.stderr_tail(10)
            if tail:
                print("--- sidecar stderr ---")
                print(tail)
            return 1
        print(f"sidecar = {url}（启动耗时 {time.time() - t0:.2f}s）")

        async def _probe() -> int:
            async with SkydiveClient(sc) as cli:
                health = await cli.health()
                print("health =", health)
                obs = await cli.observe(preview=args.preview)
                fg = obs.get("foreground") or {}
                print(
                    f"observe = {obs.get('width')}x{obs.get('height')} / JPEG {obs.get('bytes', 0) / 1024:.1f} KB / "
                    f"UIA 控件 {len(obs.get('elements') or [])} 个 / 用时 {obs.get('timingMs')}"
                )
                print(f"foreground = {fg.get('process')} — {fg.get('title')}")
                if args.preview and obs.get("previewDataUrl"):
                    raw = str(obs["previewDataUrl"]).split(",", 1)[-1]
                    out = DATA_DIR / "debug" / "skydive_observe.jpg"
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(base64.b64decode(raw))
                    print("preview saved =", out)
            return 0

        return asyncio.run(_probe())
    finally:
        sc.stop()
        print("sidecar stopped")


if __name__ == "__main__":
    raise SystemExit(main())
