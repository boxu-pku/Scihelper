<script setup>
// Dupes.vue — 重复条目检测（后端 /api/refs/dupes：同 DOI 或题名归一化相同）
// 2026-10-26：每份条目可直接删除（移入回收站，保留其余副本）
import { ref, onMounted } from "vue"
import { apiGet } from "../api"
import { state, nav } from "../store"
import { deletePaperFlow } from "../deletePaper"

const data = ref(null)
const busy = ref(false)
async function run() {
  busy.value = true
  try { data.value = await apiGet("/api/refs/dupes") } finally { busy.value = false }
}
onMounted(run)
function open(file) {
  for (const t of state.data?.topics || [])
    for (const p of t.papers)
      if (p.file === file) return nav("/workbench/" + encodeURIComponent(file))
}
async function del(f, pair) {
  const ok = await deletePaperFlow({ file: f, ref: { title: pair.meta[f]?.label || f } })
  if (ok) await run()
}
</script>

<template>
  <div>
    <div class="head-row">
      <h1 class="page-title">重复条目检测</h1>
      <button class="small" :disabled="busy" @click="run">{{ busy ? "检测中…" : "重新检测" }}</button>
    </div>
    <p class="muted small">同一 DOI 或题名归一化相同的条目对。点条目右侧 🗑 删除多余副本（移入回收站，可还原），点条目本体进工作台查看。</p>
    <div v-if="data && !data.pairs.length" class="empty-box">未发现重复条目 ✓</div>
    <div v-for="(pair, i) in (data?.pairs || [])" :key="i" class="card pair">
      <div class="pair-head">
        <span class="chip amber">{{ pair.by === "doi" ? "同 DOI" : "同题名" }}</span>
        <span class="muted small">{{ pair.files.length }} 个文件</span>
      </div>
      <div v-for="f in pair.files" :key="f" class="pair-item">
        <div class="pi-info" @click="open(f)">
          <b>{{ pair.meta[f]?.label || f }}</b>
          <span class="muted small mono">{{ pair.meta[f]?.topic }} · {{ pair.meta[f]?.path }}</span>
        </div>
        <button class="ghost small pi-del" title="删除这份（其余保留，可从回收站还原）" @click.stop="del(f, pair)">🗑 删除</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.head-row { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.page-title { font-size: 21px; }
.pair { padding: 12px 14px; margin-bottom: 10px; }
.pair-head { display: flex; gap: 8px; align-items: center; margin-bottom: 6px; }
.pair-item { padding: 6px 8px; border-radius: var(--radius-s); cursor: pointer; display: flex; align-items: center; gap: 10px; }
.pair-item:hover { background: var(--bg-hover); }
.pi-info { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.pi-del { flex-shrink: 0; }
.pi-del:hover { color: var(--danger); border-color: var(--danger); }
</style>
