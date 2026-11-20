# -*- coding: utf-8 -*-
# [P1-2026-10-26] 自老版根目录移植入 backend.domain：路径常量改 config；逻辑零改动
"""journal.py — 探索笔记（研究过程记录，2026-09-29 设计定稿，见 探索笔记_设计文档.md）。

设计要点：
- 一个研究主题一个 md 文件，存于 研究文献库\\探索笔记\\；文件为唯一真源，
  AI 会话可直接追加/编辑文件，浏览器与本模块只做读写同一批文件；
- 条目头：## YYYY-MM-DD HH:MM · 标题 〔AI〕（AI 写入带角标，人工编辑不带）；
- 文件内按时间正序追加（新条目在末尾），页面渲染默认最新在上；
- 图片按地址索引（绝对路径正斜杠优先），不拷贝文件；
- 条目只追加不改动（改写旧条目是人工编辑的权力）。
"""
from backend import config
from backend.domain.note_files import refresh_excerpt, write_markdown
import os
import re
import base64
import shutil
import threading
from datetime import datetime
from pathlib import Path

APP_DIR = str(config.app_root())
LIB_ROOT = str(config.library_root()) + os.sep
JOURNAL_DIR = os.path.join(LIB_ROOT, "探索笔记")
ATTACH_DIR = os.path.join(JOURNAL_DIR, "附件")     # 截图落盘（第二批）
TRASH_DIR = os.path.join(JOURNAL_DIR, "回收站")    # 页面删除先进回收站（第二批）

_lock = threading.RLock()   # append 与后续 save 接口串行，避免并发写坏文件

# 条目头：## 2026-09-29 14:30 · 标题 〔AI〕（时间可省略；· 两侧空格宽松）
ENTRY_RE = re.compile(r"^## (\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}))?\s*·\s*(.*)$")
AI_MARK = "〔AI〕"

IMG_EXTS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".svg": "image/svg+xml", ".webp": "image/webp",
            ".bmp": "image/bmp"}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _safe_stem(name):
    """主题名 → 安全文件名主干（不含扩展名，剔除路径分隔与 Windows 非法字符）。"""
    return re.sub(r'[\\/:*?"<>|]', "_", str(name)).strip()


def _confined(fn):
    """md 文件名 → 归一化并校验后的完整路径；必须位于 探索笔记/ 目录直下。

    校验（同 app.py._safe_realpath 惯用法）：basename 归一去路径分隔 → realpath
    必须等于 探索笔记/<fn>，杜绝任何 ../ 或嵌套路径穿越；不合法返回 None。
    """
    fn = os.path.basename(str(fn))
    if not fn.endswith(".md") or fn == ".md":
        return None
    root = os.path.realpath(JOURNAL_DIR)
    full = os.path.realpath(os.path.join(root, fn))
    if full != os.path.join(root, fn):
        return None
    return full


def _read(fp):
    try:
        return Path(fp).read_text(encoding="utf-8")
    except OSError:
        return ""


def _write(fp, text):
    write_markdown(fp, text)


def topic_file(topic):
    """主题名 → md 文件名（不含路径）。"""
    return _safe_stem(topic) + ".md"


def topic_path(fn):
    """md 文件名 → 探索笔记/ 内完整路径（经 _confined 白名单校验）。"""
    return _confined(fn)


def parse(text):
    """md 文本 → {title, desc, entries:[{date, time, title, ai, body}]}，body 为原始 markdown。"""
    title, desc, entries, cur = "", "", [], None
    for line in str(text).splitlines():
        m = ENTRY_RE.match(line)
        if m:
            if cur:
                entries.append(cur)
            head = (m.group(3) or "").strip()
            cur = {"date": m.group(1), "time": m.group(2) or "",
                   "title": head.replace(AI_MARK, "").strip(), "ai": AI_MARK in head,
                   "body": []}
            continue
        if cur:
            cur["body"].append(line)
        elif not title and line.startswith("# "):
            title = line[2:].strip()
        elif title and line.startswith("> ") and cur is None:
            desc += line[2:].strip() + " "   # 首个条目前的话题说明块
    if cur:
        entries.append(cur)
    for e in entries:
        e["body"] = "\n".join(e["body"]).strip()
    return {"title": title, "desc": desc.strip(), "entries": entries}


def list_topics():
    """主题列表（最近更新在前）：[{file, title, desc, n_entries, last_date, mtime, tags}]。
    tags：正文 #标签 与「标签：」行聚合（2026-11-02 参考 ResearchNotebook 标签体系）。"""
    out = []
    if not os.path.isdir(JOURNAL_DIR):
        return out
    for fn in sorted(os.listdir(JOURNAL_DIR)):
        fp = os.path.join(JOURNAL_DIR, fn)
        if not fn.endswith(".md") or not os.path.isfile(fp):
            continue
        text = _read(fp)
        d = parse(text)
        ents = d["entries"]
        out.append({
            "file": fn,
            "title": d["title"] or fn[:-3],
            "desc": d["desc"],
            "n_entries": len(ents),
            "last_date": ents[-1]["date"] if ents else "",
            "mtime": datetime.fromtimestamp(os.path.getmtime(fp)).strftime("%Y-%m-%d %H:%M"),
            "tags": extract_tags(text),
            "_ts": os.path.getmtime(fp),
        })
    out.sort(key=lambda x: -x["_ts"])
    for o in out:
        o.pop("_ts")
    return out


_TAG_INLINE_RE = re.compile(r"(?<![\w/])[#＃](?!/)([^\s#＃，,；;、。：:\[\](){}]{1,24})")
_TAG_LINE_RE = re.compile(r"^[-*>]?\s*标签[：:]\s*(.+)$", re.M)


def _tag_ok(t):
    """标签合法性：拒纯数字（#1 编号）、十六进制色值（#FF0000）——校验报告 C 节。"""
    if not t or t.isdigit():
        return False
    if re.fullmatch(r"[0-9a-fA-F]{3,8}", t):   # 形如色值
        return False
    return True


def extract_tags(text, cap=12):
    """标签提取：`- 标签：a、b` 头部行（科研记录 front 惯例）+ `#标签` 行内
    （前置不得是字词字符或 /——排除 URL 锚点 url#section）。"""
    tags, seen = [], set()
    m = _TAG_LINE_RE.search(str(text or ""))
    if m:
        for t in re.split(r"[、,，;；\s]+", m.group(1).strip())[:cap]:
            t = t.strip().strip("#＃")
            if _tag_ok(t) and t not in seen:
                seen.add(t); tags.append(t)
    for m in _TAG_INLINE_RE.finditer(str(text or "")):
        t = m.group(1).strip()
        if _tag_ok(t) and t not in seen:
            seen.add(t); tags.append(t)
        if len(tags) >= cap:
            break
    return tags


def timeline(limit=80):
    """跨主题时间线（2026-11-02 参考 ResearchNotebook 日志流）：全部条目按
    日期+时间倒序展平，供「最近在忙什么」快速回溯。"""
    out = []
    for t in list_topics():
        text = read_topic(t["file"])
        if not text:
            continue
        for e in parse(text)["entries"]:
            out.append({
                "file": t["file"], "topic": t["title"],
                "date": e["date"], "time": e["time"], "title": e["title"], "ai": e["ai"],
                "snippet": " ".join(e["body"].split())[:120],
            })
    out.sort(key=lambda x: (x["date"] or "", x["time"] or ""), reverse=True)
    return out[:limit]


def read_topic(fn):
    """读主题原文；不存在返回 None（fn 经 _confined 白名单校验）。"""
    fp = _confined(fn)
    if not fp or not os.path.isfile(fp):
        return None
    return _read(fp)


def append_entry(topic, title, body, source="ai", fn=None, unique_link=None, earlier=()):
    """追加条目到主题文件末尾；主题不存在则新建（首行 # 主题名）。

    返回条目时间戳字符串。source="ai" 时条目头带 〔AI〕 角标。
    fn（md 文件名）优先于 topic：页面「记一条」等已知文件场景按文件追加，不再按主题名猜文件。
    """
    title = str(title or "").strip().replace("\n", " ")
    body = str(body or "").strip()
    if not title:
        raise ValueError("缺少条目标题")
    if not body:
        raise ValueError("缺少条目正文")
    ts = _now()
    head = f"## {ts} · {title}" + (" " + AI_MARK if source == "ai" else "")
    stem = _safe_stem(topic)
    with _lock:
        os.makedirs(JOURNAL_DIR, exist_ok=True)
        if fn:
            fp = _confined(fn)          # 白名单校验：探索笔记/ 直下 .md
            if not fp or not os.path.isfile(fp):
                raise ValueError("指定主题文件不存在")
        else:
            if not stem:
                raise ValueError("缺少主题名")
            fp = _confined(stem + ".md")
            if not fp:
                raise ValueError("非法主题名")
        text = Path(fp).read_text(encoding="utf-8") if os.path.isfile(fp) else ""
        if unique_link and unique_link in text:
            updated = refresh_excerpt(text, body, earlier)
            if updated != text:
                _write(fp, updated)
            return ts
        block = head + "\n" + body + "\n"
        if not text:
            text = f"# {str(topic).strip()}\n\n" + block
        else:
            text = text.rstrip("\n") + "\n\n" + block   # 条目间空行分隔
        _write(fp, text)
    return ts


def create_topic(topic, blank=False):
    """新建空主题文件（幂等：已存在则不动）。blank=True 时写空文件（免标题新建）。"""
    stem = _safe_stem(topic)
    if not stem:
        raise ValueError("缺少主题名")
    with _lock:
        os.makedirs(JOURNAL_DIR, exist_ok=True)
        fp = _confined(stem + ".md")          # 白名单校验：探索笔记/ 直下 .md
        if not fp:
            raise ValueError("非法主题名")
        if not os.path.isfile(fp):
            _write(fp, "" if blank else f"# {str(topic).strip()}\n")
    return stem + ".md"


def search(q, limit=60):
    """跨主题全文搜索（不区分大小写），按条目返回命中摘要。"""
    q = str(q or "").strip().lower()
    if not q:
        return []
    out = []
    for t in list_topics():
        text = read_topic(t["file"])
        if not text:
            continue
        for e in parse(text)["entries"]:
            hay = (e["title"] + "\n" + e["body"]).lower()
            i = hay.find(q)
            if i < 0:
                continue
            flat = e["title"] + " — " + " ".join(e["body"].split())
            lo = max(0, i - 40)
            out.append({
                "file": t["file"], "topic": t["title"], "date": e["date"],
                "time": e["time"], "title": e["title"], "ai": e["ai"],
                "snippet": ("…" if lo else "") + flat[lo:i + len(q) + 40] + "…",
            })
            if len(out) >= limit:
                return out
    return out


def image_info(path):
    """/jimg/ 专用：任意本地图片路径 → (完整路径, MIME)。

    任意盘符目录是 2026-09-29 用户确认的设计决策 #3（分析图按址索引、不搬家）。
    部署前提：服务仅监听 127.0.0.1、单机单用户、只读。在此基础上仍设三道闸：
    1) 拒绝 .. 穿越段与 UNC 网络路径（\\\\server），仅接受本机盘符绝对路径或库内相对路径；
    2) 仅放行图片扩展名白名单；3) 必须是已存在的常规文件。
    不合规则返回 (None, mime)，由路由层按 403/404 处理。
    """
    raw = str(path or "").strip()
    if not raw:
        return None, None
    if ".." in raw.replace("/", "\\").split("\\"):        # 闸 1：显式拒绝穿越段
        return None, None
    raw = raw.replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", raw):      # 绝对路径：本机任意盘符目录
        full = os.path.normpath(raw)
    elif raw.startswith("//") or raw.startswith("/"):
        return None, None                  # UNC / 网站式根路径不接受
    else:                                  # 相对路径：先试 探索笔记/（粘贴截图
        cand = os.path.normpath(os.path.join(JOURNAL_DIR, raw))   # 惯例=附件/…），
        full = cand if os.path.isfile(cand) else os.path.normpath(os.path.join(LIB_ROOT, raw))
        # 再按库根解析（历史兼容；2026-11-02 截图 404 修复）
    mime = IMG_EXTS.get(os.path.splitext(full)[1].lower())   # 闸 2：图片白名单
    if not mime or not os.path.isfile(full):                 # 闸 3：必须存在
        return None, mime
    return full, mime


# ------------------------------------------------ 第二批（2026-09-29 设计 §10）

def topic_mtime(fn):
    """主题文件的 mtime 时间戳（秒，浮点）；供编辑器乐观锁与冲突检测。"""
    fp = _confined(fn)
    if not fp or not os.path.isfile(fp):
        return None
    return os.path.getmtime(fp)


def topic_snapshot(fn):
    with _lock:
        return {"name": fn, "text": read_topic(fn), "mtime": topic_mtime(fn)}


BAK_DIR = os.path.join(JOURNAL_DIR, ".备份")   # 覆盖写前自动快照（2026-11-02）


def _backup(fp):
    """全文覆盖前的自动快照：每文件保留最近 3 份（探索笔记/.备份/）。
    背景是本轮校验中一次 force 覆盖真实笔记的事故——save 语义上允许整体
    覆盖任意现有笔记，必须有兜底。"""
    try:
        if not os.path.isfile(fp):
            return
        os.makedirs(BAK_DIR, exist_ok=True)
        base = os.path.basename(fp)
        shutil.copy2(fp, os.path.join(BAK_DIR, "%s.%d.bak" % (base, int(os.path.getmtime(fp) * 1000))))
        baks = sorted(b for b in os.listdir(BAK_DIR) if b.startswith(base + "."))
        for old in baks[:-3]:
            try:
                os.remove(os.path.join(BAK_DIR, old))
            except OSError:
                pass
    except Exception:
        pass   # 备份失败不阻塞保存


def save_topic(fn, text, base_mtime=None, force=False):
    """全文写回（人工分屏编辑，自动保存）。

    base_mtime 为编辑器载入时的 mtime：与当前文件不符（期间被 AI/外部改过）
    且未 force → 返回冲突 dict（附当前原文与 mtime），由前端选择加载新版或覆盖。
    覆盖写前自动快照到 .备份/（每文件 3 份）。
    """
    fp = _confined(fn)
    if not fp or not os.path.isfile(fp):
        raise ValueError("主题不存在")
    text = str(text or "").replace("\r\n", "\n")
    with _lock:
        if base_mtime is not None and not force:
            try:
                base = float(base_mtime)
            except (TypeError, ValueError):
                base = None
            if base is not None and os.path.getmtime(fp) != base:
                return {"ok": False, "conflict": True,
                        "mtime": os.path.getmtime(fp), "text": _read(fp)}
        _backup(fp)
        _write(fp, text)
        return {"ok": True, "mtime": os.path.getmtime(fp)}


def rename_title(fn, new_title):
    """改主题显示名：只改首行 # 标题，不动文件名（附件目录也不受影响）。"""
    fp = _confined(fn)
    if not fp or not os.path.isfile(fp):
        raise ValueError("主题不存在")
    title = str(new_title or "").strip().replace("\n", " ")
    if not title or title.startswith("#"):
        raise ValueError("标题不能为空")
    lines = _read(fp).splitlines()
    if lines and lines[0].startswith("# "):
        lines[0] = "# " + title
        text = "\n".join(lines).rstrip("\n") + "\n"
    else:
        text = "# " + title + "\n\n" + "\n".join(lines).rstrip("\n") + "\n"
    with _lock:
        _write(fp, text)
    return {"ok": True}


def rename_file(fn, new_title):
    """改文件名（2026-11-02 免标题新建配套）：未命名笔记首存后按 H1 落名。

    附件目录随迁（附件/<旧主干>/ → 附件/<新主干>/），且同步改写正文中
    附件/<旧主干>/ 引用 → 附件/<新主干>/（校验报告：引用含主干名，不改写
    则改名后图片全 404）。新名撞车时自动加序号。返回 {ok, file}。
    """
    fp = _confined(fn)
    if not fp or not os.path.isfile(fp):
        raise ValueError("主题不存在")
    stem_new = _safe_stem(new_title)
    if not stem_new or not stem_new.strip("."):
        raise ValueError("新文件名非法")
    base = os.path.basename(fp)
    if base == stem_new + ".md":
        return {"ok": True, "file": base}   # 已是目标名
    stem_old = os.path.splitext(base)[0]
    with _lock:   # 撞名探测+替换全部锁内（校验报告：锁外 TOCTOU 隐患）
        cand = stem_new + ".md"
        dst = _confined(cand)
        if not dst:
            raise ValueError("新文件名非法")
        k = 1
        while os.path.exists(dst):
            cand = "%s-%d.md" % (stem_new, k)
            dst = _confined(cand)
            k += 1
        stem_final = os.path.splitext(cand)[0]
        att_old = os.path.join(ATTACH_DIR, stem_old)
        att_new = os.path.join(ATTACH_DIR, stem_final)
        moved_att = False
        if os.path.isdir(att_old):
            j = 1
            while os.path.exists(att_new):
                att_new = os.path.join(ATTACH_DIR, "%s-%d" % (stem_final, j))
                j += 1
            shutil.move(att_old, att_new)
            moved_att = True
        # 正文引用改写：附件/<旧主干>/ → 附件/<新主干>/（移动了才需要）
        if moved_att:
            text = _read(fp)
            text = text.replace("附件/" + stem_old + "/", "附件/" + os.path.basename(att_new) + "/")
            _write(fp, text)
        os.replace(fp, dst)
    return {"ok": True, "file": cand}



def delete_topic(fn):
    """删除主题：md 移入 探索笔记/回收站/<今日>/，附件目录随迁（文件系统层面移动，可找回）。"""
    fp = _confined(fn)
    if not fp or not os.path.isfile(fp):
        raise ValueError("主题不存在")
    base = os.path.basename(fp)
    stem = os.path.splitext(base)[0]
    tdir = os.path.join(TRASH_DIR, datetime.now().strftime("%Y-%m-%d"))
    os.makedirs(tdir, exist_ok=True)
    dst = os.path.join(tdir, base)
    k = 1
    while os.path.exists(dst):
        dst = os.path.join(tdir, f"{stem}-{k}.md")
        k += 1
    with _lock:
        os.replace(fp, dst)                       # 同卷原子移动
        att = os.path.join(ATTACH_DIR, stem)
        if os.path.isdir(att):
            adst = os.path.join(tdir, stem + "_附件")
            j = 1
            while os.path.exists(adst):
                adst = os.path.join(tdir, f"{stem}_附件-{j}")
                j += 1
            shutil.move(att, adst)
    return {"ok": True, "moved": os.path.relpath(dst, LIB_ROOT).replace("\\", "/")}


# 粘贴截图 dataURL 白名单：仅 PNG/JPEG/WebP（截图工具产物），上限 12MB
_PASTE_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp);base64,(.+)$", re.S)


def save_paste_image(fn, data_url):
    """粘贴截图落盘：探索笔记/附件/<主题主干>/YYYYMMDD-HHMMSS.<ext>，返回相对路径（正斜杠）。

    截图本无文件，落盘不违背「分析图不搬家」；相对路径按笔记目录解析，跨机随库 zip 正常。
    """
    m = _PASTE_RE.match(str(data_url or "").strip())
    if not m:
        raise ValueError("仅支持粘贴 PNG/JPEG/WebP 截图")
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except (ValueError, base64.binascii.Error):
        raise ValueError("截图数据解码失败")
    if len(raw) > 12 * 1024 * 1024:
        raise ValueError("截图超过 12MB 上限")
    stem = _safe_stem(os.path.splitext(os.path.basename(str(fn or "")))[0])
    if not stem:
        raise ValueError("缺少主题名")
    adir = os.path.join(ATTACH_DIR, stem)
    ext = "jpg" if m.group(1) in ("jpeg", "jpg") else m.group(1)
    with _lock:
        os.makedirs(adir, exist_ok=True)
        t = datetime.now().strftime("%Y%m%d-%H%M%S")
        fp = os.path.join(adir, f"{t}.{ext}")
        k = 1
        while os.path.exists(fp):
            fp = os.path.join(adir, f"{t}-{k}.{ext}")
            k += 1
        Path(fp).write_bytes(raw)
    rel = os.path.relpath(fp, JOURNAL_DIR).replace("\\", "/")
    return {"ok": True, "path": rel}
