"""单测：agent 探测、CC Switch 只读、MCP 注入（幂等/备份/卸载）、MCP server JSON-RPC。

运行：.venv/Scripts/python.exe -m pytest tests/test_agents.py -q
"""
from __future__ import annotations

import io
import json
import sqlite3

import pytest

from voicework.agents import (
    AgentInfo,
    config_path_for,
    detect_agents,
    detect_one,
    install_voicework_mcp,
    read_ccswitch_status,
    uninstall_voicework_mcp,
)
from voicework.agents import registry as agent_registry
from voicework.agents.config_io import backup_file, read_json, read_yaml, write_json, write_yaml
from voicework.mcp_server import handle_message, serve

ALL_AGENT_KEYS = [
    "claude", "claude_desktop", "opencode", "codex", "cursor", "gemini", "grokbuild", "openclaw",
    "hermes", "pi", "agy", "omp", "copilot",
    "kimi", "codebuddy", "qwen", "qoder", "iflow", "trae", "workbuddy", "mcode", "dsh", "zcode",
]
STD_STDIO_AGENTS = ["kimi", "qwen", "qoder", "iflow", "workbuddy", "claude_desktop", "gemini", "pi", "mcode", "agy", "omp"]


# ── 探测 ────────────────────────────────────────────────────────
def test_detect_agents_returns_all():
    agents = detect_agents()
    assert [a.key for a in agents] == ALL_AGENT_KEYS
    for a in agents:
        assert isinstance(a, AgentInfo)
        assert a.name and a.command
    by_key = {a.key: a for a in agents}
    assert by_key["kimi"].vendor == "月之暗面"
    assert by_key["codebuddy"].vendor == "腾讯"
    assert by_key["qwen"].vendor == "阿里"
    assert by_key["qoder"].vendor == "阿里"
    assert by_key["iflow"].vendor == "心流"
    assert by_key["trae"].vendor == "字节跳动"
    assert by_key["workbuddy"].vendor == "腾讯"
    assert by_key["mcode"].vendor == "MiniMax"
    assert by_key["dsh"].vendor == "DeepSeek"
    assert by_key["zcode"].vendor == "智谱"
    assert by_key["claude"].vendor == ""
    assert by_key["qoder"].name == "Qoder CLI"


def test_detect_one_unknown_raises():
    with pytest.raises(KeyError):
        detect_one("nope")


def test_detect_real_machine_has_claude_and_opencode():
    """本机真实探测：claude 与 opencode 已安装（环境不满足时跳过）。"""
    import shutil

    if not (shutil.which("claude") or shutil.which("opencode")):
        pytest.skip("本机无 claude/opencode")
    claude = detect_one("claude")
    assert claude.installed and claude.config_exists


def test_config_path_for_kimi_legacy_and_new(tmp_path):
    assert config_path_for("kimi", tmp_path) == tmp_path / ".kimi-code" / "mcp.json"
    (tmp_path / ".kimi").mkdir()
    assert config_path_for("kimi", tmp_path) == tmp_path / ".kimi" / "mcp.json"
    old_cfg = tmp_path / ".kimi" / "mcp.json"
    old_cfg.write_text("{}", encoding="utf-8")
    assert config_path_for("kimi", tmp_path) == old_cfg
    new_cfg = tmp_path / ".kimi-code" / "mcp.json"
    new_cfg.parent.mkdir(parents=True)
    new_cfg.write_text("{}", encoding="utf-8")
    assert config_path_for("kimi", tmp_path) == new_cfg
    with pytest.raises(KeyError):
        config_path_for("nope", tmp_path)


def test_config_path_for_codebuddy_alt(tmp_path):
    alt = tmp_path / ".codebuddy" / ".mcp.json"
    alt.parent.mkdir(parents=True)
    alt.write_text("{}", encoding="utf-8")
    assert config_path_for("codebuddy", tmp_path) == alt


def test_detect_domestic_json_mcp(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_registry, "HOME", tmp_path)
    cfg = tmp_path / ".qwen" / "settings.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps(
            {
                "theme": "dark",
                "mcpServers": {
                    "voicework": {"command": "python", "args": ["-m", "voicework.mcp_server"]},
                    "disabled_one": {"command": "x", "disabled": True},
                    "off": {"command": "y", "enabled": False},
                },
            }
        ),
        encoding="utf-8",
    )
    info = detect_one("qwen")
    assert info.config_exists is True
    assert info.mcp_count == 1
    assert info.voicework_connected is True

    info_kimi = detect_one("kimi")
    assert info_kimi.config_exists is False
    assert info_kimi.mcp_count == 0 and info_kimi.voicework_connected is False


def test_detect_trae_yaml_mcp(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_registry, "HOME", tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    cfg = tmp_path / "AppData" / "Roaming" / "trae_cli" / "trae_cli.yaml"
    cfg.parent.mkdir(parents=True)
    write_yaml(
        cfg,
        {
            "model": {"name": "kimi-k2"},
            "mcp_servers": [
                {"name": "voicework", "type": "stdio", "command": "python", "args": ["-m", "voicework.mcp_server"]},
                {"name": "disabled_one", "type": "stdio", "command": "x", "disabled": True},
                {"name": "context7", "type": "stdio", "command": "npx"},
            ],
        },
    )
    info = detect_one("trae")
    assert info.config_file == str(cfg)
    assert info.config_exists is True
    assert info.mcp_count == 2
    assert info.voicework_connected is True


# ── MCP 注入 ────────────────────────────────────────────────────
def test_install_claude_idempotent_and_backup(tmp_path):
    cfg = tmp_path / ".claude.json"
    cfg.write_text(json.dumps({"mcpServers": {"existing": {"command": "x"}}, "numStartups": 3}), encoding="utf-8")
    backups = tmp_path / "backups"

    r1 = install_voicework_mcp("claude", backup_dir=backups, config_path=cfg)
    assert r1["changed"] is True
    assert r1["backup"] and (tmp_path / "backups").exists()
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["numStartups"] == 3                      # 原有键保留
    assert "existing" in data["mcpServers"]              # 原有 MCP 保留
    dv = data["mcpServers"]["voicework"]
    assert dv["type"] == "stdio" and dv["args"]

    # 二次安装：幂等，无变化
    r2 = install_voicework_mcp("claude", backup_dir=backups, config_path=cfg)
    assert r2["changed"] is False

    # 卸载
    r3 = uninstall_voicework_mcp("claude", backup_dir=backups, config_path=cfg)
    assert r3["changed"] is True
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert "voicework" not in data["mcpServers"]
    assert "existing" in data["mcpServers"]


def test_install_opencode_shape(tmp_path):
    cfg = tmp_path / "opencode.json"
    cfg.write_text(
        json.dumps({"mcp": {"servers": {}, "context7": {"type": "local", "command": ["npx"]}}, "provider": {"ds": {}}}),
        encoding="utf-8",
    )
    r = install_voicework_mcp("opencode", backup_dir=tmp_path / "b", config_path=cfg)
    assert r["changed"] is True
    data = json.loads(cfg.read_text(encoding="utf-8"))
    dv = data["mcp"]["voicework"]
    assert dv["type"] == "local"
    assert isinstance(dv["command"], list) and dv["command"]
    assert "context7" in data["mcp"] and "ds" in data["provider"]
    # 不碰 mcp.servers 这个旧占位键
    assert data["mcp"]["servers"] == {}
    r2 = uninstall_voicework_mcp("opencode", backup_dir=tmp_path / "b", config_path=cfg)
    assert r2["changed"] is True
    assert "voicework" not in json.loads(cfg.read_text(encoding="utf-8"))["mcp"]


def test_detect_opencode_merges_flat_and_nested_servers(monkeypatch, tmp_path):
    """mcp.servers 与平铺条目并存时取并集，不能因为存在 servers 键而漏判已接入的 voicework。"""
    monkeypatch.setattr(agent_registry, "HOME", tmp_path)
    cfg = tmp_path / ".config" / "opencode" / "opencode.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps(
            {
                "mcp": {
                    "servers": {"context7": {"type": "local", "disabled": False}},
                    "context7": {"type": "local", "enabled": True},
                    "voicework": {"type": "local", "command": ["voicework.exe", "--mcp"], "enabled": True},
                    "off": {"type": "local", "enabled": False},
                }
            }
        ),
        encoding="utf-8",
    )
    info = detect_one("opencode")
    assert info.mcp_count == 2
    assert info.voicework_connected is True


def test_uninstall_opencode_cleans_nested_legacy_entry(tmp_path):
    cfg = tmp_path / "opencode.json"
    cfg.write_text(
        json.dumps(
            {
                "mcp": {
                    "servers": {"voicework": {"type": "local", "command": ["x"]}, "context7": {"type": "local"}},
                    "voicework": {"type": "local", "command": ["voicework.exe", "--mcp"]},
                }
            }
        ),
        encoding="utf-8",
    )
    r = uninstall_voicework_mcp("opencode", backup_dir=tmp_path / "b", config_path=cfg)
    assert r["changed"] is True
    mcp = json.loads(cfg.read_text(encoding="utf-8"))["mcp"]
    assert "voicework" not in mcp and "voicework" not in mcp["servers"]
    assert "context7" in mcp["servers"]


def test_install_cursor(tmp_path):
    cfg = tmp_path / "mcp.json"
    r = install_voicework_mcp("cursor", backup_dir=tmp_path / "b", config_path=cfg)
    assert r["changed"] is True
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["mcpServers"]["voicework"]["command"]


@pytest.mark.parametrize("agent", ["codex", "grokbuild", "openclaw"])
def test_install_unsupported_agent_raises(tmp_path, agent):
    with pytest.raises(ValueError):
        install_voicework_mcp(agent, config_path=tmp_path / "x")
    with pytest.raises(ValueError):
        uninstall_voicework_mcp(agent, config_path=tmp_path / "x")


@pytest.mark.parametrize("agent", STD_STDIO_AGENTS)
def test_install_standard_json_mcp_servers(tmp_path, agent):
    cfg = tmp_path / f"{agent}.json"
    cfg.write_text(
        json.dumps({"theme": "x", "mcpServers": {"existing": {"command": "x"}}}, ensure_ascii=False),
        encoding="utf-8",
    )
    backups = tmp_path / "backups"

    r1 = install_voicework_mcp(agent, backup_dir=backups, config_path=cfg)
    assert r1["changed"] is True and r1["backup"] and backups.exists()
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["theme"] == "x"
    assert "existing" in data["mcpServers"]
    dv = data["mcpServers"]["voicework"]
    assert dv["command"] and dv["args"] == ["-m", "voicework.mcp_server"]
    assert isinstance(dv["env"], dict)
    assert "type" not in dv

    r2 = install_voicework_mcp(agent, backup_dir=backups, config_path=cfg)
    assert r2["changed"] is False

    r3 = uninstall_voicework_mcp(agent, backup_dir=backups, config_path=cfg)
    assert r3["changed"] is True
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert "voicework" not in data["mcpServers"]
    assert "existing" in data["mcpServers"] and data["theme"] == "x"


def test_install_codebuddy_entry_has_stdio_type(tmp_path):
    cfg = tmp_path / ".codebuddy" / "mcp.json"
    r = install_voicework_mcp("codebuddy", backup_dir=tmp_path / "b", config_path=cfg)
    assert r["changed"] is True
    data = json.loads(cfg.read_text(encoding="utf-8"))
    dv = data["mcpServers"]["voicework"]
    assert dv["type"] == "stdio"
    assert dv["command"] and dv["args"] == ["-m", "voicework.mcp_server"]
    assert isinstance(dv["env"], dict)
    assert install_voicework_mcp("codebuddy", config_path=cfg)["changed"] is False
    assert uninstall_voicework_mcp("codebuddy", config_path=cfg)["changed"] is True
    assert "voicework" not in json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]


def test_install_trae_yaml_list(tmp_path):
    cfg = tmp_path / "trae_cli.yaml"
    write_yaml(
        cfg,
        {
            "model": {"name": "kimi-k2"},
            "mcp_servers": [
                {"name": "context7", "type": "stdio", "command": "npx", "args": ["-y", "@upstash/context7-mcp"]}
            ],
        },
    )
    backups = tmp_path / "backups"

    r1 = install_voicework_mcp("trae", backup_dir=backups, config_path=cfg)
    assert r1["changed"] is True and r1["backup"]
    data = read_yaml(cfg)
    assert data["model"] == {"name": "kimi-k2"}
    dv = next(it for it in data["mcp_servers"] if it.get("name") == "voicework")
    assert dv["type"] == "stdio"
    assert dv["command"] and dv["args"] == ["-m", "voicework.mcp_server"]
    assert isinstance(dv["env"], dict)
    assert len(data["mcp_servers"]) == 2

    r2 = install_voicework_mcp("trae", backup_dir=backups, config_path=cfg)
    assert r2["changed"] is False

    r3 = uninstall_voicework_mcp("trae", backup_dir=backups, config_path=cfg)
    assert r3["changed"] is True
    data = read_yaml(cfg)
    assert [it["name"] for it in data["mcp_servers"]] == ["context7"]
    assert data["model"] == {"name": "kimi-k2"}


def test_install_trae_new_file(tmp_path):
    cfg = tmp_path / "trae_cli.yaml"
    r = install_voicework_mcp("trae", backup_dir=tmp_path / "b", config_path=cfg)
    assert r["changed"] is True and r["backup"] == ""
    data = read_yaml(cfg)
    assert [it["name"] for it in data["mcp_servers"]] == ["voicework"]


def test_trae_invalid_yaml_raises(tmp_path):
    cfg = tmp_path / "trae_cli.yaml"
    cfg.write_text("mcp_servers: [unclosed\n", encoding="utf-8")
    with pytest.raises(ValueError):
        install_voicework_mcp("trae", config_path=cfg)


@pytest.mark.parametrize("agent,top_key", [("hermes", "mcp_servers"), ("dsh", "mcpServers")])
def test_install_yaml_map_agents(tmp_path, agent, top_key):
    cfg = tmp_path / f"{agent}.yaml"
    write_yaml(cfg, {"llm": {"provider": "deepseek"}, top_key: {"existing": {"command": "x"}}})
    backups = tmp_path / "backups"
    r1 = install_voicework_mcp(agent, backup_dir=backups, config_path=cfg)
    assert r1["changed"] is True and r1["backup"]
    data = read_yaml(cfg)
    assert data["llm"] == {"provider": "deepseek"}
    dv = data[top_key]["voicework"]
    assert dv["command"] and dv["args"] == ["-m", "voicework.mcp_server"]
    assert isinstance(dv["env"], dict)
    assert install_voicework_mcp(agent, backup_dir=backups, config_path=cfg)["changed"] is False
    r3 = uninstall_voicework_mcp(agent, backup_dir=backups, config_path=cfg)
    assert r3["changed"] is True
    data = read_yaml(cfg)
    assert "voicework" not in data[top_key] and "existing" in data[top_key]


def test_install_zcode_nested_mcp_servers(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(
        json.dumps({"model": {"name": "glm"}, "mcp": {"servers": {"existing": {"command": "x"}}}}, ensure_ascii=False),
        encoding="utf-8",
    )
    r = install_voicework_mcp("zcode", backup_dir=tmp_path / "b", config_path=cfg)
    assert r["changed"] is True
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["model"] == {"name": "glm"}
    dv = data["mcp"]["servers"]["voicework"]
    assert dv["command"] and dv["args"] == ["-m", "voicework.mcp_server"]
    assert "existing" in data["mcp"]["servers"]
    assert install_voicework_mcp("zcode", config_path=cfg)["changed"] is False
    assert uninstall_voicework_mcp("zcode", config_path=cfg)["changed"] is True
    assert "voicework" not in json.loads(cfg.read_text(encoding="utf-8"))["mcp"]["servers"]


def test_install_copilot_has_stdio_type(tmp_path):
    cfg = tmp_path / "mcp-config.json"
    cfg.write_text(json.dumps({"mcpServers": {"existing": {"command": "x"}}}), encoding="utf-8")
    r = install_voicework_mcp("copilot", backup_dir=tmp_path / "b", config_path=cfg)
    assert r["changed"] is True
    dv = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]["voicework"]
    assert dv["type"] == "stdio" and dv["command"]
    assert install_voicework_mcp("copilot", config_path=cfg)["changed"] is False
    assert uninstall_voicework_mcp("copilot", config_path=cfg)["changed"] is True
    assert "voicework" not in json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"]


def test_detect_new_agents_configs(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_registry, "HOME", tmp_path)
    monkeypatch.delenv("DSH_HOME", raising=False)
    monkeypatch.delenv("MINIMAX_DATA_DIR", raising=False)
    monkeypatch.delenv("COPILOT_HOME", raising=False)
    monkeypatch.delenv("KIMI_CODE_HOME", raising=False)
    # ZCode：mcp.servers 嵌套结构
    zc = tmp_path / ".zcode" / "cli" / "config.json"
    zc.parent.mkdir(parents=True)
    zc.write_text(json.dumps({"mcp": {"servers": {"voicework": {"command": "python"}, "x": {"command": "y"}}}}), encoding="utf-8")
    zinfo = detect_one("zcode")
    assert zinfo.config_exists is True and zinfo.mcp_count == 2 and zinfo.voicework_connected is True
    # Hermes：YAML mcp_servers map
    hc = tmp_path / ".hermes" / "config.yaml"
    hc.parent.mkdir(parents=True)
    write_yaml(hc, {"mcp_servers": {"voicework": {"command": "python"}, "off": {"command": "x", "disabled": True}}})
    hinfo = detect_one("hermes")
    assert hinfo.config_exists is True and hinfo.mcp_count == 1 and hinfo.voicework_connected is True
    # dsh：~/.dsh 存在即视为已安装；settings.yaml 的 mcpServers
    dc = tmp_path / ".dsh" / "settings.yaml"
    dc.parent.mkdir(parents=True)
    write_yaml(dc, {"mcpServers": {"voicework": {"command": "python"}}})
    dinfo = detect_one("dsh")
    assert dinfo.installed is False and dinfo.config_exists is True
    assert dinfo.mcp_count == 1 and dinfo.voicework_connected is True
    # Grok Build：TOML mcp_servers 仅探测
    gc = tmp_path / ".grok" / "config.toml"
    gc.parent.mkdir(parents=True)
    gc.write_text('[mcp_servers.voicework]\ncommand = "python"\n[mcp_servers.other]\ncommand = "npx"\n', encoding="utf-8")
    ginfo = detect_one("grokbuild")
    assert ginfo.config_exists is True and ginfo.mcp_count == 2 and ginfo.voicework_connected is True
    # OpenClaw：无原生 MCP 同步
    oc = tmp_path / ".openclaw" / "openclaw.json"
    oc.parent.mkdir(parents=True)
    oc.write_text("{}", encoding="utf-8")
    oinfo = detect_one("openclaw")
    assert oinfo.config_exists is True and oinfo.mcp_count == 0 and "MCP" in oinfo.note


def test_installed_detection_requires_real_install(monkeypatch, tmp_path):
    """仅存在数据目录（如遗留 ~/.dsh）或 VS Code copilot-shim 不算已安装；真实应用目录才算。"""
    monkeypatch.setattr(agent_registry, "HOME", tmp_path)
    monkeypatch.setattr(agent_registry, "_which", lambda cmd: "")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData" / "Local"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.delenv("DSH_HOME", raising=False)
    # 仅有 ~/.dsh 数据目录 + settings.yaml：不算已安装
    (tmp_path / ".dsh").mkdir()
    assert detect_one("dsh").installed is False
    # WorkBuddy 真实应用安装目录存在：算已安装
    (tmp_path / "AppData" / "Local" / "Programs" / "WorkBuddy").mkdir(parents=True)
    assert detect_one("workbuddy").installed is True
    # 无应用目录时不安装
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "EmptyLocal"))
    assert detect_one("workbuddy").installed is False


def test_config_path_for_env_overrides(monkeypatch, tmp_path):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "dshx"))
    monkeypatch.setenv("MINIMAX_DATA_DIR", str(tmp_path / "mmx"))
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "cpx"))
    assert config_path_for("dsh", tmp_path) == tmp_path / "dshx" / "settings.yaml"
    assert config_path_for("mcode", tmp_path) == tmp_path / "mmx" / "mcp.json"
    assert config_path_for("copilot", tmp_path) == tmp_path / "cpx" / "mcp-config.json"


def test_read_write_json_roundtrip(tmp_path):
    p = tmp_path / "a.json"
    write_json(p, {"k": "中文", "n": 1})
    assert read_json(p) == {"k": "中文", "n": 1}
    assert read_json(tmp_path / "missing.json") == {}


def test_backup_missing_file(tmp_path):
    assert backup_file(tmp_path / "nope.json", tmp_path / "b") == ""


def test_read_write_yaml_roundtrip(tmp_path):
    p = tmp_path / "a.yaml"
    data = {"k": "中文", "n": 1, "items": [{"name": "x", "args": ["-y", "pkg"]}]}
    write_yaml(p, data)
    assert read_yaml(p) == data
    assert read_yaml(tmp_path / "missing.yaml") == {}
    bad = tmp_path / "bad.yaml"
    bad.write_text("a: [1, 2\n", encoding="utf-8")
    with pytest.raises(ValueError):
        read_yaml(bad)


# ── CC Switch 只读 ──────────────────────────────────────────────
def test_ccswitch_missing_db(tmp_path):
    st = read_ccswitch_status(tmp_path / "none.db")
    assert st.available is False
    assert st.providers == {} and st.current == {}


def test_ccswitch_reads_providers(tmp_path):
    db = tmp_path / "cc.db"
    con = sqlite3.connect(db)
    con.execute(
        "create table providers (id text, app_type text, name text, is_current integer, settings_config text, sort_index integer)"
    )
    cfg = json.dumps({"env": {"ANTHROPIC_BASE_URL": "https://api.deepseek.com/anthropic", "ANTHROPIC_AUTH_TOKEN": "sk-1234567890abcdef"}})
    con.execute("insert into providers values ('p1','claude','DeepSeek',1,?,0)", (cfg,))
    con.execute("insert into providers values ('p2','claude','Other',0,'{}',1)")
    con.commit()
    con.close()
    st = read_ccswitch_status(db)
    assert st.available is True
    assert st.current["claude"]["name"] == "DeepSeek"
    fields = st.current["claude"]["fields"]
    assert fields["ANTHROPIC_BASE_URL"].startswith("https://api.deepseek.com")
    assert "…" in fields["ANTHROPIC_AUTH_TOKEN"]          # 脱敏
    assert len(st.providers["claude"]) == 2


# ── MCP server JSON-RPC ─────────────────────────────────────────
def test_mcp_initialize_and_list():
    r = handle_message({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r["result"]["serverInfo"]["name"] == "voicework"
    assert "tools" in r["result"]["capabilities"]
    r2 = handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = [t["name"] for t in r2["result"]["tools"]]
    assert names == ["voicework_status", "voicework_list_agents", "voicework_speak"]
    assert handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert handle_message({"jsonrpc": "2.0", "id": 3, "method": "ping"})["result"] == {}


def test_mcp_tools_call_status_and_agents():
    r = handle_message({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "voicework_status", "arguments": {}}})
    payload = json.loads(r["result"]["content"][0]["text"])
    assert "opencode" in payload and "models_configured" in payload
    r2 = handle_message({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "voicework_list_agents", "arguments": {}}})
    payload2 = json.loads(r2["result"]["content"][0]["text"])
    assert [a["key"] for a in payload2["agents"]] == ALL_AGENT_KEYS


def test_mcp_unknown_method_and_tool():
    r = handle_message({"jsonrpc": "2.0", "id": 9, "method": "nope"})
    assert r["error"]["code"] == -32601
    r2 = handle_message({"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "nope"}})
    assert r2["error"]["code"] == -32603


def test_mcp_serve_newline_framing():
    """MCP stdio 规范：响应必须是一行一个 JSON（换行分隔，不带 Content-Length）。"""
    inp = io.BytesIO(
        b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n'
        b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
    )
    out = io.BytesIO()
    assert serve(inp, out) == 0
    text = out.getvalue().decode("utf-8")
    assert "Content-Length:" not in text
    lines = [l for l in text.splitlines() if l.strip()]
    assert len(lines) == 2
    msgs = [json.loads(l) for l in lines]  # 每行都是独立合法 JSON
    assert msgs[0]["id"] == 1 and msgs[0]["result"]["serverInfo"]["name"] == "voicework"
    assert msgs[1]["id"] == 2 and any(t["name"] == "voicework_speak" for t in msgs[1]["result"]["tools"])


def test_mcp_serve_content_length_input_tolerated():
    """兼容 Content-Length 输入（非标准客户端），输出仍按规范换行分隔。"""
    body = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'
    inp = io.BytesIO(b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
    out = io.BytesIO()
    assert serve(inp, out) == 0
    text = out.getvalue().decode("utf-8")
    assert "Content-Length:" not in text
    assert json.loads(text.strip())["result"] == {}
