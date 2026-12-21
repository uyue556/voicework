"""火山引擎 豆包流式语音识别 2.0（双向流式优化版）协议实现。

协议（wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async）：

  请求帧 = 4 字节头 + [4 字节序号(仅 audio-only 包)] + 4 字节(gzip 后) payload 长度 + gzip(JSON/PCM)
    请求头字节：
      byte0: 高 4 位 = 消息类型（1=full client, 2=audio only），低 4 位 = 头长/4（=1）
      byte1: 高 4 位 = flags（1=正包, 2=负包/最后一包），低 4 位 = 序列化（1=JSON）
      byte2: 高 4 位 = 压缩方式（1=gzip），低 4 位 = 0（保留）
      byte3: 0x00
  响应帧（实测 2026-12-17）：
    第 1 个字节为 0x11/0x11 等：高 4 位 = 消息类型（1=full server response），低 4 位 = 头长/4（=1，即 4 字节）
    第 2 个字节：高 4 位 = flags（9=带序号），
    第 3-4 字节 = 保留
    然后 4 字节大端 int32 = sequence
    然后 4 字节大端 uint32 = payload 长度
    然后 payload（未压缩 JSON，带 UTF-8）
  错误响应：message_type = 0xF，格式为 4 字节头 + 4 字节错误码 + 4 字节 len + 错误 JSON
  payload JSON 结构：
    {"audio_info": {...}, "result": {"additions": {...}, "text": "...", "utterances": [
        {"definite": bool, "text": "...", "start_time": ms, "end_time": ms, ...}
    ]}}

实测要点：
  - 握手头：X-Api-Key + X-Api-Resource-Id + X-Api-Request-Id + X-Api-Sequence=-1
  - audio-only 包必须 gzip 压缩（byte2 高 4 位 = 1），否则报 "unable to ungzip payload"
  - 发送完最后一包（flags=2，空 payload）后，服务端逐个返回结果，最后断开（1000）
  - 响应里的 definite 字段在 result.utterances[i].definite，决定“这句是否已定稿”
"""
from __future__ import annotations

import asyncio
import gzip
import json
import struct
import uuid
from dataclasses import dataclass
from typing import Any

import websockets

_H_FULL_CLIENT = bytes([0x11, 0x10, 0x11, 0x00])  # full client request（JSON+gzip）
_H_AUDIO_ONLY = bytes([0x11, 0x20, 0x11, 0x01])  # 音频包（正包）
_H_AUDIO_LAST = bytes([0x11, 0x22, 0x11, 0x01])  # 最后一包（负包）


@dataclass
class AsrResult:
    text: str
    definite: bool
    is_last: bool
    raw: dict[str, Any]


def parse_response(resp: bytes) -> tuple[int, int | None, dict[str, Any]]:
    """解析一帧服务端响应，返回 (message_type, sequence, payload_dict)。"""
    if len(resp) < 4:
        return 0, None, {}
    header = resp[0]
    msg_type = (header >> 4) & 0x0F
    header_size = (header & 0x0F) * 4
    off = header_size
    seq: int | None = None

    # 错误响应：msg_type == 0xF
    if msg_type == 0xF:
        if len(resp) >= off + 4:
            seq = struct.unpack(">i", resp[off : off + 4])[0]
            off += 4
        if len(resp) >= off + 4:
            size = struct.unpack(">I", resp[off : off + 4])[0]
            off += 4
            body = resp[off : off + size]
        else:
            body = resp[off:]
        return msg_type, seq, {"error": body.decode("utf-8", "replace")}

    # 实测：0x11 0x91 0x10 0x00 | 4B seq | 4B size | payload(JSON)
    # 其中 byte1 高 4 位 = 9 (flags: 带序号)
    flags = (resp[1] >> 4) & 0x0F
    if flags & 0x08:  # has sequence
        if len(resp) >= off + 4:
            seq = struct.unpack(">i", resp[off : off + 4])[0]
            off += 4
    if len(resp) < off + 4:
        return msg_type, seq, {}
    size = struct.unpack(">I", resp[off : off + 4])[0]
    off += 4
    body = resp[off : off + size]

    # 压缩标志（byte2 高 4 位）
    compression = (resp[2] >> 4) & 0x0F if len(resp) > 2 else 0
    if compression == 1:
        try:
            body = gzip.decompress(body)
        except Exception:
            pass
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except Exception:
        data = {"raw": body.decode("utf-8", "replace")[:500]}
    return msg_type, seq, data


def extract_result(data: dict[str, Any]) -> tuple[str, bool, bool]:
    """从响应 JSON 提取 (text, definite, is_last)。"""
    result = data.get("result") or {}
    text = result.get("text") or ""
    definite = False
    utterances = result.get("utterances") or []
    if isinstance(utterances, list) and utterances:
        # 取“最后一个”分句的 definite 状态（完整句中应都为 True）
        definite = bool(utterances[0].get("definite"))
    is_last = bool(result.get("is_last_package")) or bool(data.get("is_last"))
    return text, definite, is_last


class VolcanoASR:
    """火山双向流式 ASR 会话（一句话一个会话）。

    用法：
        asr = VolcanoASR(endpoint, api_key, resource_id, request={...})
        await asr.connect()
        async for r in asr.send_frame(pcm): ...
        results = await asr.finish()
    """

    def __init__(self, endpoint: str, api_key: str, resource_id: str, request: dict[str, Any] | None = None):
        self.endpoint = endpoint
        self.api_key = api_key
        self.resource_id = resource_id
        self.request = request or {}
        self._ws = None
        self._closed = False

    def _headers(self) -> dict[str, str]:
        return {
            "X-Api-Key": self.api_key,
            "X-Api-Resource-Id": self.resource_id,
            "X-Api-Request-Id": str(uuid.uuid4()),
            "X-Api-Sequence": "-1",
        }

    async def connect(self) -> None:
        self._ws = await websockets.connect(self.endpoint, additional_headers=self._headers(), max_size=16 * 1024 * 1024)
        payload = json.dumps(self.request, ensure_ascii=False).encode("utf-8")
        comp = gzip.compress(payload)
        await self._ws.send(_H_FULL_CLIENT + struct.pack(">I", len(comp)) + comp)
        # 读掉 handshake 响应（msg_type=1, seq=0, 内容是 result.additions.log_id）
        try:
            raw = await asyncio.wait_for(self._ws.recv(), 5)
            mt, seq, data = parse_response(raw if isinstance(raw, bytes) else raw.encode())
            if "error" in data:
                raise RuntimeError(f"ASR 握手失败: {data['error']}")
        except asyncio.TimeoutError:
            pass

    async def send_frame(self, pcm: bytes) -> list[AsrResult]:
        """发送一包 16k/16bit/mono PCM，返回这一瞬间收到的结果（非阻塞）。"""
        comp = gzip.compress(pcm)
        await self._ws.send(_H_AUDIO_ONLY + struct.pack(">I", len(comp)) + comp)
        return await self._drain(timeout=0.02)

    async def finish(self, timeout: float = 6.0) -> list[AsrResult]:
        """发送最后一包（空 payload），收完所有剩余结果并关闭。"""
        comp = gzip.compress(b"")
        await self._ws.send(_H_AUDIO_LAST + struct.pack(">I", len(comp)) + comp)
        out = await self._drain(timeout=timeout, until_close=True)
        await self.close()
        return out

    async def _drain(self, timeout: float = 0.05, until_close: bool = False) -> list[AsrResult]:
        out: list[AsrResult] = []
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            try:
                raw = await asyncio.wait_for(self._ws.recv(), timeout=remaining if until_close else min(remaining, 0.02))
            except asyncio.TimeoutError:
                if until_close:
                    break
                return out
            except Exception:
                # 连接被服务端关闭（1000）——正常结束
                return out
            if isinstance(raw, str):
                try:
                    data = json.loads(raw)
                except Exception:
                    data = {"raw": raw}
                mt, seq = 0, None
            else:
                mt, seq, data = parse_response(raw)
            if "error" in data:
                raise RuntimeError(f"ASR 错误: {data['error']}")
            text, definite, is_last = extract_result(data)
            if text or definite or is_last:
                out.append(AsrResult(text=text, definite=definite, is_last=is_last, raw=data))
            if until_close and is_last:
                break
        return out

    async def close(self) -> None:
        if self._ws is not None and not self._closed:
            self._closed = True
            try:
                await self._ws.close()
            except Exception:
                pass


def build_request(settings_asr: dict[str, Any]) -> dict[str, Any]:
    return {
        "audio": {
            "format": "pcm",
            "rate": int(settings_asr.get("sample_rate", 16000)),
            "bits": int(settings_asr.get("bits", 16)),
            "channel": int(settings_asr.get("channel", 1)),
        },
        "request": {
            "model_name": "bigmodel",
            "enable_nonstream": bool(settings_asr.get("enable_nonstream", True)),
            "result_type": settings_asr.get("result_type", "single"),
            "show_utterances": bool(settings_asr.get("show_utterances", True)),
            "end_window_size": int(settings_asr.get("end_window_size", 600)),
            "enable_accelerate_text": bool(settings_asr.get("enable_accelerate_text", True)),
            "accelerate_score": int(settings_asr.get("accelerate_score", 5)),
            "force_to_speech_time": int(settings_asr.get("force_to_speech_time", 1000)),
        },
    }


async def recognize_pcm(pcm: bytes, settings_asr: dict[str, Any], packet_bytes: int = 6400) -> list[AsrResult]:
    """便捷函数：整段 PCM 一次性喂完，返回所有结果。"""
    asr = VolcanoASR(
        endpoint=settings_asr["endpoint"],
        api_key=settings_asr["api_key"],
        resource_id=settings_asr["resource_id"],
        request=build_request(settings_asr),
    )
    await asr.connect()
    results: list[AsrResult] = []
    for i in range(0, len(pcm), packet_bytes):
        results.extend(await asr.send_frame(pcm[i : i + packet_bytes]))
    results.extend(await asr.finish())
    return results
