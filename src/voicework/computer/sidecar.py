"""voicework 的电脑操控通道：dsh-skydive 引擎 sidecar（Node.js）+ 本机 HTTP/SSE 客户端。

上游 dsh-skydive（MIT）的 SkydiveEngine 支持 ``mode='external'``（OpenAI 兼容视觉模型），
因此无需安装 DeepSeek Harness 即可独立运行：Python 侧按需拉起 Node 宿主进程，
把任务以 REST 派发、以 SSE 消费引擎事件（状态 / 工具动作 / 播报 / 审批）。
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any, AsyncIterator

import aiohttp

from ..settings import BASE_DIR, DATA_DIR, FROZEN


class SkydiveUnavailable(RuntimeError):
    """Node / 宿主脚本 / 模型配置不可用（面向用户的可读错误）。"""


class SkydiveError(RuntimeError):
    """sidecar HTTP 或引擎返回的错误。"""


def _vendor_paths() -> tuple[Path, Path]:
    """返回 (宿主脚本路径, vendor 引擎目录)。源码：<项目根>/vendor；打包：_internal/skydive。"""
    if FROZEN:
        root = BASE_DIR / "skydive"
        return root / "skydive_host.mjs", root / "dsh-skydive"
    return BASE_DIR / "vendor" / "skydive_host.mjs", BASE_DIR / "vendor" / "dsh-skydive"


def resolve_node(explicit: str = "") -> str:
    """找到可用的 Node.js ≥ 22；不可用抛出 SkydiveUnavailable。"""
    cand = (explicit or "").strip() or shutil.which("node") or shutil.which("node.exe") or ""
    if not cand and os.name == "nt":
        # 从资源管理器 / 打包 exe 启动时 PATH 可能不含 node：再查常见安装位置
        home = Path.home()
        local = os.environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        for p in (
            Path(os.environ.get("ProgramFiles") or r"C:\Program Files") / "nodejs" / "node.exe",
            Path(os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)") / "nodejs" / "node.exe",
            Path(local) / "Programs" / "nodejs" / "node.exe",
            home / "scoop" / "apps" / "nodejs" / "current" / "node.exe",
            home / ".workbuddy" / "binaries" / "node" / "node.exe",
        ):
            if p.is_file():
                cand = str(p)
                break
    if not cand:
        raise SkydiveUnavailable(
            "未检测到 Node.js。电脑操控需要 Node.js ≥ 22：请先安装 Node.js（https://nodejs.org），或重启应用后重试。"
        )
    try:
        res = subprocess.run(
            [cand, "--version"], capture_output=True, text=True, timeout=8,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as e:  # noqa: BLE001
        raise SkydiveUnavailable(f"无法执行 Node.js（{cand}）：{type(e).__name__}: {e}") from e
    ver = (res.stdout or "").strip()
    m = re.match(r"v?(\d+)", ver)
    if res.returncode != 0 or not m:
        raise SkydiveUnavailable(f"Node.js 版本探测失败：{ver or res.stderr.strip() or '未知输出'}")
    if int(m.group(1)) < 22:
        raise SkydiveUnavailable(f"Node.js 版本过低（{ver}），电脑操控需要 Node.js ≥ 22。")
    return cand


def build_skydive_config(settings: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """从 settings 生成 (llm 配置, flags)。视觉模型默认复用 llm（DeepSeek），可被 skydive.* 覆盖。"""
    sd = (settings.get("skydive") or {}) if settings is not None else {}
    llm = (settings.get("llm") or {}) if settings is not None else {}
    base_url = str(sd.get("base_url") or llm.get("base_url") or "").strip()
    api_key = str(sd.get("api_key") or llm.get("api_key") or "").strip()
    model = str(sd.get("model") or llm.get("model") or "").strip()
    if not (base_url and api_key and model):
        raise SkydiveUnavailable(
            "缺少视觉模型配置：电脑操控需要 DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL / DEEPSEEK_MODEL"
            "（或在 config/settings.yaml 的 skydive 段单独覆盖）。"
        )
    llm_cfg = {"baseUrl": base_url, "apiKey": api_key, "model": model}
    flags = {
        "safetyBrake": bool(sd.get("safety_brake", True)),
        "verifyBeforeDone": bool(sd.get("verify_before_done", True)),
        "overlayHud": bool(sd.get("overlay_hud", True)),
        "maxWidth": int(sd.get("max_width", 1280) or 1280),
        "jpegQuality": int(sd.get("jpeg_quality", 68) or 68),
        "maxStuckSteps": int(sd.get("max_stuck_steps", 6) or 6),
    }
    return llm_cfg, flags


class SkydiveSidecar:
    """管理 Node 宿主进程的生命周期（线程安全，可按需重启）。"""

    def __init__(self, settings: Any, data_dir: str | Path | None = None):
        self._settings = settings
        self._data_dir = Path(data_dir) if data_dir else (DATA_DIR / "skydive")
        self._host_script, self._vendor_dir = _vendor_paths()
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._stderr_lines: deque[str] = deque(maxlen=100)
        self._ready_meta: dict[str, Any] = {}
        self.base_url = ""
        self.port = 0
        self.token = ""
        self._node = ""

    # ── 状态 ────────────────────────────────────────────────────
    @property
    def running(self) -> bool:
        proc = self._proc
        return bool(proc is not None and proc.poll() is None and self.base_url)

    def stderr_tail(self, lines: int = 12) -> str:
        return "\n".join(list(self._stderr_lines)[-lines:])

    # ── 启动 ────────────────────────────────────────────────────
    def ensure_started(self, timeout: float = 45.0) -> str:
        """确保宿主已启动并返回 base_url；失败抛 SkydiveUnavailable（含可读原因）。"""
        with self._lock:
            if self.running:
                return self.base_url
            return self._start_locked(timeout)

    def _start_locked(self, timeout: float) -> str:
        if not self._host_script.is_file():
            raise SkydiveUnavailable(f"缺少 skydive 宿主脚本：{self._host_script}")
        sd = (self._settings.get("skydive") or {}) if self._settings is not None else {}
        if not bool(sd.get("enabled", True)):
            raise SkydiveUnavailable("电脑操控已在设置中关闭（skydive.enabled=false）。")
        node = resolve_node(str(sd.get("node_path") or ""))
        llm_cfg, flags = build_skydive_config(self._settings)

        self._stderr_lines.clear()
        self._data_dir.mkdir(parents=True, exist_ok=True)
        native_dir = self._data_dir / "native" / "bin"
        native_dir.mkdir(parents=True, exist_ok=True)
        token = secrets.token_hex(16)
        cfg = {
            "token": token,
            "port": 0,
            "dataDir": str(self._data_dir),
            "nativeDir": str(native_dir),
            "llm": llm_cfg,
            "flags": flags,
        }

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                [node, str(self._host_script)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=str(self._host_script.parent),
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=creationflags,
            )
        except Exception as e:  # noqa: BLE001
            raise SkydiveUnavailable(f"无法启动电脑操控 sidecar：{type(e).__name__}: {e}") from e

        lines_q: "queue.Queue[str]" = queue.Queue()

        def _drain_stdout() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    if line.strip():
                        lines_q.put(line.strip())
            except Exception:  # noqa: BLE001
                pass

        def _drain_stderr() -> None:
            try:
                assert proc.stderr is not None
                for line in proc.stderr:
                    s = line.rstrip()
                    if s:
                        self._stderr_lines.append(s)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_drain_stdout, daemon=True, name="skydive-stdout").start()
        threading.Thread(target=_drain_stderr, daemon=True, name="skydive-stderr").start()

        try:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(cfg, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except Exception as e:  # noqa: BLE001
            self._kill_proc(proc)
            raise SkydiveUnavailable(f"向 sidecar 发送配置失败：{type(e).__name__}: {e}") from e

        deadline = time.time() + max(5.0, float(timeout))
        ready: dict[str, Any] | None = None
        while time.time() < deadline:
            try:
                line = lines_q.get(timeout=0.2)
            except queue.Empty:
                if proc.poll() is not None:
                    break
                continue
            try:
                obj = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(obj, dict) and "ready" in obj:
                ready = obj
                break

        if ready is None or not ready.get("ready"):
            detail = (ready or {}).get("error") or self.stderr_tail(8) or f"sidecar 退出码 {proc.poll()}"
            self._kill_proc(proc)
            raise SkydiveUnavailable(f"电脑操控 sidecar 启动失败：{detail}")

        port = int(ready.get("port") or 0)
        if port <= 0:
            self._kill_proc(proc)
            raise SkydiveUnavailable("电脑操控 sidecar 未返回监听端口")

        self._proc = proc
        self._node = node
        self.token = token
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self._ready_meta = ready
        return self.base_url

    def _kill_proc(self, proc: subprocess.Popen) -> None:
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass

    # ── 停止 ────────────────────────────────────────────────────
    def stop(self, timeout: float = 4.0) -> None:
        """请求宿主优雅退出（释放原生桥与键鼠护栏），超时则强杀进程树。"""
        with self._lock:
            proc, base, token = self._proc, self.base_url, self.token
            self._proc = None
            self.base_url = ""
            self.port = 0
        if proc is None:
            return
        if base:
            try:
                req = urllib.request.Request(
                    base + "/shutdown", data=b"{}", method="POST",
                    headers={"x-skydive-token": token, "content-type": "application/json"},
                )
                urllib.request.urlopen(req, timeout=2).read()
            except Exception:  # noqa: BLE001
                pass
        try:
            proc.wait(timeout=timeout)
        except Exception:  # noqa: BLE001
            self._kill_proc(proc)
            if os.name == "nt" and proc.pid:
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                        capture_output=True, timeout=5,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                except Exception:  # noqa: BLE001
                    pass


class SkydiveClient:
    """本机 sidecar 的异步 HTTP/SSE 客户端（每次任务一个实例，绑定当前事件循环）。"""

    def __init__(self, sidecar: SkydiveSidecar):
        self._sidecar = sidecar
        self._session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> "SkydiveClient":
        base = self._sidecar.base_url
        if not base:
            raise SkydiveError("电脑操控 sidecar 尚未启动")
        self._session = aiohttp.ClientSession(
            base_url=base,
            headers={"x-skydive-token": self._sidecar.token},
            read_bufsize=4 * 1024 * 1024,
        )
        return self

    async def __aexit__(self, *_exc: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        sess, self._session = self._session, None
        if sess is not None and not sess.closed:
            try:
                await sess.close()
            except Exception:  # noqa: BLE001
                pass

    def _require(self) -> aiohttp.ClientSession:
        if self._session is None:
            raise SkydiveError("SkydiveClient 未初始化")
        return self._session

    async def _request(self, method: str, path: str, payload: dict | None = None, timeout: float = 30.0) -> dict:
        sess = self._require()
        try:
            async with sess.request(
                method, path, json=payload, timeout=aiohttp.ClientTimeout(total=timeout, sock_connect=5)
            ) as resp:
                try:
                    data = await resp.json(content_type=None)
                except Exception:  # noqa: BLE001
                    text = await resp.text()
                    raise SkydiveError(f"{method} {path} -> HTTP {resp.status}: {text[:200]}")
                if resp.status >= 400 or (isinstance(data, dict) and data.get("ok") is False):
                    err = data.get("error") if isinstance(data, dict) else ""
                    raise SkydiveError(str(err or f"{method} {path} -> HTTP {resp.status}"))
                return data if isinstance(data, dict) else {"ok": True, "data": data}
        except SkydiveError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            raise SkydiveError(f"sidecar 通信失败（{method} {path}）：{type(e).__name__}: {e}") from e

    async def health(self) -> dict:
        return await self._request("GET", "/health", timeout=5)

    async def status(self) -> dict:
        return await self._request("GET", "/status", timeout=5)

    async def run(self, goal: str, overrides: dict | None = None) -> dict:
        return await self._request("POST", "/run", {"goal": goal, "overrides": overrides or {}}, timeout=20)

    async def stop(self, reason: str = "voicework_stop") -> dict:
        return await self._request("POST", "/stop", {"reason": reason}, timeout=10)

    async def approve(self, decision: str = "abort") -> dict:
        return await self._request("POST", "/approve", {"decision": decision}, timeout=10)

    async def observe(self, preview: bool = False) -> dict:
        return await self._request("POST", "/observe", {"preview": bool(preview)}, timeout=15)

    async def events(self) -> AsyncIterator[dict]:
        """订阅 SSE 事件流（宿主连接后先发一条 snapshot，之后是引擎实时事件）。"""
        sess = self._require()
        try:
            async with sess.get(
                "/events", timeout=aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=None)
            ) as resp:
                if resp.status != 200:
                    text = await resp.text()
                    raise SkydiveError(f"事件流连接失败 HTTP {resp.status}: {text[:200]}")
                async for raw in resp.content:
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload:
                        continue
                    try:
                        obj = json.loads(payload)
                    except Exception:  # noqa: BLE001
                        continue
                    if isinstance(obj, dict):
                        yield obj
        except SkydiveError:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            raise SkydiveError(f"事件流中断：{type(e).__name__}: {e}") from e
