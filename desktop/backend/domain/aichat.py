"""backend/domain/aichat.py — AI 对话式文献库助手（简化版 zcode，2026-11-10）。

把「按钮触发批次梳理」升级为对话式 agent：用户自然语言指挥，LLM 通过
JSON 协议决定调用哪个工具（读类直接执行；写类挂起等用户在前端点
「允许/拒绝」），结果回填继续循环，直到 LLM 给出最终回复。

- 回合在 daemon 线程执行（仿 refs.start_enrich 先例）；前端 1.2s 轮询
  GET /api/ai/chat 渲染消息流/工具卡/确认卡/梳理进度卡。
- 工具全部复用现有域函数（scanner/pdftext/refs/inbox/ai），路径安全走
  safepath.safe_realpath；不提供删除/移动类工具。
- 会话管理（2026-11-11，harness 化）：多会话持久化 data/desktop/ai_chat.json
  （{sessions:[{id,title,created,updated,messages}], active}，旧 {messages}
  格式自动迁移）；compact() 把当前会话压成 LLM 摘要＋最近几条（zcode 的
  /compact 模式），摘要作为 role=summary 消息常驻上下文头部。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from backend import config, safepath
from backend.domain import ai, data, inbox, pdftext, refs, scanner

_lock = threading.RLock()          # 可重入：_append 持锁内可能再读状态
_pending_ev = threading.Event()    # 审批信号
_pending_decision = False          # 审批结果（approve() 写，_turn 读）
_MAX_TOOLS = 6                     # 单回合工具调用上限（防死循环烧 token；检索类 2-3 次足够）
_SEND_HISTORY = 24                 # 送入 LLM 的最近消息条数（summary 之外）
_RESULT_CAP = 4000                 # 单个工具结果送入上下文的字符上限（瘦身：上下文越长推理越慢）
_PERSIST_CAP = 200                 # 单会话落盘消息上限
_SESSIONS_CAP = 40                 # 会话数上限（超出丢弃最旧）

# 全局状态：sessions=多会话（新→旧）；running/pending/turn_error 回合瞬时态；
# compacting=压缩中（与 running 互斥）；full_access=完全访问（写工具免逐条确认）。
_state: dict = {"sessions": [], "active": "", "running": False,
                "pending": None, "turn_error": "", "compacting": False,
                "full_access": False}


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
                "macros": [{"id": m.get("id"), "name": m.get("name"),
                            "prompt": m.get("prompt"), "builtin": bool(m.get("builtin"))}
                           for m in _load_macros()]}


def _append(msg: dict) -> None:
    with _lock:
        sess = _active_session()
        sess["messages"].append({**msg, "ts": _now()})
        _touch(sess)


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
    return _cap("收件箱 %d 条：\n" % len(lines) + "\n".join(lines))


def _t_read_pdf_head(rel: str = "", pages: int = 3, **_) -> str:
    path = str(rel or "").strip().replace("\\", "/")
    full = safepath.safe_realpath(path)
    if not full or not os.path.isfile(full) or not full.lower().endswith(".pdf"):
        raise ValueError("PDF 路径非法或不存在（须为库内相对路径，如 文献PDF/01_主题/xxx.pdf）")
    try:
        n = max(1, min(10, int(pages)))
    except (TypeError, ValueError):
        n = 3
    pages_list = pdftext.load_cached(scanner._rel(full), full) or []
    if not pages_list:
        raise ValueError("PDF 无文本层（扫描版）或读取失败")
    text = "\n\n".join("〔第 %d 页〕\n%s" % (i + 1, p) for i, p in enumerate(pages_list[:n]) if p)
    if not text.strip():
        raise ValueError("前 %d 页无文本" % n)
    return _cap(text, 12000)


def _t_read_md(path: str = "", **_) -> str:
    path = str(path or "").strip()
    full = safepath.safe_realpath(path)
    if not full or not os.path.isfile(full) or not full.lower().endswith(".md"):
        raise ValueError("md 路径非法或不存在（须为库内相对路径，如 文献PDF/01_主题/内容简介.md）")
    return _cap(Path(full).read_text(encoding="utf-8", errors="replace"), 16000)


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
        if j.get("error"):
            line += " ✗%s" % j["error"][:120]
        lines.append("· " + line)
    return _cap("\n".join(lines))


def _t_sort_inbox(ids=None, depth: str = "full", **_) -> str:
    eids = None
    if isinstance(ids, list) and ids:
        eids = [str(x) for x in ids if str(x or "").strip()]
        if not eids:
            raise ValueError("ids 为空列表")
    if depth not in ("full", "light"):
        depth = "full"
    st = ai.start_sort(eids, depth)   # 未配置/收件箱空/批次进行中 → 抛 ValueError
    return "梳理批次已启动（%d 篇，%s模式）。逐篇处理需时间，可用 sort_status 查询进度，" \
           "结束后告知用户结果即可。" % (st.get("total", 0), "完整" if depth == "full" else "轻量")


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


# 工具注册表：write=True 需前端确认后才执行
TOOLS: dict = {
    "search_library": {"desc": "全库检索（md 全文＋文件名＋PDF 正文），参数 query",
                       "params": "query", "write": False, "fn": _t_search_library},
    "list_topics": {"desc": "列出全部主题文件夹＋各主题收录判据＋PDF 计数",
                    "params": "无", "write": False, "fn": _t_list_topics},
    "list_inbox": {"desc": "列出收件箱待梳理条目（id/题名/题录/有无PDF/hint）",
                   "params": "无", "write": False, "fn": _t_list_inbox},
    "read_pdf_head": {"desc": "读库内 PDF 前几页文本（路径来自检索结果）",
                      "params": "rel（库内相对路径）, pages=3", "write": False, "fn": _t_read_pdf_head},
    "read_md": {"desc": "读库内 md 文件（总索引/内容简介/详解等）",
                "params": "path（库内相对路径）", "write": False, "fn": _t_read_md},
    "refs_lookup": {"desc": "按 PDF 文件名或 DOI 查结构化题录",
                    "params": "key", "write": False, "fn": _t_refs_lookup},
    "sort_status": {"desc": "查询梳理批次进度（sort_inbox 启动后轮询用）",
                    "params": "无", "write": False, "fn": _t_sort_status},
    "sort_inbox": {"desc": "启动 AI 梳理批次：归类/重命名/挪库/（完整模式）写详解/登记索引",
                   "params": "ids=[]（空=全部收件箱条目）, depth=full|light", "write": True, "fn": _t_sort_inbox},
    "set_hint": {"desc": "设置收件箱条目的主题提示（梳理时优先遵循）",
                 "params": "id, hint", "write": True, "fn": _t_set_hint},
    "add_doi": {"desc": "按 DOI 从 Crossref 拉权威题录在收件箱建档（无 PDF）",
                "params": "doi", "write": True, "fn": _t_add_doi},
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
                                               "【写操作，需用户确认】" if t["write"] else "")
                           for name, t in TOOLS.items())
    try:
        topics = "、".join(inbox.topic_dirs()) or "（暂无）"
        inbox_n = inbox.count()
    except Exception:
        topics, inbox_n = "（未知）", 0
    return "\n".join([
        "你是科研文献库「%s」的管理助手（今天是 %s）。库内有主题文件夹（文献PDF/ 下）与"
        "收件箱（新文献中转站，当前 %d 条），还有一个手动待办清单。用户会用自然语言让你"
        "查文献、管理收件箱、梳理归档、管理待办。" % (
            Path(str(config.library_root())).name, datetime.now().strftime("%Y-%m-%d"), inbox_n),
        "主题列表：" + topics + "（各主题的收录判据可用 list_topics 查询，不必记）",
        "",
        "## 工具协议（严格 JSON，不要输出其他任何文字）",
        "想调用工具时输出：{\"tool\": \"工具名\", \"args\": {…}, \"say\": \"一句话说明你要做什么\"}",
        "拿到工具结果后继续下一步；能回答用户时输出：{\"reply\": \"给用户看的最终回复（markdown）\"}",
        "每次只调用一个工具。",
        "",
        "## 可用工具",
        tool_lines,
        "",
        "## 准则",
        "1. 先用工具核实再回答：文献数量、收件箱内容、题录信息一律查了再说，不凭记忆编造。",
        "2. 梳理挪库（sort_inbox）是写操作，执行前先用 say 说明理由；用户拒绝就停，改为给出建议。",
        "3. 用户让你\"梳理/归档/清理收件箱\"时：先 list_inbox 了解条目，再调 sort_inbox；"
        "不确定归入哪个主题时先 list_topics 看判据或问用户。",
        "4. 待办管理：先 list_tasks 看清单再动手；批量勾选/删除前在 say 里说明要动哪些"
        "（如\"清理 3 月前已完成的 5 条\"），让用户在确认卡上一目了然。",
        "5. 回复用中文、简洁务实（检索结果本身已含细节，回复给结论和可定位的文件名即可）；"
        "引用文献时给出文件名/主题等可定位信息。",
        "6. 与任务无关的闲聊或简单问题直接 reply，不调工具。",
    ])


# ================================================================ agent 回合

def _llm_json(msgs: list) -> dict:
    """LLM → dict（工具调用或最终回复）；两次 JSON 解析失败则把末次原文当回复。

    thinking=False：协议/决策类调用关闭思考——glm-5.3-flash 思考输出可达千字，
    每步 20-40s；关思考实测约减半且 JSON 协议决策质量不受影响。
    """
    raw = ""
    for _ in range(2):
        raw = ai.chat(msgs, max_tokens=6000, temperature=0.3, thinking=False)
        try:
            out = ai._extract_json(raw)
            if isinstance(out, dict):
                return out
        except (ValueError, json.JSONDecodeError):
            pass
    return {"reply": ai._strip_md_fence(raw) or "（AI 返回了无法解析的空内容）"}


def _history_msgs() -> list:
    """会话消息 → OpenAI 消息数组。summary（压缩摘要）常驻最前；其余取最近
    _SEND_HISTORY 条；工具结果映射为 user 角色。"""
    with _lock:
        sess = _active_session()
        msgs = sess["messages"]
    summary = None
    for m in msgs:
        if m.get("role") == "summary":
            summary = m   # 取最后一条摘要
    out = []
    if summary:
        out.append({"role": "user",
                    "content": "〔以下是本会话此前的内容摘要（更早日志已压缩），接续工作时以此为背景〕\n"
                               + str(summary.get("content") or "")})
    for m in msgs[-_SEND_HISTORY:]:
        if m.get("role") == "summary":
            continue
        if m.get("role") == "user":
            out.append({"role": "user", "content": str(m.get("content") or "")})
        elif m.get("role") == "assistant":
            out.append({"role": "assistant", "content": str(m.get("content") or "")})
        elif m.get("role") == "tool":
            tag = "成功" if m.get("ok") else "失败"
            if m.get("approved") is False:
                tag = "用户拒绝执行"
            out.append({"role": "user",
                        "content": "〔工具结果 %s（%s）〕\n%s" % (m.get("name"), tag, m.get("result") or "")})
    return out


def _turn() -> None:
    global _pending_decision
    tools_used = 0
    t0 = time.time()
    try:
        while True:
            if time.time() - t0 > 300:   # 回合总限 5 分钟（不含审批等待）
                _append({"role": "assistant",
                         "content": "（这一轮用时过长已中止——可把任务拆小些再试，或检查网络/API 速度）"})
                return
            out = _llm_json([{"role": "system", "content": _system_prompt()}] + _history_msgs())
            reply = str(out.get("reply") or "").strip()
            name = str(out.get("tool") or "").strip()
            if not name:
                _append({"role": "assistant", "content": reply or "（空回复）"})
                return
            spec = TOOLS.get(name)
            args = out.get("args") if isinstance(out.get("args"), dict) else {}
            say = str(out.get("say") or "").strip()[:300]
            if spec is None:
                _append({"role": "tool", "name": name, "args": args, "ok": False,
                         "approved": None, "say": say, "result": "未知工具：%s" % name[:60]})
                continue
            tools_used += 1
            if tools_used > _MAX_TOOLS:
                _append({"role": "assistant",
                         "content": "（已达到单回合 %d 次工具调用上限，基于现有信息作答）" % _MAX_TOOLS})
                return
            approved = True
            if spec["write"] and not _state["full_access"]:   # 完全访问模式：写工具直接执行
                with _lock:
                    _state["pending"] = {"call_id": "c%d" % int(time.time() * 1000),
                                         "name": name, "args": args, "say": say}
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
            try:
                result = str(spec["fn"](**args))
                _append({"role": "tool", "name": name, "args": args, "ok": True,
                         "approved": approved if spec["write"] else None, "say": say,
                         "result": _cap(result)})
            except Exception as ex:   # 工具失败回填，由 LLM 决定重试还是解释
                _append({"role": "tool", "name": name, "args": args, "ok": False,
                         "approved": approved if spec["write"] else None, "say": say,
                         "result": _cap("执行失败：%s" % ex)})
    except Exception as ex:   # LLM/网络异常：回合以错误收尾，不得卡死 running
        _state["turn_error"] = str(ex)[:500]
        _append({"role": "assistant", "content": "⚠ 这一轮出错了：%s\n（可重试，或检查「AI 设置」）" % str(ex)[:300]})
    finally:
        with _lock:
            _state["running"] = False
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
    with _lock:
        sess = _active_session()
        _state["running"] = True
        _state["turn_error"] = ""
        sess["messages"].append({"role": "user", "content": text[:4000], "ts": _now()})
        if not sess["title"]:
            sess["title"] = text[:24]
        _touch(sess)
    threading.Thread(target=_turn, daemon=True, name="ai-chat").start()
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

# 内置「整理收件箱」：按 agent 工具链写成可执行步骤（用户点名要更准确的提示词）
_SORT_MACRO_PROMPT = (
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
    if not any(m.get("id") == "m-sort-inbox" for m in macros):
        macros.insert(0, {"id": "m-sort-inbox", "name": "整理收件箱",
                          "prompt": _SORT_MACRO_PROMPT, "builtin": True,
                          "created": _now(), "updated": _now()})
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
