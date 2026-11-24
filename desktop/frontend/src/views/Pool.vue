<script setup>
import { computed, ref, onMounted } from "vue"
import { apiGet, apiPost } from "../api"
import { state, refreshData } from "../store"

const pool = ref([])
const pending = ref(0)
const tab = ref("main")
const themeF = ref("")
const sort = ref("date")

async function fetchPool() {
  const d = await apiGet("/api/pool")
  pool.value = d.pool || []
  pending.value = d.pool_pending || 0
}
onMounted(fetchPool)

const isDl = e => e.status === "downloaded"
const isFail = e => !isDl(e) && !!e.dl_fail
const inMain = e => !isDl(e) && !isFail(e) && (e.rele === 0 || e.rele >= 3)
const isLow = e => !isDl(e) && !isFail(e) && e.rele > 0 && e.rele < 3

const themes = computed(() => {
  const t = {}
  for (const e of pool.value) if (e.theme) t[e.theme] = (t[e.theme] || 0) + 1
  return Object.entries(t).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "zh"))
})
const list = computed(() => {
  let l = [...pool.value]
  if (themeF.value) l = l.filter(e => e.theme === themeF.value)
  if (sort.value === "rel") l.sort((a, b) => (b.rele || 0) - (a.rele || 0) || (b.added || "").localeCompare(a.added || ""))
  else if (sort.value === "imp") l.sort((a, b) => (b.imp || 0) - (a.imp || 0) || (b.rele || 0) - (a.rele || 0))
  else l.sort((a, b) => (b.added || "").localeCompare(a.added || ""))
  const f = { main: inMain, low: isLow, fail: isFail, dl: isDl, all: () => true }[tab.value]
  return l.filter(f)
})
const tabs = computed(() => [
  ["main", "池中", pool.value.filter(inMain).length],
  ["low", "低相关(1–2)", pool.value.filter(isLow).length],
  ["fail", "下载失败", pool.value.filter(isFail).length],
  ["dl", "已下载", pool.value.filter(isDl).length],
  ["all", "全部", pool.value.length],
])

async function setRel(e, v) {
  await apiPost("/api/pool", { id: e.id, relevance: v })
  await fetchPool()
}
async function toggleFlag(e) {
  await apiPost("/api/pool", {
    id: e.id, flag_doi: !e.flag_doi,
    flag_note: e.flag_doi ? "" : "用户标记于 " + new Date().toISOString().slice(0, 16).replace("T", " "),
  })
  await fetchPool()
}
async function toggleDlFail(e) {
  await apiPost("/api/pool", {
    id: e.id, dl_fail: !e.dl_fail,
    dl_note: e.dl_fail ? "" : "用户标记于 " + new Date().toISOString().slice(0, 16).replace("T", " "),
  })
  await fetchPool(); await refreshData()
}
async function purgeLow() {
  if (!confirm("确定清空全部低相关（1–2 度）条目？此操作不可恢复。")) return
  await apiPost("/api/pool", { purge_low: true })
  await fetchPool(); await refreshData()
}
</script>

<template>
  <div>
    <h1 class="page-title">文献池</h1>
    <p class="muted small page-sub">
      每日检索到的候选文献。评相关度（★1–5）：3 度以上留在池中并作为偏好增强检索；1–2 度进低相关归档；「已下载」由库内 DOI 自动判定。
      也可以直接对 AI 说「帮我搜一批 X 放到池里」，它会把候选直接放进来
    </p>
    <div class="filter-bar card">
      <label>主题
        <select v-model="themeF">
          <option value="">全部主题（{{ themes.length }} 类）</option>
          <option v-for="[t, c] in themes" :key="t" :value="t">{{ t.replace(/^\d+_/, "") }}（{{ c }}）</option>
        </select>
      </label>
      <label>排序
        <select v-model="sort">
          <option value="date">检索日期↓</option>
          <option value="rel">相关性↓</option>
          <option value="imp">AI重要度↓</option>
        </select>
      </label>
      <span class="muted small">当前 {{ list.length }} 条</span>
    </div>
    <div class="pool-tabs">
      <button v-for="[k, label, c] in tabs" :key="k" :class="{ small: true, primary: tab === k }"
              @click="tab = k">{{ label }} {{ c }}</button>
      <button v-if="tab === 'low'" class="small danger-btn" style="margin-left:auto"
              @click="purgeLow">🗑 清空低相关（{{ pool.filter(isLow).length }}）</button>
    </div>

    <div v-if="list.length" class="pool-list">
      <div v-for="e in list" :key="e.id" class="card pool-item">
        <div class="pi-head">
          <a class="pi-title" :href="e.url || '#'" target="_blank" rel="noopener">{{ e.title }}</a>
          <span v-if="e.theme" class="chip blue" title="按主题文件夹归类（自动）">{{ e.theme.replace(/^\d+_/, "") }}</span>
        </div>
        <div class="muted small pi-meta">{{ e.cite || "" }} · 检出于 {{ e.added || "" }}{{ e.doi ? " · DOI " + e.doi : "" }}</div>
        <div v-if="e.note" class="pi-note muted small">{{ e.note }}</div>
        <div v-if="e.comment" class="pi-comment">💬 {{ e.comment }}</div>
        <div v-if="e.flag_doi" class="pi-warn">⚠ 链接/DOI 待核查{{ e.flag_note ? "：" + e.flag_note : "" }}</div>
        <div v-if="e.dl_fail" class="pi-warn amber">⬇ 尝试下载失败{{ e.dl_note ? "：" + e.dl_note : "" }}（已归档，可撤销）</div>
        <div class="pi-foot">
          <span class="stars" @click.stop>
            <span v-for="i in 5" :key="i" class="st" :class="{ on: i <= (e.rele || 0) }"
                  @click="setRel(e, i)">★</span>
          </span>
          <span class="muted small" title="AI重要度：顶刊+2、奠基/综述+1、你评3/4–5再加1/2（5分封顶）">AI重要度 {{ e.imp ?? 0 }}/5</span>
          <span v-if="isDl(e)" class="chip green">已入库{{ e.file ? "：" + e.file : "" }}</span>
          <button class="ghost small" @click="toggleFlag(e)">{{ e.flag_doi ? "撤销核查标记" : "⚠ 链接/DOI 有误" }}</button>
          <button class="ghost small" v-if="!isDl(e)" @click="toggleDlFail(e)">{{ e.dl_fail ? "↩ 撤销下载失败" : "⬇ 下载失败" }}</button>
        </div>
      </div>
    </div>
    <div v-else class="empty-box">此栏暂无条目</div>
  </div>
</template>

<style scoped>
.page-title { font-size: 21px; margin-bottom: 6px; }
.page-sub { margin-bottom: 12px; }
.filter-bar { display: flex; align-items: center; gap: 14px; padding: 10px 14px; margin-bottom: 10px; }
.filter-bar label { display: flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--text-2); }
.pool-tabs { display: flex; gap: 6px; align-items: center; margin-bottom: 12px; flex-wrap: wrap; }
.danger-btn { color: var(--danger); }
.pool-list { display: flex; flex-direction: column; gap: 10px; }
.pool-item { padding: 13px 16px; }
.pi-head { display: flex; align-items: baseline; gap: 8px; }
.pi-title { font-weight: 600; font-size: 14px; color: var(--text); }
.pi-meta { margin-top: 2px; }
.pi-note { margin-top: 4px; }
.pi-comment { margin-top: 6px; font-size: 12.5px; background: var(--warn-soft); border-left: 3px solid var(--warn); border-radius: 6px; padding: 4px 10px; }
.pi-warn { margin-top: 6px; font-size: 12.5px; color: var(--danger); background: var(--danger-soft); border-left: 3px solid var(--danger); border-radius: 6px; padding: 4px 10px; }
.pi-warn.amber { color: var(--warn); background: var(--warn-soft); border-left-color: var(--warn); }
.pi-foot { display: flex; align-items: center; gap: 10px; margin-top: 8px; flex-wrap: wrap; }
.stars { cursor: pointer; user-select: none; letter-spacing: 1px; }
.st { color: var(--text-3); opacity: .55; font-size: 14px; }
.st.on { color: var(--star); opacity: 1; }
</style>
