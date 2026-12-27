"""插件（Plugin / Extension）盘点与有限管理。

能力按「确知其配置格式」开放：
  - opencode：`opencode.json` 的 `plugins` 数组（字符串或 {package, options.enabled}）→ 可启用/停用/卸载/安装本地插件，
    另扫描 `~/.config/opencode/plugin/*` 目录文件（只读）。
  - Claude Code / WorkBuddy：读取 `plugins/installed_plugins.json`（v2: {plugins: {name@marketplace: [ {installPath, version} ]}}）
    → 只读清单，可打开安装目录。
  - Gemini CLI：`~/.gemini/extensions/<name>/gemini-extension.json` → 只读。
  - DeepSeek Harness（dsh）：`~/.dsh/profiles/<profile>/package.json` 的 `dependencies` 即该 profile 安装的插件包
    （由 `dsh plugin --profile <name> add/remove` 通过 pnpm 维护）→ 只读清单，版本/描述取自 node_modules 内 package.json。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from ..config_io import read_json, write_json
from .base import KIND_PLUGIN, AssetItem

HOME = Path(os.path.expanduser("~"))


def _opencode_cfg(home: Path) -> Path:
    return home / ".config" / "opencode" / "opencode.json"


def _pkg_name(raw: Any) -> str:
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, dict):
        return str(raw.get("package") or raw.get("name") or "").strip()
    return ""


def _pkg_enabled(raw: Any) -> bool:
    if isinstance(raw, dict):
        opts = raw.get("options")
        if isinstance(opts, dict):
            return bool(opts.get("enabled", True))
        return bool(raw.get("enabled", True))
    return True


def _short_name(pkg: str) -> str:
    base = pkg.replace("\\", "/").rstrip("/").split("/")[-1]
    if "@" in base and not base.startswith("@"):
        base = base.split("@")[0]
    return base or pkg


def _read_json_safe(p: Path) -> dict:
    try:
        d = read_json(p) if p.exists() else {}
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _manifest_meta(install_path: str) -> tuple[str, str]:
    """从安装目录的 package.json / plugin.json 读取描述与版本（尽力而为）。"""
    p = Path(install_path)
    for rel in ("package.json", ".claude-plugin/plugin.json", "plugin.json", ".workbuddy-plugin/plugin.json"):
        f = p / rel
        if f.is_file():
            try:
                d = json.loads(f.read_text(encoding="utf-8", errors="replace"))
                if isinstance(d, dict):
                    return str(d.get("description") or "")[:200], str(d.get("version") or "")
            except Exception:  # noqa: BLE001
                pass
    return "", ""


def list_plugins(agent: str, home: Path | None = None) -> dict[str, Any]:
    h = Path(home) if home is not None else HOME
    items: list[AssetItem] = []
    roots: list[str] = []
    if agent == "opencode":
        cfg = _opencode_cfg(h)
        roots.append(str(cfg.parent / "plugin"))
        data = _read_json_safe(cfg)
        arr = data.get("plugins")
        if isinstance(arr, list):
            for i, raw in enumerate(arr):
                pkg = _pkg_name(raw)
                if not pkg:
                    continue
                items.append(AssetItem(
                    agent, KIND_PLUGIN, _short_name(pkg), description=pkg, scope="用户", path=str(cfg),
                    enabled=_pkg_enabled(raw), readonly=False,
                    meta={"source": "opencode_config", "index": i, "package": pkg, "raw": raw, "toggle": True,
                          "uninstall": True},
                ))
        pdir = cfg.parent / "plugin"
        if pdir.is_dir():
            for f in sorted(pdir.iterdir()):
                if f.is_file() and f.suffix.lower() in (".js", ".mjs", ".cjs", ".ts"):
                    items.append(AssetItem(
                        agent, KIND_PLUGIN, f.stem, description=f"本地插件文件 · {f.name}", scope="本地",
                        path=str(f), enabled=False, readonly=True,
                        meta={"source": "dir", "toggle": False, "uninstall": False},
                    ))
    elif agent in ("claude", "workbuddy"):
        base = h / ".claude" / "plugins" if agent == "claude" else h / ".workbuddy" / "plugins"
        roots.append(str(base))
        manifest = base / "installed_plugins.json"
        data = _read_json_safe(manifest) if manifest.exists() else {}
        plugins = data.get("plugins") if isinstance(data, dict) else None
        if isinstance(plugins, dict):
            for key, entries in plugins.items():
                first = entries[0] if isinstance(entries, list) and entries else (entries if isinstance(entries, dict) else {})
                install = str(first.get("installPath") or "") if isinstance(first, dict) else ""
                version = str(first.get("version") or "") if isinstance(first, dict) else ""
                desc, mver = _manifest_meta(install) if install else ("", "")
                name = str(key).split("@")[0]
                items.append(AssetItem(
                    agent, KIND_PLUGIN, name, description=desc or str(key), scope="用户",
                    path=install or str(manifest), enabled=True, readonly=True,
                    meta={"source": "installed_plugins", "version": version or mver, "marketplace": str(key).split("@")[-1] if "@" in str(key) else "", "toggle": False, "uninstall": False},
                ))
    elif agent == "dsh":
        profiles_dir = h / ".dsh" / "profiles"
        roots.append(str(profiles_dir))
        if profiles_dir.is_dir():
            for prof in sorted(profiles_dir.iterdir(), key=lambda p: p.name.lower()):
                if not prof.is_dir() or prof.name == "node_modules":
                    continue
                pkg_file = prof / "package.json"
                if not pkg_file.is_file():
                    continue
                pdata = _read_json_safe(pkg_file)
                deps = pdata.get("dependencies") if isinstance(pdata, dict) else None
                if not isinstance(deps, dict) or not deps:
                    continue
                for pkg, spec in deps.items():
                    pkg = str(pkg)
                    inst = prof / "node_modules" / Path(*pkg.split("/"))
                    desc, iver = (_manifest_meta(str(inst)) if inst.is_dir() else ("", ""))
                    version = iver or str(spec)
                    items.append(AssetItem(
                        agent, KIND_PLUGIN, _short_name(pkg), description=desc or pkg, scope=prof.name,
                        path=str(inst if inst.is_dir() else prof), enabled=True, readonly=True,
                        meta={"source": "dsh_profile", "package": pkg, "profile": prof.name,
                              "version": version, "spec": str(spec), "toggle": False, "uninstall": False},
                    ))
    elif agent == "gemini":
        base = h / ".gemini" / "extensions"
        roots.append(str(base))
        if base.is_dir():
            for d in sorted(base.iterdir()):
                mf = d / "gemini-extension.json"
                if not d.is_dir() or not mf.is_file():
                    continue
                meta = _read_json_safe(mf)
                items.append(AssetItem(
                    agent, KIND_PLUGIN, str(meta.get("name") or d.name),
                    description=str(meta.get("description") or ""), scope="用户", path=str(d), enabled=True,
                    readonly=True, meta={"source": "gemini_extension", "version": str(meta.get("version") or ""),
                                          "toggle": False, "uninstall": False},
                ))
    items.sort(key=lambda x: x.name.lower())
    return {"ok": True, "items": items, "roots": roots, "error": ""}


def set_enabled(agent: str, name: str, enabled: bool, home: Path | None = None,
                backup_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    if agent != "opencode":
        return {"ok": False, "error": "该 Agent 的插件由自身管理，仅支持只读浏览"}
    h = Path(home) if home is not None else HOME
    cfg = _opencode_cfg(h)
    try:
        data = _read_json_safe(cfg)
        arr = data.get("plugins")
        if not isinstance(arr, list):
            return {"ok": False, "error": "opencode 配置中没有 plugins 数组"}
        for i, raw in enumerate(arr):
            pkg = _pkg_name(raw)
            if _short_name(pkg) == name or pkg == name:
                if isinstance(raw, dict):
                    opts = raw.get("options") if isinstance(raw.get("options"), dict) else {}
                    opts["enabled"] = bool(enabled)
                    raw["options"] = opts
                else:
                    arr[i] = {"package": raw, "options": {"enabled": bool(enabled)}}
                backup = write_json(cfg, data, backup_dir=backup_dir)
                return {"ok": True, "backup": backup}
        return {"ok": False, "error": f"未找到插件：{name}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def uninstall(agent: str, name: str, home: Path | None = None,
              backup_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    if agent != "opencode":
        return {"ok": False, "error": "该 Agent 的插件由自身管理，仅支持只读浏览"}
    h = Path(home) if home is not None else HOME
    cfg = _opencode_cfg(h)
    try:
        data = _read_json_safe(cfg)
        arr = data.get("plugins")
        if not isinstance(arr, list):
            return {"ok": False, "error": "opencode 配置中没有 plugins 数组"}
        kept = [raw for raw in arr if not (_short_name(_pkg_name(raw)) == name or _pkg_name(raw) == name)]
        if len(kept) == len(arr):
            return {"ok": False, "error": f"未找到插件：{name}"}
        data["plugins"] = kept
        backup = write_json(cfg, data, backup_dir=backup_dir)
        return {"ok": True, "backup": backup}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def install_local(agent: str, src_dir: str, home: Path | None = None,
                  backup_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    """安装本地插件目录（目前仅 opencode：以 file:// 包引用写入 plugins 数组）。"""
    if agent != "opencode":
        return {"ok": False, "error": "当前仅支持为 opencode 安装本地插件（写入 file:// 包引用）"}
    p = Path(src_dir).expanduser()
    if not p.is_dir():
        return {"ok": False, "error": "插件目录不存在"}
    h = Path(home) if home is not None else HOME
    cfg = _opencode_cfg(h)
    try:
        data = _read_json_safe(cfg)
        arr = data.get("plugins") if isinstance(data.get("plugins"), list) else []
        pkg = "file:///" + p.resolve().as_posix().lstrip("/")
        if any(_pkg_name(raw) == pkg for raw in arr):
            return {"ok": False, "error": "该插件已安装"}
        arr.append({"package": pkg, "options": {"enabled": True}})
        data["plugins"] = arr
        backup = write_json(cfg, data, backup_dir=backup_dir)
        return {"ok": True, "backup": backup, "package": pkg}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
