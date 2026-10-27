<script setup>
// LinkPicker.vue — 结果链接选择器（2026-10-27 扩展：库内浏览 + 本机文件/文件夹）
// 本机模式：系统原生对话框（后端 PowerShell WinForms）或手输/粘贴绝对路径
import { ref, watch } from "vue"
import { apiGet } from "../api"

const props = defineProps({ show: Boolean })
const emit = defineEmits(["close", "pick"])

const mode = ref("lib")     // lib 库内 | file 本机文件 | dir 本机文件夹
const path = ref("")
const data = ref(null)
const loading = ref(false)
const picking = ref(false)  // 系统对话框打开中（等待用户选择）
const manual = ref("")

watch(() => props.show, v => {
  if (v) { mode.value = "lib"; manual.value = ""; load("") }
})
async function load(p) {
  loading.value = true
  try {
    data.value = await apiGet("/api/browse?path=" + encodeURIComponent(p))
    path.value = p
  } catch (e) {
    data.value = null
  } finally { loading.value = false }
}
function crumbs() {
  if (!path.value) return [{ name: "文献库", p: "" }]
  const parts = path.value.split("/")
  const out = [{ name: "文献库", p: "" }]
  let acc = ""
  for (const s of parts) {
    acc = acc ? acc + "/" + s : s
    out.push({ name: s, p: acc })
  }
  return out
}
function fmtSize(n) {
  if (n > 1048576) return (n / 1048576).toFixed(1) + " MB"
  if (n > 1024) return Math.round(n / 1024) + " KB"
  return n + " B"
}
async function pickLocal(kind) {
  picking.value = true
  try {
    const r = await apiGet("/api/pickfile?type=" + kind)
    if (r.path) manual.value = r.path
  } catch (e) { /* 对话框失败保留手输 */ }
  finally { picking.value = false }
}
function useManual() {
  const v = manual.value.trim().replace(/\\/g, "/")
  if (v) emit("pick", v)
}
</script>

<template>
  <div v-if="show" class="lp-mask" @click.self="emit('close')">
    <div class="lp card">
      <div class="lp-head">
        <b>选择结果链接</b>
        <button class="ghost small" @click="emit('close')">✕</button>
      </div>
      <div class="lp-modes">
        <button class="lp-mode" :class="{ on: mode === 'lib' }" @click="mode = 'lib'">📁 库内浏览</button>
        <button class="lp-mode" :class="{ on: mode === 'file' }" @click="mode = 'file'">📄 本机文件</button>
        <button class="lp-mode" :class="{ on: mode === 'dir' }" @click="mode = 'dir'">🗂 本机文件夹</button>
      </div>

      <!-- 库内浏览（相对路径） -->
      <template v-if="mode === 'lib'">
        <div class="lp-crumbs">
          <a v-for="c in crumbs()" :key="c.p" @click="load(c.p)">{{ c.name }}</a>
          <span v-if="!path" class="muted small">（库根）</span>
        </div>
        <div class="lp-list">
          <div v-if="loading" class="muted small pad">读取中…</div>
          <template v-else>
            <div v-for="d in (data?.dirs || [])" :key="d.path" class="lp-item" @dblclick="emit('pick', d.path)" @click="load(d.path)">
              <span>📁 {{ d.name }}</span>
              <button class="small" title="链接到这个文件夹" @click.stop="emit('pick', d.path)">选此夹</button>
            </div>
            <div v-for="f in (data?.files || [])" :key="f.path" class="lp-item" @click="emit('pick', f.path)">
              <span>📄 {{ f.name }}</span>
              <span class="muted small">{{ fmtSize(f.size) }}</span>
            </div>
            <div v-if="!(data?.dirs || []).length && !(data?.files || []).length" class="muted small pad">空文件夹</div>
          </template>
        </div>
        <div class="lp-foot">
          <button v-if="path" class="small" @click="emit('pick', path)">📁 链接到当前文件夹</button>
          <span class="muted small">双击文件夹也可直接选定</span>
        </div>
      </template>

      <!-- 本机文件/文件夹（绝对路径） -->
      <template v-else>
        <p class="muted small" style="margin: 4px 0 10px">
          {{ mode === "file" ? "选择文献库之外的任意文件（系统对话框），或直接粘贴路径。" : "选择文献库之外的任意文件夹（系统对话框），或直接粘贴路径。" }}
        </p>
        <button class="primary small" :disabled="picking" @click="pickLocal(mode === 'file' ? 'file' : 'dir')">
          {{ picking ? "等待选择…（对话框已打开）" : "🖱 打开系统选择器" }}
        </button>
        <div class="lp-manual">
          <input v-model="manual" placeholder="或粘贴本机路径，如 D:/Projects/结果.docx" @keydown.enter="useManual" />
          <button class="small" @click="useManual">使用此路径</button>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.lp-mask { position: fixed; inset: 0; z-index: 150; background: rgba(0,0,0,.32);
  display: flex; align-items: center; justify-content: center; }
.lp { width: 560px; max-width: 92vw; max-height: 74vh; display: flex; flex-direction: column; padding: 14px 16px; }
.lp-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.lp-modes { display: flex; gap: 6px; margin-bottom: 10px; }
.lp-mode { border: 1px solid var(--border); background: var(--bg-card); color: var(--text-2);
  border-radius: 999px; padding: 4px 13px; font-size: 12.5px; cursor: pointer; }
.lp-mode:hover { border-color: var(--border-strong); }
.lp-mode.on { background: var(--primary-soft); color: var(--primary); border-color: var(--primary); font-weight: 600; }
.lp-crumbs { display: flex; flex-wrap: wrap; gap: 2px; font-size: 12.5px; margin-bottom: 8px; }
.lp-crumbs a { color: var(--primary); cursor: pointer; }
.lp-crumbs a:hover { text-decoration: underline; }
.lp-crumbs a + a::before { content: " › "; color: var(--text-3); text-decoration: none; }
.lp-list { flex: 1; min-height: 220px; overflow: auto; border: 1px solid var(--border); border-radius: var(--radius-s); padding: 4px; }
.lp-item { display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 6px 10px; border-radius: 6px; cursor: pointer; font-size: 13px; }
.lp-item:hover { background: var(--bg-hover); }
.lp-item span:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lp-foot { display: flex; align-items: center; justify-content: space-between; margin-top: 10px; }
.pad { padding: 10px; }
.lp-manual { display: flex; gap: 8px; margin-top: 12px; }
.lp-manual input { flex: 1; font-size: 13px; padding: 8px 12px; }
</style>
