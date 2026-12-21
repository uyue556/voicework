"""麦克风采集：16kHz / 16bit / mono PCM 块 → 回调。

sounddevice 的 InputStream 使用 PortAudio 的 raw 回调，运行在 PortAudio 线程里；
回调里只做入队，不做重活（避免阻塞音频线程）。
"""
from __future__ import annotations

import queue
import threading
from typing import Callable

import numpy as np

SAMPLE_RATE = 16000
CHANNELS = 1
BLOCK_MS = 100          # 每块 100ms，方便流式喂 ASR
BLOCK_FRAMES = SAMPLE_RATE * BLOCK_MS // 1000  # 1600 帧


class MicRecorder:
    """启动一个后台线程从麦克风取 PCM，块通过 queue 交给消费者。"""

    def __init__(self, sample_rate: int = SAMPLE_RATE, block_frames: int = BLOCK_FRAMES):
        self._rate = sample_rate
        self._block = block_frames
        self._q: "queue.Queue[bytes]" = queue.Queue(maxsize=200)
        self._stream = None
        self._lock = threading.Lock()
        self._on_level: Callable[[float], None] | None = None

    def set_level_callback(self, cb: Callable[[float], None] | None) -> None:
        """每块音频算一次 RMS 音量（0..1），用于 HUD 波形。"""
        self._on_level = cb

    def _callback(self, indata, frames, time_info, status) -> None:  # noqa: ARG002
        try:
            self._q.put_nowait(bytes(indata))
        except queue.Full:
            # 丢弃最旧的一块，避免卡顿
            try:
                self._q.get_nowait()
                self._q.put_nowait(bytes(indata))
            except queue.Empty:
                pass
        if self._on_level is not None:
            try:
                arr = np.frombuffer(indata, dtype=np.int16).astype(np.float32) / 32768.0
                rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
                self._on_level(min(1.0, rms * 4.0))
            except Exception:
                pass

    def start(self) -> None:
        import sounddevice as sd

        with self._lock:
            if self._stream is not None:
                return
            self._stream = sd.InputStream(
                samplerate=self._rate,
                channels=CHANNELS,
                dtype="int16",
                blocksize=self._block,
                callback=self._callback,
            )
            self._stream.start()

    def stop(self) -> None:
        with self._lock:
            if self._stream is not None:
                try:
                    self._stream.stop()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None

    def read(self, timeout: float = 1.0) -> bytes | None:
        """取下一块 PCM；超时返回 None（便于配合 asyncio）。"""
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def read_nowait(self) -> bytes | None:
        try:
            return self._q.get_nowait()
        except queue.Empty:
            return None

    def clear(self) -> None:
        while True:
            try:
                self._q.get_nowait()
            except queue.Empty:
                return
