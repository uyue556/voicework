"""Agent 资产（MCP / 技能 / 插件）管理适配层：统一数据结构与基础类型。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

KIND_MCP = "mcp"
KIND_SKILL = "skill"
KIND_PLUGIN = "plugin"
KINDS = (KIND_MCP, KIND_SKILL, KIND_PLUGIN)


@dataclass
class AssetItem:
    agent: str
    kind: str
    name: str
    description: str = ""
    scope: str = "用户"
    path: str = ""
    enabled: bool = True
    readonly: bool = True
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent, "kind": self.kind, "name": self.name, "description": self.description,
            "scope": self.scope, "path": self.path, "enabled": bool(self.enabled),
            "readonly": bool(self.readonly), "meta": dict(self.meta or {}),
        }


def safe_rel_name(name: str) -> str:
    """校验单个资产名：不允许路径分隔符 / .. / 控制字符；返回去空白后的名字。"""
    n = (name or "").strip()
    if not n or n in (".", "..") or any(c in n for c in '/\\:*?"<>|') or any(ord(c) < 32 for c in n):
        raise ValueError("名称包含非法字符")
    if len(n) > 80:
        raise ValueError("名称过长")
    return n
