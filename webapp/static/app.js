/* 研究文献库浏览器 — 单页应用（原生 JS，无框架）
   2026-08-22 新增研究辅助：星级/优先级/阅读状态/标签/笔记/阅读队列/矩阵/速记 */
"use strict";

const state = {
  libView: "cards",
  tlRange: null,   // {min, max} 年份范围；null = 全部
  data: null,
  refs: null,      // 2026-10-24 P1：/api/refs 结果（files+stats），仪表盘题录统计用
  pool: null,      // 2026-10-24 O3：池明细懒加载（vPool 用，/api/pool）
  study: null,     // 2026-10-24：学习资料清单（/api/study，其他文档页）
  libSearch: "",
  libPdf: true,    // 2026-10-24 P4：文献库搜索是否含 PDF 全文（默认开）
  cardCompact: localStorage.getItem("lit-card-compact") !== "0",   // 2026-10-24 卡片紧凑模式（默认开）
  libFilter: { sort: "default", status: "", tag: "" },
  noteDraft: { file: "", text: "", mode: "edit", saved: "" },
};

/* ------------------------------------------------ 工具 */
const $ = (sel, el = document) => el.querySelector(sel);
const view = () => $("#view");

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
}
function fileUrl(relPath) { return "/file/" + encodeURIComponent(relPath); }

async function post(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json();
}

/* 用本机 WPS 打开 PDF（失败时退回浏览器预览并提示） */
async function openPdf(relPath) {
  try {
    const r = await fetch("/open?path=" + encodeURIComponent(relPath));
    const d = await r.json();
    if (!d.ok) {
      alert("WPS 打开失败：" + (d.error || "未知错误") + "\n已改为浏览器预览。");
      window.open(fileUrl(relPath), "_blank");
    }
  } catch (e) {
    alert("无法调用本地服务：" + e + "\n已改为浏览器预览。");
    window.open(fileUrl(relPath), "_blank");
  }
}

function fmtSize(n) {
  if (n > 1048576) return (n / 1048576).toFixed(1) + " MB";
  if (n > 1024) return (n / 1024).toFixed(0) + " KB";
  return n + " B";
}

/* 2026-09-28：一键复制引用——把内容简介.md 登记的「引用」行（Markdown）净化为干净纯文本：
   链接 [DOI](url) 转 url、去掉粗体星号装饰、截断「注：…」库内勘误尾注、去（OA）等获取方式标记 */
function plainCite(p) {
  let c = String(p.citation || "").trim();
  if (!c) return "";
  c = c.replace(/。\s*\*\*注\*\*[\s\S]*$/, "。");
  c = c.replace(/\[([^\]]+)\]\(([^)]+)\)/g, "$2");
  c = c.replace(/\*\*([^*]+)\*\*/g, "$1").replace(/\*([^*]+)\*/g, "$1");
  c = c.replace(/[（(]\s*(?:OA|开放获取|Open Access|免费?全文|CC[\w -]{0,12})\s*[)）]/g, "");
  return c.replace(/\s{2,}/g, " ").replace(/\s*·\s*/g, " · ").replace(/\s+([，。；）])/g, "$1").trim();
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (e) { /* 非安全上下文（如局域网 IP 访问分享版）回退 execCommand */
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.cssText = "position:fixed;top:-999px;opacity:0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) { }
    ta.remove();
    return ok;
  }
}

/* 阅读状态 / 优先级 元数据 */
const STATUS = {
  unread:   { label: "未读",   cls: "st-unread" },
  skim:     { label: "略读",   cls: "st-skim" },
  deep:     { label: "精读",   cls: "st-deep" },
  reviewed: { label: "已复盘", cls: "st-reviewed" },
};
const STATUS_ORDER = ["unread", "skim", "deep", "reviewed"];
const PRIORITY = {
  "":    { label: "—",   cls: "" },
  high:  { label: "高",  cls: "pr-high" },
  mid:   { label: "中",  cls: "pr-mid" },
  low:   { label: "低",  cls: "pr-low" },
};
const PRIO_ORDER = ["", "high", "mid", "low"];

/* 2026-10-24 P1：题录类型/来源标签 */
const REF_TYPES = [["article-journal", "期刊论文"], ["thesis", "学位论文"], ["report", "报告"],
                   ["book", "专著"], ["chapter", "书章"], ["paper-conference", "会议论文"],
                   ["manuscript", "预印本"], ["dataset", "数据集"], ["webpage", "网页"], ["misc", "其他"]];
const REF_SOURCE_LABEL = { parsed: "引用行解析", pool: "文献池反哺", crossref: "Crossref",
                           pdf: "PDF 提取", manual: "手工" };

function findPaper(file) {
  for (const t of state.data.topics)
    for (const p of t.papers)
      if (p.file === file) return p;
  return null;
}

/* 本地补丁 + 保存到服务端（不动整页数据，避免丢失笔记草稿） */
async function saveMeta(file, patch) {
  const p = findPaper(file);
  if (p) Object.assign(p, patch);
  await post("/api/meta", { file, patch });
}

/* ------------------------------------------------ Markdown + 公式 */
function mdToHtml(text) {
  const store = [];
  let t = String(text ?? "");
  t = t.replace(/\$\$([\s\S]+?)\$\$/g, m => { store.push(m); return "@@MJ" + (store.length - 1) + "M@@"; });
  t = t.replace(/\$([^$\n]+?)\$/g, m => { store.push(m); return "@@MJ" + (store.length - 1) + "M@@"; });
  /* GFM 会把成对 ~ 解释为删除线（2026-09-09 issue 14:52）：笔记常以 ~ 表示"约"，
     如 "~100 GPa ... ~5000 K" 会被划掉中段——先整体摘出 ~ 串，解析后原样放回 */
  t = t.replace(/~+/g, m => { store.push(m); return "@@MJ" + (store.length - 1) + "M@@"; });
  let h;
  if (window.marked) {
    try { marked.setOptions({ breaks: false, gfm: true }); h = marked.parse(t); }
    catch (e) { h = fallbackMd(t); }
  } else h = fallbackMd(t);
  return h.replace(/@@MJ(\d+)M@@/g, (m, i) => store[+i]);
}

function fallbackMd(text) {
  let h = esc(text);
  h = h.replace(/^### +(.+)$/gm, "<h3>$1</h3>")
       .replace(/^## +(.+)$/gm, "<h2>$1</h2>")
       .replace(/^# +(.+)$/gm, "<h1>$1</h1>")
       .replace(/^&gt; +(.+)$/gm, "<blockquote>$1</blockquote>")
       .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
       .replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2" target="_blank">$1</a>')
       .replace(/\n{2,}/g, "</p><p>").replace(/\n/g, "<br>");
  return "<p>" + h + "</p>";
}

/* MathJax 按需加载（2026-10-24 O2）：2.1MB 脚本只在正文含公式标记时注入一次。
   探索笔记 Vditor 编辑器用自带 KaTeX 渲染，不依赖全局 MathJax。 */
let _mathJaxReady = null;
function mathJaxNeeded(el) {
  const t = el && el.textContent || "";
  return t.includes("$") || t.includes("\\(");
}
async function ensureMathJax() {
  if (window.MathJax && MathJax.typesetPromise) return;
  if (!_mathJaxReady) {
    _mathJaxReady = new Promise((ok, no) => {
      const s = document.createElement("script");
      s.src = "/static/mathjax-tex-svg.js";
      s.onload = ok;
      s.onerror = () => { _mathJaxReady = null; s.remove(); no(new Error("MathJax 加载失败")); };
      document.head.appendChild(s);
    });
  }
  await _mathJaxReady;
}

async function typesetMath(el) {
  if (!el || !mathJaxNeeded(el)) return;
  try {
    await ensureMathJax();
    if (MathJax.startup && MathJax.startup.promise) await MathJax.startup.promise;
    await MathJax.typesetPromise([el]);
  } catch (e) { /* 公式语法错误/脚本缺失不阻断页面 */ }
}

/* ------------------------------------------------ 小部件 HTML */
function starRow(p, interactive = true) {
  let s = '<span class="stars' + (interactive ? " clickable" : "") + '" data-file="' + esc(p.file) + '">';
  for (let i = 1; i <= 5; i++)
    s += '<span class="st' + (i <= p.rating ? " on" : "") + '" data-star="' + i + '">★</span>';
  return s + "</span>";
}
function statusChip(p) {
  const st = STATUS[p.status] || STATUS.unread;
  return '<span class="status-chip clickable ' + st.cls + '" data-file="' + esc(p.file) + '" data-status="cycle" title="点击切换状态">' + st.label + "</span>";
}
function priorityChip(p) {
  const pr = PRIORITY[p.priority] ?? PRIORITY[""];
  return '<span class="prio-chip clickable ' + pr.cls + '" data-file="' + esc(p.file) + '" data-priority="cycle" title="点击切换优先级">' + (p.priority ? "优先·" + pr.label : "优先级") + "</span>";
}
function tagChips(p, removable = true) {
  return (p.tags || []).map(t =>
    '<span class="tag">' + esc(t) +
    (removable ? ' <b class="tag-x" data-file="' + esc(p.file) + '" data-tagrm="' + esc(t) + '" title="移除">×</b>' : "") +
    "</span>").join("");
}

/* ------------------------------------------------ 全局事件委托 */
document.addEventListener("click", e => {
  /* 引用菜单外点按即关闭 */
  if (document.getElementById("cite-menu") && !e.target.closest("#cite-menu")) closeCiteMenu();

  /* 2026-10-24 紧凑模式：点击引用行文本展开/收起本卡（链接点击不拦截） */
  const cexp = e.target.closest(".paper-card.compact .p-cite-text");
  if (cexp && e.target.tagName !== "A") {
    cexp.closest(".paper-card").classList.toggle("expand");
    return;
  }

  const pdf = e.target.closest("[data-pdf]");
  if (pdf) { e.preventDefault(); openPdf(pdf.dataset.pdf); return; }

  /* 2026-10-24 P2：引用下拉菜单（卡片/工作台「⧉ 引用 ▾」） */
  const cm2 = e.target.closest("[data-citemenu]");
  if (cm2) {
    openCiteMenu(cm2, cm2.dataset.citemenu);
    e.stopPropagation();
    return;
  }

  /* 2026-10-24 P2 起「复制引用」由 data-citemenu 下拉承接；旧 data-citecopy
     处理器已无生产者，全局审计 D2 移除（plainCite 仍用于菜单「纯文本」项） */

  /* 2026-10-24 P1：DOI 徽标 / citekey 徽标点击复制 */
  const dc = e.target.closest("[data-doicopy]");
  if (dc) {
    const p = findPaper(dc.dataset.doicopy);
    const doi = p && p.ref && p.ref.doi;
    if (!doi) return;
    copyText(doi).then(ok => {
      dc.classList.add("done");
      const old = dc.textContent;
      dc.textContent = "✓ 已复制";
      setTimeout(() => { dc.classList.remove("done"); dc.textContent = old; }, 1500);
    });
    return;
  }
  const ck = e.target.closest("[data-ckcopy]");
  if (ck) {
    copyText(ck.dataset.ckcopy).then(ok => {
      const old = ck.textContent;
      ck.textContent = "✓ 已复制";
      setTimeout(() => { ck.textContent = old; }, 1500);
    });
    return;
  }

  const star = e.target.closest("[data-star]");
  if (star) {
    const file = star.closest("[data-file]").dataset.file;
    const p = findPaper(file);
    const v = +star.dataset.star === p.rating ? 0 : +star.dataset.star;
    saveMeta(file, { rating: v }).then(router);
    return;
  }
  const st = e.target.closest("[data-status]");
  if (st) {
    const file = st.dataset.file, p = findPaper(file);
    const next = STATUS_ORDER[(STATUS_ORDER.indexOf(p.status) + 1) % 4];
    saveMeta(file, { status: next }).then(router);
    return;
  }
  const pr = e.target.closest("[data-priority]");
  if (pr) {
    const file = pr.dataset.file, p = findPaper(file);
    const next = PRIO_ORDER[(PRIO_ORDER.indexOf(p.priority || "") + 1) % 4];
    saveMeta(file, { priority: next }).then(router);
    return;
  }
  const tr = e.target.closest("[data-tagrm]");
  if (tr) {
    const p = findPaper(tr.dataset.file);
    saveMeta(tr.dataset.file, { tags: p.tags.filter(t => t !== tr.dataset.tagrm) }).then(router);
    return;
  }
  const qt = e.target.closest("[data-queue]");
  if (qt) {
    const p = findPaper(qt.dataset.queue);
    if (p) saveMeta(p.file, { queued: !p.queued }).then(router);
    return;
  }
  /* 2026-09-05 issue 11:08：人工评注编辑（文献卡片/工作台） */
  const cm = e.target.closest("[data-comment]");
  if (cm) {
    const p = findPaper(cm.dataset.comment);
    const cur = p ? (p.comment || "") : "";
    const v = prompt("人工评注（卡片页醒目展示，留空清除；≤500 字）：", cur);
    if (v !== null) saveMeta(cm.dataset.comment, { comment: v }).then(router);
    return;
  }
  /* 2026-09-05 issue 11:08：文献池条目评注编辑 */
  const pc = e.target.closest("[data-pcomment]");
  if (pc) {
    const entry = (state.pool || []).find(x => x.id === pc.dataset.pcomment);
    const v = prompt("人工评注（池卡片醒目展示，留空清除；≤500 字）：", entry ? (entry.comment || "") : "");
    if (v !== null) post("/api/pool", { id: pc.dataset.pcomment, comment: v })
      .then(() => fetchPool(true)).then(refreshData).then(router);
    return;
  }
  /* 2026-09-05 issue 11:12：问题面板——库内即时检索（离线 AI 代餐） */
  const qs = e.target.closest("[data-qsearch]");
  if (qs) {
    runQuestionSearch(qs.dataset.qsearch);
    return;
  }
  const dn = e.target.closest("[data-done]");
  if (dn) {
    // 2026-08-31 issue 16:20：立即禁用按钮防连点产生重复记录（服务端也已按文件去重）
    dn.disabled = true;
    dn.textContent = "✓ 已记录";
    const p = findPaper(dn.dataset.done);
    if (p) post("/api/readlog", {
      file: p.file,
      title: p.author_year + " — " + p.keywords,
      topic: (p.path || "").split("/")[1] || (p.path || "").split("/")[0] || "",
    }).then(refreshData);
    return;
  }
  const qn = e.target.closest("[data-qn-remove]");
  if (qn) { post("/api/quicknote", { remove: qn.dataset.qnRemove }).then(refreshData); return; }
  const wl = e.target.closest("[data-wl-remove]");
  if (wl) { post("/api/wishlist", { remove: wl.dataset.wlRemove }).then(refreshData); return; }
});

/* 标签添加（回车或按钮） */
function bindTagInput(inputSel, file) {
  const input = $(inputSel);
  if (!input) return;
  const add = () => {
    const v = input.value.trim().replace(/^#/, "");
    if (!v) return;
    const p = findPaper(file);
    if (p && !p.tags.includes(v)) saveMeta(file, { tags: [...p.tags, v] }).then(router);
    input.value = "";
  };
  input.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); add(); } };
  const btn = $("#tagadd-btn");
  if (btn && btn.dataset.for === file) btn.onclick = add;
}

/* ------------------------------------------------ 数据加载 */
/* 引用建议边后台加载（2026-09-29 移出 /api/data：全量计算拖慢启动）。
   仅时间线/文献工作台用到；就绪后若正在相关视图则补渲染一次。 */
async function fetchCites() {
  try {
    const r = await fetch("/api/cites");
    const d = await r.json();
    if (!state.data) return;
    state.data.citation_suggest = d.citation_suggest || [];
    state.data.citation_doi = d.citation_doi || [];   /* 2026-11-04：DOI 精确引用边（实测事实） */
    const h = location.hash || "";
    if (h.startsWith("#/timeline") || h.startsWith("#/paper")) router();
  } catch (e) { /* 建议边加载失败不阻断页面 */ }
}

async function refreshData() {
  const r = await fetch("/api/data");
  const prevCites = state.data ? state.data.citation_suggest : null;
  const prevDoiCites = state.data ? state.data.citation_doi : null;
  state.data = await r.json();
  if (!state.data.citation_suggest && prevCites) state.data.citation_suggest = prevCites;
  if (!state.data.citation_doi && prevDoiCites) state.data.citation_doi = prevDoiCites;
  renderFooter(); refreshNav();
  fetchCites();   /* 后台刷新建议边（详解/忽略清单可能已变） */
  fetchRefs();    /* 2026-10-24 P1：后台拉题录统计（卡片/工作台用 p.ref，此为仪表盘统计） */
  router();
}

/* 2026-10-24 O3：池明细懒加载（/api/data 不再携带 pool 数组） */
async function fetchPool(force = false) {
  if (state.pool && !force) return state.pool;
  try {
    const r = await fetch("/api/pool");
    state.pool = (await r.json()).pool || [];
  } catch (e) { state.pool = null; }   // 失败保持 null：vPool 显示错误态并可重试
  return state.pool;
}

/* 2026-10-24 P1：题录统计（/api/data 已带各篇 p.ref；这里只补全库统计与补全进度） */
async function fetchRefs() {
  try {
    const r = await fetch("/api/refs");
    state.refs = await r.json();
    if ((location.hash || "").startsWith("#/todos")) renderRefStats();
  } catch (e) { /* 题录统计加载失败不阻断页面 */ }
}

function renderRefStats() {
  const box = $("#ref-stats");
  if (!box || !state.refs) return;
  const s = state.refs.stats || {};
  const e = s.enrich || {};
  const pct = s.total ? Math.round(s.with_ref * 100 / s.total) : 0;
  box.innerHTML = `
    <div class="ref-stat-line">有题录 <b>${s.with_ref ?? 0}</b>/${s.total ?? 0}（${pct}%）
      · 含 DOI <b>${s.with_doi ?? 0}</b> · 完整题录 <b>${s.full ?? 0}</b> · 已核对 <b>${s.verified ?? 0}</b>
      ${e.running ? `· <span class="ref-running">补全中 ${e.done}/${e.total}…</span>` : ""}</div>
    <div class="ref-stat-btns">
      <button class="btn small" id="refs-build">⚙ 离线解析（引用行+池）</button>
      <button class="btn primary small" id="refs-enrich" ${e.running ? "disabled" : ""}>🌐 联网补全（后台，Crossref）</button>
      <button class="btn small" id="refs-missing">📋 缺口清单</button>
      <button class="btn small" id="refs-dupes">👥 重复检测</button>
      <button class="btn small" id="pdf-index">📕 PDF 全文索引</button>
      <span class="muted small" id="refs-hint">${e.running ? "" : (e.finished_at ? "上次补全：" + e.finished_at : "")}</span>
    </div>
    <div id="ref-detail" style="margin-top:10px"></div>`;
  $("#refs-build").onclick = async () => {
    $("#refs-hint").textContent = "解析中…";
    const r = await post("/api/refs/build", {});
    $("#refs-hint").textContent = `新建 ${r.created ?? 0} 条，补空/重建 ${r.filled ?? 0} 条 ✓`;
    await fetchRefs(); refreshData();
  };
  $("#refs-enrich").onclick = async () => {
    const r = await post("/api/refs/enrich", {});
    $("#refs-hint").textContent = r.started ? `已启动：${r.total} 篇排队（PDF 提取 + Crossref）` : (r.reason || "");
    if (r.started) pollEnrich();
  };
  $("#refs-missing").onclick = () => renderMissingList();
  $("#refs-dupes").onclick = () => renderDupesList();
  $("#pdf-index").onclick = () => renderPdfIndex();
}

/* P4：缺口清单（缺 DOI/题名/年份，可逐条或批量补全） */
async function renderMissingList() {
  const box = $("#ref-detail");
  box.innerHTML = '<div class="muted small">读取缺口清单…</div>';
  const d = await (await fetch("/api/refs/missing")).json();
  const gapLabel = { doi: "DOI", title: "题名", year: "年份" };
  const rows = (d.missing || []).slice(0, 120).map(x => `
    <div class="miss-row" ${x.expect_no_doi ? 'style="opacity:.62"' : ""}>
      <span class="miss-label">${esc(x.label)}</span>
      <span class="miss-gaps">${x.is_thesis ? "🎓 " : ""}${x.gaps.map(g => "缺" + (gapLabel[g] || g)).join("·")}${x.expect_no_doi ? "（此类通常无 DOI，可忽略）" : ""}</span>
      <button class="btn ghost small" data-miss-fix="${esc(x.file)}" title="PDF 提取 + Crossref 补全此篇">补全</button>
    </div>`).join("");
  box.innerHTML = `
    <div class="section-title" style="font-size:.9rem">缺口清单（${(d.missing || []).length} 篇 / 共 ${d.total}；${(d.missing || []).filter(x => x.no_record).length} 篇完全无题录）</div>
    <div class="muted small" style="margin:-4px 0 8px">「补全」走 PDF 首页提取 → Crossref 联网；批量用上方「🌐 联网补全」（全库缺口排队）</div>
    <div class="miss-list">${rows || '<div class="muted small">没有缺口 🎉</div>'}</div>`;
  box.querySelectorAll("[data-miss-fix]").forEach(b => b.onclick = async () => {
    b.disabled = true; b.textContent = "…";
    const r = await post("/api/refs/enrich", { files: [b.dataset.missFix] });
    if (r && r.started === false) { b.textContent = r.reason || "未排队"; b.disabled = false; return; }
    b.textContent = "已排队 ✓";
    setTimeout(renderMissingList, 2500);
  });
}

/* P4：重复检测报告（同 DOI / 同题名） */
async function renderDupesList() {
  const box = $("#ref-detail");
  box.innerHTML = '<div class="muted small">检测中…</div>';
  const d = await (await fetch("/api/refs/dupes")).json();
  if (!(d.pairs || []).length) {
    box.innerHTML = '<div class="muted small">未发现 DOI / 题名重复的条目对 ✓</div>';
    return;
  }
  box.innerHTML = `
    <div class="section-title" style="font-size:.9rem">疑似重复（${d.pairs.length} 对 · 仅报告，请人工判断后处理文件）</div>
    ${d.pairs.map(p => `
      <div class="miss-row" style="flex-wrap:wrap">
        <span class="miss-gaps">${p.by === "doi" ? "同 DOI" : "同题名"}</span>
        ${p.files.map(fn => `<a href="#/paper/${encodeURIComponent(fn)}" style="color:var(--primary);font-size:.82rem">${esc(p.meta[fn].label)}</a>`).join(" ⇄ ")}
      </div>`).join("")}`;
}

/* P4：PDF 全文索引状态与构建 */
let _pdfIdxTimer = null;
async function renderPdfIndex() {
  clearInterval(_pdfIdxTimer);
  const box = $("#ref-detail");
  const st = await (await fetch("/api/pdftext/status")).json();
  const stat = state.data.stats || {};
  box.innerHTML = `
    <div class="section-title" style="font-size:.9rem">📕 PDF 全文索引（文献库搜索 📄 PDF 开关的数据源）</div>
    <div class="ref-stat-line">已缓存 <b>${st.cached ?? 0}</b> 个 PDF（${fmtSize(st.size ?? 0)}）
      ${st.running ? `· <span class="ref-running">构建中 ${st.done}/${st.total}…</span>` : (st.finished_at ? `· 上次构建 ${st.finished_at}` : "")}
      ${st.errors ? `· <span title="fitz 打不开的损坏/加密 PDF">失败 ${st.errors}</span>` : ""}</div>
    <div style="margin-top:6px">
      <button class="btn primary small" id="pdf-build" ${st.running ? "disabled" : ""}>${st.cached ? "🔄 刷新索引（增量，mtime 变化才重抽）" : "📕 构建全文索引（全库约 30 秒，后台）"}</button>
      <span class="muted small">增量更新：新入库 PDF 自动识别；文献库共 ${stat.pdf_total ?? "?"} 个 PDF</span>
    </div>`;
  const b = $("#pdf-build");
  if (b) b.onclick = async () => {
    const r = await post("/api/pdftext/build", {});
    if (!r.started) return;
    _pdfIdxTimer = setInterval(async () => {
      try {
        const s2 = await (await fetch("/api/pdftext/status")).json();
        if (!s2.running) {
          clearInterval(_pdfIdxTimer);
          if (box.querySelector(".pdf-hit, .miss-list") || box.textContent.includes("全文索引")) renderPdfIndex();
          return;
        }
        const hint = box.querySelector(".ref-stat-line");
        if (hint) hint.innerHTML = `构建中 <b>${s2.done}/${s2.total}</b>…`;
      } catch (e) { /* 下轮再查 */ }
    }, 1500);
  };
}

let _enrichTimer = null;
function pollEnrich() {
  clearInterval(_enrichTimer);
  _enrichTimer = setInterval(async () => {
    try {
      const e = await (await fetch("/api/refs/progress")).json();
      if (!e.running) {
        clearInterval(_enrichTimer);
        await fetchRefs();
        refreshData();
      }
    } catch (e) { /* 下轮再查 */ }
  }, 2000);
}
async function refreshNav() {
  const pb = $("#nav-pool-badge");
  if (pb) {
    const n = state.data.pool_pending || 0;
    pb.textContent = n ? String(n) : "";
    pb.style.display = n ? "" : "none";
  }
  const qb = $("#nav-queue-badge");
  if (qb) {
    const n = state.data.queue_count || 0;
    qb.textContent = n ? String(n) : "";
    qb.style.display = n ? "" : "none";
  }
  /* 2026-09-05 issue 23:34：问题面板待答数徽标 */
  const qab = $("#nav-qa-badge");
  if (qab) {
    const n = (state.data.quick_notes || []).filter(q => q.kind === "question" && !q.answer).length;
    qab.textContent = n ? String(n) : "";
    qab.style.display = n ? "" : "none";
  }
}
function renderFooter() {
  if (state.data) {
    $("#footer").textContent =
      `数据扫描于 ${state.data.generated_at} · 每次打开页面实时读取文献库${state.data.lib_root ? " · " + state.data.lib_root : ""}`;
  }
}

/* ------------------------------------------------ P2：样式引用（citeproc-js 本地化，2026-10-24） */
const CITE_STYLES = [
  { id: "gbt-numeric", file: "gbt-7714-2015-numeric.csl", label: "GB/T 7714（顺序编码）", locale: "zh-CN" },
  { id: "gbt-ad", file: "gbt-7714-2015-author-date.csl", label: "GB/T 7714（著者-出版年）", locale: "zh-CN" },
  { id: "aip", file: "american-institute-of-physics.csl", label: "AIP／物理期刊（APS 同形）", locale: "en-US" },
  { id: "apa", file: "apa.csl", label: "APA 7", locale: "en-US" },
  { id: "ieee", file: "ieee.csl", label: "IEEE", locale: "en-US" },
  { id: "nature", file: "nature.csl", label: "Nature（顺序编码）", locale: "en-US" },
];
const CSL_TYPE_MAP = { "article-journal": "article-journal", "thesis": "thesis", "report": "report",
  "book": "book", "chapter": "chapter", "paper-conference": "paper-conference",
  "manuscript": "manuscript", "dataset": "dataset", "webpage": "webpage", "misc": "article" };
const citeAssets = { ready: null, locales: {}, styles: {} };

function loadScriptOnce(src) {
  if (loadScriptOnce.done?.has(src)) return Promise.resolve();
  return new Promise((ok, no) => {
    const s = document.createElement("script");
    s.src = src; s.onload = () => { (loadScriptOnce.done ||= new Set()).add(src); ok(); };
    s.onerror = () => no(new Error("加载失败: " + src));
    document.head.appendChild(s);
  });
}

async function ensureCiteproc() {
  if (!citeAssets.ready) {
    citeAssets.ready = (async () => {
      await loadScriptOnce("/static/vendor/citeproc.js");
      const [en, zh] = await Promise.all([
        fetch("/static/csl/locales-en-US.xml").then(r => r.text()),
        fetch("/static/csl/locales-zh-CN.xml").then(r => r.text()),
      ]);
      citeAssets.locales["en-US"] = en;
      citeAssets.locales["zh-CN"] = zh;
    })();
  }
  return citeAssets.ready;
}

async function cslXml(styleId) {
  const st = CITE_STYLES.find(s => s.id === styleId);
  if (!citeAssets.styles[styleId]) {
    citeAssets.styles[styleId] = await fetch("/static/csl/" + st.file).then(r => {
      if (!r.ok) throw new Error("样式文件缺失: " + st.file);
      return r.text();
    });
  }
  return citeAssets.styles[styleId];
}

function cslItemFromPaper(p) {
  const r = p.ref || {};
  const it = { id: p.file, type: CSL_TYPE_MAP[r.type] || "article" };
  if (r.title) it.title = r.title;
  const au = (r.authors || []).filter(a => a && (a.family || a.literal))
    .map(a => a.literal ? { literal: a.literal }
            : a.given ? { family: a.family, given: a.given } : { family: a.family });
  if (au.length) it.author = au;
  if (r.container) it["container-title"] = r.container;
  if (r["container-short"]) it["container-title-short"] = r["container-short"];
  if (r.volume) it.volume = String(r.volume);
  if (r.issue) it.issue = String(r.issue);
  if (r.pages) it.page = String(r.pages);
  if (r.publisher) it.publisher = r.publisher;
  if (r.lang) it.language = r.lang;
  if (r.doi) it.DOI = r.doi;
  if (r.url) it.URL = r.url;
  if (r.year && Number.isFinite(parseInt(r.year, 10))) {
    const parts = [parseInt(r.year, 10)];
    const m = String(r.date || "").match(/^\d{4}[-/](\d{1,2})(?:[-/](\d{1,2}))?/);
    if (m) { const mo = parseInt(m[1], 10); if (Number.isFinite(mo)) { parts.push(mo);
      if (m[2]) { const d = parseInt(m[2], 10); if (Number.isFinite(d)) parts.push(d); } } }
    it.issued = { "date-parts": [parts] };
  }
  return it;
}

/* papers → 该样式参考文献条目（HTML 数组）；供单条复制与批量 md 导出共用 */
async function renderStyleBib(styleId, papers) {
  await ensureCiteproc();
  const st = CITE_STYLES.find(s => s.id === styleId);
  const registry = {};
  const ids = [];
  for (const p of papers) {
    const it = cslItemFromPaper(p);
    if (!it.title && !it.author) continue;   // 空题录不进参考文献表
    registry[it.id] = it;
    ids.push(it.id);
  }
  if (!ids.length) throw new Error("所选文献均无结构化题录（先在工作台补全题录）");
  const sys = {
    retrieveLocale: lang => citeAssets.locales[lang] || citeAssets.locales["en-US"],
    retrieveItem: id => registry[id],
  };
  const engine = new CSL.Engine(sys, await cslXml(styleId), st.locale);
  engine.updateItems(ids);
  const [meta, entries] = engine.makeBibliography();
  return { entries, meta, ids };
}

function bibHtmlToMd(h) {
  return h.replace(/<i>/g, "*").replace(/<\/i>/g, "*")
    .replace(/<b>/g, "**").replace(/<\/b>/g, "**")
    .replace(/<sup>/g, "^").replace(/<\/sup>/g, "")
    .replace(/<sub>/g, "_").replace(/<\/sub>/g, "")
    .replace(/<\/?span[^>]*>/g, "")
    .replace(/<\/div>/g, " ")          /* second-field-align 容器 → 空格（[1] 与条目间） */
    .replace(/<div[^>]*>/g, "")
    .replace(/<a [^>]*href="([^"]*)"[^>]*>([^<]*)<\/a>/g, "[$2]($1)")
    .replace(/&#38;/g, "&").replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&nbsp;/g, " ")
    .replace(/\s{2,}/g, " ")
    .trim();
}

/* 单篇引用下拉菜单（卡片/工作台共用） */
function closeCiteMenu() { document.getElementById("cite-menu")?.remove(); }

async function openCiteMenu(btn, file) {
  closeCiteMenu();
  const p = findPaper(file);
  if (!p) return;
  const r = p.ref || {};
  const menu = document.createElement("div");
  menu.className = "cite-menu";
  menu.id = "cite-menu";
  const styleItems = CITE_STYLES.map(s =>
    `<button class="cm-item" data-cm-style="${s.id}" data-cm-file="${esc(file)}" ${r.title ? "" : "disabled"}>${esc(s.label)}</button>`).join("");
  menu.innerHTML = `
    <div class="cm-head">复制引用 · ${esc(p.author_year)}</div>
    <div class="cm-sec">样式化引用（citeproc 渲染）</div>
    ${styleItems}
    <div class="cm-sec">文本与格式</div>
    <button class="cm-item" data-cm-plain="${esc(file)}">纯文本（现行净化，无需题录）</button>
    <button class="cm-item" data-cm-bib="${esc(file)}" ${r.title ? "" : "disabled"}>BibTeX（.bib 条目）</button>
    <button class="cm-item" data-cm-ris="${esc(file)}" ${r.title ? "" : "disabled"}>RIS（EndNote/Zotero 导入）</button>
    <button class="cm-item" data-cm-json="${esc(file)}" ${r.title ? "" : "disabled"}>CSL JSON</button>
    <div class="cm-sec">引用键与链接</div>
    <button class="cm-item" data-cm-pandoc="${esc(file)}" ${r.citekey ? "" : "disabled"}>[@${esc(r.citekey || "")}]（pandoc 写作）</button>
    <button class="cm-item" data-cm-doi="${esc(file)}" ${r.doi || (p.citation || "").includes("10.") ? "" : "disabled"}>DOI 链接</button>
    <div class="cm-tip" id="cm-tip">${r.title ? "" : "⚠ 本篇无结构化题录——样式/BibTeX/RIS 不可用；可在工作台「题录信息」补全"}</div>`;
  document.body.appendChild(menu);
  const rect = btn.getBoundingClientRect();
  menu.style.top = Math.max(8, Math.min(window.innerHeight - 380, rect.bottom + 6)) + "px";
  menu.style.left = Math.max(8, Math.min(window.innerWidth - 340, rect.left - 140)) + "px";
  menu.addEventListener("click", e => { e.stopPropagation(); onCiteMenuClick(e); });
}

async function onCiteMenuClick(e) {
  const b = e.target.closest("button");
  if (!b || b.disabled) return;
  const tip = document.getElementById("cm-tip");
  const busy = t => { tip.textContent = t; };
  const done = t => { tip.textContent = "✓ 已复制：" + t; setTimeout(closeCiteMenu, 900); };
  const fail = t => { tip.textContent = "✗ " + t; };
  const file = b.dataset.cmStyle || b.dataset.cmPlain || b.dataset.cmBib || b.dataset.cmRis ||
               b.dataset.cmJson || b.dataset.cmPandoc || b.dataset.cmDoi;
  const p = findPaper(file);
  if (!p) return;
  try {
    if (b.dataset.cmStyle) {
      busy("渲染中…");
      const { entries } = await renderStyleBib(b.dataset.cmStyle, [p]);
      if (await copyText(bibHtmlToMd(entries[0] || ""))) done(b.textContent);
    } else if (b.dataset.cmPlain) {
      const text = plainCite(p);
      if (!text) return fail("该文献未登记引用行");
      if (await copyText(text)) done("纯文本");
    } else if (b.dataset.cmBib || b.dataset.cmRis || b.dataset.cmJson) {
      busy("生成中…");
      const fmt = b.dataset.cmBib ? "bib" : b.dataset.cmRis ? "ris" : "json";
      const q = "/api/export?format=" + fmt + "&files=" + encodeURIComponent(p.file) + "&name=单篇_" + fmt;
      const r = await (await fetch(q)).json();
      if (r.error) return fail(r.error);
      let body = (r.content || "").trim();
      const ty = body.indexOf("TY  -");   /* RIS：剥掉头部说明行，从 TY 开始 */
      if (fmt === "ris" && ty > 0) body = body.slice(ty);
      body = body.replace(/^%+.*\n+/m, "").replace(/^文献库浏览器导出.*\n+/m, "").trim();
      if (await copyText(body)) done(fmt.toUpperCase());
    } else if (b.dataset.cmPandoc) {
      if (await copyText("[@" + (p.ref?.citekey || "") + "]")) done("pandoc 引用");
    } else if (b.dataset.cmDoi) {
      const doi = p.ref?.doi || (p.citation || "").match(/10\.\d{4,9}\/[^\s)"'\]]+/)?.[0];
      if (doi && await copyText("https://doi.org/" + doi)) done("DOI 链接");
      else fail("未找到 DOI");
    }
  } catch (err) { fail(String(err && err.message || err)); }
}

/* ------------------------------------------------ 视图：导出（2026-10-24 P2） */
function vExport() {
  setNav("export");
  const d = state.data;
  const topics = d.topics.filter(t => t.papers.length);
  const allTags = [...new Set(allPapers().flatMap(p => p.tags || []))].sort();
  view().innerHTML = `
    <h1 class="page-title">引用导出</h1>
    <div class="page-sub">结构化题录 → BibTeX / RIS / CSL JSON / 参考文献表（GB/T 7714、AIP 等 6 种样式）；
      文件落盘 文献库浏览器\\导出\\，可直接被 Zotero / EndNote / LaTeX 使用</div>
    <div class="ex-grid">
      <div class="card">
        <div class="section-title">① 范围筛选</div>
        <div class="ex-filter">
          <div class="ex-f-row"><span class="ws-label">主题（多选）</span>
            <div class="ex-topics">${topics.map(t =>
              `<label class="ex-topic"><input type="checkbox" value="${esc(t.id)}">${esc(t.id)}</label>`).join("")}
              <button class="btn ghost small" id="ex-all-topics">全选</button><button class="btn ghost small" id="ex-no-topics">清空</button></div></div>
          <label class="mx-field"><span>星级下限</span>
            <select id="ex-stars" style="padding:7px 8px">
              <option value="">不限</option>${[1,2,3,4,5].map(n => `<option value="${n}">★≥${n}</option>`).join("")}
            </select></label>
          <label class="mx-field"><span>阅读状态</span>
            <select id="ex-status" style="padding:7px 8px">
              <option value="">不限</option>${Object.entries(STATUS).map(([k,v]) => `<option value="${k}">${v.label}</option>`).join("")}
            </select></label>
          <label class="mx-field"><span>标签</span>
            <select id="ex-tag" style="padding:7px 8px">
              <option value="">不限</option>${allTags.map(t => `<option>${esc(t)}</option>`).join("")}
            </select></label>
          <label class="ex-inline"><input type="checkbox" id="ex-queue"> 仅阅读队列</label>
          <label class="ex-inline"><input type="checkbox" id="ex-verified"> 仅已核对题录</label>
        </div>
        <div class="muted small" id="ex-count" style="margin-top:8px">—</div>
      </div>
      <div class="card">
        <div class="section-title">② 格式与生成</div>
        <div class="ex-format">
          ${[["bib", "BibTeX (.bib)", "LaTeX / Zotero"], ["ris", "RIS (.ris)", "Zotero / EndNote 导入"],
             ["json", "CSL JSON (.json)", "通用引用交换"], ["md", "参考文献表 (.md)", "按样式渲染，贴论文/知乎"]]
            .map(([v, l, s], i) => `<label class="ex-fmt"><input type="radio" name="ex-fmt" value="${v}" ${i===0?"checked":""}>
              <b>${l}</b><span class="muted small">${s}</span></label>`).join("")}
        </div>
        <div class="ex-f-row" style="margin-top:10px"><span class="ws-label">参考文献表样式</span>
          <select id="ex-style" style="padding:7px 8px;max-width:280px">
            ${CITE_STYLES.map(s => `<option value="${s.id}">${esc(s.label)}</option>`).join("")}
          </select></div>
        <label class="mx-field" style="margin-top:10px"><span>输出文件名</span>
          <input id="ex-name" placeholder="文献库导出_主题或日期（留空自动）"></label>
        <div style="margin-top:12px;display:flex;gap:10px;flex-wrap:wrap">
          <button class="btn primary" id="ex-go">⬇ 生成并落盘</button>
          <button class="btn" id="ex-allbib" title="重新生成全库 .bib（LaTeX 直接引用绝对路径）">📚 全库 .bib 再生成</button>
          <span class="muted small" id="ex-hint"></span>
        </div>
      </div>
    </div>
    <div class="card" style="margin-top:16px;display:none" id="ex-result"></div>
    <div class="card" style="margin-top:16px">
      <div class="section-title">📁 已生成文件（文献库浏览器\\导出\\）</div>
      <div id="ex-files" class="muted small">加载中…</div>
    </div>`;

  const selPapers = () => {
    const tsel = new Set([...document.querySelectorAll(".ex-topic input:checked")].map(x => x.value));
    const stars = $("#ex-stars").value, st = $("#ex-status").value, tag = $("#ex-tag").value;
    const q = $("#ex-queue").checked, vf = $("#ex-verified").checked;
    const has = tsel.size || stars || st || tag || q || vf;
    const seen = new Set(); const out = [];
    for (const p of allPapers()) {
      if (p.is_sm || p.is_dup || seen.has(p.file)) continue;
      seen.add(p.file);
      if (has) {
        if (tsel.size && !tsel.has(p.topic)) continue;
        if (stars && (p.rating || 0) < +stars) continue;
        if (st && (p.status || "") !== st) continue;
        if (tag && !(p.tags || []).includes(tag)) continue;
        if (q && !p.queued) continue;
        if (vf && !(p.ref || {}).verified) continue;
      }
      out.push(p);
    }
    return out;
  };
  const updCount = () => {
    const sel = selPapers();
    const withRef = sel.filter(p => (p.ref || {}).title || (p.ref || {}).doi).length;
    $("#ex-count").textContent = `命中 ${sel.length} 篇；其中 ${withRef} 篇有题录可导出${sel.length - withRef ? `（${sel.length - withRef} 篇无题录将被跳过——待办页可补全）` : ""}`;
  };
  view().querySelectorAll("input,select").forEach(el => el.addEventListener("change", updCount));
  $("#ex-all-topics").onclick = () => { document.querySelectorAll(".ex-topic input").forEach(x => x.checked = true); updCount(); };
  $("#ex-no-topics").onclick = () => { document.querySelectorAll(".ex-topic input").forEach(x => x.checked = false); updCount(); };
  updCount();

  const showResult = (html) => { const el = $("#ex-result"); el.style.display = ""; el.innerHTML = html; };
  const refreshFiles = async () => {
    const r = await (await fetch("/api/export/list")).json();
    $("#ex-files").innerHTML = (r.files || []).length
      ? r.files.map(f => `<div class="ex-file-row"><a href="${fileUrl("文献库浏览器/导出/" + encodeURIComponent(f.file))}" target="_blank" style="color:var(--primary)">📄 ${esc(f.file)}</a>
          <span class="muted small">${fmtSize(f.size)} · ${esc(f.mtime)}</span></div>`).join("")
      : "（空——尚无导出文件）";
  };
  refreshFiles();

  $("#ex-go").onclick = async () => {
    const fmt = view().querySelector("input[name=ex-fmt]:checked").value;
    const hint = $("#ex-hint");
    hint.textContent = "生成中…";
    try {
      if (fmt === "md") {
        const styleId = $("#ex-style").value;
        const sel = selPapers();
        hint.textContent = "citeproc 渲染中（首次加载引擎约 1–2 秒）…";
        const { entries } = await renderStyleBib(styleId, sel);
        const stLabel = CITE_STYLES.find(s => s.id === styleId).label;
        const name = ($("#ex-name").value.trim() || "参考文献表_" + styleId) ;
        const text = `# 参考文献表（${stLabel}）\n\n> LitBrowser 导出 · ${new Date().toLocaleString("zh-CN", { hour12: false })} · ${entries.length} 条 · 样式文件 ${styleId}\n\n` +
          entries.map(e => "- " + bibHtmlToMd(e)).join("\n") + "\n";
        const r = await post("/api/export/save", { name, text });
        if (r.error) throw new Error(r.error);
        showResult(`<div class="section-title">✓ ${esc(r.file)}（${entries.length} 条 · ${fmtSize(r.bytes)}）</div>
          <pre class="ex-preview">${esc(entries.slice(0, 8).map(bibHtmlToMd).join("\n"))}${entries.length > 8 ? "\n…" : ""}</pre>`);
      } else {
        const tsel = [...document.querySelectorAll(".ex-topic input:checked")].map(x => x.value).join(",");
        const q = new URLSearchParams({ format: fmt });
        if (tsel) q.set("topics", tsel);
        if ($("#ex-stars").value) q.set("minstars", $("#ex-stars").value);
        if ($("#ex-status").value) q.set("status", $("#ex-status").value);
        if ($("#ex-tag").value) q.set("tag", $("#ex-tag").value);
        if ($("#ex-queue").checked) q.set("queue", "1");
        if ($("#ex-verified").checked) q.set("verified", "1");
        if ($("#ex-name").value.trim()) q.set("name", $("#ex-name").value.trim());
        const r = await (await fetch("/api/export?" + q)).json();
        if (r.error) throw new Error(r.error);
        showResult(`<div class="section-title">✓ ${esc(r.file)}（${r.count} 条${r.skipped ? "，跳过 " + r.skipped + " 篇无题录" : ""} · ${fmtSize(r.bytes)}）</div>
          <pre class="ex-preview">${esc((r.content || "").split("\n").slice(0, 24).join("\n"))}…</pre>`);
      }
      hint.textContent = "";
      refreshFiles();
    } catch (err) {
      hint.textContent = "";
      showResult(`<div class="empty-box">生成失败：${esc(String(err && err.message || err))}</div>`);
    }
  };
  $("#ex-allbib").onclick = async () => {
    $("#ex-hint").textContent = "全库 .bib 生成中…";
    const r = await (await fetch("/api/export?format=bib&name=文献库全库")).json();
    $("#ex-hint").textContent = r.error ? r.error : `✓ 全库 ${r.count} 条 → 导出\\${r.file}（LaTeX 可用绝对路径引用）`;
    refreshFiles();
  };
}

/* ------------------------------------------------ P5a：拖拽入库（2026-10-24） */
const _dragDepth = { n: 0 };
function intakeOverlay(show) {
  let el = document.getElementById("intake-overlay");
  if (show) {
    if (!el) {
      el = document.createElement("div");
      el.id = "intake-overlay";
      el.innerHTML = '<div class="io-inner">📥 松手入库 —— PDF 将放入 <b>_待分类</b>，自动提取 DOI/题录并核销文献池</div>';
      document.body.appendChild(el);
    }
    el.classList.add("on");
  } else if (el) el.classList.remove("on");
}

async function intakeFiles(files) {
  const pdfs = [...files].filter(f => f.name.toLowerCase().endsWith(".pdf"));
  if (!pdfs.length) { alert("只支持 PDF 文件入库"); return; }
  const panel = document.getElementById("intake-result") || (() => {
    const d = document.createElement("div");
    d.id = "intake-result";
    d.className = "intake-result card";
    document.body.appendChild(d);
    return d;
  })();
  panel.style.display = "";
  panel.innerHTML = `<div class="io-head">📥 入库中…（${pdfs.length} 个 PDF，含 Crossref 题录抓取，每个约 1–3 秒）</div>`;
  const results = [];
  for (const f of pdfs) {
    try {
      const dataURL = await new Promise((ok, no) => {
        const r = new FileReader();
        r.onload = () => ok(r.result);
        r.onerror = no;
        r.readAsDataURL(f);
      });
      const r = await post("/api/intake", { name: f.name, dataURL });
      if (r && r.error) throw new Error(r.error);
      results.push({ name: f.name, ok: true, ...r });
    } catch (e) {
      results.push({ name: f.name, ok: false, error: String(e && e.message || e) });
    }
    panel.innerHTML = `<div class="io-head">📥 入库中…（${results.length}/${pdfs.length}）</div>` +
      results.map(renderIntakeRow).join("");
  }
  panel.innerHTML = `<div class="io-head">📥 入库完成（${results.filter(r => r.ok).length}/${pdfs.length} 成功）
    <button class="btn ghost small" id="io-close">关闭</button>
    <a class="btn small" href="#/library/_待分类">去 _待分类 查看</a></div>` +
    results.map(renderIntakeRow).join("");
  $("#io-close").onclick = () => { panel.style.display = "none"; };
  refreshData();
}

function renderIntakeRow(r) {
  if (!r.ok) return `<div class="io-row bad">✗ ${esc(r.name)} — ${esc(r.error)}</div>`;
  return `<div class="io-row">
    <a href="#/paper/${encodeURIComponent(r.file)}" style="font-weight:600;color:var(--primary)">✓ ${esc(r.file)}</a>
    ${r.title ? `<span class="io-title">${esc(r.title)}</span>` : '<span class="muted small">（未识别题名——待办页可联网补全）</span>'}
    ${r.doi ? `<span class="muted small">DOI ${esc(r.doi)}</span>` : ""}
    ${r.year ? `<span class="muted small">${esc(r.year)}</span>` : ""}
    ${r.journal ? `<span class="muted small">${esc(r.journal)}</span>` : ""}
    ${r.pool_settled ? `<span class="badge follow">池核销×${r.pool_settled}</span>` : ""}
    ${r.suggest_topic ? `<span class="miss-gaps" title="按池规则初判，可在文献库页移动文件到对应主题文件夹">建议归 ${esc(r.suggest_topic)}</span>` : ""}
    ${r.citekey ? `<span class="citekey-chip">${esc(r.citekey)}</span>` : ""}
  </div>`;
}

document.addEventListener("dragenter", e => {
  if (![...e.dataTransfer.types].includes("Files")) return;
  _dragDepth.n++;
  intakeOverlay(true);
});
document.addEventListener("dragleave", () => {
  if (--_dragDepth.n <= 0) { _dragDepth.n = 0; intakeOverlay(false); }
});
document.addEventListener("dragover", e => {
  /* 仅 File 拖拽接管为入库（验收 P5 #1：文本拖拽/Vditor 编辑器内拖动不拦截） */
  if ([...(e.dataTransfer?.types || [])].includes("Files")) e.preventDefault();
});
document.addEventListener("drop", e => {
  /* 非文件拖放（编辑器内移动文字、输入框拖入文本等）交还浏览器默认行为 */
  if (![...(e.dataTransfer?.types || [])].includes("Files")) return;
  e.preventDefault();
  _dragDepth.n = 0;
  intakeOverlay(false);
  if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length)
    intakeFiles(e.dataTransfer.files);
});

/* 视图：仪表盘已于 2026-09-05 被问题面板取代（原 #/qa 位置）；
   vDashboard/barChart 死代码于 2026-10-24 全局审计（D1）中移除，reportCard 保留（vReports 使用）。 */

function allPapers() {
  return state.data.topics.flatMap(t => t.papers);
}

function reportCard(r) {
  return `<div class="report-card" onclick="location.hash='#/report/${r.date}'">
    <div class="r-title">${esc(r.title)}</div>
    <div class="r-sum">${esc(r.summary) || "（无摘要）"}</div>
    <div class="small muted">${r.sections.length} 个章节 · ${fmtSize(r.size)} · 修改于 ${esc(r.mtime)}</div>
  </div>`;
}

/* ------------------------------------------------ 视图：文献库（顶部搜索 + 筛选） */
function vLibrary(topicId) {
  setNav("library");
  const d = state.data;
  const topic = d.topics.find(t => t.id === topicId) ||
                d.topics.find(t => t.papers.length) || d.topics[0];
  if (!topic) { view().innerHTML = '<div class="empty-box">未找到 文献PDF 目录</div>'; return; }
  const f = state.libFilter, q = state.libSearch;

  let bodyHtml = "";
  if (!q) {
    let papers = topic.papers.filter(p => !p.is_dup);
    if (f.status) papers = papers.filter(p => p.status === f.status);
    if (f.tag) papers = papers.filter(p => (p.tags || []).includes(f.tag));
    if (f.sort === "recent") papers = [...papers].sort((a, b) => b.mtime_ts - a.mtime_ts);
    else papers = [...papers].sort((a, b) => (b.rating || 0) - (a.rating || 0) || b.mtime_ts - a.mtime_ts);  // 2026-09-08 issue 16:15：默认＝星级降序（同星按入库时间）
    const tagUniverse = [...new Set(topic.papers.flatMap(p => p.tags || []))];
    const opt = (v, l, cur) => `<option value="${v}" ${v === cur ? "selected" : ""}>${l}</option>`;
    bodyHtml = `
      <div class="lib-layout">
        <div class="topic-list">
          ${d.topics.map(t => `
            <a href="#/library/${encodeURIComponent(t.id)}" class="${t.id === topic.id ? "active" : ""}">
              <span>${esc(t.name)}${t.papers.length ? "" : ' <span class="empty-tag">(暂空)</span>'}</span>
              <span class="cnt">${t.papers.length} 篇</span>
            </a>`).join("")}
        </div>
        <div>
          <div class="filter-bar">
            <label>排序 <select id="f-sort">${opt("default", "星级↓（默认）", f.sort)}${opt("recent", "最近入库", f.sort)}</select></label>
            <label>状态 <select id="f-status">${opt("", "全部", f.status)}${Object.entries(STATUS).map(([k, v]) => opt(k, v.label, f.status)).join("")}</select></label>
            <label>标签 <select id="f-tag">${opt("", "全部", f.tag)}${tagUniverse.map(t => opt(t, "#" + t, f.tag)).join("")}</select></label>
            <span class="muted small">${papers.length}/${topic.papers.length} 篇</span>
            <span class="view-toggle">
              <button class="btn small ${state.cardCompact ? "" : "ghost"}" id="card-compact" title="紧凑模式：引用行折叠 2 行、隐藏简介与文件元信息（点击引用行可展开本卡）；关闭后显示全部信息">${state.cardCompact ? "▦ 紧凑" : "▤ 详细"}</button>
              <button class="btn small ${state.libView === "cards" ? "" : "ghost"}" data-lv="cards">🗂 卡片</button>
              <button class="btn small ${state.libView === "tl" ? "" : "ghost"}" data-lv="tl">⏱ 时间线</button>
            </span>
          </div>
          <div class="section-title" style="margin:10px 0 12px">${esc(topic.name)}</div>
          ${state.libView === "tl" ? tlSvgHtml(topic.id)
            : (papers.length ? `<div class="grid cols-2">${papers.map(paperCard).join("")}</div>` : '<div class="empty-box">当前筛选下没有文献</div>')}
        </div>
      </div>`;
  }

  view().innerHTML = `
    <h1 class="page-title">文献库</h1>
    <div class="page-sub">顶部搜索全文并按篇目归类；点击卡片标题进入文献工作台（笔记/评级/矩阵）</div>
    <div class="search-bar lib-search">
      <input id="lib-q" placeholder="全文搜索：关键词 + 回车（日报 / 详解 / 简介 / 我的笔记 / PDF 正文 全覆盖，结果按篇目归类）" value="${esc(q)}">
      <label class="ex-inline" title="勾选后同时检索 PDF 正文缓存（英文原文页级命中；未建索引时到待办页构建）"><input type="checkbox" id="lib-pdf" ${state.libPdf === false ? "" : "checked"}>📄 PDF</label>
      <button id="lib-go">搜索</button>
      ${q ? '<button class="btn small" id="lib-clear" style="margin-left:0">返回文献库</button>' : ""}
    </div>
    <div id="lib-body">${q ? '<div class="loading">检索中…</div>' : bodyHtml}</div>`;

  const input = $("#lib-q");
  const pdfBox = $("#lib-pdf");
  if (pdfBox) pdfBox.onchange = () => { state.libPdf = pdfBox.checked; if (input.value.trim()) vLibrary(topic.id); };
  const run = () => { state.libSearch = input.value.trim(); vLibrary(topic.id); };
  $("#lib-go").onclick = run;
  input.onkeydown = e => { if (e.key === "Enter") run(); };
  const clearBtn = $("#lib-clear");
  if (clearBtn) clearBtn.onclick = () => { state.libSearch = ""; vLibrary(topic.id); };

  if (!q) {
    view().querySelectorAll("[data-lv]").forEach(b => b.onclick = () => {
      state.libView = b.dataset.lv === "tl" ? "tl" : "cards"; vLibrary(topic.id);
    });
    if (state.libView === "tl") bindTlYearCtl();
    $("#f-sort").onchange = e => { state.libFilter.sort = e.target.value; vLibrary(topic.id); };
    $("#f-status").onchange = e => { state.libFilter.status = e.target.value; vLibrary(topic.id); };
    $("#f-tag").onchange = e => { state.libFilter.tag = e.target.value; vLibrary(topic.id); };
    const ccBtn = $("#card-compact");
    if (ccBtn) ccBtn.onclick = () => {
      state.cardCompact = !state.cardCompact;
      localStorage.setItem("lit-card-compact", state.cardCompact ? "1" : "0");
      vLibrary(topic.id);
    };
  } else {
    runLibSearch(q);
  }
}

/* 篇目标题解析：详解/笔记/相关资料 归到对应论文，其余按文档名 */
function paperLookups() {
  const byDetail = {}, byNote = {}, byExtra = {};
  for (const p of allPapers()) {
    if (p.detail) byDetail[p.detail] = p;
    byNote[p.file.replace(/\.pdf$/i, "") + ".md"] = p;
    for (const x of (p.extra || [])) byExtra[x.file] = p;
  }
  return { byDetail, byNote, byExtra, allPapers: allPapers() };
}

function groupTitle(path, lk) {
  const base = path.split("/").pop();
  const docLink = "#/doc/" + encodeURIComponent(path);
  /* score 越大越靠前（issue 23:29）：文献条目（笔记/详解/简介）> 日报 > 其它文档 > 总索引/README */
  if (path.startsWith("我的笔记/")) {
    const p = lk.byNote[base];
    return p ? { title: `${p.author_year} — ${p.keywords}`, kind: "✎ 我的笔记", link: "#/paper/" + encodeURIComponent(p.file), score: 30 }
             : { title: base, kind: "✎ 我的笔记", link: docLink, score: 20 };
  }
  if (base.endsWith("详解.md")) {
    const p = lk.byDetail[base];
    return p ? { title: `${p.author_year} — ${p.keywords}`, kind: "📖 AI详解", link: "#/paper/" + encodeURIComponent(p.file), score: 25 }
             : { title: base, kind: "📖 详解", link: docLink, score: 15 };
  }
  if (base.includes("逐页中文翻译")) {   /* 2026-09-02 issue 15:35：翻译文档直达对照阅读 */
    const p = lk.byExtra[base];
    const link = "#/side/" + encodeURIComponent(path);
    return p ? { title: `${p.author_year} — 逐页中文翻译（对照阅读）`, kind: "⇔ 对照翻译", link, score: 22 }
             : { title: base, kind: "⇔ 逐页翻译", link, score: 16 };
  }
  if (base === "内容简介.md")
    return { title: path.replace(/\/内容简介\.md$/, "").split("/").pop() + " · 内容简介", kind: "📁 主题简介", link: docLink, score: 10 };
  if (/^\d{4}-\d{2}-\d{2}/.test(base))
    return { title: base, kind: "📰 日报", link: docLink, score: 5 };
  if (base === "README_索引.md")
    return { title: base, kind: "📰 日报索引", link: docLink, score: -20 };
  if (base === "已下载文献总索引.md")
    return { title: base, kind: "🗂 总索引", link: docLink, score: -30 };
  return { title: base, kind: "📄 文档", link: docLink, score: -10 };
}

async function runLibSearch(q) {
  const body = $("#lib-body");
  const usePdf = state.libPdf !== false;
  const r = await fetch("/api/search?q=" + encodeURIComponent(q) + (usePdf ? "&pdf=1" : ""));
  const d = await r.json();
  const res = d.results || [];
  const pdfRes = d.pdf_results || [];
  if (!res.length && !pdfRes.length) {
    body.innerHTML = `<div class="empty-box">没有匹配「${esc(q)}」的内容</div>`;
    return;
  }
  /* 2026-10-26 应用户需求：检索按「论文」合并——配套详解/我的笔记/逐页翻译/相关资料
     与 PDF 正文命中归并为同一条目（一个文献一张卡，主操作=打开 PDF），
     其余（内容简介/日报/根文档等）仍按文档单独成卡、排在文献之后。 */
  const lk = paperLookups();
  const byFile = {};
  for (const p of lk.allPapers) if (!byFile[p.file]) byFile[p.file] = p;
  const papers = new Map();   // file -> { p, src: { detail/note/trans/extra/pdf: [hit…] } }
  const addHit = (p, src, h) => {
    let e = papers.get(p.file);
    if (!e) { e = { p, src: {} }; papers.set(p.file, e); }
    (e.src[src] ||= []).push(h);
  };
  const ownsPaper = h => {
    const base = h.path.split("/").pop();
    if (h.path.startsWith("我的笔记/") && lk.byNote[base]) return [lk.byNote[base], "note"];
    if (base.endsWith("详解.md") && lk.byDetail[base]) return [lk.byDetail[base], "detail"];
    if (base.includes("逐页中文翻译") && lk.byExtra[base]) return [lk.byExtra[base], "trans"];
    if (h.path.startsWith("文献PDF/") && lk.byExtra[base]) return [lk.byExtra[base], "extra"];
    return null;
  };
  for (const h of res) {
    const own = ownsPaper(h);
    if (own) addHit(own[0], own[1], h);
  }
  for (const h of pdfRes) {
    const p = byFile[h.file];
    if (p) addHit(p, "pdf", h);
  }
  const docGroups = [];
  for (const h of res) {
    if (ownsPaper(h)) continue;
    const g = docGroups.find(x => x.path === h.path);
    if (g) g.hits.push(h); else docGroups.push({ path: h.path, hits: [h] });
  }
  /* 2026-09-08 issue 10:54：分词检索——逐关键词高亮（"金刚石 声速"两词都亮） */
  const hl = s => {
    let out = esc(s);
    for (const t of q.trim().split(/\s+/).filter(Boolean)) {
      out = out.replace(new RegExp(t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi"), m => "<mark>" + m + "</mark>");
    }
    return out;
  };
  const SRC_META = {
    detail: { tag: "📖 详解", cls: "src-detail" },
    pdf:    { tag: "📕 PDF 正文", cls: "src-pdf" },
    note:   { tag: "✎ 我的笔记", cls: "src-note" },
    trans:  { tag: "⇔ 逐页翻译", cls: "src-trans" },
    extra:  { tag: "📋 相关资料", cls: "src-extra" },
  };
  const totalOf = e => Object.values(e.src).reduce((a, b) => a + b.length, 0);
  const paperCards = [...papers.values()]
    .sort((a, b) => totalOf(b) - totalOf(a)
      || Object.keys(b.src).length - Object.keys(a.src).length
      || (b.p.rating || 0) - (a.p.rating || 0))
    .map(e => {
      const p = e.p;
      const total = totalOf(e);
      const badges = Object.keys(SRC_META)
        .filter(k => e.src[k]?.length)
        .map(k => `<span class="src-badge ${SRC_META[k].cls}">${SRC_META[k].tag} ${e.src[k].length}</span>`).join("");
      const ctxs = [];
      for (const k of Object.keys(SRC_META)) {
        for (const h of (e.src[k] || []).slice(0, 2)) {
          if (ctxs.length >= 6) break;
          if (k === "pdf") {
            ctxs.push(`<div class="s-hit pdf-hit">📕 <a href="${fileUrl(h.path)}#page=${h.page}" target="_blank" class="pdf-page" title="浏览器打开并定位该页">第 ${h.page} 页</a> … ${hl(h.context)} …</div>`);
          } else {
            ctxs.push(`<div class="s-hit"><span class="src-mini ${SRC_META[k].cls}">${SRC_META[k].tag}</span> … ${hl(h.context)} …</div>`);
          }
        }
      }
      return `<div class="card s-group paper-hit">
        <div class="s-head">
          <span class="s-kind">📄 文献</span>
          <a class="s-title" href="#/paper/${encodeURIComponent(p.file)}">${esc(p.author_year)} — ${esc(p.keywords)}</a>
          <span class="s-count">${total} 处</span>
        </div>
        <div class="hit-srcs">${badges}</div>
        ${ctxs.join("")}
        ${total > 6 ? `<div class="s-more">还有 ${total - 6} 处 — <a href="#/paper/${encodeURIComponent(p.file)}">工作台查看全部</a></div>` : ""}
        <div class="p-actions" style="padding-top:8px">
          <a class="btn primary small" href="#" data-pdf="${esc(p.path)}">打开 PDF</a>
          <a class="btn small" href="${fileUrl(p.path)}" target="_blank">浏览器预览</a>
          <a class="btn ghost small" href="#/paper/${encodeURIComponent(p.file)}">工作台（详解/笔记）</a>
        </div>
      </div>`;
    }).join("");
  const docCards = docGroups
    .map(g => ({ ...g, _t: groupTitle(g.path, lk) }))
    .sort((a, b) => b._t.score - a._t.score || b.hits.length - a.hits.length)
    .map(g => {
      const t = g._t;
      const shown = g.hits.slice(0, 4);
      return `<div class="card s-group">
        <div class="s-head">
          <span class="s-kind">${t.kind}</span>
          <a class="s-title" href="${t.link}">${esc(t.title)}</a>
          <span class="s-count">${g.hits.length} 处</span>
        </div>
        ${shown.map(h => `<div class="s-hit">… ${hl(h.context)} …</div>`).join("")}
        ${g.hits.length > 4 ? `<div class="s-more">还有 ${g.hits.length - 4} 处 — <a href="${t.link}">打开查看</a></div>` : ""}
      </div>`;
    }).join("");
  body.innerHTML = `
    <div class="page-sub">「${esc(q)}」命中 <b>${papers.size} 篇文献</b>（详解/笔记/翻译/PDF 正文已按文献合并${pdfRes.length ? "，PDF 正文 " + pdfRes.length + " 处" : ""}${d.pdf_uncached ? ` · <span title="尚未建立全文缓存的 PDF 数">另有 ${d.pdf_uncached} 个 PDF 未入索引</span>` : ""}）＋ ${docGroups.length} 个文档，文献在前</div>
    <div class="grid" style="gap:12px">
      ${paperCards}
      ${docCards}
    </div>`;
}

function paperCard(p) {
  const citeHtml = mdToHtml(p.citation || "").replace(/^<p>|<\/p>$/g, "");
  const badges =
    (p.is_thesis ? `<span class="badge thesis" title="${esc(p.phd_folder || "")}">🎓 博士论文</span>` : "") +
    (p.is_sm ? '<span class="badge sm">补充材料</span>' : "") +
    (p.is_dup ? '<span class="badge dup">重复副本</span>' : "") +
    ((p.follow_hits || []).map(a => `<span class="badge follow">⭐ ${esc(a)}</span>`).join(""));
  return `<div class="card paper-card ${STATUS[p.status]?.cls || ""}-border ${p.is_thesis ? "thesis-card" : ""}${state.cardCompact ? " compact" : ""}">
    <div class="p-head">
      <div class="p-title"><a href="#/paper/${encodeURIComponent(p.file)}" style="color:inherit;text-decoration:none">${esc(p.author_year)}</a>${badges}</div>
      <div class="p-head-stars">${starRow(p)}</div>
    </div>
    <div class="p-sub"><a href="#/paper/${encodeURIComponent(p.file)}" style="color:inherit;text-decoration:none">${esc(p.keywords)}</a></div>
    ${p.comment ? `<div class="user-comment" title="人工评注"><button class="uc-edit" data-comment="${esc(p.file)}" title="编辑评注">✎</button>💬 ${esc(p.comment)}</div>` : ""}
    <div class="p-widgets">${statusChip(p)} ${priorityChip(p)} ${p.has_note ? '<span class="noted-flag" title="已有我的笔记">✎ 已笔记</span>' : ""}
      <button class="btn ghost small" data-comment="${esc(p.file)}" title="添加/编辑人工评注（卡片醒目展示）">💬 评注</button></div>
    ${(p.tags || []).length ? `<div class="p-tags">${tagChips(p, false)}</div>` : ""}
    ${citeHtml ? `<div class="p-cite"><button class="cite-copy" data-citemenu="${esc(p.file)}" title="复制引用：6 种样式 / BibTeX / RIS / pandoc 引用键">⧉ 引用 ▾</button><span class="p-cite-text">${citeHtml}</span></div>` : ""}
    ${(p.ref && p.ref.doi) ? `<div class="p-doi-row"><span class="doi-chip" data-doicopy="${esc(p.file)}" title="点击复制 DOI：${esc(p.ref.doi)}">🔗 DOI ${esc(p.ref.doi.length > 34 ? p.ref.doi.slice(0, 34) + "…" : p.ref.doi)}</span>${p.ref.citekey ? `<span class="citekey-chip" title="引用键（LaTeX/BibTeX）：${esc(p.ref.citekey)}" data-ckcopy="${esc(p.ref.citekey)}">${esc(p.ref.citekey)}</span>` : ""}</div>` : ""}
    ${p.intro ? `<div class="p-intro">${esc(p.intro).slice(0, 200)}${p.intro.length > 200 ? "…" : ""}</div>` : ""}
    <div class="p-actions">
      <a class="btn primary small" href="#" data-pdf="${esc(p.path)}">打开 PDF</a>
      <button class="btn small ${p.queued ? "" : "ghost"}" data-queue="${esc(p.file)}" title="加入/移出阅读队列">${p.queued ? "✓ 已入队" : "＋ 阅读队列"}</button>
      ${p.detail ? `<a class="btn small" href="#/paper/${encodeURIComponent(p.file)}">工作台（笔记/详解）</a>` : `<a class="btn small" href="#/paper/${encodeURIComponent(p.file)}">工作台</a>`}
      <a class="btn ghost small" href="${fileUrl(p.path)}" target="_blank">浏览器预览</a>
    </div>
    <div class="p-meta">${fmtSize(p.size)} · ${esc(p.mtime)}</div>
  </div>`;
}

/* ------------------------------------------------ 视图：文献工作台 */
async function vPaperDetail(file) {
  const p = findPaper(file);
  if (!p) { view().innerHTML = '<div class="empty-box">未找到该文献（可能已被每日任务重命名，请从文献库重新进入）</div>'; setNav("library"); return; }
  setNav("library");

  /* 笔记：同一文件的草稿保留，避免评级操作丢稿 */
  if (state.noteDraft.file !== file) {
    const r = await fetch("/api/note?file=" + encodeURIComponent(file));
    const d = await r.json();
    state.noteDraft = { file, text: d.text || "", mode: "edit", saved: "" };
  }

  const detail = p.detail
    ? (await (await fetch("/api/md?path=" + encodeURIComponent(topicPath(p) + "/" + p.detail))).json()).text || ""
    : "";
  const mx = p.matrix || {};
  const mfield = (k, label, ph) =>
    `<label class="mx-field"><span>${label}</span><input id="mx-${k}" value="${esc(mx[k] || "")}" placeholder="${ph}"></label>`;

  view().innerHTML = `
    <a class="back-link" href="#/library">← 返回文献库</a>
    <div class="card paper-card no-hover" style="margin-bottom:16px">
      <div class="p-head">
        <div class="p-title" style="font-size:1.22rem">${esc(p.author_year)}${p.is_sm ? '<span class="badge sm">补充材料</span>' : ""}</div>
        <div class="p-head-stars">${starRow(p)}</div>
      </div>
      <div class="p-sub" style="font-size:1.02rem">${esc(p.keywords)}</div>
      ${p.citation ? `<div class="p-cite"><button class="cite-copy" data-citemenu="${esc(p.file)}" title="复制引用：6 种样式 / BibTeX / RIS / pandoc 引用键">⧉ 引用 ▾</button><span class="p-cite-text">${mdToHtml(p.citation).replace(/^<p>|<\/p>$/g, "")}</span></div>` : ""}
      <div class="p-actions" style="padding-bottom:14px">
        <a class="btn primary small" href="#" data-pdf="${esc(p.path)}">打开 PDF（WPS）</a>
        <a class="btn small" href="${fileUrl(p.path)}" target="_blank">浏览器预览</a>
        <button class="btn small ${p.queued ? "" : "ghost"}" data-queue="${esc(p.file)}">${p.queued ? "✓ 已入队" : "＋ 阅读队列"}</button>
        <button class="btn ghost small" data-done="${esc(p.file)}" title="移出队列并计入阅读成就">✅ 标记读完</button>
      </div>
    </div>

    <details class="card" style="margin-bottom:16px" id="ref-box" ${(p.ref && p.ref.title) ? "open" : ""}>
      <summary style="cursor:pointer;font-weight:600">🧾 题录信息（结构化 · 引用与导出的数据源，2026-10-24 新增）
        ${p.ref ? `<span class="ref-badge src-${esc(p.ref.source || "")}">${esc(REF_SOURCE_LABEL[p.ref.source] || p.ref.source || "—")}</span>` : ""}
      </summary>
      <div class="ref-grid">
        <label class="mx-field"><span>类型</span>
          <select id="rf-type" style="padding:7px 8px">
            ${REF_TYPES.map(([v, l]) => `<option value="${v}" ${(p.ref ? p.ref.type : "") === v ? "selected" : ""}>${l}</option>`).join("")}
          </select>
        </label>
        <label class="mx-field"><span>年份</span><input id="rf-year" value="${esc(p.ref ? p.ref.year : "")}" placeholder="2018"></label>
        <label class="mx-field"><span>卷</span><input id="rf-volume" value="${esc(p.ref ? p.ref.volume : "")}" placeholder="120"></label>
        <label class="mx-field"><span>期</span><input id="rf-issue" value="${esc(p.ref ? p.ref.issue : "")}" placeholder="5"></label>
        <label class="mx-field"><span>页</span><input id="rf-pages" value="${esc(p.ref ? p.ref.pages : "")}" placeholder="215703 / 104–110"></label>
        <label class="mx-field"><span>出版日期</span><input id="rf-date" value="${esc(p.ref ? p.ref.date : "")}" placeholder="2018-05-25"></label>
        <label class="mx-field" style="grid-column:span 3"><span>题名</span><input id="rf-title" value="${esc(p.ref ? p.ref.title : "")}" placeholder="论文英文原题"></label>
        <label class="mx-field" style="grid-column:span 3"><span>作者（逗号分隔，名在前姓在后）</span><input id="rf-authors" value="${esc((p.ref && p.ref.authors || []).map(a => [a.given, a.family].filter(Boolean).join(" ")).join(", "))}" placeholder="Mu Li, Shuai Zhang, Raymond Jeanloz"></label>
        <label class="mx-field" style="grid-column:span 2"><span>期刊全称</span><input id="rf-container" value="${esc(p.ref ? p.ref.container : "")}" placeholder="Physical Review Letters"></label>
        <label class="mx-field"><span>期刊缩写</span><input id="rf-cshort" value="${esc(p.ref ? p.ref["container-short"] : "")}" placeholder="Phys. Rev. Lett."></label>
        <label class="mx-field" style="grid-column:span 2"><span>DOI</span><input id="rf-doi" value="${esc(p.ref ? p.ref.doi : "")}" placeholder="10.1103/…"></label>
        <label class="mx-field"><span>出版社</span><input id="rf-publisher" value="${esc(p.ref ? p.ref.publisher : "")}" placeholder="APS"></label>
        <label class="mx-field" style="grid-column:span 2"><span>链接</span><input id="rf-url" value="${esc(p.ref ? p.ref.url : "")}" placeholder="https://…"></label>
        <label class="mx-field"><span>语言</span><input id="rf-lang" value="${esc(p.ref ? p.ref.lang : "")}" placeholder="en"></label>
        <label class="mx-field"><span>引用键 citekey</span><input id="rf-citekey" value="${esc(p.ref ? p.ref.citekey : "")}" placeholder="li2018continuous" title="留空自动生成；手填后固定不再自动改"></label>
        <label class="mx-field" style="grid-column:span 3"><span>核对状态</span>
          <label style="display:flex;align-items:center;gap:6px;font-weight:400"><input type="checkbox" id="rf-verified" ${(p.ref && p.ref.verified) ? "checked" : ""}> 已人工核对（核对后联网补全不再覆盖此条）</label>
        </label>
      </div>
      <div style="margin-top:8px">
        <button class="btn primary small" id="rf-save" data-file="${esc(file)}">保存题录</button>
        <button class="btn small" id="rf-enrich" data-file="${esc(file)}" title="从 PDF 首页提取 DOI → Crossref 联网补全（需联网，约 1–3 秒）">🌐 联网补全此篇</button>
        <button class="btn small" id="rf-rename" data-file="${esc(file)}" title="改名并迁移题录/元数据/笔记/池登记（作者_年份 前缀变化时配套详解同步改名）">✏️ 改名迁移</button>
        <span class="muted small" id="rf-hint">${p.ref ? "更新于 " + esc(p.ref.updated || "") : "暂无题录——可联网补全或手填保存"}</span>
      </div>
    </details>

    <div class="card ws-meta" style="margin-bottom:16px" >
      ${p.comment ? `<div class="user-comment big" style="margin-bottom:10px"><button class="uc-edit" data-comment="${esc(p.file)}">✎</button>💬 ${esc(p.comment)}</div>` : ""}
      <div class="ws-meta-row">
        <div class="ws-meta-item"><span class="ws-label">重要程度</span>${starRow(p)}</div>
        <div class="ws-meta-item"><span class="ws-label">阅读状态</span>${statusChip(p)}</div>
        <div class="ws-meta-item"><span class="ws-label">优先级</span>${priorityChip(p)}</div>
        <div class="ws-meta-item" style="flex:1"><span class="ws-label">标签</span>
          <span class="tags-wrap">${tagChips(p)}</span>
          <input id="tagadd" class="tag-input" placeholder="回车添加标签…" style="max-width:140px">
        </div>
        <div class="ws-meta-item"><span class="ws-label">人工评注</span>
          <button class="btn small ${p.comment ? "" : "ghost"}" data-comment="${esc(p.file)}">${p.comment ? "✎ 编辑评注" : "💬 添加评注"}</button>
        </div>
      </div>
    </div>

    ${(p.extra && p.extra.length) ? `
    <div class="card" style="margin-bottom:16px">
      <div class="section-title">📚 相关资料（本篇配套文档，2026-09-02 新增）</div>
      ${p.extra.map(x => {
        const rel = topicPath(p) + "/" + x.file;
        const label = x.kind === "translation" ? "📄 逐页中文翻译" : x.kind === "intro" ? "📋 论文简介" : x.kind === "pdf" ? "📕 LaTeX 中译对照版（编译 PDF）" : "📄 资料";
        return `<div class="extra-row">
          <span class="extra-name">${label}　${esc(x.file)}</span>
          <span class="extra-btns">
            ${x.kind === "translation" ? `<a class="btn primary small" href="#/side/${encodeURIComponent(rel)}">⇔ 对照阅读</a>
            <a class="btn small" href="#/doc/${encodeURIComponent(rel)}">整册阅读</a>` :
            x.kind === "pdf" ? `<a class="btn primary small" href="${fileUrl(rel)}" target="_blank">⬇ 打开 / 下载</a>
            <a class="btn small" href="#" data-pdf="${esc(rel)}">🖨 WPS 打开</a>` :
            `<a class="btn small" href="#/doc/${encodeURIComponent(rel)}">查看</a>`}
          </span>
        </div>`;
      }).join("")}
    </div>` : ""}

    <details class="card" style="margin-bottom:16px" ${Object.values(mx).some(v => v) ? "open" : ""}>
      <summary style="cursor:pointer;font-weight:600">文献矩阵信息（用于对比表）</summary>
      <div class="mx-grid">
        <label class="mx-field"><span>类别</span>
          <select id="mx-type" style="padding:7px 8px">
            <option value="experiment" ${(mx.type || p.rtype) === "experiment" ? "selected" : ""}>🧪 实验</option>
            <option value="theory" ${(mx.type || p.rtype) === "theory" ? "selected" : ""}>📐 理论</option>
            <option value="simulation" ${(mx.type || p.rtype) === "simulation" ? "selected" : ""}>💻 模拟</option>
          </select>
        </label>
        ${mfield("material", "材料", "如 MgO / ⁶LiH / B4C")}
        ${mfield("pressure", "压力范围", "如 360–1515 GPa")}
        ${mfield("facility", "装置 / 计算方法", "实验填装置（如 Omega-EP）；理论/模拟填方法（如 ext-FPMD / MULTI）")}
        ${mfield("diagnostics", "诊断", "如 VISAR+SOP / XRD")}
        ${mfield("result", "关键结论", "一句话关键数值结论")}
      </div>
      <div class="muted small" style="margin-top:6px">${p.matrix_auto ? "🤖 当前为自动预填值（2026-08-29 按内容简介/详解批量初判），可直接改，保存后转为手填；" : ""}「类别」未手填时按主题与文件名自动初判（当前：${p.rtype === "theory" ? "📐 理论" : p.rtype === "simulation" ? "💻 模拟" : "🧪 实验"}）；手填保存后以手填值为准。</div>
      <div><button class="btn primary small" id="mx-save" data-file="${esc(file)}">保存矩阵信息</button>
      <span class="muted small" id="mx-hint"></span></div>
    </details>

    <details class="card" style="margin-bottom:16px" id="cite-box">
      <summary style="cursor:pointer;font-weight:600">🔗 引用关系（时间线视图数据源，2026-08-27 新增）</summary>
      <div id="cite-body">…</div>
    </details>

    <div class="ws-grid">
      <div class="card">
        <div class="section-title">📖 AI 深度详解</div>
        ${p.detail
          ? `<div class="md-content">${mdToHtml(detail)}</div>`
          : '<div class="empty-box">该文献暂无配套详解（补充材料/重复副本不生成；新入库正本由每日任务撰写）</div>'}
      </div>
      <div class="card ws-notes">
        <div class="ws-head">
          <div class="section-title" style="margin:0">✎ 我的笔记</div>
          <div>
            <button class="btn small" id="note-mode">预览</button>
            <button class="btn primary small" id="note-save">保存</button>
          </div>
        </div>
        <div id="note-editor-wrap">
          <textarea id="note-editor" class="note-editor" placeholder="用 Markdown 记笔记，支持 $公式$ 与 $$独立公式$$…&#10;例如：核心方法是衰减冲击 + 石英标准，$U_s$ 与 $u_p$ 的拟合斜率约 1.2…">${esc(state.noteDraft.text)}</textarea>
          <div class="muted small" id="note-status">${state.noteDraft.saved ? "已保存于 " + state.noteDraft.saved : (p.has_note ? "已有保存的笔记" : "尚未写过笔记")}</div>
        </div>
        <div id="note-preview" class="md-content" style="display:none"></div>
      </div>
    </div>`;

  /* --- 交互绑定 --- */
  bindTagInput("#tagadd", file);

  /* 题录面板（2026-10-24 P1）：保存 + 单篇联网补全 */
  const rfSave = $("#rf-save");
  if (rfSave) rfSave.onclick = async () => {
    const patch = {
      type: $("#rf-type").value, title: $("#rf-title").value,
      authors: $("#rf-authors").value,
      container: $("#rf-container").value, "container-short": $("#rf-cshort").value,
      volume: $("#rf-volume").value, issue: $("#rf-issue").value, pages: $("#rf-pages").value,
      year: $("#rf-year").value, date: $("#rf-date").value,
      doi: $("#rf-doi").value, url: $("#rf-url").value,
      publisher: $("#rf-publisher").value, lang: $("#rf-lang").value,
      citekey: $("#rf-citekey").value, verified: $("#rf-verified").checked,
    };
    const r = await post("/api/refs", { file, patch });
    const hint = $("#rf-hint");
    if (r && r.error) { hint.textContent = "保存失败：" + r.error; return; }
    hint.textContent = "已保存 ✓";
    p.ref = r;
    setTimeout(() => { hint.textContent = "更新于 " + (r.updated || ""); }, 1800);
  };
  const rfRename = $("#rf-rename");
  if (rfRename) rfRename.onclick = async () => {
    const cur = file.replace(/\.pdf$/i, "");
    const v = prompt("新文件名（可改作者/年份/关键词；题录、星级标签、我的笔记、池登记将随迁；\n若「作者 年份」前缀变化，配套详解等文件同步改名）：", cur);
    if (!v || v.trim() === cur) return;
    const hint = $("#rf-hint");
    hint.textContent = "改名迁移中…";
    try {
      const r = await post("/api/rename", { file, to: v.trim() });
      if (r && r.error) { hint.textContent = "改名失败：" + r.error; return; }
      alert("改名完成 → " + r.file + (r.detail_renamed && r.detail_renamed.length
        ? "\n配套文件同步改名 " + r.detail_renamed.length + " 个" : ""));
      await refreshData();   /* 审计 D7：先刷新数据再跳转，避免旧 state 下闪现「未找到」 */
      location.hash = "#/paper/" + encodeURIComponent(r.file);
    } catch (e) {
      hint.textContent = "改名失败：" + (e && e.message || e);
    }
  };
  const rfEnrich = $("#rf-enrich");
  if (rfEnrich) rfEnrich.onclick = async () => {
    rfEnrich.disabled = true;
    rfEnrich.textContent = "补全中…（PDF→Crossref）";
    $("#rf-hint").textContent = "联网补全运行中（每篇约 1–3 秒）…";
    try { await post("/api/refs/enrich", { files: [file] }); } catch (e) { /* 忽略 */ }
    const timer = setInterval(async () => {
      try {
        const e = await (await fetch("/api/refs/progress")).json();
        if (!e.running) {
          clearInterval(timer);
          rfEnrich.disabled = false;
          rfEnrich.textContent = "🌐 联网补全此篇";
          await refreshData();
        }
      } catch (e) { /* 下轮再查 */ }
    }, 1200);
  };

  /* 引用关系区（2026-08-27）：确认边/DOI 实测边/建议边管理（2026-11-04 加 DOI 层） */
  const shortName = f => { const q = findPaper(f); return q ? `${q.author_year} ${q.keywords}`.slice(0, 60) : f; };
  const renderCites = () => {
    const d = state.data;
    /* filter 出边对象后 .map 取对端文件名——旧版直接把对象当文件名传给 row，
       确认/建议行同样会渲染成 [object Object]（2026-11-04 随 DOI 边一并修复） */
    const out = (d.citation_edges || []).filter(e => e.src === file).map(e => e.dst);
    const inn = (d.citation_edges || []).filter(e => e.dst === file).map(e => e.src);
    const dOut = (d.citation_doi || []).filter(e => e.src === file).map(e => e.dst);
    const dIn = (d.citation_doi || []).filter(e => e.dst === file).map(e => e.src);
    const sOut = (d.citation_suggest || []).filter(e => e.src === file).map(e => e.dst);
    const sIn = (d.citation_suggest || []).filter(e => e.dst === file).map(e => e.src);
    const row = (f, dir, kind) => {   /* kind：ok=确认 doi=实测 sug=建议 */
      const [src, dst] = dir === "out" ? [file, f] : [f, file];
      const tag = kind === "sug" ? "💡建议：" : kind === "doi" ? "🔗DOI：" : "";
      const btns = kind === "sug"
        ? `<button class="btn small primary" data-cite='{"src":"${esc(src)}","dst":"${esc(dst)}","on":true}'>确认</button>
           <button class="btn small ghost" data-cite='{"src":"${esc(src)}","dst":"${esc(dst)}","ignore":true}'>忽略</button>`
        : kind === "doi"
          ? `<button class="btn small ghost" data-cite='{"src":"${esc(src)}","dst":"${esc(dst)}","ignore":true}'>忽略</button>`
          : `<button class="btn small ghost" data-cite='{"src":"${esc(src)}","dst":"${esc(dst)}","on":false}'>撤销</button>`;
      return `<div class="cite-row">${tag}<a href="#/paper/${encodeURIComponent(f)}">${esc(shortName(f))}</a>
        ${dir === "out" ? "（本文引用它）" : "（它引用本文）"} ${btns}
      </div>`;
    };
    $("#cite-body").innerHTML =
      (out.length || inn.length || dOut.length || dIn.length || sOut.length || sIn.length) ? [
        out.length ? `<div class="muted small">✔ 已确认</div>${out.map(f => row(f, "out", "ok")).join("")}${inn.map(f => row(f, "in", "ok")).join("")}` : "",
        (dOut.length || dIn.length) ? `<div class="muted small" style="margin-top:8px">🔗 DOI 实测引用（全文参考文献节与库内 DOI 精确匹配，无需确认即为事实）</div>${dOut.map(f => row(f, "out", "doi")).join("")}${dIn.map(f => row(f, "in", "doi")).join("")}` : "",
        (sOut.length || sIn.length) ? `<div class="muted small" style="margin-top:8px">💡 系统从详解文本中检测到的建议（Litmaps 式引用网络的半自动构建）</div>${sOut.map(f => row(f, "out", "sug")).join("")}${sIn.map(f => row(f, "in", "sug")).join("")}` : "",
      ].filter(Boolean).join("") : '<div class="muted small">暂无引用关系：建议边由系统从详解文本自动检测生成，确认后将在时间线视图中画箭头；DOI 实测边由全文参考文献自动精确匹配。</div>';
  };
  renderCites();
  $("#cite-body").addEventListener("click", async e => {
    const btn = e.target.closest("[data-cite]");
    if (!btn) return;
    await post("/api/cite", JSON.parse(btn.dataset.cite));
    await refreshData();
    renderCites();
  });

  const editor = $("#note-editor"), preview = $("#note-preview"), wrap = $("#note-editor-wrap");
  const modeBtn = $("#note-mode");
  const setMode = m => {
    state.noteDraft.mode = m;
    const toPreview = m === "preview";
    wrap.style.display = toPreview ? "none" : "";
    preview.style.display = toPreview ? "" : "none";
    modeBtn.textContent = toPreview ? "编辑" : "预览";
    if (toPreview) {
      state.noteDraft.text = editor.value;
      preview.innerHTML = mdToHtml(editor.value) || '<div class="muted">（空）</div>';
      typesetMath(preview);
    }
  };
  modeBtn.onclick = () => setMode(state.noteDraft.mode === "edit" ? "preview" : "edit");
  editor.oninput = () => { state.noteDraft.text = editor.value; };
  $("#note-save").onclick = async () => {
    state.noteDraft.text = editor.value;
    const r = await post("/api/note", { file, text: editor.value });
    state.noteDraft.saved = new Date().toLocaleString("zh-CN", { hour12: false });
    $("#note-status").textContent = r.ok ? "已保存于 " + state.noteDraft.saved : "保存失败：" + (r.error || "");
    p.has_note = true;
  };
  const mxSave = $("#mx-save");
  if (mxSave) mxSave.onclick = async () => {
    const m = {};
    ["type", "material", "pressure", "facility", "diagnostics", "result"].forEach(k => m[k] = $("#mx-" + k).value);
    await saveMeta(file, { matrix: m });
    $("#mx-hint").textContent = "已保存 ✓";
    setTimeout(() => { $("#mx-hint").textContent = ""; }, 2000);
  };
  window.scrollTo(0, 0);
}

function topicPath(p) {
  return p.path.split("/").slice(0, -1).join("/");
}

/* ------------------------------------------------ 视图：阅读队列 */
function vQueue() {
  setNav("queue");
  const d = state.data;
  const prioW = { high: 0, mid: 1, "": 2, low: 3 };
  /* 2026-09-05 issue 11:04：按文件名去重（同一文件曾因 PHD 交叉分类在多主题重复出现） */
  const _seenQ = new Set();
  const queue = allPapers().filter(p => {
    if (!(p.queued && !p.is_dup) || _seenQ.has(p.file)) return false;
    _seenQ.add(p.file); return true;
  })
    .sort((a, b) => prioW[a.priority || ""] - prioW[b.priority || ""] || b.rating - a.rating);
  const doneLog = d.read_log || [];
  const counts = STATUS_ORDER.map(k => [STATUS[k].label, allPapers().filter(p => !p.is_dup && p.status === k).length]);
  const doneTopics = {};
  doneLog.forEach(e => { doneTopics[e.topic || "（未知主题）"] = (doneTopics[e.topic || "（未知主题）"] || 0) + 1; });
  const topicRank = Object.entries(doneTopics).sort((a, b) => b[1] - a[1]).slice(0, 4);

  view().innerHTML = `
    <h1 class="page-title">阅读队列</h1>
    <div class="page-sub">想读清单（尚未入库）+ 阅读队列（手动加入，按优先级与星级排序）+ 阅读成就（永久累计）</div>

    <div class="card" style="margin-bottom:16px">
      <div class="section-title">想读清单（未入库）</div>
      <div class="wl-add"><input id="wl-input" class="tag-input" placeholder="记录想下载阅读的文献/主题…（回车添加）"><button class="btn small" id="wl-add">添加</button></div>
      ${(d.wishlist || []).map(w => `
        <div class="inbox-item"><div class="ix-main"><div class="ix-title" style="font-size:.95rem">${esc(w.text)}</div>
        <div class="ix-meta muted small">${esc(w.ts)}</div></div>
        <div class="ix-actions"><button class="btn ghost small" data-wl-remove="${esc(w.ts)}">移除</button></div></div>`).join("")
        || '<div class="muted small">（空）</div>'}
    </div>

    <div class="card" style="margin-bottom:16px">
      <div class="section-title">阅读队列（${queue.length} 篇·手动加入）</div>
      <div class="muted small" style="margin:-4px 0 6px">在「文献库」卡片或文献工作台点「＋ 阅读队列」加入；读完后点「标记读完」，永久计入下方成就</div>
      ${queue.map(p => `
        <div class="inbox-item">
          <div class="ix-main">
            <div class="ix-title"><a href="#/paper/${encodeURIComponent(p.file)}" style="color:var(--primary);text-decoration:none">${esc(p.author_year)} — ${esc(p.keywords)}</a>
              ${starRow(p, false)} ${statusChip(p)} ${priorityChip(p)}</div>
            <div class="ix-meta muted small">${esc(p.path.split("/")[0])}${(p.tags || []).length ? " · " + p.tags.map(t => "#" + esc(t)).join(" ") : ""}</div>
          </div>
          <div class="ix-actions">
            <a class="btn primary small" href="#/paper/${encodeURIComponent(p.file)}">去阅读</a>
            <button class="btn small" data-done="${esc(p.file)}" title="移出队列并计入阅读成就">✅ 读完</button>
            <button class="btn ghost small" data-queue="${esc(p.file)}">移出</button>
          </div>
        </div>`).join("") || '<div class="muted small">队列是空的 —— 到文献库把想读的文献加进来吧</div>'}
    </div>

    <div class="card" style="margin-bottom:16px">
      <div class="section-title">🏆 阅读成就（永久累计）</div>
      <div class="stat-row" style="margin:0 0 8px">
        <div class="stat-card"><div class="stat-num">${doneLog.length}</div><div class="stat-label">累计读完</div></div>
        <div class="stat-card"><div class="stat-num">${queue.length}</div><div class="stat-label">队列中</div></div>
        <div class="stat-card"><div class="stat-num">${(d.wishlist || []).length}</div><div class="stat-label">想读清单</div></div>
      </div>
      ${doneLog.length ? `
        ${topicRank.length ? `<div class="muted small" style="margin-bottom:6px">读完最多的主题：${topicRank.map(([t, n]) => `${esc(t.replace(/^\d+_/, ""))} ×${n}`).join(" · ")}</div>` : ""}
        <details>
          <summary class="muted small" style="cursor:pointer">最近读完（前 30 条，共 ${doneLog.length} 条记录）</summary>
          ${doneLog.slice(0, 30).map(e => `
            <div class="inbox-item"><div class="ix-main"><div class="ix-title" style="font-size:.92rem">${esc(e.title || e.file)}</div>
            <div class="ix-meta muted small">${esc(e.topic || "")} · ${esc(e.ts)}</div></div></div>`).join("")}
        </details>` : '<div class="muted small">还没有完成记录 —— 第一篇读完的文献会出现在这里</div>'}
    </div>

    <div class="card"><div class="section-title">全库阅读状态</div>
      <div class="stat-row" style="margin:0">${counts.map(([l, n]) =>
        `<div class="stat-card"><div class="stat-num">${n}</div><div class="stat-label">${l}</div></div>`).join("")}</div>
    </div>`;

  const wlIn = $("#wl-input");
  const wlAdd = async () => {
    const v = wlIn.value.trim();
    if (!v) return;
    await post("/api/wishlist", { text: v });
    refreshData();
  };
  wlIn.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); wlAdd(); } };
  $("#wl-add").onclick = wlAdd;
}

/* ------------------------------------------------ 视图：文献矩阵 */
let mxEdit = null;        // 2026-08-29 issue 14:03：矩阵页编辑中的文件名
let mxGroup = "";         // 2026-08-31 issue 16:18：分组维度（"" = 不分组）
let mxFilter = "";        // 2026-08-31 issue 16:18：跨列关键字筛选
let mxCls = "";           // 2026-09-03 issue 13:19：类别下拉筛选（实验/理论/模拟）
let mxEditScroll = false; // 2026-08-31 issue 16:19：点击 ✎ 后滚动定位到编辑卡
const mxCollapsed = new Set();   // 2026-08-31 issue 16:18：已折叠的分组名
const MX_FIELDS = [["material", "材料", "如 MgO / ⁶LiH / B4C"], ["pressure", "压力范围", "如 360–1515 GPa"],
  ["facility", "装置/计算方法", "实验填装置；理论/模拟填方法"], ["diagnostics", "诊断", "如 VISAR+SOP / XRD"],
  ["result", "关键结论", "一句话关键数值结论"]];
const MX_GROUPS = [["", "不分组"], ["type", "按类别（实验/理论/模拟）"], ["topic", "按主题"],
  ["material", "按材料"], ["facility", "按装置/计算方法"], ["diagnostics", "按诊断"]];
function topicLabel(p) {   // 2026-08-29 issue 13:49：主题列=主题文件夹名（去数字前缀），不再显示"文献PDF"
  const t = p.topic || (p.path || "").split("/")[1] || "";
  return (p.is_thesis ? "🎓" : "") + t.replace(/^\d+_/, "");
}
function vMatrix() {
  setNav("matrix");
  const seen = new Set();
  const papers = allPapers().filter(p => {           // 博士论文交叉分类按文件去重
    if (p.is_dup || p.is_sm || seen.has(p.file)) return false;
    seen.add(p.file); return true;
  });
  const rtypeOf = p => p.matrix?.type || p.rtype || "experiment";
  const rtypeBadge = p => {
    const t = rtypeOf(p);
    return t === "theory" ? "📐 理论" : t === "simulation" ? "💻 模拟" : "🧪 实验";
  };
  const filled = papers.filter(p => Object.values(p.matrix || {}).some(v => v));
  const autoN = filled.filter(p => p.matrix_auto).length;
  let rows = filled.length ? filled : papers.filter(p => p.rating > 0);
  const useFilled = filled.length > 0;
  // 2026-08-31 issue 16:18：跨列关键字筛选
  const kw = mxFilter.trim().toLowerCase();
  if (kw) rows = rows.filter(p =>
    [p.author_year, topicLabel(p), rtypeBadge(p), p.matrix?.material, p.matrix?.pressure,
     p.matrix?.facility, p.matrix?.diagnostics, p.matrix?.result]
      .join("\n").toLowerCase().includes(kw));
  if (mxCls) rows = rows.filter(p => rtypeOf(p) === mxCls);   // 2026-09-03 issue 13:19：类别下拉筛选
  const cell = p => `<tr class="${mxEdit === p.file ? "mx-editing" : ""}">
      <td><a href="#/paper/${encodeURIComponent(p.file)}" style="color:var(--primary);text-decoration:none">${esc(p.author_year)}</a>${p.matrix_auto ? ' <span class="badge" title="2026-08-29 由每日任务按内容简介/详解自动预填，可编辑覆盖">🤖</span>' : ""}</td>
      <td>${rtypeBadge(p)}</td>
      <td class="muted">${esc(topicLabel(p))}</td>
      <td>${esc(p.matrix?.material || "—")}</td>
      <td>${esc(p.matrix?.pressure || "—")}</td>
      <td>${esc(p.matrix?.facility || "—")}</td>
      <td>${esc(p.matrix?.diagnostics || "—")}</td>
      <td style="max-width:260px">${esc(p.matrix?.result || "—")}</td>
      <td>${p.rating ? "★".repeat(p.rating) : ""}</td>
      <td><span class="status-chip ${STATUS[p.status]?.cls || ""}">${STATUS[p.status]?.label || "未读"}</span>
          ${mxEdit === p.file ? '<span class="badge">✎ 编辑中</span>' : `<button class="btn small ghost" data-mxedit="${esc(p.file)}" title="编辑本行">✎</button>`}</td>
    </tr>`;
  // 2026-08-31 issue 16:18：按所选维度分组显示（组头行可点击折叠/展开）
  const grpKey = p => {
    if (mxGroup === "type") return rtypeBadge(p);
    if (mxGroup === "topic") return topicLabel(p) || "（未知主题）";
    return (p.matrix?.[mxGroup] || "").toString().trim() || "（未填）";
  };
  let tbody;
  if (mxGroup) {
    const groups = new Map();
    rows.forEach(p => { const g = grpKey(p); if (!groups.has(g)) groups.set(g, []); groups.get(g).push(p); });
    const ents = [...groups.entries()].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0], "zh"));
    tbody = ents.map(([g, ps]) => {
      const col = mxCollapsed.has(g);
      const grpRows = ps.map(p => {
        const inner = cell(p).replace(/^<tr[^>]*>|<\/tr>$/g, "");
        const cls = mxEdit === p.file ? ' class="mx-editing"' : "";
        return `<tr data-grp="${esc(g)}"${col ? ' style="display:none"' : ""}${cls}>${inner}</tr>`;
      }).join("");
      return `<tr class="mx-grp" data-grptoggle="${esc(g)}" title="点击折叠/展开该组">
          <td colspan="10">${col ? "▸" : "▾"} <b>${esc(g)}</b>（${ps.length} 篇）</td></tr>${grpRows}`;
    }).join("");
  } else {
    tbody = rows.map(p => cell(p)).join("");
  }
  // 2026-08-31 issue 16:19：编辑改为表格上方独立表单卡片（原行内输入框会把表格撑到超宽无法编辑）
  const ep = mxEdit ? papers.find(x => x.file === mxEdit) : null;
  if (mxEdit && !ep) mxEdit = null;
  const editCard = ep ? (() => {
    const v = k => esc(ep.matrix?.[k] || "");
    const t0 = rtypeOf(ep);
    return `<div class="card" id="mx-edit-card" style="margin-bottom:12px;border-left:4px solid var(--primary)">
      <div class="section-title">✎ 编辑矩阵信息 — ${esc(ep.author_year)}${ep.matrix_auto ? "（当前为 🤖 自动预填值，保存后转手填）" : ""}</div>
      <div class="mx-edit-grid">
        <label class="mx-fld">类别<select id="mxe-type" class="mx-input">
          <option value="experiment" ${t0 === "experiment" ? "selected" : ""}>🧪 实验</option>
          <option value="theory" ${t0 === "theory" ? "selected" : ""}>📐 理论</option>
          <option value="simulation" ${t0 === "simulation" ? "selected" : ""}>💻 模拟</option></select></label>
        ${MX_FIELDS.map(([k, name, ph]) => `<label class="mx-fld${k === "result" ? " mx-span" : ""}">${name}<input id="mxe-${k}" class="mx-input" value="${v(k)}" placeholder="${ph}"></label>`).join("")}
      </div>
      <div style="margin-top:10px">
        <button class="btn small primary" data-mxsave="${esc(ep.file)}">✓ 保存</button>
        <button class="btn small ghost" data-mxcancel="1">✗ 取消</button>
        <span class="muted small" style="margin-left:8px">保存后 🤖 标记自动去除；编辑的是 ${esc(ep.file)}</span>
      </div></div>`;
  })() : "";
  view().innerHTML = `
    <h1 class="page-title">文献矩阵</h1>
    <div class="page-sub">横向对比已入库文献的方法与关键结果（✎ 编辑，保存即生效）；🤖 = 自动预填值（2026-08-29 按内容简介/详解批量初判 ${autoN} 篇，手动保存后转手填）；「类别」🧪 实验 / 📐 理论 / 💻 模拟。${useFilled ? "共 " + rows.length + " 篇" + (kw || mxCls ? "（筛选后）" : "") : "尚无矩阵数据；当前显示已评定星级的文献"}</div>
    <div class="mx-toolbar">
      <label>分组 <select id="mx-group">${MX_GROUPS.map(([k, n]) => `<option value="${k}"${mxGroup === k ? " selected" : ""}>${n}</option>`).join("")}</select></label>
      <label>类别 <select id="mx-cls">
        <option value=""${!mxCls ? " selected" : ""}>全部</option>
        <option value="experiment"${mxCls === "experiment" ? " selected" : ""}>🧪 实验</option>
        <option value="theory"${mxCls === "theory" ? " selected" : ""}>📐 理论</option>
        <option value="simulation"${mxCls === "simulation" ? " selected" : ""}>💻 模拟</option></select></label>
      <label>筛选 <input id="mx-filter" value="${esc(mxFilter)}" placeholder="跨列关键字，如 MgO / VISAR / NIF"></label>
      <button class="btn small ghost" id="mx-clear">清除筛选</button>
    </div>
    ${editCard}
    <div class="card" style="overflow-x:auto">
      <table class="matrix-table" id="mx-table">
        <thead><tr>
          <th>文献</th><th>类别</th><th>主题</th><th>材料</th><th>压力范围</th><th>装置/计算方法</th><th>诊断</th><th>关键结论</th><th>★</th><th>状态</th>
        </tr></thead>
        <tbody>${tbody}</tbody>
      </table>
    </div>`;
  $("#mx-group").onchange = e => { mxGroup = e.target.value; vMatrix(); };
  $("#mx-cls").onchange = e => { mxCls = e.target.value; vMatrix(); };   // issue 13:19
  const fIn = $("#mx-filter");
  fIn.oninput = e => { mxFilter = e.target.value; };   // 不逐键重渲染，避免输入框失焦
  fIn.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); mxFilter = fIn.value; vMatrix(); } };
  fIn.onblur = () => { if (fIn.value !== mxFilter) { mxFilter = fIn.value; vMatrix(); } };
  $("#mx-clear").onclick = () => { mxFilter = ""; mxCls = ""; vMatrix(); };
  // 2026-08-31：编辑/折叠/保存按钮——只挂在本次渲染新建的元素上（#view 是持久容器，勿在其上累积监听）
  const onAct = async e => {
    const t = e.target.closest("[data-grptoggle]");
    if (t) { const g = t.dataset.grptoggle; mxCollapsed.has(g) ? mxCollapsed.delete(g) : mxCollapsed.add(g); vMatrix(); return; }
    const b = e.target.closest("[data-mxedit],[data-mxsave],[data-mxcancel]");
    if (!b) return;
    if (b.dataset.mxedit) { mxEdit = b.dataset.mxedit; mxEditScroll = true; vMatrix(); }
    else if (b.dataset.mxcancel) { mxEdit = null; vMatrix(); }
    else if (b.dataset.mxsave) {
      const f = b.dataset.mxsave;
      const m = { type: document.getElementById("mxe-type").value };
      for (const [k] of MX_FIELDS) m[k] = document.getElementById("mxe-" + k).value;
      await saveMeta(f, { matrix: m });
      mxEdit = null; vMatrix();
    }
  };
  $("#mx-table").addEventListener("click", onAct);
  const ecard = $("#mx-edit-card");
  if (ecard) ecard.addEventListener("click", onAct);
  if (mxEditScroll) { mxEditScroll = false; if (ecard) ecard.scrollIntoView({ behavior: "smooth", block: "nearest" }); }
}

/* ------------------------------------------------ 视图：日报 */
function vReports() {
  setNav("reports");
  const d = state.data;
  const briefs = d.briefs || [];
  view().innerHTML = `
    <h1 class="page-title">文献检索日报</h1>
    <div class="page-sub">每日定时任务的检索成果存档（点击阅读全文）${briefs.length ? "；顶部为针对你提出的检索需求专门撰写的检索报告（汇报反馈文档）" : ""}</div>
    ${briefs.length ? `
      <div class="brief-band">
        <div class="section-title">📋 检索报告 · 你的检索需求专报</div>
        <div class="grid cols-2">${briefs.map(briefCard).join("")}</div>
      </div>` : ""}
    <div class="grid cols-2">${d.reports.map(reportCard).join("")}</div>
    ${d.report_attachments.length ? `
      <div class="card" style="margin-top:16px">
        <div class="section-title">日报文件夹附件</div>
        ${d.report_attachments.map(a => `
          <div class="doc-item">
            <span class="d-name"><a href="#" data-pdf="${esc(a.path)}" style="color:var(--primary)">${esc(a.file)}</a></span>
            <span class="d-meta">${fmtSize(a.size)} · ${esc(a.mtime)}</span>
          </div>`).join("")}
      </div>` : ""}`;
}

/* 检索报告卡片（2026-09-05 issue 17:25）：kind:search 速记的专门汇报 */
function briefCard(b) {
  return `<div class="report-card brief-card" onclick="location.hash='#/doc/${encodeURIComponent(b.path)}'">
    <div class="brief-tag">📋 检索报告${b.req_ts ? ` · 响应速记 ${esc(b.req_ts)}` : ""}</div>
    <div class="r-title">${esc(b.title)}</div>
    <div class="r-sum">${esc(b.summary) || "（无摘要）"}</div>
    <div class="small muted">${b.sections.length} 个章节 · ${fmtSize(b.size)} · ${esc(b.date)} 撰写</div>
  </div>`;
}

/* ------------------------------------------------ 视图：Markdown 阅读器 */
async function vReader(path) {
  const isReport = /^文献日报\/(\d{4}-\d{2}-\d{2}_|检索报告\/)/.test(path);
  setNav(isReport ? "reports" : "docs");
  view().innerHTML = '<div class="loading">正在载入文档…</div>';
  let doc;
  try {
    const r = await fetch("/api/md?path=" + encodeURIComponent(path));
    doc = await r.json();
  } catch (e) {
    view().innerHTML = '<div class="empty-box">读取失败：' + esc(String(e)) + "</div>";
    return;
  }
  if (doc.error) { view().innerHTML = '<div class="empty-box">' + esc(doc.error) + "</div>"; return; }

  const html = mdToHtml(doc.text);
  view().innerHTML = `
    <a class="back-link" href="${isReport ? "#/reports" : "#/docs"}">← 返回列表</a>
    <div class="reader-layout">
      <div class="reader-toc"><div class="toc-title">目录</div><div id="toc-body">—</div></div>
      <div class="card md-content" id="md-body">${html}</div>
    </div>`;

  const body = $("#md-body");
  const tocs = [];
  body.querySelectorAll("h2, h3").forEach((h, i) => {
    const id = "h-" + i;
    h.id = id;
    tocs.push(`<a href="#${id}" class="${h.tagName === "H3" ? "lv3" : ""}" onclick="event.preventDefault();document.getElementById('${id}').scrollIntoView()">${esc(h.textContent)}</a>`);
  });
  $("#toc-body").innerHTML = tocs.join("") || "—";
  window.scrollTo(0, 0);
}

/* ------------------------------------------------ 视图：逐页对照阅读（2026-09-01 issue 15:35）
   逐页翻译文档结构：### 第 N 页（pNN）→ 译文正文 → ![pNN](页图/xx.png)。
   左栏原页整页渲染图、右栏中译，支持页码跳转、上/下布局切换与图片缩放。 */
async function vSideBySide(path) {
  setNav("library");
  view().innerHTML = '<div class="loading">正在载入对照阅读…</div>';
  let doc;
  try {
    const r = await fetch("/api/md?path=" + encodeURIComponent(path));
    doc = await r.json();
  } catch (e) { view().innerHTML = '<div class="empty-box">读取失败：' + esc(String(e)) + "</div>"; return; }
  if (doc.error) { view().innerHTML = '<div class="empty-box">' + esc(doc.error) + "</div>"; return; }

  /* 从库数据反查这篇翻译所属的论文（返回工作台用）；顺带找 LaTeX 中译对照版 PDF（2026-09-02 issue 11:38） */
  const base = path.split("/").pop();
  let paperFile = "", paperTitle = "", paperObj = null;
  for (const t of (state.data.topics || []))
    for (const p of t.papers)
      if ((p.extra || []).some(x => x.file === base)) { paperFile = p.file; paperObj = p; paperTitle = `${p.author_year} ${p.keywords}`; break; }
  const texPdf = paperObj && (paperObj.extra || []).find(x => x.kind === "pdf");

  const folder = path.split("/").slice(0, -1).join("/");
  const re = /^### +[^\n]*?第\s*(\d+)\s*页[（(]\s*(p[\w.]+)\s*[)）][^\n]*$/gm;
  const heads = [...doc.text.matchAll(re)].map(m => ({ n: +m[1], pid: m[2], start: m.index, end: m.index + m[0].length }));
  const pages = [];
  for (let i = 0; i < heads.length; i++) {
    const body = doc.text.slice(heads[i].end, i + 1 < heads.length ? heads[i + 1].start : undefined);
    const im = body.match(/!\[[^\]]*\]\(([^)]+)\)/);
    const img = im ? im[1] : "";
    const txt = body.replace(/!\[[^\]]*\]\([^)]+\)\s*/g, "").trim();
    pages.push({ n: heads[i].n, pid: heads[i].pid, img, txt });
  }
  if (!pages.length) {
    view().innerHTML = `<a class="back-link" href="#/doc/${encodeURIComponent(path)}">← 返回普通阅读</a>
      <div class="empty-box">未在该文档中识别到「### 第 N 页（pNN）」逐页结构，无法对照展示，已提供整册阅读。</div>`;
    return;
  }

  const title = base.replace(/\.md$/, "");
  view().innerHTML = `
    <a class="back-link" href="${paperFile ? "#/paper/" + encodeURIComponent(paperFile) : "#/library"}">← ${paperFile ? "返回工作台（" + esc(paperTitle) + "）" : "返回文献库"}</a>
    <div class="card side-toolbar">
      <div class="side-title">⇔ 对照阅读：${esc(title)}</div>
      <div class="side-controls">
        <label>跳页 <select id="side-jump">${pages.map(pg => `<option value="${pg.n}">第 ${pg.n} 页（${pg.pid}）</option>`).join("")}</select></label>
        <button class="btn small" id="side-prev">◀ 上一页</button>
        <button class="btn small" id="side-next">下一页 ▶</button>
        <button class="btn small ghost" id="side-layout">⇅ 上下布局</button>
        <label>图宽 <input type="range" id="side-zoom" min="50" max="160" value="100"><span id="side-zoom-v">100%</span></label>
        ${texPdf ? `<a class="btn small" href="${fileUrl(topicPath(paperObj) + "/" + texPdf.file)}" target="_blank" title="XeLaTeX 编译的整册对照版 PDF（187 页，按原页码书签跳转）">📕 LaTeX 中译对照版 PDF</a>` : ""}
        <button class="btn small ghost" id="side-top">回到顶部</button>
      </div>
    </div>
    <div class="side-list" id="side-list">
      ${pages.map((pg, i) => `
      <div class="side-page" id="pg-${pg.n}">
        <div class="side-img"><img loading="lazy" src="${pg.img ? "/file/" + encodeURIComponent(folder + "/" + pg.img) : ""}" alt="第 ${pg.n} 页原图">
          <div class="side-pageno">PDF 第 ${pg.n} 页（${pg.pid}）${i === 0 ? "（对照阅读：左＝原页整页渲染图，右＝中译；图宽可调）" : ""}</div></div>
        <div class="side-txt md-content">${mdToHtml(pg.txt) || '<span class="muted">（本页无译文正文）</span>'}</div>
      </div>`).join("")}
    </div>`;

  const list = $("#side-list");
  let cur = 0;
  const goto = i => {
    cur = Math.max(0, Math.min(pages.length - 1, i));
    const el = document.getElementById("pg-" + pages[cur].n);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
    $("#side-jump").value = pages[cur].n;
  };
  $("#side-jump").addEventListener("change", e => goto(pages.findIndex(p => p.n === +e.target.value)));
  $("#side-prev").addEventListener("click", () => goto(cur - 1));
  $("#side-next").addEventListener("click", () => goto(cur + 1));
  $("#side-top").addEventListener("click", () => window.scrollTo({ top: 0, behavior: "smooth" }));
  $("#side-layout").addEventListener("click", e => {
    const stacked = list.classList.toggle("stacked");
    e.target.textContent = stacked ? "⇉ 左右布局" : "⇅ 上下布局";
  });
  $("#side-zoom").addEventListener("input", e => {
    $("#side-zoom-v").textContent = e.target.value + "%";
    list.style.setProperty("--side-img-w", e.target.value + "%");
  });
  window.scrollTo(0, 0);
}

/* ------------------------------------------------ 视图：文献池（检索候选） */
let poolFilter = "main";
let poolTheme = "";       // 2026-09-03 issue 13:19/13:27：主题下拉筛选
let poolSort = "date";    // 2026-09-03 issue 13:24：date=检索日期 | rel=相关性(你评的★) | imp=AI重要度
function poolRelRow(e) {
  const r = e.rele || 0;
  return '<span class="pool-rel" title="相关度：1–2 低相关（归档，可清空）；3–5 相关（增强以后的检索）">' +
    [1, 2, 3, 4, 5].map(i =>
      `<span class="pr-star ${i <= r ? "on" : ""}" data-pool-rel="${esc(e.id)}" data-rel="${i}">★</span>`).join("") +
    `<span class="muted small">${r ? r + " 度" : "未评级"}</span></span>`;
}
async function vPool() {
  setNav("pool");
  if (!state.pool) {
    view().innerHTML = '<div class="loading">文献池加载中…</div>';
    await fetchPool();
    if (!Array.isArray(state.pool)) {
      view().innerHTML = '<div class="empty-box">文献池加载失败——请刷新重试</div>';
      return;
    }
  }
  let pool = [...(state.pool || [])];
  const isDl = e => e.status === "downloaded";
  const isFail = e => !isDl(e) && !!e.dl_fail;
  const inMain = e => !isDl(e) && !isFail(e) && (e.rele === 0 || e.rele >= 3);
  const isLow = e => !isDl(e) && !isFail(e) && e.rele > 0 && e.rele < 3;
  const cnt = f => pool.filter(f).length;
  // 主题下拉（issue 13:27）：theme 由 data.py 按关键词规则归类到文献库主题文件夹
  const themes = {};
  pool.forEach(e => { if (e.theme) themes[e.theme] = (themes[e.theme] || 0) + 1; });
  const themeList = Object.entries(themes).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "zh"));
  if (poolTheme && !themes[poolTheme]) poolTheme = "";
  if (poolTheme) pool = pool.filter(e => e.theme === poolTheme);
  // 排序（issue 13:24）
  if (poolSort === "rel")
    pool.sort((a, b) => (b.rele || 0) - (a.rele || 0) || (b.added || "").localeCompare(a.added || ""));
  else if (poolSort === "imp")
    pool.sort((a, b) => (b.imp || 0) - (a.imp || 0) || (b.rele || 0) - (a.rele || 0) || (b.added || "").localeCompare(a.added || ""));
  else
    pool.sort((a, b) => (b.added || "").localeCompare(a.added || ""));
  const list = poolFilter === "all" ? pool
    : poolFilter === "low" ? pool.filter(isLow)
    : poolFilter === "dl" ? pool.filter(isDl)
    : poolFilter === "fail" ? pool.filter(isFail)
    : pool.filter(inMain);
  const tabs = [["main", "池中"], ["low", "低相关(1–2)"], ["fail", "下载失败"], ["dl", "已下载"], ["all", "全部"]]
    .map(([k, label]) => `<button class="btn small ${poolFilter === k ? "primary" : "ghost"}" data-pool-tab="${k}">${label} ${k === "all" ? pool.length : k === "low" ? cnt(isLow) : k === "dl" ? cnt(isDl) : k === "fail" ? cnt(isFail) : cnt(inMain)}</button>`).join("");
  const opt = (v, l, cur) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${l}</option>`;
  view().innerHTML = `
    <h1 class="page-title">文献池</h1>
    <div class="page-sub">每日检索到的候选文献。评相关度（★1–5）：3 度以上留在池中并作为偏好增强以后的检索；1–2 度进低相关归档（可清空）；「⬇ 下载失败」=尝试下载但下载不了，标记后自动归档（可撤销）；「已下载」由库内 DOI 自动判定，无需手动标记</div>
    <div class="filter-bar">
      <label>主题 <select id="pool-theme">${opt("", `全部主题（${themeList.length} 类）`, poolTheme)}${themeList.map(([t, c]) => opt(t, `${esc(t.replace(/^\d+_/, ""))}（${c}）`, poolTheme)).join("")}</select></label>
      <label>排序 <select id="pool-sort">${opt("date", "检索日期↓", poolSort)}${opt("rel", "相关性↓（你评的★）", poolSort)}${opt("imp", "AI重要度↓", poolSort)}</select></label>
      <span class="muted small">当前 ${list.length} 条${poolTheme ? "（已按主题筛选）" : ""}</span>
    </div>
    <div class="pool-tabs">${tabs}
      ${poolFilter === "low" && cnt(isLow) ? `<button class="btn small" style="margin-left:auto;color:#c2453a" id="pool-purge">🗑 清空低相关（${cnt(isLow)}）</button>` : ""}
    </div>
    ${list.length ? list.map(e => `
      <div class="card pool-item">
        <div class="pool-head">
          <a class="pool-title" href="${esc(e.url || "#")}" target="_blank" rel="noopener">${esc(e.title)}</a>
          <span class="pool-topic">${esc(e.topic || "")}</span>
          ${e.theme ? `<span class="pool-topic" style="background:#e8f1fb;color:#1d5fa8" title="按主题文件夹归类（自动）">${esc(e.theme.replace(/^\d+_/, ""))}</span>` : ""}
        </div>
        <div class="pool-meta muted small">${esc(e.cite || "")} · 检出于 ${esc(e.added || "")}${e.doi ? " · DOI " + esc(e.doi) : ""}${e.added ? ` · <a href="#/report/${esc(e.added)}" style="color:var(--primary)">出自当日日报</a>` : ""}</div>
        ${e.note ? `<div class="pool-note">${esc(e.note)}</div>` : ""}
        ${e.comment ? `<div class="user-comment" title="人工评注"><button class="uc-edit" data-pcomment="${esc(e.id)}" title="编辑评注">✎</button>💬 ${esc(e.comment)}</div>` : ""}
        ${e.flag_doi ? `<div class="pool-note" style="border-left:3px solid #c2453a;background:#fdf2f0">⚠ 链接/DOI 待核查${e.flag_note ? "：" + esc(e.flag_note) : ""}（已提交每日任务核实修正）</div>` : ""}
        ${e.dl_fail ? `<div class="pool-note" style="border-left:3px solid #b8860b;background:#fdf8ef">⬇ 尝试下载失败${e.dl_note ? "：" + esc(e.dl_note) : ""}（已归档；如链接恢复或需重试，可撤销标记）</div>` : ""}
        <div class="pool-foot">
          ${poolRelRow(e)}
          <span class="muted small" title="AI重要度初判：顶刊+2、奠基/首创/综述标记+1、你评相关度3/4–5再加1/2（5分封顶）">AI重要度 ${e.imp ?? 0}/5</span>
          ${isDl(e) ? `<span class="pool-file" style="margin:0">已入库${e.file ? "：" + esc(e.file) : ""}</span>` : ""}
          <button class="btn ghost small" data-pool-flag="${esc(e.id)}" title="标记 DOI/链接打不开或有误，次日每日任务会核实修正">${e.flag_doi ? "撤销核查标记" : "⚠ 链接/DOI 有误"}</button>
          <button class="btn ghost small" data-pcomment="${esc(e.id)}" title="添加/编辑人工评注（卡片醒目展示）">💬 评注</button>
          ${!isDl(e) ? `<button class="btn ghost small" data-pool-dlfail="${esc(e.id)}" title="我尝试下载了但下载不了：标记后条目归档到「下载失败」页签，可随时撤销">${e.dl_fail ? "↩ 撤销下载失败标记" : "⬇ 下载失败"}</button>` : ""}
        </div>
      </div>`).join("") : '<div class="muted" style="padding:34px 0;text-align:center">此栏暂无条目</div>'}`;
  view().querySelectorAll("[data-pool-tab]").forEach(b => b.onclick = () => { poolFilter = b.dataset.poolTab; vPool(); });
  $("#pool-theme").onchange = e => { poolTheme = e.target.value; vPool(); };       // issue 13:19/13:27
  $("#pool-sort").onchange = e => { poolSort = e.target.value; vPool(); };         // issue 13:24
  view().querySelectorAll("[data-pool-rel]").forEach(s => s.onclick = async () => {
    await post("/api/pool", { id: s.dataset.poolRel, relevance: +s.dataset.rel });
    await fetchPool(true); await refreshData(); vPool();
  });
  // 2026-08-28 issue 12:54：DOI/链接错误标记（次日每日任务核查）
  view().querySelectorAll("[data-pool-flag]").forEach(b => b.onclick = async () => {
    const pid = b.dataset.poolFlag;
    const cur = (state.pool || []).find(x => x.id === pid);
    await post("/api/pool", { id: pid, flag_doi: !cur?.flag_doi,
      flag_note: cur?.flag_doi ? "" : "用户标记于 " + new Date().toISOString().slice(0, 16).replace("T", " ") });
    await fetchPool(true); await refreshData(); vPool();
  });
  // 2026-08-30 issue 12:31：尝试下载但下载不了 → dl_fail 归档标记（可撤销）
  view().querySelectorAll("[data-pool-dlfail]").forEach(b => b.onclick = async () => {
    const pid = b.dataset.poolDlfail;
    const cur = (state.pool || []).find(x => x.id === pid);
    await post("/api/pool", { id: pid, dl_fail: !cur?.dl_fail,
      dl_note: cur?.dl_fail ? "" : "用户标记于 " + new Date().toISOString().slice(0, 16).replace("T", " ") });
    await fetchPool(true); await refreshData(); refreshNav(); vPool();
  });
  const pg = $("#pool-purge");
  if (pg) pg.onclick = async () => {
    if (!confirm("确定清空全部低相关（1–2 度）条目？此操作不可恢复。")) return;
    await post("/api/pool", { purge_low: true });
    await fetchPool(true); await refreshData(); refreshNav(); vPool();
  };
}

/* ------------------------------------------------ 视图：待办 + 速记 */
function vTodos() {
  setNav("todos");
  const todos = state.data.todos || [];
  const notes = state.data.quick_notes || [];
  // 2026-09-03 issue 13:23：检索需求分"长期standing"与"已归档临时需求"——
  // 一次性需求响应完毕后打 archived 标记，不再出现在每日任务读取清单；长期需求定期重写为 AI 友好格式
  const searchNotes = notes.filter(q => q.kind === "search" && !q.archived);
  const archivedSearch = notes.filter(q => q.kind === "search" && q.archived);
  const issueNotes = notes.filter(q => q.kind === "issue");
  const openIssues = issueNotes.filter(q => q.status !== "resolved");
  const resolvedIssues = issueNotes.filter(q => q.status === "resolved");
  const plainNotes = notes.filter(q => q.kind !== "search" && q.kind !== "issue" && q.kind !== "question");
  /* 问题面板已独立成页（2026-09-05 issue 23:34，原仪表盘位置）：见 vQA */
  const done = new Set(JSON.parse(localStorage.getItem("lit-todos-done") || "[]"));
  const keyOf = t => t.text.slice(0, 60);
  const qnCard = (list, cls) => list.length ? list.map(q => `
        <div class="inbox-item"><div class="ix-main">
          <div class="ix-title" style="font-size:.93rem;white-space:pre-wrap">${esc(q.text)}</div>
          <div class="ix-meta muted small">${esc(q.ts)}</div></div>
          <div class="ix-actions"><button class="btn ghost small" data-qn-remove="${esc(q.ts)}">删除</button></div>
        </div>`).join("") : '<div class="muted small">（空）</div>';
  const issueCard = list => list.length ? list.map(q => `
        <div class="inbox-item"><div class="ix-main">
          <div class="ix-title" style="font-size:.93rem;white-space:pre-wrap">${esc(q.text)}
            <span class="issue-chip ${q.status === "resolved" ? "ok" : "open"}">${q.status === "resolved" ? "已解决" : "待解决"}</span></div>
          <div class="ix-meta muted small">${esc(q.ts)}${q.resolution ? " · 处理：" + esc(q.resolution) : ""}${q.resolved_ts ? "（" + esc(q.resolved_ts) + "）" : ""}</div></div>
          <div class="ix-actions"><button class="btn ghost small" data-qn-remove="${esc(q.ts)}">删除</button></div>
        </div>`).join("") : '<div class="muted small">（空）</div>';
  view().innerHTML = `
    <h1 class="page-title">任务待办与速记</h1>
    <div class="page-sub">上半部分：日报解析的下载建议与遗留事项；下半部分：速记分两栏（右下角 ✎ 记录时选择栏别；问题类速记请到「问题面板」页）</div>
    <div class="card" style="margin-bottom:16px" id="ref-stats-card">
      <div class="section-title">🧾 题录完整度（2026-10-24 新增 · 引用/导出的数据底座）</div>
      <div id="ref-stats">${state.refs ? "" : '<div class="muted small">题录统计加载中…</div>'}</div>
    </div>
    <div class="card" style="margin-bottom:16px">
      <div class="section-title">下载建议 / 遗留事项</div>
      ${todos.length ? todos.map((t, i) => `
        <label class="todo-item ${done.has(keyOf(t)) ? "done" : ""}">
          <input type="checkbox" data-i="${i}" ${done.has(keyOf(t)) ? "checked" : ""}>
          <span><span class="t-text">${esc(t.text)}</span><span class="t-src">来源：${esc(t.src)}</span></span>
        </label>`).join("") : '<div class="muted small">当前没有解析出的待办</div>'}
    </div>
    <div class="qn-columns">
      <div class="card qn-search">
        <div class="section-title">检索需求（${searchNotes.length}）<span class="qn-flag">驱动每日文献检索</span></div>
        <div class="muted small" style="margin:-6px 0 8px">此栏条目在每日文献检索任务中被读取执行；长期需求定期重写为结构化格式，一次性需求响应完毕后移入下方归档（不再逐日读取）</div>
        ${qnCard(searchNotes)}
        ${archivedSearch.length ? `<details class="resolved-box"><summary>已归档临时需求（${archivedSearch.length}）——已响应的一次性需求，点击展开查看全文</summary>${qnCard(archivedSearch)}</details>` : ""}
      </div>
      <div class="card qn-issue">
        <div class="section-title">问题反馈（${openIssues.length} 待解决）<span class="qn-flag">下次运行检测修复</span></div>
        <div class="muted small" style="margin:-6px 0 8px">页面使用中的 bug/建议写这里；每日任务与维护会话运行时会读取并逐条修复、标记解决</div>
        ${issueCard(openIssues)}
        ${resolvedIssues.length ? `<details class="resolved-box"><summary>已解决（${resolvedIssues.length}）</summary>${issueCard(resolvedIssues)}</details>` : ""}
      </div>
      <div class="card">
        <div class="section-title">普通速记（${plainNotes.length}）</div>
        ${qnCard(plainNotes)}
      </div>
    </div>`;
  view().querySelectorAll("input[type=checkbox]").forEach(cb => {
    cb.onchange = () => {
      const done = new Set(JSON.parse(localStorage.getItem("lit-todos-done") || "[]"));
      const k = keyOf(todos[+cb.dataset.i]);
      cb.checked ? done.add(k) : done.delete(k);
      localStorage.setItem("lit-todos-done", JSON.stringify([...done]));
      cb.closest(".todo-item").classList.toggle("done", cb.checked);
    };
  });
  renderRefStats();   /* 2026-10-24 P1：题录完整度卡（本页顶部） */
  if (!state.refs) fetchRefs();   /* 初次直入本页时 boot 的后台请求可能未返回 */
}

/* ------------------------------------------------ 视图：问题面板（2026-09-05 issue 11:12 → 23:34 独立成页，原仪表盘位置）
   kind:question 速记以"问题-答案"卡片展示；答案由每日任务基于文献出具（附出处）；
   「🔍 库内即时检索」当场在详解/简介/日报全文检索（离线）。 */
function vQA() {
  setNav("qa");
  const notes = state.data.quick_notes || [];
  const qNotes = notes.filter(q => q.kind === "question");
  const qCard = list => list.length ? list.map(q => `
        <div class="qa-item">
          <div class="qa-q"><span class="qa-tag">问</span><span style="white-space:pre-wrap">${esc(q.text)}</span>
            <button class="btn ghost small" data-qsearch="${esc(q.ts)}" title="立即在文献库全文检索此问题（详解/简介/日报全覆盖）">🔍 库内即时检索</button>
            <button class="btn ghost small" data-qn-remove="${esc(q.ts)}">删除</button></div>
          ${q.answer ? `<div class="qa-a"><span class="qa-tag a">答</span><div class="qa-a-body${q.answer.length > 320 ? " clamp" : ""}">${mdToHtml(q.answer)}</div>
            ${q.answer.length > 320 ? `<button class="btn ghost small qa-toggle" data-qtoggle="${esc(q.ts)}">展开全部 ▾</button>` : ""}
            <div class="qa-meta muted small">answered ${esc(q.answer_ts || "")} · 基于文献库</div></div>`
            : `<div class="qa-a pending">⏳ 待每日任务作答（答案将附文献出处）；也可点上方「🔍 库内即时检索」先查库内相关文献</div>`}
          ${(q.follow_ups || []).map(fu => `
          <div class="qa-fu">
            <div class="qa-q fu"><span class="qa-tag fu">追问</span><span style="white-space:pre-wrap">${esc(fu.text)}</span></div>
            ${fu.answer ? `<div class="qa-a"><span class="qa-tag a">答</span><div class="qa-a-body${fu.answer.length > 320 ? " clamp" : ""}">${mdToHtml(fu.answer)}</div>
              ${fu.answer.length > 320 ? `<button class="btn ghost small qa-toggle" data-qtoggle="${esc(fu.ts)}">展开全部 ▾</button>` : ""}
              <div class="qa-meta muted small">answered ${esc(fu.answer_ts || "")} · 基于文献库</div></div>`
              : `<div class="qa-a pending">⏳ 追问待每日任务作答</div>`}
          </div>`).join("")}
          <div class="qa-fu-add"><button class="btn ghost small" data-qfollow="${esc(q.ts)}">💬 追问</button>
            <span class="qa-fu-input" id="fu-box-${esc(q.ts)}" style="display:none">
              <input class="tag-input" id="fu-inp-${esc(q.ts)}" placeholder="针对此问题继续追问…（回车提交，每日任务作答）">
            </span></div>
        </div>`).join("") : '<div class="muted small">（空）——把问题写在下方输入框（或右下角 ✎ 速记选「问题」栏别）</div>';
  view().innerHTML = `
    <h1 class="page-title">❓ 问题面板</h1>
    <div class="page-sub">问题-答案 · 基于文献 · 带出处——提出的问题由每日任务基于文献库作答并附 DOI/库内文档；答案永久沉淀可回看（当前 ${qNotes.filter(q => !q.answer).length} 个待答）</div>
    <div class="card">
      <div class="qa-add"><input id="qa-input" class="tag-input" placeholder="例如：石英的原子/分子液体转变点是多少？LiF 窗口在什么压力范围保持透明？…（回车提交）"><button class="btn small" id="qa-add">提问</button></div>
      ${qCard(qNotes)}
      <div id="qa-searchout"></div>
    </div>`;
  const submitQuestion = async () => {
    const inp = $("#qa-input");
    const t = (inp?.value || "").trim();
    if (!t) return;
    await post("/api/quicknote", { text: t, kind: "question" });
    await refreshData();
    refreshNav();
    vQA();
  };
  $("#qa-add").onclick = submitQuestion;
  $("#qa-input").onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); submitQuestion(); } };
  /* 2026-09-06 issue 00:42：长答案默认折叠（高度截断＋渐隐），展开/收起按钮切换 */
  view().querySelectorAll("[data-qtoggle]").forEach(btn => btn.onclick = () => {
    const item = btn.closest(".qa-a");
    const body = item && item.querySelector(".qa-a-body");
    if (!body) return;
    const clamped = body.classList.toggle("clamp");
    btn.textContent = clamped ? "展开全部 ▾" : "收起 ▴";
  });
  /* 2026-09-08 issue 10:26：问题追问——展开输入框，回车/失焦提交到该问的 follow_ups */
  view().querySelectorAll("[data-qfollow]").forEach(btn => btn.onclick = async () => {
    const ts = btn.dataset.qfollow;
    const box = $(`#fu-box-${CSS.escape(ts)}`), inp = $(`#fu-inp-${CSS.escape(ts)}`);
    if (!box || !inp) return;
    if (box.style.display === "none") { box.style.display = "inline-flex"; inp.focus(); return; }
    const t = (inp.value || "").trim();
    if (!t) { box.style.display = "none"; return; }
    btn.disabled = true;
    await post("/api/quicknote", { followup: ts, text: t });
    await refreshData();
    vQA();
  });
  view().querySelectorAll(".qa-fu-input input").forEach(inp => inp.onkeydown = e => {
    if (e.key === "Enter") { e.preventDefault(); inp.closest(".qa-fu-add").querySelector("[data-qfollow]").click(); }
  });
}

/* 2026-09-05 issue 11:12：问题面板——库内即时检索（详解/简介/日报全文，离线可用） */
async function runQuestionSearch(ts) {
  const q = (state.data.quick_notes || []).find(x => x.ts === ts);
  const text = q ? q.text : String(ts);
  const box = $("#qa-searchout");
  if (!box) return;
  box.innerHTML = '<div class="muted small">库内检索中…</div>';
  const r = await fetch("/api/search?q=" + encodeURIComponent(text.slice(0, 40)));
  const d = await r.json();
  box.innerHTML = (d.results || []).length
    ? `<div class="qa-hits"><div class="small" style="margin:8px 0 4px"><b>库内命中 ${d.results.length} 处</b>（点击打开）：</div>${
        d.results.slice(0, 8).map(h =>
          `<a class="qa-hit" href="#/doc/${encodeURIComponent(h.path)}">📄 ${esc(h.path.split("/").pop())} · 第 ${h.line} 行<div class="muted small">${esc((h.context || "").slice(0, 120))}</div></a>`).join("")}</div>`
    : '<div class="muted small" style="margin-top:6px">库内无直接命中——待每日任务联网检索作答</div>';
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

/* ------------------------------------------------ 视图：作者索引（2026-08-27 issue 17:23）
   2026-08-28 issue 10:33 修复：搜索框输入一个字母即失焦——原因是 oninput 整体重建视图把
   <input> 本身销毁。现改为整视图只渲染一次，按键仅刷新表格主体 #au-rows（输入框永不重建，
   中文输入法组词 likewise 不受打断）；行内按钮/行点击改为容器级事件委托以适配局部刷新。 */
let authorFilter = "";
function auRowsHtml(all) {
  const followed = new Set(state.data.followed_authors || []);
  const topicShort = tid => tid.split("_")[1] || tid;
  return all.map(a => `
          <tr data-au="${esc(a.name)}">
            <td><button class="btn small ${followed.has(a.name) ? "" : "ghost"}" data-follow="${esc(a.name)}"
              title="关注/取关">${followed.has(a.name) ? "⭐ 已关注" : "☆ 关注"}</button></td>
            <td style="font-weight:600">${esc(a.name)}</td>
            <td>${a.count}</td>
            <td>${Object.entries(a.topics).map(([t, n]) =>
              `<span class="badge" style="margin:1px 3px">${esc(topicShort(t))}×${n}</span>`).join("")}</td>
          </tr>
          <tr class="au-detail" style="display:none"><td></td><td colspan="3" id="au-d-${esc(a.name)}"></td></tr>
        `).join("");
}
function auShown() {
  const followed = new Set(state.data.followed_authors || []);
  const authors = (state.data.authors || []).filter(a =>
    a.count >= 2 || followed.has(a.name));
  const q = authorFilter.trim().toLowerCase();
  return q ? authors.filter(a => a.name.toLowerCase().includes(q)) : authors;
}
async function vAuthors() {
  setNav("authors");
  const shown = auShown();
  view().innerHTML = `
    <h2 style="margin:14px 0 6px">作者索引</h2>
    <div class="muted" style="margin-bottom:12px">从库内 ${state.data.stats.pdf_main - state.data.stats.pdf_thesis} 篇期刊论文的引用信息中聚合（博士论文暂未编入）。
    点击 ⭐ 关注学者（如 Kang、Batani）——关注后其论文在文献库中带 ⭐ 徽章，便于识别领域内与自己最相关的作者。
    共 ${auShown().length} 位作者（收录论文 ≥2 篇或已被关注）。</div>
    <div style="margin-bottom:12px"><input id="au-search" class="tag-input" style="max-width:260px;padding:7px 10px"
      placeholder="搜索作者姓氏…" value="${esc(authorFilter)}"></div>
    <div class="card" id="au-card" style="padding:0;overflow:auto">
      <table class="au-table"><thead><tr>
        <th style="width:90px"></th><th>作者</th><th style="width:80px">论文数</th><th>主题分布</th>
      </tr></thead><tbody id="au-rows">
        ${auRowsHtml(shown)}
      </tbody></table>
    </div>`;
  $("#au-search").oninput = e => {
    authorFilter = e.target.value;
    $("#au-rows").innerHTML = auRowsHtml(auShown());   // 只刷新行，不动输入框
    const cnt = auShown().length;
    const info = view().querySelector(".muted");
    if (info) info.textContent = info.textContent.replace(/共 \d+ 位作者/, `共 ${cnt} 位作者`);
  };
  $("#au-card").addEventListener("click", async e => {
    const btn = e.target.closest("[data-follow]");
    if (btn) {
      await post("/api/author", { name: btn.dataset.follow, follow: btn.classList.contains("ghost") });
      await refreshData();
      $("#au-rows").innerHTML = auRowsHtml(auShown());
      return;
    }
    const tr = e.target.closest("tr[data-au]");
    if (!tr) return;
    const det = view().querySelector("#au-d-" + CSS.escape(tr.dataset.au));
    if (!det) return;
    const open = det.parentElement.style.display !== "none";
    det.parentElement.style.display = open ? "none" : "";
    if (!open && !det.innerHTML) {
      const a = (state.data.authors || []).find(x => x.name === tr.dataset.au);
      det.innerHTML = (a ? a.files : []).map(f => {
        const p = findPaper(f);
        return p ? `<div class="au-paper">📄 <a href="#/paper/${encodeURIComponent(f)}">${esc(p.author_year)} — ${esc(p.keywords)}</a></div>` : "";
      }).join("") || '<span class="muted">（无）</span>';
    }
  });
}

/* ------------------------------------------------ 视图：时间线 · 引用网络（2026-08-27 issue 17:27，仿 Litmaps 简易版） */
const TL_COLORS = ["#3b82f6", "#f97316", "#10b981", "#8b5cf6", "#ef4444", "#0891b2",
  "#ca8a04", "#db2777", "#65a30d", "#7c3aed", "#0ea5e9", "#78716c"];

/* 时间线核心（issue 23:04 重构）：散点模式——x=发表年份，y=重要度（用户星级×2 + 库内被引数），
   无泳道、大幅面、同年/同级节点时空错开散布；可整库（全局）或单主题渲染。 */
function tlCitedBy() {
  const m = {};
  for (const e of (state.data.citation_edges || [])) m[e.dst] = (m[e.dst] || 0) + 1;
  for (const e of (state.data.citation_doi || [])) m[e.dst] = (m[e.dst] || 0) + 1;      // 2026-11-04：DOI 实测边（事实，全额权重）
  for (const e of (state.data.citation_suggest || [])) m[e.dst] = (m[e.dst] || 0) + 0.5;  // 建议边作弱信号
  return m;
}
function tlNodes(topicId) {
  const seen = new Map();   // file → node（博士论文交叉分类去重）
  for (const t of state.data.topics) {
    if (t.id.startsWith("_") || t.id === "课题组论文" || t.id === "课题组毕业论文" || t.id.startsWith("课程资料")) continue;  // 2026-09-08 issue 10:20/10:24：课题组论文（原"课题组毕业论文"）、课程资料（课件）与组内文档不入时间线/矩阵
    if (topicId && t.id !== topicId) continue;
    for (const p of t.papers) {
      if (p.is_sm || p.is_dup || !p.year) continue;
      if (!seen.has(p.file)) seen.set(p.file, { ...p, topic: t.id, topicName: t.name });
    }
  }
  const cited = tlCitedBy();
  return [...seen.values()].map(n => ({ ...n, imp: (n.rating || 0) * 2 + (cited[n.file] || 0) }));
}
function tlSvgHtml(topicId) {
  const topics = state.data.topics.filter(t => /^[01]\d_/.test(t.id));
  let nodes = tlNodes(topicId);
  const allYears = nodes.map(n => +n.year);
  const autoMin = Math.min(...allYears), autoMax = Math.max(...allYears);
  if (state.tlRange) {
    nodes = nodes.filter(n => +n.year >= state.tlRange.min && +n.year <= state.tlRange.max);
  }
  if (!nodes.length) return '<div class="empty-box">该年份范围内无可定位的论文（<button class="btn small" onclick="state.tlRange=null;router()">重置</button>）</div>';
  /* 2026-09-08 issue 11:04：竖排布局——纵轴=发表年份（向下），横轴=重要度；
     高度随年份跨度伸缩（每年 ~92px 行高），外层容器 overflow:auto 可长拖拽。 */
  const W = 1180, L = 64, R = 26, T = 64, B = 44;
  const span = Math.max(1, (state.tlRange ? state.tlRange.max : autoMax + 1) - (state.tlRange ? state.tlRange.min : autoMin - 1));
  const H = Math.max(420, T + B + span * 92);
  const y0 = (state.tlRange ? state.tlRange.min : autoMin - 1),
        y1 = (state.tlRange ? state.tlRange.max : autoMax + 1);
  const impMax = Math.max(4, ...nodes.map(n => n.imp));
  const xOf = imp => L + (W - L - R) * (imp / (impMax + 2));          // 横轴：重要度
  const yOf = yr => T + (H - T - B) * ((+yr - y0) / Math.max(1, y1 - y0));  // 纵轴：年份（向下）
  const color = tid => topicId ? "#3b82f6"
    : TL_COLORS[(topics.findIndex(t => t.id === tid) + 99) % TL_COLORS.length];
  // 同年同级错开：按 (year, imp档) 分桶做平面 jitter（竖排：水平为主）
  const buckets = {};
  nodes.forEach(n => {
    const k = n.year + "|" + Math.round(n.imp);
    (buckets[k] = buckets[k] || []).push(n);
  });
  Object.values(buckets).forEach(arr => {
    arr.forEach((n, i) => {
      const ang = i * 2.399963;   // 黄金角散布
      const rad = 7 + 8.5 * Math.sqrt(i + 0.3);
      n._dx = rad * Math.cos(ang) * 1.25; n._dy = rad * Math.sin(ang) * 0.35;
    });
  });
  const nodeFiles = new Set(nodes.map(n => n.file));
  const pos = new Map(nodes.map(n => [n.file, {
    x: Math.max(L + 6, Math.min(W - R, xOf(n.imp) + (n._dx || 0))),
    y: Math.max(T + 8, Math.min(H - B, yOf(n.year) + (n._dy || 0))),
  }]));
  const edgeSvg = ((state.data.citation_edges || []).concat(
      (state.data.citation_doi || []).map(e => ({ ...e, doi: true })),   // 2026-11-04：DOI 实测边（蓝实线）
      (state.data.citation_suggest || []).map(e => ({ ...e, sug: true }))))
    .filter(e => pos.has(e.src) && pos.has(e.dst))
    .map(e => {
      const a = pos.get(e.src), b = pos.get(e.dst);
      const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2 - Math.abs(a.y - b.y) * 0.22 - 22;
      const tt = `${(findPaper(e.src) || {}).author_year || ""} → ${(findPaper(e.dst) || {}).author_year || ""}${e.sug ? "（建议，未确认）" : e.doi ? "（DOI 实测引用）" : ""}`;
      return `<path class="tl-edge" data-src="${esc(e.src)}" data-dst="${esc(e.dst)}" d="M${a.x.toFixed(1)},${a.y.toFixed(1)} Q${mx.toFixed(1)},${my.toFixed(1)} ${b.x.toFixed(1)},${b.y.toFixed(1)}" fill="none"
        stroke="${e.sug ? "#cbd5e1" : e.doi ? "#0891b2" : "#64748b"}" stroke-width="${e.sug ? 1 : 1.6}"
        ${e.sug ? 'stroke-dasharray="5 4"' : `marker-end="url(#arrow${e.doi ? "-doi" : ""}")"`} opacity="${e.sug ? 0.7 : 0.85}"><title>${esc(tt)}</title></path>`;
    }).join("");
  const nodeSvg = nodes.map(n => {
    const pt = pos.get(n.file);
    const r = 5 + n.imp * 1.1;
    /* 2026-09-08 issue 14:48：所有节点都标注“作者 年份”（高重要度加粗放大） */
    const big = (n.rating >= 4 || n.imp >= 4);
    const label = `<text x="${(pt.x + r + 5).toFixed(1)}" y="${(pt.y + 3.5).toFixed(1)}" font-size="${big ? 11 : 10}" text-anchor="start" fill="${big ? "#1e293b" : "#475569"}" font-weight="${big ? 700 : 500}">${esc(n.author_year.slice(0, 18))}</text>`;
    const title = `${n.author_year} ${n.keywords}（${n.year}｜重要度 ${n.imp.toFixed(1)}${n.is_thesis ? "｜🎓博士论文" : ""}）`;
    return `<a href="#/paper/${encodeURIComponent(n.file)}" class="tl-node" data-file="${esc(n.file)}">
      ${n.is_thesis
        ? `<rect x="${(pt.x - r * 0.85).toFixed(1)}" y="${(pt.y - r * 0.85).toFixed(1)}" width="${(r * 1.7).toFixed(1)}" height="${(r * 1.7).toFixed(1)}" rx="2.5" fill="${color(n.topic)}" opacity="0.92"><title>${esc(title)}</title></rect>`
        : `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="${r.toFixed(1)}" fill="${color(n.topic)}" stroke="#fff" stroke-width="1.2"><title>${esc(title)}</title></circle>`}
      ${label}</a>`;
  }).join("");
  const axisSvg = Array.from({ length: y1 - y0 + 1 }, (_, i) => y0 + i).filter(y => y % 2 === 0).map(y =>
    `<line x1="${L}" y1="${yOf(y)}" x2="${W - R}" y2="${yOf(y)}" stroke="#eef2f7"></line>
     <text x="${L - 8}" y="${yOf(y) + 4}" font-size="11" text-anchor="end" fill="#94a3b8">${y}</text>`).join("")
    + Array.from({ length: 6 }, (_, i) => Math.round(impMax * i / 5)).map(v =>
    `<line x1="${xOf(v)}" y1="${T}" x2="${xOf(v)}" y2="${H - B}" stroke="#f1f5f9"></line>
     <text x="${xOf(v)}" y="${H - B + 18}" font-size="10.5" text-anchor="middle" fill="#94a3b8">${v}</text>`).join("");
  const legend = topicId ? "" : `<g font-size="10.5">${topics.slice(0, 12).map((t, i) =>
    `<rect x="${W - 330 + (i % 2) * 165}" y="${T + Math.floor(i / 2) * 16 - 8}" width="9" height="9" rx="2" fill="${color(t.id)}"></rect>
     <text x="${W - 330 + (i % 2) * 165 + 13}" y="${T + Math.floor(i / 2) * 16}" fill="#475569">${esc(t.name.slice(0, 11))}</text>`).join("")}</g>`;
  const nEdges = ((state.data.citation_edges || []).filter(e => nodeFiles.has(e.src) && nodeFiles.has(e.dst))).length;
  const nDoiEdges = ((state.data.citation_doi || []).filter(e => nodeFiles.has(e.src) && nodeFiles.has(e.dst))).length;
  const yrCtl = `<span class="tl-yrctl">
      年份 <input id="tl-ymin" type="number" step="1" value="${state.tlRange ? state.tlRange.min : autoMin}" style="width:66px">
      – <input id="tl-ymax" type="number" step="1" value="${state.tlRange ? state.tlRange.max : autoMax}" style="width:66px">
      <button class="btn small" data-tlyr="apply">应用</button>
      <button class="btn small ghost" data-tlyr="recent5">近5年</button>
      <button class="btn small ghost" data-tlyr="recent10">近10年</button>
      <button class="btn small ghost" data-tlyr="all">全部</button>
    </span>`;
  return `<div class="muted small" style="margin:6px 0 10px">⏱ 时间线视图（竖排）：纵轴 = 发表年份（向下，左缘刻度），横轴 = 重要度（星级×2 + 库内被引数，含建议边半权重）；每个节点右侧标注“作者 年份”（高重要度加粗）；圆点 = 期刊论文、方块 = 🎓 博士论文，节点大小 ∝ 重要度；${topicId ? "" : "颜色 = 主题（图例见顶部）；"}实线箭头 = 已确认引用、<span style="color:#0891b2;font-weight:600">蓝实线 = DOI 实测引用（全文参考文献精确匹配）</span>、灰虚线 = 建议边（悬停看说明，详情页确认）；**悬停节点 = 聚焦其引用邻域（2026-10-24 新增），其余淡出**；**画布随页面整体滚动（无内部滚动条），高度随年份跨度自动加长**。共 ${nodes.length}/${tlNodes(topicId).length} 篇 / ${nEdges} 条确认边 + ${nDoiEdges} 条 DOI 实测边。${yrCtl}</div>
    <div class="card" style="padding:8px;overflow-x:auto"><svg width="${W}" height="${H.toFixed(0)}" viewBox="0 0 ${W} ${H.toFixed(0)}"
      xmlns="http://www.w3.org/2000/svg" style="min-width:900px">
      <defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
        <path d="M 0 0 L 10 5 L 0 10 z" fill="#64748b"></path></marker>
      <marker id="arrow-doi" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto-start-reverse">
        <path d="M 0 0 L 10 5 L 0 10 z" fill="#0891b2"></path></marker></defs>
      ${axisSvg}${legend}${edgeSvg}${nodeSvg}
      <text x="${xOf(impMax * 0.5).toFixed(0)}" y="${T - 10}" font-size="10.5" fill="#94a3b8" text-anchor="middle">重要度 →</text>
    </svg></div>`;
}

/* 2026-10-24 P5c：时间线邻域聚焦——悬停节点高亮其引用邻域（1 跳），其余淡出 */
function bindTlHover() {
  const svg = view().querySelector("svg");
  if (!svg || svg.dataset.tlHover) return;
  svg.dataset.tlHover = "1";
  const reset = () => svg.classList.remove("tl-focus");
  const nodeEls = () => [...svg.querySelectorAll(".tl-node")];
  const edgeEls = () => [...svg.querySelectorAll(".tl-edge")];
  svg.addEventListener("mouseover", e => {
    const a = e.target.closest(".tl-node");
    if (!a) return;
    const fn = a.dataset.file;
    const nb = new Set([fn]);
    const inc = [];
    for (const ed of edgeEls()) {
      if (ed.dataset.src === fn || ed.dataset.dst === fn) {
        nb.add(ed.dataset.src);
        nb.add(ed.dataset.dst);
        inc.push(ed);
      }
    }
    svg.classList.add("tl-focus");
    for (const n of nodeEls()) n.classList.toggle("nb", nb.has(n.dataset.file));
    for (const ed of edgeEls()) ed.classList.toggle("hi", inc.includes(ed));
  });
  svg.addEventListener("mouseout", e => {
    if (e.target.closest(".tl-node")) reset();
  });
}

function bindTlYearCtl() {
  const apply = () => {
    const a = parseInt($("#tl-ymin").value, 10), b = parseInt($("#tl-ymax").value, 10);
    if (a && b && b >= a) state.tlRange = { min: a, max: b };
    else state.tlRange = null;
    router();   // 重渲染当前视图（library 或 timeline）
  };
  bindTlHover();
  view().querySelectorAll("[data-tlyr]").forEach(btn => btn.onclick = () => {
    const now = new Date().getFullYear();
    if (btn.dataset.tlyr === "apply") apply();
    else if (btn.dataset.tlyr === "recent5") { state.tlRange = { min: now - 5, max: now }; router(); }
    else if (btn.dataset.tlyr === "recent10") { state.tlRange = { min: now - 10, max: now }; router(); }
    else { state.tlRange = null; router(); }
  });
  view().querySelectorAll("#tl-ymin,#tl-ymax").forEach(inp => inp.onkeydown = e => {
    if (e.key === "Enter") apply();
  });
}
async function vTimeline() {   /* 全局模式入口（#/timeline 旧链接兼容）；主题内切换已并入文献库页 */
  setNav("library");
  view().innerHTML = `
    <h2 style="margin:14px 0 6px">时间线 · 引用网络（全库）</h2>
    <div class="muted" style="margin-bottom:6px">此视图已并入 <a href="#/library">文献库</a>（主题页内"卡片/时间线"切换）；当前为全库散点模式。</div>
    ${tlSvgHtml(null)}
    <details class="card" style="margin-top:14px">
      <summary style="cursor:pointer;font-weight:600">🔗 DOI 实测引用（${(state.data.citation_doi || []).length} 条，全文参考文献精确匹配，已画入图中）</summary>
      <div style="max-height:340px;overflow:auto">
      ${(state.data.citation_doi || []).map(e => {
        const s = f => { const q = findPaper(f); return q ? `${q.author_year} ${q.keywords}`.slice(0, 46) : f; };
        return `<div class="cite-row">
          <a href="#/paper/${encodeURIComponent(e.src)}">${esc(s(e.src))}</a> →
          <a href="#/paper/${encodeURIComponent(e.dst)}">${esc(s(e.dst))}</a>
          <button class="btn small ghost" data-cite='{"src":"${esc(e.src)}","dst":"${esc(e.dst)}","ignore":true}'>忽略</button>
        </div>`; }).join("") || '<span class="muted">无 DOI 实测边（题录 DOI 或全文缓存未覆盖）</span>'}
      </div>
    </details>
    <details class="card" style="margin-top:14px">
      <summary style="cursor:pointer;font-weight:600">💡 引用关系建议（点击确认后画入图中）</summary>
      <div style="max-height:340px;overflow:auto">
      ${(state.data.citation_suggest || []).slice(0, 60).map(e => {
        const s = f => { const q = findPaper(f); return q ? `${q.author_year} ${q.keywords}`.slice(0, 46) : f; };
        return `<div class="cite-row">
          <a href="#/paper/${encodeURIComponent(e.src)}">${esc(s(e.src))}</a> →
          <a href="#/paper/${encodeURIComponent(e.dst)}">${esc(s(e.dst))}</a>
          <button class="btn small primary" data-cite='{"src":"${esc(e.src)}","dst":"${esc(e.dst)}","on":true}'>确认</button>
          <button class="btn small ghost" data-cite='{"src":"${esc(e.src)}","dst":"${esc(e.dst)}","ignore":true}'>忽略</button>
        </div>`; }).join("") || '<span class="muted">无建议边</span>'}
      </div>
    </details>`;
  view().querySelectorAll("[data-cite]").forEach(btn => btn.onclick = async () => {
    await post("/api/cite", JSON.parse(btn.dataset.cite));
    await refreshData(); vTimeline();
  });
  bindTlYearCtl();
}

/* ------------------------------------------------ 视图：知识库（2026-08-27 issue 17:00） */
async function vKnowledge(arg) {
  setNav("knowledge");
  const kd = await (await fetch("/api/knowledge")).json();
  if (arg) {
    const d = await (await fetch("/api/md?path=" + encodeURIComponent(arg))).json();
    const dir = arg.replace(/[^/\\]+$/, "");
    const html = (mdToHtml(d.text || "") || '<div class="muted">（空文档）</div>')
      .replace(/src="(?!https?:|\/)([^"]+)"/g, (m, rel) => `src="/file/${encodeURIComponent(dir + rel)}"`);
    view().innerHTML = `
      <a class="back-link" href="#/knowledge">← 返回知识库</a>
      <div class="card"><div class="section-title">📚 ${esc(arg.split(/[\\/]/).pop())}</div>
      <div class="muted small" style="margin-bottom:8px">${esc(arg)}</div>
      <div class="md-content">${html}</div></div>`;
    typesetMath(view());
    return;
  }
  view().innerHTML = `
    <h2 style="margin:14px 0 6px">知识库</h2>
    <div class="muted" style="margin-bottom:12px">个人提炼文档（如 VISAR 原理笔记、代码文档）——来自库外目录，只读展示；Markdown 与图片直接渲染。</div>
    ${kd.dirs.map(g => `
      <div class="card" style="margin-bottom:14px">
        <div class="section-title">📁 ${esc(g.dir)}</div>
        ${g.files.map(f => `
          <div class="kd-row">
            ${f.name.toLowerCase().endsWith(".md")
              ? `<a href="#/knowledge/${encodeURIComponent(f.path)}">📄 ${esc(f.rel)}</a>`
              : `<a href="/file/${encodeURIComponent(f.path)}" target="_blank">🖼 ${esc(f.rel)}</a>`}
            <span class="muted small">${esc(f.mtime || "")}</span>
          </div>`).join("") || '<span class="muted">（目录为空）</span>'}
      </div>`).join("")}
    <div class="card" style="padding:12px 16px">
      <div class="section-title" style="font-size:1rem">添加 / 移除知识库目录</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <input id="kd-path" class="tag-input" style="flex:1;min-width:280px;padding:7px 10px" placeholder="例如 D:\\My_app\\另一个项目\\docs">
        <button class="btn primary small" id="kd-add">添加</button>
        <button class="btn ghost small" id="kd-del">移除该目录</button>
      </div>
      <div class="muted small" id="kd-hint"></div>
    </div>`;
  $("#kd-add").onclick = async () => {
    const p = $("#kd-path").value.trim();
    if (!p) return;
    try { await post("/api/kdir", { path: p }); vKnowledge(); }
    catch (e) { $("#kd-hint").textContent = "添加失败：请确认目录存在"; }
  };
  $("#kd-del").onclick = async () => {
    const p = $("#kd-path").value.trim();
    if (!p) return;
    await post("/api/kdir", { path: p, remove: true }); vKnowledge();
  };
}

/* ------------------------------------------------ 视图：探索笔记（2026-09-29 设计定稿）
   一个研究主题一个 md（库根 探索笔记/），文件按时间正序追加、页面默认最新在上；
   条目头 ## YYYY-MM-DD HH:MM · 标题 〔AI〕；图片按址索引（绝对路径走 /jimg/ 代理）。 */
const jrState = { order: "desc", file: "", baseMtime: null, conflict: null,
                  dirty: false, saveTimer: null };   // desc=最新在上；file=当前主题（截图落盘目标）

/* 与 journal.py ENTRY_RE 同约定的条目切分（保持两端解析一致） */
function jParse(text) {
  const RE = /^## (\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}))?\s*·\s*(.*)$/;
  let title = "", desc = "", cur = null;
  const entries = [];
  for (const line of String(text).split(/\r?\n/)) {
    const m = line.match(RE);
    if (m) {
      if (cur) entries.push(cur);
      const head = (m[3] || "").trim();
      cur = { date: m[1], time: m[2] || "", title: head.replace("〔AI〕", "").trim(),
              ai: head.includes("〔AI〕"), body: [] };
      continue;
    }
    if (cur) cur.body.push(line);
    else if (!title && line.startsWith("# ")) title = line.slice(2).trim();
    else if (title && line.startsWith("> ")) desc += line.slice(2).trim() + " ";
  }
  if (cur) entries.push(cur);
  entries.forEach(e => { e.body = e.body.join("\n").trim(); });
  return { title, desc: desc.trim(), entries };
}

/* 条目内图片地址重写：绝对路径（任意盘符）→ /jimg/ 代理；相对路径 → 探索笔记/ 下走 /file/ */
function jImgUrl(p) {
  p = p.trim().replace(/\\/g, "/");
  if (/^[A-Za-z]:\//.test(p)) return "/jimg/?path=" + encodeURIComponent(p);
  return "/file/" + encodeURIComponent("探索笔记/" + p);
}
function jRewriteImgs(md) {
  return String(md).replace(/(!\[[^\]]*\]\()([^)]+)(\))/g, (m, a, p, b) =>
    /^(https?:|data:|#)/.test(p.trim()) ? m : a + jImgUrl(p) + b);
}

/* 文件内容 ↔ 编辑画布 的图片路径互转（Vditor 画布内图片须走代理 URL 才能显示；存盘时还原） */
function jToEdit(md) {
  return String(md).replace(/(!\[[^\]]*\]\()([^)]+)(\))/g, (m, a, p, b) => {
    p = p.trim();
    if (/^(https?:|data:|\/)/.test(p)) return m;   // 已是 URL 形式
    return a + jImgUrl(p) + b;
  });
}
function jFromEdit(md) {
  return String(md).replace(/(!\[[^\]]*\]\()([^)]+)(\))/g, (m, a, p, b) => {
    p = p.trim();
    if (p.includes("/jimg/?path=")) {
      const abs = decodeURIComponent(p.split("/jimg/?path=")[1].split("&")[0]);
      return a + abs + b;                           // 还原绝对路径
    }
    if (p.startsWith("/file/")) {
      const dec = decodeURIComponent(p.slice("/file/".length));
      return a + (dec.startsWith("探索笔记/") ? dec.slice("探索笔记/".length) : dec) + b;  // 还原相对路径
    }
    return m;
  });
}

/* Vditor 懒加载：首次点「编辑」才注入（index.min.js ~800KB，不拖慢常规浏览） */
let _vdLoading = null;
function loadVditor(cb) {
  if (window.Vditor) return cb();
  if (_vdLoading) return _vdLoading.then(cb);
  _vdLoading = new Promise(res => {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = "/static/vditor/index.css";
    document.head.appendChild(css);
    const s = document.createElement("script");
    s.src = "/static/vditor/index.min.js";
    s.onload = res;
    document.head.appendChild(s);
  });
  return _vdLoading.then(cb);
}

/* 图片加载失败 → 占位框（显示原路径 + 复制按钮），不裂图不报错 */
function jPlaceholder(img) {
  const src = img.getAttribute("src") || "";
  const raw = src.includes("/jimg/") ? decodeURIComponent(src.split("path=")[1] || "")
                                     : decodeURIComponent(src.replace(/^\/file\//, ""));
  const div = document.createElement("div");
  div.className = "jimg-miss";
  const txt = document.createElement("span");
  txt.className = "jimg-path";
  txt.textContent = "🖼 图片未能加载：" + raw + "（文件被移走或异机打开）";
  const btn = document.createElement("button");
  btn.className = "btn ghost small";
  btn.textContent = "复制路径";
  btn.onclick = () => copyText(raw);
  div.append(txt, btn);
  img.replaceWith(div);
}

/* @文献关联（第二批）：@<库内 pdf 文件名> → 可点 chip 跳文献工作台；未命中显示灰色待补。
   文件名可含空格/中文，惰性匹配到最近的 .pdf；建议从文献卡片标题复制全名。 */
function jMentions(md) {
  return String(md).replace(/@([^\s@][^\n@]*?\.pdf)\b/gi, (m, name) => {
    const p = state.data ? findPaper(name.trim()) : null;
    return p
      ? `<a class="jr-cite" href="#/paper/${encodeURIComponent(p.file)}" title="打开文献工作台">📄 ${esc(p.author_year)} — ${esc(p.keywords)}</a>`
      : `<span class="jr-cite miss" title="库内未找到同名 PDF，请核对文件名">${esc(name.trim())}</span>`;
  });
}

/* 在 textarea 光标处插入文本并触发 input（让自动保存/预览联动） */
function jrInsertAtCursor(ta, text) {
  const s = ta.selectionStart ?? ta.value.length, e = ta.selectionEnd ?? s;
  ta.value = ta.value.slice(0, s) + text + "\n" + ta.value.slice(e);
  ta.selectionStart = ta.selectionEnd = s + text.length + 1;
  ta.dispatchEvent(new Event("input", { bubbles: true }));
  ta.focus();
}

/* 编辑器/记一条粘贴（第二批）：① 剪贴板是图片（截图）→ 落盘 附件/<主题>/ 并插入相对路径引用；
   ② 文本是本地图片绝对路径（可带引号，如「复制文件地址」产物）→ 自动转 ![]() 引用（按址索引不拷贝） */
function jrBindPaste(ta) {
  ta.addEventListener("paste", async e => {
    const items = [...((e.clipboardData && e.clipboardData.items) || [])];
    const shot = items.find(i => i.type && i.type.startsWith("image/"));
    if (shot) {
      e.preventDefault();
      const blob = shot.getAsFile();
      if (!blob) return;
      const dataUrl = await new Promise(res => {
        const r = new FileReader();
        r.onload = () => res(r.result);
        r.readAsDataURL(blob);
      });
      const r = await post("/api/journal/paste-image", { name: jrState.file, dataURL: dataUrl });
      if (r.ok && r.path) jrInsertAtCursor(ta, `![截图](${r.path})`);
      else alert("截图保存失败：" + (r.error || "未知错误"));
      return;
    }
    const text = (e.clipboardData && e.clipboardData.getData("text/plain")) || "";
    const m = text.trim().match(/^"?(.+?\.(?:png|jpe?g|gif|webp|bmp|svg))"?$/i);
    if (m && /^[A-Za-z]:[\\/]/.test(m[1])) {
      e.preventDefault();
      jrInsertAtCursor(ta, `![粘贴图片](${m[1].replace(/\\/g, "/")})`);
    }
  });
}

async function vJournal(arg) {
  setNav("journal");
  jrState.editing = false;
  /* 切主题/离开编辑态时回收 Vditor 实例（避免内容监听残留） */
  if (window.__vd) { try { window.__vd.destroy(); } catch (_) { } window.__vd = null; }
  /* 接口不可用时明确报错（旧服务进程 + 新页面 = 此前静默无反应，2026-09-29 修复） */
  const jget = async url => {
    const r = await fetch(url);
    let d = null;
    try { d = await r.json(); } catch (_) { /* 非 JSON（如旧进程 404 纯文本） */ }
    if (!r.ok || d === null || d.error)
      throw new Error("探索笔记接口不可用（" + (url.split("?")[0]) + " HTTP " + r.status +
        (d && d.error ? "：" + d.error : "") + "）——后端服务可能是更新前启动的旧进程");
    return d;
  };
  const topics = await jget("/api/journal");
  if (!topics.length) {
    view().innerHTML = `
      <h1 class="page-title">探索笔记</h1>
      <div class="page-sub">按研究主题沉淀与 AI 对话的探索过程：一个主题一个 md 文件（库根 探索笔记/），
        AI 直接追加条目（带 〔AI〕 角标），图片按绝对路径索引不搬家。</div>
      <div class="empty-box">探索笔记/ 下还没有主题文件——点左侧「＋ 新建主题」，或让 AI 会话直接创建
       （POST /api/journal/append 或按 探索笔记_设计文档.md §4 约定写文件）。</div>`;
    return;
  }
  const active = (arg && topics.find(t => t.file === arg)) || topics[0];
  const doc = await jget("/api/journal/file?name=" + encodeURIComponent(active.file));
  const parsed = jParse(doc.text || "");
  jrState.file = active.file;
  jrState.baseMtime = doc.mtime || null;

  view().innerHTML = `
    <h1 class="page-title">探索笔记</h1>
    <div class="page-sub">AI 对话探索的沉淀：条目按时间线 newest-first，〔AI〕=会话写入；图片按址索引；@文献名.pdf 关联库内文献</div>
    <div class="lib-layout">
      <div class="topic-list jr-list">
        <div class="jr-search">
          <input id="jr-q" class="tag-input" placeholder="跨主题全文搜索…（回车）">
        </div>
        ${topics.map(t => `
          <a href="#/journal/${encodeURIComponent(t.file)}" class="${t.file === active.file ? "active" : ""}">
            <span>${esc(t.title)}</span>
            <span class="cnt">${t.n_entries} 条${t.last_date ? " · " + t.last_date.slice(5) : ""}</span>
          </a>`).join("")}
        <button class="btn small ghost" id="jr-new" style="margin:10px">＋ 新建主题</button>
      </div>
      <div id="jr-main">…</div>
    </div>`;

  const main = $("#jr-main");
  /* 图片加载失败：捕获阶段接管（error 不冒泡），换占位框 */
  main.addEventListener("error", e => {
    if (e.target.tagName === "IMG") jPlaceholder(e.target);
  }, true);

  /* ---- 视图态：时间线卡片 + 工具条（记一条/编辑/改名/删除/排序） ---- */
  const renderTopic = () => {
    const ents = [...parsed.entries];
    if (jrState.order === "desc") ents.reverse();
    main.innerHTML = `
      <div class="jr-head">
        <div>
          <div class="jr-title">${esc(parsed.title || active.title)}</div>
          ${parsed.desc ? `<div class="muted small" style="margin-top:2px">${esc(parsed.desc)}</div>` : ""}
        </div>
        <div class="jr-head-ctl">
          <span class="muted small">${parsed.entries.length} 条 · 更新于 ${esc(active.mtime)}</span>
          <button class="btn primary small" id="jr-add" title="给当前主题追加一条（无 AI 角标）">＋ 记一条</button>
          <button class="btn small" id="jr-edit" title="Typora 式编辑整篇（即时渲染，自动保存）">✎ 编辑</button>
          <button class="btn small ghost" id="jr-order" title="切换时间线方向">${jrState.order === "desc" ? "↓ 最新在上" : "↑ 最早在上"}</button>
          <button class="btn small ghost" id="jr-rename" title="改主题显示名（不动文件名）">✏</button>
          <button class="btn small ghost" id="jr-del" title="移入 探索笔记/回收站/<今日>/，可找回">🗑</button>
        </div>
      </div>
      ${ents.length ? ents.map(e => `
        <div class="card jr-entry ${e.ai ? "jr-e-ai" : "jr-e-human"}">
          <div class="jr-ehead">
            <span class="jr-date">${esc(e.date)}${e.time ? " " + esc(e.time) : ""}</span>
            <span class="jr-etitle">${esc(e.title)}</span>
            ${e.ai ? '<span class="jr-ai" title="AI 会话写入">AI</span>' : '<span class="jr-me" title="人工写入">人工</span>'}
          </div>
          <div class="md-content">${mdToHtml(jRewriteImgs(jMentions(e.body)))}</div>
        </div>`).join("") : '<div class="empty-box">该主题尚无条目——点上方「＋ 记一条」或让 AI 会话追加</div>'}`;
    $("#jr-order").onclick = () => {
      jrState.order = jrState.order === "desc" ? "asc" : "desc";
      vJournal(active.file);
    };
    $("#jr-add").onclick = openQuickAdd;
    $("#jr-edit").onclick = renderEditor;
    $("#jr-rename").onclick = async () => {
      const cur = parsed.title || active.title;
      const t = prompt("新主题显示名（只改标题，不动文件名与附件目录）：", cur);
      if (t === null || !t.trim() || t.trim() === cur) return;
      const r = await post("/api/journal/rename", { name: active.file, title: t.trim() });
      if (!r.ok) { alert("改名失败：" + (r.error || "")); return; }
      vJournal(active.file);
    };
    $("#jr-del").onclick = async () => {
      if (!confirm(`确定删除主题「${parsed.title || active.title}」？\n文件与附件将移入 探索笔记/回收站/<今日>/，可在文件夹中手动找回。`)) return;
      const r = await post("/api/journal/delete", { name: active.file });
      if (!r.ok) { alert("删除失败：" + (r.error || "")); return; }
      location.hash = "#/journal";
      if (location.hash === "#/journal" && arg) vJournal();   /* 删的是当前主题且 hash 恰已相同时手动刷新 */
    };
    /* 本地服务图片即取即显（曾用 loading=lazy，嵌入 webview 下懒加载调度不触发，弃用） */
  };

  /* ---- 编辑态（2026-09-29 晚改版）：Typora 式即时渲染（Vditor IR）——整篇文档常驻渲染态，
     点击任意处直接编辑；取代原"左源码右预览"分屏（用户反馈视图不清晰、编辑不直观） ---- */
  const renderEditor = () => {
    jrState.editing = true;
    main.innerHTML = `
      <div class="jr-editbar">
        <button class="btn primary small" id="jr-done">✓ 完成编辑</button>
        <span class="muted small" id="jr-estatus">编辑器加载中…</span>
        <span class="muted small jr-editbar-tip">点哪编哪 · 即时渲染 · Ctrl+V 截图自动入附件夹 · 存盘仍是纯 md</span>
      </div>
      <div id="jr-conflict"></div>
      <div id="jr-vditor"></div>`;
    const estatus = $("#jr-estatus");
    jrState.dirty = false;
    jrState.conflict = null;
    let saveTimer = null;
    const doSave = async (force = false) => {
      if (jrState.conflict && !force) return;
      if (!window.__vd) return;
      const text = jFromEdit(window.__vd.getValue());
      estatus.textContent = "保存中…";
      const r = await post("/api/journal/save", {
        name: active.file, text,
        base_mtime: jrState.baseMtime, force,
      });
      if (r.ok) {
        jrState.baseMtime = r.mtime;
        jrState.dirty = false;
        const cb = $("#jr-conflict");
        if (cb) cb.innerHTML = "";   // 冲突解决（覆盖保存）后清掉横幅
        estatus.textContent = "已自动保存 " + new Date().toLocaleTimeString("zh-CN", { hour12: false });
      } else if (r.conflict) {
        jrState.conflict = r;
        const when = new Date(r.mtime * 1000).toLocaleString("zh-CN", { hour12: false });
        $("#jr-conflict").innerHTML = `
          <div class="jr-conflict">⚠ 文件在编辑期间被外部修改（${esc(when)}，可能是 AI 追加或其它窗口保存）
            <button class="btn small" id="jr-c-load" title="以磁盘上的新版本替换编辑器内容">⟳ 加载新版（放弃我的修改）</button>
            <button class="btn small ghost" id="jr-c-force" title="用编辑器当前内容覆盖磁盘文件">✓ 覆盖保存（以编辑器为准）</button>
          </div>`;
        $("#jr-c-load").onclick = () => {
          jrState.baseMtime = r.mtime;
          jrState.conflict = null;
          $("#jr-conflict").innerHTML = "";
          if (window.__vd) {
            window.__vd.setValue(jToEdit(r.text));   // setValue 会触发 input → 抑制随之而来的自动保存
            clearTimeout(saveTimer);
            jrState.dirty = false;
          }
          estatus.textContent = "已加载磁盘新版本";
        };
        $("#jr-c-force").onclick = () => {
          jrState.conflict = null;
          doSave(true);
        };
        estatus.textContent = "版本冲突待处理";
      } else {
        estatus.textContent = "保存失败：" + (r.error || "未知错误");
      }
    };
    loadVditor(() => {
      try {
        window.__vd = new Vditor("jr-vditor", {
          mode: "ir",                       // 即时渲染（Typora 式）
          cdn: "/static/vditor",            // 资源全部本地化（离线可用）
          lang: "zh_CN",
          cache: { enable: false },
          value: jToEdit(doc.text || ""),
          height: Math.max(520, window.innerHeight - 250),
          placeholder: "记录探索过程…（Markdown 即时渲染，$公式$ 支持）",
          toolbar: ["headings", "bold", "italic", "strike", "|", "list", "ordered-list", "check",
                    "quote", "code", "link", "table", "|", "undo", "redo", "fullscreen"],
          preview: { math: { engine: "KaTeX", inlineMath: [["$", "$"], ["\\(", "\\)"]] } },
          counter: { enable: true },
          input: () => {
            jrState.dirty = true;
            estatus.textContent = "未保存更改…";
            clearTimeout(saveTimer);
            saveTimer = setTimeout(() => doSave(), 1000);
          },
          upload: {
            handler: async files => {        // Ctrl+V 截图 → 落盘 附件/<主题>/ 并插入相对路径引用
              const f = files && files[0];
              if (!f || !f.type || !f.type.startsWith("image/")) return "";
              const dataUrl = await new Promise(res => {
                const r = new FileReader();
                r.onload = () => res(r.result);
                r.readAsDataURL(f);
              });
              const r = await post("/api/journal/paste-image", { name: jrState.file, dataURL: dataUrl });
              if (r.ok && r.path) return `![截图](${r.path})`;
              alert("截图保存失败：" + (r.error || "未知错误"));
              return "";
            },
          },
        });
      } catch (e) {
        estatus.textContent = "编辑器加载失败：" + e + "（可改用编辑器外部工具改文件）";
        return;
      }
      estatus.textContent = "自动保存已开启：停止输入约 1 秒后写回文件";
      /* 粘贴本地图片路径文本（vditor 自身只插纯文本）→ 捕获阶段截下转 ![]() 引用。
         挂在持久的 #jr-main 上：Vditor 构造是异步渲染，紧跟其后查 .vditor 必为 null */
      main.addEventListener("paste", e => {
        const items = [...((e.clipboardData && e.clipboardData.items) || [])];
        if (items.some(i => i.type && i.type.startsWith("image/"))) return;   // 截图走 vditor upload
        const text = (e.clipboardData && e.clipboardData.getData("text/plain")) || "";
        const m = text.trim().match(/^"?(.+?\.(?:png|jpe?g|gif|webp|bmp|svg))"?$/i);
        if (m && /^[A-Za-z]:[\\/]/.test(m[1]) && window.__vd) {
          e.preventDefault();
          e.stopPropagation();
          window.__vd.insertValue(`![粘贴图片](${m[1].replace(/\\/g, "/")})\n`);
        }
      }, true);
    });
    jrState.flushSave = () => {
      clearTimeout(saveTimer);
      if (jrState.dirty && !jrState.conflict) return doSave();
    };
    $("#jr-done").onclick = async () => {
      clearTimeout(saveTimer);
      if (jrState.conflict) { alert("有版本冲突待处理：请先选「加载新版」或「覆盖保存」。"); return; }
      if (jrState.dirty) await doSave();
      try { window.__vd && window.__vd.destroy(); } catch (_) { }
      window.__vd = null;
      vJournal(active.file);
    };
  };

  /* ---- 记一条：弹窗快速追加（人工来源，无 AI 角标） ---- */
  function openQuickAdd() {
    const mask = document.createElement("div");
    mask.className = "modal-mask";
    mask.style.display = "";
    mask.innerHTML = `
      <div class="modal">
        <div class="section-title">＋ 记一条 · ${esc(parsed.title || active.title)}</div>
        <input id="jr-qa-title" class="tag-input" style="width:100%;margin-bottom:8px" placeholder="条目标题（一句话概括本次探索/结论）">
        <textarea id="jr-qa-body" class="note-editor" style="height:170px" placeholder="正文（Markdown，$公式$ 支持）…&#10;粘贴图片路径或 Ctrl+V 截图自动成图；@文献名.pdf 关联库内文献；Ctrl+Enter 保存"></textarea>
        <div style="margin-top:10px;text-align:right">
          <button class="btn small" id="jr-qa-cancel">取消</button>
          <button class="btn primary small" id="jr-qa-save">保存</button>
        </div>
      </div>`;
    document.body.appendChild(mask);
    const ta = mask.querySelector("#jr-qa-body");
    jrBindPaste(ta);
    const close = () => mask.remove();
    mask.onclick = e => { if (e.target === mask) close(); };
    mask.querySelector("#jr-qa-cancel").onclick = close;
    const save = async () => {
      const title = mask.querySelector("#jr-qa-title").value.trim();
      const body = ta.value.trim();
      if (!title || !body) { alert("标题和正文都要填"); return; }
      const r = await post("/api/journal/append", { file: active.file, title, body, source: "human" });
      if (!r.ok) { alert("保存失败：" + (r.error || "")); return; }
      close();
      vJournal(active.file);
    };
    mask.querySelector("#jr-qa-save").onclick = save;
    ta.onkeydown = e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); } };
    mask.querySelector("#jr-qa-title").focus();
  }

  renderTopic();

  $("#jr-new").onclick = async () => {
    const name = prompt("新主题名（研究主题，如「LiH 冲击压缩分析」）：");
    if (!name || !name.trim()) return;
    await post("/api/journal/create", { topic: name.trim() });
    location.hash = "#/journal/" + encodeURIComponent(jrSafeFile(name.trim()));
  };

  /* 跨主题全文搜索：结果替换主区，点击跳回主题 */
  const qInput = $("#jr-q");
  qInput.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); jrSearch(qInput.value.trim()); } };
  async function jrSearch(q) {
    /* 编辑态下搜索：先把未保存改动落盘再切换，避免丢失 */
    if (jrState.editing && jrState.flushSave) jrState.flushSave();
    jrState.editing = false;
    if (!q) { renderTopic(); return; }
    const d = await (await fetch("/api/journal/search?q=" + encodeURIComponent(q))).json();
    const res = d.results || [];
    const hl = s => {
      let out = esc(s);
      for (const t of q.trim().split(/\s+/).filter(Boolean))
        out = out.replace(new RegExp(t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi"), m => "<mark>" + m + "</mark>");
      return out;
    };
    main.innerHTML = `
      <div class="jr-head">
        <div class="jr-title">🔍「${esc(q)}」命中 ${res.length} 条</div>
        <div class="jr-head-ctl"><button class="btn small ghost" id="jr-back">← 返回主题</button></div>
      </div>
      ${res.length ? `<div class="grid" style="gap:10px">${res.map(r => `
        <div class="card jr-hit" data-jrfile="${esc(r.file)}" data-jrkey="${esc(r.date + "|" + r.time + "|" + r.title)}">
          <div class="jr-ehead">
            <span class="jr-date">${esc(r.date)}${r.time ? " " + esc(r.time) : ""}</span>
            <span class="jr-etitle">${esc(r.title)}</span>
            ${r.ai ? '<span class="jr-ai">AI</span>' : ""}
            <span class="jr-topic-tag">${esc(r.topic)}</span>
          </div>
          <div class="jr-hit-snip">${hl(r.snippet)}</div>
        </div>`).join("")}</div>`
        : `<div class="empty-box">没有匹配「${esc(q)}」的条目</div>`}`;
    $("#jr-back").onclick = renderTopic;
    main.querySelectorAll(".jr-hit").forEach(el => el.onclick = () => {
      jrState.scrollKey = el.dataset.jrkey;
      const target = "#/journal/" + encodeURIComponent(el.dataset.jrfile);
      if (location.hash === target) router();   /* 同主题内跳转：hash 不变不触发 hashchange，手动重渲染 */
      else location.hash = target;              /* 异主题：hashchange → router */
    });
  }

  /* 搜索结果点击后：定位并闪烁对应条目 */
  if (jrState.scrollKey) {
    const ents = [...parsed.entries];
    if (jrState.order === "desc") ents.reverse();
    const key = jrState.scrollKey;
    jrState.scrollKey = null;
    const idx = ents.findIndex(e => e.date + "|" + e.time + "|" + e.title === key);
    if (idx >= 0) {
      const card = main.querySelectorAll(".jr-entry")[idx];
      if (card) {
        card.classList.add("jr-flash");
        card.scrollIntoView({ behavior: "smooth", block: "center" });
        setTimeout(() => card.classList.remove("jr-flash"), 2200);
      }
    }
  }
}

/* 主题名 → md 文件名（与 journal.py _safe_stem 同规则） */
function jrSafeFile(topic) {
  return topic.replace(/[\\/:*?"<>|]/g, "_").trim() + ".md";
}

/* ------------------------------------------------ 视图：博士论文 / 其他文档 */
function vPhd() {
  setNav("phd");
  const phd = state.data.phd;
  const main = phd.files.filter(f => !f.is_dup);
  const dups = phd.files.filter(f => f.is_dup);
  const groups = [];
  for (const f of main) {
    const g = groups.find(x => x.name === f.folder);
    if (g) g.files.push(f); else groups.push({ name: f.folder, files: [f] });
  }
  view().innerHTML = `
    <h1 class="page-title">PHD_thesis 博士论文合集</h1>
    <div class="card" style="padding:10px 16px;margin-bottom:12px;border-left:4px solid #3b82f6">
      📌 2026-08-27 起，博士论文已<b>按主题并入文献库各主题视图</b>（带 🎓 标记，交叉分类），
      本页保留作全集入口与旧链接兼容——请到 <a href="#/library">文献库</a> 或 <a href="#/timeline">时间线</a> 中浏览。
    </div>
    <div class="page-sub">${main.length} 篇正本（8 个主题子文件夹，共 ${fmtSize(phd.files.reduce((a, f) => a + f.size, 0))}）· 点击用 WPS 打开</div>
    ${phd.overview ? `<a class="btn" href="#/doc/${encodeURIComponent(phd.overview)}">查看 论文文献总览.md（逐篇介绍）</a><div style="height:12px"></div>` : ""}
    ${groups.map(g => `
      <div class="card" style="margin-bottom:14px">
        <div class="section-title">${esc(g.name || "（根目录）")} · ${g.files.length} 篇</div>
        ${g.files.map(f => `
          <div class="phd-item">
            <a href="#" data-pdf="${esc(f.path)}">${esc(f.file)}</a>
            <span class="d-meta">${fmtSize(f.size)} · ${esc(f.mtime)}</span>
          </div>`).join("")}
      </div>`).join("")}
    ${dups.length ? `<details class="card"><summary style="cursor:pointer;color:var(--muted)">重复副本（${dups.length}，与正本同内容，可删）</summary>
      ${dups.map(f => `<div class="phd-item"><a href="#" data-pdf="${esc(f.path)}">${esc(f.file)}</a><span class="d-meta">${fmtSize(f.size)}</span></div>`).join("")}
    </details>` : ""}`;
}

function vDocs() {
  setNav("docs");
  const d = state.data;
  /* 2026-10-24：学习资料文件夹（根目录归集件）——后端 /api/study 提供清单 */
  const studyCard = state.study ? renderStudyFiles(state.study) : '<div class="muted small">学习资料清单加载中…</div>';
  view().innerHTML = `
    <h1 class="page-title">其他文档</h1>
    <div class="page-sub">库根目录的索引、综述与总览笔记（Markdown 阅读器打开）</div>
    <div class="card" style="margin-bottom:16px">
      <div class="section-title">📚 学习资料（2026-10-24 根目录归集：年报/阅读副本/调研报告/书籍，详见内容简介与总索引例外表）</div>
      <div id="study-files">${studyCard}</div>
    </div>
    <div class="card">
      ${d.root_docs.map(f => `
        <div class="doc-item">
          <span class="d-name"><a href="#/doc/${encodeURIComponent(f.path)}" style="color:var(--primary);text-decoration:none">${esc(f.file)}</a></span>
          <span class="d-meta">${fmtSize(f.size)} · ${esc(f.mtime)}</span>
        </div>`).join("")}
    </div>`;
  if (!state.study) {
    fetch("/api/study").then(r => r.json()).then(j => {
      state.study = j;
      const box = document.getElementById("study-files");
      if (box) box.innerHTML = renderStudyFiles(j);
    }).catch(() => {
      const box = document.getElementById("study-files");
      if (box) box.innerHTML = '<div class="muted small">学习资料清单加载失败（/api/study）——刷新重试</div>';
    });
  }
}

function renderStudyFiles(j) {
  const groups = j.groups || [];
  if (!groups.length) return '<div class="muted small">（空）</div>';
  return groups.map(g => `
    <div style="margin:10px 0 4px;font-weight:600;font-size:.88rem">📁 ${esc(g.name)}</div>
    ${g.files.map(f => `
      <div class="doc-item">
        <span class="d-name"><a href="${fileUrl(f.path)}" target="_blank" style="color:var(--primary);text-decoration:none">${esc(f.file)}</a></span>
        <span class="d-meta">${fmtSize(f.size)} · ${esc(f.mtime)}</span>
      </div>`).join("")}`).join("") +
    `<div class="muted small" style="margin-top:8px">共 ${groups.reduce((a, g) => a + g.files.length, 0)} 件；位于 研究文献库\\学习资料\\（文件管理器可直接打开；论文阅读副本为库内正本的重复件，不入文献库）</div>`;
}

/* ------------------------------------------------ 速记浮层 */
function mountQuickNote() {
  const fab = document.createElement("button");
  fab.className = "fab"; fab.id = "fab"; fab.title = "速记"; fab.textContent = "✎";
  const modal = document.createElement("div");
  modal.className = "modal-mask"; modal.id = "qn-modal"; modal.style.display = "none";
  modal.innerHTML = `
    <div class="modal">
      <div class="section-title">速记（自动带时间戳）</div>
      <div class="qn-kind">
        <label><input type="radio" name="qn-kind" value="note" checked> 普通速记</label>
        <label><input type="radio" name="qn-kind" value="search"> 检索需求（驱动每日文献检索）</label>
        <label><input type="radio" name="qn-kind" value="question"> 问题（问题面板，每日任务基于文献作答）</label>
        <label><input type="radio" name="qn-kind" value="issue"> 问题反馈（页面 bug/建议，下次运行修复）</label>
      </div>
      <textarea id="qn-text" class="note-editor" style="height:120px" placeholder="闪过的想法、要查的文献、待办…"></textarea>
      <div style="margin-top:10px;text-align:right">
        <button class="btn small" id="qn-cancel">取消</button>
        <button class="btn primary small" id="qn-save">保存</button>
      </div>
    </div>`;
  document.body.append(fab, modal);
  const open = () => { modal.style.display = ""; $("#qn-text").focus(); };
  const close = () => { modal.style.display = "none"; };
  fab.onclick = open;
  modal.onclick = e => { if (e.target === modal) close(); };
  $("#qn-cancel").onclick = close;
  $("#qn-save").onclick = async () => {
    const v = $("#qn-text").value.trim();
    const k = (modal.querySelector("input[name=qn-kind]:checked") || {}).value || "note";
    if (v) await post("/api/quicknote", { text: v, kind: k });
    $("#qn-text").value = "";
    close();
    refreshData();
  };
  $("#qn-text").onkeydown = e => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $("#qn-save").click(); }
  };
}

/* ------------------------------------------------ 导航与路由 */
function setNav(active) {
  document.querySelectorAll("#nav a").forEach(a =>
    a.classList.toggle("active", a.dataset.nav === active));
}

let lastRouteKey = null; /* 同路由重渲染（评级/入队等）不回顶，保持滚动位置 */
function router() {
  const h = decodeURIComponent(location.hash || "#/library");
  const parts = h.slice(2).split("/").filter(Boolean);
  const page = parts[0] || "library";
  const arg = parts.slice(1).join("/");
  const routeChanged = h !== lastRouteKey;
  lastRouteKey = h;
  const map = {
    library: () => vLibrary(decodeURIComponent(arg)),
    paper: () => vPaperDetail(decodeURIComponent(arg)),
    pool: vPool,
    queue: vQueue,
    matrix: vMatrix,
    export: vExport,   /* 2026-10-24 P2：引用导出 */
    reports: vReports,
    report: () => vReader("文献日报/" + arg + "_文献检索日报.md"),
    qa: vQA,                                  /* 2026-09-05 issue 23:34：问题面板独立页 */
    journal: () => vJournal(decodeURIComponent(arg)),   /* 2026-09-29：探索笔记 */
    dashboard: () => { location.hash = "#/qa"; },  /* 旧链接兼容：仪表盘已由问题面板取代 */
    doc: () => vReader(decodeURIComponent(arg)),
    side: () => vSideBySide(decodeURIComponent(arg)),   /* 逐页对照阅读（2026-09-01 issue 15:35） */
    search: () => vLibrary(),   /* 旧链接兼容：搜索已并入文献库页 */
    todos: vTodos,
    phd: vPhd,                  /* 旧链接兼容：博士论文已并入主题视图（2026-08-27） */
    docs: vDocs,
    authors: vAuthors,          /* 2026-08-27 issue 17:23 */
    timeline: vTimeline,        /* 2026-08-27 issue 17:27 */
    knowledge: () => vKnowledge(decodeURIComponent(arg)),
  };
  Promise.resolve((map[page] || vLibrary)())
    .then(() => typesetMath(view()))
    .catch(err => {
      /* 2026-09-29：视图加载失败可见化——典型场景是"磁盘上的新页面 + 仍在运行的旧服务进程"
         （静态文件每次现读、API 路由随进程启动加载），旧进程没有新接口时此前是静默无反应 */
      view().innerHTML = '<div class="empty-box">⚠ 页面加载失败：' +
        esc(String((err && err.message) || err)) +
        '<br><br>若刚更新过程序文件，请<b>重启文献库浏览器</b>：关闭标题为 <b>LitBrowser</b> 的最小化控制台窗口，' +
        '重新双击 启动文献库浏览器.bat（双击 bat 不会自动重启已在运行的旧实例）。</div>';
    })
    .then(() => { if (routeChanged) window.scrollTo(0, 0); });
}

/* ------------------------------------------------ 启动 */
async function boot() {
  try {
    const r = await fetch("/api/data");
    state.data = await r.json();
  } catch (e) {
    view().innerHTML = '<div class="empty-box">无法连接本地服务：' + esc(String(e)) + "<br>请通过 启动文献库浏览器.bat 打开本页面</div>";
    return;
  }
  renderFooter();
  refreshNav();
  mountQuickNote();
  window.addEventListener("hashchange", router);
  router();
  fetchCites();   /* 建议边后台加载（时间线/工作台用，不阻塞首页渲染） */
  fetchRefs();    /* 2026-10-24 P1：题录统计后台加载（待办页/补全进度用） */
}
boot();
