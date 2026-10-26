<script setup>
// Smart.vue — 智能集合（Zotero 已保存搜索对标）：队列/★4+/精读中/已复盘
import { computed } from "vue"
import PaperCard from "../components/PaperCard.vue"
import { state, allPapers } from "../store"

const DEFS = {
  queue: { title: "阅读队列", f: p => p.queued },
  star4: { title: "★4 及以上", f: p => (p.rating || 0) >= 4 },
  deep: { title: "精读中", f: p => p.status === "deep" },
  reviewed: { title: "已复盘", f: p => p.status === "reviewed" },
}
const def = computed(() => DEFS[state.route.id] || DEFS.queue)
const papers = computed(() => allPapers().filter(def.value.f)
  .sort((a, b) => (b.rating || 0) - (a.rating || 0)))
</script>

<template>
  <div>
    <div class="head-row">
      <h1 class="page-title">{{ def.title }}</h1>
      <span class="chip blue">{{ papers.length }} 篇</span>
    </div>
    <div v-if="papers.length" class="cards-area" :class="{ grid: state.cardView === 'cards', list: state.cardView === 'compact' }">
      <PaperCard v-for="p in papers" :key="p.file" :paper="p" :view="state.cardView === 'table' ? 'cards' : state.cardView" />
    </div>
    <div v-else class="empty-box">此集合暂无文献</div>
  </div>
</template>

<style scoped>
.head-row { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.page-title { font-size: 21px; }
.cards-area.grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; align-items: start; }
.cards-area.grid > :deep(.paper-card) { min-width: 0; }
.cards-area.list { display: flex; flex-direction: column; gap: 8px; }
</style>
