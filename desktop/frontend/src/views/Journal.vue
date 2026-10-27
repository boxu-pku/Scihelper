<script setup>
// Journal.vue — 探索笔记：列表 / 查看(marked+图片代理+@文献) / 编辑(Vditor 即时渲染) / 回收站
// 2026-10-27 编辑器全面升级（对标 Typora/Obsidian Live Preview，老版验证过的 Vditor 配置）：
// IR 即时渲染（无分屏）+ 工具栏 + KaTeX 公式 + 停止输入 1s 自动保存（乐观锁）+
// Ctrl+S 立即保存 + 粘贴截图落盘附件 + 粘贴本地图片路径转引用 + 字数统计 + 全屏
import { computed, ref, nextTick, onUnmounted, onMounted } from "vue"
import { apiGet, apiPost } from "../api"
import { state, setUi } from "../store"

const topics = ref([])
const current = ref(null)      // { name, text, mtime }
const editing = ref(false)
const baseMtime = ref("")
const searchQ = ref("")
const searchRes = ref(null)
const newTopic = ref("")
const estatus = ref("")

// 列表折叠（持久化到后端 ui.jlCollapsed——桌面 localStorage 不可靠）
const listCollapsed = ref(state.ui?.jlCollapsed === "1")
function toggleList() {
  listCollapsed.value = !listCollapsed.value
  setUi({ jlCollapsed: listCollapsed.value ? "1" : "" })
}

// 目录导航（TOC）：查看态从 markdown 标题行生成，点击滚动定位、滚动跟随高亮
const toc = computed(() => {
  if (editing.value || !current.value) return []
  const out = []
  String(current.value.text || "").split("\n").forEach(line => {
    const m = line.match(/^(#{1,6})\s+(.+)/)
    if (m) out.push({ level: m[1].length, text: m[2].trim().slice(0, 46) })
  })
  return out
})
const activeToc = ref(-1)
function tagHeadings() {
  const doc = document.querySelector(".jl-doc")
  if (!doc) return []
  const hs = [...doc.querySelectorAll("h1,h2,h3,h4,h5,h6")]
  hs.forEach((h, i) => { if (!h.id) h.id = "jl-toc-" + i })
  return hs
}
async function jumpTo(i) {
  tagHeadings()
  activeToc.value = i
  document.getElementById("jl-toc-" + i)?.scrollIntoView({ behavior: "smooth", block: "start" })
}
function onScroll() {
  if (editing.value || !toc.value.length) return
  const hs = tagHeadings()
  let cur = -1
  hs.forEach((h, i) => { if (h.getBoundingClientRect().top < 130) cur = i })
  if (cur !== activeToc.value) activeToc.value = cur
}

let vd = null                  // Vditor 实例
let saveTimer = null
let dirty = false

// ---- Vditor 懒加载（~800KB，首次编辑才注入；资源走 /static/vditor 本地化，离线可用）----
let _vdLoading = null
function loadVditor() {
  if (window.Vditor) return Promise.resolve()
  if (_vdLoading) return _vdLoading
  _vdLoading = new Promise(res => {
    const css = document.createElement("link")
    css.rel = "stylesheet"; css.href = "/static/vditor/index.css"
    document.head.appendChild(css)
    const s = document.createElement("script")
    s.src = "/static/vditor/index.min.js"; s.onload = res
    document.head.appendChild(s)
  })
  return _vdLoading
}

// ---- 图片路径互转（编辑画布走 /jimg 代理显示；存盘还原原文路径）----
const jImgUrl = p => "/jimg/?path=" + encodeURIComponent(p)
function jToEdit(md) {
  return String(md).replace(/(!\[[^\]]*\]\()([^)]+)(\))/g, (m, a, p, b) =>
    /^(https?:|data:|#|\/)/.test(p.trim()) ? m : a + jImgUrl(p.trim()) + b)
}
function jFromEdit(md) {
  return String(md).replace(/(!\[[^\]]*\]\()([^)]+)(\))/g, (m, a, p, b) => {
    p = p.trim()
    if (p.includes("/jimg/?path=")) {
      return a + decodeURIComponent(p.split("/jimg/?path=")[1].split("&")[0]) + b
    }
    return m
  })
}

// ---- 查看态渲染：图片代理 + @文献 chip ----
function esc(s) { return String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])) }
function findPaper(name) {
  for (const t of state.data?.topics || [])
    for (const p of t.papers)
      if (p.file.toLowerCase() === name.toLowerCase()) return p
  return null
}
function mdHtml(text) {
  if (!window.marked) return "<pre>" + esc(text || "") + "</pre>"
  let html = window.marked.parse(String(text || ""))
  // 相对/绝对路径图片 → /jimg 代理（已带 http/data// 的不动）。
  // marked 会把路径做 URI 编码（中文→%XX），须先解码还原再统一编码一次，
  // 否则双重编码（%25E7…）后端解一层仍是编码态 → 404（2026-10-27 用户反馈修复）
  html = html.replace(/(<img[^>]*src=")([^"]+)(")/g, (m, a, p, b) => {
    const t = p.trim()
    if (/^(https?:|data:|#|\/)/.test(t)) return m
    let raw = t
    try { raw = decodeURIComponent(t) } catch (e) { /* 裸 % 等非法编码：保留原样 */ }
    return a + jImgUrl(raw) + b
  })
  // @文献 chip（@xxx.pdf → 可点跳工作台；未命中灰色待补）
  html = html.replace(/@([^\s@][^\n@]*?\.pdf)\b/gi, (m, name) => {
    const p = findPaper(name.trim())
    return p
      ? `<a class="jr-cite" href="#/workbench/${encodeURIComponent(p.file)}" title="打开文献工作台">📄 ${esc(p.author_year)} — ${esc(p.keywords)}</a>`
      : `<span class="jr-cite miss" title="库内未找到同名 PDF，请核对文件名">${esc(name.trim())}</span>`
  })
  return html
}

// 图片失联占位（文件被移走/删除）：不裂图，显示路径 + 复制按钮（老版 jPlaceholder 模式）
function imgFail(e) {
  const img = e.target
  if (!(img instanceof HTMLImageElement) || img.dataset.miss) return
  img.dataset.miss = "1"
  const src = img.getAttribute("src") || ""
  const raw = src.includes("/jimg/?path=")
    ? decodeURIComponent(src.split("/jimg/?path=")[1].split("&")[0] || "")
    : decodeURIComponent(src.replace(/^\/file\//, ""))
  const div = document.createElement("div")
  div.className = "jimg-miss"
  const txt = document.createElement("span")
  txt.textContent = "🖼 图片未能加载（文件被移走或已删除）：" + raw
  const btn = document.createElement("button")
  btn.className = "jimg-copy"
  btn.textContent = "复制路径"
  btn.onclick = () => navigator.clipboard?.writeText(raw)
  div.append(txt, btn)
  img.replaceWith(div)
}

async function loadList() {
  topics.value = await apiGet("/api/journal")
}
onMounted(async () => {
  document.querySelector(".content")?.addEventListener("scroll", onScroll, { passive: true })
  await loadList()
  try {
    await new Promise((ok, no) => {
      if (document.querySelector('script[src="/static/marked.min.js"]')) return ok()
      const s = document.createElement("script")
      s.src = "/static/marked.min.js"; s.onload = ok; s.onerror = () => no(new Error("marked 加载失败"))
      document.head.appendChild(s)
    })
  } catch { /* 渲染降级纯文本 */ }
  await nextTick()
  tagHeadings()
})
onUnmounted(() => {
  document.querySelector(".content")?.removeEventListener("scroll", onScroll)
  flushSave(); destroyVd(); state.hideNav = false
})

async function open(t) {
  await flushSave()
  destroyVd()
  editing.value = false
  state.hideNav = false     // 恢复两侧栏
  const d = await apiGet("/api/journal/file?name=" + encodeURIComponent(t.file || t.name || t))
  if (d.error) { estatus.value = d.error; return }
  current.value = d
}
function destroyVd() {
  if (vd) { try { vd.destroy() } catch { } vd = null }
  dirty = false
}

// ---- 编辑：Vditor IR ----
async function startEdit() {
  editing.value = true
  state.hideNav = true        // 沉浸编辑：收起软件两侧栏
  estatus.value = "编辑器加载中…"
  baseMtime.value = current.value.mtime
  try { await loadVditor() } catch (e) {
    estatus.value = "编辑器加载失败：" + e.message + "（检查 /static/vditor 资产）"
    return
  }
  await nextTick()
  const el = document.getElementById("jr-vditor")
  if (!el) return
  vd = new window.Vditor("jr-vditor", {
    mode: "ir",                     // 即时渲染（Typora 式，无分屏）
    cdn: "/static/vditor",
    lang: "zh_CN",
    cache: { enable: false },
    value: jToEdit(current.value.text || ""),
    height: Math.max(480, window.innerHeight - 280),
    placeholder: "记录探索过程…（Markdown 即时渲染，$公式$ 支持，粘贴截图自动落盘）",
    toolbar: ["headings", "bold", "italic", "strike", "|", "list", "ordered-list", "check",
              "quote", "code", "link", "table", "|", "undo", "redo", "fullscreen"],
    preview: { math: { engine: "KaTeX", inlineMath: [["$", "$"], ["\\(", "\\)"]] } },
    counter: { enable: true },
    outline: { enable: true, position: "right" },   // 编辑态大纲（Typora 式）
    input: () => {
      dirty = true
      estatus.value = "未保存更改…"
      clearTimeout(saveTimer)
      saveTimer = setTimeout(doSave, 1000)   // 停止输入 1s 自动写回
    },
    upload: {
      handler: async files => {   // Ctrl+V 截图 → 落盘 附件/<主题>/ 并插入引用
        const f = files && files[0]
        if (!f || !f.type || !f.type.startsWith("image/")) return ""
        const dataUrl = await new Promise(res => {
          const r = new FileReader()
          r.onload = () => res(r.result)
          r.readAsDataURL(f)
        })
        const r = await apiPost("/api/journal/paste-image", { name: current.value.name, dataURL: dataUrl })
        if (r.ok && r.path) return `![截图](${r.path})`
        alert("截图保存失败：" + (r.error || "未知错误"))
        return ""
      },
    },
  })
  // Ctrl+S 立即保存 + Typora 式快捷键（2026-10-27）+ 粘贴本地图片路径转引用
  el.addEventListener("keydown", e => {
    const k = e.key.toLowerCase()
    const mod = e.ctrlKey || e.metaKey
    if (mod && !e.shiftKey && k === "s") { e.preventDefault(); flushSave(); return }
    if (mod && e.shiftKey) {
      if (k === "m") { e.preventDefault(); vd?.insertValue("\n$$\n\n$$\n"); return }          // 公式块
      if (k === "k") { e.preventDefault(); triggerToolbar("code") || vd?.insertValue("\n```\n\n```\n"); return }
      if (k === "q") { e.preventDefault(); triggerToolbar("quote"); return }                   // 引用
      return
    }
    if (mod && /^[0-6]$/.test(k)) {   // Ctrl+1..6 插入对应级别标题行 / Ctrl+0 正文行
      e.preventDefault()
      vd?.insertValue("\n" + (k === "0" ? "" : "#".repeat(+k) + " "))
      return
    }
    if (mod && k === "k") { e.preventDefault(); triggerToolbar("link"); return }               // Ctrl+K 链接
  }, true)
  // 工具栏动作触发（一级按钮按 data-type 查找；headings 下拉子项不稳定，标题走插入式）
  function triggerToolbar(type) {
    const btn = el.querySelector(`.vditor-toolbar [data-type="${type}"]`)
    if (btn) { btn.dispatchEvent(new MouseEvent("mousedown", { bubbles: true })); btn.click(); return true }
    return false
  }
  el.addEventListener("paste", e => {
    const items = [...((e.clipboardData && e.clipboardData.items) || [])]
    if (items.some(i => i.type && i.type.startsWith("image/"))) return   // 截图走 vditor upload
    const text = (e.clipboardData && e.clipboardData.getData("text/plain")) || ""
    const m = text.trim().match(/^"?(.+?\.(?:png|jpe?g|gif|webp|bmp|svg))"?$/i)
    if (m && /^[A-Za-z]:[\\/]/.test(m[1]) && vd) {
      e.preventDefault(); e.stopPropagation()
      vd.insertValue(`![粘贴图片](${m[1].replace(/\\/g, "/")})\n`)
    }
  }, true)
  estatus.value = "自动保存已开启：停止输入约 1 秒后写回（Ctrl+S 立即保存；两侧栏已收起）"
}

async function doSave(force = false) {
  if (!vd) return
  const text = jFromEdit(vd.getValue())
  try {
    const r = await apiPost("/api/journal/save",
      { name: current.value.name, text, base_mtime: baseMtime.value, force })
    current.value.mtime = r.mtime
    current.value.text = text
    baseMtime.value = r.mtime
    dirty = false
    estatus.value = "✓ 已自动保存 " + new Date().toLocaleTimeString()
    clearTimeout(saveTimer)
  } catch (e) {
    const d = e.payload || {}
    if (d.conflict) {
      dirty = false
      if (confirm("内容已在别处被修改。确定覆盖保存？")) {
        baseMtime.value = d.mtime
        return doSave(true)
      }
      current.value.text = d.text; current.value.mtime = d.mtime
      editing.value = false; destroyVd(); state.hideNav = false
      return
    }
    estatus.value = "保存失败：" + e.message + "（将重试）"
    saveTimer = setTimeout(doSave, 3000)
  }
}
async function flushSave() {
  clearTimeout(saveTimer)
  if (dirty && vd) await doSave()
}
function cancelEdit() {
  if (dirty && !confirm("有未保存的更改，确定放弃？")) return
  editing.value = false
  state.hideNav = false
  destroyVd()
}
onUnmounted(() => { flushSave(); destroyVd(); state.hideNav = false })

async function createTopic() {
  const t = newTopic.value.trim()
  if (!t) return
  await apiPost("/api/journal/create", { topic: t })
  newTopic.value = ""
  await loadList()
}
async function remove() {
  if (!current.value || !confirm("删除主题「" + current.value.name + "」？（移入回收站，附件随迁）")) return
  await flushSave()
  const r = await apiPost("/api/journal/delete", { name: current.value.name })
  estatus.value = r.ok === false ? "删除失败：" + (r.error || "") : "已移入回收站"
  current.value = null
  await loadList()
}
async function doSearch() {
  if (!searchQ.value.trim()) { searchRes.value = null; return }
  searchRes.value = await apiGet("/api/journal/search?q=" + encodeURIComponent(searchQ.value))
}
const vdHeight = computed(() => Math.max(480, window.innerHeight - 280) + "px")
</script>

<template>
  <div class="jl" :class="{ wide: editing }">
    <!-- 折叠态：竖条展开钮 -->
    <button v-if="listCollapsed" v-show="!editing" class="jl-rail card" title="展开笔记列表" @click="toggleList">⟨ 探索笔记</button>
    <aside v-else v-show="!editing" class="jl-list card">
      <div class="jl-head">
        <h2>探索笔记</h2>
        <span class="chip">{{ topics.length }}</span>
        <span style="flex:1"></span>
        <button class="jl-fold" title="向左收起列表" @click="toggleList">⟨</button>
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
      <template v-if="current">
        <div class="jl-bar card">
          <b>{{ current.name }}</b>
          <span class="muted small">更新 {{ current.mtime }}</span>
          <span v-if="estatus" class="jl-status muted small">{{ estatus }}</span>
          <span style="flex:1"></span>
          <button v-if="!editing" class="primary small" @click="startEdit">✎ 编辑</button>
          <template v-else>
            <button class="primary small" @click="flushSave()">保存</button>
            <button class="small" @click="cancelEdit">完成编辑</button>
          </template>
          <button class="ghost small" @click="remove">🗑 删除</button>
        </div>
        <div v-if="!editing" class="card jl-doc" v-html="mdHtml(current.text)" @error.capture="imgFail"></div>
        <div v-else id="jr-vditor" class="jl-vditor" :style="{ height: vdHeight }"></div>
      </template>
      <div v-else class="empty-box">左侧选择或新建主题</div>
    </section>

    <!-- 目录导航：查看态右侧窗格（编辑态用 Vditor 自带大纲） -->
    <aside v-if="!editing && toc.length" class="jl-toc card">
      <div class="jt-head">目录</div>
      <a v-for="(t, i) in toc" :key="i" class="jt-item" :class="{ on: activeToc === i }"
         :style="{ paddingLeft: 8 + (t.level - 1) * 12 + 'px' }"
         :title="t.text" @click="jumpTo(i)">
        <span class="jt-lv">{{ t.level }}</span>{{ t.text }}
      </a>
    </aside>
  </div>
</template>

<style scoped>
.jl { display: flex; gap: 14px; align-items: flex-start; }
.jl-list { width: 260px; flex-shrink: 0; padding: 12px; }
.jl-fold { background: transparent; border: none; color: var(--text-3); font-size: 14px;
  padding: 2px 8px; border-radius: 6px; cursor: pointer; }
.jl-fold:hover { background: var(--bg-hover); color: var(--primary); }
.jl-rail { writing-mode: vertical-rl; padding: 14px 6px; border-radius: var(--radius);
  font-size: 13px; color: var(--text-2); letter-spacing: 2px; cursor: pointer;
  border: 1px solid var(--border); background: var(--bg-card); }
.jl-rail:hover { color: var(--primary); border-color: var(--primary); }
.jl-toc { width: 208px; flex-shrink: 0; padding: 10px; position: sticky; top: 0;
  max-height: calc(100vh - 130px); overflow-y: auto; }
.jt-head { font-size: 12px; font-weight: 600; color: var(--text-3); letter-spacing: .08em;
  padding: 2px 8px 8px; border-bottom: 1px solid var(--border); margin-bottom: 6px; }
.jt-item { display: block; font-size: 12.5px; color: var(--text-2); cursor: pointer;
  padding: 5px 8px; border-radius: 6px; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; line-height: 1.4; }
.jt-item:hover { background: var(--bg-hover); color: var(--text); }
.jt-item.on { background: var(--primary-soft); color: var(--primary); font-weight: 600; }
.jt-lv { display: inline-block; width: 14px; margin-right: 4px; font-size: 10px;
  color: var(--text-3); font-family: var(--font-mono); }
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
.jl-bar { display: flex; align-items: center; gap: 10px; padding: 10px 14px; margin-bottom: 10px; flex-wrap: wrap; }
.jl-status { flex: 0 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.jl-doc { padding: 18px 22px; font-size: 13.5px; line-height: 1.75; }
.jl-doc :deep(h1) { font-size: 18px; margin: 14px 0 8px; }
.jl-doc :deep(h2) { font-size: 15.5px; margin: 12px 0 6px; }
.jl-doc :deep(p) { margin: 6px 0; }
.jl-doc :deep(img) { max-width: 100%; border-radius: var(--radius-s); }
.jl-doc :deep(code) { font-family: var(--font-mono); background: var(--bg-soft); padding: 1px 5px; border-radius: 4px; font-size: 12px; }
.jl-doc :deep(.jr-cite) { display: inline-flex; align-items: center; gap: 4px; margin: 0 3px;
  padding: 1px 9px; border-radius: 999px; font-size: 12px; text-decoration: none;
  background: var(--primary-soft); color: var(--primary); border: 1px solid transparent; }
.jl-doc :deep(.jr-cite:hover) { border-color: var(--primary); }
.jl-doc :deep(.jr-cite.miss) { background: var(--bg-soft); color: var(--text-3); border: 1px dashed var(--border-strong); }
.jl-doc :deep(.jimg-miss) { display: flex; align-items: center; gap: 10px; margin: 8px 0;
  padding: 8px 12px; border: 1px dashed var(--border-strong); border-radius: var(--radius-s);
  background: var(--warn-soft); color: var(--warn); font-size: 12.5px; word-break: break-all; }
.jl-doc :deep(.jimg-copy) { flex-shrink: 0; font-size: 12px; padding: 3px 10px;
  border: 1px solid var(--border-strong); border-radius: 6px; background: var(--bg-card);
  color: var(--text-2); cursor: pointer; }
.jl-doc :deep(.jimg-copy:hover) { color: var(--primary); border-color: var(--primary); }
.jl-vditor { border-radius: var(--radius); overflow: hidden; border: 1px solid var(--border); }
</style>
