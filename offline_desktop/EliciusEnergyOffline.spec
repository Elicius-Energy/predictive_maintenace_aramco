# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for EliciusEnergyOffline.exe (Windows 10 / 11 x64).
Bundles:
  - desktop_main.py (native window launcher)
  - offline_desktop/backend/app -> app/
  - offline_desktop/backend/frontend_dist -> frontend_dist/
"""
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

SPEC_DIR = Path(SPECPATH).resolve()
BACKEND_DIR = SPEC_DIR / "backend"
FRONTEND_DIST_DIR = BACKEND_DIR / "frontend_dist"

hiddenimports = (
    collect_submodules("app")
    + collect_submodules("uvicorn")
    + collect_submodules("fastapi")
    + collect_submodules("starlette")
    + collect_submodules("sqlalchemy")
    + collect_submodules("serial")
    + collect_submodules("xlsxwriter")
    + collect_submodules("openpyxl")
    + collect_submodules("httpx")
    + collect_submodules("webview")
)

datas = [
    (str(BACKEND_DIR / "app"), "app"),
    (str(FRONTEND_DIST_DIR), "frontend_dist"),
] + collect_data_files("webview")

a = Analysis(
    [str(SPEC_DIR / "desktop_main.py")],
    pathex=[str(SPEC_DIR), str(BACKEND_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "openai",
        "faiss",
        "sentence_transformers",
        "torch",
        "transformers",
        "scipy",
        "sklearn",
        "matplotlib",
        "pandas",
        "paho",
        "pytest",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EliciusEnergyOffline",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="EliciusEnergyOffline",
)
