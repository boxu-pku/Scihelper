<script setup>
import { computed, ref, watch, nextTick } from "vue"
import { apiGet, apiPost } from "../api"
import { openPaper, readerHref, workbenchHref } from "../openPaper"
import { state, refreshData, nav, fetchCites } from "../store"
import { mdToHtml, loadMarked, typeset } from "../mdview"
import DOMPurify from "dompurify"
import { matrixFields, sourceLink } from "../pdfExcerpts"
import { CITE_STYLES, renderStyleBib, bibHtmlToMd, ensureCiteproc } from "../cite"
import { deletePaperFlow } from "../deletePaper"

const file = computed(() => state.route.id)
const paper = computed(() => {
  if (!state.data) return null
  for (const t of state.data.topics) {
    const p = t.papers.find(x => x.file === file.value && (!state.route.path || x.path === state.route.path))
    if (p) return { ...p, topicName: t.name }
  }
  return null
})
async function del() {
  if (paper.value && await deletePaperFlow(paper.value)) nav("/all")
}
// 加队列 toggle + 标记读完（老版功能补齐 2026-10-27）
async function toggleQueue() {
  if (!paper.value) return
  await apiPost("/api/meta", { file: paper.value.file, patch: { queued: !paper.value.queued } })
  await refreshData()
}
async function doneReading() {
  if (!paper.value) return
  await apiPost("/api/readlog", {
    file: paper.value.file,
    title: paper.value.ref?.title || paper.value.file,
    topic: paper.value.topicName || "",
  })
  await refreshData()
}
// 人工评注（老版功能补齐 2026-10-27）：prompt 编辑，留空=清除
function editComment() {
  if (!paper.value) return
  const t = prompt("评注（显示在卡片上，留空清除）：", paper.value.comment || "")
  if (t === null) return
  apiPost("/api/meta", { file: paper.value.file, patch: { comment: t } })
    .then(refreshData)
    .catch(e => alert("评注保存失败：" + e.message))
}

// 题录编辑
const editOpen = ref(false)
const form = ref({})
const EDIT_FIELDS = [
  ["title", "题名"], ["container", "期刊"], ["volume", "卷"], ["issue", "期"], ["pages", "页码"],
  ["year", "年份"], ["date", "日期"], ["doi", "DOI"], ["url", "URL"], ["publisher", "出版者"],
  ["lang", "语言"], ["citekey", "citekey"],
]
const TYPES = [["article-journal", "期刊论文"], ["thesis", "学位论文"], ["report", "报告"],
               ["book", "著作"], ["chapter", "章节"], ["paper-conference", "会议论文"],
               ["manuscript", "预印本"], ["dataset", "数据集"], ["webpage", "网页"], ["misc", "其它"]]
function startEdit() {
  const r = paper.value?.ref || {}
  form.value = {
    type: r.type || "article-journal",
    authors: (r.authors || []).map(a => (a.given ? a.given + " " : "") + a.family).join("; "),
    ...Object.fromEntries(EDIT_FIELDS.map(([k]) => [k, r[k] || ""])),
    verified: !!r.verified,
  }
  editOpen.value = true
}
async function saveEdit() {
  const patch = { type: form.value.type, authors: form.value.authors, verified: form.value.verified }
  for (const [k] of EDIT_FIELDS) patch[k] = form.value[k]
  try {
    await apiPost("/api/refs", { file: file.value, patch })
    editOpen.value = false
    await refreshData()
  } catch (e) { alert("保存失败：" + e.message) }
}

// 引用复制
const citeOpen = ref(false)
const citeTip = ref("")
async function copyText(t) {
  try { await navigator.clipboard.writeText(t); return true }
  catch {
    const ta = document.createElement("textarea")
    ta.value = t; document.body.appendChild(ta); ta.select()
    const ok = document.execCommand("copy"); ta.remove(); return ok
  }
}
async function copyStyle(styleId) {
  citeTip.value = "渲染中…"
  try {
    const { entries } = await renderStyleBib(styleId, [paper.value])
    const md = bibHtmlToMd(entries[0] || "")
    if (await copyText(md)) { citeTip.value = "✓ 已复制（" + styleId + "）"; setTimeout(() => citeTip.value = "", 1500) }
  } catch (e) { citeTip.value = "✗ " + e.message }
}
async function copyRaw(kind) {
  const p = paper.value
  const r = p.ref || {}
  try {
    if (kind === "plain") { await copyText((p.citation || "").trim()); citeTip.value = "✓ 已复制纯文本" }
    else if (kind === "pandoc" && r.citekey) { await copyText("[@" + r.citekey + "]"); citeTip.value = "✓ 已复制 [@citekey]" }
    else if (kind === "doi") {
      const m = (p.citation || "").match(/10\.\d{4,9}\/[^\s)"\]]+/)
      const doi = r.doi || (m ? m[0] : "")
      if (doi) { await copyText("https://doi.org/" + doi); citeTip.value = "✓ 已复制 DOI 链接" }
    } else if (kind === "bib" || kind === "ris" || kind === "json") {
      const fmt = kind === "bib" ? "bib" : kind === "ris" ? "ris" : "json"
      const d = await apiGet("/api/export?format=" + fmt + "&files=" + encodeURIComponent(file.value))
      await copyText(d.content || "")
      citeTip.value = "✓ 已复制 " + fmt.toUpperCase()
    }
    setTimeout(() => citeTip.value = "", 1500)
  } catch (e) { citeTip.value = "✗ " + e.message }
}

// 改名迁移
const renameOpen = ref(false)
const newName = ref("")
async function doRename() {
  try {
    const r = await apiPost("/api/rename", { file: file.value, path: paper.value.path, to: newName.value })
    renameOpen.value = false
    await refreshData()
    nav(workbenchHref(r))
    alert("改名完成：" + r.file + (r.detail_renamed?.length ? "（配套文件同步改名 " + r.detail_renamed.length + " 个）" : ""))
  } catch (e) { alert("改名失败：" + e.message) }
}

// 详解/相关资料/笔记（2026-11-04：详解渲染与相关资料卡移植补齐——此前 loadDetail 定义了但无 UI 调用）
const topicDir = computed(() => (paper.value?.path || "").replace(/[^/]+$/, ""))
const detailHtml = ref("")
const detailEl = ref(null)
async function loadDetail() {
  if (!paper.value?.detail) return
  const d = await apiGet("/api/md?path=" + encodeURIComponent(topicDir.value + paper.value.detail))
  await loadMarked()
  detailHtml.value = mdToHtml(d.text || "", topicDir.value)
}
watch(detailHtml, async () => { await nextTick(); typeset(detailEl.value) })

// 相关资料（p.extra：translation/intro/doc/pdf）：md 查看走覆盖层渲染，pdf 直接 /file/ 打开
const EXTRA_KIND = { translation: "📄 逐页中文翻译", intro: "📋 论文简介", pdf: "📕 LaTeX 中译对照版", doc: "📄 资料" }
const extraDoc = ref(null)   // { name, html }
const extraEl = ref(null)
function extraRel(x) { return topicDir.value + x.file }
async function openExtra(x) {
  const d = await apiGet("/api/md?path=" + encodeURIComponent(extraRel(x)))
  await loadMarked()
  extraDoc.value = { name: x.file, html: mdToHtml(d.text || "（无法读取）", topicDir.value) }
  await nextTick(); typeset(extraEl.value)
}

const noteText = ref(null)
const noteBase = ref(null), notePreview = ref(false), noteError = ref(""), noteConflict = ref(false), latestNote = ref(null)
const noteSaving = ref(false)
const noteHtml = computed(() => DOMPurify.sanitize(mdToHtml(noteText.value || "")))
async function loadNote() {
  const path = paper.value?.path
  try {
    const [d] = await Promise.all([apiGet("/api/note?file=" + encodeURIComponent(file.value)), loadMarked()])
    if (paper.value?.path !== path) return
    noteBase.value = noteText.value = d.text
    notePreview.value = d.text.includes("](#/reader/")
    noteError.value = ""
  } catch (err) { if (paper.value?.path === path) noteError.value = err.message }
}
async function saveNote() {
  noteSaving.value = true
  const path = paper.value.path, text = noteText.value
  try {
    await apiPost("/api/note", { file: file.value, text, base_text: noteBase.value })
    if (paper.value?.path !== path) return
    noteBase.value = text
    noteError.value = ""
    latestNote.value = null
    noteConflict.value = false
    await refreshData()
  } catch (err) {
    if (paper.value?.path === path) { noteError.value = err.message; noteConflict.value = !!err.payload?.conflict }
  } finally { noteSaving.value = false }
}
async function compareNote() {
  const path = paper.value.path
  const { text } = await apiGet("/api/note?file=" + encodeURIComponent(file.value))
  if (paper.value?.path !== path) return
  latestNote.value = text
  noteBase.value = text
  noteConflict.value = false
  noteError.value = "请将要保留的内容合并到草稿后保存。"
}
async function followNoteSource(event) {
  const href = event.target.closest("a")?.getAttribute("href") || ""
  if (!sourceLink.test(href)) return
  event.preventDefault()
  if (noteText.value !== noteBase.value) await saveNote()
  if (noteText.value === noteBase.value) nav(href)
}
const matrixSources = ref([]), matrixError = ref("")
async function loadMatrix() {
  const path = paper.value.path
  try {
    const doc = await apiGet("/api/reader/open?path=" + encodeURIComponent(path))
    const items = await apiGet("/api/reader/" + doc.id + "/excerpts")
    if (paper.value?.path === path) { matrixSources.value = items.filter(item => item.fields.length); matrixError.value = "" }
  } catch (err) { if (paper.value?.path === path) matrixError.value = err.message }
}
const tab = ref("intro")
const tabs = [["intro","内容简介"],["detail","📖 详解"],["note","我的笔记"],["matrix","阅读矩阵"],["citation","引用行"],["cites","🔗 引用关系"]]
function showTab(value, updateUrl = true) {
  tab.value = value
  if (value === "detail" && !detailHtml.value) loadDetail()
  if (value === "note" && noteText.value === null) loadNote()
  if (value === "matrix") loadMatrix()
  if (value === "cites") fetchCites()
  if (updateUrl) history.replaceState(history.state, "", workbenchHref(paper.value) + "&tab=" + value)
}
watch(() => paper.value?.path, path => {
  if (!path) return
  detailHtml.value = ""
  extraDoc.value = null
  noteText.value = noteBase.value = latestNote.value = null
  noteError.value = matrixError.value = ""
  notePreview.value = noteConflict.value = false
  matrixSources.value = []
  showTab(tabs.some(([key]) => key === state.route.tab) ? state.route.tab : (paper.value.detail ? "detail" : "intro"), false)
}, { immediate: true })
watch(() => state.route.tab, value => {
  if (paper.value && value !== tab.value && tabs.some(([key]) => key === value)) showTab(value, false)
})
function windowOpen(url) { window.open(url, "_blank") }

// 引用关系（2026-11-04 DOI 精确引用图移植）：确认边随 /api/data，
// DOI 实测/建议边走 /api/cites 懒加载；行携带完整 src/dst 供操作（规避老版对象渲染 bug）
const citeRows = computed(() => {
  const f = file.value, rows = []
  const push = (arr, kind) => {
    for (const e of arr || []) {
      if (e.src === f) rows.push({ other: e.dst, dir: "out", kind, src: e.src, dst: e.dst })
      else if (e.dst === f) rows.push({ other: e.src, dir: "in", kind, src: e.src, dst: e.dst })
    }
  }
  push(state.data?.citation_edges, "ok")
  push(state.cites.doi, "doi")
  push(state.cites.suggest, "sug")
  return rows
})
const CITE_SECS = [
  ["ok", "✔ 已确认"],
  ["doi", "🔗 DOI 实测引用（全文参考文献节与库内 DOI 精确匹配，事实无需确认；噪声可忽略）"],
  ["sug", "💡 建议（系统从详解文本检测，确认后转入已确认）"],
]
function shortName(f) {
  if (!state.data) return f
  for (const t of state.data.topics) {
    const p = t.papers.find(x => x.file === f)
    if (p) return `${p.author_year} ${p.keywords}`.slice(0, 60)
  }
  return f
}
async function citeAction(r, action) {
  const body = action === "ignore" ? { src: r.src, dst: r.dst, ignore: true }
             : { src: r.src, dst: r.dst, on: action === "on" }
  try {
    await apiPost("/api/cite", body)
    await fetchCites(true)
    await refreshData()
  } catch (e) { alert("操作失败：" + (e.message || e)) }
}
</script>

<template>
  <div v-if="paper">
    <div class="head-row">
      <h1 class="page-title">{{ paper.ref?.title || file }}</h1>
      <span class="chip">{{ paper.topicName }}</span>
    </div>

    <div class="ops card">
      <button class="primary small" @click="nav(readerHref(paper.path))">精读 PDF</button>
      <button class="small" @click="openPaper(paper.path)">WPS 打开</button>
      <button class="small" @click="paper.path && windowOpen('/file/' + encodeURIComponent(paper.path))">浏览器预览</button>
      <button class="small" @click="citeOpen = !citeOpen">❝ 复制引用</button>
      <button class="small" @click="startEdit">✎ 编辑题录</button>
      <button class="small" @click="renameOpen = true; newName = file.replace(/\.pdf$/i, '')">🪪 改名迁移</button>
      <button v-if="!paper.queued" class="ghost small" title="加入阅读队列（左侧智能集合）" @click="toggleQueue">📥 加队列</button>
      <template v-else>
        <button class="small q-on" title="点击移出阅读队列" @click="toggleQueue">📥 在队列</button>
        <button class="ghost small" title="标记读完：移出队列并记入阅读记录" @click="doneReading">✅ 读完</button>
      </template>
      <button class="ghost small" :title="paper.comment ? '修改评注' : '添加评注（显示在卡片上）'" @click="editComment">{{ paper.comment ? "💬 改评注" : "💬 评注" }}</button>
      <button class="ghost small" @click="del" title="移入回收站（可还原）">🗑 删除文献</button>
      <span v-if="paper.ref?.verified" class="chip green">已核对</span>
    </div>

    <div v-if="citeOpen" class="card cite-panel">
      <div class="muted small" style="margin-bottom:8px">样式化引用（citeproc 渲染，复制为 Markdown）</div>
      <div class="cite-grid">
        <button v-for="s in CITE_STYLES" :key="s.id" class="small" :disabled="!paper.ref?.title"
                @click="copyStyle(s.id)">{{ s.label }}</button>
      </div>
      <div class="muted small" style="margin:10px 0 6px">文本与格式</div>
      <div class="cite-grid">
        <button class="small" @click="copyRaw('plain')">纯文本引用</button>
        <button class="small" :disabled="!paper.ref?.title" @click="copyRaw('bib')">BibTeX</button>
        <button class="small" :disabled="!paper.ref?.title" @click="copyRaw('ris')">RIS</button>
        <button class="small" :disabled="!paper.ref?.title" @click="copyRaw('json')">CSL JSON</button>
        <button class="small" :disabled="!paper.ref?.citekey" @click="copyRaw('pandoc')">[@citekey]</button>
        <button class="small" @click="copyRaw('doi')">DOI 链接</button>
      </div>
      <div v-if="citeTip" class="cite-tip">{{ citeTip }}</div>
      <div v-if="!paper.ref?.title" class="muted small">⚠ 本篇无结构化题录——样式/BibTeX 不可用，先编辑题录</div>
    </div>

    <div v-if="editOpen" class="card edit-panel">
      <div class="grid2">
        <label>类型 <select v-model="form.type"><option v-for="[v, l] in TYPES" :key="v" :value="v">{{ l }}</option></select></label>
        <label>作者（姓在前用逗号，多人分号隔开）<input v-model="form.authors" style="width:100%" /></label>
        <label v-for="[k, l] in EDIT_FIELDS" :key="k">{{ l }}<input v-model="form[k]" style="width:100%" /></label>
      </div>
      <label class="veri"><input type="checkbox" v-model="form.verified" /> 已人工核对（verified）</label>
      <div style="display:flex;gap:8px;margin-top:10px">
        <button class="primary small" @click="saveEdit">保存</button>
        <button class="small" @click="editOpen = false">取消</button>
      </div>
    </div>

    <div v-if="renameOpen" class="card edit-panel">
      <div class="muted small" style="margin-bottom:8px">改名迁移：PDF 文件 + 题录键 + 笔记 + 池条目 + 配套详解前缀一次联动</div>
      <input v-model="newName" style="width:100%" placeholder="新文件名（可省略 .pdf）" />
      <div style="display:flex;gap:8px;margin-top:10px">
        <button class="primary small" @click="doRename">迁移</button>
        <button class="small" @click="renameOpen = false">取消</button>
      </div>
    </div>

    <div v-if="paper.extra?.length" class="card extra-card">
      <div class="muted small" style="margin-bottom:6px">📚 相关资料（本篇配套文档）</div>
      <div v-for="x in paper.extra" :key="x.file" class="extra-row">
        <span class="extra-name">{{ EXTRA_KIND[x.kind] || "📄 资料" }}　{{ x.file }}</span>
        <button v-if="x.kind === 'pdf'" class="small" @click="nav(readerHref(extraRel(x)))">精读 PDF</button>
        <button v-else class="small" @click="openExtra(x)">查看</button>
      </div>
    </div>

    <div class="tabs">
      <button v-for="t in tabs" :key="t[0]" :class="{ small: true, primary: tab === t[0] }" @click="showTab(t[0])">{{ t[1] }}</button>
    </div>

    <div v-if="tab === 'intro'" class="card pane">
      <p class="intro-text">{{ paper.intro || "（无内容简介）" }}</p>
    </div>
    <div v-else-if="tab === 'detail'" class="card pane">
      <div v-if="!paper.detail" class="muted small">该文献暂无配套详解（补充材料/重复副本不生成；新入库正本由每日任务撰写）</div>
      <div v-else-if="!detailHtml" class="muted small">详解加载中…</div>
      <div v-else ref="detailEl" class="md-view" v-html="detailHtml"></div>
    </div>
    <div v-else-if="tab === 'note'" class="card pane">
      <p v-if="noteError" role="alert">{{ noteError }}
        <button v-if="noteConflict" class="small" @click="compareNote">对照最新笔记</button>
        <button v-else-if="noteText === null" class="small" @click="loadNote">重试</button>
      </p>
      <template v-if="noteText !== null">
        <div v-if="notePreview" class="md-view" @click="followNoteSource" v-html="noteHtml"></div>
        <template v-else>
          <label v-if="latestNote !== null">磁盘上的最新笔记<textarea readonly class="note-editor" :value="latestNote"></textarea></label>
          <textarea v-model="noteText" aria-label="笔记草稿" class="note-editor" placeholder="这篇文献的 Markdown 笔记…"></textarea>
        </template>
        <div style="margin-top:8px">
          <button class="small" @click="notePreview = !notePreview">{{ notePreview ? "编辑 Markdown" : "预览笔记" }}</button>
          <button v-if="!notePreview" class="primary small" :disabled="noteSaving || noteConflict" @click="saveNote">{{ noteSaving ? "保存中…" : "保存笔记" }}</button>
        </div>
      </template>
    </div>
    <div v-else-if="tab === 'matrix'" class="card pane">
      <p v-if="matrixError" role="alert">{{ matrixError }} <button class="small" @click="loadMatrix">重试</button></p>
      <div v-for="(label, field) in matrixFields" :key="field" class="matrix-row">
        <strong>{{ label }}</strong><div>{{ paper.matrix?.[field] || "—" }}
          <a v-for="source in matrixSources.filter(item => item.fields.includes(field))" :key="source.id" :href="source.href">
            第 {{ source.page }} 页 · {{ source.quote || '图表选区' }}
          </a>
        </div>
      </div>
    </div>
    <div v-else-if="tab === 'citation'" class="card pane">
      <p class="intro-text mono">{{ paper.citation || "（无引用行）" }}</p>
    </div>
    <div v-else-if="tab === 'cites'" class="card pane">
      <div v-if="!state.cites.loaded" class="muted small">引用边加载中…（首次含全库 DOI 抽取，约几秒）</div>
      <template v-else-if="citeRows.length">
        <section v-for="sec in CITE_SECS" :key="sec[0]">
          <template v-if="citeRows.some(r => r.kind === sec[0])">
            <div class="muted small" style="margin:10px 0 4px">{{ sec[1] }}</div>
            <div v-for="r in citeRows.filter(x => x.kind === sec[0])" :key="sec[0] + r.src + r.dst" class="cite-rel-row">
              <a href="javascript:void(0)" @click="nav('/workbench/' + encodeURIComponent(r.other))">{{ shortName(r.other) }}</a>
              <span class="muted small">{{ r.dir === 'out' ? '（本文引用它）' : '（它引用本文）' }}</span>
              <template v-if="r.kind === 'sug'">
                <button class="primary small" @click="citeAction(r, 'on')">确认</button>
                <button class="ghost small" @click="citeAction(r, 'ignore')">忽略</button>
              </template>
              <button v-else-if="r.kind === 'doi'" class="ghost small" @click="citeAction(r, 'ignore')">忽略</button>
              <button v-else class="ghost small" @click="citeAction(r, 'off')">撤销</button>
            </div>
          </template>
        </section>
      </template>
      <div v-else class="muted small">暂无引用关系：DOI 实测边由全文参考文献与库内题录 DOI 精确匹配生成（依赖 PDF 全文索引，见 文献 → PDF 全文索引）；建议边由详解文本检测，确认后转入已确认。</div>
    </div>
  </div>
  <div v-else class="empty-box">文献不存在（{{ file }}）</div>

  <div v-if="extraDoc" class="doc-viewer card">
    <div class="dv-bar">
      <b>{{ extraDoc.name }}</b>
      <button class="ghost small" @click="extraDoc = null">✕ 关闭</button>
    </div>
    <div ref="extraEl" class="dv-md md-view" v-html="extraDoc.html"></div>
  </div>
</template>

<style scoped>
.head-row { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
.page-title { font-size: 19px; flex: 1; min-width: 300px; }
.ops { display: flex; gap: 6px; padding: 10px 12px; margin-bottom: 10px; align-items: center; flex-wrap: wrap; }
.q-on { background: var(--primary-soft); color: var(--primary); }
.cite-panel, .edit-panel { padding: 12px 14px; margin-bottom: 10px; }
.cite-grid { display: flex; flex-wrap: wrap; gap: 6px; }
.cite-tip { margin-top: 8px; color: var(--ok); font-size: 12.5px; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 8px 14px; }
.grid2 label { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: var(--text-2); }
.grid2 label.full { grid-column: 1 / -1; }
.veri { display: flex; align-items: center; gap: 6px; margin-top: 10px; font-size: 12.5px; }
.tabs { display: flex; gap: 6px; margin: 4px 0 10px; }
.pane { padding: 16px 18px; }
.intro-text { white-space: pre-wrap; font-size: 13.5px; line-height: 1.75; }
.note-editor { width: 100%; min-height: 320px; font-family: var(--font-mono); font-size: 13px; padding: 12px; border: 1px solid var(--border-strong); border-radius: var(--radius-s); background: var(--bg-inset); color: var(--text); resize: vertical; }
.matrix-row { display: grid; grid-template-columns: 6em 1fr; gap: 12px; padding: 9px 0; border-bottom: 1px solid var(--border); }
.matrix-row a { display: block; color: var(--primary); margin-top: 4px; overflow-wrap: anywhere; }
.cite-rel-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 4px 0; font-size: 13px; }
.cite-rel-row a { color: var(--primary); text-decoration: none; }
.cite-rel-row a:hover { text-decoration: underline; }
.extra-card { padding: 12px 16px; margin-bottom: 10px; }
.extra-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 4px 0; flex-wrap: wrap; }
.extra-name { font-size: 12.5px; color: var(--text-2); word-break: break-all; }
.doc-viewer { position: fixed; left: 50%; top: 6vh; transform: translateX(-50%);
  width: min(900px, 92vw); max-height: 86vh; z-index: 50; box-shadow: var(--shadow-2); background: var(--bg); }
.dv-bar { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 10px 14px; border-bottom: 1px solid var(--border); }
.dv-md { padding: 14px 20px; overflow: auto; max-height: 74vh; }
.md-view { font-size: 13.5px; line-height: 1.8; }
.md-view :deep(img) { max-width: 100%; }
.md-view :deep(pre) { white-space: pre-wrap; word-break: break-word; }
.md-view :deep(table) { border-collapse: collapse; }
.md-view :deep(td), .md-view :deep(th) { border: 1px solid var(--border); padding: 4px 8px; }
</style>
