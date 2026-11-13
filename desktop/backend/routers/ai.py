"""backend/routers/ai.py — AI 梳理与 API 配置（2026-11-09）。

GET  /api/ai/config   → {ok, cfg(api_key 脱敏), configured}
POST /api/ai/config {base_url, api_key, model, allow_local, timeout_s, default_depth}
                        保存配置（api_key 空串/缺省 = 保留原值）
POST /api/ai/test     → 连通性测试（1 次极小调用 + 模型列表）
POST /api/ai/sort {id?, depth} → 启动梳理批次（单篇/全部；full|light）
GET  /api/ai/sort     → 批次状态（前端 1.5s 轮询）
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from backend import config
from backend.domain import ai
from backend.litjson import lit_json

router = APIRouter()


async def _body(request: Request) -> dict:
    import json
    raw = await request.body()
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except UnicodeDecodeError:
        return json.loads(raw.decode("gbk", errors="replace") or "{}")


@router.get("/api/ai/config")
def api_ai_config_get():
    return lit_json({"ok": True, "cfg": ai.masked_cfg()})


@router.post("/api/ai/config")
async def api_ai_config_post(request: Request):
    try:
        b = await _body(request)
        if not isinstance(b, dict):
            raise ValueError("请求体必须是对象")
        config.save_ai_cfg(b)
        return lit_json({"ok": True, "cfg": ai.masked_cfg()})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ai/test")
async def api_ai_test():
    from starlette.concurrency import run_in_threadpool   # LLM 调用是同步长活
    try:
        r = await run_in_threadpool(ai.test_connection)
        return lit_json({"ok": True, **r})
    except (ValueError, RuntimeError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ai/sort")
async def api_ai_sort_start(request: Request):
    try:
        b = await _body(request)
        eids = None
        if b.get("id"):
            eids = [str(b["id"])]
        return lit_json({"ok": True, "status": ai.start_sort(eids, str(b.get("depth") or "full"))})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.get("/api/ai/sort")
def api_ai_sort_status():
    return lit_json({"ok": True, "status": ai.sort_status()})


# ---- AI 对话助手（简化版 zcode，2026-11-10；2026-11-11 会话管理 harness 化）----
from starlette.concurrency import run_in_threadpool   # noqa: E402（compact 是同步 LLM 长活）

from backend.domain import aichat   # noqa: E402（放底部避免与顶部 ai 别名混淆）


@router.get("/api/ai/chat")
def api_ai_chat_get():
    return lit_json({"ok": True, **aichat.snapshot_state(), "sort": ai.sort_status()})


@router.post("/api/ai/chat")
async def api_ai_chat_post(request: Request):
    try:
        b = await _body(request)
        return lit_json({"ok": True, **aichat.send(str(b.get("text") or ""))})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ai/chat/approve")
async def api_ai_chat_approve(request: Request):
    try:
        b = await _body(request)
        return lit_json({"ok": True, **aichat.approve(bool(b.get("allow")))})
    except ValueError as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ai/chat/new")
def api_ai_chat_new():
    try:
        return lit_json({"ok": True, **aichat.new_session()})
    except ValueError as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ai/chat/switch")
async def api_ai_chat_switch(request: Request):
    try:
        b = await _body(request)
        return lit_json({"ok": True, **aichat.switch_session(str(b.get("id") or ""))})
    except ValueError as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ai/chat/delete")
async def api_ai_chat_delete(request: Request):
    try:
        b = await _body(request)
        return lit_json({"ok": True, **aichat.delete_session(str(b.get("id") or ""))})
    except ValueError as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ai/chat/compact")
async def api_ai_chat_compact():
    try:
        return lit_json({"ok": True, **await run_in_threadpool(aichat.compact)})
    except ValueError as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ai/chat/macro")   # 自动化任务（2026-11-13）：常用提示词一键执行
async def api_ai_chat_macro(request: Request):
    try:
        b = await _body(request)
        act = b.get("action")
        if act == "save":
            m = await run_in_threadpool(aichat.macro_save, b.get("id") or "",
                                        b.get("name"), b.get("prompt"))
            return lit_json({"ok": True, "macro": m, **aichat.snapshot_state()})
        if act == "remove":
            await run_in_threadpool(aichat.macro_remove, str(b.get("id") or ""))
            return lit_json({"ok": True, **aichat.snapshot_state()})
        raise ValueError("未知操作: " + str(act))
    except ValueError as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ai/chat/mode")   # 完全访问模式开关（2026-11-13）
async def api_ai_chat_mode(request: Request):
    try:
        b = await _body(request)
        return lit_json({"ok": True, **aichat.set_full_access(bool(b.get("full_access")))})
    except ValueError as e:
        return lit_json({"ok": False, "error": str(e)}, 400)

@router.get("/api/ai/models")   # 输入框下方模型下拉（2026-11-13）
def api_ai_models():   # sync 端点已在 FastAPI 线程池——直接调，勿再包 run_in_threadpool（协程不 await 会 TypeError 被吞成空表）
    try:
        models = list(ai.list_models())   # /models 尽力而为，无路由→空表
    except Exception:
        models = []
    cur = config.ai_cfg().get("model") or ""
    if cur and cur not in models:
        models = [cur, *models]
    return lit_json({"ok": True, "models": models, "current": cur})


@router.post("/api/ai/model")
async def api_ai_model(request: Request):
    try:
        b = await _body(request)
        m = str(b.get("model") or "").strip()
        if not m:
            raise ValueError("缺少 model")
        config.save_ai_cfg({"model": m})
        return lit_json({"ok": True, "model": m, "cfg": ai.masked_cfg()})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)
