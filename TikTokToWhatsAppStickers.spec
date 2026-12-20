# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building a single standalone TikTokToWhatsAppStickers.exe."""
from PyInstaller.utils.hooks import collect_all, collect_submodules

pw_datas, pw_binaries, pw_hidden = collect_all("playwright")
ff_datas, ff_binaries, ff_hidden = collect_all("imageio_ffmpeg")

datas = [
    ("frontend", "frontend"),
    *pw_datas,
    *ff_datas,
]

binaries = [
    *pw_binaries,
    *ff_binaries,
]

hiddenimports = [
    *pw_hidden,
    *ff_hidden,
    *collect_submodules("uvicorn"),
    *collect_submodules("anyio"),
    "multipart",
    "python_multipart",
    "httpx",
    "certifi",
]

a = Analysis(
    ["run.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "tkinter"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="TikTokToWhatsAppStickers",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)
