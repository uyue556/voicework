"""任务历史与会话存储（data/history.jsonl + data/conversations.json）。

每行一条任务记录：
    {"ts": 1797500000.0, "user": "帮我整理桌面", "assistant": "已整理完毕",
     "tools": [{"text": "ls -la", "ok": true}], "session_id": "ses_xxx",
     "thread_id": "abc123"}

设计：
  - 历史记录只追加写入 JSONL；读取时容错（坏行跳过），最多保留最近 max_entries 条；
  - 会话元数据（标题、创建/更新时间）另存 conversations.json；旧记录没有元数据时按
    thread_id / session_id / legacy 自动归组，默认标题取首条用户消息；
  - 提供会话列表、搜索、重命名、删除（原子重写 history.jsonl）；
  - 多实例共享文件锁，避免运行时写入与界面改删互相踩踏；与界面无关，可单测。
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_MAX_ENTRIES = 500

_FILE_LOCKS: dict[str, threading.RLock] = {}
_FILE_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    try:
        key = str(path.resolve())
    except Exception:
        key = str(path)
    with _FILE_LOCKS_GUARD:
        lk = _FILE_LOCKS.get(key)
        if lk is None:
            lk = threading.RLock()
            _FILE_LOCKS[key] = lk
        return lk


def default_title(text: str, limit: int = 24) -> str:
    """由首条用户消息生成默认会话标题（单行、截断）。"""
    s = " ".join((text or "").split()).strip()
    if not s:
        return "未命名对话"
    if len(s) > limit:
        return s[:limit].rstrip() + "…"
    return s


@dataclass
class Conversation:
    id: str
    title: str
    created_at: float
    updated_at: float
    count: int = 0


@dataclass
class HistoryEntry:
    ts: float
    user: str
    assistant: str = ""
    tools: list[dict[str, Any]] = field(default_factory=list)
    session_id: str = ""
    error: str = ""
    thread_id: str = ""
    route: str = ""
    agent: str = ""  # Agent 通道实际使用的工具 key（opencode / claude / codex / ...）；旧记录为空

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HistoryEntry":
        tools = data.get("tools")
        if not isinstance(tools, list):
            tools = []
        return cls(
            ts=float(data.get("ts", 0.0)),
            user=str(data.get("user", "")),
            assistant=str(data.get("assistant", "")),
            tools=[t for t in tools if isinstance(t, dict)],
            session_id=str(data.get("session_id", "")),
            error=str(data.get("error", "")),
            thread_id=str(data.get("thread_id", "")),
            route=str(data.get("route", "")),
            agent=str(data.get("agent", "")),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def thread_key(self) -> str:
        """所属对话标识：新记录用 thread_id；旧记录回退 session_id / legacy。"""
        if self.thread_id.strip():
            return self.thread_id.strip()
        if self.session_id.strip():
            return f"session:{self.session_id.strip()}"
        return "legacy"


class HistoryStore:
    """追加式 JSONL 历史存储。"""

    def __init__(self, path: str | Path, max_entries: int = DEFAULT_MAX_ENTRIES):
        self.path = Path(path)
        self.max_entries = max_entries
        self._lock = _lock_for(self.path)
        self.last_error = ""

    @property
    def meta_path(self) -> Path:
        return self.path.with_name("conversations.json")

    # ── 内部读写（调用方需已持有 self._lock）────────────────────
    def _read_entries_locked(self) -> list[HistoryEntry]:
        out: list[HistoryEntry] = []
        if not self.path.exists():
            return out
        try:
            with self.path.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(data, dict):
                        continue
                    out.append(HistoryEntry.from_dict(data))
        except Exception:
            return out
        if len(out) > self.max_entries:
            out = out[-self.max_entries:]
        return out

    def _load_meta_locked(self) -> dict[str, dict[str, Any]]:
        try:
            if not self.meta_path.exists():
                return {}
            raw = json.loads(self.meta_path.read_text(encoding="utf-8"))
            convs = raw.get("conversations") if isinstance(raw, dict) else None
            if isinstance(convs, dict):
                return {str(k): dict(v) for k, v in convs.items() if isinstance(v, dict)}
        except Exception:
            pass
        return {}

    def _save_meta_locked(self, meta: dict[str, dict[str, Any]]) -> bool:
        tmp: Path | None = None
        try:
            self.meta_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.meta_path.with_name(f"{self.meta_path.name}.{os.getpid()}.tmp")
            tmp.write_text(
                json.dumps({"conversations": meta}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, self.meta_path)
            self.last_error = ""
            return True
        except Exception as e:  # noqa: BLE001
            self.last_error = f"{type(e).__name__}: {e}"
            try:
                if tmp is not None and tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
            return False

    @staticmethod
    def _write_lines_atomic(path: Path, lines: list[str]) -> bool:
        tmp: Path | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            tmp.write_text("".join(lines), encoding="utf-8")
            os.replace(tmp, path)
            return True
        except Exception:
            try:
                if tmp is not None and tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
            return False

    # ── 写 ──────────────────────────────────────────────────────
    def append(self, entry: HistoryEntry | dict[str, Any]) -> bool:
        if isinstance(entry, dict):
            entry = HistoryEntry.from_dict(entry)
        line = json.dumps(entry.to_dict(), ensure_ascii=False)
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception as e:  # noqa: BLE001
                self.last_error = f"{type(e).__name__}: {e}"
                return False
            # 同步会话元数据：新会话建标题，旧会话更新 updated_at
            meta = self._load_meta_locked()
            cid = entry.thread_key()
            item = meta.get(cid)
            if item is None:
                meta[cid] = {
                    "title": default_title(entry.user),
                    "created_at": float(entry.ts),
                    "updated_at": float(entry.ts),
                }
            else:
                try:
                    old = float(item.get("updated_at", 0.0))
                except Exception:
                    old = 0.0
                if float(entry.ts) > old:
                    item["updated_at"] = float(entry.ts)
                if not str(item.get("title", "")).strip():
                    item["title"] = default_title(entry.user)
            self._save_meta_locked(meta)
            self.last_error = ""
            return True

    # ── 读 ──────────────────────────────────────────────────────
    def load(self, limit: int | None = None) -> list[HistoryEntry]:
        """读全部历史（按时间正序）；坏行跳过；最多返回 max_entries 条。"""
        with self._lock:
            out = self._read_entries_locked()
        if limit is not None and limit > 0:
            out = out[-limit:]
        return out

    # ── 会话 ────────────────────────────────────────────────────
    def messages(self, conversation_id: str) -> list[HistoryEntry]:
        cid = str(conversation_id or "").strip()
        if not cid:
            return []
        with self._lock:
            entries = self._read_entries_locked()
        return sorted((e for e in entries if e.thread_key() == cid), key=lambda e: e.ts)

    def conversations(self, query: str = "") -> list[Conversation]:
        """会话列表（按更新时间倒序）；query 按标题 / 消息正文过滤。"""
        with self._lock:
            entries = self._read_entries_locked()
            meta = self._load_meta_locked()
        groups: dict[str, list[HistoryEntry]] = {}
        for e in entries:
            groups.setdefault(e.thread_key(), []).append(e)
        q = (query or "").strip().lower()
        out: list[Conversation] = []
        for cid, items in groups.items():
            items.sort(key=lambda x: x.ts)
            first_user = next((x.user for x in items if x.user.strip()), items[0].user)
            title = default_title(first_user)
            created = items[0].ts
            updated = items[-1].ts
            m = meta.get(cid) or {}
            mt = m.get("title")
            if isinstance(mt, str) and mt.strip():
                title = mt.strip()
            try:
                created = min(created, float(m.get("created_at", created)))
            except Exception:
                pass
            try:
                updated = max(updated, float(m.get("updated_at", updated)))
            except Exception:
                pass
            if q:
                hay = title.lower()
                for x in items:
                    hay += "\n" + x.user.lower() + "\n" + x.assistant.lower()
                if q not in hay:
                    continue
            out.append(Conversation(id=cid, title=title, created_at=created, updated_at=updated, count=len(items)))
        out.sort(key=lambda c: c.updated_at, reverse=True)
        return out

    def rename_conversation(self, conversation_id: str, title: str) -> bool:
        cid = str(conversation_id or "").strip()
        new_title = " ".join((title or "").split()).strip() or "未命名对话"
        with self._lock:
            msgs = [e for e in self._read_entries_locked() if e.thread_key() == cid]
            if not cid or not msgs:
                return False
            meta = self._load_meta_locked()
            item = meta.get(cid) or {}
            if "created_at" not in item:
                item["created_at"] = min(e.ts for e in msgs)
            if "updated_at" not in item:
                item["updated_at"] = max(e.ts for e in msgs)
            item["title"] = new_title[:80]
            meta[cid] = item
            return self._save_meta_locked(meta)

    # ── 会话级偏好（工作区 / 路由 / 模型）────────────────────────
    @staticmethod
    def _pref_keys() -> tuple[str, ...]:
        from .chat_prefs import PREF_KEYS

        return PREF_KEYS

    def get_prefs(self, conversation_id: str) -> dict[str, str]:
        """读取会话偏好（只返回 meta 里显式保存过的键；缺省由调用方合并默认值）。"""
        cid = str(conversation_id or "").strip()
        if not cid:
            return {}
        with self._lock:
            meta = self._load_meta_locked()
        item = meta.get(cid) or {}
        return {k: str(item[k]) for k in self._pref_keys() if k in item and item[k] is not None}

    def set_prefs(self, conversation_id: str, prefs: dict[str, Any]) -> bool:
        """把会话偏好写入 meta（只更新 PREF_KEYS 里给出的键，保留标题/时间等其它字段）。"""
        cid = str(conversation_id or "").strip()
        if not cid or not isinstance(prefs, dict):
            return False
        keys = self._pref_keys()
        clean = {k: str(prefs[k] if prefs[k] is not None else "").strip() for k in keys if k in prefs}
        if not clean:
            return True
        with self._lock:
            meta = self._load_meta_locked()
            item = meta.get(cid) or {}
            item.update(clean)
            meta[cid] = item
            return self._save_meta_locked(meta)

    def get_session_workspace(self, conversation_id: str) -> str:
        """该会话最近一次 opencode 会话所在的工作区（换工作区后需新建会话）。"""
        cid = str(conversation_id or "").strip()
        if not cid:
            return ""
        with self._lock:
            meta = self._load_meta_locked()
        item = meta.get(cid) or {}
        return str(item.get("session_workspace") or "").strip()

    def set_session_workspace(self, conversation_id: str, workspace: str) -> bool:
        cid = str(conversation_id or "").strip()
        if not cid:
            return False
        with self._lock:
            meta = self._load_meta_locked()
            item = meta.get(cid) or {}
            item["session_workspace"] = str(workspace or "").strip()
            meta[cid] = item
            return self._save_meta_locked(meta)

    def delete_conversation(self, conversation_id: str) -> bool:
        cid = str(conversation_id or "").strip()
        if not cid:
            return False
        with self._lock:
            removed = False
            kept: list[str] = []
            if self.path.exists():
                try:
                    with self.path.open("r", encoding="utf-8") as f:
                        for raw in f:
                            s = raw.strip()
                            if not s:
                                continue
                            try:
                                data = json.loads(s)
                            except Exception:
                                kept.append(raw if raw.endswith("\n") else raw + "\n")
                                continue
                            if isinstance(data, dict):
                                ent = HistoryEntry.from_dict(data)
                                if ent.thread_key() == cid:
                                    removed = True
                                    continue
                            kept.append(raw if raw.endswith("\n") else raw + "\n")
                except Exception as e:  # noqa: BLE001
                    self.last_error = f"{type(e).__name__}: {e}"
                    return False
            if removed:
                if not self._write_lines_atomic(self.path, kept):
                    return False
            meta = self._load_meta_locked()
            if cid in meta:
                del meta[cid]
                self._save_meta_locked(meta)
            return removed

    def truncate_from(self, conversation_id: str, ts: float) -> list[HistoryEntry]:
        """删除会话内 ts 对应的那一轮及其之后所有轮次；返回被删除的记录（时间正序）。

        仅影响指定会话；其它会话与坏行原样保留；若会话被删空则移除其元数据；
        自动生成的标题会随新的首条消息更新，手动重命名的标题保留。
        """
        cid = str(conversation_id or "").strip()
        if not cid:
            return []
        try:
            target_ts = float(ts)
        except Exception:
            return []
        with self._lock:
            entries = self._read_entries_locked()
            old_thread = sorted((e for e in entries if e.thread_key() == cid), key=lambda x: x.ts)
            target = next((e for e in old_thread if abs(e.ts - target_ts) < 1e-3), None)
            if target is None:
                return []
            cutoff = target.ts - 1e-6
            old_first_user = next((x.user for x in old_thread if x.user.strip()), old_thread[0].user if old_thread else "")
            removed: list[HistoryEntry] = []
            kept_lines: list[str] = []
            remained: list[HistoryEntry] = []
            if self.path.exists():
                try:
                    with self.path.open("r", encoding="utf-8") as f:
                        for raw in f:
                            s = raw.strip()
                            if not s:
                                continue
                            try:
                                data = json.loads(s)
                            except Exception:
                                kept_lines.append(raw if raw.endswith("\n") else raw + "\n")
                                continue
                            ent = HistoryEntry.from_dict(data) if isinstance(data, dict) else None
                            if ent is not None and ent.thread_key() == cid and ent.ts >= cutoff:
                                removed.append(ent)
                                continue
                            kept_lines.append(raw if raw.endswith("\n") else raw + "\n")
                            if ent is not None:
                                remained.append(ent)
                except Exception as e:  # noqa: BLE001
                    self.last_error = f"{type(e).__name__}: {e}"
                    return []
            if not removed:
                return []
            if not self._write_lines_atomic(self.path, kept_lines):
                return []
            removed.sort(key=lambda x: x.ts)
            thread_remained = sorted((e for e in remained if e.thread_key() == cid), key=lambda x: x.ts)
            meta = self._load_meta_locked()
            if not thread_remained:
                if cid in meta:
                    del meta[cid]
                    self._save_meta_locked(meta)
            else:
                new_first_user = next(
                    (x.user for x in thread_remained if x.user.strip()), thread_remained[0].user,
                )
                item = meta.get(cid)
                if item is None:
                    item = {
                        "title": default_title(new_first_user),
                        "created_at": thread_remained[0].ts,
                        "updated_at": thread_remained[-1].ts,
                    }
                    meta[cid] = item
                else:
                    cur_title = str(item.get("title", "")).strip()
                    if not cur_title or cur_title == default_title(old_first_user):
                        item["title"] = default_title(new_first_user)
                    item["updated_at"] = thread_remained[-1].ts
                self._save_meta_locked(meta)
            self.last_error = ""
            return removed

    def update_entry(self, conversation_id: str, ts: float, **fields: Any) -> HistoryEntry | None:
        """按 (会话, ts) 原位更新一条历史记录（常用于改派后回写结果）。

        只允许更新 ``assistant / tools / error / session_id / agent``；其它行与坏行原样保留。
        返回更新后的记录；找不到或写入失败返回 None。
        """
        allowed = {"assistant", "tools", "error", "session_id", "agent"}
        cid = str(conversation_id or "").strip()
        if not cid:
            return None
        try:
            target_ts = float(ts)
        except Exception:
            return None
        patch = {k: v for k, v in fields.items() if k in allowed}
        if not patch:
            return None
        with self._lock:
            if not self.path.exists():
                return None
            updated: HistoryEntry | None = None
            lines: list[str] = []
            try:
                with self.path.open("r", encoding="utf-8") as f:
                    for raw in f:
                        s = raw.strip()
                        if not s:
                            continue
                        try:
                            data = json.loads(s)
                        except Exception:
                            lines.append(raw if raw.endswith("\n") else raw + "\n")
                            continue
                        ent = HistoryEntry.from_dict(data) if isinstance(data, dict) else None
                        if (
                            updated is None
                            and ent is not None
                            and ent.thread_key() == cid
                            and abs(ent.ts - target_ts) < 1e-3
                        ):
                            for k, v in patch.items():
                                if k == "tools":
                                    v = [t for t in v if isinstance(t, dict)] if isinstance(v, list) else []
                                setattr(ent, k, v)
                            updated = ent
                            lines.append(json.dumps(ent.to_dict(), ensure_ascii=False) + "\n")
                            continue
                        lines.append(raw if raw.endswith("\n") else raw + "\n")
            except Exception as e:  # noqa: BLE001
                self.last_error = f"{type(e).__name__}: {e}"
                return None
            if updated is None:
                return None
            if not self._write_lines_atomic(self.path, lines):
                return None
            meta = self._load_meta_locked()
            item = meta.get(cid)
            if item is not None:
                try:
                    item["updated_at"] = max(float(item.get("updated_at", 0.0)), time.time())
                except Exception:
                    item["updated_at"] = time.time()
                self._save_meta_locked(meta)
            self.last_error = ""
            return updated

    def count(self) -> int:
        return len(self.load())

    def clear(self) -> None:
        with self._lock:
            try:
                if self.path.exists():
                    self.path.write_text("", encoding="utf-8")
                self._save_meta_locked({})
            except Exception:
                pass


def new_entry(user: str, **kwargs: Any) -> HistoryEntry:
    return HistoryEntry(ts=time.time(), user=user, **kwargs)
