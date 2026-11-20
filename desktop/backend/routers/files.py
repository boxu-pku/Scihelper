"""backend/routers/files.py — 文件类端点：/open（WPS）、/file/（inline 预览）、/jimg/（图片代理）。

自老版 app.py 对应分支平移（P1）。
"""
from __future__ import annotations

import os
from urllib.parse import quote, unquote

from fastapi import APIRouter, Request, Response

from backend.domain import journal, scanner
from backend.litjson import lit_json, qp
from backend import platform
open_folder, open_with_wps = platform.open_folder, platform.open_with_wps
from backend.safepath import safe_any_path, safe_realpath

router = APIRouter()


@router.get("/open")
def open_file(request: Request):
    rel = qp(request.query_params, "path")
    full = safe_realpath(rel, decoded=True)
    if full and "%" in rel and not os.path.exists(full):
        full = safe_realpath(rel)  # 兼容旧客户端的二次编码链接
    if not full:
        return lit_json({"ok": False, "error": "文件不存在或越界"}, 404)
    if os.path.isdir(full):   # 2026-10-27：待办结果链接支持文件夹（资源管理器打开）
        ok, err = open_folder(full)
        return lit_json({"ok": ok, "error": err}, 200 if ok else 500)
    if not os.path.isfile(full):
        return lit_json({"ok": False, "error": "文件不存在或越界"}, 404)
    ok, err = open_with_wps(full)
    return lit_json({"ok": ok, "error": err}, 200 if ok else 500)


def _serve(full: str, download: str | None = None) -> Response:
    ext = os.path.splitext(full)[1].lower()
    ctype = scanner.MIMES.get(ext, "application/octet-stream")
    try:
        body = Path_read(full)
    except OSError:
        return Response("读取失败", status_code=404, media_type="text/plain")
    headers = {}
    if download:
        fn = os.path.basename(full)
        headers["Content-Disposition"] = "%s; filename*=UTF-8''%s" % (download, quote(fn))
    return Response(body, media_type=ctype, headers=headers)


def Path_read(full: str) -> bytes:
    with open(full, "rb") as f:
        return f.read()


@router.get("/file/{rel:path}")
def file_inline(rel: str):
    # Starlette 已对 path param 做一次解码；safe_any_path 内部再解码一次——与老版两遍口径一致
    full = safe_any_path(rel)
    if not full or not os.path.isfile(full):
        return Response("文件不存在", status_code=404, media_type="text/plain; charset=utf-8")
    return _serve(full, download="inline")


@router.get("/jimg/")
def jimg(request: Request):
    full, mime = journal.image_info(qp(request.query_params, "path"))
    if full is None:
        return Response("图片不存在" if mime else "仅支持图片文件",
                        status_code=404 if mime else 403,
                        media_type="text/plain; charset=utf-8")
    try:
        body = Path_read(full)
    except OSError:
        return Response("读取失败", status_code=404, media_type="text/plain")
    return Response(body, media_type=mime)
