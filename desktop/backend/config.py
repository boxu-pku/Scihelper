"""backend/config.py — 配置加载、库根探测与安装版路径。

程序资源可以是只读的；用户配置保存在 LOCALAPPDATA，文献与题录始终跟随所选库。
源码运行保持原有的多锚点自动探测，安装版首次启动由 launcher 写入库根配置。
"""
from __future__ import annotations

import json
import os
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlparse

_SOURCE_ROOT = Path(__file__).resolve().parents[1]        # desktop/
FROZEN = bool(getattr(sys, "frozen", False))
DESKTOP_ROOT = Path(getattr(sys, "_MEIPASS", "")) if FROZEN else _SOURCE_ROOT
DEFAULT_LIBRARY_ROOT = _SOURCE_ROOT.parent.parent         # 研究文献库/
LIBRARY_MARKERS = ("文献PDF", "我的笔记")                  # 库根特征（必须同时存在）

_config_cache: dict | None = None


def user_config_dir() -> Path:
    """每用户配置目录；环境变量仅供便携运行与隔离测试覆盖。"""
    override = os.environ.get("LITLIB_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "ReKang" / "LitLib"


def user_config_file() -> Path:
    return user_config_dir() / "config.toml"


def resource_path(*parts: str) -> Path:
    """只读程序资源（源码 desktop/ 或 PyInstaller _internal/）。"""
    return DESKTOP_ROOT.joinpath(*parts)


def _read_toml(path: Path) -> dict:
    if not path.is_file():
        return {}
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _load_toml() -> dict:
    global _config_cache
    if _config_cache is None:
        merged = _read_toml(resource_path("config.toml"))
        # 用户文件只保存安装版首启选择等私有覆盖，逐节合并内置默认值。
        for section, values in _read_toml(user_config_file()).items():
            if isinstance(values, dict) and isinstance(merged.get(section), dict):
                merged[section] = {**merged[section], **values}
            else:
                merged[section] = values
        _config_cache = merged
    return _config_cache


def valid_library_root(root: str | os.PathLike[str] | Path) -> bool:
    path = Path(root).expanduser()
    return path.is_dir() and all((path / marker).is_dir() for marker in LIBRARY_MARKERS)


def prepare_library(root: str | os.PathLike[str] | Path, *, create: bool = False) -> Path:
    """校验已有库，或在一个空目录中创建最小库骨架。"""
    path = Path(root).expanduser().resolve()
    if valid_library_root(path):
        pass
    elif not create:
        raise ValueError("所选目录不是有效文献库：必须同时包含「文献PDF」和「我的笔记」文件夹。")
    else:
        if path.exists() and (not path.is_dir() or any(path.iterdir())):
            raise ValueError("新建文献库请选择一个空文件夹；已有文献库请使用“选择已有文献库”。")
        try:
            path.mkdir(parents=True, exist_ok=True)
            for marker in LIBRARY_MARKERS:
                (path / marker).mkdir(exist_ok=True)
        except OSError as exc:
            raise ValueError("无法在该位置创建文献库，请检查目录权限：%s" % exc) from exc
    try:
        (path / "文献库浏览器" / "data").mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError("文献库目录不可写，请检查目录权限：%s" % exc) from exc
    return path


def _toml_dump(sections: dict) -> str:
    """扁平 section → TOML 文本（值仅 str/bool/int；字符串走 JSON 转义，兼容 Windows 路径）。"""
    parts = ["# 文献库桌面版每用户配置；卸载不会删除此文件。\n"]
    for name, values in sections.items():
        if not isinstance(values, dict) or not values:
            continue
        parts.append("\n[%s]\n" % name)
        for k, v in values.items():
            if isinstance(v, bool):
                parts.append("%s = %s\n" % (k, "true" if v else "false"))
            elif isinstance(v, int):
                parts.append("%s = %d\n" % (k, v))
            elif v is not None:
                parts.append("%s = %s\n" % (k, json.dumps(str(v), ensure_ascii=False)))
    return "".join(parts).strip() + "\n"


def _write_user_config(section: str, values: dict) -> None:
    """保留式更新用户 config.toml 的一个 section（其余 section 原样保留）。
    tmp + os.replace 原子落盘，随后失效配置缓存。"""
    global _config_cache
    target = user_config_file()
    merged = {k: (dict(v) if isinstance(v, dict) else v)
              for k, v in _read_toml(target).items()}
    merged[section] = {**(merged.get(section) or {}), **values}
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".toml.tmp")
    tmp.write_text(_toml_dump(merged), encoding="utf-8")
    os.replace(tmp, target)
    _config_cache = None


def save_library_root(root: str | os.PathLike[str] | Path, *, create: bool = False) -> Path:
    """保存首启库根选择（保留式：不覆盖其他 section 如 [ai]）。"""
    path = prepare_library(root, create=create)
    _write_user_config("paths", {"library_root": str(path)})
    return path


def library_root() -> Path:
    """显式配置优先；否则从源码或 exe 所在位置向上探测带特征的库根。"""
    cfg = _load_toml().get("paths", {}).get("library_root", "")
    if cfg:
        root = Path(cfg).expanduser().resolve()
        if valid_library_root(root):
            return root
        raise RuntimeError(
            "配置的文献库不可用：%s。请重新选择包含「文献PDF」和「我的笔记」的库目录。" % root
        )
    anchors = [DEFAULT_LIBRARY_ROOT.parent, DEFAULT_LIBRARY_ROOT,
               *DEFAULT_LIBRARY_ROOT.parents[:3]]
    if FROZEN:
        exe = Path(sys.executable).resolve()
        anchors = [exe.parent, *exe.parents[:5], *anchors]
    for root in anchors:
        if valid_library_root(root):
            return root.resolve()
    raise RuntimeError("尚未设置文献库位置。请选择已有文献库，或新建一个空白文献库。")


def app_root() -> Path:
    """所选库的 文献库浏览器/ 目录（共享题录、用户数据和导出所在）。"""
    return library_root() / "文献库浏览器"


def data_dir() -> Path:
    """共用数据目录（refs.json / userdata.json / 老版缓存）。"""
    return app_root() / "data"


def desktop_data_dir() -> Path:
    """软件私有数据目录（PDF 缓存/日志，可整体删除重建）。"""
    rel = _load_toml().get("data", {}).get("desktop_dir", "")
    d = (library_root() / rel) if rel else (data_dir() / "desktop")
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


# AI 梳理（OpenAI 兼容 API）——api_key 只存本机用户目录（LOCALAPPDATA），不进文献库
AI_DEFAULTS = {
    "base_url": "",
    "api_key": "",
    "model": "",
    "allow_local": False,      # 仅放行环回（127.0.0.1/::1，如本地 Ollama），其余内网仍拒
    "timeout_s": 300,
    "default_depth": "full",   # full=完整梳理（详解+登记） | light=轻量（归类挪文件+登记索引）
}


def ai_cfg() -> dict:
    a = _load_toml().get("ai", {})
    cfg = dict(AI_DEFAULTS)
    for k in cfg:
        v = a.get(k)
        if v is None:
            continue
        if k == "allow_local":
            cfg[k] = bool(v)
        elif k == "timeout_s":
            try:
                cfg[k] = max(30, min(900, int(v)))
            except (TypeError, ValueError):
                pass
        else:
            cfg[k] = str(v).strip()
    if cfg["default_depth"] not in ("full", "light"):
        cfg["default_depth"] = "full"
    return cfg


def save_ai_cfg(patch: dict) -> dict:
    """保存 AI 配置并返回新值。api_key 传空串/缺省 = 保留原值（前端"留空不改"）。"""
    cfg = ai_cfg()
    for k in ("base_url", "model", "default_depth"):
        if k in patch and patch[k] is not None:
            cfg[k] = str(patch[k] or "").strip()[:500]
    if patch.get("api_key"):   # api_key 空串/缺省 = 保留原值（前端"留空不改"）
        cfg["api_key"] = str(patch["api_key"]).strip()[:500]
    if "allow_local" in patch:
        cfg["allow_local"] = bool(patch["allow_local"])
    if "timeout_s" in patch:
        try:
            cfg["timeout_s"] = max(30, min(900, int(patch["timeout_s"])))
        except (TypeError, ValueError):
            pass
    if cfg["default_depth"] not in ("full", "light"):
        cfg["default_depth"] = "full"
    if cfg["base_url"]:
        u = urlparse(cfg["base_url"])
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("Base URL 必须是 http(s) 开头的完整地址，例如 https://open.bigmodel.cn/api/paas/v4")
    _write_user_config("ai", cfg)
    return cfg


def frontend_dist() -> Path:
    return resource_path("frontend_dist")
