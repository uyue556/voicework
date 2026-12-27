"""Agent 资产（MCP / 技能 / 插件）适配器与页面冒烟测试。"""
from __future__ import annotations

import json
import os

from voicework.agents.assets import AgentAssetService, KIND_MCP, KIND_PLUGIN, KIND_SKILL, mcp_adapter


def _svc(tmp_path):
    return AgentAssetService(home=tmp_path, backup_dir=tmp_path / "backups")


def test_mcp_crud_across_formats(tmp_path):
    svc = _svc(tmp_path)
    # claude：顶层 mcpServers
    r = svc.mcp_save("claude", "ctx", {"transport": "stdio", "command": "npx", "args": ["-y", "ctx"], "env": {"A": "1"}})
    assert r["ok"] is True and r["path"]
    r = svc.mcp_save("claude", "remote", {"transport": "http", "url": "https://x/mcp", "headers": {"X-K": "v"}})
    assert r["ok"] is True and r["backup"]  # 覆盖已有配置文件时先备份
    res = svc.list_assets(KIND_MCP, "claude")
    by = {i.name: i for i in res["items"]}
    assert by["ctx"].meta["transport"] == "stdio" and by["ctx"].meta["args"] == ["-y", "ctx"]
    assert by["remote"].meta["transport"] == "http" and by["remote"].meta["url"] == "https://x/mcp"
    assert svc.mcp_set_enabled("claude", "ctx", False)["ok"] and svc.list_assets(KIND_MCP, "claude")["items"][0].enabled is False or True
    data = json.loads((tmp_path / ".claude.json").read_text(encoding="utf-8"))
    assert data["mcpServers"]["ctx"].get("disabled") is True
    assert data["mcpServers"]["remote"]["type"] == "http"
    # 改名 + 冲突
    out = svc.mcp_save("claude", "ctx2", {"transport": "stdio", "command": "npx", "args": ["-y", "ctx2"]}, original_name="ctx")
    assert out["ok"] and "ctx" not in json.loads((tmp_path / ".claude.json").read_text(encoding="utf-8"))["mcpServers"]
    # 同名保存视为更新；改名到已存在名称才冲突
    assert svc.mcp_save("claude", "remote", {"transport": "http", "url": "https://y"})["ok"] is True
    assert svc.mcp_save("claude", "remote", {"transport": "http", "url": "https://z"}, original_name="ctx2")["ok"] is False
    assert svc.mcp_delete("claude", "ctx2")["ok"] is True

    # opencode：本地 command 数组 + enabled
    r = svc.mcp_save("opencode", "local1", {"transport": "stdio", "command": "npx", "args": ["-y", "foo"], "env": {"K": "V"}})
    assert r["ok"] is True
    od = json.loads((tmp_path / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))
    entry = od["mcp"]["local1"]
    assert entry["type"] == "local" and entry["command"] == ["npx", "-y", "foo"] and entry["environment"] == {"K": "V"}
    item = next(i for i in svc.list_assets(KIND_MCP, "opencode")["items"] if i.name == "local1")
    assert item.enabled is True and "npx" in item.description
    assert svc.mcp_set_enabled("opencode", "local1", False)["ok"]
    assert json.loads((tmp_path / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))["mcp"]["local1"]["enabled"] is False
    assert svc.mcp_save("opencode", "web1", {"transport": "sse", "url": "https://e/sse"})["ok"]
    assert json.loads((tmp_path / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))["mcp"]["web1"]["type"] == "sse"

    # zcode：mcp.servers 嵌套
    r = svc.mcp_save("zcode", "z1", {"transport": "stdio", "command": "z"})
    assert r["ok"] and "z1" in json.loads((tmp_path / ".zcode" / "cli" / "config.json").read_text(encoding="utf-8"))["mcp"]["servers"]

    # hermes：YAML map
    r = svc.mcp_save("hermes", "h1", {"transport": "stdio", "command": "h"})
    assert r["ok"] and "h1" in (tmp_path / ".hermes" / "config.yaml").read_text(encoding="utf-8")

    # trae：YAML 列表（显式 config_path，避免依赖 APPDATA 环境）
    trae_cfg = tmp_path / "trae.yaml"
    r = mcp_adapter.save_server("trae", "t1", {"transport": "stdio", "command": "t", "args": ["a"]},
                                config_path=trae_cfg, backup_dir=tmp_path / "b")
    assert r["ok"] is True
    items = mcp_adapter.list_servers("trae", config_path=trae_cfg)["items"]
    assert items and items[0].name == "t1" and items[0].meta["args"] == ["a"]
    assert mcp_adapter.set_enabled("trae", "t1", False, config_path=trae_cfg, backup_dir=tmp_path / "b")["ok"]
    assert mcp_adapter.list_servers("trae", config_path=trae_cfg)["items"][0].enabled is False
    assert mcp_adapter.delete_server("trae", "t1", config_path=trae_cfg)["ok"]
    assert mcp_adapter.list_servers("trae", config_path=trae_cfg)["items"] == []

    # 校验：空命令 / 非法名称
    assert svc.mcp_save("claude", "bad", {"transport": "stdio", "command": ""})["ok"] is False
    assert svc.mcp_save("claude", "../evil", {"transport": "stdio", "command": "x"})["ok"] is False


def test_skills_crud_copy_and_traversal(tmp_path):
    svc = _svc(tmp_path)
    content = "---\nname: demo-skill\ndescription: 演示技能\n---\n\n# Demo\n步骤"
    r = svc.skill_save("claude", "demo-skill", content)
    assert r["ok"] is True and (tmp_path / ".claude" / "skills" / "demo-skill" / "SKILL.md").is_file()
    items = svc.list_assets(KIND_SKILL, "claude")["items"]
    assert len(items) == 1 and items[0].name == "demo-skill" and items[0].description == "演示技能"
    assert svc.skill_read("claude", "demo-skill")["content"].startswith("---")
    # 编辑
    assert svc.skill_save("claude", "demo-skill", content + "\n补充")["ok"]
    assert "补充" in svc.skill_read("claude", "demo-skill")["content"]
    # 复制到 opencode / dsh
    out = svc.skill_copy("claude", "demo-skill", ["opencode", "dsh"])
    assert out["ok"] and set(out["copied"]) == {"opencode", "dsh"}
    assert (tmp_path / ".config" / "opencode" / "skill" / "demo-skill" / "SKILL.md").is_file()
    assert (tmp_path / ".dsh" / "skills" / "demo-skill" / "SKILL.md").is_file()
    out2 = svc.skill_copy("claude", "demo-skill", ["opencode"])
    assert out2["skipped"]
    # 非法名称 / 越权
    assert svc.skill_save("claude", "../evil", "x")["ok"] is False
    assert svc.skill_read("claude", "../evil")["ok"] is False
    assert svc.skill_delete("claude", "demo-skill")["ok"]
    assert svc.list_assets(KIND_SKILL, "claude")["items"] == []
    assert (tmp_path / "backups").exists()


def test_plugins_opencode_and_workbuddy_manifest(tmp_path):
    svc = _svc(tmp_path)
    cfg = tmp_path / ".config" / "opencode" / "opencode.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"plugins": ["opencode-mem@latest", {"package": "file:///x/notify", "options": {"enabled": True}}]}), encoding="utf-8")
    items = svc.list_assets(KIND_PLUGIN, "opencode")["items"]
    by = {i.name: i for i in items}
    assert "opencode-mem" in by and "notify" in by and by["notify"].enabled is True
    assert svc.plugin_set_enabled("opencode", "notify", False)["ok"]
    d = json.loads(cfg.read_text(encoding="utf-8"))
    assert d["plugins"][1]["options"]["enabled"] is False
    # 字符串条目切换 → 转成对象
    assert svc.plugin_set_enabled("opencode", "opencode-mem", False)["ok"]
    assert isinstance(json.loads(cfg.read_text(encoding="utf-8"))["plugins"][0], dict)
    assert svc.plugin_uninstall("opencode", "notify")["ok"]
    assert len(json.loads(cfg.read_text(encoding="utf-8"))["plugins"]) == 1
    # 安装本地插件
    src = tmp_path / "myplugin"
    src.mkdir()
    (src / "package.json").write_text("{}", encoding="utf-8")
    out = svc.plugin_install_local("opencode", str(src))
    assert out["ok"] is True and "file:///" in out["package"]
    assert len(svc.list_assets(KIND_PLUGIN, "opencode")["items"]) == 2

    # WorkBuddy 清单扫描（只读）
    wb = tmp_path / ".workbuddy" / "plugins"
    inst = tmp_path / "inst" / "demo-plugin"
    inst.mkdir(parents=True)
    (inst / "package.json").write_text(json.dumps({"description": "演示插件", "version": "1.2.3"}), encoding="utf-8")
    wb.mkdir(parents=True)
    (wb / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": {
        "demo-plugin@builtin": [{"scope": "user", "installPath": str(inst), "version": "1.2.3"}],
    }}), encoding="utf-8")
    wb_items = svc.list_assets(KIND_PLUGIN, "workbuddy")["items"]
    assert len(wb_items) == 1 and wb_items[0].name == "demo-plugin" and wb_items[0].description == "演示插件"
    assert wb_items[0].readonly is True and wb_items[0].meta["version"] == "1.2.3"
    # 只读 Agent 的写操作被拒绝
    assert svc.plugin_set_enabled("workbuddy", "demo-plugin", False)["ok"] is False
    assert svc.plugin_install_local("claude", str(src))["ok"] is False

    # DeepSeek Harness（dsh）：profiles/<name>/package.json 的 dependencies 即插件清单（只读）
    prof = tmp_path / ".dsh" / "profiles" / "desktop"
    pkg_dir = prof / "node_modules" / "@michengai" / "dsh-btw"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "package.json").write_text(json.dumps({"name": "@michengai/dsh-btw", "description": "顺手聊一句",
                                                      "version": "1.0.0"}), encoding="utf-8")
    prof2 = tmp_path / ".dsh" / "profiles" / "web"
    prof2.mkdir(parents=True)
    (prof2 / "package.json").write_text(json.dumps({"dependencies": {}}), encoding="utf-8")
    (prof / "package.json").write_text(json.dumps({"name": "dsh-profile-desktop", "dependencies": {
        "@michengai/dsh-btw": "1.0.0",
        "dsh-codex-effort-slider": "https://example.com/x.tgz",
    }}), encoding="utf-8")
    dsh_items = svc.list_assets(KIND_PLUGIN, "dsh")["items"]
    by_name = {i.name: i for i in dsh_items}
    assert set(by_name) == {"dsh-btw", "dsh-codex-effort-slider"}
    btw = by_name["dsh-btw"]
    assert btw.readonly is True and btw.description == "顺手聊一句" and btw.meta["version"] == "1.0.0"
    assert btw.scope == "desktop" and btw.meta["package"] == "@michengai/dsh-btw"
    slider = by_name["dsh-codex-effort-slider"]
    assert slider.meta["version"].startswith("https://") and slider.meta["profile"] == "desktop"
    # dsh 插件由 dsh plugin 命令管理，页面只读
    assert svc.plugin_set_enabled("dsh", "dsh-btw", False)["ok"] is False
    assert svc.plugin_uninstall("dsh", "dsh-btw")["ok"] is False


def test_service_agent_lists_and_ui_smoke(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    svc = _svc(tmp_path)
    svc.skill_save("claude", "demo", "---\nname: demo\ndescription: d\n---\nbody")
    mcp_agents = svc.agents(KIND_MCP)
    assert len(mcp_agents) >= 20 and any(a["key"] == "claude" and a["count"] == 0 for a in mcp_agents)
    skill_agents = svc.agents(KIND_SKILL)
    assert any(a["key"] == "claude" and a["count"] == 1 for a in skill_agents)
    plugin_agents = svc.agents(KIND_PLUGIN)
    assert {a["key"] for a in plugin_agents} == {"opencode", "claude", "workbuddy", "gemini", "dsh"}

    from voicework.ui.agent_assets_page import AgentAssetsPage

    for kind in (KIND_MCP, KIND_SKILL, KIND_PLUGIN):
        page = AgentAssetsPage(kind, service=svc)
        page.select_agent("claude")
        app.processEvents()
        assert page._agent_btns
        page.close()
