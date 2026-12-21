"""统一配置加载：.env（密钥） + config/settings.yaml（行为）。

路径在「源码运行」和「PyInstaller 打包」两种形态下都可用：
  源码： PROJECT_ROOT = voicework/      （pyproject.toml 所在目录）
  打包： BASE_DIR = sys._MEIPASS（临时解包目录）
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

FROZEN = getattr(sys, "frozen", False)

def _is_writable_dir(d: Path) -> bool:
    """真正试写一个探针文件（仅 mkdir 成功不代表可写，权限问题会让历史静默丢失）。"""
    probe = None
    try:
        d.mkdir(parents=True, exist_ok=True)
        # 固定文件名（不按 pid 区分）：即便极端情况下 unlink 失败，也不会每次启动都堆积一个探针文件
        probe = d / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        try:
            if probe is not None and probe.exists():
                probe.unlink()
        except Exception:
            pass
        return False


def _data_candidates() -> list[Path]:
    out: list[Path] = []
    if FROZEN:
        # 1) 标准用户目录（可写时最稳，重新打包/覆盖安装不丢）
        lap = os.environ.get("LOCALAPPDATA")
        if lap:
            out.append(Path(lap) / "voicework" / "data")
        apd = os.environ.get("APPDATA")
        if apd:
            out.append(Path(apd) / "voicework" / "data")
        # 2) 开发/便携部署：dist/voicework 上一级是含 pyproject.toml 的项目根
        proj_root = _exe_dir.parent.parent
        if (proj_root / "pyproject.toml").exists():
            out.append(proj_root / "data")
        # 3) 便携版：exe 同级 data
        out.append(_exe_dir / "data")
        # 4) 临时目录兜底
        out.append(Path(os.environ.get("TEMP", str(Path.home()))) / "voicework-data")
    else:
        out.append(BASE_DIR / "data")
        lap = os.environ.get("LOCALAPPDATA")
        if lap:
            out.append(Path(lap) / "voicework" / "data")
        out.append(Path(os.environ.get("TEMP", str(Path.home()))) / "voicework-data")
    return out


def _migrate_data(chosen: Path, candidates: list[Path]) -> None:
    """把旧位置数据（历史、会话、标记等）迁移到新选中的目录（不覆盖已有文件）。"""
    try:
        chosen_res = chosen.resolve()
    except Exception:
        chosen_res = chosen
    for src in candidates:
        try:
            if not src.is_dir() or src.resolve() == chosen_res:
                continue
            items = list(src.iterdir())
        except Exception:
            continue
        for item in items:
            if item.name.startswith(".write_probe"):
                continue
            dst = chosen / item.name
            if dst.exists():
                continue
            try:
                if item.is_dir():
                    shutil.copytree(item, dst)
                else:
                    shutil.copy2(item, dst)
            except Exception:
                pass


if FROZEN:
    # PyInstaller 打包后：资源目录是 _internal（onefile 时是 sys._MEIPASS）
    BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent / "_internal"))
    _exe_dir = Path(sys.executable).resolve().parent
    # APP_HOME 保留为 exe 目录（设置页读写 .env 用）
    APP_HOME = _exe_dir
else:
    BASE_DIR = Path(__file__).resolve().parents[2]
    APP_HOME = BASE_DIR

_candidates = _data_candidates()
DATA_DIR = next((d for d in _candidates if _is_writable_dir(d)), _candidates[-1])
try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
except Exception:
    pass
_migrate_data(DATA_DIR, _candidates)

CONFIG_DIR = BASE_DIR / "config"


def load_env(env_file: Path | None = None) -> None:
    """读取 .env：打包形态下优先 %LOCALAPPDATA%\\voicework\\.env；
    不存在时从模板 _env.example 拷一份（用户首次运行可自己填）。
    """
    if FROZEN:
        # 找 .env：exe 同目录 / 上级目录 / 源码项目根（dist/voicework 形态）/ %LOCALAPPDATA%\voicework
        exe_dir = Path(sys.executable).resolve().parent
        candidates = [
            env_file,
            exe_dir / ".env",
            exe_dir.parent / ".env",
        ]
        project_root = exe_dir.parent.parent
        if (project_root / "pyproject.toml").exists():
            candidates.append(project_root / ".env")
        candidates.append(Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "voicework" / ".env")
        target = next((p for p in candidates if p and p.exists()), None)
        if target is None:
            # 首次运行：在 exe 目录生成 .env 模板（若模板缺失则写空模板）
            target = exe_dir / ".env"
            tpl = BASE_DIR / ".env.example"
            if tpl.is_dir():
                inner = tpl / ".env.example"
                tpl = inner if inner.is_file() else None
            try:
                if tpl is not None and tpl.is_file():
                    shutil.copy(tpl, target)
                else:
                    target.write_text("# 请填入各模型 API Key\n", encoding="utf-8")
            except Exception:
                target = None
    else:
        target = env_file or (BASE_DIR / ".env")
    if load_dotenv is None or target is None:
        return
    if target.exists():
        load_dotenv(target, override=False)


def _expand(value: Any) -> Any:
    """把 ${ENV_VAR} 形式的字符串替换为环境变量值。"""
    if isinstance(value, str):
        if value.startswith("${") and value.endswith("}"):
            return os.environ.get(value[2:-1], "")
        return value
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


class Settings:
    def __init__(self, data: dict[str, Any]):
        self._data = _expand(data)

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    @property
    def data(self) -> dict[str, Any]:
        return self._data

    # --- 常用快捷属性 ---
    @property
    def asr(self) -> dict[str, Any]:
        return self._data.get("asr", {})

    @property
    def llm(self) -> dict[str, Any]:
        return self._data.get("llm", {})

    @property
    def vlm(self) -> dict[str, Any]:
        return self._data.get("vlm", {})

    @property
    def tts(self) -> dict[str, Any]:
        return self._data.get("tts", {})

    @property
    def capture(self) -> dict[str, Any]:
        return self._data.get("capture", {})


def load_settings(settings_file: Path | None = None) -> Settings:
    load_env()
    path = settings_file or (CONFIG_DIR / "settings.yaml")
    if not path.exists():
        return Settings({})
    with path.open("r", encoding="utf-8") as f:
        return Settings(yaml.safe_load(f) or {})
