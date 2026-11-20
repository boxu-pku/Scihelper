"""backend/domain/zotero.py — Zotero 一键导入（2026-11-13 用户需求）。

Zotero 用户迁移：在 Zotero 里 File→Export Library 导出题录（BibTeX /
RIS / CSL JSON 三格式皆可；Better BibTeX 生成的 .bib 同样吃），可选勾选
"Export File Attachments" 连 PDF 一起导出成兄弟文件夹。本模块：

  解析导出文件 → 归一化题录（title/authors/year/journal/doi/arxiv）
  → 去重（DOI/arXiv/规范标题 vs 库内 refs 题录＋收件箱已有条目＋批内）
  → 逐条在收件箱建档（source=zotero，题录即权威，零网络调用）
  → 按 DOI/arXiv/标题词匹配附件文件夹里的 PDF，复制入收件箱并挂到条目
  → 之后走既有 AI 梳理流程归类挪库。

只读导出文件与附件原件（复制入收件箱，绝不移动/删除源）；PDF 匹配只按
文件名打分，不解析内容——快且离线。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from backend.domain import inbox, refs

MAX_FILE_MB = 20
MAX_ITEMS = 2000
TYPE_CN = {
    "journalArticle": "期刊论文", "conferencePaper": "会议论文", "proceedingsArticle": "会议论文",
    "thesis": "学位论文", "report": "报告", "bookSection": "书籍章节", "chapter": "书籍章节",
    "book": "书籍", "preprint": "预印本", "manuscript": "未刊稿", "document": "文档",
    "dataset": "数据集", "webpage": "网页", "presentation": "演示文稿", "blogPost": "博客",
    "encyclopediaArticle": "百科条目", "dictionaryEntry": "词典条目", "magazineArticle": "杂志文章",
    "newspaperArticle": "报纸文章", "film": "影像", "interview": "访谈", "letter": "通信",
    "patent": "专利", "statute": "法规", "bill": "法案", "case": "判例", "hearing": "听证",
    "standard": "标准", "computerProgram": "软件", "artwork": "艺术品", "map": "地图",
}
_ARXIV_RX = re.compile(
    r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/[0-9]{7})", re.I)
_YEAR_RX = re.compile(r"(1[89]|20)\d{2}")


# ================================================================ 归一化与工具

def _norm_title(s: str) -> str:
    """标题指纹：仅小写字母数字（匹配去重与 PDF 文件名比对用）。"""
    return re.sub(r"[^0-9a-z]", "", str(s or "").lower())


def _title_tokens(s: str) -> list:
    return [t for t in re.split(r"[^0-9a-z]+", str(s or "").lower()) if len(t) > 2]


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _first_year(*vals) -> str:
    for v in vals:
        m = _YEAR_RX.search(str(v or ""))
        if m:
            return m.group(0)
    return ""


def _norm_doi(s) -> str:
    d = _clean(s).lower()
    for pre in ("https://doi.org/", "http://doi.org/", "doi:", "doi.org/"):
        if d.startswith(pre):
            d = d[len(pre):]
    return d if d.startswith("10.") else ""


def _find_arxiv(*vals) -> str:
    for v in vals:
        m = _ARXIV_RX.search(str(v or ""))
        if m:
            return m.group(1).lower()
    return ""


def _mk_rec(title, authors, year, journal, doi, arxiv, rtype) -> dict | None:
    title = _clean(title)
    if len(title) < 4:   # 无题可去重可显示，导了也无用
        return None
    return {"title": title[:400], "authors": _clean(authors)[:400],
            "year": year, "journal": _clean(journal)[:160],
            "doi": _norm_doi(doi), "arxiv": arxiv,
            "type": str(rtype or "journalArticle")}


# ================================================================ CSL JSON

def _csl_creators(item) -> str:
    authors = [c for c in (item.get("author") or []) if isinstance(c, dict)]
    if not authors:
        creators = [c for c in (item.get("creators") or []) if isinstance(c, dict)]
        authors = [c for c in creators if c.get("creatorType", "author") == "author"] or creators
    parts = []
    for c in authors:
        fam = _clean(c.get("family") or c.get("lastName"))
        giv = _clean(c.get("given") or c.get("firstName"))
        if fam or giv:
            parts.append(("%s, %s" % (fam, giv)).strip(", "))
        elif c.get("literal") or c.get("name"):
            parts.append(_clean(c.get("literal") or c["name"]))
    return "; ".join(p for p in parts if p)


def _parse_csl_json(text: str) -> list:
    doc = json.loads(text)
    items = doc.get("items") if isinstance(doc, dict) else doc
    if not isinstance(items, list):
        raise ValueError("CSL JSON 结构不符：应为条目数组")
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        t = str(it.get("itemType") or "")
        if t in ("attachment", "note", "annotation"):
            continue
        issued = it.get("issued") or {}
        dp = issued.get("date-parts") if isinstance(issued, dict) else None
        year = _first_year(dp[0][0] if isinstance(dp, list) and dp and dp[0] else it.get("date"))
        rec = _mk_rec(
            it.get("title"), _csl_creators(it), year,
            it.get("container-title") or it.get("publisher"),
            it.get("DOI"), _find_arxiv(it.get("URL"), it.get("note")),
            t if t in TYPE_CN else t or "journalArticle")
        if rec:
            out.append(rec)
    return out


# ================================================================ RIS

_RIS_TITLE = ("TI", "T1", "CT")
_RIS_JOUR = ("JO", "JF", "T2", "JA")


def _parse_ris(text: str) -> list:
    recs, cur = [], {}
    for line in text.splitlines() + ["ER  - "]:
        m = re.match(r"^([A-Z][A-Z0-9])\s{2}-\s?(.*)$", line.strip()) if line.strip() else None
        if not m:
            continue   # 空行/续行/注释忽略
        tag, val = m.group(1), m.group(2).strip()
        if tag == "ER":
            if cur.get("_title"):
                rec = _mk_rec(cur.get("_title"), "; ".join(cur.get("_au", [])),
                              _first_year(cur.get("_py")),
                              cur.get("_jo"), cur.get("_doi"),
                              _find_arxiv(cur.get("_ur")), cur.get("_ty"))
                if rec:
                    recs.append(rec)
            cur = {}
            continue
        if tag in ("TY", "PT"):
            cur["_ty"] = val
        elif tag in _RIS_TITLE:
            cur["_title"] = val
        elif tag in ("AU", "A1", "A2"):
            cur.setdefault("_au", []).append(val)
        elif tag == "PY" or tag == "DA":
            cur["_py"] = val
        elif tag in _RIS_JOUR:
            cur["_jo"] = val
        elif tag == "DO":
            cur["_doi"] = val
        elif tag in ("UR", "L1", "L2"):
            cur.setdefault("_ur", []).append(val)
    return recs


# ================================================================ BibTeX

def _bib_strip_braces(v: str) -> str:
    v = v.strip()
    while v.startswith("{") and v.endswith("}"):
        depth, matched = 0, True
        for i, ch in enumerate(v):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0 and i != len(v) - 1:
                    matched = False
                    break
        if matched and depth == 0:
            v = v[1:-1].strip()
        else:
            break
    return v


def _bib_unescape(v: str) -> str:
    v = _bib_strip_braces(v)
    for a, b in (("\\%", "%"), ("\\&", "&"), ("\\_", "_"), ("\\{", "{"), ("\\}", "}"),
                 ('\\"', '"'), ("\\\\", " "), ("~", " "), ("$^\\circ$", "°")):
        v = v.replace(a, b)
    v = re.sub(r"\$(.*?)\$", r"\1", v)
    return re.sub(r"\s+", " ", v).strip()


def _bib_split_fields(body: str) -> dict:
    """顶层逗号切 field（跳过括号/引号内的逗号）；@string 宏原样返回由调用方忽略。"""
    fields, buf, depth, quote = [], [], 0, False
    for ch in body:
        if quote:
            buf.append(ch)
            if ch == '"' and (len(buf) < 2 or buf[-2] != "\\"):
                quote = False
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == '"' and depth == 0:
            quote = True
        elif ch == "," and depth == 0:
            fields.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    if "".join(buf).strip():
        fields.append("".join(buf))
    out = {}
    for f in fields:
        if "=" not in f:
            continue
        k, _, v = f.partition("=")
        out[_clean(k).lower()] = _bib_unescape(v)
    return out


def _bib_authors(v: str) -> str:
    """BibTeX author 按 " and " 拆（带括号保护名 {…and…} 内的不拆，正则天然不匹配）。"""
    v = _clean(_bib_strip_braces(v))
    if not v:
        return ""
    aus = []
    for p in re.split(r"\s+and\s+", v, flags=re.I):
        p = _clean(_bib_strip_braces(p))
        if p and p.lower() != "others":
            aus.append(p)   # Zotero 导出即 "Family, Given"；无逗号（机构名）按原样
    return "; ".join(aus)


def _parse_bibtex(text: str) -> list:
    recs = []
    for m in re.finditer(r"@([A-Za-z]+)\s*\{", text):
        etype = m.group(1).lower()
        if etype in ("comment", "preamble", "string"):
            continue
        i = m.end() - 1   # '{' 位置
        depth, j = 0, i
        while j < len(text):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if depth != 0:
            break   # 文件截断
        fields = _bib_split_fields(text[i + 1:j])
        arxiv = ""
        if str(fields.get("archiveprefix") or fields.get("eprinttype") or "").lower().find("arxiv") >= 0:
            arxiv = _clean(fields.get("eprint") or "").lower()
        if not arxiv:
            arxiv = _find_arxiv(fields.get("url") or "")
        rec = _mk_rec(
            fields.get("title"), _bib_authors(fields.get("author") or ""),
            _first_year(fields.get("year"), fields.get("date")),
            fields.get("journal") or fields.get("journaltitle") or fields.get("booktitle"),
            fields.get("doi"), arxiv, etype)
        if rec:
            recs.append(rec)
    return recs


# ================================================================ 解析入口（自动识别格式）

def parse_export(path: str) -> list:
    """读取 Zotero 导出文件并解析（.json CSL / .bib BibTeX / .ris RIS；内容嗅探兜底）。"""
    fp = Path(str(path or "").strip().strip('"'))
    if not fp.is_absolute() or not fp.is_file():
        raise ValueError("导出文件不存在: " + str(path))
    if fp.stat().st_size > MAX_FILE_MB * 1024 * 1024:
        raise ValueError("导出文件超过 %dMB 上限" % MAX_FILE_MB)
    text = fp.read_text(encoding="utf-8-sig", errors="replace")
    ext = fp.suffix.lower()
    errs = []

    def _try(fn, tag):
        try:
            r = fn(text)
            if r:
                return r
            errs.append("%s：0 条" % tag)
        except Exception as ex:
            errs.append("%s：%s" % (tag, str(ex)[:80]))
        return None

    order = ([_parse_csl_json, _parse_bibtex, _parse_ris] if ext == ".json" else
             [_parse_bibtex, _parse_ris, _parse_csl_json] if ext in (".bib", ".tex") else
             [_parse_ris, _parse_csl_json, _parse_bibtex] if ext == ".ris" else
             [_parse_csl_json, _parse_bibtex, _parse_ris])
    for fn in order:
        r = _try(fn, fn.__name__)
        if r:
            if len(r) > MAX_ITEMS:
                raise ValueError("条目数 %d 超过 %d 上限，请分批导出" % (len(r), MAX_ITEMS))
            return r
    raise ValueError("无法解析导出文件（%s）。支持 CSL JSON / BibTeX / RIS，请从 Zotero 重新导出。" % "；".join(errs))


# ================================================================ 去重与 PDF 匹配

def _dedup_keys():
    """库内题录＋收件箱已有条目 → (dois, arxivs, titles)。"""
    dois, arxivs, titles = set(), set(), set()
    try:
        for fn, rec in (refs.snapshot().get("files") or {}).items():
            if not isinstance(rec, dict):
                continue
            d = _norm_doi(rec.get("doi"))
            if d:
                dois.add(d)
            t = _norm_title(rec.get("title") or fn)
            if len(t) >= 8:
                titles.add(t)
    except Exception:
        pass
    for e in inbox.list_entries():
        d = _norm_doi(e.get("doi"))
        if d:
            dois.add(d)
        a = _clean(e.get("arxiv")).lower()
        if a:
            arxivs.add(a)
        t = _norm_title(e.get("title") or e.get("file"))
        if len(t) >= 8:
            titles.add(t)
    return dois, arxivs, titles


def _classify(records: list) -> tuple:
    """→ (待导入 records, 跳过清单 [{title, reason}])。DOI > arXiv > 标题指纹三级。"""
    dois, arxivs, titles = _dedup_keys()
    keep, skipped = [], []
    for r in records:
        if r["doi"] and r["doi"] in dois:
            skipped.append({"title": r["title"], "reason": "DOI 已在库/收件箱"})
        elif r["arxiv"] and r["arxiv"] in arxivs:
            skipped.append({"title": r["title"], "reason": "arXiv 已在收件箱"})
        elif len(_norm_title(r["title"])) >= 8 and _norm_title(r["title"]) in titles:
            skipped.append({"title": r["title"], "reason": "标题已在库/收件箱"})
        else:
            keep.append(r)
            if r["doi"]:
                dois.add(r["doi"])       # 批内去重
            if r["arxiv"]:
                arxivs.add(r["arxiv"])
            titles.add(_norm_title(r["title"]))
    return keep, skipped


def _scan_pdfs(attach_dir: str) -> list:
    d = Path(str(attach_dir or "").strip().strip('"'))
    if not d.is_absolute() or not d.is_dir():
        raise ValueError("附件文件夹不存在: " + str(attach_dir))
    pdfs = []
    for root, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if not x.startswith((".", "$"))]
        for fn in files:
            if fn.lower().endswith(".pdf"):
                p = os.path.normpath(os.path.join(root, fn))
                if os.path.getsize(p) <= inbox.MAX_MB * 1024 * 1024:
                    pdfs.append(p)
        if len(pdfs) > 2000:
            break
    if not pdfs:
        raise ValueError("该文件夹里没有找到 PDF")
    return pdfs


def _match_pdfs(records: list, pdfs: list) -> tuple:
    """文件名打分匹配：DOI/arXiv 直接命中；标题词命中率 ≥0.6 取最高分（每个 PDF 只用一次）。"""
    matches, used = {}, set()
    for i, r in enumerate(records):
        toks = _title_tokens(r["title"])
        best, best_score = None, 0.0
        for p in pdfs:
            if p in used:
                continue
            low = os.path.basename(p).lower()
            if r["doi"] and r["doi"] in low:
                score = 999.0
            elif r["arxiv"] and r["arxiv"] in low:
                score = 998.0
            elif toks:
                ptoks = set(re.split(r"[^0-9a-z]+", low))
                score = sum(1 for t in toks if t in ptoks) / len(toks)
            else:
                score = 0.0
            if score > best_score:
                best, best_score = p, score
        if best and best_score >= 0.6:
            matches[i] = best
            used.add(best)
    return matches, len(pdfs) - len(used)


# ================================================================ 对外入口

def preview(export_path: str, attach_dir: str = "") -> dict:
    """预检：解析＋去重＋PDF 匹配（只读，不写任何东西）。"""
    records = parse_export(export_path)
    keep, skipped = _classify(records)
    by_type = {}
    for r in keep:
        by_type[r["type"]] = by_type.get(r["type"], 0) + 1
    out = {"total": len(records), "to_import": len(keep), "skipped": skipped,
           "by_type": by_type,
           "samples": [r["title"] for r in keep[:3]],
           "pdf_total": 0, "pdf_matched": 0}
    if str(attach_dir or "").strip():
        pdfs = _scan_pdfs(attach_dir)
        matches, _extra = _match_pdfs(keep, pdfs)
        out["pdf_total"] = len(pdfs)
        out["pdf_matched"] = len(matches)
    return out


def run_import(export_path: str, attach_dir: str = "") -> dict:
    """执行导入：收件箱建档（source=zotero）＋可选 PDF 附挂；返回汇总。"""
    records = parse_export(export_path)
    keep, skipped = _classify(records)
    matches, pdf_extra = {}, 0
    if str(attach_dir or "").strip():
        pdfs = _scan_pdfs(attach_dir)
        matches, pdf_extra = _match_pdfs(keep, pdfs)
    imported, pdf_ok, pdf_fail = [], 0, 0
    for i, r in enumerate(keep):
        e = inbox.add_entry(r, source="zotero")
        imported.append({"id": e["id"], "title": r["title"]})
        if i in matches:
            try:
                inbox.attach_pdf(e["id"], matches[i], enrich=False)
                pdf_ok += 1
            except (ValueError, OSError):
                pdf_fail += 1
    return {"total": len(records), "imported": len(imported),
            "skipped": skipped, "pdf_attached": pdf_ok, "pdf_failed": pdf_fail,
            "pdf_unmatched": pdf_extra, "inbox_count": inbox.count()}
