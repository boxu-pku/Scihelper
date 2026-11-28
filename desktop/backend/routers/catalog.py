"""backend/routers/catalog.py — 目录库（多主题归属）API（2026-11-28）。

GET  /api/catalog/topic?name=<主题>   → {primary:[…], crossref:[…], count}
GET  /api/catalog/stats               → 库规模/重复组/链接数
POST /api/catalog/resync {topic?}     → 重读 内容简介 并重写交叉引用块（全库或单主题）
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from backend.domain import catalog
from backend.litjson import lit_json

router = APIRouter()


async def _body(request: Request) -> dict:
    import json
    raw = await request.body()
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except UnicodeDecodeError:
        return json.loads(raw.decode("gbk", errors="replace") or "{}")


@router.get("/api/catalog/topic")
def api_catalog_topic(name: str = ""):
    try:
        if not name:
            raise ValueError("缺少主题名")
        return lit_json({"ok": True, **catalog.topic_papers(name)})
    except ValueError as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.get("/api/catalog/stats")
def api_catalog_stats():
    return lit_json({"ok": True, **catalog.stats()})


@router.post("/api/catalog/resync")
async def api_catalog_resync(request: Request):
    from starlette.concurrency import run_in_threadpool
    try:
        b = await _body(request)
        topic = str(b.get("topic") or "").strip()
        if topic:
            await run_in_threadpool(catalog.resync_topic, topic)
            return lit_json({"ok": True, "topic": topic})
        changed = await run_in_threadpool(catalog.render_all, apply=True)
        return lit_json({"ok": True, "changed": [c["topic"] for c in changed if c.get("changed")]})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)
