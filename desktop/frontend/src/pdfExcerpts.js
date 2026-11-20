import { nextTick, reactive } from "vue"
import { apiGet, apiPost } from "./api"
import { findSelection, ordered, readSelection, toPdfRect } from "./pdfSelection"

export const matrixFields = { type: "类别", material: "材料", pressure: "压力", facility: "装置 / 方法", diagnostics: "诊断方法", result: "结论" }
export const sourceLink = /^#\/reader\/[0-9a-f]{32}\?excerpt=[0-9a-f]{32}$/

function onPage(vp, [left, bottom, right, top]) {
  const [x, y, endX, endY] = vp.viewBox
  const point = (cx, cy) => vp.convertToViewportPoint(x + cx * (endX - x), y + cy * (endY - y))
  return ordered(...point(left, bottom), ...point(right, top))
}

export function usePdfExcerpts(container, getViewer, attachment) {
  const state = reactive({ shown: false, items: [], selected: "", draft: null, picking: false, saving: false, message: "",
    selection: null, removed: null, translating: false, translateError: "", conflict: false })
  const endpoint = () => "/api/reader/" + attachment.value.id + "/excerpts"
  let drag, pendingFocus, translationRequest, selectionFrame, selecting = false
  let itemChanges = 0
  let preferredColor = "yellow", preferredStyle = "highlight"

  function draw(view) {
    const surface = view?.div.querySelector(".canvasWrapper")
    if (!surface || !view.pdfPage) return
    let layer = surface.querySelector(".excerpt-layer")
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
      for (const rect of item.rects) {
        const [left, top, right, bottom] = onPage(view.viewport, rect)
        const mark = document.createElement("span")
        mark.dataset.excerpt = item.id
        mark.dataset.color = item.color || "yellow"
        mark.dataset.style = item.style || "highlight"
        mark.className = "excerpt-mark " + item.kind + (item.id === state.selected || item === state.draft ? " current" : "")
        Object.assign(mark.style, {
          left: left / view.viewport.width * 100 + "%", top: top / view.viewport.height * 100 + "%",
          width: (right - left) / view.viewport.width * 100 + "%", height: (bottom - top) / view.viewport.height * 100 + "%",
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
      pendingFocus = null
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
  }
  function selectText(action = "note") {
    if (state.draft || state.picking || state.saving) return
    const selected = state.selection || readSelection(container.value, getViewer())
    if (!selected?.rects) {
      state.message = selected?.error || "先在同一页拖动选择原文。"
      state.shown = true
      return
    }
    const { page, rects, quote } = selected
    const existing = findSelection(state.items, selected)
    state.selection = null
    window.getSelection()?.removeAllRanges()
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
    function updateSelection() {
      cancelAnimationFrame(selectionFrame)
      selectionFrame = requestAnimationFrame(() => {
        if (signal.aborted || selecting || state.draft || state.picking || state.saving) return
        if (document.activeElement?.closest(".selection-tools") && state.selection) return
        state.selection = readSelection(el, getViewer())
      })
    }
    document.addEventListener("selectionchange", updateSelection, { signal })
    el.addEventListener("scroll", updateSelection, { passive: true, signal })
    window.addEventListener("resize", updateSelection, { signal })
    document.addEventListener("pointerdown", event => {
      if (!event.target.closest(".selection-tools")) state.selection = null
      selecting = el.contains(event.target)
    }, opts)
    function finishSelection() { selecting = false; updateSelection() }
    document.addEventListener("pointerup", finishSelection, { signal })
    document.addEventListener("pointercancel", finishSelection, { signal })
    el.addEventListener("click", event => {
      if (state.draft || state.picking || state.saving || !window.getSelection()?.isCollapsed || event.target.closest("a")) return
      const view = pageView(event.target), surface = view?.div.querySelector(".canvasWrapper")
      if (!surface) return
      const box = surface.getBoundingClientRect()
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) return
      const [x, y] = toPdfRect(view, box, event.clientX, event.clientY, event.clientX, event.clientY)
      const item = state.items.findLast(item => item.page === view.id && item.rects.some(([l,b,r,t]) => x >= l && x <= r && y >= b && y <= t))
      if (item) { state.shown = true; state.selected = item.id; state.message = ""; redraw() }
    }, { signal })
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
        if (state.picking) cancel()
        if (state.selection) { state.selection = null; window.getSelection()?.removeAllRanges() }
      }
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
      const item = revision == null ? await apiPost(endpoint(), draft) : await apiPost(endpoint() + "/" + draft.id + "/update",
        { color, style, comment, translation, revision })
      retain(item)
      if (item.kind === "text") { preferredColor = color; preferredStyle = style }
      state.draft = null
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
    try {
      const saved = await apiPost(endpoint() + "/" + item.id + "/update", { revision: item.revision, archived })
      retain(saved)
      state.removed = archived ? saved : null
      state.selected = archived ? "" : saved.id
      state.message = archived ? "摘录已移除，笔记中的出处仍可定位。" : "摘录已恢复"
      redraw()
    } catch (err) { await load(item.id); state.message = err.message }
    finally { state.saving = false }
  }
  return { state, load, draw, redraw, bind, focus, selectText, beginArea, cancel, saveDraft, edit, archive, reloadEdit, translate, stopTranslation }
}
