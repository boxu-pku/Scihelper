# -*- coding: utf-8 -*-
# [P1-2026-10-26] 自老版根目录移植入 backend.domain：路径常量改 config；crossref 缓存隔离私有目录并加 urlguard；包内导入；逻辑零改动
"""refs.py — 结构化题录底座（2026-10-24 P1）。

存储：data\\refs.json，键 = PDF 文件名（与 userdata.json 同键约定），原子写入。
四条补全通路：引用行正则解析 / 文献池反哺 / 文件名兜底 / PDF 首页提取（fitz 可选）；
联网补全走 Crossref（api.crossref.org，磁盘缓存 + 失败排队）。
citekey：Better BibTeX 风格 li2018continuous。方案见《功能升级方案_引用导出_2026-10-24.md》P1。
"""
from backend import config
from copy import deepcopy
import json
import os
import re
import shutil
import threading
import time
import unicodedata
import urllib.request
from datetime import datetime
from pathlib import Path

APP_DIR = str(config.app_root())
LIB_ROOT = str(config.library_root()) + os.sep
DATA_DIR = str(config.data_dir())
REFS_FILE = os.path.join(DATA_DIR, "refs.json")
CROSSREF_DIR = str(config.desktop_data_dir() / "crossref_cache")   # 双活隔离：软件私有缓存

VALID_TYPES = ("article-journal", "thesis", "report", "book", "chapter",
               "paper-conference", "manuscript", "dataset", "webpage", "misc")
EDIT_FIELDS = ("type", "title", "container", "container-short", "volume", "issue",
               "pages", "date", "year", "doi", "url", "publisher", "lang", "citekey")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _confine(path, root):
    """规范化并把读写路径限制在 root 目录内（禁止 ../ 越界）。"""
    full = os.path.realpath(os.path.abspath(path))
    rootr = os.path.realpath(os.path.abspath(root))
    if full != rootr and not full.startswith(rootr + os.sep):
        raise ValueError("path escapes allowed dir: " + full)
    return full


def _lib_path(rel):
    """库内相对路径 → 受限绝对路径（app._safe_realpath 同款范式：realpath + 前缀校验）。
    越界或含 .. 时返回 None。"""
    if not rel or ".." in str(rel):
        return None
    full = os.path.realpath(os.path.join(LIB_ROOT, str(rel).replace("\\", "/")))
    root = os.path.realpath(LIB_ROOT)
    if full == root or full.startswith(root + os.sep):
        return full
    return None


_lock = threading.RLock()
_cache = None
_cache_mtime = None


def _new_doc():
    return {"files": {}, "pending_dois": []}


def load():
    global _cache, _cache_mtime
    with _lock:
        mtime = os.path.getmtime(REFS_FILE) if os.path.isfile(REFS_FILE) else None
        if _cache is not None and mtime == _cache_mtime:
            return _cache
        if mtime is not None:
            try:
                with open(REFS_FILE, "r", encoding="utf-8") as f:
                    _cache = json.load(f)
                    _cache.setdefault("files", {})
                    _cache.setdefault("pending_dois", [])
                    _cache_mtime = mtime
                    return _cache
            except (OSError, json.JSONDecodeError):
                pass
        _cache = _new_doc()
        _save_locked(_cache)
        return _cache


def _write_json(path, obj):
    """统一 JSON 落盘（pathlib 写法）。path 须先经 _confine 校验。"""
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def _save_locked(doc):
    """与 data._save_locked 同一策略：tmp 名带 pid，替换被占用时退避重试。"""
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = _confine(os.path.join(
        DATA_DIR, "refs.json.tmp.%d.%d" % (os.getpid(), threading.get_ident())), DATA_DIR)
    _write_json(tmp, doc)
    try:
        for i in range(12):
            try:
                os.replace(tmp, REFS_FILE)
                break
            except PermissionError:
                if i == 11:
                    raise
                time.sleep(0.04 * (i + 1))
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    global _cache_mtime
    _cache_mtime = os.path.getmtime(REFS_FILE)


# ---------------------------------------------------------------- 引用文本解析

_DOI_RX = re.compile(r"\b(10\.\d{4,9}/[^\s\"\u3011\u3010（）)，。；、\]\[]+)\b")
_TITLE_RX = re.compile("[\"\u201c]([^\"\u201d]{15,})[\"\u201d]")
_YEAR_RX = re.compile(r"\b((?:19|20)\d{2})\b")
_DATE_PAREN_RX = re.compile(
    r"[（(]\s*((?:19|20)\d{2})(?:[-\u2013/](\d{1,2}))?(?:[-\u2013/](\d{1,2}))?[^）)]{0,24}[）)]")
_VOLBOLD_RX = re.compile(r"\*\*\s*([A-Za-z]?\d{1,5}[A-Za-z]?)\s*\*\*")
_ISSUE_RX = re.compile(r"\b(\d{1,4})\s*\(\s*(\d{1,3})\s*\)")
_PAGES_RX = re.compile(r"[,，]\s*([A-Za-z]?\d{1,6}[eE]?[\dA-Za-z]{0,4}(?:[\u2013\u2014-]\d{1,6})?)\s*[（(]")

_T_THESIS = re.compile("博士(?:学位)?论文|[Dd]issertation|Ph\\.?\\s?D\\.?\\s*(?:thesis|dissertation)")
_T_REPORT = re.compile("[Tt]echnical\\s+[Rr]eport|[Rr]eport\\s*(?:No|number)|LA-UR|技术报告|研究报告")
_T_CONF = re.compile("[Pp]roceedings|Conf\\.|会议论文集|Symposium")
_T_ARXIV = re.compile("arxiv", re.I)
_T_BOOK = re.compile("\\b[Pp]ress\\b|\\b[Ss]pringer\\b|\\b出版\\b|Monograph")

_NAME_STOP = {"et", "al", "and", "eds", "editors", "等"}


def _clean_md(s):
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", "\\1", s)
    return s.replace("**", "").replace("*", "").strip()


def _split_name(token):
    token = token.strip().strip(",，.")
    if not token:
        return None
    parts = token.split()
    if len(parts) >= 2:
        family = parts[-1].strip(".")
        given = " ".join(p for p in parts[:-1]).strip()
        if family and family.lower() not in _NAME_STOP:
            return {"family": family, "given": given}
        return None
    if re.search(r"[A-Za-z\u4e00-\u9fff]", token) and token.lower() not in _NAME_STOP:
        return {"family": token.strip("."), "given": ""}
    return None


def parse_authors(head):
    """引用行作者段 → [{family,given}]。剔除括号内机构/注记、et al. 截断与粗体星号。"""
    head = re.sub(r"[（(][^（()）]*[）)]", " ", head)
    head = re.split(r"[,，]?\s*(?:et\s+al\.?|and\s+others|等\b)", head, flags=re.I)[0]
    out = []
    for tok in re.split(r"[,，;；]", head):
        tok = tok.replace("*", "").strip()
        if not tok or re.search(r"\d", tok) or tok.lower() in _NAME_STOP:
            continue
        n = _split_name(tok)
        if n and len(n["family"]) <= 40 and not _VOLBOLD_RX.search(tok):
            out.append(n)
    return out[:30]


def _guess_type(text):
    if _T_THESIS.search(text):
        return "thesis"
    if _T_REPORT.search(text):
        return "report"
    if _T_ARXIV.search(text):
        return "manuscript"
    if _T_CONF.search(text):
        return "paper-conference"
    if _T_BOOK.search(text) and not _VOLBOLD_RX.search(text) and not re.search(r"\d{4}", text):
        return "book"
    return "article-journal"


def parse_citation(citation):
    """引用行自由文本 → 题录 dict（字段可缺）。覆盖率以 __main__ 自测为准。"""
    rec = {}
    if not citation:
        return rec
    text = re.split(r"。\s*\*\*注\*\*|\*\*注\*\*", citation.strip())[0]

    m = _DOI_RX.search(text)
    if m:
        rec["doi"] = m.group(1).rstrip(".,;:")   # 保留原始大小写（比较时再 lower）

    tm = _TITLE_RX.search(text)
    title = ""
    head, tail = "", text
    if tm:
        title = _clean_md(tm.group(1)).strip(" .,，")
        head, tail = text[:tm.start()], text[tm.end():]

    dm = _DATE_PAREN_RX.search(tail) or _DATE_PAREN_RX.search(text)
    if dm:
        rec["year"] = dm.group(1)
        if dm.group(2) and dm.group(3):
            rec["date"] = "%s-%02d-%02d" % (dm.group(1), int(dm.group(2)), int(dm.group(3)))
        elif dm.group(2):
            rec["date"] = "%s-%02d" % (dm.group(1), int(dm.group(2)))
    else:
        ym = _YEAR_RX.search(tail) or _YEAR_RX.search(head)
        if ym:
            rec["year"] = ym.group(1)

    if title:
        rec["title"] = title
    rec["type"] = _guess_type(text)

    tail_plain = _clean_md(tail)
    vm = _VOLBOLD_RX.search(tail)
    if vm:
        rec["volume"] = vm.group(1)
    im = _ISSUE_RX.search(tail_plain)
    if im and im.group(1) == rec.get("volume"):
        rec["issue"] = im.group(2)
    pm = _PAGES_RX.search(tail_plain)
    if pm:
        rec["pages"] = pm.group(1)

    # 期刊名：题名之后到 卷/页/年份 之前的文本
    if tm:
        seg = _clean_md(tail.split("·")[0])
        seg = re.split(r"\*\*", seg)[0]
        if rec.get("volume"):
            seg = re.split(r"(?<![A-Za-z])" + re.escape(str(rec["volume"])) + r"(?![A-Za-z])", seg)[0]
        if pm:
            seg = seg.split(pm.group(1))[0]
        seg = seg.strip(" ,，;；-\u2013\u2014()（）")   # 保留尾部句点：期刊缩写常以 . 结尾（Phys. Rev. Lett.）
        seg = re.sub(r"[,，(（]?\s*(?:19|20)\d{2}[^)）]*[)）]?\s*$", "", seg).strip(" ,，")
        # 无粗体卷号的引用（如 "J. Appl. Phys. 137, 115902 (2025)"）：期刊名尾部
        # 独立数字组即卷号，拆出（期刊名几乎不以数字结尾）
        if not rec.get("volume"):
            m2 = re.search(r"^(.*?[^\s\d])\s+(\d{1,4})$", seg)
            if m2:
                rec["volume"] = m2.group(2)
                seg = m2.group(1).strip(" ,，")
        if 2 <= len(seg) <= 90 and re.search(r"[A-Za-z\u4e00-\u9fff]", seg):
            rec["container-short"] = seg
            if rec["type"] == "article-journal" and not _T_ARXIV.search(seg):
                rec.setdefault("container", seg)
    if _T_ARXIV.search(text):
        am = re.search(r"arxiv[:\s.]*(\d{4}\.\d{4,5})", text, re.I)
        if am:
            rec["container-short"] = "arXiv"
            rec["url"] = "https://arxiv.org/abs/" + am.group(1)
            rec["type"] = "manuscript"
            rec.pop("volume", None)

    authors = parse_authors(head)
    if authors:
        rec["authors"] = authors
    return rec


# ---------------------------------------------------------------- citekey

_CK_STOP = {"a", "an", "the", "of", "in", "on", "for", "to", "and", "with",
            "from", "new", "via", "its", "their", "study", "effect", "effects"}


def _ascii_fold(s):
    s = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in s if not unicodedata.combining(c))


def make_citekey(rec, filename=""):
    """li2018continuous 式；一作姓非 ASCII（中文）时退文件名 ASCII 段。"""
    fam = ""
    for a in rec.get("authors") or []:
        fam = re.sub(r"[^a-z0-9]", "", _ascii_fold(a.get("family") or "").lower())
        if fam:
            break
    if not fam:
        m = re.search(r"([A-Za-z][A-Za-z\-]{1,})", os.path.splitext(os.path.basename(filename))[0])
        if m:
            fam = m.group(1).lower()
    year = rec.get("year") or ""
    word = ""
    for w in re.split(r"[^A-Za-z0-9]+", _ascii_fold(rec.get("title") or "")):
        w = w.lower()
        if len(w) >= 3 and w not in _CK_STOP:
            word = w
            break
    key = (fam or "ref") + year + word
    return re.sub(r"[^a-z0-9]", "", key)[:40] or "ref"


def ensure_citekeys(doc=None):
    """全库补齐缺失 citekey 并消解冲突（citekey_manual 手填键不动）。"""
    with _lock:
        doc = doc or load()
        files = doc["files"]
        fixed = [k for k, v in files.items() if not v.get("citekey")]
        for fn in fixed:
            files[fn]["citekey"] = make_citekey(files[fn], fn)
        seen = {}
        for fn in sorted(files):
            v = files[fn]
            k = v.get("citekey") or ""
            if not k:
                continue
            if v.get("citekey_manual"):
                seen[k] = fn
                continue
            if k in seen:
                base, suf = k, "a"
                while base + suf in seen:
                    suf = chr(ord(suf) + 1) if suf[-1] < "z" else suf + "a"   # z 后双字母，不产生非法字符
                v["citekey"] = base + suf
                seen[v["citekey"]] = fn
            else:
                seen[k] = fn
        if fixed:
            _save_locked(doc)
        return len(fixed)


# ---------------------------------------------------------------- 文件名兜底 / 池反哺

_AY_RX = re.compile(r"([A-Za-z\u4e00-\u9fff][\w'\-]*)\s+((?:19|20)\d{2})")


def _filename_fallback(rec, author_year):
    """author_year 如 'Gregor 2017'：补 year 与一作姓氏（仅填空）。"""
    m = _AY_RX.match(author_year or "")
    if not m:
        return rec
    rec.setdefault("year", m.group(2))
    if not rec.get("authors"):
        rec["authors"] = [{"family": m.group(1), "given": ""}]
    return rec


def _pool_seed(doc):
    """文献池已下载条目（file 已核销）→ 播种初始题录（只建缺失记录）。
    2026-10-24 验收 M1：池 file 字段可能是路径形式，键统一 basename 归一化；
    存量带路径前缀的孤儿键在此一并迁移（basename 键已存在则删除孤儿）。"""
    from backend.domain import data
    added = 0
    with _lock:
        for k in list(doc["files"]):
            if "/" not in k and "\\" not in k:
                continue
            base = os.path.basename(k)
            orphan = doc["files"].pop(k)
            # 未核对的池孤儿直接删（下方从池重新播种，顺带修正 DOI 大小写/作者解析）；
            # 已核对或手填/联网的记录改名保留
            if (orphan.get("verified") or orphan.get("source") in ("manual", "crossref")) \
                    and base not in doc["files"]:
                orphan["updated"] = _now()
                doc["files"][base] = orphan
        # 池 file 路径形式归一为 basename（审计 B3：改名/核销的精确匹配不再漏）
        with data._lock:
            u = data.load()
            fixed = False
            for e in u.get("pool", []):
                ef = str(e.get("file") or "")
                if ("/" in ef or "\\" in ef):
                    base = os.path.basename(ef.replace("\\", "/"))
                    e["file"] = base
                    fixed = True
            if fixed:
                data._save_locked(u)
        for e in data.load().get("pool", []):
            fn = os.path.basename(str(e.get("file") or "").replace("\\", "/"))
            if not fn or e.get("status") != "downloaded" or fn in doc["files"]:
                continue
            rec = {}
            doi = str(e.get("doi") or "").strip()
            if doi and _DOI_RX.fullmatch(doi):
                rec["doi"] = doi
            if e.get("cite"):
                rec.update({k: v for k, v in parse_citation(str(e["cite"])).items() if v})
            if e.get("title") and not rec.get("title"):
                rec["title"] = str(e["title"]).strip()[:300]
            if rec:
                rec["source"] = "pool"
                rec["verified"] = False
                rec["updated"] = _now()
                doc["files"][fn] = rec
                added += 1
        if added:
            _save_locked(doc)
    return added


def build_offline(scan=None, force=False):
    """离线全量构建：引用行解析 + 池反哺 + 文件名兜底。
    已有记录只补空字段（verified/manual/crossref 记录原样保留）。"""
    from backend.domain import scanner
    scan = scan or scanner.scan_library()
    mains = [p for t in scan["topics"] for p in t["papers"]
             if not (p.get("is_sm") or p.get("is_dup"))]
    with _lock:
        doc = load()
        _pool_seed(doc)
        created, filled = 0, 0
        for p in mains:
            fn = p["file"]
            rec = parse_citation(p.get("citation") or "")
            _filename_fallback(rec, p.get("author_year") or "")
            if not rec:
                continue
            cur = doc["files"].get(fn)
            if cur is None or (force and not cur.get("verified")
                               and cur.get("source") not in ("manual", "crossref")):
                if cur is None:
                    created += 1
                else:
                    filled += 1   # 验收 m1：force 替换计入"补空"口径
                src = cur.get("source") if (cur and cur.get("source") in ("manual", "crossref")) else "parsed"
                newrec = dict(rec)
                newrec["source"] = src
                newrec["verified"] = bool(cur and cur.get("verified"))
                newrec["updated"] = _now()
                if cur:
                    for k, v in cur.items():
                        if v and not newrec.get(k):
                            if k == "citekey" and not cur.get("citekey_manual"):
                                continue   # force 重建：非手填 citekey 重新生成
                            newrec[k] = v
                doc["files"][fn] = newrec
            else:
                n = 0
                for k, v in rec.items():
                    if v and not cur.get(k):
                        cur[k] = v
                        n += 1
                if n:
                    cur["updated"] = _now()
                    filled += 1
        _save_locked(doc)
    ensure_citekeys(doc)
    return {"created": created, "filled": filled, "total": len(load()["files"])}


# ---------------------------------------------------------------- PDF 首页提取（可选依赖）

def pdf_extract(path, want_title=False):
    """fitz 抽首页 DOI/arXiv/（thesis）题名猜测。fitz 缺失或 PDF 损坏返回 {}。
    path 须为调用方经 _lib_path/_confine 校验过的库内绝对路径。"""
    try:
        import fitz
    except ImportError:
        return {}
    out = {}
    try:
        with fitz.open(path) as doc:
            n = min(2, doc.page_count)
            text = "\n".join(doc[i].get_text() for i in range(n))
            m = _DOI_RX.search(text)
            if m:
                out["doi"] = m.group(1).rstrip(".,;:")
            am = re.search(r"arxiv[:\s.]*(\d{4}\.\d{4,5})", text, re.I)
            if am:
                out["arxiv"] = am.group(1)
            if want_title:
                # 博士论文题名页：页首大字号行拼接（粗启发式，source=pdf 待人工核对）。
                # 验收 n5：剔除 "Submitted in Partial Fulfillment…" 类套话行
                d = doc[0].get_text("dict")
                spans = [(s["size"], s["text"].strip())
                         for b in d.get("blocks", []) for l in b.get("lines", [])
                         for s in l.get("spans", []) if s["text"].strip()]
                _TIT_JUNK = re.compile(r"Submitted|Fulfillment|[Dd]issertation|[Tt]hesis\b|_by_|作者|指导教师|学位论文", re.I)
                if spans:
                    sizes = sorted(s[0] for s in spans)
                    p90 = sizes[int(len(sizes) * 0.9)]
                    bigs = [t for sz, t in spans
                            if sz >= max(p90, 12) and 4 <= len(t) <= 120 and not _TIT_JUNK.search(t)]
                    if bigs:
                        guess = " ".join(bigs[:3]).strip()
                        if 8 <= len(guess) <= 240:
                            out["title_guess"] = guess
    except Exception:
        return {}
    return out


# ---------------------------------------------------------------- Crossref（联网可选）

_CROSSREF_HOST = "https://api.crossref.org/works/"
_TYPE_MAP = {
    "journal-article": "article-journal", "book-chapter": "chapter", "book": "book",
    "proceedings-article": "paper-conference", "report": "report",
    "dissertation": "thesis", "posted-content": "manuscript", "dataset": "dataset",
}


def _valid_doi(doi):
    doi = str(doi or "").strip().lower()
    if not re.fullmatch(r"10\.\d{4,9}/[^\s\"<>]{3,}", doi) or len(doi) > 120:
        return None
    if "://" in doi or " " in doi:
        return None
    return doi


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def crossref(doi):
    """DOI → Crossref 题录 dict（磁盘缓存优先；失败抛异常由调用方排队）。
    固定主机 api.crossref.org、禁重定向、DOI 白名单校验。"""
    doi = _valid_doi(doi)
    if not doi:
        raise ValueError("DOI 格式非法")
    os.makedirs(CROSSREF_DIR, exist_ok=True)
    import hashlib
    cache_fp = _confine(os.path.join(CROSSREF_DIR,
                                     hashlib.sha256(doi.encode()).hexdigest() + ".json"),
                        CROSSREF_DIR)
    if os.path.isfile(cache_fp):
        try:
            with open(cache_fp, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("ok"):
                return cached["rec"]
        except (OSError, json.JSONDecodeError):
            pass   # 缓存损坏按未命中处理，直接重查 Crossref
    url = _CROSSREF_HOST + urllib.request.quote(doi, safe="/")
    from backend.urlguard import check as _urlcheck
    _urlcheck(url)   # SSRF 防护：仅 http/https 且拒绝内网/环回/保留地址
    req = urllib.request.Request(url, headers={
        "User-Agent": "LitBrowser-refs/1.0 (local personal literature tool)",
        "Accept": "application/json",
    })
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(req, timeout=12) as r:
        msg = json.loads(r.read().decode("utf-8")).get("message", {})
    rec = {}
    titles = msg.get("title") or []
    if titles:
        rec["title"] = str(titles[0]).strip()[:400]
    authors = []
    for a in msg.get("author") or []:
        if a.get("family"):
            authors.append({"family": a["family"], "given": a.get("given") or ""})
        elif a.get("name"):
            authors.append({"family": a["name"], "given": ""})
    if authors:
        rec["authors"] = authors[:40]
    cont = msg.get("container-title") or []
    if cont:
        rec["container"] = str(cont[0]).strip()[:160]
    conts = msg.get("short-container-title") or []
    if conts:
        rec["container-short"] = str(conts[0]).strip()[:80]
    for k in ("volume", "issue", "page", "publisher", "language"):
        if msg.get(k):
            rec[{"page": "pages", "language": "lang"}.get(k, k)] = str(msg[k]).strip()[:80]
    rec["pages"] = rec.get("pages", "").replace("\u2010", "-")
    dp = (msg.get("published") or msg.get("issued") or {}).get("date-parts") or [[]]
    if dp and dp[0]:
        rec["year"] = str(dp[0][0])
        if len(dp[0]) >= 3:
            rec["date"] = "%s-%02d-%02d" % (dp[0][0], int(dp[0][1]), int(dp[0][2]))
        elif len(dp[0]) == 2:
            rec["date"] = "%s-%02d" % (dp[0][0], int(dp[0][1]))
    rec["doi"] = str(msg.get("DOI") or doi)
    if msg.get("URL"):
        rec["url"] = str(msg["URL"]).strip()[:300]
    rec["type"] = _TYPE_MAP.get(msg.get("type"), "misc")
    if not (rec.get("title") or rec.get("authors")):
        raise RuntimeError("Crossref 返回缺少题名/作者")
    _write_json(cache_fp, {"ok": True, "rec": rec})
    return rec


# ---------------------------------------------------------------- 后台补全线程

_enrich_state = {"running": False, "phase": "", "total": 0, "done": 0,
                 "updated": 0, "errors": [], "started_at": "", "finished_at": ""}


def enrich_status():
    with _lock:
        return dict(_enrich_state)


def snapshot():
    """锁内深拷贝当前题录（验收 M4：enrich 线程变更与请求线程序列化的并发防护）。"""
    import copy
    with _lock:
        return copy.deepcopy(load())


def start_enrich(files=None, use_pdf=True, online=True):
    """后台补全：PDF 提取 →（有 DOI 时）Crossref。返回 {started,total}。
    targets：files 列表；None = 全库缺 DOI/题名者。"""
    with _lock:
        if _enrich_state["running"]:
            out = enrich_status()
            out.update({"started": False, "reason": "已有补全任务在跑"})
            return out
    from backend.domain import scanner
    scan = scanner.scan_library()
    mains = [p for t in scan["topics"] for p in t["papers"]
             if not (p.get("is_sm") or p.get("is_dup"))]
    if files is not None:
        want = set(files)
        targets = [p for p in mains if p["file"] in want]
    else:
        targets = []
        doc = load()
        for p in mains:
            r = doc["files"].get(p["file"]) or {}
            if not r.get("doi") or not r.get("title") or (p.get("is_thesis") and not r.get("title")):
                targets.append(p)

    def worker():
        import time
        _enrich_state.update(running=True, phase="pdf", total=len(targets), done=0,
                             updated=0, errors=[], started_at=_now(), finished_at="")
        queue_dirty = False
        try:
            with _lock:
                doc = load()
            for i, p in enumerate(targets):
                fn = p["file"]
                pdf_path = _lib_path(p.get("path"))
                with _lock:
                    newly = fn not in doc["files"]
                    if newly:   # 占位（若本轮无所获，循环末撤回——验收 M2）
                        doc["files"][fn] = {"source": "pdf", "verified": False, "updated": _now()}
                    rec = doc["files"][fn]
                # 网络/重活放锁外：PDF 提取 + Crossref
                got = {}
                if use_pdf and pdf_path and os.path.isfile(pdf_path):
                    got = pdf_extract(pdf_path, want_title=bool(p.get("is_thesis")))
                cr = None
                if online and rec.get("doi") and not rec.get("verified"):
                    try:
                        cr = crossref(rec["doi"])
                    except Exception as ex:
                        with _lock:
                            _enrich_state["errors"] = (_enrich_state["errors"] +
                                                       [fn + ": " + str(ex)])[:100]
                        pd_ = doc.setdefault("pending_dois", [])
                        pair = [fn, rec.get("doi", "")]
                        if pair[1] and pair not in pd_:
                            pd_.append(pair)
                            queue_dirty = True   # 验收 M3：失败队列必须落盘
                with _lock:
                    changed = False
                    rec = doc["files"].get(fn)
                    if rec is None and newly:
                        rec = doc["files"][fn] = {"source": "pdf", "verified": False,
                                                  "updated": _now()}
                    if got.get("doi") and not rec.get("doi"):
                        rec["doi"] = got["doi"]
                        rec["source"] = "pdf"
                        changed = True
                    if got.get("arxiv") and not rec.get("url"):
                        rec.setdefault("container-short", "arXiv")
                        rec["url"] = "https://arxiv.org/abs/" + got["arxiv"]
                        rec["type"] = "manuscript"
                        rec["source"] = "pdf"
                        changed = True
                    if got.get("title_guess") and not rec.get("title"):
                        rec["title"] = got["title_guess"]
                        rec["source"] = "pdf"
                        changed = True
                    if cr:
                        soft = rec.get("source") in ("parsed", "pdf", "pool")
                        for k, v in cr.items():
                            if v and (k not in rec or not rec.get(k) or soft):
                                rec[k] = v
                                changed = True
                        if soft:
                            rec["source"] = "crossref"
                            changed = True
                    if changed:
                        rec["updated"] = _now()
                        _enrich_state["updated"] += 1
                        _save_locked(doc)
                    elif newly:
                        doc["files"].pop(fn, None)   # 验收 M2：无所获的占位撤回
                        if queue_dirty:
                            _save_locked(doc)   # 顺带把失败队列落盘
                with _lock:
                    _enrich_state["done"] = i + 1
                if online:
                    time.sleep(0.7)   # Crossref 礼貌限速
            if queue_dirty:
                with _lock:
                    _save_locked(doc)   # 验收 M3：收尾兜底落盘
            ensure_citekeys(doc)
        finally:
            _enrich_state.update(running=False, phase="", finished_at=_now())

    threading.Thread(target=worker, daemon=True).start()
    return {"started": True, "total": len(targets)}


# ---------------------------------------------------------------- 手工编辑

def update(filename, patch):
    """工作台题录面板保存：白名单字段；citekey 手填置 citekey_manual；verified 可切换。"""
    with _lock:
        doc = load()
        rec = doc["files"].setdefault(filename, {"source": "manual", "verified": False})
        if not rec.get("source"):
            rec["source"] = "manual"
        for k in EDIT_FIELDS:
            if k not in patch:
                continue
            v = str(patch[k] or "").strip()
            if k == "type" and v not in VALID_TYPES:
                continue
            if k == "doi":
                if v and not _valid_doi(v):   # _valid_doi 内部按 lower 校验，存储保留原大小写
                    raise ValueError("DOI 格式不合法: " + v)
            if k == "citekey":
                v = re.sub(r"[^A-Za-z0-9_\-:.+]", "", v)
                if v:
                    rec["citekey_manual"] = True
                else:
                    rec.pop("citekey_manual", None)
            if v or k in ("title", "container", "container-short", "volume", "issue", "pages"):
                rec[k] = v
            else:
                rec.pop(k, None)
        if "authors" in patch:
            raw = patch["authors"]
            if isinstance(raw, str):
                names = parse_authors(raw.replace("\n", ", "))
            else:
                names = [{"family": str(a.get("family", "")), "given": str(a.get("given", ""))}
                         for a in raw if a.get("family")]
            if names:
                rec["authors"] = names
            else:
                rec.pop("authors", None)
        if "verified" in patch:
            rec["verified"] = bool(patch["verified"])
        rec["updated"] = _now()
        if not rec.get("citekey"):
            rec["citekey"] = make_citekey(rec, filename)
        _save_locked(doc)
        ensure_citekeys(doc)
        return load()["files"].get(filename, {})


# ---------------------------------------------------------------- 改名迁移（P5b）

def rename_paper(old_fn, new_name, rel=None):
    """论文改名一站式迁移：PDF 文件 + refs 键 + userdata 键 + 我的笔记文件 +
    池 file 字段 + 配套详解/资料前缀（作者_年份 变化时同步改名）。
    返回迁移摘要 dict；任何一步失败抛异常（文件改名失败则全部不动）。"""
    from backend.domain import scanner
    from backend.domain import data
    old_fn = os.path.basename(str(old_fn or "").strip())
    new_fn = _safe_pdf_name(new_name)
    if not old_fn:
        raise ValueError("缺少 file 参数")
    if old_fn == new_fn:
        raise ValueError("新文件名与当前相同")
    scan = scanner.scan_library()
    papers = [p for topic in scan["topics"] for p in topic["papers"]]
    copies = [p for p in papers if p["file"] == old_fn]
    paper = next((p for p in copies if not rel or p["path"] == rel), None)
    shared_name = len({p["path"] for p in copies}) > 1
    if paper is None:
        raise ValueError("库内未找到: " + old_fn)
    old_full = _lib_path(paper.get("path"))
    if not old_full or not os.path.isfile(old_full):
        raise ValueError("原文件不存在: " + str(paper.get("path")))
    folder = os.path.dirname(old_full)
    new_full = _confine(os.path.join(folder, new_fn), folder)
    if os.path.exists(new_full) or any(p["file"] == new_fn for p in papers):
        raise ValueError("目标文件名已存在: " + new_fn)

    old_stem = os.path.splitext(old_fn)[0]
    new_stem = os.path.splitext(new_fn)[0]
    old_prefix = _stem_prefix(old_stem)
    new_prefix = _stem_prefix(new_stem)
    prefix_changed = old_prefix and new_prefix and old_prefix != new_prefix

    moved = {"file": True}
    os.replace(old_full, new_full)

    # 配套详解/资料：前缀变化时同文件夹内以旧前缀开头的配套文件同步改前缀。
    # 前缀边界：后一字符须为 _/空格（防 "Li_2018" 误吞 "Li_2018b_…"）；单个文件失败跳过不中断。
    detail_renamed = []
    if prefix_changed:
        for f in sorted(os.listdir(folder)):
            if f == old_fn or not f.startswith(old_prefix):
                continue
            if len(f) > len(old_prefix) and f[len(old_prefix)] not in "_ 　":
                continue   # 前缀边界：Li_2018 不匹配 Li_2018b_…
            if f.endswith(".md") or (f.lower().endswith(".pdf") and "中译对照版" in f):
                try:
                    src = _confine(os.path.join(folder, f), folder)
                    dst = os.path.join(folder, new_prefix + f[len(old_prefix):])
                    if not os.path.exists(dst):
                        os.replace(src, _confine(dst, folder))
                        detail_renamed.append(os.path.basename(dst))
                except OSError:
                    pass   # 单个配套文件被占用等：跳过（不阻断整体迁移）

    # refs 键迁移（保留 citekey 及手填标记）
    with _lock:
        doc = load()
        if old_fn in doc["files"]:
            if shared_name:
                # 旧版按文件名共用题录。另一份仍在原处，保留其题录及引用键。
                rec = deepcopy(doc["files"][old_fn])
                rec.pop("citekey_manual", None)
                base = rec.get("citekey") or make_citekey(rec, new_fn)
                used = {r.get("citekey") for r in doc["files"].values()}
                key, suffix = base, 2
                while key in used:
                    key = base + str(suffix)
                    suffix += 1
                rec["citekey"] = key
                doc["files"][new_fn] = rec
            else:
                doc["files"][new_fn] = doc["files"].pop(old_fn)
            _save_locked(doc)

    # userdata 键迁移
    with data._lock:
        u = data.load()
        if old_fn in u["papers"]:
            u["papers"][new_fn] = deepcopy(u["papers"][old_fn]) if shared_name else u["papers"].pop(old_fn)
            data._save_locked(u)

    # 我的笔记文件改名
    old_note = data.note_path(old_fn)
    new_note = data.note_path(new_fn)
    if os.path.isfile(old_note) and not os.path.exists(new_note):
        migrate_note = shutil.copy2 if shared_name else os.replace
        migrate_note(old_note, _confine(new_note, data.NOTES_DIR))
        moved["note"] = True

    # 池 file 字段（含路径形式条目按 basename 匹配——审计 B3）
    with data._lock:
        u = data.load()
        touched = False
        for e in u.get("pool", []):
            efile = str(e.get("file") or "")
            if shared_name and efile.replace("\\", "/") == paper["path"]:
                e["file"] = os.path.relpath(new_full, LIB_ROOT).replace("\\", "/")
                touched = True
            elif not shared_name and os.path.basename(efile.replace("\\", "/")) == old_fn:
                e["file"] = new_fn
                touched = True
        # 引用边端点随迁（审计 B2：citation_links/citation_ignored 键=文件名）
        if not shared_name:
            links = u.setdefault("citation_links", {})
            if old_fn in links:
                links[new_fn] = links.pop(old_fn)
                touched = True
            for k in list(links):
                newv = [new_fn if x == old_fn else x for x in links[k] or []]
                if newv != links[k]:
                    links[k] = newv
                    touched = True
            ig = u.setdefault("citation_ignored", [])
            newig = [[new_fn if x == old_fn else x for x in pair] for pair in ig]
            if newig != ig:
                ig[:] = newig
                touched = True
        if touched:
            data._save_locked(u)

    # pdftext 缓存键随之失效（按 rel 路径哈希，下次构建自动重抽）
    # pdftext 缓存：删旧 rel 路径键的缓存（新键下次构建自动生成——验收 P5 #4）
    try:
        from backend.domain import pdftext
        old_cache = pdftext._cache_path(paper.get("path") or "")
        if os.path.isfile(old_cache):
            os.remove(old_cache)
    except Exception:
        pass
    from backend.domain import reader
    reader.track_rename(old_full, new_full)
    return {"file": new_fn, "path": os.path.relpath(new_full, LIB_ROOT).replace("\\", "/"),
            "refs": True, "detail_renamed": detail_renamed,
            "prefix_changed": prefix_changed}


def _safe_pdf_name(name):
    """与 intake._safe_name 同一口径：真路径取末段，标题里的 `/` 替换为「-」而不是切分。"""
    raw = str(name or "").strip()
    if not raw:
        raise ValueError("新文件名为空")
    tail = re.split(r"[\\/]", raw)[-1]
    if re.search(r"[\\/]", raw) and tail.lower().endswith(".pdf"):
        fn = tail
    else:
        fn = re.sub(r"[\\/]", "-", raw)
    fn = re.sub(r'[:*?"<>|]', "_", fn).strip()
    if not fn.lower().endswith(".pdf"):
        fn += ".pdf"
    if len(fn) > 150:
        fn = fn[:-4][:146].rstrip("-_. ") + ".pdf"
    return fn


def _stem_prefix(stem):
    m = re.match(r"([A-Za-z\u4e00-\u9fff][\w'\-]*)\s+((?:19|20)\d{2})", stem)
    return (m.group(1) + "_" + m.group(2)) if m else ""


# ---------------------------------------------------------------- 扫描合并 / 统计

def _initials(given):
    return ".".join(p[0] for p in re.split(r"[\s\-]+", (given or "").strip()) if p) + "."


def merge_into_scan(scan):
    """题录并入扫描结果：p.ref（全字段）；重建 scan.authors（结构化优先，正则兜底）。"""
    doc = snapshot()
    files = doc["files"]
    structured_files = set()
    agg = {}
    for t in scan["topics"]:
        for p in t["papers"]:
            rec = files.get(p["file"])
            if not rec:
                continue
            p["ref"] = {k: rec.get(k) for k in
                        ("type", "title", "authors", "container", "container-short",
                         "volume", "issue", "pages", "date", "year", "doi", "url",
                         "publisher", "lang", "citekey", "source", "verified", "updated")}
            if rec.get("doi"):
                structured_files.add(p["file"])
                for a in rec.get("authors") or []:
                    fam = (a.get("family") or "").strip()
                    if not fam:
                        continue
                    ini = _initials(a.get("given") or "")[:2]
                    key = (fam.lower(), ini)
                    e = agg.setdefault(key, {"name": "", "surname": fam, "count": 0,
                                             "files": [], "topics": {}, "structured": True})
                    disp = ((a.get("given") or "").strip() + " " + fam).strip()
                    if len(disp) > len(e["name"]):
                        e["name"] = disp
                    e["count"] += 1
                    if len(e["files"]) < 80:
                        e["files"].append(p["file"])
                    e["topics"][t["id"]] = e["topics"].get(t["id"], 0) + 1
    # 正则兜底：无结构化题录的论文沿用 scanner 的姓氏正则聚合结果。
    # 同姓且库里只有一个结构化行时并入该行（避免 McCoy/C. McCoy 分裂成两行）。
    fam_rows = {}
    for key, e in agg.items():
        if e.get("structured"):
            fam_rows.setdefault(key[0], []).append(e)
    for a in scan.get("authors") or []:
        for fn in a.get("files") or []:
            if fn in structured_files:
                continue
            rows = fam_rows.get(a["surname"].lower())
            e = rows[0] if rows and len(rows) == 1 else None
            if e is None:
                key = (a["surname"].lower(), "")
                e = agg.get(key)
                if e is None:
                    e = agg.setdefault(key, {"name": a["name"], "surname": a["surname"], "count": 0,
                                             "files": [], "topics": {}, "structured": False})
                rows = None
            e["count"] += 1
            e["files"].append(fn)
            for tid, n in (a.get("topics") or {}).items():
                e["topics"][tid] = e["topics"].get(tid, 0) + n
            if not e["name"]:
                e["name"] = a["name"]
    scan["authors"] = sorted(agg.values(), key=lambda x: -x["count"])
    return scan


def missing_list(scan=None):
    """题录缺口清单（P4 完整度仪表）：缺 DOI / 缺题名 / 缺年份，按缺口数排序。"""
    from backend.domain import scanner
    scan = scan or scanner.scan_library()
    doc = snapshot()
    files = doc["files"]
    out, seen = [], set()
    for t in scan["topics"]:
        for p in t["papers"]:
            fn = p["file"]
            if p.get("is_sm") or p.get("is_dup") or fn in seen:
                continue
            seen.add(fn)
            r = files.get(fn) or {}
            gaps = []
            if not r.get("doi") and not re.search(r"10\.\d{4,9}/", p.get("citation") or ""):
                gaps.append("doi")
            if not r.get("title"):
                gaps.append("title")
            if not r.get("year") and not re.search(r"(19|20)\d{2}", p.get("author_year") or ""):
                gaps.append("year")
            if gaps or not r:
                expect = bool(p.get("is_thesis")) or "课程资料" in (p.get("topic") or "") \
                    or "课题组论文" in (p.get("topic") or "")
                out.append({"file": fn, "path": p.get("path", ""),
                            "label": (p.get("author_year") or "") + " " + (p.get("keywords") or "")[:60],
                            "topic": p.get("topic", ""), "is_thesis": bool(p.get("is_thesis")),
                            "gaps": gaps if r else ["doi", "title", "year"],
                            "no_record": not bool(r),
                            "expect_no_doi": expect})
    out.sort(key=lambda x: (-len(x["gaps"]), x["file"]))
    return {"total": len(seen), "missing": out}


def _norm_title(s):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(s or "").lower())


def dupes_list(scan=None):
    """重复条目检测（P4）：同 DOI（小写归一）或题名归一化相同 → 报告对（不删）。"""
    from backend.domain import scanner
    scan = scan or scanner.scan_library()
    doc = snapshot()
    files = doc["files"]
    by_doi, by_title = {}, {}
    meta = {}
    seen = set()
    for t in scan["topics"]:
        for p in t["papers"]:
            fn = p["file"]
            if p.get("is_sm") or p.get("is_dup") or fn in seen:
                continue
            seen.add(fn)
            r = files.get(fn)
            if not r:
                continue
            label = (p.get("author_year") or "") + " " + (p.get("keywords") or "")[:50]
            meta[fn] = {"label": label, "path": p.get("path", ""), "topic": p.get("topic", "")}
            if r.get("doi"):
                by_doi.setdefault(str(r["doi"]).strip().lower(), []).append(fn)
            if r.get("title") and len(str(r["title"])) >= 12:
                by_title.setdefault(_norm_title(r["title"]), []).append(fn)
    pairs = []
    seen_pairs = set()
    for groups in (by_doi, by_title):
        for key, fns in groups.items():
            if len(fns) < 2:
                continue
            tup = tuple(sorted(fns))
            if tup in seen_pairs:
                continue
            seen_pairs.add(tup)
            pairs.append({"by": "doi" if groups is by_doi else "title", "files": fns,
                          "meta": {fn: meta[fn] for fn in fns}})
    return {"pairs": pairs}


def stats(scan=None):
    """题录完整度统计。口径 = 唯一 PDF 文件（跨主题副本去重——验收 n6）。"""
    from backend.domain import scanner
    scan = scan or scanner.scan_library()
    doc = snapshot()
    files = doc["files"]
    by_source = {}
    n_ref = n_doi = n_title = n_verified = n_full = 0
    seen = set()
    for t in scan["topics"]:
        for p in t["papers"]:
            if p.get("is_sm") or p.get("is_dup") or p["file"] in seen:
                continue
            seen.add(p["file"])
            r = files.get(p["file"])
            if r:
                n_ref += 1
                by_source[r.get("source", "")] = by_source.get(r.get("source", ""), 0) + 1
                if r.get("doi"):
                    n_doi += 1
                if r.get("title"):
                    n_title += 1
                if r.get("verified"):
                    n_verified += 1
                if all(r.get(k) for k in ("doi", "title", "authors", "year")):
                    n_full += 1
            elif re.search(r"10\.\d{4,9}/", p.get("citation") or ""):
                n_doi += 1   # 引用文本里有 DOI 但尚未解析入库
    return {"total": len(seen), "with_ref": n_ref, "with_doi": n_doi,
            "with_title": n_title, "verified": n_verified, "full": n_full,
            "by_source": by_source, "pending_dois": len(doc.get("pending_dois", [])),
            "enrich": enrich_status()}


# ---------------------------------------------------------------- 自测

if __name__ == "__main__":
    from backend.domain import scanner
    scan = scanner.scan_library()
    if not load()["files"]:
        print("首次运行：离线构建…")
        print(build_offline(scan))
    cov = {"title": 0, "authors": 0, "container-short": 0, "volume": 0,
           "pages": 0, "year": 0, "doi": 0, "type": 0}
    n = 0
    for t in scan["topics"]:
        for p in t["papers"]:
            if p.get("is_sm") or p.get("is_dup") or not p.get("citation"):
                continue
            n += 1
            rec = parse_citation(p["citation"])
            for k in cov:
                if rec.get(k):
                    cov[k] += 1
    print("引用行解析覆盖（%d 篇有引用文本）：" % n)
    for k, v in cov.items():
        print("  %-16s %3d/%d  (%d%%)" % (k, v, n, v * 100 // max(n, 1)))
    print("stats:", json.dumps(stats(scan), ensure_ascii=False, indent=1))
    files = load()["files"]
    if files:
        fn = sorted(files)[0]
        print("示例:", fn, "->", json.dumps(files[fn], ensure_ascii=False)[:400])
