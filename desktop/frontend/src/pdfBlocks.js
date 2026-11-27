// pdfBlocks.js — 版面分块 + 块级翻译 + 原文/译文双向定位（2026-11-27）
// 对标 NeoRead：页面先拆成块（段落/标题/图注/公式/图表），译文按块对齐；
// 两侧都能点：点译文卡片 → 原文定位并高亮；点原文块 → 译文栏滚到对应卡片。
import { nextTick, reactive } from "vue"
import { apiPost } from "./api"

const onPage = (vp, [left, bottom, right, top]) => {
  const [x, y, endX, endY] = vp.viewBox
  const point = (cx, cy) => vp.convertToViewportPoint(x + cx * (endX - x), y + cy * (endY - y))
  const a = point(left, bottom), b = point(right, top)
  return { left: Math.min(a[0], b[0]), top: Math.min(a[1], b[1]), right: Math.max(a[0], b[0]), bottom: Math.max(a[1], b[1]) }
}

const VISIBLE = new Set(["paragraph", "heading", "caption"])
const hash = text => {
  let h = 5381
  for (let i = 0; i < text.length; i++) h = ((h << 5) + h + text.charCodeAt(i)) | 0
  return (h >>> 0).toString(36)
}

export function usePdfBlocks(container, getViewer, attachment, getDoc) {
  const state = reactive({
    mode: "orig",          // orig | split | trans
    page: 1,
    pages: {},             // n -> { blocks, order, items, busy, error, loaded }
    hover: "",             // 悬停块 id（两侧共用一个状态）
    focus: "",             // 聚焦块 id
    figures: {},           // blockId -> dataURL
    translating: false,
    error: "",
    note: "",
  })
  let signal, pageTimer

  const pageOf = n => state.pages[n] || (state.pages[n] = { blocks: [], items: {}, busy: false, error: "", loaded: false })
  const cacheKey = (n, block) => `blk:${attachment.value?.id || "x"}:${n}:${block.id}:${hash(block.text)}`

  function readCache(n, block) {
    try {
      const raw = localStorage.getItem(cacheKey(n, block))
      if (raw) return raw
    } catch { /* 配额满或隐私模式，忽略 */ }
    return ""
  }
  function writeCache(n, block, text) {
    try { localStorage.setItem(cacheKey(n, block), text) } catch { /* 同上 */ }
  }

  function loadPage(n, { translate = true } = {}) {
    const entry = pageOf(n)
    if (entry.promise) {
      // 预取过的页（translate=false）真正翻到时要补翻译，否则译文栏一直是 0/N
      if (translate) entry.promise.then(() => translatePage(n))
      return entry.promise
    }
    entry.promise = (async () => {
      try {
        const res = await fetch(`/api/reader/${attachment.value.id}/pages/${n}/blocks`, { signal })
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        const doc = await res.json()
        entry.blocks = doc.blocks || []
        entry.twoColumn = doc.two_column
        entry.loaded = true
        for (const block of entry.blocks) {
          if (VISIBLE.has(block.type)) {
            const hit = readCache(n, block)
            if (hit) entry.items[block.id] = hit
          }
        }
        redraw()
        if (translate) translatePage(n)
      } catch (err) {
        if (err.name !== "AbortError") entry.error = "版面解析失败：" + err.message
      }
    })()
    return entry.promise
  }

  async function translatePage(n, { force = false } = {}) {
    const entry = pageOf(n)
    if (!entry.loaded || entry.busy) return
    if (force) for (const block of entry.blocks) delete entry.items[block.id]
    const todo = entry.blocks.filter(b => VISIBLE.has(b.type) && !entry.items[b.id])
    if (!todo.length) return
    entry.busy = true
    entry.error = ""
    state.translating = true
    try {
      // 小块并发：每批 3 段、并发 2 路，第一批回来就先显示，不必等整页译完
      const batches = []
      for (let i = 0; i < todo.length; i += 3) batches.push(todo.slice(i, i + 3))
      let cursor = 0
      const worker = async () => {
        while (cursor < batches.length) {
          const batch = batches[cursor++]
          const res = await apiPost(`/api/reader/${attachment.value.id}/translate-blocks`,
            { page: n, blocks: batch.map(b => ({ id: b.id, text: b.text, type: b.type })) }, signal)
          for (const [id, text] of Object.entries(res.items || {})) {
            if (!entry.items[id]) {
              entry.items[id] = text
              const block = entry.blocks.find(b => b.id === id)
              if (block) writeCache(n, block, text)
            }
          }
          if (res.failed?.length) entry.error = `${res.failed.length} 段翻译失败，可点重译`
        }
      }
      await Promise.all(Array.from({ length: Math.min(2, batches.length) }, worker))
    } catch (err) {
      if (err.name !== "AbortError") entry.error = "翻译失败：" + err.message
    } finally {
      entry.busy = false
      state.translating = Object.values(state.pages).some(p => p.busy)
    }
  }

  // ---- 原文侧 ------------------------------------------------------------
  function draw(view) {
    const surface = view?.div.querySelector(".canvasWrapper")
    if (!surface || !view?.pdfPage) return
    const entry = state.pages[view.id]
    let layer = surface.querySelector(".block-layer")
    const marks = state.mode === "orig" || !entry?.loaded ? [] : entry.blocks
    if (!marks.length) { layer?.remove(); return }
    if (!layer) {
      layer = document.createElement("div")
      layer.className = "block-layer"
      layer.setAttribute("aria-hidden", "true")
      surface.append(layer)
    }
    const fragment = document.createDocumentFragment()
    for (const block of marks) {
      const box = onPage(view.viewport, block.bbox)
      const span = document.createElement("span")
      span.className = "block-mark" + (block.id === state.hover ? " hover" : "") + (block.id === state.focus ? " focus" : "")
      span.dataset.block = block.id
      span.dataset.type = block.type
      Object.assign(span.style, {
        left: box.left / view.viewport.width * 100 + "%", top: box.top / view.viewport.height * 100 + "%",
        width: (box.right - box.left) / view.viewport.width * 100 + "%",
        height: (box.bottom - box.top) / view.viewport.height * 100 + "%",
      })
      fragment.append(span)
    }
    layer.replaceChildren(fragment)
  }
  function redraw() {
    for (const view of getViewer()?.getCachedPageViews() || []) draw(view)
  }

  function blockAt(target, x, y) {
    const pageEl = target?.closest?.(".page[data-page-number]")
    if (!pageEl || !container.value?.contains(pageEl)) return null
    const n = Number(pageEl.dataset.pageNumber)
    const entry = state.pages[n]
    const view = getViewer()?.getPageView(n - 1)
    if (!entry?.loaded || !view) return null
    const canvas = view.div.querySelector(".canvasWrapper")
    if (!canvas) return null
    const box = canvas.getBoundingClientRect()
    const sx = box.width / view.viewport.width
    const sy = box.height / view.viewport.height
    let best = null, area = Infinity
    for (const block of entry.blocks) {
      const r = onPage(view.viewport, block.bbox)
      const left = box.left + r.left * sx, right = box.left + r.right * sx
      const top = box.top + r.top * sy, bottom = box.top + r.bottom * sy
      if (x < left || x > right || y < top || y > bottom) continue
      const size = (right - left) * (bottom - top)
      if (size <= area) { best = { n, block }; area = size }
    }
    return best
  }

  function bind(sig) {
    signal = sig
    const el = container.value
    let lastHit = ""
    el.addEventListener("pointermove", e => {
      if (state.mode === "orig") return
      const hit = blockAt(e.target, e.clientX, e.clientY)
      const id = hit?.block.id || ""
      if (id !== lastHit) { lastHit = id; state.hover = id; redraw() }
    }, { passive: true, signal })
    el.addEventListener("pointerleave", () => { if (state.hover) { state.hover = ""; redraw() } }, { signal })
    el.addEventListener("click", e => {
      if (state.mode === "orig" || !window.getSelection()?.isCollapsed) return
      const hit = blockAt(e.target, e.clientX, e.clientY)
      if (hit) focusBlock(hit.block.id, { from: "pdf", page: hit.n })
    }, { signal })
    sig.addEventListener("abort", () => clearTimeout(pageTimer), { once: true })
  }

  function pageChanged(n) {
    state.page = n
    loadPage(n)
    // 预取下一页，滚动时不至于空白
    if (n + 1 <= 1e6) setTimeout(() => { if (!signal?.aborted) loadPage(n + 1, { translate: false }) }, 400)
    clearTimeout(pageTimer)
    pageTimer = setTimeout(() => { if (!signal?.aborted) redraw() }, 60)
  }

  function scrollPdfTo(block) {
    const view = getViewer()?.getPageView(block.page - 1) || getViewer()?.getPageView(state.page - 1)
    const entry = state.pages[block.page || state.page]
    const target = entry?.blocks.find(b => b.id === block.id)
    if (!view || !target) return
    const canvas = view.div.querySelector(".canvasWrapper")
    if (!canvas) return
    const box = canvas.getBoundingClientRect(), vp = container.value.getBoundingClientRect()
    const r = onPage(view.viewport, target.bbox)
    const top = box.top + r.top * (box.height / view.viewport.height)
    container.value.scrollTop += top - vp.top - Math.max(16, (vp.height - (r.bottom - r.top) * (box.height / view.viewport.height)) / 3)
  }

  async function focusBlock(id, { from = "pane", page = state.page } = {}) {
    state.focus = id
    state.hover = id
    state.page = page
    await nextTick()
    redraw()
    if (from === "pane") {
      scrollPdfTo({ id, page })
    } else {
      const card = document.querySelector(`[data-block-card="${id}"]`)
      card?.scrollIntoView({ block: "center", behavior: "smooth" })
    }
  }

  function clearFocus() {
    state.focus = ""
    state.hover = ""
    redraw()
  }

  // ---- 图表 / 公式 / 表格：按块裁图，重排时原样保留 ---------------------
  async function figureImage(n, block) {
    const key = `${n}:${block.id}`
    if (state.figures[key]) return state.figures[key]
    const doc = getDoc?.()
    if (!doc) return ""
    const view = getViewer()?.getPageView(n - 1)
    const pageWidth = view?.viewport?.width || 600
    const boxW = Math.max(0.05, block.bbox[2] - block.bbox[0])
    const scale = Math.min(4, Math.max(1.2, 900 / (boxW * pageWidth)))
    try {
      const page = await doc.getPage(n)
      const vp = page.getViewport({ scale })
      const canvas = document.createElement("canvas")
      canvas.width = Math.floor(vp.width); canvas.height = Math.floor(vp.height)
      await page.render({ canvasContext: canvas.getContext("2d"), viewport: vp }).promise
      const [x0, y0, x1, y1] = block.bbox
      const pad = 2
      const sx = Math.max(0, Math.floor(x0 * vp.width) - pad), sy = Math.max(0, Math.floor((1 - y1) * vp.height) - pad)
      const sw = Math.min(vp.width - sx, Math.ceil((x1 - x0) * vp.width) + pad * 2)
      const sh = Math.min(vp.height - sy, Math.ceil((y1 - y0) * vp.height) + pad * 2)
      const out = document.createElement("canvas")
      out.width = Math.max(1, sw); out.height = Math.max(1, sh)
      out.getContext("2d").drawImage(canvas, sx, sy, sw, sh, 0, 0, sw, sh)
      state.figures[key] = out.toDataURL("image/png")
      return state.figures[key]
    } catch {
      return ""
    }
  }

  return { state, bind, loadPage, translatePage, pageChanged, redraw, draw, focusBlock, scrollPdfTo,
    clearFocus, figureImage, VISIBLE }
}

