"""集成测试：用真实 opencode 后台服务跑 OpencodeRunner 的事件翻译。

需要本机 opencode 后台服务在跑（service.json 有密码）；不可用时自动 skip。
运行：.venv/Scripts/python.exe -m pytest tests/test_opencode_runner.py -q
"""
from __future__ import annotations

import asyncio

import pytest

from voicework.agent import events as ev
from voicework.agent.events import EventBus
from voicework.opencode import OpencodeClient, OpencodeRunner, SessionManager


def _service_available() -> bool:
    from voicework.opencode.client import read_password

    return bool(read_password())


pytestmark = pytest.mark.skipif(not _service_available(), reason="本机 opencode 后台服务不可用（无 service.json 密码）")


def _make(bus: EventBus):
    client = OpencodeClient()
    sessions = SessionManager(client, workdir="C:\\Users\\Administrator")
    runner = OpencodeRunner(client, sessions, bus, permission_timeout_s=2.0)
    return runner, client


def test_runner_text_and_done():
    """发一句简单任务，确认收到 assistant_delta、done 事件。"""
    bus = EventBus()
    seen: list[str] = []
    for kind in (ev.EVT_STATE, ev.EVT_ASSISTANT_DELTA, ev.EVT_DONE, ev.EVT_ERROR, ev.EVT_TOOL_CALL):
        bus.on(kind, lambda e, k=kind: seen.append(k))

    async def run():
        runner, client = _make(bus)
        await runner.run("只回复两个字：正常。不要调用任何工具。", timeout_s=60)
        await runner.stop()
        return seen

    events = asyncio.run(run())
    assert ev.EVT_ASSISTANT_DELTA in events
    assert ev.EVT_DONE in events
    assert ev.EVT_ERROR not in events


def test_runner_tool_call():
    """让 opencode 调一个工具（列目录），确认收到 tool_call / tool_result 事件。"""
    bus = EventBus()
    tool_calls: list[str] = []
    tool_results: list[bool] = []
    bus.on(ev.EVT_TOOL_CALL, lambda e: tool_calls.append(e.get("text", "")))
    bus.on(ev.EVT_TOOL_RESULT, lambda e: tool_results.append(bool(e.get("ok"))))

    async def run():
        runner, _ = _make(bus)
        await runner.run("列出 C:\\Users\\Administrator 目录下的文件名，只用一个工具。", timeout_s=120)
        await runner.stop()

    asyncio.run(run())
    assert tool_calls, "没有收到 tool_call 事件"
    assert tool_results, "没有收到 tool_result 事件"
    assert tool_calls[0]  # 有可读描述
