"""小米 MiMo TTS 客户端：OpenAI 兼容 chat.completions，流式/非流式。

实测要点：
- messages 必须含 assistant 角色，assistant.content 即要合成的文本
- 非流式：choices[0].message.audio.data（base64 → 音频）
- 流式：choices[0].delta.audio.data（多个 base64 块）
"""
from __future__ import annotations

import os
from typing import AsyncIterator

from openai import AsyncOpenAI

from ..settings import Settings

# MiMo 流式返回的是裸 PCM16（无 WAV 头）；采样率与 synthesize() 的 WAV 一致
STREAM_SAMPLE_RATE = 24000
STREAM_CHANNELS = 1


class MimmoTTS:
    def __init__(self, settings: Settings):
        tts = settings.tts
        self._model = tts.get("model") or os.environ.get("MIMO_TTS_MODEL", "mimo-v2.5-tts")
        self._voice = tts.get("voice") or ""
        self._stream = bool(tts.get("stream", True))
        self._client = AsyncOpenAI(
            api_key=tts.get("api_key") or os.environ.get("MIMO_API_KEY", ""),
            base_url=tts.get("base_url") or os.environ.get("MIMO_BASE_URL", "https://api.xiaomimimo.com/v1"),
            timeout=60,
        )

    async def synthesize(self, text: str) -> bytes:
        """非流式：返回音频二进制。"""
        r = await self._client.chat.completions.create(
            model=self._model,
            messages=[{"role": "user", "content": "请朗读。"}, {"role": "assistant", "content": text}],
            stream=False,
            extra_body={"voice": self._voice} if self._voice else None,
        )
        msg = r.choices[0].message
        audio = getattr(msg, "audio", None)
        data = None
        if audio is not None:
            data = audio.get("data") if isinstance(audio, dict) else getattr(audio, "data", None)
            if data is None and isinstance(audio, dict):
                data = audio.get("data")
        if not data:
            raise RuntimeError("MiMo TTS 响应中没有 audio.data")
        import base64

        return base64.b64decode(data)

    async def _audio_b64_chunks(self, text: str) -> AsyncIterator[str]:
        """流式请求：yield 每个 delta 里的 base64 音频块。"""
        stream = await self._client.chat.completions.create(
            model=self._model,
            messages=[{"role": "user", "content": "请朗读。"}, {"role": "assistant", "content": text}],
            stream=True,
            extra_body={"voice": self._voice} if self._voice else None,
        )
        async for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta is None:
                continue
            audio = getattr(delta, "audio", None)
            data = None
            if isinstance(audio, dict):
                data = audio.get("data")
            elif audio is not None:
                data = getattr(audio, "data", None)
            if data:
                yield data

    async def stream(self, text: str) -> AsyncIterator[str]:
        """流式：yield base64 音频块（兼容旧接口；新代码用 stream_pcm）。"""
        async for data in self._audio_b64_chunks(text):
            yield data

    async def stream_pcm(self, text: str) -> AsyncIterator[bytes]:
        """流式：yield 裸 PCM16 字节块（24000Hz 单声道，无文件头，可直接喂输出流）。"""
        import base64

        async for data in self._audio_b64_chunks(text):
            try:
                raw = base64.b64decode(data)
            except Exception:
                continue
            if raw:
                yield raw
