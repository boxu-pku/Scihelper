<script setup>
// TodoFloat.vue — 待办悬浮小窗（#/todofloat，launcher --float）：随记随看
// 2026-10-27：无边框自绘标题栏（拖动/置顶切换/收成悬浮球/关闭，pywebview js_api）
// 2026-11-01：圆形打勾（填色：紧急红/会议蓝/手动色）＋📅会议类＋📝纪要预览＋开机自启开关
import { computed, onMounted, reactive, ref } from "vue"
import { apiGet, apiPost } from "../api"
import { state, refreshTasks, nav } from "../store"

const CATS = { daily: "🌤 日常", research: "🔬 科研", meeting: "📅 会议" }
const URGENCY = [["0", "普通"], ["1", "急"], ["2", "紧急"]]
const todayStr = new Date().toISOString().slice(0, 10)
refreshTasks()

const hasApi = ref(typeof window !== "undefined" && !!window.pywebview?.api)
// 2026-11-01 修复：pywebview 的 JS 桥是页面加载后异步注入的（本地页快于注入），
// 一次性 computed 在挂载瞬间判 false 后永不更新——置顶/收球/关闭全隐身。
// 正解＝监听官方 pywebviewready 事件；个别宿主不派发则轮询兜底。
if (typeof window !== "undefined" && !hasApi.value) {
  window.addEventListener("pywebviewready", () => { hasApi.value = true }, { once: true })
  let n = 0
  const iv = setInterval(() => {
    if (window.pywebview?.api) { hasApi.value = true; clearInterval(iv) }
    else if (++n > 20) clearInterval(iv)
  }, 500)
}
const topped = ref(true)
async function japi(fn, ...args) {
  try { return await window.pywebview.api[fn](...args) } catch (e) { /* 非 float 宿主 */ }
}
async function shrinkToBall() {
  await japi("shrink")
  nav("/todoball")          // 页面内切换球视图（窗口已缩至 78×78）
}
async function minimizeWin() { await japi("minimize") }   // 最小化到任务栏
async function toggleTop() {
  topped.value = !topped.value
  await japi("set_top", topped.value)
}
async function closeApp() { await japi("close_app") }

// 开机自启（HKCU Run，与主页面同一开关）
const autoStart = ref(false)
const autoStartKnown = ref(false)
onMounted(async () => {
  try { autoStart.value = !!(await apiGet("/api/float/autostart")).enabled } catch { /* 保持关 */ }
  autoStartKnown.value = true
})
async function toggleAutoStart() {
  try { const d = await apiPost("/api/float/autostart", { on: !autoStart.value }); autoStart.value = !!d.enabled }
  catch (e) { /* 悬浮窗静默 */ }
}

function ringColor(t) {
  if (t.color) return t.color
  if ((t.urgency || 0) >= 2) return "#c74e2c"
  if (t.cat === "meeting") return "#3b7dd8"
  return ""
}
function ringStyle(t) {
  const c = ringColor(t)
  if (!c) return {}
  return t.done ? { background: c, borderColor: c } : { borderColor: c, background: c + "26" }
}

const tab = ref("all")
const tasks = computed(() => (state.tasks || []).filter(t => !t.done))
const shown = computed(() => {
  const l = tab.value === "all" ? tasks.value : tasks.value.filter(t => t.cat === tab.value)
  return [...l].sort((a, b) => (b.urgency || 0) - (a.urgency || 0)
    || (a.due || "9999").localeCompare(b.due || "9999"))
})
function cnt(c) { return tasks.value.filter(t => t.cat === c).length }

// 截止 chip（条目首位，突出）：逾期红底白字 / 今天橙底白字 / 未来描边
function dueChip(t) {
  if (!t.due) return null
  if (t.due < todayStr) return { cls: "over", text: "逾期 " + t.due.slice(5) }
  if (t.due === todayStr) return { cls: "today", text: "今天到期" }
  return { cls: "future", text: t.due.slice(5).replace("-", "月") + "日" }
}

const nw = reactive({ text: "", cat: "daily", urgency: "0" })
async function add() {
  if (!nw.text.trim()) return
  await post({ action: "add", text: nw.text, cat: nw.cat, urgency: nw.urgency })
  nw.text = ""
}
async function post(body) {
  const d = await apiPost("/api/tasks", body)
  state.tasks = d.tasks
  state.dueAlert = (d.due_today || 0) + (d.overdue || 0)
}
async function toggle(t) { await post({ action: "toggle", id: t.id }) }
async function openTask(id) {
  try { await apiPost("/api/tasks", { action: "open", id }) }
  catch (e) { /* 悬浮窗静默 */ }
}
// 会议纪要：点击 📝 展开/收起预览（只读——细编辑去主界面）
const peek = ref("")
function togglePeek(id) { peek.value = peek.value === id ? "" : id }
const peekText = computed(() => (state.tasks || []).find(t => t.id === peek.value)?.minutes || "")
</script>

<template>
  <div class="float-wrap">
    <div class="f-titlebar pywebview-drag-region">
      <b>📌 我的待办</b>
      <span class="f-tb-btns" @mousedown.stop>
        <button v-if="autoStartKnown" class="f-tb" :title="autoStart ? '开机自启：开（点击关闭）' : '开机自启：关（点击开启）'"
                @click="toggleAutoStart">🚀</button>
        <button v-if="hasApi" class="f-tb" title="最小化到任务栏" @click="minimizeWin">—</button>
        <button v-if="hasApi" class="f-tb" title="收成悬浮球" @click="shrinkToBall">⚪</button>
        <button v-if="hasApi" class="f-tb" :title="topped ? '取消置顶' : '窗口置顶'" @click="toggleTop">{{ topped ? "📌" : "📌̸" }}</button>
        <button v-if="hasApi" class="f-tb f-tb-x" title="关闭悬浮窗" @click="closeApp">✕</button>
      </span>
    </div>
    <div class="f-head">
      <span v-if="state.dueAlert" class="f-chip hot">⏰ {{ state.dueAlert }}</span>
      <span class="f-chip">{{ tasks.length }} 项</span>
      <span v-if="autoStartKnown && autoStart" class="f-chip meet">🚀 开机自启</span>
    </div>
    <div class="f-tabs">
      <button v-for="(label, k) in CATS" :key="k" class="f-tab" :class="{ on: tab === k }" @click="tab = k">{{ label }} {{ cnt(k) }}</button>
      <button class="f-tab" :class="{ on: tab === 'all' }" @click="tab = 'all'">全部</button>
    </div>
    <div class="f-add">
      <input v-model="nw.text" placeholder="记一条…（Enter）" @keydown.enter.prevent="add" />
      <select v-model="nw.cat"><option v-for="(l, k) in CATS" :key="k" :value="k">{{ l }}</option></select>
      <select v-model="nw.urgency"><option v-for="[v, l] in URGENCY" :key="v" :value="v">{{ l }}</option></select>
    </div>
    <div class="f-list">
      <div v-for="t in shown" :key="t.id" class="f-item">
        <button class="f-check" :style="ringStyle(t)" @click="toggle(t)" title="完成">
          <svg v-if="t.done" viewBox="0 0 16 16" width="9" height="9" aria-hidden="true">
            <path d="M2.5 8.5 6 12 13.5 4" fill="none" stroke="#fff" stroke-width="2.4"
                  stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
        </button>
        <div class="f-body">
          <div class="f-text">{{ t.text }}</div>
          <div class="f-metas">
            <span v-if="dueChip(t)" class="f-chip due" :class="dueChip(t).cls">🕒 {{ dueChip(t).text }}</span>
            <span v-if="t.urgency > 0" class="f-chip" :class="t.urgency >= 2 ? 'hot' : 'warm'">{{ t.urgency >= 2 ? "🔥" : "⚡" }}</span>
            <button v-if="t.link" class="f-chip lnk" :title="t.link" @click="openTask(t.id)">📎</button>
            <button v-if="(t.minutes || '').trim()" class="f-chip meet" title="会议纪要" @click="togglePeek(t.id)">📝</button>
            <span class="f-chip dim">{{ CATS[t.cat] || "" }}</span>
          </div>
          <div v-if="peek === t.id && peekText" class="f-minutes">{{ peekText }}</div>
        </div>
      </div>
      <div v-if="!shown.length" class="f-empty">今天没有要做的 🍵</div>
    </div>
  </div>
</template>

<style scoped>
.float-wrap {
  --w-card: #fffdf8; --w-card-2: #fdf8ee; --w-border: #eee0c8; --w-border-2: #e0ceac;
  --w-text: #5b4c3d; --w-text-2: #97846f; --w-text-3: #b3a28c;
  --w-accent: #d98a4f; --w-accent-2: #c9722f; --w-accent-soft: #f9e9d8;
  --w-hot: #c74e2c; --w-hot-soft: #f9e2d8; --w-ok: #7d9b6b;
  --w-meet: #3b7dd8; --w-meet-soft: #e7effa;
  height: 100%; display: flex; flex-direction: column; padding: 12px;
  background: #faf5ec; color: var(--w-text); overflow: hidden;
}
[data-theme="dark"] .float-wrap {
  --w-card: #2b2318; --w-card-2: #241d13; --w-border: #453824; --w-border-2: #5a4a30;
  --w-text: #e9dcc9; --w-text-2: #bda88d; --w-text-3: #94805f;
  --w-accent: #e09a5f; --w-accent-2: #ebad74; --w-accent-soft: #45311c;
  --w-hot: #e5734c; --w-hot-soft: #482417;
  --w-meet: #5b96e8; --w-meet-soft: #1d2c46;
  background: #221b13;
}
.f-titlebar { display: flex; align-items: center; justify-content: space-between;
  padding: 6px 8px 6px 12px; margin: -4px -4px 6px;
  background: linear-gradient(135deg, #ef9d5e, #e2894d); border-radius: 12px 12px 0 0;
  color: #fff; font-size: 13.5px; user-select: none; }
[data-theme="dark"] .f-titlebar { background: linear-gradient(135deg, #6b4a26, #55391c); }
.f-tb-btns { display: flex; gap: 2px; }
.f-tb { background: transparent; border: none; color: #fff; opacity: .85;
  font-size: 13px; padding: 2px 7px; border-radius: 6px; cursor: pointer; }
.f-tb:hover { background: rgba(255,255,255,.18); opacity: 1; }
.f-tb-x:hover { background: #c74e2c; }
.f-head { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; font-size: 13px; }
.f-tabs { display: flex; gap: 6px; margin-bottom: 8px; flex-wrap: wrap; }
.f-tab { border: 1px solid var(--w-border); background: var(--w-card); color: var(--w-text-2);
  border-radius: 999px; padding: 3px 12px; font-size: 12.5px; cursor: pointer; }
.f-tab.on { background: var(--w-accent-soft); color: var(--w-accent-2); border-color: var(--w-accent); font-weight: 600; }
.f-add { display: flex; gap: 6px; margin-bottom: 10px; }
.f-add input { flex: 1; min-width: 0; background: var(--w-card); color: var(--w-text);
  border: 1px solid var(--w-border); border-radius: 9px; padding: 7px 10px; font-size: 13.5px; }
.f-add input:focus { border-color: var(--w-accent); outline: none; }
.f-add select { background: var(--w-card); color: var(--w-text); border: 1px solid var(--w-border); border-radius: 9px; font-size: 12.5px; }
.f-list { flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 6px; }
.f-item { position: relative; display: flex; gap: 9px; align-items: flex-start; background: var(--w-card);
  border: 1px solid var(--w-border); border-radius: 11px; padding: 9px 11px; }
.f-check { width: 17px; height: 17px; border-radius: 50%; margin-top: 2px; flex-shrink: 0;
  border: 2px solid var(--w-border-2); background: transparent; cursor: pointer;
  padding: 0; display: flex; align-items: center; justify-content: center; }
.f-check:hover { border-color: var(--w-accent); }
.f-check svg { display: block; }
.f-body { flex: 1; min-width: 0; }
.f-text { font-size: 13.5px; line-height: 1.5; word-break: break-word; }
.f-metas { display: flex; gap: 5px; margin-top: 4px; flex-wrap: wrap; }
.f-chip { font-size: 11px; border-radius: 999px; padding: 1px 8px; background: var(--w-card-2); color: var(--w-text-2); }
.f-chip.warm { background: var(--w-accent-soft); color: var(--w-accent-2); }
.f-chip.hot { background: var(--w-hot-soft); color: var(--w-hot); font-weight: 600; }
.f-chip.dim { color: var(--w-text-3); }
.f-chip.lnk { cursor: pointer; }
/* 截止 chip 首位突出：逾期红底白字 / 今天橙底白字 / 未来描边 */
.f-chip.due { font-weight: 700; }
.f-chip.over { background: var(--w-hot); color: #fff; }
.f-chip.today { background: var(--w-accent); color: #fff; }
.f-chip.future { border: 1px solid var(--w-border-2); color: var(--w-text-2); }
.f-chip.meet { background: var(--w-meet-soft); color: var(--w-meet); cursor: pointer; }
.f-minutes { margin-top: 6px; background: var(--w-meet-soft); border-radius: 8px; padding: 7px 10px;
  font-size: 12.5px; line-height: 1.6; white-space: pre-wrap; word-break: break-word;
  max-height: 180px; overflow-y: auto; }
.f-empty { text-align: center; color: var(--w-text-3); padding: 30px 0; font-size: 14px; }
</style>
