"""transcache.py — 块级译文本地缓存（2026-11-27）。

按“附件 + 页 + 块 id + 原文哈希”落盘，重复打开同一篇论文不再重复计费；
前端的 localStorage 只做当次会话的即时缓存，清缓存或换设备后由这里兜底。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading

from backend import config

_lock = threading.RLock()


def _dir():
    path = config.desktop_data_dir() / "transcache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _key(attachment, page: int, block_id: str, text: str) -> str:
    raw = "%s|%d|%s|%s" % (attachment, page, block_id, text)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _path(key: str):
    return _dir() / (key[:2] + "_" + key + ".json")


def get(attachment, page: int, block_id: str, text: str):
    with _lock:
        path = _path(_key(attachment, page, block_id, text))
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh).get("text") or None
    except (OSError, ValueError):
        return None


def put(attachment, page: int, block_id: str, text: str, translated: str) -> None:
    with _lock:
        path = _path(_key(attachment, page, block_id, text))
    tmp = str(path) + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"text": translated, "block": block_id, "page": page}, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        try:
            os.path.exists(tmp) and os.remove(tmp)
        except OSError:
            pass


def stats() -> dict:
    try:
        files = list(_dir().glob("*.json"))
    except OSError:
        files = []
    return {"files": len(files), "bytes": sum(f.stat().st_size for f in files)}
