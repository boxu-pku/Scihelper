# -*- coding: utf-8 -*-
"""trash.py — 文献回收站（2026-10-26 用户需求：前端删除重复/不需要的文献）。

对标 Zotero 回收站：删除 = PDF（含各主题副本）、配套详解/资料、我的笔记一并
移入 研究文献库\\_文献回收站，同时清理 refs.json / userdata.json 的记录
（快照登记在回收站 _索引.json，可一键还原）；彻底删除 = 永久移除文件与条目。

设计要点：
- 放在库根而非 文献PDF/ 内：老版浏览器（8765）把 文献PDF/ 子目录当主题扫描，
  库根级 _ 目录对两个版本都不可见（双活兼容）。
- 库内一切以 PDF 文件名（basename）为主键——删除/还原按此联动，迁移清单与
  refs.rename_paper 同口径（题录/userdata/笔记/池核销/引用边/pdftext 缓存）。
- 内容简介.md 条目不动：PDF 移走后条目自然失配隐藏，还原后自动重新配对。
- 阅读记录 read_log 保留（成就历史，快照里也不动）。
"""
from backend import config
import json
import os
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from backend.domain.refs import _lib_path   # 库内相对路径 → 受限绝对路径（越界返回 None）

LIB_ROOT = str(config.library_root()) + os.sep
TRASH_DIR = os.path.join(LIB_ROOT, "_文献回收站")
MANIFEST = os.path.join(TRASH_DIR, "_索引.json")

_lock = threading.RLock()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _load_manifest():
    if not os.path.isfile(MANIFEST):
        return []
    try:
        with open(MANIFEST, "r", encoding="utf-8") as f:
            m = json.load(f)
        return m if isinstance(m, list) else []
    except (OSError, json.JSONDecodeError):
        return []   # 索引损坏：按空回收站处理（文件仍在回收站目录，可手工找回）


def _save_manifest(entries):
    os.makedirs(TRASH_DIR, exist_ok=True)
    tmp = MANIFEST + ".tmp"
    Path(tmp).write_text(json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, MANIFEST)


def _trash_file(name):
    """回收站内文件名 → 受限绝对路径（防索引被篡改后越界删除）。"""
    full = os.path.realpath(os.path.join(TRASH_DIR, str(name or "")))
    root = os.path.realpath(TRASH_DIR)
    if not full.startswith(root + os.sep):
        raise ValueError("回收站路径非法: " + str(name))
    return full


# ---------------------------------------------------------------- 删除入站

def delete_paper(fn):
    """删除一篇文献（按 PDF 文件名主键）入回收站。返回摘要 dict。

    同名文件存在于多个主题时，全部物理副本一并移入；refs/userdata 记录弹出
    前先快照。文件被占用等移动失败直接抛 OSError（调用方提示用户关闭 PDF）。"""
    from backend.domain import data, pdftext, refs, scanner
    fn = os.path.basename(str(fn or "").strip())
    if not fn or fn.startswith("_"):
        raise ValueError("缺少 file 参数")

    scan = scanner.scan_library()
    copies, extras, label, title = [], [], "", ""
    seen = set()
    for t in scan["topics"]:
        for p in t["papers"]:
            if p.get("file") != fn:
                continue
            if not label:
                label = ((p.get("author_year") or "") + " " + (p.get("keywords") or "")[:60]).strip()
                title = (p.get("ref") or {}).get("title") or ""
            path = p.get("path") or ""
            if path and path not in seen:
                seen.add(path)
                copies.append({"path": path, "topic": t["id"],
                               "is_thesis": bool(p.get("is_thesis"))})
            folder = path.rsplit("/", 1)[0] if "/" in path else ""
            names = ([p["detail"]] if p.get("detail") else []) \
                + [e.get("file") for e in (p.get("extra") or [])]
            for name in names:
                rel = (folder + "/" + str(name)) if folder else str(name)
                if rel not in seen:
                    seen.add(rel)
                    extras.append({"path": rel})
    refs_doc = refs.load()
    if not copies and fn not in refs_doc["files"]:
        raise ValueError("库内不存在该文件: " + fn)
    if not title:
        title = (refs_doc["files"].get(fn) or {}).get("title") or ""   # scan 未合并题录，题名从 refs.json 取

    ts = time.strftime("%Y%m%d_%H%M%S")
    with _lock:
        os.makedirs(TRASH_DIR, exist_ok=True)
        # 物理文件：PDF 副本 + 配套详解/资料（trash_name = 时间戳_序号_原名，天然防冲突）
        for i, c in enumerate(copies):
            src = _lib_path(c["path"])
            if not src or not os.path.isfile(src):
                c["missing"] = True   # 扫描快照与磁盘不一致：标记后仍继续清数据
                continue
            c["trash_name"] = "%s_%d_%s" % (ts, i, os.path.basename(c["path"]))
            os.replace(src, _trash_file(c["trash_name"]))
        for j, x in enumerate(extras):
            src = _lib_path(x["path"])
            if not src or not os.path.isfile(src):
                continue
            x["trash_name"] = "%s_x%d_%s" % (ts, j, os.path.basename(x["path"]))
            os.replace(src, _trash_file(x["trash_name"]))

        # refs.json：题录快照弹出 + 失败 DOI 队列清理
        refs_snap = None
        with refs._lock:
            doc = refs.load()
            if fn in doc["files"]:
                refs_snap = doc["files"].pop(fn)
            pd = [p for p in doc.get("pending_dois", []) if not p or p[0] != fn]
            if refs_snap is not None or len(pd) != len(doc.get("pending_dois", [])):
                doc["pending_dois"] = pd
                refs._save_locked(doc)

        # userdata.json：元数据快照弹出 + 引用边/池核销联动
        ud_snap = None
        edge_snap = {}   # 以 fn 为端点的确认引用边 + 忽略对（还原时回填）
        edge_ig_snap = []
        with data._lock:
            u = data.load()
            if fn in u["papers"]:
                ud_snap = u["papers"].pop(fn)
            touched = ud_snap is not None
            links = u.setdefault("citation_links", {})
            if fn in links:
                edge_snap[fn] = list(links[fn])
                links.pop(fn)
                touched = True
            for k in list(links):
                if fn in (links[k] or []):
                    edge_snap[k] = [x for x in links[k] if x == fn]
                    links[k] = [x for x in links[k] if x != fn]
                    if not links[k]:
                        links.pop(k)
                    touched = True
            ig = u.setdefault("citation_ignored", [])
            newig, edge_ig_snap = [], []
            for pair in ig:
                if fn in (pair or []):
                    edge_ig_snap.append(list(pair or []))
                else:
                    newig.append(pair)
            if len(newig) != len(ig):
                u["citation_ignored"] = newig
                touched = True
            for e in u.get("pool", []):
                efile = str(e.get("file") or "")
                if efile == fn or os.path.basename(efile.replace("\\", "/")) == fn:
                    e["file"] = ""
                    e["status"] = "pending"   # 文献已删：池条目回到待处理
                    e["updated"] = _now()
                    touched = True
            if touched:
                data._save_locked(u)

        # 我的笔记文件 → 回收站（失败不阻断删除）
        note_trash = ""
        note_fp = data.note_path(fn)
        if os.path.isfile(note_fp):
            note_trash = "%s_note_%s" % (ts, os.path.basename(note_fp))
            try:
                os.replace(note_fp, _trash_file(note_trash))
            except OSError:
                note_trash = ""

        # pdftext 全文索引缓存随路径失效（下次构建自动重抽）
        for c in copies:
            try:
                cp = pdftext._cache_path(c["path"])
                if os.path.isfile(cp):
                    os.remove(cp)
            except Exception:
                pass

        entries = _load_manifest()
        entries.insert(0, {
            "ts": ts, "file": fn, "deleted_at": _now(),
            "label": label or fn, "title": title,
            "copies": copies, "extras": extras, "note": note_trash,
            "refs": refs_snap, "userdata": ud_snap,
            "cite_edges": edge_snap, "cite_ignored": edge_ig_snap,
        })
        _save_manifest(entries)
    return {"ok": True, "file": fn, "copies": len(copies),
            "moved": sum(1 for c in copies if c.get("trash_name")),
            "in_trash": len(entries)}


# ---------------------------------------------------------------- 列表 / 还原 / 彻底删除

def list_entries():
    with _lock:
        entries = _load_manifest()
    out = []
    for e in entries:
        out.append({
            "ts": e.get("ts", ""), "file": e.get("file", ""),
            "label": e.get("label") or e.get("file", ""),
            "title": e.get("title", ""),
            "deleted_at": e.get("deleted_at", ""),
            "topics": sorted({c.get("topic", "") for c in e.get("copies", []) if c.get("topic")}),
            "copies": len(e.get("copies", [])),
            "extras": len([x for x in e.get("extras", []) if x.get("trash_name")]),
            "has_note": bool(e.get("note")),
        })
    return {"entries": out, "count": len(out)}


def count():
    with _lock:
        return len(_load_manifest())


def restore(ts):
    """还原一条回收站条目：文件回原位（目标被占则改名 _还原N）+ 记录回填
    （仅当键位空闲——删除后同名文献重新入库的不覆盖）。"""
    from backend.domain import data, refs
    ts = str(ts or "")
    with _lock:
        entries = _load_manifest()
        ent = next((e for e in entries if e.get("ts") == ts), None)
        if ent is None:
            raise ValueError("回收站条目不存在: " + ts)
        fn = ent.get("file", "")
        alt_n = 0
        restored = []

        def _back(trash_name, dst):
            nonlocal alt_n
            src = _trash_file(trash_name)
            if not os.path.isfile(src):
                return
            if os.path.exists(dst):
                alt_n += 1
                stem, ext = os.path.splitext(os.path.basename(dst))
                dst = os.path.join(os.path.dirname(dst), "%s_还原%d%s" % (stem, alt_n, ext))
            shutil.move(src, dst)
            restored.append(os.path.relpath(dst, LIB_ROOT).replace("\\", "/"))

        for c in ent.get("copies", []):
            if not c.get("trash_name") or not c.get("path"):
                continue
            dst = _lib_path(c["path"])
            if dst is None:
                continue   # 原路径异常（越界数据）：该副本留在回收站
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            _back(c["trash_name"], dst)
        for x in ent.get("extras", []):
            if x.get("trash_name") and x.get("path"):
                dst = _lib_path(x["path"])
                if dst is not None:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    _back(x["trash_name"], dst)
        if ent.get("note") and fn:
            ndst = data.note_path(fn)
            os.makedirs(os.path.dirname(ndst), exist_ok=True)
            _back(ent["note"], ndst)

        if ent.get("refs") and fn:
            with refs._lock:
                doc = refs.load()
                if fn not in doc["files"]:
                    doc["files"][fn] = ent["refs"]
                    refs._save_locked(doc)
                    refs.ensure_citekeys(doc)
        if ent.get("userdata") and fn:
            with data._lock:
                u = data.load()
                if fn not in u["papers"]:
                    u["papers"][fn] = ent["userdata"]
                    data._save_locked(u)
        # 引用边/忽略对回填（合并语义：不覆盖还原期间新确认的边）
        if ent.get("cite_edges") or ent.get("cite_ignored"):
            with data._lock:
                u = data.load()
                links = u.setdefault("citation_links", {})
                for k, v in (ent.get("cite_edges") or {}).items():
                    lst = links.setdefault(k, [])
                    for x in v or []:
                        if x not in lst:
                            lst.append(x)
                ig = u.setdefault("citation_ignored", [])
                for pair in ent.get("cite_ignored") or []:
                    if list(pair) not in ig:
                        ig.append(list(pair))
                data._save_locked(u)

        entries = [e for e in entries if e.get("ts") != ts]
        _save_manifest(entries)
    return {"ok": True, "file": fn, "restored": restored, "in_trash": len(entries)}


def _purge_entry(ent):
    removed = 0
    names = [c.get("trash_name") for c in (ent.get("copies") or []) + (ent.get("extras") or [])]
    names.append(ent.get("note"))
    for n in names:
        if not n:
            continue
        try:
            fp = _trash_file(n)
            if os.path.isfile(fp):
                os.remove(fp)
                removed += 1
        except OSError:
            pass   # 单个文件被占用：跳过（条目仍移除，残留文件可手工清理）
    return removed


def purge(ts):
    """彻底删除一条回收站条目（文件永久删除，不可恢复）。"""
    with _lock:
        entries = _load_manifest()
        ent = next((e for e in entries if e.get("ts") == ts), None)
        if ent is None:
            raise ValueError("回收站条目不存在: " + str(ts))
        removed = _purge_entry(ent)
        entries = [e for e in entries if e.get("ts") != ts]
        _save_manifest(entries)
    return {"ok": True, "removed_files": removed, "in_trash": len(entries)}


def purge_all():
    with _lock:
        entries = _load_manifest()
        removed = sum(_purge_entry(e) for e in entries)
        _save_manifest([])
    return {"ok": True, "removed_entries": len(entries), "removed_files": removed, "in_trash": 0}
