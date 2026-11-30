# -*- coding: utf-8 -*-
# [P1-2026-10-26] 自老版根目录移植入 backend.domain：路径常量改 config；open(w) 改 pathlib 写法；其余逻辑零改动
"""data.py — 用户研究数据存储（星级/优先级/状态/标签/矩阵/笔记/速记/想读）。

设计原则：
- 开放格式：笔记为 D:\\Re-Kang\\研究文献库\\我的笔记\\<论文名>.md（Markdown，可外部编辑）；
  其余元数据为 文献库浏览器\\data\\userdata.json（JSON，原子写入）。
- 以 PDF 文件名（含扩展名，库内唯一）为主键——每日任务偶发的文件夹移动不影响数据。
"""
from backend import config
from backend.domain.note_files import refresh_excerpt, write_markdown
import json
import os
import re
import threading
import time
from pathlib import Path
from datetime import datetime, timedelta

APP_DIR = str(config.app_root())
LIB_ROOT = str(config.library_root()) + os.sep
DATA_DIR = str(config.data_dir())
USERDATA = os.path.join(DATA_DIR, "userdata.json")
NOTES_DIR = os.path.join(LIB_ROOT, "我的笔记")

_lock = threading.RLock()  # 可重入：update_paper 持锁内部还要调 load()
_cache = None
_cache_mtime = None   # 2026-08-23：userdata.json 被外部工具修改时自动失效缓存重读

VALID_STATUS = ("unread", "skim", "deep", "reviewed")   # 未读/略读/精读/已复盘
VALID_PRIORITY = ("", "high", "mid", "low")             # 无/高/中/低
MATRIX_FIELDS = ("type", "material", "pressure", "facility", "diagnostics", "result")
# 2026-08-28 issue 13:22：矩阵增加"类别"字段 type ∈ 实验/理论/模拟；
# 理论/模拟类论文的 facility 字段语义切换为"计算方法"（前端标签联动）
VALID_RTYPE = ("experiment", "theory", "simulation")
POOL_STATUS = ("pending", "downloaded")        # 文献池条目状态：待处理 / 已下载入库（自动判定）
# 相关度 rele：0=未评级；用户评 1–5。1–2=低相关（不再下载，可清空）；3–5=相关（正向偏好信号）


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _safe_stem(filename):
    """PDF 文件名 → 安全的笔记文件名主干（去扩展名、去路径分隔符与非法字符）。"""
    stem = os.path.splitext(os.path.basename(filename))[0]
    return re.sub(r'[\\/:*?"<>|]', "_", stem).strip()


def _new_doc():
    return {"papers": {}, "quick_notes": [], "wishlist": [], "pool": [], "read_log": [],
            "followed_authors": [], "citation_links": {}, "citation_ignored": [],
            "knowledge_dirs": [], "tasks": []}


def _pool_id(e):
    """文献池条目稳定主键：优先 DOI，否则首个链接。"""
    if e.get("doi"):
        return "doi:" + str(e["doi"]).lower().strip()
    return "url:" + str(e.get("url") or "")


def load():
    """读取（并缓存）userdata.json；文件被外部修改（mtime 变化）或不存在时（重）读。"""
    global _cache, _cache_mtime
    with _lock:
        mtime = os.path.getmtime(USERDATA) if os.path.isfile(USERDATA) else None
        if _cache is not None and mtime == _cache_mtime:
            return _cache
        if mtime is not None:
            try:
                with open(USERDATA, "r", encoding="utf-8") as f:
                    _cache = json.load(f)
                    _cache.setdefault("papers", {})
                    _cache.setdefault("quick_notes", [])
                    _cache.setdefault("wishlist", [])
                    _cache.setdefault("pool", [])
                    _cache.setdefault("read_log", [])
                    # 2026-08-27 issue 批次：作者关注 / 引用边 / 知识库目录
                    _cache.setdefault("followed_authors", [])
                    _cache.setdefault("citation_links", {})
                    _cache.setdefault("citation_ignored", [])
                    _cache.setdefault("knowledge_dirs", [])
                    _cache.setdefault("tasks", [])   # 2026-10-27：手动待办（日常事务/科研任务）
                    _cache.setdefault("ui", {})      # 2026-10-27：外观设置（theme/palette/cardView）
                    # 2026-08-23 分栏：旧速记条目补 kind（默认"note"=普通速记）
                    for q in _cache["quick_notes"]:
                        if q.get("kind") not in QUICK_KINDS:
                            q["kind"] = "note"
                    # 2026-08-23 文献池：状态/相关度规范化（旧 rejected → 低相关 rele=1）
                    for e in _cache["pool"]:
                        if e.get("status") not in POOL_STATUS:
                            if e.get("status") == "rejected":
                                e.setdefault("rele", 1)
                            e["status"] = "pending"
                        try:
                            e["rele"] = max(0, min(5, int(e.get("rele", 0) or 0)))
                        except (TypeError, ValueError):
                            e["rele"] = 0
                        if not e.get("id"):
                            e["id"] = _pool_id(e)
                    _cache_mtime = mtime
                    return _cache
            except (OSError, json.JSONDecodeError):
                pass  # 损坏则重建
        doc = _new_doc()
        _cache = doc
        _save_locked(doc)
        return doc


def atomic_write_text(path, text):
    """写临时文件再原子替换；Windows 上目标被其它进程占用时退避重试。

    2026-11-25 事故：批量取全文脚本与桌面主进程同时写 userdata.json，
    固定名 .tmp 会被两个进程互相覆盖，os.replace 又因目标被占用报
    [WinError 5] 拒绝访问。故 tmp 名带 pid，替换失败时退避重试而不是立刻抛。
    """
    tmp = "%s.tmp.%d.%d" % (path, os.getpid(), threading.get_ident())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        for i in range(12):
            try:
                os.replace(tmp, path)
                return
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


def _save_locked(doc):
    os.makedirs(DATA_DIR, exist_ok=True)
    atomic_write_text(USERDATA, json.dumps(doc, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------- 论文元数据

def update_paper(filename, patch):
    """patch: {rating,priority,status,tags,matrix,queued} 中任意子集。"""
    with _lock:
        doc = load()
        rec = doc["papers"].setdefault(filename, {})
        if "rating" in patch:
            rec["rating"] = max(0, min(5, int(patch["rating"] or 0)))
        if "priority" in patch:
            p = patch["priority"] or ""
            rec["priority"] = p if p in VALID_PRIORITY else ""
        if "status" in patch:
            s = patch["status"] or "unread"
            rec["status"] = s if s in VALID_STATUS else "unread"
        if "tags" in patch and isinstance(patch["tags"], list):
            rec["tags"] = [str(t).strip() for t in patch["tags"] if str(t).strip()][:12]
        if "comment" in patch:   # 2026-09-08 issue 11:23：人工评注——09-05 只接了前端/池通路，papers 后端此处漏写致卡片评注不生效
            c = str(patch["comment"] or "").strip()
            rec["comment"] = c[:500]
        if "matrix" in patch and isinstance(patch["matrix"], dict):
            m = rec.setdefault("matrix", {})
            for k in MATRIX_FIELDS:
                if k in patch["matrix"]:
                    m[k] = str(patch["matrix"][k]).strip()[:200]
            # 2026-08-29 issue 13:50：手动保存矩阵信息后清除"自动预填"标记（此后以手填为准）
            if rec.get("matrix_auto"):
                rec.pop("matrix_auto", None)
        if "queued" in patch:
            rec["queued"] = bool(patch["queued"])
        # 2026-09-05 issue 11:08：人工评注（卡片页醒目展示）
        if "comment" in patch:
            c = str(patch["comment"]).strip()[:500]
            if c:
                rec["comment"] = c
            else:
                rec.pop("comment", None)
        rec["updated"] = _now()
        _save_locked(doc)
        return rec


def filter_cite_suggest(edges):
    """引用建议边过滤：去掉已忽略/已确认的，截 400（merge_into_scan 与 /api/cites 共用）。

    2026-09-29：建议边改为 /api/cites 按需提供（启动提速），过滤逻辑抽此共用。"""
    doc = load()
    ignored = {tuple(e) for e in doc.get("citation_ignored", [])}
    confirmed = {(src, dst) for src, dsts in (doc.get("citation_links") or {}).items()
                 for dst in (dsts or [])}
    return [e for e in (edges or [])
            if (e["src"], e["dst"]) not in ignored
            and (e["src"], e["dst"]) not in confirmed][:400]


def merge_into_scan(scan):
    """把用户元数据合并进 scan_library() 的结果（就地补充 papers 字段）。"""
    doc = load()
    by_file = doc["papers"]
    followed = set(doc.get("followed_authors", []))
    import re as _re
    for topic in scan["topics"]:
        for p in topic["papers"]:
            rec = by_file.get(p["file"], {})
            p["rating"] = rec.get("rating", 0)
            p["priority"] = rec.get("priority", "")
            p["status"] = rec.get("status", "unread")
            p["tags"] = rec.get("tags", [])
            p["matrix"] = rec.get("matrix", {})
            p["matrix_auto"] = bool(rec.get("matrix_auto"))   # 2026-08-29 issue 13:50：自动预填标记
            # 2026-08-28 issue 13:22：文献矩阵 type 手填值覆盖 scanner 自动初判
            mt = (rec.get("matrix") or {}).get("type")
            if mt in VALID_RTYPE:
                p["rtype"] = mt
            elif not p.get("rtype"):
                p["rtype"] = "experiment"
            p["queued"] = bool(rec.get("queued", False))
            p["comment"] = rec.get("comment", "")   # 2026-09-05 issue 11:08：人工评注
            p["has_note"] = note_exists(p["file"])
            if not p.get("is_thesis"):
                # 关注学者徽标：citation 中出现被关注姓氏（词边界匹配）
                p["follow_hits"] = [a for a in sorted(followed)
                                    if _re.search(r"(?:[A-Z]\.\s*){0,3}" + _re.escape(a) + r"\b",
                                                  p.get("citation") or "")]
    scan["quick_notes"] = doc["quick_notes"]
    scan["wishlist"] = doc["wishlist"]
    scan["followed_authors"] = sorted(followed)
    # 引用边：确认边（citation_links）+ 建议边（scanner 的 cite_suggest 减去已忽略）
    confirmed = []
    for src, dsts in (doc.get("citation_links") or {}).items():
        for dst in dsts or []:
            confirmed.append({"src": src, "dst": dst})
    scan["citation_edges"] = confirmed
    # 2026-09-29：cite_suggest 已移出 scan_library（启动提速），建议边走 /api/cites 按需加载
    scan["citation_suggest"] = filter_cite_suggest(scan.pop("cite_suggest", []))
    pool = doc.get("pool", [])
    # 已下载自动判定：池条目 DOI 出现在库内任一论文的引用串中 → downloaded（另有每日任务按 DOI 核销）
    doi_map = _build_doi_map(scan)
    for e in pool:
        if e.get("status") != "downloaded" and e.get("doi"):
            hit = doi_map.get(str(e["doi"]).strip().lower())
            if hit:
                e["status"] = "downloaded"
                if not e.get("file"):   # 2026-10-26：回收站删除时清空的 file，核销命中时补回
                    e["file"] = hit
        # 2026-09-03 issue 13:27/13:24：主题归类 + AI 重要度（每次按规则重算，规则可迭代）
        e["theme"] = _pool_theme(e)
        e["imp"] = _pool_imp(e)
    scan["pool"] = pool
    # 池中（徽标数）= 非已下载 且 非已归档 且 （未评级 或 相关度 3–5）；低相关 1–2 不计入
    # 2026-11-24（0.9.6）：老候选长期不评会堆成 300+ 条，全是"未评级"，池页失去清单意义；
    # 归档（archived）只是从"池中"移出、不删数据，计数口径同步排除。
    scan["pool_pending"] = sum(
        1 for e in pool if e.get("status") != "downloaded" and not e.get("dl_fail")
        and not e.get("archived")
        and (e.get("rele", 0) == 0 or e.get("rele", 0) >= 3))
    scan["pool_archived"] = sum(1 for e in pool if e.get("archived"))
    scan["read_log"] = doc.get("read_log", [])
    scan["queue_count"] = sum(1 for t in scan["topics"] for p in t["papers"] if p["queued"])
    return scan


# ------------------------------------------- 2026-08-27 issue 批次：作者关注 / 引用边 / 知识库目录

def follow_author(name, on=True):
    with _lock:
        doc = load()
        name = str(name).strip()[:60]
        lst = doc.setdefault("followed_authors", [])
        if on and name and name not in lst:
            lst.append(name)
        elif not on and name in lst:
            lst.remove(name)
        _save_locked(doc)


def toggle_citation(src, dst, on=True):
    """确认 / 撤销一条引用边（src 引用了 dst）。"""
    with _lock:
        doc = load()
        links = doc.setdefault("citation_links", {})
        lst = links.setdefault(str(src)[:200], [])
        if on and dst not in lst:
            lst.append(dst)
        elif not on and dst in lst:
            lst.remove(dst)
            if not lst:
                links.pop(src, None)
        # 撤销同时记入忽略（建议列表不再出现）
        ig = doc.setdefault("citation_ignored", [])
        pair = [str(src)[:200], str(dst)[:200]]
        if not on and pair not in ig:
            ig.append(pair)
        _save_locked(doc)


def ignore_citation(src, dst):
    with _lock:
        doc = load()
        ig = doc.setdefault("citation_ignored", [])
        pair = [str(src)[:200], str(dst)[:200]]
        if pair not in ig:
            ig.append(pair)
        _save_locked(doc)


def list_knowledge_dirs():
    """知识库目录（issue ts 17:00）：默认含 VISOPP/docs，用户可增删。"""
    doc = load()
    dirs = list(doc.get("knowledge_dirs") or [])
    default = r"D:\My_app\VISOPP\docs"
    if default not in dirs:
        dirs.insert(0, default)
    return [d for d in dirs if os.path.isdir(d)]


def add_knowledge_dir(path):
    with _lock:
        doc = load()
        p = os.path.normpath(str(path).strip())
        if os.path.isdir(p):
            lst = doc.setdefault("knowledge_dirs", [])
            if p not in lst:
                lst.append(p)
            _save_locked(doc)
            return p
    raise ValueError("目录不存在: " + str(path))


def remove_knowledge_dir(path):
    with _lock:
        doc = load()
        lst = doc.get("knowledge_dirs") or []
        p = os.path.normpath(str(path))
        if p in lst:
            lst.remove(p)
            _save_locked(doc)


def _build_doi_map(scan):
    """从库内论文引用串提取 DOI → 文件名 映射（供文献池已下载自动判定）。
    2026-11-04：并入 refs.json 结构化 DOI（题录底座口径更全更准，
    /api/data 中本函数先于 refs.merge_into_scan 执行，故直接读 refs）。"""
    import re
    m = {}
    try:
        from backend.domain import refs
        for fn, rec in (refs.snapshot().get("files") or {}).items():
            d = str(rec.get("doi") or "").strip().lower()
            if d:
                m.setdefault(d, fn)
    except Exception:
        pass   # refs 不可用时退回引用串正则（优雅降级）
    pat = re.compile(r'(10\.\d{4,9}/[^\s)"\]]+)')
    for t in scan["topics"]:
        for p in t["papers"]:
            for doi in pat.findall(p.get("citation") or ""):
                doi = doi.rstrip(".,;").lower()
                m.setdefault(doi, p["file"])
    return m


# ---------------- 2026-09-03 issue 13:27/13:24：文献池按主题归类 + AI 重要度初判
# 规则顺序即优先级（具体/新建主题在前，通用方法类在后）；匹配范围 topic > 标题 > 备注
POOL_THEME_RULES = [
    ("00_声速测量", ["声速测量", "声速", "sound velocity", "sound speed", "侧向稀疏", "侧卸载", "侧向卸载"]),  # 2026-09-08 issue 11:17：以 Li 2018 PRL 为核心新建，编号前置；"声速"自 05 规则移入
    ("19_HOPG与六方金刚石", ["hopg", "六方金刚石", "lonsdaleite", "纤锌矿金刚石", "石墨-金刚石", "石墨→金刚石", "石墨到金刚石"]),
    ("20_HMX与含能材料", ["hmx", "tatb", "含能材料", "含能晶体", "炸药", "pbx", "高爆炸药", "起爆", "爆轰", "detonation", "awsd", "lx-14", "lx14", "lx-04", "lx04", "energetic material", "explosive", "explosives"]),  # 2026-09-29 issue 18:43：HMX 专集并入主题库（原 HMX论文文献 文件夹），含能材料线；2026-11-24 补 explosive(s)——池里 PBX 论文标题只写 polymer-bonded explosives，不含缩写 pbx
    ("18_模拟实验对照与驱动反推", ["模拟-实验", "模拟对照", "驱动反推", "驱动标定", "反推", "辐射驱动温度", "自相似", "hohlraum", "能量失配", "后shot", "postshot", "点火标度", "ignition scal", "驱动源"]),
    ("17_stopping_power", ["stopping power", "stopping", "阻止本领", "能量沉积"]),
    ("16_辐射流体弹塑性与强度", ["弹塑性", "强度模型", "本构", "屈服强度", "塑性流", "scg", "ptw", "solid 模块", "solid模块", "动载响应", "spall", "层裂"]),
    ("14_二次冲击与再压缩", ["double shock", "二次冲击", "双冲击", "再压缩", "反射冲击", "再冲击", "self-impedance", "self-im", "渡越时间", "追赶稀疏"]),
    ("13_激光烧蚀与能量耦合", ["烧蚀", "ablation", "能量耦合", "激光等离子体", "inverse bremsstrahlung", "ib 吸收", "laser plasma"]),
    ("12_X射线照相与成像诊断", ["x射线照相", "radiograph", "成像诊断", "xrd", "x射线衍射", "照相", "hplase", "xrts", "x射线 thomson", "背光"]),
    ("15_纯数值模拟与复现", ["纯模拟", "纯数值模拟", "radiation hydro", "辐射流体模拟", "multi 一维", "flash 模拟", "flash模拟", "hydra"]),
    ("05_VISAR与SOP诊断", ["visar", "sop", "条纹", "标准具", "测速", "干涉仪", "interferom", "photonic doppler", "pdi", "诊断"]),
    ("09_LiH与空间核电源", ["lih", "lid", "锂氢", "空间核电源"]),
    ("06_H2O与超离子冰", ["h2o", "超离子", "superionic", "冰Ⅶ", "冰vii", "钻石雨", "水-氨", "水氨", "甲烷混合", "冰巨星", "水层", "水的冲击", "水冲击"]),
    ("04_氢氦与金属氢", ["金属氢", "氢氦", "液氘", "deuterium", "hydrogen", "helium", "氦", "氘", "氢"]),
    ("03_碳与金刚石", ["金刚石", "diamond", "无定形碳", "类金刚石", "石墨", "carbon", "碳"]),
    ("08_B4C与硼化物", ["b4c", "硼化", "boron"]),
    ("02_MgO与硅酸盐_行星地幔", ["mgo", "硅酸盐", "镁橄榄石", "橄榄石", "bridgmanite", "perovskite", "brucite", "enstatite", "行星地幔", "下地幔"]),
    ("01_非定常波与冲击波方法", ["非定常", "衰减冲击", "decaying shock", "阻抗匹配", "impedance matching", "hugoniot", "冲击波方法", "冲击波"]),
    ("10_状态方程理论计算", ["物态方程", "状态方程", "eos", "第一性原理", "dft", "pimc", "路径积分", "机器学习势", "随机采样", "理论计算", "自由能"]),
    ("07_实验数据分析与机器学习", ["机器学习", "深度学习", "neural", "dnn", "神经网络", "贝叶斯", "代理模型", "数据分析", "数据驱动"]),
    ("11_破碎弹丸注入与破裂缓解", ["弹丸注入", "破碎弹丸", "破裂缓解"]),
]

# AI 重要度初判依据（可解释启发式，显式 imp 字段优先生效）
_IMP_TOP_JOURNALS = ("nature", "science", "nat. phys", "nat. commun", "phys. rep",
                     "rev. mod. phys", "phys. rev. lett", "prl", "phys. rev. x", "prx")
_IMP_MARKS = ("奠基", "开创", "经典", "首个", "首次", "纪录", "里程碑", "综述", "★")


def _pool_theme(e):
    """文献池条目 → 文献库主题文件夹（一级归类，供池内主题筛选）。"""
    for field in ("topic", "title", "note", "cite"):
        text = str(e.get(field) or "").lower()
        for theme, kws in POOL_THEME_RULES:
            if any(kw.lower() in text for kw in kws):
                return theme
    return ""


def _pool_imp(e):
    """AI 重要度 0–5：顶刊 +2、奠基/首创/综述标记 +1、用户相关度 3/4–5 +1/+2。"""
    text = " ".join(str(e.get(k) or "") for k in ("title", "note", "cite")).lower()
    s = 0
    if any(j in text for j in _IMP_TOP_JOURNALS):
        s += 2
    if any(k in text for k in _IMP_MARKS):
        s += 1
    r = int(e.get("rele", 0) or 0)
    if r >= 4:
        s += 2
    elif r == 3:
        s += 1
    return min(5, s)


# ---------------------------------------------------------------- 笔记

def note_path(filename):
    return os.path.join(NOTES_DIR, _safe_stem(filename) + ".md")


def note_exists(filename):
    return os.path.isfile(note_path(filename))


def read_note(filename):
    p = note_path(filename)
    if not os.path.isfile(p):
        return ""
    try:
        with open(p, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


class NoteChanged(ValueError):
    pass


def save_note(filename, text, base_text=None):
    with _lock:
        os.makedirs(NOTES_DIR, exist_ok=True)
        if base_text is not None and read_note(filename) != base_text:
            raise NoteChanged("这篇笔记已有新内容。请先复制草稿或合并最新笔记，再保存。")
        write_markdown(note_path(filename), text or "")
        return _now()


def append_note(filename, block, href, previous=()):
    with _lock:
        path = Path(note_path(filename))
        text = path.read_text(encoding="utf-8") if path.exists() else ""
        if href not in text:
            save_note(filename, (text.rstrip("\n") + "\n\n" if text else "") + block + "\n")
        else:
            updated = refresh_excerpt(text, block, previous)
            if updated != text:
                save_note(filename, updated)


# ---------------------------------------------------------------- 阅读队列 / 阅读记录

def complete_reading(filename, title="", topic=""):
    """标记读完：移出阅读队列，并写入永久阅读记录 read_log（成就统计用）。
    记录带标题/主题快照，文件日后改名也能显示。
    2026-08-31 issue 16:20：同一文献重复点击不再累积多条记录——已有条目移到最前并刷新时间戳。"""
    with _lock:
        doc = load()
        rec = doc["papers"].get(filename)
        if rec is not None and "queued" in rec:
            rec.pop("queued", None)
            rec["updated"] = _now()
        log = doc.setdefault("read_log", [])
        log[:] = [e for e in log if e.get("file") != filename]   # 去重：先移除同文件旧条目
        log.insert(0, {"file": filename, "title": str(title)[:200],
                       "topic": str(topic)[:60], "ts": _now()})
        del log[2000:]
        _save_locked(doc)
        return log[0]


# ---------------------------------------------------------------- 文献池（检索候选）

def add_pool_entries(entries):
    """登记检索到的候选文献（每日任务调用）：按 id 去重，只新增——
    不改动已有条目的 status/reason/file 等用户反馈字段。返回新增条数。"""
    added = 0
    with _lock:
        doc = load()
        pool = doc.setdefault("pool", [])
        have = {e.get("id") for e in pool}
        for e in entries:
            e = dict(e)
            e["id"] = e.get("id") or _pool_id(e)
            if e["id"] in have or e["id"] == "url:":
                continue
            e.setdefault("status", "pending")
            e.setdefault("rele", 0)
            e.setdefault("reason", "")
            e.setdefault("file", "")
            pool.append(e)
            have.add(e["id"])
            added += 1
        if added:
            _save_locked(doc)
        return added


def set_pool_titles(pairs):
    """批量回填池条目标题（2026-11-30 中文标题）：pairs = {id: {"title"/"title_cn": 值}}。

    只动标题字段，不碰 rele / status / file / comment；一次读写落盘。
    返回真正改动的条数。"""
    n = 0
    with _lock:
        doc = load()
        for e in doc.get("pool", []):
            patch = pairs.get(e.get("id"))
            if not patch:
                continue
            changed = False
            for key in ("title", "title_cn"):
                if key not in patch:
                    continue
                val = str(patch.get(key) or "").strip()[:300 if key == "title" else 200]
                if str(e.get(key) or "") != val:
                    e[key] = val
                    changed = True
            if changed:
                e["updated"] = _now()
                n += 1
        if n:
            _save_locked(doc)
    return n


def update_pool_entry(pid, patch):
    """用户反馈：relevance（相关度 1–5）；status 仅内部核销用。
    2026-08-28 issue 12:54：flag_doi=true 标记"DOI/链接错误待核查"，次日每日任务核实修正。"""
    with _lock:
        doc = load()
        for e in doc.get("pool", []):
            if e.get("id") == pid:
                if "flag_doi" in patch:
                    if patch["flag_doi"]:
                        e["flag_doi"] = True
                        e["flag_note"] = str(patch.get("flag_note") or "")[:300]
                    else:
                        e.pop("flag_doi", None)
                        e.pop("flag_note", None)
                    e["updated"] = _now()
                # 2026-08-30 issue 12:31：dl_fail=true 标记"尝试下载但下载不了"→ 归档页签（可撤销）
                if "dl_fail" in patch:
                    if patch["dl_fail"]:
                        e["dl_fail"] = True
                        e["dl_note"] = str(patch.get("dl_note") or "")[:300]
                    else:
                        e.pop("dl_fail", None)
                        e.pop("dl_note", None)
                    e["updated"] = _now()
                # 2026-11-24（0.9.6）：归档标记——从「池中」移出但不删数据，可四时撤销
                if "archived" in patch:
                    if patch["archived"]:
                        e["archived"] = True
                        e["archived_ts"] = _now()
                        e["archived_by"] = str(patch.get("archived_by") or "manual")[:40]
                    else:
                        e.pop("archived", None)
                        e.pop("archived_ts", None)
                        e.pop("archived_by", None)
                    e["updated"] = _now()
                if "relevance" in patch:
                    try:
                        e["rele"] = max(0, min(5, int(patch["relevance"] or 0)))
                    except (TypeError, ValueError):
                        pass
                if patch.get("status") in POOL_STATUS:
                    e["status"] = patch["status"]
                if "reason" in patch:
                    e["reason"] = str(patch["reason"])[:500]
                if "file" in patch:
                    e["file"] = str(patch["file"])[:300]
                # 2026-09-05 issue 11:08：池条目人工评注（卡片醒目展示）
                if "comment" in patch:
                    c = str(patch["comment"]).strip()[:500]
                    if c:
                        e["comment"] = c
                    else:
                        e.pop("comment", None)
                e["updated"] = _now()
                _save_locked(doc)
                return e
        raise ValueError("pool 条目不存在: " + str(pid))


def purge_low_relevance():
    """清空低相关条目（相关度 1–2，用户明确不会再下载）。返回删除条数。"""
    with _lock:
        doc = load()
        before = len(doc.get("pool", []))
        doc["pool"] = [e for e in doc.get("pool", []) if not (0 < e.get("rele", 0) < 3)]
        removed = before - len(doc["pool"])
        if removed:
            _save_locked(doc)
        return removed


# ------------------------------------------------ 2026-11-24（0.9.6）：老候选归档
# 问题：池里 394 条有 324 条是 ★0，其中都是几个月前检索进来从没评过分的。
# 「池中」页签变成 300+ 条历史堆积，新候选被压在最底下，清单意义消失。
# 归档只打标记（archived），数据全留，支持一键撤销——和 purge_low 的硬删除区分开。

POOL_ARCHIVE_DAYS = 90


_POOL_DT_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                    "%Y/%m/%d %H:%M", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S")


def _parse_pool_dt(v):
    """池日期串 → datetime；几种常见写法都认，解析不了给 None（调用方按「很老」处理）。"""
    s = str(v or "").strip()
    if not s:
        return None
    for fmt in _POOL_DT_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def get_pool_entry(pid):
    """按池 id 取单条（返回副本，调用方改它不会写回）。"""
    with _lock:
        for e in load().get("pool", []):
            if e.get("id") == pid:
                return dict(e)
    return None


def archive_stale(days=POOL_ARCHIVE_DAYS):
    """归档长期未评分的候选：rele=0 且 added/updated 早于 days 天。

    不动：已评分（rele>0）、已下载（status=downloaded）、已标下载失败（dl_fail）、已归档。
    added 与 updated 都缺失的（旧版早期写入，没有日期）按过期处理——它们确实老，
    留着只会把新候选压到列表底部。
    """
    days = max(0, int(days or 0))
    cutoff = datetime.now() - timedelta(days=days)
    n = 0
    with _lock:
        doc = load()
        for e in doc.get("pool", []):
            if e.get("archived") or e.get("status") == "downloaded" or e.get("dl_fail"):
                continue
            if int(e.get("rele") or 0) > 0:
                continue
            dt = _parse_pool_dt(e.get("added")) or _parse_pool_dt(e.get("updated"))
            if dt is not None and dt >= cutoff:
                continue
            e["archived"] = True
            e["archived_ts"] = _now()
            e["archived_by"] = "stale:%dd" % days
            n += 1
        if n:
            _save_locked(doc)
    return {"archived": n, "days": days, "cutoff": cutoff.strftime("%Y-%m-%d")}


def unarchive_all():
    """撤销全部归档（一键反悔）。返回撤销条数。"""
    n = 0
    with _lock:
        doc = load()
        for e in doc.get("pool", []):
            if e.pop("archived", None):
                e.pop("archived_ts", None)
                e.pop("archived_by", None)
                n += 1
        if n:
            _save_locked(doc)
    return {"unarchived": n}


# ---------------------------------------------------------------- 速记 / 想读

QUICK_KINDS = ("note", "search", "issue", "question")
# 普通速记 note / 检索需求 search（驱动每日文献检索）/ 问题反馈 issue（驱动维护会话修复）


def add_quick_note(text, kind="note"):
    with _lock:
        doc = load()
        k = kind if kind in QUICK_KINDS else "note"
        rec = {"ts": _now(), "text": str(text)[:2000], "kind": k}
        if k == "issue":
            rec["status"] = "open"   # open → resolved（由每日任务/维护会话标记）
        doc["quick_notes"].insert(0, rec)
        doc["quick_notes"] = doc["quick_notes"][:500]
        _save_locked(doc)


def resolve_quick_note(ts, resolution=""):
    """把一条问题反馈标记为已解决（每日任务/维护会话修复后调用）。"""
    with _lock:
        doc = load()
        for q in doc["quick_notes"]:
            if q["ts"] == ts:
                q["status"] = "resolved"
                q["resolved_ts"] = _now()
                q["resolution"] = str(resolution)[:500]
        _save_locked(doc)


def answer_quick_note(ts, answer=""):
    """2026-09-05 issue 11:12：问题面板——给 kind:question 速记写入
    基于文献的答案（含出处）；由每日任务/维护会话调用。不改问题原文。
    2026-09-08 issue 10:26：ts 亦可在 follow_ups 内匹配（追问作答）。"""
    with _lock:
        doc = load()
        for q in doc["quick_notes"]:
            if q.get("kind") != "question":
                continue
            if q["ts"] == ts:
                q["answer"] = str(answer)[:4000]
                q["answer_ts"] = _now()
            for fu in q.get("follow_ups") or []:
                if fu.get("ts") == ts:
                    fu["answer"] = str(answer)[:4000]
                    fu["answer_ts"] = _now()
        _save_locked(doc)


def add_follow_up(ts, text=""):
    """2026-09-08 issue 10:26：问题面板——对指定问题追加追问。
    在该 kind:question 速记的 follow_ups 数组追加 {ts, text, answer, answer_ts}，
    追问的回答由每日任务基于文献库补写（同主问流程）。返回是否成功。"""
    text = str(text).strip()
    if not text:
        return False
    with _lock:
        doc = load()
        for q in doc["quick_notes"]:
            if q.get("kind") == "question" and q["ts"] == ts:
                q.setdefault("follow_ups", []).append({
                    "ts": _now(), "text": text[:500], "answer": "", "answer_ts": "",
                })
                _save_locked(doc)
                return True
        return False


def remove_quick_note(ts):
    with _lock:
        doc = load()
        doc["quick_notes"] = [q for q in doc["quick_notes"] if q["ts"] != ts]
        _save_locked(doc)


def archive_resolved_issues(min_age_days=7):
    """把已解决且超过 min_age_days 的问题反馈移入 issue_archive（issue ts 22:54/23:08 归档清理）。
    只归档带有 resolution 回复说明的条目（23:08 要求：归档前必须有给用户看的回复）；
    速记浮层不再显示，全文保留在 userdata.json 供追溯。返回归档条数。"""
    from datetime import datetime, timedelta
    with _lock:
        doc = load()
        cutoff = (datetime.now() - timedelta(days=min_age_days)).strftime("%Y-%m-%d %H:%M")
        keep, moved = [], []
        for q in doc["quick_notes"]:
            if (q.get("kind") == "issue" and q.get("status") == "resolved"
                    and (q.get("resolved_ts") or "") < cutoff
                    and (q.get("resolution") or "").strip()):
                moved.append(q)
            else:
                keep.append(q)
        if moved:
            doc["quick_notes"] = keep
            arc = doc.setdefault("issue_archive", [])
            arc[0:0] = moved  # 新归档放前面
            _save_locked(doc)
        return len(moved)


def add_wishlist(text):
    with _lock:
        doc = load()
        doc["wishlist"].insert(0, {"ts": _now(), "text": str(text)[:500]})
        doc["wishlist"] = doc["wishlist"][:300]
        _save_locked(doc)


def remove_wishlist(ts):
    with _lock:
        doc = load()
        doc["wishlist"] = [w for w in doc["wishlist"] if w["ts"] != ts]
        _save_locked(doc)


# ------------------------------------------- 2026-10-27：手动待办（待办页重制）
# 结构：{id, text, note, done, done_at, cat(daily|research|meeting), urgency(0普通/1急/2紧急),
#        due(YYYY-MM-DD|空), link(库内相对路径|空), color(#rrggbb|空=自动),
#        minutes(会议纪要|空), created, updated}
# 2026-11-01：cat 增 meeting 会议子类（写会后总结）；color 圆圈手动填色。

TASK_CATS = ("daily", "research", "meeting")
_DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_COLOR_RX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _task_id():
    import random
    return "t" + datetime.now().strftime("%Y%m%d%H%M%S") + f"{random.randint(10, 99)}"


def task_add(text, cat="daily", urgency=0, due="", note="", color="", minutes=""):
    with _lock:
        doc = load()
        t = {
            "id": _task_id(), "text": str(text).strip()[:500],
            "note": str(note or "").strip()[:1000],
            "done": False, "done_at": "",
            "cat": cat if cat in TASK_CATS else "daily",
            "urgency": max(0, min(2, int(urgency or 0))),
            "due": due if _DATE_RX.match(str(due or "")) else "",
            "link": "",
            "color": color if _COLOR_RX.match(str(color or "")) else "",
            "minutes": str(minutes or "").strip()[:8000],
            "created": _now(), "updated": _now(),
        }
        doc.setdefault("tasks", []).insert(0, t)
        _save_locked(doc)
        return t


def task_update(tid, patch):
    """白名单字段更新：text/note/cat/urgency/due/link/color/minutes。"""
    with _lock:
        doc = load()
        for t in doc.get("tasks", []):
            if t.get("id") != tid:
                continue
            if "text" in patch:
                v = str(patch["text"] or "").strip()[:500]
                if v:
                    t["text"] = v
            if "note" in patch:
                t["note"] = str(patch["note"] or "").strip()[:1000]
            if "cat" in patch and patch["cat"] in TASK_CATS:
                t["cat"] = patch["cat"]
            if "color" in patch:
                t["color"] = patch["color"] if _COLOR_RX.match(str(patch["color"] or "")) else ""
            if "minutes" in patch:
                t["minutes"] = str(patch["minutes"] or "").strip()[:8000]
            if "urgency" in patch:
                t["urgency"] = max(0, min(2, int(patch["urgency"] or 0)))
            if "due" in patch:
                t["due"] = patch["due"] if _DATE_RX.match(str(patch["due"] or "")) else ""
            if "link" in patch:
                # 结果链接：库内相对路径（防 .. 越界）或本机绝对路径（盘符/UNC，
                # 2026-10-27 用户需求：可链到文献库之外的文件/文件夹）。统一正斜杠存储。
                v = str(patch["link"] or "").strip().replace("\\", "/")
                if re.match(r"^[A-Za-z]:/", v) or v.startswith("//"):
                    t["link"] = v
                elif v and ".." not in v and not v.startswith("/"):
                    t["link"] = v
                else:
                    t["link"] = ""
            t["updated"] = _now()
            _save_locked(doc)
            return t
    raise ValueError("待办不存在: " + str(tid))


def task_toggle(tid):
    with _lock:
        doc = load()
        for t in doc.get("tasks", []):
            if t.get("id") == tid:
                t["done"] = not t.get("done", False)
                t["done_at"] = _now() if t["done"] else ""
                t["updated"] = _now()
                _save_locked(doc)
                return t
    raise ValueError("待办不存在: " + str(tid))


def task_remove(tid):
    with _lock:
        doc = load()
        before = len(doc.get("tasks", []))
        doc["tasks"] = [t for t in doc.get("tasks", []) if t.get("id") != tid]
        if len(doc["tasks"]) != before:
            _save_locked(doc)
            return True
    return False


# ------------------------------------------- 2026-10-27：外观设置（后端持久化）
# WebView2 在本机不保留 user data folder，localStorage 跨启动丢失——
# 外观设置（明暗/色调/卡片视图）存 userdata.json，前端启动时同步。

UI_THEMES = ("", "light", "dark")       # "" = 跟随系统
UI_PALETTES = ("blue", "warm", "green", "violet", "rose")
UI_VIEWS = ("cards", "compact", "table")


def get_ui():
    with _lock:
        ui = dict(load().get("ui") or {})
    ui["theme"] = ui.get("theme") if ui.get("theme") in UI_THEMES else ""
    ui["palette"] = ui.get("palette") if ui.get("palette") in UI_PALETTES else ""
    ui["cardView"] = ui.get("cardView") if ui.get("cardView") in UI_VIEWS else ""
    return {k: v for k, v in ui.items() if v != ""}


def set_ui(patch):
    """白名单更新：theme(""|light|dark)/palette/cardView。空值=清除该键。"""
    with _lock:
        doc = load()
        ui = doc.setdefault("ui", {})
        if "theme" in patch:
            t = str(patch["theme"] or "")
            if t in UI_THEMES:
                if t:
                    ui["theme"] = t
                else:
                    ui.pop("theme", None)
        if "palette" in patch:
            p = str(patch["palette"] or "")
            if not p or p in UI_PALETTES:
                if p:
                    ui["palette"] = p
                else:
                    ui.pop("palette", None)
        if "cardView" in patch:
            v = str(patch["cardView"] or "")
            if not v or v in UI_VIEWS:
                if v:
                    ui["cardView"] = v
                else:
                    ui.pop("cardView", None)
        if "jlCollapsed" in patch:   # 探索笔记列表折叠（2026-10-27）："1"=折叠
            v = str(patch["jlCollapsed"] or "")
            if not v or v == "1":
                if v:
                    ui["jlCollapsed"] = "1"
                else:
                    ui.pop("jlCollapsed", None)
        if "journalMode" in patch:   # 探索笔记页模式（2026-11-02）："classic"=经典 md，""=ResearchNotebook
            v = str(patch["journalMode"] or "")
            if not v or v == "classic":
                if v:
                    ui["journalMode"] = "classic"
                else:
                    ui.pop("journalMode", None)
        _save_locked(doc)
        return get_ui()


if __name__ == "__main__":
    d = load()
    print("papers:", len(d["papers"]), "| quick:", len(d["quick_notes"]),
          "| wishlist:", len(d["wishlist"]))
    print("userdata:", USERDATA)
