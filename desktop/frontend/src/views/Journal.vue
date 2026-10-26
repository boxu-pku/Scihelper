<script setup>
// Journal.vue — 探索笔记：列表 / 查看(marked 渲染) / 编辑(textarea+预览，乐观锁) / 新建 / 删除入回收站
import { computed, ref, onMounted } from "vue"
import { apiGet, apiPost } from "../api"

const loadScriptOnce = src => new Promise((ok, no) => {
  if (document.querySelector(`script[src="${src}"]`)) return ok()
  const s = document.createElement("script")
  s.src = src; s.onload = ok; s.onerror = () => no(new Error("加载失败: " + src))
  document.head.appendChild(s)
})

const topics = ref([])
const current = ref(null)      // { name, text, mtime }
const editing = ref(false)
const draft = ref("")
const baseMtime = ref("")
const searchQ = ref("")
const searchRes = ref(null)
const newTopic = ref("")
const status = ref("")

async function loadList() {
  topics.value = await apiGet("/api/journal")
}
onMounted(async () => {
  await loadList()
  try { await loadScriptOnce("/static/marked.min.js") } catch { /* 渲染降级纯文本 */ }
})

async function open(t) {
  const d = await apiGet("/api/journal/file?name=" + encodeURIComponent(t.file || t.name || t))
  if (d.error) { status.value = d.error; return }
  current.value = d
  editing.value = false
}
function mdHtml(text) {
  return window.marked ? window.marked.parse(text || "") : "<pre>" + text + "</pre>"
}
function startEdit() { draft.value = current.value.text; baseMtime.value = current.value.mtime; editing.value = true }
async function save(force = false) {
  try {
    const r = await apiPost("/api/journal/save",
      { name: current.value.name, text: draft.value, base_mtime: baseMtime.value, force })
    current.value.mtime = r.mtime; current.value.text = draft.value
    editing.value = false; status.value = "✓ 已保存"
    setTimeout(() => status.value = "", 1500)
    await loadList()
  } catch (e) {
    const d = e.payload || {}
    if (d.conflict) {
      if (confirm("内容已在别处被修改。确定覆盖保存？")) return save(true)
      current.value.text = d.text; current.value.mtime = d.mtime; editing.value = false
      return
    }
    status.value = "保存失败：" + e.message
  }
}
async function createTopic() {
  const t = newTopic.value.trim()
  if (!t) return
  await apiPost("/api/journal/create", { topic: t })
  newTopic.value = ""
  await loadList()
}
async function remove() {
  if (!current.value || !confirm("删除主题「" + current.value.name + "」？（移入回收站，附件随迁）")) return
  const r = await apiPost("/api/journal/delete", { name: current.value.name })
  status.value = r.ok === false ? "删除失败：" + (r.error || "") : "已移入回收站"
  current.value = null
  await loadList()
}
async function doSearch() {
  if (!searchQ.value.trim()) { searchRes.value = null; return }
  searchRes.value = await apiGet("/api/journal/search?q=" + encodeURIComponent(searchQ.value))
}
</script>

<template>
  <div class="jl">
    <aside class="jl-list card">
      <div class="jl-head">
        <h2>探索笔记</h2>
        <span class="chip">{{ topics.length }}</span>
      </div>
      <div class="jl-new">
        <input v-model="newTopic" placeholder="新主题…" @keydown.enter="createTopic" />
        <button class="small" @click="createTopic">建</button>
      </div>
      <div class="jl-search">
        <input v-model="searchQ" placeholder="检索笔记…" @keydown.enter="doSearch" />
      </div>
      <div v-if="searchRes" class="jl-sr muted small">命中 {{ searchRes.results.length }} 条</div>
      <div class="jl-items">
        <a v-for="t in topics" :key="t.file" class="jl-item"
           :class="{ on: current?.name === t.file }" @click="open(t)">
          <span class="ji-name">{{ t.title || t.file }}</span>
          <span class="muted small">{{ t.n_entries }}</span>
        </a>
      </div>
    </aside>

    <section class="jl-main">
      <div v-if="status" class="jl-status muted small">{{ status }}</div>
      <template v-if="current">
        <div class="jl-bar card">
          <b>{{ current.name }}</b>
          <span class="muted small">更新 {{ current.mtime }}</span>
          <span style="flex:1"></span>
          <button v-if="!editing" class="primary small" @click="startEdit">✎ 编辑</button>
          <template v-else>
            <button class="primary small" @click="save()">保存</button>
            <button class="small" @click="editing = false">取消</button>
          </template>
          <button class="ghost small" @click="remove">🗑 删除</button>
        </div>
        <div v-if="!editing" class="card jl-doc" v-html="mdHtml(current.text)"></div>
        <textarea v-else v-model="draft" class="jl-editor"></textarea>
      </template>
      <div v-else class="empty-box">左侧选择或新建主题</div>
    </section>
  </div>
</template>

<style scoped>
.jl { display: flex; gap: 14px; align-items: flex-start; }
.jl-list { width: 260px; flex-shrink: 0; padding: 12px; }
.jl-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.jl-head h2 { font-size: 15px; }
.jl-new, .jl-search { display: flex; gap: 6px; margin-bottom: 8px; }
.jl-new input, .jl-search input { flex: 1; }
.jl-items { display: flex; flex-direction: column; gap: 2px; max-height: 60vh; overflow: auto; }
.jl-item { display: flex; justify-content: space-between; gap: 8px; padding: 6px 8px; border-radius: var(--radius-s);
  font-size: 13px; color: var(--text-2); cursor: pointer; }
.jl-item:hover { background: var(--bg-hover); }
.jl-item.on { background: var(--primary-soft); color: var(--primary); font-weight: 600; }
.ji-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.jl-main { flex: 1; min-width: 0; }
.jl-status { margin-bottom: 8px; }
.jl-bar { display: flex; align-items: center; gap: 10px; padding: 10px 14px; margin-bottom: 10px; }
.jl-doc { padding: 18px 22px; font-size: 13.5px; line-height: 1.75; }
.jl-doc :deep(h1) { font-size: 18px; margin: 14px 0 8px; }
.jl-doc :deep(h2) { font-size: 15.5px; margin: 12px 0 6px; }
.jl-doc :deep(p) { margin: 6px 0; }
.jl-doc :deep(img) { max-width: 100%; border-radius: var(--radius-s); }
.jl-doc :deep(code) { font-family: var(--font-mono); background: var(--bg-soft); padding: 1px 5px; border-radius: 4px; font-size: 12px; }
.jl-editor { width: 100%; min-height: 60vh; font-family: var(--font-mono); font-size: 13px; padding: 14px;
  border: 1px solid var(--border-strong); border-radius: var(--radius); background: var(--bg-card); color: var(--text); resize: vertical; }
</style>
