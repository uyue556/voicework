"""技能（Skill）扫描与 CRUD：按 Agent 维护用户级技能根目录，读写 `<root>/<name>/SKILL.md`。"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Any

import yaml

from .base import KIND_SKILL, AssetItem, safe_rel_name

HOME = Path(os.path.expanduser("~"))


def _appdata(home: Path) -> Path:
    env = os.environ.get("APPDATA")
    return Path(env) if env and home == HOME else home / "AppData" / "Roaming"


def skill_roots(agent: str, home: Path | None = None) -> list[Path]:
    h = Path(home) if home is not None else HOME
    table: dict[str, list[Path]] = {
        "claude": [h / ".claude" / "skills"],
        "codex": [h / ".codex" / "skills"],
        "opencode": [h / ".config" / "opencode" / "skill", h / ".config" / "opencode" / "skills"],
        "cursor": [h / ".cursor" / "skills"],
        "gemini": [h / ".gemini" / "skills"],
        "agy": [h / ".gemini" / "skills"],
        "workbuddy": [h / ".workbuddy" / "skills"],
        "kimi": [h / ".kimi-code" / "skills", h / ".kimi" / "skills"],
        "codebuddy": [h / ".codebuddy" / "skills"],
        "qwen": [h / ".qwen" / "skills"],
        "qoder": [h / ".qoder" / "skills", h / ".qoder-cn" / "skills"],
        "iflow": [h / ".iflow" / "skills"],
        "hermes": [h / ".hermes" / "skills"],
        "pi": [h / ".pi" / "agent" / "skills"],
        "omp": [h / ".omp" / "agent" / "skills"],
        "mcode": [h / ".minimax" / "skills"],
        "dsh": [h / ".dsh" / "skills"],
        "zcode": [h / ".zcode" / "skills"],
        "trae": [_appdata(h) / "trae_cli" / "skills"],
        "copilot": [h / ".copilot" / "skills"],
        "claude_desktop": [h / ".claude" / "skills"],
    }
    return table.get(agent, [])


_AGENTS = ("claude", "codex", "opencode", "cursor", "gemini", "workbuddy", "kimi", "codebuddy", "qwen", "qoder",
           "iflow", "hermes", "pi", "omp", "mcode", "dsh", "zcode", "trae", "copilot")
_LABELS = {"claude": "Claude Code", "codex": "Codex", "opencode": "opencode", "cursor": "Cursor", "gemini": "Gemini CLI",
           "workbuddy": "WorkBuddy", "kimi": "Kimi Code", "codebuddy": "CodeBuddy", "qwen": "Qwen Code",
           "qoder": "Qoder", "iflow": "iFlow", "hermes": "Hermes", "pi": "Pi", "omp": "Oh My Pi",
           "mcode": "MiniMax Code", "dsh": "DeepSeek Harness", "zcode": "ZCode", "trae": "TRAE CLI",
           "copilot": "GitHub Copilot"}


def skill_agents() -> list[tuple[str, str]]:
    return [(a, _LABELS.get(a, a)) for a in _AGENTS]


def parse_skill_md(text: str, fallback_name: str = "") -> dict[str, str]:
    name, desc = "", ""
    raw = text or ""
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            try:
                meta = yaml.safe_load(parts[1]) or {}
                if isinstance(meta, dict):
                    name = str(meta.get("name") or "")
                    desc = str(meta.get("description") or "")
            except Exception:  # noqa: BLE001
                pass
    if not desc:
        for line in raw.splitlines():
            s = line.strip()
            if s and not s.startswith(("#", "---", "name:", "description:")):
                desc = s[:160]
                break
    return {"name": name or fallback_name, "description": desc}


def _iter_skill_dirs(roots: list[Path]):
    for root in roots:
        if not root.is_dir():
            continue
        try:
            children = sorted(root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for d in children:
            if d.name.startswith(".") or not d.is_dir():
                continue
            md = d / "SKILL.md"
            if md.is_file():
                yield root, d, md


def list_skills(agent: str, home: Path | None = None) -> dict[str, Any]:
    roots = skill_roots(agent, home)
    items: list[AssetItem] = []
    for root, d, md in _iter_skill_dirs(roots):
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
            meta = parse_skill_md(text, d.name)
            st = md.stat()
            items.append(AssetItem(
                agent, KIND_SKILL, d.name, description=meta["description"], scope="用户", path=str(md),
                enabled=True, readonly=False,
                meta={"dir": str(d), "root": str(root), "size": st.st_size, "mtime": st.st_mtime,
                      "display_name": meta["name"]},
            ))
        except Exception:  # noqa: BLE001
            continue
    items.sort(key=lambda x: x.name.lower())
    return {"ok": True, "items": items, "roots": [str(r) for r in roots], "error": ""}


def _find_skill(agent: str, name: str, home: Path | None = None) -> tuple[Path, Path, Path] | None:
    safe = safe_rel_name(name)
    for root, d, md in _iter_skill_dirs(skill_roots(agent, home)):
        if d.name == safe:
            return root, d, md
    return None


def read_skill(agent: str, name: str, home: Path | None = None) -> dict[str, Any]:
    try:
        found = _find_skill(agent, name, home)
    except ValueError as e:
        return {"ok": False, "error": str(e), "content": ""}
    if found is None:
        return {"ok": False, "error": f"未找到技能：{name}", "content": ""}
    md = found[2]
    return {"ok": True, "content": md.read_text(encoding="utf-8", errors="replace"), "path": str(md)}


def _backup_file(md: Path, backup_dir: str | os.PathLike | None) -> str:
    if not md.is_file():
        return ""
    bdir = Path(backup_dir) if backup_dir else Path(os.path.expanduser("~")) / ".voicework_backups"
    bdir.mkdir(parents=True, exist_ok=True)
    bp = bdir / f"skill_{md.parent.name}_{time.strftime('%Y%m%d-%H%M%S')}.md"
    shutil.copy2(md, bp)
    return str(bp)


def save_skill(agent: str, name: str, content: str, original_name: str = "",
               home: Path | None = None, backup_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    try:
        new_name = safe_rel_name(name)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    roots = skill_roots(agent, home)
    if not roots:
        return {"ok": False, "error": "该 Agent 暂无已知技能目录"}
    try:
        if original_name and original_name != new_name:
            found = _find_skill(agent, original_name, home)
            if found is not None:
                _, old_dir, old_md = found
                backup = _backup_file(old_md, backup_dir)
                new_dir = old_dir.parent / new_name
                if new_dir.exists():
                    return {"ok": False, "error": f"已存在同名技能：{new_name}"}
                old_dir.rename(new_dir)
                (new_dir / "SKILL.md").write_text(content or "", encoding="utf-8")
                return {"ok": True, "backup": backup, "path": str(new_dir / "SKILL.md")}
        found = _find_skill(agent, new_name, home)
        if found is not None:
            md = found[2]
            backup = _backup_file(md, backup_dir)
            md.write_text(content or "", encoding="utf-8")
            return {"ok": True, "backup": backup, "path": str(md)}
        root = next((r for r in roots if r.is_dir()), roots[0])
        root.mkdir(parents=True, exist_ok=True)
        d = root / new_name
        d.mkdir(parents=True, exist_ok=True)
        md = d / "SKILL.md"
        md.write_text(content or "", encoding="utf-8")
        return {"ok": True, "backup": "", "path": str(md)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def delete_skill(agent: str, name: str, home: Path | None = None,
                 backup_dir: str | os.PathLike | None = None) -> dict[str, Any]:
    try:
        found = _find_skill(agent, name, home)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if found is None:
        return {"ok": False, "error": f"未找到技能：{name}"}
    _, d, md = found
    try:
        backup = _backup_file(md, backup_dir)
        shutil.rmtree(d)
        return {"ok": True, "backup": backup}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def copy_skill(agent: str, name: str, targets: list[str], home: Path | None = None) -> dict[str, Any]:
    """把技能目录复制安装到其他 Agent 的技能根目录。"""
    try:
        found = _find_skill(agent, name, home)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if found is None:
        return {"ok": False, "error": f"未找到技能：{name}"}
    _, src_dir, _ = found
    safe = safe_rel_name(name)
    done: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []
    for t in targets:
        roots = skill_roots(t, home)
        if not roots:
            errors.append(f"{t}: 暂无已知技能目录")
            continue
        if t == agent:
            skipped.append(f"{t}: 同源")
            continue
        dst_root = roots[0]
        dst = dst_root / safe
        try:
            if dst.exists():
                skipped.append(f"{t}: 已存在")
                continue
            dst_root.mkdir(parents=True, exist_ok=True)
            shutil.copytree(src_dir, dst)
            done.append(t)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{t}: {e}")
    return {"ok": bool(done) or not errors, "copied": done, "skipped": skipped, "errors": errors}
