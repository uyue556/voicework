# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 閰嶇疆锛?*onedir** 鐗堬紙鎺ㄨ崘锛夈€?
涓轰粈涔堜笉 onefile锛歰nefile 姣忔鍚姩閮借鎶婂嚑鍗?MB 瑙ｅ埌 %TEMP%\_MEIxxxxx锛?鑻?%TEMP% 鍐欐潈闄愯闄愬埗鎴栬鏉€杞嫤鎴紝灏变細鎶?"Could not create temporary directory!"銆?onedir 鎶婁緷璧栨斁杩涚▼搴忕洰褰曟湰韬紝鍙屽嚮鍗冲惎鍔紝涓嶄緷璧栦复鏃剁洰褰曘€?
鏋勫缓锛?    cd voicework
    .venv/Scripts/pyinstaller --clean --noconfirm packaging/voicework.spec
浜х墿锛?    dist/voicework/voicework.exe  (+ _internal/ 渚濊禆鐩綍锛屼竴璧峰彂)
"""
import os
from pathlib import Path

ROOT = Path(SPECPATH).parent  # noqa: F821
ASSETS = ROOT / "assets"
CONFIG = ROOT / "config"

a = Analysis(
    [str(ROOT / "packaging" / "entry_exe.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[
        (str(CONFIG / "settings.yaml"), "config"),
        (str(CONFIG / "prompts"), "config/prompts"),
        (str(CONFIG / "skills"), "config/skills"),
        (str(ASSETS / "icon.ico"), "assets"),
        (str(ASSETS / "icon.png"), "assets"),
        (str(ROOT / ".env.example"), ".env.example"),
    ],
    hiddenimports=[
        "voicework.ui.app",
        "voicework.ui.hud",
        "voicework.ui.tray",
        "voicework.agent.runtime",
        "voicework.asr.volcano",
        "voicework.tts.mimo",
        "voicework.brain.llm",
        "voicework.audio.mic",
        "voicework.audio.player",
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
    exclude_binaries=True,   # 鈽?渚濊禆涓嶈繘 exe锛岃繘 COLLECT 鐩綍
    name="voicework_c",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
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
    name="voicework_c",
)
