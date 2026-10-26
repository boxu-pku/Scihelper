// store.js — 全局状态 + mini hash 路由（P2）
import { reactive } from "vue"
import { apiGet } from "./api"

export const STATUS = {
  unread: { label: "未读", cls: "gray" },
  skim: { label: "略读", cls: "blue" },
  deep: { label: "精读", cls: "amber" },
  reviewed: { label: "已复盘", cls: "green" },
}

export const state = reactive({
  data: null,          // /api/data（主题/论文/速记/看板…）
  loading: false,
  loadError: "",
  route: { view: "dashboard", id: "", q: "" },
  selFile: "",         // 详情面板选中的论文（文件名）
  theme: localStorage.getItem("lit-theme") || "",
  cardView: localStorage.getItem("lit-card-view") || "cards",   // cards | compact | table
})

export function applyTheme() {
  const t = state.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")
  document.documentElement.dataset.theme = t
}
export function toggleTheme() {
  state.theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark"
  localStorage.setItem("lit-theme", state.theme)
  applyTheme()
}

function parseHash() {
  // #/topic/01_xxx | #/search?q=... | #/dashboard | #/all
  const h = decodeURIComponent(location.hash.replace(/^#\/?/, ""))
  const [head, tail] = [h.split("?")[0], h.split("?")[1] || ""]
  const q = new URLSearchParams(tail)
  const seg = head.split("/").filter(Boolean)
  const view = seg[0] || "dashboard"
  return { view, id: seg[1] ? decodeURIComponent(seg[1]) : "", q: q.get("q") || "" }
}

export function nav(hash) { location.hash = hash }

export function initRouter(onChange) {
  const emit = () => { state.route = parseHash(); onChange(state.route) }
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
