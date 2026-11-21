# -*- mode: python ; coding: utf-8 -*-
# litlib-macos.spec — 科研通桌面版 macOS 打包（onedir → .app）
#   在 desktop/ 下：pyinstaller --noconfirm --clean _build/litlib-macos.spec
#   产物：dist/科研通.app（由构建脚本再打成 DMG）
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
        (os.path.join(DESKTOP, "_build", "app.icns"), "_build"),
        (os.path.join(DESKTOP, "_build", "app-256.png"), "_build"),
    ],
    hiddenimports=collect_submodules("backend") + [
        "webview.platforms.cocoa",
        "fitz",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=["webview.platforms.winforms", "webview.platforms.edgechromium", "winreg"],
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="科研通",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=os.path.join(DESKTOP, "_build", "app.icns"),
)
coll = COLLECT(
    exe, a.binaries, a.zipfiles, a.datas,
    strip=False, upx=False,
    name="科研通",
)

app = BUNDLE(
    coll,
    name="科研通.app",
    icon=os.path.join(DESKTOP, "_build", "app.icns"),
    bundle_identifier="com.rekang.litlib",
    info_plist={
        "CFBundleName": "科研通",
        "CFBundleDisplayName": "科研通",
        "CFBundleShortVersionString": "0.6.2",
        "CFBundleVersion": "0.6.2",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "11.0",
        "NSHumanReadableCopyright": "ReKang",
    },
)
