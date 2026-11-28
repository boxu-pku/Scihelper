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


@router.get("/api/ai/balance")      # 账户余额/可用性（AI 设置页顶部提示用）
def api_ai_balance():
    return lit_json({"ok": True, "balance": ai.balance(), "warning": ai.preflight()})


def _ensure_config_idle() -> None:
    """长任务中途不换厂商/凭据，避免同一回合前后请求落到不同服务商。"""
    snap = aichat.snapshot_state()
    if snap.get("running") or snap.get("compacting"):
        raise ValueError("AI 正在处理或压缩会话；请完成或停止后再切换厂商/模型")
    if ai.sort_brief().get("running"):
        raise ValueError("收件箱梳理批次正在运行；完成后再切换厂商/模型")


@router.post("/api/ai/config")
async def api_ai_config_post(request: Request):
    try:
        b = await _body(request)
        if not isinstance(b, dict):
            raise ValueError("请求体必须是对象")
        _ensure_config_idle()
        config.save_ai_cfg(b)
        return lit_json({"ok": True, "cfg": ai.masked_cfg()})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ai/test")
async def api_ai_test():
    from starlette.concurrency import run_in_threadpool   # LLM 调用是同步长活
    try:
        r = await run_in_threadpool(ai.test_connection)
        config.remember_ai_models(r.get("models") or [])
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
        # 收件箱页面直接启动的批次同样把结果送回对话并自动汇报
        return lit_json({"ok": True, "status": ai.start_sort(
            eids, str(b.get("depth") or "full"), notify=aichat.on_sort_done,
            sid=aichat.active_session_id())})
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


@router.post("/api/ai/chat/stop")   # 停止当前回合（2026-11-23：工具预算放宽后的配套刹车）
async def api_ai_chat_stop():
    try:
        return lit_json({"ok": True, **aichat.stop()})
    except ValueError as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.get("/api/ai/activity")   # 顶栏「✨ AI 助手」徽标（2026-11-24）：轻量，供前端高频轮询
def api_ai_activity():
    return lit_json({"ok": True, **aichat.activity_snapshot(), "sort": ai.sort_brief()})


@router.get("/api/ai/live")   # 流式增量快照（2026-11-24）：前端 200ms 轮询，seq 未变就不重渲染
def api_ai_live():
    return lit_json({"ok": True, **aichat.live_snapshot()})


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

@router.get("/api/ai/models")   # 输入框下方模型下拉：全部已保存厂商分组＋当前厂商在线刷新
def api_ai_models():   # sync 端点已在 FastAPI 线程池——直接调，勿再包 run_in_threadpool
    cur = config.ai_cfg()
    try:
        found = list(ai.list_models())   # /models 尽力而为；失败不清空任何已保存目录
        config.remember_ai_models(found, cur.get("profile_id") or "")
    except Exception:
        pass
    cfg = ai.masked_cfg()
    groups = [{"id": p["id"], "vendor": p["vendor"], "label": p["label"],
               "model": p["model"], "models": p["models"], "configured": p["configured"]}
              for p in cfg["profiles"] if p["configured"]]
    active = next((p for p in cfg["profiles"] if p["id"] == cfg.get("profile_id")), None)
    models = list(active["models"]) if active else []
    cur_model = cfg.get("model") or ""
    if cur_model and cur_model not in models:
        models.append(cur_model)
    return lit_json({"ok": True, "models": models, "current": cur_model,
                     "profile_id": cfg.get("profile_id") or "", "groups": groups})


@router.post("/api/ai/model")
async def api_ai_model(request: Request):
    try:
        b = await _body(request)
        _ensure_config_idle()
        m = str(b.get("model") or "").strip()
        cfg = config.select_ai_model(str(b.get("profile_id") or ""), m)
        return lit_json({"ok": True, "model": m, "profile_id": cfg["profile_id"], "cfg": ai.masked_cfg()})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)
