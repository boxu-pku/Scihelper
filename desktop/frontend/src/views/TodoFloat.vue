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

// 圆圈自动色（2026-11-01 二轮：默认也有色）——手动色 > 紧急红 > 分类色兜底
const CAT_COLORS = { daily: "#5f9ea0", research: "#9a7bb8", meeting: "#3b7dd8" }
function ringColor(t) {
  if (t.color) return t.color
  if ((t.urgency || 0) >= 2) return "#c74e2c"
  return CAT_COLORS[t.cat] || ""
}
function ringStyle(t) {
  const c = ringColor(t)
  if (!c) return {}
  return t.done ? { background: c, borderColor: c } : { borderColor: c, background: c + "26" }
}

const tab = ref("all")     // all | daily | research | meeting | done（已完成）
const tasks = computed(() => (state.tasks || []).filter(t => !t.done))
const doneTasks = computed(() => (state.tasks || []).filter(t => t.done)
  .sort((a, b) => (b.done_at || "").localeCompare(a.done_at || "")))
const shown = computed(() => {
  if (tab.value === "done") return doneTasks.value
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
// 2026-11-05：IME 合成态防护（同 Todos.vue onAddEnter）——候选窗未关的回车是选词，
// v-model 尚未更新，此时 add() 会拿到空文本静默失败
function onAddEnter(e) {
  if (e.isComposing || e.keyCode === 229) return
  e.preventDefault()
  add()
}
async function post(body) {
  const d = await apiPost("/api/tasks", body)
  state.tasks = d.tasks
  state.dueAlert = (d.due_today || 0) + (d.overdue || 0)
}
async function toggle(t) { await post({ action: "toggle", id: t.id }) }
async function openTask(id) {
  try {
    await apiPost("/api/tasks", { action: "open", id })
    flash(id, "ok", "已用系统默认程序打开结果")
  } catch (e) { flash(id, "error", "打开失败：" + e.message) }
}
// 会议纪要：点击 📝 展开/收起预览（编辑在条目展开卡里）
const peek = ref("")
function togglePeek(id) { peek.value = peek.value === id ? "" : id }
const peekText = computed(() => (state.tasks || []).find(t => t.id === peek.value)?.minutes || "")

// ---- 编辑（2026-11-01 二轮：悬浮窗内直接改，不必回主界面）----
// 内联改文本：点击文本 → input（Enter/失焦存，Esc 取消）
const inlineEdit = reactive({ id: "", text: "" })
const vFocus = { mounted: el => el.focus() }
function startInline(t) { inlineEdit.id = t.id; inlineEdit.text = t.text }
async function saveInline() {
  const id = inlineEdit.id, v = inlineEdit.text.trim()
  inlineEdit.id = ""
  if (!v) return
  const t = (state.tasks || []).find(x => x.id === id)
  if (t && v !== t.text) await patch(t, { text: v })
}
// 展开编辑卡：分类/紧急度/日期/备注/纪要均先写本地草稿，点“保存修改”才落盘。
// 草稿按任务 id 保留：收起或切到别的条目再回来，未保存输入也不会被刷新覆盖。
const expanded = ref("")
const drafts = reactive({})
const draftBase = reactive({})   // 初始/最近服务端基线：只提交用户实际改过的字段
const saving = ref(false)
const pickingFor = ref("")
const notice = reactive({ id: "", kind: "", text: "" })
let noticeTimer = null
function flash(id, kind, text) {
  clearTimeout(noticeTimer)
  Object.assign(notice, { id, kind, text })
  if (kind === "ok") {
    noticeTimer = setTimeout(() => { if (notice.id === id) notice.text = "" }, 2600)
  }
}
function makeDraft(t) {
  return {
    cat: t.cat || "daily", urgency: String(t.urgency || 0), due: t.due || "",
    note: t.note || "", minutes: t.minutes || "",
  }
}
function ensureDraft(t) {
  if (!drafts[t.id]) {
    drafts[t.id] = makeDraft(t)
    draftBase[t.id] = makeDraft(t)
  }
}
function syncDraft(saved, submitted = {}) {
  // 响应只覆盖干净字段或“仍等于本次提交快照”的字段；保存期间的新输入均保留。
  const d = drafts[saved.id], b = draftBase[saved.id]
  if (!d || !b) return
  const fresh = makeDraft(saved)
  for (const k of Object.keys(fresh)) {
    if (d[k] === b[k] || (k in submitted && d[k] === submitted[k])) d[k] = fresh[k]
    b[k] = fresh[k]
  }
}
function toggleExpand(t) {
  expanded.value = expanded.value === t.id ? "" : t.id
  if (expanded.value) ensureDraft(t)
  notice.text = ""
}
function detailDirty(t) {
  const d = drafts[t.id], b = draftBase[t.id]
  return !!(d && b && Object.keys(d).some(k => d[k] !== b[k]))
}
async function patch(t, p) {
  try {
    const d = await apiPost("/api/tasks", { action: "update", id: t.id, patch: p })
    state.tasks = d.tasks
    state.dueAlert = (d.overdue || 0)   // 当天到期不算逾期
    const saved = d.tasks.find(x => x.id === t.id) || null
    if (saved) syncDraft(saved, p)
    return saved
  } catch (e) {
    flash(t.id, "error", "保存失败：" + e.message)
    return null
  }
}
async function saveDetail(t) {
  if (saving.value || !detailDirty(t)) return
  saving.value = true
  const d = drafts[t.id], b = draftBase[t.id]
  const payload = {}
  for (const k of Object.keys(d)) if (d[k] !== b[k]) payload[k] = d[k]
  const saved = await patch(t, payload)
  if (saved) flash(t.id, "ok", detailDirty(t) ? "此前修改已保存，继续输入的内容尚未保存" : "修改已保存")
  saving.value = false
}
function resetDetail(t) {
  drafts[t.id] = makeDraft(t)
  draftBase[t.id] = makeDraft(t)
  notice.text = ""
}
function linkName(link) {
  const parts = String(link || "").split("/")
  return parts[parts.length - 1] || link
}
// 结果文件选择是独立的显式操作：只更新 link，绝不提交/覆盖正在编辑的备注草稿。
async function pickResult(t) {
  if (pickingFor.value) return
  pickingFor.value = t.id
  notice.text = ""
  try {
    const r = await apiGet("/api/pickfile?type=file&filter=all")
    if (!r.path) return   // 用户取消系统对话框
    const saved = await patch(t, { link: r.path })
    if (saved) flash(t.id, "ok", "结果文件已关联，点击“打开结果”即可进入")
  } catch (e) { flash(t.id, "error", "选择文件失败：" + e.message) }
  finally { pickingFor.value = "" }
}
async function clearResult(t) {
  const saved = await patch(t, { link: "" })
  if (saved) flash(t.id, "ok", "已移除结果链接")
}
// 删除二步确认（悬浮窗窄，不弹系统对话框）：🗑 → 3 秒内再点确认
const armDel = ref("")
let armTimer = null
function askRemove(t) {
  if (armDel.value === t.id) {
    clearTimeout(armTimer); armDel.value = ""
    post({ action: "remove", id: t.id })
  } else {
    armDel.value = t.id
    clearTimeout(armTimer)
    armTimer = setTimeout(() => { armDel.value = "" }, 3000)
  }
}
</script>

<template>
  <div class="float-wrap">
    <div class="f-titlebar pywebview-drag-region">
      <b>📌 我的待办</b>
      <span class="f-tb-btns" @mousedown.stop>
        <button v-if="autoStartKnown" class="f-tb" :title="autoStart ? '开机自启：开（点击关闭）' : '开机自启：关（点击开启）'"
                @click="toggleAutoStart">🚀</button>
        <button v-if="hasApi" class="f-tb" title="隐藏到托盘" @click="minimizeWin">—</button>
        <button v-if="hasApi" class="f-tb" title="收成悬浮球" @click="shrinkToBall">⚪</button>
        <button v-if="hasApi" class="f-tb" :title="topped ? '取消置顶' : '窗口置顶'" @click="toggleTop">{{ topped ? "📌" : "📌̸" }}</button>
        <button v-if="hasApi" class="f-tb f-tb-x" title="隐藏到托盘（彻底退出用托盘菜单）" @click="closeApp">✕</button>
      </span>
    </div>
    <div class="f-head">
      <span v-if="state.dueAlert" class="f-chip hot">⏰ {{ state.dueAlert }}</span>
      <span class="f-chip">{{ tasks.length }} 项</span>
      <span v-if="autoStartKnown && autoStart" class="f-chip meet">🚀 开机自启</span>
    </div>
    <button v-if="notice.text && expanded !== notice.id" class="f-toast" :class="notice.kind"
            @click="notice.text = ''">{{ notice.text }} <span>✕</span></button>
    <div class="f-tabs">
      <button v-for="(label, k) in CATS" :key="k" class="f-tab" :class="{ on: tab === k }" @click="tab = k">{{ label }} {{ cnt(k) }}</button>
      <button class="f-tab" :class="{ on: tab === 'all' }" @click="tab = 'all'">全部</button>
      <button class="f-tab done" :class="{ on: tab === 'done' }" @click="tab = 'done'">✅ {{ doneTasks.length }}</button>
    </div>
    <div class="f-add">
      <input v-model="nw.text" placeholder="记一条…（Enter）" @keydown.enter="onAddEnter" />
      <select v-model="nw.cat"><option v-for="(l, k) in CATS" :key="k" :value="k">{{ l }}</option></select>
      <select v-model="nw.urgency"><option v-for="[v, l] in URGENCY" :key="v" :value="v">{{ l }}</option></select>
    </div>
    <div class="f-list">
      <div v-for="t in shown" :key="t.id" class="f-item" :class="{ done: t.done }">
        <button class="f-check" :style="ringStyle(t)" @click="toggle(t)" :title="t.done ? '恢复为未完成' : '完成'">
          <svg v-if="t.done" viewBox="0 0 16 16" width="9" height="9" aria-hidden="true">
            <path d="M2.5 8.5 6 12 13.5 4" fill="none" stroke="#fff" stroke-width="2.4"
                  stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
        </button>
        <div class="f-body">
          <div v-if="inlineEdit.id !== t.id" class="f-text" title="点击直接编辑" @click="startInline(t)">{{ t.text }}</div>
          <input v-else v-focus v-model="inlineEdit.text" class="f-inline" @click.stop
                 @keydown.enter.prevent="saveInline" @keydown.esc="inlineEdit.id = ''" @blur="saveInline" />
          <div v-if="t.note" class="f-note">{{ t.note }}</div>
          <div class="f-metas">
            <span v-if="dueChip(t)" class="f-chip due" :class="dueChip(t).cls">🕒 {{ dueChip(t).text }}</span>
            <span v-if="t.urgency > 0" class="f-chip" :class="t.urgency >= 2 ? 'hot' : 'warm'">{{ t.urgency >= 2 ? "🔥" : "⚡" }}</span>
            <button v-if="t.link" class="f-chip lnk" :title="'打开结果：' + t.link" @click="openTask(t.id)">📎 结果</button>
            <button v-if="(t.minutes || '').trim()" class="f-chip meet" title="会议纪要" @click="togglePeek(t.id)">📝</button>
            <span class="f-chip dim">{{ CATS[t.cat] || "" }}</span>
          </div>
          <div v-if="peek === t.id && peekText" class="f-minutes">{{ peekText }}</div>
          <Transition name="fexp">
            <div v-if="expanded === t.id" class="f-exp"><div class="f-detail" @keydown.ctrl.s.prevent="saveDetail(t)">
              <div class="f-d-row">
                <select v-model="drafts[t.id].cat" title="分类">
                  <option v-for="(l, k) in CATS" :key="k" :value="k">{{ l }}</option>
                </select>
                <select v-model="drafts[t.id].urgency" title="紧急度">
                  <option v-for="[v, l] in URGENCY" :key="v" :value="v">{{ l }}</option>
                </select>
                <input v-model="drafts[t.id].due" type="date" title="截止日期" />
              </div>
              <textarea v-model="drafts[t.id].note" class="f-area" rows="3"
                        placeholder="备注——编辑后点击“保存修改”，不再自动保存"></textarea>
              <textarea v-if="drafts[t.id].cat === 'meeting'" v-model="drafts[t.id].minutes" class="f-area meet" rows="3"
                        placeholder="📝 会议纪要——编辑后点击“保存修改”"></textarea>
              <div class="f-linkbox">
                <div class="f-link-actions">
                  <button class="f-file-btn" :disabled="!!pickingFor" @click="pickResult(t)">
                    {{ pickingFor === t.id ? "正在等待选择…" : (t.link ? "📂 更换结果文件" : "📂 选择结果文件") }}</button>
                  <button v-if="t.link" class="f-file-btn open" @click="openTask(t.id)">📎 打开结果</button>
                  <button v-if="t.link" class="f-link-clear" title="移除结果链接" @click="clearResult(t)">✕</button>
                </div>
                <div v-if="t.link" class="f-link-path" :title="t.link">{{ linkName(t.link) }}</div>
                <div v-else class="f-link-path dim">可选择论文、数据、图表等任意本机文件</div>
              </div>
              <div class="f-d-foot">
                <span class="f-hint" :class="notice.id === t.id ? notice.kind : ''">
                  {{ notice.id === t.id && notice.text ? notice.text : (detailDirty(t) ? "有未保存修改 · Ctrl+S 保存" : "手动保存 · 未保存草稿收起后仍保留") }}</span>
                <div class="f-d-actions">
                  <button v-if="detailDirty(t)" class="f-reset" @click="resetDetail(t)">撤销</button>
                  <button class="f-save" :disabled="saving || !detailDirty(t)" @click="saveDetail(t)">
                    {{ saving ? "保存中…" : "💾 保存修改" }}</button>
                  <button class="f-del" :class="{ arm: armDel === t.id }" :title="armDel === t.id ? '再点一次确认删除' : '删除'"
                          @click="askRemove(t)">{{ armDel === t.id ? "确认删除？" : "🗑" }}</button>
                </div>
              </div>
            </div></div>
          </Transition>
        </div>
        <button class="f-caret" :title="expanded === t.id ? '收起' : '展开编辑'" @click="toggleExpand(t)">
          {{ expanded === t.id ? "收起" : "编辑" }}</button>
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
  height: 100%; display: flex; flex-direction: column; padding: 12px; position: relative;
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
.f-toast { position: absolute; z-index: 20; left: 18px; right: 18px; bottom: 16px;
  display: flex; justify-content: space-between; gap: 10px; align-items: center; text-align: left;
  padding: 10px 12px; border: 1px solid var(--w-border-2); border-radius: 10px;
  background: var(--w-card); color: var(--w-text); box-shadow: 0 5px 24px rgba(80,50,20,.2);
  font-size: 12px; line-height: 1.5; cursor: pointer; }
.f-toast.ok { border-color: var(--w-ok); color: var(--w-ok); }
.f-toast.error { border-color: var(--w-hot); color: var(--w-hot); }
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
/* 已完成条目（✅ 页签）：划线浅灰 */
.f-item.done { opacity: .7; }
.f-item.done .f-text { color: var(--w-text-3); text-decoration: line-through; }
.f-tab.done:not(.on) { color: var(--w-ok); }
.f-body { flex: 1; min-width: 0; }
.f-text { font-size: 13.5px; line-height: 1.5; word-break: break-word; cursor: text; }
.f-text:hover { color: var(--w-accent-2); }
.f-inline { width: 100%; background: var(--w-card-2); color: var(--w-text);
  border: 1px solid var(--w-accent); border-radius: 7px; padding: 4px 8px; font-size: 13.5px; }
.f-inline:focus { outline: none; }
/* 备注直显在条目下方 */
.f-note { margin-top: 4px; font-size: 12.5px; line-height: 1.5; color: var(--w-text-2);
  background: var(--w-card-2); border-radius: 7px; padding: 5px 9px;
  white-space: pre-wrap; word-break: break-word; }
.f-caret { flex-shrink: 0; min-width: 46px; min-height: 38px; padding: 7px 9px;
  border: 1px solid var(--w-border-2); border-radius: 9px; background: var(--w-card-2);
  color: var(--w-text-2); font-size: 13px; font-weight: 600; cursor: pointer; }
.f-caret:hover { color: var(--w-accent-2); border-color: var(--w-accent); background: var(--w-accent-soft); }
.f-metas { display: flex; gap: 5px; margin-top: 4px; flex-wrap: wrap; }

/* 展开编辑卡（grid-rows 动画同主页面） */
.f-exp { display: grid; grid-template-rows: 1fr; }
.f-exp > .f-detail { overflow: hidden; min-height: 0; }
.fexp-enter-active, .fexp-leave-active { transition: grid-template-rows .24s cubic-bezier(.4, 0, .2, 1), opacity .24s ease; }
.fexp-enter-from, .fexp-leave-to { grid-template-rows: 0fr; opacity: 0; }
.f-detail { margin-top: 7px; border-top: 1px dashed var(--w-border-2); padding-top: 7px;
  display: flex; flex-direction: column; gap: 7px; }
.f-d-row { display: flex; gap: 6px; flex-wrap: wrap; }
.f-d-row select, .f-d-row input[type=date] { background: var(--w-card-2); color: var(--w-text);
  border: 1px solid var(--w-border); border-radius: 7px; padding: 4px 7px; font-size: 12px; }
.f-area { width: 100%; box-sizing: border-box; background: var(--w-card-2); color: var(--w-text);
  border: 1px solid var(--w-border); border-radius: 7px; padding: 6px 9px; font-size: 12.5px;
  font-family: inherit; resize: vertical; }
.f-area:focus { border-color: var(--w-accent); outline: none; }
.f-area.meet { background: var(--w-meet-soft); border-color: transparent; }
.f-area.meet:focus { border-color: var(--w-meet); }
.f-d-foot { display: flex; flex-direction: column; align-items: stretch; gap: 7px; }
.f-hint { font-size: 11px; line-height: 1.5; color: var(--w-text-3); }
.f-hint.ok { color: var(--w-ok); }
.f-hint.error { color: var(--w-hot); }
.f-d-actions { display: flex; justify-content: flex-end; align-items: center; gap: 6px; flex-wrap: wrap; }
.f-save, .f-reset, .f-file-btn { border-radius: 8px; padding: 7px 12px; font-size: 12.5px;
  cursor: pointer; border: 1px solid var(--w-border-2); }
.f-save { background: var(--w-accent); border-color: var(--w-accent); color: #fff; font-weight: 600; }
.f-save:hover:not(:disabled) { background: var(--w-accent-2); }
.f-save:disabled { opacity: .45; cursor: default; }
.f-reset, .f-file-btn { background: var(--w-card); color: var(--w-text-2); }
.f-reset:hover, .f-file-btn:hover:not(:disabled) { color: var(--w-accent-2); border-color: var(--w-accent); }
.f-linkbox { padding: 8px; border: 1px solid var(--w-border); border-radius: 9px; background: var(--w-card); }
.f-link-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.f-file-btn.open { color: var(--w-ok); border-color: var(--w-ok); }
.f-file-btn:disabled { opacity: .55; cursor: wait; }
.f-link-clear { width: 30px; height: 30px; padding: 0; border: none; border-radius: 7px;
  background: transparent; color: var(--w-text-3); cursor: pointer; }
.f-link-clear:hover { color: var(--w-hot); background: var(--w-hot-soft); }
.f-link-path { margin-top: 6px; color: var(--w-text-2); font-size: 11.5px; line-height: 1.45;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.f-link-path.dim { color: var(--w-text-3); }
.f-del { background: transparent; border: 1px solid var(--w-border-2); color: var(--w-text-3);
  border-radius: 7px; padding: 3px 10px; font-size: 12px; cursor: pointer; }
.f-del:hover { color: var(--w-hot); border-color: var(--w-hot); }
.f-del.arm { color: #fff; background: var(--w-hot); border-color: var(--w-hot); font-weight: 600; }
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
