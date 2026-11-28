// store.js — 全局状态 + mini hash 路由（P2）
import { reactive } from "vue"
import { apiGet, apiPost } from "./api"

export const STATUS = {
  unread: { label: "未读", cls: "gray" },
  skim: { label: "略读", cls: "blue" },
  deep: { label: "精读", cls: "amber" },
  reviewed: { label: "已复盘", cls: "green" },
}

export const PALETTES = {
  blue:   { label: "经典蓝", dot: "#2b63d9", bg: "#f3f5fa" },
  warm:   { label: "暖阳橙", dot: "#d9824a", bg: "#faf5ec" },
  green:  { label: "青竹绿", dot: "#3d8b5f", bg: "#f0f6ef" },
  violet: { label: "紫罗兰", dot: "#6f55d4", bg: "#f5f3fa" },
  rose:   { label: "玫瑰红", dot: "#c25450", bg: "#faf2f2" },
}

export const state = reactive({
  data: null,          // /api/data（主题/论文/速记/看板…）
  loading: false,
  loadError: "",
  route: { view: "dashboard", id: "", q: "" },
  selPath: "",         // 详情面板选中的 PDF 在库内的路径
  theme: localStorage.getItem("lit-theme") || "",
  palette: localStorage.getItem("lit-palette") || "blue",   // 2026-10-27：全局色调（PALETTES）
  cardView: localStorage.getItem("lit-card-view") || "cards",   // cards | compact | table
  ui: {},             // 后端 userdata.ui 整包（syncUi 拉取；jlCollapsed 等）
  tasks: null,        // /api/tasks 手动待办（2026-10-27 待办页重制）
  dueAlert: 0,         // 未完成到期（今天+逾期）数：顶栏徽标 + 提醒横幅
  litDue: 0,           // 每日检索今天还没跑的订阅数（2026-11-29 侧栏徽标）
  hideNav: false,      // 沉浸编辑信号（2026-10-27）：编辑器全宽时收起两侧栏
  fullpage: false,     // 整页沉浸（2026-11-02 探索笔记 RN 模式）：顶栏/侧栏/详情全部收起
  cites: { doi: [], suggest: [], loaded: false },   // 2026-11-04：DOI 精确引用边 + 建议边（/api/cites 懒加载）
  aiCfg: null,        // 2026-11-09：AI 设置（api_key 脱敏 + configured 标志；fetchAiCfg 懒加载）
  aiChat: { open: false, prefill: "" },   // 2026-11-10：AI 对话抽屉（全局；prefill=入口带来的预填话）
  // 2026-11-24：顶栏「✨ AI 助手」徽标的数据源——AI 是否在干活、后台梳理批次进度、当前会话消息数
  aiLive: { chat: false, pending: false, activity: "", count: 0, session: "", sort: null },
})

export function applyTheme() {
  const t = state.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")
  document.documentElement.dataset.theme = t
  document.documentElement.dataset.palette = state.palette || "blue"
}
export function toggleTheme() {
  state.theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark"
  localStorage.setItem("lit-theme", state.theme)
  applyTheme()
  saveUi({ theme: state.theme })   // WebView2 不保留 localStorage：后端才是真源
}
export function setPalette(key) {
  if (!PALETTES[key]) return
  state.palette = key
  localStorage.setItem("lit-palette", key)
  applyTheme()
  saveUi({ palette: key })
}
export function setCardView(v) {
  state.cardView = v
  localStorage.setItem("lit-card-view", v)
  saveUi({ cardView: v })
}
export function setUi(patch) { saveUi(patch) }   // 通用 UI 状态持久化（如 jlCollapsed）
// 外观保存（2026-10-27 加固）：不再静默吞错——失败重试一次，仍失败弹窗告知，
// 并留 pending 供 pagehide 时 sendBeacon 兜底（普通 fetch 可能被关窗掐断）。
let uiPending = null
async function saveUi(patch) {
  uiPending = { ...patch }
  for (let i = 0; i < 2; i++) {
    try {
      await apiPost("/api/ui", patch)
      uiPending = null
      return
    } catch (e) {
      if (i === 1) {
        alert("外观设置保存失败：" + (e.message || e) +
              "\n\n本次窗口内仍然生效，但重启软件后不会保留。\n（可稍后重试：查看 → 配色主题… 再选一次）")
      }
    }
  }
}
addEventListener("pagehide", () => {
  if (uiPending) {
    try {
      navigator.sendBeacon("/api/ui",
        new Blob([JSON.stringify(uiPending)], { type: "application/json" }))
    } catch (e) { /* 尽力而为 */ }
  }
})
export async function syncUi() {
  /* 启动同步：后端 userdata.ui 为真源（WebView2 localStorage 跨启动丢失）。 */
  try {
    const ui = await apiGet("/api/ui")
    state.ui = ui
    if (ui.theme !== undefined) {
      const t = ui.theme || ""
      if ((localStorage.getItem("lit-theme") || "") !== t) {
        state.theme = t
        localStorage.setItem("lit-theme", t)
      }
    }
    if (ui.palette && PALETTES[ui.palette] && state.palette !== ui.palette) {
      state.palette = ui.palette
      localStorage.setItem("lit-palette", ui.palette)
    }
    if (ui.cardView && state.cardView !== ui.cardView) {
      state.cardView = ui.cardView
      localStorage.setItem("lit-card-view", ui.cardView)
    }
    applyTheme()
  } catch (e) { /* 后端不可达时沿用本地值 */ }
}

function parseHash() {
  // #/topic/01_xxx | #/search?q=... | #/dashboard | #/all
  const hash = location.hash.replace(/^#\/?/, "")
  const head = hash.split("?", 1)[0]
  const q = new URLSearchParams(hash.slice(head.length + 1))
  const seg = head.split("/").filter(Boolean)
  const view = seg[0] || "dashboard"
  let id = seg[1] || ""
  try { id = decodeURIComponent(id) } catch { /* 也允许手工输入的裸 % */ }
  return { view, id, q: q.get("q") || "", path: q.get("path") || "", page: Number(q.get("page")) || 0,
    excerpt: q.get("excerpt") || "", tab: q.get("tab") || "" }
}

export function nav(hash) { location.hash = hash }

export function initRouter(onChange) {
  let returnTo = ""
  const emit = event => {
    const route = parseHash()
    if (route.view !== "reader") returnTo = location.hash || "#/dashboard"
    else if (event?.oldURL) {
      const prior = new URL(event.oldURL).hash
      if (prior && !prior.startsWith("#/reader")) returnTo = prior
    }
    state.route = { ...route, returnTo }
    onChange(state.route)
  }
  addEventListener("hashchange", emit)
  emit()
}

export async function refreshData() {
  state.loading = true
  state.loadError = ""
  try {
    state.data = await apiGet("/api/data")
  } catch (e) {
    state.loadError = String(e.message || e)
  } finally {
    state.loading = false
  }
}

// 2026-11-09：AI 设置懒加载（收件箱 AI 梳理入口判断 configured 用）
export async function fetchAiCfg() {
  try {
    const d = await apiGet("/api/ai/config")
    state.aiCfg = d.cfg || {}
  } catch (e) { state.aiCfg = { configured: false } }
}

// 2026-11-10：打开全局 AI 对话抽屉（prefill=可选预填话；收件箱「✨ 梳理」等入口用）
export function openAiChat(prefill = "") {
  state.aiChat.open = true
  if (prefill) state.aiChat.prefill = prefill
}

// 2026-11-24：刷新顶栏 AI 徽标的数据（轻接口 /api/ai/activity；App.vue 定时轮询）。
// 用户报"看不到后台进行的情况"——此前只有开着抽屉才看得见批次进度，抽屉一关毫无迹象。
export async function refreshAiLive() {
  try {
    const d = await apiGet("/api/ai/activity")
    state.aiLive = { chat: !!d.chat, pending: !!d.pending, activity: d.activity || "",
                     count: d.count || 0, session: d.session || "", sort: d.sort || null }
  } catch (e) { /* 后端短暂不在容忍，保留上次状态 */ }
}

// 2026-11-04：引用边懒加载（DOI 实测 + 建议；确认边随 /api/data 的 citation_edges 下发）
// 工作台「引用关系」页签首次打开时调用；引用操作（确认/忽略/撤销）后 force 重拉。
export async function fetchCites(force = false) {
  if (state.cites.loaded && !force) return
  try {
    const d = await apiGet("/api/cites")
    state.cites.doi = d.citation_doi || []
    state.cites.suggest = d.citation_suggest || []
    state.cites.loaded = true
  } catch (e) { /* 引用边加载失败不阻断页面 */ }
}

// 手动待办 + 到期统计（提醒横幅/徽标）；失败静默（提醒体系不阻断主流程）
export async function refreshTasks() {
  try {
    const d = await apiGet("/api/tasks")
    state.tasks = d.tasks
    state.dueAlert = (d.overdue || 0)   // 2026-11-25：当天到期不算逾期（当天晚上还要做），次日才计入
  } catch (e) { /* keep last state */ }
}

export function topicById(id) {
  return (state.data?.topics || []).find(t => t.id === id)
}

export function allPapers() {
  // 全库唯一论文（跨主题副本去重；is_sm/is_dup 排除，口径与老版导出一致）
  const seen = new Set()
  const out = []
  for (const t of state.data?.topics || []) {
    for (const p of t.papers) {
      if (p.is_sm || p.is_dup || seen.has(p.file)) continue
      seen.add(p.file)
      out.push({ ...p, topic: p.topic || t.name, topicId: t.id })
    }
  }
  return out
}
