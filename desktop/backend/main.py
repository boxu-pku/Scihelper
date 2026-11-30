"""backend/main.py — FastAPI 应用装配（P1：全端点挂载）。

API 路由与老版 app.py 行为对齐（audit.py 逐字节审计）；/static/ 挂老版
静态目录（老前端回归验收用），/ 挂 frontend_dist（新前端）。
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend import config
from backend.routers import api_get, api_post, files, tasks, topics, inbox, rn, ai, reader, catalog, literature

app = FastAPI(title="科研通", version="0.9.25")

app.include_router(api_get.router)
app.include_router(api_post.router)
app.include_router(files.router)
app.include_router(reader.router)
app.include_router(tasks.router)
app.include_router(topics.router)
app.include_router(inbox.router)   # 文献收件箱（2026-11-01）
app.include_router(rn.router)      # ResearchNotebook 嵌入服务（2026-11-02）
app.include_router(ai.router)      # AI 梳理与 API 配置（2026-11-09）
app.include_router(catalog.router) # 目录库：多主题归属＋交叉引用（2026-11-28）
app.include_router(literature.router)  # 每日检索：订阅编辑＋范围学习＋立即检索（2026-11-29）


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


_daily_done = {"ran": False}


# ---- 桌面壳（launcher）回调 -------------------------------------------------
# 主窗口收进托盘后，别的进程（第二次启动的快捷方式）只能通过 HTTP 让窗口自己
# 恢复——外部 ShowWindow 会把 WinForms 内部状态弄脱节（任务栏按钮被撤/白屏）。
_desktop_hooks: dict = {"show": None, "quit": None}


def set_desktop_hooks(*, show=None, quit=None) -> None:
    _desktop_hooks["show"] = show
    _desktop_hooks["quit"] = quit


@app.post("/api/desktop/show")
def desktop_show() -> JSONResponse:
    """把主窗口从托盘/最小化状态恢复到前台。没有桌面壳（headless）时返回 409。"""
    hook = _desktop_hooks.get("show")
    if hook is None:
        return JSONResponse({"ok": False, "reason": "headless"}, status_code=409)
    try:
        hook()
    except Exception as exc:
        return JSONResponse({"ok": False, "reason": str(exc)}, status_code=500)
    return JSONResponse({"ok": True})


@app.on_event("startup")
def _catalog_store_pending() -> None:
    """启动时补齐「正本集中」：上次被占用没搬成的文件，关掉阅读器后再试一次。

    只在有缺口时动磁盘（一次 SELECT），正常情况 0 开销。
    """
    try:
        from backend.domain import catalog
        r = catalog.store_pending()
        if r["planned"]:
            print("[catalog] 正本集中：%d 待搬，成功 %d，失败 %d"
                  % (r["planned"], r["moved"], len(r["failed"])))
        idx = catalog.render_root_index(apply=True)
        if idx.get("changed"):
            print("[catalog] 库根索引交叉引用已刷新：%d 主题 / %d 行" % (idx["topics"], idx["rows"]))
    except Exception as ex:
        print("[catalog] 正本集中失败：%s" % ex)
    try:                       # 梳理时被占用、没删掉的收件箱残留源文件
        from backend.domain import inbox
        n = inbox.retry_unlink()
        if n:
            print("[inbox] 已清理归档残留源文件 %d 个" % n)
    except Exception as ex:
        print("[inbox] 残留源文件清理失败：%s" % ex)


@app.on_event("startup")
def _literature_daily() -> None:
    """启动后跑一次「今天还没跑的文献订阅」（2026-11-24，第 4 期）。

    放后台线程，不阻塞窗口拉起——Crossref 请求慢起来要十几秒。
    只跑当天未跑过的订阅；重启软件不会重复打接口。失败只记日志，不影响启动。
    """
    import threading

    def _run():
        try:
            from backend.domain import literature
            r = literature.run_daily()
            _daily_done["ran"] = True
            if r.get("ran"):
                print("[literature] 每日检索：%s" % r.get("msg"))
        except Exception as ex:          # 网络不通/接口变更都不该拦住软件启动
            print("[literature] 每日检索失败：%s" % ex)

    threading.Thread(target=_run, name="lit-daily", daemon=True).start()


@app.get("/api/literature/daily")
def api_literature_daily(force: bool = False):
    """手动触发/查看今日文献摘要（force=true 立刻重跑，不管今天跑没跑过）。"""
    from fastapi.responses import JSONResponse
    from backend.domain import literature
    try:
        r = literature.run_daily(force=bool(force))
        return JSONResponse({"ok": True, **r})
    except Exception as ex:
        return JSONResponse({"ok": False, "error": str(ex)}, status_code=500)


# 老版静态目录（老 app.js 原样指向新后端做全功能回归验收；正式前端为 frontend_dist）
# 2026-11-30：网页版整体挪进 webapp/，静态资源随之；打包产物不含 static，此处仅 dev 生效。
_legacy_static = config.app_root() / "webapp" / "static"
if not (_legacy_static / "index.html").is_file():
    _legacy_static = config.app_root() / "static"
if (_legacy_static / "index.html").is_file():
    app.mount("/static", StaticFiles(directory=_legacy_static, html=True), name="legacy_static")

app.mount("/manual", StaticFiles(directory=config.resource_path("manual"), html=True), name="manual")

# 新前端构建产物（SPA，html=True 提供 index 兜底）
_dist = config.frontend_dist()
if (_dist / "index.html").is_file():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="frontend")

