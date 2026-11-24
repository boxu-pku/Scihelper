"""backend/routers/api_get.py — 全部 GET API（自老版 app.py do_GET 平移，P1）。

响应经 lit_json 逐字节复刻老版；每个端点函数体对应老版 handler 分支，
仅参数获取方式改为 Starlette query_params（qp 等价取值）。
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from urllib.parse import unquote

from fastapi import APIRouter, Request, Response

from backend import watchdog
from backend.domain import citedoi, data, excerpts, export as export_mod, journal, pdftext, refs, scanner, trash
from backend.litjson import lit_json, qp
from backend.safepath import safe_any_path

router = APIRouter()


@router.post("/api/watchdog")
async def api_watchdog():
    watchdog.beat()
    return lit_json({"ok": True})


@router.get("/api/watchdog")
def api_watchdog_status():
    return lit_json(watchdog.status())


@router.get("/api/ping")
def api_ping():
    return lit_json({"ok": True})


@router.get("/api/data")
def api_data():
    """审计 C1 防护 + O3 瘦身口径与老版一致：锁内 dumps、池移除、intro 截 260、related 剥离。"""
    scan = refs.merge_into_scan(data.merge_into_scan(scanner.scan_library()))
    scan["trash_count"] = trash.count()   # 2026-10-26：侧栏回收站徽标
    scan.pop("pool", None)
    for t in scan["topics"]:
        for p in t["papers"]:
            p.pop("related", None)
            iv = p.get("intro") or ""
            if len(iv) > 260:
                p["intro"] = iv[:260] + "…（详见内容简介）"
    with refs._lock, data._lock:
        body = json.dumps(scan, ensure_ascii=False)
    return Response(content=body, media_type="application/json; charset=utf-8")


@router.get("/api/pool")
def api_pool():
    scan = data.merge_into_scan(scanner.scan_library())
    with data._lock:
        body = json.dumps({"pool": scan.get("pool", []),
                           "pool_pending": scan.get("pool_pending", 0),
                           "pool_archived": scan.get("pool_archived", 0)},
                          ensure_ascii=False)
    return Response(content=body, media_type="application/json; charset=utf-8")


@router.get("/api/study")
def api_study():
    return lit_json(scanner.scan_study_materials())


@router.get("/api/refs")
def api_refs():
    if not refs.load()["files"]:
        refs.build_offline()
    doc = refs.snapshot()   # 验收 M4：锁内深拷贝
    return lit_json({"files": doc["files"], "stats": refs.stats()})


@router.get("/api/refs/progress")
def api_refs_progress():
    return lit_json(refs.enrich_status())


@router.get("/api/refs/missing")
def api_refs_missing():
    return lit_json(refs.missing_list())


@router.get("/api/refs/dupes")
def api_refs_dupes():
    return lit_json(refs.dupes_list())


@router.get("/api/trash")
def api_trash():
    """文献回收站清单（2026-10-26：前端删除/还原/彻底删除）。"""
    return lit_json(trash.list_entries())


@router.get("/api/ui")
def api_ui():
    """外观设置（2026-10-27：localStorage 在 WebView2 不持久，配色/明暗/视图存后端）。"""
    return lit_json(data.get_ui())


@router.get("/api/cites")
def api_cites():
    """引用建议边 + DOI 精确引用边（2026-11-04 移植老版 citedoi）。
    DOI 已实测的对子从建议边剔除（事实优先，不再需要用户确认）。"""
    doi_edges = citedoi.edges()
    doi_pairs = {(e["src"], e["dst"]) for e in doi_edges}
    suggest = [e for e in data.filter_cite_suggest(scanner.citation_suggestions_cached())
               if (e["src"], e["dst"]) not in doi_pairs]
    return lit_json({"citation_suggest": suggest, "citation_doi": doi_edges})


@router.get("/api/note")
def api_note_get(request: Request):
    fn = os.path.basename(qp(request.query_params, "file"))
    if not fn:
        return lit_json({"error": "缺少 file 参数"}, 400)
    return lit_json({"file": fn, "text": data.read_note(fn)})


@router.get("/api/search")
def api_search(request: Request):
    q = qp(request.query_params, "q")
    # 2026-11-07：file_results 全库文件名检索（学习资料等任意类型文件可搜）；
    # PDF 全文（pdf=1）范围同步扩到全库已缓存 PDF
    out = {"query": q, "results": scanner.search(q),
           "file_results": scanner.filename_search(q), "excerpt_results": excerpts.search(q)}
    if qp(request.query_params, "pdf") == "1":
        pdf_hits, uncached = pdftext.search(q)
        out["pdf_results"] = pdf_hits
        out["pdf_uncached"] = uncached
    return lit_json(out)


@router.get("/api/pdftext/status")
def api_pdftext_status():
    st = pdftext.status()
    st.update(pdftext.cache_stats())
    return lit_json(st)


@router.get("/api/md")
def api_md(request: Request):
    rel = qp(request.query_params, "path")
    full = safe_any_path(rel)
    if not full or not os.path.isfile(full):
        return lit_json({"error": "文件不存在或越界"}, 404)
    try:
        text = open(full, "r", encoding="utf-8", errors="ignore").read()
    except OSError as e:
        return lit_json({"error": str(e)}, 500)
    return lit_json({"path": rel, "text": text})


@router.get("/api/knowledge")
def api_knowledge():
    out = []
    for d in data.list_knowledge_dirs():
        group = {"dir": d, "files": []}
        for root, dirs, names in os.walk(d):
            dirs[:] = sorted(x for x in dirs if not x.startswith("."))
            for n in sorted(names):
                if n.lower().endswith((".md", ".png", ".jpg", ".svg", ".gif")):
                    fp = os.path.join(root, n)
                    group["files"].append({
                        "name": n,
                        "path": fp.replace("\\", "/"),
                        "rel": os.path.relpath(fp, d).replace("\\", "/"),
                        "mtime": datetime.fromtimestamp(os.path.getmtime(fp)).strftime("%Y-%m-%d %H:%M"),
                    })
        out.append(group)
    return lit_json({"dirs": out})


@router.get("/api/export/list")
def api_export_list():
    out = []
    if os.path.isdir(export_mod.EXPORT_DIR):
        for f in sorted(os.listdir(export_mod.EXPORT_DIR), reverse=True):
            fp = os.path.join(export_mod.EXPORT_DIR, f)
            if os.path.isfile(fp):
                st = os.stat(fp)
                out.append({"file": f, "size": st.st_size,
                            "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")})
    return lit_json({"files": out[:60]})


@router.get("/api/export")
def api_export(request: Request):
    try:
        return lit_json(_do_export(request.query_params))
    except (ValueError, OSError) as e:
        return lit_json({"ok": False, "error": str(e)}, 400)


def _do_export(params) -> dict:
    """P2 导出核心（自老版 _do_export 平移）：范围筛选 → 写出器 → 落盘 导出\\。"""
    fmt = qp(params, "format", "bib")
    files_f = [f for f in qp(params, "files").split("::") if f]
    topics_f = set(t for t in qp(params, "topics").split(",") if t)
    try:
        minstars = int(qp(params, "minstars") or 0)
    except ValueError:
        minstars = 0
    status_f = qp(params, "status")
    tag_f = qp(params, "tag")
    queue_f = qp(params, "queue") == "1"
    verified_f = qp(params, "verified") == "1"
    has_filter = (topics_f or minstars or status_f or tag_f or queue_f or verified_f)
    if files_f:
        has_filter = True
    scan = refs.merge_into_scan(data.merge_into_scan(scanner.scan_library()))
    doc = refs.snapshot()["files"]
    items, skipped, seen = [], 0, set()
    for t in scan["topics"]:
        for p in t["papers"]:
            fn = p["file"]
            if p.get("is_sm") or p.get("is_dup") or fn in seen:
                continue
            seen.add(fn)
            if has_filter:
                if files_f:
                    if fn not in files_f:
                        continue
                if topics_f and p.get("topic") not in topics_f:
                    continue
                if minstars and (p.get("rating") or 0) < minstars:
                    continue
                if status_f and (p.get("status") or "") != status_f:
                    continue
                if tag_f and tag_f not in (p.get("tags") or []):
                    continue
                if queue_f and not p.get("queued"):
                    continue
                if verified_f and not (p.get("ref") or {}).get("verified"):
                    continue
            rec = doc.get(fn)
            if not rec or not (rec.get("title") or rec.get("doi")):
                skipped += 1
                continue
            items.append((fn, rec, p.get("path", ""), p))
    if not items:
        raise ValueError("范围内没有可导出的题录（先在待办页跑离线解析/联网补全）")
    if fmt == "bib":
        content = export_mod.bibtex([(a, b, c) for a, b, c, _ in items])
        ext = "bib"
    elif fmt == "ris":
        meta = {fn: {"tags": p.get("tags") or [], "comment": p.get("comment") or ""}
                for fn, _, _, p in items}
        content = export_mod.ris([(a, b, c) for a, b, c, _ in items], meta=meta)
        ext = "ris"
    elif fmt == "json":
        content = json.dumps(export_mod.csl_items([(a, b, c) for a, b, c, _ in items]),
                             ensure_ascii=False, indent=1)
        ext = "json"
    else:
        raise ValueError("未知格式: " + fmt)
    name = qp(params, "name") or ("文献库导出_" + datetime.now().strftime("%Y%m%d_%H%M"))
    if not name.endswith("." + ext):
        name += "." + ext
    fp, safe, nbytes = export_mod.write_text(name, content)
    return {"count": len(items), "skipped": skipped, "format": fmt,
            "content": content if len(content) < 400000 else None,
            "file": safe, "bytes": nbytes}


@router.get("/api/journal")
def api_journal_list():
    return lit_json(journal.list_topics())


@router.get("/api/journal/timeline")
def api_journal_timeline():
    """跨主题条目时间线（2026-11-02 探索笔记升级，参考 ResearchNotebook 日志流）。"""
    return lit_json(journal.timeline())


@router.get("/api/journal/file")
def api_journal_file(request: Request):
    fn = os.path.basename(qp(request.query_params, "name"))
    snapshot = journal.topic_snapshot(fn)
    if snapshot["text"] is None:
        return lit_json({"error": "主题不存在"}, 404)
    return lit_json(snapshot)


@router.get("/api/journal/search")
def api_journal_search(request: Request):
    q = qp(request.query_params, "q")
    return lit_json({"query": q, "results": journal.search(q)})
