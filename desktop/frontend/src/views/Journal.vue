<script setup>
// Journal.vue — 探索笔记：列表 / 查看(marked+图片代理+@文献) / 编辑(Vditor 即时渲染) / 回收站
// 2026-10-27 编辑器全面升级（对标 Typora/Obsidian Live Preview，老版验证过的 Vditor 配置）：
// IR 即时渲染（无分屏）+ 工具栏 + KaTeX 公式 + 停止输入 1s 自动保存（乐观锁）+
// Ctrl+S 立即保存 + 粘贴截图落盘附件 + 粘贴本地图片路径转引用 + 字数统计 + 全屏
import { computed, ref, nextTick, onUnmounted, onMounted, watch } from "vue"
import DOMPurify from "dompurify"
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

// ---- 2026-11-02 页面重做：默认嵌入 ResearchNotebook 工作台，经典 md 笔记保留为第二模式 ----
// 二轮（同源融合）：/rn/ 静态+API 反代到 8001 → iframe 同源可注入样式；整页沉浸由 App 的 state.fullpage 承担
const mode = ref(state.ui?.journalMode === "classic" ? "classic" : "rn")
function setMode(m) {
  mode.value = m
  setUi({ journalMode: m === "classic" ? "classic" : "" })
}
const RN_URL = "/rn/workbench"       // 同源（8790 反代 8001），不再是跨域端口
const rnReady = ref(false)
const rnErr = ref("")
const rnFrame = ref(null)
let rnTimer = null

// 主题融合：我方 theme/palette → 其 workbench 主题 + --ra-* 变量覆盖
function rnThemeFor() {
  // 读生效值（跟随系统时 state.theme 为 ""，但 document dataset 已解析出 dark/light）
  const t = document.documentElement.dataset.theme || state.theme
  if (t === "dark") return "dark"
  return ["warm", "rose"].includes(state.palette) ? "paper" : "lab"
}
function rnFuseTheme() {
  try { localStorage.setItem("researchapp.workbench.theme", rnThemeFor()) } catch { /* 同源下可写 */ }
  const doc = rnFrame.value?.contentDocument
  if (!doc) return
  const root = doc.querySelector(".ra-workbench")
  if (root) root.setAttribute("data-workbench-theme", rnThemeFor())
  const cs = getComputedStyle(document.documentElement)
  const pick = n => cs.getPropertyValue(n).trim()
  let style = doc.getElementById("lit-fuse")
  if (!style) {
    style = doc.createElement("style")
    style.id = "lit-fuse"
    doc.head.appendChild(style)
  }
  style.textContent = `
    /* 注入选择器提到 .ra-workbench[data-workbench-theme]（0,2,0），与其主题
       重声明同级且后载胜出——dark/paper 模式下我方配色也生效（校验报告 P3） */
    .ra-workbench[data-workbench-theme] {
      --ra-bg: ${pick("--bg") || "#faf5ec"}; --ra-card: ${pick("--bg-card") || "#fffdf8"};
      --ra-text: ${pick("--text") || "#5b4c3d"}; --ra-text-secondary: ${pick("--text-2") || "#97846f"};
      --ra-border: ${pick("--border") || "#eee0c8"}; --ra-primary: ${pick("--primary") || "#d98a4f"};
      --ra-on-primary: #fff;
    }
    .ra-workbench { font-family: ${cs.fontFamily || "inherit"}; }
  `
}

async function rnBoot() {
  rnReady.value = false
  rnErr.value = ""
  try {
    localStorage.setItem("researchapp.workbench.theme", rnThemeFor())
    localStorage.setItem("lit.rnBase", "/rn")   // 同源嵌入：RN BrowserRouter basename
  } catch { }
  try { await apiPost("/api/rn/start", {}) }
  catch (e) { rnErr.value = "启动服务失败：" + e.message; return }
  let n = 0
  clearInterval(rnTimer)
  rnTimer = setInterval(async () => {
    try {
      const s = await apiGet("/api/rn/status")
      if (s.running) {
        clearInterval(rnTimer)
        // 预写主题后给 iframe 设 src（同源融合：先主题后载入，避免首帧异色闪烁）
        const f = rnFrame.value
        if (f && !f.src) f.src = RN_URL
        rnReady.value = true
      }
    } catch { /* 探测失败继续等 */ }
    if (++n > 40) {
      clearInterval(rnTimer)
      rnErr.value = "ResearchNotebook 服务启动超时——查看 researchnote/rn_embed.log"
    }
  }, 1000)
}
function rnReload() {
  rnReady.value = false
  if (rnFrame.value) { rnFrame.value.src = RN_URL; rnBoot() }
}
function rnExternal() { window.open(WEB_EXTERNAL, "_blank") }
const WEB_EXTERNAL = "http://127.0.0.1:3782/workbench"

// ---- 2026-11-02 升级（参考 ResearchNotebook/keyDiary 模型）----
// ① 快速记录四类型（灵感/实验/文献/日程）→ 追加进「日志_YYYY-MM-DD.md」
const QTYPES = [
  { type: "inspiration", icon: "💡", label: "灵感", contentLabel: "灵感内容" },
  { type: "experiment", icon: "🧪", label: "实验", contentLabel: "实验记录" },
  { type: "literature", icon: "📚", label: "文献", contentLabel: "阅读笔记" },
  { type: "schedule", icon: "📅", label: "日程", contentLabel: "安排细节" },
]
const qcOpen = ref(false)
const qcType = ref("inspiration")
const qcTitle = ref("")
const qcBody = ref("")
const qcTags = ref("")
const qcTypeMeta = computed(() => QTYPES.find(x => x.type === qcType.value) || QTYPES[0])
// 本地日期（toISOString 是 UTC——凌晨 0-8 点会写进"昨天"的日志文件，校验报告 P4）
const todayStr = () => {
  const d = new Date()
  return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" + String(d.getDate()).padStart(2, "0")
}
async function quickCapture() {
  if (!qcTitle.value.trim() || !qcBody.value.trim()) { estatus.value = "快速记录需要标题与内容"; return }
  const dayTopic = "日志_" + todayStr()
  try {
    await apiPost("/api/journal/create", { topic: dayTopic })   // 幂等：当日日志已存在则跳过
    let body = qcBody.value.trim()
    if (qcTags.value.trim()) body += "\n\n标签：" + qcTags.value.trim()
    // file 键与后端对齐（曾用 fn——后端读 file，静默落 topic 兜底，校验报告 P1）；
    // source:"user" 防止手敲内容被误标〔AI〕（校验报告 P2）
    await apiPost("/api/journal/append",
      { topic: dayTopic, title: qcTypeMeta.value.icon + " " + qcTitle.value.trim(), body,
        file: dayTopic + ".md", source: "user" })
    qcOpen.value = false
    qcTitle.value = ""; qcBody.value = ""; qcTags.value = ""
    await loadList()
    await open({ file: dayTopic + ".md" })
    estatus.value = "✓ 已记入 " + dayTopic
    if (lmode.value === "timeline") loadTimeline()
  } catch (e) { estatus.value = "快速记录失败：" + e.message }
}

// ② 模板新建（空白 / 科研记录 / 文献阅读卡片——结构取自 ResearchNotebook 示例）
const TPLS = [
  { id: "blank", label: "空白" },
  { id: "research", label: "🔬 科研记录" },
  { id: "paper", label: "📄 文献阅读卡片" },
]
const newTpl = ref("blank")
function tplText(id, title) {
  if (id === "research") return `# ${title}\n\n- 日期：${todayStr()}\n- 标签：\n\n## 本次目标\n\n\n\n## 操作过程\n\n\n\n## 观察结果\n\n\n\n## 下一步\n\n- \n`
  if (id === "paper") return `# ${title}\n\n> 阅读状态：初读\n\n## 文献信息\n\n- 题名：\n- 作者：\n- 年份：\n- DOI：\n\n## 研究问题\n\n\n\n## 方法概述\n\n\n\n## 可复用内容\n\n- 可借鉴的：\n- 需进一步确认：\n\n## 个人批注\n\n`
  return ""
}

// ③ 标签过滤（后端 list_topics 已带 tags）
const tagFilter = ref("")
const allTags = computed(() => {
  const freq = {}
  for (const t of topics.value) for (const tag of t.tags || []) freq[tag] = (freq[tag] || 0) + 1
  return Object.entries(freq).sort((a, b) => b[1] - a[1]).slice(0, 18)
})
const shownTopics = computed(() =>
  tagFilter.value ? topics.value.filter(t => (t.tags || []).includes(tagFilter.value)) : topics.value)

// ④ 时间线（跨主题条目流）
const lmode = ref("list")   // list | timeline
const tl = ref([])
async function loadTimeline() {
  try { tl.value = await apiGet("/api/journal/timeline") } catch { tl.value = [] }
}
function switchMode(m) {
  lmode.value = m
  if (m === "timeline") loadTimeline()
}

// ⑤ 字数统计（编辑态实时 / 查看态常驻）
function textStats(t) {
  const s = String(t || "").trim()
  return { words: s ? s.split(/\s+/).length : 0, chars: String(t || "").length }
}
const curStats = computed(() => current.value ? textStats(current.value.text) : null)

// ⑥ Ctrl+E 编辑⇄查看（查看态监听 document；编辑态在 Vditor keydown 里）
function onDocKey(e) {
  if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "e" && !editing.value && current.value) {
    e.preventDefault(); startEdit()
  }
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
  // XSS 净化（校验报告 P3）：marked v5+ 无 sanitize，v-html 前必须过 DOMPurify
  // （<img onerror>/javascript: 链接等由本人或 AI 写入笔记的极端情形）
  return DOMPurify.sanitize(html, { ADD_ATTR: ["target"] })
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
  document.addEventListener("keydown", onDocKey)
  // 模式以持久化真源为准（setup 期读 state.ui 会与 syncUi 异步竞态）
  try {
    const ui = await apiGet("/api/ui")
    state.ui = Object.assign({}, state.ui, ui)
  } catch { /* 后端不可达：保持默认 */ }
  mode.value = state.ui?.journalMode === "classic" ? "classic" : "rn"
  if (mode.value === "rn") rnBoot()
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
  // 我方换主题 → 立即融合到嵌入页（同源）
  watch(() => [state.theme, state.palette], () => {
    try { localStorage.setItem("researchapp.workbench.theme", rnThemeFor()) } catch { }
    rnFuseTheme()
  })
  // RN 模式沉浸收窄为"两侧栏收起"（hideNav 语义），顶栏导航保留——
  // 用户反馈：顶栏收掉就没法快速返回其它页
  watch(mode, m => {
    state.hideNav = m === "rn"
    if (m === "rn" && !rnReady.value && !rnErr.value) rnBoot()
  }, { immediate: true })
onUnmounted(() => {
  document.querySelector(".content")?.removeEventListener("scroll", onScroll)
  document.removeEventListener("keydown", onDocKey)
  clearInterval(rnTimer)
  state.hideNav = false
  flushSave(); destroyVd()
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
      const st = textStats(jFromEdit(vd.getValue()))
      estatus.value = `${st.words} 词 · ${st.chars} 字符 · 未保存…`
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
  // Ctrl+S 立即保存 + Ctrl+E 完成编辑 + Typora 式快捷键（2026-10-27）+ 粘贴本地图片路径转引用
  el.addEventListener("keydown", e => {
    const k = e.key.toLowerCase()
    const mod = e.ctrlKey || e.metaKey
    if (mod && !e.shiftKey && k === "s") { e.preventDefault(); flushSave(); return }
    if (mod && !e.shiftKey && k === "e") { e.preventDefault(); flushSave().then(() => cancelEdit()); return }   // Ctrl+E 完成编辑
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
  try {
    const r = await apiPost("/api/journal/create", { topic: t })
    const fn = r?.file || ""
    const tpl = tplText(newTpl.value, t)
    if (tpl && fn.endsWith(".md")) {
      await apiPost("/api/journal/save", { name: fn, text: tpl, force: true })
    }
    newTopic.value = ""
    await loadList()
    if (fn.endsWith(".md")) await open({ file: fn })
  } catch (e) { estatus.value = "新建失败：" + e.message }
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
  <!-- ═══ 模式一：ResearchNotebook 工作台（默认，整页嵌入） ═══ -->
  <!-- 离屏保活（不 display:none）：避免重排版卡死渲染进程（IAB/真实窗口实测） -->
  <div class="rn-host" :class="{ offscreen: mode !== 'rn' }">
    <div class="rn-bar card">
      <b>🔬 探索笔记 · ResearchNotebook</b>
      <span class="chip" :class="rnErr ? 'err' : (rnReady ? 'ok' : '')">
        {{ rnErr ? "服务异常" : rnReady ? "运行中" : "启动中…" }}</span>
      <span class="muted small">科研记录 / AI 写作 / 知识中心 / 学习空间——独立本地服务（数据：ResearchNotebook数据/）</span>
      <span style="flex:1"></span>
      <button class="small ghost" title="重载嵌入页" @click="rnReload">↻ 刷新</button>
      <button class="small ghost" title="用系统浏览器打开（独立窗口）" @click="rnExternal">🪟 新窗口</button>
      <button class="small" @click="setMode('classic')">📄 经典 md 笔记</button>
    </div>
    <div v-if="rnErr" class="rn-center card">
      <div style="margin-bottom:10px">{{ rnErr }}</div>
      <button class="primary small" @click="rnBoot">重试启动</button>
      <button class="small" style="margin-left:8px" @click="setMode('classic')">先用经典 md 笔记</button>
    </div>
    <div v-else-if="!rnReady" class="rn-center card">
      <div class="rn-spin"></div>
      正在启动 ResearchNotebook 本地服务（首次约需几秒）…
    </div>
    <iframe v-show="rnReady" ref="rnFrame" class="rn-frame card"
            title="ResearchNotebook 工作台" @load="rnFuseTheme"></iframe>
  </div>

  <!-- ═══ 模式二：经典 md 笔记（原探索笔记完整保留） ═══ -->
  <div v-show="mode !== 'rn'" class="jl" :class="{ wide: editing }">
    <!-- 折叠态：竖条展开钮 -->
    <button v-if="listCollapsed" v-show="!editing" class="jl-rail card" title="展开笔记列表" @click="toggleList">⟨ 探索笔记</button>
    <aside v-else v-show="!editing" class="jl-list card">
      <div class="jl-head">
        <h2>探索笔记</h2>
        <span class="chip">{{ topics.length }}</span>
        <span style="flex:1"></span>
        <button class="jl-fold" title="切换到 ResearchNotebook 工作台" @click="setMode('rn')">🔬 工作台</button>
        <button class="jl-fold" title="向左收起列表" @click="toggleList">⟨</button>
      </div>
      <button class="jl-qc-btn" title="四类型快速记录，自动写进今日日志" @click="qcOpen = true">⚡ 记一条</button>
      <div class="jl-modes">
        <button class="jl-mode" :class="{ on: lmode === 'list' }" @click="switchMode('list')">列表</button>
        <button class="jl-mode" :class="{ on: lmode === 'timeline' }" @click="switchMode('timeline')">时间线</button>
      </div>
      <template v-if="lmode === 'list'">
        <div class="jl-new">
          <input v-model="newTopic" placeholder="新主题…" @keydown.enter="createTopic" />
          <select v-model="newTpl" class="jl-tpl" title="新建模板">
            <option v-for="t in TPLS" :key="t.id" :value="t.id">{{ t.label }}</option>
          </select>
          <button class="small" @click="createTopic">建</button>
        </div>
        <div class="jl-search">
          <input v-model="searchQ" placeholder="检索笔记…" @keydown.enter="doSearch" />
          <button v-if="searchRes" class="small ghost" @click="searchRes = null; searchQ = ''">✕</button>
        </div>
        <!-- 搜索结果：命中条目直达 -->
        <div v-if="searchRes" class="jl-sr">
          <div class="muted small" style="margin-bottom:4px">命中 {{ searchRes.results.length }} 条</div>
          <a v-for="(r, i) in searchRes.results" :key="i" class="jl-hit" @click="open({ file: r.file })">
            <b>{{ r.title }}</b>
            <span class="muted small">{{ r.topic }} · {{ r.date }}</span>
            <span class="small">{{ r.snippet }}</span>
          </a>
        </div>
        <!-- 标签聚合过滤 -->
        <div v-if="allTags.length" class="jl-tags">
          <button v-for="[tag, n] in allTags" :key="tag" class="jl-tag"
                  :class="{ on: tagFilter === tag }" @click="tagFilter = tagFilter === tag ? '' : tag">
            #{{ tag }} <i>{{ n }}</i></button>
        </div>
        <div class="jl-items">
          <a v-for="t in shownTopics" :key="t.file" class="jl-item"
             :class="{ on: current?.name === t.file }" @click="open(t)">
            <span class="ji-name">{{ t.title || t.file }}</span>
            <span class="muted small">{{ t.n_entries }}</span>
          </a>
          <div v-if="!shownTopics.length" class="muted small" style="padding:8px">
            {{ tagFilter ? "「#" + tagFilter + "」下暂无笔记" : "暂无笔记" }}
          </div>
        </div>
      </template>
      <!-- 时间线：跨主题条目流 -->
      <div v-else class="jl-tl">
        <a v-for="(e, i) in tl" :key="i" class="jl-tl-item" @click="open({ file: e.file })">
          <span class="jl-tl-date muted small">{{ (e.date || "").slice(5) }} {{ e.time || "" }}</span>
          <span class="jl-tl-title">{{ e.ai ? "〔AI〕" : "" }}{{ e.title }}</span>
          <span class="jl-tl-topic small">{{ e.topic }}</span>
          <span v-if="e.snippet" class="jl-tl-sn muted small">{{ e.snippet }}</span>
        </a>
        <div v-if="!tl.length" class="muted small" style="padding:8px">时间线为空</div>
      </div>
    </aside>

    <section class="jl-main">
      <template v-if="current">
        <div class="jl-bar card">
          <b>{{ current.name }}</b>
          <span v-if="curStats" class="muted small" title="字数统计">{{ curStats.words }} 词 · {{ curStats.chars }} 字符</span>
          <span class="muted small">更新 {{ current.mtime }}</span>
          <span v-if="estatus" class="jl-status muted small">{{ estatus }}</span>
          <span style="flex:1"></span>
          <button v-if="!editing" class="primary small" title="Ctrl+E 进入编辑" @click="startEdit">✎ 编辑</button>
          <template v-else>
            <button class="primary small" @click="flushSave()">保存</button>
            <button class="small" title="Ctrl+E 完成编辑" @click="cancelEdit">完成编辑</button>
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

    <!-- 快速记录弹层（灵感/实验/文献/日程 → 今日日志） -->
    <div v-if="qcOpen" class="jl-modal" @click.self="qcOpen = false">
      <div class="jl-modal-card card">
        <div class="jl-modal-head">
          <b>⚡ 快速记录</b>
          <span class="muted small">写完自动追加到「日志_{{ todayStr() }}」</span>
          <span style="flex:1"></span>
          <button class="jl-fold" @click="qcOpen = false">✕</button>
        </div>
        <div class="jl-qc-types">
          <button v-for="t in QTYPES" :key="t.type" class="jl-qc-type"
                  :class="{ on: qcType === t.type }" @click="qcType = t.type">
            {{ t.icon }} {{ t.label }}</button>
        </div>
        <input v-model="qcTitle" class="jl-qc-in" placeholder="标题" @keydown.enter.prevent="$refs.qcBodyEl?.focus()" />
        <textarea ref="qcBodyEl" v-model="qcBody" class="jl-qc-area"
                  :placeholder="qcTypeMeta.contentLabel + '（支持 Markdown、$公式$、@文献.pdf）'"></textarea>
        <input v-model="qcTags" class="jl-qc-in" placeholder="标签（可选，顿号分隔：检索式、方法记录）" />
        <div class="jl-qc-foot">
          <span class="muted small">Enter 快捷键在正文区不拦截；点下方按钮提交</span>
          <button class="primary" :disabled="!qcTitle.trim() || !qcBody.trim()" @click="quickCapture">记入今日日志</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* —— ResearchNotebook 宿主（RN 模式：两侧栏收起 hideNav，顶栏导航保留） —— */
.rn-host { display: flex; flex-direction: column; gap: 10px; height: calc(100vh - 150px); min-height: 480px; padding: 4px 2px; }
/* 经典模式时离屏保活（不销毁 iframe 排版，避免切回时重排卡死） */
.rn-host.offscreen { position: fixed; left: -20000px; top: 0; width: 1280px; height: 800px;
  visibility: hidden; pointer-events: none; z-index: -1; }
.rn-bar { display: flex; align-items: center; gap: 10px; padding: 10px 14px; flex-wrap: wrap; }
.chip.ok { background: color-mix(in srgb, #4a8 16%, transparent); color: #4a8; }
.chip.err { background: color-mix(in srgb, #d04 14%, transparent); color: #d04; }
.rn-frame { flex: 1; width: 100%; border: 1px solid var(--border); border-radius: var(--radius);
  background: #fff; }
.rn-center { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 8px; color: var(--text-2); font-size: 14px; }
.rn-spin { width: 22px; height: 22px; border-radius: 50%;
  border: 3px solid var(--border); border-top-color: var(--primary);
  animation: rnspin 0.9s linear infinite; }
@keyframes rnspin { to { transform: rotate(360deg); } }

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

/* —— 2026-11-02 升级：快速记录/模式切换/标签/时间线/搜索命中 —— */
.jl-qc-btn { width: 100%; margin-bottom: 8px; padding: 8px 10px; font-size: 13px; font-weight: 600;
  border: 1px dashed var(--primary); color: var(--primary); background: var(--primary-soft);
  border-radius: var(--radius-s); cursor: pointer; }
.jl-qc-btn:hover { filter: brightness(.97); }
.jl-modes { display: flex; gap: 6px; margin-bottom: 8px; }
.jl-mode { flex: 1; border: 1px solid var(--border); background: var(--bg-card); color: var(--text-3);
  border-radius: 999px; padding: 3px 0; font-size: 12px; cursor: pointer; }
.jl-mode.on { background: var(--primary-soft); color: var(--primary); border-color: var(--primary); font-weight: 600; }
.jl-tpl { max-width: 108px; font-size: 12px; padding: 5px 4px; }
.jl-tags { display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 8px; }
.jl-tag { border: 1px solid var(--border); background: var(--bg-soft); color: var(--text-2);
  border-radius: 999px; padding: 1px 8px; font-size: 11.5px; cursor: pointer; }
.jl-tag i { font-style: normal; color: var(--text-3); margin-left: 2px; }
.jl-tag.on { background: var(--primary-soft); color: var(--primary); border-color: var(--primary); font-weight: 600; }
.jl-sr { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }
.jl-hit { display: flex; flex-direction: column; gap: 1px; padding: 5px 8px; border-radius: var(--radius-s);
  background: var(--bg-soft); cursor: pointer; overflow: hidden; }
.jl-hit:hover { background: var(--bg-hover); }
.jl-hit b { font-size: 12.5px; color: var(--text); }
.jl-hit .small { font-size: 11.5px; color: var(--text-3); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.jl-tl { display: flex; flex-direction: column; gap: 6px; max-height: 66vh; overflow-y: auto; }
.jl-tl-item { display: flex; flex-direction: column; gap: 2px; padding: 7px 9px; border-left: 3px solid var(--border);
  border-radius: var(--radius-s); cursor: pointer; background: var(--bg-soft); }
.jl-tl-item:hover { background: var(--bg-hover); border-left-color: var(--primary); }
.jl-tl-date { font-variant-numeric: tabular-nums; }
.jl-tl-title { font-size: 13px; color: var(--text); font-weight: 600; }
.jl-tl-topic { color: var(--primary); font-size: 11.5px; }
.jl-tl-sn { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.jl-modal { position: fixed; inset: 0; z-index: 60; background: rgba(0,0,0,.42);
  display: flex; align-items: center; justify-content: center; padding: 20px; }
.jl-modal-card { width: min(560px, 94vw); padding: 14px 16px; display: flex; flex-direction: column; gap: 9px; }
.jl-modal-head { display: flex; align-items: center; gap: 8px; }
.jl-qc-types { display: flex; gap: 6px; flex-wrap: wrap; }
.jl-qc-type { border: 1px solid var(--border); background: var(--bg-soft); color: var(--text-2);
  border-radius: 999px; padding: 4px 13px; font-size: 12.5px; cursor: pointer; }
.jl-qc-type.on { background: var(--primary-soft); color: var(--primary); border-color: var(--primary); font-weight: 600; }
.jl-qc-in, .jl-qc-area { width: 100%; box-sizing: border-box; background: var(--bg); color: var(--text);
  border: 1px solid var(--border); border-radius: var(--radius-s); padding: 8px 11px; font-size: 13px; font-family: inherit; }
.jl-qc-in:focus, .jl-qc-area:focus { border-color: var(--primary); outline: none; }
.jl-qc-area { min-height: 120px; resize: vertical; }
.jl-qc-foot { display: flex; align-items: center; gap: 10px; justify-content: space-between; }
</style>
