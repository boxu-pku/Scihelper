<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from "vue"
import engineUrl from "pdfjs-dist/legacy/build/pdf.min.mjs?url"
import workerUrl from "pdfjs-dist/legacy/build/pdf.worker.min.mjs?url"
import viewerUrl from "pdfjs-dist/legacy/web/pdf_viewer.mjs?url"
import "pdfjs-dist/legacy/web/pdf_viewer.css"
import { openPaper } from "../openPaper"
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
let viewer, loadingTask, observer, saveTimer, pendingPosition, lastPosition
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
.reader-viewport :deep(.excerpt-mark.area) { border: 2px solid #177968; background: rgb(46 190 151 / 13%); }
.reader-viewport :deep(.excerpt-mark.current) { outline: 1.5px solid #ad6400; outline-offset: -1px; }
@media (max-width: 650px) { .reader-workspace { flex-direction: column; } }
.reader-status { position: absolute; top: 16px; left: 50%; transform: translateX(-50%); background: var(--bg-card); border: 1px solid var(--border); border-radius: var(--radius-s); padding: 8px 14px; }
.selection-hint { top: auto; bottom: 16px; pointer-events: none; }
</style>
