"""打开工作台任务时，从 opencode 回填会话消息到任务时间线。

工作台任务时间线来自本地 ``task_events``，只在任务运行期间由调度器/后端采集。
用户在 opencode TUI 里对同一会话追加的消息不会进入时间线；打开任务时由本模块
按该任务的 opencode ``session_id`` 拉取完整消息列表，把尚未记录的消息以普通事件
（带 ``source=opencode_sync`` / ``backfill=True`` 标记）追加到 ``task_events``。

约定：
  - 只追加、不修改或删除已有事件；可重复调用（按 ``backfill_key`` 幂等）。
  - 与实时采集的事件按内容/工具 id 去重，避免「本轮」被重复显示。
  - 只处理 opencode 后端 + 已结束（非活动态）的任务；拉取失败静默返回错误信息，不影响界面。
"""
from __future__ import annotations

import asyncio
import re
from typing import Any

from ..opencode.client import OpencodeClient
from . import models as M

SYNC_SOURCE = "opencode_sync"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def task_opencode_session_id(store, task_id: str) -> str:
    """取任务最近一次 opencode 运行的 session_id；没有则返回空串。"""
    try:
        runs = store.list_runs(task_id)
    except Exception:  # noqa: BLE001
        return ""
    for run in reversed(runs):
        if (run.agent_key or "") == "opencode" and (run.session_id or "").strip():
            return run.session_id.strip()
    return ""


def _tool_call_text(name: str, input_data: Any) -> str:
    desc = ""
    if isinstance(input_data, dict):
        for key in ("description", "command", "filePath", "path", "pattern", "query", "url", "prompt"):
            val = input_data.get(key)
            if isinstance(val, str) and val.strip():
                desc = " ".join(val.split())[:80]
                break
    name = (name or "工具").strip()
    return f"{name} {desc}".strip() if desc else name


def iter_backfill_events(messages: list[dict[str, Any]]):
    """把 opencode 原生消息列表转成 (dedupe_key, kind, payload) 序列。

    只映射 user / assistant（text + tool）；system、idle、model-switched 等忽略。
    尚未完成的 assistant 消息（无 time.completed）跳过，等下次同步再补。
    """
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        mid = str(msg.get("id") or "")
        typ = str(msg.get("type") or "")
        if typ == "user":
            text = str(msg.get("text") or "")
            if text.strip():
                yield f"{mid}:user", M.EV_USER_TEXT, {
                    "text": text, "source": SYNC_SOURCE, "backfill": True, "opencode_msg_id": mid,
                }
            continue
        if typ != "assistant":
            continue
        tm = msg.get("time") if isinstance(msg.get("time"), dict) else {}
        if not tm.get("completed"):
            continue
        content = msg.get("content") if isinstance(msg.get("content"), list) else []
        text_parts: list[str] = []
        # 一个 assistant 消息里的文本与工具按出现顺序映射；多段文本各自成段
        seq = 0
        for idx, item in enumerate(content):
            if not isinstance(item, dict):
                continue
            it = item.get("type")
            if it == "text":
                text_parts.append(str(item.get("text") or ""))
            elif it == "tool":
                text = "".join(text_parts).strip()
                if text:
                    text_parts.clear()
                    seq += 1
                    yield f"{mid}:text:{seq}", M.EV_ASSISTANT_DELTA, {
                        "delta": text, "source": SYNC_SOURCE, "backfill": True, "opencode_msg_id": mid,
                    }
                tid = str(item.get("id") or f"{mid}:tool:{idx}")
                call_text = _tool_call_text(str(item.get("name") or "工具"), (item.get("state") or {}).get("input"))
                yield f"{mid}:tool:{tid}:call", M.EV_TOOL_CALL, {
                    "id": tid, "text": call_text, "source": SYNC_SOURCE, "backfill": True, "opencode_msg_id": mid,
                }
                status = str((item.get("state") or {}).get("status") or "")
                if status in ("completed", "error"):
                    yield f"{mid}:tool:{tid}:result", M.EV_TOOL_RESULT, {
                        "id": tid, "text": call_text, "ok": status == "completed",
                        "source": SYNC_SOURCE, "backfill": True, "opencode_msg_id": mid,
                    }
        tail = "".join(text_parts).strip()
        if tail:
            seq += 1
            yield f"{mid}:text:{seq}", M.EV_ASSISTANT_DELTA, {
                "delta": tail, "source": SYNC_SOURCE, "backfill": True, "opencode_msg_id": mid,
            }
        err = msg.get("error")
        if err and msg.get("finish") == "error":
            if isinstance(err, dict):
                msg_txt = str(err.get("message") or err.get("name") or err)[:500]
            else:
                msg_txt = str(err)[:500]
            yield f"{mid}:error", M.EV_ERROR, {
                "message": msg_txt, "source": SYNC_SOURCE, "backfill": True, "opencode_msg_id": mid,
            }


def merge_messages_into_task(store, task_id: str, messages: list[dict[str, Any]]) -> int:
    """把 opencode 消息合并进任务时间线，返回新追加的事件数（幂等）。"""
    task = store.get_task(task_id)
    if task is None:
        return 0
    existing = store.list_events(task_id)
    # 1) 已回填过的事件：按 backfill_key 直接跳过
    backfilled_keys = {
        str(e.payload.get("backfill_key") or "")
        for e in existing
        if e.payload.get("source") == SYNC_SOURCE and e.payload.get("backfill_key")
    }
    # 2) 实时采集的旧事件（无 source 标记）：按内容/工具 id 匹配，避免重复本轮
    live = [e for e in existing if e.payload.get("source") != SYNC_SOURCE]
    live_user_counts: dict[str, int] = {}
    for e in live:
        if e.kind == M.EV_USER_TEXT:
            key = _norm(str(e.payload.get("text") or ""))
            live_user_counts[key] = live_user_counts.get(key, 0) + 1
    live_assistant_blocks: list[str] = []
    buf: list[str] = []
    for e in live:
        if e.kind == M.EV_ASSISTANT_DELTA:
            buf.append(str(e.payload.get("delta") or ""))
        elif buf:
            live_assistant_blocks.append(_norm("".join(buf)))
            buf = []
    if buf:
        live_assistant_blocks.append(_norm("".join(buf)))
    used_blocks = [False] * len(live_assistant_blocks)
    live_tool_ids = {
        str(e.payload.get("id") or "")
        for e in live
        if e.kind in (M.EV_TOOL_CALL, M.EV_TOOL_RESULT) and e.payload.get("id")
    }

    appended = 0
    for dedupe_key, kind, payload in iter_backfill_events(messages):
        if dedupe_key in backfilled_keys:
            continue
        skip = False
        if kind == M.EV_USER_TEXT:
            n = _norm(str(payload.get("text") or ""))
            if live_user_counts.get(n, 0) > 0:
                live_user_counts[n] -= 1
                skip = True
        elif kind == M.EV_ASSISTANT_DELTA:
            n = _norm(str(payload.get("delta") or ""))
            for i, block in enumerate(live_assistant_blocks):
                if not used_blocks[i] and block and block == n:
                    used_blocks[i] = True
                    skip = True
                    break
        elif kind in (M.EV_TOOL_CALL, M.EV_TOOL_RESULT):
            tid = str(payload.get("id") or "")
            if tid and tid in live_tool_ids:
                skip = True
        if skip:
            continue
        data = dict(payload)
        data["backfill_key"] = dedupe_key
        try:
            store.append_event(task_id, kind, data)
            appended += 1
        except Exception:  # noqa: BLE001
            continue
    return appended


def sync_task_messages(
    store,
    task_id: str,
    *,
    client: Any = None,
    base_url: str = "http://127.0.0.1:28894",
    password_file: str | None = None,
    timeout_s: float = 4.0,
) -> dict[str, Any]:
    """拉取该任务对应 opencode 会话消息并回填；返回 {ok, appended, error}。不抛异常。"""
    try:
        task = store.get_task(task_id)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "appended": 0, "error": f"{type(e).__name__}: {e}"}
    if task is None:
        return {"ok": False, "appended": 0, "error": "任务不存在"}
    if (task.agent_key or "") != "opencode":
        return {"ok": True, "appended": 0, "error": ""}
    if task.status in M.ACTIVE_STATUSES:
        return {"ok": True, "appended": 0, "error": ""}  # 运行中由实时事件流负责
    sid = task_opencode_session_id(store, task_id)
    if not sid:
        return {"ok": True, "appended": 0, "error": ""}

    async def _fetch() -> list[dict[str, Any]]:
        c = client or OpencodeClient(base_url=base_url, password_file=password_file, timeout_s=timeout_s)
        return await c.list_messages(sid)

    try:
        messages = asyncio.run(_fetch())
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "appended": 0, "error": f"{type(e).__name__}: {e}"}
    if not messages:
        return {"ok": True, "appended": 0, "error": ""}
    try:
        appended = merge_messages_into_task(store, task_id, messages)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "appended": 0, "error": f"{type(e).__name__}: {e}"}
    return {"ok": True, "appended": appended, "error": ""}
