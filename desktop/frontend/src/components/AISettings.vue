<script setup>
// AISettings.vue — 🤖 AI 设置（2026-11-09）：OpenAI 兼容 API 配置模态
// Base URL / API Key / 模型 / 允许本地模型 / 默认梳理深度；"保存并测试"一键验证。
// Key 只存本机（LOCALAPPDATA config.toml），不进文献库；已保存时占位提示、留空不改。
import { reactive, ref, watch } from "vue"
import { apiGet, apiPost } from "../api"

const props = defineProps({ show: Boolean })
const emit = defineEmits(["close", "saved"])

const PRESETS = [
  { id: "zhipu-coding", vendor: "智谱 GLM", label: "Coding 订阅", name: "智谱 GLM·Coding 订阅",
    url: "https://open.bigmodel.cn/api/coding/paas/v4", model: "glm-5.3" },
  { id: "zhipu-pay", vendor: "智谱 GLM", label: "按量付费", name: "智谱 GLM·按量付费",
    url: "https://open.bigmodel.cn/api/paas/v4", model: "glm-4.6" },
  { id: "openai", vendor: "OpenAI", label: "OpenAI", name: "OpenAI",
    url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
  { id: "deepseek", vendor: "DeepSeek", label: "DeepSeek", name: "DeepSeek",
    url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
  { id: "ollama", vendor: "本地 Ollama", label: "本地 Ollama", name: "本地 Ollama",
    url: "http://127.0.0.1:11434/v1", model: "" },
]

const form = reactive({ baseUrl: "", apiKey: "", model: "", allowLocal: false, defaultDepth: "full" })
const profiles = ref([])         // 所有厂商各自脱敏后的配置目录
const editingId = ref("")
const editingVendor = ref("")
const editingLabel = ref("")
const keySet = ref(false)        // 当前编辑 profile 已有 key（输入框留空 = 不修改它）
const showKey = ref(false)
const models = ref([])           // 当前编辑 profile 的持久化模型目录（datalist）
const busy = ref(false)
const testMsg = ref("")
const testOk = ref(false)

watch(() => props.show, v => { if (v) load() }, { immediate: true })

function loadProfile(p) {
  editingId.value = p.id || ""
  editingVendor.value = p.vendor || "自定义"
  editingLabel.value = p.label || "自定义连接"
  form.baseUrl = p.base_url || ""
  form.model = p.model || ""
  form.allowLocal = !!p.allow_local
  form.apiKey = ""
  showKey.value = false
  keySet.value = !!p.api_key
  models.value = [...(p.models || [])]
  testMsg.value = ""
  testOk.value = false
}

function applyPreset(p) {
  const saved = profiles.value.find(x => x.id === p.id)
  if (saved) return loadProfile(saved)   // 已有档案：恢复原地址/模型/Key 状态，不是重置表单
  loadProfile({ id: p.id, vendor: p.vendor, label: p.label, base_url: p.url,
                model: p.model, models: p.model ? [p.model] : [], allow_local: p.url.includes("127.0.0.1") })
}

async function load() {
  testMsg.value = ""
  try {
    const d = await apiGet("/api/ai/config")
    const c = d.cfg || {}
    profiles.value = c.profiles || []
    form.defaultDepth = c.default_depth === "light" ? "light" : "full"
    const current = profiles.value.find(p => p.id === c.profile_id)
    if (current) loadProfile(current)
    else {
      const preset = PRESETS.find(p => p.url === c.base_url)
      if (preset) applyPreset(preset)
      else loadProfile({ id: c.profile_id || "custom", vendor: c.vendor || "自定义",
                         label: c.label || "自定义连接", ...c })
    }
  } catch (e) { testMsg.value = "读取配置失败：" + e.message; testOk.value = false }
}

function configuredProfile(id) {
  return !!profiles.value.find(p => p.id === id && p.configured)
}

function saveBody() {
  return { profile_id: editingId.value, vendor: editingVendor.value, label: editingLabel.value,
           base_url: form.baseUrl.trim(), api_key: form.apiKey.trim(), model: form.model.trim(), models: models.value,
           allow_local: form.allowLocal, default_depth: form.defaultDepth }
}

async function doSave() {
  const d = await apiPost("/api/ai/config", saveBody())
  profiles.value = d.cfg?.profiles || profiles.value
  keySet.value = !!(d.cfg && d.cfg.api_key)
  form.apiKey = ""
  emit("saved")
  return d
}

async function save() {
  try { await doSave(); emit("close") }
  catch (e) { alert("保存失败：" + e.message) }
}

async function saveAndTest() {
  if (busy.value) return
  busy.value = true; testMsg.value = "已保存，正在测试连接…"; testOk.value = false
  try {
    await doSave()
    const d = await apiPost("/api/ai/test", {})
    models.value = [...new Set([...models.value, ...(d.models || [])])]
    const current = profiles.value.find(p => p.id === editingId.value)
    if (current) current.models = [...models.value]
    emit("saved")   // 测试后模型目录已持久化，再刷新一次底部分组下拉
    testOk.value = true
    testMsg.value = `✓ 连接成功（${d.elapsed_ms} ms）：${d.reply}` +
      (models.value.length ? ` · 可用模型 ${models.value.length} 个（已保存到当前厂商）` : "")
  } catch (e) {
    testMsg.value = "✗ " + e.message
  } finally { busy.value = false }
}
</script>

<template>
  <div v-if="show" class="ai-mask" @click.self="emit('close')">
    <div class="ai card">
      <div class="ai-head">
        <b>🤖 AI 设置</b>
        <span class="muted small">OpenAI 兼容 API · 用于选段翻译和收件箱 AI 梳理</span>
        <span style="flex:1"></span>
        <button class="ghost small" @click="emit('close')">✕</button>
      </div>

      <div class="ai-sec">服务商预设（每个连接独立保存，✓ 表示已配置）</div>
      <div class="ai-presets">
        <button v-for="p in PRESETS" :key="p.id" class="ai-preset" :class="{ on: editingId === p.id }"
                :disabled="busy" @click="applyPreset(p)">{{ p.name }}<span v-if="configuredProfile(p.id)"> ✓</span></button>
      </div>

      <div class="ai-sec">接口配置</div>
      <label class="ai-row">Base URL
        <input v-model="form.baseUrl" class="inp grow" placeholder="https://open.bigmodel.cn/api/coding/paas/v4（填到版本根，不含 /chat/completions）" />
      </label>
      <label class="ai-row">API Key
        <span class="ai-key">
          <input v-model="form.apiKey" class="inp grow" :type="showKey ? 'text' : 'password'"
                 :placeholder="keySet ? '已保存（留空则不修改）' : 'sk-…（只存本机，不进文献库）'" />
          <button class="ghost small" :title="showKey ? '隐藏' : '显示'" @click="showKey = !showKey">{{ showKey ? "🙈" : "👁" }}</button>
        </span>
      </label>
      <label class="ai-row">模型
        <input v-model="form.model" class="inp grow" list="ai-models" placeholder="glm-5.3（点「保存并测试」可拉取可选列表）" />
        <datalist id="ai-models"><option v-for="m in models" :key="m" :value="m" /></datalist>
      </label>
      <label class="ai-check">
        <input type="checkbox" v-model="form.allowLocal" />
        允许连接本地模型（127.0.0.1，如 Ollama）——仅放行环回地址，其余内网仍拒绝
      </label>

      <div class="ai-sec">默认梳理深度（每次梳理时可临时切换）</div>
      <div class="ai-depth">
        <button class="ai-preset" :class="{ on: form.defaultDepth === 'full' }" @click="form.defaultDepth = 'full'">
          完整：归类重命名挪库 + 写详解 + 全套登记
        </button>
        <button class="ai-preset" :class="{ on: form.defaultDepth === 'light' }" @click="form.defaultDepth = 'light'">
          轻量：归类重命名挪库 + 索引登记，不写详解
        </button>
      </div>

      <div v-if="testMsg" class="ai-test" :class="{ ok: testOk }">{{ testMsg }}</div>

      <div class="ai-foot">
        <span class="muted small">各厂商 Key 分别保存在本机（%LOCALAPPDATA%\ReKang\LitLib），切换不会互相覆盖</span>
        <span style="flex:1"></span>
        <button class="ghost" @click="emit('close')">取消</button>
        <button class="ghost" :disabled="busy" @click="saveAndTest">{{ busy ? "测试中…" : "保存并测试" }}</button>
        <button :disabled="busy" @click="save">保存</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.ai-mask { position: fixed; inset: 0; z-index: 160; background: rgba(0,0,0,.32);
  display: flex; align-items: center; justify-content: center; padding: 20px; }
.ai { width: 560px; max-width: 94vw; max-height: 88vh; overflow: auto; padding: 16px 18px; }
.ai-head { display: flex; align-items: center; gap: 10px; margin-bottom: 4px; font-size: 16px; flex-wrap: wrap; }
.ai-sec { font-size: 12px; color: var(--text-3); font-weight: 600; letter-spacing: .06em; margin: 14px 0 8px; }
.ai-presets, .ai-depth { display: flex; gap: 8px; flex-wrap: wrap; }
.ai-preset { padding: 7px 13px; font-size: 12.5px; cursor: pointer; color: var(--text-2);
  border: 1px solid var(--border); border-radius: var(--radius-s); background: var(--bg-card); }
.ai-preset:hover { border-color: var(--border-strong); }
.ai-preset.on { border-color: var(--primary); color: var(--primary); background: var(--primary-soft); font-weight: 600; }
.ai-depth .ai-preset { flex: 1; white-space: normal; line-height: 1.5; }
.ai-row { display: flex; align-items: center; gap: 10px; margin-bottom: 8px;
  font-size: 12px; color: var(--text-2); flex-wrap: wrap; }
.ai-key { display: flex; align-items: center; gap: 6px; flex: 1; min-width: 260px; }
.ai-check { display: flex; align-items: center; gap: 7px; font-size: 12.5px; color: var(--text-2); margin-top: 2px; }
.inp { background: var(--bg); color: var(--text); border: 1px solid var(--border);
  border-radius: 8px; padding: 6px 10px; font-size: 13px; }
.inp:focus { border-color: var(--primary); outline: none; }
.grow { flex: 1; min-width: 220px; }
.ai-test { margin-top: 12px; padding: 8px 12px; border-radius: 8px; font-size: 12.5px;
  background: color-mix(in srgb, #d04 10%, transparent); color: #d04; word-break: break-all; }
.ai-test.ok { background: color-mix(in srgb, #4a8 12%, transparent); color: var(--ok, #4a8); }
.ai-foot { display: flex; align-items: center; gap: 8px; margin-top: 14px; flex-wrap: wrap; }
button:not(.ghost):not(.ai-preset) { background: var(--primary); color: #fff; border: none;
  border-radius: 9px; padding: 7px 14px; font-size: 13px; cursor: pointer; }
button:not(.ghost):not(.ai-preset):hover { filter: brightness(1.06); }
button:disabled { opacity: .5; cursor: default; }
.ghost { background: transparent; color: var(--text-2); border: 1px solid var(--border);
  border-radius: 9px; padding: 7px 14px; font-size: 13px; cursor: pointer; }
.ghost:hover { color: var(--primary); border-color: var(--primary); }
.small { font-size: 12px; }
</style>
