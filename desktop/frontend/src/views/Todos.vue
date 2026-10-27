<script setup>
// Todos.vue — 手动待办（2026-10-27 重制：暖色界面，与问题反馈拆分）
// + 📔 科研日记（按日期回顾）＋ 对标 Todoist/滴答/Things3 优化（2026-10-27 二轮）：
//   优先级色条/分类色点/点击文本内联编辑/展开折叠详情（即时保存）/
//   中文自然语言日期（今天·明天·N天后·周X·N月N日）/⏰到期页签
import { computed, nextTick, reactive, ref } from "vue"
import { apiPost } from "../api"
import { state } from "../store"
import LinkPicker from "../components/LinkPicker.vue"

// 软件内启动悬浮小窗（detached 进程；悬浮窗自身视图里不显示此入口）
async function openFloat() {
  try { await apiPost("/api/float", {}) } catch (e) { alert("悬浮窗启动失败：" + e.message) }
}

const CATS = {
  daily: { label: "🌤 日常事务", color: "#5f9ea0" },
  research: { label: "🔬 科研任务", color: "#9a7bb8" },
}
const URGENCY = [["0", "普通"], ["1", "急"], ["2", "紧急"]]
const todayStr = new Date().toISOString().slice(0, 10)

// ---- 顶层视图：待办 / 科研日记 ----
const view = ref("todo")

// ---- 日记：完成待办 + 阅读记录，按日期分组 ----
const diary = computed(() => {
  const items = []
  for (const t of tasks.value) {
    if (t.done && t.done_at) {
      items.push({ kind: "todo", id: t.id, ts: t.done_at, date: t.done_at.slice(0, 10),
        text: t.text, cat: t.cat, link: t.link || "", note: t.note || "" })
    }
  }
  for (const r of (state.data?.read_log || [])) {
    if (!r.ts) continue
    items.push({ kind: "read", ts: r.ts, date: r.ts.slice(0, 10),
      text: r.title || r.file, topic: r.topic || "", link: "" })
  }
  items.sort((a, b) => b.ts.localeCompare(a.ts))
  const groups = []
  const yest = new Date(Date.now() - 86400000).toISOString().slice(0, 10)
  for (const it of items) {
    let g = groups.find(x => x.date === it.date)
    if (!g) {
      const label = it.date === todayStr ? "今天" : it.date === yest ? "昨天" : it.date
      g = { date: it.date, label, items: [] }
      groups.push(g)
    }
    g.items.push(it)
  }
  return groups
})
const diaryTotal = computed(() => diary.value.reduce((n, g) => n + g.items.length, 0))

// ---- 列表 ----
const tab = ref("all")     // all | daily | research | due（到期）
const showDone = ref(false)
const tasks = computed(() => state.tasks || [])
const open_ = computed(() => tasks.value.filter(t => !t.done))
const doneList = computed(() => tasks.value.filter(t => t.done))
const dueCnt = computed(() => open_.value.filter(t => t.due && t.due <= todayStr).length)
const shown = computed(() => {
  let l = open_.value
  if (tab.value === "due") l = l.filter(t => t.due && t.due <= todayStr)
  else if (tab.value !== "all") l = l.filter(t => t.cat === tab.value)
  // 排序：紧急度降序 → 截止升序（空最后）→ 创建倒序
  return [...l].sort((a, b) => (b.urgency || 0) - (a.urgency || 0)
    || (a.due || "9999").localeCompare(b.due || "9999"))
})
const cnt = c => open_.value.filter(t => t.cat === c).length

function dueState(t) {
  if (!t.due) return null
  if (t.due < todayStr) return { cls: "over", text: "逾期 " + t.due.slice(5) }
  if (t.due === todayStr) return { cls: "today", text: "今天到期" }
  const d = new Date(t.due + "T00:00:00"), n = Math.ceil((d - new Date(todayStr + "T00:00:00")) / 86400000)
  return { cls: "future", text: n <= 3 ? d.getMonth() + 1 + "月" + d.getDate() + "日（" + n + " 天后）" : d.getMonth() + 1 + "月" + d.getDate() + "日" }
}

// ---- 中文自然语言日期（添加时识别，Todoist quick-add 式）----
const WEEK = { "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 0, "天": 0 }
function fmtDate(d) { return d.toISOString().slice(0, 10) }
function parseNaturalDue(text) {
  const today = new Date()
  const at = n => { const d = new Date(today); d.setDate(d.getDate() + n); return fmtDate(d) }
  const pats = [
    [/大后天/, () => at(3)], [/后天/, () => at(2)], [/今天|今日/, () => at(0)], [/明天/, () => at(1)],
    [/(\d{1,3})天后/, m => at(+m[1])],
    [/下{1,2}周[一二三四五六日天]/, m => {
      const want = WEEK[m[0].slice(-1)]
      const d = new Date(today)
      const base = ((want - d.getDay() + 7) % 7) || 7   // 本周最近的那个 X（未来）
      d.setDate(d.getDate() + base + (m[0].startsWith("下下") ? 14 : 7))
      return fmtDate(d)
    }],
    [/周[一二三四五六日天](?![一二三四五六日天])/, m => {
      const want = WEEK[m[0].slice(-1)]
      const d = new Date(today)
      const delta = ((want - d.getDay() + 7) % 7) || 7
      d.setDate(d.getDate() + delta)
      return fmtDate(d)
    }],
    [/(\d{1,2})月(\d{1,2})[日号]?/, m => {
      const d = new Date(today.getFullYear(), +m[1] - 1, +m[2])
      if (d < new Date(today.getFullYear(), today.getMonth(), today.getDate())) d.setFullYear(d.getFullYear() + 1)
      return fmtDate(d)
    }],
  ]
  for (const [rx, fn] of pats) {
    const m = text.match(rx)
    if (m) {
      const due = fn(m)
      const rest = text.replace(m[0], "").replace(/\s+/g, " ").trim()
      return { text: rest, due }
    }
  }
  return { text, due: "" }
}

// ---- 添加（支持自然语言日期：显式选的日期优先）----
const nw = reactive({ text: "", cat: "daily", urgency: "0", due: "" })
async function add() {
  if (!nw.text.trim()) return
  const p = parseNaturalDue(nw.text.trim())
  await post({ action: "add", text: p.text || nw.text.trim(), cat: nw.cat,
               urgency: nw.urgency, due: nw.due || p.due })
  Object.assign(nw, { text: "", due: "" })
}
async function post(body) {
  const d = await apiPost("/api/tasks", body)
  state.tasks = d.tasks
  state.dueAlert = (d.due_today || 0) + (d.overdue || 0)
}

// ---- 展开详情（Things 式渐进披露）+ 即时保存 ----
const expanded = ref("")
function toggleExpand(t) { expanded.value = expanded.value === t.id ? "" : t.id }
async function patchTask(t, patch) {
  try {
    const d = await apiPost("/api/tasks", { action: "update", id: t.id, patch })
    state.tasks = d.tasks
    state.dueAlert = (d.due_today || 0) + (d.overdue || 0)
  } catch (e) { alert("保存失败：" + e.message) }
}

// ---- 内联编辑：点击文本直接改（Enter/失焦保存，Esc 取消）----
const inlineEdit = reactive({ id: "", text: "" })
const vFocus = { mounted: el => el.focus() }
function startInline(t) { inlineEdit.id = t.id; inlineEdit.text = t.text }
async function saveInline() {
  const id = inlineEdit.id
  const v = inlineEdit.text.trim()
  inlineEdit.id = ""
  if (!v) return
  const t = tasks.value.find(x => x.id === id)
  if (t && v !== t.text) await patchTask(t, { text: v })
}

// ---- 条目操作 ----
async function toggle(t) { await post({ action: "toggle", id: t.id }) }
async function remove(t) {
  if (!confirm(`删除待办「${t.text.slice(0, 30)}」？`)) return
  await post({ action: "remove", id: t.id })
}
async function setLink(t, v) { await patchTask(t, { link: v || "" }) }

// ---- 结果链接 ----
const pickerFor = ref("")   // "new"（预留）或任务 id
async function openTask(id) {
  // 打开走后端按 id（支持库外绝对路径；服务端只开已登记链接）
  try { await apiPost("/api/tasks", { action: "open", id }) }
  catch (e) { alert("打开失败：" + e.message) }
}
const sysTodos = computed(() => state.data?.todos || [])
</script>

<template>
  <div class="todo-wrap">
    <div class="t-head">
      <h1 class="page-title">{{ view === "todo" ? "我的待办" : "科研日记" }}</h1>
      <span v-if="view === 'todo'" class="w-chip soft">未完成 {{ open_.length }}</span>
      <span v-if="view === 'todo' && state.dueAlert" class="w-chip hot" title="今天到期与逾期的未完成待办">⏰ {{ state.dueAlert }} 项到期</span>
      <span v-if="view === 'diary'" class="w-chip soft">共 {{ diaryTotal }} 条记录</span>
      <span style="flex:1"></span>
      <button class="w-tab" title="打开置顶悬浮小窗（可收成悬浮球）" @click="openFloat">🪟 悬浮窗</button>
      <div class="t-view-tabs">
        <button class="w-tab" :class="{ on: view === 'todo' }" @click="view = 'todo'">✅ 待办</button>
        <button class="w-tab" :class="{ on: view === 'diary' }" @click="view = 'diary'">📔 科研日记</button>
        <button v-if="view === 'todo'" class="w-tab" :class="{ on: showDone }" @click="showDone = !showDone">
          已完成 {{ doneList.length }} {{ showDone ? "▾" : "▸" }}</button>
      </div>
    </div>

    <!-- ============ 科研日记 ============ -->
    <template v-if="view === 'diary'">
      <p class="muted small" style="margin-bottom:12px">
        按日期回顾完成的待办与读完的文献——科研路上的每一天都算数。
      </p>
      <div v-if="diary.length" class="d-list">
        <div v-for="g in diary" :key="g.date" class="d-day">
          <div class="d-date">
            <b>{{ g.label }}</b>
            <span class="muted small">{{ g.items.filter(i => i.kind === "todo").length }} 项完成 · {{ g.items.filter(i => i.kind === "read").length }} 篇读完</span>
          </div>
          <div v-for="(it, i) in g.items" :key="i" class="d-item">
            <span class="d-time muted small">{{ it.ts.slice(11) }}</span>
            <span class="d-ico">{{ it.kind === "todo" ? "✅" : "📖" }}</span>
            <div class="d-body">
              <div class="d-text">{{ it.text }}</div>
              <div class="d-metas">
                <span v-if="it.kind === 'todo'" class="w-chip soft"><i class="cat-dot" :style="{ background: (CATS[it.cat] || {}).color }"></i>{{ (CATS[it.cat] || {}).label || it.cat }}</span>
                <span v-else-if="it.topic" class="w-chip soft">{{ it.topic }}</span>
                <span v-if="it.note" class="muted small">{{ it.note }}</span>
                <button v-if="it.link" class="w-chip link" :title="it.link" @click="openTask(it.id)">📎 {{ it.link.split('/').pop() }}</button>
              </div>
            </div>
          </div>
        </div>
      </div>
      <div v-else class="t-empty">
        日记还是空的 🌱<br />
        <span class="muted small">完成第一批待办、读完第一篇文献后，这里会记下每一天</span>
      </div>
    </template>

    <!-- ============ 待办 ============ -->
    <template v-else>

    <div class="t-tabs">
      <button v-for="(c, k) in CATS" :key="k" class="w-tab" :class="{ on: tab === k }" @click="tab = k">
        <i class="cat-dot" :style="{ background: c.color }"></i>{{ c.label }} {{ cnt(k) }}</button>
      <button class="w-tab" :class="{ on: tab === 'all' }" @click="tab = 'all'">全部 {{ open_.length }}</button>
      <button class="w-tab due-tab" :class="{ on: tab === 'due' }" @click="tab = 'due'">⏰ 到期 {{ dueCnt }}</button>
    </div>

    <div class="t-add">
      <input v-model="nw.text" class="t-input" placeholder="要做什么？可带日期词：明天 / 周五 / 3天后 / 12月1日（Ctrl+Enter 添加）"
             @keydown.ctrl.enter="add" @keydown.meta.enter="add" />
      <select v-model="nw.cat" class="t-sel">
        <option v-for="(c, k) in CATS" :key="k" :value="k">{{ c.label }}</option>
      </select>
      <select v-model="nw.urgency" class="t-sel">
        <option v-for="[v, l] in URGENCY" :key="v" :value="v">{{ l }}</option>
      </select>
      <input v-model="nw.due" type="date" class="t-sel" title="截止日期（可选；也可在文本里写日期词）" />
      <button class="w-btn" @click="add">＋ 添加</button>
    </div>

    <div v-if="shown.length" class="t-list">
      <div v-for="t in shown" :key="t.id" class="t-item"
           :class="{ u1: t.urgency === 1, u2: t.urgency >= 2 }">
        <div class="t-row">
          <button class="t-check" :title="t.done ? '标记未完成' : '标记完成'" @click="toggle(t)">
            <span v-if="t.done">✓</span>
          </button>
          <div class="t-main" @click="toggleExpand(t)" :title="'点击展开/收起详情'">
            <div v-if="inlineEdit.id !== t.id" class="t-text" title="点击直接编辑" @click.stop="startInline(t)">{{ t.text }}</div>
            <input v-else v-focus v-model="inlineEdit.text" class="t-input inline" @click.stop
                   @keydown.enter.prevent="saveInline" @keydown.esc="inlineEdit.id = ''" @blur="saveInline" />
            <div class="t-metas">
              <span class="w-chip soft"><i class="cat-dot" :style="{ background: (CATS[t.cat] || {}).color }"></i>{{ (CATS[t.cat] || {}).label || t.cat }}</span>
              <span v-if="t.urgency > 0" class="w-chip" :class="t.urgency >= 2 ? 'hot' : 'warm'">
                {{ t.urgency >= 2 ? "🔥 紧急" : "⚡ 急" }}</span>
              <span v-if="dueState(t)" class="w-chip" :class="dueState(t).cls">🕒 {{ dueState(t).text }}</span>
              <button v-if="t.link" class="w-chip link" :title="t.link" @click.stop="openTask(t.id)">📎 {{ t.link.split('/').pop() }}</button>
            </div>
          </div>
          <button class="w-icon" title="删除" @click="remove(t)">🗑</button>
          <button class="t-caret" :title="expanded === t.id ? '收起' : '展开详情'" @click="toggleExpand(t)">
            {{ expanded === t.id ? "▾" : "▸" }}</button>
        </div>
        <div v-if="expanded === t.id" class="t-detail">
          <div class="t-d-row">
            <select :value="t.cat" class="t-sel" title="分类" @change="patchTask(t, { cat: $event.target.value })">
              <option v-for="(c, k) in CATS" :key="k" :value="k">{{ c.label }}</option>
            </select>
            <select :value="String(t.urgency || 0)" class="t-sel" title="紧急度" @change="patchTask(t, { urgency: $event.target.value })">
              <option v-for="[v, l] in URGENCY" :key="v" :value="v">{{ l }}</option>
            </select>
            <input type="date" :value="t.due" class="t-sel" title="截止日期（清空=取消）" @change="patchTask(t, { due: $event.target.value })" />
            <button v-if="!t.link" class="w-btn-ghost" @click="pickerFor = t.id">📎 结果链接</button>
            <template v-else>
              <button class="w-chip link" :title="t.link" @click="openTask(t.id)">📎 {{ t.link.split('/').pop() }}</button>
              <button class="w-btn-ghost" @click="pickerFor = t.id">改</button>
              <button class="w-btn-ghost" title="清除链接" @click="patchTask(t, { link: '' })">✕ 链接</button>
            </template>
          </div>
          <textarea :value="t.note" class="t-input area" rows="2" placeholder="备注（改动后点击别处自动保存）"
                    @change="patchTask(t, { note: $event.target.value })"></textarea>
          <div class="t-d-foot">
            <span class="muted small">创建于 {{ t.created }}</span>
            <span class="muted small">文本点击可改；改动即时保存</span>
          </div>
        </div>
      </div>
    </div>
    <div v-else class="t-empty">这里很干净 🍵<br /><span class="muted small">在上方写一条想做的事吧</span></div>

    <div v-if="showDone && doneList.length" class="t-done">
      <div v-for="t in doneList" :key="t.id" class="t-item done" :class="{ u1: t.urgency === 1, u2: t.urgency >= 2 }">
        <div class="t-row">
          <button class="t-check done" title="恢复为未完成" @click="toggle(t)">✓</button>
          <div class="t-main">
            <div class="t-text">{{ t.text }}</div>
            <div class="t-metas">
              <span class="w-chip soft"><i class="cat-dot" :style="{ background: (CATS[t.cat] || {}).color }"></i>{{ (CATS[t.cat] || {}).label || t.cat }}</span>
              <span v-if="t.done_at" class="muted small">{{ t.done_at }} 完成</span>
              <button v-if="t.link" class="w-chip link" :title="t.link" @click="openTask(t.id)">📎 {{ t.link.split('/').pop() }}</button>
            </div>
          </div>
          <div class="t-ops"><button class="w-icon" title="删除" @click="remove(t)">🗑</button></div>
        </div>
      </div>
    </div>

    <div v-if="sysTodos.length" class="t-sys">
      <div class="t-sys-title">来自文献日报的建议（自动解析，只读）</div>
      <div v-for="(s, i) in sysTodos" :key="i" class="t-sys-item">
        <span>· {{ s.text }}</span><span class="muted small">{{ s.src }}</span>
      </div>
    </div>
    </template>

    <LinkPicker :show="!!pickerFor" @close="pickerFor = ''"
                @pick="v => { const t = tasks.find(x => x.id === pickerFor); if (t) setLink(t, v); pickerFor = '' }" />
  </div>
</template>

<style scoped>
/* —— 暖色局部主题（亮暗两套，只作用于本页） —— */
.todo-wrap {
  --w-bg: #faf5ec; --w-card: #fffdf8; --w-card-2: #fdf8ee;
  --w-border: #eee0c8; --w-border-2: #e0ceac;
  --w-text: #5b4c3d; --w-text-2: #97846f; --w-text-3: #b3a28c;
  --w-accent: #d98a4f; --w-accent-2: #c9722f; --w-accent-soft: #f9e9d8;
  --w-hot: #c74e2c; --w-hot-soft: #f9e2d8;
  --w-ok: #7d9b6b; --w-ok-soft: #edf2e4;
  --w-shadow: 0 2px 10px rgba(140, 100, 50, .08);
  min-height: 100%; padding: 4px 2px;
  color: var(--w-text);
}
[data-theme="dark"] .todo-wrap {
  --w-bg: #221b13; --w-card: #2b2318; --w-card-2: #241d13;
  --w-border: #453824; --w-border-2: #5a4a30;
  --w-text: #e9dcc9; --w-text-2: #bda88d; --w-text-3: #94805f;
  --w-accent: #e09a5f; --w-accent-2: #ebad74; --w-accent-soft: #45311c;
  --w-hot: #e5734c; --w-hot-soft: #48241755;
  --w-ok: #93b07e; --w-ok-soft: #2a3521;
  --w-shadow: 0 2px 10px rgba(0, 0, 0, .35);
}

.page-title { font-size: 21px; margin: 0; color: var(--w-text); }
.t-head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; flex-wrap: wrap; }
.t-view-tabs { display: flex; gap: 8px; }

/* —— 科研日记 —— */
.d-list { display: flex; flex-direction: column; gap: 18px; }
.d-day { background: var(--w-card); border: 1px solid var(--w-border);
  border-radius: 14px; padding: 14px 16px; box-shadow: var(--w-shadow); }
.d-date { display: flex; align-items: baseline; gap: 10px; margin-bottom: 10px;
  padding-bottom: 8px; border-bottom: 1px dashed var(--w-border-2); font-size: 15px; color: var(--w-text); }
.d-item { display: flex; gap: 10px; align-items: flex-start; padding: 7px 4px; border-radius: 10px; }
.d-item:hover { background: var(--w-card-2); }
.d-time { width: 42px; flex-shrink: 0; font-variant-numeric: tabular-nums; }
.d-ico { flex-shrink: 0; }
.d-body { flex: 1; min-width: 0; }
.d-text { font-size: 14px; line-height: 1.55; color: var(--w-text); }
.d-metas { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 4px; }
.t-tabs { display: flex; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
.w-tab {
  border: 1px solid var(--w-border); background: var(--w-card); color: var(--w-text-2);
  border-radius: 999px; padding: 5px 14px; font-size: 13px; cursor: pointer;
}
.w-tab:hover { border-color: var(--w-accent); color: var(--w-accent-2); }
.w-tab.on { background: var(--w-accent-soft); color: var(--w-accent-2); border-color: var(--w-accent); font-weight: 600; }

.t-add {
  display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
  background: var(--w-card); border: 1px solid var(--w-border); border-radius: 14px;
  padding: 12px 14px; margin-bottom: 14px; box-shadow: var(--w-shadow);
}
.t-input {
  flex: 1; min-width: 220px; background: var(--w-card-2); color: var(--w-text);
  border: 1px solid var(--w-border); border-radius: 10px; padding: 8px 12px; font-size: 14px;
}
.t-input:focus { border-color: var(--w-accent); outline: none; }
.t-input.area { width: 100%; flex: none; resize: vertical; font-size: 13px; }
.t-sel {
  background: var(--w-card-2); color: var(--w-text); border: 1px solid var(--w-border);
  border-radius: 10px; padding: 7px 10px; font-size: 13px;
}
.w-btn {
  background: var(--w-accent); color: #fff; border: none; border-radius: 10px;
  padding: 8px 18px; font-size: 13.5px; cursor: pointer; box-shadow: var(--w-shadow); white-space: nowrap;
}
.w-btn:hover { background: var(--w-accent-2); }
.w-btn-ghost {
  background: var(--w-card); color: var(--w-text-2); border: 1px solid var(--w-border-2);
  border-radius: 10px; padding: 7px 14px; font-size: 13px; cursor: pointer; white-space: nowrap;
}
.w-btn-ghost:hover { color: var(--w-accent-2); border-color: var(--w-accent); }

.t-list { display: flex; flex-direction: column; gap: 8px; }
.t-item {
  position: relative;
  background: var(--w-card); border: 1px solid var(--w-border); border-radius: 14px;
  padding: 10px 14px 10px 18px; box-shadow: var(--w-shadow); transition: border-color .15s, opacity .3s;
  display: flex; flex-direction: column; gap: 8px;
}
.t-item::before {   /* 优先级色条（Todoist 式）：急=橙 / 紧急=红橙 */
  content: ""; position: absolute; left: 6px; top: 10px; bottom: 10px; width: 4px;
  border-radius: 2px; background: transparent;
}
.t-item.u1::before { background: var(--w-accent); }
.t-item.u2::before { background: var(--w-hot); }
.t-item:hover { border-color: var(--w-border-2); }
.t-item.done { opacity: .62; }
.t-item.done .t-text { text-decoration: line-through; text-decoration-color: var(--w-text-3); }

.t-row { display: flex; gap: 12px; align-items: flex-start; }
.t-main { flex: 1; min-width: 0; cursor: pointer; }
.t-caret { flex-shrink: 0; background: transparent; border: none; color: var(--w-text-3);
  font-size: 13px; padding: 4px 4px; cursor: pointer; border-radius: 6px; }
.t-caret:hover { color: var(--w-accent-2); background: var(--w-card-2); }
.t-detail { border-top: 1px dashed var(--w-border-2); padding-top: 10px; display: flex; flex-direction: column; gap: 8px; }
.t-d-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.t-d-foot { display: flex; justify-content: space-between; }
.t-input.inline { padding: 4px 10px; font-size: 15px; max-width: 100%; }
.cat-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 4px; vertical-align: baseline; }
.w-tab .cat-dot { margin-right: 3px; }
.due-tab:not(.on) { color: var(--w-hot); }

.t-check {
  width: 22px; height: 22px; border-radius: 50%; flex-shrink: 0; margin-top: 2px;
  border: 2px solid var(--w-border-2); background: transparent; cursor: pointer;
  color: #fff; font-size: 13px; line-height: 1; display: flex; align-items: center; justify-content: center;
  transition: all .15s;
}
.t-check:hover { border-color: var(--w-accent); }
.t-check.done { background: var(--w-ok); border-color: var(--w-ok); }

.t-body { flex: 1; min-width: 0; }
.t-text { font-size: 15px; line-height: 1.55; color: var(--w-text); white-space: pre-wrap; word-break: break-word; }
.t-text:hover { color: var(--w-accent-2); }
.t-metas { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 7px; align-items: center; }
.t-note { font-size: 13px; color: var(--w-text-2); margin-top: 6px;
  background: var(--w-card-2); border-radius: 8px; padding: 6px 10px; white-space: pre-wrap; }

.w-chip {
  font-size: 12px; border-radius: 999px; padding: 2px 10px; white-space: nowrap;
  background: var(--w-card-2); color: var(--w-text-2); border: 1px solid var(--w-border);
}
.w-chip.soft { background: transparent; }
.w-chip.warm { background: var(--w-accent-soft); color: var(--w-accent-2); border-color: transparent; }
.w-chip.hot { background: var(--w-hot-soft); color: var(--w-hot); border-color: transparent; font-weight: 600; }
.w-chip.over { background: var(--w-hot-soft); color: var(--w-hot); border-color: transparent; font-weight: 600; }
.w-chip.today { background: var(--w-accent-soft); color: var(--w-accent-2); border-color: transparent; font-weight: 600; }
.w-chip.future { background: var(--w-card-2); color: var(--w-text-3); border-color: transparent; }
.w-chip.link { cursor: pointer; background: var(--w-ok-soft); color: var(--w-ok); border-color: transparent; }
.w-chip.link:hover { filter: brightness(.96); }
.w-chip.link b { margin-left: 4px; cursor: pointer; }

.t-ops { display: flex; gap: 4px; flex-shrink: 0; }
.w-icon {
  background: transparent; border: none; color: var(--w-text-3); font-size: 15px;
  padding: 4px 6px; border-radius: 8px; cursor: pointer;
}
.w-icon:hover { color: var(--w-accent-2); background: var(--w-card-2); }
.w-icon:hover[title="删除"] { color: var(--w-hot); }

.t-edit { flex: 1; display: flex; flex-direction: column; gap: 8px; }
.t-edit-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }

.t-empty {
  text-align: center; padding: 46px 0 30px; font-size: 16px; color: var(--w-text-2);
  background: var(--w-card); border: 1px dashed var(--w-border-2); border-radius: 14px;
}
.t-done { margin-top: 16px; display: flex; flex-direction: column; gap: 8px; }

.t-sys { margin-top: 22px; padding-top: 12px; border-top: 1px dashed var(--w-border-2); }
.t-sys-title { font-size: 12.5px; color: var(--w-text-3); margin-bottom: 6px; }
.t-sys-item { font-size: 13px; color: var(--w-text-2); display: flex; gap: 10px; justify-content: space-between; padding: 3px 0; }
</style>
