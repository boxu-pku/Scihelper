"""backend/routers/literature.py — 每日检索（2026-11-29，0.9.23）。

把原来只藏在 AI 工具层/启动钩子里的「每日文献检索」做成软件里的一等功能：
订阅能看、能改、能一键跑；检索范围由「库内主题画像 + 池内评分反馈」给建议词。

GET  /api/literature/overview          → 订阅清单 / 今日报告状态 / 池反馈计数
GET  /api/literature/scope?id=w...     → 按库内已有内容与池评分算正/负例词建议
GET  /api/literature/digest?day=       → 读某天报告全文
POST /api/literature/watch             → 新建/修改订阅（含主题、词约束、启停、条数）
POST /api/literature/watch/delete      → 删除订阅
POST /api/literature/scope/apply       → 把勾选的建议词并入 must/drop
POST /api/literature/run               → 立即跑一条（id）或跑今天的全部
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from backend.domain import literature
from backend.litjson import lit_json

router = APIRouter()


async def _body(request: Request) -> dict:
    import json
    raw = await request.body()
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except UnicodeDecodeError:
        return json.loads(raw.decode("gbk", errors="replace") or "{}")


def _err(ex: Exception, code: int = 400):
    return lit_json({"ok": False, "error": str(ex)}, code)


@router.get("/api/literature/overview")
def api_lit_overview():
    try:
        return lit_json(literature.overview())
    except Exception as ex:
        return _err(ex, 500)


@router.get("/api/literature/scope")
def api_lit_scope(id: str = ""):
    if not id:
        return lit_json({"ok": False, "error": "缺少订阅 id"}, 400)
    try:
        return lit_json(literature.scope_suggest(id))
    except Exception as ex:
        return _err(ex)


@router.get("/api/literature/digest")
def api_lit_digest(day: str = ""):
    try:
        return lit_json(literature.digest_for(day))
    except Exception as ex:
        return _err(ex)


@router.post("/api/literature/watch")
async def api_lit_watch_save(request: Request):
    try:
        w = literature.upsert_watch(await _body(request))
        return lit_json({"ok": True, "watch": w, "watches": literature.overview()["watches"]})
    except Exception as ex:
        return _err(ex)


@router.post("/api/literature/watch/delete")
async def api_lit_watch_delete(request: Request):
    try:
        wid = str((await _body(request)).get("id") or "")
        if not wid:
            raise ValueError("缺少订阅 id")
        ok = literature.remove_watch(wid)
        return lit_json({"ok": True, "removed": ok, "watches": literature.overview()["watches"]})
    except Exception as ex:
        return _err(ex)


@router.post("/api/literature/scope/apply")
async def api_lit_scope_apply(request: Request):
    try:
        b = await _body(request)
        w = literature.apply_scope(str(b.get("id") or ""), b.get("positive"),
                                   b.get("negative"), bool(b.get("replace")))
        return lit_json({"ok": True, "watch": w, "watches": literature.overview()["watches"]})
    except Exception as ex:
        return _err(ex)


@router.post("/api/literature/run")
async def api_lit_run(request: Request):
    try:
        b = await _body(request)
        wid = str(b.get("id") or "")
        if wid:
            return lit_json(literature.run_one(wid))
        if b.get("all"):
            return lit_json(literature.run_daily(force=bool(b.get("force", True))))
        raise ValueError("缺少订阅 id（或 all=true 跑全部）")
    except Exception as ex:
        return _err(ex, 500)
