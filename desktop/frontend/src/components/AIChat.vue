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
const compacting = ref(false)
const running = ref(false)
const activity = ref("")     // 后端报告的"此刻在干什么"（思考/执行某工具/等待/等确认）
// 流式快照（2026-11-24）：后端 /api/ai/live 每 350ms 给一次累积文本。
// 思考与正文分开——DeepSeek 默认开思考，看不到它就会误以为软件卡了。
const live = reactive({ on: false, text: "", reasoning: "", seq: 0 })
const thinkOpen = ref(true)
const liveTail = computed(() => {
  const t = live.reasoning || ""
  return t.length > 700 ? "…" + t.slice(-700) : t
})
const pending = ref(null)     // 写工具待确认 {name, args, say}
const turnError = ref("")
const sort = ref(null)        // 梳理批次状态（进度卡）
const input = ref("")
const sendErr = ref("")
const bodyEl = ref(null)
const inputEl = ref(null)
const aiOpen = ref(false)     // AI 设置弹层

// ---- 斜杠命令菜单（2026-11-13，zcode 式；命令清单来自后端 COMMANDS，加命令免改前端）----
const cmds = ref([])
const slashIdx = ref(0)
const slashDismiss = ref(false)
// ---- 自动化任务（2026-11-13）：顶部一行快捷按钮＋管理面板 ----
const macros = ref([])
const macroOpen = ref(false)   // 管理面板（编辑/新建）开合；执行按钮常驻顶行
const macroForm = ref({ id: "", name: "", prompt: "" })   // id 非空 = 编辑态
const macroBusy = ref(false)
// ---- 完全访问模式（2026-11-13）：写工具免逐条确认，护栏不变 ----
const fullAccess = ref(false)
// ---- 模型下拉：所有已保存厂商分组；选项值同时绑定 profile 与模型 ----
const modelOptions = ref([])
function modelKey(profileId, modelName) { return JSON.stringify([profileId || "", modelName || ""]) }
const selectedModelKey = computed(() => modelKey(state.aiCfg?.profile_id, state.aiCfg?.model || model.value))
const modelGroups = computed(() => {
  const profilesByVendor = {}
  for (const o of modelOptions.value) {
    const ids = profilesByVendor[o.vendor] || (profilesByVendor[o.vendor] = new Set())
    ids.add(o.profile_id)
  }
  const groups = []
  for (const o of modelOptions.value) {
    let g = groups.find(x => x.vendor === o.vendor)
    if (!g) { g = { vendor: o.vendor, items: [] }; groups.push(g) }
    const distinguish = profilesByVendor[o.vendor]?.size > 1
    g.items.push({ ...o, text: distinguish ? `${o.label} · ${o.model}` : o.model })
  }
  return groups
})
const modelSwitchBusy = computed(() => running.value || compacting.value || !!sort.value?.running)
async function fetchModels() {
  try {
    const d = await apiGet("/api/ai/models")
    const options = []
    for (const g of d.groups || []) {
      for (const m of g.models || []) {
        options.push({ key: modelKey(g.id, m), profile_id: g.id, model: m,
                       vendor: g.vendor || "自定义", label: g.label || g.vendor || "自定义连接" })
      }
    }
    modelOptions.value = options
    if (d.current && state.aiCfg) {
      state.aiCfg.model = d.current
      state.aiCfg.profile_id = d.profile_id || state.aiCfg.profile_id
    }
  } catch { /* 网络失败时保留已显示的持久化目录 */ }
}
async function onModelChange(e) {
  const selected = modelOptions.value.find(o => o.key === e.target.value)
  if (!selected) return
  try {
    const d = await apiPost("/api/ai/model", { profile_id: selected.profile_id, model: selected.model })
    if (state.aiCfg && d.cfg) state.aiCfg = d.cfg
    await checkCfg()
  } catch (err) {
    sendErr.value = err.message
    await checkCfg()   // 失败时回滚到服务端真实选择
  }
}

const configured = ref(false)
const model = ref("")
async function checkCfg() {
  await fetchAiCfg()
  configured.value = !!state.aiCfg?.configured
  model.value = state.aiCfg?.model || ""
}
async function onAiSaved() {
  await checkCfg()
  await fetchModels()   // 换服务商后立刻刷新底部下拉，不必关掉重开 AI 助手
}

// ---- 拉取与轮询：抽屉开着或回合进行中才轮询 ----
let timer = null
let liveTimer = null
function apply(d) {
  msgs.value = d.messages || []
  sessions.value = d.sessions || []
  activeId.value = d.active || ""
  const wasRunning = running.value
  running.value = !!d.running
  compacting.value = !!d.compacting
  if (running.value && !wasRunning) turnStart.value = Date.now()
  activity.value = d.activity || ""
  pending.value = (d.pending && d.pending.name) ? d.pending : null   // 空对象不当 pending（确认卡常驻教训）
  turnError.value = d.turn_error || ""
  sort.value = d.sort || null
  cmds.value = d.commands || []
  macros.value = d.macros || []
  fullAccess.value = !!d.full_access
}

// 进展指示：正在干什么 + 已耗时（缓解"看起来卡死"的等待感）
// 优先用后端的 activity（2026-11-23：思考/执行工具/等待中/等确认——长任务不再只剩一个"处理中"）
const busyLabel = computed(() => {
  if (!running.value) return ""
  const s = turnStart.value ? Math.round((nowTick.value - turnStart.value) / 1000) : 0
  if (activity.value) return `AI ${activity.value}（已用 ${s}s）`
  const last = msgs.value[msgs.value.length - 1]
  const doing = last && last.role === "tool"
    ? `刚完成 ${last.name}，正在思考…`
    : (last && last.role === "assistant" ? "正在调用工具…" : "正在思考…")
  return `AI 处理中：${doing}（已用 ${s}s）`
})
async function refresh() {
  try { apply(await apiGet("/api/ai/chat")) } catch (e) { /* 后端短暂不在容忍 */ }
}
async function poll() {
  nowTick.value = Date.now()   // 驱动 busyLabel 秒数跳动
  await refresh()
  pollLive()
  if (!running.value && !pending.value && !state.aiChat.open) stopPoll()
}
// 流式快照：seq 没变就什么都不做（避免每 350ms 白重建一次 DOM）
async function pollLive() {
  if (!running.value) {
    if (live.on) { live.on = false; live.text = ""; live.reasoning = ""; live.seq = 0 }
    return
  }
  try {
    const d = await apiGet("/api/ai/live")
    if ((d.seq || 0) === live.seq) return
    live.seq = d.seq || 0
    live.on = !!d.live
    live.text = d.content || ""
    live.reasoning = d.reasoning || ""
  } catch (e) { /* 轮询失败静默，下一拍再试 */ }
}
function startPoll() {
  if (!timer) timer = setInterval(poll, 1200)
  if (!liveTimer) liveTimer = setInterval(pollLive, 350)
}
function stopPoll() {
  if (timer) { clearInterval(timer); timer = null }
  if (liveTimer) { clearInterval(liveTimer); liveTimer = null }
  if (live.on) { live.on = false; live.text = ""; live.reasoning = ""; live.seq = 0 }
}

watch(() => state.aiChat.open, v => {
  if (v) { checkCfg(); refresh(); fetchModels(); startPoll() }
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

onMounted(async () => { loadMarked().catch(() => {}); consumePre() })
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
  if (!cmds.value.length) return []   // 旧后端无命令清单：显示降级提示条（见模板）而非空菜单
  const q = t.toLowerCase()
  const hit = cmds.value.filter(c => c.name.toLowerCase().startsWith(q))
  return hit.length ? hit : cmds.value.filter(c => c.name.toLowerCase().includes(q.slice(1)))
})
const slashDead = computed(() => input.value.startsWith("/") && !input.value.includes(" ")
  && !slashDismiss.value && !running.value && !compacting.value && !cmds.value.length)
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
  if (!t.startsWith("/") && !configured.value) {
    aiOpen.value = true; macroOpen.value = false   // 弹设置时关管理面板，避免双层叠加
    sendErr.value = "请先配置 AI（Base URL / Key / 模型）"
    return
  }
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
async function stopTurn() {   // 停止当前回合（Zcode 式中断；在途的模型请求返回后才真正停下）
  try { apply(await apiPost("/api/ai/chat/stop", {})) } catch (e) { sendErr.value = e.message }
}

// ---- 会话管理（harness 化，2026-11-11）----
async function newSession() {
  if (running.value || compacting.value) return
  try {
    apply(await apiPost("/api/ai/chat/new", {}))
    openMapRebuild()
  } catch (e) { sendErr.value = e.message }
}
async function switchSession(s) {
  if (running.value || compacting.value) return
  try {
    apply(await apiPost("/api/ai/chat/switch", { id: s.id }))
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

// ---- 自动化任务：一键执行 / 新建 / 编辑 / 删除 ----
function runMacro(m) {
  if (running.value || compacting.value) return
  send(m.prompt)   // 走正常发送：AI 按提示词自主调工具
}
async function toggleFullAccess() {
  try { apply(await apiPost("/api/ai/chat/mode", { full_access: !fullAccess.value })) }
  catch (e) { sendErr.value = e.message }
}
function editMacro(m) {
  macroForm.value = { id: m.id, name: m.name, prompt: m.prompt }
}
async function saveMacro() {
  const f = macroForm.value
  if (!f.name.trim() || !f.prompt.trim()) { sendErr.value = "任务名与提示词都要填"; return }
  macroBusy.value = true
  try {
    apply(await apiPost("/api/ai/chat/macro", { action: "save", id: f.id, name: f.name.trim(), prompt: f.prompt.trim() }))
    macroForm.value = { id: "", name: "", prompt: "" }
  } catch (e) { sendErr.value = e.message }
  finally { macroBusy.value = false }
}
async function removeMacro(m) {
  if (!confirm(`删除自动化任务「${m.name}」？`)) return
  try { apply(await apiPost("/api/ai/chat/macro", { action: "remove", id: m.id })) }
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
      <b>✨ AI 文献库助手</b>
      <span style="flex:1"></span>
      <button class="ghost" title="AI 设置（Base URL / Key / 模型全集）" @click="aiOpen = true">🤖</button>
      <button class="ghost" title="关闭" @click="state.aiChat.open = false">✕</button>
    </div>

    <div class="aic-main">
      <div class="aic-chatcol">
    <div ref="bodyEl" class="aic-body">
      <!-- 未配置引导 -->
      <div v-if="!configured && !macroOpen" class="aic-guide">
        还没有配置 AI。点右上 🤖 填入 OpenAI 兼容 API（智谱 Coding 订阅 / OpenAI / DeepSeek / 本地 Ollama），
        Key 只存本机。<button class="ghost" @click="aiOpen = true">打开设置</button>
      </div>

      <!-- 消息流 -->
      <div v-for="(m, i) in rendered" :key="i">
        <div v-if="m.role === 'user'" class="aic-user">{{ m.content }}</div>
        <template v-else-if="m.role === 'assistant'">
          <!-- 思考过程（随消息留存，可展开回看） -->
          <div v-if="m.reasoning" class="aic-think">
            <div class="t-head" @click="openMap['r' + i] = !openMap['r' + i]">
              <span class="t-ic">💭</span><b>思考过程</b>
              <span class="muted small">{{ openMap['r' + i] ? "收起" : "展开" }}（{{ m.reasoning.length }} 字）</span>
            </div>
            <pre v-show="openMap['r' + i]">{{ m.reasoning }}</pre>
          </div>
          <div class="aic-ai md" v-html="m.html"></div>
        </template>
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

      <!-- 流式进行中：正在吐的思考与正文（回合结束后由正式消息接替） -->
      <div v-if="running && live.reasoning && !live.text" class="aic-think live">
        <div class="t-head" @click="thinkOpen = !thinkOpen">
          <span class="t-ic">💭</span><b>思考中</b>
          <span class="muted small">{{ thinkOpen ? "收起" : "展开" }}</span>
        </div>
        <pre v-show="thinkOpen" class="live-think">{{ liveTail }}</pre>
      </div>
      <div v-if="running && live.text" class="aic-ai md aic-live">
        <div class="live-tag">正在生成…</div>
        <div class="live-body">{{ live.text }}</div>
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

      <div v-if="running" class="aic-busy">
        <span>{{ busyLabel }}</span>
        <button class="stop-btn" title="停止当前回合（已完成的操作保留）" @click="stopTurn">■ 停止</button>
      </div>
      <div v-if="turnError" class="aic-err">⚠ {{ turnError }}</div>
      <div v-if="sendErr" class="aic-err">⚠ {{ sendErr }}</div>

      <!-- 空会话快捷提问 -->
      <div v-if="!msgs.length && configured" class="aic-chips">
        <button v-for="c in CHIPS" :key="c" class="aic-chip" @click="send(c)">{{ c }}</button>
      </div>
    </div>

      <div v-if="ctxChars > 40000 && canCompact" class="aic-ctxhint">
        会话较长（约 {{ Math.round(ctxChars / 1000) }}k 字符）——建议点 ⚡ 压缩
      </div>
      </div>

    <!-- 右侧窄栏（Zcode 式，对话右侧）：任务上 / 会话下 -->
    <div class="aic-side">
      <div class="side-sec side-tasks">
        <div class="side-head">
          <b>▶ 任务</b>
          <span style="flex:1"></span>
          <button class="side-act" title="新建/编辑自动化任务" @click="macroOpen = !macroOpen">{{ macroOpen ? "✕" : "＋" }}</button>
        </div>
        <div class="side-scroll">
          <button v-for="m in macros" :key="m.id" class="side-task" :disabled="running || compacting"
                  :title="m.prompt" @click="runMacro(m)">{{ m.builtin ? "📌" : "▶" }} {{ m.name }}</button>
          <div v-if="!macros.length" class="muted small side-empty">无任务</div>
        </div>
      </div>
      <div class="side-sec side-sess">
        <div class="side-head">
          <b>🗂 会话</b>
          <span style="flex:1"></span>
          <button class="side-act" title="新建会话" :disabled="running || compacting" @click="newSession">＋</button>
          <button class="side-act" :title="canCompact ? '压缩当前会话' : '消息 ≥6 条后可压缩'"
                  :disabled="!canCompact" @click="doCompact">{{ compacting ? "…" : "⚡" }}</button>
        </div>
        <div class="side-scroll">
          <div v-for="s2 in sessions" :key="s2.id" class="side-sessitem" :class="{ on: s2.id === activeId }"
               :title="s2.title + '（' + s2.count + ' 条 · ' + s2.updated + '）'" @click="switchSession(s2)">
            <span class="ss-title">{{ s2.title }}</span>
            <button class="si-del" title="删除会话" :disabled="running || compacting"
                    @click.stop="deleteSession(s2)">🗑</button>
          </div>
          <div v-if="!sessions.length" class="muted small side-empty">暂无会话</div>
        </div>
      </div>
    </div>
    </div>

    <!-- 任务管理浮层（窄栏 ／ 编辑唤起，覆盖在对话区上） -->
    <div v-if="macroOpen" class="macro-manage">
      <div class="sess-list">
        <div v-for="m in macros" :key="m.id" class="macro-item">
          <div class="si-line">
            <b class="si-title">{{ m.builtin ? "📌 " : "" }}{{ m.name }}</b>
            <span class="muted small macro-prev">{{ m.prompt.replace(/\n/g, " ").slice(0, 60) }}…</span>
          </div>
          <div class="macro-btns">
            <button class="ghost small-btn macro-run" :disabled="running || compacting" @click="runMacro(m)">▶ 执行</button>
            <button class="ghost small-btn" title="编辑提示词" @click="editMacro(m)">✎</button>
            <button v-if="!m.builtin" class="si-del" title="删除" @click="removeMacro(m)">🗑</button>
          </div>
        </div>
      </div>
      <div class="macro-form">
        <div class="muted small">{{ macroForm.id ? "编辑任务" : "新建任务" }}</div>
        <input v-model="macroForm.name" class="inp macro-name" placeholder="任务名（如：整理收件箱）" />
        <textarea v-model="macroForm.prompt" class="inp macro-prompt" rows="2"
                  placeholder="提示词：让 AI 做什么、按什么步骤（可引用工具，如先 list_inbox 再 sort_inbox）"></textarea>
        <div class="macro-form-btns">
          <button v-if="macroForm.id" class="ghost small-btn" @click="macroForm = { id: '', name: '', prompt: '' }">取消编辑</button>
          <button class="btn small-btn" :disabled="macroBusy || !macroForm.name.trim() || !macroForm.prompt.trim()"
                  @click="saveMacro">{{ macroForm.id ? "保存修改" : "＋ 保存任务" }}</button>
        </div>
      </div>
    </div>

    <!-- 对话输入＋斜杠命令菜单（底部控件行：完全访问/模型，Zcode 式） -->
    <div class="aic-inputwrap">
    <div class="aic-input" style="position:relative">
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
      <div v-else-if="slashDead" class="slash-dead">命令菜单不可用：软件还是旧代码，请完全退出后重新启动</div>
      <textarea ref="inputEl" v-model="input" rows="1" :disabled="running || compacting"
                placeholder="对 AI 说点什么…（/ 命令，Enter 发送）"
                @keydown.enter="onEnter" @keydown="onKey" @input="autoGrow"></textarea>
      <button class="send-btn" :class="{ working: running || compacting }"
              :disabled="running || compacting || !input.trim()" :aria-busy="running || compacting"
              :title="compacting ? '正在压缩会话…' : (running ? `AI ${activity || '正在处理…'}` : '发送')"
              @click="send()">
        <span v-if="running || compacting" class="send-working">
          <span class="send-spinner" aria-hidden="true"></span>{{ compacting ? "压缩中" : "处理中" }}
        </span>
        <span v-else>发送</span>
      </button>
    </div>
    <div class="aic-controls">
      <button class="ctrl-btn" :class="{ fa: fullAccess }"
              :title="fullAccess ? '完全访问已开：写操作直接执行（护栏不变）——点击恢复逐条确认' : '开启完全访问：写操作免逐条确认直接执行（工具白名单/库内路径约束不变）'"
              @click="toggleFullAccess">{{ fullAccess ? "🔓 完全访问" : "🔒 逐条确认" }}</button>
      <select class="ctrl-sel" :value="selectedModelKey" :disabled="modelSwitchBusy"
              :title="modelSwitchBusy ? 'AI 回合或梳理批次运行中，完成后才能切换厂商/模型' : '按厂商切换已保存的连接与模型'"
              @change="onModelChange">
        <option v-if="!modelOptions.some(o => o.key === selectedModelKey)" :value="selectedModelKey">
          {{ state.aiCfg?.model || model || "未设置模型" }}
        </option>
        <optgroup v-for="g in modelGroups" :key="g.vendor" :label="g.vendor">
          <option v-for="o in g.items" :key="o.key" :value="o.key">{{ o.text }}</option>
        </optgroup>
      </select>
    </div>
    </div>

    <AISettings :show="aiOpen" @close="aiOpen = false" @saved="onAiSaved" />
  </div>
</template>

<style scoped>
.aic { position: fixed; top: var(--topbar-h, 48px); right: 0; bottom: 0; width: 580px; max-width: 96vw; overflow: hidden;
  z-index: 150; display: flex; flex-direction: column;
  background: var(--bg-card); border-left: 1px solid var(--border); box-shadow: var(--shadow-2, -8px 0 24px rgba(0,0,0,.12)); }
.aic-head { flex-shrink: 0; display: flex; align-items: center; gap: 8px; padding: 10px 14px;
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

/* 思考过程（2026-11-24）：灰底斜体小块，默认折叠，展开可滚动 */
.aic-think { border: 1px solid var(--border); border-radius: 10px; overflow: hidden;
  background: color-mix(in srgb, var(--text-3) 6%, transparent); }
.aic-think .t-head { cursor: pointer; font-size: 12px; }
.aic-think pre { margin: 0; padding: 8px 10px; max-height: 240px; overflow: auto; font-size: 11.5px;
  border-top: 1px solid var(--border); white-space: pre-wrap; word-break: break-word;
  color: var(--text-3); font-style: italic; line-height: 1.6; }
.aic-think.live .t-head { cursor: default; }
.aic-think .live-think { max-height: 160px; }

/* 流式正文气泡：先给个"正在生成"标，逐字增长时不做 markdown 解析（省帧） */
.aic-live { position: relative; opacity: .96; }
.aic-live .live-tag { font-size: 11px; color: var(--text-3); margin-bottom: 4px; }
.aic-live .live-body { white-space: pre-wrap; word-break: break-word; }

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

.aic-busy { font-size: 12.5px; color: var(--text-3); font-style: italic; display: flex; align-items: center; gap: 10px; }
.stop-btn { border: 1px solid var(--border); background: var(--bg); color: var(--text-2); font-style: normal;
  font-size: 11.5px; border-radius: 999px; padding: 2px 10px; cursor: pointer; font-family: inherit; flex-shrink: 0; }
.stop-btn:hover { color: var(--danger, #d04); border-color: var(--danger, #d04); }
.aic-err { font-size: 12.5px; color: var(--danger, #d04); padding: 8px 12px; border-radius: 8px;
  background: color-mix(in srgb, #d04 8%, transparent); word-break: break-all; }

.aic-chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
.aic-chip { padding: 7px 12px; font-size: 12.5px; cursor: pointer; color: var(--text-2);
  border: 1px solid var(--border); border-radius: 999px; background: var(--bg); }
.aic-chip:hover { color: var(--primary); border-color: var(--primary); }

.aic-input { flex-shrink: 0; display: flex; gap: 8px; align-items: flex-end; padding: 10px 14px;
  border-top: 1px solid var(--border); }
.aic-input textarea { flex: 1; resize: none; border: 1px solid var(--border); border-radius: 10px;
  background: var(--bg); color: var(--text); padding: 8px 11px; font-size: 13px; font-family: inherit;
  line-height: 1.6; max-height: 140px; }
.aic-input textarea:focus { border-color: var(--primary); outline: none; }
.send-btn { background: var(--primary); color: #fff; min-width: 74px; min-height: 34px; }
.send-btn:disabled, .aic-input textarea:disabled { opacity: .5; cursor: default; }
.send-btn.working:disabled { opacity: .9; display: inline-flex; align-items: center; justify-content: center; }
.send-working { display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; }
.send-spinner { width: 14px; height: 14px; border: 2px solid rgba(255,255,255,.45); border-top-color: #fff;
  border-radius: 50%; animation: ai-send-spin .8s linear infinite; }
@keyframes ai-send-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .send-spinner { animation-duration: 1.8s; } }

.ghost { background: transparent; color: var(--text-2); border: 1px solid var(--border);
  border-radius: 9px; padding: 5px 10px; font-size: 13px; cursor: pointer; }
.ghost:hover { color: var(--primary); border-color: var(--primary); }
.chip { font-size: 11.5px; border-radius: 999px; padding: 2px 9px; white-space: nowrap;
  background: var(--bg); color: var(--text-2); border: 1px solid var(--border); }
.muted { color: var(--text-3); }

/* ---- Zcode 式双栏布局（2026-11-13 定版）：对话主区＋右侧窄栏 ---- */
.aic-main { flex: 1; min-height: 0; display: flex; }
.aic-chatcol { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.aic-body { flex: 1; min-height: 40px; }
.aic-side { flex: 0 0 150px; display: flex; flex-direction: column;
  border-left: 1px solid var(--border); background: var(--bg-inset, var(--bg)); overflow: hidden; }
.side-sec { display: flex; flex-direction: column; min-height: 0; }
.side-tasks { flex: 0 0 auto; max-height: 45%; border-bottom: 1px solid var(--border); }
.side-sess { flex: 1; }
.side-head { display: flex; align-items: center; gap: 4px; padding: 7px 8px; font-size: 12px;
  color: var(--text-2); border-bottom: 1px solid var(--border); flex-shrink: 0; }
.side-act { border: none; background: transparent; color: var(--text-3); cursor: pointer;
  font-size: 12px; padding: 2px 5px; border-radius: 5px; }
.side-act:hover:not(:disabled) { color: var(--primary); background: var(--bg-hover, var(--bg)); }
.side-scroll { overflow-y: auto; padding: 5px; display: flex; flex-direction: column; gap: 4px; }
.side-task { text-align: left; border: 1px solid var(--border); background: var(--bg-card);
  color: var(--text-2); font-size: 12px; border-radius: 8px; padding: 5px 8px; cursor: pointer;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-family: inherit; }
.side-task:hover:not(:disabled) { color: var(--primary); border-color: var(--primary); }
.side-task:disabled { opacity: .5; cursor: default; }
.side-sessitem { display: flex; align-items: center; gap: 3px; padding: 6px 7px; border-radius: 8px;
  cursor: pointer; font-size: 12px; }
.side-sessitem:hover { background: var(--bg-hover, var(--bg)); }
.side-sessitem.on { background: var(--primary-soft); }
.ss-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.side-empty { padding: 6px 4px; }

/* 任务管理浮层（对话区上方叠加） */
.macro-manage { position: absolute; top: 52px; right: 160px; width: 330px; max-width: calc(100% - 180px);
  z-index: 30; background: var(--bg-card); border: 1px solid var(--border); border-radius: 12px;
  box-shadow: var(--shadow-2, 0 8px 24px rgba(0,0,0,.25)); max-height: min(420px, 70vh);
  display: flex; flex-direction: column; overflow: hidden; }
.macro-manage .sess-list { max-height: 14vh; overflow-y: auto; padding: 6px 10px; }

/* 输入区＋底部控件行（完全访问/模型） */
.aic-inputwrap { flex-shrink: 0; border-top: 1px solid var(--border); }
.aic-inputwrap .aic-input { border-top: none; }
.aic-controls { display: flex; align-items: center; gap: 8px; padding: 0 14px 10px; flex-wrap: wrap; }
.ctrl-btn { border: 1px solid var(--border); background: var(--bg); color: var(--text-2);
  font-size: 12px; border-radius: 999px; padding: 3px 11px; cursor: pointer; font-family: inherit; }
.ctrl-btn:hover { color: var(--primary); border-color: var(--primary); }
.ctrl-btn.fa { color: var(--ok, #4a8); border-color: var(--ok, #4a8); font-weight: 700; }
.ctrl-sel { border: 1px solid var(--border); background: var(--bg); color: var(--text-2);
  font-size: 12px; border-radius: 999px; padding: 3px 8px; max-width: 220px; font-family: inherit; }
.ctrl-sel:hover { border-color: var(--primary); }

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
.slash-dead { position: absolute; bottom: calc(100% + 6px); left: 0; right: 0; z-index: 20;
  padding: 8px 12px; border-radius: 10px; font-size: 12px;
  background: var(--warn-soft, #ffb02015); color: var(--text-2);
  border: 1px solid color-mix(in srgb, var(--warn, #e6a700) 40%, var(--border)); }

/* ---- 自动化任务条目（复用）---- */
.macro-item { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-radius: 9px; }
.macro-item:hover { background: var(--bg-hover, var(--bg)); }
.macro-prev { font-size: 11.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.macro-btns { display: flex; align-items: center; gap: 4px; flex-shrink: 0; }
.macro-run { color: var(--primary); border-color: var(--primary); font-weight: 700; }
.macro-form { position: sticky; bottom: 0; background: var(--bg-card); border-top: 1px solid var(--border); padding: 10px 12px;
  display: flex; flex-direction: column; gap: 6px; }
.macro-form .inp { background: var(--bg); color: var(--text); border: 1px solid var(--border);
  border-radius: 8px; padding: 6px 10px; font-size: 12.5px; font-family: inherit; }
.macro-prompt { resize: vertical; line-height: 1.5; }
.macro-form-btns { display: flex; justify-content: flex-end; gap: 8px; }
.btn.small-btn { padding: 4px 12px; font-size: 12px; }
</style>
