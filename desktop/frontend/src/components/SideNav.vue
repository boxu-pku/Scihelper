<script setup>
import { computed, ref } from "vue"
import { state, allPapers, refreshData } from "../store"
import { apiPost } from "../api"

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
const msg = ref("")
function say(t) { msg.value = t; setTimeout(() => msg.value = "", 2600) }

async function create() {
  const name = prompt("新主题名称（如 21_新方向）：")
  if (!name || !name.trim()) return
  const r = await apiPost("/api/topics", { action: "create", name: name.trim() })
  say(r.ok ? "✓ 已创建 " + r.id : "✗ " + r.error)
  await refreshData()
}
async function rename(t) {
  const name = prompt("重命名主题：", t.name)
  if (!name || name.trim() === t.name) return
  const r = await apiPost("/api/topics", { action: "rename", id: t.id, name: name.trim() })
  say(r.ok ? "✓ 已重命名（全文索引将自动重建）" : "✗ " + r.error)
  await refreshData()
}
async function remove(t) {
  if (!confirm(`删除主题「${t.name}」（${t.papers.length} 篇）？\n整个文件夹将移入 文献PDF\\_主题回收站，可手工找回。`)) return
  const r = await apiPost("/api/topics", { action: "delete", id: t.id })
  say(r.ok ? "✓ 已移入回收站" : "✗ " + r.error)
  await refreshData()
}
function pick(tid) {
  const inp = document.createElement("input")
  inp.type = "file"; inp.accept = ".pdf"; inp.multiple = true
  inp.onchange = () => onImport(inp, tid)
  inp.click()
}
async function onImport(inp, tid) {
  const files = [...(inp.files || [])].filter(f => /\.pdf$/i.test(f.name))
  if (!files.length) return
  say("导入中（" + files.length + " 个文件）…")
  const payload = []
  for (const f of files) {
    payload.push({ name: f.name, dataURL: await new Promise((ok, no) => {
      const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = no; r.readAsDataURL(f)
    }) })
  }
  try {
    const r = await apiPost("/api/topics", { action: "import", id: tid, files: payload })
    say(r.ok ? `✓ 已导入 ${r.saved.length} 篇到 ${r.topic}` : "✗ " + r.error)
    await refreshData()
  } catch (err) { say("✗ " + err.message) }
}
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
      <div class="nav-sec-title nav-sec-bar">
        <span>我的主题（{{ topics.length }}）</span>
        <span class="nav-ops">
          <button class="op" title="新建主题" @click="create">＋ 新建</button>
        </span>
      </div>
      <div v-for="t in topics" :key="t.id" class="topic-row">
        <a class="nav-item" :class="{ on: active === 'topic' && state.route.id === t.id }"
           :href="'#/topic/' + encodeURIComponent(t.id)">
          <span class="nav-topic-name" :title="t.name">{{ t.name }}</span>
          <span class="cnt">{{ t.papers.length }}</span>
        </a>
        <span class="topic-ops">
          <button class="op" title="导入 PDF" @click="pick(t.id)">⬆</button>
          <button class="op" title="重命名" @click="rename(t)">✎</button>
          <button class="op danger" title="删除（移入回收站）" @click="remove(t)">🗑</button>
        </span>
      </div>
    </div>
    <div class="nav-foot muted">{{ msg || `文献池待处理 ${poolPending}` }}</div>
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
  font-size: 11.5px; color: var(--text-3);
  text-transform: uppercase; letter-spacing: .08em;
  padding: 4px 10px 6px;
}
.nav-sec-bar { display: flex; justify-content: space-between; align-items: center; }
.nav-ops { display: flex; gap: 2px; }
.op {
  font-size: 13px; line-height: 1; padding: 3px 6px;
  background: transparent; border: none; box-shadow: none;
  color: var(--text-3); cursor: pointer; border-radius: 5px;
}
.op:hover { background: var(--bg-hover); color: var(--primary); box-shadow: none; border: none; }
.op.danger:hover { color: var(--danger); }
.nav-topics { flex: 1; overflow-y: auto; padding-bottom: 8px; }
.topic-row { position: relative; }
.topic-row .nav-item { padding-right: 66px; }
.topic-ops {
  position: absolute; right: 6px; top: 50%; transform: translateY(-50%);
  display: none; gap: 1px; background: var(--bg-card);
  border: 1px solid var(--border); border-radius: 6px; padding: 1px;
}
.topic-row:hover .topic-ops { display: flex; }
.nav-item {
  display: flex; align-items: center; gap: 6px;
  padding: 7px 10px;
  border-radius: var(--radius-s);
  color: var(--text-2);
  font-size: 14px;
  text-decoration: none;
  margin-bottom: 1px;
}
.nav-item:hover { background: var(--bg-hover); text-decoration: none; color: var(--text); }
.nav-item.on { background: var(--primary-soft); color: var(--primary); font-weight: 600; }
.nav-topic-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cnt {
  font-size: 12px; color: var(--text-3);
  background: var(--bg-card);
  border-radius: 999px; padding: 0 7px;
}
.nav-foot { padding: 10px 14px; font-size: 12px; border-top: 1px solid var(--border); min-height: 38px; }
</style>
