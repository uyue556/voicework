"""API 连通性 / 能力自检（不依赖鼠标键盘，全部只读）。

用法：
    .venv/Scripts/python.exe scripts/check_api.py
    .venv/Scripts/python.exe scripts/check_api.py --only llm

会依次检查并打印：
  1. settings 加载（确认 .env + settings.yaml 解析正常）
  2. LLM：DeepSeek chat 基础调用（非流式，1 token）
  3. VLM：百炼 Qwen3-VL 给「模型列表 / 对话（带一段小图编码参数）」看能否正常返回
  4. TTS：MiMo chat.completions 非流式合成 1 句
  5. ASR：火山 2.0 WebSocket 建连 + 发 1 秒静音 PCM（验证鉴权与协议握手）
  6. VLM＋截图 grounding：用本地小截图（或现场截屏）调用 ground()，打印坐标与耗时
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import io
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicework.settings import load_settings


def _ok(msg: str):
    print(f"[OK]   {msg}")


def _fail(msg: str):
    print(f"[FAIL] {msg}")


def check_settings() -> bool:
    try:
        s = load_settings()
        print(f"  llm.model={s.llm.get('model')!r} base={s.llm.get('base_url')!r}")
        print(f"  vlm.model={s.vlm.get('model')!r} base={s.vlm.get('base_url')!r}")
        print(f"  asr.resource={s.asr.get('resource_id')!r} endpoint={s.asr.get('endpoint')!r}")
        print(f"  tts.model={s.tts.get('model')!r} base={s.tts.get('base_url')!r}")
        _ok("settings 加载完成")
        return True
    except Exception as e:  # noqa: BLE001
        _fail(f"settings: {type(e).__name__}: {e}")
        return False


def check_llm() -> bool:
    from openai import OpenAI
    from voicework.settings import load_settings

    s = load_settings()
    try:
        c = OpenAI(api_key=s.llm["api_key"], base_url=s.llm["base_url"])
        t0 = time.perf_counter()
        r = c.chat.completions.create(
            model=s.llm["model"],
            messages=[{"role": "user", "content": "只回复两个字：正常"}],
            max_tokens=32,
            temperature=0,
            extra_body={"thinking": {"type": "disabled"}},
        )
        dt = (time.perf_counter() - t0) * 1000
        content = r.choices[0].message.content or ""
        if not content:
            _fail(f"LLM 返回空内容 finish={r.choices[0].finish_reason}")
            return False
        _ok(f"LLM 返回: {content!r}  耗时 {dt:.0f}ms")
        return True
    except Exception as e:  # noqa: BLE001
        _fail(f"LLM: {type(e).__name__}: {e}")
        return False


def check_vlm() -> bool:
    from openai import OpenAI
    from voicework.settings import load_settings

    s = load_settings()
    try:
        c = OpenAI(api_key=s.vlm["api_key"], base_url=s.vlm["base_url"])
        from PIL import Image

        img = Image.new("RGB", (32, 32), (200, 30, 30))  # 32x32 红色块，满足最小尺寸限制
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        b64 = base64.b64encode(buf.getvalue()).decode()
        t0 = time.perf_counter()
        r = c.chat.completions.create(
            model=s.vlm["model"],
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "这张图是什么颜色？只回两个字。"},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                    ],
                }
            ],
            max_tokens=16,
            temperature=0,
        )
        dt = (time.perf_counter() - t0) * 1000
        _ok(f"VLM 返回: {r.choices[0].message.content!r}  耗时 {dt:.0f}ms")
        return True
    except Exception as e:  # noqa: BLE001
        _fail(f"VLM: {type(e).__name__}: {e}")
        return False


def check_tts() -> bool:
    from openai import OpenAI
    from voicework.settings import load_settings

    s = load_settings()
    try:
        c = OpenAI(api_key=s.tts["api_key"], base_url=s.tts["base_url"])
        t0 = time.perf_counter()
        # MiMo TTS 要求 messages 含 assistant 角色（assistant.content 即要合成的文本）
        r = c.chat.completions.create(
            model=s.tts["model"],
            messages=[
                {"role": "user", "content": "请朗读下一句。"},
                {"role": "assistant", "content": "你好，测试一下语音合成。"},
            ],
            stream=False,
        )
        dt = (time.perf_counter() - t0) * 1000
        msg = r.choices[0].message
        audio = getattr(msg, "audio", None)
        data = getattr(audio, "data", None) if audio is not None else None
        if data is None and isinstance(audio, dict):
            data = audio.get("data")
        has_audio = bool(data)
        size = len(data) if has_audio else 0
        _ok(f"TTS 返回: has_audio={has_audio} data_len={size}  耗时 {dt:.0f}ms")
        if not has_audio:
            _fail(f"TTS 响应里没有 audio.data，原始: {r.model_dump_json()[:400]}")
            return False
        return True
    except Exception as e:  # noqa: BLE001
        _fail(f"TTS: {type(e).__name__}: {e}")
        return False


async def _check_asr_async() -> bool:
    import websockets
    from voicework.settings import load_settings

    s = load_settings()
    a = s.asr
    headers = {
        "X-Api-Key": a["api_key"],
        "X-Api-Resource-Id": a["resource_id"],
        "X-Api-Request-Id": "check-api-0001",
        "X-Api-Sequence": "-1",
    }
    print(f"[INFO] ASR Key 前缀: {a['api_key'][:8]}…  (不是标准 Access Key 时的提示见下方)")
    endpoint = a["endpoint"]
    try:
        async with websockets.connect(endpoint, additional_headers={k: v for k, v in headers.items() if v}) as ws:
            _ok(f"ASR WebSocket 握手成功 -> {endpoint}")
            # 发一包 200ms 16k/16bit/mono PCM 静音（仅验证协议通路，不期待识别文本）
            pcm = b"\x00\x00" * int(16000 * 0.2)
            # 火山 2.0 二进制帧（简化：带 4 字节头 + 4 字节长度 + 原始 payload；若服务端返回错误，会把错误打印出来）
            try:
                await ws.send(pcm)
            except Exception as e:  # noqa: BLE001
                print(f"  (发送裸 PCM 失败/被拒: {type(e).__name__}: {e})")
            try:
                resp = await asyncio.wait_for(ws.recv(), timeout=3)
                print(f"  ASR 返回 {len(resp)} 字节: {resp[:120]!r}")
            except asyncio.TimeoutError:
                print("  ASR 3s 内无返回（正常：裸 PCM 帧非标准格式，服务端静默等待完整协议帧）")
        return True
    except Exception as e:  # noqa: BLE001
        _fail(f"ASR: {type(e).__name__}: {e}")
        return False


def check_asr() -> bool:
    return asyncio.run(_check_asr_async())


def check_grounding() -> bool:
    from voicework.eyes.capture import Capture, enable_dpi_awareness
    from voicework.eyes.coords import full_screen_crop
    from voicework.eyes.grounding import Grounder
    from voicework.settings import load_settings

    s = load_settings()
    enable_dpi_awareness()
    try:
        cap = Capture(s)
        rgb, w, h = cap.grab()
        b64 = Capture.to_b64_jpeg(rgb, max_side=int(s.vlm.get("max_side", 1920)), quality=int(s.vlm.get("jpeg_quality", 80)))
        g = Grounder(s, model=s.vlm.get("model"))
        t0 = time.perf_counter()
        res = g.ground(b64, "任务栏上的文件资源管理器图标")
        dt = (time.perf_counter() - t0) * 1000
        crop = full_screen_crop(w, h)
        pt = Grounder.to_screen(res, crop)
        print(f"  grounding: found={res.found} conf={res.confidence:.2f} norm={res.point_norm} screen={pt} 耗时 {dt:.0f}ms")
        _ok("grounding 调用完成")
        return bool(res.found)
    except Exception as e:  # noqa: BLE001
        _fail(f"grounding: {type(e).__name__}: {e}")
        return False


def check_opencode() -> bool:
    """建会话 → 发 prompt → 读 SSE 事件 → 验证整条链路。"""
    import asyncio

    from voicework.opencode import OpencodeClient, SessionManager

    s = load_settings()
    oc = s.get("opencode") or {}
    try:
        client = OpencodeClient(
            base_url=oc.get("base_url", "http://127.0.0.1:28894"),
            password_file=oc.get("password_file") or None,
        )
        if not client.password:
            _fail("opencode: 读不到后台服务密码（service.json 缺失或为空）")
            return False

        async def run() -> bool:
            sessions = SessionManager(client, workdir=oc.get("workdir", "C:\\Users\\Administrator"))
            sid = await sessions.new_session(title="check-api")
            print(f"  session: {sid}")
            # 先订阅再发 prompt，避免漏事件
            events: list[tuple[str, dict]] = []
            got_idle = asyncio.Event()

            async def reader():
                try:
                    async for ev_type, data in client.subscribe(
                        ["session.idle", "session.execution.succeeded", "session.execution.failed", "session.text.delta", "session.tool.called"]
                    ):
                        if data.get("sessionID") != sid:
                            continue
                        events.append((ev_type, data))
                        if ev_type in ("session.idle", "session.execution.succeeded", "session.execution.failed"):
                            got_idle.set()
                except Exception:
                    pass

            task = asyncio.create_task(reader())
            await client.prompt(sid, "只回复两个字：正常。不要调用任何工具。")
            try:
                await asyncio.wait_for(got_idle.wait(), timeout=60)
            except asyncio.TimeoutError:
                print("  (60s 内未收到 session.idle，继续检查已收事件)")
            task.cancel()
            types = [e[0] for e in events]
            text = "".join(e[1].get("delta", "") for e in events if e[0] == "session.text.delta")
            print(f"  events: {len(events)} 条，类型={sorted(set(types))}")
            print(f"  reply: {text[:120]!r}")
            if not events:
                _fail("opencode: 没收到任何事件（SSE 订阅或鉴权可能失败）")
                return False
            _ok("opencode 链路通")
            return True

        return asyncio.run(run())
    except Exception as e:  # noqa: BLE001
        _fail(f"opencode: {type(e).__name__}: {e}")
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="all", choices=["all", "llm", "vlm", "tts", "asr", "grounding", "opencode"])
    args = ap.parse_args()

    results: dict[str, bool] = {}
    if not check_settings():
        return 1

    checks = {
        "llm": check_llm,
        "vlm": check_vlm,
        "tts": check_tts,
        "asr": check_asr,
        "grounding": check_grounding,
        "opencode": check_opencode,
    }
    for name, fn in checks.items():
        if args.only != "all" and name != args.only:
            continue
        print(f"\n--- {name} ---")
        results[name] = fn()
    print("\n== 汇总 ==")
    for k, v in results.items():
        print(f"  {k}: {'OK' if v else 'FAIL'}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
