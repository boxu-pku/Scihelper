<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"

const props = defineProps({
  store: { type: Object, required: true },     // usePdfBlocks 返回的 store
  page: { type: Number, required: true },
  overlay: Boolean,                            // 仅译文：盖住整个工作区
})
const emit = defineEmits(["hover", "focus", "retranslate"])

// 本页数据挂在 store.state.pages 上。这里用「函数 + 轻量 tick」直接取值，
// 不走跨组件的深层 reactive 订阅（这条链在本项目里会漏更新，译文到位了面板还是「…」）。
const tick = ref(0)
const timer = setInterval(() => { tick.value = (tick.value + 1) % 1e6 }, 220)
onBeforeUnmount(() => clearInterval(timer))

const BLANK = { blocks: [], items: {}, busy: false, error: "", loaded: false }
function pageEntry() {
  tick.value
  return props.store.state.pages[props.page] || BLANK
}
// 图/表与紧邻的图注合并成一张卡：图注不再是单独一段，读者看到的是「图 + 说明」。
const CAPTION_HEAD = /^\s*(?:fig(?:ure)?|table|tab|图|表)\s*[.．:：]?\s*[0-9IVX一二三]?/i
const attached = computed(() => {
  tick.value
  const blocks = pageEntry().blocks || []
  const map = {}
  for (let i = 0; i < blocks.length; i++) {
    const block = blocks[i]
    if (!["figure", "table"].includes(block.type)) continue
    for (const offset of [1, -1, 2, -2]) {
      const near = blocks[i + offset]
      if (!near || near.type !== "caption") continue
      if (near.page && near.page !== block.page) continue
      if (!CAPTION_HEAD.test(near.text || "")) continue
      map[near.id] = block.id
      break
    }
  }
  return map
})
const captionFor = block => {
  const blocks = pageEntry().blocks || []
  return blocks.find(b => attached.value[b.id] === block.id) || null
}
const MEDIA = new Set(["figure", "table", "formula"])
const cards = computed(() => {
  tick.value
  const map = attached.value
  return (pageEntry().blocks || []).filter(b => (props.store.VISIBLE.has(b.type) || MEDIA.has(b.type)) && !map[b.id])
})
const media = computed(() => {
  tick.value
  return (pageEntry().blocks || []).filter(b => MEDIA.has(b.type))
})
const images = ref({})
const expanded = ref({})
const textCount = computed(() => {
  tick.value
  return (pageEntry().blocks || []).filter(b => props.store.VISIBLE.has(b.type)).length
})
const done = computed(() => {
  tick.value
  const entry = pageEntry()
  return (entry.blocks || []).filter(b => props.store.VISIBLE.has(b.type) && entry.items[b.id]).length
})
const blank = computed(() => {
  tick.value
  const entry = pageEntry()
  return !!entry.loaded && !entry.blocks.length
})

watch([() => props.page, media], async () => {
  for (const block of media.value) {
    const key = `${props.page}:${block.id}`
    if (images.value[key] === undefined) {
      images.value[key] = ""
      const src = await props.store.figureImage(props.page, block)
      if (src) images.value[key] = src
    }
  }
}, { immediate: true })

const trans = block => pageEntry().items[block.id] || ""
const busy = () => !!pageEntry().busy
const error = () => pageEntry().error || ""
const loaded = () => !!pageEntry().loaded
const label = block => ({ heading: "标题", caption: "图注", paragraph: "" }[block.type] || "")
const hasOriginal = block => (block.text || "").length > 0

// 图表裁图放大：表格里的数字在窄栏里被压缩，放大后按原尺寸看
const zoomed = ref("")
function enlarge(block) {
  const src = images.value[props.page + ":" + block.id]
  if (src) zoomed.value = src
}
function onKey(event) {
  if (event.key === "Escape" && zoomed.value) { zoomed.value = ""; event.stopPropagation() }
}
onMounted(() => window.addEventListener("keydown", onKey))
onBeforeUnmount(() => window.removeEventListener("keydown", onKey))
</script>

<template>
  <aside class="tp" :class="{ empty: !cards.length, 'tp-overlay': overlay }">
    <header class="tp-head">
      <span class="tp-title">第 {{ page }} 页 · 简体中文</span>
      <span class="tp-count" v-if="textCount">{{ done }}/{{ textCount }}</span>
      <button class="tp-btn" :disabled="busy()" @click="emit('retranslate')">{{ busy() ? "翻译中…" : "重译本页" }}</button>
    </header>
    <p v-if="error()" class="tp-error">{{ error() }}</p>
    <div class="tp-body">
      <p v-if="!loaded()" class="tp-hint">正在解析版面…</p>
      <p v-else-if="blank" class="tp-hint">这一页没有可提取的文字（扫描页或纯图片）。</p>

      <article v-for="block in cards" :key="block.id"
               :data-block-card="block.id" class="card" :data-type="block.type"
               :class="{ hot: store.state.hover === block.id, on: store.state.focus === block.id }"
               @mouseenter="emit('hover', block.id)" @mouseleave="emit('hover', '')" @click="emit('focus', block.id)">
        <template v-if="block.type === 'figure' || block.type === 'table' || block.type === 'formula'">
          <div class="media" :class="block.type" @click.stop="enlarge(block)">
            <img v-if="images[page + ':' + block.id]" :src="images[page + ':' + block.id]" :alt="block.type === 'formula' ? '公式原样' : '插图原样'" />
            <span v-else class="media-pending">{{ block.type === 'formula' ? '公式' : block.type === 'table' ? '表格' : '插图' }} · 原样保留</span>
            <em class="media-tag">{{ block.type === 'formula' ? '公式' : block.type === 'table' ? '表格' : '图' }}</em>
            <button v-if="images[page + ':' + block.id]" class="media-zoom" title="放大查看" @click.stop="enlarge(block)">放大</button>
          </div>
          <p v-if="captionFor(block)" class="media-cap">{{ trans(captionFor(block)) || captionFor(block).text }}</p>
        </template>
        <template v-else>
          <span v-if="label(block)" class="card-tag">{{ label(block) }}</span>
          <component :is="block.type === 'heading' ? 'h4' : 'p'" class="card-text" :class="{ muted: !trans(block) }">
            {{ trans(block) || (busy() ? "…" : block.text) }}
          </component>
          <button v-if="hasOriginal(block) && trans(block)" class="card-src-toggle" @click.stop="expanded[block.id] = !expanded[block.id]">
            {{ expanded[block.id] ? "收起原文" : "原文" }}
          </button>
          <p v-if="expanded[block.id]" class="card-src">{{ block.text }}</p>
        </template>
      </article>
      <p v-if="busy()" class="tp-hint pulse">正在按块翻译…</p>
    </div>
    <div v-if="zoomed" class="tp-zoom" role="dialog" aria-label="放大查看" @click="zoomed = ''">
      <img :src="zoomed" alt="按原尺寸查看" />
    </div>
  </aside>
</template>

<style scoped>
.tp { width: min(46%, 620px); display: flex; flex-direction: column; min-height: 0; border-left: 1px solid var(--border); background: var(--bg-card); }
.tp-overlay { position: absolute; inset: 0; z-index: 5; width: 100%; border-left: 0; }
.tp-overlay .tp-body { max-width: 780px; margin: 0 auto; width: 100%; }
.tp-head { display: flex; align-items: center; gap: 10px; padding: 8px 14px; border-bottom: 1px solid var(--border); font-size: 13px; color: var(--text-2); }
.tp-title { flex: 1; }
.tp-count { font-variant-numeric: tabular-nums; color: var(--text-2); }
.tp-btn { border: 1px solid var(--border); background: transparent; color: var(--text-2); border-radius: 6px; padding: 2px 9px; font-size: 12px; cursor: pointer; }
.tp-btn:hover:not(:disabled) { color: var(--primary); border-color: var(--primary); }
.tp-error { margin: 6px 14px 0; padding: 6px 10px; border-radius: 6px; background: color-mix(in srgb, var(--danger, #ab3845) 12%, transparent); color: var(--danger, #ab3845); font-size: 12px; }
.tp-body { flex: 1; overflow: auto; padding: 16px 22px 40px; }
.tp-hint { color: var(--text-2); font-size: 13px; }
.tp-hint.pulse { animation: tp-pulse 1.4s ease-in-out infinite; }
@keyframes tp-pulse { 0%,100% { opacity: .45 } 50% { opacity: .9 } }
.card { position: relative; margin: 0 0 14px; padding: 8px 10px 6px; border-radius: 8px; border: 1px solid transparent; cursor: pointer; transition: background .12s, border-color .12s; }
.card:hover, .card.hot { background: color-mix(in srgb, var(--primary) 7%, transparent); border-color: color-mix(in srgb, var(--primary) 22%, transparent); }
.card.on { background: color-mix(in srgb, var(--primary) 11%, transparent); border-color: color-mix(in srgb, var(--primary) 40%, transparent); }
.card-tag { display: inline-block; font-size: 11px; letter-spacing: .04em; color: var(--text-2); background: var(--bg-soft); border-radius: 4px; padding: 0 5px; margin-bottom: 4px; }
.card-text { margin: 0; line-height: 1.85; font-size: 15px; color: var(--text); white-space: pre-wrap; }
.card-text.muted { color: var(--text-2); font-size: 13px; }
.card[data-type=heading] .card-text { font-size: 17px; font-weight: 600; line-height: 1.6; }
.card[data-type=caption] .card-text { font-size: 13px; color: var(--text-2); }
.card-src-toggle { margin-top: 6px; border: 0; background: none; color: var(--text-2); font-size: 12px; padding: 0; cursor: pointer; text-decoration: underline dotted; }
.card-src-toggle:hover { color: var(--primary); }
.card-src { margin: 6px 0 0; font-size: 12.5px; line-height: 1.7; color: var(--text-2); border-left: 2px solid var(--border); padding-left: 8px; }
.media { position: relative; display: flex; justify-content: center; padding: 6px 0; }
.media img { max-width: 100%; display: block; }
.media-pending { color: var(--text-2); font-size: 12px; border: 1px dashed var(--border); border-radius: 6px; padding: 18px 30px; }
.media-cap { margin: 6px 2px 0; font-size: 12.5px; line-height: 1.7; color: var(--text-2); }
.media-cap::first-letter { text-transform: uppercase; }
.media-tag { position: absolute; top: 4px; left: 4px; font-style: normal; font-size: 11px; color: var(--text-2); background: var(--bg-card); border: 1px solid var(--border); border-radius: 4px; padding: 0 4px; }
.media-zoom { position: absolute; top: 4px; right: 4px; border: 1px solid var(--border); background: var(--bg-card); color: var(--text-2);
  border-radius: 4px; font-size: 11px; padding: 0 5px; cursor: pointer; opacity: 0; transition: opacity .12s; }
.media:hover .media-zoom { opacity: 1; }
.media-zoom:hover { color: var(--primary); border-color: var(--primary); }
.media.formula img { max-height: 120px; }
.tp-zoom { position: fixed; inset: 0; z-index: 400; display: flex; align-items: flex-start; justify-content: center; overflow: auto; padding: 28px;
  background: rgb(12 14 18 / 68%); cursor: zoom-out; }
.tp-zoom img { max-width: min(1600px, 96vw); background: #fff; border-radius: 6px; box-shadow: 0 18px 60px #0006; }
</style>
