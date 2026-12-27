"""用量与余额：DeepSeek 预付余额查询 + 本地任务统计 + 低余额提醒。

只用标准库 urllib（不新增依赖）；网络请求放线程里，调用方可用后台线程刷新。
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any

DEFAULT_LOW_BALANCE = 10.0
_CACHE_TTL_S = 120.0


def _deepseek_balance_url(base_url: str) -> str:
    base = (base_url or "https://api.deepseek.com").strip().rstrip("/")
    for suffix in ("/chat/completions", "/v1"):
        if base.endswith(suffix):
            base = base[: -len(suffix)].rstrip("/")
    return base + "/user/balance"


def fetch_deepseek_balance(base_url: str, api_key: str, timeout: float = 8.0) -> dict[str, Any]:
    """查询 DeepSeek 余额。返回 {ok, is_available, total, currency, granted, topped_up, error}。"""
    if not (api_key or "").strip():
        return {"ok": False, "error": "未配置 DEEPSEEK_API_KEY"}
    url = _deepseek_balance_url(base_url)
    req = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {api_key.strip()}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    infos = data.get("balance_infos") if isinstance(data, dict) else None
    if not isinstance(infos, list) or not infos:
        return {"ok": False, "error": "返回中没有余额信息"}
    info = infos[0] if isinstance(infos[0], dict) else {}
    try:
        total = float(info.get("total_balance") or 0)
    except (TypeError, ValueError):
        total = 0.0
    return {
        "ok": True,
        "is_available": bool(data.get("is_available", True)),
        "total": total,
        "currency": str(info.get("currency") or "CNY"),
        "granted": str(info.get("granted_balance") or "0"),
        "topped_up": str(info.get("topped_up_balance") or "0"),
        "error": "",
    }


def local_stats(store, now: float | None = None) -> dict[str, int]:
    """本地任务统计（今日）：创建数 / 完成数 / 失败数。"""
    now = time.time() if now is None else float(now)
    day_start = time.localtime(now)[:3]
    start_ts = time.mktime((*day_start, 0, 0, 0, 0, 0, 0))
    out = {"tasks_today": 0, "done_today": 0, "failed_today": 0, "active": 0}
    if store is None:
        return out
    try:
        for t in store.list_tasks():
            if float(t.created_at or 0) >= start_ts:
                out["tasks_today"] += 1
            if float(t.updated_at or 0) >= start_ts:
                if t.status == "done":
                    out["done_today"] += 1
                elif t.status == "failed":
                    out["failed_today"] += 1
            if t.status in ("queued", "preparing", "running", "needs_input"):
                out["active"] += 1
    except Exception:  # noqa: BLE001
        pass
    return out


class UsageService:
    """用量缓存 + 阈值判定。线程安全。"""

    def __init__(self, settings=None, store=None, low_balance: float | None = None):
        self._settings = settings
        self._store = store
        self._low = low_balance
        self._lock = threading.Lock()
        self._balance: dict[str, Any] | None = None
        self._fetched_at = 0.0
        self._refreshing = False

    def _cfg(self) -> dict[str, Any]:
        try:
            cfg = self._settings.get("usage") if self._settings is not None else None
        except Exception:  # noqa: BLE001
            cfg = None
        return cfg if isinstance(cfg, dict) else {}

    def low_threshold(self) -> float:
        if self._low is not None:
            return float(self._low)
        try:
            return float(self._cfg().get("low_balance_threshold", DEFAULT_LOW_BALANCE))
        except (TypeError, ValueError):
            return DEFAULT_LOW_BALANCE

    def refresh(self, force: bool = False) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            if not force and self._balance is not None and now - self._fetched_at < _CACHE_TTL_S:
                return dict(self._balance)
        llm = {}
        try:
            llm = self._settings.llm if self._settings is not None else {}
        except Exception:  # noqa: BLE001
            llm = {}
        res = fetch_deepseek_balance(str(llm.get("base_url") or ""), str(llm.get("api_key") or ""))
        self._set_balance(res)
        return dict(res)

    def refresh_async(self, on_done=None) -> None:
        with self._lock:
            if self._refreshing:
                return
            self._refreshing = True

        def _worker() -> None:
            try:
                res = self.refresh(force=True)
                if on_done is not None:
                    on_done(res)
            finally:
                with self._lock:
                    self._refreshing = False

        threading.Thread(target=_worker, daemon=True, name="voicework-usage").start()

    def _set_balance(self, res: dict[str, Any]) -> None:
        with self._lock:
            self._balance = dict(res)
            self._fetched_at = time.time()

    def balance(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._balance) if self._balance is not None else None

    def low_balance(self) -> bool:
        b = self.balance()
        if not b or not b.get("ok"):
            return False
        return float(b.get("total", 0.0)) < self.low_threshold()

    def summary(self) -> dict[str, Any]:
        b = self.balance()
        return {
            "deepseek": b,
            "low": self.low_balance(),
            "threshold": self.low_threshold(),
            "local": local_stats(self._store),
        }

    def alert_text(self) -> str:
        b = self.balance()
        if not b or not b.get("ok") or not self.low_balance():
            return ""
        cur = "¥" if str(b.get("currency") or "CNY").upper() in ("CNY", "RMB") else "$"
        return f"DeepSeek 余额偏低，当前 {cur}{float(b.get('total', 0.0)):.2f}"
