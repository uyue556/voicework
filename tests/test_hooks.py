"""Agent Hooks：归一化、回环服务、审批阻塞/放行、Claude 安装器。"""
from __future__ import annotations

import json
import threading
import time
import urllib.request

from voicework.agents import hooks


def test_normalize_claude_events():
    assert hooks.normalize_hook_event("claude", "", {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                                     "tool_input": {"command": "ls"}})["state"] == "working"
    blocked = hooks.normalize_hook_event("claude", "", {"hook_event_name": "Notification", "message": "Claude needs your permission"})
    assert blocked["state"] == "blocked" and blocked["blocked_kind"] == "permission"
    assert hooks.normalize_hook_event("claude", "", {"hook_event_name": "Stop"})["state"] == "done"
    assert hooks.normalize_hook_event("claude", "", {"hook_event_name": "SessionStart"})["state"] == "working"
    assert hooks.normalize_hook_event("any", "permission", {"message": "ok?"})["blocked_kind"] == "permission"
    assert hooks.normalize_hook_event("any", "error", {"message": "bad"})["state"] == "error"


def _post(url: str, payload: dict, timeout: float = 10.0):
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def test_hook_server_ingest_and_approval():
    events = []
    srv = hooks.HookServer(token="t" * 24, on_event=lambda tid, kind, info: events.append((tid, kind, info)),
                           port=0, approve_tools=True)
    port = srv.start()
    try:
        assert port > 0
        # 观察事件：立即返回 {}
        out = _post(srv.hook_url("claude") + "?task_id=task1",
                    {"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": "a.py"}})
        assert out == {}
        assert events and events[0][0] == "task1" and events[0][2]["state"] == "working"
        # 审批事件：阻塞 → 另一线程 resolve → 放行
        res = {}

        def _call():
            res["out"] = _post(
                srv.hook_url("claude") + "?task_id=task1&approval=1",
                {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "rm x"}},
                timeout=15,
            )

        th = threading.Thread(target=_call)
        th.start()
        for _ in range(100):
            if srv.pending_ids():
                break
            time.sleep(0.05)
        assert len(srv.pending_ids()) == 1
        req_id = srv.pending_ids()[0]
        assert srv.resolve(req_id, True) is True
        th.join(timeout=10)
        decision = res["out"]["hookSpecificOutput"]
        assert decision["permissionDecision"] == "allow"
        # 错误 token 被拒（urllib 对 403 抛 HTTPError）
        import urllib.error

        try:
            _post(f"http://127.0.0.1:{port}/h/bad/claude", {})
            raise AssertionError("should be forbidden")
        except urllib.error.HTTPError as e:
            assert e.code == 403
    finally:
        srv.stop()


def test_install_and_uninstall_claude_hooks(tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"theme": "dark", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}}), encoding="utf-8")
    out = hooks.install_claude_hooks("http://127.0.0.1:18765/h/tok/claude", approve_tools=True,
                                     settings_path=settings, backup_dir=tmp_path / "bak")
    assert out["ok"] is True and out["added"] == 7 and out["backup"]
    data = json.loads(settings.read_text(encoding="utf-8"))
    assert data["theme"] == "dark"
    stops = data["hooks"]["Stop"]
    assert any("echo mine" in json.dumps(e) for e in stops) and any(hooks.HOOK_MARKER in json.dumps(e) for e in stops)
    pre = json.dumps(data["hooks"]["PreToolUse"], ensure_ascii=False)
    assert "approval=1" in pre and "%VOICEWORK_TASK_ID%" in pre
    # 重复安装不堆积
    hooks.install_claude_hooks("http://127.0.0.1:18765/h/tok/claude", settings_path=settings, backup_dir=tmp_path / "bak")
    data2 = json.loads(settings.read_text(encoding="utf-8"))
    ours = [e for e in data2["hooks"]["Stop"] if hooks.HOOK_MARKER in json.dumps(e)]
    assert len(ours) == 1
    out2 = hooks.uninstall_claude_hooks(settings_path=settings)
    assert out2["ok"] is True and out2["removed"] >= 7
    data3 = json.loads(settings.read_text(encoding="utf-8"))
    assert any("echo mine" in json.dumps(e) for e in data3["hooks"]["Stop"])
    assert all(hooks.HOOK_MARKER not in json.dumps(v) for v in data3["hooks"].values())
