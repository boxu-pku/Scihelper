"""backend/domain/agent_tools.py — AI 助手工具层（OpenAI Agents SDK 原生 function calling，2026-11-24）

把原 aichat 的 25 个手写 JSON 工具改成 SDK 原生 function_tool：

- **参数 schema 由类型注解与 docstring 生成**，不再要求模型在自然语言里拼 JSON。
  原实现靠 `_extract_json` 正则取首尾大括号、靠 `_dsml_call` 兜底标记、靠
  `response_format` 只对 DeepSeek 生效——空回复、并列 JSON、围栏文字、参数类型错
  全从这里来。换原生 tool_calls 后协议层不再有猜的成分。
- **工具实现保持同步**，经 `asyncio.to_thread` 执行：文件 IO、PDF 抽取、OCR 都是阻塞
  活，不能让它们卡住事件循环。
- **审批、停止、活动状态由 Runtime 跨线程注入**：回合跑在 daemon 线程里的独立事件循环，
  前端 approve/stop 路由写普通变量与 threading.Event，工具在事件循环里 await。

护栏不变：工具白名单、库内相对路径（safepath/ailib 自带）、写操作逐条确认、
程序目录只读、PDF 不自行回收——全部仍在工具实现里强制。
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from backend import config, safepath
from backend.domain import ai, ailib, data, inbox, pdftext, refs, scanner

# SDK 依赖只在真正跑回合时导入：缺包时其余功能（斜杠命令、待办、检索）仍可用，
# 界面能把「AI 依赖未装」讲清楚，而不是整个软件起不来。
try:  # pragma: no cover
    from agents import (Agent, AsyncOpenAI, ModelSettings, OpenAIChatCompletionsModel,
                        RunConfig, RunHooks, Runner, function_tool)
    from agents.run_context import RunContextWrapper
    from agents.exceptions import MaxTurnsExceeded
    _SDK_ERROR = None
except Exception as _ex:  # pragma: no cover
    _SDK_ERROR = "%s: %s" % (type(_ex).__name__, _ex)
    import sys as _sys
    print("[agent_tools] OpenAI Agents SDK 导入失败：%s" % _SDK_ERROR, file=_sys.stderr, flush=True)
    Agent = AsyncOpenAI = ModelSettings = OpenAIChatCompletionsModel = None
    RunConfig = RunHooks = Runner = function_tool = None
    RunContextWrapper = object
    MaxTurnsExceeded = Exception

_RESULT_CAP = 8000          # 单个工具结果进上下文的上限（读类另给更大的 cap）
_READ_CAP = 24000


class StopRequested(BaseException):
    """用户点了「停止」。用 BaseException 派生：SDK 内部按 Exception 兜底工具错误，
    这样停止信号不会被当成工具报错回填给模型继续跑，而是直接终止整个回合。"""


def sdk_ready() -> tuple:
    """(可用, 缺失原因)。路由与前端据此提示，不让用户看一屏 ImportError。"""
    return (_SDK_ERROR is None, _SDK_ERROR or "")


# ================================================================ Runtime（aichat 注入）

class Runtime:
    """一次回合的运行时上下文。aichat 构造，工具只读它、不反向依赖会话层。"""

    def __init__(self, *, is_stopped, approver, emit, activity, notify=None, sid=""):
        self._is_stopped = is_stopped      # () -> bool，读 aichat._state["stop"]
        self._approver = approver          # async (name, args, say) -> bool
        self._emit = emit                  # (msg: dict) -> None，写会话消息流
        self._activity = activity          # (text: str) -> None，顶栏/按钮状态
        self.notify = notify               # 梳理批次结束回调（aichat.on_sort_done）
        self.sid = sid                     # 发起回合的会话 id

    def stopped(self) -> bool:
        return bool(self._is_stopped())

    def check_stop(self) -> None:
        if self.stopped():
            raise StopRequested()

    def activity(self, text: str) -> None:
        self._activity(text)

    def emit(self, msg: dict) -> None:
        self._emit(msg)

    async def ask(self, name: str, args: dict, say: str = "") -> bool:
        """写操作审批。停止视为拒绝。"""
        if self.stopped():
            raise StopRequested()
        return bool(await self._approver(name, args, say))


def _cap(s, n: int = _RESULT_CAP) -> str:
    s = str(s or "")
    return s if len(s) <= n else s[:n] + "…（截断，共 %d 字符）" % len(s)


async def _exec(ctx, name: str, write: bool, fn, *, cap: int = _RESULT_CAP,
                say: str = "", **kwargs) -> str:
    """统一执行包裹：停止检查 → 写操作审批 → 线程池执行 → 结果回报会话。

    失败不抛回 SDK（否则模型只看到一句异常、不知道该怎么办）；把失败当结果回填，
    让模型自己修正参数或换办法——与原 harness 的语义一致。
    """
    rt: Runtime = ctx.context
    rt.check_stop()
    if write:
        if not await rt.ask(name, kwargs, say):
            # 停止与拒绝要分开：停止时立刻终止回合（否则模型会把"被拒绝"当成一次普通失败、
            # 接着调下一个工具，用户点了停止却还在动文件）
            rt.check_stop()
            rt.emit({"role": "tool", "name": name, "args": kwargs, "ok": False,
                     "approved": False, "say": say, "result": "用户拒绝了这次操作"})
            return "用户拒绝了这次操作"
    rt.check_stop()
    rt.activity("执行 %s…" % name)
    try:
        text = str(await asyncio.to_thread(fn, **kwargs))
        rt.emit({"role": "tool", "name": name, "args": kwargs, "ok": True,
                 "approved": True if write else None, "say": say,
                 "result": _cap(text, cap)})
        return _cap(text, cap)
    except StopRequested:
        raise
    except Exception as ex:
        err = "执行失败：%s" % ex
        rt.emit({"role": "tool", "name": name, "args": kwargs, "ok": False,
                 "approved": True if write else None, "say": say, "result": err})
        return err


# ================================================================ 工具实现（同步，原逻辑零改动）

def impl_search_library(query: str = "") -> str:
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


def impl_search_evidence(query: str = "", limit: int = 8, per_paper: int = 2,
                         only: str = "") -> str:
    """段落级证据检索：BM25 打分 + 中英术语映射，返回带页码的原文片段。"""
    from backend.domain import evidence
    return evidence.lookup(query, limit=limit, per_paper=per_paper, only=only)


def impl_list_topics() -> str:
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


def impl_list_inbox() -> str:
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


def impl_read_pdf(rel: str = "", start: int = 1, pages: int = 3) -> str:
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


def impl_refs_lookup(key: str = "") -> str:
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


def impl_sort_status() -> str:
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
            line += " → %s/%s" % (j.get("topic"), j.get("pdf_name") or "")
        if j.get("ok"):
            # 写明梳理器已经自动登记了什么——AI 不知道详解行已登记就会又手工补一遍（重复）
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


def impl_sort_inbox(ids=None, depth: str = "full", hints=None, light_ids=None,
                    notify=None, sid="") -> str:
    eids = None
    if isinstance(ids, list) and ids:
        eids = [str(x) for x in ids if str(x or "").strip()]
        if not eids:
            raise ValueError("ids 为空列表")
    if depth not in ("full", "light"):
        depth = "full"
    if not isinstance(light_ids, list):
        light_ids = None
    st = ai.start_sort(eids, depth, hints=hints if isinstance(hints, dict) else None,
                       light_ids=light_ids, notify=notify, sid=sid)   # 未配置/收件箱空/批次进行中 → 抛 ValueError
    return ("梳理批次已启动（%d 篇，%s模式），正在后台逐篇处理。**批次结束时系统会把结果送回本对话"
            "并自动叫你汇报**——现在直接告诉用户「已启动，完成后自动汇报」并结束即可，不必反复查进度。") % (
                st.get("total", 0), "完整" if depth == "full" else "轻量")


def impl_set_hint(id: str = "", hint: str = "") -> str:
    if not str(id or "").strip():
        raise ValueError("缺少条目 id（先 list_inbox 查）")
    e = inbox.update(str(id).strip(), {"hint": str(hint or "").strip()})
    return "已更新主题提示：id=%s hint=%r" % (e.get("id"), e.get("hint"))


def impl_add_doi(doi: str = "") -> str:
    d = str(doi or "").strip()
    if not d.startswith("10."):
        raise ValueError("DOI 须以 10. 开头")
    e = inbox.add_doi(d)   # Crossref 查无 → 抛错
    return "已按 DOI 建档：id=%s 《%s》（PDF 可稍后补附）" % (
        e.get("id"), str(e.get("title") or "")[:80])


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


def impl_list_tasks(done: str = "") -> str:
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


def impl_add_task(text: str = "", cat: str = "daily", urgency: int = 0, due: str = "",
                  note: str = "") -> str:
    t = str(text or "").strip()
    if not t:
        raise ValueError("缺少待办内容 text")
    if cat not in _CAT_CN:
        cat = "daily"
    task = data.task_add(t, cat=cat, urgency=urgency, due=due, note=note)
    return "已添加待办：id=%s「%s」（%s）" % (
        task["id"], task["text"][:60], _CAT_CN[cat])


def impl_update_task(id: str = "", text: str = "", note: str = "", cat: str = "",
                     urgency: Optional[int] = None, due: str = "") -> str:
    tid = str(id or "").strip()
    if not tid:
        raise ValueError("缺少待办 id（先 list_tasks 查）")
    patch = {}
    for k, v in (("text", text), ("note", note), ("cat", cat), ("due", due), ("urgency", urgency)):
        if v is None:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        patch[k] = v
    if not patch:
        raise ValueError("没有要改的字段（text/note/cat/urgency/due）")
    t = data.task_update(tid, patch)
    return "已更新待办 id=%s「%s」：%s" % (
        tid, str(t.get("text") or "")[:50],
        json.dumps({k: str(v)[:60] for k, v in patch.items()}, ensure_ascii=False))


def impl_toggle_task(id: str = "") -> str:
    tid = str(id or "").strip()
    if not tid:
        raise ValueError("缺少待办 id（先 list_tasks 查）")
    t = data.task_toggle(tid)
    return "已%s待办 id=%s「%s」" % (
        "完成" if t["done"] else "重新打开", tid, str(t.get("text") or "")[:60])


def impl_remove_task(id: str = "") -> str:
    tid = str(id or "").strip()
    if not tid:
        raise ValueError("缺少待办 id（先 list_tasks 查）")
    if not data.task_remove(tid):
        raise ValueError("待办不存在: " + tid)
    return "已删除待办 id=%s" % tid


def impl_wait(seconds: int = 10, is_stopped=lambda: False) -> str:
    """等一会儿再继续（等后台批次推进等）；单次 ≤60 秒，用户点停止可打断。"""
    try:
        s = max(1, min(60, int(seconds)))
    except (TypeError, ValueError):
        s = 5
    t0 = time.time()
    while time.time() - t0 < s and not is_stopped():
        time.sleep(min(0.25, max(0.05, s - (time.time() - t0))))
    return "已等待 %d 秒%s" % (int(time.time() - t0), "（被用户停止）" if is_stopped() else "")


# ================================================================ SDK 工具注册

TOOLS = []          # SDK FunctionTool 列表
TOOL_META = {}      # name -> {"desc", "params", "write"}，供系统提示词与前端说明


def _register(name: str, desc: str, params: str, write: bool, fn):
    TOOL_META[name] = {"desc": desc, "params": params, "write": write}
    TOOLS.append(fn)


def build_tools():
    """构造 SDK 工具列表。SDK 缺失时返回空表，由上层给出明确提示。"""
    TOOLS.clear()
    TOOL_META.clear()
    if _SDK_ERROR is not None:
        return TOOLS

    # ---------------- 检索与浏览（读）

    @function_tool(strict_mode=False)
    async def search_library(ctx: RunContextWrapper[Runtime], query: str) -> str:
        """全库检索文献：md 全文（日报/详解/笔记/简介/索引）、文件名、以及 PDF 正文页。
        返回命中路径与上下文片段；PDF 命中带页码。query 用关键词或短语（中英文均可）。"""
        return await _exec(ctx, "search_library", False, impl_search_library,
                           say="检索「%s」" % query, query=query)

    @function_tool(strict_mode=False)
    async def search_evidence(ctx: RunContextWrapper[Runtime], query: str, limit: int = 8,
                              per_paper: int = 2, only: str = "") -> str:
        """按段落检索文库正文，返回带「文件名＋页码＋分数」的原文片段——回答具体物理问题、
        找某篇论文里某段结论、核对数值与实验条件时用它，不要用 search_library。
        query 给关键词（中英文都行，中文词会自动映射到库里的英文术语）。
        per_paper 限制同一篇最多几条，默认 2，避免被一篇长报告占满。
        only 填库内相对路径则只在该篇里找（核对「这篇里到底怎么说的」时用）。"""
        return await _exec(ctx, "search_evidence", False, impl_search_evidence, cap=_READ_CAP,
                           say="取证检索「%s」" % query,
                           query=query, limit=limit, per_paper=per_paper, only=only)

    @function_tool(strict_mode=False)
    async def list_topics(ctx: RunContextWrapper[Runtime]) -> str:
        """列出文献PDF/ 下全部主题文件夹、各主题的 PDF 篇数，以及各主题内容简介里的收录判据。
        归类、判断某篇论文该进哪个主题时先调它。"""
        return await _exec(ctx, "list_topics", False, impl_list_topics, say="列主题")

    @function_tool(strict_mode=False)
    async def list_inbox(ctx: RunContextWrapper[Runtime]) -> str:
        """列出收件箱待梳理条目：id、题名、期刊年份、DOI、有无 PDF、主题提示 hint。
        同时报告收件箱子文件夹里未登记的 PDF。整理收件箱的第一步必须调它。"""
        return await _exec(ctx, "list_inbox", False, impl_list_inbox, say="列收件箱")

    @function_tool(strict_mode=False)
    async def read_pdf(ctx: RunContextWrapper[Runtime], rel: str,
                       start: int = 1, pages: int = 3) -> str:
        """读库内 PDF 的任意连续几页（最多 30 页/次），返回逐页文本。
        rel 是库内相对路径，如 文献PDF/00_声速测量/Li 2018 - ....pdf。
        扫描版（无文本层）会自动走系统 OCR，返回文本会标注来源。"""
        return await _exec(ctx, "read_pdf", False, impl_read_pdf, cap=_READ_CAP,
                           say="读 PDF 第 %d–%d 页" % (start, start + pages - 1),
                           rel=rel, start=start, pages=pages)

    @function_tool(strict_mode=False)
    async def read_file(ctx: RunContextWrapper[Runtime], path: str,
                        offset: int = 1, limit: int = 400) -> str:
        """读库内文本文件的一段（md/txt/bib/tex/csv/ris）。总索引、内容简介、详解、笔记都是它。
        path 为库内相对路径；offset 起始行（从 1 起）、limit 行数。写文件前先读。"""
        return await _exec(ctx, "read_file", False, ailib.read_file, cap=_READ_CAP,
                           say="读 %s" % path, rel=path, offset=offset, limit=limit)

    @function_tool(strict_mode=False)
    async def list_dir(ctx: RunContextWrapper[Runtime], path: str = "",
                       recursive: bool = False, limit: int = 300) -> str:
        """列文件夹内容（path 留空=库根）。带文件大小与修改日期。recursive=true 连子文件夹一起列。"""
        return await _exec(ctx, "list_dir", False, ailib.list_dir,
                           say="列目录 %s" % (path or "库根"), rel=path,
                           recursive=recursive, limit=limit)

    @function_tool(strict_mode=False)
    async def refs_lookup(ctx: RunContextWrapper[Runtime], key: str) -> str:
        """按 PDF 文件名或 DOI 查结构化题录（类型/题名/作者/期刊/卷期页/年份/DOI/citekey/来源）。"""
        return await _exec(ctx, "refs_lookup", False, impl_refs_lookup,
                           say="查题录 %s" % key, key=key)

    @function_tool(strict_mode=False)
    async def sort_status(ctx: RunContextWrapper[Runtime]) -> str:
        """查后台梳理批次的进度与每篇结果（归入主题、详解字符数、登记情况、失败原因）。
        批次结束系统会自动叫你汇报，一般不需要反复查。"""
        return await _exec(ctx, "sort_status", False, impl_sort_status, say="查批次进度")

    @function_tool(strict_mode=False)
    async def wait(ctx: RunContextWrapper[Runtime], seconds: int = 10) -> str:
        """等待若干秒再继续（等后台批次推进）。单次最多 60 秒，用户点停止会立即打断。"""
        rt: Runtime = ctx.context
        rt.activity("等待中…")
        text = await asyncio.to_thread(impl_wait, seconds, rt.stopped)
        rt.check_stop()
        return text

    @function_tool(strict_mode=False)
    async def list_tasks(ctx: RunContextWrapper[Runtime], done: str = "") -> str:
        """列出待办清单（未完成在前，带过期/今日到期标记）。done="1" 时附最近已完成项。
        改动待办前先调它拿 id。"""
        return await _exec(ctx, "list_tasks", False, impl_list_tasks,
                           say="列待办", done=done)

    # ---------------- 整理与管理（写）

    @function_tool(strict_mode=False)
    async def sort_inbox(ctx: RunContextWrapper[Runtime],
                         ids: Optional[list[str]] = None, depth: str = "full",
                         hints: Optional[dict] = None,
                         light_ids: Optional[list[str]] = None) -> str:
        """启动 AI 梳理批次：归类 → 重命名 → 挪进主题 → 登记总索引/内容简介/题录（完整模式再写详解）。
        一次只能跑一个批次。ids 留空=收件箱全部条目；depth="full"|"light"；
        hints 传 {条目id: 主题名} 指定归属；light_ids 传只归位不写详解的条目（专著/教材/整本书）。
        批次在后台跑，结束后系统自动把结果送回对话并叫你汇报——启动后即可结束本轮。"""
        rt: Runtime = ctx.context
        return await _exec(ctx, "sort_inbox", True, impl_sort_inbox, say="启动梳理批次",
                           ids=ids, depth=depth, hints=hints, light_ids=light_ids,
                           notify=rt.notify, sid=rt.sid)

    @function_tool(strict_mode=False)
    async def set_hint(ctx: RunContextWrapper[Runtime], id: str, hint: str) -> str:
        """给收件箱某条设置主题提示（梳理时优先遵循）。"""
        return await _exec(ctx, "set_hint", True, impl_set_hint,
                           say="设置主题提示", id=id, hint=hint)

    @function_tool(strict_mode=False)
    async def add_doi(ctx: RunContextWrapper[Runtime], doi: str) -> str:
        """按 DOI 从 Crossref 拉权威题录，在收件箱建档（暂无 PDF，可稍后补附）。"""
        return await _exec(ctx, "add_doi", True, impl_add_doi, say="按 DOI 建档", doi=doi)

    @function_tool(strict_mode=False)
    async def create_topic(ctx: RunContextWrapper[Runtime], name: str) -> str:
        """新建主题文件夹（文献PDF/ 下，含内容简介骨架并登记总索引小节）。
        名称惯例「两位序号_名称」，序号接现有最大号。"""
        return await _exec(ctx, "create_topic", True, ailib.create_topic,
                           say="新建主题 %s" % name, name=name)

    @function_tool(strict_mode=False)
    async def move_path(ctx: RunContextWrapper[Runtime], src: str, dst: str) -> str:
        """移动或重命名文件/文件夹（库内相对路径）。dst 是现成文件夹则移入其中并保留原名；
        不覆盖同名目标；自动记日志，可用 undo_moves 撤销。"""
        return await _exec(ctx, "move_path", True, ailib.move_path,
                           say="移动 %s" % src, src=src, dst=dst)

    @function_tool(strict_mode=False)
    async def write_file(ctx: RunContextWrapper[Runtime], path: str, content: str) -> str:
        """新建或整体覆盖文本文件（md/txt/bib/tex/csv/ris；覆盖前自动备份）。
        写前先 read_file，别凭印象覆盖整个文件。"""
        return await _exec(ctx, "write_file", True, ailib.write_file,
                           say="写 %s" % path, rel=path, content=content)

    @function_tool(strict_mode=False)
    async def edit_file(ctx: RunContextWrapper[Runtime], path: str, old: str, new: str,
                        replace_all: bool = False) -> str:
        """精确替换文本文件中的一段。old 必须与原文逐字符一致（含缩进）；多处命中要设 replace_all=true。
        改内容简介/总索引这类「标题即条目」的文件慎用。"""
        return await _exec(ctx, "edit_file", True, ailib.edit_file,
                           say="改 %s" % path, rel=path, old=old, new=new,
                           replace_all=replace_all)

    @function_tool(strict_mode=False)
    async def append_file(ctx: RunContextWrapper[Runtime], path: str, content: str) -> str:
        """在文本文件末尾追加一段。给 内容简介.md 加一节首选它：不用找 old、不会弄重别的条目。
        内容里的「## 标题」若文件里已有会被拒绝。"""
        return await _exec(ctx, "append_file", True, ailib.append_file,
                           say="追加到 %s" % path, rel=path, content=content)

    @function_tool(strict_mode=False)
    async def make_dir(ctx: RunContextWrapper[Runtime], path: str) -> str:
        """新建文件夹（可一次建多级）。"""
        return await _exec(ctx, "make_dir", True, ailib.make_dir,
                           say="建目录 %s" % path, rel=path)

    @function_tool(strict_mode=False)
    async def trash_path(ctx: RunContextWrapper[Runtime], path: str) -> str:
        """把文件/文件夹移入回收站（不永久删除，可 undo_moves 撤回）。
        只用于压缩包、__MACOSX 等非文献杂物——PDF 等文献即使疑似重复也不要自行回收，
        留在原处并在汇报里列出由用户决定。"""
        return await _exec(ctx, "trash_path", True, ailib.trash_path,
                           say="回收 %s" % path, rel=path)

    @function_tool(strict_mode=False)
    async def undo_moves(ctx: RunContextWrapper[Runtime], n: int = 1) -> str:
        """撤销最近 n 次 AI 做过的移动/回收。"""
        return await _exec(ctx, "undo_moves", True, ailib.undo_moves,
                           say="撤销最近 %d 次移动" % n, n=n)

    @function_tool(strict_mode=False)
    async def add_task(ctx: RunContextWrapper[Runtime], text: str, cat: str = "daily",
                       urgency: int = 0, due: str = "", note: str = "") -> str:
        """添加待办。cat="daily"日常|"research"科研|"meeting"会议；urgency=0普通|1急|2紧急；
        due=YYYY-MM-DD 截止日（可空）；note 备注。"""
        return await _exec(ctx, "add_task", True, impl_add_task, say="加待办",
                           text=text, cat=cat, urgency=urgency, due=due, note=note)

    @function_tool(strict_mode=False)
    async def update_task(ctx: RunContextWrapper[Runtime], id: str, text: str = "",
                          note: str = "", cat: str = "", urgency: Optional[int] = None,
                          due: str = "") -> str:
        """修改待办：只传要改的字段（内容/备注/分类/紧急度/截止日）。"""
        return await _exec(ctx, "update_task", True, impl_update_task,
                           say="改待办 %s" % id, id=id, text=text, note=note,
                           cat=cat, urgency=urgency, due=due)

    @function_tool(strict_mode=False)
    async def toggle_task(ctx: RunContextWrapper[Runtime], id: str) -> str:
        """勾选完成 / 取消完成某条待办。"""
        return await _exec(ctx, "toggle_task", True, impl_toggle_task,
                           say="勾选待办 %s" % id, id=id)

    @function_tool(strict_mode=False)
    async def remove_task(ctx: RunContextWrapper[Runtime], id: str) -> str:
        """删除某条待办（不可恢复）。先 list_tasks 确认 id，批量删除前先说清动哪几条。"""
        return await _exec(ctx, "remove_task", True, impl_remove_task,
                           say="删除待办 %s" % id, id=id)

    _register("search_library", "全库检索（md 全文＋文件名＋PDF 正文）", "query", False, search_library)
    _register("search_evidence", "段落级取证检索（带页码的原文片段，回答具体问题用这个）",
              "query, limit=8, per_paper=2, only=", False, search_evidence)
    _register("list_topics", "主题列表＋各主题收录判据＋PDF 计数", "无", False, list_topics)
    _register("list_inbox", "收件箱待梳理条目＋子文件夹未登记 PDF", "无", False, list_inbox)
    _register("read_pdf", "读库内 PDF 任意连续几页（扫描页自动 OCR）", "rel, start=1, pages=3", False, read_pdf)
    _register("read_file", "读库内文本文件一段", "path, offset=1, limit=400", False, read_file)
    _register("list_dir", "列文件夹内容（大小/日期）", "path=\"\", recursive=false, limit=300", False, list_dir)
    _register("refs_lookup", "按文件名或 DOI 查结构化题录", "key", False, refs_lookup)
    _register("sort_status", "查梳理批次进度（不占预算，批次结束会自动叫你）", "无", False, sort_status)
    _register("wait", "等待若干秒（不占预算，≤60 秒，可被停止打断）", "seconds=10", False, wait)
    _register("sort_inbox", "启动 AI 梳理批次（一次一个）", "ids=[], depth=full|light, hints={id:主题}, light_ids=[]", True, sort_inbox)
    _register("set_hint", "设置收件箱条目的主题提示", "id, hint", True, set_hint)
    _register("add_doi", "按 DOI 建收件箱条目", "doi", True, add_doi)
    _register("create_topic", "新建主题文件夹", "name", True, create_topic)
    _register("move_path", "移动/重命名（不覆盖，可撤销）", "src, dst", True, move_path)
    _register("write_file", "新建或整体覆盖文本文件（先读再写）", "path, content", True, write_file)
    _register("edit_file", "精确替换一段文本", "path, old, new, replace_all=false", True, edit_file)
    _register("append_file", "文件末尾追加一段（加节首选）", "path, content", True, append_file)
    _register("make_dir", "新建文件夹", "path", True, make_dir)
    _register("trash_path", "移入回收站（只用于非文献杂物）", "path", True, trash_path)
    _register("undo_moves", "撤销最近 n 次移动/回收", "n=1", True, undo_moves)
    _register("list_tasks", "待办清单", "done=\"\"", False, list_tasks)
    _register("add_task", "添加待办", "text, cat, urgency, due, note", True, add_task)
    _register("update_task", "修改待办", "id, text?, note?, cat?, urgency?, due?", True, update_task)
    _register("toggle_task", "勾选/取消完成", "id", True, toggle_task)
    _register("remove_task", "删除待办", "id", True, remove_task)
    return TOOLS


def tool_lines() -> str:
    """系统提示词里的工具清单（与 SDK 注册表同源，不会对不上）。"""
    return "\n".join("- %s(%s)：%s%s" % (n, m["params"], m["desc"], "【写操作】" if m["write"] else "")
                     for n, m in TOOL_META.items())


# ================================================================ 模型与回合

def build_model():
    """按当前激活的厂商档案构造 SDK 模型，返回 (model, client)。

    智谱与 DeepSeek 都走 OpenAI 兼容的 chat/completions；智谱的思考开关经
    ModelSettings.extra_body 下发（其它厂商不识别该字段，按原实现只在智谱域下发）。
    client 由调用方在回合结束时关闭——每回合新建，避免长连接残留在 daemon 线程的事件循环里。
    """
    cfg = config.ai_cfg()
    if not (cfg["base_url"] and cfg["model"]):
        raise ValueError("请先在「AI 设置」中配置 Base URL 与模型")
    ai._check_url(cfg["base_url"].rstrip("/") + "/chat/completions", cfg)
    client = AsyncOpenAI(base_url=cfg["base_url"].rstrip("/"),
                         api_key=cfg["api_key"] or "not-needed",
                         timeout=float(cfg["timeout_s"]))
    return OpenAIChatCompletionsModel(model=cfg["model"], openai_client=client), client


def model_settings(cfg=None) -> "ModelSettings":
    cfg = cfg or config.ai_cfg()
    kw = {"max_tokens": 8000, "temperature": 0.3,
          "parallel_tool_calls": False}   # 串行执行：前端工具卡按顺序可读，审批也逐条
    if "open.bigmodel.cn" in cfg["base_url"]:
        kw["extra_body"] = {"thinking": {"type": "disabled"}}   # 决策类调用关思考，约省一半时间
    return ModelSettings(**kw)


# SDK 缺失时不能定义成 RunHooks 的子类（基类是 None，会在 import 阶段炸掉整个后端，
# 2026-11-24 打包版实测：窗口出来了但后端线程 import 失败、端口不监听）。占位即可，
# 因为 run_turn 在 _SDK_ERROR 时本来就会先抛「AI 依赖未安装」。
if _SDK_ERROR is None:

    class _HooksImpl(RunHooks):
        """活动状态上报：顶栏徽标与按钮文案据此显示 AI 此刻在干什么。"""

        async def on_llm_start(self, context, agent, system_prompt, input_items):
            rt = getattr(context, "context", None)
            if isinstance(rt, Runtime):
                rt.activity("思考中…")

        async def on_tool_start(self, context, agent, tool):
            rt = getattr(context, "context", None)
            if isinstance(rt, Runtime):
                rt.activity("执行 %s…" % getattr(tool, "name", "工具"))

        async def on_tool_end(self, context, agent, tool, result):
            rt = getattr(context, "context", None)
            if isinstance(rt, Runtime) and rt.stopped():
                raise StopRequested()

    class _Hooks(_HooksImpl):
        pass

else:  # pragma: no cover
    _HooksImpl = None
    _Hooks = None


async def run_turn(*, instructions: str, input_items: list, runtime: Runtime,
                   max_turns: int = 40):
    """跑一个 agent 回合。返回 RunResult（final_output 是最终回复文本）。"""
    if _SDK_ERROR is not None:
        raise RuntimeError("AI 依赖未安装：%s" % _SDK_ERROR)
    if not TOOLS:
        build_tools()
    cfg = config.ai_cfg()
    model, client = build_model()
    try:
        agent = Agent(name="科研通助手", instructions=instructions, model=model,
                      model_settings=model_settings(cfg), tools=TOOLS)
        return await Runner.run(
            agent, input=input_items, context=runtime, max_turns=max_turns, hooks=_Hooks(),
            run_config=RunConfig(tracing_disabled=True, workflow_name="科研通 AI 助手"),
        )
    finally:
        try:
            await client.close()
        except Exception:
            pass


__all__ = ["Runtime", "StopRequested", "TOOLS", "TOOL_META", "build_tools", "build_model",
           "model_settings", "run_turn", "tool_lines", "sdk_ready", "MaxTurnsExceeded"]
