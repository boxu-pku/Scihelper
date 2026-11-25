<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue"
import engineUrl from "pdfjs-dist/legacy/build/pdf.min.mjs?url"
import workerUrl from "pdfjs-dist/legacy/build/pdf.worker.min.mjs?url"
import viewerUrl from "pdfjs-dist/legacy/web/pdf_viewer.mjs?url"
import "pdfjs-dist/legacy/web/pdf_viewer.css"
import { openPaper } from "../openPaper"
import { apiPost } from "../api"
import ExcerptPanel from "../components/ExcerptPanel.vue"
import { usePdfExcerpts } from "../pdfExcerpts"
import { usePdfNavigation } from "../pdfNavigation"

const props = defineProps({ attachmentId: String, path: String, requestedPage: Number, excerptId: String, returnTo: String })
const resourceRoot = import.meta.env.DEV ? "/node_modules/pdfjs-dist/" : "/pdfjs/"
const zoomOptions = [["page-width", "适合宽度"], ["page-fit", "整页"], ...[0.5, 0.75, 1, 1.25, 1.5, 2, 3].map(n => [String(n), n * 100 + "%"])]
const viewport = ref(null)
const attachment = ref(null)
const pageNumber = ref(1)
const pageCount = ref(0)
const zoom = ref("page-width")
const ready = ref(false)
const error = ref("")
const saveError = ref("")
const title = computed(() => (attachment.value?.path || props.path || "").split(/[\\/]/).pop())
const lifetime = new AbortController()
let viewer, loadingTask, observer, saveTimer, pendingPosition, lastPosition, pdfDoc
let lastWrite = -Infinity
const excerpts = usePdfExcerpts(viewport, () => viewer, attachment)
const marks = excerpts.state
const navigation = usePdfNavigation(viewport, () => viewer, zoom, () => !marks.picking && !marks.draft)
const links = navigation.state

function remember({ location }) {
  if (!ready.value || !location) return
  const page = viewer.currentPageNumber
  const position = { page, zoom: zoom.value,
    x: page === location.pageNumber ? location.left : null, y: page === location.pageNumber ? location.top : null }
  const signature = JSON.stringify(position)
  if (signature === lastPosition) return
  lastPosition = signature
  pendingPosition = { ...position, saved_at: Math.round((performance.timeOrigin + performance.now()) * 1000) }
  clearTimeout(saveTimer)
  const delay = 200 - (performance.now() - lastWrite)
  if (delay <= 0) save()
  else saveTimer = setTimeout(save, delay)
}

function save() {
  clearTimeout(saveTimer)
  const position = pendingPosition
  if (!position) return
  lastWrite = performance.now()
  pendingPosition = null
  fetch("/api/reader/" + attachment.value.id + "/position", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(position), keepalive: true,
  }).then(response => {
    if (!response.ok) throw new Error()
    saveError.value = ""
  }).catch(() => {
    if (lastPosition === JSON.stringify({ page: position.page, zoom: position.zoom, x: position.x, y: position.y })) {
      pendingPosition = position
      saveError.value = "续读位置保存失败"
    }
  })
}

function flush() {
  if (ready.value) viewer.update()
  save()
}

function goToPage(value) {
  const page = Math.trunc(Number(value))
  if (!ready.value || !Number.isFinite(page)) return
  viewer.currentPageNumber = Math.max(1, Math.min(page, pageCount.value))
  flush()
}

function changeZoom(event) {
  viewer.update()
  zoom.value = event.target.value
  viewer.currentScaleValue = zoom.value
  flush()
}

// ---- 对照译文 + 划词气泡（2026-11-25）------------------------------------
// 左 PDF 右译文：按"当前页"整页翻译，localStorage 按附件+页码缓存，避免重复计费。
// 划词：点选段的「翻译」后，在选区位置弹译文气泡（不再只往右侧摘录面板里塞）。
const transOn = ref(false)
const transSrc = ref("")
const transOut = ref("")
const transBusy = ref(false)
const transErr = ref("")
const transCache = new Map()

const lastAnchor = ref(null)
watch(() => marks.selection?.anchor, a => { if (a) lastAnchor.value = { x: a.x, y: a.y } }, { immediate: true })

const showTransBubble = computed(() => !!(lastAnchor.value && marks.draft && marks.draft.kind === "text" &&
  (marks.translating || marks.draft.translation || marks.translateError)))
const bubbleX = computed(() => Math.max(12, Math.min(lastAnchor.value?.x || 12, window.innerWidth - 400)))
const bubbleY = computed(() => Math.max(12, Math.min((lastAnchor.value?.y || 12) + 16, window.innerHeight - 280)))

function transKey(n) { return "trans:" + (attachment.value?.id || "x") + ":" + n }

async function pageTextOf(n) {
  // 2026-11-25：双栏论文按栏切分再归行。同一 y 的左右栏文本块若一起归行会被拼成一句，
  // 译文就串栏。判据：左右两侧字符量都超过全页 25% 即视为双栏，先左栏整段再右栏整段。
  if (!pdfDoc) return ""
  const page = await pdfDoc.getPage(n)
  const content = await page.getTextContent()
  const vp = page.getViewport({ scale: 1 })
  const items = content.items.filter(it => it.str && it.str.trim())
  if (!items.length) return ""

  const mid = vp.width / 2
  let leftChars = 0
  let rightChars = 0
  let totalChars = 0
  for (const it of items) {
    const len = it.str.trim().length
    totalChars += len
    if (it.transform[4] < mid) leftChars += len
    else rightChars += len
  }
  const twoCol = leftChars > totalChars * 0.25 && rightChars > totalChars * 0.25

  const toLines = list => {
    const rows = []
    for (const item of list) {
      const x = item.transform[4], y = item.transform[5]
      const hit = rows.find(r => Math.abs(r.y - y) <= 2)
      if (hit) hit.parts.push({ x, s: item.str })
      else rows.push({ y, parts: [{ x, s: item.str }] })
    }
    rows.sort((a, b) => b.y - a.y)
    return rows
      .map(r => ({ y: r.y, text: r.parts.sort((a, b) => a.x - b.x).map(p => p.s).join("").replace(/\s+/g, " ").trim() }))
      .filter(l => l.text)
  }

  const toParas = lines => {
    if (!lines.length) return []
    const gaps = lines.slice(1).map((l, i) => Math.abs(lines[i].y - l.y)).filter(g => g > 0)
    const base = gaps.length ? gaps.sort((a, b) => a - b)[Math.floor(gaps.length / 2)] : 12
    const paras = []
    let buf = []
    lines.forEach((l, i) => {
      if (i && Math.abs(lines[i - 1].y - l.y) > base * 1.8 && buf.length) { paras.push(buf.join(" ")); buf = [] }
      buf.push(l.text)
    })
    if (buf.length) paras.push(buf.join(" "))
    return paras
  }

  if (!twoCol) return toParas(toLines(items)).join("\n\n")
  const left = items.filter(it => it.transform[4] < mid)
  const right = items.filter(it => it.transform[4] >= mid)
  return [...toParas(toLines(left)), ...toParas(toLines(right))].join("\n\n")
}

async function loadTrans(n, force = false) {
  if (!transOn.value || !attachment.value) return
  transBusy.value = true
  transErr.value = ""
  try {
    const hit = transCache.get(n)
    if (hit && !force) { transSrc.value = hit.src; transOut.value = hit.out; return }
    if (!force) {
      try {
        const raw = localStorage.getItem(transKey(n))
        if (raw) {
          const o = JSON.parse(raw)
          transCache.set(n, o); transSrc.value = o.src; transOut.value = o.out
          return
        }
      } catch { /* 缓存坏了就当没有 */ }
    }
    const src = await pageTextOf(n)
    transSrc.value = src
    if (!src) { transOut.value = "这一页没有可提取的文字（扫描页或纯图片）。"; return }
    const r = await apiPost("/api/reader/" + attachment.value.id + "/translate", { text: src }, lifetime.signal)
    transOut.value = r.translation
    const o = { src, out: r.translation }
    transCache.set(n, o)
    try { localStorage.setItem(transKey(n), JSON.stringify(o)) } catch { /* 超额就算了 */ }
  } catch (err) {
    if (err.name !== "AbortError") transErr.value = err.message
  } finally {
    transBusy.value = false
  }
}

function toggleTrans() {
  transOn.value = !transOn.value
  if (transOn.value) loadTrans(pageNumber.value)
}

watch(pageNumber, n => { if (transOn.value && ready.value) loadTrans(n) })

const transParas = computed(() => (transOut.value || "").split(/\n{2,}/).map(s => s.trim()).filter(Boolean))
const transSrcParas = computed(() => (transSrc.value || "").split(/\n{2,}/).map(s => s.trim()).filter(Boolean))

onMounted(async () => {
  const signal = lifetime.signal
  try {
    const endpoint = props.attachmentId ? "/api/reader/" + encodeURIComponent(props.attachmentId)
      : "/api/reader/open?path=" + encodeURIComponent(props.path || "")
    const response = await fetch(endpoint, { signal })
    const doc = await response.json()
    if (!response.ok) throw new Error(doc.detail || "找不到这份 PDF")
    if (signal.aborted) return
    attachment.value = doc
    zoom.value = doc.zoom
    // 使用发行包中的浏览器模块。viewer 在初始化时读取引擎导出的全局对象。
    const { AnnotationMode, AnnotationEditorType, getDocument, GlobalWorkerOptions } = await import(/* @vite-ignore */ engineUrl)
    const { EventBus, PDFLinkService, PDFViewer } = await import(/* @vite-ignore */ viewerUrl)
    if (signal.aborted) return
    GlobalWorkerOptions.workerSrc = workerUrl
    const eventBus = new EventBus()
    const linkService = navigation.createService(PDFLinkService, eventBus, signal)
    viewer = new PDFViewer({
      container: viewport.value, eventBus, linkService, abortSignal: signal,
      annotationMode: AnnotationMode.ENABLE, annotationEditorMode: AnnotationEditorType.DISABLE,
      enableSelectionRendering: false,
      imageResourcesPath: resourceRoot + "web/images/",
    })
    linkService.setViewer(viewer)
    eventBus.on("pagechanging", e => { pageNumber.value = e.pageNumber }, { signal })
    eventBus.on("updateviewarea", remember, { signal })
    eventBus.on("pagerendered", e => excerpts.draw(e.source), { signal })
    eventBus.on("textlayerrendered", e => excerpts.textRendered(e.source), { signal })
    excerpts.bind(signal)
    eventBus.on("pagesinit", () => {
      const explicit = props.requestedPage > 0
      const page = Math.max(1, Math.min(Math.trunc(explicit ? props.requestedPage : doc.page), pageCount.value))
      viewer.currentScaleValue = zoom.value
      if (!explicit && doc.x != null && doc.y != null) {
        viewer.scrollPageIntoView({ pageNumber: page, destArray: [null, { name: "XYZ" }, doc.x, doc.y, null] })
      } else {
        viewer.currentPageNumber = page
      }
      ready.value = true
      viewer.update()
      // 直达页只应用一次，刷新和从文献卡再次打开时沿用最新阅读位置。
      history.replaceState(history.state, "", "#/reader/" + doc.id + (props.excerptId ? "?excerpt=" + encodeURIComponent(props.excerptId) : ""))
      excerpts.load(props.excerptId)
      observer = new ResizeObserver(() => {
        if (zoom.value.startsWith("page-")) viewer.currentScaleValue = zoom.value
      })
      observer.observe(viewport.value)
    }, { signal })
    loadingTask = getDocument({
      url: "/api/reader/" + doc.id + "/file", cMapUrl: resourceRoot + "cmaps/", cMapPacked: true,
      standardFontDataUrl: resourceRoot + "standard_fonts/", wasmUrl: resourceRoot + "wasm/",
      iccUrl: resourceRoot + "iccs/", isEvalSupported: false,
    })
    const pdf = await loadingTask.promise
    if (signal.aborted) return
    pdfDoc = pdf
    pageCount.value = pdf.numPages
    linkService.setDocument(pdf)
    viewer.setDocument(pdf)
    window.addEventListener("pagehide", flush, { signal })
    document.addEventListener("visibilitychange", () => { if (document.hidden) flush() }, { signal })
  } catch (err) {
    if (!signal.aborted) error.value = err.name === "PasswordException" ? "PDF 有密码保护，请用外部阅读器打开。" : err.message
  }
})

onBeforeUnmount(() => {
  flush()
  ready.value = false
  observer?.disconnect()
  lifetime.abort()
  viewer?.setDocument(null)
  loadingTask?.destroy().catch(() => {})
})
</script>

<template>
  <section class="reader" aria-label="PDF 精读">
    <header class="reader-bar">
      <a class="reader-home" :href="returnTo || '#/all'">{{ returnTo?.startsWith('#/search') ? '返回检索结果' : '返回' }}</a>
      <strong class="reader-title" :title="title">{{ title || 'PDF 精读' }}</strong>
      <div v-if="ready" class="reader-controls">
        <button :aria-expanded="links.outlineOpen" aria-controls="reader-outline" @click="navigation.toggleOutline">目录</button>
        <button v-if="links.history.length" @click="navigation.back">返回阅读位置</button>
        <button aria-label="上一页" :disabled="pageNumber <= 1" @click="goToPage(pageNumber - 1)">上一页</button>
        <label class="reader-page">
          <input aria-label="PDF 页码" type="number" min="1" :max="pageCount" :value="pageNumber"
                 @change="goToPage($event.target.value); $event.target.value = pageNumber" @keydown.enter="$event.target.blur()" />
          / {{ pageCount }}
        </label>
        <button aria-label="下一页" :disabled="pageNumber >= pageCount" @click="goToPage(pageNumber + 1)">下一页</button>
        <select aria-label="PDF 缩放" :value="zoom" @change="changeZoom">
          <option v-for="[value, label] in zoomOptions" :key="value" :value="value">{{ label }}</option>
        </select>
      </div>
      <div v-if="ready" class="reader-controls">
        <button data-use-selection :disabled="!!marks.draft || marks.picking" @mousedown.prevent @click="excerpts.selectText('note')">高亮选文</button>
        <button :disabled="!!marks.draft || marks.picking || !!marks.relocating" @click="excerpts.beginArea">框选图表</button>
        <button :aria-expanded="marks.shown" @mousedown.prevent @click="marks.shown = !marks.shown">摘录 ({{ marks.items.length }})</button>
        <button :class="{ 't-on': transOn }" :aria-pressed="transOn" title="左侧保持 PDF 原文，右侧显示当前页简体中文译文" @click="toggleTrans">{{ transOn ? '收起译文' : '对照译文' }}</button>
      </div>
      <button v-if="attachment || path" @click="openPaper(attachment?.path || path)">外部打开（WPS）</button>
    </header>
    <div class="reader-workspace">
      <nav v-if="links.outlineOpen" id="reader-outline" class="reader-outline" aria-label="PDF 目录">
        <div class="outline-head"><strong>PDF 目录</strong><button class="ghost small" @click="links.outlineOpen = false">收起目录</button></div>
        <p v-if="!links.outline?.length" role="status">{{ links.outlineError || (links.outline ? "本篇 PDF 没有内嵌目录" : "正在读取目录…") }}</p>
        <button v-for="(entry, i) in links.outline" :key="i" class="outline-entry" :disabled="!entry.dest"
                :style="{ paddingInlineStart: (8 + Math.min(entry.depth, 6) * 13) + 'px' }" @click="navigation.jump(entry.dest)">{{ entry.title }}</button>
      </nav>
      <div class="reader-body">
        <div ref="viewport" class="reader-viewport" :class="{ picking: marks.picking }" tabindex="0" aria-label="PDF 正文"><div class="pdfViewer"></div></div>
        <div v-if="error || !ready" class="reader-status" :role="error ? 'alert' : 'status'">{{ error || '正在打开 PDF…' }}</div>
        <div v-else-if="marks.selection?.error" class="reader-status selection-hint" role="status">{{ marks.selection.error }}</div>
        <button v-if="links.linkError" class="reader-status" @click="links.linkError = ''">{{ links.linkError }} · 关闭</button>
        <button v-if="saveError" class="reader-status" @click="save">{{ saveError }} · 重试</button>
      </div>
      <aside v-if="transOn" class="trans-pane" aria-label="对照译文">
        <div class="tp-head">
          <span>第 {{ pageNumber }} 页 · 简体中文</span>
          <span class="tp-ops">
            <button class="ghost small" :disabled="transBusy" @click="loadTrans(pageNumber, true)">{{ transBusy ? "翻译中…" : "重译" }}</button>
            <button class="ghost small" @click="transOn = false">收起</button>
          </span>
        </div>
        <div v-if="transErr" class="tp-err">
          {{ transErr }}
          <button class="ghost small" @click="loadTrans(pageNumber, true)">重试</button>
        </div>
        <div v-else class="tp-body">
          <p v-if="transBusy" class="muted">正在翻译本页…</p>
          <template v-else-if="transParas.length">
            <p v-for="(para, i) in transParas" :key="i" class="tp-para">{{ para }}</p>
          </template>
          <p v-else class="muted">打开后自动翻译当前页。</p>
        </div>
        <details v-if="transSrcParas.length" class="tp-src">
          <summary>原文（从 PDF 提取）</summary>
          <p v-for="(para, i) in transSrcParas" :key="i">{{ para }}</p>
        </details>
      </aside>
      <ExcerptPanel v-if="ready && marks.shown" :marks="marks" :attachment="attachment" :actions="excerpts"
                    @close="marks.shown = false" @focus="excerpts.focus" @save="excerpts.saveDraft" @cancel="excerpts.cancel" />
    </div>
  </section>
  <Teleport to="body">
    <div v-if="marks.selection?.anchor && !marks.draft && !marks.picking" class="selection-tools" role="toolbar" aria-label="选中文字操作"
         :style="{ left: marks.selection.anchor.x + 'px', top: marks.selection.anchor.y + 'px' }" @mousedown.prevent>
      <button v-if="marks.relocating" @click="excerpts.selectText('replace')">使用这段原文</button>
      <template v-else>
        <button @click="excerpts.selectText('highlight')">高亮</button>
        <button @click="excerpts.selectText('note')">批注</button>
        <button title="将这段原文发送给已配置的模型，译为简体中文" @click="excerpts.selectText('translate')">翻译</button>
      </template>
    </div>
    <aside v-if="showTransBubble" class="quick-trans" role="dialog" aria-label="划词翻译">
      <div class="qt-head">
        <span>译 · 简体中文</span>
        <span class="qt-ops">
          <button class="ghost small" :disabled="marks.translating" @click="excerpts.translate()">{{ marks.draft.translation ? "重译" : "翻译" }}</button>
          <button class="ghost small" @click="excerpts.cancel()">✕</button>
        </span>
      </div>
      <div v-if="marks.translateError" class="qt-err">{{ marks.translateError }}</div>
      <div v-else class="qt-body">{{ marks.translating ? "正在翻译…" : marks.draft.translation }}</div>
      <div v-if="!marks.translateError" class="qt-foot">
        <button class="primary small" :disabled="marks.saving || marks.translating" @click="excerpts.saveDraft()">保存为批注</button>
        <button class="small" @click="marks.shown = true">在面板里编辑</button>
      </div>
    </aside>
    <div v-if="marks.menu" class="selection-tools mark-tools" role="toolbar" aria-label="批注操作"
         :style="{ left: marks.menu.x + 'px', top: marks.menu.y + 'px' }" @mousedown.prevent>
      <button @click="excerpts.edit(marks.menu.item)">编辑批注</button>
      <button class="remove-mark" @click="excerpts.archive(marks.menu.item, true)">删除批注</button>
    </div>
    <aside v-if="links.preview" id="pdf-link-preview" role="tooltip" class="link-preview" :style="{ left: links.preview.x + 'px', top: links.preview.y + 'px' }">
      <span>引文预览 · 第 {{ links.preview.page }} 页</span>
      <img :src="links.preview.src" :width="links.preview.w" alt="PDF 链接所指的原文区域" />
    </aside>
  </Teleport>
</template>

<style scoped>
.reader { height: 100%; display: flex; flex-direction: column; }
.reader-bar { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 14px; padding: 9px 18px; background: var(--bg-card); border-bottom: 1px solid var(--border); }
.reader-home { color: var(--primary); white-space: nowrap; }
.reader-title { flex: 1 1 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.reader-controls, .reader-page { display: flex; align-items: center; gap: 7px; }
.reader-page { color: var(--text-2); font-variant-numeric: tabular-nums; }
.reader-page input { width: 64px; text-align: center; }
.reader-controls select { width: auto; }
.reader-workspace { position: relative; flex: 1; display: flex; min-height: 0; }
.reader-outline { position: absolute; top: 6px; left: 12px; z-index: 6; width: min(320px, 90%); max-height: 85%; overflow: auto; padding: 10px; background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius-s); box-shadow: 0 4px 16px #0002; }
.outline-head { display: flex; align-items: center; justify-content: space-between; }
.outline-entry { display: block; width: 100%; text-align: left; border: 0; margin-top: 3px; }
.link-preview { position: fixed; z-index: 100; pointer-events: none; padding: 5px; background: var(--bg-card); border: 1px solid var(--border); box-shadow: 0 4px 16px #0003; border-radius: var(--radius-s); }
.link-preview span { display: block; color: var(--text-2); font-size: 12px; margin: 1px 4px 4px; }
.link-preview img { display: block; }
.reader-body { position: relative; flex: 1; min-width: 0; min-height: 0; background: var(--bg-soft); }
.reader-viewport { position: absolute; inset: 0; overflow: auto; overscroll-behavior: contain; }
/* PDF.js 给页面内容指定尺寸，页框必须加在尺寸之外，画布和文字层才能重合。 */
.reader-viewport :deep(.pdfViewer .page) { box-sizing: content-box; }
.reader-viewport.picking, .reader-viewport.picking :deep(*) { cursor: crosshair; user-select: none; touch-action: none; }
.reader-viewport :deep(.excerpt-layer) { position: absolute; inset: 0; pointer-events: none; z-index: 1; }
.reader-viewport.precise-selection :deep(.textLayer ::selection) { background: transparent; }
.reader-viewport :deep(.drag-preview span) { position: absolute; background: rgb(62 123 232 / 30%); }
.reader-viewport :deep(.excerpt-mark) { position: absolute; box-sizing: border-box; pointer-events: none; }
.reader-viewport :deep(.excerpt-mark.text) { --ink: #c18b00; --tint: #ffcf285f; background: var(--tint); }
.reader-viewport :deep(.excerpt-mark[data-color=green]) { --ink: #087c50; --tint: #44bf8970; }
.reader-viewport :deep(.excerpt-mark[data-color=blue]) { --ink: #2364a5; --tint: #5da9eb66; }
.reader-viewport :deep(.excerpt-mark[data-color=pink]) { --ink: #ae396e; --tint: #f282af66; }
.reader-viewport :deep(.excerpt-mark.text[data-style=underline]) { background: transparent; border-bottom: 2px solid var(--ink); }
.selection-tools { position: fixed; z-index: 101; display: flex; width: 162px; max-width: calc(100vw - 8px); transform: translateX(-50%); background: var(--bg-card); border: 1px solid var(--border); padding: 3px; border-radius: 7px; box-shadow: 0 3px 14px #0003; }
.selection-tools button { flex: 1; padding: 5px 4px; border: 0; background: transparent; color: var(--text); }
.selection-tools button:hover, .selection-tools button:focus-visible { background: var(--primary-soft); color: var(--primary); }
.selection-tools .remove-mark { color: var(--danger, #ab3845); }
/* 对照译文（2026-11-25）：右侧整页译文栏 + 划词翻译气泡 */
button.t-on { background: var(--primary-soft); color: var(--primary); border-color: var(--primary); }
.trans-pane { flex: 0 0 auto; width: min(44%, 560px); display: flex; flex-direction: column; min-height: 0; border-left: 1px solid var(--border); background: var(--bg-card); }
.tp-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 12px; border-bottom: 1px solid var(--border); font-size: 13px; color: var(--text-2); }
.tp-ops { display: flex; gap: 4px; }
.tp-body { flex: 1; overflow: auto; padding: 12px 16px; line-height: 1.8; }
.tp-para { margin: 0 0 12px; }
.tp-src { border-top: 1px solid var(--border); padding: 6px 12px 10px; max-height: 28%; overflow: auto; font-size: 12px; color: var(--text-2); }
.tp-src p { margin: 4px 0; }
.tp-err { padding: 10px 14px; color: var(--danger, #ab3845); }
.quick-trans { position: fixed; z-index: 120; width: min(380px, calc(100vw - 24px)); background: var(--bg-card); border: 1px solid var(--border); border-radius: 8px; box-shadow: 0 8px 28px #0003; }
.qt-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 6px 10px; border-bottom: 1px solid var(--border); font-size: 12px; color: var(--text-2); }
.qt-ops { display: flex; gap: 2px; }
.qt-body { padding: 10px 12px; max-height: 240px; overflow: auto; line-height: 1.75; }
.qt-err { padding: 10px 12px; color: var(--danger, #ab3845); }
.qt-foot { display: flex; gap: 6px; padding: 0 10px 10px; }
.reader-viewport :deep(.excerpt-mark.area) { border: 2px solid #177968; background: rgb(46 190 151 / 13%); }
.reader-viewport :deep(.excerpt-mark.current) { outline: 1.5px solid #ad6400; outline-offset: -1px; }
@media (max-width: 650px) { .reader-workspace { flex-direction: column; } .trans-pane { width: 100%; border-left: 0; border-top: 1px solid var(--border); } }
.reader-status { position: absolute; top: 16px; left: 50%; transform: translateX(-50%); background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius-s); padding: 8px 14px; }
.selection-hint { top: auto; bottom: 16px; pointer-events: none; }
</style>
