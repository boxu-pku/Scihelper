<script setup>
// Feedback.vue — 问题反馈（2026-10-27 与待办页拆分：反馈软件 bug/体验问题，
// 维护会话修复后标记解决并附说明）
import { computed, ref } from "vue"
import { apiPost } from "../api"
import { state, refreshData } from "../store"

const newText = ref("")
const issues = computed(() => (state.data?.quick_notes || []).filter(q => q.kind === "issue"))
const openCnt = computed(() => issues.value.filter(q => q.status !== "resolved").length)

async function add() {
  const t = newText.value.trim()
  if (!t) return
  await apiPost("/api/quicknote", { text: t, kind: "issue" })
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
</script>

<template>
  <div>
    <div class="head-row">
      <h1 class="page-title">问题反馈</h1>
      <span class="chip amber">待处理 {{ openCnt }} / 共 {{ issues.length }}</span>
    </div>
    <p class="muted small" style="margin-bottom:12px">
      记录软件 bug 与体验问题；维护会话修复后会在此标注解决方案。日常待办请用左侧「待办」页。
    </p>

    <div class="add-row card">
      <input v-model="newText" style="flex:1" placeholder="发现什么问题？描述一下（Ctrl+Enter 提交）…"
             @keydown.ctrl.enter="add" @keydown.meta.enter="add" />
      <button class="primary small" @click="add">提交反馈</button>
    </div>

    <div v-for="q in issues" :key="q.ts" class="card item" :class="{ resolved: q.status === 'resolved' }">
      <div class="item-text">{{ q.text }}</div>
      <div v-if="q.resolution" class="resolution">✔ {{ q.resolution }}</div>
      <div class="muted small">{{ q.ts }}{{ q.status === "resolved" ? " · 已解决" : " · 待处理" }}</div>
      <button v-if="q.status !== 'resolved'" class="small" @click="resolve(q)">标记解决</button>
      <button class="ghost small" @click="remove(q.ts)">删除</button>
    </div>
    <div v-if="!issues.length" class="empty-box">没有反馈记录 ✓<br /><span class="muted small">软件用着顺手就是最好的状态</span></div>
  </div>
</template>

<style scoped>
.head-row { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; }
.page-title { font-size: 21px; }
.add-row { display: flex; gap: 8px; padding: 10px 12px; margin-bottom: 14px; align-items: center; }
.item { padding: 10px 12px; margin-bottom: 8px; }
.item-text { font-size: 13px; white-space: pre-wrap; }
.item.resolved { opacity: .6; }
.resolution { font-size: 12.5px; background: var(--ok-soft); color: var(--ok); border-radius: 6px; padding: 4px 10px; margin: 6px 0; white-space: pre-wrap; }
.item .muted { margin: 4px 0; }
</style>
