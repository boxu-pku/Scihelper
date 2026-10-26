<script setup>
// Authors.vue — 作者（创建者）视图：/api/data 的 authors 聚合（Zotero 创建者列对标）
import { computed, ref } from "vue"
import { state, nav } from "../store"

const q = ref("")
const authors = computed(() => {
  let a = [...(state.data?.authors || [])]
  if (q.value.trim()) {
    const k = q.value.trim().toLowerCase()
    a = a.filter(x => x.name.toLowerCase().includes(k) || x.surname.toLowerCase().includes(k))
  }
  return a
})
function search(name) { nav("/search?q=" + encodeURIComponent(name)) }
</script>

<template>
  <div>
    <div class="head-row">
      <h1 class="page-title">作者视图</h1>
      <span class="chip blue">{{ authors.length }} 位（结构化题录优先聚合）</span>
    </div>
    <div class="filter-bar card">
      <input v-model="q" placeholder="按姓氏过滤…" style="width:220px" />
      <span class="muted small">点击作者 → 全局检索其文献</span>
    </div>
    <div class="grid">
      <div v-for="a in authors" :key="a.surname + a.name" class="card au" @click="search(a.name)">
        <div class="au-name">
          {{ a.name }}
          <span v-if="a.structured" class="chip blue" title="来自结构化题录">结构化</span>
        </div>
        <div class="au-meta muted small">{{ a.count }} 篇 · {{ Object.keys(a.topics || {}).length }} 个主题</div>
        <div class="au-topics muted small">
          <span v-for="e in Object.entries(a.topics || {}).slice(0, 3)" :key="e[0]" class="chip">{{ e[0].replace(/^\d+_/, "") }} {{ e[1] }}</span>
        </div>
      </div>
    </div>
    <div v-if="!authors.length" class="empty-box">无匹配作者</div>
  </div>
</template>

<style scoped>
.head-row { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.page-title { font-size: 21px; }
.filter-bar { display: flex; align-items: center; gap: 14px; padding: 10px 14px; margin-bottom: 14px; }
.grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; align-items: start; }
.au { padding: 12px 14px; cursor: pointer; }
.au:hover { border-color: var(--primary); }
.au-name { font-weight: 600; font-size: 14px; display: flex; gap: 8px; align-items: center; }
.au-meta { margin-top: 3px; }
.au-topics { margin-top: 6px; display: flex; gap: 5px; flex-wrap: wrap; }
</style>
