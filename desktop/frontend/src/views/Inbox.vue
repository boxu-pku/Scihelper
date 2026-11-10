<script setup>
// Inbox.vue — 文献收件箱（2026-11-01）：新下载文献的"快速梳理"中转站
// 复制/拖入 PDF → 首页 DOI→Crossref 快速题录（Zotero 式）→ 题录可改 →
// 写主题提示/备注 → ✨ AI 梳理（2026-11-09 软件内闭环：配置 OpenAI 兼容 API 后
// 一键归类/重命名/挪库/详解/登记）或复制提示词交给外部 AI 会话（回退通路）。
import { computed, onMounted, onUnmounted, reactive, ref, watch } from "vue"
import { apiGet, apiPost } from "../api"
import { state, fetchAiCfg } from "../store"
import AISettings from "../components/AISettings.vue"

const entries = ref([])
const loaded = ref(false)
const topics = computed(() => (state.data?.topics || [])
  .map(t => t.name || t.id).filter(n => n && !/^[._]/.test(n)))

async function refresh() {
  try {
    const d = await apiGet("/api/inbox")
    entries.value = d.entries || []
    state.inboxCnt = d.count || 0
  } catch (e) { /* 后端不在则保持 */ }
  loaded.value = true
}
onMounted(refresh)

// 顶栏「✨ AI 梳理」快捷按钮（2026-11-10）：令牌消费——切页进来看 onMounted、
// 已在收件箱页靠 watch；consumed 防旧令牌重复弹面板。
let aiReqConsumed = 0
function consumeAiReq() {
  if (state.aiPanelReq > aiReqConsumed) {
    aiReqConsumed = state.aiPanelReq
    openSort("")
  }
}
onMounted(consumeAiReq)
watch(() => state.aiPanelReq, consumeAiReq)

// ---- 添加：系统选择器（多选）----
const picking = ref(false)
async function pickFiles() {
  picking.value = true
  try {
    const d = await apiGet("/api/pickfile?multi=1")
    const paths = (d.paths || []).filter(Boolean)
    if (!paths.length) return
    const r = await apiPost("/api/inbox", { action: "add_paths", paths })
    entries.value = r.entries || []
    state.inboxCnt = r.count || 0
    const bad = (r.results || []).filter(x => !x.ok)
    flash(bad.length ? `导入 ${paths.length - bad.length} 篇，失败 ${bad.length} 篇：${bad[0].error}` : `已导入 ${paths.length} 篇 ✓`)
  } catch (e) { alert("导入失败：" + e.message) }
  finally { picking.value = false }
}

// ---- 添加：拖拽（本地拦截，stopPropagation 防全局入库遮罩抢占）----
const dragDepth = ref(0)
const uploading = ref(false)
function hasFiles(e) { return [...(e.dataTransfer?.types || [])].includes("Files") }
function onDragEnter(e) { if (!hasFiles(e)) return; e.stopPropagation(); dragDepth.value++ }
function onDragOver(e) { if (!hasFiles(e)) return; e.stopPropagation(); e.preventDefault() }
function onDragLeave() { if (dragDepth.value > 0) dragDepth.value-- }
async function onDrop(e) {
  if (!hasFiles(e)) return
  e.stopPropagation(); e.preventDefault()
  dragDepth.value = 0
  const files = [...e.dataTransfer.files].filter(f => f.name.toLowerCase().endsWith(".pdf"))
  if (!files.length) { flash("只接收 PDF 文件"); return }
  uploading.value = true
  let ok = 0
  try {
    for (const f of files) {
      const dataURL = await new Promise((res, rej) => {
        const r = new FileReader()
        r.onload = () => res(r.result)
        r.onerror = rej
        r.readAsDataURL(f)
      })
      const r = await apiPost("/api/inbox", { action: "receive", name: f.name, dataURL })
      entries.value = r.entries || entries.value
      state.inboxCnt = r.count || 0
      ok++
    }
    flash(`已收进 ${ok}/${files.length} 篇，快速梳理完成`)
  } catch (err) { alert("导入失败：" + err.message) }
  finally { uploading.value = false }
}

// ---- 添加：手输 DOI ----
const doi = ref("")
const doiBusy = ref(false)
async function addDoi() {
  if (!doi.value.trim()) return
  doiBusy.value = true
  try {
    const r = await apiPost("/api/inbox", { action: "add_doi", doi: doi.value.trim() })
    entries.value = r.entries || []
    state.inboxCnt = r.count || 0
    doi.value = ""
    flash("已按 DOI 建档 ✓（PDF 可稍后补附）")
  } catch (e) { alert("建档失败：" + e.message) }
  finally { doiBusy.value = false }
}

// ---- 条目编辑（改动即存）----
async function patch(e, k, v) {
  try {
    const r = await apiPost("/api/inbox", { action: "update", id: e.id, patch: { [k]: v } })
    const i = entries.value.findIndex(x => x.id === e.id)
    if (i >= 0) entries.value[i] = r.entry
  } catch (err) { alert("保存失败：" + err.message) }
}

// ---- 打开/补附 PDF ----
async function openPdf(e) {
  try { await fetch("/open?path=" + encodeURIComponent("_文献收件箱/" + e.file)) }
  catch (err) { alert("打开失败：" + err.message) }
}
async function attach(e) {
  try {
    const d = await apiGet("/api/pickfile")
    if (!d.path) return
    const r = await apiPost("/api/inbox", { action: "attach", id: e.id, path: d.path })
    const i = entries.value.findIndex(x => x.id === e.id)
    if (i >= 0) entries.value[i] = r.entry
    flash("PDF 已附上 ✓")
  } catch (err) { alert("附 PDF 失败：" + err.message) }
}

// ---- 删除（confirm）----
async function remove(e) {
  if (!confirm(`删除收件箱条目「${(e.title || e.file || "").slice(0, 30)}」？\n（收件箱里的 PDF 一并删除；下载处的原件不受影响）`)) return
  try {
    const r = await apiPost("/api/inbox", { action: "remove", id: e.id })
    entries.value = r.entries || []
    state.inboxCnt = r.count || 0
  } catch (err) { alert("删除失败：" + err.message) }
}

// ---- AI 提示词（外部 AI 回退通路）----
const promptFor = ref("")   // 弹层里的提示词（单篇 id / "__all__"）
const promptText = ref("")
async function aiPrompt(id) {
  try {
    const d = await apiPost("/api/inbox", { action: "ai_prompt", ...(id ? { id } : {}) })
    promptText.value = d.prompt
    promptFor.value = id || "__all__"
  } catch (e) { alert("生成失败：" + e.message) }
}
async function copyPrompt() {
  try { await navigator.clipboard.writeText(promptText.value) }
  catch {
    const ta = document.createElement("textarea")
    ta.value = promptText.value
    document.body.appendChild(ta); ta.select()
    document.execCommand("copy"); ta.remove()
  }
  flash("提示词已复制——去 AI 会话粘贴即可开始详细梳理 ✓")
}

// ---- ✨ AI 梳理（软件内闭环，2026-11-09）----
const aiOpen = ref(false)   // AI 设置弹层（未配置时从梳理入口拉起）
const sortOpen = ref(false) // 梳理面板
const sortOne = ref("")     // 单篇梳理的条目 id（空=全部）
const sortDepth = ref("full")
const st = reactive({ running: false, jobs: [], total: 0, done: 0, started: "", finished: "", depth: "full" })
let pollT = null

async function openSort(id) {
  if (!state.aiCfg) await fetchAiCfg()
  if (!state.aiCfg?.configured) {
    aiOpen.value = true
    flash("请先配置 AI 的 Base URL 与模型（Key 只存本机）")
    return
  }
  sortOne.value = id || ""
  sortDepth.value = state.aiCfg.default_depth === "light" ? "light" : "full"
  sortOpen.value = true
  await pollSort()
  startPoll()
}
function startPoll() { stopPoll(); pollT = setInterval(pollSort, 1500) }
function stopPoll() { if (pollT) { clearInterval(pollT); pollT = null } }
onUnmounted(stopPoll)

async function pollSort() {
  try {
    const d = await apiGet("/api/ai/sort")
    Object.assign(st, d.status || {})
    if (!st.running && st.finished && st.total) {
      stopPoll()
      refresh()   // 核销后列表即时变化
      flash(`AI 梳理结束：成功 ${st.jobs.filter(j => j.ok).length}/${st.total}`)
    }
  } catch (e) { /* 短暂失败容忍，下轮再试 */ }
}

async function beginSort() {
  try {
    await apiPost("/api/ai/sort", { ...(sortOne.value ? { id: sortOne.value } : {}), depth: sortDepth.value })
    await pollSort()
    startPoll()
  } catch (e) { alert("启动失败：" + e.message) }
}
function closeSort() { sortOpen.value = false; if (!st.running) stopPoll() }

const SRC = { crossref: { t: "Crossref ✓", c: "ok" }, pdf: { t: "PDF 提取", c: "warn" }, manual: { t: "手动", c: "" } }
const msg = ref("")
function flash(t) { msg.value = t; setTimeout(() => { if (msg.value === t) msg.value = "" }, 3600) }
</script>

<template>
  <div class="inbox-wrap" @dragenter="onDragEnter" @dragover="onDragOver" @dragleave="onDragLeave" @drop="onDrop">
    <div class="i-head">
      <h1>📥 文献收件箱</h1>
      <span class="chip">{{ entries.length }} 篇待梳理</span>
      <span class="muted small">先快速梳理存档；写好分类提示后，复制提示词交给 AI 做详细梳理与归位</span>
      <span style="flex:1"></span>
      <button class="btn" :disabled="!entries.length" @click="openSort('')">✨ AI 梳理（全部）</button>
      <button class="btn ghost" :disabled="!entries.length" @click="aiPrompt('')">📋 外部 AI 提示词（全部）</button>
      <button class="btn ghost" :disabled="picking" @click="pickFiles">{{ picking ? "选择中…" : "📄 选择 PDF 导入（可多选）" }}</button>
    </div>

    <div class="i-add-doi">
      <span class="muted small">手输 DOI 建档</span>
      <input v-model="doi" class="inp grow" placeholder="10.1038/… （Crossref 权威题录，PDF 可稍后补附）"
             @keydown.enter.prevent="addDoi" />
      <button class="btn" :disabled="doiBusy || !doi.trim()" @click="addDoi">＋ 建档</button>
    </div>

    <div v-if="msg" class="i-msg">{{ msg }}</div>
    <div v-if="uploading" class="i-msg busy">正在接收拖入的 PDF…</div>
    <div v-if="dragDepth" class="i-dropzone">📥 松手收进收件箱（PDF 复制进来，不动原文件）</div>

    <div v-if="entries.length" class="i-list">
      <div v-for="e in entries" :key="e.id" class="i-card" :class="{ nofile: !e.file }">
        <div class="i-title-row">
          <input class="inp title" :value="e.title" placeholder="标题（可改，改动即存）"
                 @change="patch(e, 'title', $event.target.value)" />
          <span class="chip" :class="(SRC[e.source] || {}).c">{{ (SRC[e.source] || {}).t || e.source }}</span>
        </div>
        <div class="i-grid">
          <label>作者<input class="inp" :value="e.authors" placeholder="姓, 名; 姓, 名"
                 @change="patch(e, 'authors', $event.target.value)" /></label>
          <label>年份<input class="inp" :value="e.year" placeholder="2026"
                 @change="patch(e, 'year', $event.target.value)" /></label>
          <label>期刊<input class="inp" :value="e.journal" placeholder="期刊/会议"
                 @change="patch(e, 'journal', $event.target.value)" /></label>
          <label>DOI<input class="inp" :value="e.doi" placeholder="10.…"
                 @change="patch(e, 'doi', $event.target.value)" /></label>
        </div>
        <div class="i-hint-row">
          <label class="hint-lab">🎯 主题提示</label>
          <input class="inp grow" :value="e.hint" list="inbox-topics"
                 placeholder="告诉 AI 希望归入哪个主题（可从现有主题选，也可写新主题）"
                 @change="patch(e, 'hint', $event.target.value)" />
          <datalist id="inbox-topics">
            <option v-for="t in topics" :key="t" :value="t" />
          </datalist>
        </div>
        <textarea class="inp area" :value="e.note" rows="2"
                  placeholder="给 AI 的备注（如：重点看第 3 节的斜波数据；这篇和 05 主题的 VISAR 综述相关…）"
                  @change="patch(e, 'note', $event.target.value)"></textarea>
        <div class="i-foot">
          <span class="muted small">{{ e.file ? "📄 " + e.file : "未附 PDF" }} · 收进于 {{ e.created }}</span>
          <span style="flex:1"></span>
          <button v-if="e.file" class="btn ghost" title="打开收件箱里的 PDF" @click="openPdf(e)">👁 打开</button>
          <button v-else class="btn ghost" title="补附 PDF 文件" @click="attach(e)">📎 附 PDF</button>
          <button v-if="e.file" class="btn ghost" title="软件内 AI 归类挪库（需先配置 AI）" @click="openSort(e.id)">✨ 梳理</button>
          <button class="btn ghost" title="复制提示词给外部 AI 会话" @click="aiPrompt(e.id)">📋 提示词</button>
          <button class="btn ghost danger" @click="remove(e)">🗑</button>
        </div>
      </div>
    </div>
    <div v-else-if="loaded" class="i-empty">
      收件箱是空的 🍃<br />
      <span class="muted small">点上方按钮选 PDF、直接拖进本页、或手输 DOI 建档——像 Zotero 一样先把题录立起来</span>
    </div>

    <!-- AI 提示词弹层 -->
    <div v-if="promptFor" class="i-modal" @click.self="promptFor = ''">
      <div class="i-modal-card">
        <div class="i-modal-head">
          <b>📋 外部 AI 详细梳理提示词{{ promptFor === "__all__" ? `（全部 ${entries.length} 篇）` : "" }}</b>
          <span style="flex:1"></span>
          <button class="btn ghost" @click="promptFor = ''">✕</button>
        </div>
        <pre class="i-prompt">{{ promptText }}</pre>
        <div class="i-modal-foot">
          <span class="muted small">复制后粘贴到 AI 会话：AI 会写详解 md、把 PDF 挪到你提示的主题文件夹、登记总索引</span>
          <button class="btn" @click="copyPrompt">📋 复制提示词</button>
        </div>
      </div>
    </div>

    <!-- ✨ AI 梳理面板（软件内闭环） -->
    <div v-if="sortOpen" class="i-modal" @click.self="closeSort">
      <div class="i-modal-card sort-card">
        <div class="i-modal-head">
          <b>✨ AI 梳理{{ sortOne ? "（单篇）" : `（全部 ${entries.length} 篇）` }}</b>
          <span class="chip">{{ st.running ? `${st.done}/${st.total} 进行中` : (st.total ? "已结束" : "待开始") }}</span>
          <span style="flex:1"></span>
          <button class="btn ghost" @click="closeSort">✕</button>
        </div>
        <div class="sort-body">
          <div v-if="!st.running && !st.total" class="sort-depth">
            <span class="hint-lab">梳理深度：</span>
            <label><input type="radio" value="full" v-model="sortDepth" /> 完整（归类重命名挪库＋写详解＋全套登记）</label>
            <label><input type="radio" value="light" v-model="sortDepth" /> 轻量（不写详解）</label>
          </div>
          <div v-for="j in st.jobs" :key="j.id" class="sort-job" :class="{ done: j.ok === true, bad: j.ok === false }">
            <div class="sj-line">
              <span class="sj-dot">{{ j.ok === true ? "✓" : j.ok === false ? "✗" : "⋯" }}</span>
              <b class="sj-title">{{ j.title || j.file || j.id }}</b>
              <span v-if="j.ok === null && st.running" class="muted small">{{ j.stage }}</span>
              <span v-if="j.ok" class="chip ok" :title="j.pdf_name">{{ j.topic }} / {{ j.pdf_name }}</span>
            </div>
            <div v-if="j.error" class="sj-err">{{ j.error }}</div>
            <div v-if="j.ok && j.reason" class="sj-sub">归类理由：{{ j.reason }}</div>
            <div v-if="j.suggest_new_topic" class="sj-sub">💡 建议新开主题「{{ j.suggest_new_topic }}」（未自动创建，可在 hint 指定后手动建）</div>
            <div v-if="j.notes && j.notes.length" class="sj-sub">{{ j.notes.join("；") }}</div>
          </div>
        </div>
        <div class="i-modal-foot">
          <span class="muted small">{{ st.running ? "逐篇处理中，可关掉面板稍后回来看" : "PDF 将被重命名挪入主题文件夹，详解/索引/题录同步登记" }}</span>
          <span style="flex:1"></span>
          <button v-if="st.total && !st.running" class="btn" @click="refresh(); sortOpen = false">完成，关闭</button>
          <button v-else-if="!st.running" class="btn" @click="beginSort">开始梳理</button>
        </div>
      </div>
    </div>

    <AISettings :show="aiOpen" @close="aiOpen = false" @saved="fetchAiCfg()" />
  </div>
</template>

<style scoped>
.inbox-wrap { min-height: 100%; position: relative; padding: 4px 2px; }
.i-head { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }
.i-head h1 { font-size: 21px; margin: 0; }
.i-add-doi { display: flex; align-items: center; gap: 8px; margin-bottom: 12px;
  background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; padding: 8px 12px; flex-wrap: wrap; }
.grow { flex: 1; min-width: 200px; }
.i-msg { margin-bottom: 10px; padding: 8px 12px; border-radius: 10px; font-size: 13px;
  background: color-mix(in srgb, var(--primary) 12%, transparent); color: var(--primary); }
.i-msg.busy { font-style: italic; }
.i-dropzone { position: absolute; inset: 30px 10px; z-index: 5; border: 2px dashed var(--primary);
  border-radius: 16px; display: flex; align-items: center; justify-content: center;
  background: color-mix(in srgb, var(--primary) 10%, transparent);
  font-size: 16px; font-weight: 600; color: var(--primary); pointer-events: none; }
.i-list { display: flex; flex-direction: column; gap: 12px; }
.i-card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 14px;
  padding: 12px 14px; display: flex; flex-direction: column; gap: 9px; }
.i-card.nofile { border-style: dashed; }
.i-title-row { display: flex; gap: 8px; align-items: center; }
.i-grid { display: grid; grid-template-columns: 2.2fr 0.7fr 1.6fr 1.4fr; gap: 8px; }
.i-grid label { display: flex; flex-direction: column; gap: 3px; font-size: 11.5px; color: var(--text-2); }
.i-hint-row { display: flex; align-items: center; gap: 8px; }
.hint-lab { font-size: 12.5px; color: var(--primary); white-space: nowrap; font-weight: 600; }
.inp { background: var(--bg); color: var(--text); border: 1px solid var(--border);
  border-radius: 8px; padding: 6px 10px; font-size: 13px; }
.inp:focus { border-color: var(--primary); outline: none; }
.inp.title { font-size: 14.5px; font-weight: 600; flex: 1; }
.inp.area { width: 100%; box-sizing: border-box; resize: vertical; font-family: inherit; }
.chip { font-size: 11.5px; border-radius: 999px; padding: 2px 9px; white-space: nowrap;
  background: var(--bg); color: var(--text-2); border: 1px solid var(--border); }
.chip.ok { color: var(--ok, #4a8); border-color: transparent; background: color-mix(in srgb, #4a8 14%, transparent); }
.chip.warn { color: var(--primary); border-color: transparent; background: color-mix(in srgb, var(--primary) 12%, transparent); }
.i-foot { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.btn { background: var(--primary); color: #fff; border: none; border-radius: 9px;
  padding: 7px 14px; font-size: 13px; cursor: pointer; white-space: nowrap; }
.btn:hover { filter: brightness(1.06); }
.btn:disabled { opacity: .5; cursor: default; }
.btn.ghost { background: transparent; color: var(--text-2); border: 1px solid var(--border); }
.btn.ghost:hover { color: var(--primary); border-color: var(--primary); }
.btn.ghost.danger:hover { color: #d04; border-color: #d04; }
.i-empty { text-align: center; padding: 60px 0 40px; font-size: 16px; color: var(--text-2);
  background: var(--bg-card); border: 1px dashed var(--border); border-radius: 14px; }
.i-modal { position: fixed; inset: 0; z-index: 60; background: rgba(0,0,0,.4);
  display: flex; align-items: center; justify-content: center; padding: 24px; }
.i-modal-card { background: var(--bg-card); border: 1px solid var(--border); border-radius: 14px;
  width: min(720px, 94vw); max-height: 84vh; display: flex; flex-direction: column; }
.i-modal-head { display: flex; align-items: center; gap: 8px; padding: 12px 14px;
  border-bottom: 1px solid var(--border); }
.i-prompt { flex: 1; overflow: auto; margin: 0; padding: 14px; font-size: 12.5px;
  line-height: 1.65; white-space: pre-wrap; word-break: break-word; color: var(--text); }
.i-modal-foot { display: flex; align-items: center; gap: 10px; padding: 10px 14px;
  border-top: 1px solid var(--border); }
/* ✨ AI 梳理面板 */
.sort-card { width: min(760px, 94vw); }
.sort-body { flex: 1; overflow: auto; padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; }
.sort-depth { display: flex; align-items: center; gap: 14px; font-size: 13px; color: var(--text-2);
  padding: 6px 10px; background: var(--bg); border-radius: 10px; flex-wrap: wrap; }
.sort-depth label { display: flex; align-items: center; gap: 4px; cursor: pointer; }
.sort-job { border: 1px solid var(--border); border-radius: 10px; padding: 8px 12px;
  display: flex; flex-direction: column; gap: 4px; }
.sort-job.done { border-color: color-mix(in srgb, #4a8 45%, var(--border)); }
.sort-job.bad { border-color: color-mix(in srgb, #d04 50%, var(--border)); }
.sj-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.sj-dot { font-weight: 700; color: var(--primary); }
.sort-job.done .sj-dot { color: var(--ok, #4a8); }
.sort-job.bad .sj-dot { color: #d04; }
.sj-title { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 420px; }
.sj-err { font-size: 12.5px; color: #d04; word-break: break-all; }
.sj-sub { font-size: 12px; color: var(--text-2); word-break: break-all; }
</style>
