"""音频播放：整段音频（soundfile 解码）+ 流式裸 PCM16（RawOutputStream）；支持 barge-in 立即清空。"""
from __future__ import annotations

import base64
import io
import queue
import threading
from typing import Any, Callable, Iterable


class Player:
    """轻量播放器：

      - play(raw)：soundfile 解码 WAV/MP3 等整段音频并播放；
      - open_pcm / feed_pcm / finish_pcm：边收边播裸 PCM16（MiMo TTS 流式）；
      - stop()：立刻打断当前播放（Esc / 停止）。
    """

    def __init__(self, stream_factory: Callable[..., Any] | None = None) -> None:
        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._playing = False
        self._last_error = ""
        self._stream_factory = stream_factory
        self._pcm_q: "queue.Queue[bytes | None] | None" = None
        self._pcm_thread: threading.Thread | None = None
        self._pcm_stream: Any = None
        self._pcm_stop = threading.Event()
        self._pcm_active = False
        self._pcm_result: tuple[bool, str] = (True, "")

    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def last_error(self) -> str:
        return self._last_error

    # ── 整段音频播放 ────────────────────────────────────────────
    def play(self, raw: bytes, blocking: bool = True) -> bool:
        """播放一段音频（WAV/MP3/OGG 等）；失败返回 False，原因见 last_error。"""
        if not raw:
            self._last_error = "音频为空"
            return False
        self._stop_evt.clear()
        if blocking:
            return self._play_sync(raw)
        threading.Thread(target=self._play_sync, args=(raw,), daemon=True).start()
        return True

    def play_stream(self, chunks: Iterable[bytes]) -> bool:
        """按顺序播放多个音频块；任一块失败返回 False。"""
        ok = True
        for raw in chunks:
            if self._stop_evt.is_set():
                break
            if raw:
                ok = self._play_sync(raw) and ok
        return ok

    def _play_sync(self, raw: bytes) -> bool:
        try:
            import soundfile as sf

            data, rate = sf.read(io.BytesIO(raw), dtype="float32", always_2d=True)
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self._last_error = f"音频解码失败: {type(e).__name__}: {e}"
                self._playing = False
            return False
        try:
            import sounddevice as sd
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self._last_error = f"音频输出不可用: {type(e).__name__}: {e}"
                self._playing = False
            return False
        if self._stop_evt.is_set():
            return False
        with self._lock:
            self._playing = True
            self._last_error = ""
        ok = True
        try:
            sd.play(data, rate)
            while True:
                st = sd.get_stream()
                if st is None or not st.active:
                    break
                if self._stop_evt.is_set():
                    sd.stop()
                    break
                sd.sleep(50)
        except Exception as e:  # noqa: BLE001
            ok = False
            with self._lock:
                self._last_error = f"音频播放失败: {type(e).__name__}: {e}"
        finally:
            with self._lock:
                self._playing = False
        return ok

    # ── 流式 PCM 播放 ───────────────────────────────────────────
    def open_pcm(self, sample_rate: int = 24000, channels: int = 1) -> None:
        """打开输出流并启动后台写线程；之后用 feed_pcm 喂块、finish_pcm 收尾。"""
        self._stop_evt.clear()
        self._pcm_stop.clear()
        q: "queue.Queue[bytes | None]" = queue.Queue()
        with self._lock:
            self._pcm_q = q
            self._pcm_result = (True, "")
            self._pcm_active = True
            self._playing = True
            self._last_error = ""
            th = threading.Thread(
                target=self._pcm_worker,
                args=(q, int(sample_rate), int(channels)),
                daemon=True,
            )
            self._pcm_thread = th
        th.start()

    def feed_pcm(self, chunk: bytes) -> None:
        """把裸 PCM16 块放入播放队列（非阻塞）。"""
        if not chunk:
            return
        q = self._pcm_q
        if q is None or self._pcm_stop.is_set() or self._stop_evt.is_set():
            return
        try:
            q.put_nowait(bytes(chunk))
        except Exception:
            pass

    def finish_pcm(self) -> tuple[bool, str]:
        """通知流结束并等待播完；返回 (是否成功, 错误信息)。"""
        q = self._pcm_q
        th = self._pcm_thread
        if q is not None:
            try:
                q.put(None)
            except Exception:
                pass
        if th is not None and th is not threading.current_thread():
            th.join(timeout=30.0)
        with self._lock:
            return self._pcm_result

    def _pcm_worker(self, q: "queue.Queue[bytes | None]", sample_rate: int, channels: int) -> None:
        stream = None
        err = ""
        try:
            if self._stream_factory is not None:
                stream = self._stream_factory(samplerate=sample_rate, channels=channels, dtype="int16")
            else:
                import sounddevice as sd

                stream = sd.RawOutputStream(samplerate=sample_rate, channels=channels, dtype="int16")
            with self._lock:
                self._pcm_stream = stream
            stream.start()
            while True:
                try:
                    chunk = q.get(timeout=0.1)
                except queue.Empty:
                    if self._pcm_stop.is_set() or self._stop_evt.is_set():
                        break
                    continue
                if chunk is None:
                    break
                if self._pcm_stop.is_set() or self._stop_evt.is_set():
                    break
                if chunk:
                    stream.write(chunk)
            if self._pcm_stop.is_set() or self._stop_evt.is_set():
                abort = getattr(stream, "abort", None)
                if callable(abort):
                    abort()
        except Exception as e:  # noqa: BLE001
            if not (self._pcm_stop.is_set() or self._stop_evt.is_set()):
                err = f"{type(e).__name__}: {e}"
        finally:
            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass
            with self._lock:
                self._pcm_stream = None
                self._pcm_active = False
                self._pcm_result = (err == "", err)
                self._last_error = err
                self._playing = False
            try:
                while q.get_nowait() is not None:
                    pass
            except Exception:
                pass

    def stop(self) -> None:
        """barge-in：立刻停止当前播放（整段音频 + 流式 PCM 都打断）。"""
        self._stop_evt.set()
        self._pcm_stop.set()
        with self._lock:
            stream = self._pcm_stream
            q = self._pcm_q
        if stream is not None:
            try:
                abort = getattr(stream, "abort", None)
                if callable(abort):
                    abort()
                else:
                    stream.stop()
            except Exception:
                pass
        if q is not None:
            try:
                q.put_nowait(None)
            except Exception:
                pass
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:
            pass

    @staticmethod
    def pcm_to_wav(pcm: bytes, sample_rate: int = 24000, channels: int = 1) -> bytes:
        """给裸 PCM16 加上 WAV 头，便于 soundfile / 整段播放器兜底。"""
        import wave

        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(channels)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes(pcm)
        return buf.getvalue()

    @staticmethod
    def decode_b64_audio(b64: str) -> bytes:
        return base64.b64decode(b64)
