# -*- coding: utf-8 -*-
# [P1-2026-10-26] 自老版根目录移植入 backend.domain：路径常量改 config；逻辑零改动
"""intake.py — 拖拽入库（2026-10-24 P5a，Zotero「导入」的轻量对应物）。

流程：拖 PDF 到页面任意处 → POST /api/intake {name, dataURL}：
  ① 落盘 文献PDF\\_待分类\\<名>（重名自动加序号）
  ② fitz 首页提取 DOI/arXiv →（联网时）Crossref 权威题录
  ③ 播种 refs 题录（citekey 自动）
  ④ 文献池按 DOI 核销（status=downloaded + file）
  ⑤ 主题归属建议（复用池的主题规则）
全部离线可用（Crossref 仅可选增强，失败不阻塞入库）。
"""
from backend import config
import base64
import os
import re

APP_DIR = str(config.app_root())
LIB_ROOT = str(config.library_root()) + os.sep
PDF_DIR = os.path.join(LIB_ROOT, "文献PDF")
INBOX = os.path.join(PDF_DIR, "_待分类")
MAX_MB = 80


def _confine(path, root):
    full = os.path.realpath(os.path.abspath(path))
    rootr = os.path.realpath(os.path.abspath(root))
    if full != rootr and not full.startswith(rootr + os.sep):
        raise ValueError("path escapes allowed dir: " + full)
    return full


_SEP_RX = re.compile(r"[\\/]")


def _safe_name(name):
    """入库文件名净化：真路径只取末段；标题里的分隔符整体保留、替换为「-」。

    历史坑（2026-11-25 批量取全文时踩到）：旧实现先 basename 再替换非法字符，
    标题里带 `/`（如 "RPA/局域场修正"、"金刚石/BC8/液体"）会被当成路径切分，
    只剩斜杠之后那一段，产出 "液体）.pdf" / "PIMC）.pdf" 这类残片。
    区别对待的办法：末段本身以 .pdf 结尾才算路径，否则整串都当标题。
    """
    raw = str(name or "").strip()
    if not raw:
        raise ValueError("文件名为空")
    tail = _SEP_RX.split(raw)[-1]
    if _SEP_RX.search(raw) and tail.lower().endswith(".pdf"):
        fn = tail                               # C:/dir/a.pdf → a.pdf
    else:
        fn = _SEP_RX.sub("-", raw)              # 标题里的斜杠 → 连字符，不切分
    fn = re.sub(r'[:*?"<>|]', "_", fn).strip()
    fn = re.sub(r"[.]{3,}", "..", fn)           # 折叠连续的裸点，避免怪异名
    if fn in ("", ".", ".."):
        raise ValueError("文件名为空")
    if not fn.lower().endswith(".pdf"):
        fn += ".pdf"
    if len(fn) > 150:                           # 截断时保住扩展名
        fn = fn[:-4][:146].rstrip("-_. ") + ".pdf"
    return fn


def _arxiv_of(text):
    """从 url / DOI / 标识串里抠 arXiv 号（含新旧两种编号），抠不到返回空串。

    arXiv 候选常常只有 url 没有 DOI——池核销必须也认 arXiv 号，否则预印本下载完
    状态永远停在 pending。
    """
    m = re.search(r"(?:arxiv\.org/(?:abs|pdf)/|arxiv[.:])"
                  r"([0-9]{4}\.[0-9]{4,5}|[a-z\-]+/[0-9]{7})", str(text or ""), re.I)
    return m.group(1).lower() if m else ""


def _dedupe(fp):
    """已存在时加「 2」「 3」…序号，返回不冲突的完整路径与最终文件名。"""
    if not os.path.isfile(fp):
        return fp, os.path.basename(fp)
    stem, ext = os.path.splitext(fp)
    for i in range(2, 100):
        cand = "%s (%d)%s" % (stem, i, ext)
        if not os.path.isfile(cand):
            return cand, os.path.basename(cand)
    raise ValueError("同名文件过多，请先清理 _待分类")


def receive(name, data_url, online=True):
    """入库一个 PDF（dataURL），返回结果 dict。"""
    if not isinstance(data_url, str) or "base64," not in data_url:
        raise ValueError("仅支持 PDF 文件的 base64 dataURL")
    payload = data_url.split("base64,", 1)[1]
    if len(payload) > MAX_MB * 1024 * 1024 * 4 / 3 + 1024:   # 预检：解码前按 base64 膨胀率估
        raise ValueError("文件超过 %dMB 上限" % MAX_MB)
    try:
        blob = base64.b64decode(payload, validate=False)
    except (ValueError, TypeError):
        raise ValueError("base64 解码失败")
    return receive_bytes(blob, name, online=online)


def receive_bytes(blob, name, online=True, known_doi="", known_arxiv=""):
    """已解码的 PDF 字节 → 落盘 + 建题录 + 池核销（receive 的内核）。

    2026-11-24：池页「取全文」拿到的是字节流（OA 直链下载），不是拖拽的 dataURL，
    走这里复用同一条入库链，保证 DOI 提取 / Crossref / 池核销 / 主题建议一套不落。
    known_doi / known_arxiv 是池条目本来就带的标识——预印本 PDF 首页未必能抽出 arXiv 号，
    不传的话这条 arXiv 候选下载完也不会被核销，会一直赖在「池中」。
    """
    if not blob:
        raise ValueError("空文件")
    if not blob.startswith(b"%PDF"):
        raise ValueError("不是 PDF 文件（缺少 %PDF 头）")
    if len(blob) > MAX_MB * 1024 * 1024:
        raise ValueError("文件超过 %dMB 上限" % MAX_MB)
    os.makedirs(INBOX, exist_ok=True)
    fn = _safe_name(name)
    fp = _confine(os.path.join(INBOX, fn), INBOX)
    fp, fn = _dedupe(fp)
    from pathlib import Path
    Path(fp).write_bytes(blob)

    # ② PDF 首页提取 →（可选）Crossref
    from backend.domain import refs
    got = refs.pdf_extract(fp, want_title=False)
    rec = {"source": "pdf", "verified": False, "updated": refs._now()}
    # known_doi / known_arxiv 兜底（2026-11-24）：预印本 PDF 首页只有 UCRL 报告号
    # 或 arXiv 号，抽不出出版社 DOI；池页「取全文」本来就带着 DOI 下来，只拿它核销不拿它
    # 建题录，题录就是残缺的——citekey 会退化成标题首词（characterizing / shock）。
    if got.get("doi"):
        rec["doi"] = got["doi"]
    elif str(known_doi or "").strip():
        rec["doi"] = str(known_doi).strip()
    aid = got.get("arxiv") or str(known_arxiv or "").strip()
    if aid:
        rec.setdefault("arxiv", aid)
        rec["container-short"] = "arXiv"
        rec["url"] = "https://arxiv.org/abs/" + aid
        rec["type"] = "manuscript"
    if online and rec.get("doi"):
        try:
            cr = refs.crossref(rec["doi"])
            rec.update({k: v for k, v in cr.items() if v})
            rec["source"] = "crossref"
        except Exception:
            pass   # 断网/查无：保留 PDF 提取结果
    if not rec.get("title"):
        rec.pop("title", None)
    # ③ 播种 refs（绕过 update 的库内校验——文件刚落进 _待分类，scan 能看到）
    with refs._lock:
        doc = refs.load()
        doc["files"][fn] = rec
        refs._save_locked(doc)
    refs.ensure_citekeys()

    # ④ 池核销（同 DOI 或同 arXiv 且未核销的条目 → downloaded + file）
    from backend.domain import data
    settled = 0
    doi_low = (rec.get("doi") or known_doi or "").strip().lower()
    eid_low = (_arxiv_of(rec.get("arxiv")) or _arxiv_of(rec.get("url"))
               or str(known_arxiv or "").strip().lower() or _arxiv_of(known_doi))
    if doi_low or eid_low:
        with data._lock:
            d = data.load()
            for e in d.get("pool", []):
                if e.get("status") == "downloaded":
                    continue
                same_doi = bool(doi_low) and str(e.get("doi") or "").strip().lower() == doi_low
                same_arxiv = bool(eid_low) and _arxiv_of(e.get("url")) == eid_low
                if not (same_doi or same_arxiv):
                    continue
                e["status"] = "downloaded"
                # 2026-11-24：原来用 setdefault，可 add_pool_entries 早就写了 file:""，
                # 空串不是缺失 → 核销后「已入库」永远不显示文件名。改成只补空值。
                if not e.get("file"):
                    e["file"] = fn
                settled += 1
            if settled:
                data._save_locked(d)

    # ⑤ 主题建议（复用池规则）
    text = " ".join(str(rec.get(k) or "") for k in ("title", "container", "container-short"))
    theme = data._pool_theme({"title": text}) if text else ""

    return {
        "file": fn,
        "path": os.path.relpath(fp, LIB_ROOT).replace("\\", "/"),
        "size": len(blob),
        "doi": rec.get("doi", ""),
        "title": rec.get("title", ""),
        "journal": rec.get("container-short") or rec.get("container", ""),
        "year": rec.get("year", ""),
        "citekey": refs.load()["files"].get(fn, {}).get("citekey", ""),
        "source": rec["source"],
        "pool_settled": settled,
        "suggest_topic": theme,
    }
