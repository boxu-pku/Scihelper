<script setup>
import { computed, onMounted, ref } from "vue"
import { state, nav } from "../store"
import { apiGet } from "../api"

const litDue = ref(0)
const litCount = ref(0)
onMounted(async () => {
  try {
    const o = await apiGet("/api/literature/overview")
    litDue.value = o.due || 0
    litCount.value = (o.watches || []).length
    state.litDue = litDue.value
  } catch { /* 后端未起时不显示 */ }
})

const d = computed(() => state.data || {})
const topics = computed(() => d.value.topics || [])
const uniqPapers = computed(() => {
  const seen = new Set()
  let n = 0
  for (const t of topics.value)
    for (const p of t.papers) {
      if (!p.is_sm && !p.is_dup && !seen.has(p.file)) { seen.add(p.file); n++ }
    }
  return n
})
const readCount = computed(() => {
  const st = {}
  for (const t of topics.value) for (const p of t.papers) st[p.file] = p.status
  return Object.values(st).filter(s => s && s !== "unread").length
})
const statCards = computed(() => [
  { label: "文献总数", value: uniqPapers.value, hint: `${topics.value.length} 个主题` },
  { label: "已读 / 有状态", value: readCount.value, hint: "略读+精读+复盘" },
  { label: "阅读队列", value: d.value.queue_count || 0, hint: "待读清单" },
  { label: "文献池待处理", value: d.value.pool_pending || 0, hint: "每日检索候选" },
])
const recent = computed(() => (d.value.read_log || []).slice(0, 8))
const topTopics = computed(() =>
  [...topics.value].sort((a, b) => b.papers.length - a.papers.length).slice(0, 12))
</script>

<template>
  <div class="dash">
    <h1 class="page-title">总览</h1>

    <div class="stat-grid">
      <div v-for="c in statCards" :key="c.label" class="card stat-card">
        <div class="sc-value">{{ c.value }}</div>
        <div class="sc-label">{{ c.label }}</div>
        <div class="sc-hint muted">{{ c.hint }}</div>
      </div>
    </div>

    <a class="card daily-entry" href="#/daily">
      <span class="de-icon">🔎</span>
      <span class="de-main">
        <b>每日检索</b>
        <span class="muted small">订阅新文献、按库内已有反馈控制范围（{{ litCount }} 条订阅）</span>
      </span>
      <span class="chip amber" v-if="litDue">今天还有 {{ litDue }} 条没跑</span>
      <span class="chip green" v-else-if="litCount">今天已跑完</span>
      <span class="de-go">打开 →</span>
    </a>

    <div class="dash-cols">
      <div class="card dash-box">
        <div class="box-title">主题速览</div>
        <div class="topic-chips">
          <a v-for="t in topTopics" :key="t.id" class="topic-chip"
             :href="'#/topic/' + encodeURIComponent(t.id)">
            <span class="tc-name">{{ t.name }}</span>
            <span class="tc-cnt">{{ t.papers.length }}</span>
          </a>
        </div>
      </div>

      <div class="card dash-box">
        <div class="box-title">最近阅读</div>
        <div v-if="recent.length" class="recent-list">
          <div v-for="r in recent" :key="r.ts" class="recent-item">
            <div class="ri-title" :title="r.title || r.file">{{ r.title || r.file }}</div>
            <div class="muted small">{{ r.topic }} · {{ r.ts }}</div>
          </div>
        </div>
        <div v-else class="muted small" style="padding:12px 4px">暂无阅读记录（阅读时在文献卡把状态切到「精读」即可累积）</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.page-title { font-size: 21px; margin-bottom: 16px; }
.stat-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 16px; }
.stat-card { padding: 16px 18px; }
.daily-entry {
  display: flex; align-items: center; gap: 12px; padding: 13px 18px;
  margin-bottom: 16px; text-decoration: none; color: var(--text);
}
.daily-entry:hover { border-color: color-mix(in srgb, var(--primary) 35%, var(--border)); }
.de-icon { font-size: 20px; }
.de-main { display: flex; flex-direction: column; gap: 2px; flex: 1; }
.de-main b { font-size: 14px; }
.de-go { color: var(--primary); font-size: 13px; }
.sc-value { font-size: 30px; font-weight: 700; color: var(--primary); line-height: 1.2; }
.sc-label { font-size: 13px; margin-top: 2px; }
.sc-hint { font-size: 11.5px; }
.dash-cols { display: grid; grid-template-columns: 3fr 2fr; gap: 14px; align-items: start; }
.dash-box { padding: 14px 16px; }
.box-title {
  font-size: 13px; font-weight: 600; color: var(--text-2);
  margin-bottom: 10px;
}
.topic-chips { display: flex; flex-wrap: wrap; gap: 8px; }
.topic-chip {
  display: inline-flex; align-items: center; gap: 6px;
  border: 1px solid var(--border); border-radius: 999px;
  padding: 3px 6px 3px 12px; font-size: 12.5px;
  color: var(--text); text-decoration: none;
  transition: border-color .12s, background .12s;
}
.topic-chip:hover { border-color: var(--primary); background: var(--primary-soft); text-decoration: none; }
.tc-name { max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tc-cnt {
  background: var(--bg-soft); border-radius: 999px; padding: 0 7px;
  font-size: 11px; color: var(--text-3);
}
.recent-item { padding: 6px 2px; border-bottom: 1px dashed var(--border); }
.recent-item:last-child { border-bottom: none; }
.ri-title { font-size: 13px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
