# -*- coding: utf-8 -*-
# [P1-2026-10-26] 自老版根目录移植入 backend.domain：路径常量改 config；逻辑零改动
"""scanner.py — 研究文献库扫描解析模块（纯读取，无副作用）。

被 app.py 调用，每次请求实时扫描 D:\\Re-Kang\\研究文献库：
- 文献PDF\\ 各主题文件夹（PDF ↔ 内容简介条目 ↔ 详解 三方配对）
- 文献日报\\（按日期的检索日报 + README 索引 + 附件）
- 库根目录文档（总索引/内容梳理/综述）与更新日志时间线
- PHD_thesis\\ 博士论文合集目录
- 统计量与待办（从最新日报解析"建议下载/遗留事项"）
- 全库检索底座（2026-11-07）：_walk_library 统一剪枝的文件遍历 +
  文件名检索 filename_search + PDF 清单 iter_pdf_rels（供 pdftext 全库索引）
"""
from backend import config
import os
import re
import threading
from datetime import datetime

LIB_ROOT = str(config.library_root()) + os.sep
PDF_DIR = os.path.join(LIB_ROOT, "文献PDF")
REPORT_DIR = os.path.join(LIB_ROOT, "文献日报")
PHD_DIR = os.path.join(LIB_ROOT, "PHD_thesis")

MIMES = {
    ".pdf": "application/pdf", ".md": "text/markdown; charset=utf-8",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".svg": "image/svg+xml", ".zip": "application/zip",
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".txt": "text/plain; charset=utf-8",
    # 2026-09-29：Vditor 编辑器本地资源（字体/i18n JSON）
    ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf", ".otf": "font/otf",
    ".json": "application/json; charset=utf-8", ".map": "application/json",
}


def _rel(path):
    """库内绝对路径 → 以 / 分隔的相对路径（供前端拼接 /file/... ）。"""
    return os.path.relpath(path, LIB_ROOT).replace("\\", "/")


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _finfo(path):
    st = os.stat(path)
    return {
        "size": st.st_size,
        "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
        "mtime_ts": st.st_mtime,
    }


# ---------------------------------------------------------------- 全库遍历
# 2026-11-07 全局检索扩容：任意层级剪枝规则集中于此（md 全文 / 文件名 / PDF 全文共用）。
# 排除：应用自身目录、隐藏目录、依赖与构建产物、临时工作区、各级回收站与重复副本；
# 保留：_文献收件箱、文献PDF\_待分类、主题内 _项目资料 等真实内容目录。
_WALK_SKIP_DIRS = {
    "文献库浏览器", "node_modules", "__pycache__", "_report_work", "dist-info",
    "_文献回收站", "_主题回收站", "_回收站", "_重复副本", "_系统垃圾（可删）",
    "_正本",   # 2026-11-28：正本目录与主题硬链接镜像同 inode，索引只认主题镜像
}
_WALK_SKIP_FILES = {"thumbs.db", "desktop.ini", ".ds_store"}


def _walk_library():
    """全库文件遍历生成器（绝对路径，目录内排序，稳定次序）。"""
    for root, dirs, names in os.walk(LIB_ROOT):
        dirs[:] = sorted(d for d in dirs
                         if not d.startswith(".") and d not in _WALK_SKIP_DIRS)
        for n in sorted(names):
            if n.startswith("._") or n.startswith(".") or n.lower() in _WALK_SKIP_FILES:
                continue
            fp = os.path.join(root, n)
            if os.path.isfile(fp):
                yield fp


# ---------------------------------------------------------------- 主题文件夹

def _parse_intro_file(intro_path):
    """解析一个主题文件夹的 内容简介.md → {pdf文件名: 条目dict}。"""
    entries = {}
    text = _read(intro_path)
    if not text:
        return entries
    # 按 "## " 标题切节
    chunks = re.split(r"^## +", text, flags=re.M)
    for chunk in chunks[1:]:
        lines = chunk.splitlines()
        header = lines[0].strip()
        body = "\n".join(lines[1:])
        entry = {"citation": "", "intro": "", "related": "", "detail": ""}
        m = re.search(r"\*\*引用\*\*\s*[:：]?\s*(.+)", body)
        if m:
            entry["citation"] = m.group(1).strip()
        m = re.search(r"\*\*简介\*\*\s*[:：]?\s*(.+?)(?=\n\s*\*\*|\n#|\Z)", body, re.S)
        if m:
            entry["intro"] = re.sub(r"\s+", " ", m.group(1)).strip()
        else:  # 补充材料/副本条目：正文即简介
            plain = re.sub(r"\s+", " ", body).strip()
            entry["intro"] = plain[:300]
        m = re.search(r"\*\*关联\*\*\s*[:：]?\s*(.+)", body)
        if m:
            entry["related"] = m.group(1).strip()
        m = re.search(r"\*\*配套详解\*\*\s*[:：]?\s*\[([^\]]+)\]", body)
        if m:
            entry["detail"] = m.group(1).strip()
        entries[header] = entry
    return entries


def _match_detail(pdf_name, entry, detail_files):
    """为一个 PDF 找配套详解文件名：优先简介中登记的链接，其次 作者_年份 前缀匹配。"""
    if entry.get("detail") and entry["detail"] in detail_files:
        return entry["detail"]
    stem = os.path.splitext(pdf_name)[0]
    m = re.match(r"([A-Za-z\u4e00-\u9fff]+)\s+(\d{4})", stem)
    if m:
        prefix = f"{m.group(1)}_{m.group(2)}"
        for df in detail_files:
            if df.startswith(prefix):
                return df
    return None


def _match_extras(pdf_name, md_files, detail_files, latex_pdfs=None):
    """为一个 PDF 找配套"相关资料"md（2026-09-01 issue 15:35：逐页翻译/论文简介等要在工作台展示）。
    排除详解（detail_files）与 内容简介.md；匹配规则与 _match_detail 一致——PDF 全名前缀（*_论文简介.md）
    优先，其次 作者_年份 前缀（如 Sandia_2006_…逐页中文翻译(上).md）。kind：translation/intro/doc。
    2026-09-02 issue 11:38：latex_pdfs 为同文件夹"中译对照版"编译成品 PDF，按同前缀挂入 kind:pdf。"""
    stem = os.path.splitext(pdf_name)[0]
    m = re.match(r"([A-Za-z\u4e00-\u9fff]+)\s+(\d{4})", stem)
    prefix = f"{m.group(1)}_{m.group(2)}" if m else None
    hits = []
    for mf in md_files:
        if mf in detail_files or mf == "内容简介.md":
            continue
        if mf.startswith(stem) or (prefix and mf.startswith(prefix)):
            kind = "translation" if "翻译" in mf else ("intro" if "简介" in mf else "doc")
            hits.append({"file": mf, "kind": kind})
    for lf in (latex_pdfs or []):
        if lf.startswith(stem) or (prefix and lf.startswith(prefix)):
            hits.append({"file": lf, "kind": "pdf"})
    return hits


# ---------------------------------------------------------------- 研究类型初判（2026-08-28 issue 13:22）

# 主题缺省：多数主题以实验为主体；10 理论、15 纯模拟缺省，其余按文件名/简介关键词覆盖
_TOPIC_RTYPE_DEFAULT = {
    "10": "theory", "15": "simulation",
}
_RTYPE_SIM_KW = ("模拟", "仿真", "数值", "MULTI", "FLASH", "HYDRA", "HELIOS", "机器学习势", "网络重建", "神经网络")
_RTYPE_TH_KW = ("理论", "解析", "本构", "推导", "路线图", "综述", "教程", "预言", "方法论文", "FPMD", "PIMC", "QEOS")
_RTYPE_EXP_KW = ("实验", "测量", "冲击压缩", "Hugoniot", "EOS至", "烧结", "直接观测", "原位", "VISAR", "SOP")


def _guess_rtype(topic_id, stem, entry):
    """研究类型初判（experiment/theory/simulation），2026-08-28 issue 13:22。
    优先级：文件名理论词 > 文件名模拟词 > 文件名实验词 > 简介理论/模拟词（且简介无实验词）> 主题缺省。
    用户在文献矩阵 type 字段的手填值优于此自动值（data.merge_into_scan 合并时覆盖）。"""
    fname = stem
    intro = (entry.get("intro") or "") + " " + (entry.get("citation") or "")
    if any(k in fname for k in _RTYPE_TH_KW):
        return "theory"
    if any(k in fname for k in _RTYPE_SIM_KW):
        return "simulation"
    if any(k in fname for k in _RTYPE_EXP_KW):
        return "experiment"
    has_exp = any(k in intro for k in _RTYPE_EXP_KW)
    if not has_exp and any(k in intro for k in _RTYPE_TH_KW):
        return "theory"
    if not has_exp and any(k in intro for k in _RTYPE_SIM_KW):
        return "simulation"
    return _TOPIC_RTYPE_DEFAULT.get(topic_id.split("_")[0], "experiment")


def scan_topics(phd_files=None):
    topics = []
    if not os.path.isdir(PDF_DIR):
        return topics
    for folder in sorted(os.listdir(PDF_DIR)):
        fdir = os.path.join(PDF_DIR, folder)
        # 2026-10-26：跳过 _ 前缀系统目录（_主题回收站 等，此前会当成主题扫出来）
        if not os.path.isdir(fdir) or folder.startswith("_"):
            continue
        pdfs = sorted(f for f in os.listdir(fdir) if f.lower().endswith(".pdf"))
        # 2026-09-02 issue 11:38：LaTeX"中译对照版"是翻译编译成品而非文献正本，
        # 不进文献卡片，只按前缀挂到对应论文的"相关资料"（kind:pdf）
        latex_pdfs = [f for f in pdfs if "中译对照版" in f]
        pdfs = [f for f in pdfs if f not in latex_pdfs]
        detail_files = sorted(f for f in os.listdir(fdir)
                              if f.endswith("详解.md") and not f.startswith("内容简介"))
        md_files = sorted(f for f in os.listdir(fdir)
                          if f.lower().endswith(".md") and f != "内容简介.md")
        entries = _parse_intro_file(os.path.join(fdir, "内容简介.md"))
        papers = []
        for pdf in pdfs:
            stem = os.path.splitext(pdf)[0]
            entry = entries.get(pdf) or entries.get(stem) or {}
            is_sm = "补充材料" in pdf
            is_dup = "重复副本" in pdf
            author_year, _, keywords = stem.partition(" - ")
            papers.append({
                "file": pdf,
                "path": _rel(os.path.join(fdir, pdf)),
                "topic": folder,   # 2026-08-29 issue 13:49：矩阵主题列用主题文件夹名而非路径首段
                "author_year": author_year.strip(),
                "keywords": (keywords or stem).strip(),
                "is_sm": is_sm,
                "is_dup": is_dup,
                "rtype": _guess_rtype(folder, stem, entry),   # 2026-08-28 issue 13:22：实验/理论/模拟自动初判
                "citation": entry.get("citation", ""),
                "intro": entry.get("intro", ""),
                "related": entry.get("related", ""),
                "detail": None if (is_sm or is_dup) else _match_detail(pdf, entry, detail_files),
                "extra": [] if (is_sm or is_dup) else _match_extras(pdf, md_files, detail_files, latex_pdfs),
                **_finfo(os.path.join(fdir, pdf)),
            })
        topics.append({
            "id": folder,
            "name": folder,
            "papers": papers,
            "detail_count": len(detail_files),
            "has_intro": os.path.exists(os.path.join(fdir, "内容简介.md")),
        })
    # 2026-08-27：博士论文按主题并入（交叉分类，issue ts 17:04）
    for th in (phd_files or []):
        if th.get("is_dup"):
            continue
        stem = os.path.splitext(th["file"])[0]
        author_year, _, keywords = stem.partition(" - ")
        rec = {
            "file": th["file"],
            "path": th["path"],
            "author_year": author_year.strip(),
            "keywords": (keywords or stem).strip(),
            "is_sm": False,
            "is_dup": False,
            "is_thesis": True,           # 🎓 博士论文标记（区别于期刊论文）
            "phd_folder": th.get("folder", ""),
            "citation": "",
            "intro": f"博士论文（原分类：{th.get('folder', '')}）——篇幅较长，点击标题打开全文。",
            "related": "",
            "detail": None,
            **_finfo(os.path.join(LIB_ROOT, *th["path"].split("/"))),
        }
        for tid in th.get("topics") or []:
            for t in topics:
                if t["id"] == tid:
                    # 2026-09-05 issue 11:04：同名文件已作为文献正本在该主题时不再
                    # 重复追加（PHD 目录中的参考资料与文献库副本同名，曾致队列重复）
                    if any(x["file"] == rec["file"] for x in t["papers"]):
                        break
                    r2 = dict(rec)
                    r2["topic"] = t["id"]   # 2026-08-29 issue 13:49：论文所属主题（矩阵主题列）
                    t["papers"].append(r2)
                    break
    return topics


# ---------------------------------------------------------------- 日报

def scan_reports():
    reports, attachments, briefs = [], [], []
    if not os.path.isdir(REPORT_DIR):
        return reports, attachments, briefs
    for f in sorted(os.listdir(REPORT_DIR), reverse=True):
        fp = os.path.join(REPORT_DIR, f)
        if not os.path.isfile(fp):
            continue  # 子目录（如 检索报告/）在下方单独扫描
        if f.endswith(".md") and f != "README_索引.md":
            text = _read(fp)
            title = next((l.lstrip("# ").strip() for l in text.splitlines()
                          if l.startswith("# ")), f)
            sections = re.findall(r"^(#{2,3}) +(.+)$", text, re.M)
            paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
            summary = ""
            for p in paras[1:]:
                if len(p) > 60 and not p.startswith(("**说明", ">")):
                    summary = re.sub(r"[*#>`]", "", p)[:220]
                    break
            reports.append({
                "date": f[:10], "file": f, "path": _rel(fp), "title": title,
                "summary": summary, "mtime": _finfo(fp)["mtime"], "size": _finfo(fp)["size"],
                "sections": [{"level": len(s[0]), "text": s[1]} for s in sections],
            })
        elif not f.endswith(".md"):
            attachments.append({"file": f, "path": _rel(fp), **_finfo(fp)})
    # 检索报告（2026-09-05 issue 17:25）：文献日报\检索报告\*.md，
    # 每份对应一条 kind:search 速记的专门汇报（结论+文献清单），日报页独立展示
    brief_dir = os.path.join(REPORT_DIR, "检索报告")
    if os.path.isdir(brief_dir):
        for f in sorted(os.listdir(brief_dir), reverse=True):
            fp = os.path.join(brief_dir, f)
            if not (f.endswith(".md") and os.path.isfile(fp)):
                continue
            text = _read(fp)
            title = next((l.lstrip("# ").strip() for l in text.splitlines()
                          if l.startswith("# ")), f)
            m = re.search(r"<!--\s*req-ts:\s*([\d\-: ]+?)\s*-->", text)
            req_ts = m.group(1).strip() if m else ""
            sections = re.findall(r"^(#{2,3}) +(.+)$", text, re.M)
            paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
            summary = ""
            for p in paras[1:]:
                if len(p) > 50 and not p.startswith(("**", ">", "<!--", "|", "#")):
                    summary = re.sub(r"[*#>`]", "", p)[:220]
                    break
            briefs.append({
                "date": f[:10], "file": f, "path": _rel(fp), "title": title,
                "summary": summary, "mtime": _finfo(fp)["mtime"], "size": _finfo(fp)["size"],
                "sections": [{"level": len(s[0]), "text": s[1]} for s in sections],
                "req_ts": req_ts,
            })
    return reports, attachments, briefs


# ---------------------------------------------------------------- 根目录文档与更新日志

def scan_root_docs():
    docs = []
    for f in sorted(os.listdir(LIB_ROOT)):
        fp = os.path.join(LIB_ROOT, f)
        if os.path.isfile(fp) and f.endswith(".md"):
            docs.append({"file": f, "path": _rel(fp), **_finfo(fp)})
    return docs


def scan_study_materials():
    """学习资料\\ 清单（2026-10-24 根目录归集件，其他文档页展示）。
    子文件夹一组、顶层文件一组；只列文件不下发内容。"""
    base = os.path.join(LIB_ROOT, "学习资料")
    groups = []
    if os.path.isdir(base):
        def _gather(sub):
            out = []
            d = os.path.join(base, sub) if sub else base
            if not os.path.isdir(d):
                return out
            for root, dirs, names in os.walk(d):
                dirs[:] = sorted(x for x in dirs if not x.startswith("."))
                for n in sorted(names):
                    if n.startswith("._"):
                        continue
                    fp = os.path.join(root, n)
                    if os.path.isfile(fp):
                        out.append({"file": n, "path": _rel(fp), **_finfo(fp)})
            return out
        for sub in sorted(os.listdir(base)):
            if sub.startswith("."):
                continue
            if os.path.isdir(os.path.join(base, sub)):
                files = _gather(sub)
                if files:
                    groups.append({"name": sub, "files": files})
        top = [f for f in _gather("") if "/" not in f["path"].split("学习资料/", 1)[-1]]
        if top:
            groups.append({"name": "（顶层）", "files": top})
    return {"groups": groups}


def parse_changelog():
    """从 已下载文献总索引.md 的 ## 更新日志 一节抽时间线。"""
    text = _read(os.path.join(LIB_ROOT, "已下载文献总索引.md"))
    log = []
    in_log = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_log = "更新日志" in line
            continue
        if in_log:
            m = re.match(r"-\s+\*\*(\d{4}-\d{2}-\d{2})（[^）]*）\*\*(.*)", line)
            if m:
                body = re.sub(r"\*\*", "", m.group(2)).strip(" ：:")
                log.append({"date": m.group(1), "text": body[:400]})
    return log


# ---------------------------------------------------------------- PHD thesis

# 2026-08-27 issue(ts 17:04)：博士论文按主题并入文献库视图（不移动文件，仅逻辑归类）
# 文件夹级默认映射 + 论文关键词增强映射（一篇可属多个主题 = 交叉分类）
PHD_TOPIC_MAP = {
    "01_状态方程与冲击压缩": ["01_非定常波与冲击波方法"],
    "02_相变与金属化": ["02_MgO与硅酸盐_行星地幔"],
    "03_ICF与流体不稳定性": ["01_非定常波与冲击波方法"],
    "04_实验室天体物理与地球物理": ["02_MgO与硅酸盐_行星地幔"],
    "05_温稠密物质与理论": ["10_状态方程理论计算"],
    "06_诊断技术与数据分析": ["05_VISAR与SOP诊断"],
    "07_中文博士论文": ["05_VISAR与SOP诊断"],
    "08_期刊论文": ["04_氢氦与金属氢"],
}
PHD_KEYWORD_TOPICS = [
    (("金刚石", "碳", "CHO"), "03_碳与金刚石"),
    (("氢", "氘", "氦"), "04_氢氦与金属氢"),
    (("VISAR", "光谱", "散射", "诊断", "X射线", "X 射线", "EXAFS", "条纹"), "05_VISAR与SOP诊断"),
    (("MgO", "SiO", "硅酸盐", "地幔", "bridgmanite", "石英", "石"), "02_MgO与硅酸盐_行星地幔"),
    (("DFT", "第一性原理", "温稠密", "理论", "贝叶斯", "推断"), "10_状态方程理论计算"),
    (("机器学习", "贝叶斯", "数据分析", "重建", "降噪"), "07_实验数据分析与机器学习"),
]


def _phd_topics_for(folder, stem):
    """PHD 论文 → 库主题列表（默认映射 ∪ 关键词命中）。"""
    tids = list(PHD_TOPIC_MAP.get(folder, []))
    for kws, tid in PHD_KEYWORD_TOPICS:
        if any(k in stem for k in kws) and tid not in tids:
            tids.append(tid)
    return tids


def scan_phd():
    files = []
    overview = None
    if not os.path.isdir(PHD_DIR):
        return files, overview
    for root, dirs, names in os.walk(PHD_DIR):
        dirs[:] = [d for d in dirs
                   if d not in (".workbuddy", "__MACOSX") and not d.startswith("_系统垃圾")]
        for n in sorted(names):
            fp = os.path.join(root, n)
            if n.startswith("._") or n.endswith(".junk"):
                continue
            if n.endswith(".pdf"):
                stem = os.path.splitext(n)[0]
                folder = os.path.basename(root) if os.path.basename(root) != os.path.basename(PHD_DIR) else ""
                files.append({
                    "file": n,
                    "path": _rel(fp),
                    "folder": folder,
                    "is_dup": "_重复副本" in root or "重复副本" in n,
                    "topics": [] if ("重复副本" in root or "重复副本" in n) else _phd_topics_for(folder, stem),
                    **_finfo(fp),
                })
            elif n == "论文文献总览.md":
                overview = _rel(fp)
    files.sort(key=lambda x: (x["folder"], x["mtime_ts"]))
    return files, overview


# ---------------------------------------------------------------- 年份 / 作者 / 引用边

_AUTHOR_RX = re.compile(r"(?:[A-Z]\.\s*){1,3}([A-Z][A-Za-zÀ-ÿ'’\-]+)")
_AUTHOR_STOP = {  # 期刊名/机构缩写等误报屏蔽
    "LLNL", "AWE", "UCB", "LLE", "SLAC", "GSI", "NIF", "Ed", "Press", "Springer", "AIP",
    "IOP", "Nature", "Rev", "Phys", "J", "Appl", "Lett", "Sci", "Nat", "Conf", "Proc",
    "High", "Matter", "Radiat", "Extremes", "Opt", "Lasers", "Eng", "Fusion", "Control",
    "Ser", "Scr", "Rep", "B", "E", "D", "C", "L", "A", "Energy", "Environ", "Tokyo",
    "Berkeley", "Cambridge", "Oxford", "York", "Reviews", "Transactions", "Journal",
}
_YEAR_RX = re.compile(r"(19|20)\d{2}")


def paper_year(p):
    """论文年份：文件名 author_year 尾部四位，退回 citation 中首个四位年份。"""
    m = re.search(r"(19|20)\d{2}", p.get("author_year") or "")
    if m:
        return m.group(0)
    for m2 in _YEAR_RX.finditer(p.get("citation") or ""):
        y = m2.group(0)
        if "1800" <= y <= "2030":
            return y
    return ""


def build_authors(topics):
    """从各论文 citation 提取作者聚合作者索引（issue ts 17:23；23:05 改为保留缩写全名）。
    聚合键 = 姓氏；显示名 = 该姓氏出现过的最长『缩写+姓』形式（如 T. R. Joshi），
    避免只显示 Yang 这类无法分辨的简写。返回 [{name, surname, count, files, topics}]。"""
    agg = {}
    for t in topics:
        for p in t["papers"]:
            if p.get("is_sm") or p.get("is_dup") or p.get("is_thesis"):
                continue  # 博士论文无 citation，暂不入作者索引
            seen = set()
            for m in _AUTHOR_RX.finditer(p.get("citation") or ""):
                full = re.sub(r"\s+", " ", m.group(0)).strip()   # e.g. "T. R. Joshi"
                surname = m.group(1)
                if surname in seen or surname in _AUTHOR_STOP:
                    continue
                seen.add(surname)
                a = agg.setdefault(surname, {"name": full, "surname": surname, "count": 0,
                                             "files": [], "topics": {}})
                if len(full) > len(a["name"]):
                    a["name"] = full
                a["count"] += 1
                a["files"].append(p["file"])
                a["topics"][t["id"]] = a["topics"].get(t["id"], 0) + 1
    out = sorted(agg.values(), key=lambda a: -a["count"])
    for a in out:
        a["files"] = a["files"][:80]
    return out


def build_citation_suggestions(topics):
    """引用关系建议边（issue ts 17:27，Litmaps 式时间线的数据底座）：
    在每篇论文的配套详解/简介文本中检索库内其它论文的「作者姓 年份」出现 → 建议被引边。
    仅作建议，由用户在界面确认后写入 userdata.citation_links。"""
    mains = [p for t in topics for p in t["papers"]
             if not (p.get("is_sm") or p.get("is_dup") or p.get("is_thesis"))]
    by_key = {}
    for p in mains:
        m = re.match(r"([A-Za-zÀ-ÿ'’\-]+)\s+(\d{4})", p.get("author_year") or "")
        if m:
            by_key.setdefault((m.group(1).lower(), m.group(2)), []).append(p)
    edges = []
    for p in mains:
        if not p.get("detail"):
            continue
        dpath = None
        for t in topics:
            for q in t["papers"]:
                if q["file"] == p["file"]:
                    dpath = os.path.join(PDF_DIR, t["id"], p["detail"])
                    break
        if dpath is None or not os.path.isfile(dpath):
            continue
        text = _read(dpath)
        text += "\n" + (p.get("intro") or "") + "\n" + (p.get("related") or "")
        found = []
        for (sur, yr), targets in by_key.items():
            if any(t["file"] == p["file"] for t in targets):
                continue  # 自身
            if re.search(re.escape(sur) + r"[^0-9]{0,40}" + yr, text, re.I):
                for q in targets:
                    found.append(q["file"])
        # 去重并限量
        seen, uniq = set(), []
        for f in found:
            if f not in seen:
                seen.add(f)
                uniq.append(f)
        for dst in uniq[:8]:
            edges.append({"src": p["file"], "dst": dst})
    return edges


_CITE_CACHE = {"sig": None, "edges": None}
_CITE_LOCK = threading.Lock()


def citation_suggestions_cached():
    """引用建议边（带 mtime 签名缓存）。

    2026-09-29：全量计算需读全部详解并做 作者姓×年份 正则搜索（161 篇详解约 1.5s），
    曾计入 scan_library 拖慢每次页面启动；现移出 /api/data，由 /api/cites 按需调用。
    签名 =（各主题内容简介.md mtime + 各详解 mtime + 文件清单），不变则复用上次结果。
    """
    topics = scan_topics()
    sig = []
    for t in topics:
        intro_fp = os.path.join(PDF_DIR, t["id"], "内容简介.md")
        try:
            sig.append(("intro", t["id"], os.path.getmtime(intro_fp)))
        except OSError:
            sig.append(("intro", t["id"], -1.0))
        for p in t["papers"]:
            if p.get("detail"):
                fp = os.path.join(PDF_DIR, t["id"], p["detail"])
                try:
                    sig.append((p["file"], os.path.getmtime(fp)))
                except OSError:
                    sig.append((p["file"], -1.0))
    sig = tuple(sig)
    with _CITE_LOCK:
        if _CITE_CACHE["sig"] == sig:
            return _CITE_CACHE["edges"]
    edges = build_citation_suggestions(topics)
    with _CITE_LOCK:
        _CITE_CACHE["sig"], _CITE_CACHE["edges"] = sig, edges
    return edges


# ---------------------------------------------------------------- 待办

def extract_todos(reports):
    todos = []
    if not reports:
        return todos
    latest = _read(os.path.join(REPORT_DIR, reports[0]["file"]))
    m = re.search(r"建议优先下载入库[：:](.+)", latest)
    if m:
        for item in re.split(r"[、;；]", m.group(1)):
            item = re.sub(r"[。.\s]+$", "", item.strip())
            if item:
                todos.append({"text": f"下载入库：{item}", "src": f"日报 {reports[0]['date']}"})
    m = re.search(r"\*\*遗留事项\*\*[：:](.+?)(?:\n#|\Z)", latest, re.S)
    if m:
        for item in re.split(r"[；;]", re.sub(r"\s+", " ", m.group(1))):
            item = item.strip(" 。.")
            if item:
                todos.append({"text": item, "src": f"日报 {reports[0]['date']} 遗留"})
    return todos


# ---------------------------------------------------------------- 汇总

def scan_library():
    phd_files, phd_overview = scan_phd()
    topics = scan_topics(phd_files)
    reports, attachments, briefs = scan_reports()
    all_papers = [p for t in topics for p in t["papers"]]
    main_papers = [p for p in all_papers if not (p["is_sm"] or p["is_dup"])]
    thesis_papers = [p for p in all_papers if p.get("is_thesis")]
    recent = sorted(all_papers, key=lambda p: p["mtime_ts"], reverse=True)[:6]
    for p in recent:
        t = next((t for t in topics if any(x["file"] == p["file"] for x in t["papers"])), None)
        p["topic"] = t["name"] if t else ""
    for t in topics:
        for p in t["papers"]:
            p.setdefault("is_thesis", False)
            p["year"] = paper_year(p)
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "lib_root": LIB_ROOT.rstrip("\\/"),  # 库根绝对路径（前端页脚显示，分享版不写死路径）
        "topics": topics,
        "reports": reports,
        "report_attachments": attachments,
        "briefs": briefs,   # 检索报告（2026-09-05 issue 17:25）
        "root_docs": scan_root_docs(),
        "changelog": parse_changelog(),
        "phd": {"files": phd_files, "overview": phd_overview},
        "authors": build_authors(topics),                      # 2026-08-27 issue 17:23
        # cite_suggest 已移出（2026-09-29：全量计算 ~1.5s 拖慢启动）→ /api/cites 按需带缓存提供
        "todos": extract_todos(reports),
        "stats": {
            "pdf_total": len(all_papers),
            "pdf_main": len(main_papers),
            "pdf_thesis": len(thesis_papers),
            "pdf_sm": sum(1 for p in all_papers if p["is_sm"]),
            "pdf_dup": sum(1 for p in all_papers if p["is_dup"]),
            "detail_docs": sum(t["detail_count"] for t in topics),
            "report_count": len(reports),
            "brief_count": len(briefs),
            "phd_count": len(phd_files),
            "topic_count": len([t for t in topics if t["papers"]]),
            "latest_report": reports[0]["date"] if reports else "",
            "recent": recent,
        },
    }


# ---------------------------------------------------------------- 全文搜索

def iter_md_files():
    """库内全部应搜的 md 文件（_walk_library 统一剪枝：应用目录/回收站/node_modules 等）。"""
    for fp in _walk_library():
        if fp.endswith(".md"):
            yield fp


def iter_pdf_rels():
    """库内全部应索引的 PDF 相对路径（2026-11-07：自 topics+phd 扩到全库，
    学习资料/2026lecture/出版图表库等一并覆盖；重复副本不入索引，口径与旧版对称）。"""
    for fp in _walk_library():
        if fp.lower().endswith(".pdf") and "重复副本" not in os.path.basename(fp):
            yield _rel(fp)


def filename_search(query, limit=200):
    """2026-11-07 全库文件名检索：空格分词 AND，文件名与库内相对路径皆可命中
    （如「书籍 博士」命中 学习资料/书籍/…；扩展名 token 如 pdf 天然可命中）。
    只返回非 md 文件——md 文件名已并入 search() 的文件名匹配口径。"""
    import re as _re
    q = (query or "").strip().lower()
    if not q:
        return []
    toks = [t for t in q.split() if t]
    if not toks:
        return []
    out = []
    for fp in _walk_library():
        if fp.endswith(".md"):
            continue
        name = os.path.basename(fp)
        if "重复副本" in name:
            continue
        rel = _rel(fp)
        name_l = name.lower()
        keys = (name_l, name_l.replace(" ", "").replace("_", ""), rel.lower())
        hit_name = all(any(t in k for k in keys[:2]) for t in toks)
        if not hit_name and not all(any(t in k for k in keys) for t in toks):
            continue
        st = _finfo(fp)
        out.append({
            "path": rel, "name": name,
            "ext": os.path.splitext(name)[1].lstrip(".").lower(),
            "size": st["size"], "mtime": st["mtime"], "mtime_ts": st["mtime_ts"],
            "name_hit": hit_name,
        })
    out.sort(key=lambda x: (not x["name_hit"], len(x["name"]), -x["mtime_ts"]))
    for x in out:
        x.pop("mtime_ts", None)
    return out[:limit]


def search(query, limit=120):
    """2026-09-08 issue 10:54：模糊检索升级——
    ①空格分词 AND（"金刚石 声速"= 同一文档须同时含两词，返回各词命中行）；
    ②作者/年份：文件名参与匹配（"Zhang 2022"/"2024" 直接命中条目）；
    ③无空格 token（如 liangsun/zhanghuan）按"相邻英文词拼接（两种顺序）"归一化比对，
      命中 'Liang Sun'/'Sun Liang'/'Huan Zhang' 等作者写法。"""
    import re as _re
    q = query.strip().lower()
    results = []
    if not q:
        return results
    toks = [t for t in q.split() if t]

    def _line_keys(line):
        """一行的可匹配串集合：原文小写 + 相邻英文词拼接（w1w2/w2w1）。"""
        keys = {line.lower()}
        words = _re.findall(r"[A-Za-z]+", line)
        for a, b in zip(words, words[1:]):
            keys.add((a + b).lower())
            keys.add((b + a).lower())
        return keys

    fname_cache = {}
    for fp in iter_md_files():
        rel = _rel(fp)
        if fp not in fname_cache:
            base = os.path.basename(fp).lower()
            fname_cache[fp] = {base, base.replace(" ", "").replace("_", "")}
        fkeys = fname_cache[fp]
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        doc_hits = [set() for _ in toks]          # 每 token 的命中行号集合
        for i, line in enumerate(lines):
            ks = _line_keys(line)
            for ti, tok in enumerate(toks):
                if any(tok in k for k in ks) or any(tok in fk for fk in fkeys):
                    doc_hits[ti].add(i)
        if not all(doc_hits):
            continue                               # 文档级 AND：缺任一词即排除
        picked = sorted({min(h) for h in doc_hits if h})   # 每 token 首个命中行
        extra = sorted(set().union(*doc_hits))[:8]
        for i in sorted(set(picked) | set(extra)):
            start = max(0, i - 1)
            ctx = " … ".join(l.strip() for l in lines[start:i + 2] if l.strip())
            if len(ctx) > 260:
                ctx = ctx[:260] + "…"
            results.append({"path": rel, "line": i + 1, "context": ctx})
            if len(results) >= limit:
                return results
    return results


if __name__ == "__main__":
    import json
    d = scan_library()
    print(json.dumps(d["stats"], ensure_ascii=False, indent=2))
    print("topics:", [t["name"] for t in d["topics"]])
    print("reports:", [r["date"] for r in d["reports"]])
    print("briefs:", [b["file"] for b in d["briefs"]])
    print("todos:", len(d["todos"]), "| changelog:", len(d["changelog"]),
          "| phd:", d["stats"]["phd_count"])
    r = search("衰减冲击")
    print("search '衰减冲击':", len(r), "hits, first:", r[0] if r else None)
    print("pdf rels:", len(list(iter_pdf_rels())))
    fr = filename_search("有了博士学位还不够")
    print("filename_search '有了博士学位还不够':", len(fr), "hits, first:",
          fr[0] if fr else None)
