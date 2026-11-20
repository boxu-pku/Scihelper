import { textBounds, toPdfRect, toolbarAnchor } from "./pdfSelection"

function nodeRange(node, from = 0, to = node.length) {
  const range = document.createRange()
  range.setStart(node, from)
  range.setEnd(node, to)
  return range
}

function pageRuns(layer, glyphBounds) {
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT), runs = []
  let offset = 0
  while (walker.nextNode()) {
    const node = walker.currentNode
    if (node.data.trim() && !node.parentElement.closest('[role="img"], .endOfContent')) {
      const box = glyphBounds?.(node) || textBounds(nodeRange(node))
      if (box.right > box.left && box.bottom > box.top) runs.push({ node, box, offset, glyphBounds })
    }
    offset += node.length
  }
  return runs
}

function readingAxes(node, layer) {
  const span = node.parentElement.closest("span"), css = getComputedStyle(span)
  const matrix = new DOMMatrixReadOnly(css.transform === "none" ? undefined : css.transform)
  const angle = Math.atan2(matrix.b, matrix.a) * 180 / Math.PI + Number(layer.dataset.mainRotation || 0)
  const rotation = (Math.round(angle / 90) % 4 + 4) % 4
  const along = [1, 1, -1, -1][rotation] * (css.direction === "rtl" ? -1 : 1)
  const down = [1, -1, -1, 1][rotation]
  return rotation % 2 ? { u: (x,y) => along*y, v: (x,y) => down*x } : { u: (x,y) => along*x, v: (x,y) => down*y }
}

function visualRows(runs, { u, v }) {
  for (const run of runs) {
    const { left, right, top, bottom } = run.box
    const a = u(left,top), b = u(right,bottom), c = v(left,top), d = v(right,bottom)
    Object.assign(run, { left: Math.min(a,b), right: Math.max(a,b), middle: (c+d)/2, height: Math.abs(c-d) })
  }
  runs.sort((a,b) => a.middle - b.middle || a.left - b.left)
  const rows = []
  for (const run of runs) {
    let row = rows.at(-1)
    if (!row || run.middle - row.middle > Math.min(row.height, run.height) * 0.55) {
      row = { middle: run.middle, height: run.height, runs: [], segments: [], index: rows.length }
      rows.push(row)
    }
    row.runs.push(run)
  }
  for (const row of rows) {
    row.runs.sort((a,b) => a.left - b.left)
    for (const run of row.runs) {
      let segment = row.segments.at(-1)
      if (!segment || run.left - segment.right > row.height * 1.5) {
        segment = { row, left: run.left, right: run.right, runs: [] }
        row.segments.push(segment)
      }
      segment.right = Math.max(segment.right, run.right)
      run.segment = segment
      segment.runs.push(run)
    }
  }
  return rows
}

const graphemes = new Intl.Segmenter(undefined, { granularity: "grapheme" })
function caret(run, inline, axes, shift = 0) {
  // 浏览器 Range 提供字形的真实宽度，包括连字、上标和 CJK 字符。
  if (!run.carets) {
    run.carets = []
    for (const { index, segment } of graphemes.segment(run.node.data)) {
      // 空格跨越的距离取决于 PDF 的字距，边界由下一可见字形决定。
      if (run.glyphBounds && !segment.trim()) continue
      const r = run.glyphBounds?.(run.node,index,index+segment.length) || nodeRange(run.node, index, index + segment.length).getBoundingClientRect()
      run.carets.push({ index, center: axes.u((r.left+r.right)/2, (r.top+r.bottom)/2) + shift })
    }
  }
  return run.carets.find(p => inline < p.center)?.index ?? run.node.length
}

function endpoint(segment, inline, axes, shift) {
  const dist = r => Math.max(r.left - inline, inline - r.right, 0)
  const run = segment.runs.reduce((best,r) => dist(r) < dist(best) ? r : best)
  return { run, offset: caret(run, inline, axes, shift) }
}

function columnPart(row, source) {
  if (row === source.row) return source
  const siblings = source.row.segments, i = siblings.indexOf(source)
  const lo = i ? (siblings[i-1].right + source.left) / 2 : -Infinity
  const hi = i+1 < siblings.length ? (source.right + siblings[i+1].left) / 2 : Infinity
  let best, score = -Infinity
  for (const part of row.segments) {
    if (part.right < lo || part.left > hi) continue
    const overlap = Math.min(source.right, part.right) - Math.max(source.left, part.left)
    if (overlap > score) { best = part; score = overlap }
  }
  return best
}

function dragLayout(view, layer, x, y, glyphBounds) {
  const surface = view.div.querySelector(".canvasWrapper"), box = surface.getBoundingClientRect()
  const runs = pageRuns(layer,glyphBounds)
  const hits = runs.filter(({box:r}) => x >= r.left-1 && x <= r.right+1 && y >= r.top-1 && y <= r.bottom+1)
  if (!hits.length) return
  const hitElement = document.elementFromPoint(x,y)
  const anchor = hits.find(r => r.node.parentElement.contains(hitElement)) || hits[0]
  const axes = readingAxes(anchor.node, layer), rows = visualRows(runs, axes)
  const source = anchor.segment
  const start = { run: anchor, offset: caret(anchor, axes.u(x,y), axes) }
  const parts = rows.map(row => columnPart(row, source)).filter(Boolean)
  function select(clientX, clientY) {
    const endPage = document.elementFromPoint(clientX,clientY)?.closest(".page[data-page-number]")
    if (endPage && endPage !== view.div) return { error: "跨页文字请分段选择。" }
    const now = surface.getBoundingClientRect()
    if (!layer.isConnected || Math.abs(box.width-now.width) > 1 || Math.abs(box.height-now.height) > 1) return
    const dx = box.left-now.left, dy = box.top-now.top
    const inline = axes.u(clientX+dx, clientY+dy), block = axes.v(clientX+dx, clientY+dy)
    const endPart = parts.reduce((best,p) => Math.abs(block-p.row.middle) < Math.abs(block-best.row.middle) ? p : best, source)
    const end = endpoint(endPart, inline, axes, axes.u(dx,dy))
    const reverse = endPart.row.index < source.row.index || (endPart === source && (end.run.left < anchor.left || (end.run === anchor && end.offset < start.offset)))
    const [first,last] = reverse ? [end,start] : [start,end]
    const rects = [], ranges = [], screenRects = [], lines = []
    let textOffset, count = 0
    for (const part of parts) {
      if (part.row.index < first.run.segment.row.index || part.row.index > last.run.segment.row.index) continue
      let line = "", previous
      for (const run of part.runs) {
        if ((part === first.run.segment && run.left < first.run.left) || (part === last.run.segment && run.left > last.run.left)) continue
        const from = run === first.run ? first.offset : 0
        const to = run === last.run ? last.offset : run.node.length
        if (from >= to) continue
        const text = run.node.data.slice(from,to)
        const range = nodeRange(run.node, from, to), r = glyphBounds?.(run.node,from,to) || textBounds(range)
        if (r.right <= r.left || r.bottom <= r.top) continue
        if (previous && run.left-previous.right > 0.14 * run.height && !/\s$/.test(line) && !/^\s/.test(text)) line += " "
        line += text
        previous = run
        const nonspace = text.search(/\S/u)
        if (nonspace >= 0) textOffset ??= run.offset + from + nonspace
        ranges.push(range)
        screenRects.push(r)
        rects.push(toPdfRect(view, now, r.left, r.top, r.right, r.bottom))
        count += text.length
        if (count > 16000 || ranges.length > 1024) return { error: "选区过长，请分段选择。" }
      }
      if (line.trim()) lines.push(line.trim())
    }
    const quote = lines.join("\n")
    if (quote) return { page: view.id, rects, quote, textOffset, ranges, screenRects, reverse }
  }
  return { surface, layer, select }
}

// 鼠标按纸面行、栏和字形拖选。双击选词、键盘选字和触摸手柄继续使用浏览器的选区。
export function bindTextDrag(el, pageView, metrics, enabled, publish, signal) {
  const opts = { capture: true, signal }
  let drag, saved, preview, frame, latestMove, ignoreClick = false
  function clear() {
    cancelAnimationFrame(frame)
    frame = latestMove = null
    drag = saved = null
    ignoreClick = false
    preview?.remove()
    preview = null
    el.classList.remove("precise-selection")
  }
  function anchor() {
    const rects = preview?.children
    if (!rects?.length || !saved || drag) return
    const bounds = el.getBoundingClientRect()
    const marks = Array.from(rects)
    if (!saved.reverse) marks.reverse()
    for (const mark of marks) {
      const point = toolbarAnchor(bounds, mark.getBoundingClientRect())
      if (point) return point
    }
  }
  function paint(layout, selected) {
    preview?.remove()
    preview = null
    if (!selected?.ranges.length) return
    const box = layout.surface.getBoundingClientRect()
    preview = document.createElement("div")
    preview.className = "excerpt-layer drag-preview"
    preview.setAttribute("aria-hidden", "true")
    const fragment = document.createDocumentFragment()
    for (const r of selected.screenRects) {
      const mark = document.createElement("span")
      Object.assign(mark.style, { left: (r.left-box.left)/box.width*100+"%", top: (r.top-box.top)/box.height*100+"%",
        width: (r.right-r.left)/box.width*100+"%", height: (r.bottom-r.top)/box.height*100+"%" })
      fragment.append(mark)
    }
    preview.append(fragment)
    layout.surface.append(preview)
  }
  el.addEventListener("mousedown", event => {
    if (!enabled() || event.button !== 0 || event.detail !== 1 || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return
    // 论文内嵌的高亮在文字层上方，拖动时仍以其下方的字形定位。单击沿用 PDF 的弹窗。
    if (!event.target.closest(".textLayer, .highlightAnnotation, .underlineAnnotation, .squigglyAnnotation, .strikeoutAnnotation")) return
    if (event.target.closest("a, button, input, textarea, [contenteditable=true]")) return
    const view = pageView(event.target)
    const layer = view?.div.querySelector(".textLayer:not([hidden])")
    if (!layer) return
    const data = metrics(view), x = event.clientX, y = event.clientY
    const layout = dragLayout(view, layer, x, y, data.locate)
    if (!layout && data.loaded) return
    event.preventDefault()
    el.focus({ preventScroll: true })
    window.getSelection()?.removeAllRanges()
    drag = { layout, x, y, moved: false, ready: null }
    if (!data.loaded) {
      const current = drag, surface = view.div.querySelector(".canvasWrapper"), initial = surface.getBoundingClientRect()
      current.ready = data.ready.then(() => {
        if (drag !== current || !data.locate) return
        const box = surface.getBoundingClientRect()
        current.layout = dragLayout(view, layer, x+box.left-initial.left, y+box.top-initial.top, data.locate)
      })
    }
  }, opts)
  function move(event) {
    if (!drag) return
    if (!drag.moved && Math.hypot(event.clientX-drag.x,event.clientY-drag.y) < 3) return
    drag.moved = true
    el.classList.add("precise-selection")
    saved = drag.layout?.select(event.clientX,event.clientY)
    if (drag.layout) paint(drag.layout, saved?.error ? null : saved)
  }
  document.addEventListener("mousemove", event => {
    if (!drag) return
    latestMove = event
    frame ??= requestAnimationFrame(() => { frame = null; move(latestMove) })
  }, opts)
  document.addEventListener("mouseup", async event => {
    if (!drag || event.button !== 0) return
    cancelAnimationFrame(frame)
    frame = latestMove = null
    move(event)
    const current = drag
    ignoreClick = drag.moved
    if (current.ready && ignoreClick) {
      await current.ready
      if (drag !== current) return
      move(event)
    }
    drag = null
    if (!current.moved) return
    if (saved?.ranges?.length) {
      // Chromium 只支持单一原生 Range。复制时使用按纸面顺序拼好的整段文字。
      const range = saved.ranges[0].cloneRange(), last = saved.ranges.at(-1)
      range.setEnd(last.endContainer,last.endOffset)
      window.getSelection()?.addRange(range.collapsed ? saved.ranges[0] : range)
    }
    if (saved?.quote) {
      const { page, rects, quote, textOffset } = saved
      publish({ page, rects, quote, textOffset, anchor: anchor() })
    } else publish(saved?.error ? { error: saved.error } : null)
  }, opts)
  el.addEventListener("click", event => {
    if (ignoreClick) { event.stopImmediatePropagation(); event.preventDefault(); ignoreClick = false }
  }, opts)
  document.addEventListener("copy", event => {
    if (!saved?.quote || !event.clipboardData || !(el.contains(document.activeElement) || document.activeElement?.closest(".selection-tools"))) return
    event.clipboardData.setData("text/plain", saved.quote)
    event.preventDefault()
    event.stopImmediatePropagation()
  }, opts)
  window.addEventListener("blur", () => { if (drag) { clear(); publish(null) } }, { signal })
  signal.addEventListener("abort", clear, { once:true })
  return { clear, get active() { return !!(drag || saved) }, anchor }
}
