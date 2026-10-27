"""backend/routers/tasks.py — 手动待办（2026-10-27 待办页重制）。

数据在 userdata.json tasks[]（与老版/速记同源，双活互见）。
分类两类：daily 日常事务 / research 科研任务；紧急度 0/1/2；截止 YYYY-MM-DD 可选。
"""
from __future__ import annotations

import os
from datetime import date

from fastapi import APIRouter, Request

from backend import config
from backend.domain import data
from backend.litjson import lit_json

router = APIRouter()


async def _body(request: Request) -> dict:
    import json
    raw = await request.body()
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except UnicodeDecodeError:
        return json.loads(raw.decode("gbk", errors="replace") or "{}")


def _due_stats(tasks: list) -> dict:
    """到期统计（提醒横幅/徽标口径）：未完成且 due <= 今天。"""
    today = date.today().isoformat()
    open_t = [t for t in tasks if not t.get("done")]
    due_today = sum(1 for t in open_t if t.get("due") == today)
    overdue = sum(1 for t in open_t if t.get("due") and t["due"] < today)
    return {"today": today, "due_today": due_today, "overdue": overdue}


@router.get("/api/tasks")
def api_tasks():
    with data._lock:
        tasks = list(data.load().get("tasks", []))
    return lit_json({"tasks": tasks, **_due_stats(tasks)})


@router.post("/api/tasks")
async def api_tasks_post(request: Request):
    try:
        b = await _body(request)
        act = b.get("action")
        if act == "add":
            if not str(b.get("text") or "").strip():
                raise ValueError("待办内容为空")
            t = data.task_add(b.get("text"), b.get("cat") or "daily",
                              b.get("urgency") or 0, b.get("due") or "",
                              b.get("note") or "")
        elif act == "update":
            if not b.get("id"):
                raise ValueError("缺少 id")
            data.task_update(str(b["id"]), b.get("patch") or {})
        elif act == "toggle":
            if not b.get("id"):
                raise ValueError("缺少 id")
            data.task_toggle(str(b["id"]))
        elif act == "remove":
            if not b.get("id"):
                raise ValueError("缺少 id")
            data.task_remove(str(b["id"]))
        else:
            raise ValueError("未知操作: " + str(act))
        with data._lock:
            tasks = list(data.load().get("tasks", []))
        return lit_json({"ok": True, "tasks": tasks, **_due_stats(tasks)})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.get("/api/browse")
def api_browse(request: Request):
    """库内目录浏览（待办结果链接选择器用）：列一层子目录与文件。"""
    from urllib.parse import unquote
    from backend.safepath import safe_realpath
    rel = unquote(str(request.query_params.get("path") or "")).replace("\\", "/")
    full = safe_realpath(rel)
    if not full or not os.path.isdir(full):
        return lit_json({"error": "目录不存在或越界"}, 404)
    root = str(config.library_root())
    dirs, files = [], []
    try:
        names = sorted(os.listdir(full))
    except OSError as e:
        return lit_json({"error": str(e)}, 500)
    for n in names:
        if n.startswith("."):
            continue
        fp = os.path.join(full, n)
        rel_now = os.path.relpath(fp, root).replace("\\", "/")
        if os.path.isdir(fp):
            dirs.append({"name": n, "path": rel_now})
        elif os.path.isfile(fp):
            st = os.stat(fp)
            files.append({"name": n, "path": rel_now, "size": st.st_size})
    return lit_json({"current": rel, "dirs": dirs[:200], "files": files[:300],
                     "truncated": len(dirs) > 200 or len(files) > 300})
