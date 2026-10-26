<script setup>
// Missing.vue — 题录缺口清单（/api/refs/missing：缺 DOI/题名/年份）
import { ref, onMounted, computed } from "vue"
import { apiGet } from "../api"
import { nav } from "../store"

const data = ref(null)
const gapF = ref("")
async function run() {
  data.value = await apiGet("/api/refs/missing")
}
onMounted(run)
const list = computed(() => {
  const m = data.value?.missing || []
  if (!gapF.value) return m
  return m.filter(x => x.gaps.includes(gapF.value))
})
const cnt = g => (data.value?.missing || []).filter(x => x.gaps.includes(g)).length
</script>

<template>
  <div>
    <div class="head-row">
      <h1 class="page-title">题录缺口清单</h1>
      <button class="small" @click="run">刷新</button>
    </div>
    <p class="muted small">按缺口筛选后，可到「文献 → 联网补全题录」批量处理（Crossref）。</p>
    <div class="filter-bar card">
      <button v-for="g in ['doi', 'title', 'year']" :key="g" :class="{ small: true, primary: gapF === g }"
              @click="gapF = gapF === g ? '' : g">缺 {{ { doi: 'DOI', title: '题名', year: '年份' }[g] }}（{{ cnt(g) }}）</button>
      <span class="muted small">共 {{ data?.total ?? '—' }} 篇唯一文献，缺口 {{ data?.missing?.length ?? 0 }} 篇</span>
    </div>
    <div v-for="m in list" :key="m.file" class="card miss" @click="nav('/workbench/' + encodeURIComponent(m.file))">
      <b>{{ m.label || m.file }}</b>
      <span class="muted small">{{ m.topic }} · {{ m.no_record ? '完全无记录' : '缺 ' + m.gaps.join('/') }}<template v-if="m.expect_no_doi">（此类通常无 DOI，属正常）</template></span>
    </div>
    <div v-if="data && !list.length" class="empty-box">当前筛选下无缺口 ✓</div>
  </div>
</template>

<style scoped>
.head-row { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.page-title { font-size: 21px; }
.filter-bar { display: flex; gap: 6px; align-items: center; padding: 10px 12px; margin-bottom: 12px; flex-wrap: wrap; }
.miss { padding: 9px 14px; margin-bottom: 6px; cursor: pointer; display: flex; flex-direction: column; }
.miss:hover { border-color: var(--primary); }
</style>
