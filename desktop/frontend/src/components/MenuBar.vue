<script setup>
// MenuBar.vue — Zotero 7 风格经典下拉菜单栏（2026-10-26）
import { ref, onMounted, onUnmounted } from "vue"
import { state, nav, toggleTheme, setCardView } from "../store"
import { apiPost } from "../api"
import ThemePicker from "./ThemePicker.vue"
import AISettings from "./AISettings.vue"

const emit = defineEmits(["action"])

const open = ref("")          // 当前展开的菜单 key
const themeOpen = ref(false)  // 🎨 外观（明暗 × 色调）弹层
const aiOpen = ref(false)     // 🤖 AI 设置弹层（2026-11-09）

function toggle(k) { open.value = open.value === k ? "" : k }
function close() { open.value = "" }
function go(hash) { close(); nav(hash) }
async function act(fn) { close(); await fn() }

async function refsBuild() {
  if (!confirm("离线全量重建题录？（引用行解析+池反哺；已有核对/手填记录不会覆盖）")) return
  emit("action", "离线构建中…")
  try { const r = await apiPost("/api/refs/build", { force: false }); emit("action", `✓ 构建：新建 ${r.created}、补全 ${r.filled}`) }
  catch (e) { emit("action", "✗ " + e.message) }
}
async function refsEnrich() {
  if (!confirm("联网补全题录（PDF 首页 DOI → Crossref；后台运行，进度见右下角提示）？")) return
  emit("action", "补全任务已启动…")
  try { const r = await apiPost("/api/refs/enrich", {}); emit("action", `✓ 已启动：目标 ${r.total} 篇`) }
  catch (e) { emit("action", "✗ " + e.message) }
}
async function pdftextBuild() {
  if (!confirm("构建/刷新 PDF 全文索引（后台运行）？")) return
  emit("action", "全文索引构建中…")
  try { const r = await apiPost("/api/pdftext/build", {}); emit("action", `✓ 索引任务：${r.total || ""} 已启动`) }
  catch (e) { emit("action", "✗ " + e.message) }
}

// 2026-11-25：窗口右上角 ✕ 改为收进托盘（服务常驻，悬浮球/待办继续可用）；
// 「退出软件」必须走 pywebview js_api，否则 window.close() 会被托盘逻辑拦成隐藏。
function quitApp() {
  const api = window.pywebview && window.pywebview.api
  if (api && api.exit_app) { api.exit_app(); return }
  window.close()
}
function hideToTray() {
  const api = window.pywebview && window.pywebview.api
  if (api && api.hide_to_tray) { api.hide_to_tray(); return }
  window.close()
}

// 菜单定义（Zotero 7 风格分组；sep=分隔线）
const MENUS = [
  { key: "file", label: "文件", items: [
    { label: "导出（BibTeX/RIS/参考文献表）", go: "#/export" },
    { sep: true },
    { label: "退出软件", act: () => { if (confirm("退出科研通？（窗口右上角 ✕ 只会收进托盘）")) quitApp() } },
    { label: "收进托盘", act: () => hideToTray() },
  ]},
  { key: "edit", label: "编辑", items: [
    { label: "全局搜索（Ctrl+K）", act: () => document.querySelector(".global-search")?.focus() },
  ]},
  { key: "view", label: "查看", items: [
    { label: "卡片视图", act: () => setCardView("cards") },
    { label: "紧凑视图", act: () => setCardView("compact") },
    { label: "表格视图", act: () => setCardView("table") },
    { sep: true },
    { label: "🎨 配色主题…", act: () => { themeOpen.value = true } },
    { label: state.theme === "dark" ? "切换亮色主题" : "切换暗色主题",
      act: () => toggleTheme() },
  ]},
  { key: "lib", label: "文献", items: [
    { label: "全部文献", go: "#/all" },
    { label: "作者视图", go: "#/authors" },
    { sep: true },
    { label: "重复条目检测", go: "#/dupes" },
    { label: "题录缺口清单", go: "#/missing" },
    { label: "回收站（还原/彻底删除）", go: "#/trash" },
    { sep: true },
    { label: "离线全量构建题录", act: refsBuild },
    { label: "联网补全题录（Crossref）", act: refsEnrich },
    { label: "构建 PDF 全文索引", act: pdftextBuild },
  ]},
  { key: "tools", label: "工具", items: [
    { label: "文献池", go: "#/pool" },
    { label: "全局检索", go: "#/search" },
    { label: "探索笔记", go: "#/journal" },
    { label: "待办", go: "#/todos" },
    { label: "🪟 待办悬浮小窗", act: () => apiPost("/api/float", {}).catch(e => emit("action", "✗ " + e.message)) },
    { label: "速记 · 想读", go: "#/notes" },
    { sep: true },
    { label: "🤖 AI 设置…", act: () => { aiOpen.value = true } },
    { label: "问题反馈", go: "#/feedback" },
    { label: "学习资料", go: "#/docs" },
  ]},
  { key: "help", label: "帮助", items: [
    { label: "中文用户手册", go: "#/manual" },
    { label: "使用说明（README）", go: "#/help" },
    { label: "关于科研通", go: "#/help" },
  ]},
]

function onDoc() { close() }
onMounted(() => document.addEventListener("mousedown", onDoc))
onUnmounted(() => document.removeEventListener("mousedown", onDoc))
</script>

<template>
  <nav class="mb-root" @mousedown.stop>
    <div v-for="m in MENUS" :key="m.key" class="mb-item">
      <button class="mb-btn" :class="{ on: open === m.key }" @mousedown.prevent @click="toggle(m.key)">
        {{ m.label }}
      </button>
      <div v-if="open === m.key" class="mb-drop card">
        <template v-for="(it, i) in m.items" :key="i">
          <div v-if="it.sep" class="mb-sep"></div>
          <a v-else-if="it.go" class="mb-entry" :href="it.go" @click="close()">{{ it.label }}</a>
          <button v-else-if="it.act" class="mb-entry" @click="act(it.act)">{{ it.label }}</button>
        </template>
      </div>
    </div>
  </nav>
  <ThemePicker :show="themeOpen" @close="themeOpen = false" />
  <AISettings :show="aiOpen" @close="aiOpen = false" @saved="emit('action', 'AI 配置已保存 ✓')" />
</template>

<style scoped>
.mb-root { display: flex; align-items: center; gap: 1px; }
.mb-item { position: relative; }
.mb-btn {
  font-size: 12.5px; color: var(--text-2);
  background: transparent; border: none;
  padding: 4px 9px; border-radius: 6px; cursor: pointer;
}
.mb-btn:hover, .mb-btn.on { background: var(--bg-hover); color: var(--text); }
.mb-drop {
  position: absolute; top: calc(100% + 4px); left: 0; z-index: 100;
  min-width: 200px; padding: 5px;
  box-shadow: var(--shadow-2);
}
.mb-entry {
  display: block; width: 100%; text-align: left;
  font-size: 12.5px; color: var(--text);
  background: transparent; border: none;
  padding: 6px 12px; border-radius: 6px; cursor: pointer;
  text-decoration: none;
}
.mb-entry:hover { background: var(--primary-soft); color: var(--primary); text-decoration: none; }
.mb-sep { height: 1px; background: var(--border); margin: 4px 8px; }
</style>
