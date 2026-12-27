"""Agent Hooks：本机回环 Hook 服务 + 状态归一化 + 安装器。

作用：让 Claude Code 等 CLI Agent 通过 hook 把「正在干活 / 需要批准或提问 / 完成 / 出错」
上报给 voicework，统一映射进工作台任务时间线，并可选地把工具批准请求交给 HUD + 语音确认。

协议：
  POST http://127.0.0.1:<port>/h/<token>/<agent>?task_id=<id>[&approval=1]
  body 为 agent 原样发来的 JSON（Claude Code hook 的 stdin JSON）。
  响应：观察类事件返回 ``{}``；带 approval=1 的阻塞请求返回 Claude 兼容的
  ``{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"|"deny"}}``。
"""
from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from ..settings import DATA_DIR

DEFAULT_PORT = 18765
APPROVAL_TIMEOUT_S = 110.0


# ── 归一化 ──────────────────────────────────────────────────────
def normalize_hook_event(agent: str, event: str, payload: dict[str, Any]) -> dict[str, Any]:
    """把各家 hook 事件归一为 {state, blocked_kind, message, tool}。

    state ∈ working | blocked | done | error | ""（"" 表示无需上报状态）。
    """
    agent = (agent or "").lower()
    ev = str(event or payload.get("hook_event_name") or payload.get("event") or "").strip()
    low = ev.lower().replace("_", "").replace("-", "")
    tool = str(payload.get("tool_name") or payload.get("tool") or "")
    tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
    out: dict[str, Any] = {"state": "", "blocked_kind": "", "message": "", "tool": tool, "event": ev}

    if agent == "claude" or payload.get("hook_event_name"):
        if low == "pretooluse":
            desc = ""
            if tool and tool_input:
                target = tool_input.get("file_path") or tool_input.get("path") or tool_input.get("command") or ""
                desc = f"批准 {tool}" + (f"：{str(target)[:120]}" if target else "")
            out.update(state="working", message=desc or f"调用工具 {tool}".strip())
        elif low == "posttooluse":
            out.update(state="working", message=f"工具 {tool} 已完成".strip())
        elif low == "notification":
            msg = str(payload.get("message") or "Agent 在等你")
            kind = "question" if ("question" in msg.lower() or "提问" in msg) else "permission"
            out.update(state="blocked", blocked_kind=kind, message=msg)
        elif low in ("stop", "subagentstop"):
            out.update(state="done", message=str(payload.get("message") or "本轮结束"))
        elif low == "sessionstart":
            out.update(state="working", message="会话已开始")
        elif low == "userpromptsubmit":
            out.update(state="working", message=str(payload.get("prompt") or "")[:120])
        elif low in ("permissionrequest", "permission"):
            msg = str(payload.get("message") or payload.get("tool_name") or "请求权限")
            out.update(state="blocked", blocked_kind="permission", message=msg)
        return out

    # 通用协议：event/state 字段
    if low in ("permission", "confirm", "approval", "permissionrequest"):
        out.update(state="blocked", blocked_kind="permission",
                   message=str(payload.get("message") or "请求权限"))
    elif low in ("question", "ask"):
        out.update(state="blocked", blocked_kind="question", message=str(payload.get("message") or "有问题要问你"))
    elif low in ("done", "stop", "idle", "finished", "complete", "completed"):
        out.update(state="done", message=str(payload.get("message") or "已完成"))
    elif low in ("error", "failed", "fail"):
        out.update(state="error", message=str(payload.get("message") or payload.get("error") or "出错"))
    elif low in ("working", "running", "busy", "start", "started", "tool", "pretooluse"):
        out.update(state="working", message=str(payload.get("message") or tool or "正在工作"))
    return out


# ── token ───────────────────────────────────────────────────────
def load_or_create_token(path: Path | None = None) -> str:
    p = path or (DATA_DIR / "hooks" / "token.txt")
    try:
        if p.is_file():
            tok = p.read_text(encoding="utf-8").strip()
            if len(tok) >= 16:
                return tok
        p.parent.mkdir(parents=True, exist_ok=True)
        tok = secrets.token_urlsafe(24)
        p.write_text(tok, encoding="utf-8")
        return tok
    except Exception:  # noqa: BLE001
        return secrets.token_urlsafe(24)


# ── HTTP 服务 ───────────────────────────────────────────────────
class HookServer:
    """127.0.0.1 回环 HTTP 服务，线程安全。"""

    def __init__(
        self,
        token: str,
        on_event: Callable[[str, str, dict[str, Any]], None] | None = None,
        port: int = DEFAULT_PORT,
        approve_tools: bool = False,
        approval_timeout_s: float = APPROVAL_TIMEOUT_S,
    ):
        self.token = token
        self.on_event = on_event
        self.desired_port = int(port or DEFAULT_PORT)
        self.approve_tools = bool(approve_tools)
        self.approval_timeout_s = float(approval_timeout_s)
        self.port: int = 0
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}
        self.received = 0

    def start(self) -> int:
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, _fmt, *_args):  # noqa: D401
                return

            def _send(self, code: int, obj: dict[str, Any]) -> None:
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except Exception:  # noqa: BLE001
                    pass

            def do_GET(self):  # noqa: N802
                if self.path.rstrip("/") == "/health":
                    self._send(200, {"ok": True, "app": "voicework-hooks"})
                else:
                    self._send(404, {"ok": False})

            def do_POST(self):  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                parts = [p for p in parsed.path.split("/") if p]
                # /h/<token>/<agent>
                if len(parts) < 3 or parts[0] != "h" or parts[1] != outer.token:
                    self._send(403, {"ok": False, "error": "forbidden"})
                    return
                agent = parts[2]
                qs = urllib.parse.parse_qs(parsed.query)
                task_id = str((qs.get("task_id") or [""])[0])
                approval = str((qs.get("approval") or [""])[0]) in ("1", "true", "yes")
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    raw = self.rfile.read(min(n, 1024 * 1024)) if n > 0 else b""
                    payload = json.loads(raw.decode("utf-8", "replace") or "{}")
                    if not isinstance(payload, dict):
                        payload = {"value": payload}
                except Exception:  # noqa: BLE001
                    payload = {}
                task_id = task_id or str(payload.get("task_id") or "")
                result = outer._ingest(agent, task_id, payload, approval)
                self._send(200, result)

        httpd = None
        for p in (self.desired_port, 0):
            try:
                httpd = ThreadingHTTPServer(("127.0.0.1", int(p)), _Handler)
                httpd.daemon_threads = True
                break
            except OSError:
                continue
        if httpd is None:
            raise RuntimeError("无法启动 Hook 服务端口")
        self._httpd = httpd
        self.port = int(httpd.server_address[1])
        self._thread = threading.Thread(target=httpd.serve_forever, daemon=True, name="voicework-hooks")
        self._thread.start()
        return self.port

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            for req in self._pending.values():
                req["event"].set()
            self._pending.clear()

    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/h/{self.token}"

    def hook_url(self, agent: str) -> str:
        return f"{self.base_url()}/{agent}"

    def _ingest(self, agent: str, task_id: str, payload: dict[str, Any], approval: bool) -> dict[str, Any]:
        self.received += 1
        info = normalize_hook_event(agent, "", payload)
        req_id = f"hk-{secrets.token_hex(4)}"
        if approval and self.approve_tools and info.get("state") in ("working", ""):
            # PreToolUse 在「接管审批」模式下视为待批准请求
            info.update(state="blocked", blocked_kind="permission",
                        message=info.get("message") or f"请求批准工具 {info.get('tool') or ''}".strip())
        info["request_id"] = req_id
        info["agent"] = agent
        info["approval"] = bool(approval and self.approve_tools and info["state"] == "blocked")
        if task_id and self.on_event is not None:
            try:
                self.on_event(task_id, "hook", info)
            except Exception:  # noqa: BLE001
                pass
        if not info["approval"]:
            return {}
        # 阻塞等待人工/语音审批
        req = {"event": threading.Event(), "decision": None, "info": info}
        with self._lock:
            self._pending[req_id] = req
        try:
            req["event"].wait(timeout=self.approval_timeout_s)
            decision = req["decision"]
        finally:
            with self._lock:
                self._pending.pop(req_id, None)
        allow = decision in ("once", "always", "allow", True)
        if decision is None:
            # 超时：交回 agent 自己按默认流程处理
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow" if allow else "deny",
                "permissionDecisionReason": "voicework 用户确认" if allow else "voicework 用户拒绝",
            }
        }

    def resolve(self, request_id: str, allow: bool) -> bool:
        with self._lock:
            req = self._pending.get(request_id)
            if req is None:
                return False
            req["decision"] = "allow" if allow else "deny"
            req["event"].set()
            return True

    def pending_ids(self) -> list[str]:
        with self._lock:
            return list(self._pending.keys())


# ── Claude Code 安装器 ──────────────────────────────────────────
HOOK_MARKER = "voicework-hook"

_CLAUDE_EVENTS = {
    "PreToolUse": ("PreToolUse", "*", True),
    "PostToolUse": ("PostToolUse", "*", False),
    "Notification": ("Notification", "", False),
    "Stop": ("Stop", "", False),
    "SubagentStop": ("SubagentStop", "", False),
    "SessionStart": ("SessionStart", "", False),
    "UserPromptSubmit": ("UserPromptSubmit", "", False),
}


def build_claude_hook_command(hook_url: str, with_approval: bool = False, timeout_s: int = 115) -> str:
    """生成 Claude Code hooks 用的命令：从 stdin 读 JSON 发给本机 Hook 服务，并回显响应。"""
    url = hook_url + "?task_id=%VOICEWORK_TASK_ID%"
    if with_approval:
        url += "&approval=1"
    return (
        f'curl.exe -sS -m {int(timeout_s)} --data-binary @- -H "Content-Type: application/json" '
        f'-H "X-Voicework-Hook: {HOOK_MARKER}" "{url}"'
    )


def install_claude_hooks(
    hook_url: str,
    approve_tools: bool = False,
    settings_path: Path | None = None,
    backup_dir: Path | None = None,
) -> dict[str, Any]:
    """把 voicework 的 hook 合并进 ~/.claude/settings.json（保留已有 hooks，改前备份）。"""
    p = settings_path or (Path.home() / ".claude" / "settings.json")
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        if not isinstance(data, dict):
            data = {}
    except Exception:  # noqa: BLE001
        data = {}
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks

    def _is_ours(entry: Any) -> bool:
        try:
            return HOOK_MARKER in json.dumps(entry, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            return False

    added = 0
    for name, (_ev, matcher, needs_approval) in _CLAUDE_EVENTS.items():
        cmd = build_claude_hook_command(hook_url, with_approval=bool(needs_approval and approve_tools))
        lst = hooks.get(name)
        if not isinstance(lst, list):
            lst = []
        lst = [e for e in lst if not _is_ours(e)]
        entry: dict[str, Any] = {"hooks": [{"type": "command", "command": cmd, "timeout": 120}]}
        if matcher:
            entry["matcher"] = matcher
        lst.append(entry)
        hooks[name] = lst
        added += 1

    backup = ""
    try:
        if p.is_file():
            bdir = backup_dir or (DATA_DIR / "server_backups")
            bdir.mkdir(parents=True, exist_ok=True)
            bp = bdir / f"claude_settings.{time.strftime('%Y%m%d-%H%M%S')}.json"
            bp.write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
            backup = str(bp)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "path": str(p)}
    return {"ok": True, "path": str(p), "added": added, "backup": backup}


def uninstall_claude_hooks(settings_path: Path | None = None) -> dict[str, Any]:
    p = settings_path or (Path.home() / ".claude" / "settings.json")
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    hooks = data.get("hooks") if isinstance(data, dict) else None
    removed = 0
    if isinstance(hooks, dict):
        for name in list(hooks.keys()):
            lst = hooks.get(name)
            if isinstance(lst, list):
                kept = [e for e in lst if HOOK_MARKER not in json.dumps(e, ensure_ascii=False)]
                removed += len(lst) - len(kept)
                if kept:
                    hooks[name] = kept
                else:
                    hooks.pop(name, None)
    try:
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    return {"ok": True, "removed": removed, "path": str(p)}
