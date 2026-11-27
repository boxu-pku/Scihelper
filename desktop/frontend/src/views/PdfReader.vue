<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue"
import engineUrl from "pdfjs-dist/legacy/build/pdf.min.mjs?url"
import workerUrl from "pdfjs-dist/legacy/build/pdf.worker.min.mjs?url"
import viewerUrl from "pdfjs-dist/legacy/web/pdf_viewer.mjs?url"
import "pdfjs-dist/legacy/web/pdf_viewer.css"
import { openPaper } from "../openPaper"
import ExcerptPanel from "../components/ExcerptPanel.vue"
import ReaderTransPane from "../components/ReaderTransPane.vue"
import { usePdfExcerpts } from "../pdfExcerpts"
import { usePdfNavigation } from "../pdfNavigation"
import { usePdfBlocks } from "../pdfBlocks"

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
const mode = ref(localStorage.getItem("reader.view") || "orig")   // orig | split | trans
const title = computed(() => (attachment.value?.path || props.path || "").split(/[\\/]/).pop())
const lifetime = new AbortController()
let viewer, loadingTask, observer, saveTimer, pendingPosition, lastPosition, pdfDoc, eventBus, findController, FindState = { PENDING: 3 }
let lastWrite = -Infinity
const excerpts = usePdfExcerpts(viewport, () => viewer, attachment)
const marks = excerpts.state
const navigation = usePdfNavigation(viewport, () => viewer, zoom, () => !marks.picking && !marks.draft)
const links = navigation.state
const blockStore = usePdfBlocks(viewport, () => viewer, attachment, () => pdfDoc)
const lastAnchor = ref(null)
watch(() => marks.selection?.anchor, a => { if (a) lastAnchor.value = { x: a.x, y: a.y } }, { immediate: true })
const showTransBubble = computed(() => !!(lastAnchor.value && marks.draft && marks.draft.kind === "text" &&
  (marks.translating || marks.draft.translation || marks.translateError)))
const bubbleX = computed(() => Math.max(12, Math.min(lastAnchor.value?.x || 12, window.innerWidth - 400)))
const bubbleY = computed(() => Math.max(12, Math.min((lastAnchor.value?.y || 12) + 16, window.innerHeight - 280)))
const blockState = blockStore.state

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

// ---- 原版 / 并排 / 仅译文（2026-11-27）--------------------------------------
function setMode(next) {
  if (!["orig", "split", "trans"].includes(next)) return
  mode.value = next
  try { localStorage.setItem("reader.view", next) } catch { /* 隐私模式忽略 */ }
  if (next !== "orig" && ready.value) blockStore.loadPage(pageNumber.value)
  blockStore.redraw()
}

// ---- Ctrl+F 文内查找（2026-11-27，对标 WPS）-------------------------------
const findOpen = ref(false)
const findInput = ref(null)
const findQuery = ref("")
const findCase = ref(false)
const findPending = ref(false)
const findCount = ref({ current: 0, total: 0 })
const findFound = ref(true)
let findTimer

function findDispatch(type = "", previous = false) {
  if (!eventBus || !findQuery.value.trim()) {
    findCount.value = { current: 0, total: 0 }
    return
  }
  eventBus.dispatch("find", {
    source: null, type, query: findQuery.value,
    caseSensitive: findCase.value, entireWord: false, highlightAll: true,
    findPrevious: previous, matchDiacritics: false, phraseSearch: true,
  })
}
function queueFind() {
  clearTimeout(findTimer)
  findPending.value = !!findQuery.value.trim()
  findTimer = setTimeout(() => { findPending.value = false; findDispatch("") }, 140)
}
function stepFind(previous = false) {
  if (!findQuery.value.trim()) return
  findPending.value = false
  findDispatch("again", previous)
}
function openFind() {
  findOpen.value = true
  nextTick(() => { findInput.value?.focus({ preventScroll: true }); findInput.value?.select() })
  if (findQuery.value.trim() && !findCount.value.total) findDispatch("")
}
function closeFind() {
  findOpen.value = false
  findPending.value = false
  eventBus?.dispatch("findbarclose", { source: null })
  findCount.value = { current: 0, total: 0 }
}

watch(mode, value => { blockState.mode = value; blockStore.redraw() }, { immediate: true })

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
    const viewerModule = await import(/* @vite-ignore */ viewerUrl)
    const { PDFViewer, PDFLinkService } = viewerModule
    const { PDFFindController, FindState: States } = viewerModule
    FindState = States || FindState
    if (signal.aborted) return
    GlobalWorkerOptions.workerSrc = workerUrl
    eventBus = new viewerModule.EventBus()
    const linkService = navigation.createService(PDFLinkService, eventBus, signal)
    findController = PDFFindController ? new PDFFindController({ eventBus, linkService, updateMatchesCountOnProgress: true }) : null
    viewer = new PDFViewer({
      container: viewport.value, eventBus, linkService, abortSignal: signal, findController,
      annotationMode: AnnotationMode.ENABLE, annotationEditorMode: AnnotationEditorType.DISABLE,
      enableSelectionRendering: false,
      imageResourcesPath: resourceRoot + "web/images/",
    })
    linkService.setViewer(viewer)
    eventBus.on("pagechanging", e => {
      pageNumber.value = e.pageNumber
      blockStore.pageChanged(e.pageNumber)
    }, { signal })
    eventBus.on("updateviewarea", remember, { signal })
    eventBus.on("pagerendered", e => { excerpts.draw(e.source); blockStore.draw(e.source) }, { signal })
    eventBus.on("textlayerrendered", e => excerpts.textRendered(e.source), { signal })
    eventBus.on("updatefindmatchescount", e => { findCount.value = e.matchesCount || { current: 0, total: 0 } }, { signal })
    eventBus.on("updatefindcontrolstate", e => {
      findCount.value = e.matchesCount || { current: 0, total: 0 }
      findPending.value = e.state === FindState.PENDING
      findFound.value = e.state !== FindState.NOT_FOUND
    }, { signal })
    excerpts.bind(signal)
    blockStore.bind(signal)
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
    findController?.setDocument?.(pdf)
    viewer.setDocument(pdf)
    if (mode.value !== "orig") blockStore.loadPage(pageNumber.value)
    window.addEventListener("pagehide", flush, { signal })
    document.addEventListener("visibilitychange", () => { if (document.hidden) flush() }, { signal })
    document.addEventListener("keydown", event => {
      const typing = event.target?.closest?.("input, textarea, [contenteditable=true]")
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "f" && !typing) {
        event.preventDefault()
        openFind()
      } else if (event.key === "Escape" && findOpen.value) {
        closeFind()
      }
    }, { signal })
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
        <span class="seg" role="group" aria-label="阅读视图">
          <button :class="{ on: mode === 'orig' }" :aria-pressed="mode === 'orig'" @click="setMode('orig')">原文</button>
          <button :class="{ on: mode === 'split' }" :aria-pressed="mode === 'split'" title="左原文，右逐段译文" @click="setMode('split')">并排</button>
          <button :class="{ on: mode === 'trans' }" :aria-pressed="mode === 'trans'" title="单栏重排译文，图表与公式原样保留" @click="setMode('trans')">仅译文</button>
        </span>
      </div>
      <div v-if="ready" class="reader-controls">
        <button data-use-selection :disabled="!!marks.draft || marks.picking" @mousedown.prevent @click="excerpts.selectText('note')">高亮选文</button>
        <button :disabled="!!marks.draft || marks.picking || !!marks.relocating" @click="excerpts.beginArea">框选图表</button>
        <button :aria-expanded="marks.shown" @mousedown.prevent @click="marks.shown = !marks.shown">摘录 ({{ marks.items.length }})</button>
        <button title="Ctrl+F 在本文内查找" @click="openFind()">查找</button>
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
        <div v-if="findOpen" class="find-bar" role="search" aria-label="文内查找">
          <input ref="findInput" v-model="findQuery" class="find-input" type="search" placeholder="在本文中查找…"
                 aria-label="查找关键词" @input="queueFind" @keydown.enter.prevent="stepFind($event.shiftKey)" @keydown.esc.prevent="closeFind" />
          <span class="find-count" :class="{ empty: !findFound }">{{ findPending ? "…" : (findCount.total ? findCount.current + "/" + findCount.total : (findQuery ? "无结果" : "")) }}</span>
          <button class="find-nav" aria-label="上一个" title="上一个（Shift+Enter）" :disabled="!findCount.total" @click="stepFind(true)">↑</button>
          <button class="find-nav" aria-label="下一个" title="下一个（Enter）" :disabled="!findCount.total" @click="stepFind(false)">↓</button>
          <button class="find-case" :class="{ on: findCase }" :aria-pressed="findCase" title="区分大小写" @click="findCase = !findCase; queueFind()">Aa</button>
          <button class="find-close" aria-label="关闭查找" title="关闭（Esc）" @click="closeFind">✕</button>
        </div>
        <div v-if="error || !ready" class="reader-status" :role="error ? 'alert' : 'status'">{{ error || '正在打开 PDF…' }}</div>
        <div v-else-if="marks.selection?.error" class="reader-status selection-hint" role="status">{{ marks.selection.error }}</div>
        <button v-if="links.linkError" class="reader-status" @click="links.linkError = ''">{{ links.linkError }} · 关闭</button>
        <button v-if="saveError" class="reader-status" @click="save">{{ saveError }} · 重试</button>
      </div>
      <ReaderTransPane v-if="mode !== 'orig'" :store="blockStore" :page="pageNumber" :overlay="mode === 'trans'"
                       :class="{ collapsed: marks.shown && mode === 'split' }"
                       @hover="id => { blockState.hover = id; blockStore.redraw() }"
                       @focus="id => blockStore.focusBlock(id, { from: 'pane', page: pageNumber })"
                       @retranslate="blockStore.translatePage(pageNumber, { force: true })" />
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
    <aside v-if="showTransBubble" class="quick-trans" role="dialog" aria-label="划词翻译"
           :style="{ left: bubbleX + 'px', top: bubbleY + 'px' }">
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
/* 视图切换：分段控件（原文 / 并排 / 仅译文） */
.seg { display: inline-flex; padding: 2px; gap: 2px; background: var(--bg-soft); border: 1px solid var(--border); border-radius: 8px; }
.seg button { border: 0; background: transparent; color: var(--text-2); font-size: 12.5px; padding: 3px 11px; border-radius: 6px; cursor: pointer; }
.seg button:hover { color: var(--text); }
.seg button.on { background: var(--bg-card); color: var(--primary); box-shadow: 0 1px 3px #0002; }
.reader-workspace { position: relative; flex: 1; display: flex; min-height: 0; }
/* 摘录面板打开时把译文栏收掉，三栏不互相挤 */
.reader-workspace :deep(.tp.collapsed) { flex: 0 0 0; width: 0; min-width: 0; padding: 0; border: 0; overflow: hidden; opacity: 0; }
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
.reader-viewport :deep(.excerpt-layer) { position: absolute; inset: 0; pointer-events: none; }
.reader-viewport.precise-selection :deep(.textLayer ::selection) { background: transparent; }
.reader-viewport :deep(.drag-preview span) { position: absolute; background: rgb(62 123 232 / 30%); border-radius: 3px; }
/* 高亮样式（对标 WPS）：琥珀色带 + 圆角 + multiply，字形保持纯黑不被染色；
   不再画外框/内描边，当前一条只把底色加深一档。 */
.reader-viewport :deep(.excerpt-mark) { position: absolute; box-sizing: border-box; pointer-events: none; }
.reader-viewport :deep(.excerpt-mark.text) {
  --ink: 186 138 0; --hl: 255 214 51;
  background: rgb(var(--hl) / 50%);
  border-radius: 2.5px;
  mix-blend-mode: multiply;
  transition: background .12s ease;
}
.reader-viewport :deep(.excerpt-mark[data-color=green]) { --ink: 8 116 74; --hl: 118 214 158; }
.reader-viewport :deep(.excerpt-mark[data-color=blue]) { --ink: 30 96 158; --hl: 132 186 246; }
.reader-viewport :deep(.excerpt-mark[data-color=pink]) { --ink: 166 56 106; --hl: 250 164 200; }
.reader-viewport :deep(.excerpt-mark.text[data-style=underline]) {
  background: transparent; box-shadow: none; border-radius: 0;
  border-bottom: 1.5px solid rgb(var(--ink) / 82%);
}
.reader-viewport :deep(.excerpt-mark.text[data-style=underline].current) { border-bottom-color: rgb(var(--ink)); }
.reader-viewport :deep(.excerpt-mark.text.current) { background: rgb(var(--hl) / 74%); }
.reader-viewport :deep(.excerpt-mark.area) {
  border: 1.5px solid rgb(23 121 104 / 58%); border-radius: 6px;
  background: rgb(46 190 151 / 8%);
}
/* 块级对照：并排/仅译文时在原文上叠一层可命中的块框（悬停/点击联动） */
.reader-viewport :deep(.block-layer) { position: absolute; inset: 0; pointer-events: none; z-index: 0; }
.reader-viewport :deep(.block-mark) { position: absolute; border-radius: 4px; transition: background .1s, box-shadow .1s; }
.reader-viewport :deep(.block-mark.hover),
.reader-viewport :deep(.block-mark.focus) { background: rgb(62 123 232 / 10%); box-shadow: inset 0 0 0 1px rgb(62 123 232 / 45%); }
/* 文内查找（Ctrl+F）：命中高亮用 WPS 同款琥珀色，当前命中用橙色实心 */
.reader-viewport :deep(.textLayer .highlight) {
  --highlight-bg-color: rgb(255 203 0 / 38%);
  --highlight-selected-bg-color: rgb(255 132 0 / 62%);
  border-radius: 3px;
}
.find-bar { position: absolute; top: 10px; right: 14px; z-index: 8; display: flex; align-items: center; gap: 4px;
  padding: 5px 6px 5px 8px; background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 6px 20px #0003; }
.find-input { width: 178px; border: 0; background: transparent; outline: none; box-shadow: none; font-size: 13px; color: var(--text); }
.find-input:focus, .find-input:focus-visible { outline: none; box-shadow: none; border: 0; }
.find-input::-webkit-search-cancel-button, .find-input::-webkit-search-decoration { -webkit-appearance: none; appearance: none; }
.find-count { min-width: 52px; text-align: right; font-size: 12px; color: var(--text-2); font-variant-numeric: tabular-nums; }
.find-count.empty { color: var(--danger, #ab3845); }
.find-nav, .find-close { width: 24px; height: 24px; border: 0; background: transparent; color: var(--text-2); border-radius: 6px; cursor: pointer; font-size: 13px; }
.find-nav:hover:not(:disabled), .find-close:hover { background: var(--primary-soft); color: var(--primary); }
.find-nav:disabled { opacity: .4; cursor: default; }
.find-case { width: 28px; height: 24px; border: 0; background: transparent; color: var(--text-2); border-radius: 6px; cursor: pointer; font-size: 12px; font-weight: 600; }
.find-case:hover { background: var(--primary-soft); color: var(--primary); }
.find-case.on { background: var(--primary-soft); color: var(--primary); }
.selection-tools { position: fixed; z-index: 101; display: flex; width: auto; max-width: calc(100vw - 8px); transform: translateX(-50%);
  background: var(--bg-card); border: 1px solid var(--border); padding: 3px; border-radius: 999px; box-shadow: 0 6px 18px #0003; }
.selection-tools button { flex: 1; padding: 4px 12px; border: 0; background: transparent; color: var(--text); font-size: 12.5px; border-radius: 999px; white-space: nowrap; }
.selection-tools button:hover, .selection-tools button:focus-visible { background: var(--primary-soft); color: var(--primary); }
.selection-tools .remove-mark { color: var(--danger, #ab3845); }
/* 划词翻译气泡 */
.quick-trans { position: fixed; z-index: 120; width: min(380px, calc(100vw - 24px)); background: var(--bg-card); border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 8px 28px #0003; }
.qt-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 6px 10px; border-bottom: 1px solid var(--border); font-size: 12px; color: var(--text-2); }
.qt-ops { display: flex; gap: 2px; }
.qt-body { padding: 10px 12px; max-height: 240px; overflow: auto; line-height: 1.75; }
.qt-err { padding: 10px 12px; color: var(--danger, #ab3845); }
.qt-foot { display: flex; gap: 6px; padding: 0 10px 10px; }
@media (max-width: 760px) { .reader-workspace { flex-direction: column; } }
.reader-status { position: absolute; top: 16px; left: 50%; transform: translateX(-50%); background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius-s); padding: 8px 14px; }
.selection-hint { top: auto; bottom: 16px; pointer-events: none; }
</style>


