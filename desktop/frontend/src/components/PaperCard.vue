<script setup>
import { computed } from "vue"
import { apiPost } from "../api"
import { state, STATUS, refreshData, nav } from "../store"
import { deletePaperFlow } from "../deletePaper"
import { openPaper, readerHref, workbenchHref } from "../openPaper"

const props = defineProps({
  paper: { type: Object, required: true },
  view: { type: String, default: "cards" },   // cards | compact | table-row
})

const title = computed(() => props.paper.ref?.title
  || ((props.paper.author_year || "") + " " + (props.paper.keywords || "")).trim()
  || props.paper.file)
const journal = computed(() => props.paper.ref?.["container-short"] || props.paper.ref?.container || "")
const statusMeta = computed(() => STATUS[props.paper.status] || STATUS.unread)

async function setRating(v) {
  // 老版语义：点击当前星级 = 清零
  const next = v === (props.paper.rating || 0) ? 0 : v
  await apiPost("/api/meta", { file: props.paper.file, patch: { rating: next } })
  await refreshData()
}
async function cycleStatus() {
  const order = ["unread", "skim", "deep", "reviewed"]
  const next = order[(order.indexOf(props.paper.status || "unread") + 1) % order.length]
  await apiPost("/api/meta", { file: props.paper.file, patch: { status: next } })
  await refreshData()
}
// 加队列 toggle（老版功能补齐 2026-10-27：queued 通路一直在，此前缺入口）
async function toggleQueue() {
  await apiPost("/api/meta", { file: props.paper.file, patch: { queued: !props.paper.queued } })
  await refreshData()
}
// 标记读完：移出阅读队列并写入阅读记录（read_log 成就统计）
async function doneReading() {
  await apiPost("/api/readlog", {
    file: props.paper.file,
    title: title.value,
    topic: props.paper.topic || "",
  })
  await refreshData()
}
// 人工评注（老版功能补齐 2026-10-27）：prompt 编辑，留空=清除
function editComment() {
  const t = prompt("评注（显示在卡片上，留空清除）：", props.paper.comment || "")
  if (t === null) return   // 取消不动
  apiPost("/api/meta", { file: props.paper.file, patch: { comment: t } })
    .then(refreshData)
    .catch(e => alert("评注保存失败：" + e.message))
}
function openPdf() {
  openPaper(props.paper.path)   // fetch 调用：不弹浏览器标签（window.open 会转外部浏览器显示 JSON）
}
function preview() {
  if (props.paper.path) window.open("/file/" + encodeURIComponent(props.paper.path), "_blank")
}
function select() { state.selPath = props.paper.path }
async function del() { await deletePaperFlow(props.paper) }
</script>

<template>
  <!-- 卡片 / 紧凑视图 -->
  <article v-if="view !== 'table-row'" class="paper-card card" :class="{ compact: view === 'compact', selected: state.selPath === paper.path }"
           @click="select">
    <div class="pc-head">
      <a class="pc-title" :href="readerHref(paper.path)" :title="title" @click.stop>{{ title }}</a>
      <span class="pc-year muted">{{ paper.ref?.year || paper.author_year?.match(/\d{4}/)?.[0] || "" }}</span>
    </div>
    <div v-if="view === 'cards' && journal" class="pc-journal muted">{{ journal }}</div>

    <div class="pc-meta">
      <span class="stars" @click.stop>
        <span v-for="i in 5" :key="i" class="st" :class="{ on: i <= (paper.rating || 0) }"
              @click="setRating(i)">★</span>
      </span>
      <span class="chip status" :class="statusMeta.cls" @click.stop="cycleStatus" title="点击切换状态">{{ statusMeta.label }}</span>
      <span v-if="paper.queued" class="chip blue">📥 队列</span>
      <span v-if="paper.has_note" class="chip green" title="有我的笔记">✎ 笔记</span>
      <span v-for="tg in (paper.tags || []).slice(0, 3)" :key="tg" class="chip">#{{ tg }}</span>
    </div>

    <p v-if="view === 'cards' && paper.intro" class="pc-intro muted">{{ paper.intro }}</p>

    <p v-if="paper.comment" class="pc-comment">💬 {{ paper.comment }}</p>

    <div class="pc-foot" @click.stop>
      <button class="primary small" @click="nav(readerHref(paper.path))">精读 PDF</button>
      <button v-if="paper.detail" class="small d-on" title="打开本篇配套详解（Markdown，工作台渲染）"
              @click="nav(workbenchHref(paper) + '&tab=detail')">📖 详解</button>
      <button class="small" @click="openPdf">WPS 打开</button>
      <button class="small" @click="preview">预览</button>
      <button class="ghost small" @click="nav(workbenchHref(paper))">工作台</button>
      <button v-if="!paper.queued" class="ghost small" title="加入阅读队列（左侧智能集合）" @click="toggleQueue">📥 加队列</button>
      <button v-else class="small q-on" title="点击移出阅读队列" @click="toggleQueue">📥 在队列</button>
      <button v-if="paper.queued" class="ghost small" title="标记读完：移出队列并记入阅读记录" @click="doneReading">✅ 读完</button>
      <button class="ghost small" :title="paper.comment ? '修改评注' : '添加评注（显示在卡片上）'" @click="editComment">{{ paper.comment ? "💬 改评注" : "💬 评注" }}</button>
      <button class="ghost small pc-del" title="删除（移入回收站，可还原）" @click="del">🗑</button>
      <span v-if="paper.ref?.doi" class="mono muted pc-doi" :title="paper.ref.doi">DOI {{ paper.ref.doi }}</span>
    </div>
  </article>

  <!-- 表格行视图 -->
  <tr v-else class="paper-row" :class="{ selected: state.selPath === paper.path }" @click="select">
    <td class="pr-title" :title="title"><a :href="readerHref(paper.path)" @click.stop>{{ title }}</a></td>
    <td class="muted">{{ paper.ref?.year || "" }}</td>
    <td class="muted pr-jr">{{ journal }}</td>
    <td><span class="st-row">{{ "★".repeat(paper.rating || 0) || "—" }}</span></td>
    <td><span class="chip" :class="statusMeta.cls">{{ statusMeta.label }}</span></td>
    <td class="muted pr-file mono" :title="paper.file">{{ paper.file }}</td>
    <td class="pr-act">
      <button v-if="paper.detail" class="ghost small" title="打开详解" @click.stop="nav(workbenchHref(paper) + '&tab=detail')">📖</button>
      <button class="ghost small" :title="paper.queued ? '移出阅读队列' : '加入阅读队列'" @click.stop="toggleQueue">{{ paper.queued ? "📥✓" : "📥" }}</button>
      <button class="ghost small pc-del" title="删除（移入回收站，可还原）" @click.stop="del">🗑</button>
    </td>
  </tr>
</template>

<script>
export default { name: "PaperCard" }
</script>

<style scoped>
.paper-card {
  padding: 14px 16px;
  display: flex; flex-direction: column; gap: 8px;
  transition: box-shadow .15s, border-color .15s;
  cursor: default;
}
.paper-card:hover { box-shadow: var(--shadow-2); }
.paper-card.selected { border-color: var(--primary); }
.paper-card.compact { padding: 9px 14px; gap: 4px; }
.paper-card.compact .pc-intro, .paper-card.compact .pc-journal { display: none; }

.pc-head { display: flex; align-items: baseline; gap: 10px; }
.pc-title {
  flex: 1; min-width: 0;
  font-weight: 600; font-size: 14.5px; color: var(--text);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  cursor: pointer;
}
.pc-title:hover { color: var(--primary); }
.pc-year { font-size: 12.5px; }
.pc-journal { font-size: 12.5px; font-style: italic; }

.pc-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.stars { cursor: pointer; user-select: none; letter-spacing: 1px; }
.st { color: var(--text-3); font-size: 14px; opacity: .55; }
.st.on { color: var(--star); opacity: 1; }
.status { cursor: pointer; }
.status.gray { background: var(--bg-soft); color: var(--text-2); }
.status.blue { background: var(--primary-soft); color: var(--primary); }
.status.amber { background: var(--warn-soft); color: var(--warn); }
.status.green { background: var(--ok-soft); color: var(--ok); }

.pc-intro {
  font-size: 12.5px;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden;
}
.pc-comment {
  font-size: 12.5px; color: var(--text);
  background: var(--warn-soft);
  border-left: 3px solid var(--warn);
  border-radius: 6px; padding: 4px 10px;
}
.pc-foot { display: flex; align-items: center; gap: 6px; margin-top: 2px; flex-wrap: wrap; }
.q-on { background: var(--primary-soft); color: var(--primary); }
.d-on { background: var(--primary-soft); color: var(--primary); border-color: var(--primary); }
.pc-del:hover { color: var(--danger); border-color: var(--danger); }
.pr-act { white-space: nowrap; }
.pr-act .pc-del { margin-left: 2px; }
.pc-doi { margin-left: auto; max-width: 40%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.paper-row { cursor: default; border-bottom: 1px solid var(--border); }
.paper-row:hover { background: var(--bg-hover); }
.paper-row.selected { background: var(--primary-soft); }
.paper-row td { padding: 7px 10px; font-size: 13px; }
.pr-title a { color: var(--text); font-weight: 600; cursor: pointer; }
.pr-title a:hover { color: var(--primary); }
.pr-jr { font-style: italic; font-size: 12.5px; }
.pr-file { max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.st-row { color: var(--star); font-size: 12px; }
</style>
