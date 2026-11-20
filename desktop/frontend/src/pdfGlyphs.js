// PDF.js 的透明文字层可能使用替代字体。用同页的 PDF 字形为可匹配的文本提供真实位置。
const compact = text => text.normalize("NFKC").replace(/\s/gu, "")

function indexLine(glyphs) {
  let text = ""
  const offsets = []
  for (let i = 0; i < glyphs.length; i++) {
    const s = compact(glyphs[i][0])
    text += s
    for (let j = 0; j < s.length; j++) offsets.push(i)
  }
  return { text, offsets, glyphs }
}

function extent(glyphs, start, end) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity
  for (let i = start; i <= end; i++) {
    const [, l, t, r, b] = glyphs[i]
    if (r <= l || b <= t) continue
    x0 = Math.min(x0,l)
    x1 = Math.max(x1,r)
    y0 = Math.min(y0,t)
    y1 = Math.max(y1,b)
  }
  if (x1 > x0 && y1 > y0) return [x0,y0,x1,y1]
}

export function glyphLocator(view, page) {
  const lines = page.lines.map(indexLine), matches = new WeakMap()
  function onScreen(bounds, canvas) {
    if (!bounds) return
    const vp = view.viewport, [x0,y0,x1,y1] = vp.viewBox
    const point = (x,y) => vp.convertToViewportPoint(x0+x/page.width*(x1-x0), y1-y/page.height*(y1-y0))
    const a = point(bounds[0],bounds[1]), b = point(bounds[2],bounds[3])
    return { left: canvas.left + Math.min(a[0],b[0])/vp.width*canvas.width, right: canvas.left + Math.max(a[0],b[0])/vp.width*canvas.width,
      top: canvas.top + Math.min(a[1],b[1])/vp.height*canvas.height, bottom: canvas.top + Math.max(a[1],b[1])/vp.height*canvas.height }
  }
  function match(node, canvas) {
    const word = Array.from(node.data, compact).join("")
    if (!word) return
    const range = document.createRange()
    range.selectNodeContents(node)
    const dom = range.getBoundingClientRect()
    let best, distance = Infinity
    for (const line of lines) {
      for (let at = line.text.indexOf(word); at >= 0; at = line.text.indexOf(word,at+1)) {
        const box = onScreen(extent(line.glyphs, line.offsets[at], line.offsets[at+word.length-1]), canvas)
        if (!box) continue
        const dx = box.left-dom.left, dy = box.top-dom.top
        const tolerance = Math.max(5, Math.min(box.right-box.left,box.bottom-box.top)*1.5)
        if (Math.abs(dx) > tolerance || Math.abs(dy) > tolerance) continue
        const score = dx*dx+dy*dy
        if (score < distance) { distance = score; best = { line, at } }
      }
    }
    if (!best) return
    const { line } = best, map = []
    let at = best.at, offset = 0
    for (const ch of node.data) {
      const count = compact(ch).length
      if (count) {
        const span = { first: line.offsets[at], last: line.offsets[at+count-1] }
        for (let j=0; j<ch.length; j++) map[offset+j] = span
      }
      at += count
      offset += ch.length
    }
    return { glyphs: line.glyphs, map }
  }
  return (node, from = 0, to = node.length) => {
    const canvas = view.div.querySelector(".canvasWrapper")?.getBoundingClientRect()
    if (!canvas?.width) return
    if (!matches.has(node)) matches.set(node,match(node,canvas))
    const hit = matches.get(node)
    if (!hit) return
    let i = from, j = to-1
    while (i <= j && !hit.map[i]) i++
    while (j >= i && !hit.map[j]) j--
    if (i <= j) return onScreen(extent(hit.glyphs,hit.map[i].first,hit.map[j].last),canvas)
  }
}
