"""backend/safepath.py — 库内路径安全解析（自老版 app.py 平移，P1）。

_safe_realpath：相对路径限制在库根内（防目录穿越）；
_safe_any_path：库内规则 + 知识库目录白名单兜底。
"""
from __future__ import annotations

import os
from urllib.parse import unquote

from backend.domain import data, scanner


def safe_realpath(rel: str, *, decoded: bool = False) -> str | None:
    rel = (rel if decoded else unquote(rel or "")).replace("\\", "/")
    full = os.path.realpath(os.path.join(scanner.LIB_ROOT, rel))
    root = os.path.realpath(scanner.LIB_ROOT)
    if not (full == root or full.startswith(root + os.sep)):
        return None
    return full


def safe_any_path(rel: str) -> str | None:
    full = safe_realpath(rel)
    if full:
        return full
    rel = unquote(rel or "").replace("\\", "/")
    cand = os.path.realpath(rel if os.path.isabs(rel) else os.path.join(scanner.LIB_ROOT, rel))
    for d in data.list_knowledge_dirs():
        d = os.path.realpath(d)
        if cand == d or cand.startswith(d + os.sep):
            return cand
    return None
