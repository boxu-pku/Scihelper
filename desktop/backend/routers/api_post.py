"""backend/routers/api_post.py — 全部 POST API（自老版 app.py do_POST 平移，P1）。

老版语义：写接口可返回 dict（如 journal/save 冲突详情），否则统一 {"ok": true}；
错误 (ValueError, OSError) → 500 {"ok": false, "error"}。全部保留。
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool

from backend.domain import data, intake, journal, note_bundle, pdftext, reader, refs, scanner, trash
from backend.domain.export import write_text as export_write_text
from backend.litjson import lit_json

router = APIRouter()


async def _body(request: Request) -> dict:
    raw = await request.body()
    if not raw:
        return {}
    import json
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:   # 容错：个别客户端按 GBK 发送（老版同款）
        text = raw.decode("gbk", errors="replace")
    return json.loads(text or "{}")


@router.post("/api/meta")
async def api_meta(request: Request):
    try:
        body = await _body(request)
        fn = os.path.basename(str(body.get("file") or ""))
        if not fn:
            raise ValueError("缺少 file 参数")
        data.update_paper(fn, body.get("patch") or {})
        return lit_json({"ok": True})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/note")
async def api_note_post(request: Request):
    try:
        body = await _body(request)
        fn = os.path.basename(str(body.get("file") or ""))
        if not fn:
            raise ValueError("缺少 file 参数")
        data.save_note(fn, body.get("text") or "", base_text=body.get("base_text"))
        return lit_json({"ok": True})
    except data.NoteChanged as e:
        return lit_json({"ok": False, "error": str(e), "conflict": True}, 409)
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/quicknote")
async def api_quicknote(request: Request):
    try:
        body = await _body(request)
        if body.get("remove"):
            data.remove_quick_note(body["remove"])
        elif body.get("resolve"):
            data.resolve_quick_note(body["resolve"], body.get("resolution") or "")
        elif body.get("answer"):
            data.answer_quick_note(body["answer"], body.get("text") or "")
        elif body.get("followup"):
            data.add_follow_up(body["followup"], body.get("text") or "")
        else:
            text = str(body.get("text") or "").strip()
            if text:
                data.add_quick_note(text, body.get("kind") or "note")
        return lit_json({"ok": True})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/wishlist")
async def api_wishlist(request: Request):
    try:
        body = await _body(request)
        if body.get("remove"):
            data.remove_wishlist(body["remove"])
        else:
            text = str(body.get("text") or "").strip()
            if text:
                data.add_wishlist(text)
        return lit_json({"ok": True})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/pool")
async def api_pool_post(request: Request):
    try:
        body = await _body(request)
        if body.get("purge_low"):
            data.purge_low_relevance()
            return lit_json({"ok": True})
        # 2026-11-24（0.9.6）：老候选归档 / 一键撤销归档（只打 archived 标记，不删数据）
        if "archive_stale" in body:
            days = body.get("archive_stale")
            res = data.archive_stale(0 if days is True else int(days or 0))
            res["ok"] = True
            return lit_json(res)
        if body.get("unarchive_all"):
            res = data.unarchive_all()
            res["ok"] = True
            return lit_json(res)
        if isinstance(body.get("add"), list):
            data.add_pool_entries(body["add"])
            return lit_json({"ok": True})
        # 2026-11-30：池里补齐中文标题（老条目一次性回填；AI 不可用时如实返回 0 条）
        if body.get("fill_cn"):
            from backend.domain import literature
            res = await run_in_threadpool(literature.fill_missing_titles_cn,
                                          int(body.get("limit") or 80))
            res["ok"] = True
            return lit_json(res)
        pid = str(body.get("id") or "")
        if not pid:
            raise ValueError("缺少 id 参数")
        data.update_pool_entry(pid, body)
        return lit_json({"ok": True})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/pool/fetch")
async def api_pool_fetch(request: Request):
    """池条目一键取全文：OA 三通道（arXiv → Europe PMC → Unpaywall）下载，
    落 文献PDF/_待分类 → 建题录 → 按 DOI 核销池条目。

    下载是阻塞 IO，一条 10–30 秒，必须丢线程池，否则整个后端的请求事件循环全卡住。
    """
    try:
        body = await _body(request)
        pid = str(body.get("id") or "")
        if not pid:
            raise ValueError("缺少 id 参数")
        from backend.domain import literature
        res = await run_in_threadpool(literature.fetch_entry_pdf, pid,
                                      bool(body.get("online", True)))
        return lit_json(res)
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/readlog")
async def api_readlog(request: Request):
    try:
        body = await _body(request)
        fn = os.path.basename(str(body.get("file") or ""))
        if not fn:
            raise ValueError("缺少 file 参数")
        data.complete_reading(fn, body.get("title") or "", body.get("topic") or "")
        return lit_json({"ok": True})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/author")
async def api_author(request: Request):
    try:
        body = await _body(request)
        name = str(body.get("name") or "").strip()
        if not name:
            raise ValueError("缺少 name 参数")
        data.follow_author(name, bool(body.get("follow", True)))
        return lit_json({"ok": True})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/cite")
async def api_cite(request: Request):
    try:
        body = await _body(request)
        src = os.path.basename(str(body.get("src") or ""))
        dst = os.path.basename(str(body.get("dst") or ""))
        if not src or not dst:
            raise ValueError("缺少 src/dst 参数")
        if body.get("ignore"):
            data.ignore_citation(src, dst)
        else:
            data.toggle_citation(src, dst, bool(body.get("on", True)))
        return lit_json({"ok": True})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/kdir")
async def api_kdir(request: Request):
    try:
        body = await _body(request)
        if body.get("remove"):
            data.remove_knowledge_dir(str(body.get("path") or ""))
        else:
            data.add_knowledge_dir(str(body.get("path") or ""))
        return lit_json({"ok": True})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


# ------------------------------------------------ 探索笔记（journal ×6）

@router.post("/api/journal/append")
async def api_journal_append(request: Request):
    try:
        body = await _body(request)
        journal.append_entry(str(body.get("topic") or ""), body.get("title"),
                             body.get("body"), str(body.get("source") or "ai"),
                             fn=str(body.get("file") or "") or None)
        return lit_json({"ok": True})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/journal/export")
def api_journal_export(name: str):
    snapshot = journal.topic_snapshot(name)
    if snapshot["text"] is None:
        return lit_json({"error": "找不到这篇探索笔记"}, 404)
    try:
        return lit_json(note_bundle.write_bundle(os.path.splitext(snapshot["name"])[0], snapshot["text"]))
    except (OSError, ValueError, RuntimeError, reader.AttachmentUnavailable) as err:
        return lit_json({"error": str(err)}, 409)


@router.post("/api/journal/create")
async def api_journal_create(request: Request):
    try:
        body = await _body(request)
        fn = journal.create_topic(str(body.get("topic") or ""), blank=body.get("blank") is True)
        return lit_json({"ok": True, "file": fn})   # 2026-11-02：带文件名（模板新建要接着写入/打开）
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/journal/save")
async def api_journal_save(request: Request):
    try:
        body = await _body(request)
        return lit_json(journal.save_topic(str(body.get("name") or ""), body.get("text"),
                                           body.get("base_mtime"), bool(body.get("force"))))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/journal/rename")
async def api_journal_rename(request: Request):
    try:
        body = await _body(request)
        return lit_json(journal.rename_title(str(body.get("name") or ""), body.get("title")))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/journal/rename-file")
async def api_journal_rename_file(request: Request):
    """改文件名（免标题新建的首存自动落名；附件目录随迁）。"""
    try:
        body = await _body(request)
        return lit_json(journal.rename_file(str(body.get("name") or ""), str(body.get("title") or "")))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/journal/delete")
async def api_journal_delete(request: Request):
    try:
        body = await _body(request)
        return lit_json(journal.delete_topic(str(body.get("name") or "")))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/journal/paste-image")
async def api_journal_paste_image(request: Request):
    try:
        body = await _body(request)
        return lit_json(journal.save_paste_image(str(body.get("name") or ""), body.get("dataURL")))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


# ------------------------------------------------ 题录 / 导出 / 检索基建

@router.post("/api/refs")
async def api_refs_post(request: Request):
    try:
        body = await _body(request)
        fn = os.path.basename(str(body.get("file") or ""))
        if not fn:
            raise ValueError("缺少 file 参数")
        if fn not in refs.load()["files"]:   # 验收 m4：幻影记录防护
            phd_files, _ = scanner.scan_phd()
            topics = scanner.scan_topics(phd_files)
            if not any(p["file"] == fn for t in topics for p in t["papers"]):
                raise ValueError("库内不存在该文件: " + fn)
        return lit_json(refs.update(fn, body.get("patch") or {}))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/refs/build")
async def api_refs_build(request: Request):
    try:
        body = await _body(request)
        return lit_json(refs.build_offline(force=bool(body.get("force"))))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/refs/enrich")
async def api_refs_enrich(request: Request):
    try:
        body = await _body(request)
        files = body.get("files")
        return lit_json(refs.start_enrich(files if isinstance(files, list) else None,
                                          use_pdf=bool(body.get("pdf", True)),
                                          online=bool(body.get("online", True))))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/export/save")
async def api_export_save(request: Request):
    try:
        body = await _body(request)
        name = str(body.get("name") or "").strip()
        text = str(body.get("text") or "")
        if not name or not text.strip():
            raise ValueError("缺少 name/text")
        if not name.endswith(".md"):
            name += ".md"
        fp, safe, nbytes = export_write_text(name, text)
        return lit_json({"file": safe, "bytes": nbytes})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/pdftext/build")
async def api_pdftext_build(request: Request):
    try:
        await _body(request)   # 触发 GBK 容错解析（老版同样读 body）
        return lit_json(pdftext.build(background=True))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/intake")
async def api_intake(request: Request):
    try:
        body = await _body(request)
        return lit_json(intake.receive(body.get("name"), body.get("dataURL"),
                                       online=bool(body.get("online", True))))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


@router.post("/api/rename")
async def api_rename(request: Request):
    try:
        body = await _body(request)
        return lit_json(refs.rename_paper(str(body.get("file") or ""), str(body.get("to") or ""), body.get("path")))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)


# ------------------------------------------------ 文献回收站（2026-10-26 用户需求）

@router.post("/api/paper/delete")
async def api_paper_delete(request: Request):
    try:
        body = await _body(request)
        return lit_json(trash.delete_paper(str(body.get("file") or "")))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/trash")
async def api_trash_post(request: Request):
    try:
        body = await _body(request)
        if body.get("restore"):
            return lit_json(trash.restore(body["restore"]))
        if body.get("purge_all"):
            return lit_json(trash.purge_all())
        if body.get("purge"):
            return lit_json(trash.purge(body["purge"]))
        raise ValueError("缺少 restore/purge/purge_all 参数")
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/ui")
async def api_ui_post(request: Request):
    """外观设置持久化（2026-10-27）：{theme?, palette?, cardView?} 白名单更新。
    附审计日志 data/desktop/ui.log——曾发生"改色未落盘"疑案，留证据链。"""
    try:
        body = await _body(request)
        if not any(k in body for k in ("theme", "palette", "cardView", "jlCollapsed", "journalMode")):
            raise ValueError("缺少 theme/palette/cardView/jlCollapsed/journalMode 参数")
        ui = data.set_ui(body)
        try:
            import time as _time
            from backend import config
            logf = config.desktop_data_dir() / "ui.log"
            kept = {k: body[k] for k in ("theme", "palette", "cardView") if k in body}
            with logf.open("a", encoding="utf-8") as f:
                f.write(_time.strftime("%Y-%m-%d %H:%M:%S")
                        + " POST " + repr(kept) + " -> " + repr(ui) + "\n")
        except Exception:
            pass
        return lit_json({"ok": True, "ui": ui})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


@router.post("/api/float")
async def api_float():
    """从软件内启动待办悬浮小窗（2026-10-27）：detached 拉起 launcher --float。
    悬浮窗自连本服务；已是悬浮窗进程时由前端禁用入口（防套娃）。"""
    try:
        import subprocess
        from backend import platform
        platform.popen_detached(platform.launcher_command("--float"),
                                cwd=str(platform.launcher_cwd()),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        return lit_json({"ok": True})
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 500)
