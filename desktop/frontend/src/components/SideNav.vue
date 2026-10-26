<script setup>
import { computed } from "vue"
import { state, allPapers, nav } from "../store"

defineProps({ active: String })

const topics = computed(() => (state.data?.topics || []))
const uniqCount = computed(() => allPapers().length)
const poolPending = computed(() => state.data?.pool_pending || 0)
</script>

<template>
  <aside class="sidenav">
    <div class="nav-sec">
      <div class="nav-sec-title">收藏夹</div>
      <a class="nav-item" :class="{ on: active === 'dashboard' }" href="#/dashboard">🏠 总览</a>
      <a class="nav-item" :class="{ on: active === 'all' }" href="#/all">
        📑 全部文献
        <span v-if="state.data" class="cnt">{{ uniqCount }}</span>
      </a>
      <a class="nav-item" href="#/search"><span class="cnt-dot">🔍</span> 检索</a>
      <a class="nav-item" href="#/pool">
        📥 文献池 <span v-if="poolPending" class="cnt amber">{{ poolPending }}</span>
      </a>
      <a class="nav-item" href="#/export">📤 引用导出</a>
      <a class="nav-item" href="#/journal">🧭 探索笔记</a>
      <a class="nav-item" href="#/todos">✅ 待办速记</a>
      <a class="nav-item" href="#/docs">📚 学习资料</a>
    </div>
    <div class="nav-sec nav-topics">
      <div class="nav-sec-title">主题（{{ topics.length }}）</div>
      <a v-for="t in topics" :key="t.id" class="nav-item"
         :class="{ on: active === 'topic' && state.route.id === t.id }"
         :href="'#/topic/' + encodeURIComponent(t.id)">
        <span class="nav-topic-name" :title="t.name">{{ t.name }}</span>
        <span class="cnt">{{ t.papers.length }}</span>
      </a>
    </div>
    <div class="nav-foot muted">文献库桌面版 · P2</div>
  </aside>
</template>

<style scoped>
.sidenav {
  width: var(--nav-w);
  flex-shrink: 0;
  display: flex; flex-direction: column;
  background: var(--bg-soft);
  border-right: 1px solid var(--border);
  overflow: hidden;
}
.nav-sec { padding: 12px 8px 4px; }
.nav-sec-title {
  font-size: 11px; color: var(--text-3);
  text-transform: uppercase; letter-spacing: .08em;
  padding: 4px 10px 6px;
}
.nav-topics { flex: 1; overflow-y: auto; padding-bottom: 8px; }
.nav-item {
  display: flex; align-items: center; gap: 6px;
  padding: 6px 10px;
  border-radius: var(--radius-s);
  color: var(--text-2);
  font-size: 13px;
  text-decoration: none;
  margin-bottom: 1px;
}
.nav-item:hover { background: var(--bg-hover); text-decoration: none; color: var(--text); }
.nav-item.on {
  background: var(--primary-soft);
  color: var(--primary);
  font-weight: 600;
}
.nav-topic-name {
  flex: 1; min-width: 0;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.cnt {
  font-size: 11px; color: var(--text-3);
  background: var(--bg-card);
  border-radius: 999px; padding: 0 7px;
}
.cnt.amber { color: var(--warn); background: var(--warn-soft); }
.nav-foot {
  padding: 10px 14px;
  font-size: 11px;
  border-top: 1px solid var(--border);
}
</style>
