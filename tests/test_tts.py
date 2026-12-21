"""TTS 播报与播放器测试（不依赖麦克风 / 扬声器 / 外网）。"""
from __future__ import annotations

import asyncio
import io

import soundfile as sf

from voicework.agent import events as ev
from voicework.agent.events import EventBus
from voicework.agent.runtime import AgentRuntime
from voicework.audio.player import Player
from voicework.settings import Settings
from voicework.tts import mimo as mimo_mod


# ── Player ─────────────────────────────────────────────────────
class _FakeStream:
    def __init__(self, **kw):
        self.kw = kw
        self.written = bytearray()
        self.started = False
        self.stopped = False
        self.closed = False
        self.aborted = False

    def start(self):
        self.started = True

    def write(self, data):
        self.written.extend(data)

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True

    def abort(self):
        self.aborted = True


def test_pcm_to_wav_roundtrip():
    pcm = b"\x01\x00\x02\x00" * 12000  # 1s @24k mono
    wav = Player.pcm_to_wav(pcm, 24000, 1)
    assert wav[:4] == b"RIFF"
    data, rate = sf.read(io.BytesIO(wav), dtype="int16")
    assert rate == 24000
    assert len(data) == 24000
    assert int(data[0]) == 1


def test_play_invalid_audio_reports_error():
    p = Player()
    assert p.play(b"not audio at all") is False
    assert "音频解码失败" in p.last_error
    assert p.playing is False


def test_player_pcm_stream_feeds_and_closes():
    holder: dict = {}

    def make(**kw):
        holder["s"] = _FakeStream(**kw)
        return holder["s"]

    p = Player(stream_factory=make)
    p.open_pcm(sample_rate=24000, channels=1)
    p.feed_pcm(b"\x01\x00" * 10)
    p.feed_pcm(b"\x02\x00" * 10)
    ok, err = p.finish_pcm()
    s = holder["s"]
    assert (ok, err) == (True, "")
    assert s.kw == {"samplerate": 24000, "channels": 1, "dtype": "int16"}
    assert bytes(s.written) == b"\x01\x00" * 10 + b"\x02\x00" * 10
    assert s.started and s.stopped and s.closed
    assert p.playing is False


def test_player_pcm_stream_stop_aborts():
    holder: dict = {}

    def make(**kw):
        holder["s"] = _FakeStream(**kw)
        return holder["s"]

    p = Player(stream_factory=make)
    p.open_pcm()
    p.feed_pcm(b"\x01\x00" * 10)
    p.stop()
    ok, _err = p.finish_pcm()
    s = holder["s"]
    assert p.playing is False
    assert s.aborted or s.stopped
    assert s.closed
    assert ok in (True, False)


def test_player_pcm_stream_open_error_visible():
    def make(**kw):
        raise RuntimeError("no output device")

    p = Player(stream_factory=make)
    p.open_pcm()
    p.feed_pcm(b"\x00\x00")
    ok, err = p.finish_pcm()
    assert ok is False
    assert "no output device" in err
    assert "no output device" in p.last_error
    assert p.playing is False


# ── AgentRuntime._speak ────────────────────────────────────────
class _FakePlayer:
    def __init__(self):
        self.playing = False
        self.last_error = ""
        self.opened = None
        self.fed: list[bytes] = []
        self.finished = 0
        self.played: list[bytes] = []
        self.play_ok = True
        self.stopped = 0

    def open_pcm(self, sample_rate=24000, channels=1):
        self.opened = (sample_rate, channels)
        self.playing = True

    def feed_pcm(self, chunk):
        self.fed.append(bytes(chunk))

    def finish_pcm(self):
        self.finished += 1
        self.playing = False
        return (True, "")

    def play(self, raw, blocking=True):
        self.played.append(raw)
        if not self.play_ok:
            self.last_error = "no speaker"
        return self.play_ok

    def stop(self):
        self.stopped += 1
        self.playing = False

    @staticmethod
    def pcm_to_wav(pcm, sample_rate=24000, channels=1):
        return Player.pcm_to_wav(pcm, sample_rate, channels)


def _run_speak(settings: Settings, fake_tts, fake_player: _FakePlayer):
    bus = EventBus()
    events: list[tuple[str, dict]] = []
    bus.on(ev.EVT_STATE, lambda e: events.append((ev.EVT_STATE, dict(e.data))))
    bus.on(ev.EVT_ERROR, lambda e: events.append((ev.EVT_ERROR, dict(e.data))))
    rt = AgentRuntime(settings, bus)
    rt._player = fake_player
    asyncio.run(rt._speak("你好"))
    return events


def test_speak_streams_pcm_without_error(monkeypatch):
    class FakeTTS:
        def __init__(self, _s):
            self.synth_called = False

        async def stream_pcm(self, text):
            yield b"\x01\x00" * 8
            yield b"\x02\x00" * 8

        async def synthesize(self, text):
            self.synth_called = True
            return b"WAV"

    monkeypatch.setattr(mimo_mod, "MimmoTTS", FakeTTS)
    player = _FakePlayer()
    events = _run_speak(Settings({"tts": {"enabled": True, "stream": True, "api_key": "k"}}), FakeTTS, player)
    assert player.opened == (24000, 1)
    assert b"".join(player.fed) == b"\x01\x00" * 8 + b"\x02\x00" * 8
    assert player.finished == 1
    assert not player.played
    assert any(k == ev.EVT_STATE and p.get("state") == "speaking" for k, p in events)
    assert not any(k == ev.EVT_ERROR for k, _ in events)


def test_speak_falls_back_to_synthesize(monkeypatch):
    class FakeTTS:
        def __init__(self, _s):
            self.synth = 0

        async def stream_pcm(self, text):
            raise RuntimeError("stream broke")
            yield b""  # pragma: no cover

        async def synthesize(self, text):
            self.synth += 1
            return b"RIFF-WAV"

    monkeypatch.setattr(mimo_mod, "MimmoTTS", FakeTTS)
    player = _FakePlayer()
    events = _run_speak(Settings({"tts": {"enabled": True, "stream": True, "api_key": "k"}}), FakeTTS, player)
    assert player.finished == 1
    assert player.played == [b"RIFF-WAV"]
    assert not any(k == ev.EVT_ERROR for k, _ in events)


def test_speak_emits_error_when_all_paths_fail(monkeypatch):
    class FakeTTS:
        def __init__(self, _s):
            pass

        async def stream_pcm(self, text):
            raise RuntimeError("stream broke")
            yield b""  # pragma: no cover

        async def synthesize(self, text):
            return b"RIFF-WAV"

    monkeypatch.setattr(mimo_mod, "MimmoTTS", FakeTTS)
    player = _FakePlayer()
    player.play_ok = False
    events = _run_speak(Settings({"tts": {"enabled": True, "stream": True, "api_key": "k"}}), FakeTTS, player)
    errs = [p.get("message", "") for k, p in events if k == ev.EVT_ERROR]
    assert errs and "TTS:" in errs[0] and "no speaker" in errs[0]


def test_speak_disabled_skips(monkeypatch):
    called = {"n": 0}

    class FakeTTS:
        def __init__(self, _s):
            called["n"] += 1

    monkeypatch.setattr(mimo_mod, "MimmoTTS", FakeTTS)
    player = _FakePlayer()
    events = _run_speak(Settings({"tts": {"enabled": False}}), FakeTTS, player)
    assert events == []
    assert called["n"] == 0
    assert player.played == [] and player.opened is None
