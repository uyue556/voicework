"""用量、定时自动化、长期记忆单测。"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

from voicework.workbench import automations, memory, usage
from voicework.workbench import models as M
from voicework.workbench.store import WorkbenchStore


# ── usage ───────────────────────────────────────────────────────
def test_fetch_deepseek_balance_and_service(tmp_path):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_GET(self):
            assert self.path == "/user/balance"
            assert self.headers.get("Authorization") == "Bearer sk-test"
            body = json.dumps({"is_available": True, "balance_infos": [
                {"currency": "CNY", "total_balance": "8.50", "granted_balance": "0", "topped_up_balance": "8.50"},
            ]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}/v1"
        res = usage.fetch_deepseek_balance(base, "sk-test")
        assert res["ok"] and res["total"] == 8.5 and res["currency"] == "CNY"
        assert usage._deepseek_balance_url("https://api.deepseek.com/v1/").endswith("/user/balance")
        settings = SimpleNamespace(llm={"base_url": base, "api_key": "sk-test"}, get=lambda k, d=None: {"low_balance_threshold": 10})
        svc = usage.UsageService(settings)
        assert svc.refresh()["ok"] and svc.low_balance() is True
        assert "8.50" in svc.alert_text()
        st = WorkbenchStore(tmp_path / "wb.db")
        try:
            ws = st.add_workspace("demo", str(tmp_path))
            st.create_task(ws.id, "t", "p", "opencode")
            stats = usage.local_stats(st)
            assert stats["tasks_today"] == 1 and stats["active"] == 1
        finally:
            st.close()
    finally:
        srv.shutdown()
        srv.server_close()


# ── automations ─────────────────────────────────────────────────
def test_compute_next_run_presets_and_cron():
    base = datetime(2026, 12, 27, 10, 30, 5).timestamp()  # 周日
    nxt = automations.compute_next_run("hourly", after=base)
    assert datetime.fromtimestamp(nxt) == datetime(2026, 12, 27, 11, 0)
    nxt = automations.compute_next_run("daily", "09:00", after=base)
    assert datetime.fromtimestamp(nxt) == datetime(2026, 12, 28, 9, 0)
    nxt = automations.compute_next_run("weekdays", "09:00", after=base)
    assert datetime.fromtimestamp(nxt) == datetime(2026, 12, 28, 9, 0)  # 周一
    nxt = automations.compute_next_run("weekly", "08:00", "1,3", after=base)
    assert datetime.fromtimestamp(nxt) == datetime(2026, 12, 28, 8, 0)  # 周一
    nxt = automations.compute_next_run("30 9 * * 1-5", after=base)
    assert datetime.fromtimestamp(nxt) == datetime(2026, 12, 28, 9, 30)
    assert "工作日" in automations.describe_schedule("weekdays", "09:00")
    assert "cron" in automations.describe_schedule("30 9 * * 1-5")


class _FakeOrch:
    def __init__(self):
        self.tasks = []

    def create_task(self, ws_id, title, prompt, agent_key="", **kw):
        self.tasks.append((ws_id, title, prompt, agent_key, kw))
        return SimpleNamespace(id=f"task{len(self.tasks)}", title=title)


def test_automation_dispatch_precheck_and_missed(tmp_path):
    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        orch = _FakeOrch()
        svc = automations.AutomationService(st, orch)
        a = svc.create("早报", "汇总昨天的改动", "daily", "09:00", workspace_id=ws.id, enabled=True)
        assert a["next_run_at"] > time.time()
        # tick 未到点：不派发
        assert svc.tick(now=a["next_run_at"] - 10) == []
        # 到点：派发（线程执行），轮询 run 记录
        assert svc.tick(now=a["next_run_at"] + 5) == [a["id"]]
        run = None
        for _ in range(100):
            runs = st.list_automation_runs(a["id"])
            if runs and runs[0]["status"] != "running":
                run = runs[0]
                break
            time.sleep(0.05)
        assert run is not None and run["status"] == "dispatched" and run["task_id"] == "task1"
        assert orch.tasks and orch.tasks[0][1] == "早报"
        # 下一次运行时间已推进
        assert st.get_automation(a["id"])["next_run_at"] > time.time()

        # precheck 失败 → skipped_precheck，不创建任务
        b = svc.create("带预检", "x", "daily", "09:00", workspace_id=ws.id, precheck="exit 3", enabled=True)
        out = svc._execute(st.get_automation(b["id"]), scheduled=True)
        assert out["status"] == "skipped_precheck"
        assert len(orch.tasks) == 1
        # run_now 绕过 precheck
        out = svc._execute(st.get_automation(b["id"]), scheduled=False)
        assert out["status"] == "dispatched" and len(orch.tasks) == 2

        # 错过运行窗口 → skipped_missed
        c = svc.create("错过", "x", "daily", "09:00", workspace_id=ws.id, enabled=True)
        st.update_automation(c["id"], next_run_at=time.time() - 10 * 3600)
        assert svc.tick() == []
        runs = st.list_automation_runs(c["id"])
        assert runs and runs[0]["status"] == "skipped_missed"
        # 禁用/更新
        assert svc.update(c["id"], enabled=False)["enabled"] == 0
        runs_all = svc.list()
        assert any(x["id"] == a["id"] and x["schedule_text"].startswith("每天") for x in runs_all)
        assert svc.delete(c["id"]) is True and st.get_automation(c["id"]) is None
    finally:
        st.close()


# ── memory ──────────────────────────────────────────────────────
def test_memory_sanitize_append_and_propose(tmp_path):
    assert "sk-" not in memory.sanitize_memory("正常一行\napi_key=sk-1234567890abcdef\nDEEPSEEK_API_KEY=abc")
    assert "已过滤" in memory.sanitize_memory("token=abcdef")
    st = WorkbenchStore(tmp_path / "wb.db")
    try:
        ws = st.add_workspace("demo", str(tmp_path))
        t = st.create_task(ws.id, "构建修复", "修复构建", "opencode")
        st.append_event(t.id, M.EV_ASSISTANT_DELTA, {"delta": "构建命令用 pnpm build，测试用 pnpm test"})
        st.update_task(t.id, status=M.DONE)
        mem = memory.append_memory(st, ws.id, "构建命令用 pnpm build")
        mem = memory.append_memory(st, ws.id, "构建命令用 pnpm build")  # 去重
        assert mem.count("pnpm build") == 1
        digest = memory.task_digest(st, ws.id)
        assert "构建修复" in digest and "pnpm test" in digest

        async def fake_llm(messages):
            assert "现有记忆" in messages[1]["content"] and "pnpm build" in messages[1]["content"]
            return "- 构建命令用 pnpm build\n- 测试用 pnpm test\n- token=abc"

        out = asyncio.run(memory.propose_memories(fake_llm, st, ws.id))
        assert out["ok"] and "pnpm test" in out["proposed"] and "token=abc" not in out["proposed"]
        # 未确认前不写库
        assert "pnpm test" not in st.get_memory(ws.id)
        memory.write_memory(st, ws.id, out["proposed"])
        assert "pnpm test" in st.get_memory(ws.id)
    finally:
        st.close()
