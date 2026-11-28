"""backend/domain/ai.py — AI 梳理引擎与 OpenAI 兼容客户端（2026-11-09）。

把原"复制提示词→外部 AI 会话"的收件箱详细梳理流程搬进软件内闭环：
配置 OpenAI 兼容 API（Base URL / Key / 模型，存 LOCALAPPDATA config.toml [ai]），
手动触发逐篇梳理——提取 PDF 文本 → LLM 归类决策（主题/规范文件名/索引行）→
（完整模式）撰写详解 md 与内容简介节 → 挪 PDF 入主题 → 登记总索引/内容简介/
refs 题录 → 核销收件箱条目。不做定时，一切由前端按钮触发。

网络：标准库 urllib（零新依赖），统一走 urlguard.check（仅放行公网 http/https；
allow_local 时额外放行环回，供本地 Ollama），禁重定向（复用 refs._NoRedirect）。

路径安全（沿用 inbox.py 过检写法）：写入主题文件夹的文件名一律净化 +
拼接后复核 父目录==主题目录 且 basename 未变；文件 IO 全 pathlib。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from backend import config
from backend.domain import inbox, refs

_lock = threading.RLock()   # 可重入：start_sort 持锁构造快照会再进 sort_status
MASTER_INDEX = "已下载文献总索引.md"
BRIEF_NAME = "内容简介.md"
STAGES = ("提取文本", "归类判断", "撰写详解", "归位入库", "完成")
_OCR_FULL_PAGES = 30      # 扫描版不超过这么多页就整本 OCR；更长的只认开头（够判断是什么书）

# 梳理批次状态（start_sort 重置；worker 线程逐篇更新；sort_status 快照返回）
_state: dict = {"running": False, "started": "", "finished": "", "depth": "full",
                "total": 0, "done": 0, "jobs": []}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# ================================================================ 配置（对外视图）

def _masked_key(key: str) -> str:
    return ("····" + key[-4:]) if len(key) > 4 else ("已设置" if key else "")


def masked_cfg() -> dict:
    """当前配置＋全部厂商目录；每个 profile 单独脱敏，原始 profiles_json 永不下发。"""
    cfg = config.ai_cfg()
    cfg["api_key"] = _masked_key(cfg.get("api_key") or "")
    cfg["configured"] = bool(cfg["base_url"] and cfg["model"])
    profiles = []
    for p in config.ai_profiles():
        item = dict(p, models=list(p["models"]))
        item["api_key"] = _masked_key(item["api_key"])
        item["configured"] = bool(item["base_url"] and item["model"])
        profiles.append(item)
    cfg["profiles"] = profiles
    return cfg


# ================================================================ LLM 客户端（OpenAI 兼容）

def _check_url(url: str, cfg: dict | None = None) -> None:
    """出网防护；allow_local 必须来自本次请求的同一配置快照。"""
    from backend.urlguard import check as _urlcheck
    if (cfg or config.ai_cfg()).get("allow_local"):
        host = (urlparse(url).hostname or "").strip("[]").lower()
        if host in ("localhost", "127.0.0.1", "::1"):
            return
    _urlcheck(url)


def _api_err(ex: urllib.error.HTTPError) -> str:
    """HTTPError body → 人类可读错误（OpenAI/智谱均为 error.message）。"""
    try:
        doc = json.loads(ex.read().decode("utf-8", errors="replace"))
        msg = doc.get("error") or {}
        text = ""
        if isinstance(msg, dict) and msg.get("message"):
            text = str(msg["message"])[:300]
        elif isinstance(msg, str) and msg:
            text = msg[:300]
        if "余额不足" in text:
            return text + "。若您用的是智谱 GLM Coding Plan 等订阅制 Key，" \
                "请在「AI 设置」把 Base URL 改为 https://open.bigmodel.cn/api/coding/paas/v4" \
                "（订阅 Key 不走按量付费端点 /api/paas/v4，会报余额不足）"
        return text or "HTTP %s" % getattr(ex, "code", "?")
    except Exception:
        pass
    return "HTTP %s" % getattr(ex, "code", "?")


def chat(messages, *, max_tokens=4096, temperature=0.3, timeout=None, thinking=None, require_complete=False,
         json_mode=False) -> str:
    """OpenAI 兼容 chat/completions → 助手回复文本。失败抛 RuntimeError/ValueError。

    thinking：None=默认；False=关闭思考（智谱域网关加 thinking.type=disabled，
    协议/决策类调用提速约一半；其他供应商不识别该字段，仅智谱域下发）。
    json_mode：DeepSeek 的 JSON Output，仅用于工具决策/归类等 JSON 调用，不用于详解正文。
    """
    cfg = config.ai_cfg()
    if not cfg["base_url"] or not cfg["model"]:
        raise ValueError("请先在「AI 设置」中配置 Base URL 与模型")
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    _check_url(url, cfg)
    payload = {"model": cfg["model"], "messages": messages,
               "max_tokens": int(max_tokens), "temperature": temperature}
    if thinking is not None and "open.bigmodel.cn" in cfg["base_url"]:
        payload["thinking"] = {"type": "enabled" if thinking else "disabled"}
    if json_mode and "api.deepseek.com" in cfg["base_url"]:
        payload["response_format"] = {"type": "json_object"}
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST", headers={
        "Authorization": "Bearer " + (cfg["api_key"] or ""),
        "Content-Type": "application/json",
    })
    opener = urllib.request.build_opener(refs._NoRedirect)
    try:
        with opener.open(req, timeout=int(timeout or cfg["timeout_s"])) as r:
            doc = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as ex:
        raise RuntimeError("API 返回错误：%s" % _api_err(ex)) from ex
    except urllib.error.URLError as ex:
        raise RuntimeError("连接失败：%s（检查 Base URL / 网络 / 代理）" % ex.reason) from ex
    try:
        choice = doc["choices"][0]
        content = choice["message"]["content"]
    except (KeyError, IndexError, TypeError) as ex:
        raise RuntimeError("API 响应格式异常（缺少 choices[0].message.content）") from ex
    if require_complete and (not isinstance(content, str) or choice.get("finish_reason") in ("length", "content_filter")):
        raise RuntimeError("模型没有返回完整译文，请缩短选段或更换模型后重试")
    if not str(content or "").strip():
        # 思考型模型（glm-5.3 等）思考也计入 max_tokens：预算太小会被思考占满、content 为空
        raise RuntimeError("API 返回了空内容（若模型为思考型，请把该调用点 max_tokens 调大；"
                           "测试连接已按 512 token 预留）")
    return str(content)


def list_models() -> list:
    """GET {base}/models 尽力而为（部分兼容网关无此路由 → 空列表，不算错误）。"""
    cfg = config.ai_cfg()
    if not cfg["base_url"]:
        return []
    url = cfg["base_url"].rstrip("/") + "/models"
    try:
        _check_url(url, cfg)
        req = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + (cfg["api_key"] or ""),
            "Accept": "application/json",
        })
        opener = urllib.request.build_opener(refs._NoRedirect)
        with opener.open(req, timeout=20) as r:
            doc = json.loads(r.read().decode("utf-8"))
        out = [str(m.get("id")) for m in doc.get("data", []) if isinstance(m, dict) and m.get("id")]
        return sorted(out)[:80]
    except Exception:
        return []


def test_connection() -> dict:
    """1 次极小调用验证配置；顺带取模型列表（供前端下拉）。

    max_tokens=512：思考型模型（glm-5.3 等）思考计入预算，20 会被占满导致空回复。
    """
    t0 = time.time()
    reply = chat([{"role": "user", "content": "请只回复四个字：连接正常"}],
                 max_tokens=512, temperature=0, timeout=60)
    return {"ok": True, "reply": reply.strip()[:80],
            "elapsed_ms": int((time.time() - t0) * 1000), "models": list_models()}


# ================================================================ 输出解析

def _extract_json(text: str) -> dict:
    """LLM 输出 → dict：剥代码围栏、取首尾大括号、尾逗号宽松修复。"""
    s = str(text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("AI 未返回 JSON（输出被截断或格式跑偏），请重试")
    raw = s[i:j + 1]
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        fixed = re.sub(r",\s*([}\]])", r"\1", raw)   # 尾随逗号一轮修复
        return json.loads(fixed)


def _ask_json(messages, *, max_tokens=6000, temperature=0.2) -> dict:
    """chat + JSON 解析；解析失败自动重试一次（新输出仍失败才抛错）。"""
    last_err = None
    for attempt in range(2):
        out = chat(messages, max_tokens=max_tokens, temperature=temperature, json_mode=True)
        try:
            return _extract_json(out)
        except (ValueError, json.JSONDecodeError) as ex:
            last_err = ex
    raise ValueError("AI 返回的 JSON 两次都无法解析：%s" % last_err)


def _strip_md_fence(text: str) -> str:
    s = str(text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*\n?", "", s)
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
    return s.strip()


def _parse_authors(s: str) -> list:
    """收件箱可编辑串 '姓, 名; 姓, 名' → refs 结构 [{family, given}]。"""
    out = []
    for part in str(s or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if "," in part:
            fam, giv = part.split(",", 1)
        else:
            fam, giv = part, ""
        if fam.strip() or giv.strip():
            out.append({"family": fam.strip(), "given": giv.strip()})
    return out[:40]


# ================================================================ 归类素材

def _topic_criteria() -> str:
    """各主题 内容简介.md 头部 blockquote 的定位/收录判据/分界 → 归类提示块。"""
    pdf_dir = Path(str(config.library_root())) / "文献PDF"
    blocks = []
    for t in inbox.topic_dirs() + ["_待分类"]:
        fp = pdf_dir / t / BRIEF_NAME
        if not fp.is_file():
            blocks.append("【%s】（无内容简介）" % t)
            continue
        try:
            head = fp.read_text(encoding="utf-8", errors="replace").splitlines()[:24]
        except OSError:
            blocks.append("【%s】（读取失败）" % t)
            continue
        got = []
        for ln in head:
            if not ln.startswith(">"):
                continue
            body = ln.lstrip("> ").strip()
            if any(k in body for k in ("定位", "收录判据", "相近主题分界")):
                got.append(body)
        blocks.append("【%s】%s" % (t, "；".join(got) if got else "（判据见该文件夹内容简介）"))
    return "\n".join(blocks)


def _meta_block(e: dict) -> str:
    rows = [("标题", e.get("title")), ("作者", e.get("authors")), ("年份", e.get("year")),
            ("期刊", e.get("journal")), ("DOI", e.get("doi")), ("arXiv", e.get("arxiv")),
            ("用户主题提示（hint）", e.get("hint") or "未指定"), ("用户备注", e.get("note") or "无")]
    return "\n".join("- %s：%s" % (k, v) for k, v in rows if str(v or "").strip())


def _fallback_index_row(e: dict) -> str:
    bits = []
    if e.get("authors"):
        bits.append(str(e["authors"]))
    if e.get("title"):
        bits.append('"%s"' % e["title"])
    pub = " ".join(str(x) for x in (e.get("journal"), e.get("year")) if str(x or "").strip())
    if pub:
        bits.append(pub)
    if e.get("doi"):
        bits.append("DOI: https://doi.org/%s" % e["doi"])
    return "，".join(bits) or "（题录待补）"


def _match_topic(name: str, topics: list, hint: str) -> str:
    """归类主题 → 现有主题。用户主题提示（hint）**精确命中现有主题时优先**——它是用户的
    直接指示，也是对话助手经 sort_inbox 的 hints 参数给出的决定，不该被归类 LLM 的
    自行判断盖掉（2026-11-23 修正：此前 hint 只是 LLM 选错时的兜底，与"优先遵循"相反）。
    其后用 LLM 选的主题名（精确/前缀模糊），再模糊试 hint；都不中 → _待分类。"""
    exact = [c for c in (str(hint or "").strip(), str(name or "").strip()) if len(c) >= 2 and c in topics]
    if exact:
        return exact[0]
    for cand in (str(name or "").strip(), str(hint or "").strip()):
        if len(cand) < 2:
            continue
        for t in topics:
            if cand.startswith(t) or (len(cand) >= 4 and t.startswith(cand)):
                return t
    return "_待分类"


# ================================================================ 文件操作（主题文件夹侧）

def _match_secondaries(raw, topics: list, primary: str) -> list:
    """secondary_topics 归一：只留现有主题、去掉主主题、最多 3 个。"""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw[:8]:
        name = str(item or "").strip()
        hit = _match_topic(name, topics, "") if name else ""
        if hit and hit != "_待分类" and hit != primary and hit not in out:
            out.append(hit)
    return out[:3]


def _safe_md_name(name) -> str:
    """详解/内容文件名净化：只留 basename、去非法字符、强制 .md 后缀、限长。"""
    fn = os.path.basename(str(name or "").strip())
    fn = re.sub(r'[\\/:*?"<>|]', "_", fn)
    if not fn or fn.startswith("."):
        raise ValueError("文件名非法")
    if not fn.lower().endswith(".md"):
        fn += ".md"
    if len(fn) > 120:
        stem, ext = fn[:119].rstrip(" ."), ".md"
        fn = (stem or "x") + ext
    return fn


def _dest(topic: str, fn: str) -> Path:
    """主题文件夹内目标路径：拼接后复核父目录与 basename（结构性防越界）。"""
    topic_dir = Path(str(config.library_root())) / "文献PDF" / topic
    full = topic_dir / fn
    if full.parent != topic_dir or full.name != fn:
        raise ValueError("目标路径非法: " + fn)
    return full


def _dedupe_dest(topic: str, fn: str) -> Path:
    full = _dest(topic, fn)
    if not full.exists():
        return full
    stem, ext = os.path.splitext(fn)
    for i in range(2, 100):
        cand = "%s (%d)%s" % (stem, i, ext)
        full = _dest(topic, cand)
        if not full.exists():
            return full
    raise ValueError("主题文件夹内同名文件过多: " + fn)


def _atomic_write(fp: Path, text: str) -> None:
    tmp = fp.with_name(fp.stem + ".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, fp)


def _log_master_index(topic: str, pdf_name: str, index_row: str, digest_name: str) -> bool:
    """总索引对应主题小节的表格末尾登记 PDF（+详解）行；小节不存在返回 False。"""
    fp = Path(str(config.library_root())) / MASTER_INDEX
    if not fp.is_file():
        return False
    lines = fp.read_text(encoding="utf-8", errors="replace").splitlines()
    head = "### " + topic
    start = next((i for i, ln in enumerate(lines) if ln.strip() == head), -1)
    if start < 0:
        return False
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("#"):
            end = i
            break
    last_bar = -1
    for i in range(start + 1, end):
        if lines[i].lstrip().startswith("|"):
            last_bar = i
    row_text = index_row.replace("|", "／")   # 防竖线破坏表格
    rows = ["| `%s` | %s |" % (pdf_name, row_text)]
    if digest_name:
        rows.append("| `%s` | 详解（含摘要中译） |" % digest_name)
    if last_bar >= 0:
        lines[last_bar + 1:last_bar + 1] = rows
    else:   # 小节内暂无表格：标题后建表
        ins = start + 1
        while ins < end and not lines[ins].strip():
            ins += 1
        lines[ins:ins] = ["", "| 文件 | 出处 |", "|---|---|"] + rows
    _atomic_write(fp, "\n".join(lines) + "\n")
    return True


def _append_topic_brief(topic: str, section_md: str) -> None:
    """内容简介.md 末尾追加一节；文件不存在则带 H1 新建。"""
    fp = Path(str(config.library_root())) / "文献PDF" / topic / BRIEF_NAME
    if fp.is_file():
        text = fp.read_text(encoding="utf-8", errors="replace").rstrip() + "\n\n" + section_md.strip() + "\n"
    else:
        text = "# %s 文件夹简介\n\n%s\n" % (topic, section_md.strip())
    _atomic_write(fp, text)


def _seed_refs(new_name: str, e: dict) -> None:
    """refs.json 播种题录（键=新 PDF 文件名）：有 DOI 走 Crossref 权威题录，失败用条目字段。"""
    rec = {"source": "manual", "verified": False, "updated": refs._now()}
    if e.get("doi"):
        try:
            cr = refs.crossref(str(e["doi"]).strip())
            rec.update({k: v for k, v in cr.items() if v})
            rec["source"] = "crossref"
        except Exception:
            pass
    if rec.get("source") != "crossref":
        if e.get("title"):
            rec["title"] = str(e["title"])[:400]
        if e.get("year"):
            rec["year"] = str(e["year"])[:20]
        if e.get("journal"):
            rec["container-short"] = str(e["journal"])[:160]
        if e.get("doi"):
            rec["doi"] = str(e["doi"]).strip()
        if e.get("arxiv"):
            rec["container-short"] = "arXiv"
            rec["url"] = "https://arxiv.org/abs/" + str(e["arxiv"]).strip()
        aus = _parse_authors(e.get("authors") or "")
        if aus:
            rec["authors"] = aus
    with refs._lock:
        doc = refs.load()
        doc["files"][new_name] = rec
        refs._save_locked(doc)
    refs.ensure_citekeys()


# ================================================================ 单篇梳理

def _classify_prompt(e: dict, criteria: str, head_text: str) -> list:
    return [
        {"role": "system", "content": "你是科研文献库管理助手，负责把新文献归类入库。严格遵守输出格式，只输出一个 JSON 对象，不要任何解释文字。"},
        {"role": "user", "content": "\n".join([
            "任务：为下面这篇文献确定归类主题、规范文件名，并给出总索引登记行。",
            "",
            "## 主题列表与收录判据",
            criteria,
            "",
            "## 文献题录",
            _meta_block(e),
            "",
            "## PDF 正文（前部节选）",
            head_text,
            "",
            "## 输出要求",
            '1. topic：主主题，只能从上面【】内的主题名中选一个；用户主题提示（hint）明确指向某主题时优先遵循；确实都不合适选 "_待分类"。',
            "2. secondary_topics：这篇文献同时对该主题有用的其它主题名数组（0-3 个，必须来自上面【】）；"
            "判断依据是论文内容与那些主题的收录判据直接相关，而不是泛泛相关。没有就给 []。"
            "文件只会存一份在主主题，其它主题只登记交叉引用，不要复制文件。",
            '3. suggest_new_topic：若认为应新开主题，给出建议名（仅提示，不自动创建），否则空串。',
            '4. pdf_name：按库内惯例「作者姓 年份 - 中文核心内容关键词」，中文关键词，不带 .pdf 后缀。',
            "5. digest_name：配套详解文件名「作者_年份_中文短语详解」，不带 .md 后缀。",
            '6. index_row：总索引「出处」列内容，格式：作者列表（可含机构），"英文原题"，期刊 卷, 页 (年份) · DOI: https://doi.org/…（题录缺失的项跳过，不要编造）。',
            "7. reason：归类理由 1-2 句；若给了 secondary_topics，用半句说明为什么也对它们有用。",
            "",
            '只输出 JSON：{"topic": "...", "secondary_topics": [], "suggest_new_topic": "", '
            '"pdf_name": "...", "digest_name": "...", "reason": "...", "index_row": "..."}',
        ])},
    ]


_DIGEST_SPEC = "\n".join([
    "## 写作要求（详解 md，2500 字以上，公式用 LaTeX，关键数值给足）",
    "结构固定为：",
    "# 作者 年份 — 中文短语（文献主题）详解",
    "> 完整题录引用一行（作者/期刊/卷/页/年份/DOI）",
    "## 1 一句话总结",
    "## 2 摘要（原文与中译）",
    "## 3 研究背景",
    "## 4 实验方法（或理论方法）",
    "## 5 数据处理方法与关键公式",
    "## 6 主要结果（分点，含关键数值）",
    "## 7 讨论与结论",
    "## 8 与本组研究的关联（本组方向：激光驱动动高压实验、VISAR/SOP 诊断、冲击压缩状态方程与材料响应；结合本文内容写实质关联，避免空话）",
    "## 9 存疑问题",
])


def _digest_prompt(e: dict, full_text: str, pdf_name: str, digest_name: str, ocr=False) -> list:
    return [
        {"role": "system", "content": "你是科研文献详解撰写助手。先输出详解 markdown 全文，然后输出一行分隔符 ===CONTENT_BRIEF===，再输出内容简介节。"},
        {"role": "user", "content": "\n".join([
            "为下面文献撰写详解 md 与内容简介节。",
            *(["注意：下面正文由 OCR 识别自扫描件，个别字符（l/1、O/0 等）可能有误，引用原文时保守处理，不要据可疑字符下结论。"] if ocr else []),
            "",
            "## 文献题录",
            _meta_block(e),
            "",
            _DIGEST_SPEC,
            "",
            "分隔符 ===CONTENT_BRIEF=== 之后输出「内容简介节」（将追加到主题文件夹 内容简介.md 末尾，格式照抄）：",
            "## %s" % pdf_name,
            "**引用**: （同题录一行）",
            "**简介**: 2-4 句（做了什么、怎么做的、关键结果）",
            "**关联**: ★与本组研究的关联 1-3 句",
            "**配套详解**: [%s](%s)" % (digest_name, digest_name),
            "",
            "## PDF 全文",
            full_text,
        ])},
    ]


def _read_scanned(rel: str, src: str, job: dict) -> tuple:
    """无文本层 PDF 的兜底读取（2026-11-23）：此前一律判"软件无法通读，请手动归类"，
    扫描版教材/讲义永远卡在收件箱。先用系统 OCR 识别页图，识别不出再退回"仅凭题录"。

    返回 (source_kind, pages, full_text)，source_kind：ocr=识别出可用文本 | meta=仅题录。
    不超过 _OCR_FULL_PAGES 页的整本识别；更长的只认前 12 页＋中间、末页各 1 页
    （够判断是什么书），并标 job["partial"]——没通读就不装通读，调用方不写详解。"""
    import fitz
    from backend.domain import pdfocr, pdftext as _pt
    job["stage"] = STAGES[0] + "（OCR）"
    try:
        with fitz.open(src) as doc:
            if doc.needs_pass:
                raise ValueError("PDF 已加密，无法读取（请先解密或手动归类）")
            n = doc.page_count
    except ValueError:
        raise
    except Exception as ex:
        raise ValueError("PDF 无法打开（文件可能已损坏）: %s" % ex)
    idx = list(range(n)) if n <= _OCR_FULL_PAGES else sorted(set(list(range(12)) + [n // 2, n - 1]))
    got = pdfocr.ocr_pages(src, idx) if n else {}
    pages = _pt.merge_pages(rel, src, got) if got else []
    text = "\n\n".join(p for p in pages if p).strip()
    if len(text) < 40:       # 一页标题/版权页通常只有几十字符——够判断"这是什么"就算识别成功
        job["notes"].append("扫描版：没有文本层，OCR 也未识别出内容——仅凭题录归位")
        return "meta", pages, text
    partial = n > _OCR_FULL_PAGES
    job["partial"] = partial
    job["notes"].append("扫描版：已 OCR 识别 %d/%d 页%s" % (
        len(got), n, "（长文档只认了开头，未通读）" if partial else ""))
    return "ocr", pages, text


def _sort_one(e: dict, depth: str, criteria: str, job: dict) -> None:
    """单篇六阶段梳理；任何阶段失败抛错由 worker 记录（已挪文件的篇目不再回滚）。"""
    from backend.domain import pdftext as _pt

    # ① 提取文本（无文本层 → OCR 兜底，仍不行 → 仅凭题录）
    job["stage"] = STAGES[0]
    if not e.get("file"):
        raise ValueError("未附 PDF：请先补附 PDF，或改用「外部 AI 提示词」流程")
    inbox_dir = inbox._inbox_dir()
    src = os.path.join(inbox_dir, e["file"])
    if os.path.dirname(src) != inbox_dir:
        raise ValueError("收件箱文件路径非法")
    if not os.path.isfile(src):
        raise ValueError("收件箱里的 PDF 不存在: " + e["file"])
    rel = inbox.INBOX_REL + "/" + e["file"]
    pages = _pt.load_cached(rel, src) or []
    full_text = "\n\n".join(p for p in pages if p).strip()
    source_kind = "text"            # text=原生文本层 | ocr=扫描件 OCR 识别 | meta=仅题录
    if len(full_text) < 400:
        source_kind, pages, full_text = _read_scanned(rel, src, job)

    # ② 归类判断
    job["stage"] = STAGES[1]
    head_text = full_text[:20000] if source_kind != "meta" else (
        "（扫描版：没有文本层，OCR 也没识别出内容。请仅依据上面的题录、文件名与用户主题提示判断主题；"
        "pdf_name/digest_name 用题录或文件名里的信息命名，index_row 题录缺失的项跳过，不要编造内容。）")
    decision = _ask_json(_classify_prompt(e, criteria, head_text),
                         max_tokens=6000, temperature=0.2)
    topics = inbox.topic_dirs() + ["_待分类"]
    topic = _match_topic(str(decision.get("topic") or ""), topics, e.get("hint") or "")
    pdf_name = inbox._safe_name(decision.get("pdf_name") or "")
    digest_name = _safe_md_name(decision.get("digest_name") or "")
    index_row = str(decision.get("index_row") or "").strip()[:600] or _fallback_index_row(e)
    reason = str(decision.get("reason") or "").strip()[:400]
    suggest = str(decision.get("suggest_new_topic") or "").strip()[:80]

    # ③ 撰写详解 + 内容简介节（完整模式）。没通读就不写详解：扫描件只在整本
    #    识别且文本量够时才写；长扫描件/仅题录的一律跳过并在备注里说明
    digest_md, brief_md = "", ""
    can_digest = source_kind == "text" or (
        source_kind == "ocr" and not job.get("partial") and len(full_text) >= 6000)
    if depth == "full" and not can_digest:
        job["notes"].append("可读文本不足（扫描版），未写详解——仅归位登记，简介如实标注")
    if depth == "full" and can_digest:
        job["stage"] = STAGES[2]
        out = chat(_digest_prompt(e, full_text[:120000], pdf_name, digest_name, ocr=(source_kind == "ocr")),
                   max_tokens=16000, temperature=0.4)
        parts = out.split("===CONTENT_BRIEF===")
        digest_md = _strip_md_fence(parts[0])
        brief_md = _strip_md_fence(parts[1]) if len(parts) > 1 and parts[1].strip() else ""
        if len(digest_md) < 500:
            raise ValueError("详解生成异常（内容过短），请重试本篇")
        if len(digest_md) < 1200:
            job["notes"].append("详解偏短（%d 字符）" % len(digest_md))
        if not brief_md:
            brief_md = "## %s\n**引用**: %s\n**简介**: %s\n**关联**: 见配套详解「与本研究关联」节。\n**配套详解**: [%s](%s)" % (
                pdf_name, _fallback_index_row(e), reason or "见详解。", digest_name, digest_name)
    if depth == "full" and not brief_md:
        # 没写详解的扫描件：简介如实说明没通读，不装读过
        brief_md = "## %s\n**引用**: %s\n**简介**: %s%s\n**关联**: 待阅读后补充。" % (
            pdf_name, _fallback_index_row(e),
            "（扫描版，无可提取文本，未通读）" if source_kind == "meta"
            else "（扫描版，正文经 OCR 识别，未写详解）", reason or "")

    # ④ 归位入库（挪 PDF + 写详解）
    job["stage"] = STAGES[3]
    topic_dir = Path(str(config.library_root())) / "文献PDF" / topic
    if not topic_dir.is_dir():
        raise ValueError("主题文件夹不存在: " + topic)
    dest = _dedupe_dest(topic, pdf_name)
    Path(src).replace(dest)
    final_pdf = dest.name
    final_digest = ""
    if digest_md:
        dg = _dedupe_dest(topic, digest_name)
        dg.write_text(digest_md.rstrip() + "\n", encoding="utf-8")
        final_digest = dg.name

    # ⑤ 登记（总索引 / 内容简介 / refs 题录）
    if not _log_master_index(topic, final_pdf, index_row, final_digest):
        job["notes"].append("总索引没有「%s」小节，题录未登记（请手动补）" % topic)
    if brief_md:
        brief_md = brief_md.replace(pdf_name, final_pdf)
        if final_digest:
            brief_md = brief_md.replace(digest_name, final_digest)
        # 题头保险：内容简介靠「## PDF 文件名」与文献配对，LLM 把题头写偏就纠正第一行标题
        lines = brief_md.splitlines()
        for i, ln in enumerate(lines):
            if ln.lstrip().startswith("#"):
                if final_pdf not in ln:
                    lines[i] = "## " + final_pdf
                break
        brief_md = "\n".join(lines)
        _append_topic_brief(topic, brief_md)
    _seed_refs(final_pdf, e)
    job["brief"] = bool(brief_md)   # 轻量归位没有加简介节——汇报里要如实说"待补"

    # ⑤b 目录库：登记刚归位的文件、多主题只做交叉引用、随即进 _正本（2026-11-28）
    secondaries = _match_secondaries(decision.get("secondary_topics"), topics, topic)
    try:
        from backend.domain import catalog
        catalog.scan()   # 哈希缓存，单文件开销
        rel = dest.relative_to(config.library_root()).as_posix()
        if secondaries:
            paper_id = catalog.paper_id_of_rel(rel)
            done = []
            for t2 in secondaries:
                if catalog.add_secondary(paper_id, t2, "见 " + topic):
                    catalog.render_topic(t2)   # 目标主题的文末交叉引用块立刻可见
                    done.append(t2)
                else:
                    job["notes"].append("「%s」已有该文献条目，未重复登记" % t2)
            job["secondary"] = done
        catalog.resync_topic(topic)   # 主主题：解析新追加的简介节
        catalog.store_one(rel)        # 新文献立刻进 _正本（原路径留硬链接）
        catalog.render_root_index(apply=True)   # 库根索引的交叉引用总表同步
    except Exception as err:   # 目录库异常不能把一次成功的梳理判失败
        job["notes"].append("目录库登记失败（文献已归位）：%s" % err)

    # ⑥ 核销收件箱条目（PDF 已挪走，不再删文件）
    inbox.remove(e["id"], delete_file=False)
    job.update(ok=True, stage=STAGES[4], topic=topic, pdf_name=final_pdf,
               digest_name=final_digest, reason=reason, suggest_new_topic=suggest,
               detail_chars=len(digest_md), source=source_kind)


# ================================================================ 批次调度

def start_sort(eids=None, depth: str = "full", hints=None, light_ids=None, notify=None, sid: str = "") -> dict:
    """启动梳理批次（后台线程逐篇处理）；返回初始状态快照。

    hints={条目id: 主题名}：启动前一并写入主题提示（省得逐条 set_hint）。
    light_ids=[条目id,…]：这些条目无论 depth 一律轻量（只归位登记）——专著/教材不必通读，
    一次调用就能把"论文写详解、书籍只归位"混在同一批里（一次只能跑一个批次，分两批会撞车）。
    notify(status, sid)：批次结束时在 worker 线程回调——对话助手用它把结果送回
    发起会话并自动汇报（Zcode 后台任务完成唤醒语义）；sid 标记发起会话。"""
    with _lock:
        if _state["running"]:
            raise ValueError("梳理任务正在进行中，请等当前批次完成")
        cfg = config.ai_cfg()
        if not (cfg["base_url"] and cfg["model"]):
            raise ValueError("请先在「工具 → AI 设置」中配置 Base URL 与模型")
        if depth not in ("full", "light"):
            depth = "full"
        for eid, hint in (hints or {}).items():
            if not str(hint or "").strip():
                continue
            try:
                inbox.update(str(eid), {"hint": str(hint).strip()})
            except ValueError:
                raise ValueError("hints 里有不存在的收件箱条目: %s" % eid)
        entries = inbox.list_entries()
        if eids:
            wanted = {str(x) for x in eids}
            entries = [e for e in entries if e.get("id") in wanted]
            if not entries:
                raise ValueError("指定的收件箱条目不存在（可能已被梳理/删除）")
        elif not entries:
            raise ValueError("收件箱是空的，没有可梳理的文献")
        light = {str(x) for x in (light_ids or [])}
        for eid in light:
            if eid not in {e["id"] for e in entries}:
                raise ValueError("light_ids 里有不在本批的条目: %s" % eid)
        now = _now()
        _state.update(running=True, started=now, finished="", depth=depth,
                      total=len(entries), done=0,
                      jobs=[{"id": e["id"], "title": e.get("title") or e.get("file") or "",
                             "file": e.get("file") or "", "stage": "排队中", "ok": None,
                             "error": "", "topic": "", "pdf_name": "", "digest_name": "",
                             "reason": "", "suggest_new_topic": "", "detail_chars": 0,
                             "notes": []} for e in entries])
        snapshot = sort_status()
        threading.Thread(target=_worker, args=([dict(e) for e in entries], depth, notify, sid, light),
                         daemon=True, name="ai-sort").start()
        return snapshot


def _worker(entries: list, depth: str, notify=None, sid: str = "", light=None) -> None:
    light = light or set()
    try:
        criteria = _topic_criteria()
        for i, e in enumerate(entries):
            job = _state["jobs"][i]
            try:
                _sort_one(e, "light" if e["id"] in light else depth, criteria, job)
            except Exception as ex:   # 单篇失败不影响后续篇目
                job.update(ok=False, error=str(ex)[:500])
            _state["done"] = i + 1
            if i < len(entries) - 1:
                time.sleep(0.5)
    finally:   # 线程任何异常都不得把 running 卡在 True（否则前端轮询永挂）
        _state["running"] = False
        _state["finished"] = _now()
        try:
            _log_update_log(depth, light)
        except Exception:
            pass
        if notify:   # 批次结束通知（对话助手：结果回填＋自动汇报）；回调出错不影响批次状态
            try:
                notify(sort_status(), sid)
            except Exception:
                pass


def _log_update_log(depth: str, light=None) -> None:
    """批次结束在总索引更新日志追加一条汇总（成功 0 篇则不写）。"""
    ok_jobs = [j for j in _state["jobs"] if j.get("ok")]
    if not ok_jobs:
        return
    fp = Path(str(config.library_root())) / MASTER_INDEX
    if not fp.is_file():
        return
    seg = "；".join(
        "《%s》→ %s%s" % ((j.get("title") or "")[:30], j.get("topic"),
                         ("（详解 %d 字符）" % j["detail_chars"]) if j.get("detail_chars") else "")
        for j in ok_jobs)
    n_light = sum(1 for j in ok_jobs if j.get("id") in set(light or ()))
    label = "轻量" if (depth == "light" or n_light == len(ok_jobs)) else ("完整" if not n_light else "混合")
    line = "- **%s（AI 梳理·%s）**：收件箱梳理入库 %d/%d 篇：%s。内容简介/总索引/题录同步登记。" % (
        datetime.now().strftime("%Y-%m-%d"), label, len(ok_jobs), len(_state["jobs"]), seg)
    try:
        text = fp.read_text(encoding="utf-8", errors="replace").rstrip() + "\n\n" + line + "\n"
        _atomic_write(fp, text)
    except OSError:
        pass


def sort_brief() -> dict:
    """给顶栏「✨ AI 助手」徽标的批次摘要：是否在跑、进度、当前篇目所处阶段（不含 jobs 明细）。"""
    with _lock:
        cur = next((j for j in _state["jobs"] if j.get("ok") is None
                    and j.get("stage") not in ("排队中", "")), None)
        return {"running": bool(_state["running"]), "done": _state["done"], "total": _state["total"],
                "stage": cur.get("stage") if _state["running"] and cur else ""}


def sort_status() -> dict:
    """批次状态快照（深拷贝，供前端轮询）。"""
    with _lock:
        return {k: (v if k != "jobs" else [dict(j) for j in v]) for k, v in _state.items()}
