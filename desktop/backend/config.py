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
    """每用户配置目录；环境变量仅供便携运行与隔离测试覆盖。
    Windows=LOCALAPPDATA，macOS=~/Library/Application Support。"""
    from backend import platform
    return platform.user_config_dir()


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
    parts = ["# 科研通每用户配置；卸载不会删除此文件。\n"]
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
        "title": "科研通" if u.get("title") in (None, "文献库") else u["title"],
    }


# AI 梳理（OpenAI 兼容 API）——api_key 只存本机用户目录（LOCALAPPDATA），不进文献库
AI_DEFAULTS = {
    "base_url": "",
    "api_key": "",
    "model": "",
    "allow_local": False,      # 仅放行环回（127.0.0.1/::1，如本地 Ollama），其余内网仍拒
    "timeout_s": 300,
    "default_depth": "full",   # full=完整梳理（详解+登记） | light=轻量（归类挪文件+登记索引）
    "digest_chars": 30000,     # 详解输入上限（字符）：0=不截断；原硬编码 120000 一篇烧 6~10 万 token
    "ocr_pages": 12,           # 长扫描件挑页上限：页数 ≤ 该值整本识别，否则首/中/尾抽样
}

# 厂商≠连接配置：智谱 Coding 与按量付费是两个 profile，但界面都归到“智谱 GLM”。
AI_PROFILE_PRESETS = (
    {"id": "zhipu-coding", "vendor": "智谱 GLM", "label": "Coding 订阅",
     "base_url": "https://open.bigmodel.cn/api/coding/paas/v4"},
    {"id": "zhipu-pay", "vendor": "智谱 GLM", "label": "按量付费",
     "base_url": "https://open.bigmodel.cn/api/paas/v4"},
    {"id": "openai", "vendor": "OpenAI", "label": "OpenAI", "base_url": "https://api.openai.com/v1"},
    {"id": "deepseek", "vendor": "DeepSeek", "label": "DeepSeek", "base_url": "https://api.deepseek.com/v1"},
    {"id": "ollama", "vendor": "本地 Ollama", "label": "本地 Ollama", "base_url": "http://127.0.0.1:11434/v1"},
)


def _ai_profile_meta(url: str) -> dict:
    url = str(url or "").strip().rstrip("/")
    for p in AI_PROFILE_PRESETS:
        if p["base_url"] == url:
            return dict(p)
    host = (urlparse(url).hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1"):
        return {"id": "custom-local", "vendor": "自定义", "label": host or "本地连接", "base_url": ""}
    return {"id": "custom", "vendor": "自定义", "label": host or "自定义连接", "base_url": ""}


def _ai_models(values, current: str = "") -> list:
    if isinstance(values, str):
        values = [values]
    out = []
    for value in values if isinstance(values, (list, tuple)) else []:
        model = str(value or "").strip()[:500]
        if model and model not in out:
            out.append(model)
    current = str(current or "").strip()[:500]
    if current and current not in out:
        out.append(current)
    return out[:80]


def _clean_ai_profile(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("AI 厂商配置格式不正确")
    base_url = str(raw.get("base_url") or "").strip()[:500]
    meta = _ai_profile_meta(base_url)
    pid = str(raw.get("id") or meta["id"]).strip()[:80]
    if not pid or any(not (c.isalnum() or c in "-_") for c in pid):
        raise ValueError("AI 厂商配置 ID 只能包含字母、数字、下划线和连字符")
    model = str(raw.get("model") or "").strip()[:500]
    try:
        timeout_s = max(30, min(900, int(raw.get("timeout_s", 300))))
    except (TypeError, ValueError):
        timeout_s = 300
    return {
        "id": pid,
        "vendor": str(raw.get("vendor") or meta["vendor"]).strip()[:60],
        "label": str(raw.get("label") or meta["label"]).strip()[:80],
        "base_url": base_url,
        "api_key": str(raw.get("api_key") or "").strip()[:500],
        "model": model,
        "models": _ai_models(raw.get("models"), model),
        "allow_local": bool(raw.get("allow_local")),
        "timeout_s": timeout_s,
    }


def _read_ai_catalog() -> dict:
    """读取多厂商目录。旧版单配置只在内存中迁移，打开设置不会改写用户文件。"""
    a = _load_toml().get("ai", {})
    encoded = str(a.get("profiles_json") or "").strip()
    profiles = []
    if encoded:
        try:
            raw = json.loads(encoded)
            if not isinstance(raw, list):
                raise ValueError
            profiles = [_clean_ai_profile(p) for p in raw]
        except (ValueError, TypeError, json.JSONDecodeError) as ex:
            raise ValueError("AI 多厂商配置已损坏；为避免覆盖原有 Key，已停止写入，请检查 config.toml") from ex
    elif any(a.get(k) for k in ("base_url", "api_key", "model")):
        profiles = [_clean_ai_profile({
            "base_url": a.get("base_url"), "api_key": a.get("api_key"), "model": a.get("model"),
            "allow_local": a.get("allow_local"), "timeout_s": a.get("timeout_s", 300),
        })]
    ids = [p["id"] for p in profiles]
    if len(ids) != len(set(ids)):
        raise ValueError("AI 多厂商配置存在重复 ID；为避免混用 Key，已停止写入")
    active = str(a.get("active_profile_id") or "").strip()
    if active and active not in ids:
        if encoded:
            raise ValueError("AI 当前厂商配置不存在；为避免混用 Key，已停止写入")
        active = ""
    if not active and profiles:
        active = next((p["id"] for p in profiles
                       if p["base_url"] == str(a.get("base_url") or "").strip()
                       and p["model"] == str(a.get("model") or "").strip()), profiles[0]["id"])
    depth = str(a.get("default_depth") or "full").strip()
    return {"profiles": profiles, "active_profile_id": active,
            "default_depth": depth if depth in ("full", "light") else "full"}


def ai_profiles() -> list:
    """后端内部目录（含真实 Key）；返回副本，调用方不得把它直接交给前端。"""
    return [dict(p, models=list(p["models"])) for p in _read_ai_catalog()["profiles"]]


def ai_cfg() -> dict:
    """当前激活 profile 的旧版扁平投影；对话/翻译/梳理继续共用这一入口。"""
    a = _load_toml().get("ai", {})
    catalog = _read_ai_catalog()
    cfg = dict(AI_DEFAULTS)
    for k in ("base_url", "api_key", "model", "allow_local", "timeout_s",
              "digest_chars", "ocr_pages"):
        if k in a and not catalog["profiles"]:
            cfg[k] = a[k]
    active = next((p for p in catalog["profiles"] if p["id"] == catalog["active_profile_id"]), None)
    if active:
        for k in ("base_url", "api_key", "model", "allow_local", "timeout_s"):
            cfg[k] = active[k]
    for k in ("digest_chars", "ocr_pages"):     # 成本/耗时参数：全局，不随档案走
        if k in a:
            try:
                cfg[k] = int(a[k])
            except (TypeError, ValueError):
                pass
    try:
        cfg["timeout_s"] = max(30, min(900, int(cfg["timeout_s"])))
    except (TypeError, ValueError):
        cfg["timeout_s"] = 300
    cfg["allow_local"] = bool(cfg["allow_local"])
    cfg["default_depth"] = catalog["default_depth"]
    cfg["profile_id"] = active["id"] if active else ""
    cfg["active_profile_id"] = cfg["profile_id"]
    cfg["vendor"] = active["vendor"] if active else ""
    cfg["label"] = active["label"] if active else ""
    return cfg


def _write_ai_catalog(catalog: dict) -> None:
    profiles = [_clean_ai_profile(p) for p in catalog["profiles"]]
    active = next((p for p in profiles if p["id"] == catalog.get("active_profile_id")), None)
    depth = catalog.get("default_depth")
    values = {
        "profile_schema": 1,
        "active_profile_id": active["id"] if active else "",
        "profiles_json": json.dumps(profiles, ensure_ascii=False, separators=(",", ":")),
        "default_depth": depth if depth in ("full", "light") else "full",
        "base_url": active["base_url"] if active else "",
        "api_key": active["api_key"] if active else "",
        "model": active["model"] if active else "",
        "allow_local": active["allow_local"] if active else False,
        "timeout_s": active["timeout_s"] if active else 300,
    }
    _write_user_config("ai", values)


def save_ai_cfg(patch: dict) -> dict:
    """只保存目标 profile 并激活；其他厂商的地址、Key 与模型目录原样保留。"""
    catalog = _read_ai_catalog()
    profiles = catalog["profiles"]
    current = ai_cfg()
    proposed_url = str(patch.get("base_url") or current["base_url"] or "").strip()[:500]
    meta = _ai_profile_meta(proposed_url)
    explicit_id = str(patch.get("profile_id") or "").strip()
    if explicit_id:
        pid = explicit_id
    elif "base_url" in patch and proposed_url != current["base_url"]:
        # 旧前端换预设时也要新建对应厂商，而不是覆盖当前厂商；自定义连接仍编辑当前项。
        pid = meta["id"] if meta["id"] not in ("custom", "custom-local") else current.get("profile_id") or meta["id"]
    else:
        pid = current.get("profile_id") or meta["id"]
    found = next((p for p in profiles if p["id"] == pid), None)
    profile = dict(found or _clean_ai_profile({**meta, "id": pid, "base_url": proposed_url}))
    profile["id"] = pid
    for k in ("base_url", "model"):
        if k in patch and patch[k] is not None:
            profile[k] = str(patch[k] or "").strip()[:500]
    if patch.get("api_key"):       # 空串/缺省 = 只保留目标 profile 的原 Key
        profile["api_key"] = str(patch["api_key"]).strip()[:500]
    if "allow_local" in patch:
        profile["allow_local"] = bool(patch["allow_local"])
    if "timeout_s" in patch:
        try:
            profile["timeout_s"] = max(30, min(900, int(patch["timeout_s"])))
        except (TypeError, ValueError):
            pass
    if patch.get("vendor"):
        profile["vendor"] = str(patch["vendor"]).strip()[:60]
    if patch.get("label"):
        profile["label"] = str(patch["label"]).strip()[:80]
    profile["models"] = _ai_models([*profile.get("models", []), *_ai_models(patch.get("models")), profile["model"]])
    if profile["base_url"]:
        u = urlparse(profile["base_url"])
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("Base URL 必须是 http(s) 开头的完整地址，例如 https://open.bigmodel.cn/api/paas/v4")
    profile = _clean_ai_profile(profile)
    if found:
        profiles[profiles.index(found)] = profile
    else:
        profiles.append(profile)
    if "default_depth" in patch:
        depth = str(patch.get("default_depth") or "full").strip()
        catalog["default_depth"] = depth if depth in ("full", "light") else "full"
    catalog["active_profile_id"] = pid
    _write_ai_catalog(catalog)
    return ai_cfg()


def select_ai_model(profile_id: str, model: str) -> dict:
    """原子切换 profile＋模型；不会把当前厂商 Key 套到另一个厂商。"""
    model = str(model or "").strip()[:500]
    if not model:
        raise ValueError("缺少 model")
    catalog = _read_ai_catalog()
    pid = str(profile_id or catalog["active_profile_id"] or "").strip()
    profile = next((p for p in catalog["profiles"] if p["id"] == pid), None)
    if not profile:
        raise ValueError("找不到对应的厂商配置，请先在 AI 设置中保存")
    profile["model"] = model
    profile["models"] = _ai_models([*profile["models"], model])
    catalog["active_profile_id"] = pid
    _write_ai_catalog(catalog)
    return ai_cfg()


def remember_ai_models(models: list, profile_id: str = "") -> None:
    """远程发现只做并集；空列表/请求失败不会清空该厂商已保存的模型。"""
    models = _ai_models(models)
    if not models:
        return
    catalog = _read_ai_catalog()
    pid = str(profile_id or catalog["active_profile_id"] or "").strip()
    profile = next((p for p in catalog["profiles"] if p["id"] == pid), None)
    if not profile:
        raise ValueError("找不到对应的厂商配置")
    profile["models"] = _ai_models([*profile["models"], *models], profile["model"])
    _write_ai_catalog(catalog)


def frontend_dist() -> Path:
    return resource_path("frontend_dist")
