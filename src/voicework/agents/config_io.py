"""各 agent 原生配置文件的读写工具：JSON / YAML 读写 + 写入前备份 + 原子落盘。

安全约定：
  - 写入前先把原文件复制到 data/server_backups/<name>.<时间戳>.bak（目录可配）；
  - 先写临时文件再 os.replace，避免写一半损坏原文件；
  - 写完全量 JSON / YAML 校验可解析，失败则回滚（用备份还原）。
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

import yaml


def backup_file(path: str | os.PathLike, backup_dir: str | os.PathLike) -> str:
    """把 path 复制到 backup_dir 下带时间戳的 .bak；返回备份路径（文件不存在返回空串）。"""
    src = Path(path)
    if not src.exists():
        return ""
    bdir = Path(backup_dir)
    bdir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    dst = bdir / f"{src.name}.{ts}.bak"
    shutil.copy2(src, dst)
    return str(dst)


def read_json(path: str | os.PathLike) -> dict[str, Any]:
    """读 JSON；不存在/空返回 {}；解析失败抛 ValueError。"""
    p = Path(path)
    if not p.exists():
        return {}
    text = p.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"{p.name} 不是合法 JSON: {e}") from e
    return data if isinstance(data, dict) else {}


def write_json(path: str | os.PathLike, data: dict[str, Any], *, indent: int = 2, backup_dir: str | os.PathLike | None = None) -> str:
    """写 JSON（原子落盘）；backup_dir 非空时先备份原文件。返回备份路径。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    backup = backup_file(p, backup_dir) if backup_dir is not None else ""
    tmp = p.with_name(p.name + ".tmp-voicework")
    text = json.dumps(data, ensure_ascii=False, indent=indent) + "\n"
    tmp.write_text(text, encoding="utf-8")
    # 校验
    try:
        json.loads(tmp.read_text(encoding="utf-8"))
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, p)
    return backup


def read_yaml(path: str | os.PathLike) -> dict[str, Any]:
    """读 YAML；不存在/空返回 {}；解析失败抛 ValueError；非 dict 顶层返回 {}。"""
    p = Path(path)
    if not p.exists():
        return {}
    text = p.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    try:
        data = yaml.safe_load(text)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"{p.name} 不是合法 YAML: {e}") from e
    return data if isinstance(data, dict) else {}


def write_yaml(path: str | os.PathLike, data: dict[str, Any], *, backup_dir: str | os.PathLike | None = None) -> str:
    """写 YAML（原子落盘）；backup_dir 非空时先备份原文件。返回备份路径。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    backup = backup_file(p, backup_dir) if backup_dir is not None else ""
    tmp = p.with_name(p.name + ".tmp-voicework")
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False)
    tmp.write_text(text, encoding="utf-8")
    # 校验
    try:
        yaml.safe_load(tmp.read_text(encoding="utf-8"))
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, p)
    return backup
