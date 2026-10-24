# -*- coding: utf-8 -*-
"""export.py — 引用导出（2026-10-24 P2）。

三件事：
1. csl_items()：refs 题录 → CSL JSON 条目（供前端 citeproc-js 渲染样式引文）；
2. 写出器：BibTeX / RIS / CSL JSON 三种纯文本格式（后端纯标准库）；
3. 落盘：文献库浏览器\\导出\\<名>（pathlib 写法，_confine 限制在库内）。

导出范围（scope）由 app.py 解析成文件名列表后传入；键 = PDF 文件名（与 refs 同键）。
"""
import json
import os
import re
from datetime import datetime

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LIB_ROOT = os.path.dirname(APP_DIR) + os.sep
EXPORT_DIR = os.path.join(APP_DIR, "导出")

CSL_TYPE = {  # refs 类型 → CSL type（当前一一对应，留映射位以备扩展）
    "article-journal": "article-journal", "thesis": "thesis", "report": "report",
    "book": "book", "chapter": "chapter", "paper-conference": "paper-conference",
    "manuscript": "manuscript", "dataset": "dataset", "webpage": "webpage",
    "misc": "article",
}


def _confine(path, root):
    full = os.path.realpath(os.path.abspath(path))
    rootr = os.path.realpath(os.path.abspath(root))
    if full != rootr and not full.startswith(rootr + os.sep):
        raise ValueError("path escapes allowed dir: " + full)
    return full


# ---------------------------------------------------------------- CSL JSON

def csl_item(fn, rec, path=""):
    """单条题录 → CSL JSON dict（citeproc-js 直接可吃）。"""
    it = {"id": fn, "type": CSL_TYPE.get(rec.get("type"), "article")}
    if rec.get("title"):
        it["title"] = rec["title"]
    authors = []
    for a in rec.get("authors") or []:
        if a.get("family"):
            au = {"family": a["family"]}
            if a.get("given"):
                au["given"] = a["given"]
            authors.append(au)
        elif a.get("literal"):
            authors.append({"literal": a["literal"]})
    if authors:
        it["author"] = authors
    if rec.get("container"):
        it["container-title"] = rec["container"]
    if rec.get("container-short"):
        it["container-title-short"] = rec["container-short"]
    for k, dst in (("volume", "volume"), ("issue", "issue"), ("pages", "page"),
                   ("publisher", "publisher"), ("lang", "language"), ("doi", "DOI"),
                   ("url", "URL")):
        if rec.get(k):
            it[dst] = rec[k]
    y = rec.get("year")
    if y:
        try:
            parts = [int(y)]
            d = str(rec.get("date") or "")
            extra = re.match(r"^\d{4}[-/](\d{1,2})(?:[-/](\d{1,2}))?", d)
            if extra:
                parts.append(int(extra.group(1)))
                if extra.group(2):
                    parts.append(int(extra.group(2)))
            it["issued"] = {"date-parts": [parts]}
        except ValueError:
            pass
    if rec.get("type") == "thesis" and rec.get("publisher"):
        it["publisher"] = rec["publisher"]   # 学位论文的 publisher 存授予机构
    return it


def csl_items(file_recs, with_note=False):
    """[(fn, rec, rel_path)] → CSL JSON list。with_note：加 note 字段（库内路径）。"""
    out = []
    for fn, rec, path in file_recs:
        it = csl_item(fn, rec)
        if with_note:
            it["note"] = "LitBrowser: " + path
        if rec.get("citekey"):
            it["citekey"] = rec["citekey"]
        out.append(it)
    return out


# ---------------------------------------------------------------- BibTeX

_BIB_TYPE = {"article-journal": ("article", "journal"), "thesis": ("phdthesis", "school"),
             "report": ("techreport", "institution"), "book": ("book", "publisher"),
             "chapter": ("incollection", "booktitle"), "paper-conference": ("inproceedings", "booktitle"),
             "manuscript": ("unpublished", None), "dataset": ("misc", None),
             "webpage": ("misc", None), "misc": ("misc", None)}


def _tex_escape(s):
    return (str(s).replace("\\", "\\textbackslash{}")
            .replace("&", "\\&").replace("%", "\\%").replace("$", "\\$")
            .replace("#", "\\#").replace("_", "\\_")
            .replace("{", "\\{").replace("}", "\\}")
            .replace("~", "\\textasciitilde{}").replace("^", "\\textasciicircum{}"))


def bibtex_entry(fn, rec, path=""):
    entry_type, container_field = _BIB_TYPE.get(rec.get("type"), ("article", "journal"))
    key = rec.get("citekey")
    if not key:
        import refs
        key = refs.make_citekey(rec, fn)
    lines = []
    journal = rec.get("container-short") or rec.get("container") or ""
    if rec.get("type") == "thesis":
        # 学位论文：机构统一进 school，container 不再作第二 school（验收 #4 双字段）
        container_field = None
    if rec.get("authors"):
        names = []
        for a in rec["authors"]:
            if a.get("given"):
                names.append("%s, %s" % (_tex_escape(a["family"]), _tex_escape(a["given"])))
            else:
                names.append(_tex_escape(a["family"]))
        lines.append("  author = {%s}" % " and ".join(names))
    if rec.get("title"):
        lines.append("  title = {{%s}}" % _tex_escape(rec["title"]))
    if journal and container_field:
        lines.append("  %s = {%s}" % (container_field, _tex_escape(journal)))
    if rec.get("volume"):
        lines.append("  volume = {%s}" % _tex_escape(rec["volume"]))
    if rec.get("issue"):
        lines.append("  number = {%s}" % _tex_escape(rec["issue"]))
    if rec.get("pages"):
        lines.append("  pages = {%s}" % _tex_escape(rec["pages"].replace("–", "--").replace("—", "--")))
    if rec.get("year"):
        lines.append("  year = {%s}" % _tex_escape(rec["year"]))
    if rec.get("publisher") and rec.get("type") != "thesis":
        lines.append("  publisher = {%s}" % _tex_escape(rec["publisher"]))
    elif rec.get("publisher"):
        lines.append("  school = {%s}" % _tex_escape(rec["publisher"]))
    if rec.get("doi"):
        lines.append("  doi = {%s}" % _tex_escape(rec["doi"]))
    if rec.get("url"):
        lines.append("  url = {%s}" % _tex_escape(rec["url"]))
    if rec.get("lang"):
        lines.append("  language = {%s}" % _tex_escape(rec["lang"]))
    if path:
        lines.append("  file = {%s:PDF}" % path)   # Zotero 导入可挂附件
    body = ",\n".join(lines)
    return "@%s{%s,\n%s\n}\n" % (entry_type, key, body)


def bibtex(file_recs):
    head = ("%% 文献库浏览器导出 · BibTeX · %s · %d 条\n"
            "%% citekey 由 LitBrowser 生成（Better BibTeX 风格）；file 字段为库内相对路径，导入 Zotero 可挂附件\n\n")
    return (head % (datetime.now().strftime("%Y-%m-%d %H:%M"), len(file_recs))
            + "\n".join(bibtex_entry(fn, rec, path) for fn, rec, path in file_recs))


# ---------------------------------------------------------------- RIS

_RIS_TYPE = {"article-journal": "JOUR", "thesis": "THES", "report": "RPRT", "book": "BOOK",
             "chapter": "CHAP", "paper-conference": "CONF", "manuscript": "UNSP",
             "dataset": "DATA", "webpage": "ELEC", "misc": "GEN"}


def ris_entry(fn, rec, tags=None, note=""):
    out = ["TY  - " + _RIS_TYPE.get(rec.get("type"), "GEN")]
    for a in rec.get("authors") or []:
        out.append("AU  - %s%s" % (a.get("family", ""), (", " + a["given"]) if a.get("given") else ""))
    if rec.get("title"):
        out.append("TI  - " + rec["title"])
        out.append("T1  - " + rec["title"])
    if rec.get("container"):
        out.append("JO  - " + rec["container"])
        out.append("T2  - " + rec["container"])
    if rec.get("volume"):
        out.append("VL  - " + str(rec["volume"]))
    if rec.get("issue"):
        out.append("IS  - " + str(rec["issue"]))
    if rec.get("pages"):
        pg = str(rec["pages"])
        m = re.match(r"^([A-Za-z]?\d+)[\u2013\u2014-](\w+)$", pg)
        out.append(("SP  - %s\nEP  - %s" % (m.group(1), m.group(2))) if m else "SP  - " + pg)
    if rec.get("year"):
        out.append("PY  - " + str(rec["year"]))
    if rec.get("date"):
        out.append("DA  - " + str(rec["date"]))
    if rec.get("doi"):
        out.append("DO  - " + str(rec["doi"]))
    if rec.get("url"):
        out.append("UR  - " + str(rec["url"]))
    if rec.get("publisher"):
        out.append("PB  - " + str(rec["publisher"]))
    if rec.get("lang"):
        out.append("LA  - " + str(rec["lang"]))
    for t in (tags or []):
        out.append("KW  - " + str(t))
    if note:
        out.append("N1  - " + re.sub(r"[\r\n]+", "; ", str(note))[:400])   # 验收 #5：换行破坏行结构
    if rec.get("citekey"):
        out.append("ID  - " + str(rec["citekey"]))
    out.append("ER  - ")
    return "\n".join(out) + "\n"


def ris(file_recs, meta=None):
    """meta: {fn: {tags, comment}}（可选， userdata 星级标签评注并入，Zotero 导入可见）。"""
    meta = meta or {}
    parts = ["文献库浏览器导出 · RIS · %s · %d 条\n\n"
             % (datetime.now().strftime("%Y-%m-%d %H:%M"), len(file_recs))]
    for fn, rec, path in file_recs:
        m = meta.get(fn) or {}
        parts.append(ris_entry(fn, rec, tags=m.get("tags"), note=m.get("comment")))
        parts.append("\n")
    return "".join(parts)


# ---------------------------------------------------------------- 落盘

def export_path(name):
    os.makedirs(EXPORT_DIR, exist_ok=True)
    safe = re.sub(r'[\\/:*?"<>|]', "_", str(name or "export")).strip()
    if not safe or safe.startswith("."):
        safe = "export_" + datetime.now().strftime("%Y%m%d_%H%M%S")
    if re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM\d|LPT\d)(\.[^.]*)?", safe):
        safe = "_" + safe   # Windows 保留名（验收 #12）
    return _confine(os.path.join(EXPORT_DIR, safe), EXPORT_DIR), safe


def write_text(name, text):
    """写导出文件（pathlib 写法），返回 (完整路径, 文件名, 字节数)。"""
    from pathlib import Path
    fp, safe = export_path(name)
    Path(fp).write_text(text, encoding="utf-8")
    return fp, safe, len(text.encode("utf-8"))


def write_bytes(name, data):
    fp, safe = export_path(name)
    from pathlib import Path
    Path(fp).write_bytes(data)
    return fp, safe, len(data)


if __name__ == "__main__":
    import refs
    import scanner
    scan = scanner.scan_library()
    phd_files, _ = scanner.scan_phd()
    doc = refs.snapshot()["files"]
    items = []
    seen = set()
    for t in scan["topics"]:
        for p in t["papers"]:
            if p.get("is_sm") or p.get("is_dup") or p["file"] in seen:
                continue
            seen.add(p["file"])
            rec = doc.get(p["file"])
            if rec and rec.get("title"):
                items.append((p["file"], rec, p.get("path", "")))
    print("可导出条目（有题名题录）:", len(items))
    fn, rec, path = items[0]
    print("--- CSL:", json.dumps(csl_item(fn, rec), ensure_ascii=False)[:300])
    print("--- BibTeX:")
    print(bibtex_entry(fn, rec, path))
    print("--- RIS:")
    print(ris_entry(fn, rec))
