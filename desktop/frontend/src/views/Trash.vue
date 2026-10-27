<script setup>
// Trash.vue — 文献回收站（对标 Zotero Trash）：还原 / 彻底删除 / 清空
import { ref, onMounted } from "vue"
import { apiGet, apiPost } from "../api"
import { refreshData } from "../store"

const data = ref(null)
const msg = ref("")
const busy = ref(false)
async function load() {
  try { data.value = await apiGet("/api/trash") } catch (e) { msg.value = "✗ " + e.message }
}
onMounted(load)
function say(t) { msg.value = t; setTimeout(() => msg.value = "", 3000) }
async function restore(e) {
  if (!confirm(`还原「${e.title || e.label}」到原位置？`)) return
  busy.value = true
  try {
    await apiPost("/api/trash", { restore: e.ts })
    say("✓ 已还原：" + (e.title || e.label))
    await load(); await refreshData()
  } catch (err) { say("✗ " + err.message) } finally { busy.value = false }
}
async function purge(e) {
  if (!confirm(`彻底删除「${e.title || e.label}」？\n\n文件将被永久删除，不可恢复。`)) return
  busy.value = true
  try {
    await apiPost("/api/trash", { purge: e.ts })
    say("✓ 已彻底删除")
    await load(); await refreshData()
  } catch (err) { say("✗ " + err.message) } finally { busy.value = false }
}
async function purgeAll() {
  const n = (data.value?.entries || []).length
  if (!n || !confirm(`清空回收站（${n} 项）？\n\n所有文件将被永久删除，不可恢复。`)) return
  busy.value = true
  try {
    await apiPost("/api/trash", { purge_all: true })
    say("✓ 回收站已清空")
    await load(); await refreshData()
  } catch (err) { say("✗ " + err.message) } finally { busy.value = false }
}
</script>

<template>
  <div>
    <div class="head-row">
      <h1 class="page-title">回收站</h1>
      <span class="chip amber">{{ data?.count || 0 }} 项</span>
      <span style="flex:1"></span>
      <button v-if="data?.count" class="small" :disabled="busy" @click="purgeAll">清空回收站</button>
    </div>
    <p class="muted small" style="margin-bottom:10px">
      删除的文献暂存于 研究文献库\_文献回收站：可还原回原位置（题录/星级/标签/笔记一并恢复），或彻底删除释放空间。
    </p>
    <div v-if="msg" class="muted small" style="margin-bottom:8px">{{ msg }}</div>
    <div v-if="data && !data.count" class="empty-box">回收站是空的 ✓</div>
    <div v-for="e in (data?.entries || [])" :key="e.ts" class="card entry">
      <div class="e-main">
        <b>{{ e.title || e.label }}</b>
        <span class="muted small mono">{{ e.file }}</span>
        <span class="muted small">
          {{ e.topics.join(" · ") }}<template v-if="e.copies > 1">（{{ e.copies }} 个副本）</template><template v-if="e.has_note"> · 含笔记</template><template v-if="e.extras"> · 配套资料 ×{{ e.extras }}</template> · 删除于 {{ e.deleted_at }}
        </span>
      </div>
      <div class="e-ops">
        <button class="small" :disabled="busy" @click="restore(e)">↩ 还原</button>
        <button class="ghost small danger" :disabled="busy" @click="purge(e)">🗑 彻底删除</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.head-row { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.page-title { font-size: 21px; }
.entry { display: flex; align-items: center; gap: 12px; padding: 12px 14px; margin-bottom: 10px; }
.e-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.e-main b { font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.e-ops { display: flex; gap: 6px; flex-shrink: 0; }
.danger:hover { color: var(--danger); border-color: var(--danger); }
</style>
