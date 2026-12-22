"""会话管理：每个语音任务一个新会话，记住最近一次。

规则（用户选定）：
  - 默认新建会话；
  - 一句话里出现「继续 / 接着 / 然后 / 再」等续做词时，沿用最近一次会话；
  - 空闲超过 idle_timeout_s（默认 300s）后自动丢弃旧会话，下次重新建；
  - 「新任务 / 重新开始」强制新建。

会话 id 持久化到 data/opencode_last_session.json，重启 voicework 后仍能续聊。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .client import OpencodeClient

_CONTINUE_WORDS = ("继续", "接着", "然后", "再帮", "再来", "下一步", "还有", "顺便")
_NEW_WORDS = ("新任务", "重新开始", "重新来", "换个任务", "清空")


def is_continue(text: str) -> bool:
    return any(w in text for w in _CONTINUE_WORDS)


def is_new_task(text: str) -> bool:
    return any(w in text for w in _NEW_WORDS)


class SessionManager:
    def __init__(
        self,
        client: OpencodeClient,
        workdir: str = "C:\\Users\\Administrator",
        idle_timeout_s: float = 300.0,
        state_file: str | Path | None = None,
    ):
        self._client = client
        self._workdir = workdir
        self._idle_timeout_s = idle_timeout_s
        self._state_file = Path(state_file) if state_file else None
        self._session_id: str | None = None
        self._last_used: float = 0.0
        self._resumed: bool = False
        self._load()

    @property
    def session_id(self) -> str | None:
        return self._session_id

    @property
    def client(self) -> OpencodeClient:
        return self._client

    # ── 持久化 ──────────────────────────────────────────────────
    def _load(self) -> None:
        if not self._state_file or not self._state_file.exists():
            return
        try:
            data = json.loads(self._state_file.read_text(encoding="utf-8"))
            sid = data.get("session_id")
            ts = float(data.get("last_used", 0))
            resumed = bool(data.get("resumed", False))
            if sid and (resumed or time.time() - ts <= self._idle_timeout_s):
                self._session_id = str(sid)
                self._last_used = ts
                self._resumed = resumed
        except Exception:
            pass

    def _save(self) -> None:
        if not self._state_file:
            return
        try:
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            self._state_file.write_text(
                json.dumps(
                    {"session_id": self._session_id, "last_used": self._last_used, "resumed": self._resumed},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    # ── 会话选择 ────────────────────────────────────────────────
    def _expired(self) -> bool:
        return not self._session_id or (time.time() - self._last_used) > self._idle_timeout_s

    def resume(self, session_id: str) -> None:
        """用户从历史记录显式跳回某个会话：后续消息直接沿用，直到「新任务」。"""
        sid = (session_id or "").strip()
        if not sid:
            return
        self._session_id = sid
        self._last_used = time.time()
        self._resumed = True
        self._save()

    async def ensure_session(self, text: str) -> str:
        """根据这句话决定用旧会话还是新建，返回 session_id。"""
        if is_new_task(text):
            return await self.new_session(title=text[:40])
        if self._resumed and self._session_id:
            self._last_used = time.time()
            self._save()
            return self._session_id
        if self._expired() or not is_continue(text):
            return await self.new_session(title=text[:40])
        self._last_used = time.time()
        self._save()
        return self._session_id  # type: ignore[return-value]

    async def new_session(self, title: str = "") -> str:
        sid = await self._client.create_session(directory=self._workdir, title=title or None)
        self._session_id = sid
        self._last_used = time.time()
        self._resumed = False
        self._save()
        return sid

    def set_workdir(self, workdir: str) -> None:
        """更新后续新建会话使用的工作目录（已恢复的旧会话不受影响）。"""
        w = str(workdir or "").strip()
        if w:
            self._workdir = w

    def touch(self) -> None:
        self._last_used = time.time()
        self._save()

    def forget(self) -> None:
        self._session_id = None
        self._last_used = 0.0
        self._resumed = False
        self._save()

    def status(self) -> dict[str, Any]:
        return {"session_id": self._session_id, "last_used": self._last_used, "expired": self._expired()}
