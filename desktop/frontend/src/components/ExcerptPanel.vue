<script setup>
import { computed, nextTick, onMounted, ref, watch } from "vue"
import { apiGet, apiPost } from "../api"
import { matrixFields } from "../pdfExcerpts"
import { workbenchHref } from "../openPaper"
import AISettings from "./AISettings.vue"

const props = defineProps({ marks: Object, attachment: Object, actions: Object })
const emit = defineEmits(["close", "focus", "save", "cancel"])
const selected = computed(() => props.marks.items.find(item => item.id === props.marks.selected))
const topics = ref([]), topic = ref(""), newTopic = ref(""), field = ref("result")
const busy = ref(false), result = ref(""), destination = ref("")
const aiSettings = ref(false)
const panel = ref(null)
const colors = { yellow: "黄色", green: "绿色", blue: "蓝色", pink: "粉色" }
const paper = computed(() => ({ path: props.attachment.path, file: props.attachment.path.split("/").pop() }))
watch(() => [props.marks.selected, props.marks.draft], () => { result.value = ""; destination.value = "" })
watch(() => [props.marks.draft?.id, props.marks.relocating?.id, props.marks.removed?.id], async () => {
  await nextTick()
  if (panel.value && (props.marks.draft || props.marks.relocating || props.marks.removed)) panel.value.scrollTop = 0
})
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
async function saveToNote() {
  const item = await props.actions.saveDraft()
  if (item) await insert("paper")
}
</script>

<template>
  <aside ref="panel" class="excerpt-panel" aria-label="文献摘录">
    <header><h2>摘录 <small>{{ marks.items.length }}</small></h2><button class="ghost small" aria-label="收起摘录" @click="emit('close')">收起</button></header>
    <p v-if="marks.message" class="notice" role="status">{{ marks.message }}</p>
    <section v-if="marks.relocating" class="relocate-source">
      <p>在 PDF 上拖选正确的文字，点「使用这段原文」。</p>
      <button class="small" @click="emit('cancel')">取消重选</button>
    </section>
    <section v-if="marks.draft && !marks.picking" class="draft">
      <strong>第 {{ marks.draft.page }} 页 · {{ marks.draft.kind === "text" ? "原文高亮" : "图表选区" }}</strong>
      <blockquote v-if="marks.draft.kind === 'text'">{{ marks.draft.quote }}</blockquote>
      <p v-if="marks.replaced" class="muted">保存后，笔记中的出处会跳到新选区。</p>
      <label v-else>图号或说明<input v-model="marks.draft.quote" :disabled="marks.saving" :readonly="marks.draft.revision != null" maxlength="500" placeholder="例：图 2，石英声速测量" /></label>
      <div v-if="marks.draft.kind === 'text'" class="mark-options">
        <label>标记样式<select v-model="marks.draft.style" aria-label="标记样式" :disabled="marks.saving" @change="actions.redraw"><option value="highlight">高亮</option><option value="underline">下划线</option></select></label>
        <label>颜色<select v-model="marks.draft.color" aria-label="标记颜色" :disabled="marks.saving" @change="actions.redraw"><option v-for="(label, value) in colors" :key="value" :value="value">{{ label }}</option></select></label>
      </div>
      <section v-if="marks.draft.kind === 'text'" class="translation" aria-label="选段翻译">
        <strong v-if="marks.draft.translation">简体中文译文</strong>
        <p v-if="marks.draft.translation" class="translated">{{ marks.draft.translation }}</p>
        <span v-if="marks.translating" role="status">正在翻译所选原文…</span>
        <p v-if="marks.translateError" role="alert">{{ marks.translateError }}</p>
        <div class="tools">
          <button v-if="marks.translating" class="small" @click="actions.stopTranslation">取消等待</button>
          <button v-else class="small" :disabled="marks.saving" @click="actions.translate">{{ marks.draft.translation ? '重新翻译' : (marks.translateError ? '重试翻译' : '翻译选段') }}</button>
          <button v-if="marks.translateError" class="ghost small" @click="aiSettings = true">AI 设置</button>
        </div>
      </section>
      <label>我的批注<textarea v-model="marks.draft.comment" :disabled="marks.saving" maxlength="4000" rows="3" placeholder="记录自己的理解（可选）"></textarea></label>
      <div class="tools">
        <button v-if="marks.conflict" class="small" @click="actions.reloadEdit">加载最新摘录</button>
        <button class="primary small" :disabled="marks.saving || marks.translating || marks.conflict" @click="emit('save')">{{ marks.draft.revision == null ? '保存摘录' : '保存修改' }}</button>
        <button class="small" :disabled="marks.saving || marks.translating || marks.conflict" @click="saveToNote">保存并加入我的笔记</button>
        <button class="ghost small" :disabled="marks.saving" @click="emit('cancel')">取消</button>
      </div>
    </section>
    <button v-if="marks.picking" class="small" @click="emit('cancel')">取消框选</button>
    <template v-if="!marks.draft && !marks.picking && !marks.relocating">
      <section v-if="marks.removed" class="removed">
        <small>已删除 · 第 {{ marks.removed.page }} 页</small>
        <p v-if="marks.selected === marks.removed.id">{{ marks.removed.quote || '图表选区' }}</p>
        <button class="small" :disabled="marks.saving" @click="actions.archive(marks.removed, false)">恢复摘录</button>
      </section>
      <p v-if="!marks.items.length && !marks.message" class="muted">在 PDF 上选中文字即可高亮、批注或翻译。扫描页可用「框选图表」添加批注。</p>
      <ol v-else class="excerpt-list">
        <li v-for="item in marks.items" :key="item.id">
          <button :aria-pressed="item.id === marks.selected" :data-source="item.id" :disabled="busy" @click="emit('focus', item)">
            <small>第 {{ item.page }} 页 · {{ item.kind === "text" ? "原文" : "图表" }}</small>
            <span>{{ item.quote || "矩形标记" }}</span>
          </button>
          <div class="row-actions">
            <button class="ghost small" :disabled="busy || marks.saving" @click="actions.edit(item)">编辑批注</button>
            <button class="ghost small remove-mark" :disabled="busy || marks.saving" @click="actions.archive(item, true)">删除批注</button>
          </div>
          <div v-if="item.id === marks.selected" class="source-actions">
            <p v-if="item.translation" class="translated"><b>选段译文</b><br />{{ item.translation }}</p>
            <p v-if="item.comment" class="comment">{{ item.comment }}</p>
            <p class="citation">{{ item.citation }}</p>
            <div class="tools">
              <button v-if="item.kind === 'text'" class="small" :disabled="busy || marks.saving" @click="actions.relocate(item)">重新选取原文</button>
              <button v-if="item.kind === 'text' && !item.translation" class="small" :disabled="busy || marks.saving" @click="actions.edit(item); actions.translate()">翻译选段</button>
            </div>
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
    <AISettings :show="aiSettings" @close="aiSettings = false" />
  </aside>
</template>

<style scoped>
.excerpt-panel { position: relative; z-index: 7; flex: 0 0 clamp(290px, 27vw, 380px); min-width: 0; overflow-y: auto;
  padding: 14px; border-left: 1px solid var(--border); background: var(--bg-card); font-size: 13px; }
header, .actions { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
h2 { margin: 0; font-size: 17px; }
h2 small, .citation, .excerpt-list small { color: var(--text-2); font-size: 12px; }
.draft, .source-actions, label { display: grid; gap: 7px; }
.export-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.tools { display: flex; flex-wrap: wrap; gap: 5px; }
.mark-options { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.translation, .removed { display: grid; gap: 6px; padding: 8px; background: var(--bg-soft); border-radius: var(--radius-s); }
.translated, .translation p { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; }
.draft { margin-top: 14px; }
textarea, input, select { width: 100%; min-width: 0; }
blockquote, .comment { margin: 4px 0; padding-left: 9px; border-left: 3px solid var(--primary); white-space: pre-wrap; overflow-wrap: anywhere; }
blockquote { max-height: 26vh; overflow-y: auto; }
.excerpt-list { padding: 0; list-style: none; }
.excerpt-list li { margin-bottom: 7px; border: 1px solid var(--border); border-radius: var(--radius-s); overflow: hidden; }
.excerpt-list li > button { width: 100%; min-width: 0; display: grid; gap: 3px; text-align: left; padding: 8px; border: none; }
.excerpt-list li > button[aria-pressed=true] { background: var(--primary-soft); }
.excerpt-list li > button span { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.source-actions { padding: 9px; }
.row-actions { display: flex; gap: 4px; padding: 0 5px 4px; }
.row-actions button { padding: 3px 6px; }
.row-actions .remove-mark { color: var(--danger, #ab3845); }
.citation, .notice { margin: 4px 0; overflow-wrap: anywhere; }
.notice { padding: 7px 0; }
.notice a { color: var(--primary); }
@media (max-width: 760px) {
  .excerpt-panel { width: 100%; border-left: none; border-top: 1px solid var(--border); box-shadow: 0 -10px 28px #0001; }
}
</style>
