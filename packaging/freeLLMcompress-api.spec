# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the freeLLMcompress OpenAI-compatible API share TUI."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent.parent  # noqa: F821 (PyInstaller injects SPECPATH)

a = Analysis(
    [str(ROOT / "scripts" / "api_share_tui.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[(str(ROOT / "gateway" / "sse_gateway.py"), "gateway")],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="freeLLMcompress-api",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
