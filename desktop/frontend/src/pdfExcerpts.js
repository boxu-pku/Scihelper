import { nextTick, reactive } from "vue"
import { apiGet, apiPost } from "./api"

export const matrixFields = { type: "类别", material: "材料", pressure: "压力", facility: "装置 / 方法", diagnostics: "诊断方法", result: "结论" }
export const sourceLink = /^#\/reader\/[0-9a-f]{32}\?excerpt=[0-9a-f]{32}$/

// 存下原始 PDF 裁切框中的比例坐标。缩放、页面旋转及页面在窗口中的位置只参与显示换算。
function ordered(x1, y1, x2, y2) {
  return [Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2)]
}
function toPdfRect(view, box, left, top, right, bottom) {
  const vp = view.viewport
  const [x, y, endX, endY] = vp.viewBox
  const point = (cx, cy) => {
    const [px, py] = vp.convertToPdfPoint((cx - box.left) / box.width * vp.width, (cy - box.top) / box.height * vp.height)
    const clamp = n => Math.max(0, Math.min(1, n))
    return [clamp((px - x) / (endX - x)), clamp((py - y) / (endY - y))]
  }
  return ordered(...point(left, top), ...point(right, bottom))
}
function onPage(vp, [left, bottom, right, top]) {
  const [x, y, endX, endY] = vp.viewBox
  const point = (cx, cy) => vp.convertToViewportPoint(x + cx * (endX - x), y + cy * (endY - y))
  return ordered(...point(left, bottom), ...point(right, top))
}

export function usePdfExcerpts(container, getViewer, attachment) {
  const state = reactive({ shown: false, items: [], selected: "", draft: null, picking: false, saving: false, message: "" })
  const endpoint = () => "/api/reader/" + attachment.value.id + "/excerpts"
  let drag, pendingFocus

  function draw(view) {
    const surface = view?.div.querySelector(".canvasWrapper")
    if (!surface || !view.pdfPage) return
    let layer = surface.querySelector(".excerpt-layer")
    const items = state.items.filter(item => item.page === view.id)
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
      state.items = await apiGet(endpoint())
      if (!container.value) return
      if (sourceId) {
        const item = state.items.find(x => x.id === sourceId)
        if (item) await focus(item)
        else { state.shown = true; state.message = "这份 PDF 中找不到链接指定的摘录。" }
      } else redraw()
    } catch (err) { state.shown = true; state.message = "摘录加载失败。 " + err.message }
  }
  function beginDraft(kind, view, rects, quote = "") {
    state.message = ""
    state.selected = ""
    state.draft = { id: crypto.randomUUID().replaceAll("-", ""), page: view.id, kind, rects, quote, comment: "" }
    state.shown = true
    state.picking = false
    draw(view)
  }
  function selectText() {
    const selection = window.getSelection()
    if (!selection?.rangeCount || selection.isCollapsed) {
      state.message = "先在同一页拖动选择原文，再点「高亮选文」。"
      state.shown = true
      return
    }
    const range = selection.getRangeAt(0)
    const element = node => node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement
    const layer = element(range.startContainer)?.closest(".textLayer")
    const view = pageView(layer)
    if (!view || !layer.contains(range.endContainer)) {
      state.shown = true; state.message = "请选择同一页内的 PDF 正文。"; return
    }
    const box = view.div.querySelector(".canvasWrapper").getBoundingClientRect()
    const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT)
    const rects = [], quote = selection.toString().trim()
    while (walker.nextNode()) {
      const node = walker.currentNode
      if (!node.textContent.trim() || !range.intersectsNode(node)) continue
      const part = document.createRange()
      part.setStart(node, node === range.startContainer ? range.startOffset : 0)
      part.setEnd(node, node === range.endContainer ? range.endOffset : node.length)
      for (const rect of part.getClientRects()) {
        const coords = toPdfRect(view, box, rect.left, rect.top, rect.right, rect.bottom)
        if (coords[2] > coords[0] && coords[3] > coords[1]) rects.push(coords)
      }
    }
    if (!quote || !rects.length || quote.length > 16000 || rects.length > 1024) {
      state.shown = true; state.message = "请选择一段不超过 16000 字的单页正文。"; return
    }
    beginDraft("text", view, rects, quote)
    selection.removeAllRanges()
  }
  function cancel() {
    if (drag && container.value?.hasPointerCapture(drag.pointer)) container.value.releasePointerCapture(drag.pointer)
    drag = null
    state.draft = null
    state.picking = false
    state.message = ""
    redraw()
  }
  function beginArea() {
    state.shown = true
    state.picking = true
    state.message = "在同一页拖出矩形，按 Esc 可取消。"
  }
  function bind(signal) {
    const el = container.value, opts = { capture: true, signal }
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
    document.addEventListener("keydown", event => { if (event.key === "Escape" && state.picking) cancel() }, { signal })
  }
  async function saveDraft() {
    if (!state.draft || state.saving || state.picking) return
    state.saving = true
    try {
      const item = await apiPost(endpoint(), state.draft)
      state.items = [...state.items.filter(x => x.id !== item.id), item].sort((a, b) => a.page - b.page)
      state.draft = null
      state.selected = item.id
      state.message = "摘录已保存"
      redraw()
    } catch (err) { state.message = "保存失败。 " + err.message }
    finally { state.saving = false }
  }
  return { state, load, draw, bind, focus, selectText, beginArea, cancel, saveDraft }
}
