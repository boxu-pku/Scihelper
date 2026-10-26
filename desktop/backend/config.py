"""backend/config.py — 配置加载与库根探测（P0）。

库根 = 研究文献库（含 文献PDF/ 我的笔记/ 等主题文件夹的目录）。
默认从本文件位置向上探测（desktop/backend/ → 文献库浏览器/ → 研究文献库），
并以库根特征目录校验，探测失败回退 config.toml 显式配置。
"""
from __future__ import annotations

import sys
import tomllib
from pathlib import Path

DESKTOP_ROOT = Path(__file__).resolve().parents[1]        # desktop/
APP_ROOT = DESKTOP_ROOT.parent                            # 文献库浏览器/
DEFAULT_LIBRARY_ROOT = APP_ROOT.parent                    # 研究文献库/
LIBRARY_MARKERS = ("文献PDF", "我的笔记")                  # 库根特征（必须同时存在）

_config_cache: dict | None = None


def _load_toml() -> dict:
    global _config_cache
    if _config_cache is None:
        f = DESKTOP_ROOT / "config.toml"
        _config_cache = tomllib.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    return _config_cache


def library_root() -> Path:
    """库根目录。优先 config.toml 显式配置；否则多锚点向上探测 + 特征校验。

    锚点：desktop/ 源码位置（开发）与 sys.executable（PyInstaller 打包后
    exe 位于 .../desktop/dist/软件名/ 下，向上 3 级即库根）。
    """
    cfg = _load_toml().get("paths", {}).get("library_root", "")
    if cfg:
        return Path(cfg).resolve()
    anchors = [DEFAULT_LIBRARY_ROOT.parent, DEFAULT_LIBRARY_ROOT, *DEFAULT_LIBRARY_ROOT.parents[:3]]
    if getattr(sys, "frozen", False):
        anchors.insert(0, Path(sys.executable).resolve().parents[2])
    for root in anchors:
        if all((root / m).is_dir() for m in LIBRARY_MARKERS):
            return root
    raise RuntimeError(
        "库根探测失败：未找到特征目录 %s。请编辑软件目录下的 config.toml"
        "（便携版 app/config.toml；开发版 desktop/config.toml），在 [paths].library_root"
        " 填写库根绝对路径。" % (LIBRARY_MARKERS,)
    )


def app_root() -> Path:
    """文献库浏览器/ 目录（老版与共用数据 data/ 所在）。"""
    return APP_ROOT


def data_dir() -> Path:
    """共用数据目录（refs.json / userdata.json / 老版缓存）。"""
    return APP_ROOT / "data"


def desktop_data_dir() -> Path:
    """软件私有数据目录（SQLite 索引/日志，可整体删除重建）。"""
    rel = _load_toml().get("data", {}).get("desktop_dir", "")
    d = (library_root() / rel) if rel else (APP_ROOT / "data" / "desktop")
    d.mkdir(parents=True, exist_ok=True)
    return d


def server_cfg() -> dict:
    s = _load_toml().get("server", {})
    return {
        "host": s.get("host", "127.0.0.1"),
        "port": int(s.get("port", 8790)),
    }


def ui_cfg() -> dict:
    u = _load_toml().get("ui", {})
    return {
        "width": int(u.get("window_width", 1440)),
        "height": int(u.get("window_height", 900)),
        "min_width": int(u.get("window_min_width", 1100)),
        "min_height": int(u.get("window_min_height", 700)),
        "title": u.get("title", "文献库"),
    }


def frontend_dist() -> Path:
    return DESKTOP_ROOT / "frontend_dist"
