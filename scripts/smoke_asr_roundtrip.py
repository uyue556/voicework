"""端到端冒烟：TTS 合成语音 → 火山 ASR 识别（音频文件），校验文字一致。

不用麦克风：用 MiMo TTS 合成一段中文，转成 16k/16bit/mono PCM 喂给火山 ASR，
把 ASR 返回的最终定稿分句与合成文本比对（汉字级相似度），用来确认
「语音链路里 ASR 这一段」在真 key 下是可用的。

    .venv/Scripts/python.exe scripts/smoke_asr_roundtrip.py
"""
from __future__ import annotations

import asyncio
import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voicework.asr.volcano import AsrResult, VolcanoASR, build_request
from voicework.settings import load_settings

TEXT = "今天天气真不错，帮我把桌面上的文件整理一下。"


def tts_text(text: str) -> bytes:
    from openai import OpenAI

    s = load_settings()
    c = OpenAI(api_key=s.tts["api_key"], base_url=s.tts["base_url"], timeout=60)
    r = c.chat.completions.create(
        model=s.tts["model"],
        messages=[{"role": "user", "content": "请朗读。"}, {"role": "assistant", "content": text}],
        stream=False,
    )
    msg = r.choices[0].message
    audio = getattr(msg, "audio", None) or msg.model_extra.get("audio")
    b64 = audio["data"] if isinstance(audio, dict) else audio.data
    return base64.b64decode(b64)


def decode_to_pcm(raw: bytes) -> bytes:
    from io import BytesIO

    import numpy as np
    import soundfile as sf

    data, rate = sf.read(BytesIO(raw), dtype="int16")
    x = data.astype(np.float32)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if rate != 16000:
        n = int(len(x) * 16000 / rate)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    return x.astype(np.int16).tobytes()


def edit_similarity(a: str, b: str) -> float:
    """字符级 Levenshtein 相似度，忽略标点。"""
    import re

    a = re.sub(r"[，。！？、,.!? ]", "", a)
    b = re.sub(r"[，。！？、,.!? ]", "", b)
    if not a and not b:
        return 1.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return 1 - prev[-1] / max(len(a), len(b))


async def main() -> int:
    s = load_settings()
    raw = tts_text(TEXT)
    pcm = decode_to_pcm(raw)
    asr = VolcanoASR(
        endpoint=s.asr["endpoint"],
        api_key=s.asr["api_key"],
        resource_id=s.asr["resource_id"],
        request=build_request(s.asr),
    )
    await asr.connect()
    results: list[AsrResult] = []
    pkt = 6400
    for i in range(0, len(pcm), pkt):
        results.extend(await asr.send_frame(pcm[i : i + pkt]))
    results.extend(await asr.finish())

    final = "".join(r.text for r in results if r.definite) or (results[-1].text if results else "")
    sim = edit_similarity(TEXT, final)
    print(f"合成文本: {TEXT}")
    print(f"识别文本: {final}")
    print(f"相似度: {sim:.2f}  分句结果数: {len(results)}")
    ok = sim >= 0.9
    print("[OK] 往返识别通过" if ok else "[FAIL] 往返识别相似度过低")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
