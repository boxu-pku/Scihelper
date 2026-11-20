<script setup>
import { computed, ref, watch } from "vue"
import { state, allPapers, nav } from "../store"
import { apiGet, apiPost } from "../api"
import { openPaper, readerHref, workbenchHref } from "../openPaper"

const q = ref(state.route.q)
const withPdf = ref(localStorage.getItem("lit-search-pdf") !== "0")
const loading = ref(false)
const result = ref(null)
const excerptHits = computed(() => result.value?.excerpt_results || [])
const building = ref(false)

const SRC_META = {
  detail: { tag: "📖 详解" },
  pdf: { tag: "📕 PDF 正文" },
  note: { tag: "✎ 我的笔记" },
  trans: { tag: "⇔ 逐页翻译" },
  extra: { tag: "📋 相关资料" },
}

// 文件区图标（按扩展名；2026-11-07 全库文件名检索）
const EXT_ICON = {
  pdf: "📕", ppt: "📊", pptx: "📊", doc: "📄", docx: "📄", docm: "📄",
  xls: "📈", xlsx: "📈", csv: "📈", png: "🖼", jpg: "🖼", jpeg: "🖼",
  gif: "🖼", svg: "🖼", zip: "🗜", rar: "🗜", "7z": "🗜", txt: "📝",
  tex: "🧮", py: "🐍", eps: "🖼", mp4: "🎬", html: "🌐",
}
const fileIcon = f => EXT_ICON[f.ext] || "📦"
const PREVIEWABLE = new Set(["pdf", "png", "jpg", "jpeg", "gif", "svg", "html", "txt", "md"])
function fmtSize(n) {
  if (n == null) return ""
  if (n > 1048576) return (n / 1048576).toFixed(1) + " MB"
  if (n > 1024) return (n / 1024).toFixed(0) + " KB"
  return n + " B"
}

// 篇目归属映射（自老版 paperLookups 移植）
const lk = computed(() => {
  const byDetail = {}, byNote = {}, byExtra = {}, byPath = new Map()
  for (const topic of state.data?.topics || []) {
    for (const p of topic.papers) byPath.set(p.path, p)
  }
  for (const p of allPapers()) {
    if (p.detail) byDetail[p.detail] = p
    byNote[p.file.replace(/\.pdf$/i, "") + ".md"] = p
    for (const x of (p.extra || [])) byExtra[x.file] = p
  }
  return { byDetail, byNote, byExtra, byPath }
})

function ownsPaper(h) {
  const base = h.path.split("/").pop()
  const L = lk.value
  if (h.path.startsWith("我的笔记/") && L.byNote[base]) return [L.byNote[base], "note"]
  if (base.endsWith("详解.md") && L.byDetail[base]) return [L.byDetail[base], "detail"]
  if (base.includes("逐页中文翻译") && L.byExtra[base]) return [L.byExtra[base], "trans"]
  if (h.path.startsWith("文献PDF/") && L.byExtra[base]) return [L.byExtra[base], "extra"]
  return null
}

// 合并条目：file -> { p, src: {detail|note|trans|extra|pdf: [hit]} }
const merged = computed(() => {
  if (!result.value) return { papers: [], docs: [], files: [] }
  const res = result.value.results || []
  const pdfRes = result.value.pdf_results || []
  const papers = new Map()
  const addHit = (p, src, h) => {
    let e = papers.get(p.path)
    if (!e) { e = { p, src: {} }; papers.set(p.path, e) }
    (e.src[src] ||= []).push(h)
  }
  for (const h of res) {
    const own = ownsPaper(h)
    if (own) addHit(own[0], own[1], h)
  }
  for (const h of pdfRes) {
    const p = lk.value.byPath.get(h.path)
    if (p) addHit(p, "pdf", h)
  }
  const docs = []
  for (const h of res) {
    if (ownsPaper(h)) continue
    const g = docs.find(x => x.path === h.path)
    if (g) g.hits.push(h); else docs.push({ path: h.path, hits: [h] })
  }
  // 文件区（2026-11-07）：全库文件名命中 + 未归属文献正本的 PDF 全文命中，按 path 合并
  const files = new Map()
  for (const f of (result.value.file_results || [])) {
    files.set(f.path, { ...f, pages: [] })
  }
  for (const h of pdfRes) {
    if (lk.value.byPath.has(h.path)) continue
    let e = files.get(h.path)
    if (!e) {
      const name = h.path.split("/").pop()
      e = { path: h.path, name, ext: name.split(".").pop().toLowerCase(), pages: [] }
      files.set(h.path, e)
    }
    e.pages.push(h)
  }
  const fileList = [...files.values()].sort((a, b) =>
    (b.name_hit | 0) - (a.name_hit | 0) || b.pages.length - a.pages.length)
  const totalOf = e => Object.values(e.src).reduce((a, b) => a + b.length, 0)
  const paperList = [...papers.values()].sort((a, b) =>
    totalOf(b) - totalOf(a) || Object.keys(b.src).length - Object.keys(a.src).length
    || (b.p.rating || 0) - (a.p.rating || 0))
  docs.sort((a, b) => b.hits.length - a.hits.length)
  return { papers: paperList, docs, files: fileList }
})

const highlightPattern = computed(() => {
  const terms = (result.value?.query || "").trim().split(/\s+/).filter(Boolean)
  const pattern = terms.map(t => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")
  return pattern ? new RegExp("(" + pattern + ")", "gi") : null
})
function hl(s) {
  const escape = part => part.replace(/&/g, "&amp;").replace(/</g, "&lt;")
  const parts = highlightPattern.value ? String(s).split(highlightPattern.value) : [String(s)]
  return parts.map((part, i) => i % 2 ? "<mark>" + escape(part) + "</mark>" : escape(part)).join("")
}

async function run() {
  const query = (q.value || "").trim()
  if (!query) return
  const requestId = ++latestRequest
  lastQ = query
  if (location.hash !== "#/search?q=" + encodeURIComponent(query))
    nav("/search?q=" + encodeURIComponent(query))
  loading.value = true
  try {
    const matches = await apiGet("/api/search?q=" + encodeURIComponent(query) + (withPdf.value ? "&pdf=1" : ""))
    if (requestId !== latestRequest) return
    result.value = matches
    localStorage.setItem("lit-search-pdf", withPdf.value ? "1" : "0")
  } finally {
    if (requestId === latestRequest) loading.value = false
  }
}
let lastQ = ""
let latestRequest = 0
watch(() => state.route.q, v => {
  if (v && v !== lastQ) { q.value = v; run() }
}, { immediate: true })

function paperTitle(p) {
  return p.ref?.title || ((p.author_year || "") + " " + (p.keywords || "")).trim() || p.file
}
function ctxOf(e) {
  // 每来源至多 2 条、合计 6 条（老版口径）
  const out = []
  for (const k of Object.keys(SRC_META)) {
    for (const h of (e.src[k] || []).slice(0, 2)) {
      if (out.length >= 6) return out
      out.push({ k, h, page: h.page })
    }
  }
  return out
}
function openPdf(p) {
  openPaper(p.path)   // fetch 调用，不弹浏览器标签
}
function previewPdf(p) {
  if (p.path) window.open("/file/" + encodeURIComponent(p.path), "_blank")
}
// 2026-11-07 文件区：系统默认程序打开（复用 openPaper 的 /open 封装）/ 浏览器预览
function sysOpen(f) { openPaper(f.path) }
function filePreview(f) {
  window.open("/file/" + encodeURIComponent(f.path), "_blank")
}
const buildMsg = ref("")
async function buildIndex() {
  building.value = true
  buildMsg.value = ""
  try {
    const r = await apiPost("/api/pdftext/build", {})
    buildMsg.value = r.started === false
      ? "索引任务已在进行中，请稍候"
      : "✓ PDF 全文索引构建已启动（后台进行，稍后重新检索即可命中新 PDF）"
  } catch (e) {
    buildMsg.value = "索引启动失败：" + e.message
  } finally {
    building.value = false
  }
}
</script>

<template>
  <div>
    <div class="head-row">
      <h1 class="page-title">全局检索</h1>
      <label class="pdf-toggle muted">
        <input type="checkbox" v-model="withPdf" /> 含 PDF 正文
      </label>
    </div>
    <div class="search-bar card">
      <input v-model="q" class="big-input" placeholder="搜索文献、摘录原文、批注或文件名…"
             @keydown.enter="run" />
      <button class="primary" @click="run">检索</button>
    </div>

    <div v-if="loading" class="muted" style="padding:24px;text-align:center">检索中…</div>
    <div v-else-if="result && !excerptHits.length && !merged.papers.length && !merged.docs.length && !merged.files.length" class="empty-box">
      没有匹配「{{ result.query }}」的内容
    </div>

    <template v-if="result && (excerptHits.length || merged.papers.length || merged.docs.length || merged.files.length)">
      <div class="muted small" style="margin:10px 2px">
        找到 <b>{{ excerptHits.length }}</b> 条摘录、<b>{{ merged.papers.length }}</b> 篇文献、<b>{{ merged.docs.length }}</b> 个文档和 <b>{{ merged.files.length }}</b> 个文件
      </div>
      <div v-if="result.pdf_uncached > 0" class="card uncached-hint">
        另有 <b>{{ result.pdf_uncached }}</b> 个 PDF 尚未建全文索引（新增范围：学习资料/课程/图表库等）
        <button class="ghost small" :disabled="building" @click="buildIndex">
          {{ building ? "启动中…" : "立即构建" }}</button>
        <span v-if="buildMsg" class="muted small">{{ buildMsg }}</span>
      </div>

      <section v-if="excerptHits.length" aria-label="我的摘录">
        <h2 class="doc-sec-title">我的摘录 · {{ excerptHits.length }}</h2>
        <article v-for="item in excerptHits" :key="item.id" class="card doc-hit">
          <a class="dh-title" :href="item.href" :title="item.path">{{ item.citation }} · 第 {{ item.page }} 页</a>
          <div v-if="item.quote" class="s-hit"><span class="src-mini">{{ item.kind === "area" ? "图表说明" : "原文" }}</span><span v-html="hl(item.quote)"></span></div>
          <div v-if="item.comment" class="s-hit"><span class="src-mini">我的批注</span><span v-html="hl(item.comment)"></span></div>
          <div v-if="item.translation" class="s-hit"><span class="src-mini">选段译文</span><span v-html="hl(item.translation)"></span></div>
        </article>
      </section>
      <div v-for="e in merged.papers" :key="e.p.path" class="card paper-hit" @click="state.selPath = e.p.path">
        <div class="ph-head">
          <a class="ph-title" :title="paperTitle(e.p)" :href="readerHref(e.p.path)" @click.stop>{{ paperTitle(e.p) }}</a>
          <span class="muted small">{{ e.p.ref?.year || "" }}</span>
        </div>
        <div class="ph-badges">
          <span class="muted small">{{ e.p.path.split('/').slice(0, -1).join('/') }}</span>
          <span v-for="(m, k) in SRC_META" :key="k" v-show="e.src[k]?.length"
                class="src-badge" :class="'sb-' + k">{{ m.tag }} {{ e.src[k]?.length || 0 }}</span>
          <span v-if="e.p.rating" class="muted small">★{{ e.p.rating }}</span>
        </div>
        <div v-for="(c, i) in ctxOf(e)" :key="i" class="s-hit muted">
          <span class="src-mini" :class="'sb-' + c.k">{{ SRC_META[c.k].tag }}</span>
          <template v-if="c.k === 'pdf'">
            <a class="pdf-page" :href="readerHref(c.h.path, c.h.page)" @click.stop>第 {{ c.h.page }} 页</a>
          </template>
          <span class="ctx">…<span v-html="hl(c.h.context)"></span>…</span>
        </div>
        <div class="ph-foot" @click.stop>
          <button class="primary small" @click="nav(readerHref(e.p.path))">精读 PDF</button>
          <button class="small" @click="openPdf(e.p)">WPS 打开</button>
          <button class="small" @click="previewPdf(e.p)">浏览器预览</button>
          <button class="ghost small" @click="nav(workbenchHref(e.p))">工作台</button>
        </div>
      </div>

      <div class="doc-sec-title muted" v-if="merged.docs.length">文档</div>
      <div v-for="g in merged.docs" :key="g.path" class="card doc-hit">
        <a class="dh-title" target="_blank" :href="'/file/' + encodeURIComponent(g.path)">{{ g.path }}</a>
        <div class="s-hit muted">…<span v-html="hl(g.hits[0].context)"></span>…</div>
      </div>

      <div class="doc-sec-title muted" v-if="merged.files.length">文件（学习资料 · 课程 · 图表库等全库范围）</div>
      <div v-for="f in merged.files" :key="f.path" class="card file-hit">
        <div class="fh-head">
          <span class="f-icon">{{ fileIcon(f) }}</span>
          <a class="fh-title" :target="f.ext === 'pdf' ? undefined : '_blank'" :href="f.ext === 'pdf' ? readerHref(f.path) : '/file/' + encodeURIComponent(f.path)"
             :title="f.path"><span v-html="hl(f.name)"></span></a>
          <span class="muted small">{{ fmtSize(f.size) }}<template v-if="f.mtime"> · {{ f.mtime }}</template></span>
        </div>
        <div class="fh-path muted small">{{ f.path }}</div>
        <div v-if="f.pages && f.pages.length" class="s-hit muted">
          <span class="src-mini sb-pdf">📕 PDF 正文</span>
          <template v-for="(p, i) in f.pages.slice(0, 4)" :key="i">
            <a class="pdf-page" :href="readerHref(f.path, p.page)">第 {{ p.page }} 页</a>
          </template>
          <span class="ctx" v-html="hl(f.pages[0].context)"></span>
        </div>
        <div class="fh-foot">
          <button v-if="f.ext === 'pdf'" class="primary small" @click="nav(readerHref(f.path))">精读 PDF</button>
          <button class="small" @click="sysOpen(f)">打开（系统默认程序）</button>
          <button class="small" @click="filePreview(f)">{{ PREVIEWABLE.has(f.ext) ? "预览" : "下载" }}</button>
        </div>
      </div>
    </template>
    <div v-else-if="!loading && !result" class="empty-box" style="margin-top:14px">输入关键词开始检索</div>
  </div>
</template>

<style scoped>
.head-row { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; }
.page-title { font-size: 21px; }
.pdf-toggle { display: flex; align-items: center; gap: 5px; font-size: 12.5px; }
.search-bar { display: flex; gap: 8px; padding: 12px; margin-bottom: 12px; }
.big-input { flex: 1; font-size: 14px; padding: 9px 14px; }
.paper-hit { padding: 13px 16px; margin-bottom: 10px; cursor: default; }
.ph-head { display: flex; align-items: baseline; gap: 10px; }
.ph-title { flex: 1; min-width: 0; font-weight: 600; font-size: 14.5px; color: var(--text);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; cursor: pointer; }
.ph-title:hover { color: var(--primary); }
.ph-badges { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0; }
.src-badge { font-size: 11.5px; padding: 1px 8px; border-radius: 999px; white-space: nowrap; }
.sb-detail { background: var(--primary-soft); color: var(--primary); }
.sb-pdf { background: var(--danger-soft); color: var(--danger); }
.sb-note { background: var(--ok-soft); color: var(--ok); }
.sb-trans { background: var(--warn-soft); color: var(--warn); }
.sb-extra { background: var(--bg-soft); color: var(--text-2); }
.s-hit { font-size: 12.5px; margin: 3px 0; display: flex; align-items: baseline; gap: 8px; min-width: 0; }
.s-hit .ctx { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.s-hit :deep(mark) { background: var(--warn-soft); color: var(--warn); padding: 0 2px; border-radius: 3px; }
.src-mini { font-size: 11px; color: var(--text-3); white-space: nowrap; }
.pdf-page { white-space: nowrap; font-size: 12.5px; }
.ph-foot { display: flex; gap: 6px; margin-top: 8px; }
.doc-sec-title { font-size: 12.5px; margin: 16px 2px 8px; text-transform: uppercase; letter-spacing: .06em; }
.doc-hit { padding: 10px 14px; margin-bottom: 8px; }
.dh-title { font-size: 13px; font-weight: 600; }
.uncached-hint { display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  padding: 9px 14px; margin-bottom: 10px; font-size: 12.5px; color: var(--text-2); }
.file-hit { padding: 10px 14px; margin-bottom: 8px; }
.fh-head { display: flex; align-items: baseline; gap: 8px; min-width: 0; }
.f-icon { font-size: 15px; }
.fh-title { font-weight: 600; font-size: 13.5px; color: var(--text); min-width: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fh-title:hover { color: var(--primary); }
.fh-path { margin: 2px 0 0 23px; font-size: 12px; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; }
.fh-foot { display: flex; gap: 6px; margin-top: 7px; }
</style>
