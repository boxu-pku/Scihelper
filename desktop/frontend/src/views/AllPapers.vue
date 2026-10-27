<script setup>
import { computed, ref } from "vue"
import PaperCard from "../components/PaperCard.vue"
import { state, allPapers, STATUS } from "../store"

const sort = ref("rating")
const statusF = ref("")
const tagF = ref("")
const q = ref("")

const tagUniverse = computed(() => {
  const s = new Set()
  for (const p of allPapers()) for (const t of p.tags || []) s.add(t)
  return [...s].sort((a, b) => a.localeCompare(b, "zh"))
})
const papers = computed(() => {
  let list = allPapers()
  if (q.value.trim()) {
    const kws = q.value.trim().toLowerCase().split(/\s+/)
    list = list.filter(p => {
      const hay = [p.file, p.ref?.title, p.ref?.doi, p.author_year, p.keywords, (p.tags || []).join(" ")]
        .filter(Boolean).join(" ").toLowerCase()
      return kws.every(k => hay.includes(k))
    })
  }
  if (statusF.value) list = list.filter(p => (p.status || "unread") === statusF.value)
  if (tagF.value) list = list.filter(p => (p.tags || []).includes(tagF.value))
  if (sort.value === "rating") list.sort((a, b) => (b.rating || 0) - (a.rating || 0))
  else if (sort.value === "year") list.sort((a, b) => (b.ref?.year || "").localeCompare(a.ref?.year || ""))
  else list.sort((a, b) => (a.topic || "").localeCompare(b.topic || "", "zh"))
  return list
})
</script>

<template>
  <div>
    <div class="head-row">
      <h1 class="page-title">全部文献</h1>
      <span class="chip blue">{{ papers.length }} 篇（唯一，跨主题去重）</span>
    </div>
    <div class="filter-bar">
      <input v-model="q" placeholder="本地过滤：题名/作者/DOI/标签…" style="width:240px" />
      <label>排序
        <select v-model="sort">
          <option value="rating">星级↓</option>
          <option value="year">年份↓</option>
          <option value="topic">按主题</option>
        </select>
      </label>
      <label>状态
        <select v-model="statusF">
          <option value="">全部</option>
          <option v-for="(m, k) in STATUS" :key="k" :value="k">{{ m.label }}</option>
        </select>
      </label>
      <label v-if="tagUniverse.length">标签
        <select v-model="tagF">
          <option value="">全部</option>
          <option v-for="t in tagUniverse" :key="t" :value="t">#{{ t }}</option>
        </select>
      </label>
    </div>
    <div v-if="papers.length && state.cardView !== 'table'" class="cards-area" :class="{ grid: state.cardView === 'cards', list: state.cardView === 'compact' }">
      <PaperCard v-for="p in papers" :key="p.file" :paper="p" :view="state.cardView" />
    </div>
    <table v-else-if="papers.length" class="card table-view">
      <thead>
        <tr><th>题名</th><th>年份</th><th>期刊</th><th>星级</th><th>状态</th><th>文件</th><th style="width:44px"></th></tr>
      </thead>
      <tbody>
        <PaperCard v-for="p in papers" :key="p.file" :paper="p" view="table-row" />
      </tbody>
    </table>
    <div v-else class="empty-box">没有匹配的文献</div>
  </div>
</template>

<style scoped>
.head-row { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.page-title { font-size: 21px; }
.filter-bar {
  display: flex; align-items: center; gap: 14px; flex-wrap: wrap;
  padding: 10px 14px; margin-bottom: 14px;
  background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
}
.filter-bar label { display: flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--text-2); }
.cards-area.grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; align-items: start; }
.cards-area.grid > :deep(.paper-card) { min-width: 0; }
.cards-area.list { display: flex; flex-direction: column; gap: 8px; }
.table-view { width: 100%; border-collapse: collapse; overflow: hidden; }
.table-view th {
  text-align: left; font-size: 12px; color: var(--text-3); font-weight: 600;
  padding: 9px 10px; border-bottom: 1px solid var(--border-strong);
  background: var(--bg-inset);
}
</style>
