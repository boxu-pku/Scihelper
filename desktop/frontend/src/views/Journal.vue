<script setup>
// Journal.vue — 探索笔记（2026-11-02 五轮：极简笔记页 + 侧栏管理增强）
// 侧栏贴左（库侧栏整页隐藏、顶栏保留）；一键新建免标题（首存按 H1 自动落名）；
// 侧栏三视图：目录（标签分组折叠）/时间线/逻辑图谱（共享标签力导图）。
// 编辑器：TipTap 所见即所得（粘贴截图/数学/表格），1s 防抖自动保存+乐观锁。
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue"
import { Editor } from "@tiptap/core"
import StarterKit from "@tiptap/starter-kit"
import Image from "@tiptap/extension-image"
import { Table, TableRow, TableHeader, TableCell } from "@tiptap/extension-table"
import Link from "@tiptap/extension-link"
import Placeholder from "@tiptap/extension-placeholder"
import { Mathematics } from "@tiptap/extension-mathematics"
import { Markdown } from "tiptap-markdown"
import "katex/dist/katex.min.css"
import { apiGet, apiPost } from "../api"
import { state } from "../store"
import { loadMarked } from "../mdview"
import { sourceLink } from "../pdfExcerpts"

// ---- 列表 ----
const topics = ref([])
const current = ref(null)          // { name, text, mtime }
const baseMtime = ref("")
const estatus = ref("")
const exporting = ref(false)
const exportStatus = ref("")
const searchQ = ref("")
const searchRes = ref(null)

// 侧栏视图：目录（标签分组）/ 时间线 / 图谱
const lmode = ref("dir")
const openFolders = ref(new Set())   // 折叠的分组名

// ---- 分类目录：标签分组（一篇笔记可出现在多个标签组；无标签进「未分类」）----
const tagGroups = computed(() => {
  const byTag = new Map()
  for (const t of topics.value) {
    const tags = t.tags || []
    if (!tags.length) {
      if (!byTag.has("__none__")) byTag.set("__none__", { name: "未分类", items: [] })
      byTag.get("__none__").items.push(t)
      continue
    }
    for (const tag of tags) {
      if (!byTag.has(tag)) byTag.set(tag, { name: tag, items: [] })
      byTag.get(tag).items.push(t)
    }
  }
  // 标签多的组在前，未分类垫底
  const arr = [...byTag.values()].sort((a, b) => b.items.length - a.items.length)
  arr.sort((a, b) => (a.name === "未分类") - (b.name === "未分类"))
  return arr
})
function toggleFolder(name) {
  const s = new Set(openFolders.value)
  s.has(name) ? s.delete(name) : s.add(name)
  openFolders.value = s
}

async function loadList() {
  topics.value = await apiGet("/api/journal")
}

// ---- 时间线 ----
const tl = ref([])
async function loadTimeline() {
  try { tl.value = await apiGet("/api/journal/timeline") } catch { tl.value = [] }
}

// ---- 图谱（共享标签力导图，手卷 canvas）----
const graphRef = ref(null)
let graphAnim = null
let graphNodes = []
async function drawGraph() {
  await nextTick()
  const cv = graphRef.value
  if (!cv) return
  const list = topics.value
  // 节点
  const nodes = list.map((t, i) => ({
    id: t.file, title: t.title || t.file.replace(/\.md$/, ""),
    tags: t.tags || [], n: t.n_entries || 1,
    x: 160 + 100 * Math.cos(i / list.length * 6.28), y: 130 + 90 * Math.sin(i / list.length * 6.28),
    vx: 0, vy: 0,
  }))
  // 边：共享标签
  const edges = []
  for (let i = 0; i < nodes.length; i++)
    for (let j = i + 1; j < nodes.length; j++) {
      const shared = nodes[i].tags.filter(t => nodes[j].tags.includes(t))
      if (shared.length) edges.push({ a: i, b: j, w: shared.length, label: shared[0] })
    }
  graphNodes = nodes
  const ctx = cv.getContext("2d")
  const W = cv.width, H = cv.height
  // 力导迭代
  function tick(steps) {
    for (let s = 0; s < steps; s++) {
      for (const n of nodes) { n.vx *= 0.85; n.vy *= 0.85 }
      for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
        const a = nodes[i], b = nodes[j]
        let dx = b.x - a.x, dy = b.y - a.y
        let d2 = dx * dx + dy * dy + 40
        let rep = 900 / d2
        dx *= rep; dy *= rep
        a.vx -= dx; a.vy -= dy; b.vx += dx; b.vy += dy
      }
      for (const e of edges) {
        const a = nodes[e.a], b = nodes[e.b]
        let dx = b.x - a.x, dy = b.y - a.y
        const d = Math.hypot(dx, dy) || 1
        const f = (d - 110) * 0.012 * e.w
        dx = dx / d * f; dy = dy / d * f
        a.vx += dx; a.vy += dy; b.vx -= dx; b.vy -= dy
      }
      // 向心弱引力防飘出
      for (const n of nodes) { n.vx += (W / 2 - n.x) * 0.003; n.vy += (H / 2 - n.y) * 0.003 }
      for (const n of nodes) { n.x += n.vx; n.y += n.vy }
    }
    render()
  }
  function render() {
    ctx.clearRect(0, 0, W, H)
    const cs = getComputedStyle(document.documentElement)
    const lineC = cs.getPropertyValue("--border").trim() || "#ccc"
    const textC = cs.getPropertyValue("--text").trim() || "#333"
    const acc = cs.getPropertyValue("--primary").trim() || "#d98a4f"
    ctx.lineWidth = 1.4
    ctx.strokeStyle = lineC
    for (const e of edges) {
      const a = nodes[e.a], b = nodes[e.b]
      ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke()
      // 边中点标签（首个共享标签）
      ctx.font = "10px sans-serif"; ctx.fillStyle = lineC
      ctx.fillText(e.label, (a.x + b.x) / 2 + 3, (a.y + b.y) / 2 - 3)
    }
    for (const n of nodes) {
      const r = 14 + Math.min(10, n.n)
      ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, 6.29)
      ctx.fillStyle = acc; ctx.globalAlpha = 0.9; ctx.fill()
      ctx.globalAlpha = 1
      ctx.fillStyle = "#fff"; ctx.font = "bold 11px sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle"
      ctx.fillText(String(n.n), n.x, n.y)
      ctx.fillStyle = textC; ctx.font = "11px sans-serif"; ctx.textBaseline = "top"
      ctx.fillText(n.title.slice(0, 10), n.x, n.y + r + 3)
    }
  }
  // 点击命中 → 打开
  cv.onclick = ev => {
    const rct = cv.getBoundingClientRect()
    const x = (ev.clientX - rct.left) * (cv.width / rct.width)
    const y = (ev.clientY - rct.top) * (cv.height / rct.height)
    const hit = nodes.find(n => Math.hypot(n.x - x, n.y - y) < 14 + Math.min(10, n.n) + 6)
    if (hit) open({ file: hit.id })
  }
  // 逐步收敛动画
  cancelAnimationFrame(graphAnim)
  let done = 0
  function loop() { tick(2); if (done++ < 90) graphAnim = requestAnimationFrame(loop) }
  loop()
}

// ---- 编辑器（TipTap，同 ResearchNotebook 的 ResearchRichEditor 引擎）----
let ed = null
let saveTimer = null
let dirty = false
let saving = null
let opening = 0
const conflict = ref(false)
const wordCount = ref(0)
const charCount = ref(0)

function destroyEditor() {
  if (ed) { try { ed.destroy() } catch { } ed = null }
  dirty = false
}

function currentMd() {
  if (!ed) return ""
  // 画布内图片走 /jimg 代理显示；存盘前还原为原文路径（防双重代理 404）
  return ed.storage.markdown.getMarkdown()
    .replace(/!\[([^\]]*)\]\(([^)]+)\)/g, (m, alt, p) => {
      if (p.includes("/jimg/?path=")) {
        const raw = decodeURIComponent(p.split("/jimg/?path=")[1].split("&")[0])
        return `![${alt}](${raw})`
      }
      return m
    })
}

async function persistEdit(force = false) {
  if (!ed || !current.value) return
  const docAtSave = ed.state.doc
  const text = currentMd()
  const nameAtSave = current.value.name      // 快照：响应到达时可能已切走（子agent校验P2）
  try {
    const r = await apiPost("/api/journal/save",
      { name: nameAtSave, text, base_mtime: baseMtime.value, force })
    if (current.value?.name !== nameAtSave) return   // 已切笔记：不写回状态
    current.value.mtime = r.mtime
    current.value.text = text
    baseMtime.value = r.mtime
    dirty = !!ed && ed.state.doc !== docAtSave
    conflict.value = false
    estatus.value = dirty ? "未保存…" : "✓ 已保存 " + new Date().toLocaleTimeString()
    if (dirty) { clearTimeout(saveTimer); saveTimer = setTimeout(doSave, 1000) }
    // 未命名首存：按首个 H1 自动落名（附件目录随迁）
    if (nameAtSave.startsWith("未命名_")) {
      const h1 = text.split("\n").map(l => l.trim()).find(l => l.startsWith("# "))
      if (h1) {
        const title = h1.replace(/^#+\s*/, "").trim().slice(0, 60)   // 剥全部前导 # 与空格
        if (title) {
          const rr = await apiPost("/api/journal/rename-file", { name: nameAtSave, title })
          if (rr.ok && rr.file && rr.file !== nameAtSave) {
            current.value.name = rr.file
            history.replaceState(history.state, "", "#/journal/" + encodeURIComponent(rr.file))
            await loadList()
          }
        }
      }
    }
  } catch (e) {
    const d = e.payload || {}
    if (d.conflict) {
      if (confirm("内容已在别处被修改。确定覆盖保存？（原文已自动备份到 探索笔记/.备份/）")) {
        baseMtime.value = d.mtime
        return persistEdit(true)
      }
      estatus.value = "草稿已保留，磁盘上的笔记有更新。"
      conflict.value = true
      return
    }
    estatus.value = "保存失败：" + e.message + "（将重试）"
    saveTimer = setTimeout(doSave, 3000)
  }
}
function doSave() {
  if (!saving) saving = persistEdit().finally(() => { saving = null })
  return saving
}
async function flushSave() {
  clearTimeout(saveTimer)
  if (saving) await saving
  if (dirty && ed) await doSave()
  return !dirty
}

async function exportBundle() {
  if (exporting.value || !current.value) return
  const note = current.value
  exporting.value = true
  exportStatus.value = ""
  try {
    if (!await flushSave() || current.value !== note) return
    const out = await apiPost("/api/journal/export?name=" + encodeURIComponent(note.name))
    if (current.value === note) {
      exportStatus.value = "已保存到 文献库浏览器/导出/" + out.file + "（" + out.images + " 张本机图片）"
      if (out.remote_images) exportStatus.value += "，另有 " + out.remote_images + " 张网络图片沿用原链接"
    }
  } catch (err) { if (current.value === note) exportStatus.value = err.message }
  finally { exporting.value = false }
}

// 图片引用路径：画布内走 /jimg 代理显示；存盘还原原文路径（老机制）
const jImgUrl = p => "/jimg/?path=" + encodeURIComponent(p)
function mdToHtml(md) {
  if (!window.marked) return "<pre>" + String(md || "") + "</pre>"
  let html = window.marked.parse(String(md || ""))
  html = html.replace(/(<img[^>]*src=")([^"]+)(")/g, (m, a, p, b) => {
    const t = p.trim()
    if (/^(https?:|data:|#|\/)/.test(t)) return m
    let raw = t
    try { raw = decodeURIComponent(t) } catch { /* 裸 % 保留 */ }
    return a + jImgUrl(raw) + b
  })
  return html
}

async function mountEditor() {
  await nextTick()
  const el = document.getElementById("jr-editor")
  if (!el) return
  destroyEditor()
  await loadMarked()
  if (!el.isConnected) return
  ed = new Editor({
    element: el,
    extensions: [
      StarterKit.configure({ link: false }),
      Image,
      Table.configure({ resizable: true }),
      TableRow, TableHeader, TableCell,
      Link.configure({ openOnClick: false }),
      Placeholder.configure({ placeholder: "写点什么…（第一行写 # 标题；支持 Markdown、$公式$、直接粘贴截图）" }),
      Mathematics,
      Markdown,
    ],
    content: mdToHtml(current.value?.text || ""),
    editorProps: {
      handleDOMEvents: {
        click(_view, event) {
          const href = event.target.closest?.("a")?.getAttribute("href") || ""
          if (!sourceLink.test(href)) return false
          event.preventDefault()
          flushSave().then(saved => { if (saved) location.hash = href })
          return true
        },
      },
      handlePaste(_view, event) {
        const items = [...((event.clipboardData && event.clipboardData.items) || [])]
        const imgItem = items.find(i => i.type && i.type.startsWith("image/"))
        if (imgItem) {
          const f = imgItem.getAsFile()
          const reader = new FileReader()
          reader.onload = async () => {
            try {
              const r = await apiPost("/api/journal/paste-image", { name: current.value.name, dataURL: reader.result })
              if (r.ok && r.path) ed.chain().focus().setImage({ src: jImgUrl(r.path), alt: "截图" }).run()
              else alert("截图保存失败：" + (r.error || "未知错误"))
            } catch (e) { alert("截图保存失败：" + e.message) }
          }
          reader.readAsDataURL(f)
          return true
        }
        // 粘贴本机图片路径 → 转图片引用
        const text = (event.clipboardData && event.clipboardData.getData("text/plain")) || ""
        const m = text.trim().match(/^"?(.+?\.(?:png|jpe?g|gif|webp|bmp|svg))"?$/i)
        if (m && /^[A-Za-z]:[\\/]/.test(m[1])) {
          ed.chain().focus().setImage({ src: jImgUrl(m[1].replace(/\\/g, "/")), alt: "图片" }).run()
          return true
        }
        return false
      },
    },
    onUpdate: () => {
      dirty = true
      const t = currentMd()
      charCount.value = t.length
      wordCount.value = t.trim() ? t.trim().split(/\s+/).length : 0
      estatus.value = "未保存…"
      clearTimeout(saveTimer)
      saveTimer = setTimeout(doSave, 1000)
    },
  })
  // 切换笔记时外层阅读区域会复用。先回到页首，再让新笔记可直接输入。
  el.closest("main.content")?.scrollTo({ top: 0 })
  ed.commands.focus("start", { scrollIntoView: false })
  // Ctrl+S 立即保存
  el.addEventListener("keydown", e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      e.preventDefault(); flushSave()
    }
  }, true)
  const t = current.value?.text || ""
  charCount.value = t.length
  wordCount.value = t.trim() ? t.trim().split(/\s+/).length : 0
  estatus.value = ""
}

async function open(t) {
  const token = ++opening
  if (!await flushSave()) return
  const d = await apiGet("/api/journal/file?name=" + encodeURIComponent(t.file || t.name || t))
  if (token !== opening) return
  if (d.error) { estatus.value = d.error; return }
  destroyEditor()
  conflict.value = false
  current.value = d
  exportStatus.value = ""
  baseMtime.value = d.mtime
  history.replaceState(history.state, "", "#/journal/" + encodeURIComponent(d.name))
  await mountEditor()
}
function reloadConflict() {
  if (confirm("重新加载会放弃当前草稿。是否加载磁盘上的最新笔记？")) {
    dirty = false
    open(current.value.name)
  }
}

// 一键新建免标题：未命名文件直开编辑，用户自己写标题（首存按 H1 落名）
async function createNote() {
  try {
    const now = new Date()
    const pad = n => String(n).padStart(2, "0")
    const name = `未命名_${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}`
    const r = await apiPost("/api/journal/create", { topic: name, blank: true })   // 空白文件：标题行由用户自己写
    await loadList()
    if (r?.file) await open({ file: r.file })
  } catch (e) { estatus.value = "新建失败：" + e.message }
}

async function remove() {
  if (!current.value) return
  if (!confirm("删除笔记「" + current.value.name + "」？（移入回收站，附件随迁）")) return
  await flushSave()
  const r = await apiPost("/api/journal/delete", { name: current.value.name })
  estatus.value = r.ok === false ? "删除失败：" + (r.error || "") : "已移入回收站"
  current.value = null
  destroyEditor()
  await loadList()
}

async function doSearch() {
  if (!searchQ.value.trim()) { searchRes.value = null; return }
  searchRes.value = await apiGet("/api/journal/search?q=" + encodeURIComponent(searchQ.value))
}

function switchMode(m) {
  lmode.value = m
  if (m === "timeline") loadTimeline()
  if (m === "graph") drawGraph()
}
watch(topics, () => { if (lmode.value === "graph") drawGraph() })

// ---- 工具栏命令 ----
function cmd(name) {
  if (!ed) return
  const c = ed.chain().focus()
  const map = {
    undo: () => c.undo().run(), redo: () => c.redo().run(),
    bold: () => c.toggleBold().run(), italic: () => c.toggleItalic().run(), strike: () => c.toggleStrike().run(),
    h1: () => c.toggleHeading({ level: 1 }).run(), h2: () => c.toggleHeading({ level: 2 }).run(),
    h3: () => c.toggleHeading({ level: 3 }).run(),
    bullet: () => c.toggleBulletList().run(), ordered: () => c.toggleOrderedList().run(),
    task: () => c.toggleTaskList().run(), quote: () => c.toggleBlockquote().run(),
    code: () => c.toggleCodeBlock().run(),
    table: () => c.insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run(),
    math: () => c.insertContent("$$ \n$$").run(),
    link: () => {
      const url = prompt("链接地址：")
      if (url) c.setLink({ href: url }).run()
    },
    clear: () => c.unsetAllMarks().clearNodes().run(),
  }
  map[name]?.()
}

onMounted(async () => {
  state.hideNav = true     // 本页隐藏库侧栏（顶栏保留）
  await loadList()
  const t = topics.value.find(item => item.file === state.route.id) || topics.value[0]
  if (t) await open(t)
})
onUnmounted(() => { opening++; flushSave(); destroyEditor(); state.hideNav = false })
</script>

<template>
  <div class="jn">
    <!-- 左：笔记管理侧栏（贴左、加宽；库侧栏整页隐藏） -->
    <aside class="jn-list card">
      <div class="jn-head">
        <h2>探索笔记</h2>
        <span class="chip">{{ topics.length }}</span>
      </div>
      <button class="jn-create" title="直接新建并开始写（标题在文档第一行写）" @click="createNote">＋ 新建笔记</button>
      <div class="jn-search">
        <input v-model="searchQ" placeholder="检索笔记…" @keydown.enter="doSearch" />
        <button v-if="searchRes" class="small ghost" @click="searchRes = null; searchQ = ''">✕</button>
      </div>
      <div v-if="searchRes" class="jn-sr">
        <div class="muted small" style="margin-bottom:4px">命中 {{ searchRes.results.length }} 条</div>
        <a v-for="(r, i) in searchRes.results" :key="i" class="jn-hit" @click="open({ file: r.file })">
          <b>{{ r.title }}</b>
          <span class="muted small">{{ r.topic }} · {{ r.date }}</span>
          <span class="small">{{ r.snippet }}</span>
        </a>
      </div>
      <!-- 三视图切换 -->
      <div class="jn-modes">
        <button class="jn-mode" :class="{ on: lmode === 'dir' }" @click="switchMode('dir')">📁 目录</button>
        <button class="jn-mode" :class="{ on: lmode === 'timeline' }" @click="switchMode('timeline')">🕒 时间线</button>
        <button class="jn-mode" :class="{ on: lmode === 'graph' }" @click="switchMode('graph')">🕸 图谱</button>
      </div>

      <!-- 目录：标签分组折叠 -->
      <div v-if="lmode === 'dir'" class="jn-groups">
        <div v-for="g in tagGroups" :key="g.name" class="jn-group">
          <div class="jn-folder" @click="toggleFolder(g.name)">
            <span class="jn-fold-ic">{{ openFolders.has(g.name) ? "▸" : "▾" }}</span>
            {{ g.name === "未分类" ? g.name : "#" + g.name }}
            <span class="muted small">{{ g.items.length }}</span>
          </div>
          <div v-if="!openFolders.has(g.name)" class="jn-gitems">
            <a v-for="t in g.items" :key="g.name + t.file" class="jn-item"
               :class="{ on: current?.name === t.file }" @click="open(t)">
              <span class="ji-name">{{ t.title || t.file }}</span>
              <span class="muted small">{{ t.mtime?.slice(5) }}</span>
            </a>
          </div>
        </div>
        <div v-if="!topics.length" class="muted small" style="padding:8px">暂无笔记，点上方新建</div>
      </div>

      <!-- 时间线 -->
      <div v-else-if="lmode === 'timeline'" class="jn-tl">
        <a v-for="(e, i) in tl" :key="i" class="jn-tl-item" @click="open({ file: e.file })">
          <span class="jn-tl-date muted small">{{ (e.date || "").slice(5) }} {{ e.time || "" }}</span>
          <span class="jn-tl-title">{{ e.ai ? "〔AI〕" : "" }}{{ e.title }}</span>
          <span class="jn-tl-topic small">{{ e.topic }}</span>
          <span v-if="e.snippet" class="jn-tl-sn muted small">{{ e.snippet }}</span>
        </a>
        <div v-if="!tl.length" class="muted small" style="padding:8px">时间线为空</div>
      </div>

      <!-- 图谱 -->
      <div v-else class="jn-graph">
        <canvas ref="graphRef" width="320" height="300"></canvas>
        <div class="muted small" style="padding:6px 2px">共享标签连线 · 节点大小=条目数 · 点击打开</div>
      </div>
    </aside>

    <!-- 右：编辑器 -->
    <section class="jn-main">
      <template v-if="current">
        <div class="jn-bar card">
          <b>{{ current.name }}</b>
          <span class="muted small">{{ wordCount }} 词 · {{ charCount }} 字符</span>
          <span class="muted small">更新 {{ current.mtime }}</span>
          <span v-if="estatus" class="jn-status muted small">{{ estatus }}</span>
          <button v-if="conflict" class="ghost small" @click="reloadConflict">加载磁盘版本</button>
          <span style="flex:1"></span>
          <button class="small" :disabled="exporting" @click="exportBundle">{{ exporting ? '正在导出…' : '导出带图笔记 ZIP' }}</button>
          <button class="ghost small" @click="remove">🗑 删除</button>
        </div>
        <p v-if="exportStatus" class="muted small" role="status">{{ exportStatus }}</p>
        <div class="jn-toolbar card">
          <button title="撤销" @click="cmd('undo')">↶</button>
          <button title="重做" @click="cmd('redo')">↷</button>
          <span class="jn-sep"></span>
          <button title="加粗 (Ctrl+B)" @click="cmd('bold')"><b>B</b></button>
          <button title="斜体 (Ctrl+I)" @click="cmd('italic')"><i>I</i></button>
          <button title="删除线" @click="cmd('strike')"><s>S</s></button>
          <span class="jn-sep"></span>
          <button title="一级标题" @click="cmd('h1')">H1</button>
          <button title="二级标题" @click="cmd('h2')">H2</button>
          <button title="三级标题" @click="cmd('h3')">H3</button>
          <span class="jn-sep"></span>
          <button title="无序列表" @click="cmd('bullet')">• 列表</button>
          <button title="有序列表" @click="cmd('ordered')">1. 列表</button>
          <button title="任务清单" @click="cmd('task')">☑ 任务</button>
          <button title="引用" @click="cmd('quote')">❝</button>
          <button title="代码块" @click="cmd('code')">{ }</button>
          <span class="jn-sep"></span>
          <button title="插入表格" @click="cmd('table')">▦ 表格</button>
          <button title="插入公式块" @click="cmd('math')">∑ 公式</button>
          <button title="插入链接" @click="cmd('link')">🔗 链接</button>
          <span class="jn-sep"></span>
          <button title="清除格式" @click="cmd('clear')">⌫ 清格式</button>
        </div>
        <div id="jr-editor" class="jn-editor card"></div>
      </template>
      <div v-else class="empty-box">左侧选择或新建一篇笔记</div>
    </section>
  </div>
</template>

<style scoped>
.jn { display: flex; gap: 14px; align-items: flex-start; }
.jn-list { width: 300px; flex-shrink: 0; padding: 12px; }
.jn-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.jn-head h2 { font-size: 15px; }
.jn-create { width: 100%; margin-bottom: 8px; padding: 8px 10px; font-size: 13px; font-weight: 600;
  border: 1px dashed var(--primary); color: var(--primary); background: var(--primary-soft);
  border-radius: var(--radius-s); cursor: pointer; }
.jn-create:hover { filter: brightness(.97); }
.jn-search { display: flex; gap: 6px; margin-bottom: 8px; }
.jn-search input { flex: 1; min-width: 0; }
.jn-modes { display: flex; gap: 5px; margin-bottom: 8px; }
.jn-mode { flex: 1; border: 1px solid var(--border); background: var(--bg-card); color: var(--text-3);
  border-radius: 999px; padding: 3px 0; font-size: 12px; cursor: pointer; }
.jn-mode.on { background: var(--primary-soft); color: var(--primary); border-color: var(--primary); font-weight: 600; }
.jn-groups { display: flex; flex-direction: column; gap: 3px; max-height: 62vh; overflow-y: auto; }
.jn-folder { display: flex; align-items: center; gap: 6px; padding: 5px 6px; font-size: 12.5px;
  color: var(--text-2); cursor: pointer; border-radius: var(--radius-s); font-weight: 600; }
.jn-folder:hover { background: var(--bg-hover); color: var(--primary); }
.jn-fold-ic { color: var(--text-3); width: 12px; }
.jn-gitems { display: flex; flex-direction: column; gap: 1px; margin-left: 14px; }
.jn-item { display: flex; justify-content: space-between; gap: 8px; padding: 5px 8px; border-radius: var(--radius-s);
  font-size: 13px; color: var(--text-2); cursor: pointer; }
.jn-item:hover { background: var(--bg-hover); }
.jn-item.on { background: var(--primary-soft); color: var(--primary); font-weight: 600; }
.ji-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.jn-sr { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }
.jn-hit { display: flex; flex-direction: column; gap: 1px; padding: 5px 8px; border-radius: var(--radius-s);
  background: var(--bg-soft); cursor: pointer; overflow: hidden; }
.jn-hit:hover { background: var(--bg-hover); }
.jn-hit b { font-size: 12.5px; color: var(--text); }
.jn-hit .small { font-size: 11.5px; color: var(--text-3); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.jn-tl { display: flex; flex-direction: column; gap: 6px; max-height: 62vh; overflow-y: auto; }
.jn-tl-item { display: flex; flex-direction: column; gap: 2px; padding: 7px 9px; border-left: 3px solid var(--border);
  border-radius: var(--radius-s); cursor: pointer; background: var(--bg-soft); }
.jn-tl-item:hover { background: var(--bg-hover); border-left-color: var(--primary); }
.jn-tl-date { font-variant-numeric: tabular-nums; }
.jn-tl-title { font-size: 13px; color: var(--text); font-weight: 600; }
.jn-tl-topic { color: var(--primary); font-size: 11.5px; }
.jn-tl-sn { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.jn-graph canvas { width: 100%; border-radius: var(--radius-s); background: var(--bg-soft); cursor: pointer; }

.jn-main { flex: 1; min-width: 0; }
.jn-bar { display: flex; align-items: center; gap: 10px; padding: 10px 14px; margin-bottom: 8px; flex-wrap: wrap; }
.jn-status { flex: 0 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.jn-toolbar { display: flex; align-items: center; gap: 3px; padding: 6px 10px; margin-bottom: 8px; flex-wrap: wrap; }
.jn-toolbar button { background: transparent; border: none; color: var(--text-2); font-size: 12.5px;
  padding: 4px 8px; border-radius: 6px; cursor: pointer; }
.jn-toolbar button:hover { background: var(--bg-hover); color: var(--primary); }
.jn-sep { width: 1px; height: 18px; background: var(--border); margin: 0 3px; }
.jn-editor { padding: 14px 18px; min-height: calc(100vh - 330px); font-size: 13.5px; line-height: 1.75; }
.jn-editor :deep(.ProseMirror) { outline: none; min-height: calc(100vh - 380px); }
.jn-editor :deep(.ProseMirror p) { margin: 5px 0; }
.jn-editor :deep(.ProseMirror img) { max-width: 100%; border-radius: var(--radius-s); }
.jn-editor :deep(.ProseMirror h1) { font-size: 19px; margin: 14px 0 8px; }
.jn-editor :deep(.ProseMirror h2) { font-size: 16.5px; margin: 12px 0 6px; }
.jn-editor :deep(.ProseMirror h3) { font-size: 15px; margin: 10px 0 5px; }
.jn-editor :deep(.ProseMirror code) { font-family: var(--font-mono); background: var(--bg-soft);
  padding: 1px 5px; border-radius: 4px; font-size: 12px; }
.jn-editor :deep(.ProseMirror pre) { background: var(--bg-soft); padding: 10px 14px; border-radius: 8px; overflow-x: auto; }
.jn-editor :deep(.ProseMirror pre code) { background: transparent; padding: 0; }
.jn-editor :deep(.ProseMirror blockquote) { border-left: 3px solid var(--border-strong); padding-left: 12px;
  color: var(--text-2); margin: 8px 0; }
.jn-editor :deep(.ProseMirror table) { border-collapse: collapse; margin: 10px 0; }
.jn-editor :deep(.ProseMirror th), .jn-editor :deep(.ProseMirror td) { border: 1px solid var(--border); padding: 5px 10px; }
.jn-editor :deep(.ProseMirror th) { background: var(--bg-soft); }
.jn-editor :deep(.ProseMirror ul[data-type="taskList"]) { list-style: none; padding-left: 4px; }
.jn-editor :deep(.ProseMirror p.is-editor-empty:first-child::before) { color: var(--text-3);
  content: attr(data-placeholder); float: left; height: 0; pointer-events: none; }
.jn-editor :deep(.katex-display) { margin: 10px 0; }
</style>
