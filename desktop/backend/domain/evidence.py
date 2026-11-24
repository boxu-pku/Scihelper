"""backend/domain/evidence.py — 库内证据检索（2026-11-24）

AI 问答的取证层。pdftext 的页级检索是「空格分词后要求所有词出现在同一页、按目录
顺序凑满 limit 就返回」——三个问题：

1. **召回漏**：中文不分词，「石英声速」是整串子串匹配，换成「石英 的声速」就挂；
2. **排序无**：命中的前几篇按扫描顺序占满名额，优质命中可能根本没进结果；
3. **粒度粗**：整页文本丢给模型，噪声大、页码定位也不到段落。

这里在 pdftext 的全文缓存之上补三件事，全部零新依赖：

- **切块**：逐页按行聚成 ~260 字的 chunk，带页码；
- **分词**：中文按字符二元组（bigram）＋ 英文词元混合，单字也保留；
- **BM25 打分**：多词可部分命中，按分数而非扫描顺序返回；同篇限条数保证多样性。

索引按「全部缓存文件的 (路径, mtime) 签名」失效，落盘为 pickle，全库首次构建
约数秒，之后秒回。检索不到就返回空——**空结果是有意义的答案**，模型据此说没有。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import pickle
import re
import threading
import time

from backend import config
from backend.domain import pdftext

CACHE_DIR = str(config.desktop_data_dir() / "evidence")
INDEX_FILE = os.path.join(CACHE_DIR, "index.pkl")

CHUNK_CHARS = 260          # 每块目标字数（中文按字符、英文按字母，够一段论点）
CHUNK_MAX = 520            # 单行超长时硬切
MIN_TERM_HITS = None       # 由查询长度动态定
K1, B = 1.5, 0.75          # BM25 标准参数
TITLE_BOOST = 1.35         # 文件名命中查询词的加权（见 search 里的说明）

_lock = threading.RLock()
_mem = {"key": None, "index": None}

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[a-z0-9][a-z0-9\-]{1,20}")


def _now():
    return time.strftime("%Y-%m-%d %H:%M")


_title_cache = {}


def _title_terms(rel: str) -> set:
    """文件名（去扩展名）的 term 集合，缓存复用——候选块常来自同一篇。"""
    hit = _title_cache.get(rel)
    if hit is None:
        name = os.path.basename(rel.replace("\\", "/"))
        hit = set(tokenize(name.rsplit(".", 1)[0]))
        _title_cache[rel] = hit
    return hit


def _path_weight(rel: str) -> float:
    """按所在区降权：用户问「库里文献」时，先给正式文献库里的原文。

    实测问题（2026-11-24）：一篇《金刚石声速…调研报告》因为大量引用 Li 2018 的
    数据，在「石英声速」查询里压过 Li 2018 原文本身；年报、学位论文、书籍又把
    长文档的块数堆到几千。加权只调排序，不排除任何文件——问「年报里有什么」
    照样搜得到。
    """
    p = rel.replace("\\", "/")
    if p.startswith("文献PDF/"):
        return 1.0
    if p.startswith("PHD_thesis/"):
        return 0.92
    if p.startswith("学习资料/"):
        return 0.85
    return 0.75


# ---------------------------------------------------------------- 分词

def tokenize(text: str) -> list:
    """中文按 bigram（单字段落也保留单字），英文/数字按词元。全都小写。"""
    t = (text or "").lower()
    out = []
    for m in _CJK.finditer(t):
        s = m.group(0)
        if len(s) == 1:
            out.append(s)
        else:
            out.extend(s[i:i + 2] for i in range(len(s) - 1))
    for m in _WORD.finditer(t):
        out.append(m.group(0))
    return out


def _uniq_terms(text: str) -> dict:
    """term → 频次（单块内）。"""
    tf = {}
    for t in tokenize(text):
        tf[t] = tf.get(t, 0) + 1
    return tf


# ---------------------------------------------------------------- 切块

def _split_lines(text: str) -> list:
    lines = []
    for raw in (text or "").splitlines():
        s = re.sub(r"\s+", " ", raw).strip()
        if s:
            lines.append(s)
    return lines


def chunks_for_pages(pages: list) -> list:
    """逐页切块 → [{page, text}]。空白页跳过（扫描页没文本层时本来就空）。"""
    out = []
    for pno, text in enumerate(pages or [], 1):
        buf, size = [], 0
        for line in _split_lines(text):
            while len(line) > CHUNK_MAX:      # 超长行硬切，避免单块吞掉整页
                head, line = line[:CHUNK_MAX], line[CHUNK_MAX:]
                if buf:
                    out.append({"page": pno, "text": " ".join(buf)})
                    buf, size = [], 0
                out.append({"page": pno, "text": head})
            buf.append(line)
            size += len(line)
            if size >= CHUNK_CHARS:
                out.append({"page": pno, "text": " ".join(buf)})
                buf, size = [], 0
        if buf:
            out.append({"page": pno, "text": " ".join(buf)})
    return [c for c in out if len(c["text"]) >= 30 and not _is_toc(c["text"])]


_TOC_DOTS = re.compile(r"\.{4,}|(?:\.\s){8,}|…{2,}|\u2026{2,}")


def _is_toc(text: str) -> bool:
    """目录页识别：点线点数总量大，或以「目录 / Table of Contents」开头。

    不为省这点内存——**目录块词条密集，是最容易被 BM25 顶到第一名的噪声**。实测
    问「MgO 声速 冲击」，top1 是一条「4.4 推荐的理论计算工作流 .....」的目录行；
    问「金刚石 侧向卸载」，top3 又是一条「2.2 侧向卸载法：测量原理 ....」；问
    「温稠密物质 电导率」，top1 是 Word 导出的「4.6 小结 . . . . . . .」。
    最后这种点间带空格的，必须单独匹配，否则漏网。
    """
    dots = 0
    for m in _TOC_DOTS.finditer(text):
        g = m.group()
        dots += g.count(".") + 3 * (g.count("…") + g.count("\u2026"))
    if dots >= 16:
        return True
    head = text[:40].lower()
    return "table of contents" in head or head.lstrip().startswith("目录")


# ---------------------------------------------------------------- 中英术语映射
# 库里中英文文献混排：用户用中文提问，PRL/PRB 原文是英文，纯中文词根本匹配不上。
# 实测 2026-11-24：问「石英声速」，Li 2018（英文，标题就有 Quartz 与 sound velocity）
# 一条都进不了前四——不是排序问题，是词对不上。

_BUILTIN_GLOSSARY = {
    "石英": ["quartz"], "声速": ["sound velocity", "sound speed"], "冲击": ["shock"],
    "卸载": ["release", "unloading"], "冲击波": ["shock wave"], "稀疏": ["rarefaction"],
    "金刚石": ["diamond"], "状态方程": ["equation of state", "eos"],
    "相变": ["phase transition"], "熔化": ["melting"], "密度": ["density"],
    "温度": ["temperature"], "压力": ["pressure"], "纵波": ["longitudinal"],
    "横波": ["transverse"], "声子": ["phonon"], "格吕奈森": ["gruneisen"],
    "雨贡纽": ["hugoniot"], "绝热": ["adiabatic"], "等熵": ["isentropic"],
    "爆炸": ["explosion"], "激光": ["laser"], "靶": ["target"], "驱动": ["drive"],
    "诊断": ["diagnostic"], "速度": ["velocity"], "界面": ["interface"],
    "反射": ["reflection"], "透射": ["transmission"], "弹性": ["elastic"],
    "塑性": ["plastic"], "强度": ["strength"], "层裂": ["spall"],
    "温稠密": ["warm dense"], "等离子体": ["plasma"], "电子": ["electron"],
    "离子": ["ion"], "热导": ["thermal conductivity"], "黏度": ["viscosity"],
    "方镁石": ["magnesium oxide", "mgo"], "氧化镁": ["magnesium oxide", "mgo"],
    "聚苯乙烯": ["polystyrene"], "水": ["water"], "冰": ["ice"], "铁": ["iron"],
    "铝": ["aluminum"], "铜": ["copper"], "锂": ["lithium"], "氟化锂": ["lithium fluoride", "lif"],
    "碳": ["carbon"], "石墨": ["graphite"], "硅酸盐": ["silicate"], "斯石英": ["stishovite"],
    "柯石英": ["coesite"], "熔石英": ["fused silica", "silica"], "干涉": ["interferometry"],
    "成像": ["imaging"], "分辨": ["resolution"], "实验": ["experiment"], "理论": ["theory"],
    "计算": ["calculation"], "模拟": ["simulation"], "测量": ["measurement"],
}

_GLOSS_PAIR_1 = re.compile(
    r"([\u4e00-\u9fff]{2,10})[（(]\s*([A-Za-z][A-Za-z0-9\-\s,\.]{2,40})\s*[)）]")
_GLOSS_PAIR_2 = re.compile(
    r"([A-Za-z][A-Za-z0-9\-\s]{2,30})[（(]([\u4e00-\u9fff]{2,10})[)）]")


_LEAD_STOP = ("我们", "本文", "本次", "该", "其", "在", "用", "对", "把", "将", "是",
              "为", "这", "那", "如", "以", "及", "或", "并", "可", "能", "有", "和", "与")


def _trim_zh(zh: str) -> str:
    """裁掉括注词前面的虚词/代词：「我们用石英（quartz）」应落到「石英」。

    正则从最左匹配，贪婪时会把「我们用石英」整个吃进来。裁一到两轮就够——
    这类前缀最多两三个虚词，多了本身就不像术语。"""
    for _ in range(3):
        for p in _LEAD_STOP:
            if zh.startswith(p) and len(zh) - len(p) >= 2:
                zh = zh[len(p):]
                break
        else:
            break
    return zh


def learn_glossary(docs: list) -> dict:
    """从库内中文文档里自动学「中文（English）」括注对，作为术语映射的补充。

    比人工维护词典可靠：调研报告、详解里本来就写着「石英（quartz）」「声速（sound
    velocity）」。两条实现要点：
    - 正则只能从最左贪婪匹配，「，测了声速（sound velocity）」会整段吃成「测了声速」，
      裁前缀不够用，所以**连同它的每个 2 字后缀一起记**——查询是按 bigram 切的，
      「声速」这一格必须自己能命中；多余的后缀（「了声」）永远不会出现在查询里，无害。
    - 只保留出现 ≥2 次的，避免把一次性括注当术语。"""
    from collections import Counter
    cnt = Counter()

    def _add(zh, en):
        zh = _trim_zh(zh)
        if len(zh) < 2 or len(en) < 2:
            return
        # 只记 2 字键：查询本身就按 bigram 切，长键永远查不到，白占内存
        for seg in {zh[i:i + 2] for i in range(len(zh) - 1)}:
            cnt[(seg, en.lower())] += 1

    for d in docs:
        t = d["text"]
        if not _CJK.search(t):
            continue
        for m in _GLOSS_PAIR_1.finditer(t):
            _add(m.group(1).strip(), m.group(2).strip())
        for m in _GLOSS_PAIR_2.finditer(t):
            _add(m.group(2).strip(), m.group(1).strip())
    gloss = {}
    for (zh, en), c in cnt.most_common():
        if c < 2 or zh in _BUILTIN_GLOSSARY:
            continue
        if len(gloss.setdefault(zh, [])) < 4:
            gloss[zh].append(en)
    return gloss


# ---------------------------------------------------------------- 索引

def _cache_files() -> list:
    """全部已缓存 PDF 的 (rel, 缓存路径)。未缓存的 PDF 不进索引——它们没文本可检索。"""
    from backend.domain import scanner
    out = []
    for rel in sorted(set(scanner.iter_pdf_rels())):
        try:
            cp = pdftext._confine(pdftext._cache_path(rel), pdftext.CACHE_DIR)
        except Exception:
            continue
        if os.path.isfile(cp):
            out.append((rel, cp))
    return out


def _signature(files: list) -> str:
    h = hashlib.sha256()
    for rel, cp in files:
        try:
            st = os.stat(cp)
        except OSError:
            continue
        h.update(("%s|%d|%d\n" % (rel, st.st_mtime_ns, st.st_size)).encode("utf-8"))
    return h.hexdigest()


def _build(files: list) -> dict:
    docs, postings = [], {}
    for rel, cp in files:
        try:
            with open(cp, "r", encoding="utf-8") as f:
                cached = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        chunks = chunks_for_pages(cached.get("pages") or [])
        for ch in chunks:
            did = len(docs)
            docs.append({"rel": rel, "page": ch["page"], "text": ch["text"],
                         "dl": len(tokenize(ch["text"])) or 1})
            for term in set(tokenize(ch["text"])):
                postings.setdefault(term, []).append(did)
    total_dl = sum(d["dl"] for d in docs) or 1
    gloss = learn_glossary(docs)
    return {"key": _signature(files), "built_at": _now(), "n": len(docs),
            "avgdl": total_dl / max(1, len(docs)), "docs": docs, "postings": postings,
            "gloss": gloss, "terms": len(postings), "papers": len({d["rel"] for d in docs})}


def ensure_index(force: bool = False) -> dict:
    """取索引：内存 → 磁盘 → 现建。缓存签名变了自动重建（PDF 新增/改动/删除）。"""
    files = _cache_files()
    sig = _signature(files)
    with _lock:
        if not force and _mem["key"] == sig and _mem["index"]:
            return _mem["index"]
        if not force and os.path.isfile(INDEX_FILE):
            try:
                with open(INDEX_FILE, "rb") as f:
                    idx = pickle.load(f)
                if isinstance(idx, dict) and idx.get("key") == sig and idx.get("docs"):
                    _mem.update({"key": sig, "index": idx})
                    return idx
            except Exception:
                pass
        idx = _build(files)
        _mem.update({"key": sig, "index": idx})
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            tmp = INDEX_FILE + ".tmp"
            with open(tmp, "wb") as f:
                pickle.dump(idx, f, protocol=4)
            os.replace(tmp, INDEX_FILE)     # 原子替换：中途崩不留半截索引
        except Exception:
            pass
        return idx


def invalidate() -> None:
    """让下次检索重建（用户在「构建全文索引」后调用）。"""
    with _lock:
        _mem.update({"key": None, "index": None})
    try:
        os.remove(INDEX_FILE)
    except OSError:
        pass


# ---------------------------------------------------------------- BM25 检索

def search(query: str, limit: int = 8, per_paper: int = 2,
           only_rel: str = "", min_score: float = 0.0) -> list:
    """BM25 检索证据片段。

    返回 [{rel, file, page, text, score}]，按分数降序；同篇最多 per_paper 条。
    **空列表表示库里确实没有匹配**——调用方应如实说没有，不要换词穷举。
    """
    q = str(query or "").strip()
    if not q:
        return []
    idx = ensure_index()
    docs, postings, n, avgdl = idx["docs"], idx["postings"], idx["n"], idx["avgdl"]
    if not docs:
        return []

    q_terms = []
    seen = set()
    for t in tokenize(q):
        if len(t) < 2 and not _CJK.match(t):
            continue          # 丢掉单字母/单数字
        if t not in seen:
            seen.add(t)
            q_terms.append(t)
    if not q_terms:
        return []

    # 跨语言扩展：中文词补上库里学到的英文对应词，否则英文原文一条都搜不到
    gloss = idx.get("gloss") or {}
    extra = []
    for t in q_terms:
        for en in list(_BUILTIN_GLOSSARY.get(t, ())) + list(gloss.get(t, ())):
            for w in tokenize(en):
                if len(w) >= 2 and w not in seen:
                    seen.add(w)
                    extra.append(w)
    q_terms = q_terms + extra
    n_orig = len(q_terms) - len(extra)

    # 候选：命中任一 term 的块；要求命中足够多的不同 term，压掉单字噪声
    hits = {}
    for t in q_terms:
        for did in postings.get(t, [])[:4000]:
            hits[did] = hits.get(did, 0) + 1
    need = 1 if n_orig <= 2 else max(2, math.ceil(n_orig * 0.25))
    cand = [d for d, c in hits.items() if c >= need]
    if not cand:
        return []
    if len(cand) > 500:                       # 候选过多先按命中数粗筛，控制精排成本
        cand.sort(key=lambda d: hits[d], reverse=True)
        cand = cand[:500]

    scores = []
    for did in cand:
        d = docs[did]
        if only_rel and d["rel"] != only_rel:
            continue
        tf = _uniq_terms(d["text"])
        s = 0.0
        for t in q_terms:
            f = tf.get(t)
            if not f:
                continue
            df = len(postings.get(t, ())) or 1
            idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
            norm = 1 - B + B * (d["dl"] / avgdl)
            s += idf * (f * (K1 + 1)) / (f + K1 * norm)
        # 文件名加权（BM25F 式）：正文里谈某主题的报告，未必是写该主题的那篇。
        # 实测：问「石英声速」，只按词频排第一的是《金刚石声速…调研报告》（拿石英做对比），
        # 标题含「石英」的 Li 2018 反而靠后——文件名命中就给一点先验。
        tt = _title_terms(d["rel"])
        if any(t in tt for t in q_terms):
            s *= TITLE_BOOST
        s *= _path_weight(d["rel"])
        if s > min_score:
            scores.append((s, did))
    scores.sort(reverse=True)

    out, per = [], {}
    for s, did in scores:
        d = docs[did]
        if per.get(d["rel"], 0) >= per_paper:
            continue
        per[d["rel"]] = per.get(d["rel"], 0) + 1
        out.append({"rel": d["rel"], "file": os.path.basename(d["rel"]).replace("\\", "/").split("/")[-1],
                    "page": d["page"], "text": d["text"], "score": round(s, 2)})
        if len(out) >= max(1, limit):
            break
    return out


def stats() -> dict:
    idx = ensure_index()
    return {"chunks": idx.get("n", 0), "papers": idx.get("papers", 0),
            "terms": idx.get("terms", 0), "built_at": idx.get("built_at", "")}


def format_hits(hits: list, *, head: str = "") -> str:
    """把证据片段排成给模型看的文本：文件名、页码、分数、片段。"""
    if not hits:
        return ("（检索无命中：库里已缓存的 PDF 中没有匹配片段。这是结论，不是失败——"
                "可以换一个更具体的说法再查一次，仍无命中就如实告诉用户库里没有。）")
    lines = [head] if head else []
    for i, h in enumerate(hits, 1):
        lines.append("〔证据 %d｜%.1f 分｜第 %d 页〕%s" % (i, h["score"], h["page"], h["rel"]))
        lines.append(h["text"])
    return "\n".join(lines)


def lookup(query: str, limit: int = 8, per_paper: int = 2, only: str = "") -> str:
    """工具层入口：一句话检索 + 排版。only 为库内相对路径时，只在该篇里找。"""
    q = str(query or "").strip()
    if not q:
        raise ValueError("缺少检索词 query")
    try:
        lim = max(1, min(15, int(limit)))
        pp = max(1, min(6, int(per_paper)))
    except (TypeError, ValueError):
        lim, pp = 8, 2
    rel = str(only or "").strip().replace("\\", "/")
    hits = search(q, limit=lim, per_paper=pp, only_rel=rel)
    head = "证据检索「%s」：%d 段（页码为 PDF 物理页序）" % (q, len(hits))
    if rel and not hits:
        head = "在《%s》内检索「%s」：无命中（该篇全文缓存里没有这些词，可能是扫描件尚未 OCR）" % (
            rel.rsplit("/", 1)[-1], q)
    return format_hits(hits, head=head)


if __name__ == "__main__":
    t0 = time.time()
    st = stats()
    print("索引：", st, "构建+载入 %.1fs" % (time.time() - t0))
    for q in ("石英声速", "声速 测量", "Hugoniot"):
        t1 = time.time()
        hits = search(q, limit=3)
        print("\n查询 %r → %d 条（%.2fs）" % (q, len(hits), time.time() - t1))
        for h in hits:
            print("  %.1f p%d %s | %s" % (h["score"], h["page"], h["file"][:40], h["text"][:60]))
