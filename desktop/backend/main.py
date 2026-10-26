"""backend/main.py — FastAPI 应用装配（P0 骨架）。

P0 仅提供 /health 与前端静态托管；P1 起挂载全部 routers。
静态资源来自 frontend_dist（Vite 构建产物，提交入库，无 Node 环境也可运行）。
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend import config

app = FastAPI(title="文献库桌面版", version="0.1.0-P0")


@app.get("/health")
def health() -> JSONResponse:
    try:
        config.library_root()          # 真实探测（绕过 launcher 直跑 uvicorn 也不失真）
        root_ok = True
    except Exception:
        root_ok = False
    return JSONResponse({
        "status": "ok" if root_ok else "degraded",
        "app": "desktop",
        "version": app.version,
        "library_root_ok": root_ok,
    })


# 前端静态托管（构建产物存在时挂载；SPA 回退由 StaticFiles(html=True) 的 index 兜底）
_dist = config.frontend_dist()
if (_dist / "index.html").is_file():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")
