import { nextTick, reactive } from "vue"
import { apiGet, apiPost } from "./api"
import { findSelection, indexTextPositions, ordered, readSelection, toPdfRect } from "./pdfSelection"
import { bindTextDrag } from "./pdfTextDrag"
import { glyphLocator } from "./pdfGlyphs"

export const matrixFields = { type: "类别", material: "材料", pressure: "压力", facility: "装置 / 方法", diagnostics: "诊断方法", result: "结论" }
export const sourceLink = /^#\/reader\/[0-9a-f]{32}\?excerpt=[0-9a-f]{32}$/

function onPage(vp, [left, bottom, right, top]) {
  const [x, y, endX, endY] = vp.viewBox
  const point = (cx, cy) => vp.convertToViewportPoint(x + cx * (endX - x), y + cy * (endY - y))
  return ordered(...point(left, bottom), ...point(right, top))
}

// 同一行的碎片矩形（上标、连字符断行、符号）并成一条，避免出现 3–4px 宽的窄条色块。
function mergeRect(rects, kind) {
  if (!rects?.length) return rects || []
  if (kind !== "text") return rects
  const rows = []
  for (const rect of [...rects].sort((a, b) => (a[3] - b[3]) || (a[0] - b[0]))) {
    const row = rows.find(r => Math.min(r[3], rect[3]) - Math.max(r[1], rect[1]) > (rect[3] - rect[1]) * 0.6)
    if (row && rect[0] - row[2] < 4 && row[0] - rect[2] < 4) {
      row[0] = Math.min(row[0], rect[0]); row[1] = Math.min(row[1], rect[1])
      row[2] = Math.max(row[2], rect[2]); row[3] = Math.max(row[3], rect[3])
    } else rows.push([...rect])
  }
  return rows
}

export function usePdfExcerpts(container, getViewer, attachment) {
  const state = reactive({ shown: false, items: [], selected: "", draft: null, picking: false, saving: false, message: "",
    selection: null, menu: null, relocating: null, replaced: false, removed: null, translating: false, translateError: "", conflict: false })
  const endpoint = () => "/api/reader/" + attachment.value.id + "/excerpts"
  let drag, pendingFocus, translationRequest, selectionFrame, pointerText, selecting = false
  let itemChanges = 0
  let preferredColor = "yellow", preferredStyle = "highlight"
  const pageText = new WeakMap()
  const glyphPages = new Map()
  let readerSignal
  function metrics(view) {
    if (glyphPages.has(view.id)) return glyphPages.get(view.id)
    const entry = { locate: null, loaded: false }
    glyphPages.set(view.id, entry)
    if (glyphPages.size > 12) glyphPages.delete(glyphPages.keys().next().value)
    entry.ready = fetch("/api/reader/" + attachment.value.id + "/pages/" + view.id + "/text-layout", { signal: readerSignal })
      .then(res => res.ok ? res.json() : null)
      .then(layout => { if (layout && !readerSignal.aborted) entry.locate = glyphLocator(view,layout) })
      .catch(() => {}) // 空文本、不可解析的字体或断线时照常使用 PDF.js 文字层。
      .finally(() => {
        entry.loaded = true
        pageText.delete(view)
        if (!readerSignal.aborted && view.div.isConnected) draw(view)
      })
    return entry
  }
  const glyphsFor = view => glyphPages.get(view.id)?.locate

  function textRendered(view) {
    pageText.delete(view)
    metrics(view)
    draw(view)
  }

  function draw(view) {
    const surface = view?.div.querySelector(".canvasWrapper")
    if (!surface || !view.pdfPage) return
    let layer = surface.querySelector(".excerpt-layer:not(.drag-preview)")
    const items = state.items.filter(item => item.page === view.id && item.id !== state.draft?.id)
    if (state.removed && state.removed.id === state.selected && state.removed.page === view.id) items.push(state.removed)
    if (state.draft?.page === view.id) items.push(state.draft)
    if (!items.length) { layer?.remove(); return }
    if (!layer) {
      layer = document.createElement("div")
      layer.className = "excerpt-layer"
      layer.setAttribute("aria-hidden", "true")
      surface.append(layer)
    }
    const fragment = document.createDocumentFragment()
    for (const item of items) {
      let rects = item.rects
      if (item.kind === "text" && item.revision != null && glyphPages.get(view.id)?.loaded && !(item === state.draft && state.replaced)) {
        if (!pageText.has(view)) {
          const locate = indexTextPositions(view, glyphsFor(view))
          if (locate) pageText.set(view, locate)
        }
        rects = pageText.get(view)?.(item) || rects
      }
      for (const rect of mergeRect(rects, item.kind)) {
        const [left, top, right, bottom] = onPage(view.viewport, rect)
        const mark = document.createElement("span")
        mark.dataset.excerpt = item.id
        mark.dataset.color = item.color || "yellow"
        mark.dataset.style = item.style || "highlight"
        mark.className = "excerpt-mark " + item.kind + (item.id === state.selected || item === state.draft ? " current" : "")
        // 文字高亮的色带比字形框上下各放宽 0.7px：贴住笔画又不压到相邻行。
        const inset = item.kind === "text" && (item.style || "highlight") === "highlight" ? -0.7 : 0
        Object.assign(mark.style, {
          left: left / view.viewport.width * 100 + "%", top: (top + inset) / view.viewport.height * 100 + "%",
          width: (right - left) / view.viewport.width * 100 + "%", height: (bottom - top - inset * 2) / view.viewport.height * 100 + "%",
        })
        fragment.append(mark)
      }
    }
    layer.replaceChildren(fragment)
    if (pendingFocus && pendingFocus.page === view.id) {
      const mark = layer.querySelector('[data-excerpt="' + pendingFocus.id + '"]')
      if (!mark) return
      const box = mark.getBoundingClientRect(), viewport = container.value.getBoundingClientRect()
      container.value.scrollTop += box.top - viewport.top - Math.max(12, (viewport.height - box.height) / 3)
      if (box.left < viewport.left || box.right > viewport.right) {
        container.value.scrollLeft += box.left - viewport.left - 16
      }
      if (pendingFocus.kind !== "text" || glyphPages.get(view.id)?.loaded) pendingFocus = null
    }
  }
  function redraw() {
    for (const view of getViewer()?.getCachedPageViews() || []) draw(view)
  }
  function pageView(node) {
    const page = node?.closest(".page[data-page-number]")
    if (page && container.value.contains(page)) return getViewer().getPageView(Number(page.dataset.pageNumber) - 1)
  }
  async function focus(item) {
    if (state.draft) return
    state.shown = true
    state.menu = null
    state.selected = item.id
    pendingFocus = item
    await nextTick()
    const viewer = getViewer()
    if (!viewer) return
    viewer.currentPageNumber = item.page
    redraw()
    draw(viewer.getPageView(item.page - 1))
  }
  async function load(sourceId) {
    try {
      let before, rows
      do {
        before = itemChanges
        rows = await apiGet(endpoint())
        if (!container.value) return
      } while (before !== itemChanges)
      state.items = rows
      if (sourceId) {
        const item = state.items.find(x => x.id === sourceId) || await apiGet(endpoint() + "/" + sourceId)
        if (!container.value) return
        if (item.archived) state.removed = item
        await focus(item)
      } else redraw()
    } catch (err) { state.shown = true; state.message = "摘录加载失败。 " + err.message }
  }
  function beginDraft(kind, view, rects, quote = "", existing = null) {
    stopTranslation()
    pointerText?.clear()
    state.menu = null
    state.relocating = null
    state.replaced = false
    state.selection = null
    state.translateError = ""
    state.conflict = false
    state.message = ""
    state.selected = ""
    state.draft = existing ? { ...existing } : { id: crypto.randomUUID().replaceAll("-", ""), page: view.id, kind, rects,
      quote, comment: "", translation: "", color: preferredColor, style: kind === "text" ? preferredStyle : "highlight" }
    state.shown = true
    state.picking = false
    draw(view)
  }
  function edit(item) {
    if (!item || item.archived || state.saving) return
    beginDraft(item.kind, getViewer().getPageView(item.page - 1), item.rects, item.quote, item)
    nextTick(() => document.querySelector(".excerpt-panel textarea")?.focus({ preventScroll: true }))
  }
  function relocate(item) {
    if (!item || item.archived || item.kind !== "text" || state.saving) return
    state.menu = null
    state.relocating = item
    state.selected = item.id
    state.shown = true
    state.message = ""
  }
  async function selectText(action = "note") {
    if (state.draft || state.picking || state.saving) return
    let selected = state.selection || readSelection(container.value, getViewer(), glyphsFor)
    if (!selected?.rects) {
      state.message = selected?.error || "先在同一页拖动选择原文。"
      state.shown = true
      return
    }
    if (!pointerText?.active) {
      const view = getViewer().getPageView(selected.page - 1)
      const data = metrics(view)
      if (!data.loaded) await data.ready
      if (!container.value || state.draft || state.saving) return
      const current = readSelection(container.value, getViewer(), glyphsFor)
      if (current?.quote === selected.quote && current.page === selected.page && current.textOffset === selected.textOffset) selected = current
    }
    const { page, rects, quote } = selected
    const existing = findSelection(state.items, selected)
    state.selection = null
    pointerText?.clear()
    window.getSelection()?.removeAllRanges()
    if (state.relocating) {
      const item = state.relocating
      beginDraft("text", getViewer().getPageView(page - 1), rects, quote, item)
      state.replaced = true
      Object.assign(state.draft, { page, rects, quote, text_offset: selected.textOffset, translation: quote === item.quote ? item.translation : "" })
      redraw()
      return
    }
    if (action === "highlight" && existing?.style === "highlight") { focus(existing); return }
    beginDraft("text", getViewer().getPageView(page - 1), rects, quote, existing)
    if (!existing) state.draft.text_offset = selected.textOffset
    if (action === "highlight") {
      state.draft.style = "highlight"
      saveDraft()
    }
    else if (action === "translate" && !state.draft.translation) translate()
    else if (action === "note") nextTick(() => document.querySelector(".excerpt-panel textarea")?.focus())
  }
  function stopTranslation() {
    translationRequest?.abort()
    translationRequest = null
    state.translating = false
  }
  async function translate() {
    const draft = state.draft
    if (!draft || draft.kind !== "text" || state.translating) return
    const request = new AbortController()
    translationRequest = request
    state.translating = true
    state.translateError = ""
    try {
      const out = await apiPost("/api/reader/" + attachment.value.id + "/translate", { text: draft.quote }, request.signal)
      if (!request.signal.aborted && state.draft === draft) draft.translation = out.translation
    } catch (err) {
      if (!request.signal.aborted && state.draft === draft) state.translateError = err.message
    } finally {
      if (translationRequest === request) { state.translating = false; translationRequest = null }
    }
  }
  function cancel() {
    if (state.saving) return
    stopTranslation()
    state.translateError = ""
    state.conflict = false
    state.relocating = null
    state.replaced = false
    if (state.draft?.revision != null) state.selected = state.draft.id
    if (drag && container.value?.hasPointerCapture(drag.pointer)) container.value.releasePointerCapture(drag.pointer)
    drag = null
    state.draft = null
    state.picking = false
    state.message = ""
    redraw()
  }
  function beginArea() {
    state.selection = null
    state.shown = true
    state.picking = true
    state.message = "在同一页拖出矩形，按 Esc 可取消。"
  }
  function bind(signal) {
    const el = container.value, opts = { capture: true, signal }
    readerSignal = signal
    pointerText = bindTextDrag(el, pageView, metrics, () => !state.draft && !state.picking && !state.saving,
      value => { state.selection = value }, signal)
    function updateSelection() {
      cancelAnimationFrame(selectionFrame)
      selectionFrame = requestAnimationFrame(() => {
        if (signal.aborted || selecting || state.draft || state.picking || state.saving) return
        if (document.activeElement?.closest(".selection-tools") && state.selection) return
        if (pointerText.active) {
          if (state.selection) state.selection.anchor = pointerText.anchor()
          return
        }
        state.selection = readSelection(el, getViewer(), glyphsFor)
      })
    }
    document.addEventListener("selectionchange", updateSelection, { signal })
    el.addEventListener("scroll", () => { state.menu = null; updateSelection() }, { passive: true, signal })
    window.addEventListener("resize", updateSelection, { signal })
    document.addEventListener("pointerdown", event => {
      if (!event.target.closest(".selection-tools, [data-use-selection]")) {
        state.menu = null
        pointerText.clear()
        state.selection = null
      }
      selecting = el.contains(event.target)
    }, opts)
    function finishSelection() { selecting = false; updateSelection() }
    document.addEventListener("pointerup", finishSelection, { signal })
    document.addEventListener("pointercancel", finishSelection, { signal })
    function markMenu(event) {
      if (state.draft || state.relocating || state.picking || state.saving || !window.getSelection()?.isCollapsed || event.target.closest("a")) return
      const view = pageView(event.target)
      if (!view) return
      let hit, area = Infinity
      for (const mark of view.div.querySelectorAll(".excerpt-mark")) {
        const r = mark.getBoundingClientRect()
        if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) continue
        if (r.width*r.height <= area) { hit = mark.dataset.excerpt; area = r.width*r.height }
      }
      const item = hit && state.items.find(row => row.id === hit)
      if (!item) return
      event.preventDefault()
      event.stopPropagation()
      state.selected = item.id
      state.message = ""
      state.menu = { item, x: Math.max(86,Math.min(window.innerWidth-86,event.clientX)), y: Math.min(window.innerHeight-42,event.clientY+7) }
      redraw()
    }
    el.addEventListener("click", markMenu, opts)
    el.addEventListener("contextmenu", markMenu, opts)
    signal.addEventListener("abort", () => { cancelAnimationFrame(selectionFrame); stopTranslation() }, { once: true })
    el.addEventListener("pointerdown", event => {
      if (!state.picking || drag || event.button !== 0) return
      const view = pageView(event.target)
      if (!view?.div.querySelector(".canvasWrapper")) return
      event.preventDefault()
      el.setPointerCapture(event.pointerId)
      drag = { view, pointer: event.pointerId, x: event.clientX, y: event.clientY }
      beginDraft("area", view, [])
      state.picking = true
    }, opts)
    function updateDrag(event) {
      const box = drag.view.div.querySelector(".canvasWrapper").getBoundingClientRect()
      state.draft.rects = [toPdfRect(drag.view, box, drag.x, drag.y, event.clientX, event.clientY)]
      draw(drag.view)
    }
    el.addEventListener("pointermove", event => {
      if (event.pointerId === drag?.pointer) updateDrag(event)
    }, opts)
    el.addEventListener("pointerup", event => {
      if (event.pointerId !== drag?.pointer) return
      if (Math.abs(event.clientX - drag.x) < 3 || Math.abs(event.clientY - drag.y) < 3) { cancel(); beginArea(); return }
      updateDrag(event)
      drag = null
      state.picking = false
      el.releasePointerCapture(event.pointerId)
    }, opts)
    el.addEventListener("lostpointercapture", () => { if (drag) cancel() }, opts)
    document.addEventListener("keydown", event => {
      if (event.key === "Escape") {
        state.menu = null
        if (state.picking || state.relocating) cancel()
        if (state.selection || pointerText.active) { pointerText.clear(); state.selection = null; window.getSelection()?.removeAllRanges() }
      }
      if (["ArrowLeft","ArrowRight","ArrowUp","ArrowDown","Home","End"].includes(event.key) || (event.key.toLowerCase() === "a" && (event.ctrlKey || event.metaKey))) pointerText.clear()
      if (event.key === "Tab" && !event.shiftKey && state.selection?.anchor && !event.target.closest(".selection-tools")) {
        const button = document.querySelector(".selection-tools button")
        if (button) { event.preventDefault(); button.focus({ preventScroll: true }) }
      }
    }, { signal })
  }
  function retain(item) {
    itemChanges++
    state.items = [...state.items.filter(x => x.id !== item.id), ...(item.archived ? [] : [item])].sort((a, b) => a.page - b.page)
  }
  async function saveDraft() {
    const draft = state.draft
    if (!draft || state.saving || state.picking || state.translating) return
    state.saving = true
    try {
      const { color, style, comment, translation, revision } = draft
      const placement = state.replaced ? { page: draft.page, rects: draft.rects, quote: draft.quote, text_offset: draft.text_offset } : undefined
      const item = revision == null ? await apiPost(endpoint(), draft) : await apiPost(endpoint() + "/" + draft.id + "/update",
        { color, style, comment, translation, revision, placement })
      retain(item)
      if (item.kind === "text") { preferredColor = color; preferredStyle = style }
      state.draft = null
      state.replaced = false
      state.selected = item.id
      state.message = "摘录已保存"
      redraw()
      return item
    } catch (err) { state.message = "保存失败。 " + err.message; state.conflict = err.status === 409 }
    finally { state.saving = false }
  }
  async function reloadEdit() {
    if (!state.draft || state.saving) return
    try {
      const item = await apiGet(endpoint() + "/" + state.draft.id)
      cancel()
      retain(item)
      if (item.archived) { state.removed = item; await focus(item) } else edit(item)
    } catch (err) { state.message = err.message }
  }
  async function archive(item, archived) {
    if (!item || state.saving) return
    state.saving = true
    state.menu = null
    state.shown = true
    try {
      const saved = await apiPost(endpoint() + "/" + item.id + "/update", { revision: item.revision, archived })
      retain(saved)
      state.removed = archived ? saved : null
      state.selected = archived ? "" : saved.id
      state.message = archived ? "批注已删除" : "批注已恢复"
      redraw()
    } catch (err) { await load(item.id); state.message = err.message }
    finally { state.saving = false }
  }
  return { state, load, draw, redraw, textRendered, bind, focus, selectText, beginArea, cancel, saveDraft, edit, relocate, archive, reloadEdit, translate, stopTranslation }
}
