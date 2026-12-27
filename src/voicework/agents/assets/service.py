"""Agent 资产聚合服务：三页（MCP / 技能 / 插件）共用的数据入口。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .. import mcp_install
from ..registry import SUPPORTED_MCP_AGENTS, config_path_for, detect_agents
from . import mcp_adapter, plugins_adapter, skills_adapter
from .base import KIND_MCP, KIND_PLUGIN, KIND_SKILL

_PLUGIN_AGENTS = ("opencode", "claude", "workbuddy", "gemini", "dsh")


class AgentAssetService:
    def __init__(self, home: str | Path | None = None, backup_dir: str | Path | None = None):
        self.home = Path(home) if home is not None else None
        if backup_dir is None:
            try:
                from ...settings import DATA_DIR

                backup_dir = DATA_DIR / "server_backups"
            except Exception:  # noqa: BLE001
                backup_dir = Path(__file__).resolve().parents[4] / "data" / "server_backups"
        self.backup_dir = Path(backup_dir)
        self._infos: dict[str, Any] | None = None

    def _detect(self) -> dict[str, Any]:
        if self._infos is None:
            try:
                self._infos = {i.key: i for i in detect_agents()}
            except Exception:  # noqa: BLE001
                self._infos = {}
        return self._infos

    def refresh(self) -> None:
        self._infos = None

    # ── Agent 列表 ──────────────────────────────────────────────
    def agents(self, kind: str) -> list[dict[str, Any]]:
        infos = self._detect()
        out: list[dict[str, Any]] = []
        if kind == KIND_MCP:
            for key in SUPPORTED_MCP_AGENTS:
                info = infos.get(key)
                path = str(config_path_for(key, self.home)) if self.home is not None or True else ""
                res = self.list_assets(kind, key)
                out.append({"key": key, "name": getattr(info, "name", key), "installed": bool(getattr(info, "installed", False)),
                            "count": len(res.get("items") or []), "supported": mcp_adapter.supported(key), "path": path})
        elif kind == KIND_SKILL:
            for key, label in skills_adapter.skill_agents():
                info = infos.get(key)
                res = self.list_assets(kind, key)
                roots = res.get("roots") or []
                out.append({"key": key, "name": label, "installed": bool(getattr(info, "installed", False)),
                            "count": len(res.get("items") or []), "supported": bool(roots),
                            "path": roots[0] if roots else ""})
        elif kind == KIND_PLUGIN:
            for key in _PLUGIN_AGENTS:
                info = infos.get(key)
                res = self.list_assets(kind, key)
                roots = res.get("roots") or []
                out.append({"key": key, "name": getattr(info, "name", key), "installed": bool(getattr(info, "installed", False)),
                            "count": len(res.get("items") or []), "supported": True,
                            "path": roots[0] if roots else ""})
        out.sort(key=lambda x: (not x["installed"], x["name"].lower()))
        return out

    def _mcp_path(self, agent: str, config_path: str | Path | None = None):
        if config_path is not None:
            return config_path
        try:
            return config_path_for(agent, self.home) if self.home is not None else None
        except KeyError:
            return None

    # ── 列表 ────────────────────────────────────────────────────
    def list_assets(self, kind: str, agent: str, config_path: str | Path | None = None) -> dict[str, Any]:
        try:
            if kind == KIND_MCP:
                return mcp_adapter.list_servers(agent, config_path=self._mcp_path(agent, config_path))
            if kind == KIND_SKILL:
                return skills_adapter.list_skills(agent, home=self.home)
            if kind == KIND_PLUGIN:
                return plugins_adapter.list_plugins(agent, home=self.home)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "items": [], "error": f"{type(e).__name__}: {e}"}
        return {"ok": False, "items": [], "error": f"未知类型：{kind}"}

    # ── MCP 写操作 ──────────────────────────────────────────────
    def mcp_save(self, agent: str, name: str, fields: dict[str, Any], original_name: str = "",
                 config_path=None) -> dict[str, Any]:
        return mcp_adapter.save_server(agent, name, fields, original_name=original_name,
                                       config_path=self._mcp_path(agent, config_path), backup_dir=self.backup_dir)

    def mcp_delete(self, agent: str, name: str, config_path=None) -> dict[str, Any]:
        return mcp_adapter.delete_server(agent, name, config_path=self._mcp_path(agent, config_path), backup_dir=self.backup_dir)

    def mcp_set_enabled(self, agent: str, name: str, enabled: bool, config_path=None) -> dict[str, Any]:
        return mcp_adapter.set_enabled(agent, name, enabled, config_path=self._mcp_path(agent, config_path), backup_dir=self.backup_dir)

    def mcp_install_voicework(self, agent: str, config_path=None) -> dict[str, Any]:
        try:
            return mcp_install.install_voicework_mcp(agent, backup_dir=self.backup_dir, config_path=self._mcp_path(agent, config_path))
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def mcp_uninstall_voicework(self, agent: str, config_path=None) -> dict[str, Any]:
        try:
            return mcp_install.uninstall_voicework_mcp(agent, backup_dir=self.backup_dir, config_path=self._mcp_path(agent, config_path))
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ── 技能 ────────────────────────────────────────────────────
    def skill_read(self, agent: str, name: str) -> dict[str, Any]:
        return skills_adapter.read_skill(agent, name, home=self.home)

    def skill_save(self, agent: str, name: str, content: str, original_name: str = "") -> dict[str, Any]:
        return skills_adapter.save_skill(agent, name, content, original_name=original_name, home=self.home,
                                         backup_dir=self.backup_dir)

    def skill_delete(self, agent: str, name: str) -> dict[str, Any]:
        return skills_adapter.delete_skill(agent, name, home=self.home, backup_dir=self.backup_dir)

    def skill_copy(self, agent: str, name: str, targets: list[str]) -> dict[str, Any]:
        return skills_adapter.copy_skill(agent, name, targets, home=self.home)

    # ── 插件 ────────────────────────────────────────────────────
    def plugin_set_enabled(self, agent: str, name: str, enabled: bool) -> dict[str, Any]:
        return plugins_adapter.set_enabled(agent, name, enabled, home=self.home, backup_dir=self.backup_dir)

    def plugin_uninstall(self, agent: str, name: str) -> dict[str, Any]:
        return plugins_adapter.uninstall(agent, name, home=self.home, backup_dir=self.backup_dir)

    def plugin_install_local(self, agent: str, src_dir: str) -> dict[str, Any]:
        return plugins_adapter.install_local(agent, src_dir, home=self.home, backup_dir=self.backup_dir)
