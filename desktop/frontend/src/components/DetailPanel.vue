<script setup>
import { computed } from "vue"
import { state, nav } from "../store"
import { apiGet } from "../api"
import { openPaper, readerHref, workbenchHref } from "../openPaper"

const paper = computed(() => {
  if (!state.selPath || !state.data) return null
  for (const t of state.data.topics) {
    const p = t.papers.find(x => x.path === state.selPath)
    if (p) return { ...p, topicName: t.name }
  }
  return null
})
const refRows = computed(() => {
  const r = paper.value?.ref || {}
  const rows = [
    ["类型", { "article-journal": "期刊论文", thesis: "学位论文", report: "报告", book: "著作", chapter: "章节", "paper-conference": "会议论文", manuscript: "预印本", dataset: "数据集", webpage: "网页", misc: "其它" }[r.type] || "—"],
    ["题名", r.title], ["作者", (r.authors || []).map(a => (a.given ? a.given + " " : "") + a.family).join("; ")],
    ["期刊", r.container || r["container-short"]], ["卷/期", [r.volume, r.issue].filter(Boolean).join("(") + (r.issue ? ")" : "") || ""],
    ["页码", r.pages], ["年份", r.year], ["日期", r.date],
    ["DOI", r.doi], ["citekey", r.citekey],
  ]
  return rows.filter(([_, v]) => v)
})
function close() { state.selPath = "" }
function openPdf() {
  openPaper(paper.value?.path)   // fetch 调用，不弹浏览器标签
}
function preview() {
  if (paper.value?.path) window.open("/file/" + encodeURIComponent(paper.value.path), "_blank")
}
// 详解（2026-11-25 issue：卡片/详情面板此前无入口，只能进工作台再点 tab）
function openDetail() {
  if (!paper.value?.detail) return
  nav(workbenchHref(paper.value) + "&tab=detail")
}
function openDetailFile() {
  if (!paper.value?.detail) return
  const dir = (paper.value.path || "").replace(/[^/]*$/, "")
  apiGet("/open?path=" + encodeURIComponent(dir + paper.value.detail))
    .then(d => { if (d.ok === false) alert("打开失败：" + (d.error || "")) })
    .catch(e => alert("打开失败：" + (e.message || e)))
}
</script>

<template>
  <aside class="detail card" v-if="paper">
    <div class="dp-head">
      <div class="dp-title" :title="paper.ref?.title || paper.file">
        {{ paper.ref?.title || paper.file }}
      </div>
      <button class="ghost small" @click="close">✕</button>
    </div>
    <div class="dp-topic muted">{{ paper.topicName }}</div>

    <div class="dp-ops">
      <button class="primary small" @click="nav(readerHref(paper.path))">精读 PDF</button>
      <button v-if="paper.detail" class="small d-on" title="打开配套详解（工作台渲染）" @click="openDetail">📖 详解</button>
      <button v-if="paper.detail" class="small" title="用系统默认程序打开 Markdown 源文件" @click="openDetailFile">📝 源文件</button>
      <button class="small" @click="nav(workbenchHref(paper) + '&tab=matrix')">阅读矩阵</button>
      <button class="small" @click="openPdf">WPS 打开</button>
      <button class="small" @click="preview">浏览器预览</button>
    </div>

    <div class="dp-sec">
      <div class="dp-sec-title">题录</div>
      <div v-if="refRows.length" class="dp-rows">
        <div v-for="[k, v] in refRows" :key="k" class="dp-row">
          <span class="dp-k muted">{{ k }}</span>
          <span class="dp-v">{{ v }}</span>
        </div>
        <div class="dp-row">
          <span class="dp-k muted">完整度</span>
          <span class="dp-v">
            <span v-if="paper.ref?.verified" class="chip green">已核对</span>
            <span v-else class="chip amber">待核对</span>
          </span>
        </div>
      </div>
      <div v-else class="muted small">暂无题录（可在老版工作台或 P3 的题录面板编辑）</div>
    </div>

    <div v-if="paper.intro" class="dp-sec">
      <div class="dp-sec-title">内容简介</div>
      <p class="dp-intro muted">{{ paper.intro }}</p>
    </div>

    <div v-if="paper.matrix && Object.keys(paper.matrix).filter(k => paper.matrix[k]).length" class="dp-sec">
      <div class="dp-sec-title">阅读矩阵</div>
      <div class="dp-rows">
        <div v-for="(v, k) in paper.matrix" :key="k" class="dp-row">
          <template v-if="v">
            <span class="dp-k muted">{{ { type: "类别", material: "材料", pressure: "压力", facility: "装置/方法", diagnostics: "诊断", result: "结论" }[k] || k }}</span>
            <span class="dp-v">{{ v }}</span>
          </template>
        </div>
      </div>
    </div>
  </aside>
  <aside class="detail detail-empty" v-else>
    <div class="de-hint muted">点击文献查看详情</div>
  </aside>
</template>

<style scoped>
.detail {
  width: var(--detail-w);
  flex-shrink: 0;
  margin: 16px 16px 16px 0;
  padding: 16px;
  overflow-y: auto;
  align-self: flex-start;
  max-height: calc(100% - 32px);
  position: sticky; top: 16px;
}
.detail-empty {
  display: flex; align-items: center; justify-content: center;
  min-height: 160px;
  border-style: dashed;
  background: transparent;
  box-shadow: none;
}
.de-hint { font-size: 13px; }
.dp-head { display: flex; align-items: flex-start; gap: 8px; }
.dp-title {
  flex: 1; font-weight: 700; font-size: 15px; line-height: 1.45;
}
.dp-topic { font-size: 12px; margin-top: 2px; }
.dp-ops { display: flex; flex-wrap: wrap; gap: 6px; margin: 12px 0; }
.d-on { background: var(--primary-soft); color: var(--primary); border-color: var(--primary); }
.dp-sec { margin-top: 14px; }
.dp-sec-title {
  font-size: 11.5px; color: var(--text-3);
  text-transform: uppercase; letter-spacing: .07em;
  margin-bottom: 6px;
  padding-bottom: 4px; border-bottom: 1px solid var(--border);
}
.dp-row { display: flex; gap: 10px; font-size: 12.5px; padding: 2.5px 0; }
.dp-k { flex-shrink: 0; width: 56px; }
.dp-v { min-width: 0; word-break: break-word; }
.dp-intro { font-size: 12.5px; white-space: pre-wrap; }
</style>
