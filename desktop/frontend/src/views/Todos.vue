<script setup>
import { computed, ref } from "vue"
import { apiPost } from "../api"
import { state, refreshData } from "../store"

const newText = ref("")
const newKind = ref("note")
const KINDS = [["note", "速记"], ["search", "检索需求"], ["issue", "问题反馈"], ["question", "提问"]]

const notes = computed(() => state.data?.quick_notes || [])
const searchNotes = computed(() => notes.value.filter(q => q.kind === "search" && !q.archived))
const issues = computed(() => notes.value.filter(q => q.kind === "issue"))
const questions = computed(() => notes.value.filter(q => q.kind === "question"))
const plainNotes = computed(() => notes.value.filter(q => !["search", "issue", "question"].includes(q.kind)))
const wishlist = computed(() => state.data?.wishlist || [])
const wishText = ref("")

async function add() {
  const t = newText.value.trim()
  if (!t) return
  await apiPost("/api/quicknote", { text: t, kind: newKind.value })
  newText.value = ""
  await refreshData()
}
async function remove(ts) { await apiPost("/api/quicknote", { remove: ts }); await refreshData() }
async function resolve(q) {
  const resolution = prompt("解决方案说明（归档前必须有回复）", q.resolution || "") || ""
  if (!resolution.trim()) return
  await apiPost("/api/quicknote", { resolve: q.ts, resolution })
  await refreshData()
}
async function answer(q) {
  const text = prompt("基于文献库的回答", q.answer || "") || ""
  if (!text.trim()) return
  await apiPost("/api/quicknote", { answer: q.ts, text })
  await refreshData()
}
async function followUp(q) {
  const text = prompt("追问内容") || ""
  if (!text.trim()) return
  await apiPost("/api/quicknote", { followup: q.ts, text })
  await refreshData()
}
async function addWish() {
  const t = wishText.value.trim()
  if (!t) return
  await apiPost("/api/wishlist", { text: t })
  wishText.value = ""
  await refreshData()
}
async function removeWish(ts) { await apiPost("/api/wishlist", { remove: ts }); await refreshData() }
</script>

<template>
  <div>
    <h1 class="page-title">待办 · 速记 · 问题</h1>

    <div class="add-row card">
      <select v-model="newKind">
        <option v-for="[v, l] in KINDS" :key="v" :value="v">{{ l }}</option>
      </select>
      <input v-model="newText" style="flex:1" placeholder="记一条（Ctrl+Enter 提交）…"
             @keydown.ctrl.enter="add" @keydown.meta.enter="add" />
      <button class="primary small" @click="add">记一条</button>
    </div>

    <div class="cols">
      <div class="col">
        <div class="sec-title">检索需求（驱动每日文献检索）{{ searchNotes.length }}</div>
        <div v-for="q in searchNotes" :key="q.ts" class="card item">
          <div class="item-text">{{ q.text }}</div>
          <div class="muted small">{{ q.ts }}</div>
          <button class="ghost small" @click="remove(q.ts)">删除</button>
        </div>
        <div v-if="!searchNotes.length" class="muted small pad">（空）</div>

        <div class="sec-title">想读清单 {{ wishlist.length }}</div>
        <div class="card item add-wish">
          <input v-model="wishText" placeholder="想读的文献/主题…" @keydown.enter="addWish" />
          <button class="small" @click="addWish">加入</button>
        </div>
        <div v-for="w in wishlist" :key="w.ts" class="card item">
          <div class="item-text">{{ w.text }}</div>
          <button class="ghost small" @click="removeWish(w.ts)">删除</button>
        </div>
      </div>

      <div class="col">
        <div class="sec-title">问题反馈 {{ issues.filter(q => q.status !== 'resolved').length }}</div>
        <div v-for="q in issues" :key="q.ts" class="card item" :class="{ resolved: q.status === 'resolved' }">
          <div class="item-text">{{ q.text }}</div>
          <div v-if="q.resolution" class="resolution">✔ {{ q.resolution }}</div>
          <div class="muted small">{{ q.ts }}{{ q.status === "resolved" ? " · 已解决" : "" }}</div>
          <button v-if="q.status !== 'resolved'" class="small" @click="resolve(q)">标记解决</button>
          <button class="ghost small" @click="remove(q.ts)">删除</button>
        </div>

        <div class="sec-title">提问（AI 基于文献库作答）{{ questions.length }}</div>
        <div v-for="q in questions" :key="q.ts" class="card item">
          <div class="item-text">{{ q.text }}</div>
          <div v-if="q.answer" class="answer">💡 {{ q.answer }}</div>
          <div v-for="fu in (q.follow_ups || [])" :key="fu.ts" class="answer sub">
            ↳ {{ fu.text }}<template v-if="fu.answer"><br />💡 {{ fu.answer }}</template>
          </div>
          <div class="muted small">{{ q.ts }}</div>
          <button class="small" @click="answer(q)">{{ q.answer ? "改答" : "作答" }}</button>
          <button class="small" @click="followUp(q)">追问</button>
          <button class="ghost small" @click="remove(q.ts)">删除</button>
        </div>

        <div class="sec-title">普通速记 {{ plainNotes.length }}</div>
        <div v-for="q in plainNotes" :key="q.ts" class="card item">
          <div class="item-text">{{ q.text }}</div>
          <div class="muted small">{{ q.ts }}</div>
          <button class="ghost small" @click="remove(q.ts)">删除</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.page-title { font-size: 21px; margin-bottom: 12px; }
.add-row { display: flex; gap: 8px; padding: 10px 12px; margin-bottom: 14px; align-items: center; }
.cols { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; align-items: start; }
.sec-title { font-size: 13px; font-weight: 600; color: var(--text-2); margin: 12px 0 8px; }
.item { padding: 10px 12px; margin-bottom: 8px; }
.item-text { font-size: 13px; white-space: pre-wrap; }
.item.resolved { opacity: .6; }
.resolution, .answer { font-size: 12.5px; background: var(--ok-soft); color: var(--ok); border-radius: 6px; padding: 4px 10px; margin: 6px 0; white-space: pre-wrap; }
.answer.sub { background: var(--bg-soft); color: var(--text-2); margin-left: 14px; }
.add-wish { display: flex; gap: 6px; }
.add-wish input { flex: 1; }
.pad { padding: 8px 2px; }
.item .muted { margin: 4px 0; }
</style>
