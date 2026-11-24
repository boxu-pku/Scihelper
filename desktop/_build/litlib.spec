# -*- mode: python ; coding: utf-8 -*-
# litlib.spec — 文献库桌面版打包（P4）
#   pyinstaller --noconfirm litlib.spec   （在 desktop/ 下运行；spec 位于 _build/，路径已按 desktop 根解析）
import os
from PyInstaller.utils.hooks import collect_submodules, copy_metadata, collect_data_files

block_cipher = None
DESKTOP = os.path.abspath(os.path.join(SPECPATH, ".."))

# agents 在 import 时会用 importlib.metadata 校验依赖版本（实测 2026-11-24：
# 打包版缺 mcp 的 dist-info → PackageNotFoundError，SDK 整个导入失败）。
# 这些包的元数据必须随包发布，否则「打包版一用 AI 就报依赖缺失」。
_META = []
for _pkg in ("mcp", "openai-agents", "openai", "pydantic", "pydantic-core",
             "griffe", "httpx", "anyio", "sniffio", "tqdm", "requests", "websockets"):
    try:
        _META += copy_metadata(_pkg)
    except Exception:
        pass

# agents 的运行时提示词是 .md 数据文件（sandbox/memory/prompts/*.md），
# collect_submodules 只收 .py —— 实测 2026-11-24：缺这些文件同样导致导入失败。
_DATA_FILES = []
for _pkg in ("agents", "openai"):
    try:
        _DATA_FILES += collect_data_files(_pkg)
    except Exception:
        pass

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
    ] + _META + _DATA_FILES,
    hiddenimports=collect_submodules("backend") + [
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
        "fitz",
        # AI 助手 agent harness（2026-11-24）：agents 由 openai 客户端与 Pydantic 动态导入，
        # 静态分析抓不全；显式收集子模块，避免「打包版一用 AI 就 ImportError」
        *collect_submodules("agents"),
        *collect_submodules("openai"),
        *collect_submodules("griffe"),
        "pydantic",
        "pydantic_core",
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
