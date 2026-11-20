<script setup>
import { computed, onMounted, ref, watch } from "vue"
import { apiGet, apiPost } from "../api"
import { matrixFields } from "../pdfExcerpts"
import { workbenchHref } from "../openPaper"

const props = defineProps({ marks: Object, attachment: Object })
const emit = defineEmits(["close", "focus", "save", "cancel"])
const selected = computed(() => props.marks.items.find(item => item.id === props.marks.selected))
const topics = ref([]), topic = ref(""), newTopic = ref(""), field = ref("result")
const busy = ref(false), result = ref(""), destination = ref("")
const paper = computed(() => ({ path: props.attachment.path, file: props.attachment.path.split("/").pop() }))
watch(() => [props.marks.selected, props.marks.draft], () => { result.value = ""; destination.value = "" })
async function loadTopics() {
  topics.value = await apiGet("/api/journal")
  if (!topic.value) topic.value = topics.value[0]?.file || ""
}
onMounted(() => loadTopics().catch(err => { result.value = "探索笔记列表加载失败。 " + err.message }))

async function insert(target) {
  const item = selected.value
  if (!item || busy.value) return
  busy.value = true
  destination.value = ""
  try {
    const body = { target }
    if (target === "matrix") body.field = field.value
    if (target === "journal") {
      if (topic.value) body.topic_file = topic.value
      else body.topic = newTopic.value.trim()
    }
    const saved = await apiPost("/api/reader/" + props.attachment.id + "/excerpts/" + item.id + "/insert", body)
    item.fields = saved.fields
    if (target === "journal") {
      if (!topic.value) {
        await loadTopics()
        newTopic.value = ""
      }
      topic.value = saved.topic_file
      result.value = "已加入探索笔记"
      destination.value = "#/journal/" + encodeURIComponent(saved.topic_file)
    } else {
      result.value = target === "matrix" ? "已关联「" + matrixFields[field.value] + "」" : "已加入我的笔记"
      destination.value = workbenchHref(paper.value) + "&tab=" + (target === "matrix" ? "matrix" : "note")
    }
  } catch (err) { result.value = err.message }
  finally { busy.value = false }
}
async function exportMarkdown(format) {
  busy.value = true; destination.value = ""
  try {
    const out = await apiPost("/api/reader/" + props.attachment.id + "/export?format=" + format)
    result.value = "已保存到 文献库浏览器/导出/" + out.file
  } catch (err) { result.value = err.message }
  finally { busy.value = false }
}
</script>

<template>
  <aside class="excerpt-panel" aria-label="文献摘录">
    <header><h2>摘录 <small>{{ marks.items.length }}</small></h2><button class="ghost small" aria-label="收起摘录" @click="emit('close')">收起</button></header>
    <p v-if="marks.message" class="notice" role="status">{{ marks.message }}</p>
    <section v-if="marks.draft && !marks.picking" class="draft">
      <strong>第 {{ marks.draft.page }} 页 · {{ marks.draft.kind === "text" ? "原文高亮" : "图表选区" }}</strong>
      <blockquote v-if="marks.draft.kind === 'text'">{{ marks.draft.quote }}</blockquote>
      <label v-else>图号或说明<input v-model="marks.draft.quote" maxlength="500" placeholder="例：图 2，石英声速测量" /></label>
      <label>我的批注<textarea v-model="marks.draft.comment" maxlength="4000" rows="3" placeholder="记录自己的理解（可选）"></textarea></label>
      <div class="actions"><button class="primary small" :disabled="marks.saving" @click="emit('save')">保存摘录</button><button class="ghost small" :disabled="marks.saving" @click="emit('cancel')">取消</button></div>
    </section>
    <button v-if="marks.picking" class="small" @click="emit('cancel')">取消框选</button>
    <template v-if="!marks.draft && !marks.picking">
      <p v-if="!marks.items.length && !marks.message" class="muted">选中一段原文后点「高亮选文」，或用「框选图表」标记扫描页。</p>
      <ol v-else class="excerpt-list">
        <li v-for="item in marks.items" :key="item.id">
          <button :aria-pressed="item.id === marks.selected" :data-source="item.id" :disabled="busy" @click="emit('focus', item)">
            <small>第 {{ item.page }} 页 · {{ item.kind === "text" ? "原文" : "图表" }}</small>
            <span>{{ item.quote || "矩形标记" }}</span>
          </button>
          <div v-if="item.id === marks.selected" class="source-actions">
            <p v-if="item.comment" class="comment">{{ item.comment }}</p>
            <p class="citation">{{ item.citation }}</p>
            <button class="small" :disabled="busy" @click="insert('paper')">加入我的笔记</button>
            <label>探索笔记<select v-model="topic" aria-label="探索笔记"><option v-for="t in topics" :key="t.file" :value="t.file">{{ t.title }}</option><option value="">新建探索笔记…</option></select></label>
            <input v-if="!topic" v-model="newTopic" aria-label="新笔记名称" placeholder="新笔记名称" maxlength="100" />
            <button class="small" :disabled="busy || (!topic && !newTopic.trim())" @click="insert('journal')">加入探索笔记</button>
            <label>阅读矩阵<select v-model="field" aria-label="阅读矩阵字段"><option v-for="(label, key) in matrixFields" :key="key" :value="key">{{ label }}</option></select></label>
            <button class="small" :disabled="busy || item.fields.includes(field)" @click="insert('matrix')">{{ item.fields.includes(field) ? '已关联此字段' : '关联矩阵字段' }}</button>
          </div>
        </li>
      </ol>
      <div v-if="marks.items.length" class="export-actions">
        <button class="small" :disabled="busy" @click="exportMarkdown('md')">导出 Markdown</button>
        <button class="small" :disabled="busy" @click="exportMarkdown('zip')">导出带图笔记 ZIP</button>
      </div>
    </template>
    <p v-if="result" class="notice" role="status">{{ result }} <a v-if="destination" :href="destination">查看</a></p>
  </aside>
</template>

<style scoped>
.excerpt-panel { flex: 0 0 clamp(235px, 24vw, 340px); min-width: 0; overflow-y: auto; padding: 14px; border-left: 1px solid var(--border); background: var(--bg-card); font-size: 13px; }
header, .actions { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
h2 { margin: 0; font-size: 17px; }
h2 small, .citation, .excerpt-list small { color: var(--text-2); font-size: 12px; }
.draft, .source-actions, label { display: grid; gap: 7px; }
.export-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.draft { margin-top: 14px; }
textarea, input, select { width: 100%; min-width: 0; }
blockquote, .comment { margin: 4px 0; padding-left: 9px; border-left: 3px solid var(--primary); white-space: pre-wrap; overflow-wrap: anywhere; }
blockquote { max-height: 26vh; overflow-y: auto; }
.excerpt-list { padding: 0; list-style: none; }
.excerpt-list li { margin-bottom: 7px; border: 1px solid var(--border); border-radius: var(--radius-s); }
.excerpt-list li > button { width: 100%; display: grid; gap: 3px; text-align: left; padding: 8px; border: none; }
.excerpt-list li > button[aria-pressed=true] { background: var(--primary-soft); }
.excerpt-list li > button span { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.source-actions { padding: 9px; }
.citation, .notice { margin: 4px 0; overflow-wrap: anywhere; }
.notice { padding: 7px 0; }
.notice a { color: var(--primary); }
@media (max-width: 650px) {
  .excerpt-panel { flex: 0 0 auto; max-height: 36vh; border-left: none; border-top: 1px solid var(--border); }
}
</style>
