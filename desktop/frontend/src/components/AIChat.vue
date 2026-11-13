<script setup>
// AIChat.vue — ✨ AI 文献库助手·全局右侧抽屉（2026-11-10，简化版 zcode）
// 对话式管理文献库：AI 通过后端工具（搜索/读文献/梳理挪库…）完成任务；
// 写操作先弹「允许/拒绝」确认卡。轮询 GET /api/ai/chat（1.2s）渲染消息流。
// 复用：mdview（marked+KaTeX）渲染回复、AISettings 设置弹层；IME 回车防护。
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from "vue"
import { apiGet, apiPost } from "../api"
import { state, fetchAiCfg } from "../store"
import { loadMarked, mdToHtml } from "../mdview"
import AISettings from "./AISettings.vue"

const msgs = ref([])          // 当前会话消息 {role: user|assistant|tool|summary, ...}
const openMap = reactive({})  // 工具卡展开状态（键=消息下标）
const turnStart = ref(0)      // 本回合开始时刻（进展指示用）
const nowTick = ref(0)        // 轮询驱动的时间刻（busyLabel 秒数跳动）
const sessions = ref([])      // 会话列表元数据 [{id,title,updated,count}]
const activeId = ref("")      // 当前会话 id
const sessOpen = ref(false)   // 会话列表浮层
const compacting = ref(false)
const running = ref(false)
const pending = ref(null)     // 写工具待确认 {name, args, say}
const turnError = ref("")
const sort = ref(null)        // 梳理批次状态（进度卡）
const input = ref("")
const sendErr = ref("")
const bodyEl = ref(null)
const inputEl = ref(null)
const aiOpen = ref(false)     // AI 设置弹层

// ---- 抽屉双视图：💬 对话 / ✅ 待办（2026-11-13）----
const view = ref("chat")
// ---- 斜杠命令菜单（2026-11-13，zcode 式；命令清单来自后端 COMMANDS，加命令免改前端）----
const cmds = ref([])
const slashIdx = ref(0)
const slashDismiss = ref(false)
// ---- 待办（与待办页同源 /api/tasks，侧栏轻量视图）----
const tasks = ref([])
const dueStats = ref({ due_today: 0, overdue: 0, today: "" })
const ntText = ref("")
const ntCat = ref("daily")
const doneOpen = ref(false)
const CATS = { daily: ["日常", "c-daily"], research: ["科研", "c-research"], meeting: ["会议", "c-meeting"] }
const todayStr = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10)

const configured = ref(false)
const model = ref("")
async function checkCfg() {
  if (!state.aiCfg) await fetchAiCfg()
  configured.value = !!state.aiCfg?.configured
  model.value = state.aiCfg?.model || ""
}

// ---- 拉取与轮询：抽屉开着或回合进行中才轮询 ----
let timer = null
function apply(d) {
  msgs.value = d.messages || []
  sessions.value = d.sessions || []
  activeId.value = d.active || ""
  const wasRunning = running.value
  running.value = !!d.running
  compacting.value = !!d.compacting
  if (running.value && !wasRunning) turnStart.value = Date.now()
  pending.value = (d.pending && d.pending.name) ? d.pending : null   // 空对象不当 pending（确认卡常驻教训）
  turnError.value = d.turn_error || ""
  sort.value = d.sort || null
  cmds.value = d.commands || []
}

// 进展指示：正在干什么 + 已耗时（缓解"看起来卡死"的等待感）
const busyLabel = computed(() => {
  if (!running.value) return ""
  const last = msgs.value[msgs.value.length - 1]
  const doing = last && last.role === "tool"
    ? `刚完成 ${last.name}，正在思考…`
    : (last && last.role === "assistant" ? "正在调用工具…" : "正在思考…")
  const s = turnStart.value ? Math.round((nowTick.value - turnStart.value) / 1000) : 0
  return `AI 处理中：${doing}（已用 ${s}s）`
})
async function refresh() {
  try { apply(await apiGet("/api/ai/chat")) } catch (e) { /* 后端短暂不在容忍 */ }
}
async function poll() {
  nowTick.value = Date.now()   // 驱动 busyLabel 秒数跳动
  await refresh()
  if (view.value === "tasks") fetchTasks()   // 待办视图随轮询轻量刷新（mtime 缓存读）
  if (!running.value && !pending.value && !state.aiChat.open) stopPoll()
}
function startPoll() { if (!timer) timer = setInterval(poll, 1200) }
function stopPoll() { if (timer) { clearInterval(timer); timer = null } }

watch(() => state.aiChat.open, v => {
  if (v) { checkCfg(); refresh(); startPoll() }
  else if (!running.value) stopPoll()
}, { immediate: true })

// 预填（收件箱「✨ 梳理」等入口带话进来）
watch(() => state.aiChat.prefill, consumePre)
function consumePre() {
  const p = state.aiChat.prefill
  if (p && state.aiChat.open) {
    input.value = p
    state.aiChat.prefill = ""
    nextTick(() => { inputEl.value?.focus(); autoGrow() })
  }
}

onMounted(async () => { loadMarked().catch(() => {}); consumePre(); fetchTasks() })
onUnmounted(stopPoll)

// ---- 发送（IME 合成态防护：65c9743 教训） ----
function onEnter(e) {
  if (e.isComposing || e.keyCode === 229) return
  if (slashItems.value.length) {   // 斜杠菜单开着：Enter=选中（Shift+Enter 仍换行直发）
    if (!e.shiftKey) { e.preventDefault(); acceptCmd(slashItems.value[slashIdx.value]) }
    return
  }
  if (!e.shiftKey) { e.preventDefault(); send() }
}
// ---- 斜杠命令菜单：输入以 / 开头且未进参数段时召出 ----
const slashItems = computed(() => {
  const t = input.value
  if (!t.startsWith("/") || t.includes(" ") || slashDismiss.value || running.value || compacting.value) return []
  const q = t.toLowerCase()
  const hit = cmds.value.filter(c => c.name.toLowerCase().startsWith(q))
  return hit.length ? hit : cmds.value.filter(c => c.name.toLowerCase().includes(q.slice(1)))
})
watch(slashItems, l => { slashIdx.value = l.length ? Math.min(slashIdx.value, l.length - 1) : 0 })
watch(input, () => { slashDismiss.value = false })
function onKey(e) {
  if (e.isComposing || e.keyCode === 229) return   // IME 候选窗内的方向键不归菜单管
  const items = slashItems.value
  if (!items.length) return
  if (e.key === "ArrowDown") { e.preventDefault(); slashIdx.value = (slashIdx.value + 1) % items.length }
  else if (e.key === "ArrowUp") { e.preventDefault(); slashIdx.value = (slashIdx.value - 1 + items.length) % items.length }
  else if (e.key === "Escape") { slashDismiss.value = true }
  else if (e.key === "Tab") {
    e.preventDefault()
    const c = items[slashIdx.value]
    input.value = c.name + (c.args ? " " : "")   // 带参命令补全后留空格，接输参数不粘连
  }
}
function acceptCmd(c) {
  if (c.args && c.args.startsWith("<")) {   // 必填参数（如 /search <关键词>）：只补全名字，继续输参数
    input.value = c.name + " "
    nextTick(() => inputEl.value?.focus())
  } else {                                   // 无参/可选参（[done=1] 式）：直接执行
    send(c.name)
  }
}
async function send(text) {
  const t = String(text ?? input.value).trim()
  if (!t || running.value) return
  if (!t.startsWith("/") && !configured.value) { aiOpen.value = true; sendErr.value = "请先配置 AI（Base URL / Key / 模型）"; return }
  input.value = ""
  sendErr.value = ""
  autoGrow()
  try { apply(await apiPost("/api/ai/chat", { text: t })) } catch (e) {
    sendErr.value = e.message
    refresh()
  }
  startPoll()
}
async function approve(allow) {
  try { apply(await apiPost("/api/ai/chat/approve", { allow })) } catch (e) { sendErr.value = e.message }
}

// ---- 待办侧栏视图（数据与待办页同源）----
async function fetchTasks() {
  try {
    const d = await apiGet("/api/tasks")
    applyTasks(d)
  } catch { /* 后端未起容忍 */ }
}
function applyTasks(d) {
  tasks.value = d.tasks || []
  dueStats.value = { due_today: d.due_today || 0, overdue: d.overdue || 0, today: d.today || todayStr }
}
async function taskAct(body) {
  try { applyTasks(await apiPost("/api/tasks", body)) }
  catch (e) { sendErr.value = e.message }
}
function onTaskEnter(e) {
  if (e.isComposing || e.keyCode === 229) return
  if (!e.shiftKey) { e.preventDefault(); addTask() }
}
async function addTask() {
  const t = ntText.value.trim()
  if (!t) return
  ntText.value = ""
  await taskAct({ action: "add", text: t, cat: ntCat.value })
}
async function removeTask(t) {
  if (!confirm(`删除待办「${t.text}」？`)) return
  await taskAct({ action: "remove", id: t.id })
}
const openTasksL = computed(() => tasks.value.filter(t => !t.done))
const doneTasksL = computed(() => tasks.value.filter(t => t.done))
function dueCls(t) { return !t.due ? "" : (t.due < todayStr ? "over" : (t.due === todayStr ? "today" : "")) }
function goTodos() { state.aiChat.open = false; location.hash = "#/todos" }
watch(view, v => { if (v === "tasks") fetchTasks() })

// ---- 会话管理（harness 化，2026-11-11）----
async function newSession() {
  if (running.value || compacting.value) return
  try {
    apply(await apiPost("/api/ai/chat/new", {}))
    sessOpen.value = false
    openMapRebuild()
  } catch (e) { sendErr.value = e.message }
}
async function switchSession(s) {
  if (running.value || compacting.value) return
  try {
    apply(await apiPost("/api/ai/chat/switch", { id: s.id }))
    sessOpen.value = false
    openMapRebuild()
  } catch (e) { sendErr.value = e.message }
}
async function deleteSession(s) {
  if (running.value || compacting.value) return
  if (!confirm(`删除会话「${s.title}」？（共 ${s.count} 条消息，不可恢复）`)) return
  try { apply(await apiPost("/api/ai/chat/delete", { id: s.id })) }
  catch (e) { sendErr.value = e.message }
}
async function doCompact() {
  if (running.value || compacting.value) return
  try { apply(await apiPost("/api/ai/chat/compact", {})) }
  catch (e) { sendErr.value = e.message }
}
function openMapRebuild() { Object.keys(openMap).forEach(k => delete openMap[k]) }

// ---- 渲染辅助 ----
function argsStr(m) {
  const a = m.args || {}
  const s = Object.entries(a).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(", ")
  return s.length > 80 ? s.slice(0, 80) + "…" : s
}
// 预计算渲染视图（不在模板 patch 期间调函数；html 只在内容变化时重算）
const rendered = computed(() => msgs.value.map(m => m.role === "assistant"
  ? { ...m, html: mdToHtml(m.content || "") } : m))
// 上下文长度估算（建议压缩提示；摘要后骤降）
const ctxChars = computed(() => msgs.value.reduce(
  (n, m) => n + (m.content || m.result || "").length, 0))
const canCompact = computed(() => !running.value && !compacting.value
  && msgs.value.filter(m => m.role !== "summary").length >= 6)
const CHIPS = ["收件箱有什么？", "梳理收件箱全部", "库里讲 HMX 的文献有哪些？", "列出全部主题和收录判据"]

function autoGrow() {
  const el = inputEl.value
  if (!el) return
  el.style.height = "auto"
  el.style.height = Math.min(el.scrollHeight, 140) + "px"
}

// 新消息/回合进行 → 贴底滚动（公式排版暂关：排查 v-html+KaTeX 与 patch 的冲突）
watch(() => msgs.value.length + (running.value ? 1 : 0) + (pending.value ? 2 : 0), async () => {
  const el = bodyEl.value
  if (!el) return
  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 160
  await nextTick()
  if (nearBottom) el.scrollTop = el.scrollHeight
})
</script>

<template>
  <div v-if="state.aiChat.open" class="aic">
    <div class="aic-head">
      <div class="aic-tabs">
        <button :class="{ on: view === 'chat' }" @click="view = 'chat'">💬 对话</button>
        <button :class="{ on: view === 'tasks' }" @click="view = 'tasks'">✅ 待办
          <span v-if="dueStats.overdue || dueStats.due_today" class="tk-badge">{{ dueStats.overdue + dueStats.due_today }}</span>
        </button>
      </div>
      <span v-if="model && view === 'chat'" class="chip">{{ model }}</span>
      <span style="flex:1"></span>
      <template v-if="view === 'chat'">
        <button class="ghost" title="会话列表" :class="{ on: sessOpen }" @click="sessOpen = !sessOpen">🗂</button>
        <button class="ghost" title="新建会话" :disabled="running || compacting" @click="newSession">＋</button>
        <button class="ghost" :title="canCompact ? '压缩会话：LLM 摘要替换旧消息，保持记忆轻量' : '消息 ≥6 条后可压缩'"
                :disabled="!canCompact" @click="doCompact">{{ compacting ? "…" : "⚡" }}</button>
      </template>
      <button class="ghost" title="AI 设置" @click="aiOpen = true">🤖</button>
      <button class="ghost" title="关闭" @click="state.aiChat.open = false">✕</button>
    </div>

    <!-- 会话列表浮层（zcode 式多会话） -->
    <div v-if="sessOpen" class="aic-sess">
      <div class="sess-head">
        <b>会话</b><span class="muted small">{{ sessions.length }} 个</span>
        <span style="flex:1"></span>
        <button class="ghost small-btn" :disabled="running || compacting" @click="newSession">＋ 新建</button>
        <button class="ghost small-btn" @click="sessOpen = false">✕</button>
      </div>
      <div class="sess-list">
        <div v-for="s in sessions" :key="s.id" class="sess-item" :class="{ on: s.id === activeId }"
             @click="switchSession(s)">
          <div class="si-line">
            <b class="si-title">{{ s.title }}</b>
            <span class="muted small">{{ s.count }} 条 · {{ s.updated }}</span>
          </div>
          <button class="si-del" title="删除会话" :disabled="running || compacting"
                  @click.stop="deleteSession(s)">🗑</button>
        </div>
        <div v-if="!sessions.length" class="muted small" style="padding:8px">暂无会话</div>
      </div>
    </div>

    <div v-if="view === 'chat'" ref="bodyEl" class="aic-body">
      <!-- 未配置引导 -->
      <div v-if="!configured" class="aic-guide">
        还没有配置 AI。点右上 🤖 填入 OpenAI 兼容 API（智谱 Coding 订阅 / OpenAI / DeepSeek / 本地 Ollama），
        Key 只存本机。<button class="ghost" @click="aiOpen = true">打开设置</button>
      </div>

      <!-- 消息流 -->
      <div v-for="(m, i) in rendered" :key="i">
        <div v-if="m.role === 'user'" class="aic-user">{{ m.content }}</div>
        <div v-else-if="m.role === 'assistant'" class="aic-ai md" v-html="m.html"></div>
        <div v-else-if="m.role === 'summary'" class="aic-sum" @click="openMap['s' + i] = !openMap['s' + i]">
          <div class="t-head">
            <span class="t-ic">📋</span><b>前会话摘要</b>
            <span class="muted small">{{ m.ts }} 压缩 · 点击{{ openMap['s' + i] ? "收起" : "展开" }}</span>
          </div>
          <pre v-show="openMap['s' + i]">{{ m.content }}</pre>
        </div>
        <div v-else class="aic-tool" :class="{ bad: m.ok === false }" @click="openMap[i] = !openMap[i]">
          <div class="t-head">
            <span class="t-ic">{{ m.approved === false ? "🚫" : "🔧" }}</span>
            <b>{{ m.name }}</b><span class="t-args">{{ argsStr(m) }}</span>
            <span class="t-st">{{ m.approved === false ? "已拒绝" : m.ok === false ? "✗" : "✓" }}</span>
            <span v-if="m.say" class="t-say">{{ m.say }}</span>
          </div>
          <pre v-show="openMap[i]">{{ m.result }}</pre>
        </div>
      </div>

      <!-- 写操作确认卡 -->
      <div v-if="pending" class="aic-pend">
        <div class="p-title">🔐 AI 请求执行写操作，请确认<span class="muted" style="font-weight:400">（3 分钟不响应自动拒绝）</span></div>
        <div class="p-line"><b>{{ pending.name }}</b>（{{ argsStr(pending) }}）</div>
        <div v-if="pending.say" class="p-say">{{ pending.say }}</div>
        <div class="p-btns">
          <button class="ok-btn" @click="approve(true)">✓ 允许执行</button>
          <button class="no-btn" @click="approve(false)">✗ 拒绝</button>
        </div>
      </div>

      <!-- 梳理批次进度卡 -->
      <div v-if="sort && sort.total" class="aic-sort">
        <div class="p-title">📦 梳理批次：{{ sort.done }}/{{ sort.total }}{{ sort.running ? " 进行中" : " 已结束" }}</div>
        <div v-for="j in sort.jobs" :key="j.id" class="s-job" :class="{ ok: j.ok === true, bad: j.ok === false }">
          <span>{{ j.ok === true ? "✓" : j.ok === false ? "✗" : "⋯" }}</span>
          <span class="s-title">{{ j.title || j.file || j.id }}</span>
          <span v-if="j.ok === null && sort.running" class="muted">{{ j.stage }}</span>
          <span v-if="j.ok" class="s-topic">{{ j.topic }} / {{ j.pdf_name }}</span>
          <span v-if="j.error" class="s-err">{{ j.error }}</span>
        </div>
      </div>

      <div v-if="running" class="aic-busy">{{ busyLabel }}</div>
      <div v-if="turnError" class="aic-err">⚠ {{ turnError }}</div>
      <div v-if="sendErr" class="aic-err">⚠ {{ sendErr }}</div>

      <!-- 空会话快捷提问 -->
      <div v-if="!msgs.length && configured" class="aic-chips">
        <button v-for="c in CHIPS" :key="c" class="aic-chip" @click="send(c)">{{ c }}</button>
      </div>
    </div>

    <!-- ✅ 待办侧栏视图（2026-11-13）-->
    <div v-else class="aic-body aic-tasks">
      <div v-if="dueStats.overdue || dueStats.due_today" class="tk-duebar">
        <span v-if="dueStats.overdue"><b class="over">{{ dueStats.overdue }}</b> 条过期</span>
        <span v-if="dueStats.due_today" style="margin-left:10px"><b class="today">{{ dueStats.due_today }}</b> 条今天到期</span>
        <span style="flex:1"></span>
        <button class="ghost small-btn" @click="goTodos">去处理 →</button>
      </div>

      <div class="tk-sec">未完成 {{ openTasksL.length }}</div>
      <div v-for="t in openTasksL" :key="t.id" class="tk-row">
        <button class="tk-check" title="完成" @click="taskAct({ action: 'toggle', id: t.id })"></button>
        <div class="tk-main" title="点击打开完整待办页编辑" @click="goTodos">
          <span class="tk-text" :class="{ urg2: t.urgency === 2 }">{{ t.text }}</span>
          <span class="tk-chips">
            <span class="tk-cat" :class="(CATS[t.cat] || [])[1] || 'c-daily'">{{ (CATS[t.cat] || [t.cat])[0] }}</span>
            <span v-if="t.urgency" class="tk-urg">{{ t.urgency === 2 ? "紧急" : "急" }}</span>
            <span v-if="t.due" class="tk-duechip" :class="dueCls(t)">{{ t.due === todayStr ? "今天" : t.due.slice(5) }}</span>
          </span>
        </div>
        <button class="tk-del" title="删除" @click="removeTask(t)">✕</button>
      </div>
      <div v-if="!openTasksL.length" class="muted small" style="padding: 4px 2px">没有未完成待办 🎉</div>

      <div class="tk-sec tk-donehead" @click="doneOpen = !doneOpen">
        已完成 {{ doneTasksL.length }} {{ doneOpen ? "▾" : "▸" }}
      </div>
      <template v-if="doneOpen">
        <div v-for="t in doneTasksL.slice(0, 20)" :key="t.id" class="tk-row done">
          <button class="tk-check on" title="重新打开" @click="taskAct({ action: 'toggle', id: t.id })">✓</button>
          <div class="tk-main" @click="goTodos">
            <span class="tk-text">{{ t.text }}</span>
            <span class="muted small">{{ t.done_at }}</span>
          </div>
          <button class="tk-del" title="删除" @click="removeTask(t)">✕</button>
        </div>
        <div v-if="doneTasksL.length > 20" class="muted small">（其余 {{ doneTasksL.length - 20 }} 条略）</div>
        <div v-if="!doneTasksL.length" class="muted small" style="padding: 4px 2px">还没有已完成的条目</div>
      </template>
    </div>

    <div v-if="view === 'chat' && ctxChars > 40000 && canCompact" class="aic-ctxhint">
      会话较长（约 {{ Math.round(ctxChars / 1000) }}k 字符）——建议点 ⚡ 压缩，AI 记忆保留要点、响应更快
    </div>

    <!-- 对话输入＋斜杠命令菜单 -->
    <div v-if="view === 'chat'" class="aic-input" style="position:relative">
      <div v-if="slashItems.length" class="slash-menu">
        <div class="slash-list">
          <div v-for="(c, i) in slashItems" :key="c.name" class="slash-item" :class="{ on: i === slashIdx }"
               @mousedown.prevent="acceptCmd(c)" @mousemove="slashIdx = i">
            <b>{{ c.name }}</b><span v-if="c.args" class="slash-args">{{ c.args }}</span>
            <span class="slash-desc">{{ c.desc }}</span>
          </div>
        </div>
        <div class="slash-hint">↑↓ 选择 · Tab 补全 · Enter 执行 · Esc 关闭</div>
      </div>
      <textarea ref="inputEl" v-model="input" rows="1" :disabled="running || compacting"
                placeholder="对 AI 说点什么…（/ 召出命令，Enter 发送，Shift+Enter 换行）"
                @keydown.enter="onEnter" @keydown="onKey" @input="autoGrow"></textarea>
      <button class="send-btn" :disabled="running || compacting || !input.trim()" @click="send()">发送</button>
    </div>

    <!-- 待办快捷添加 -->
    <div v-else class="aic-input tk-addbar">
      <div class="tk-cats">
        <button v-for="(v, k) in CATS" :key="k" class="tk-catbtn" :class="[v[1], { on: ntCat === k }]"
                @click="ntCat = k">{{ v[0] }}</button>
      </div>
      <input v-model="ntText" placeholder="记一条待办…（Enter 添加，完整编辑去待办页）"
             @keydown.enter="onTaskEnter" />
      <button class="send-btn" :disabled="!ntText.trim()" @click="addTask">＋</button>
    </div>

    <AISettings :show="aiOpen" @close="aiOpen = false" @saved="checkCfg()" />
  </div>
</template>

<style scoped>
.aic { position: fixed; top: var(--topbar-h, 48px); right: 0; bottom: 0; width: 460px; max-width: 94vw;
  z-index: 150; display: flex; flex-direction: column;
  background: var(--bg-card); border-left: 1px solid var(--border); box-shadow: var(--shadow-2, -8px 0 24px rgba(0,0,0,.12)); }
.aic-head { display: flex; align-items: center; gap: 8px; padding: 10px 14px;
  border-bottom: 1px solid var(--border); font-size: 15px; }
.aic-head .chip { font-size: 11px; }
.aic-body { flex: 1; overflow-y: auto; padding: 14px; display: flex; flex-direction: column; gap: 10px; }

.aic-guide { padding: 10px 12px; border-radius: 10px; font-size: 12.5px; line-height: 1.7;
  background: var(--warn-soft, #ffb02015); color: var(--text-2); display: flex; flex-direction: column; gap: 8px; }

.aic-user { align-self: flex-end; max-width: 86%; padding: 8px 12px; border-radius: 12px 12px 3px 12px;
  background: var(--primary); color: var(--primary-contrast, #fff); font-size: 13px; white-space: pre-wrap; }
.aic-ai { max-width: 100%; padding: 2px 0; font-size: 13.5px; line-height: 1.75; }
.aic-ai :deep(h1), .aic-ai :deep(h2), .aic-ai :deep(h3) { font-size: 14.5px; margin: 10px 0 6px; }
.aic-ai :deep(p) { margin: 6px 0; }
.aic-ai :deep(ul), .aic-ai :deep(ol) { padding-left: 20px; margin: 6px 0; }
.aic-ai :deep(code) { background: var(--bg-inset, #00000008); border-radius: 4px; padding: 1px 5px; font-size: 12px; }
.aic-ai :deep(table) { border-collapse: collapse; font-size: 12px; margin: 6px 0; }
.aic-ai :deep(th), .aic-ai :deep(td) { border: 1px solid var(--border); padding: 3px 8px; }

.aic-tool { border: 1px solid var(--border); border-radius: 10px; background: var(--bg); overflow: hidden; cursor: pointer; }
.aic-tool.bad { border-color: color-mix(in srgb, #d04 40%, var(--border)); }
.t-head { display: flex; align-items: center; gap: 6px; padding: 6px 10px;
  font-size: 12px; color: var(--text-2); flex-wrap: wrap; }
.aic-tool:hover .t-head { color: var(--text); }
.t-args { color: var(--text-3); font-family: inherit; }
.t-st { font-weight: 700; }
.t-say { color: var(--primary); }
.aic-tool pre { margin: 0; padding: 8px 10px; max-height: 220px; overflow: auto; font-size: 11.5px;
  border-top: 1px solid var(--border); white-space: pre-wrap; word-break: break-all; color: var(--text-2); }

/* 会话摘要卡 */
.aic-sum { border: 1px dashed var(--border-strong, var(--border)); border-radius: 10px;
  background: var(--bg-inset, transparent); cursor: pointer; overflow: hidden; }
.aic-sum pre { margin: 0; padding: 8px 10px; max-height: 260px; overflow: auto; font-size: 11.5px;
  border-top: 1px dashed var(--border); white-space: pre-wrap; word-break: break-all; color: var(--text-2); }

/* 会话列表浮层 */
.aic-sess { position: absolute; top: 46px; right: 10px; left: 10px; max-height: 55%; z-index: 5;
  background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px;
  box-shadow: var(--shadow-2, 0 8px 24px rgba(0,0,0,.15)); display: flex; flex-direction: column; overflow: hidden; }
.sess-head { display: flex; align-items: center; gap: 8px; padding: 8px 12px;
  border-bottom: 1px solid var(--border); font-size: 13px; }
.sess-list { overflow-y: auto; padding: 6px; }
.sess-item { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-radius: 9px;
  cursor: pointer; font-size: 13px; }
.sess-item:hover { background: var(--bg-hover, var(--bg)); }
.sess-item.on { background: var(--primary-soft); }
.si-line { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.si-title { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.si-del { border: none; background: transparent; cursor: pointer; font-size: 13px;
  color: var(--text-3); padding: 4px 6px; border-radius: 7px; }
.si-del:hover { color: var(--danger, #d04); background: color-mix(in srgb, #d04 10%, transparent); }
.small-btn { padding: 3px 9px; font-size: 12px; }
.ghost.on { color: var(--primary); border-color: var(--primary); }

/* 上下文长度提示 */
.aic-ctxhint { margin: 0 14px 6px; padding: 6px 10px; border-radius: 8px; font-size: 12px;
  background: var(--warn-soft, #ffb02012); color: var(--text-2); }

.aic-pend { border: 1px solid color-mix(in srgb, var(--warn, #e6a700) 55%, var(--border));
  border-radius: 12px; padding: 10px 12px; background: var(--warn-soft, #ffb02010); font-size: 13px;
  display: flex; flex-direction: column; gap: 6px; }
.p-title { font-weight: 700; font-size: 13px; }
.p-say { color: var(--text-2); font-size: 12.5px; }
.p-btns { display: flex; gap: 8px; margin-top: 4px; }
.ok-btn, .no-btn, .send-btn { border: none; border-radius: 9px; padding: 7px 16px; font-size: 13px; cursor: pointer; }
.ok-btn { background: var(--ok, #4a8); color: #fff; }
.no-btn { background: transparent; color: var(--danger, #d04); border: 1px solid var(--danger, #d04); }
.ok-btn:hover { filter: brightness(1.07); }
.no-btn:hover { background: color-mix(in srgb, #d04 10%, transparent); }

.aic-sort { border: 1px solid var(--border); border-radius: 12px; padding: 10px 12px;
  background: var(--bg); font-size: 12.5px; display: flex; flex-direction: column; gap: 5px; }
.s-job { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; }
.s-title { font-weight: 600; }
.s-topic { color: var(--ok, #4a8); font-size: 12px; }
.s-err { color: var(--danger, #d04); font-size: 12px; width: 100%; }

.aic-busy { font-size: 12.5px; color: var(--text-3); font-style: italic; }
.aic-err { font-size: 12.5px; color: var(--danger, #d04); padding: 8px 12px; border-radius: 8px;
  background: color-mix(in srgb, #d04 8%, transparent); word-break: break-all; }

.aic-chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
.aic-chip { padding: 7px 12px; font-size: 12.5px; cursor: pointer; color: var(--text-2);
  border: 1px solid var(--border); border-radius: 999px; background: var(--bg); }
.aic-chip:hover { color: var(--primary); border-color: var(--primary); }

.aic-input { display: flex; gap: 8px; align-items: flex-end; padding: 10px 14px;
  border-top: 1px solid var(--border); }
.aic-input textarea { flex: 1; resize: none; border: 1px solid var(--border); border-radius: 10px;
  background: var(--bg); color: var(--text); padding: 8px 11px; font-size: 13px; font-family: inherit;
  line-height: 1.6; max-height: 140px; }
.aic-input textarea:focus { border-color: var(--primary); outline: none; }
.send-btn { background: var(--primary); color: #fff; }
.send-btn:disabled, .aic-input textarea:disabled { opacity: .5; cursor: default; }

.ghost { background: transparent; color: var(--text-2); border: 1px solid var(--border);
  border-radius: 9px; padding: 5px 10px; font-size: 13px; cursor: pointer; }
.ghost:hover { color: var(--primary); border-color: var(--primary); }
.chip { font-size: 11.5px; border-radius: 999px; padding: 2px 9px; white-space: nowrap;
  background: var(--bg); color: var(--text-2); border: 1px solid var(--border); }
.muted { color: var(--text-3); }

/* ---- 抽屉双标签（对话/待办）---- */
.aic-tabs { display: flex; gap: 2px; background: var(--bg-inset, var(--bg)); border-radius: 10px; padding: 2px; }
.aic-tabs button { border: none; background: transparent; color: var(--text-2); font-size: 13px;
  padding: 5px 12px; border-radius: 8px; cursor: pointer; display: flex; align-items: center; gap: 5px; }
.aic-tabs button.on { background: var(--bg-card); color: var(--primary); font-weight: 700;
  box-shadow: var(--shadow-1, 0 1px 4px rgba(0,0,0,.1)); }
.tk-badge { background: var(--danger, #d04); color: #fff; font-size: 10.5px; border-radius: 999px;
  min-width: 17px; height: 17px; line-height: 17px; text-align: center; padding: 0 4px; }

/* ---- 待办侧栏视图 ---- */
.aic-tasks { gap: 6px; }
.tk-duebar { display: flex; align-items: center; font-size: 12.5px; padding: 7px 10px; border-radius: 9px;
  background: var(--warn-soft, #ffb02015); color: var(--text-2); }
.tk-duebar .over { color: var(--danger, #d04); }
.tk-duebar .today { color: var(--warn, #c07800); }
.tk-sec { font-size: 12px; color: var(--text-3); margin-top: 6px; }
.tk-donehead { cursor: pointer; user-select: none; }
.tk-donehead:hover { color: var(--text-1, var(--text)); }
.tk-row { display: flex; align-items: flex-start; gap: 8px; padding: 6px 6px; border-radius: 9px; }
.tk-row:hover { background: var(--bg-hover, var(--bg)); }
.tk-row.done .tk-text { color: var(--text-3); text-decoration: line-through; }
.tk-check { width: 17px; height: 17px; min-width: 17px; margin-top: 2px; border-radius: 5px; cursor: pointer;
  border: 1.5px solid var(--border-strong, var(--border)); background: transparent; color: #fff;
  font-size: 11px; line-height: 1; display: flex; align-items: center; justify-content: center; }
.tk-check:hover { border-color: var(--ok, #4a8); }
.tk-check.on { background: var(--ok, #4a8); border-color: var(--ok, #4a8); }
.tk-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; cursor: pointer; }
.tk-text { font-size: 13px; line-height: 1.5; word-break: break-word; }
.tk-text.urg2 { font-weight: 700; }
.tk-chips { display: flex; gap: 5px; flex-wrap: wrap; }
.tk-cat { font-size: 10.5px; border-radius: 5px; padding: 1px 6px; color: #fff; }
.c-daily { background: #3a7bd5; }
.c-research { background: #8250c0; }
.c-meeting { background: #c07800; }
.tk-urg { font-size: 10.5px; border-radius: 5px; padding: 1px 6px; background: var(--danger, #d04); color: #fff; }
.tk-duechip { font-size: 10.5px; border-radius: 5px; padding: 1px 6px;
  background: var(--bg-inset, var(--bg)); color: var(--text-3); border: 1px solid var(--border); }
.tk-duechip.today { color: var(--warn, #c07800); border-color: var(--warn, #c07800); }
.tk-duechip.over { color: var(--danger, #d04); border-color: var(--danger, #d04); font-weight: 700; }
.tk-del { border: none; background: transparent; cursor: pointer; color: var(--text-3);
  font-size: 12px; padding: 3px 6px; border-radius: 6px; visibility: hidden; }
.tk-row:hover .tk-del { visibility: visible; }
.tk-del:hover { color: var(--danger, #d04); background: color-mix(in srgb, #d04 10%, transparent); }

/* 待办快捷添加条 */
.tk-addbar { flex-wrap: wrap; }
.tk-addbar input { flex: 1; min-width: 150px; border: 1px solid var(--border); border-radius: 10px;
  background: var(--bg); color: var(--text); padding: 8px 11px; font-size: 13px; font-family: inherit; }
.tk-addbar input:focus { border-color: var(--primary); outline: none; }
.tk-cats { display: flex; gap: 5px; width: 100%; }
.tk-catbtn { border: 1px solid var(--border); background: transparent; color: var(--text-2);
  font-size: 11.5px; border-radius: 999px; padding: 2px 11px; cursor: pointer; }
.tk-catbtn.on { color: #fff; font-weight: 700; }
.tk-catbtn.c-daily.on { background: #3a7bd5; border-color: #3a7bd5; }
.tk-catbtn.c-research.on { background: #8250c0; border-color: #8250c0; }
.tk-catbtn.c-meeting.on { background: #c07800; border-color: #c07800; }

/* ---- 斜杠命令菜单 ---- */
.slash-menu { position: absolute; bottom: calc(100% + 6px); left: 0; right: 0; z-index: 20;
  background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px; overflow: hidden;
  box-shadow: var(--shadow-2, 0 8px 24px rgba(0,0,0,.18)); max-height: 300px;
  display: flex; flex-direction: column; }
.slash-list { overflow-y: auto; }   /* 只滚命令区；提示条钉底不被卷走 */
.slash-item { display: flex; align-items: baseline; gap: 8px; padding: 7px 12px; font-size: 12.5px; cursor: pointer; }
.slash-item.on { background: var(--primary-soft, var(--bg-hover, var(--bg))); }
.slash-item b { color: var(--primary); white-space: nowrap; }
.slash-args { color: var(--text-3); font-size: 11.5px; white-space: nowrap; }
.slash-desc { color: var(--text-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; }
.slash-hint { padding: 5px 12px; font-size: 11px; color: var(--text-3);
  border-top: 1px solid var(--border); background: var(--bg-inset, var(--bg)); }
</style>
