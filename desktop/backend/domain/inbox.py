"""backend/domain/inbox.py — 文献收件箱（2026-11-01 用户需求）。

把刚下载的文献先收进 `_文献收件箱/`（库根级 `_` 目录，对老版扫描与
主题列表不可见），像 Zotero 一样做一次**快速**梳理（PDF 首页 DOI/arXiv
→ Crossref 题录；无网时退 PDF 元数据/文件名），题录可在页面上改；
用户可给每篇写「主题提示」与备注——之后启动 AI 详细梳理（写详解 md、
把 PDF 挪到对应主题文件夹、登记总索引）时，用 ai_prompt() 生成的提示
词把要求与线索一并交给 AI。

索引：`_文献收件箱/_索引.json`（与回收站同款范式，条目随文件走）。
条目：{id, file, title, authors, year, journal, doi, arxiv,
        source(pdf|crossref|manual), hint(主题提示), note, created, updated}

路径安全（结构化防护，不依赖单点解析）：
① 写入文件名一律过 _safe_name——去分隔符/非法字符/强制 .pdf 后缀，
   拼接后复核 父目录==收件箱目录 且 basename 未变，无法携带路径；
② 读取源（系统文件对话框给的绝对路径）仅字面校验（绝对路径、存在、
   后缀、大小），只读复制、从不写入源。
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
from datetime import datetime
from pathlib import Path

from backend import config
from backend.domain import refs
from backend.safepath import safe_realpath

_lock = threading.Lock()
INBOX_REL = "_文献收件箱"
MAX_MB = 80
EDIT_FIELDS = ("title", "authors", "year", "journal", "doi", "arxiv", "hint", "note")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _entry_id():
    return "i" + datetime.now().strftime("%Y%m%d%H%M%S") + secrets.token_hex(3)   # 校验报告 P2：同秒撞 id


def _inbox_dir() -> str:
    d = safe_realpath(INBOX_REL)
    if not d or not os.path.isdir(d):   # realpath 不校验存在——目录不在须显式建
        base = Path(str(config.library_root())) / INBOX_REL
        base.mkdir(parents=True, exist_ok=True)
        d = safe_realpath(INBOX_REL) or str(base)
    return d


def _load():
    mf = Path(_inbox_dir()) / "_索引.json"
    if mf.is_file():
        try:
            doc = json.loads(mf.read_text(encoding="utf-8"))
            if isinstance(doc.get("entries"), list):
                return doc
        except (OSError, json.JSONDecodeError):
            pass
    return {"entries": []}


def _save(doc):
    """原子写（校验报告 P6）：tmp + os.replace，中途崩溃不损索引。"""
    mf = Path(_inbox_dir()) / "_索引.json"
    tmp = mf.with_name("._索引.json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, mf)


def _safe_name(name):
    """入库文件名净化：只留 basename、去非法字符（分隔符一并除掉，无法携带路径）。
    截断后剥离尾部空格/点（Windows 落盘会剥离，防索引名与磁盘名失配——校验报告 P8）。"""
    fn = os.path.basename(str(name or "").strip())
    fn = re.sub(r'[\\/:*?"<>|]', "_", fn)
    if not fn or fn.startswith("."):
        raise ValueError("文件名非法")
    if not fn.lower().endswith(".pdf"):
        fn += ".pdf"
    if len(fn) > 150:
        stem, ext = fn[:149].rstrip(" ."), fn[-4:]
        fn = (stem or "x") + ext
    return fn


def _dest(fn) -> str:
    """收件箱内目标路径：净化名拼接后复核父目录与 basename（结构性防越界）。"""
    full = os.path.join(_inbox_dir(), fn)
    if os.path.dirname(full) != _inbox_dir() or os.path.basename(full) != fn:
        raise ValueError("目标路径非法: " + fn)
    return full


def _dedupe(fn):
    fp = _dest(fn)
    if not os.path.isfile(fp):
        return fp, fn
    stem, ext = os.path.splitext(fn)
    for i in range(2, 100):
        cand = "%s (%d)%s" % (stem, i, ext)
        fp = _dest(cand)
        if not os.path.isfile(fp):
            return fp, cand
    raise ValueError("同名文件过多，请先清理 _文献收件箱")


def _resolve_src(abs_path) -> str:
    """读取源字面校验（系统选择器给的绝对路径）：绝对路径、必须存在的
    .pdf、限大小；只读复制，从不写入源。"""
    raw = str(abs_path or "").strip().strip('"')
    if not raw or not os.path.isabs(raw):
        raise ValueError("仅接受绝对路径")
    if os.path.normpath(raw) != raw:
        raise ValueError("路径含相对段，请提供规范化绝对路径")
    if not raw.lower().endswith(".pdf"):
        raise ValueError("仅支持 PDF 文件")
    if not os.path.isfile(raw):
        raise ValueError("文件不存在: " + raw)
    if os.path.getsize(raw) > MAX_MB * 1024 * 1024:
        raise ValueError("文件超过 %dMB 上限" % MAX_MB)
    return raw


def _authors_str(rec):
    """作者统一存可编辑字符串：crossref 结构化 → '姓, 名; 姓, 名'。"""
    aus = rec.get("authors")
    if isinstance(aus, list):
        parts = []
        for a in aus:
            fam = str(a.get("family") or "").strip()
            giv = str(a.get("given") or "").strip()
            parts.append(("%s, %s" % (fam, giv)).strip(", ") if fam or giv else "")
        return "; ".join(p for p in parts if p)[:400]
    return str(aus or "").strip()[:400]


def _quick_rec(fp):
    """快速题录（Zotero 式导入首过）：PDF 首页 DOI/arXiv/标题 → Crossref 权威题录。
    网络失败静默降级（source=pdf），后续 AI 梳理再补。"""
    rec = {"source": "pdf"}
    try:
        got = refs.pdf_extract(fp, want_title=True)
    except Exception:
        got = {}
    rec["doi"] = str(got.get("doi") or "").strip()
    rec["arxiv"] = str(got.get("arxiv") or "").strip()
    if got.get("title_guess"):   # pdf_extract 的首页标题键名（校验报告 P4）
        rec["title"] = str(got["title_guess"])[:400]
    if rec["doi"]:
        try:
            cr = refs.crossref(rec["doi"])
            for k in ("title", "authors", "year", "doi"):
                if cr.get(k):
                    rec[k] = cr[k]
            j = cr.get("container-short") or cr.get("container")
            if j:
                rec["journal"] = str(j)[:160]
            rec["source"] = "crossref"
        except Exception:
            pass   # 断网/查无：保留 PDF 提取结果，AI 梳理阶段再补
    return rec


def _blank_entry():
    return {"id": _entry_id(), "file": "", "title": "", "authors": "", "year": "",
            "journal": "", "doi": "", "arxiv": "", "source": "manual",
            "hint": "", "note": "", "created": _now(), "updated": _now()}


def _add(rec, fn=""):
    if isinstance(rec.get("authors"), list):   # 先归一再入列（校验报告 P1：避免存成 repr）
        rec = dict(rec)
        rec["authors"] = _authors_str(rec)
    with _lock:
        return _add_locked(rec, fn)


def _add_locked(rec, fn=""):
    """锁内登记（_add / sync_from_folder 共用；rec 的 authors 须已归一）。"""
    doc = _load()
    e = _blank_entry()
    e["file"] = fn
    for k in EDIT_FIELDS:
        v = rec.get(k)
        if v:
            e[k] = str(v)[:2000 if k == "note" else 400]
    if rec.get("source"):
        e["source"] = str(rec["source"])[:20]
    doc["entries"].insert(0, e)
    _save(doc)
    return dict(e)


# ------------------------------------------------ 添加（三条通路）

def add_pdf_bytes(name, data_url):
    """拖拽/网页上传：dataURL → 落盘 → 快速题录 → 建条目（返回 entry）。"""
    if not isinstance(data_url, str) or "base64," not in data_url:
        raise ValueError("仅支持 PDF 文件的 base64 dataURL")
    payload = data_url.split("base64,", 1)[1]
    if len(payload) > MAX_MB * 1024 * 1024 * 4 / 3 + 1024:
        raise ValueError("文件超过 %dMB 上限" % MAX_MB)
    try:
        blob = base64.b64decode(payload, validate=False)
    except (ValueError, TypeError):
        raise ValueError("base64 解码失败")
    if not blob.startswith(b"%PDF"):
        raise ValueError("不是 PDF 文件（缺少 %PDF 头）")
    if len(blob) > MAX_MB * 1024 * 1024:
        raise ValueError("文件超过 %dMB 上限" % MAX_MB)
    fn = _safe_name(name)
    fp, fn = _dedupe(fn)
    Path(fp).write_bytes(blob)
    rec = _quick_rec(fp)
    if not rec.get("title"):
        rec["title"] = os.path.splitext(fn)[0].replace("_", " ").strip()[:200]
    return _add(rec, fn)


def add_pdf_path(abs_path):
    """系统选择器：本机路径 → 复制进收件箱（原件保留）→ 快速题录 → 建条目。"""
    import shutil
    src = _resolve_src(abs_path)
    fp, fn = _dedupe(_safe_name(os.path.basename(src)))
    shutil.copy2(src, fp)
    rec = _quick_rec(fp)
    if not rec.get("title"):
        rec["title"] = os.path.splitext(fn)[0].replace("_", " ").strip()[:200]
    return _add(rec, fn)


def add_doi(doi):
    """手输 DOI：Crossref 权威题录直接建档（PDF 之后可再附）。"""
    cr = refs.crossref(str(doi or "").strip())   # 非法/查无 → 抛错给前端提示
    rec = {"source": "crossref", "doi": cr.get("doi") or str(doi).strip()}
    for k in ("title", "authors", "year"):
        if cr.get(k):
            rec[k] = cr[k]
    j = cr.get("container-short") or cr.get("container")
    if j:
        rec["journal"] = str(j)[:160]
    rec["authors"] = _authors_str(rec)
    return _add(rec)


def add_entry(rec, source="manual"):
    """外部题录导入通路（Zotero 等）：只建档不带文件，PDF 用 attach_pdf 补附。"""
    rec = dict(rec or {})
    rec.setdefault("source", source)
    return _add(rec, "")


def attach_pdf(eid, abs_path, enrich=True):
    """给条目补 PDF（复制进收件箱，空字段用 PDF 题录补齐）。
    enrich=False 跳过题录提取（Zotero 等外部导入题录已权威，批量场景不打网络）。
    先锁内校验条目与空位再复制——失败不留孤儿文件（校验报告 P3）。"""
    import shutil
    src = _resolve_src(abs_path)
    with _lock:   # ① 预检：条目存在且未附 PDF
        doc = _load()
        if not any(e.get("id") == eid for e in doc["entries"]):
            raise ValueError("收件箱条目不存在: " + str(eid))
        if any(e.get("id") == eid and e.get("file") for e in doc["entries"]):
            raise ValueError("该条目已有 PDF: " + str(next(e["file"] for e in doc["entries"] if e.get("id") == eid)))
    fp, fn = _dedupe(_safe_name(os.path.basename(src)))
    shutil.copy2(src, fp)
    rec = _quick_rec(fp) if enrich else {}
    if isinstance(rec.get("authors"), list):   # 同 _add：先归一再回填
        rec["authors"] = _authors_str(rec)
    with _lock:   # ② 回填（期间条目可能被删/被占——file 被占则回滚已拷文件）
        doc = _load()
        for e in doc["entries"]:
            if e.get("id") == eid:
                if e.get("file"):
                    try:
                        os.remove(fp)
                    except OSError:
                        pass
                    raise ValueError("该条目已有 PDF: " + e["file"])
                e["file"] = fn
                for k in ("title", "authors", "year", "journal", "doi", "arxiv"):
                    if not e.get(k) and rec.get(k):
                        e[k] = str(rec[k])[:400]
                e["updated"] = _now()
                _save(doc)
                return dict(e)
        try:   # 条目已被并发删除 → 回滚
            os.remove(fp)
        except OSError:
            pass
        raise ValueError("收件箱条目不存在: " + str(eid))


# ------------------------------------------------ 查/改/删

def mark_pending_unlink(file: str) -> None:
    """登记「已归档、源文件待删」：PDF 被 WPS/阅读器占着时删不掉，先记账。

    不记的话，下次 sync_from_folder 会把残留文件当成新条目再收一遍，形成循环。
    """
    with _lock:
        doc = _load()
        pl = doc.setdefault("pending_unlink", [])
        if not any(str(x.get("file") or "") == file for x in pl):
            pl.append({"file": file, "at": _now()})
        _save(doc)


def retry_unlink() -> int:
    """尝试删掉待删的残留源文件（占用解除后即成功）；返回删除数。"""
    d = _inbox_dir()
    removed = 0
    with _lock:
        doc = _load()
        pl = doc.get("pending_unlink") or []
        keep = []
        for x in pl:
            fn = str(x.get("file") or "")
            fp = os.path.join(d, fn) if fn else ""
            if not fn or not os.path.isfile(fp):
                continue                      # 已删掉或文件不在了：记录作废
            try:
                os.remove(fp)
                removed += 1
            except OSError:
                keep.append(x)
        if keep != pl:
            doc["pending_unlink"] = keep
            _save(doc)
    return removed


def pending_unlinks() -> list:
    with _lock:
        return [dict(x) for x in (_load().get("pending_unlink") or [])]


def sync_from_folder() -> int:
    """目录→索引对账（2026-11-13 用户需求：手动拷进 _文献收件箱/ 的 PDF 也要可见）。

    收件箱以 _索引.json 为唯一事实源，此前经资源管理器手动放入的 PDF 因无
    条目而前端与 AI 均不可见。此函数把「盘上有、索引无」的 PDF 立即登记为
    条目（source=folder，标题暂用文件名——纯本地操作，GET 也不做网络），
    随后单开后台线程逐篇补快速题录（DOI/标题提取＋Crossref，断网静默降级），
    只回填空字段、不覆盖用户已填。返回本次新登记条数；无新文件时近零开销。
    """
    try:
        retry_unlink()      # 先试删上次归档时被占用、没删掉的源文件
    except OSError:
        pass
    d = _inbox_dir()
    with _lock:
        doc = _load()
        known = {str(e.get("file") or "") for e in doc["entries"]}
        pending = {str(x.get("file") or "") for x in (doc.get("pending_unlink") or [])}
        new = []
        try:
            names = sorted(os.listdir(d))
        except OSError:
            names = []
        for fn in names:
            if not fn.lower().endswith(".pdf") or fn.startswith("."):
                continue
            if fn in known or fn in pending:
                continue
            stem = os.path.splitext(fn)[0].replace("_", " ").strip()
            new.append(_add_locked({"source": "folder", "title": stem[:200] or fn}, fn))
    if new:
        threading.Thread(target=_enrich_entries, args=([e["id"] for e in new],),
                         daemon=True, name="inbox-sync-enrich").start()
    return len(new)


def nested_pdfs() -> list:
    """收件箱**子文件夹**里尚未登记的 PDF（库内相对路径）。

    对账 sync_from_folder 只认顶层（条目 file 约定为顶层文件名）；用户解压出来的
    子文件夹（如 Zeldovich/英文版/Volume-1-en.pdf）此前对前端与 AI 完全不可见。
    这里只报告、不搬动——由 AI 用 move_path 移上来或用户自己处理。"""
    d = _inbox_dir()
    try:
        with _lock:
            known = {str(e.get("file") or "") for e in _load()["entries"]}
    except (OSError, ValueError):
        known = set()
    out = []
    for root, dirs, names in os.walk(d):
        dirs[:] = sorted(x for x in dirs if not x.startswith((".", "__")))
        if os.path.abspath(root) == os.path.abspath(d):
            continue
        for n in sorted(names):
            if not n.lower().endswith(".pdf") or n.startswith(".") or n in known:
                continue
            # _inbox_dir() 是库内绝对路径，relpath 到库根后已自带 _文献收件箱/ 前缀，勿再拼一层
            out.append(os.path.relpath(os.path.join(root, n), str(config.library_root())).replace("\\", "/"))
    return out[:200]


def _enrich_entries(eids):
    """后台补题录（_quick_rec 含网络与 fitz，不得阻塞 GET）：只回填空字段。"""
    for eid in eids:
        fp = ""
        with _lock:
            for e in _load()["entries"]:
                if e.get("id") == eid and e.get("file"):
                    fp = os.path.join(_inbox_dir(), e["file"])
                    break
        if not fp or not os.path.isfile(fp):
            continue
        try:
            rec = _quick_rec(fp)
        except Exception:
            continue   # 单篇失败不拖垮整批；保持文件名标题，梳理阶段再补
        if isinstance(rec.get("authors"), list):
            rec["authors"] = _authors_str(rec)
        with _lock:
            doc = _load()
            for e in doc["entries"]:
                if e.get("id") != eid:
                    continue
                dirty = False
                placeholder = e.get("source") == "folder"   # 占位态：文件名标题可被权威题录覆盖
                for k in ("title", "authors", "year", "journal", "doi", "arxiv"):
                    v = str(rec.get(k) or "").strip()
                    if not v:
                        continue
                    if (placeholder or not str(e.get(k) or "").strip()) and e.get(k) != v:
                        e[k] = v[:400]
                        dirty = True
                if rec.get("source") in ("pdf", "crossref") and e.get("source") == "folder":
                    e["source"] = rec["source"]   # 题录来源升级，前端徽标更准确
                    dirty = True
                if dirty:
                    e["updated"] = _now()
                    _save(doc)
                break


def list_entries():
    with _lock:
        return [dict(e) for e in _load()["entries"]]


def count():
    with _lock:
        return len(_load()["entries"])


def update(eid, patch):
    with _lock:
        doc = _load()
        for e in doc["entries"]:
            if e.get("id") == eid:
                for k in EDIT_FIELDS:
                    if k in patch:
                        e[k] = str(patch[k] or "").strip()[:2000 if k == "note" else 400]
                if e.get("source") == "folder":
                    e["source"] = "manual"   # 用户改过→脱离占位态，后台题录不再覆盖
                e["updated"] = _now()
                _save(doc)
                return dict(e)
    raise ValueError("收件箱条目不存在: " + str(eid))


def remove(eid, delete_file=True):
    """删条目；delete_file 时连同收件箱里的 PDF 一并删（原件在下载处不受影响）。
    纵深防御：同 id 多条目（历史数据可能撞号）时逐个删文件（校验报告 P2）。"""
    with _lock:
        doc = _load()
        hits = [e for e in doc["entries"] if e.get("id") == eid]
        if not hits:
            raise ValueError("收件箱条目不存在: " + str(eid))
        doc["entries"] = [e for e in doc["entries"] if e.get("id") != eid]
        _save(doc)
    if delete_file:
        for hit in hits:
            if not hit.get("file"):
                continue
            try:
                fp = _dest(_safe_name(hit["file"]))
                if os.path.isfile(fp):
                    os.remove(fp)
            except (OSError, ValueError):
                pass
    return True


def file_rel(e):
    """条目 PDF 的库内相对路径（/open 与 AI 提示词用）。"""
    return (INBOX_REL + "/" + e["file"]) if e.get("file") else ""


# ------------------------------------------------ AI 梳理提示词

def topic_dirs():
    """现有主题文件夹（文献PDF/ 下一层，排除 _ 系统目录）。"""
    pdf_dir = Path(str(config.library_root())) / "文献PDF"
    if not pdf_dir.is_dir():
        return []
    return sorted(d.name for d in pdf_dir.iterdir()
                  if d.is_dir() and not d.name.startswith(("_", ".")))


def ai_prompt(eid=None):
    """生成交给 AI 的详细梳理提示词：单篇或全部待梳理。
    AI 侧职责：写详解 md → PDF 挪到主题文件夹 → 登记总索引 → 清收件箱条目。"""
    with _lock:
        entries = [dict(e) for e in _load()["entries"]]
    if eid:
        entries = [e for e in entries if e.get("id") == eid]
        if not entries:
            raise ValueError("收件箱条目不存在: " + str(eid))
    lib = str(config.library_root())
    lines = [
        "你是文献库管理助手。请对下面文献收件箱中的文献逐篇做详细梳理：",
        "1. 通读 PDF（按各条目给出的库内路径，相对文献库根目录），按本库《总索引》与「详解」文档惯例撰写 md 详解（背景/方法/结果/与本库课题的关联），存到对应主题；",
        "2. 将 PDF 从 _文献收件箱/ 移动到用户指定（hint）的主题文件夹；未指定 hint 的按内容判断最合适主题并在回复中说明理由，用户备注（note）一并参考；",
        "3. 在总索引登记题录（题名/作者/年份/期刊/DOI/主题；评分留待阅读后再定）；",
        "4. 全部处理完后，把 _文献收件箱/_索引.json 中对应条目删除（PDF 已挪走）。",
        "",
        "文献库根目录：" + lib,
        "现有主题文件夹（文献PDF/ 下）：" + "、".join(topic_dirs()),
        "",
    ]
    for i, e in enumerate(entries, 1):
        lines.append("[%d] %s" % (i, e.get("title") or "(未识别标题)"))
        meta = " | ".join(x for x in (
            e.get("authors") or "", e.get("year") or "", e.get("journal") or "",
            ("DOI:" + e["doi"]) if e.get("doi") else "",
            ("arXiv:" + e["arxiv"]) if e.get("arxiv") else "") if x)
        if meta:
            lines.append("    " + meta)
        lines.append("    PDF：%s" % (file_rel(e) or "（未附 PDF）"))
        lines.append("    分类提示：%s" % (e.get("hint") or "未指定（按内容判断）"))
        if e.get("note"):
            lines.append("    用户备注：%s" % e["note"])
        lines.append("")
    return "\n".join(lines).strip()
