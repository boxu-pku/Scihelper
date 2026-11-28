<script setup>
import { computed, ref, watch } from "vue"
import PaperCard from "../components/PaperCard.vue"
import { state, topicById, STATUS, setCardView } from "../store"
import { apiGet } from "../api"
import { readerHref } from "../openPaper"

const topic = computed(() => topicById(state.route.id))
const sort = ref(localStorage.getItem("lit-sort") || "default")
const statusF = ref("")
const tagF = ref("")
const crossref = ref([])

async function loadCrossref(name) {
  crossref.value = []
  if (!name) return
  try {
    const d = await apiGet("/api/catalog/topic?name=" + encodeURIComponent(name))
    crossref.value = d.crossref || []
  } catch { crossref.value = [] }
}
watch(() => topic.value?.name, name => loadCrossref(name), { immediate: true })

function openCrossref(c) {
  location.hash = readerHref(c.rel)
}
const tagUniverse = computed(() => {
  const s = new Set()
  for (const p of topic.value?.papers || []) for (const t of p.tags || []) s.add(t)
  return [...s].sort((a, b) => a.localeCompare(b, "zh"))
})
const papers = computed(() => {
  let list = [...(topic.value?.papers || [])]
  if (statusF.value) list = list.filter(p => (p.status || "unread") === statusF.value)
  if (tagF.value) list = list.filter(p => (p.tags || []).includes(tagF.value))
  if (sort.value === "recent")
    list.sort((a, b) => (b.added || "").localeCompare(a.added || ""))
  return list
})
watch(sort, v => localStorage.setItem("lit-sort", v))
</script>

<template>
  <div v-if="topic">
    <div class="topic-head">
      <h1 class="page-title">{{ topic.name }}</h1>
      <span class="chip blue">{{ topic.papers.length }} 篇</span>
    </div>

    <div class="filter-bar">
      <label>排序
        <select v-model="sort">
          <option value="default">默认</option>
          <option value="recent">最近入库</option>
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
      <span class="muted small">{{ papers.length }}/{{ topic.papers.length }} 篇</span>
      <span class="view-toggle">
        <button :class="{ small: true, primary: state.cardView === 'cards' }" @click="setCardView('cards')">🗂 卡片</button>
        <button :class="{ small: true, primary: state.cardView === 'compact' }" @click="setCardView('compact')">☰ 紧凑</button>
        <button :class="{ small: true, primary: state.cardView === 'table' }" @click="setCardView('table')">▤ 表格</button>
      </span>
    </div>

    <div v-if="papers.length" class="cards-area" :class="{ grid: state.cardView === 'cards', list: state.cardView === 'compact' }">
      <template v-if="state.cardView !== 'table'">
        <PaperCard v-for="p in papers" :key="p.file" :paper="p" :view="state.cardView" />
      </template>
      <table v-else class="card table-view">
        <thead>
          <tr><th>题名</th><th>年份</th><th>期刊</th><th>星级</th><th>状态</th><th>文件</th><th style="width:44px"></th></tr>
        </thead>
        <tbody>
          <PaperCard v-for="p in papers" :key="p.file" :paper="p" view="table-row" />
        </tbody>
      </table>
    </div>
    <div v-else class="empty-box">当前筛选下没有文献</div>

    <section v-if="crossref.length" class="crossref-box">
      <div class="crossref-head">
        <h2>交叉引用（其它主题，不重复存放）</h2>
        <span class="chip blue">{{ crossref.length }}</span>
        <span class="muted small">同一篇文献只有一份文件，这里只是本主题的入口</span>
      </div>
      <div v-for="c in crossref" :key="c.id + c.rel" class="crossref-item" @click="openCrossref(c)">
        <div class="crossref-main">
          <span class="crossref-file">{{ c.file }}</span>
          <span class="muted small">{{ [c.year, c.venue].filter(Boolean).join(" · ") }}</span>
        </div>
        <span class="chip">{{ c.from_topic }}</span>
      </div>
    </section>
  </div>
  <div v-else class="empty-box">主题不存在（左侧选择主题）</div>
</template>

<style scoped>
.topic-head { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.page-title { font-size: 21px; }
.filter-bar {
  display: flex; align-items: center; gap: 14px; flex-wrap: wrap;
  padding: 10px 14px; margin-bottom: 14px;
  background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius);
}
.filter-bar label { display: flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--text-2); }
.view-toggle { margin-left: auto; display: flex; gap: 4px; }
.cards-area.grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; align-items: start; }
.cards-area.grid > :deep(.paper-card) { min-width: 0; }   /* nowrap 标题不撑爆轨道 */
.cards-area.list { display: flex; flex-direction: column; gap: 8px; }
.table-view { width: 100%; border-collapse: collapse; overflow: hidden; }
.crossref-box { margin-top: 22px; border-top: 1px solid var(--border); padding-top: 14px; }
.crossref-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.crossref-head h2 { font-size: 15px; font-weight: 600; }
.crossref-item {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 8px 10px; border-radius: var(--radius);
  background: var(--bg-card); border: 1px solid var(--border); margin-bottom: 6px; cursor: pointer;
}
.crossref-item:hover { border-color: var(--primary); }
.crossref-main { display: flex; align-items: baseline; gap: 10px; min-width: 0; }
.crossref-file { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.table-view th {
  text-align: left; font-size: 12px; color: var(--text-3); font-weight: 600;
  padding: 9px 10px; border-bottom: 1px solid var(--border-strong);
  background: var(--bg-inset);
}
</style>
