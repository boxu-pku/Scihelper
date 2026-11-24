"""backend/domain/literature.py — 库外文献检索（2026-11-24，第 4 期）

科研通原来只能搜"已经在库里的 PDF"。要补的是**找新文献**：知道有哪些论文存在、
哪篇值得下、能不能拿到全文。

用哪个源，先说清取舍：

- **Crossref**（`api.crossref.org`）：免费、无需 key、覆盖全球期刊的 DOI 注册记录——
  Google Scholar 和 Web of Science 索引的期刊论文，绝大多数在 Crossref 都有对应 DOI。
  这是主力。
- **arXiv**：预印本，物理/流体/高压方向的新东西往往先出现在这里。
- **Unpaywall**：按 DOI 查合法开放获取（OA）全文。只认 OA，不碰付费墙和盗版源。
- **OpenAlex / Semantic Scholar**：学术图谱更全（引用数、作者机构），但现在要么要免费
  key、要么无 key 时限流 429，先不接；等用户愿意申请 key 再说。

**这两个 API 不碰**（如实告知，不假装能）：Google Scholar 没有开放 API；Web of Science
要机构订阅 + Clarivate 的 API key，本机拿不到。想要它们的引文网络和全文相关度排序，
只能人工在浏览器里查，或者走 OpenAlex。

全部只用标准库 urllib，不新增依赖。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from backend import config

UA = "LitLib/1.0 (research library assistant)"
CROSSREF = "https://api.crossref.org/works"
ARXIV = "https://export.arxiv.org/api/query"
# 必须 https：arXiv 现在把 http 全量 301 到 https，而 urllib 跟随 301 后请求会被判 400
# （curl/PowerShell 跟着重定向正常，所以只在 Python 侧暴露——2026-11 踩过）。
UNPAYWALL = "https://api.unpaywall.org/v2/"
_TIMEOUT = 20


def _conf_file():
    return config.desktop_data_dir() / "literature.json"


def _conf() -> dict:
    try:
        with open(_conf_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_conf(**kw) -> dict:
    d = _conf()
    d.update({k: v for k, v in kw.items() if v is not None})
    try:
        p = _conf_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except OSError:
        pass
    return d


def contact_email() -> str:
    """Crossref/Unpaywall 都要求留个联系方式（礼貌池）。用户在设置里填过就用他的。"""
    return str(_conf().get("email") or "").strip()


def openalex_key() -> str:
    """OpenAlex 的 API key（免费申请，$1/天额度 ≈ 1000 次调用）。

    没有 key 时 OpenAlex 只给一个全网 IP 共享的 $0.10/天池子，实测直接返回 0 条——
    所以这个源是"有 key 才启用"，不是没 key 就少几条。"""
    return str(_conf().get("openalex_key") or "").strip()


def _get(url: str, params: dict = None, timeout: int = 0) -> bytes:
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    last = None
    for attempt in range(2):
        req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                   "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or _TIMEOUT) as r:
                return r.read()
        except urllib.error.HTTPError as ex:
            last = ex
            # 502/503 是对方服务器抽风（Europe PMC 常见），退避 1 秒重试一次；
            # 4xx 是参数或额度问题，重试没有意义。
            if ex.code not in (502, 503, 504):
                raise
            if attempt == 0:
                time.sleep(1.0)
    raise last if last else RuntimeError("request failed")


def _get_json(url: str, params: dict = None, timeout: int = 0) -> dict:
    return json.loads(_get(url, params, timeout).decode("utf-8", "replace"))


# ================================================================ Crossref

def crossref_search(query: str, days: int = 0, limit: int = 10,
                    sort: str = "relevance") -> list:
    """按题名/关键词检索 Crossref。days>0 时只要最近 N 天发表的（"每日文献"靠它）。"""
    q = str(query or "").strip()
    if not q:
        return []
    params = {"query.bibliographic": q,
              "rows": max(3, min(60, int(limit) * 3)),
              "select": "DOI,title,author,container-title,issued,type,"
                        "is-referenced-by-count,abstract,URL"}
    if days and int(days) > 0:
        since = time.strftime("%Y-%m-%d", time.localtime(time.time() - int(days) * 86400))
        params["filter"] = "from-pub-date:%s" % since
        # 注意：这里**不加** sort=published。实测加了以后排序完全变成"谁最新谁在前"，
        # 相关性被丢光——返回的第一条是「水液压系统的速度响应」这种毫不相干的论文。
        # Crossref 的 filter 与 query 可以共存：先按时间卡窗口，再按相关性排。
    elif sort == "date":
        params["sort"] = "published"
        params["order"] = "desc"
    em = contact_email()
    if em:
        params["mailto"] = em
    try:
        doc = _get_json(CROSSREF, params)
    except Exception as ex:
        raise RuntimeError("Crossref 检索失败：%s" % ex)
    out = []
    for it in (doc.get("message", {}).get("items") or []):
        rec = {
            "source": "crossref",
            "title": _clean_title(it.get("title")),
            "authors": _authors(it.get("author")),
            "journal": _clean_title(it.get("container-title")),
            "year": _year(it.get("issued")),
            "doi": str(it.get("DOI") or "").strip(),
            "type": str(it.get("type") or ""),
            "cites": it.get("is-referenced-by-count") or 0,
            "abstract": _clean(it.get("abstract") or "")[:900],
            "url": str(it.get("URL") or "").strip(),
        }
        if _is_noise(rec):
            continue
        out.append(rec)
    return _rerank(out, q)[:max(1, int(limit))]


_SKIP_TYPES = {"peer-review", "grant", "dataset", "component", "reference-entry",
               "standard", "posted-content"}
_SKIP_TITLE = re.compile(r"^(review for|review of|referee report|decision on|"
                         r"editorial board|correction to|erratum)\b", re.I)


def _is_noise(rec: dict) -> bool:
    """Crossref 里混着大量评审记录（"Review for \"...\""）和挂靠条目，对找文献全无用处。

    实测 2026-11-24：查「polystyrene Hugoniot temperature」，前四条清一色是
    「Review for "Decoupling Shape Retention from Polymerization Kinetics"」——
    同一条评审记录还会出现三次（不同评审人）。"""
    if rec.get("type") in _SKIP_TYPES:
        return True
    t = (rec.get("title") or "").strip()
    if _SKIP_TITLE.match(t):
        return True
    if len(t) < 12:            # 只有标题残片/编号的条目
        return True
    return False


_STOP = {"the", "of", "and", "in", "on", "for", "with", "a", "an", "to", "by", "from",
         "at", "as", "is", "are", "study", "effect", "effects"}


def _rerank(recs: list, query: str) -> list:
    """按「标题命中查询词的比例」重排，再按被引数。

    Crossref 的 relevance 是全文/元数据混合打分，对多词查询会偏向高频通用词：
    实测查「quartz Hugoniot sound velocity」，前排全是《Sound Velocity in Nerve
    Membranes》《石英音叉》这种只命中 sound velocity 的。少见的限定词（Hugoniot）
    才是意图所在，所以这里按命中覆盖度压一遍。"""
    recs = _demote_repos(recs)
    terms = [t.lower() for t in re.split(r"\s+", str(query or "")) if len(t) >= 3]
    terms = [t for t in terms if t not in _STOP]
    if len(terms) < 2:
        return recs
    for r in recs:
        hay = ((r.get("title") or "") + " " + (r.get("abstract") or "")).lower()
        r["_hay"] = hay
        r["_hit"] = sum(1 for t in terms if t in hay)
    # 稀有词闸门：Hugoniot/polystyrene 这种长词才是意图所在，只命中 sound/velocity
    # 的论文再"相关"也是跑题。留 2 条以上才启用，否则宁可不过滤。
    rare = [t for t in terms if len(t) >= 6]
    if rare:
        keep = [r for r in recs if any(t in r["_hay"] for t in rare)]
        if len(keep) >= 2:
            recs = keep
    for r in recs:
        r.pop("_hay", None)
    recs.sort(key=lambda r: (int(r.get("_repo") or 0), -r.get("_hit", 0),
                             -int(r.get("cites") or 0)))
    return recs


_REPO_HINT = ("zenodo", "figshare", "research square", "ssrn", "doaj", "preprint",
              "biorxiv", "medrxiv", "osf", "dryad", "arxiv")


def _demote_repos(recs: list) -> list:
    """把仓储/预印平台的条目排到同等条件的期刊论文之后。

    OpenAlex 把 Zenodo、DOAJ 这类平台当成 primary_location.source，于是「研究数据集」
    「预印本」会顶着一串正经期刊名排在前面——用户搜文献时最不想看到的就是这个。
    只降权、不删：真正的数据集（如 MgO 声速原始数据）有时正是他要的。"""
    def is_repo(r):
        vt = str(r.get("venue_type") or "").lower()
        if vt == "repository":
            return 1
        j = str(r.get("journal") or "").lower()
        return 1 if any(h in j for h in _REPO_HINT) else 0
    for r in recs:
        r["_repo"] = is_repo(r)
    return sorted(recs, key=lambda r: -r["_repo"]) if recs else recs


def _clean(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", str(s or ""))
    return re.sub(r"\s+", " ", s).strip()


def _venue(r: dict) -> str:
    """期刊名显示：仓储平台（Zenodo/DOAJ/SSRN…）一律标成「预印/仓储」，别冒充期刊。"""
    j = str(r.get("journal") or "").strip()
    if not j:
        return ""
    if r.get("venue_type") == "repository" or any(h in j.lower() for h in _REPO_HINT):
        short = re.split(r"[（(]", j)[0].strip()
        return "预印/仓储" + ("（%s）" % short if short else "")
    return j


def _clean_title(v) -> str:
    if isinstance(v, list):
        v = v[0] if v else ""
    return _clean(v)


def _authors(v) -> str:
    if not isinstance(v, list) or not v:
        return ""
    names = []
    for a in v[:6]:
        n = (str(a.get("given") or "").strip() + " " + str(a.get("family") or "").strip()).strip()
        if not n:
            n = str(a.get("name") or "").strip()
        if n:
            names.append(n)
    s = "、".join(names)
    return s + (" 等" if len(v) > 6 else "")


def _year(v) -> str:
    try:
        p = (v or {}).get("date-parts") or [[None]]
        y = p[0][0]
        return str(y) if y else ""
    except Exception:
        return ""


# ================================================================ arXiv

_ATOM = "{http://www.w3.org/2005/Atom}"


def arxiv_search(query: str, limit: int = 8, days: int = 0) -> list:
    """arXiv 预印本检索。query 里的空格转成 AND，短语用引号。

    arXiv 的 API 没有「起始日期」参数，只能取回后按 published 自己卡窗口；
    每日追踪必须卡，否则会把 2023 年的旧预印本当成「今天的新文献」。"""
    q = str(query or "").strip()
    if not q:
        return []
    terms = [t for t in re.split(r"\s+", q) if t]
    sq = " AND ".join('all:"%s"' % t if " " not in t else t for t in terms)
    params = {"search_query": sq, "start": 0,
              # 要时间过滤就多取一些再筛，否则筛完可能一条不剩
              "max_results": max(1, min(60, int(limit) * (3 if days else 1))),
              "sortBy": "submittedDate", "sortOrder": "descending"}
    try:
        raw = _get(ARXIV, params)
    except Exception as ex:
        raise RuntimeError("arXiv 检索失败：%s" % ex)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    cutoff = ""
    if days and int(days) > 0:
        cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - int(days) * 86400))
    out = []
    for e in root.findall(_ATOM + "entry"):
        aid = _clean(e.findtext(_ATOM + "id") or "")
        m = re.search(r"abs/(\d{4}\.\d{4,5}(?:v\d+)?)", aid)
        pub = _clean(e.findtext(_ATOM + "published") or "")
        if cutoff and pub[:10] and pub[:10] < cutoff:
            continue
        out.append({
            "source": "arxiv",
            "title": _clean(e.findtext(_ATOM + "title") or ""),
            "authors": _clean(e.findtext(_ATOM + "author/" + _ATOM + "name") or ""),
            "journal": "arXiv 预印本",
            "year": pub[:4],
            "doi": "",
            "arxiv": m.group(1) if m else "",
            "type": "preprint",
            "cites": 0,
            "abstract": _clean(e.findtext(_ATOM + "summary") or "")[:900],
            "url": aid,
        })
        if len(out) >= int(limit):
            break
    return out


# ================================================================ OpenAlex（需 key）
# 覆盖 2.5 亿+ 作品、带引用计数与概念标签，是"按重要度排序"的唯一免费途径。
# 代价是 key：无 key 时只有全网 IP 共享的 $0.10/天，实测直接 0 条。

OPENALEX = "https://api.openalex.org/works"


def _abstract_from_inv(inv) -> str:
    """OpenAlex 的摘要存成「词 → 位置列表」的倒排索引，得按位置拼回去。"""
    if not isinstance(inv, dict):
        return ""
    pos = {}
    for word, idxs in inv.items():
        if not isinstance(idxs, list):
            continue
        for p in idxs:
            try:
                pos[int(p)] = str(word)
            except (TypeError, ValueError):
                continue
    return " ".join(pos[i] for i in sorted(pos))


def _oa_authors(v) -> str:
    if not isinstance(v, list) or not v:
        return ""
    names = []
    for a in v[:6]:
        n = str(((a.get("author") or {}).get("display_name")) or "").strip()
        if n:
            names.append(n)
    return "、".join(names) + (" 等" if len(v) > 6 else "")


def openalex_search(query: str, days: int = 0, limit: int = 10,
                    sort: str = "relevance") -> list:
    """OpenAlex 检索。sort 支持 relevance / cited（被引最多）/ date（最新）。"""
    q = str(query or "").strip()
    if not q:
        return []
    key = openalex_key()
    if not key:
        raise RuntimeError("未配置 OpenAlex key（在 literature.json 里填 openalex_key）")
    params = {"per-page": max(3, min(50, int(limit) * 2)),
              "select": "id,doi,display_name,publication_year,cited_by_count,"
                        "authorships,primary_location,abstract_inverted_index,topics",
              "api_key": key}
    # 千万别用 search= 参数：那是全文检索，会把「正文里提过一次 hugoniot」的
    # FLASH 天体代码、GRB 综述一起捞上来，按被引排序后直接污染前几名。
    # title_and_abstract.search 只扫标题+摘要，实测 24850 → 362 条且全部切题。
    safe_q = str(q).replace(",", " ").replace(":", " ").strip()
    filters = ["title_and_abstract.search:%s" % safe_q]
    if days and int(days) > 0:
        since = time.strftime("%Y-%m-%d", time.localtime(time.time() - int(days) * 86400))
        filters.append("from_publication_date:%s" % since)
    params["filter"] = ",".join(filters)
    if sort == "cited":
        params["sort"] = "cited_by_count:desc"
    elif sort == "date":
        params["sort"] = "publication_date:desc"
    try:
        doc = _get_json(OPENALEX, params, timeout=40)
    except Exception as ex:
        raise RuntimeError("OpenAlex 检索失败：%s" % ex)
    out = []
    for it in (doc.get("results") or []):
        doi = str(it.get("doi") or "").strip()
        if doi.lower().startswith("https://doi.org/"):
            doi = doi[16:]
        src = ((it.get("primary_location") or {}).get("source") or {})
        topics = [str((t or {}).get("display_name") or "")
                  for t in (it.get("topics") or [])[:2]]
        out.append({
            "source": "openalex",
            "title": _clean(it.get("display_name") or ""),
            "authors": _oa_authors(it.get("authorships")),
            "journal": _clean(src.get("display_name") or ""),
            "year": str(it.get("publication_year") or ""),
            "doi": doi,
            "type": "article",
            "cites": it.get("cited_by_count") or 0,
            "abstract": _abstract_from_inv(it.get("abstract_inverted_index"))[:900],
            "url": str(it.get("id") or ""),
            "topics": [t for t in topics if t],
            "venue_type": str(src.get("type") or ""),
        })
    if sort == "cited":
        out.sort(key=lambda r: -int(r.get("cites") or 0))
        return out[:max(1, int(limit))]
    return _rerank(out, q)[:max(1, int(limit))]


# ================================================================ Europe PMC
# 零 key、免费、覆盖 3,000+ 期刊（含 Nature/Science/AGU/Elsevier），而且**不止生物医学**：
# 实测 2026-11-24 查 hugoniot（近半年）直接出 Sci Adv 的 MgSiO3 相变、PNAS 的超快相变、
# Nat Commun 的 davemaoite 冲击形成——全是高压物理对口文献。这条线比预想的更有用。

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"


def europepmc_search(query: str, days: int = 0, limit: int = 10) -> list:
    q = str(query or "").strip()
    if not q:
        return []
    if days and int(days) > 0:
        since = time.strftime("%Y-%m-%d", time.localtime(time.time() - int(days) * 86400))
        q = "%s AND (FIRST_PDATE:[%s TO %s])" % (q, since, time.strftime("%Y-%m-%d"))
    params = {"query": q, "format": "json", "pageSize": max(3, min(50, int(limit) * 2)),
              "resultType": "lite"}
    try:
        # Europe PMC 加了日期范围后查询偶发很慢（实测一次 >20s），单独放宽到 45s；
        # 也不加 sort=CITED desc——排序参数会让服务端多一轮扫描，超时概率更高。
        doc = _get_json(EPMC, params, timeout=28)
    except Exception as ex:
        raise RuntimeError("Europe PMC 检索失败：%s" % ex)
    out = []
    for it in ((doc.get("resultList") or {}).get("result") or []):
        out.append({
            "source": "epmc",
            "title": _clean(it.get("title") or ""),
            "authors": _clean(it.get("authorString") or "").rstrip("."),
            "journal": _clean(it.get("journalTitle") or ""),
            "year": str(it.get("pubYear") or ""),
            "doi": str(it.get("doi") or "").strip(),
            "type": "article",
            "cites": it.get("citedByCount") or 0,
            "abstract": _clean(it.get("abstractText") or "")[:900],
            "url": ("https://europepmc.org/article/%s/%s" % (it.get("source"), it.get("id"))),
            "epmc_id": str(it.get("id") or ""),
            "epmc_src": str(it.get("source") or ""),
            "pmcid": str(it.get("pmcid") or ""),
            "oa": str(it.get("isOpenAccess") or "") == "Y",
            "has_pdf": str(it.get("hasPDF") or "") == "Y",
        })
    return _rerank(out, query)[:max(1, int(limit))]


def epmc_meta_by_doi(doi: str) -> dict:
    """按 DOI 反查 Europe PMC 记录（拿 PMC 编号以取全文）。"""
    d = str(doi or "").strip()
    if not d:
        return {}
    try:
        doc = _get_json(EPMC, {"query": 'DOI:"%s"' % d, "format": "json",
                               "pageSize": 1, "resultType": "lite"})
        rows = ((doc.get("resultList") or {}).get("result") or [])
        return rows[0] if rows else {}
    except Exception:
        return {}


def epmc_pdf_url(pmcid: str = "", src: str = "", eid: str = "") -> str:
    """Europe PMC 的免费全文 PDF 直链（只在 PMC 收录、开放获取时才有）。"""
    pid = str(pmcid or "").strip()
    if pid:
        if not pid.upper().startswith("PMC"):
            pid = "PMC" + pid
        return ("https://www.ebi.ac.uk/europepmc/webservices/rest/%s/fullTextPDF" % pid)
    if src and eid:
        return ("https://www.ebi.ac.uk/europepmc/webservices/rest/%s/%s/fullTextPDF"
                % (src, eid))
    return ""

def oa_pdf(doi: str = "", arxiv_id: str = "", pmcid: str = "") -> str:
    """找**合法开放获取**的 PDF 直链；找不到返回空串。三条合法通道依次试：
    arXiv → Europe PMC（inPMC 免费全文）→ Unpaywall。

    只走公开的 OA 数据库，不碰 Sci-Hub 这类盗版渠道——这一步是给用户省事，
    不是绕过付费墙。查不到就让用户自己从机构订阅下载。
    """
    aid = str(arxiv_id or "").strip()
    if aid:
        return "https://arxiv.org/pdf/%s" % aid
    d = str(doi or "").strip()
    pid = str(pmcid or "").strip()
    if d and not pid:
        m = epmc_meta_by_doi(d)
        pid = str(m.get("pmcid") or "")
        if not pid and str(m.get("hasPDF") or "") == "Y":
            return epmc_pdf_url("", str(m.get("source") or ""), str(m.get("id") or ""))
    if pid:
        u = epmc_pdf_url(pid)
        if u:
            return u
    if not d:
        return ""
    em = contact_email() or "litlib@local"
    try:
        doc = _get_json(UNPAYWALL + urllib.parse.quote(d), {"email": em})
    except Exception:
        return ""
    best = doc.get("best_oa_location") or {}
    for k in ("url_for_pdf", "url"):
        u = str(best.get(k) or "").strip()
        if u.lower().endswith(".pdf") or k == "url_for_pdf":
            if u:
                return u
    for loc in (doc.get("oa_locations") or []):
        u = str(loc.get("url_for_pdf") or "").strip()
        if u:
            return u
    return ""


def download(url: str, dest_path: str) -> str:
    """下载到指定路径（先落 .part 再改名，断了不留半截文件）。返回最终路径。"""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    tmp = dest_path + ".part"
    try:
        with urllib.request.urlopen(req, timeout=90) as r, open(tmp, "wb") as f:
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                f.write(chunk)
        if os.path.getsize(tmp) < 20000:      # 太小基本是错误页/摘要页，不是 PDF
            os.remove(tmp)
            raise ValueError("下载到的不是有效 PDF（文件过小）")
        os.replace(tmp, dest_path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return dest_path


# ================================================================ 排版

def format_records(recs: list, *, head: str = "") -> str:
    if not recs:
        return ("（库里没有，在线也没查到。可换更具体的关键词，或放宽时间范围。）")
    lines = [head] if head else []
    for i, r in enumerate(recs, 1):
        bits = []
        if r.get("year"):
            bits.append(str(r["year"]))
        if r.get("journal"):
            bits.append(_venue(r))
        if r.get("cites"):
            bits.append("被引 %s" % r["cites"])
        if r.get("arxiv"):
            bits.append("arXiv:" + r["arxiv"])
        if r.get("source") == "epmc":
            bits.append("OA" if r.get("oa") else "Europe PMC")
        if r.get("source") == "openalex" and r.get("topics"):
            bits.append("/".join(r["topics"][:1]))
        lines.append("[%d] %s" % (i, r.get("title") or "(无标题)"))
        meta = " · ".join(bits)
        if r.get("authors"):
            meta = (r["authors"] + " ｜ " + meta) if meta else r["authors"]
        if meta:
            lines.append("    " + meta)
        if r.get("doi"):
            lines.append("    DOI: " + r["doi"])
        elif r.get("url"):
            lines.append("    " + r["url"])
        if r.get("abstract"):
            lines.append("    摘要: " + r["abstract"][:220])
    return "\n".join(lines)


# ================================================================ 每日检索订阅

def _watch_file():
    return config.desktop_data_dir() / "lit_watch.json"


def watches() -> list:
    try:
        with open(_watch_file(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def save_watches(items: list) -> None:
    try:
        p = _watch_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
    except OSError:
        pass


def add_watch(query: str, days: int = 7, name: str = "", source: str = "all") -> dict:
    w = {"id": "w%d" % int(time.time() * 1000), "name": str(name or query)[:40],
         "query": str(query).strip(), "days": max(1, int(days or 7)),
         "source": source if source in ("all", "crossref", "arxiv") else "all",
         "last_run": "", "created": time.strftime("%Y-%m-%d %H:%M")}
    items = watches()
    items.append(w)
    save_watches(items)
    return w


def remove_watch(wid: str) -> bool:
    items = watches()
    keep = [w for w in items if w.get("id") != wid]
    if len(keep) == len(items):
        return False
    save_watches(keep)
    return True


def run_watch(w: dict, limit: int = 12) -> dict:
    """跑一条订阅：返回 {watch, records, error}，并更新 last_run。"""
    recs, err = [], ""
    src = w.get("source") or "all"
    days = w.get("days") or 7
    # 逐源 try：某个源抽风（Europe PMC 503、OpenAlex 额度耗尽）不该毁掉整条订阅
    steps = [("crossref", lambda: crossref_search(w["query"], days=days, limit=limit)),
             ("arxiv", lambda: arxiv_search(w["query"], limit=max(3, limit // 3),
                                       days=days)),
             ("epmc", lambda: europepmc_search(w["query"], days=days, limit=max(4, limit // 2)))]
    if openalex_key():
        steps.append(("openalex", lambda: openalex_search(w["query"], days=days,
                                                          limit=max(4, limit // 2))))
    for name, fn in steps:
        if src not in ("all", name):
            continue
        try:
            recs += fn()
        except Exception as ex:
            err = (err + "；" if err else "") + "%s: %s" % (name, str(ex)[:60])
    seen, uniq = set(), []
    for r in recs:
        k = (r.get("doi") or "").lower() or (r.get("title") or "").lower()[:40]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    # 统一按查询词命中度重排：否则各源按自己顺序拼起来，Crossref 永远霸占前几名，
    # OpenAlex 那几条（带引用数、往往是真经典）根本露不出来。
    uniq = _rerank(uniq, w["query"])
    w["last_run"] = time.strftime("%Y-%m-%d %H:%M")
    return {"watch": w, "records": uniq[:limit], "error": err}


def due_watches() -> list:
    """今天还没跑过的订阅（本地日期）。"""
    today = time.strftime("%Y-%m-%d")
    return [w for w in watches() if not str(w.get("last_run") or "").startswith(today)]


def digest_dir():
    from pathlib import Path
    d = Path(str(config.library_root())) / "_文献收件箱" / "每日检索"
    d.mkdir(parents=True, exist_ok=True)
    return d


def render_digest(results: list) -> str:
    """把一次订阅汇总渲染成 markdown（也直接写进库，便于日后检索/回看）。"""
    today = time.strftime("%Y-%m-%d")
    lines = ["# 每日文献检索 %s" % today, "",
             "> 自动生成的候选清单，**尚未入库**。看中的用「下这篇」按开放获取取全文，",
             "> 取不到的是付费墙，需要机构订阅。", ""]
    total = 0
    for r in results:
        w, recs = r["watch"], r["records"]
        total += len(recs)
        lines.append("## %s（%s，窗口 %s 天）" % (w.get("name"), w.get("query"), w.get("days")))
        if r["error"] and not recs:
            lines.append("检索失败：%s" % r["error"])
            lines.append("")
            continue
        if not recs:
            lines.append("_没有新条目_")
            lines.append("")
            continue
        if r["error"]:                      # 单源抽风不该把整条订阅的结果吞掉
            lines.append("_（部分源失败：%s）_" % r["error"])
            lines.append("")
        for i, x in enumerate(recs, 1):
            src = {"arxiv": "arXiv", "epmc": "Europe PMC", "openalex": "OpenAlex"}.get(
                x.get("source") or "", "Crossref")
            cite = ("被引 %s" % x["cites"]) if x.get("cites") else ""
            meta = " · ".join([b for b in (str(x.get("year") or ""), _venue(x),
                                           cite, src) if b])
            lines.append("%d. **%s**" % (i, x.get("title") or ""))
            if meta:
                lines.append("   %s" % meta)
            if x.get("authors"):
                lines.append("   作者：%s" % x["authors"])
            if x.get("doi"):
                lines.append("   DOI：`%s`" % x["doi"])
            elif x.get("arxiv"):
                lines.append("   arXiv：`%s`" % x["arxiv"])
        lines.append("")
    lines.append("---")
    lines.append("本次共 %d 条候选。" % total)
    return "\n".join(lines)


def run_daily(force: bool = False) -> dict:
    """跑今天还没跑的订阅，写 `_文献收件箱/每日检索/YYYY-MM-DD.md`。返回汇总。

    不 force 时当天已跑过就直报"今天跑过了"，不会重复打接口——Crossref/Unpaywall
    都是公共池，别把人家当免费算力。"""
    ws = watches()
    if not ws:
        return {"ok": True, "ran": 0, "path": "", "text": "",
                "msg": "没有文献订阅。先让 AI 用 watch_add 建一条，或手动加。"}
    if not force:
        due = due_watches()
        if not due:
            p = digest_dir() / (time.strftime("%Y-%m-%d") + ".md")
            txt = ""
            if p.is_file():
                try:
                    txt = p.read_text(encoding="utf-8")
                except OSError:
                    txt = ""
            return {"ok": True, "ran": 0, "path": str(p), "text": txt,
                    "msg": "今天的订阅都跑过了"}
        ws = due
    results = []
    for w in ws:
        results.append(run_watch(w, limit=10))
    # run_watch 改的是传入的那个 dict；这里要把它回写到**全量**列表再落盘，
    # 否则 save_watches(watches()) 读到的是磁盘上的旧记录，last_run 永远为空。
    allw = watches()
    ran = {r["watch"].get("id"): r["watch"].get("last_run") for r in results}
    for w in allw:
        if w.get("id") in ran and ran[w["id"]]:
            w["last_run"] = ran[w["id"]]
    save_watches(allw)
    text = render_digest(results)
    p = digest_dir() / (time.strftime("%Y-%m-%d") + ".md")
    try:
        p.write_text(text, encoding="utf-8")
    except OSError:
        pass
    n = sum(len(r["records"]) for r in results)
    return {"ok": True, "ran": len(results), "count": n, "path": str(p), "text": text,
            "msg": "已跑 %d 条订阅，%d 条候选 → %s" % (len(results), n, p.name)}
