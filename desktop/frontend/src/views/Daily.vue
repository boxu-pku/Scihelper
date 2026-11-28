<script setup>
import { computed, onMounted, ref } from "vue"
import { apiGet, apiPost } from "../api"
import { state, refreshData } from "../store"

const ov = ref(null)
const watches = computed(() => ov.value?.watches || [])
const sel = ref("")
const form = ref(blank())
const scope = ref(null)
const digest = ref(null)
const busy = ref("")
const msg = ref("")
const posPick = ref([])
const negPick = ref([])
const digestDay = ref("")

const topics = computed(() => (state.data?.topics || []).filter(t => !/^[._]/.test(t.id)))
const isNew = computed(() => !form.value.id)
const hasWatch = computed(() => !!form.value.id)
const due = computed(() => ov.value?.due || 0)

function say(t) { msg.value = t; setTimeout(() => { if (msg.value === t) msg.value = "" }, 6000) }
function blank() {
  return { id: "", name: "", query: "", days: 30, source: "all", sort: "relevance",
           limit: 12, topic: "", enabled: true, must: "", must_all: "", drop: "" }
}
function termsText(xs) { return (xs || []).join(", ") }
function toForm(w) {
  return { id: w.id, name: w.name || "", query: w.query || "",
           days: w.days ?? 30, source: w.source || "all", sort: w.sort || "relevance",
           limit: w.limit ?? 12, topic: w.topic || "", enabled: w.enabled !== false,
           must: termsText(w.must), must_all: termsText(w.must_all), drop: termsText(w.drop) }
}
function countTerms(s) { return String(s || "").split(/[,，;；]/).filter(x => x.trim()).length }

async function loadOverview() {
  ov.value = await apiGet("/api/literature/overview")
  state.litDue = ov.value?.due || 0
  if (sel.value && !watches.value.some(w => w.id === sel.value)) { sel.value = ""; form.value = blank(); scope.value = null }
  if (!sel.value && watches.value.length) selectWatch(watches.value[0])
}
async function loadDigest(day = "") {
  try {
    digest.value = await apiGet("/api/literature/digest" + (day ? "?day=" + encodeURIComponent(day) : ""))
    digestDay.value = digest.value.day
  } catch (e) { digest.value = { exists: false, text: "", day: day || "" } }
}
function selectWatch(w) {
  sel.value = w.id
  form.value = toForm(w)
  scope.value = null
  posPick.value = []
  negPick.value = []
}
function startNew() {
  sel.value = ""
  form.value = blank()
  scope.value = null
  digest.value = null
}

async function save() {
  if (!form.value.query.trim()) { say("✗ 检索式不能为空"); return }
  busy.value = "save"
  try {
    const r = await apiPost("/api/literature/watch", form.value)
    form.value = toForm(r.watch)
    sel.value = r.watch.id
    ov.value = { ...(ov.value || {}), watches: r.watches }
    say("✓ 已保存「" + r.watch.name + "」")
    await loadOverview()
  } catch (e) { say("✗ " + e.message) } finally { busy.value = "" }
}

async function del() {
  if (!hasWatch.value) return
  if (!confirm(`删除订阅「${form.value.name || form.value.query}」？\n（已有报告与池内候选不受影响）`)) return
  busy.value = "del"
  try {
    const r = await apiPost("/api/literature/watch/delete", { id: form.value.id })
    say("✓ 已删除")
    sel.value = ""
    form.value = blank()
    ov.value = { ...(ov.value || {}), watches: r.watches }
    if (r.watches.length) selectWatch(r.watches[0])
  } catch (e) { say("✗ " + e.message) } finally { busy.value = "" }
}

async function runOne() {
  if (!hasWatch.value && !form.value.query.trim()) { say("先填检索式"); return }
  busy.value = "run"
  try {
    // 先落盘当前编辑，避免「改了主题/检索式但没点保存就直接检索」跑到旧配置
    const s = await apiPost("/api/literature/watch", form.value)
    form.value = toForm(s.watch)
    sel.value = s.watch.id
    const r = await apiPost("/api/literature/run", { id: form.value.id })
    say("✓ " + r.msg + (r.error ? `（部分源失败：${r.error}）` : ""))
    await loadOverview()
    await loadDigest(digest.value?.day || "")
    refreshData()
  } catch (e) { say("✗ " + e.message) } finally { busy.value = "" }
}

async function runAll() {
  if (!confirm("现在把今天所有启用的订阅都跑一遍？\n（会请求 Crossref/arXiv/Europe PMC，通常 10–40 秒）")) return
  busy.value = "all"
  try {
    const r = await apiPost("/api/literature/run", { all: true, force: true })
    say("✓ " + (r.msg || "已跑完"))
    await loadOverview()
    await loadDigest("")
    refreshData()
  } catch (e) { say("✗ " + e.message) } finally { busy.value = "" }
}

async function learn() {
  if (!form.value.query.trim()) { say("先填检索式"); return }
  busy.value = "learn"
  scope.value = null
  try {
    // 未保存的新订阅先落盘，保证范围分析绑定的是当前编辑的主题
    const s = await apiPost("/api/literature/watch", form.value)
    form.value = toForm(s.watch)
    sel.value = s.watch.id
    const r = await apiGet("/api/literature/scope?id=" + encodeURIComponent(form.value.id))
    scope.value = r
    posPick.value = []
    negPick.value = []
  } catch (e) { say("✗ " + e.message) } finally { busy.value = "" }
}

async function applyScope() {
  if (!posPick.value.length && !negPick.value.length) { say("没有勾选词"); return }
  busy.value = "apply"
  try {
    const r = await apiPost("/api/literature/scope/apply",
      { id: form.value.id, positive: posPick.value, negative: negPick.value })
    form.value = toForm(r.watch)
    ov.value = { ...(ov.value || {}), watches: r.watches }
    say(`✓ 已并入约束：必含 ${countTerms(form.value.must)} 词、排除 ${countTerms(form.value.drop)} 词`)
  } catch (e) { say("✗ " + e.message) } finally { busy.value = "" }
}

async function clearTerms() {
  form.value.must = ""
  form.value.must_all = ""
  form.value.drop = ""
  await save()
}

function pickAll(kind) {
  if (!scope.value) return
  if (kind === "pos") posPick.value = (scope.value.positive || []).map(x => x.term)
  else negPick.value = (scope.value.negative || []).map(x => x.term)
}
function clearPick() { posPick.value = []; negPick.value = [] }

function dueList(w) {
  return w.enabled !== false && !String(w.last_run || "").startsWith(ov.value?.today || "")
}
function shortTopic(t) { return String(t || "").replace(/_/g, " ").slice(0, 18) }

onMounted(async () => {
  try {
    await loadOverview()
    const first = watches.value[0]
    if (first) selectWatch(first)
    await loadDigest("")
  } catch (e) { say("✗ " + e.message) }
})
</script>

<template>
  <div class="daily">
    <div class="head">
      <div>
        <h1 class="page-title">每日检索</h1>
        <div class="muted small">
          订阅 {{ watches.length }} 条（启用 {{ ov?.enabled || 0 }}） ·
          今天未跑 {{ due }} 条 ·
          库内 {{ ov?.library_papers || 0 }} 篇 ·
          池内待评分 {{ ov?.pool?.pending || 0 }} 条
        </div>
      </div>
      <div class="head-actions">
        <button class="small" :disabled="!!busy" @click="loadOverview(); loadDigest(digestDay)" title="重新读取订阅与报告">↻ 刷新</button>
        <button class="primary" :disabled="!!busy" @click="runAll">{{ busy === "all" ? "检索中…" : "▶ 跑今天全部" }}</button>
      </div>
    </div>

    <div v-if="msg" class="msg" :class="{ bad: msg.startsWith('✗') }">{{ msg }}</div>

    <div class="grid">
      <aside class="card side">
        <div class="side-head">
          <span class="side-title">我的订阅</span>
          <button class="small" @click="startNew">＋ 新建</button>
        </div>
        <div v-if="!watches.length" class="empty">
          还没有订阅。点「＋ 新建」写一条英文检索式，例如
          <code>shock Hugoniot sound velocity</code>，再绑定库里的「00_声速测量」。
        </div>
        <div v-for="w in watches" :key="w.id" class="sub" :class="{ on: sel === w.id }" @click="selectWatch(w)">
          <div class="sub-top">
            <span class="dot" :class="{ off: w.enabled === false }"></span>
            <span class="sub-name">{{ w.name || w.query }}</span>
            <span class="chip green" v-if="dueList(w)">今日待跑</span>
          </div>
          <div class="sub-query">{{ w.query }}</div>
          <div class="sub-meta muted">
            {{ w.days ? `近 ${w.days} 天` : "不限时间" }} ·
            {{ w.source === "all" ? "全部源" : w.source }} ·
            {{ w.limit || 12 }} 条
            <span v-if="w.topic"> · {{ shortTopic(w.topic) }}</span>
          </div>
          <div class="sub-meta muted" v-if="w.last_run">上次：{{ w.last_run }}</div>
        </div>
      </aside>

      <section class="main-col">
        <div class="card editor">
          <div class="card-head">
            <span class="card-title">{{ isNew ? "新建订阅" : "编辑订阅" }}</span>
            <span class="muted small" v-if="!isNew">ID {{ form.id }}</span>
          </div>

          <div class="fields">
            <label class="f f-wide">
              <span>名称</span>
              <input v-model="form.name" placeholder="如：冲击声速" />
            </label>
            <label class="f f-wide">
              <span>检索式（英文关键词）</span>
              <input v-model="form.query" placeholder="shock Hugoniot sound velocity" />
              <em class="hint">Crossref/arXiv 都是英文索引；中文自然语言先翻成关键词再填。</em>
            </label>
            <label class="f">
              <span>绑定库内主题（范围锚点）</span>
              <select v-model="form.topic">
                <option value="">不绑定（全库泛化，建议绑）</option>
                <option v-for="t in topics" :key="t.id" :value="t.id">{{ t.name }}（{{ t.papers.length }}）</option>
              </select>
            </label>
            <label class="f">
              <span>时间窗（天，0=不限）</span>
              <input v-model.number="form.days" type="number" min="0" max="3650" />
            </label>
            <label class="f">
              <span>来源</span>
              <select v-model="form.source">
                <option value="all">全部（Crossref + arXiv + Europe PMC + OpenAlex）</option>
                <option value="crossref">Crossref</option>
                <option value="arxiv">arXiv</option>
                <option value="epmc">Europe PMC</option>
                <option value="openalex">OpenAlex</option>
              </select>
            </label>
            <label class="f">
              <span>排序</span>
              <select v-model="form.sort">
                <option value="relevance">相关度</option>
                <option value="cited">被引数（挖经典）</option>
                <option value="date">最新</option>
              </select>
            </label>
            <label class="f">
              <span>每次最多候选</span>
              <input v-model.number="form.limit" type="number" min="1" max="30" />
            </label>
            <label class="f f-check">
              <input type="checkbox" v-model="form.enabled" />
              <span>启用（关掉后启动时不再自动跑）</span>
            </label>
          </div>

          <div class="terms">
            <div class="terms-head">
              <span class="card-title">检索范围约束</span>
              <span class="muted small">标题与摘要都匹配；逗号分隔，留空=不启用</span>
            </div>
            <div class="term-grid">
              <label class="f">
                <span>必含其一（must）<b class="cnt-badge">{{ countTerms(form.must) }}</b></span>
                <textarea v-model="form.must" rows="2" placeholder="hugoniot, sound velocity, visar"></textarea>
              </label>
              <label class="f">
                <span>必须全含（must_all）<b class="cnt-badge">{{ countTerms(form.must_all) }}</b></span>
                <textarea v-model="form.must_all" rows="2" placeholder="opacity, plasma"></textarea>
              </label>
              <label class="f">
                <span>命中即排除（drop）<b class="cnt-badge">{{ countTerms(form.drop) }}</b></span>
                <textarea v-model="form.drop" rows="2" placeholder="corneal, ocular, aerosol"></textarea>
              </label>
            </div>
            <div class="muted small">
              另有自动闸门：①池内同源 ★1–2 的标题词自动剔除；②DOI/arXiv/标题已在库的候选不进报告、不灌池。
            </div>
          </div>

          <div class="actions">
            <button class="primary" :disabled="!!busy" @click="save">{{ busy === "save" ? "保存中…" : "保存" }}</button>
            <button :disabled="!!busy || !form.query.trim()" @click="runOne">{{ busy === "run" ? "检索中…" : "▶ 立即检索" }}</button>
            <button :disabled="!!busy || !hasWatch" @click="clearTerms">清空词约束</button>
            <span class="grow"></span>
            <button class="danger" :disabled="!!busy || !hasWatch" @click="del">删除</button>
          </div>
        </div>

        <div class="card scope">
          <div class="card-head">
            <span class="card-title">按文献库已有反馈定范围</span>
            <button class="small" :disabled="!!busy || !form.query.trim()" @click="learn">
              {{ busy === "learn" ? "分析中…" : "🔍 分析库内范围" }}
            </button>
          </div>
          <div class="muted small" v-if="!scope">
            绑定主题后点分析：从该主题的简介与论文标题提「高区分度词」作为必含候选，
            再从文献池里你打过 ★4–5 / 已下载的同类标题提正例词、★1–2 的提排除词。
            词表只是建议，勾选后才会写进订阅。
          </div>
          <template v-else>
            <div class="scope-meta">
              <span class="chip blue">{{ scope.topic_bound ? scope.topic : "未绑定主题（全库语料，区分度低）" }}</span>
              <span class="muted small">主题内 {{ scope.topic_papers }} 篇 · 同源池条目 {{ scope.pool.matched }}（好评 {{ scope.pool.good }} / 低分 {{ scope.pool.bad }}）</span>
            </div>
            <div v-if="!scope.topic_bound" class="warn small">
              这条订阅未绑定主题，建议先在「编辑订阅」里选一个库内主题再分析——否则提词会在全库扩散。
            </div>

            <div class="scope-cols">
              <div class="scope-col">
                <div class="scope-title">建议收窄 · 正例词 <span class="muted small">（并入 must，任一命中）</span></div>
                <div class="term-list">
                  <label v-for="t in scope.positive" :key="'p' + t.term" class="term" :class="{ on: posPick.includes(t.term) }">
                    <input type="checkbox" :value="t.term" v-model="posPick" />
                    <span class="term-body">
                      <span class="term-name">{{ t.term }}</span>
                      <span class="term-meta muted">{{ t.kind === "phrase" ? "短语" : "词" }} · 分 {{ t.score }}<template v-if="t.pos"> · 池内好评 {{ t.pos }}</template></span>
                      <span v-if="t.samples?.length" class="term-sample">{{ t.samples[0] }}</span>
                    </span>
                  </label>
                  <div v-if="!scope.positive.length" class="muted small">没有足够有区分度的主题词（先给主题添几篇论文/写简介）。</div>
                </div>
              </div>

              <div class="scope-col">
                <div class="scope-title">建议排除 · 负例词 <span class="muted small">（并入 drop）</span></div>
                <div class="term-list">
                  <label v-for="t in scope.negative" :key="'n' + t.term" class="term neg" :class="{ on: negPick.includes(t.term) }">
                    <input type="checkbox" :value="t.term" v-model="negPick" />
                    <span class="term-body">
                      <span class="term-name">{{ t.term }}</span>
                      <span class="term-meta muted">分 {{ t.score }}<template v-if="t.neg"> · 低分样本 {{ t.neg }}</template></span>
                      <span v-if="t.samples?.length" class="term-sample">{{ t.samples[0] }}</span>
                    </span>
                  </label>
                  <div v-if="!scope.negative.length" class="muted small">池里还没有这条订阅的 ★1–2 低分样本；去「文献池」给跑偏的候选打分后回来分析。</div>
                </div>
              </div>
            </div>

            <div class="actions">
              <button class="small" @click="pickAll('pos')">全选正例</button>
              <button class="small" @click="pickAll('neg')">全选负例</button>
              <button class="small" @click="clearPick">清空勾选</button>
              <span class="grow"></span>
              <button class="primary" :disabled="!!busy" @click="applyScope">
                {{ busy === "apply" ? "应用…" : `并入约束（正 ${posPick.length} / 负 ${negPick.length}）` }}
              </button>
            </div>
            <div class="muted small" style="margin-top:4px">只并入，不覆盖已有词；要重来可先「清空词约束」。</div>
          </template>
        </div>

        <div class="card report">
          <div class="card-head">
            <span class="card-title">检索报告</span>
            <div class="digest-tools">
              <input type="date" v-model="digestDay" @change="loadDigest(digestDay)" />
              <button class="small" @click="loadDigest(digestDay)">读取</button>
            </div>
          </div>
          <div class="muted small" v-if="digest">
            {{ digest.exists ? `${digest.day} · ${digest.chars} 字符 · ${digest.path}` : `${digest.day || "当天"}还没有报告（点「立即检索」或「跑今天全部」生成）` }}
          </div>
          <pre v-if="digest?.text" class="digest-text">{{ digest.text }}</pre>

          <div class="pool-note" v-if="ov?.pool">
            <span>文献池反馈：</span>
            <span class="chip amber">待评分 {{ ov.pool.pending }}</span>
            <span class="chip green">相关 {{ ov.pool.good }}</span>
            <span class="chip red">低相关 {{ ov.pool.low }}</span>
            <span class="chip blue">已下载 {{ ov.pool.downloaded }}</span>
            <a href="#/pool" class="small">去文献池打分 →</a>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.daily { padding: 16px 20px 36px; }
.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.head-actions { display: flex; gap: 8px; padding-top: 4px; }
.msg { margin-top: 10px; padding: 8px 12px; border-radius: var(--radius-s); background: var(--ok-soft); color: var(--ok); font-size: 13px; }
.msg.bad { background: var(--danger-soft); color: var(--danger); }
.grid { display: grid; grid-template-columns: 300px minmax(0, 1fr); gap: 14px; margin-top: 14px; align-items: start; }
.side { padding: 10px; position: sticky; top: 8px; max-height: calc(100vh - 130px); overflow: auto; }
.side-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.side-title, .card-title { font-weight: 650; font-size: 14px; }
.empty { padding: 14px 6px; color: var(--text-3); font-size: 13px; line-height: 1.7; }
.sub { padding: 9px 10px; border-radius: var(--radius-s); border: 1px solid transparent; cursor: pointer; }
.sub:hover { background: var(--bg-hover); }
.sub.on { background: var(--primary-soft); border-color: color-mix(in srgb, var(--primary) 28%, transparent); }
.sub-top { display: flex; align-items: center; gap: 6px; }
.dot { width: 7px; height: 7px; border-radius: 50%; background: var(--ok); flex: none; }
.dot.off { background: var(--text-3); }
.sub-name { font-weight: 600; font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sub-query { font-size: 12px; color: var(--text-2); margin: 3px 0 2px; font-family: var(--font-mono); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sub-meta { font-size: 11.5px; margin-top: 1px; }
.main-col { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.card { padding: 14px 16px; }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
.fields { display: grid; grid-template-columns: 1fr 1fr; gap: 10px 14px; }
.f { display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; color: var(--text-2); min-width: 0; }
.f-wide { grid-column: 1 / -1; }
.f input[type="text"], .f input:not([type="checkbox"]), .f select, .f textarea {
  border: 1px solid var(--border); background: var(--bg-card); color: var(--text);
  border-radius: var(--radius-s); padding: 6px 8px; font: inherit; font-size: 13px;
}
.f textarea { resize: vertical; line-height: 1.5; }
.f-check { flex-direction: row; align-items: center; gap: 8px; }
.hint { color: var(--text-3); font-size: 11.5px; font-style: normal; }
.terms { margin-top: 14px; padding-top: 12px; border-top: 1px dashed var(--border); }
.terms-head { display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 8px; }
.term-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.cnt-badge { font-weight: 500; color: var(--text-3); margin-left: 6px; font-size: 11px; }
.actions { display: flex; align-items: center; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
.grow { flex: 1; }
.scope-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.warn { color: var(--warn); background: var(--warn-soft); padding: 6px 9px; border-radius: var(--radius-s); margin-bottom: 8px; }
.scope-cols { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
.scope-title { font-size: 12.5px; font-weight: 600; margin-bottom: 6px; }
.term-list { display: flex; flex-direction: column; gap: 5px; max-height: 260px; overflow: auto; }
.term { display: flex; gap: 8px; align-items: flex-start; padding: 6px 8px; border: 1px solid var(--border); border-radius: var(--radius-s); cursor: pointer; font-size: 12.5px; }
.term:hover { background: var(--bg-hover); }
.term.on { border-color: color-mix(in srgb, var(--primary) 40%, transparent); background: var(--primary-soft); }
.term.neg.on { border-color: color-mix(in srgb, var(--danger) 35%, transparent); background: var(--danger-soft); }
.term input { margin-top: 2px; flex: none; }
.term-body { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.term-name { font-family: var(--font-mono); color: var(--text); word-break: break-word; }
.term-meta { font-size: 11px; }
.term-sample { color: var(--text-3); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.digest-tools { display: flex; gap: 6px; align-items: center; }
.digest-tools input { border: 1px solid var(--border); border-radius: var(--radius-s); padding: 4px 6px; background: var(--bg-card); color: var(--text); }
.digest-text { margin: 10px 0 0; padding: 12px; background: var(--bg-inset); border-radius: var(--radius-s); max-height: 460px; overflow: auto; font-family: var(--font-mono); font-size: 12.5px; line-height: 1.65; white-space: pre-wrap; }
.pool-note { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 10px; font-size: 12px; }
button.small { padding: 4px 9px; font-size: 12px; }
button.primary, button.danger, button:not(.small) { padding: 6px 13px; font-size: 13px; }
button.danger { color: var(--danger); border-color: color-mix(in srgb, var(--danger) 30%, var(--border)); background: var(--bg-card); }
@media (max-width: 980px) {
  .grid { grid-template-columns: 1fr; }
  .side { position: static; max-height: none; }
  .fields, .term-grid, .scope-cols { grid-template-columns: 1fr; }
}
</style>
