<script setup>
import { onMounted, computed, ref } from "vue"
import SideNav from "./components/SideNav.vue"
import DetailPanel from "./components/DetailPanel.vue"
import Dashboard from "./views/Dashboard.vue"
import TopicView from "./views/TopicView.vue"
import AllPapers from "./views/AllPapers.vue"
import Search from "./views/Search.vue"
import Pool from "./views/Pool.vue"
import Workbench from "./views/Workbench.vue"
import Placeholder from "./components/Placeholder.vue"
import { state, initRouter, refreshData, applyTheme, toggleTheme, nav } from "./store"

const searchQ = ref("")
const view = computed(() => state.route.view)
const known = ["dashboard", "topic", "all", "search", "pool", "workbench"]
const active = computed(() => known.includes(view.value) ? view.value : "")

function doSearch() {
  const q = searchQ.value.trim()
  if (q) nav(`/search?q=${encodeURIComponent(q)}`)
}

onMounted(() => {
  applyTheme()
  initRouter(() => {})
  refreshData()
  addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault()
      document.querySelector(".global-search")?.focus()
    }
  })
})
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <div class="brand">
        <span class="brand-logo">📚</span>
        <span class="brand-name">文献库</span>
      </div>
      <div class="search-wrap">
        <input
          v-model="searchQ" class="global-search" placeholder="检索文献、详解、笔记、PDF 正文…（Ctrl+K）"
          @keydown.enter="doSearch" />
        <span class="search-kbd mono">Ctrl K</span>
      </div>
      <button class="ghost icon-btn" :title="state.theme === 'dark' ? '切换亮色' : '切换暗色'"
              @click="toggleTheme">{{ state.theme === "dark" ? "☀️" : "🌙" }}</button>
    </header>

    <div class="layout">
      <SideNav :active="active" />
      <main class="content fade-in">
        <div v-if="state.loadError" class="empty-box">数据加载失败：{{ state.loadError }}<br />
          <button class="primary" style="margin-top:10px" @click="refreshData">重试</button></div>
        <template v-else-if="state.data">
          <Dashboard v-if="view === 'dashboard'" />
          <TopicView v-else-if="view === 'topic'" />
          <AllPapers v-else-if="view === 'all'" />
          <Search v-else-if="view === 'search'" />
          <Pool v-else-if="view === 'pool'" />
          <Workbench v-else-if="view === 'workbench'" />
          <Placeholder v-else :view="view" />
        </template>
        <div v-else class="empty-box">正在加载文献库数据…</div>
      </main>
      <DetailPanel />
    </div>
  </div>
</template>

<style scoped>
.app-shell { height: 100%; display: flex; flex-direction: column; }
.topbar {
  height: var(--topbar-h);
  display: flex; align-items: center; gap: 16px;
  padding: 0 18px;
  background: var(--bg-card);
  border-bottom: 1px solid var(--border);
}
.brand { display: flex; align-items: center; gap: 8px; font-weight: 700; font-size: 16px; }
.brand-logo { font-size: 20px; }
.search-wrap { flex: 1; max-width: 560px; position: relative; display: flex; align-items: center; }
.global-search { width: 100%; padding: 8px 64px 8px 14px; border-radius: 999px; }
.search-kbd {
  position: absolute; right: 12px;
  font-size: 11px; color: var(--text-3);
  border: 1px solid var(--border-strong); border-radius: 5px; padding: 0 6px;
  pointer-events: none;
}
.icon-btn { font-size: 17px; padding: 6px 10px; }
.layout { flex: 1; display: flex; min-height: 0; }
.content { flex: 1; min-width: 0; overflow: auto; padding: 20px 24px; }
</style>
