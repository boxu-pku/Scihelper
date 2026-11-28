<script setup>
import { computed, onMounted, ref } from "vue"
import { state, allPapers, refreshData } from "../store"
import { apiGet, apiPost } from "../api"

defineProps({ active: String })

// 文献收件箱计数（独立轻接口；Inbox 页操作时也会更新 state.inboxCnt）
onMounted(async () => {
  try { state.inboxCnt = (await apiGet("/api/inbox")).count || 0 } catch { /* 后端未起 */ }
  try { state.litDue = (await apiGet("/api/literature/overview")).due || 0 } catch { /* 后端未起 */ }
})

const allTopics = computed(() => (state.data?.topics || []))
// 隐藏 ./_ 开头的系统目录（.mimosa、_主题回收站 等）；空主题（用户新建）保留显示
const topics = computed(() => allTopics.value.filter(t => !/^[._]/.test(t.id)))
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

// 智能集合折叠（记忆）
const smartOpen = ref(localStorage.getItem("lit-smart-open") !== "0")
function toggleSmart() { smartOpen.value = !smartOpen.value; localStorage.setItem("lit-smart-open", smartOpen.value ? "1" : "0") }

// 主题过滤
const tq = ref("")
const shown = computed(() => {
  if (!tq.value.trim()) return topics.value
  const k = tq.value.trim().toLowerCase()
  return topics.value.filter(t => t.name.toLowerCase().includes(k))
})

// ⋯ 菜单（每行）
const menuFor = ref("")
function toggleMenu(tid) { menuFor.value = menuFor.value === tid ? "" : tid }
function closeMenu() { menuFor.value = "" }
async function op(fn) { closeMenu(); await fn() }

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
  say(r.ok ? "✓ 已重命名" : "✗ " + r.error)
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
    say(r.ok ? `✓ 已导入 ${r.saved.length} 篇` : "✗ " + r.error)
    await refreshData()
  } catch (err) { say("✗ " + err.message) }
}
async function move(t, dir) {
  const list = [...topics.value]
  const i = list.findIndex(x => x.id === t.id)
  const j = i + dir
  if (i < 0 || j < 0 || j >= list.length) return
  ;[list[i], list[j]] = [list[j], list[i]]
  const r = await apiPost("/api/topics", { action: "reorder", order: list.map(x => x.id) })
  say(r.ok ? `✓ 已${dir < 0 ? "上移" : "下移"}（重编号 ${r.renumbered} 项）` : "✗ " + r.error)
  await refreshData()
}
</script>

<template>
  <aside class="sidenav" @mousedown="closeMenu">
    <div class="nav-sec">
      <div class="nav-sec-title nav-fold" @click="toggleSmart">
        <span>智能集合</span><span class="fold">{{ smartOpen ? "▾" : "▸" }}</span>
      </div>
      <template v-if="smartOpen">
        <a class="nav-item" :class="{ on: active === 'smart' && state.route.id === 'queue' }" href="#/smart/queue">📥 阅读队列 <span class="cnt">{{ smartCnt.queue }}</span></a>
        <a class="nav-item" :class="{ on: active === 'smart' && state.route.id === 'star4' }" href="#/smart/star4">⭐ ★4 及以上 <span class="cnt">{{ smartCnt.star4 }}</span></a>
        <a class="nav-item" :class="{ on: active === 'smart' && state.route.id === 'deep' }" href="#/smart/deep">📖 精读中 <span class="cnt">{{ smartCnt.deep }}</span></a>
        <a class="nav-item" :class="{ on: active === 'smart' && state.route.id === 'reviewed' }" href="#/smart/reviewed">✅ 已复盘 <span class="cnt">{{ smartCnt.reviewed }}</span></a>
        <a class="nav-item" :class="{ on: active === 'trash' }" href="#/trash">🗑 回收站 <span class="cnt">{{ state.data?.trash_count || 0 }}</span></a>
        <a class="nav-item" :class="{ on: active === 'inbox' }" href="#/inbox">📫 文献收件箱 <span class="cnt" v-if="state.inboxCnt">{{ state.inboxCnt }}</span></a>
        <a class="nav-item" :class="{ on: active === 'daily' }" href="#/daily">🔎 每日检索 <span class="cnt" v-if="state.litDue" :title="state.litDue + ' 条订阅今天还没跑'">{{ state.litDue }}</span></a>
      </template>
    </div>

    <div class="topic-tools">
      <button class="small new-btn" @click="create">＋ 新建主题</button>
      <input v-model="tq" class="tq" placeholder="搜主题…" />
    </div>

    <div class="nav-sec nav-topics">
      <div class="nav-sec-title">我的主题（{{ shown.length }}）</div>
      <div v-for="t in shown" :key="t.id" class="topic-row">
        <a class="nav-item" :class="{ on: active === 'topic' && state.route.id === t.id }"
           :href="'#/topic/' + encodeURIComponent(t.id)">
          <span class="nav-topic-name" :title="t.name">{{ t.name }}</span>
          <span class="cnt">{{ t.papers.length }}</span>
        </a>
        <button class="dots" title="更多操作" @mousedown.stop @click="toggleMenu(t.id)">⋯</button>
        <div v-if="menuFor === t.id" class="row-menu card" @mousedown.stop>
          <button class="rm-entry" @click="op(() => move(t, -1))">⬆ 上移（自动重编号）</button>
          <button class="rm-entry" @click="op(() => move(t, 1))">⬇ 下移</button>
          <button class="rm-entry" @click="op(() => pick(t.id))">⬆ 导入 PDF</button>
          <button class="rm-entry" @click="op(() => rename(t))">✎ 重命名</button>
          <div class="rm-sep"></div>
          <button class="rm-entry danger" @click="op(() => remove(t))">🗑 删除（入回收站）</button>
        </div>
      </div>
      <div v-if="!shown.length" class="muted small" style="padding:8px 10px">无匹配主题</div>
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
.nav-sec { padding: 10px 8px 2px; }
.nav-sec-title {
  font-size: 11.5px; color: var(--text-3);
  text-transform: uppercase; letter-spacing: .08em;
  padding: 4px 10px 5px;
}
.nav-fold { display: flex; justify-content: space-between; cursor: pointer; user-select: none; }
.nav-fold:hover { color: var(--text-2); }
.fold { font-size: 10px; }
.topic-tools { display: flex; gap: 6px; padding: 6px 10px 8px; align-items: center; }
.new-btn { flex-shrink: 0; font-size: 12.5px; padding: 4px 10px; }
.tq { flex: 1; min-width: 0; font-size: 12.5px; padding: 5px 10px; box-shadow: none; }
.nav-topics { flex: 1; overflow-y: auto; padding-bottom: 8px; position: relative; }
.topic-row { position: relative; }
.topic-row .nav-item { padding-right: 30px; }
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
.cnt { font-size: 12px; color: var(--text-3); background: var(--bg-card); border-radius: 999px; padding: 0 7px; flex-shrink: 0; }
.dots {
  position: absolute; right: 7px; top: 50%; transform: translateY(-50%);
  font-size: 14px; line-height: 1; padding: 2px 7px;
  background: var(--bg-card); border: 1px solid var(--border); border-radius: 6px;
  color: var(--text-2); box-shadow: none; display: none; cursor: pointer;
}
.dots:hover { color: var(--primary); border-color: var(--border-strong); background: var(--bg-hover); }
.topic-row:hover .dots { display: block; }
.row-menu {
  position: absolute; right: 4px; top: calc(100% + 2px); z-index: 120;
  min-width: 190px; padding: 4px; box-shadow: var(--shadow-2);
}
.rm-entry {
  display: block; width: 100%; text-align: left; font-size: 13px;
  background: transparent; border: none; box-shadow: none;
  padding: 6px 10px; border-radius: 6px; color: var(--text); cursor: pointer;
}
.rm-entry:hover { background: var(--primary-soft); color: var(--primary); border: none; }
.rm-entry.danger:hover { background: var(--danger-soft); color: var(--danger); }
.rm-sep { height: 1px; background: var(--border); margin: 3px 6px; }
.nav-foot { padding: 10px 14px; font-size: 12px; border-top: 1px solid var(--border); min-height: 38px; }
</style>
