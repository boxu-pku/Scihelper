// mdview.js — Markdown 查看渲染（2026-11-04）：marked 懒加载 + KaTeX 公式 + 库内图片路径
// 自老版 static/app.js mdToHtml 移植（$$/$ 与 ~ 保护，防 GFM 误解析）；
// loadMarked 同 Journal.vue 的 /static 资产复用模式；公式由 MathJax 换成已有的 KaTeX 依赖。
import renderMathInElement from "katex/contrib/auto-render"
import "katex/dist/katex.min.css"
import markedUrl from "../../../static/marked.min.js?url"

let markedLoading
export function loadMarked() {
  if (window.marked) return
  if (!markedLoading) markedLoading = new Promise((ok, no) => {
    const s = document.createElement("script")
    s.src = markedUrl; s.onload = ok
    s.onerror = () => { markedLoading = null; s.remove(); no(new Error("Markdown 组件加载失败")) }
    document.head.appendChild(s)
  })
  return markedLoading
}

function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
}

// baseDir：md 所在库内目录（正斜杠、以 / 结尾），相对图片路径经 /file/ 代理修正
export function mdToHtml(text, baseDir = "") {
  const store = []
  let t = String(text ?? "")
  // 公式先摘出占位（marked 不碰），解析后放回由 KaTeX 渲染
  t = t.replace(/\$\$([\s\S]+?)\$\$/g, m => { store.push(m); return "@@MJ" + (store.length - 1) + "M@@" })
  t = t.replace(/\$([^$\n]+?)\$/g, m => { store.push(m); return "@@MJ" + (store.length - 1) + "M@@" })
  // GFM 会把成对 ~ 解释为删除线（2026-09-09 老版修复）：笔记以 ~ 表"约"，先摘出
  t = t.replace(/~+/g, m => { store.push(m); return "@@MJ" + (store.length - 1) + "M@@" })
  let h
  if (window.marked) {
    try {
      window.marked.setOptions({ breaks: false, gfm: true })
      h = window.marked.parse(t)
    } catch { h = "<pre>" + esc(t) + "</pre>" }
  } else h = "<pre>" + esc(t) + "</pre>"
  h = h.replace(/@@MJ(\d+)M@@/g, (m, i) => store[+i])
  if (baseDir) {
    h = h.replace(/(<img[^>]*src=")([^"]+)(")/g, (m, a, p, b) => {
      const t = p.trim()
      if (/^(https?:|data:|#|\/)/.test(t)) return m
      let raw = t
      try { raw = decodeURIComponent(t) } catch { /* 裸 % 保留（0cd99b1 双重编码教训） */ }
      return a + "/file/" + encodeURIComponent(baseDir + raw) + b
    })
  }
  return h
}

// 对 v-html 渲染后的容器做 KaTeX 自动公式排版（在 nextTick 后调用）
export function typeset(el) {
  if (!el) return
  try {
    renderMathInElement(el, {
      delimiters: [
        { left: "$$", right: "$$", display: true },
        { left: "$", right: "$", display: false },
        { left: "\\(", right: "\\)", display: false },
        { left: "\\[", right: "\\]", display: true },
      ],
      ignoredTags: ["script", "noscript", "style", "textarea", "pre", "code"],
    })
  } catch (e) { /* 公式失败不影响正文 */ }
}
