"""opencode 后端服务探测辅助单测。"""
from __future__ import annotations

import asyncio

from voicework.opencode.client import OpencodeClient
from voicework.workbench.backends import opencode_backend as ob


def test_client_switch_model_payload(monkeypatch):
    client = OpencodeClient(password="x")
    calls = []

    async def fake_request(method, path, payload=None):
        calls.append((method, path, payload))
        return {}

    monkeypatch.setattr(client, "_request_json", fake_request)
    asyncio.run(client.switch_model("sid1", "ds", "deepseek-flash", "high"))
    asyncio.run(client.switch_model("sid1", "ds", "deepseek-flash"))
    assert calls[0] == ("POST", "/api/session/sid1/model", {"model": {"id": "deepseek-flash", "providerID": "ds", "variant": "high"}})
    assert calls[1] == ("POST", "/api/session/sid1/model", {"model": {"id": "deepseek-flash", "providerID": "ds"}})


def test_ensure_service_local_missing_cli_gives_friendly_error(monkeypatch):
    monkeypatch.setenv("PATH", "")
    ok, msg = asyncio.run(ob.ensure_service("http://127.0.0.1:59999", wait_s=0.5))
    assert ok is False
    assert "opencode service start" in msg and "未运行" in msg


def test_ensure_service_remote_unreachable():
    ok, msg = asyncio.run(ob.ensure_service("http://198.51.100.1:9"))
    assert ok is False and "无法连接 opencode 服务" in msg
