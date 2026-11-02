"""backend/routers/rn.py — ResearchNotebook 嵌入（2026-11-02 同源融合版）。

探索笔记页整页沉浸嵌入 ResearchApp 工作台，**同源**（主程序 8790）：
- GET /rn/{path}        → researchnote/dist 静态服务（SPA：深路径回退 index.html；
                         vite 构建 base=/rn/，资产前缀一致）
- ANY /api/v1/{path}    → 反代 127.0.0.1:8001/api/v1/{path}（ResearchApp API）
- ANY /data/{path}      → 反代 127.0.0.1:8001/data/{path}（其内容存储）
同源好处：样式可注入（视觉融合其 --ra-* 变量与本地主题）、localStorage 共享
（预写其主题键即完成主题融合）、无跨域 iframe 卡死/空白问题。

代理边界：目标主机硬编码 127.0.0.1:8001（本软件自己拉起的 ResearchApp），
请求只贡献 path 段——_proxy_path() 拒绝绝对 URL/协议串/双斜杠，
_assert_fixed_loopback() 在发请求前最后复核 scheme/host/port 全部为固定值
（防 SSRF：无 DNS 解析面、禁重定向）。

ResearchApp 服务管理：POST /api/rn/start 幂等拉起其 supervisor
（3782 工作台口仅兜底备用；主用 API 8001），GET /api/rn/status 探测 8001 健康。
"""
from __future__ import annotations

import http.client
import mimetypes
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, Request, Response
from fastapi.responses import StreamingResponse

from backend import config
from backend.litjson import lit_json

router = APIRouter()

WEB_PORT = 3782                       # ResearchApp 工作台口（兜底备用；嵌入不走它）
API_HOST = "127.0.0.1"
API_PORT = 8001                       # 同源代理目标
WEB_URL = "http://127.0.0.1:%d/workbench" % WEB_PORT

_mime_fix = {".js": "application/javascript; charset=utf-8",
             ".mjs": "application/javascript; charset=utf-8",
             ".css": "text/css; charset=utf-8",
             ".json": "application/json; charset=utf-8",
             ".svg": "image/svg+xml", ".woff": "font/woff", ".woff2": "font/woff2"}


def _rn_root() -> Path:
    return Path(__file__).resolve().parents[2] / "researchnote"


def _dist() -> Path:
    return _rn_root() / "dist"


def _data_dir() -> Path:
    return Path(str(config.library_root())) / "ResearchNotebook数据"


def _api_alive() -> bool:
    conn = None
    try:
        conn = http.client.HTTPConnection(API_HOST, API_PORT, timeout=1.5)
        conn.request("GET", "/api/v1/health")
        return conn.getresponse().status == 200
    except Exception:
        return False
    finally:
        try:
            if conn:
                conn.close()
        except Exception:
            pass


@router.get("/api/rn/status")
def rn_status():
    return lit_json({"running": _api_alive(), "web": WEB_URL, "embed": "/rn/workbench"})


_starting_at = 0.0   # 拉起去抖：冷启动窗口内重复 start 不双拉起


@router.post("/api/rn/start")
def rn_start():
    import time
    global _starting_at
    if _api_alive():
        _starting_at = 0.0
        return lit_json({"ok": True, "running": True, "web": WEB_URL, "embed": "/rn/workbench"})
    now = time.time()
    if now - _starting_at < 15:
        return lit_json({"ok": True, "running": False, "starting": True, "web": WEB_URL})
    _starting_at = now
    root = _rn_root()
    py = root / ".venv" / "Scripts" / "python.exe"
    if not py.is_file():
        return lit_json({"ok": False, "error": "researchnote/.venv 不存在——需先安装依赖（见 researchnote/README_集成说明.md）"}, 500)
    env = {**os.environ, "RESEARCHAPP_DATA_DIR": str(_data_dir())}
    log = open(root / "rn_embed.log", "ab")
    try:
        subprocess.Popen(
            [str(py), "-m", "backend.researchapp.cli", "start",
             "--host", "127.0.0.1", "--web-port", str(WEB_PORT), "--api-port", str(API_PORT)],
            cwd=str(root), env=env,
            creationflags=(getattr(subprocess, "DETACHED_PROCESS", 0)
                           | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                           | getattr(subprocess, "CREATE_NO_WINDOW", 0)),
            stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        )
    finally:
        log.close()
    return lit_json({"ok": True, "running": False, "starting": True, "web": WEB_URL})


# ------------------------------------------------ 静态 SPA（/rn/）

@router.get("/rn")
def rn_root_redirect():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/rn/workbench", 302)


def _serve_dist(rel: str):
    """从 researchnote/dist 出文件；不存在 → None（交由调用方回退）。"""
    dist = _dist()
    target = (dist / rel).resolve()
    if target.is_file() and str(target).startswith(str(dist.resolve()) + os.sep):
        suffix = target.suffix.lower()
        mt = _mime_fix.get(suffix) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        return Response(target.read_bytes(), media_type=mt)
    return None


# RN 的 public 资产是绝对路径引用（vite base 不波及）：/brand、/icons、
# /manifest.webmanifest、/sw.js 都要由我们补挂，否则 logo/图标 404
@router.get("/brand/{path:path}")
def rn_brand(path: str):
    r = _serve_dist("brand/" + path)
    return r if r is not None else Response(status_code=404)


@router.get("/icons/{path:path}")
def rn_icons(path: str):
    r = _serve_dist("icons/" + path)
    return r if r is not None else Response(status_code=404)


@router.get("/manifest.webmanifest")
def rn_manifest():
    r = _serve_dist("manifest.webmanifest")
    return r if r is not None else Response(status_code=404)


@router.get("/sw.js")
def rn_sw():
    r = _serve_dist("sw.js")
    return r if r is not None else Response(status_code=404)


@router.get("/rn/{path:path}")
def rn_static(path: str):
    dist = _dist()
    if not (dist / "index.html").is_file():
        return lit_json({"ok": False, "error": "researchnote/dist 未构建"}, 500)
    r = _serve_dist(path)
    if r is not None:
        return r
    # SPA 深路径回退
    idx = (dist / "index.html").read_bytes()
    return Response(idx, media_type="text/html; charset=utf-8")


# ------------------------------------------------ API 反代（/api/v1、/data → 8001）

_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer",
        "upgrade", "proxy-authenticate", "proxy-authorization"}


@router.api_route("/api/v1/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
async def rn_api_proxy(path: str, request: Request):
    return await _proxy(request, "api/v1", path)


@router.api_route("/data/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
async def rn_data_proxy(path: str, request: Request):
    return await _proxy(request, "data", path)


def _proxy_path(section: str, path: str) -> str:
    """固定主机（127.0.0.1:8001）+ 仅路径段：拒绝绝对 URL、协议串、双斜杠。
    请求内容只影响 path——scheme/host/port 不可变（SSRF 边界）。"""
    if section not in ("api/v1", "data"):
        raise ValueError("非法代理分区")
    seg = "/" + str(path or "").lstrip("/")
    if seg.startswith("//"):
        raise ValueError("非法代理路径")
    head = seg.split("?")[0].split("#")[0]
    if "://" in head or ":" in head:
        raise ValueError("代理路径不允许携带主机/协议")
    return "http://%s:%d/%s%s" % (API_HOST, API_PORT, section, seg)


def _assert_fixed_loopback(url: str) -> str:
    """发请求前最后复核：scheme/host/port 必须全部是固定常量。"""
    u = urlparse(url)
    if u.scheme != "http" or u.hostname != API_HOST or u.port != API_PORT:
        raise ValueError("代理目标越界: %s" % url)
    return url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None   # 禁重定向（SSRF 边界）


async def _proxy(request: Request, section: str, path: str):
    """反代到 ResearchApp API（8001）：流式转发，线程池跑不卡事件循环。
    urllib.request（refs.py Crossref 同款形态）；url 已过 _assert_fixed_loopback。"""
    import urllib.request
    from starlette.concurrency import run_in_threadpool

    url = _proxy_path(section, path)
    if request.url.query:
        url += "?" + request.url.query
    url = _assert_fixed_loopback(url)
    body = await request.body()
    headers = {}
    # 透传白名单 + Cookie（RN 的本地会话凭证靠 Cookie——漏转必 401）
    for k in ("content-type", "accept", "authorization", "x-requested-with",
              "accept-encoding", "cookie", "if-match", "if-none-match"):
        v = request.headers.get(k)
        if v:
            headers[k] = v

    def _call():
        req = urllib.request.Request(url, data=body or None, headers=headers,
                                     method=request.method)
        return urllib.request.build_opener(_NoRedirect).open(req, timeout=125)

    try:
        resp = await run_in_threadpool(_call)
    except urllib.error.HTTPError as e:   # 401/404/500 等是对端真实答复，原样透传
        resp = e
    except (ConnectionError, OSError, ValueError):
        return lit_json({"ok": False, "error": "ResearchApp 服务未运行——请先从探索笔记页启动"},
                        503)

    def _gen():
        try:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            resp.close()

    status = getattr(resp, "status", None) or getattr(resp, "code", 200)   # HTTPError 用 .code
    out_headers = {k: v for k, v in resp.headers.items() if k.lower() not in _HOP}
    return StreamingResponse(_gen(), status_code=status,
                             media_type=resp.headers.get("content-type"),
                             headers=out_headers)
