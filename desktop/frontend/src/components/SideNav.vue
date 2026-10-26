<script setup>
import { computed } from "vue"
import { state, allPapers } from "../store"

defineProps({ active: String })

const topics = computed(() => (state.data?.topics || []))
const poolPending = computed(() => state.data?.pool_pending || 0)
const smartCnt = computed(() => {
  const ps = allPapers()
  return {
    queue: ps.filter(p => p.queued).length,
    star4: ps.filter(p => (p.rating || 0) >= 4).length,
    deep: ps.filter(p => p.status === "deep").length,
    reviewed: ps.filter(p => p.status === "reviewed").length,
  }
})
</script>

<template>
  <aside class="sidenav">
    <div class="nav-sec">
      <div class="nav-sec-title">智能集合</div>
      <a class="nav-item" :class="{ on: active === 'smart' && state.route.id === 'queue' }"
         href="#/smart/queue">📥 阅读队列 <span class="cnt">{{ smartCnt.queue }}</span></a>
      <a class="nav-item" :class="{ on: active === 'smart' && state.route.id === 'star4' }"
         href="#/smart/star4">⭐ ★4 及以上 <span class="cnt">{{ smartCnt.star4 }}</span></a>
      <a class="nav-item" :class="{ on: active === 'smart' && state.route.id === 'deep' }"
         href="#/smart/deep">📖 精读中 <span class="cnt">{{ smartCnt.deep }}</span></a>
      <a class="nav-item" :class="{ on: active === 'smart' && state.route.id === 'reviewed' }"
         href="#/smart/reviewed">✅ 已复盘 <span class="cnt">{{ smartCnt.reviewed }}</span></a>
    </div>
    <div class="nav-sec nav-topics">
      <div class="nav-sec-title">我的主题（{{ topics.length }}）</div>
      <a v-for="t in topics" :key="t.id" class="nav-item"
         :class="{ on: active === 'topic' && state.route.id === t.id }"
         :href="'#/topic/' + encodeURIComponent(t.id)">
        <span class="nav-topic-name" :title="t.name">{{ t.name }}</span>
        <span class="cnt">{{ t.papers.length }}</span>
      </a>
    </div>
    <div class="nav-foot muted">文献池待处理 {{ poolPending }} · 文献库桌面版</div>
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
.nav-foot {
  padding: 10px 14px;
  font-size: 11px;
  border-top: 1px solid var(--border);
}
</style>
