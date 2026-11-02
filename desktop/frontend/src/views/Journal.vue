<script setup>
// Journal.vue — 探索笔记 = ResearchNotebook 工作台宿主（2026-11-02 定稿）
// 经典 md 笔记模式已下线（其功能被 ResearchNotebook 完整替代）；旧 md 文件
// 仍在 探索笔记/ 目录原样保留，后端 journal API 不变（AI 写入约定继续有效）。
// 集成形态：同源嵌入（/rn 静态 + /api/v1、/data 反代 8001），主题/字体融合，
// 顶栏导航常驻、两侧栏收起（hideNav）。
import { onUnmounted, onMounted, ref, watch } from "vue"
import { apiGet, apiPost } from "../api"
import { state } from "../store"

const RN_URL = "/rn/workbench"
const WEB_EXTERNAL = "http://127.0.0.1:3782/workbench"
const rnReady = ref(false)
const rnErr = ref("")
const rnFrame = ref(null)
let rnTimer = null

// 主题融合：我方 theme/palette → 其 workbench 主题 + --ra-* 变量覆盖
function rnThemeFor() {
  const t = document.documentElement.dataset.theme || state.theme
  if (t === "dark") return "dark"
  return ["warm", "rose"].includes(state.palette) ? "paper" : "lab"
}
function rnFuseTheme() {
  try { localStorage.setItem("researchapp.workbench.theme", rnThemeFor()) } catch { /* 宿主禁用时跳过 */ }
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
    localStorage.setItem("lit.rnBase", "/rn")   // RN BrowserRouter basename
  } catch { /* 宿主禁用 localStorage 时跳过 */ }
  try { await apiPost("/api/rn/start", {}) }
  catch (e) { rnErr.value = "启动服务失败：" + e.message; return }
  let n = 0
  clearInterval(rnTimer)
  rnTimer = setInterval(async () => {
    try {
      const s = await apiGet("/api/rn/status")
      if (s.running) {
        clearInterval(rnTimer)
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

onMounted(() => {
  state.hideNav = true   // RN 模式两侧栏收起（顶栏导航保留）
  rnBoot()
})
onUnmounted(() => {
  clearInterval(rnTimer)
  state.hideNav = false
})

// 我方换主题即时融合
watch(() => [state.theme, state.palette], () => {
  try { localStorage.setItem("researchapp.workbench.theme", rnThemeFor()) } catch { }
  rnFuseTheme()
})
</script>

<template>
  <div class="rn-host">
    <div class="rn-bar card">
      <b>🔬 探索笔记 · ResearchNotebook</b>
      <span class="chip" :class="rnErr ? 'err' : (rnReady ? 'ok' : '')">
        {{ rnErr ? "服务异常" : rnReady ? "运行中" : "启动中…" }}</span>
      <span class="muted small">科研记录 / AI 写作 / 知识中心 / 学习空间——独立本地服务（数据：ResearchNotebook数据/）</span>
      <span style="flex:1"></span>
      <button class="small ghost" title="重载嵌入页" @click="rnReload">↻ 刷新</button>
      <button class="small ghost" title="用系统浏览器打开（独立窗口）" @click="rnExternal">🪟 新窗口</button>
    </div>
    <div v-if="rnErr" class="rn-center card">
      <div style="margin-bottom:10px">{{ rnErr }}</div>
      <button class="primary small" @click="rnBoot">重试启动</button>
    </div>
    <div v-else-if="!rnReady" class="rn-center card">
      <div class="rn-spin"></div>
      正在启动 ResearchNotebook 本地服务（首次约需几秒）…
    </div>
    <iframe v-show="rnReady" ref="rnFrame" class="rn-frame card"
            title="ResearchNotebook 工作台" @load="rnFuseTheme"></iframe>
  </div>
</template>

<style scoped>
.rn-host { display: flex; flex-direction: column; gap: 10px; height: calc(100vh - 150px); min-height: 480px; padding: 4px 2px; }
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
</style>
