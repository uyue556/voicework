# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 配置：**onedir** 版（推荐）。

为什么不 onefile：onefile 每次启动都要把几十 MB 解到 %TEMP%\_MEIxxxxx，
若 %TEMP% 写权限被限制或被杀软拦截，就会报 "Could not create temporary directory!"。
onedir 把依赖放进程序目录本身，双击即启动，不依赖临时目录。

构建：
    cd voicework
    .venv/Scripts/pyinstaller --clean --noconfirm packaging/voicework.spec
产物：
    dist/voicework/voicework.exe  (+ _internal/ 依赖目录，一起发)
"""
import os
from pathlib import Path

ROOT = Path(SPECPATH).parent  # noqa: F821
ASSETS = ROOT / "assets"
CONFIG = ROOT / "config"
VENDOR = ROOT / "vendor"

a = Analysis(
    [str(ROOT / "packaging" / "entry_exe.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[
        (str(CONFIG / "settings.yaml"), "config"),
        (str(CONFIG / "settings.default.yaml"), "config"),
        (str(ASSETS / "icon.ico"), "assets"),
        (str(ASSETS / "icon.png"), "assets"),
        (str(ROOT / ".env.example"), "."),
        # 电脑操控 sidecar（dsh-skydive 引擎，MIT）：宿主脚本 + 引擎 JS + C# 原生桥源码
        (str(VENDOR / "skydive_host.mjs"), "skydive"),
        (str(VENDOR / "dsh-skydive" / "package.json"), "skydive/dsh-skydive"),
        (str(VENDOR / "dsh-skydive" / "LICENSE"), "skydive/dsh-skydive"),
        (str(VENDOR / "dsh-skydive" / "lib"), "skydive/dsh-skydive/lib"),
        (str(VENDOR / "dsh-skydive" / "native" / "SkydiveNative.cs"), "skydive/dsh-skydive/native"),
    ],
    hiddenimports=[
        "voicework.ui.app",
        "voicework.ui.hud",
        "voicework.ui.tray",
        "voicework.ui.main_window",
        "voicework.ui.settings_io",
        "voicework.ui.dialogs",
        "voicework.agent.runtime",
        "voicework.asr.volcano",
        "voicework.tts.mimo",
        "voicework.brain.llm",
        "voicework.audio.mic",
        "voicework.audio.player",
        "voicework.opencode.client",
        "voicework.opencode.intent",
        "voicework.opencode.runner",
        "voicework.opencode.session",
        "voicework.agents.registry",
        "voicework.agents.ccswitch",
        "voicework.agents.config_io",
        "voicework.agents.mcp_install",
        "voicework.workbench.store",
        "voicework.workbench.orchestrator",
        "voicework.workbench.review",
        "voicework.workbench.model_catalog",
        "voicework.workbench.opencode_sync",
        "voicework.computer",
        "voicework.computer.sidecar",
        "voicework.proc",
        "voicework.workbench.git_ops",
        "voicework.workbench.backends",
        "voicework.workbench.backends.opencode_backend",
        "voicework.workbench.backends.cli_backend",
        "voicework.workbench.backends.cli_profiles",
        "voicework.ui.workbench_page",
        "voicework.ui.workbench_bridge",
        "voicework.ui.diff_view",
        "voicework.mcp_server",
        "voicework.history",
        "aiohttp",
        "soundfile",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "scipy",
        "sklearn",
        "pandas",
        "pytest",
        "IPython",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtQuick3D",
        "PySide6.QtQuick",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DLogic",
        "PySide6.Qt3DExtras",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtVirtualKeyboard",
        "PySide6.QtDesigner",
        "PySide6.QtHelp",
        "PySide6.QtBluetooth",
        "PySide6.QtNfc",
        "PySide6.QtSerialPort",
        "PySide6.QtPositioning",
        "PySide6.QtLocation",
        "PySide6.QtSensors",
        "PySide6.QtTest",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,   # ★ 依赖不进 exe，进 COLLECT 目录
    name="voicework",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ASSETS / "icon.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="voicework",
)
