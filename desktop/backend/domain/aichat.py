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

import asyncio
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
from backend.domain import agent_tools, ai, ailib, data, inbox, pdftext, refs, scanner

_lock = threading.RLock()          # 可重入：_append 持锁内可能再读状态
_pending_ev = threading.Event()    # 审批信号
_pending_decision = False          # 审批结果（approve() 写，_turn 读）
_MAX_TOOLS = 40                    # 旧的单回合工具预算（SDK 版由 _MAX_TURNS 接管，保留常量供旧路径参考）
_MAX_TURNS = 40                    # SDK Runner 的 max_turns：模型决策轮次上限（防死循环烧 token）
_FREE_TOOLS = {"wait", "sort_status"}   # 等待/查进度不占预算（否则轮询几下就逼停）
_WAIT_MAX = 60                     # wait 单次最长秒数
_TURN_ACTIVE_LIMIT = 1800          # 回合活跃用时上限（LLM＋工具，不含等待/审批）
_SEND_HISTORY = 400                # 送入 LLM 的最近消息条数（summary 之外；一次工具调用占 2 条）
_HISTORY_CHARS = 600000            # 同上，字符预算
_HISTORY_GUARD = 0.75              # 超预算就自动压缩：估 token 接近模型窗口 75% 时先摘要再发
_PAST_TOOL_CHARS = 4000            # 历史回合的工具结果只留开头这么多
_REASONING_STORE = 4000            # 思考过程随消息留存的上限（回看用；超长的不值得占存储）
_RESULT_CAP = 8000                 # 单个工具结果送入上下文的字符上限（读类工具单独放宽）
_PERSIST_CAP = 200                 # 单会话落盘消息上限
_SESSIONS_CAP = 40                 # 会话数上限（超出丢弃最旧）

# 全局状态：sessions=多会话（新→旧）；running/pending/turn_error 回合瞬时态；
# compacting=压缩中（与 running 互斥）；full_access=完全访问（写工具免逐条确认）；
# stop=用户请求停止当前回合；activity=此刻在干什么（前端 busy 提示用）；
# notices=后台批次结束通知的累计数（回合用它发现"思考期间有新通知到了"）。
_state: dict = {"sessions": [], "active": "", "running": False,
                "pending": None, "turn_error": "", "compacting": False,
                "full_access": False, "stop": False, "activity": "", "notices": 0,
                # 流式实时快照：{reasoning, content, seq}。不写进 messages，回合结束清空，
                # 由 /api/ai/live 高频轮询取走——只在确实有增量时才重建，读端做法见 live_snapshot。
                "live": None}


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


def _live_delta(kind: str, text: str) -> None:
    """流式增量：累积到 live 快照。前端按 seq 判断是否有新内容。
    思考与正文分开累积——一个回合里模型可能思考多次（每次工具调用后重新思考）。"""
    with _lock:
        live = _state["live"]
        if live is None:
            live = {"reasoning": "", "content": "", "seq": 0}
            _state["live"] = live
        if kind == "reasoning":
            live["reasoning"] += text
        else:
            live["content"] += text
        live["seq"] += 1


def live_snapshot() -> dict:
    """当前回合的流式快照。前端 200ms 轮询一次：seq 没变就不用重渲染。"""
    with _lock:
        live = _state["live"]
        if not live:
            return {"live": False, "reasoning": "", "content": "", "seq": 0}
        return {"live": True, "reasoning": live["reasoning"],
                "content": live["content"], "seq": live["seq"]}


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



def _t_search_library(query="", **_):
    return agent_tools.impl_search_library(query)


def _t_list_topics(**_):
    return agent_tools.impl_list_topics()


def _t_list_inbox(**_):
    return agent_tools.impl_list_inbox()


def _t_read_pdf(rel="", start=1, pages=3, **_):
    return agent_tools.impl_read_pdf(rel, start, pages)


def _t_read_file(path="", offset=1, limit=400, **_):
    return ailib.read_file(path, offset, limit)


def _t_list_dir(path="", recursive=False, limit=300, **_):
    return ailib.list_dir(path, recursive, limit)


def _t_write_file(path="", content="", **_):
    return ailib.write_file(path, content)


def _t_edit_file(path="", old="", new="", replace_all=False, **_):
    return ailib.edit_file(path, old, new, replace_all)


def _t_append_file(path="", content="", **_):
    return ailib.append_file(path, content)


def _t_move_path(src="", dst="", **_):
    return ailib.move_path(src, dst)


def _t_make_dir(path="", **_):
    return ailib.make_dir(path)


def _t_create_topic(name="", **_):
    return ailib.create_topic(name)


def _t_trash_path(path="", **_):
    return ailib.trash_path(path)


def _t_undo_moves(n=1, **_):
    return ailib.undo_moves(n)


def _t_wait(seconds=10, **_):
    return agent_tools.impl_wait(seconds, lambda: bool(_state["stop"]))


def _t_refs_lookup(key="", **_):
    return agent_tools.impl_refs_lookup(key)


def _t_sort_status(**_):
    return agent_tools.impl_sort_status()


def _t_sort_inbox(ids=None, depth="full", hints=None, light_ids=None, **_):
    with _lock:   # 记下发起会话：批次结束时结果送回这里并自动汇报
        sid = _state["active"]
    return agent_tools.impl_sort_inbox(ids, depth, hints, light_ids,
                                       notify=on_sort_done, sid=sid)


def _t_set_hint(id="", hint="", **_):
    return agent_tools.impl_set_hint(id, hint)


def _t_add_doi(doi="", **_):
    return agent_tools.impl_add_doi(doi)


def _t_list_tasks(done="", **_):
    return agent_tools.impl_list_tasks(done)


def _t_add_task(text="", cat="daily", urgency=0, due="", note="", **_):
    return agent_tools.impl_add_task(text, cat, urgency, due, note)


def _t_update_task(id="", **kw):
    return agent_tools.impl_update_task(id=id, **kw)


def _t_toggle_task(id="", **_):
    return agent_tools.impl_toggle_task(id)


def _t_remove_task(id="", **_):
    return agent_tools.impl_remove_task(id)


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
    tool_lines = agent_tools.tool_lines() or "（工具清单不可用）"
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
        "## 可用工具",
        tool_lines,
        "",
        "直接调用工具即可，参数按上面的名称传；需要连续多步就把每一步做完再继续。",
        "工具报错时读懂错误信息，修正参数或换办法，不要原样重试。",
        "",
        "## 工作纪律",
        "1. **把事做完再回复**：用户让你整理/梳理/归档/修改时，持续调用工具直到事情真的做完才给最终回复。"
        "不要只说「进行中」「接下来我会…」就结束——你一结束这一轮就停了，不会有任何后续动作。"
        "唯一例外是后台梳理批次（见第 4 条）。",
        "2. 先用工具核实再回答：文献数量、收件箱内容、题录信息一律查了再说，不凭记忆编造。"
        "对话里标着「历史记录」的内容都带着发生时间，是过去某一刻的情况——批次是否在跑、"
        "收件箱里有什么，以**本轮**查到的为准，绝不要凭历史记录断言现状。",
        "2b. **检索要节制**：同一个问题换关键词最多查 3 次；仍然没有命中就如实说「库里没有」，"
        "不要穷举同义词、也不要为了确认不存在而逐个 list_dir 扫全部主题。要文献清单时"
        "用 list_topics 一次拿到主题与篇数，需要细节再定向 open 具体文件。",
        "2c. **答具体物理问题要走取证流程**：问「某材料某量是多少」「这篇怎么说」"
        "「A 和 B 谁更高」这类要落在纸面上的问题，用 search_evidence（不是 search_library）"
        "先取证，再按下面三条作答：\n"
        "   ① 每个数值、每条结论后面写出来源「《文件名》第 N 页」——文件名与页码只能来自"
        "检索结果里真实出现的那一行，不许自己拼一个像样的；\n"
        "   ② 证据不足就明说「库里没找到」，并讲清是哪个词没命中、试了哪些说法——"
        "**不要用常识或记忆把空缺补上**，这在科研场景里等同于编数据；\n"
        "   ③ 多篇结论冲突时并列给出各自的条件（压力段、方法、年份），不要私自选边站；"
        "只有一篇提到某数时，补一句「仅此一篇，未见独立验证」。\n"
        "   需要核对某篇原文的上下文时，用 only=该篇相对路径；要读整页原文再用 read_pdf。",
        "2d. **分清「库里有什么」和「世界上有什么」**：问「我库里有没有 X」用 search_evidence / "
        "search_library；问「最近这个方向有什么新文章」「有没有人做过 X」「帮我查查这方面文献」"
        "——那是要库外的东西，必须用 search_online（Crossref 期刊 + arXiv 预印本 + "
        "Europe PMC 期刊库 + OpenAlex 2.5 亿作品，四源合并去重）。"
        "要找**经典/奠基**工作就加 by=\"cited\"，OpenAlex 按被引量排序，这最接近 Google Scholar "
        "的「重要度」排序；要最新文章就带 days=N。"
        "两者结果不能混着说：说清哪条在库里、哪条是网上查到的。Google Scholar 与 Web of Science "
        "没有开放接口，别声称能查它们；这四个源覆盖同样的期刊 DOI 池，如实这么讲就行。\n"
        "   要全文就用 fetch_paper（按 DOI/arXiv 号走 Unpaywall 只取**合法开放获取**的版本）；"
        "取不到就明说是付费墙、需要机构订阅，**不要去盗版源**。\n"
        "2e. **每日检索的闭环是文献池，不是聊天里念一遍**：用户说「帮我搜一批 X 放到池里」"
        "「每天盯着这个方向」时，用 pool_add（检索＋落池，已在池的 DOI 自动跳过），"
        "别只用 search_online——那只在对话里闪过，他打不了分、也下不了。"
        "落池后告诉他去「文献池」页看，那里 ★1–5 是**反馈**：★3 以上算偏好、★1–2 进低相关归档，"
        "次日检索会自动剔除低分条目里反复出现的跑偏词。"
        "用户口头说「这条给 4 星」「这个 DOI 错了」「这几条下不下来」时用 pool_mark 改同一份数据，"
        "别让他再回页面手点一遍。要看池的状态用 pool_list（main/low/fail/dl）。"
        "要长期追踪用 watch_add（每天首次开软件自动跑，结果同样进池并写 `_文献收件箱/每日检索/日期.md`）；"
        "用户若只是随手写了一句需求，可以用 search_requests 读速记面板里类别为「检索需求」的条目，"
        "那是旧版每日检索的入口。\n"
        "2f. **按反馈调检索式是你要主动做的事**：pool_list(low) 里若同一类词反复出现（比如老是冒出"
        "「cosmology」「gas dynamics」这类不相关的），别只抱怨——把那条订阅的 query 改精确"
        "（加限定词、换成专有名词），必要时 watch_add 重新建一条更准的、把旧的处理掉。"
        "改完要说清「原来为什么跑偏、现在这句话怎么限定」，不要闷头改。",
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
        "7. 待办管理：先 list_tasks 看清单再动手；批量勾选/删除前在说明里讲清要动哪些。",
        "8. 回复用中文、简洁务实，给结论和可定位的文件名/主题名；与任务无关的闲聊直接回答。",
    ])


# ================================================================ agent 回合

def _msg_pair(m: dict, since: str = "") -> list:
    """一条会话消息 → 送给模型的消息（SDK 原生消息格式，role 语义标准）。

    **不再伪造 assistant 的 JSON 协议外壳**：模型现在用原生 tool_calls 调工具，历史里
    只需让它知道"此前查过什么、结果是什么"。因此工具卡还原成一条 user 口吻的事实陈述，
    而不是「assistant 说要调 X」+「user 返回结果」的假配对——伪造配对会让下一回合的
    tool_call/tool_result ID 对不上，反而触发 400。

    since=本轮开始时刻：早于它的消息是**历史记录**，前缀里带上发生时间。真模型实测
    （2026-11-24）：AI 看见历史里四天前"批次进行中 4/11"的旧卡片，一个工具不调就答复
    "批次已在后台运行，无需操作"——其实什么都没在跑。"""
    role = m.get("role")
    ts = str(m.get("ts") or "")
    past = bool(since) and bool(ts) and ts < since
    mark = "历史记录 %s｜" % ts[5:] if past else ""
    if role == "user":
        return [{"role": "user", "content": ("〔%s用户消息〕" % mark if past else "")
                                         + str(m.get("content") or "")}]
    if role == "assistant":
        if m.get("note"):
            return [{"role": "user", "content": "〔%s系统提示〕" % mark + str(m.get("content") or "")}]
        text = str(m.get("content") or "").strip()
        if not text:
            return []
        return [{"role": "assistant", "content": (("〔%s你此前的答复〕" % mark) if past else "") + text}]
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
        a = json.dumps(args, ensure_ascii=False)[:400] if args else "无参数"
        if past and len(result) > _PAST_TOOL_CHARS:   # 旧工具结果只留开头，别把上下文撑爆
            result = result[:_PAST_TOOL_CHARS] + "\n…（历史结果已截断）"
        return [{"role": "user", "content": "〔%s你此前调用 %s(%s) 的结果（%s）〕\n%s" % (
            mark, name, a, tag, result)}]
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


def _count_tool_calls(result) -> int:
    """本轮 SDK 实际执行了多少次工具（ToolCallItem 计数；不依赖 SDK 内部类型名之外的东西）。"""
    return sum(1 for i in (getattr(result, "new_items", []) or [])
               if type(i).__name__ == "ToolCallItem")


async def _approver(name: str, args: dict, say: str = "") -> bool:
    """写操作审批：挂起 pending 供前端弹确认卡，等 threadsafe 事件。
    3 分钟无响应视为拒绝（与原实现一致）。停止即视为拒绝。"""
    global _pending_decision
    with _lock:
        if _state["stop"]:
            return False
        _state["pending"] = {"call_id": "c%d" % int(time.time() * 1000),
                             "name": name, "args": args, "say": say}
        _state["activity"] = "等待你确认：%s" % name
    _pending_ev.clear()
    _pending_decision = False
    ok_wait = await asyncio.to_thread(_pending_ev.wait, 180)
    with _lock:
        _state["pending"] = None
    return bool(ok_wait and _pending_decision)


def _make_runtime() -> "agent_tools.Runtime":
    return agent_tools.Runtime(
        is_stopped=lambda: bool(_state["stop"]),
        approver=_approver,
        emit=lambda m: _append(m),
        activity=_set_activity,
        notify=on_sort_done,
        sid=_state["active"],
    )


# 取证检索工具卡里的一行证据：「〔证据 3｜28.9 分｜第 6 页〕文献PDF/00_声速测量/Sun 2021 - ....pdf」
_EVID_LINE = re.compile(r"〔证据 \d+｜[\d.]+ 分｜第 (\d+) 页〕([^\n]+)")


def _turn_tools(since: str) -> list:
    """本轮（ts >= since）执行过的工具卡，按顺序。"""
    with _lock:
        msgs = list(_active_session().get("messages") or [])
    return [m for m in msgs if m.get("role") == "tool" and str(m.get("ts") or "") >= since]


def _readonly_turn(since: str) -> bool:
    """本轮是否只调过只读工具（没动过文件）。只读回合允许整体重跑。"""
    cards = _turn_tools(since)
    if not cards:
        return True
    return not any(agent_tools.TOOL_META.get(str(m.get("name")), {}).get("write")
                   for m in cards)


def _evidence_gap(since: str, reply: str):
    """本轮查了证据、但答复没落到真实出处 → 返回打回理由，否则 None。

    只读回合才允许打回：打回等于把整个 Runner.run 重跑一遍，检索类是纯读、重跑无害；
    一旦本回合动过写操作，绝不重跑（那会把已执行的文件操再来一次）。
    """
    cards = [m for m in _turn_tools(since) if m.get("name") == "search_evidence"]
    if not cards:
        return None
    if not _readonly_turn(since):
        return None
    hits = []
    for m in cards:
        hits += _EVID_LINE.findall(str(m.get("result") or ""))
    if not hits:
        return None                     # 检索本身无命中：模型说"库里没有"才是对的
    cited = 0
    for page, rel in hits:
        name = rel.strip().rsplit("/", 1)[-1]
        core = name.rsplit(".", 1)[0][:14]
        if core and core in reply:
            cited += 1
        elif re.search(r"第\s*%s\s*页" % re.escape(page), reply):
            cited += 1
    if cited:
        return None
    return ("你这一轮用 search_evidence 查到了证据，但答复里没有一条落到具体出处。"
            "请把每个数值/结论后面配上真实命中的「《文件名》第 N 页」，文件名和页码"
            "只能照抄检索结果里出现的那一行；证据不足以支撑的部分明说库里没有，"
            "不要用常识补。")


async def _turn_async(wake: str = "", expect_tools: bool = False, verify: bool = True) -> None:
    """一个 agent 回合：交给 SDK Runner 跑「模型决策 → 原生 tool_calls → 结果回填」循环。

    原实现的 JSON 协议解析、DSML 兜底、并列 JSON 取首个、空 content 重试全都不再需要：
    循环由 SDK 维护，工具调用走模型原生 tool_calls，参数按注册的 schema 校验。

    仍保留的三处 harness 语义：
    - 停止：工具入口检查 _state["stop"]，抛 StopRequested 直接终止整个 run；
    - 「没核实就断言现状」：**只在一次工具都没调时**打回重跑（此时无副作用；已执行过
      工具就绝不重跑，否则写文件会被重复执行）；
    - 空回复：同样只在无工具时重试，连续两次才收尾。
    """
    since = _now()
    with _lock:
        had_tools = any(m.get("role") == "tool" for m in _active_session()["messages"])
    rt = _make_runtime()
    instructions = _system_prompt()
    extra = wake or ""
    nudged, empty = False, 0
    for _attempt in range(3):
        if _state["stop"]:
            raise agent_tools.StopRequested()
        input_items = _history_msgs(since)
        if extra:
            input_items.append({"role": "user", "content": extra})
            extra = ""
        reasoning = []
        with _lock:
            _state["live"] = {"reasoning": "", "content": "", "seq": 0}

        def on_delta(kind: str, text: str, _r=reasoning) -> None:
            if kind == "reasoning":
                _r.append(text)
            _live_delta(kind, text)

        _set_activity("思考中…")
        result = await agent_tools.run_turn(
            instructions=instructions, input_items=input_items, runtime=rt,
            max_turns=_MAX_TURNS, on_delta=on_delta)
        if _state["stop"]:
            raise agent_tools.StopRequested()
        with _lock:
            _state["live"] = None
        reply = str(getattr(result, "final_output", "") or "").strip()
        used = _count_tool_calls(result)
        think = "".join(reasoning).strip()
        if not reply:
            # 空回复两种场景：模型压根没动（可自由重跑）；或查了一堆资料后最后一步吐空
            # （真机实测 2026-11-24：长会话里 12 次取证工具跑完，final_output 为空，
            # 用户只看到错误条，前面的证据全白查）。后者**只读回合**才允许重跑——写操作
            # 重跑会把已执行的文件改动再来一次。
            if empty < 2 and (used == 0 or _readonly_turn(since)):
                empty += 1
                extra = ("你上一条是空回复，不能据此结束任务。请继续完成用户当前请求："
                         "需要操作就调用工具；确认全部完成后才给出带具体内容的最终回复。"
                         if used == 0 else
                         "你上一条是空回复。上面的工具结果已经查到了资料，不要再重复检索，"
                         "直接据现有证据给出最终答复（每条结论挂「《文件名》第 N 页」）；"
                         "证据不足的部分明说库里没有。")
                continue
            reply = ("模型返回了空回复（已执行 %d 次工具，结果见上方的工具卡）。"
                     "可在模型下拉里换一个模型重试，或回复「继续」让我接着做。" % used)
        if (verify and used == 0 and not nudged
                and (expect_tools or (had_tools and _CLAIM_RX.search(reply)))):
            # 一个工具没调就描述库的现状（真模型实测：凭历史里"进行中"的旧卡片答复
            # "批次已在后台运行"）——打回一次要求先查；无工具执行，重跑没有副作用
            nudged = True
            extra = _NUDGE
            continue
        if verify and not nudged and reply:
            gap = _evidence_gap(since, reply)     # 查了证据却没写出处 → 打回一次
            if gap:
                nudged = True
                extra = gap
                continue
        msg = {"role": "assistant", "content": reply}
        if think:
            msg["reasoning"] = think[:_REASONING_STORE]   # 思考过程随消息留存，前端可展开回看
        _append(msg)
        return


_QUOTA_MARKS = ("使用上限", "余额不足", "额度", "配额", "quota", "insufficient", "rate limit")


def _friendly_error(ex: Exception) -> str:
    """把供应商错误翻成人话：是额度、网络还是配置问题，以及下一步该做什么。

    现场（2026-11-28/29）：用户只看到「API 返回错误：您已达到每周/每月使用上限…」，
    不知道要充值还是换档案，重启重试仍然失败，于是判断「AI 问答太拉胯」。
    """
    s = str(ex)
    low = s.lower()
    if any(m in low for m in (m.lower() for m in _QUOTA_MARKS)) or "HTTP 402" in s:
        return ("%s\n→ 这是账户额度/余额问题，不是软件故障：可在「AI 设置」里加一个备用档案"
                "（梳理批次遇到额度错误会自动换下一个档案），或给当前 Key 充值后重试。" % s[:300])
    if "连接失败" in s or "timeout" in low or "timed out" in low or "connection" in low:
        return ("%s\n→ 网络或网关超时：检查代理/Base URL；也可以把一个本地 Ollama 档案设为备用兜底。" % s[:300])
    if "空内容" in s or "空回复" in s:
        return "%s\n→ 模型把额度用在思考上、正文没写出来：换一个非思考型模型，或把 max_tokens 调大后重试。" % s[:300]
    return s[:300]


def _turn(wake: str = "", expect_tools: bool = False, verify: bool = True) -> None:
    """回合入口（后台 daemon 线程）：在线程内建独立事件循环跑 SDK。

    SDK 是 async 的，路由与前端是同步轮询——线程 + asyncio.run 是改动面最小的接法：
    会话状态、审批事件、停止标志全留在原来的模块级变量里，前端协议一个字不用改。
    """
    try:
        asyncio.run(_turn_async(wake=wake, expect_tools=expect_tools, verify=verify))
    except agent_tools.StopRequested:
        _append({"role": "assistant", "note": True, "content": "（已按你的要求停止。）"})
    except agent_tools.MaxTurnsExceeded:
        _append({"role": "assistant", "note": True,
                 "content": "（这一轮的工具调用次数已到上限（%d 轮），先停在这里——回复「继续」我接着做。）"
                            % _MAX_TURNS})
    except Exception as ex:   # LLM/网络/依赖异常：回合以错误收尾，不得卡死 running
        _state["turn_error"] = str(ex)[:500]
        _append({"role": "assistant", "note": True,
                 "content": "⚠ 这一轮出错了：%s" % _friendly_error(ex)})
    finally:
        with _lock:
            _state["running"] = False
            _state["activity"] = ""
            _state["stop"] = False
            _state["pending"] = None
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
