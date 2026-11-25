<script setup>
// Todos.vue — 手动待办（2026-10-27 重制；2026-11-01 三轮打磨）
// 本轮：圆形打勾（可填色，紧急红/会议蓝/手动色板）＋完成划线常显不消失＋
//   回车即添加＋编辑卡丝滑展开（grid-rows 动画）＋📅会议子类＋会议纪要（展开卡
//   编辑/完成会议自动唤起/日记回放）＋悬浮窗开机自启开关（HKCU Run）
import { computed, onMounted, reactive, ref } from "vue"
import { apiGet, apiPost } from "../api"
import { state } from "../store"
import LinkPicker from "../components/LinkPicker.vue"

// 软件内启动悬浮小窗（detached 进程；悬浮窗自身视图里不显示此入口）
async function openFloat() {
  try { await apiPost("/api/float", {}) } catch (e) { alert("悬浮窗启动失败：" + e.message) }
}

// 悬浮窗开机自启（HKCU Run 键，wscript 隐形拉起 待办悬浮窗.vbs）
const autoStart = ref(false)
const autoStartKnown = ref(false)
onMounted(async () => {
  try { autoStart.value = !!(await apiGet("/api/float/autostart")).enabled } catch { /* 保持关 */ }
  autoStartKnown.value = true
})
async function toggleAutoStart() {
  try {
    const d = await apiPost("/api/float/autostart", { on: !autoStart.value })
    autoStart.value = !!d.enabled
  } catch (e) { alert("设置失败：" + e.message) }
}

const CATS = {
  daily: { label: "🌤 日常事务", color: "#5f9ea0" },
  research: { label: "🔬 科研任务", color: "#9a7bb8" },
  meeting: { label: "📅 会议", color: "#3b7dd8" },
}
const URGENCY = [["0", "普通"], ["1", "急"], ["2", "紧急"]]
// 圆圈手动色板（"" = 自动：紧急红 / 会议蓝 / 其余中性）
const RING_COLORS = ["", "#c74e2c", "#3b7dd8", "#d98a4f", "#7d9b6b", "#9a7bb8", "#c9a227", "#5f9ea0"]
const todayStr = new Date().toISOString().slice(0, 10)

// 圆圈自动色（2026-11-01 二轮：默认也有色）——手动色 > 紧急红 > 分类色兜底
const CAT_COLORS = { daily: "#5f9ea0", research: "#9a7bb8", meeting: "#3b7dd8" }
function ringColor(t) {
  if (t.color) return t.color
  if ((t.urgency || 0) >= 2) return "#c74e2c"
  return CAT_COLORS[t.cat] || ""
}
function ringStyle(t) {
  const c = ringColor(t)
  if (!c) return {}
  return t.done ? { background: c, borderColor: c }
                : { borderColor: c, background: c + "26" }   // ≈15% 透明填充
}

// ---- 顶层视图：待办 / 科研日记 ----
const view = ref("todo")

// ---- 日记：完成待办 + 阅读记录，按日期分组 ----
const diary = computed(() => {
  const items = []
  for (const t of tasks.value) {
    if (t.done && t.done_at) {
      items.push({ kind: "todo", id: t.id, ts: t.done_at, date: t.done_at.slice(0, 10),
        text: t.text, cat: t.cat, link: t.link || "", note: t.note || "",
        minutes: t.minutes || "" })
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
const tab = ref("all")     // all | daily | research | meeting | due（到期）| done（已完成）
const hideDone = ref(false)   // 完成项默认常显（划线置底），可一键隐藏；done 页签下强制全显
const tasks = computed(() => state.tasks || [])
const open_ = computed(() => tasks.value.filter(t => !t.done))
const doneList = computed(() => tasks.value.filter(t => t.done))
const dueCnt = computed(() => open_.value.filter(t => t.due && t.due <= todayStr).length)
const shownOpen = computed(() => {
  if (tab.value === "done") return []   // 已完成页签只看完成的
  let l = open_.value
  if (tab.value === "due") l = l.filter(t => t.due && t.due <= todayStr)
  else if (tab.value !== "all") l = l.filter(t => t.cat === tab.value)
  // 排序：紧急度降序 → 截止升序（空最后）
  return [...l].sort((a, b) => (b.urgency || 0) - (a.urgency || 0)
    || (a.due || "9999").localeCompare(b.due || "9999"))
})
const shownDone = computed(() => {
  if (tab.value === "done") {
    // 已完成页签：全量、按完成时间倒序
    return [...doneList.value].sort((a, b) => (b.done_at || "").localeCompare(a.done_at || ""))
  }
  if (hideDone.value || tab.value === "due") return []
  let l = doneList.value
  if (tab.value !== "all") l = l.filter(t => t.cat === tab.value)
  return [...l].sort((a, b) => (b.done_at || "").localeCompare(a.done_at || ""))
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

// ---- 添加（回车即添加；自然语言日期：显式选的日期优先）----
const nw = reactive({ text: "", cat: "daily", urgency: "0", due: "" })
async function add() {
  if (!nw.text.trim()) return
  const p = parseNaturalDue(nw.text.trim())
  await post({ action: "add", text: p.text || nw.text.trim(), cat: nw.cat,
               urgency: nw.urgency, due: nw.due || p.due })
  Object.assign(nw, { text: "", due: "" })
}
// 2026-11-05：IME 合成态防护——中文输入候选窗未关时按回车是"选词"，
// 此时 v-model 尚未更新（Vue 合成期不更新模型），直接 add() 会拿到合成前
// 的空文本而静默返回（用户报"回车没法加入新条目"）。合成中的回车不触发添加，
// 待 compositionend 后再按回车即可正常提交。
function onAddEnter(e) {
  if (e.isComposing || e.keyCode === 229) return
  e.preventDefault()
  add()
}
async function post(body) {
  const d = await apiPost("/api/tasks", body)
  state.tasks = d.tasks
  state.dueAlert = (d.due_today || 0) + (d.overdue || 0)
}

// ---- 展开详情（丝滑 grid 动画）+ 手动保存 ----
// 本地草稿与待办列表刷新隔离，避免输入备注时被自动保存/状态回写覆盖。
const expanded = ref("")
const drafts = reactive({})
const draftBase = reactive({})   // 服务端基线：只提交实际修改，避免双窗口旧草稿回写
const saving = ref(false)
const savedFor = ref("")
let savedTimer = null
function makeDraft(t) {
  return {
    cat: t.cat || "daily", urgency: String(t.urgency || 0), due: t.due || "",
    color: t.color || "", note: t.note || "", minutes: t.minutes || "",
  }
}
function ensureDraft(t) {
  if (!drafts[t.id]) {
    drafts[t.id] = makeDraft(t)
    draftBase[t.id] = makeDraft(t)
  }
}
function syncDraft(saved, submitted = {}) {
  // 干净字段/仍等于提交快照的字段可同步；保存期间继续输入的内容必须保留。
  const d = drafts[saved.id], b = draftBase[saved.id]
  if (!d || !b) return
  const fresh = makeDraft(saved)
  for (const k of Object.keys(fresh)) {
    if (d[k] === b[k] || (k in submitted && d[k] === submitted[k])) d[k] = fresh[k]
    b[k] = fresh[k]
  }
}
function toggleExpand(t) {
  expanded.value = expanded.value === t.id ? "" : t.id
  if (expanded.value) ensureDraft(t)
}
function detailDirty(t) {
  const d = drafts[t.id], b = draftBase[t.id]
  return !!(d && b && Object.keys(d).some(k => d[k] !== b[k]))
}
async function patchTask(t, patch) {
  try {
    const d = await apiPost("/api/tasks", { action: "update", id: t.id, patch })
    state.tasks = d.tasks
    state.dueAlert = (d.overdue || 0)   // 当天到期不算逾期
    const saved = d.tasks.find(x => x.id === t.id) || null
    if (saved) syncDraft(saved, patch)
    return saved
  } catch (e) { alert("保存失败：" + e.message); return null }
}
async function saveDetail(t) {
  if (saving.value || !detailDirty(t)) return
  saving.value = true
  const d = drafts[t.id], b = draftBase[t.id]
  const payload = {}
  for (const k of Object.keys(d)) if (d[k] !== b[k]) payload[k] = d[k]
  const saved = await patchTask(t, payload)
  if (saved) {
    savedFor.value = detailDirty(t) ? "" : t.id
    clearTimeout(savedTimer)
    savedTimer = setTimeout(() => { if (savedFor.value === t.id) savedFor.value = "" }, 2600)
    if (!detailDirty(t)) minutesPing.value = ""
  }
  saving.value = false
}
function resetDetail(t) {
  drafts[t.id] = makeDraft(t)
  draftBase[t.id] = makeDraft(t)
  minutesPing.value = ""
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
async function toggle(t) {
  const wasDone = t.done
  await post({ action: "toggle", id: t.id })
  // 会议待办首次完成且尚无纪要 → 自动展开并唤起纪要区（会后趁热记录）
  if (!wasDone && t.cat === "meeting" && !(t.minutes || "").trim()) {
    hideDone.value = false                 // 完成卡必须真的可见，不能只设置 expanded
    if (tab.value === "due") tab.value = "all"
    expanded.value = t.id
    ensureDraft(t)
    minutesPing.value = t.id
  }
}
const minutesPing = ref("")   // 刚完成的会议待办：纪要区给提示边框
const editMinutesDone = ref("")   // 完成卡里点"编辑"切回纪要编辑态
async function remove(t) {
  if (!confirm(`删除待办「${t.text.slice(0, 30)}」？`)) return
  await post({ action: "remove", id: t.id })
}
async function setLink(t, v) { await patchTask(t, { link: v || "" }) }

// ---- 结果链接 ----
const pickerFor = ref("")
const pickingFor = ref("")
async function openTask(id) {
  try { await apiPost("/api/tasks", { action: "open", id }) }
  catch (e) { alert("打开失败：" + e.message) }
}
// 主页面也提供一键系统文件选择；只写 link，不提交详情草稿。
async function pickResult(t) {
  if (pickingFor.value) return
  pickingFor.value = t.id
  try {
    const r = await apiGet("/api/pickfile?type=file&filter=all")
    if (r.path) await setLink(t, r.path)
  } catch (e) { alert("选择文件失败：" + e.message) }
  finally { pickingFor.value = "" }
}
const sysTodos = computed(() => state.data?.todos || [])
</script>

<template>
  <div class="todo-wrap">
    <div class="t-head">
      <h1 class="page-title">{{ view === "todo" ? "我的待办" : "科研日记" }}</h1>
      <span v-if="view === 'todo'" class="w-chip soft">未完成 {{ open_.length }}</span>
      <span v-if="view === 'todo' && state.dueAlert" class="w-chip hot" title="已逾期的未完成待办（当天到期的不算，次日才计入）">⏰ {{ state.dueAlert }} 项逾期</span>
      <span v-if="view === 'diary'" class="w-chip soft">共 {{ diaryTotal }} 条记录</span>
      <span style="flex:1"></span>
      <button v-if="view === 'todo' && autoStartKnown" class="w-tab" :class="{ on: autoStart }"
              :title="autoStart ? '开机自动拉起悬浮球（已开启）' : '开机自动拉起悬浮球（当前关）'"
              @click="toggleAutoStart">🚀 开机自启{{ autoStart ? "·开" : "·关" }}</button>
      <button v-if="view === 'todo'" class="w-tab" title="打开置顶悬浮小窗（可收成悬浮球）" @click="openFloat">🪟 悬浮窗</button>
      <div class="t-view-tabs">
        <button class="w-tab" :class="{ on: view === 'todo' }" @click="view = 'todo'">✅ 待办</button>
        <button class="w-tab" :class="{ on: view === 'diary' }" @click="view = 'diary'">📔 科研日记</button>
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
              <div v-if="it.minutes" class="d-minutes">
                <div class="d-min-title">📝 会议纪要</div>
                <div class="d-min-body">{{ it.minutes }}</div>
              </div>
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
      <button class="w-tab done-tab" :class="{ on: tab === 'done' }" @click="tab = 'done'">✅ 已完成 {{ doneList.length }}</button>
      <span style="flex:1"></span>
      <button v-if="doneList.length && tab !== 'done'" class="w-tab" @click="hideDone = !hideDone">
        {{ hideDone ? `▸ 显示已完成 ${doneList.length}` : `▾ 隐藏已完成 ${doneList.length}` }}</button>
    </div>

    <div class="t-add">
      <input v-model="nw.text" class="t-input" placeholder="要做什么？回车即添加；可带日期词：明天 / 周五 / 3天后 / 12月1日"
             @keydown.enter="onAddEnter" />
      <select v-model="nw.cat" class="t-sel">
        <option v-for="(c, k) in CATS" :key="k" :value="k">{{ c.label }}</option>
      </select>
      <select v-model="nw.urgency" class="t-sel">
        <option v-for="[v, l] in URGENCY" :key="v" :value="v">{{ l }}</option>
      </select>
      <input v-model="nw.due" type="date" class="t-sel" title="截止日期（可选；也可在文本里写日期词）" />
      <button class="w-btn" @click="add">＋ 添加</button>
    </div>

    <div v-if="shownOpen.length || shownDone.length" class="t-list">
      <div v-for="t in shownOpen" :key="t.id" class="t-item">
        <div class="t-row">
          <button class="t-check" :style="ringStyle(t)" title="标记完成" @click="toggle(t)">
            <svg v-if="t.done" viewBox="0 0 16 16" width="11" height="11" aria-hidden="true">
              <path d="M2.5 8.5 6 12 13.5 4" fill="none" stroke="#fff" stroke-width="2.4"
                    stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </button>
          <div class="t-main" @click="toggleExpand(t)" :title="'点击展开/收起详情'">
            <div v-if="inlineEdit.id !== t.id" class="t-text" title="点击直接编辑" @click.stop="startInline(t)">{{ t.text }}</div>
            <input v-else v-focus v-model="inlineEdit.text" class="t-input inline" @click.stop
                   @keydown.enter.prevent="saveInline" @keydown.esc="inlineEdit.id = ''" @blur="saveInline" />
            <div v-if="t.note" class="t-note">{{ t.note }}</div>
            <div class="t-metas">
              <span v-if="dueState(t)" class="w-chip due" :class="dueState(t).cls">🕒 {{ dueState(t).text }}</span>
              <span class="w-chip soft"><i class="cat-dot" :style="{ background: (CATS[t.cat] || {}).color }"></i>{{ (CATS[t.cat] || {}).label || t.cat }}</span>
              <span v-if="t.urgency > 0" class="w-chip" :class="t.urgency >= 2 ? 'hot' : 'warm'">
                {{ t.urgency >= 2 ? "🔥 紧急" : "⚡ 急" }}</span>
              <span v-if="(t.minutes || '').trim()" class="w-chip min" title="已写会议纪要">📝 纪要</span>
              <button v-if="t.link" class="w-chip link" :title="t.link" @click.stop="openTask(t.id)">📎 {{ t.link.split('/').pop() }}</button>
            </div>
          </div>
          <button class="w-icon" title="删除" @click="remove(t)">🗑</button>
          <button class="t-caret" :title="expanded === t.id ? '收起' : '展开详情'" @click="toggleExpand(t)">
            {{ expanded === t.id ? "收起" : "编辑" }}</button>
        </div>
        <Transition name="exp">
          <div v-if="expanded === t.id" class="exp-grid"><div class="t-detail" @keydown.ctrl.s.prevent="saveDetail(t)">
            <div class="t-d-row">
              <select v-model="drafts[t.id].cat" class="t-sel" title="分类">
                <option v-for="(c, k) in CATS" :key="k" :value="k">{{ c.label }}</option>
              </select>
              <select v-model="drafts[t.id].urgency" class="t-sel" title="紧急度">
                <option v-for="[v, l] in URGENCY" :key="v" :value="v">{{ l }}</option>
              </select>
              <input v-model="drafts[t.id].due" type="date" class="t-sel" title="截止日期（清空=取消）" />
              <div class="ring-pick" title="圆圈颜色（自动=紧急红/会议蓝）">
                <button v-for="c in RING_COLORS" :key="c" class="ring-dot"
                        :class="{ sel: drafts[t.id].color === c }"
                        :style="c ? { background: c } : {}" @click="drafts[t.id].color = c">
                  <span v-if="!c" class="ring-auto">A</span>
                </button>
              </div>
              <span style="flex:1"></span>
              <button class="w-btn-ghost" :disabled="!!pickingFor" @click="pickResult(t)">
                {{ pickingFor === t.id ? "正在等待选择…" : (t.link ? "📂 更换结果文件" : "📂 选择结果文件") }}</button>
              <button class="w-btn-ghost" title="从文献库内部选择" @click="pickerFor = t.id">库内选择</button>
              <template v-if="t.link">
                <button class="w-chip link" :title="'打开结果：' + t.link" @click="openTask(t.id)">📎 打开结果</button>
                <button class="w-btn-ghost" title="清除链接" @click="patchTask(t, { link: '' })">✕ 链接</button>
              </template>
            </div>
            <textarea v-if="drafts[t.id].cat === 'meeting'" v-model="drafts[t.id].minutes" class="t-input area minutes"
                      :class="{ ping: minutesPing === t.id }" rows="4"
                      placeholder="📝 会议纪要——决定了什么、待办谁来做、下次什么时候（点击保存修改）"
                      @focus="minutesPing = ''"></textarea>
            <textarea v-model="drafts[t.id].note" class="t-input area" rows="3"
                      placeholder="备注——编辑后点击“保存修改”，不再自动保存"></textarea>
            <div class="t-d-foot">
              <span class="muted small">创建于 {{ t.created }} · {{ savedFor === t.id ? "修改已保存" : (detailDirty(t) ? "有未保存修改 · Ctrl+S 保存" : "详情手动保存，收起不清空草稿") }}</span>
              <div class="t-d-actions">
                <button v-if="detailDirty(t)" class="w-btn-ghost" @click="resetDetail(t)">撤销修改</button>
                <button class="w-btn save" :disabled="saving || !detailDirty(t)" @click="saveDetail(t)">
                  {{ saving ? "保存中…" : "💾 保存修改" }}</button>
                <button class="w-btn-ghost danger" @click="remove(t)">🗑 删除</button>
              </div>
            </div>
          </div></div>
        </Transition>
      </div>

      <!-- 已完成：划线置底常显（不消失），可整体隐藏 -->
      <div v-for="t in shownDone" :key="t.id" class="t-item done">
        <div class="t-row">
          <button class="t-check" :style="ringStyle(t)" title="恢复为未完成" @click="toggle(t)">
            <svg viewBox="0 0 16 16" width="11" height="11" aria-hidden="true">
              <path d="M2.5 8.5 6 12 13.5 4" fill="none" stroke="#fff" stroke-width="2.4"
                    stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </button>
          <div class="t-main">
            <div class="t-text">{{ t.text }}</div>
            <div class="t-metas">
              <span class="w-chip soft"><i class="cat-dot" :style="{ background: (CATS[t.cat] || {}).color }"></i>{{ (CATS[t.cat] || {}).label || t.cat }}</span>
              <span v-if="t.done_at" class="muted small">{{ t.done_at.slice(0, 10) }} 完成</span>
              <span v-if="(t.minutes || '').trim()" class="w-chip min" title="已写会议纪要">📝 纪要</span>
              <button v-if="t.link" class="w-chip link" :title="t.link" @click.stop="openTask(t.id)">📎 {{ t.link.split('/').pop() }}</button>
            </div>
          </div>
          <div class="t-ops">
            <button class="w-icon" title="删除" @click="remove(t)">🗑</button>
            <button class="t-caret" :title="expanded === t.id ? '收起' : '展开详情'" @click="toggleExpand(t)">
              {{ expanded === t.id ? "收起" : "编辑" }}</button>
          </div>
        </div>
        <Transition name="exp">
          <div v-if="expanded === t.id" class="exp-grid"><div class="t-detail" @keydown.ctrl.s.prevent="saveDetail(t)">
            <template v-if="t.cat === 'meeting'">
              <!-- 已有纪要：只读视图 + 编辑切换；空：直接编辑（会后补写场景） -->
              <div v-if="(t.minutes || '').trim() && editMinutesDone !== t.id" class="t-min-view">
                <div class="d-min-title">📝 会议纪要
                  <button class="min-edit" @click="editMinutesDone = t.id">✏️ 编辑</button></div>
                <div class="d-min-body">{{ t.minutes }}</div>
              </div>
              <textarea v-else v-model="drafts[t.id].minutes" class="t-input area minutes"
                        :class="{ ping: minutesPing === t.id }" rows="4"
                        placeholder="📝 会开完了，写几句纪要吧——决定了什么、待办谁来做（点击保存修改）"
                        @focus="minutesPing = ''"></textarea>
            </template>
            <div class="t-d-row">
              <button class="w-btn-ghost" :disabled="!!pickingFor" @click="pickResult(t)">
                {{ pickingFor === t.id ? "正在等待选择…" : (t.link ? "📂 更换结果文件" : "📂 选择结果文件") }}</button>
              <button class="w-btn-ghost" title="从文献库内部选择" @click="pickerFor = t.id">库内选择</button>
              <template v-if="t.link">
                <button class="w-chip link" :title="'打开结果：' + t.link" @click="openTask(t.id)">📎 打开结果</button>
                <button class="w-btn-ghost" title="清除链接" @click="patchTask(t, { link: '' })">✕ 链接</button>
              </template>
            </div>
            <textarea v-model="drafts[t.id].note" class="t-input area" rows="3"
                      placeholder="备注——编辑后点击“保存修改”，不再自动保存"></textarea>
            <div class="t-d-foot">
              <span class="muted small">完成于 {{ t.done_at }} · {{ savedFor === t.id ? "修改已保存" : (detailDirty(t) ? "有未保存修改" : "手动保存") }}</span>
              <div class="t-d-actions">
                <button v-if="detailDirty(t)" class="w-btn-ghost" @click="resetDetail(t)">撤销修改</button>
                <button class="w-btn save" :disabled="saving || !detailDirty(t)" @click="saveDetail(t)">💾 保存修改</button>
                <button class="w-btn-ghost" @click="expanded = ''; editMinutesDone = ''">收起</button>
              </div>
            </div>
          </div></div>
        </Transition>
      </div>
    </div>
    <div v-else class="t-empty">这里很干净 🍵<br /><span class="muted small">在上方写一条想做的事吧</span></div>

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
  --w-meet: #3b7dd8; --w-meet-soft: #e7effa;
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
  --w-meet: #5b96e8; --w-meet-soft: #1d2c46;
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
.d-minutes { margin-top: 6px; background: var(--w-meet-soft); border: 1px solid transparent;
  border-radius: 10px; padding: 8px 12px; }
.d-min-title { font-size: 12px; color: var(--w-meet); font-weight: 600; margin-bottom: 4px; }
.d-min-body { font-size: 13px; line-height: 1.6; color: var(--w-text); white-space: pre-wrap; word-break: break-word; }
.t-tabs { display: flex; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; align-items: center; }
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
.t-input.area.minutes { background: var(--w-meet-soft); border-color: transparent; }
.t-input.area.minutes:focus { border-color: var(--w-meet); }
.t-input.area.minutes.ping { border-color: var(--w-meet); box-shadow: 0 0 0 3px var(--w-meet-soft); }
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
.w-btn-ghost.danger:hover { color: var(--w-hot); border-color: var(--w-hot); }

.t-list { display: flex; flex-direction: column; gap: 8px; }
.t-item {
  position: relative;
  background: var(--w-card); border: 1px solid var(--w-border); border-radius: 14px;
  padding: 10px 14px; box-shadow: var(--w-shadow);
  transition: border-color .15s, background .25s, opacity .25s;
  display: flex; flex-direction: column; gap: 8px;
}
.t-item:hover { border-color: var(--w-border-2); }

/* 已完成：整条浅灰 + 划线，置底常显（不消失） */
.t-item.done { background: var(--w-card-2); opacity: .72; }
.t-item.done .t-text { color: var(--w-text-3); text-decoration: line-through; text-decoration-thickness: 1.5px; }
.t-item.done .t-metas { opacity: .8; }

.t-row { display: flex; gap: 12px; align-items: flex-start; }
.t-main { flex: 1; min-width: 0; cursor: pointer; }
.t-caret { flex-shrink: 0; min-width: 48px; min-height: 38px; padding: 7px 10px;
  border: 1px solid var(--w-border-2); border-radius: 9px; background: var(--w-card-2);
  color: var(--w-text-2); font-size: 13px; font-weight: 600; cursor: pointer; }
.t-caret:hover { color: var(--w-accent-2); border-color: var(--w-accent); background: var(--w-accent-soft); }

/* 展开动画：grid-template-rows 0fr→1fr（高度真丝滑，无 max-height 上限坑） */
.exp-grid { display: grid; grid-template-rows: 1fr; }
.exp-grid > .t-detail { overflow: hidden; min-height: 0; }
.exp-enter-active, .exp-leave-active { transition: grid-template-rows .26s cubic-bezier(.4, 0, .2, 1), opacity .26s ease; }
.exp-enter-from, .exp-leave-to { grid-template-rows: 0fr; opacity: 0; }

.t-detail { border-top: 1px dashed var(--w-border-2); padding-top: 10px; display: flex; flex-direction: column; gap: 8px; }
.t-d-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.t-d-foot { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.t-d-actions { display: flex; align-items: center; justify-content: flex-end; gap: 7px; flex-wrap: wrap; }
.w-btn.save { padding: 7px 15px; font-size: 13px; }
.w-btn:disabled, .w-btn-ghost:disabled { opacity: .45; cursor: default; }
.t-min-view { background: var(--w-meet-soft); border-radius: 10px; padding: 8px 12px; }
.min-edit { float: right; background: transparent; border: none; color: var(--w-meet);
  font-size: 12px; cursor: pointer; padding: 0 4px; opacity: .8; }
.min-edit:hover { opacity: 1; text-decoration: underline; }
.t-input.inline { padding: 4px 10px; font-size: 15px; max-width: 100%; }
.cat-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 4px; vertical-align: baseline; }
.w-tab .cat-dot { margin-right: 3px; }
.due-tab:not(.on) { color: var(--w-hot); }
.done-tab:not(.on) { color: var(--w-ok); }

/* 圆形打勾圈：未完成=色边+15% 透明内填；完成=实心+白勾（svg） */
.t-check {
  width: 21px; height: 21px; border-radius: 50%; flex-shrink: 0; margin-top: 2px;
  border: 2px solid var(--w-border-2); background: transparent; cursor: pointer;
  padding: 0; display: flex; align-items: center; justify-content: center;
  transition: background .15s, border-color .15s, transform .1s;
}
.t-check:hover { border-color: var(--w-accent); transform: scale(1.08); }
.t-check:active { transform: scale(.95); }
.t-check svg { display: block; }

/* 圆圈颜色选择（展开卡内） */
.ring-pick { display: flex; gap: 5px; align-items: center; padding: 3px 6px;
  background: var(--w-card-2); border-radius: 999px; }
.ring-dot { width: 15px; height: 15px; border-radius: 50%; border: 1.5px solid var(--w-border-2);
  background: transparent; cursor: pointer; padding: 0; position: relative;
  display: flex; align-items: center; justify-content: center; }
.ring-dot:hover { transform: scale(1.15); }
.ring-dot.sel { box-shadow: 0 0 0 2px var(--w-card), 0 0 0 4px var(--w-accent); }
.ring-auto { font-size: 9px; color: var(--w-text-3); font-weight: 700; line-height: 1; }

.t-text { font-size: 15px; line-height: 1.55; color: var(--w-text); white-space: pre-wrap; word-break: break-word; }
.t-text:hover { color: var(--w-accent-2); }
.t-metas { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 7px; align-items: center; }

.w-chip {
  font-size: 12px; border-radius: 999px; padding: 2px 10px; white-space: nowrap;
  background: var(--w-card-2); color: var(--w-text-2); border: 1px solid var(--w-border);
}
.w-chip.soft { background: transparent; }
.w-chip.warm { background: var(--w-accent-soft); color: var(--w-accent-2); border-color: transparent; }
.w-chip.hot { background: var(--w-hot-soft); color: var(--w-hot); border-color: transparent; font-weight: 600; }
/* 截止日期 chip（条目元信息首位，突出显示）：逾期=红底白字 > 今天=橙底白字 > 未来=描边可读 */
.w-chip.due { font-weight: 700; }
.w-chip.over { background: var(--w-hot); color: #fff; border-color: transparent; }
.w-chip.today { background: var(--w-accent); color: #fff; border-color: transparent; }
.w-chip.future { background: var(--w-card-2); color: var(--w-text-2); border-color: var(--w-border-2); }
.w-chip.link { cursor: pointer; background: var(--w-ok-soft); color: var(--w-ok); border-color: transparent; }
.w-chip.link:hover { filter: brightness(.96); }
.w-chip.min { background: var(--w-meet-soft); color: var(--w-meet); border-color: transparent; }

.t-ops { display: flex; gap: 4px; flex-shrink: 0; }
.w-icon {
  background: transparent; border: none; color: var(--w-text-3); font-size: 15px;
  padding: 4px 6px; border-radius: 8px; cursor: pointer;
}
.w-icon:hover { color: var(--w-accent-2); background: var(--w-card-2); }
.w-icon:hover[title="删除"] { color: var(--w-hot); }

.t-empty {
  text-align: center; padding: 46px 0 30px; font-size: 16px; color: var(--w-text-2);
  background: var(--w-card); border: 1px dashed var(--w-border-2); border-radius: 14px;
}

.t-sys { margin-top: 22px; padding-top: 12px; border-top: 1px dashed var(--w-border-2); }
.t-sys-title { font-size: 12.5px; color: var(--w-text-3); margin-bottom: 6px; }
.t-sys-item { font-size: 13px; color: var(--w-text-2); display: flex; gap: 10px; justify-content: space-between; padding: 3px 0; }
</style>
