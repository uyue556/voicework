"""opencode 后台服务客户端（v2 HTTP API + SSE 事件流）。

本机 opencode 后台服务默认监听 http://127.0.0.1:28894，鉴权方式为
HTTP Basic：用户名固定 ``opencode``，密码来自
``%USERPROFILE%\\.config\\opencode\\service.json`` 的 ``password`` 字段
（绝不写进代码）。

本模块只负责「说协议」：建会话 / 发消息 / 订阅事件 / 回复权限 / 打断。
业务编排（会话记忆、意图分流、事件翻译）在 ``session.py`` 与 ``runner.py``。
"""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlencode

import aiohttp

DEFAULT_BASE_URL = "http://127.0.0.1:28894"
DEFAULT_USERNAME = "opencode"

# 只订阅需要的原生事件类型（服务端支持按类型过滤，避免无关事件撑爆流）
EVENT_TYPES = [
    "session.text.delta",
    "session.tool.called",
    "session.tool.success",
    "session.tool.failed",
    "session.execution.succeeded",
    "session.execution.failed",
    "session.execution.interrupted",
    "session.idle",
    "permission.asked",
    "permission.replied",
]


class OpencodeError(RuntimeError):
    """调用 opencode 服务失败。"""


def _default_password_file() -> Path:
    return Path.home() / ".config" / "opencode" / "service.json"


def read_password(password_file: str | os.PathLike | None = None) -> str:
    """从 service.json 读后台服务密码；读不到返回空串（由上层报错）。"""
    path = Path(password_file) if password_file else _default_password_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return str(data.get("password", ""))
    except Exception:
        return ""


async def parse_sse_lines(lines: AsyncIterator[bytes]) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """把 SSE 原始字节行解析成 (event_type, data_dict)。

    服务端格式：``data: {"id":...,"type":"...","data":{...}}`` 每行一条，
    另有 ``: heartbeat`` 心跳行（忽略）。
    """
    buf: list[str] = []

    def _emit() -> tuple[str, dict[str, Any]] | None:
        if not buf:
            return None
        raw = "\n".join(buf)
        buf.clear()
        try:
            payload = json.loads(raw)
        except Exception:
            return None
        ev_type = str(payload.get("type", ""))
        data = payload.get("data") or {}
        if not isinstance(data, dict):
            data = {}
        return ev_type, data

    async for raw_line in lines:
        line = raw_line.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":
            item = _emit()
            if item is not None:
                yield item
            continue
        if line.startswith(":"):
            continue  # 心跳 / 注释
        if line.startswith("data:"):
            buf.append(line[5:].lstrip())
            continue
        # event: / id: / retry: 等字段忽略，以 data 内嵌的 type 为准


def _iter_sse_frames(text: str) -> list[str]:
    """把一个完整 SSE 文本块（可能含多条事件）拆成 data 行列表（测试用）。"""
    return re.findall(r"^data:\s*(.*)$", text, flags=re.MULTILINE)


class OpencodeClient:
    """opencode v2 API 的极简异步客户端。"""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        password: str | None = None,
        password_file: str | os.PathLike | None = None,
        username: str = DEFAULT_USERNAME,
        timeout_s: float = 30.0,
    ):
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.username = username
        self.password = password if password is not None else read_password(password_file)
        self.timeout_s = timeout_s
        token = base64.b64encode(f"{username}:{self.password}".encode("utf-8")).decode("ascii")
        self._auth_header = f"Basic {token}"

    # ── 内部 ────────────────────────────────────────────────────
    def _headers(self) -> dict[str, str]:
        return {"Authorization": self._auth_header, "Accept": "application/json"}

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    async def _request_json(self, method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
        timeout = aiohttp.ClientTimeout(total=self.timeout_s)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as sess:
                async with sess.request(method, self._url(path), headers=self._headers(), json=payload) as resp:
                    text = await resp.text()
                    if resp.status >= 400:
                        raise OpencodeError(f"{method} {path} -> HTTP {resp.status}: {text[:300]}")
                    if not text:
                        return None
                    try:
                        return json.loads(text)
                    except Exception:
                        return text
        except aiohttp.ClientError as e:
            raise OpencodeError(f"{method} {path} 连接失败: {type(e).__name__}: {e}") from e

    # ── 会话 ────────────────────────────────────────────────────
    async def create_session(
        self,
        directory: str | None = None,
        title: str | None = None,
        agent: str | None = None,
    ) -> str:
        """建会话，返回 session_id。"""
        body: dict[str, Any] = {}
        if directory:
            body["location"] = {"directory": directory}
        if title:
            body["title"] = title
        if agent:
            body["agent"] = agent
        data = await self._request_json("POST", "/api/session", body)
        session_id = (data or {}).get("data", {}).get("id") if isinstance(data, dict) else None
        if not session_id:
            raise OpencodeError(f"create_session 未返回 session id: {str(data)[:200]}")
        return str(session_id)

    async def prompt(self, session_id: str, text: str) -> dict[str, Any]:
        """把用户消息入队并启动 agent（不等执行完）。"""
        data = await self._request_json("POST", f"/api/session/{session_id}/prompt", {"text": text})
        return data if isinstance(data, dict) else {}

    async def list_messages(
        self,
        session_id: str,
        *,
        limit: int = 200,
        order: str = "asc",
        max_pages: int = 20,
    ) -> list[dict[str, Any]]:
        """读取会话消息（GET /api/session/{sid}/message），按 cursor.next 自动翻页。

        返回 opencode 原生消息列表（含 user / assistant / tool / idle / system 等类型），
        未进入 inbox 尚未完成的消息不在其中。翻页时只带 cursor，不混用 order。
        """
        out: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(max(1, int(max_pages))):
            if cursor:
                query = {"limit": str(limit), "cursor": cursor}
            else:
                query = {"limit": str(limit), "order": order}
            data = await self._request_json("GET", f"/api/session/{session_id}/message?{urlencode(query)}")
            items = data.get("data") if isinstance(data, dict) else data
            if not isinstance(items, list):
                break
            out.extend(m for m in items if isinstance(m, dict))
            cur = data.get("cursor") if isinstance(data, dict) else None
            cursor = str(cur.get("next") or "") if isinstance(cur, dict) else ""
            if not cursor:
                break
        return out

    async def switch_model(self, session_id: str, provider_id: str, model_id: str, variant: str = "") -> None:
        """切换会话使用的模型：POST /api/session/{sid}/model。"""
        ref: dict[str, Any] = {"id": model_id, "providerID": provider_id}
        if variant:
            ref["variant"] = variant
        await self._request_json("POST", f"/api/session/{session_id}/model", {"model": ref})

    async def interrupt(self, session_id: str) -> None:
        """打断会话当前执行（Esc / 停止）。"""
        try:
            await self._request_json("POST", f"/api/session/{session_id}/interrupt")
        except OpencodeError:
            pass

    # ── 权限 ────────────────────────────────────────────────────
    async def reply_permission(self, session_id: str, request_id: str, decision: str = "once") -> None:
        """回复权限请求：once / always / reject。"""
        await self._request_json(
            "POST",
            f"/api/session/{session_id}/permission/{request_id}/reply",
            {"decision": decision},
        )

    # ── 事件流 ──────────────────────────────────────────────────
    async def subscribe(self, types: list[str] | None = None) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """订阅 SSE 事件流，逐个 yield (event_type, data)。

        注意：服务端说明该流是 volatile 的——慢消费者会溢出断开、断线期间事件会丢。
        上层需要断线重连 + 幂等兜底（见 runner.py）。
        """
        params: list[tuple[str, str]] = []
        for t in types or EVENT_TYPES:
            params.append(("types", t))
        timeout = aiohttp.ClientTimeout(total=None, sock_read=None)
        headers = {
            "Authorization": self._auth_header,
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
        }
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.get(self._url("/api/event"), headers=headers, params=params) as resp:
                if resp.status >= 400:
                    text = await resp.text()
                    raise OpencodeError(f"GET /api/event -> HTTP {resp.status}: {text[:300]}")
                async for ev_type, data in parse_sse_lines(resp.content):
                    yield ev_type, data
