<script setup>
// Docs.vue — 学习资料与其他文档（/api/study）
import { ref, onMounted } from "vue"
import { apiGet } from "../api"
import { readerHref } from "../openPaper"

const groups = ref([])
const openDoc = ref(null)   // { path, text }

onMounted(async () => {
  const d = await apiGet("/api/study")
  groups.value = d.groups || []
})
async function view(path) {
  const d = await apiGet("/api/md?path=" + encodeURIComponent(path))
  if (d.error) { openDoc.value = { path, text: "（无法读取：" + d.error + "）" }; return }
  openDoc.value = d
}
function close() { openDoc.value = null }
function isMd(p) { return /\.md$/i.test(p) }
</script>

<template>
  <div>
    <h1 class="page-title">学习资料 · 其他文档</h1>
    <p class="muted small">这里汇集库中的年报、论文副本、调研和书籍。点击 PDF 可在科研通内阅读。</p>

    <div v-for="g in groups" :key="g.name" class="card group">
      <div class="g-title">{{ g.name }} <span class="chip">{{ g.files.length }}</span></div>
      <div class="g-files">
        <template v-for="f in g.files" :key="f.path">
          <a v-if="isMd(f.path)" class="f-item md" :title="f.path" @click.prevent="view(f.path)">{{ f.file }}</a>
          <a v-else-if="/\.pdf$/i.test(f.path)" class="f-item" :href="readerHref(f.path)" :title="f.path">{{ f.file }}</a>
          <a v-else class="f-item" :href="'/file/' + encodeURIComponent(f.path)" target="_blank" :title="f.path">{{ f.file }}</a>
        </template>
      </div>
    </div>
    <div v-if="!groups.length" class="empty-box">（无）</div>

    <div v-if="openDoc" class="doc-viewer card">
      <div class="dv-bar">
        <b>{{ openDoc.path }}</b>
        <button class="ghost small" @click="close">✕ 关闭</button>
      </div>
      <pre class="dv-text">{{ openDoc.text.slice(0, 60000) }}</pre>
    </div>
  </div>
</template>

<style scoped>
.page-title { font-size: 21px; margin-bottom: 6px; }
.group { padding: 12px 16px; margin-bottom: 12px; }
.g-title { font-size: 14px; font-weight: 600; margin-bottom: 8px; display: flex; gap: 8px; align-items: center; }
.g-files { display: flex; flex-wrap: wrap; gap: 6px; }
.f-item { font-size: 12.5px; padding: 3px 10px; border: 1px solid var(--border); border-radius: 999px;
  color: var(--text-2); cursor: pointer; max-width: 300px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.f-item:hover { border-color: var(--primary); color: var(--primary); text-decoration: none; }
.f-item.md { background: var(--primary-soft); border-color: transparent; color: var(--primary); }
.doc-viewer { position: fixed; left: 50%; top: 6vh; transform: translateX(-50%);
  width: min(860px, 92vw); max-height: 84vh; z-index: 50; box-shadow: var(--shadow-2); }
.dv-bar { display: flex; justify-content: space-between; align-items: center; padding: 10px 14px; border-bottom: 1px solid var(--border); }
.dv-text { padding: 14px 18px; overflow: auto; max-height: 74vh; font-size: 12.5px; line-height: 1.7;
  white-space: pre-wrap; font-family: var(--font-ui); }
</style>
