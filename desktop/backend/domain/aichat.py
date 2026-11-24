"""backend/domain/aichat.py — AI 对话式文献库助手（简化版 zcode，2026-11-10）。

用户自然语言指挥，LLM 通过 JSON 协议决定调用哪个工具：读类直接执行；写类在
「逐条确认」模式下挂起等用户允许/拒绝，「完全访问」模式下直接执行（护栏不变）。
结果回填继续循环，直到 LLM 给出最终回复。

- 回合在 daemon 线程执行（仿 refs.start_enrich 先例）；前端 1.2s 轮询
  GET /api/ai/chat 渲染消息流/工具卡/确认卡/梳理进度卡。
- 会话管理（2026-11-11，harness 化）：多会话持久化 data/desktop/ai_chat.json
  （{sessions:[{id,title,created,updated,messages}], active}，旧 {messages}
  格式自动迁移）；compact() 把当前会话压成 LLM 摘要＋最近几条（zcode 的
  /compact 模式），摘要作为 role=summary 消息常驻上下文头部。

harness 对齐 Zcode（2026-11-23，用户反馈"AI 权限太低，整理收件箱都会卡住"——
复盘 11-20 实录：批次启动后 AI 轮询两次就说"继续轮询"然后回合结束，再没人汇报；
每回合硬限 6 次工具/5 分钟；历史里看不到自己之前的调用；扫描版被管线判死）：
① 工具面补齐库内文件操作（ailib.py：列目录/读写/移动/建主题/回收站，带护栏与备份）；
② 工具预算 6→40，wait/sort_status 轮询不计；回合限的是活跃用时，不含等待与审批；
③ 历史把每次调用还原成「助手说要做什么 → 工具返回什么」，用户当前请求置顶不被挤掉；
④ 后台梳理批次结束时把结果送回发起会话并自动起一回合汇报（Zcode 后台任务完成唤醒）；
⑤ 用户可随时「停止」当前回合。
"""
from __future__ import annotations

import html
import json
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from backend import config, safepath
from backend.domain import ai, ailib, data, inbox, pdftext, refs, scanner

_lock = threading.RLock()          # 可重入：_append 持锁内可能再读状态
_pending_ev = threading.Event()    # 审批信号
_pending_decision = False          # 审批结果（approve() 写，_turn 读）
_MAX_TOOLS = 40                    # 单回合工具调用上限（防死循环烧 token；此前 6 次——设 5 条 hint 就到顶）
_FREE_TOOLS = {"wait", "sort_status"}   # 等待/查进度不占预算（否则轮询几下就逼停）
_WAIT_MAX = 60                     # wait 单次最长秒数
_TURN_ACTIVE_LIMIT = 1800          # 回合活跃用时上限（LLM＋工具，不含等待/审批）
_SEND_HISTORY = 60                 # 送入 LLM 的最近消息条数（summary 之外；一次工具调用占 2 条）
_HISTORY_CHARS = 72000             # 同上，字符预算（从新往旧装，防大段读取把上下文撑爆）
_RESULT_CAP = 8000                 # 单个工具结果送入上下文的字符上限（读类工具单独放宽）
_PERSIST_CAP = 200                 # 单会话落盘消息上限
_SESSIONS_CAP = 40                 # 会话数上限（超出丢弃最旧）

# 全局状态：sessions=多会话（新→旧）；running/pending/turn_error 回合瞬时态；
# compacting=压缩中（与 running 互斥）；full_access=完全访问（写工具免逐条确认）；
# stop=用户请求停止当前回合；activity=此刻在干什么（前端 busy 提示用）；
# notices=后台批次结束通知的累计数（回合用它发现"思考期间有新通知到了"）。
_state: dict = {"sessions": [], "active": "", "running": False,
                "pending": None, "turn_error": "", "compacting": False,
                "full_access": False, "stop": False, "activity": "", "notices": 0}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _new_sid() -> str:
    return "s" + datetime.now().strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:6]


def _persist_file() -> Path:
    return config.desktop_data_dir() / "ai_chat.json"


def _blank_session() -> dict:
    return {"id": _new_sid(), "title": "", "created": _now(),
            "updated": _now(), "messages": []}


# ================================================================ 持久化（多会话）

def _persist() -> None:
    try:
        fp = _persist_file()
        fp.parent.mkdir(parents=True, exist_ok=True)
        doc = {"sessions": _state["sessions"][:_SESSIONS_CAP], "active": _state["active"],
               "full_access": bool(_state["full_access"])}
        tmp = fp.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, fp)
    except OSError:
        pass


def _restore() -> None:
    fp = _persist_file()
    if not fp.is_file():
        return
    try:
        doc = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(doc.get("sessions"), list):   # 新格式
        sess = []
        for s in doc["sessions"]:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            msgs = [m for m in (s.get("messages") or []) if isinstance(m, dict)][-_PERSIST_CAP:]
            sess.append({"id": str(s["id"]), "title": str(s.get("title") or ""),
                         "created": str(s.get("created") or ""), "updated": str(s.get("updated") or ""),
                         "messages": msgs})
        _state["sessions"] = sess[:_SESSIONS_CAP]
        _state["active"] = str(doc.get("active") or "")
        _state["full_access"] = bool(doc.get("full_access"))
        if _state["active"] not in {s["id"] for s in _state["sessions"]}:
            _state["active"] = _state["sessions"][0]["id"] if _state["sessions"] else ""
    elif isinstance(doc.get("messages"), list):   # 旧单会话格式 → 迁移
        msgs = [m for m in doc["messages"] if isinstance(m, dict)][-_PERSIST_CAP:]
        if msgs:
            s = _blank_session()
            s["messages"] = msgs
            s["title"] = next((str(m.get("content") or "")[:24] for m in msgs
                               if m.get("role") == "user"), "") or "历史会话"
            _state["sessions"] = [s]
            _state["active"] = s["id"]
            _persist()


_restore()


def _active_session() -> dict | None:
    """当前会话（锁内调用）；无会话时惰性建一个空会话。"""
    for s in _state["sessions"]:
        if s["id"] == _state["active"]:
            return s
    if _state["sessions"]:
        _state["active"] = _state["sessions"][0]["id"]
        return _state["sessions"][0]
    s = _blank_session()
    _state["sessions"].insert(0, s)
    _state["active"] = s["id"]
    return s


def _touch(sess: dict) -> None:
    sess["updated"] = _now()
    # 活跃会话提到列表头（新→旧序）
    _state["sessions"].sort(key=lambda s: s["id"] == _state["active"], reverse=True)


def snapshot_state() -> dict:
    """给路由的会话快照：sessions 元数据（不含消息正文）＋当前会话全文＋瞬时态。
    pending 为 None 时返回 None（勿转空 dict——前端 truthy 判断会把空对象
    当成有待确认项，确认卡常驻）。"""
    with _lock:
        sess = _active_session()
        return {"sessions": [{"id": s["id"], "title": s["title"] or "（未命名）",
                              "updated": s["updated"], "count": len(s["messages"])}
                             for s in _state["sessions"]],
                "active": _state["active"],
                "messages": [dict(m) for m in sess["messages"]],
                "running": _state["running"], "compacting": _state["compacting"],
                "pending": dict(_state["pending"]) if _state["pending"] else None,
                "turn_error": _state["turn_error"], "commands": commands_meta(),
                "full_access": bool(_state["full_access"]),
                "activity": _state["activity"] if _state["running"] else "",
                "macros": [{"id": m.get("id"), "name": m.get("name"),
                            "prompt": m.get("prompt"), "builtin": bool(m.get("builtin"))}
                           for m in _load_macros()]}


def _append(msg: dict) -> None:
    with _lock:
        sess = _active_session()
        _append_to(sess, msg)


def _append_to(sess: dict, msg: dict) -> None:
    """锁内调用：往指定会话追加一条消息（后台批次结果要落回**发起**会话，
    而不是此刻恰好激活的那个）。"""
    sess["messages"].append({**msg, "ts": _now()})
    _touch(sess)


def _set_activity(text: str) -> None:
    with _lock:
        _state["activity"] = text


def _session(sid: str) -> dict | None:
    """锁内调用：按 id 找会话；id 为空或已不存在则取当前会话。"""
    for s in _state["sessions"]:
        if s["id"] == sid:
            return s
    return _active_session()


# ================================================================ 工具实现

def _cap(s: str, n: int = _RESULT_CAP) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[:n] + "…（截断，共 %d 字符）" % len(s)


def _t_search_library(query: str = "", **_) -> str:
    q = str(query or "").strip()
    if not q:
        raise ValueError("缺少检索词 query")
    md = scanner.search(q, limit=8)
    fn = scanner.filename_search(q, limit=8)
    try:
        pdf, uncached = pdftext.search(q, limit=8)
    except Exception:
        pdf, uncached = [], 0
    lines = []
    if md:
        lines.append("〔md 全文命中 %d 条〕" % len(md))
        lines += ["· %s：%s" % (r.get("path"), str(r.get("context"))[:120]) for r in md]
    if fn:
        lines.append("〔文件名命中 %d 条〕" % len(fn))
        lines += ["· %s" % r.get("path") for r in fn]
    if pdf:
        lines.append("〔PDF 正文命中 %d 条〕" % len(pdf))
        lines += ["· %s p%s：%s" % (r.get("file") or r.get("path"), r.get("page"),
                                    str(r.get("context"))[:100]) for r in pdf]
    if uncached:
        lines.append("（另有 %d 个 PDF 尚未建全文缓存，未纳入检索）" % uncached)
    if not lines:
        return "无命中。可换关键词，或用 list_topics 看主题列表。"
    return _cap("\n".join(lines))


def _t_list_topics(**_) -> str:
    topics = inbox.topic_dirs()
    if not topics:
        return "文献PDF/ 下暂无主题文件夹"
    pdf_dir = Path(str(config.library_root())) / "文献PDF"
    lines = []
    for t in topics:
        try:
            n = sum(1 for p in (pdf_dir / t).iterdir() if p.suffix.lower() == ".pdf")
        except OSError:
            n = 0
        lines.append("· %s（%d 篇 PDF）" % (t, n))
    crit = ai._topic_criteria()
    return _cap("主题列表：\n" + "\n".join(lines) + "\n\n各主题收录判据：\n" + crit)


def _t_list_inbox(**_) -> str:
    try:
        inbox.sync_from_folder()   # 用户可能手动往收件箱拷了 PDF——先对账登记再列
    except Exception:
        pass
    entries = inbox.list_entries()
    if not entries:
        return "收件箱是空的"
    lines = []
    for e in entries:
        bits = ["id=%s" % e.get("id")]
        if e.get("title"):
            bits.append('"%s"' % str(e["title"])[:80])
        pub = " ".join(str(x) for x in (e.get("journal"), e.get("year")) if str(x or "").strip())
        if pub:
            bits.append(pub)
        if e.get("doi"):
            bits.append("DOI:" + str(e["doi"]))
        bits.append("PDF:" + ("有" if e.get("file") else "无"))
        if str(e.get("hint") or "").strip():
            bits.append("hint:" + str(e["hint"])[:60])
        lines.append("· " + " | ".join(bits))
    nested = inbox.nested_pdfs()   # 子文件夹里的 PDF 对账不登记——要让 AI 知道它们存在
    if nested:
        lines.append("⚠ 收件箱的子文件夹里还有 %d 个未登记的 PDF（对账只认顶层）：" % len(nested))
        lines += ["· " + p for p in nested]
        lines.append("（要梳理它们：用 move_path 移到 _文献收件箱/ 顶层后重新 list_inbox；"
                     "或直接归入主题文件夹）")
    return _cap("收件箱 %d 条：\n" % len(entries) + "\n".join(lines))


def _t_read_pdf(rel: str = "", start=1, pages: int = 3, **_) -> str:
    """读库内 PDF 的任意连续几页；所选页没有文本层时自动走系统 OCR。"""
    path = str(rel or "").strip().replace("\\", "/")
    full = safepath.safe_realpath(path)
    if not full or not os.path.isfile(full) or not full.lower().endswith(".pdf"):
        raise ValueError("PDF 路径非法或不存在（须为库内相对路径，如 文献PDF/01_主题/xxx.pdf）")
    try:
        n = max(1, min(30, int(pages)))
        a = max(1, int(start))
    except (TypeError, ValueError):
        a, n = 1, 3
    all_pages = pdftext.load_cached(scanner._rel(full), full) or []
    total = len(all_pages)
    if not total:
        raise ValueError("PDF 无法打开（可能已损坏或加密）")
    b = min(total, a + n - 1)
    if a > total:
        raise ValueError("该 PDF 共 %d 页，start=%d 超出范围" % (total, a))
    got = [all_pages[i - 1] for i in range(a, b + 1)]
    note = ""
    if sum(len(str(x or "").strip()) for x in got) < 60:
        # 扫描版：这几页没文本层 → 只对读的这几页做 OCR，结果并入全文缓存（下次秒回、可检索）
        from backend.domain import pdfocr
        ocr = pdfocr.ocr_pages(full, range(a - 1, b))
        if ocr:
            all_pages = pdftext.merge_pages(scanner._rel(full), full, ocr)
            got = [all_pages[i - 1] for i in range(a, b + 1)]
    marks = pdftext.ocr_marks(scanner._rel(full))
    if any(i - 1 in marks for i in range(a, b + 1)):
        note = "〔扫描版：以下文本由 OCR 识别，个别字符可能有误〕\n"   # 无论现识别还是读缓存，都如实标来源
    text = "\n\n".join("〔第 %d 页〕\n%s" % (i, p) for i, p in zip(range(a, b + 1), got)
                       if str(p or "").strip())
    if not text.strip():
        raise ValueError("第 %d–%d 页没有可读文本（空白页/纯插图，或系统没有 OCR 语言包）" % (a, b))
    return "〔%s｜共 %d 页，现读第 %d–%d 页〕\n%s%s" % (scanner._rel(full), total, a, b, note, text)


def _t_read_file(path: str = "", offset=1, limit=400, **_) -> str:
    return ailib.read_file(path, offset, limit)


def _t_list_dir(path: str = "", recursive=False, limit=300, **_) -> str:
    return ailib.list_dir(path, recursive, limit)


def _t_write_file(path: str = "", content: str = "", **_) -> str:
    return ailib.write_file(path, content)


def _t_edit_file(path: str = "", old: str = "", new: str = "", replace_all=False, **_) -> str:
    return ailib.edit_file(path, old, new, replace_all)


def _t_append_file(path: str = "", content: str = "", **_) -> str:
    return ailib.append_file(path, content)


def _t_move_path(src: str = "", dst: str = "", **_) -> str:
    if not str(src or "").strip() or not str(dst or "").strip():
        raise ValueError("缺少 src 或 dst")
    return ailib.move_path(src, dst)


def _t_make_dir(path: str = "", **_) -> str:
    return ailib.make_dir(path)


def _t_create_topic(name: str = "", **_) -> str:
    return ailib.create_topic(name)


def _t_trash_path(path: str = "", **_) -> str:
    return ailib.trash_path(path)


def _t_undo_moves(n=1, **_) -> str:
    return ailib.undo_moves(n)


def _t_wait(seconds=10, **_) -> str:
    """等一会儿再继续（等后台批次推进等）；单次 ≤ _WAIT_MAX 秒，用户点停止可打断。"""
    try:
        s = max(1, min(_WAIT_MAX, int(seconds)))
    except (TypeError, ValueError):
        s = 5
    t0 = time.time()
    while time.time() - t0 < s and not _state["stop"]:
        time.sleep(min(0.25, max(0.05, s - (time.time() - t0))))
    return "已等待 %d 秒%s" % (int(time.time() - t0), "（被用户停止）" if _state["stop"] else "")


def _t_refs_lookup(key: str = "", **_) -> str:
    k = str(key or "").strip()
    if not k:
        raise ValueError("缺少检索键 key（PDF 文件名或 DOI）")
    files = refs.snapshot().get("files", {})
    rec = files.get(k)
    if rec is None:
        kl = k.lower()
        for fn, r in files.items():
            if kl in fn.lower() or kl in str(r.get("doi") or "").lower():
                rec, k = r, fn
                break
    if rec is None:
        return "题录中无匹配：%s" % k
    return _cap("%s →\n%s" % (k, json.dumps(rec, ensure_ascii=False)[:4000]))


def _t_sort_status(**_) -> str:
    st = ai.sort_status()
    if not st.get("total"):
        return "当前没有梳理批次（上次已结束或从未启动）"
    lines = ["批次：%d 篇，已完成 %d，深度 %s，%s" % (
        st["total"], st.get("done", 0), st.get("depth"), "进行中" if st.get("running") else "已结束")]
    for j in st.get("jobs", []):
        mark = "✓" if j.get("ok") is True else ("✗" if j.get("ok") is False else "⋯")
        line = "%s %s" % (mark, j.get("title") or j.get("file") or j.get("id"))
        if j.get("stage") and j.get("ok") is None and st.get("running"):
            line += "（%s）" % j["stage"]
        if j.get("topic"):
            line += " → %s/%s" % (j["topic"], j.get("pdf_name") or "")
        if j.get("ok"):
            # 写明梳理器已经自动登记了什么——真模型实测里 AI 不知道详解行已登记，又手工补了一遍（重复）
            done = (["详解 %d 字符" % j["detail_chars"]] if j.get("detail_chars") else []) + [
                "总索引 PDF 行" + ("＋详解行" if j.get("digest_name") else ""),
                "内容简介已加一节" if j.get("brief") else "内容简介未加节（简介待补）", "题录"]
            line += "｜梳理器已自动完成：" + "、".join(done)
        if j.get("error"):
            line += " ✗%s" % j["error"][:120]
        if j.get("notes"):
            line += "　〔备注：%s〕" % "；".join(str(n) for n in j["notes"])[:200]
        lines.append("· " + line)
    if not st.get("running"):
        lines.append("登记工作（总索引/内容简介/题录）梳理器已逐篇自动完成，**不要重复登记**；"
                     "需要补书籍简介时用 append_file 给该主题 内容简介.md 末尾追加一节。")
    return _cap("\n".join(lines))


def _t_sort_inbox(ids=None, depth: str = "full", hints=None, light_ids=None, **_) -> str:
    eids = None
    if isinstance(ids, list) and ids:
        eids = [str(x) for x in ids if str(x or "").strip()]
        if not eids:
            raise ValueError("ids 为空列表")
    if depth not in ("full", "light"):
        depth = "full"
    if not isinstance(light_ids, list):
        light_ids = None
    with _lock:   # 记下发起会话：批次结束时结果送回这里并自动汇报
        sid = _state["active"]
    st = ai.start_sort(eids, depth, hints=hints if isinstance(hints, dict) else None,
                       light_ids=light_ids, notify=on_sort_done, sid=sid)   # 未配置/收件箱空/批次进行中 → 抛 ValueError
    return ("梳理批次已启动（%d 篇，%s模式），正在后台逐篇处理。**批次结束时系统会把结果送回本对话"
            "并自动叫你汇报**——现在直接告诉用户「已启动，完成后自动汇报」并结束即可，不必反复查进度。") % (
                st.get("total", 0), "完整" if depth == "full" else "轻量")


def _t_set_hint(id: str = "", hint: str = "", **_) -> str:
    if not str(id or "").strip():
        raise ValueError("缺少条目 id（先 list_inbox 查）")
    e = inbox.update(str(id).strip(), {"hint": str(hint or "").strip()})
    return "已更新主题提示：id=%s hint=%r" % (e.get("id"), e.get("hint"))


def _t_add_doi(doi: str = "", **_) -> str:
    d = str(doi or "").strip()
    if not d.startswith("10."):
        raise ValueError("DOI 须以 10. 开头")
    e = inbox.add_doi(d)   # Crossref 查无 → 抛错
    return "已按 DOI 建档：id=%s 《%s》（PDF 可稍后补附）" % (
        e.get("id"), str(e.get("title") or "")[:80])


# ------------------------------------------------ 待办（2026-11-13：AI 接入待办页同源数据）

_CAT_CN = {"daily": "日常", "research": "科研", "meeting": "会议"}


def _fmt_task(t: dict) -> str:
    bits = ["id=%s" % t.get("id")]
    urg = int(t.get("urgency") or 0)
    if urg:
        bits.append("！" * urg)
    bits.append("[%s]" % _CAT_CN.get(str(t.get("cat")), str(t.get("cat"))))
    if t.get("due"):
        bits.append("截止%s" % t["due"])
    if t.get("done"):
        bits.append("✓已完成")
    return "· " + " | ".join(bits) + "｜" + str(t.get("text") or "")[:80]


def _t_list_tasks(done: str = "", **_) -> str:
    """未完成清单＋到期统计；done=1 时附最近已完成（清理用）。"""
    tasks = list(data.load().get("tasks", []))
    if not tasks:
        return "待办清单是空的"
    today = datetime.now().strftime("%Y-%m-%d")
    open_t = [t for t in tasks if not t.get("done")]
    done_t = [t for t in tasks if t.get("done")]
    lines = []
    if open_t:
        lines.append("未完成 %d 条（过期 %d、今日到期 %d）：" % (
            len(open_t),
            sum(1 for t in open_t if t.get("due") and t["due"] < today),
            sum(1 for t in open_t if t.get("due") == today)))
        lines += [_fmt_task(t) + ("⚠过期" if t.get("due") and t["due"] < today else "")
                  for t in open_t[:30]]
        if len(open_t) > 30:
            lines.append("（其余 %d 条略）" % (len(open_t) - 30))
    else:
        lines.append("没有未完成的待办")
    if str(done).strip().lower() in ("1", "true", "yes", "done") and done_t:
        lines.append("最近已完成 %d 条（可让用户清理或我代删）：" % len(done_t))
        lines += [_fmt_task(t) for t in done_t[:10]]
    return _cap("\n".join(lines))


def _t_add_task(text: str = "", cat: str = "daily", urgency=0, due: str = "",
                note: str = "", **_) -> str:
    t = str(text or "").strip()
    if not t:
        raise ValueError("缺少待办内容 text")
    if cat not in _CAT_CN:
        cat = "daily"
    task = data.task_add(t, cat=cat, urgency=urgency, due=due, note=note)
    return "已添加待办：id=%s「%s」（%s）" % (
        task["id"], task["text"][:60], _CAT_CN[cat])


def _t_update_task(id: str = "", **kw) -> str:
    tid = str(id or "").strip()
    if not tid:
        raise ValueError("缺少待办 id（先 list_tasks 查）")
    patch = {k: kw[k] for k in ("text", "note", "cat", "urgency", "due")
             if kw.get(k) is not None and str(kw[k]).strip()}
    if not patch:
        raise ValueError("没有要改的字段（text/note/cat/urgency/due）")
    t = data.task_update(tid, patch)
    return "已更新待办 id=%s「%s」：%s" % (
        tid, str(t.get("text") or "")[:50],
        json.dumps({k: str(v)[:60] for k, v in patch.items()}, ensure_ascii=False))


def _t_toggle_task(id: str = "", **_) -> str:
    tid = str(id or "").strip()
    if not tid:
        raise ValueError("缺少待办 id（先 list_tasks 查）")
    t = data.task_toggle(tid)
    return "已%s待办 id=%s「%s」" % (
        "完成" if t["done"] else "重新打开", tid, str(t.get("text") or "")[:60])


def _t_remove_task(id: str = "", **_) -> str:
    tid = str(id or "").strip()
    if not tid:
        raise ValueError("缺少待办 id（先 list_tasks 查）")
    if not data.task_remove(tid):
        raise ValueError("待办不存在: " + tid)
    return "已删除待办 id=%s" % tid


# 工具注册表：write=True 需前端确认后才执行（完全访问模式下直接执行，护栏不变）；
# cap=该工具结果送入上下文的字符上限（读类放宽，默认 _RESULT_CAP）
TOOLS: dict = {
    "search_library": {"desc": "全库检索（md 全文＋文件名＋PDF 正文），参数 query",
                       "params": "query", "write": False, "fn": _t_search_library},
    "list_topics": {"desc": "列出全部主题文件夹＋各主题收录判据＋PDF 计数",
                    "params": "无", "write": False, "fn": _t_list_topics},
    "list_inbox": {"desc": "列出收件箱待梳理条目（id/题名/题录/有无PDF/hint），并提示子文件夹里未登记的 PDF",
                   "params": "无", "write": False, "fn": _t_list_inbox},
    "read_pdf": {"desc": "读库内 PDF 的任意连续几页（扫描页自动 OCR，识别质量够判断内容）",
                 "params": "rel（库内相对路径）, start=1（起始页）, pages=3（≤30）",
                 "write": False, "fn": _t_read_pdf, "cap": 24000},
    "read_file": {"desc": "读库内文本文件的一段（总索引/内容简介/详解/笔记等；返回原文不带行号）",
                  "params": "path, offset=1（起始行）, limit=400（行数）",
                  "write": False, "fn": _t_read_file, "cap": 24000},
    "list_dir": {"desc": "列文件夹内容（path 空=库根；recursive=true 连子文件夹一起列；大小/日期一并给出）",
                 "params": "path=\"\", recursive=false, limit=300", "write": False, "fn": _t_list_dir},
    "refs_lookup": {"desc": "按 PDF 文件名或 DOI 查结构化题录",
                    "params": "key", "write": False, "fn": _t_refs_lookup},
    "sort_status": {"desc": "查询梳理批次进度（不占工具预算；一般用不着反复查——批次结束系统会叫你）",
                    "params": "无", "write": False, "fn": _t_sort_status},
    "wait": {"desc": "等一会儿再继续（如等后台批次推进；单次≤60 秒，不占工具预算）",
             "params": "seconds=10", "write": False, "fn": _t_wait},
    "sort_inbox": {"desc": "启动 AI 梳理批次（一次只能跑一个批次）：归类/重命名/挪库/登记索引，完整模式再写详解；"
                           "扫描版会自动 OCR；批次结束后系统自动把结果送回对话并叫你汇报",
                   "params": "ids=[]（空=全部收件箱条目）, depth=full|light, hints={条目id:主题名}, "
                             "light_ids=[]（这些条目只归位不写详解，用于专著/教材/整本书）",
                   "write": True, "fn": _t_sort_inbox},
    "set_hint": {"desc": "设置收件箱条目的主题提示（梳理时优先遵循）",
                 "params": "id, hint", "write": True, "fn": _t_set_hint},
    "add_doi": {"desc": "按 DOI 从 Crossref 拉权威题录在收件箱建档（无 PDF）",
                "params": "doi", "write": True, "fn": _t_add_doi},
    "create_topic": {"desc": "新建主题文件夹（文献PDF/ 下，含内容简介骨架并登记总索引小节）；"
                             "名称惯例「两位序号_名称」，序号接现有最大号",
                     "params": "name", "write": True, "fn": _t_create_topic},
    "move_path": {"desc": "移动/重命名文件或文件夹（库内相对路径）。dst 是现成文件夹则移入其中、保留原名；"
                          "不覆盖同名目标；自动记日志，可用 undo_moves 撤销",
                  "params": "src, dst", "write": True, "fn": _t_move_path},
    "write_file": {"desc": "新建或整体覆盖文本文件（md/txt/bib/tex/csv/ris；覆盖前自动备份）。写前先读，别凭印象覆盖",
                   "params": "path, content", "write": True, "fn": _t_write_file},
    "edit_file": {"desc": "精确替换文本文件中的一段（old 须与原文逐字符一致、含缩进；多处命中要设 replace_all=true）。"
                          "改内容简介/总索引这类标题即条目的文件慎用：new 里若带上文件已有的标题行会被拒绝",
                  "params": "path, old, new, replace_all=false", "write": True, "fn": _t_edit_file},
    "append_file": {"desc": "在文本文件末尾追加一段（给 内容简介.md 加一节首选它：不用找 old，不会弄重别的条目；"
                            "内容里的「## 标题」若文件里已有会被拒绝）",
                    "params": "path, content", "write": True, "fn": _t_append_file},
    "make_dir": {"desc": "新建文件夹（可一次建多级）", "params": "path", "write": True, "fn": _t_make_dir},
    "trash_path": {"desc": "把文件/文件夹移入回收站（不永久删除；可用 undo_moves 或 move_path 撤回）。"
                           "只用于压缩包、__MACOSX 等非文献杂物——PDF 等文献不要自行回收，列在汇报里由用户决定",
                   "params": "path", "write": True, "fn": _t_trash_path},
    "undo_moves": {"desc": "撤销最近 n 次 AI 做过的移动/回收", "params": "n=1", "write": True, "fn": _t_undo_moves},
    "list_tasks": {"desc": "列出待办清单（未完成优先，含过期/今日到期标记；done=1 附最近已完成）",
                   "params": "done=\"\"", "write": False, "fn": _t_list_tasks},
    "list_tasks": {"desc": "列出待办清单（未完成优先，含过期/今日到期标记；done=1 附最近已完成）",
                   "params": "done=\"\"", "write": False, "fn": _t_list_tasks},
    "add_task": {"desc": "添加待办：text 内容；cat=daily日常|research科研|meeting会议；"
                        "urgency=0普通|1急|2紧急；due=YYYY-MM-DD 截止日可选；note 备注",
                 "params": "text, cat=daily, urgency=0, due, note", "write": True, "fn": _t_add_task},
    "update_task": {"desc": "修改待办（内容/分类/紧急度/截止日/备注）",
                    "params": "id, text?, note?, cat?, urgency?, due?", "write": True, "fn": _t_update_task},
    "toggle_task": {"desc": "勾选完成 / 取消完成",
                    "params": "id", "write": True, "fn": _t_toggle_task},
    "remove_task": {"desc": "删除待办",
                    "params": "id", "write": True, "fn": _t_remove_task},
}


# ================================================================ 斜杠命令（2026-11-13，zcode 式 / 命令）

def _cmd_help(**_):
    lines = ["可用斜杠命令（输入框打 / 召出菜单，本地直接执行不走 LLM）："]
    for name, c in COMMANDS.items():
        a = (" " + c["args"]) if c["args"] else ""
        lines.append("· %-14s — %s" % (name + a, c["desc"]))
    return "\n".join(lines)


def _cmd_sessions(**_):
    with _lock:
        sess = [(s["id"], s["title"], len(s["messages"]), s["updated"]) for s in _state["sessions"]]
        active = _state["active"]
    if not sess:
        return "暂无会话"
    return _cap("会话列表（%d 个，切换用界面上 🗂 浮层）：\n" % len(sess) + "\n".join(
        "· %s「%s」%d 条 · %s%s" % (sid, title or "（未命名）", n, upd,
                                    "　← 当前" if sid == active else "")
        for sid, title, n, upd in sess))


def _cmd_clear():
    with _lock:
        _check_busy("清空会话")
        sess = _active_session()
        sess["messages"] = []
        _touch(sess)
        _persist()
    return "已清空当前会话（会话本身保留，历史不可恢复）"


# 注册表：fn(args_str)->str 为本地查询命令；fn=None 为会话类命令（分发器特判）。
# 加新命令只须在此登记——snapshot 会把清单带给前端菜单，无需改前端。
COMMANDS: dict = {
    "/help":     {"desc": "命令帮助", "args": "", "fn": lambda a: _cmd_help()},
    "/tasks":    {"desc": "待办清单（附 done=1 看已完成）", "args": "[done=1]",
                  "fn": lambda a: _t_list_tasks(done=re.sub(r"(?i)^done[=:]\s*", "", a or ""))},
    "/inbox":    {"desc": "收件箱待梳理条目", "args": "", "fn": lambda a: _t_list_inbox()},
    "/topics":   {"desc": "主题列表＋各主题收录判据", "args": "", "fn": lambda a: _t_list_topics()},
    "/search":   {"desc": "全库检索（md＋文件名＋PDF 正文）", "args": "<关键词>",
                  "fn": lambda a: _t_search_library(query=a)},
    "/sessions": {"desc": "会话列表", "args": "", "fn": lambda a: _cmd_sessions()},
    "/new":      {"desc": "新建会话", "args": "", "fn": None},
    "/clear":    {"desc": "清空当前会话", "args": "", "fn": None},
    "/compact":  {"desc": "压缩会话（LLM 摘要替换旧消息，保记忆瘦身）", "args": "", "fn": None},
}


def commands_meta() -> list:
    """给快照/前端的命令清单（菜单数据源）。"""
    return [{"name": k, "desc": v["desc"], "args": v["args"]} for k, v in COMMANDS.items()]


def _append_cmd_msg(name: str, args_str: str, ok: bool, result: str) -> None:
    _append({"role": "tool", "name": name, "args": {"args": args_str} if args_str else {},
             "ok": ok, "approved": None, "say": "斜杠命令", "result": _cap(result)})


def _run_command(text: str) -> dict:
    """斜杠命令分发：本地直接执行、不走 LLM 回合。查询类保留用户气泡并把结果
    以工具卡入流（LLM 后续可见）；会话类命令（/new /clear /compact）不产生
    用户气泡。/compact 是 LLM 长活——置 compacting 后转后台线程。"""
    parts = text.split(None, 1)
    name = parts[0].lower()
    args_str = parts[1].strip() if len(parts) > 1 else ""
    spec = COMMANDS.get(name)
    if spec is None:
        _append({"role": "user", "content": text[:4000], "ts": _now()})
        _append_cmd_msg(name, args_str, False, "未知命令。/help 查看全部命令")
        return snapshot_state()

    if name == "/compact":
        def _bg():
            try:
                compact()
                _append_cmd_msg(name, args_str, True, "已压缩：旧消息已由 LLM 摘要替换（摘要卡置顶常驻）")
            except ValueError as ex:
                _append_cmd_msg(name, args_str, False, str(ex))
            except Exception as ex:   # 网络/LLM 异常：compact 内部已复位 compacting
                _append_cmd_msg(name, args_str, False, "压缩失败：%s" % ex)
            finally:
                with _lock:   # 分发器先行置位；消息不足等早期 ValueError 也要复位
                    _state["compacting"] = False
        with _lock:   # 让前端立即看到压缩中态
            _state["compacting"] = True
        threading.Thread(target=_bg, daemon=True, name="ai-chat-cmd-compact").start()
        return snapshot_state()

    if name == "/new":
        new_session()
        _append_cmd_msg(name, args_str, True, "已新建会话并切换")
        return snapshot_state()

    if name == "/clear":
        _append_cmd_msg(name, args_str, True, _cmd_clear())
        return snapshot_state()

    # 查询类：保留用户气泡（LLM 历史可见用户意图），再执行
    _append({"role": "user", "content": text[:4000], "ts": _now()})
    with _lock:   # 空标题会话以命令名起头（会话列表可读性）
        sess = _active_session()
        if not sess["title"]:
            sess["title"] = text[:24]
    if name == "/search" and not args_str:
        _append_cmd_msg(name, args_str, False, "缺少检索词：/search <关键词>")
        return snapshot_state()
    try:
        _append_cmd_msg(name, args_str, True, str(spec["fn"](args_str)))
    except Exception as ex:
        _append_cmd_msg(name, args_str, False, "执行失败：%s" % ex)
    return snapshot_state()


# ================================================================ 系统提示词

def _system_prompt() -> str:
    cfg = config.ai_cfg()
    tool_lines = "\n".join("- %s(%s)：%s%s" % (name, t["params"], t["desc"],
                                               "【写操作】" if t["write"] else "")
                           for name, t in TOOLS.items())
    try:
        topics = "、".join(inbox.topic_dirs()) or "（暂无）"
        inbox_n = inbox.count()
    except Exception:
        topics, inbox_n = "（未知）", 0
    mode = ("完全访问——用户已授权你直接执行写操作，放手做完再汇报"
            if _state["full_access"] else "逐条确认——每个写操作会弹确认卡由用户允许/拒绝")
    return "\n".join([
        "你是科研文献库「%s」的管理助手（今天是 %s）。库内有主题文件夹（文献PDF/ 下）、"
        "收件箱（新文献中转站，当前 %d 条）、待办清单，以及总索引、各主题内容简介、详解和笔记等文档。"
        "用户用自然语言让你查文献、整理收件箱、归档登记、管理待办、读写文档。" % (
            Path(str(config.library_root())).name, datetime.now().strftime("%Y-%m-%d"), inbox_n),
        "主题列表：" + topics + "（各主题的收录判据用 list_topics 查，不必记）",
        "路径一律用库内相对路径（相对文献库根目录，/ 分隔），如 文献PDF/03_碳与金刚石/内容简介.md。",
        "当前权限模式：" + mode + "。",
        "",
        "## 工具协议（严格 JSON，不要输出其他任何文字）",
        "想调用工具时输出：{\"tool\": \"工具名\", \"args\": {…}, \"say\": \"一句话说明你要做什么\"}",
        "拿到工具结果后继续下一步；能回答用户时输出：{\"reply\": \"给用户看的最终回复（markdown）\"}",
        "每次只调用一个工具。工具报错时读懂错误信息，修正参数或换办法，不要原样重试。",
        "",
        "## 可用工具",
        tool_lines,
        "",
        "## 工作纪律",
        "1. **把事做完再回复**：用户让你整理/梳理/归档/修改时，持续调用工具直到事情真的做完才给最终回复。"
        "不要只说「进行中」「接下来我会…」就结束——你一结束这一轮就停了，不会有任何后续动作。"
        "唯一例外是后台梳理批次（见第 4 条）。",
        "2. 先用工具核实再回答：文献数量、收件箱内容、题录信息一律查了再说，不凭记忆编造。"
        "对话里标着「历史记录」的内容都带着发生时间，是过去某一刻的情况——批次是否在跑、"
        "收件箱里有什么，以**本轮**查到的为准，绝不要凭历史记录断言现状。",
        "3. 整理收件箱的做法：①list_inbox 看条目与 hint（若提示子文件夹里有未登记的 PDF，先用 move_path "
        "把它们移到 _文献收件箱/ 顶层，再 list_inbox 一次）；②没有 hint 的按主题判据判断，"
        "用 sort_inbox 的 hints 参数一并指定；③一次 sort_inbox 把全部条目启动：普通论文/综述 depth=full"
        "（写详解＋归位＋登记），专著、教材、整本书、多卷书的条目 id 放进 light_ids（只归位不写详解），"
        "归位后可用 append_file 给该主题 内容简介.md 末尾追加一节书籍简介"
        "（总索引行与题录由梳理器自动登记，不要重复）；④压缩包（已解压）、__MACOSX、.DS_Store 这类"
        "**非文献**杂物确认无用后用 trash_path 移入回收站（可撤销）；PDF 等文献即使疑似重复、扫描残片"
        "或质量更差，也**不要自行回收**——留在收件箱或照常归位，并在汇报里列出由用户决定。",
        "4. sort_inbox 启动的批次在后台运行：启动后告诉用户「已启动，完成后自动汇报」即可结束本轮；"
        "批次结束时系统会把结果送回对话并叫你汇报，不需要、也不要反复 sort_status 空转。"
        "被叫醒后逐篇汇报：归入的主题、生成的详解、登记情况；失败的条目先用现有工具自行收尾，"
        "实在处理不了的说明原因和建议。",
        "5. 归类拿不准时依据判据选最合理的一个并在汇报里写明理由，不要为分类停下来等用户确认；"
        "明显改变用户资料组织的事（新建主题、回收文献、整体覆盖重要文档）在逐条确认模式下"
        "由确认卡把关、在完全访问模式下**不要主动做**——在汇报里列出来交给用户决定"
        "（只有压缩包、__MACOSX 这类非文献杂物可以自行回收）。",
        "6. 写文件前先读（read_file）；edit_file 的 old 必须与原文逐字符一致；给内容简介、总索引等"
        "**新增一节一律用 append_file**，不要用 edit_file 往中间插（极易把相邻条目的标题复制重）；"
        "修改已有内容才用 edit_file，并保持原有格式。",
        "7. 待办管理：先 list_tasks 看清单再动手；批量勾选/删除前在 say 里说明要动哪些。",
        "8. 回复用中文、简洁务实，给结论和可定位的文件名/主题名；与任务无关的闲聊直接 reply。",
    ])


# ================================================================ agent 回合

_DSML_INVOKE_RX = re.compile(r'<[^>]*\binvoke\s+name=["\']([^"\']+)["\'][^>]*>(.*?)</[^>]*\binvoke\s*>', re.S)
_DSML_PARAM_RX = re.compile(r'<[^>]*\bparameter\s+([^>]*)>(.*?)</[^>]*\bparameter\s*>', re.S)
_DSML_NAME_RX = re.compile(r'\bname=["\']([^"\']+)["\']')
_DSML_STRING_RX = re.compile(r'\bstring=["\']true["\']', re.I)


def _dsml_call(raw: str) -> dict | None:
    """DeepSeek 偶发的 DSML 工具标记 → 现有 JSON 工具调用；仍由下游白名单/审批把关。"""
    if "DSML" not in raw:
        return None
    m = _DSML_INVOKE_RX.search(raw)
    if not m:
        return None
    name, body = html.unescape(m.group(1)), m.group(2)
    params = list(_DSML_PARAM_RX.finditer(body))
    args = {}
    if params:
        for p in params:
            key = _DSML_NAME_RX.search(p.group(1))
            if not key:
                continue
            text = html.unescape(p.group(2).strip())
            if _DSML_STRING_RX.search(p.group(1)):
                value = text
            else:
                try:
                    value = json.loads(text)
                except json.JSONDecodeError:
                    value = text
            args[html.unescape(key.group(1))] = value
    elif body.strip():
        try:
            parsed = json.loads(body.strip())
            if isinstance(parsed, dict):
                args = parsed
        except json.JSONDecodeError:
            pass
    return {"tool": name, "args": args, "say": "调用 " + name}


def _agent_out(out: dict) -> dict:
    """兼容 DeepSeek 的 args JSON 字符串、嵌套 args 与 name/arguments 原生包装。"""
    if not isinstance(out, dict) or not out.get("tool"):
        return out
    name = out.get("tool")
    args = out.get("args", {})
    say = out.get("say") or ""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            args = {}
    if isinstance(args, dict) and name == "tool" and (args.get("name") or args.get("tool")):
        name = args.get("name") or args.get("tool")
        say = args.get("say") or say
        args = args.get("arguments", args.get("args", {}))
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            args = {}
    if isinstance(args, dict) and isinstance(args.get("args"), dict):
        say = args.get("say") or say
        args = args["args"]
    return {**out, "tool": name, "args": args if isinstance(args, dict) else {}, "say": say}


def _llm_json(msgs: list) -> dict:
    """LLM → dict（工具调用或最终回复）；两次 JSON 解析失败则把末次原文当回复。

    thinking=False：协议/决策类调用关闭思考——glm-5.3-flash 思考输出可达千字，
    每步 20-40s；关思考实测约减半且 JSON 协议决策质量不受影响。
    """
    raw = ""
    for attempt in range(2):
        try:
            raw = ai.chat(msgs, max_tokens=6000, temperature=0.3, thinking=False, json_mode=True)
        except RuntimeError as ex:
            # DeepSeek Flash 偶发 content 为空；给一次自动重试，不能让半截任务直接结束。
            if attempt == 0 and "空内容" in str(ex):
                continue
            raise
        dsml = _dsml_call(raw)
        if dsml:
            return _agent_out(dsml)
        try:
            out = ai._extract_json(raw)
            if isinstance(out, dict):
                return _agent_out(out)
        except (ValueError, json.JSONDecodeError):
            # DeepSeek 有时把多个 JSON 工具调用并列在一条回复里。顺序执行第一个合法调用，
            # 工具结果回到历史后再决策下一步；不能把整段当成最终答复而提前结束任务。
            try:
                start = raw.find("{")
                if start < 0:
                    raise ValueError("没有 JSON")
                out, _end = json.JSONDecoder().raw_decode(raw[start:])
                if isinstance(out, dict) and out.get("tool"):
                    return _agent_out(out)
            except (ValueError, TypeError, json.JSONDecodeError):
                pass
    return {"reply": ai._strip_md_fence(raw) or "（AI 返回了无法解析的空内容）"}


def _msg_pair(m: dict, since: str = "") -> list:
    """一条会话消息 → 送给 LLM 的 1–2 条消息。工具调用还原成「助手说要调什么 → 工具
    返回什么」两条（此前只给结果，AI 看不见自己之前的判断，等于每步失忆）；harness
    自己写的提示（note=True）以系统口吻给；最终回复还原成 {"reply": …} 的协议原样。

    since=本轮开始时刻：早于它的消息是**历史记录**，前缀里带上发生时间。真模型实测
    （2026-11-24，用户升级后第一次点「整理收件箱」）：AI 看见历史里四天前"批次进行中
    4/11"的旧卡片，一个工具不调就答复"批次已在后台运行，无需操作"——其实什么都没在跑。"""
    role = m.get("role")
    ts = str(m.get("ts") or "")
    past = bool(since) and bool(ts) and ts < since
    mark = "历史记录 %s｜" % ts[5:] if past else ""      # →「历史记录 11-20 15:55｜…」
    if role == "user":
        return [{"role": "user", "content": ("〔%s用户消息〕" % mark if past else "")
                                         + str(m.get("content") or "")}]
    if role == "assistant":
        if m.get("note"):
            return [{"role": "user", "content": "〔%s系统提示〕" % mark + str(m.get("content") or "")}]
        return [{"role": "assistant",
                 "content": json.dumps({"reply": str(m.get("content") or "")}, ensure_ascii=False)}]
    if role == "tool":
        name, say, result = str(m.get("name") or ""), str(m.get("say") or ""), str(m.get("result") or "")
        if m.get("note"):
            return [{"role": "user", "content": "〔%s系统通知〕%s\n%s" % (mark, say, result)}]
        if name.startswith("/"):   # 斜杠命令：本地直接执行，不经 LLM；查询类命令前已有用户气泡
            lead = [{"role": "user", "content": ("〔%s用户消息〕" % mark if past else "") + name}] \
                if name in ("/new", "/clear", "/compact") else []
            return lead + [{"role": "user", "content": "〔%s命令结果 %s（%s）〕\n%s" % (
                mark, name, "成功" if m.get("ok") else "失败", result)}]
        args = m.get("args") if isinstance(m.get("args"), dict) else {}
        tag = "用户拒绝执行" if m.get("approved") is False else ("失败" if m.get("ok") is False else "成功")
        return [{"role": "assistant", "content": json.dumps(
                    {"tool": name, "args": args, "say": say}, ensure_ascii=False)},
                {"role": "user", "content": "〔%s工具结果 %s（%s）〕\n%s" % (mark, name, tag, result)}]
    return []


def _history_msgs(since: str = "") -> list:
    """会话消息 → OpenAI 消息数组。summary（压缩摘要）常驻最前；其余从新往旧装，
    条数 ≤ _SEND_HISTORY 且总字符 ≤ _HISTORY_CHARS；用户最近一条请求若被挤出窗口
    则置顶重申——长任务里 AI 不能忘了自己在干什么。since 见 _msg_pair。"""
    with _lock:
        msgs = list(_active_session()["messages"])
    out = []
    summary = next((m for m in reversed(msgs) if m.get("role") == "summary"), None)
    if summary:
        out.append({"role": "user",
                    "content": "〔以下是本会话此前的内容摘要（更早日志已压缩），接续工作时以此为背景〕\n"
                               + str(summary.get("content") or "")})
    window, used, count = [], 0, 0
    for m in reversed(msgs):
        if m.get("role") == "summary":
            continue
        pair = _msg_pair(m, since)
        if not pair:
            continue
        size = sum(len(p["content"]) for p in pair)
        if window and (count + len(pair) > _SEND_HISTORY or used + size > _HISTORY_CHARS):
            break
        window.append(m)
        count += len(pair)
        used += size
    last_user = next((m for m in reversed(msgs) if m.get("role") == "user"), None)
    if last_user is not None and not any(last_user is m for m in window):
        out.append({"role": "user", "content": "〔用户当前的请求（此前已发出，原样重申，不是新指令）〕\n"
                                               + str(last_user.get("content") or "")})
    for m in reversed(window):
        out.extend(_msg_pair(m, since))
    return out


def _turn(wake: str = "", expect_tools: bool = False, verify: bool = True) -> None:
    """一个 agent 回合（后台线程）：循环「LLM 决策 → 执行工具 → 结果回填」直到 LLM
    给出最终回复 / 达到预算 / 被用户停止。wake 非空＝被系统唤醒（后台梳理批次结束），
    这段话作为一次性指令附在历史之后、不落盘。
    expect_tools：本轮由自动化任务发出（动作请求），给出最终回复前必须至少调用一次工具；
    verify：启用"没核实就断言现状"的打回（被系统唤醒的汇报回合关掉——它本来就该直接汇报）。"""
    global _pending_decision
    tools_used = 0
    active = 0.0            # 活跃用时（LLM＋工具；不含 wait 与审批等待）
    wake_left = wake
    since = _now()          # 本轮开始时刻：早于它的会话消息在历史里标成「历史记录」
    with _lock:
        had_tools = any(m.get("role") == "tool" for m in _active_session()["messages"])
    tools_now, nudged = 0, False   # 本轮已执行的工具数；"没核实就断言现状"是否已打回过
    empty_replies = 0              # DeepSeek 偶发 {} / {"reply":""}：空回复不能当成任务完成
    try:
        while True:
            if _state["stop"]:
                _append({"role": "assistant", "note": True, "content": "（已按你的要求停止。）"})
                return
            if active > _TURN_ACTIVE_LIMIT:
                _append({"role": "assistant", "note": True,
                         "content": "（这一轮已连续工作 %d 分钟，先停在这里——回复「继续」我接着做。）"
                                    % (_TURN_ACTIVE_LIMIT // 60)})
                return
            _set_activity("思考中…")
            t0 = time.time()
            seen = _state["notices"]
            msgs = [{"role": "system", "content": _system_prompt()}] + _history_msgs(since)
            if wake_left:
                msgs.append({"role": "user", "content": wake_left})
                wake_left = ""
            out = _llm_json(msgs)
            active += time.time() - t0
            if _state["stop"]:   # LLM 调用期间用户点了停止：这次结果一律不采纳（回复与工具调用同理）
                _append({"role": "assistant", "note": True, "content": "（已按你的要求停止。）"})
                return
            reply = str(out.get("reply") or "").strip()
            name = str(out.get("tool") or "").strip()
            if not name and _state["notices"] != seen:
                # 思考期间后台批次结束了：这次请求没看到那条通知，不能就这么收尾——
                # 带上唤醒指令再走一步（轻量批次几十毫秒就完，必然撞上；界面冒烟抓出）
                wake_left = _WAKE
                continue
            if not name and not reply:
                empty_replies += 1
                if empty_replies <= 2:
                    wake_left = ("你上一条是空回复，不能据此结束任务。请继续完成用户当前请求："
                                 "需要操作就输出一个合法工具调用；确认全部完成后才输出带具体内容的 reply。")
                    continue
                reply = "模型连续返回空回复，本轮已停止。请重试，或在模型下拉中换用其他模型。"
            else:
                empty_replies = 0
            if not name:
                if (verify and tools_now == 0 and not nudged
                        and (expect_tools or (had_tools and _CLAIM_RX.search(reply)))):
                    # 一个工具没调就下结论（真模型实测：凭历史里"进行中"的旧卡片答复
                    # "批次已在后台运行"）——这条回复不采纳，要求先查现状；只打回一次
                    nudged = True
                    wake_left = _NUDGE
                    continue
                _append({"role": "assistant", "content": reply or "（空回复）"})
                return
            spec = TOOLS.get(name)
            args = out.get("args") if isinstance(out.get("args"), dict) else {}
            say = str(out.get("say") or "").strip()[:300]
            if spec is None:
                tools_used += 1
                _append({"role": "tool", "name": name, "args": args, "ok": False,
                         "approved": None, "say": say,
                         "result": "未知工具：%s（只能用清单里的工具名）" % name[:60]})
                continue
            if name not in _FREE_TOOLS:   # 等待/查进度不占预算，否则轮询几下就逼停
                tools_used += 1
                if tools_used > _MAX_TOOLS:
                    _append({"role": "assistant", "note": True,
                             "content": "（已达到单回合 %d 次工具调用上限，先停在这里——回复「继续」我接着做。）"
                                        % _MAX_TOOLS})
                    return
            approved = True
            if spec["write"] and not _state["full_access"]:   # 完全访问模式：写工具直接执行
                with _lock:
                    _state["pending"] = {"call_id": "c%d" % int(time.time() * 1000),
                                         "name": name, "args": args, "say": say}
                    _state["activity"] = "等待你确认：%s" % name
                _pending_ev.clear()
                _pending_decision = False
                ok_wait = _pending_ev.wait(180)   # 3 分钟无响应视为拒绝
                with _lock:
                    _state["pending"] = None
                approved = bool(ok_wait and _pending_decision)
                if not approved:
                    why = "" if ok_wait else "（确认超时）"
                    _append({"role": "tool", "name": name, "args": args, "ok": False,
                             "approved": False, "say": say,
                             "result": "用户拒绝了这次操作" + why})
                    continue
            tools_now += 1   # 真的去查了/做了（无论成败），之后的结论算核实过
            _set_activity("等待中…" if name == "wait" else "执行 %s…" % name)
            t0 = time.time()
            try:
                result = str(spec["fn"](**args))
                _append({"role": "tool", "name": name, "args": args, "ok": True,
                         "approved": approved if spec["write"] else None, "say": say,
                         "result": _cap(result, spec.get("cap", _RESULT_CAP))})
            except Exception as ex:   # 工具失败回填，由 LLM 决定重试还是解释
                _append({"role": "tool", "name": name, "args": args, "ok": False,
                         "approved": approved if spec["write"] else None, "say": say,
                         "result": _cap("执行失败：%s" % ex)})
            if name != "wait":
                active += time.time() - t0
    except Exception as ex:   # LLM/网络异常：回合以错误收尾，不得卡死 running
        _state["turn_error"] = str(ex)[:500]
        _append({"role": "assistant", "note": True,
                 "content": "⚠ 这一轮出错了：%s\n（可重试，或检查「AI 设置」）" % str(ex)[:300]})
    finally:
        with _lock:
            _state["running"] = False
            _state["activity"] = ""
            _state["stop"] = False
        _persist()


# ================================================================ 对外入口（路由调用）

def _check_busy(action: str) -> None:
    """回合/压缩进行中禁止会话管理操作（锁内调用）。"""
    if _state["running"]:
        raise ValueError("AI 正在处理消息，完成后才能" + action)
    if _state["compacting"]:
        raise ValueError("正在压缩会话，稍候再" + action)


def send(text: str) -> dict:
    """用户发一条消息并启动回合；running/compacting 中抛 ValueError。
    斜杠命令（/tasks 等）在此拦截：本地直接执行、不要求配置 AI。"""
    text = str(text or "").strip()
    if not text:
        raise ValueError("消息不能为空")
    with _lock:
        _check_busy("发送消息")
    if text.startswith("/"):
        return _run_command(text)
    if not (config.ai_cfg()["base_url"] and config.ai_cfg()["model"]):
        raise ValueError("请先在「AI 设置」中配置 Base URL 与模型")
    # 文本与某个自动化任务的提示词逐字相同 → 本轮是动作请求：给出最终回复前必须先动工具
    expect = any(str(m.get("prompt") or "") == text for m in _load_macros())
    with _lock:
        sess = _active_session()
        _state["running"] = True
        _state["turn_error"] = ""
        _state["stop"] = False
        sess["messages"].append({"role": "user", "content": text[:4000], "ts": _now()})
        if not sess["title"]:
            sess["title"] = text[:24]
        _touch(sess)
    threading.Thread(target=_turn, kwargs={"expect_tools": expect}, daemon=True, name="ai-chat").start()
    return snapshot_state()


def approve(allow: bool) -> dict:
    """响应写操作确认；无待确认项抛 ValueError。"""
    with _lock:
        if not _state["running"] or not _state["pending"]:
            raise ValueError("当前没有待确认的操作")
    global _pending_decision
    _pending_decision = bool(allow)
    _pending_ev.set()
    return snapshot_state()


def stop() -> dict:
    """用户点「停止」：置停止标志并唤醒可能在等的确认卡；当前这一步（LLM 调用/工具）
    做完即收尾——在途的 LLM 请求无法中断，最多再等它返回。"""
    global _pending_decision
    with _lock:
        if not _state["running"]:
            raise ValueError("当前没有正在进行的回合")
        _state["stop"] = True
        _state["activity"] = "正在停止…"
        if _state["pending"]:
            _pending_decision = False
            _pending_ev.set()
            _state["pending"] = None
    return snapshot_state()


def active_session_id() -> str:
    with _lock:
        return _state["active"]


def activity_snapshot() -> dict:
    """顶栏「✨ AI 助手」徽标用的轻量快照（不含消息正文，可高频轮询）：chat=对话回合进行中；
    pending=等你确认；activity=此刻在干什么；count/session=当前会话的消息数与 id
    （前端据此算"抽屉关着期间新增了几条"）。后台梳理批次进度由路由另附 ai.sort_brief()。"""
    with _lock:
        sess = _active_session()
        return {"chat": bool(_state["running"]), "pending": bool(_state["pending"]),
                "activity": _state["activity"] if _state["running"] else "",
                "count": len(sess["messages"]), "session": sess["id"]}


def active_session_id() -> str:
    with _lock:
        return _state["active"]


# 被后台批次结束唤醒时给 LLM 的一次性指令（不落盘）
_WAKE = ("〔系统唤醒〕后台梳理批次刚刚结束，完整结果见上一条「系统通知」。请按用户原先的要求汇报："
         "逐篇说明归入的主题、生成的详解文件、登记情况。注意：总索引与题录已由梳理器逐篇自动登记，"
         "**不要重复补登记**；只归位（light_ids）的条目若合适，用 append_file 给该主题 内容简介.md "
         "末尾追加一节书籍简介即可。失败或需人工处理的条目——能用现有工具自行收尾的"
         "（再次 sort_inbox、move_path、append_file、create_topic 等）就接着做完再汇报；"
         "确实处理不了的说明原因和建议。")

# 没调用任何工具就描述库的现状 → 打回一次时附的话；_CLAIM_RX 用来认出"像是在断言现状"的回复
_NUDGE = ("〔系统提示〕你这一轮还没有调用任何工具，却描述了文献库的当前状态。对话里标着"
          "「历史记录」的内容都带着发生时间，是过去某一刻的情况，可能早已过期（例如历史里的"
          "「进行中」「已完成 4/11」）。请现在就用工具核实现状——梳理批次是否在跑用 sort_status，"
          "收件箱里有什么用 list_inbox——再按用户的要求执行或回答。")
_CLAIM_RX = re.compile(r"进行中|后台|正在|已完成\s*\d|批次|排队|梳理中|运行中")


def on_sort_done(status: dict, sid: str = "") -> None:
    """梳理批次结束回调（ai._worker 线程调用）：结果卡落回**发起**会话；该会话正是
    当前会话且空闲时，自动起一回合向用户汇报——Zcode 后台任务「结束即唤醒」的语义。
    此前 AI 启动批次后说句"继续轮询"回合就结束了，再没人汇报（11-20 实录）。"""
    try:
        text = _t_sort_status()
    except Exception as ex:
        text = "批次状态读取失败：%s" % ex
    jobs = status.get("jobs") or []
    card = {"role": "tool", "name": "sort_inbox", "args": {}, "note": True,
            "ok": any(j.get("ok") for j in jobs), "approved": None,
            "say": "后台梳理批次已结束（系统通知）", "result": _cap(text)}
    wake_up = False
    with _lock:
        sess = _session(sid)
        _append_to(sess, card)
        _state["notices"] += 1        # 回合若正在思考，给出最终回复前会发现"有新通知"而不肯收尾
        _persist()
        if (sess["id"] == _state["active"] and not _state["running"]
                and not _state["compacting"]
                and config.ai_cfg()["base_url"] and config.ai_cfg()["model"]):
            _state["running"] = True
            _state["turn_error"] = ""
            _state["stop"] = False
            wake_up = True
    if wake_up:
        threading.Thread(target=_turn, kwargs={"wake": _WAKE, "verify": False}, daemon=True,
                         name="ai-chat-wake").start()


def set_full_access(on: bool) -> dict:
    """完全访问模式开关：开启后写工具免逐条确认直接执行（护栏仍在——
    工具白名单、库内路径、无删除/移动类工具）。可随时关；运行中也可切。"""
    with _lock:
        _state["full_access"] = bool(on)
        _persist()
    return snapshot_state()


def new_session() -> dict:
    """新建空会话并切换为当前。"""
    with _lock:
        _check_busy("新建会话")
        s = _blank_session()
        _state["sessions"].insert(0, s)
        _state["sessions"] = _state["sessions"][:_SESSIONS_CAP]
        _state["active"] = s["id"]
        _persist()
    return snapshot_state()


def switch_session(sid: str) -> dict:
    """切换当前会话。"""
    sid = str(sid or "").strip()
    with _lock:
        _check_busy("切换会话")
        if sid not in {s["id"] for s in _state["sessions"]}:
            raise ValueError("会话不存在: " + sid[:40])
        _state["active"] = sid
        _persist()
    return snapshot_state()


def delete_session(sid: str) -> dict:
    """删除会话；删的是当前会话则切到最近一个（没有则空态，下次发送自动新建）。"""
    sid = str(sid or "").strip()
    with _lock:
        _check_busy("删除会话")
        _state["sessions"] = [s for s in _state["sessions"] if s["id"] != sid]
        if _state["active"] == sid:
            _state["active"] = _state["sessions"][0]["id"] if _state["sessions"] else ""
        _persist()
    return snapshot_state()


# ---------------------------------------------------------------- 自动化任务（2026-11-13，用户需求：常用提示词一键执行）

_MACRO_CAP = 30

# 内置「整理收件箱」：按 agent 工具链写成可执行步骤。
# 2026-11-23 重写：旧版第 2 步写着"拿不准的…等我确认后再继续"、第 4 步要求"反复查询进度直到结束"，
# 而每回合只有 6 次工具预算且没有等待手段——AI 必然半途而废。现在批次结束由系统唤醒汇报。
_SORT_MACRO_PROMPT = (
    "梳理收件箱全部待整理文献，按以下步骤执行：\n"
    "1. 先调用 list_inbox 查看条目与主题提示（hint）——必须真的调用，不要根据对话历史判断"
    "收件箱内容或批次是否已在运行（历史里的\"进行中\"都是过去的记录）；若提示子文件夹里还有"
    "未登记的 PDF，先用 move_path 把它们移到 _文献收件箱/ 顶层，再 list_inbox 一次；\n"
    "2. 没有 hint 的条目：用 list_topics 查各主题收录判据判断主题（必要时 read_pdf 看首页），"
    "拿得准的通过 sort_inbox 的 hints 参数一并指定；拿不准的交给梳理器按内容判断，最后汇报时说明理由，"
    "不要停下来等确认；\n"
    "3. 启动梳理（一次 sort_inbox 全部启动，梳理器一次只能跑一个批次）：普通论文/综述 depth=full；"
    "专著、教材、整本书、多卷书把条目 id 放进 light_ids（只归位、不写详解），被叫醒后用 append_file "
    "给该主题内容简介末尾追加一节书籍简介（总索引行与题录梳理器已自动登记，不要重复补）；\n"
    "4. 批次在后台运行，结束后系统会自动叫你汇报：启动后告诉用户「已启动，完成后自动汇报」即可结束，"
    "不要空转轮询；\n"
    "5. 被叫醒后汇报：每篇归入的主题、生成的详解文件、登记情况；失败或需人工处理的条目，"
    "能用现有工具收尾的就做完再汇报。压缩包（已解压）、__MACOSX 这类非文献杂物确认无用后用 "
    "trash_path 移入回收站（可撤销）；PDF 等文献即使疑似重复或扫描残片也不要自行回收，"
    "照常归位并在汇报里列出，由用户决定。")
_SORT_MACRO_PROMPT_OLD = (
    "梳理收件箱全部待整理文献，按以下步骤执行：\n"
    "1. 先 list_inbox 查看条目与各条主题提示（hint），顺带确认有无该跳过的；\n"
    "2. 对没有 hint 的条目，用 list_topics 查各主题收录判据，判断每篇最合适的主题；"
    "实在拿不准的单独列出来说明理由，等我确认后再继续；\n"
    "3. 调 sort_inbox 启动完整梳理批次（depth=full，全部条目）；\n"
    "4. 批次启动后反复用 sort_status 查询进度直到结束；\n"
    "5. 汇报结果：每篇归入的主题、生成的详解文件、总索引登记情况，以及失败或需人工处理的项目。")


def _macros_file() -> Path:
    return config.desktop_data_dir() / "ai_macros.json"


def _save_macros(macros: list) -> None:
    fp = _macros_file()
    fp.parent.mkdir(parents=True, exist_ok=True)
    tmp = fp.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"macros": macros}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, fp)


def _load_macros() -> list:
    """读宏任务；内置「整理收件箱」缺失自动补种（可编辑提示词、不可删）。"""
    fp = _macros_file()
    macros = []
    if fp.is_file():
        try:
            doc = json.loads(fp.read_text(encoding="utf-8"))
            macros = [m for m in (doc.get("macros") or [])
                      if isinstance(m, dict) and str(m.get("prompt") or "").strip()]
        except (OSError, ValueError):
            macros = []
    dirty = False
    if not any(m.get("id") == "m-sort-inbox" for m in macros):
        macros.insert(0, {"id": "m-sort-inbox", "name": "整理收件箱",
                          "prompt": _SORT_MACRO_PROMPT, "builtin": True,
                          "created": _now(), "updated": _now()})
        dirty = True
    for m in macros:   # 仍是旧版内置提示词的（用户没改过）→ 升级；用户改过的一个字不动
        if m.get("id") == "m-sort-inbox" and m.get("prompt") == _SORT_MACRO_PROMPT_OLD:
            m["prompt"], m["updated"] = _SORT_MACRO_PROMPT, _now()
            dirty = True
    if dirty:
        _save_macros(macros)
    return macros[:_MACRO_CAP]


def macro_save(mid, name, prompt) -> dict:
    """新建（mid 空）或更新自动化任务。"""
    name = str(name or "").strip()[:60]
    prompt = str(prompt or "").strip()[:4000]
    if not name:
        raise ValueError("任务名不能为空")
    if not prompt:
        raise ValueError("提示词不能为空")
    with _lock:
        _check_busy("保存自动化任务")
        macros = _load_macros()
        if str(mid or "").strip():
            for m in macros:
                if m.get("id") == str(mid).strip():
                    m["name"], m["prompt"], m["updated"] = name, prompt, _now()
                    _save_macros(macros)
                    return dict(m)
            raise ValueError("任务不存在: " + str(mid))
        if len(macros) >= _MACRO_CAP:
            raise ValueError("自动化任务数已达 %d 上限" % _MACRO_CAP)
        m = {"id": "m" + datetime.now().strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:4],
             "name": name, "prompt": prompt, "builtin": False,
             "created": _now(), "updated": _now()}
        macros.append(m)
        _save_macros(macros)
        return dict(m)


def macro_remove(mid) -> bool:
    """删除自动化任务；内置任务（整理收件箱）不可删——它是最常用入口。"""
    with _lock:
        _check_busy("删除自动化任务")
        macros = _load_macros()
        keep = [m for m in macros if not (m.get("id") == str(mid or "").strip() and not m.get("builtin"))]
        if len(keep) == len(macros):
            raise ValueError("内置任务不可删除（可编辑其提示词）")
        _save_macros(keep)
    return True


# ---------------------------------------------------------------- 压缩（zcode /compact 模式）

_COMPACT_MIN = 6        # 消息少于此数不值得压
_COMPACT_KEEP = 4       # 压缩后保留的最近消息条数
_COMPACT_TRANSCRIPT = 20000   # 送入摘要的对话文本上限（取尾部）


def compact() -> dict:
    """把当前会话历史压成 LLM 摘要＋最近几条；摘要常驻上下文头部。

    同步 LLM 调用（thinking 关闭，数秒级），路由层须放线程池；与回合互斥。
    """
    with _lock:
        _check_busy("压缩会话")
        sess = _active_session()
        msgs = [m for m in sess["messages"] if m.get("role") != "summary"]
        if len(msgs) < _COMPACT_MIN:
            raise ValueError("会话只有 %d 条消息，还不用压缩（≥%d 条才有意义）" % (len(msgs), _COMPACT_MIN))
        _state["compacting"] = True
    try:
        lines = []
        for m in msgs:
            tag = {"user": "用户", "assistant": "助手"}.get(m.get("role"))
            if m.get("role") == "tool":
                tag = "工具%s(%s)" % (m.get("name") or "", "成功" if m.get("ok") else "失败/拒绝")
            body = str(m.get("content") or m.get("result") or "")[:1500]
            lines.append("【%s】%s" % (tag or m.get("role"), body))
        transcript = "\n".join(lines)[-_COMPACT_TRANSCRIPT:]
        prompt = [
            {"role": "system",
             "content": "你是会话压缩器。把科研文献库助手与用户的对话压缩成一份结构化摘要，"
                        "供助手之后接续工作使用。只输出摘要本身（markdown 小节），不要解释。"},
            {"role": "user", "content": "\n".join([
                "压缩以下对话，结构固定为：",
                "## 任务背景（用户目标）",
                "## 已完成操作（写操作与结果，含被拒绝的）",
                "## 关键发现（文献/路径/数值结论，保留可定位的文件名与主题名）",
                "## 未决事项（用户还没做完或待确认的）",
                "控制在 600 字内，宁实勿虚。",
                "",
                transcript,
            ])},
        ]
        raw = ai.chat(prompt, max_tokens=2000, temperature=0.2, thinking=False)
        summary = ai._strip_md_fence(raw)[:3000]
        with _lock:
            sess = _active_session()
            sess["messages"] = ([{"role": "summary", "content": summary, "ts": _now()}]
                                + sess["messages"][-_COMPACT_KEEP:])
            _touch(sess)
            _persist()
    finally:
        with _lock:
            _state["compacting"] = False
    return snapshot_state()
