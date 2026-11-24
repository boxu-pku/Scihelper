"""backend/main.py — FastAPI 应用装配（P1：全端点挂载）。

API 路由与老版 app.py 行为对齐（audit.py 逐字节审计）；/static/ 挂老版
静态目录（老前端回归验收用），/ 挂 frontend_dist（新前端）。
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend import config
from backend.routers import api_get, api_post, files, tasks, topics, inbox, rn, ai, reader

app = FastAPI(title="科研通", version="0.9.1")

app.include_router(api_get.router)
app.include_router(api_post.router)
app.include_router(files.router)
app.include_router(reader.router)
app.include_router(tasks.router)
app.include_router(topics.router)
app.include_router(inbox.router)   # 文献收件箱（2026-11-01）
app.include_router(rn.router)      # ResearchNotebook 嵌入服务（2026-11-02）
app.include_router(ai.router)      # AI 梳理与 API 配置（2026-11-09）


@app.get("/health")
def health() -> JSONResponse:
    import os
    try:
        config.library_root()          # 真实探测（绕过 launcher 直跑 uvicorn 也不失真）
        root_ok = True
    except Exception:
        root_ok = False
    return JSONResponse({
        "status": "ok" if root_ok else "degraded",
        "app": "desktop",
        "version": app.version,
        "pid": os.getpid(),
        "library_root_ok": root_ok,
    })


# 老版静态目录（老 app.js 原样指向新后端做全功能回归验收；正式前端为 frontend_dist）
_legacy_static = config.app_root() / "static"
if (_legacy_static / "index.html").is_file():
    app.mount("/static", StaticFiles(directory=_legacy_static, html=True), name="legacy_static")

app.mount("/manual", StaticFiles(directory=config.resource_path("manual"), html=True), name="manual")

# 新前端构建产物（SPA，html=True 提供 index 兜底）
_dist = config.frontend_dist()
if (_dist / "index.html").is_file():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
