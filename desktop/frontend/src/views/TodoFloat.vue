<script setup>
// TodoFloat.vue — 待办悬浮小窗（#/todofloat，launcher --float）：随记随看
// 2026-10-27：无边框自绘标题栏（拖动/置顶切换/收成悬浮球/关闭，pywebview js_api）
import { computed, reactive, ref } from "vue"
import { apiPost } from "../api"
import { state, refreshTasks, nav } from "../store"

const CATS = { daily: "🌤 日常", research: "🔬 科研" }
const URGENCY = [["0", "普通"], ["1", "急"], ["2", "紧急"]]
const todayStr = new Date().toISOString().slice(0, 10)
refreshTasks()

const hasApi = computed(() => typeof window !== "undefined" && !!window.pywebview?.api)
const topped = ref(true)
async function japi(fn, ...args) {
  try { return await window.pywebview.api[fn](...args) } catch (e) { /* 非 float 宿主 */ }
}
async function shrinkToBall() {
  await japi("shrink")
  nav("/todoball")          // 页面内切换球视图（窗口已缩至 78×78）
}
async function toggleTop() {
  topped.value = !topped.value
  await japi("set_top", topped.value)
}
async function closeApp() { await japi("close_app") }

const tab = ref("all")
const tasks = computed(() => (state.tasks || []).filter(t => !t.done))
const shown = computed(() => {
  const l = tab.value === "all" ? tasks.value : tasks.value.filter(t => t.cat === tab.value)
  return [...l].sort((a, b) => (b.urgency || 0) - (a.urgency || 0)
    || (a.due || "9999").localeCompare(b.due || "9999"))
})
function cnt(c) { return tasks.value.filter(t => t.cat === c).length }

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
</script>

<template>
  <div class="float-wrap">
    <div class="f-titlebar pywebview-drag-region">
      <b>📌 我的待办</b>
      <span class="f-tb-btns" @mousedown.stop>
        <button v-if="hasApi" class="f-tb" :title="topped ? '取消置顶' : '窗口置顶'" @click="toggleTop">{{ topped ? "📌" : "📌̸" }}</button>
        <button v-if="hasApi" class="f-tb" title="收成悬浮球" @click="shrinkToBall">⚪</button>
        <button v-if="hasApi" class="f-tb f-tb-x" title="关闭悬浮窗" @click="closeApp">✕</button>
      </span>
    </div>
    <div class="f-head">
      <span v-if="state.dueAlert" class="f-chip hot">⏰ {{ state.dueAlert }}</span>
      <span class="f-chip">{{ tasks.length }} 项</span>
    </div>
    <div class="f-tabs">
      <button v-for="(label, k) in CATS" :key="k" class="f-tab" :class="{ on: tab === k }" @click="tab = k">{{ label }} {{ cnt(k) }}</button>
      <button class="f-tab" :class="{ on: tab === 'all' }" @click="tab = 'all'">全部</button>
    </div>
    <div class="f-add">
      <input v-model="nw.text" placeholder="记一条…（Enter）" @keydown.enter="add" />
      <select v-model="nw.cat"><option v-for="(l, k) in CATS" :key="k" :value="k">{{ l }}</option></select>
      <select v-model="nw.urgency"><option v-for="[v, l] in URGENCY" :key="v" :value="v">{{ l }}</option></select>
    </div>
    <div class="f-list">
      <div v-for="t in shown" :key="t.id" class="f-item" :class="{ u1: t.urgency === 1, u2: t.urgency >= 2 }">
        <button class="f-check" @click="toggle(t)" title="完成"></button>
        <div class="f-body">
          <div class="f-text">{{ t.text }}</div>
          <div class="f-metas">
            <span v-if="t.urgency > 0" class="f-chip" :class="t.urgency >= 2 ? 'hot' : 'warm'">{{ t.urgency >= 2 ? "🔥" : "⚡" }}</span>
            <span v-if="t.due" class="f-chip" :class="{ hot: t.due <= todayStr }">🕒 {{ t.due.slice(5) }}</span>
            <button v-if="t.link" class="f-chip lnk" :title="t.link" @click="openTask(t.id)">📎</button>
            <span class="f-chip dim">{{ CATS[t.cat] || "" }}</span>
          </div>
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
  height: 100%; display: flex; flex-direction: column; padding: 12px;
  background: #faf5ec; color: var(--w-text); overflow: hidden;
}
[data-theme="dark"] .float-wrap {
  --w-card: #2b2318; --w-card-2: #241d13; --w-border: #453824; --w-border-2: #5a4a30;
  --w-text: #e9dcc9; --w-text-2: #bda88d; --w-text-3: #94805f;
  --w-accent: #e09a5f; --w-accent-2: #ebad74; --w-accent-soft: #45311c;
  --w-hot: #e5734c; --w-hot-soft: #482417;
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
.f-tabs { display: flex; gap: 6px; margin-bottom: 8px; }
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
  border: 1px solid var(--w-border); border-radius: 11px; padding: 9px 11px 9px 15px; }
.f-item::before { content: ""; position: absolute; left: 5px; top: 9px; bottom: 9px; width: 3px;
  border-radius: 2px; }
.f-item.u1::before { background: var(--w-accent); }
.f-item.u2::before { background: var(--w-hot); }
.f-check { width: 17px; height: 17px; border-radius: 50%; margin-top: 2px; flex-shrink: 0;
  border: 2px solid var(--w-border-2); background: transparent; cursor: pointer; }
.f-check:hover { border-color: var(--w-accent); }
.f-body { flex: 1; min-width: 0; }
.f-text { font-size: 13.5px; line-height: 1.5; word-break: break-word; }
.f-metas { display: flex; gap: 5px; margin-top: 4px; flex-wrap: wrap; }
.f-chip { font-size: 11px; border-radius: 999px; padding: 1px 8px; background: var(--w-card-2); color: var(--w-text-2); }
.f-chip.warm { background: var(--w-accent-soft); color: var(--w-accent-2); }
.f-chip.hot { background: var(--w-hot-soft); color: var(--w-hot); font-weight: 600; }
.f-chip.dim { color: var(--w-text-3); }
.f-chip.lnk { cursor: pointer; }
.f-empty { text-align: center; color: var(--w-text-3); padding: 30px 0; font-size: 14px; }
</style>
