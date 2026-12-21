"""voicework MCP server（stdio JSON-RPC 2.0，零外部依赖）。

供 Claude Code / opencode 等 agent 通过 MCP 调用 voicework：
  - 初始化握手（initialize）
  - tools/list / tools/call
  - ping

工具：
  voicework_status()      → 服务状态（opencode 在线 / 热键 / 模型配置）
  voicework_list_agents() → 本机 agent 列表与接入状态
  voicework_speak(text)   → 让 voicework 播报文本（TTS 不可用时返回 ok=false）

启动方式：
  源码：python -m voicework.mcp_server
  打包：voicework.exe --mcp
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "voicework", "version": "0.1.0"}

TOOLS = [
    {
        "name": "voicework_status",
        "description": "查看 voicework 语音助手的运行状态（opencode 是否在线、热键是否注册、模型配置是否齐全）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "voicework_list_agents",
        "description": "列出本机可用的 coding agent（Claude Code / Claude Desktop / opencode / Codex / Cursor / Gemini CLI / Grok Build / OpenClaw / Hermes / Pi / Antigravity / Oh My Pi / GitHub Copilot CLI / Kimi Code / CodeBuddy / Qwen / Qoder / iFlow / TRAE CLI / WorkBuddy / MiniMax Code / DeepSeek Harness / ZCode）以及 voicework 是否已接入它们的 MCP。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "voicework_speak",
        "description": "让 voicework 语音助手播报一段文本（用于提醒或朗读结果）。",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string", "description": "要播报的文本"}},
            "required": ["text"],
            "additionalProperties": False,
        },
    },
]


# ── 工具实现 ────────────────────────────────────────────────────
def _tool_status() -> dict:
    from .settings import load_settings

    s = load_settings()
    oc = s.get("opencode") or {}
    from .opencode.client import read_password

    pw = read_password(oc.get("password_file") or None)
    try:
        from .ui import settings_io as sio

        models = sio.configured_service_count()
        total = len(sio.MODEL_SERVICES)
    except Exception:
        models = sum(1 for k in ("VOLC_ASR_API_KEY", "DASHSCOPE_API_KEY", "DEEPSEEK_API_KEY", "MIMO_API_KEY") if os.environ.get(k))
        total = 4
    return {
        "opencode": {"base_url": oc.get("base_url", ""), "password_loaded": bool(pw)},
        "models_configured": f"{models}/{total}",
        "hotkey": (s.get("hotkey") or {}).get("speak", ""),
    }


def _tool_list_agents() -> dict:
    from .agents import detect_agents

    out = []
    for a in detect_agents():
        out.append(
            {
                "key": a.key,
                "name": a.name,
                "installed": a.installed,
                "exe": a.exe,
                "mcp_count": a.mcp_count,
                "voicework_connected": a.voicework_connected,
            }
        )
    return {"agents": out}


def _tool_speak(args: dict) -> dict:
    text = str(args.get("text", "")).strip()
    if not text:
        return {"ok": False, "error": "text 为空"}
    try:
        import asyncio

        from .audio.player import Player
        from .settings import load_settings
        from .tts.mimo import MimmoTTS

        async def _run():
            tts = MimmoTTS(load_settings())
            return await tts.synthesize(text)

        audio = asyncio.run(_run())
        if not audio:
            return {"ok": False, "error": "TTS 返回空音频"}
        player = Player()
        if not player.play(audio):  # 阻塞播完；失败原因在 last_error
            return {"ok": False, "error": player.last_error or "播放失败"}
        return {"ok": True, "bytes": len(audio)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict:
    args = arguments or {}
    if name == "voicework_status":
        result = _tool_status()
    elif name == "voicework_list_agents":
        result = _tool_list_agents()
    elif name == "voicework_speak":
        result = _tool_speak(args)
    else:
        raise ValueError(f"未知工具: {name}")
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}], "isError": False}


# ── JSON-RPC 分发 ───────────────────────────────────────────────
def handle_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """处理一条 JSON-RPC 消息；通知类（无 id）返回 None。"""
    method = msg.get("method", "")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        result = {
            "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        }
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name", "")
        try:
            result = call_tool(name, params.get("arguments") or {})
            return {"jsonrpc": "2.0", "id": msg_id, "result": result}
        except Exception as e:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32603, "message": f"{type(e).__name__}: {e}"}}
    if msg_id is None:
        return None
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _read_framed(stream) -> dict[str, Any] | None:
    """读取一条 JSON-RPC 消息（支持 Content-Length 帧与换行分隔两种）。"""
    while True:
        first = stream.readline()
        if not first:
            return None
        line = first.decode("utf-8", "replace").strip()
        if not line:
            continue
        if line.lower().startswith("content-length:"):
            try:
                n = int(line.split(":", 1)[1].strip())
            except ValueError:
                return None
            while True:
                header = stream.readline()
                if not header or header in (b"\r\n", b"\n"):
                    break
            body = stream.read(n)
            try:
                return json.loads(body.decode("utf-8", "replace"))
            except Exception:
                return None
        try:
            return json.loads(line)
        except Exception:
            return None


def _write_framed(stream, msg: dict[str, Any]) -> None:
    """按 MCP stdio 规范写出一条消息：单行 JSON + 换行（MUST NOT 含内嵌换行）。"""
    body = json.dumps(msg, ensure_ascii=False, separators=(",", ":"))
    stream.write(body.encode("utf-8") + b"\n")
    stream.flush()


def serve(stream_in=None, stream_out=None) -> int:
    """stdio 主循环：一直读到 EOF。"""
    fin = stream_in or sys.stdin.buffer
    fout = stream_out or sys.stdout.buffer
    while True:
        msg = _read_framed(fin)
        if msg is None:
            break
        resp = handle_message(msg)
        if resp is not None:
            _write_framed(fout, resp)
    return 0


def main() -> int:
    return serve()


if __name__ == "__main__":
    raise SystemExit(main())
