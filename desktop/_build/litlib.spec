# -*- mode: python ; coding: utf-8 -*-
# litlib.spec — 文献库桌面版打包（P4）
#   pyinstaller --noconfirm litlib.spec   （在 desktop/ 下运行；spec 位于 _build/，路径已按 desktop 根解析）
import os
from PyInstaller.utils.hooks import collect_submodules

block_cipher = None
DESKTOP = os.path.abspath(os.path.join(SPECPATH, ".."))

a = Analysis(
    [os.path.join(DESKTOP, "launcher.py")],
    pathex=[DESKTOP],
    binaries=[],
    datas=[
        (os.path.join(DESKTOP, "frontend_dist"), "frontend_dist"),
        (os.path.join(DESKTOP, "manual"), "manual"),
        (os.path.join(DESKTOP, "config.toml"), "."),
        (os.path.join(DESKTOP, "_build", "app.ico"), "_build"),
        (os.path.join(DESKTOP, "_build", "app-256.png"), "_build"),
    ],
    hiddenimports=collect_submodules("backend") + [
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
        "fitz",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="文献库",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=os.path.join(DESKTOP, "_build", "app.ico"),
)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="文献库")
