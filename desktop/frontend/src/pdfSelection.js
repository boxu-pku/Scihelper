export function ordered(x1, y1, x2, y2) {
  return [Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2)]
}

// 存原始 CropBox 的比例坐标，显示时再应用页面旋转与缩放。
export function toPdfRect(view, box, left, top, right, bottom) {
  const vp = view.viewport
  const [x, y, endX, endY] = vp.viewBox
  const point = (cx, cy) => {
    const [px, py] = vp.convertToPdfPoint((cx - box.left) / box.width * vp.width, (cy - box.top) / box.height * vp.height)
    const clamp = n => Math.max(0, Math.min(1, n))
    return [clamp((px - x) / (endX - x)), clamp((py - y) / (endY - y))]
  }
  return ordered(...point(left, top), ...point(right, bottom))
}

function coverage(a, b) {
  const width = Math.max(0, Math.min(a[2], b[2]) - Math.max(a[0], b[0]))
  const height = Math.max(0, Math.min(a[3], b[3]) - Math.max(a[1], b[1]))
  const area = r => (r[2] - r[0]) * (r[3] - r[1])
  return width * height / Math.max(area(a), area(b))
}

// Chromium 的 Range 包含字体行框的额外留白。使用 PDF 字段自己的排版框作为边界。
export function textBounds(range) {
  const rect = range.getBoundingClientRect()
  const span = range.startContainer.parentElement.getBoundingClientRect()
  return { left: Math.max(rect.left, span.left), right: Math.min(rect.right, span.right),
    top: Math.max(rect.top, span.top), bottom: Math.min(rect.bottom, span.bottom) }
}

export function toolbarAnchor(bounds, rect) {
  if (rect.bottom <= bounds.top || rect.top >= bounds.bottom || rect.right <= bounds.left || rect.left >= bounds.right) return
  const center = (Math.max(bounds.left, rect.left) + Math.min(bounds.right, rect.right)) / 2
  const margin = Math.min(88, window.innerWidth / 2)
  return { x: Math.max(margin, Math.min(window.innerWidth - margin, center)),
    y: rect.bottom + 45 <= bounds.bottom ? rect.bottom + 4 : Math.max(bounds.top, rect.top - 40) }
}

export function findSelection(items, { page, quote, rects, textOffset }) {
  const candidates = items.filter(item => item.kind === "text" && item.page === page && item.quote === quote)
  const exact = candidates.find(item => item.text_offset != null && item.text_offset === textOffset)
  if (exact) return exact
  // 旧版仅记录坐标。两端的字框都须重叠，允许缩放后的字体像素舍入。
  let closest, best = 0.6
  for (const item of candidates) {
    if (item.text_offset != null) continue
    const overlap = Math.min(coverage(rects[0], item.rects[0]), coverage(rects.at(-1), item.rects.at(-1)))
    if (overlap > best) { closest = item; best = overlap }
  }
  return closest
}

// 旧批注曾用含页框误差的画布比例定位。有文字锚点或唯一原文时，在本页文字层重新定位。
export function indexTextPositions(view, glyphBounds) {
  const layer = view.div.querySelector(".textLayer:not([hidden])")
  const box = view.div.querySelector(".canvasWrapper")?.getBoundingClientRect()
  if (!layer || !box?.width || !layer.querySelector("span")) return
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT), runs = [], rawOffsets = []
  let offset = 0, compact = ""
  while (walker.nextNode()) {
    const node = walker.currentNode
    runs.push({ node, start: offset })
    for (let i = 0; i < node.length; i++) {
      if (/\s/u.test(node.data[i])) continue
      compact += node.data[i]
      rawOffsets.push(offset+i)
    }
    offset += node.length
  }
  const cache = new Map()
  return item => {
    const key = item.id + "/" + item.revision
    if (cache.has(key)) return cache.get(key)
    const quote = item.quote.replace(/\s+/gu, "")
    const pos = item.text_offset != null ? rawOffsets.indexOf(item.text_offset) : compact.indexOf(quote)
    if (!quote || pos < 0 || !compact.startsWith(quote,pos) || (item.text_offset == null && compact.indexOf(quote,pos+1) >= 0)) {
      cache.set(key, null)
      return
    }
    const start = rawOffsets[pos], end = rawOffsets[pos+quote.length-1]+1, rects = []
    const surface = view.div.querySelector(".canvasWrapper").getBoundingClientRect()
    for (const { node, start: base } of runs) {
      const from = Math.max(0,start-base), to = Math.min(node.length,end-base)
      if (from >= to || !node.data.slice(from,to).trim()) continue
      const range = document.createRange()
      range.setStart(node,from)
      range.setEnd(node,to)
      const r = glyphBounds?.(node,from,to) || textBounds(range)
      if (r.right > r.left && r.bottom > r.top) rects.push(toPdfRect(view, surface, r.left, r.top, r.right, r.bottom))
    }
    const result = rects.length ? rects : null
    cache.set(key,result)
    return result
  }
}

export function readSelection(container, viewer, lookup) {
  const selection = window.getSelection()
  if (!selection?.rangeCount || selection.isCollapsed) return null
  const range = selection.getRangeAt(0), start = range.startContainer
  const layer = (start.nodeType === Node.ELEMENT_NODE ? start : start.parentElement)?.closest(".textLayer")
  if (!layer || !container.contains(layer)) return null
  if (!layer.contains(range.endContainer)) return { error: "跨页文字请分段选择。" }
  const quote = selection.toString().trim()
  if (!quote) return null
  if (quote.length > 16000) return { error: "每次可选择同一页内最多 16000 字。" }
  const page = Number(layer.closest(".page").dataset.pageNumber)
  const view = viewer.getPageView(page - 1)
  const glyphBounds = lookup?.(view)
  const box = view.div.querySelector(".canvasWrapper")?.getBoundingClientRect()
  if (!box?.width || !box.height) return null
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT)
  const bounds = container.getBoundingClientRect(), rects = []
  let anchor, textOffset, pageOffset = 0
  while (walker.nextNode()) {
    const node = walker.currentNode
    const offset = pageOffset
    pageOffset += node.length
    if (!range.intersectsNode(node)) continue
    const from = node === start ? range.startOffset : 0
    const to = node === range.endContainer ? range.endOffset : node.length
    const first = node.data.slice(from, to).search(/\S/u)
    if (first < 0) continue
    textOffset ??= offset + from + first
    const part = document.createRange()
    part.setStart(node, from)
    part.setEnd(node, to)
    const rect = glyphBounds?.(node,from,to) || textBounds(part)
    if (rect.right <= rect.left || rect.bottom <= rect.top) continue
    rects.push(toPdfRect(view, box, rect.left, rect.top, rect.right, rect.bottom))
    if (rects.length > 1024) return { error: "选区过长，请分段选择。" }
    anchor = toolbarAnchor(bounds, rect) || anchor
  }
  return rects.length ? { page, rects, quote, anchor, textOffset } : null
}
