"""对话可选的 Agent 工具清单与可用性判断。

- 对话里能「无人值守执行」的 Agent：opencode（内置 HTTP/SSE 通道）以及配置了无头 CLI 模板的
  Agent（内置 claude / codex，或在 ``workbench.cli_profiles`` 自定义的模板）；
- 本机已安装但只有终端交互模式的 Agent（registry 探测到、无无头模板）仅展示为置灰项并说明原因；
- 纯只读：不写配置、不启动任何 Agent。
"""
from __future__ import annotations

import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..agents import registry
from ..workbench.backends.cli_profiles import builtin_profile_keys, resolve_profile


@dataclass
class ChatAgentOption:
    key: str
    label: str
    kind: str = "cli"          # opencode | cli
    executable: bool = False   # 本会话能否选它执行（需已安装且有无头模板）
    status: str = "ready"      # ready | missing | terminal_only
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _which(command: str) -> str:
    cmd = str(command or "").strip()
    if not cmd:
        return ""
    if Path(cmd).is_file():
        return cmd
    return shutil.which(cmd) or shutil.which(cmd + ".exe") or shutil.which(cmd + ".cmd") or ""


def agent_display_name(key: str, settings: Any = None) -> str:
    """Agent key → 界面显示名（opencode 固定小写，其余优先用 CLI 模板 / registry 的展示名）。"""
    k = str(key or "").strip() or "opencode"
    if k == "opencode":
        return "opencode"
    try:
        prof = resolve_profile(k, settings)
        if prof.display:
            return str(prof.display)
    except Exception:  # noqa: BLE001
        pass
    try:
        return registry.detect_one(k).name or k
    except Exception:  # noqa: BLE001
        return k


def agent_executable(key: str, settings: Any = None, *, which=_which) -> bool:
    """轻量判断某个 Agent 能否在对话里被无人值守执行（不跑全量探测）。"""
    k = str(key or "").strip() or "opencode"
    if k == "opencode":
        return True
    try:
        prof = resolve_profile(k, settings)
    except Exception:  # noqa: BLE001
        return False
    if prof.terminal_only or not prof.args_template:
        return False
    return bool(which(prof.command))


def _custom_profile_keys(settings: Any) -> list[str]:
    try:
        wb = (settings.get("workbench") or {}) if settings is not None else {}
        custom = wb.get("cli_profiles") or {}
        return [str(k) for k in custom.keys()] if isinstance(custom, dict) else []
    except Exception:  # noqa: BLE001
        return []


def _make_option(key: str, settings: Any, detected: dict[str, registry.AgentInfo],
                 which=_which) -> ChatAgentOption:
    info = detected.get(key)
    if key == "opencode":
        ok = bool((info and info.installed) or which("opencode"))
        detail = "内置通道" if ok else "内置通道 · 未检测到 opencode 命令"
        return ChatAgentOption("opencode", "opencode", "opencode", True, "ready", detail)
    try:
        prof = resolve_profile(key, settings)
    except Exception:  # noqa: BLE001
        label = (info.name if info and info.name else key)
        return ChatAgentOption(key, label, "cli", False, "missing", "未安装")
    label = prof.display or (info.name if info and info.name else key)
    installed = bool((info and info.installed) or _which(prof.command))
    if prof.terminal_only or not prof.args_template:
        if installed:
            return ChatAgentOption(key, label, "cli", False, "terminal_only", "仅终端交互 · 未配置无头模板")
        return ChatAgentOption(key, label, "cli", False, "missing", "未安装")
    if not which(prof.command):
        return ChatAgentOption(key, label, "cli", False, "missing", "未安装")
    return ChatAgentOption(key, label, "cli", True, "ready", "CLI 无头模板")


def list_chat_agents(settings: Any = None, *, detected: list[registry.AgentInfo] | None = None,
                     which=_which) -> list[ChatAgentOption]:
    """返回对话 Agent 菜单候选项（固定顺序：opencode → 可配置模板的 → 仅终端交互的）。

    只列：opencode、内置/自定义无头模板的 Agent、以及本机已安装但无模板的 Agent；
    未安装且无内置模板的其它探测项不列出，避免菜单过长。
    """
    if detected is None:
        try:
            detected = registry.detect_agents()
        except Exception:  # noqa: BLE001
            detected = []
    det = {a.key: a for a in detected}
    options: list[ChatAgentOption] = [_make_option("opencode", settings, det, which)]
    seen = {"opencode"}
    # 1) 可执行 / 有模板的：内置 claude、codex + 自定义 cli_profiles
    template_keys = list(builtin_profile_keys()) + [k for k in _custom_profile_keys(settings)
                                                   if k not in builtin_profile_keys()]
    for key in template_keys:
        k = str(key or "").strip()
        if not k or k in seen:
            continue
        seen.add(k)
        opt = _make_option(k, settings, det, which)
        if opt.executable or opt.status == "missing":
            options.append(opt)
    # 2) 其余本机已安装但无无头模板的 → 置灰提示
    for info in detected:
        if info.key in seen or not info.installed:
            continue
        seen.add(info.key)
        options.append(_make_option(info.key, settings, det, which))
    return options
