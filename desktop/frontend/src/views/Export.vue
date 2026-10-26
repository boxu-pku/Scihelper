<script setup>
import { computed, ref, onMounted } from "vue"
import { apiGet, apiPost } from "../api"
import { state, allPapers } from "../store"
import { CITE_STYLES, renderStyleBib, bibHtmlToMd } from "../cite"

const fmt = ref("bib")
const minstars = ref(0)
const statusF = ref("")
const queueOnly = ref(false)
const verifiedOnly = ref(false)
const out = ref(null)
const busy = ref(false)
const err = ref("")
const files = ref([])
const styleId = ref("gbt-numeric")
const mdPreview = ref("")

const tagUniverse = computed(() => {
  const s = new Set()
  for (const p of allPapers()) for (const t of p.tags || []) s.add(t)
  return [...s].sort((a, b) => a.localeCompare(b, "zh"))
})
const tagF = ref("")
const topics = computed(() => state.data?.topics || [])
const topicSel = ref({})

async function run() {
  busy.value = true; err.value = ""; out.value = null
  try {
    const params = new URLSearchParams({ format: fmt.value })
    if (minstars.value) params.set("minstars", minstars.value)
    if (statusF.value) params.set("status", statusF.value)
    if (tagF.value) params.set("tag", tagF.value)
    if (queueOnly.value) params.set("queue", "1")
    if (verifiedOnly.value) params.set("verified", "1")
    const tsel = Object.entries(topicSel.value).filter(([, v]) => v).map(([k]) => k)
    if (tsel.length && tsel.length < topics.value.length) params.set("topics", tsel.join(","))
    out.value = await apiGet("/api/export?" + params.toString())
    await listFiles()
  } catch (e) { err.value = e.message }
  finally { busy.value = false }
}

async function runBibMd() {
  busy.value = true; err.value = ""; mdPreview.value = ""
  try {
    let papers = allPapers()
    if (minstars.value) papers = papers.filter(p => (p.rating || 0) >= minstars.value)
    if (statusF.value) papers = papers.filter(p => (p.status || "") === statusF.value)
    if (tagF.value) papers = papers.filter(p => (p.tags || []).includes(tagF.value))
    if (queueOnly.value) papers = papers.filter(p => p.queued)
    if (verifiedOnly.value) papers = papers.filter(p => p.ref?.verified)
    const selNames = new Set(Object.entries(topicSel.value).filter(([, v]) => v)
      .map(([id]) => topics.value.find(t => t.id === id)?.name).filter(Boolean))
    if (selNames.size && selNames.size < topics.value.length)
      papers = papers.filter(p => selNames.has(p.topic))
    const { entries } = await renderStyleBib(styleId.value, papers)
    const md = entries.map(bibHtmlToMd).join("\n\n")
    mdPreview.value = md.slice(0, 3000)
    const name = "参考文献表_" + styleId.value + "_" + new Date().toISOString().slice(0, 10)
    const r = await apiPost("/api/export/save", { name, text: md })
    await listFiles()
    out.value = { count: entries.length, skipped: 0, format: "md", file: r.file, bytes: r.bytes, content: mdPreview.value }
  } catch (e) { err.value = e.message }
  finally { busy.value = false }
}

async function listFiles() {
  const d = await apiGet("/api/export/list")
  files.value = d.files || []
}
onMounted(listFiles)

async function copyContent() {
  if (!out.value?.content) return
  try { await navigator.clipboard.writeText(out.value.content) } catch { /* 忽略 */ }
}
</script>

<template>
  <div>
    <h1 class="page-title">引用导出</h1>
    <p class="muted small">结构化题录 → BibTeX / RIS / CSL JSON / 参考文献表（6 种样式 citeproc 渲染）；文件落盘 文献库浏览器\导出\</p>

    <div class="card pane">
      <div class="row">
        <label>格式
          <select v-model="fmt">
            <option value="bib">BibTeX (.bib)</option>
            <option value="ris">RIS (.ris)</option>
            <option value="json">CSL JSON (.json)</option>
          </select>
        </label>
        <label>最低星级 <select v-model.number="minstars">
          <option :value="0">不限</option><option :value="3">★3+</option><option :value="4">★4+</option><option :value="5">★5</option>
        </select></label>
        <label>状态 <select v-model="statusF">
          <option value="">全部</option><option value="unread">未读</option><option value="skim">略读</option>
          <option value="deep">精读</option><option value="reviewed">已复盘</option>
        </select></label>
        <label v-if="tagUniverse.length">标签 <select v-model="tagF">
          <option value="">全部</option><option v-for="t in tagUniverse" :key="t" :value="t">#{{ t }}</option>
        </select></label>
        <label class="chk"><input type="checkbox" v-model="queueOnly" /> 仅阅读队列</label>
        <label class="chk"><input type="checkbox" v-model="verifiedOnly" /> 仅已核对题录</label>
      </div>
      <div class="row">
        <button class="primary small" :disabled="busy" @click="run">{{ busy ? "导出中…" : "导出文件" }}</button>
        <select v-model="styleId">
          <option v-for="s in CITE_STYLES" :key="s.id" :value="s.id">{{ s.label }}</option>
        </select>
        <button class="small" :disabled="busy" @click="runBibMd">渲染参考文献表 (.md)</button>
      </div>
    </div>

    <div v-if="err" class="empty-box">✗ {{ err }}</div>
    <div v-else-if="out" class="card pane">
      <div class="muted small">
        ✓ 导出 {{ out.count }} 条（跳过 {{ out.skipped }} 无题录）→ {{ out.file }}（{{ out.bytes }} 字节）
        <button class="small" style="margin-left:8px" @click="copyContent">复制内容</button>
      </div>
      <pre v-if="out.content" class="preview mono">{{ out.content.slice(0, 4000) }}</pre>
    </div>

    <div class="sec-title muted">已生成文件（{{ files.length }}）</div>
    <div class="card pane">
      <div v-for="f in files" :key="f.file" class="file-row">
        <a :href="'/file/' + encodeURIComponent('导出/' + f.file)" target="_blank">{{ f.file }}</a>
        <span class="muted small">{{ (f.size / 1024).toFixed(1) }} KB · {{ f.mtime }}</span>
      </div>
      <div v-if="!files.length" class="muted small">（暂无）</div>
    </div>
  </div>
</template>

<style scoped>
.page-title { font-size: 21px; margin-bottom: 6px; }
.pane { padding: 14px 16px; margin-bottom: 12px; }
.row { display: flex; gap: 14px; flex-wrap: wrap; align-items: center; margin-bottom: 10px; }
.row:last-child { margin-bottom: 0; }
.row label { display: flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--text-2); }
.chk { flex-direction: row; }
.preview { background: var(--bg-inset); border: 1px solid var(--border); border-radius: var(--radius-s);
  padding: 12px; font-size: 12px; line-height: 1.6; max-height: 380px; overflow: auto; white-space: pre-wrap; margin-top: 10px; }
.sec-title { font-size: 12.5px; margin: 14px 2px 8px; text-transform: uppercase; letter-spacing: .06em; }
.file-row { display: flex; justify-content: space-between; gap: 10px; padding: 5px 0; border-bottom: 1px dashed var(--border); font-size: 13px; }
.file-row:last-child { border-bottom: none; }
</style>
