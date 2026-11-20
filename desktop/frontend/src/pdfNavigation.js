import { nextTick, reactive, toRaw } from "vue"

async function resolveDestination(pdf, dest) {
  const array = typeof dest === "string" ? await pdf.getDestination(dest) : await dest
  if (!Array.isArray(array) || !array[1]?.name) return null
  const ref = array[0]
  const number = Number.isInteger(ref) ? ref + 1 : (pdf.cachedPageNumber(ref) || await pdf.getPageIndex(ref) + 1)
  return number >= 1 && number <= pdf.numPages ? { array, number } : null
}

function previewCanvas(page, dest) {
  const [left, , , top] = page.view
  const kind = dest[1]?.name
  const width = Math.min(360, window.innerWidth - 32)
  const full = page.getViewport({ scale: 1 })
  const fit = kind === "Fit" || kind === "FitB"
  const view = page.getViewport({ scale: fit ? width / full.width : 1.3 })
  const w = Math.min(width, view.width), h = Math.min(178, view.height)
  let x = left, y = top
  if (kind === "XYZ" || kind === "FitR") {
    x = dest[2] ?? left
    y = (kind === "FitR" ? dest[5] : dest[3]) ?? top
  } else if (kind === "FitH" || kind === "FitBH") y = dest[2] ?? top
  else if (kind === "FitV" || kind === "FitBV") x = dest[2] ?? left
  const [cx, cy] = view.convertToViewportPoint(x, y)
  const dx = Math.max(0, Math.min(cx - 12, view.width - w))
  const dy = Math.max(0, Math.min(cy - 18, view.height - h))
  const density = Math.min(2, window.devicePixelRatio || 1)
  const canvas = document.createElement("canvas")
  canvas.width = Math.max(1, Math.ceil(w * density))
  canvas.height = Math.max(1, Math.ceil(h * density))
  const render = page.render({ canvas, viewport: view, transform: [density, 0, 0, density, -dx * density, -dy * density] })
  return { canvas, render, w, h }
}

export function usePdfNavigation(container, getViewer, zoom, allowPreview) {
  const state = reactive({ history: [], outlineOpen: false, outline: null, outlineError: "", linkError: "", preview: null })
  const destinations = new Map()
  let service, active, timer, rendering, lifetime
  let jumpSerial = 0

  function position() {
    const viewer = getViewer()
    viewer.update()
    const page = viewer.currentPageNumber
    const area = container.value.getBoundingClientRect(), sheet = viewer.getPageView(page - 1).div.getBoundingClientRect()
    return { page, zoom: zoom.value, x: (area.left - sheet.left) / sheet.width, y: (area.top - sheet.top) / sheet.height }
  }
  async function back() {
    const origin = state.history.pop()
    if (!origin) return
    ++jumpSerial
    state.linkError = ""
    state.outlineOpen = false
    hide()
    await nextTick()
    if (lifetime.aborted) return
    const viewer = getViewer(), el = container.value
    zoom.value = origin.zoom
    viewer.currentScaleValue = origin.zoom
    viewer.currentPageNumber = origin.page
    const sheet = viewer.getPageView(origin.page - 1).div.getBoundingClientRect(), area = el.getBoundingClientRect()
    el.scrollBy({ left: sheet.left - area.left + origin.x * sheet.width, top: sheet.top - area.top + origin.y * sheet.height, behavior: "instant" })
    el.focus({ preventScroll: true })
    viewer.update()
  }

  function hide() {
    clearTimeout(timer)
    rendering?.cancel()
    rendering = null
    if (active?.getAttribute("aria-describedby") === "pdf-link-preview") active.removeAttribute("aria-describedby")
    active = null
    state.preview = null
  }
  async function show(link, dest) {
    let task
    try {
      const pdf = service.pdfDocument
      const target = await resolveDestination(pdf, dest)
      if (!target || active !== link) return
      const page = await pdf.getPage(target.number)
      if (active !== link || lifetime.aborted) return
      const { canvas, render, w, h } = previewCanvas(page, target.array)
      task = rendering = render
      await render.promise
      if (active !== link || lifetime.aborted || !link.isConnected) return
      const anchor = link.getBoundingClientRect()
      const x = Math.max(8, Math.min(anchor.left, window.innerWidth - w - 18))
      const y = anchor.bottom + h + 50 <= window.innerHeight ? anchor.bottom + 5 : Math.max(5, anchor.top - h - 42)
      state.preview = { page: target.number, src: canvas.toDataURL(), w, x, y }
      link.setAttribute("aria-describedby", "pdf-link-preview")
    } catch { /* 遇到缺失目标或取消渲染时，原链接仍由 PDF.js 处理。 */ }
    finally { if (rendering === task) rendering = null }
  }

  function createService(PDFLinkService, eventBus, signal) {
    lifetime = signal
    class ReaderLinks extends PDFLinkService {
      getDestinationHash(dest) {
        const href = super.getDestinationHash(dest)
        if (dest) destinations.set(href, dest)
        return href
      }
      async goToDestination(dest) {
        if (signal.aborted || !this.pdfDocument) return
        const serial = ++jumpSerial
        const origin = position(), el = container.value
        const top = el.scrollTop, left = el.scrollLeft
        hide()
        state.outlineOpen = false
        state.linkError = ""
        try {
          const target = await resolveDestination(this.pdfDocument, dest)
          if (signal.aborted || serial !== jumpSerial) return
          if (!target) throw new Error()
          this.pdfViewer.scrollPageIntoView({ pageNumber: target.number, destArray: target.array, ignoreDestinationZoom: true, center: "vertical" })
          // 页底的引文也应落在目标页内。整页能放下时，统一对齐到该页开头。
          const sheet = this.pdfViewer.getPageView(target.number - 1).div
          const box = sheet.getBoundingClientRect()
          const first = el.scrollTop + box.top - el.getBoundingClientRect().top
          const last = first + Math.max(0, box.height - el.clientHeight)
          el.scrollTop = Math.max(first, Math.min(el.scrollTop, last))
          this.pdfViewer.update()
          // 延迟渲染的文字层可能在用户返回后才出现。只在本次跳转时移动焦点。
          const focusTarget = sheet.querySelector(".textLayer") || el
          focusTarget.focus({ preventScroll: true })
          if (el.scrollTop !== top || el.scrollLeft !== left || this.page !== origin.page) {
            state.history.push(origin)
            if (state.history.length > 40) state.history.shift()
          }
        } catch {
          if (!signal.aborted && serial === jumpSerial) state.linkError = "这条篇内链接没有可定位的目标"
        }
      }
    }
    service = new ReaderLinks({ eventBus, externalLinkTarget: 2, ignoreDestinationZoom: true })
    const el = container.value
    function enter(event) {
      const link = event.target.closest?.(".annotationLayer a")
      if (!link || !allowPreview() || active === link || event.pointerType === "touch") return
      const dest = destinations.get(link.getAttribute("href"))
      if (!dest) return
      hide()
      active = link
      timer = setTimeout(() => show(link, dest), event.type === "focusin" ? 0 : 200)
    }
    function leave(event) {
      if (active?.contains(event.target) && !active.contains(event.relatedTarget)) hide()
    }
    for (const name of ["pointerover", "focusin"]) el.addEventListener(name, enter, { signal })
    for (const name of ["pointerout", "focusout"]) el.addEventListener(name, leave, { signal })
    el.addEventListener("scroll", hide, { passive: true, signal })
    document.addEventListener("keydown", event => {
      if (event.key === "Escape") { hide(); state.outlineOpen = false }
    }, { signal })
    signal.addEventListener("abort", hide, { once: true })
    return service
  }
  async function toggleOutline() {
    state.outlineOpen = !state.outlineOpen
    if (!state.outlineOpen || state.outline !== null) return
    state.outlineError = ""
    try {
      const outline = await service.pdfDocument.getOutline()
      const rows = []
      function visit(items, depth) {
        for (const item of items || []) {
          rows.push({ title: item.title, dest: item.dest, depth })
          visit(item.items, depth + 1)
        }
      }
      visit(outline, 0)
      state.outline = rows
    } catch { state.outlineError = "目录读取失败，重新打开可重试。" }
  }
  return { state, createService, toggleOutline, back, jump: dest => service.goToDestination(toRaw(dest)) }
}
