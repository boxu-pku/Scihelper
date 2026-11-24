# -*- coding: utf-8 -*-
# [P1-2026-10-26] 自老版根目录移植入 backend.domain：路径常量改 config；缓存隔离私有目录；逻辑零改动
"""pdftext.py — PDF 全文文本缓存与检索（2026-10-24 P4）。

- 缓存：data\\pdftext\\<sha256(库内相对路径)>.json，内容 {"mtime": ts, "pages": [页文本…]}；
  PDF mtime 变化即失效重抽（fitz 可选依赖，缺失时优雅降级为空）。
- 构建：build() 后台线程全库抽取（2026-11-07 起范围为全库 PDF：文献PDF/PHD_thesis/
  学习资料/2026lecture/出版图表库等，约 1–3 分钟一次性），进度经 status() 查询。
- 检索：search() 空格分词 AND（与 scanner.search 同语义），返回 {path, page, context, pdf:true}。
  性能口径：当前 246 缓存/26MB 零命中全扫约 0.7s（约 3ms/MB 线性），千篇规模约 3s——
  届时如需更快再引入内存索引。
"""
from backend import config
import hashlib
import json
import os
import re
import threading
from datetime import datetime

APP_DIR = str(config.app_root())
LIB_ROOT = str(config.library_root()) + os.sep
DATA_DIR = os.path.join(APP_DIR, "data")
CACHE_DIR = str(config.desktop_data_dir() / "pdftext")   # 双活隔离：软件私有缓存

_lock = threading.RLock()
_build_state = {"running": False, "total": 0, "done": 0, "errors": 0,
                "started_at": "", "finished_at": ""}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _cache_path(rel):
    key = hashlib.sha256(rel.replace("\\", "/").encode("utf-8")).hexdigest()
    return os.path.join(CACHE_DIR, key + ".json")


def _confine(path, root):
    full = os.path.realpath(os.path.abspath(path))
    rootr = os.path.realpath(os.path.abspath(root))
    if full != rootr and not full.startswith(rootr + os.sep):
        raise ValueError("path escapes allowed dir: " + full)
    return full


def _lib_path(rel):
    if not rel or ".." in str(rel):
        return None
    full = os.path.realpath(os.path.join(LIB_ROOT, str(rel).replace("\\", "/")))
    root = os.path.realpath(LIB_ROOT)
    return full if (full == root or full.startswith(root + os.sep)) else None


def _extract(pdf_path):
    """fitz 抽逐页文本；fitz 缺失/损坏返回 []。"""
    try:
        import fitz
    except ImportError:
        return []
    pages = []
    try:
        with fitz.open(pdf_path) as doc:
            for i in range(doc.page_count):
                pages.append(doc[i].get_text())
    except Exception:
        return []
    return pages


def load_cached(rel, pdf_path):
    """取缓存（mtime 命中）；失效或缺失则现场重抽并回写。
    供未来单篇交互式抽取使用；当前全库走 build()。"""
    try:
        mtime = os.path.getmtime(pdf_path)
    except OSError:
        return None
    cp = _confine(_cache_path(rel), CACHE_DIR)
    if os.path.isfile(cp):
        try:
            with open(cp, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("mtime") == mtime:
                return cached["pages"]
        except (OSError, json.JSONDecodeError):
            pass
    pages = _extract(pdf_path)
    if not pages:
        return None
    os.makedirs(CACHE_DIR, exist_ok=True)
    from pathlib import Path
    Path(cp).write_text(json.dumps({"mtime": mtime, "pages": pages}, ensure_ascii=False),
                        encoding="utf-8")
    return pages


def merge_pages(rel, pdf_path, patch) -> list:
    """把外部补出的页文本并入缓存（2026-11-23：扫描版 OCR 结果），只填空页不覆盖
    原生文本；缓存缺失则新建。并入后 read_pdf 秒回、全文检索也能命中。返回合并后 pages。"""
    try:
        mtime = os.path.getmtime(pdf_path)
    except OSError:
        return []
    cp = _confine(_cache_path(rel), CACHE_DIR)
    pages = []
    if os.path.isfile(cp):
        try:
            with open(cp, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("mtime") == mtime:
                pages = list(cached.get("pages") or [])
        except (OSError, json.JSONDecodeError):
            pages = []
    items = {}
    for k, v in (patch or {}).items():
        try:
            items[int(k)] = str(v or "")
        except (TypeError, ValueError):
            continue
    if not items:
        return pages
    marks = set()                  # 已标「OCR 补出」的页号：读 PDF 时据此提示文本来源
    if os.path.isfile(cp):
        try:
            with open(cp, "r", encoding="utf-8") as f:
                marks = {int(i) for i in (json.load(f).get("ocr") or [])}
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            marks = set()
    while len(pages) <= max(items):
        pages.append("")
    for i, t in items.items():
        if t.strip() and not str(pages[i] or "").strip():
            pages[i] = t
            marks.add(i)
    os.makedirs(CACHE_DIR, exist_ok=True)
    from pathlib import Path
    Path(cp).write_text(json.dumps({"mtime": mtime, "pages": pages, "ocr": sorted(marks)},
                                   ensure_ascii=False), encoding="utf-8")
    return pages


def ocr_marks(rel) -> set:
    """缓存里标了「OCR 补出」的页号集合（0 基）；无缓存返回空集。"""
    cp = _confine(_cache_path(rel), CACHE_DIR)
    if os.path.isfile(cp):
        try:
            with open(cp, "r", encoding="utf-8") as f:
                return {int(i) for i in (json.load(f).get("ocr") or [])}
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return set()
    return set()


def build(background=True):
    """全库构建/刷新缓存。前台（background=False）返回统计；后台线程返回 {started}。
    注意：running 在锁内同步置位（防快速双击起两个 worker）。"""
    with _lock:
        if _build_state["running"]:
            return {"started": False, "reason": "已有构建任务在跑"}
        _build_state["running"] = True   # 锁内置位，线程外的并发 build 直接拒绝
    if background:
        threading.Thread(target=_build_worker, daemon=True).start()
        return {"started": True}
    try:
        return _build_worker()
    finally:
        with _lock:
            _build_state["running"] = False


def _build_worker():
    from backend.domain import scanner
    # 2026-11-07：索引范围自 topics+phd 扩到全库 PDF（学习资料/2026lecture/出版图表库等）；
    # 路径级天然去重（旧 basename 去重防的是同一文件被多主题交叉引用）
    rels = sorted(set(scanner.iter_pdf_rels()))
    with _lock:
        _build_state.update(running=True, total=len(rels), done=0, errors=0,
                            started_at=_now(), finished_at="")
    built = errors = 0
    os.makedirs(CACHE_DIR, exist_ok=True)
    from pathlib import Path
    for i, rel in enumerate(rels):
        full = _lib_path(rel)
        if not full or not os.path.isfile(full):
            errors += 1
        else:
            try:
                mtime = os.path.getmtime(full)
                cp = _confine(_cache_path(rel), CACHE_DIR)
                stale = True
                if os.path.isfile(cp):
                    try:
                        with open(cp, "r", encoding="utf-8") as f:
                            if json.load(f).get("mtime") == mtime:
                                stale = False
                    except (OSError, json.JSONDecodeError):
                        pass
                if stale:
                    pages = _extract(full)
                    if pages:
                        Path(cp).write_text(
                            json.dumps({"mtime": mtime, "pages": pages}, ensure_ascii=False),
                            encoding="utf-8")
                        built += 1
                    else:
                        errors += 1
            except (OSError, ValueError):
                errors += 1
        with _lock:
            _build_state["done"] = i + 1
            _build_state["errors"] = errors
    with _lock:
        _build_state.update(running=False, finished_at=_now())
    # 审计 A-附加：清理孤儿缓存（文件已删/改名的旧 rel 键，约 2.4MB/16 个）
    if os.path.isdir(CACHE_DIR):
        live = {_cache_path(rel) for rel in rels}
        for f in os.listdir(CACHE_DIR):
            fp = os.path.join(CACHE_DIR, f)
            if f.endswith(".json") and os.path.isfile(fp) and fp not in live:
                try:
                    os.remove(fp)
                except OSError:
                    pass
    return {"total": len(rels), "built": built, "errors": errors}


def status():
    with _lock:
        return dict(_build_state)


def cache_stats():
    n = size = 0
    if os.path.isdir(CACHE_DIR):
        for f in os.listdir(CACHE_DIR):
            fp = os.path.join(CACHE_DIR, f)
            if f.endswith(".json") and os.path.isfile(fp):
                n += 1
                size += os.path.getsize(fp)
    return {"cached": n, "size": size}


# ---------------------------------------------------------------- 检索

_TOK_MIN = 2   # 过短 token（如单字母）不做 PDF 检索，防海量误报


def _norm(s):
    return re.sub(r"\s+", " ", s).lower()


def search(query, limit=40):
    """缓存内 PDF 全文检索：空格分词 AND，逐页匹配，返回页级命中。
    2026-11-07：范围与 build 对称扩到全库 PDF；非文献正本（学习资料书籍等）
    的命中由前端落入「文件」区。只搜已缓存 PDF（未缓存以 uncached 计数提示）。"""
    q = _norm(query).strip()
    if not q:
        return [], 0
    toks = [t for t in q.split() if len(t) >= _TOK_MIN]
    if not toks:
        return [], 0
    from backend.domain import scanner
    rels = sorted(set(scanner.iter_pdf_rels()))
    results, uncached = [], 0
    for rel in rels:
        cp = _confine(_cache_path(rel), CACHE_DIR)
        if not os.path.isfile(cp):
            uncached += 1
            continue
        try:
            with open(cp, "r", encoding="utf-8") as f:
                cached = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        for pno, text in enumerate(cached.get("pages") or [], 1):
            norm = _norm(text)
            if not all(t in norm for t in toks):
                continue
            lines = text.splitlines()
            ctx_parts = []
            for li, line in enumerate(lines):
                nl = _norm(line)
                if any(t in nl for t in toks):
                    seg = " ".join(x.strip() for x in lines[max(0, li - 1):li + 2] if x.strip())
                    ctx_parts.append(re.sub(r"\s+", " ", seg)[:160])
                    if len(ctx_parts) >= 3:
                        break
            results.append({"path": rel, "file": os.path.basename(rel), "page": pno,
                            "context": " … ".join(ctx_parts)[:300] or q, "pdf": True})
            if len(results) >= limit:
                return results, uncached
    return results, uncached


if __name__ == "__main__":
    import time
    t0 = time.time()
    r = build(background=False)
    print("build:", r, "in %.1fs" % (time.time() - t0))
    print("cache:", cache_stats())
    hits, unc = search("衰减冲击 石英")
    print("search 衰减冲击 石英:", len(hits), "hits, uncached:", unc, "| first:", hits[0] if hits else None)
