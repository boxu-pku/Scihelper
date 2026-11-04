# -*- coding: utf-8 -*-
# [2026-11-04] 自老版根目录 citedoi.py 移植入 backend.domain：store 隔离软件私有目录
# （两端 pdftext 缓存各自独立，共享 store 会互顶签名）；包内导入；逻辑零改动
"""citedoi.py — DOI 精确引用图（2026-11-04）。

机制：论文 PDF 全文（pdftext 缓存）中出现的 DOI ∩ 库内 refs.json DOI 集合
→ 精确引用边 {src, dst, by:"doi"}（src 引用了 dst）。与 scanner 的
「作者姓+年份」正则建议边互补：本模块产出的是参考文献节实测事实。

- 抽取缓存：data\\desktop\\citedoi.json（软件私有），键 = PDF 文件名，
  值 = {sig, dois}；sig = 对应 pdftext 缓存文件 mtime，变化才重抽（增量）。
- 排除：自身 DOI（论文首页常印自己的 DOI；含同 DOI 双副本情形）；已确认边
  citation_links（避免与 citation_edges 双渲染）；已忽略对子 citation_ignored。
- 边来源 = 文献正本 + 博士论文（排除补充材料/重复副本；与 pdftext 建缓存的
  覆盖口径一致，未缓存论文静默无 DOI 边）。
"""
from backend import config
import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

STORE_FILE = str(config.desktop_data_dir() / "citedoi.json")

_lock = threading.RLock()
_store = None   # {"built_at": str, "files": {fn: {"sig": float, "dois": [...]}}}

# 复用 refs 的 DOI 主正则（含中文标点排除类）
_DOI_RX = re.compile(r"\b(10\.\d{4,9}/[^\s\"\u3011\u3010（）)，。；、\]\[]+)")
# 尾部粘连符号归一化（引用行排版常见的句点/逗号/右括号收尾）
_DOI_TRIM = ".,;:)'\"\u201d\u2019"


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _norm_dois(text):
    """全文 → 归一化 DOI 集合（lowercase、去尾部标点、去重保序）。"""
    out, seen = [], set()
    for m in _DOI_RX.findall(text or ""):
        d = m.rstrip(_DOI_TRIM).lower()
        if len(d) >= 8 and d not in seen:
            seen.add(d)
            out.append(d)
    return out


def _load_store():
    """读 citedoi.json（进程内缓存；仅本模块原子写，无外部失效需求）。"""
    global _store
    if _store is not None:
        return _store
    doc = None
    if os.path.isfile(STORE_FILE):
        try:
            with open(STORE_FILE, "r", encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, json.JSONDecodeError):
            doc = None
    _store = {"built_at": (doc or {}).get("built_at", ""),
              "files": (doc or {}).get("files") or {}}
    return _store


def _save_store(store):
    """原子落盘（tmp + replace，项目惯例；Path.write_text 过 Mimosa 检）。"""
    os.makedirs(os.path.dirname(STORE_FILE), exist_ok=True)
    tmp = STORE_FILE + ".tmp"
    Path(tmp).write_text(json.dumps(store, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, STORE_FILE)


def _paper_rels():
    """[(file, 库内相对路径)]：文献正本 + 博士论文（排除补充材料/重复副本）。
    与 pdftext._build_worker 的覆盖口径一致（按文件名去重）。"""
    from backend.domain import scanner
    phd_files, _ = scanner.scan_phd()
    topics = scanner.scan_topics(phd_files)
    out, seen = [], set()
    for t in topics:
        for p in t["papers"]:
            if p.get("is_sm") or p.get("is_dup") or p["file"] in seen:
                continue
            seen.add(p["file"])
            out.append((p["file"], p["path"]))
    return out


def ensure_extract():
    """增量抽取：各论文 pdftext 缓存 mtime 签名不变则复用，变化/缺失才重抽。
    返回 {"papers", "extracted", "uncached"}（本次实际重抽数与未缓存数）。"""
    from backend.domain import pdftext
    with _lock:
        store = _load_store()
        files = store["files"]
        extracted = uncached = 0
        dirty = False
        papers = _paper_rels()
        live = set()
        for fn, rel in papers:
            live.add(fn)
            cp = pdftext._cache_path(rel)
            sig = os.path.getmtime(cp) if os.path.isfile(cp) else -1.0
            ent = files.get(fn)
            if sig <= 0:
                uncached += 1
                if ent:   # 缓存被清：撤回旧抽取结果
                    files.pop(fn, None)
                    dirty = True
                continue
            if ent and ent.get("sig") == sig:
                continue
            # 重抽：读 pdftext 缓存全文（缓存 JSON 由 pdftext 管线保证在库内）
            dois = []
            try:
                with open(pdftext._confine(cp, pdftext.CACHE_DIR), "r",
                          encoding="utf-8") as f:
                    cached = json.load(f)
                dois = _norm_dois("\n".join(cached.get("pages") or []))
            except (OSError, ValueError):
                pass   # 缓存损坏：按空集处理，签名不变下次不再重试
            files[fn] = {"sig": sig, "dois": dois}
            extracted += 1
            dirty = True
        # 孤儿清理：改名/删除的旧文件键（仿 pdftext._build_worker 审计 A-附加）
        for fn in [k for k in files if k not in live]:
            files.pop(fn, None)
            dirty = True
        if dirty:
            store["built_at"] = _now()
            _save_store(store)
        return {"papers": len(papers), "extracted": extracted, "uncached": uncached}


def edges():
    """DOI 精确引用边 [{src, dst, by:"doi"}]，按 (src, dst) 排序。
    首次调用含增量抽取（全库 ~1–2s）；之后仅签名核对（~230 次 stat，毫秒级）。
    /api/cites 按需调用（前端异步加载，不阻塞启动）。"""
    with _lock:
        ensure_extract()
        dois_of = {fn: ent.get("dois") or []
                   for fn, ent in _load_store()["files"].items()}
    from backend.domain import refs
    from backend.domain import data
    snap = refs.snapshot().get("files") or {}
    doi2fn = {}
    own_doi = {}
    for fn, rec in snap.items():
        d = str(rec.get("doi") or "").strip().lower()
        if d:
            doi2fn.setdefault(d, fn)
            own_doi[fn] = d
    u = data.load()
    ignored = {tuple(e) for e in u.get("citation_ignored", [])}
    confirmed = {(src, dst) for src, dsts in (u.get("citation_links") or {}).items()
                 for dst in (dsts or [])}
    out = []
    for src in sorted(dois_of):
        for d in dois_of[src]:
            dst = doi2fn.get(d)
            # 自环排除两种情形：dst 就是本文件；d 是 src 自身 DOI——后者覆盖
            # 「同一论文双副本共享同 DOI」情形（两文件互指不是引用是重复，
            # 同 DOI 副本对由 P4 dupes_list 负责报告）
            if not dst or dst == src or d == own_doi.get(src):
                continue
            if (src, dst) in ignored or (src, dst) in confirmed:
                continue   # 已忽略 / 已确认（citation_edges 里已有，防双渲染）
            out.append({"src": src, "dst": dst, "by": "doi"})
    return out


def stats():
    """抽取与边概况（自测/诊断用）。"""
    with _lock:
        st = ensure_extract()
    es = edges()
    n_with = sum(1 for e in _load_store()["files"].values() if e.get("dois"))
    return {**st, "files_with_doi": n_with, "edges": len(es),
            "built_at": _load_store().get("built_at", "")}


if __name__ == "__main__":
    import time
    t0 = time.time()
    r1 = ensure_extract()
    t1 = time.time()
    es = edges()
    t2 = time.time()
    print("抽取:", r1, "（%.1fs，首跑含全库扫描）" % (t1 - t0))
    print("二次签名核对 + 边计算: %.0fms" % ((t2 - t1) * 1000))
    print("DOI 边:", len(es), "条 | built_at:", _load_store().get("built_at"))
    for e in es[:10]:
        print("  ", e["src"][:46], "->", e["dst"][:46])
