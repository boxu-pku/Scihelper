"""backend/routers/inbox.py — 文献收件箱 API（2026-11-01）。

GET  /api/inbox                    → {entries, count}
POST /api/inbox {action:
  add_paths {paths:[绝对路径…]}     系统选择器（可多选）→ 复制进收件箱
  receive    {name, dataURL}       拖拽上传（同页 dataURL）
  add_doi    {doi}                 手输 DOI → Crossref 建档（无 PDF，可后补）
  attach     {id, path}            给条目补 PDF
  update     {id, patch{...}}      题录/主题提示/备注编辑（白名单）
  remove     {id}                  删条目＋收件箱内 PDF
  ai_prompt  {id?}                 生成 AI 详细梳理提示词（单篇/全部）
  zotero_preview {path, attach_dir?}   Zotero 导出文件预检（解析/去重/PDF匹配，只读）
  zotero_import  {path, attach_dir?}   执行导入 → 收件箱建档（source=zotero）
}
"""
from __future__ import annotations

from fastapi import APIRouter, Request

from backend.domain import inbox, zotero
from backend.litjson import lit_json

router = APIRouter()


async def _body(request: Request) -> dict:
    import json
    raw = await request.body()
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except UnicodeDecodeError:
        return json.loads(raw.decode("gbk", errors="replace") or "{}")


@router.get("/api/inbox")
def api_inbox_get():
    inbox.sync_from_folder()   # 对账：手动拷进文件夹的 PDF 也登记（本地快；题录后台补）
    return lit_json({"entries": inbox.list_entries(), "count": inbox.count()})


@router.post("/api/inbox")
async def api_inbox_post(request: Request):
    from starlette.concurrency import run_in_threadpool   # fitz/Crossref 是同步重活（校验报告 P7）
    try:
        b = await _body(request)
        act = b.get("action")
        if act == "add_paths":
            paths = [p for p in (b.get("paths") or []) if isinstance(p, str) and p]
            if not paths:
                raise ValueError("缺少 paths")
            out = []
            for p in paths:
                try:
                    out.append({"ok": True, "entry": await run_in_threadpool(inbox.add_pdf_path, p)})
                except (ValueError, OSError) as e:
                    out.append({"ok": False, "path": str(p), "error": str(e)})
            return lit_json({"ok": all(r["ok"] for r in out), "results": out,
                             "entries": inbox.list_entries(), "count": inbox.count()})
        if act == "receive":
            ent = await run_in_threadpool(inbox.add_pdf_bytes, b.get("name"), b.get("dataURL"))
            return lit_json({"ok": True, "entry": ent,
                             "entries": inbox.list_entries(), "count": inbox.count()})
        if act == "add_doi":
            ent = await run_in_threadpool(inbox.add_doi, b.get("doi"))
            return lit_json({"ok": True, "entry": ent,
                             "entries": inbox.list_entries(), "count": inbox.count()})
        if act == "attach":
            if not b.get("id"):
                raise ValueError("缺少 id")
            ent = await run_in_threadpool(inbox.attach_pdf, b.get("id"), b.get("path"))
            return lit_json({"ok": True, "entry": ent,
                             "entries": inbox.list_entries(), "count": inbox.count()})
        if act == "update":
            if not b.get("id"):
                raise ValueError("缺少 id")
            patch = b.get("patch")
            if patch is None:
                patch = {}
            if not isinstance(patch, dict):   # 校验报告 P5：patch 非对象曾 500
                raise ValueError("patch 必须是对象")
            ent = await run_in_threadpool(inbox.update, b.get("id"), patch)
            return lit_json({"ok": True, "entry": ent,
                             "entries": inbox.list_entries(), "count": inbox.count()})
        if act == "remove":
            if not b.get("id"):
                raise ValueError("缺少 id")
            await run_in_threadpool(inbox.remove, b.get("id"),
                                    bool(b.get("delete_file", True)))
            return lit_json({"ok": True,
                             "entries": inbox.list_entries(), "count": inbox.count()})
        if act == "ai_prompt":
            return lit_json({"ok": True, "prompt": inbox.ai_prompt(b.get("id") or None)})
        if act == "zotero_preview":
            if not b.get("path"):
                raise ValueError("缺少导出文件路径 path")
            r = await run_in_threadpool(zotero.preview, b.get("path"),
                                        str(b.get("attach_dir") or ""))
            return lit_json({"ok": True, **r})
        if act == "zotero_import":
            if not b.get("path"):
                raise ValueError("缺少导出文件路径 path")
            r = await run_in_threadpool(zotero.run_import, b.get("path"),
                                        str(b.get("attach_dir") or ""))
            return lit_json({"ok": True, **r, "entries": inbox.list_entries(),
                             "count": inbox.count()})
        raise ValueError("未知操作: " + str(act))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)
