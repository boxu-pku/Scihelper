// cite.js — citeproc-js 样式化引用（自老版 app.js P2 段移植，资产复用 /static/csl + /static/vendor）
export const CITE_STYLES = [
  { id: "gbt-numeric", file: "gbt-7714-2015-numeric.csl", label: "GB/T 7714（顺序编码）", locale: "zh-CN" },
  { id: "gbt-ad", file: "gbt-7714-2015-author-date.csl", label: "GB/T 7714（著者-出版年）", locale: "zh-CN" },
  { id: "aip", file: "american-institute-of-physics.csl", label: "AIP／物理期刊（APS 同形）", locale: "en-US" },
  { id: "apa", file: "apa.csl", label: "APA 7", locale: "en-US" },
  { id: "ieee", file: "ieee.csl", label: "IEEE", locale: "en-US" },
  { id: "nature", file: "nature.csl", label: "Nature（顺序编码）", locale: "en-US" },
]
const CSL_TYPE_MAP = {
  "article-journal": "article-journal", thesis: "thesis", report: "report",
  book: "book", chapter: "chapter", "paper-conference": "paper-conference",
  manuscript: "manuscript", dataset: "dataset", webpage: "webpage",
}
const citeAssets = { ready: null, locales: {}, styles: {} }

function loadScriptOnce(src) {
  if (loadScriptOnce.done?.has(src)) return Promise.resolve()
  return new Promise((ok, no) => {
    const s = document.createElement("script")
    s.src = src
    s.onload = () => { (loadScriptOnce.done ||= new Set()).add(src); ok() }
    s.onerror = () => no(new Error("脚本加载失败: " + src))
    document.head.appendChild(s)
  })
}

export function ensureCiteproc() {
  if (!citeAssets.ready) {
    citeAssets.ready = (async () => {
      await loadScriptOnce("/static/vendor/citeproc.js")
      const [en, zh] = await Promise.all([
        fetch("/static/csl/locales-en-US.xml").then(r => r.text()),
        fetch("/static/csl/locales-zh-CN.xml").then(r => r.text()),
      ])
      citeAssets.locales["en-US"] = en
      citeAssets.locales["zh-CN"] = zh
      citeAssets.locales["zh"] = zh
    })()
  }
  return citeAssets.ready
}

async function cslXml(styleId) {
  const st = CITE_STYLES.find(s => s.id === styleId)
  if (!citeAssets.styles[styleId]) {
    citeAssets.styles[styleId] = await fetch("/static/csl/" + st.file).then(r => {
      if (!r.ok) throw new Error("样式文件缺失: " + st.file)
      return r.text()
    })
  }
  return citeAssets.styles[styleId]
}

export function cslItemFromPaper(p) {
  const r = p.ref || {}
  const it = { id: p.file, type: CSL_TYPE_MAP[r.type] || "article" }
  if (r.title) it.title = r.title
  const au = (r.authors || []).filter(a => a && (a.family || a.literal))
    .map(a => a.literal ? { literal: a.literal }
      : a.given ? { family: a.family, given: a.given } : { family: a.family })
  if (au.length) it.author = au
  if (r.container) it["container-title"] = r.container
  if (r["container-short"]) it["container-title-short"] = r["container-short"]
  if (r.volume) it.volume = String(r.volume)
  if (r.issue) it.issue = String(r.issue)
  if (r.pages) it.page = String(r.pages)
  if (r.publisher) it.publisher = r.publisher
  if (r.lang) it.language = r.lang
  if (r.doi) it.DOI = r.doi
  if (r.url) it.URL = r.url
  if (r.year && Number.isFinite(parseInt(r.year, 10))) {
    const parts = [parseInt(r.year, 10)]
    const m = String(r.date || "").match(/^\d{4}[-/](\d{1,2})(?:[-/](\d{1,2}))?/)
    if (m) {
      const mo = parseInt(m[1], 10)
      if (Number.isFinite(mo)) { parts.push(mo); if (m[2]) { const d = parseInt(m[2], 10); if (Number.isFinite(d)) parts.push(d) } }
    }
    it.issued = { "date-parts": [parts] }
  }
  return it
}

export async function renderStyleBib(styleId, papers) {
  await ensureCiteproc()
  const st = CITE_STYLES.find(s => s.id === styleId)
  const registry = {}
  const ids = []
  for (const p of papers) {
    const it = cslItemFromPaper(p)
    if (!it.title && !it.author) continue
    registry[it.id] = it
    ids.push(it.id)
  }
  if (!ids.length) throw new Error("所选文献均无结构化题录（先在工作台补全题录）")
  const sys = {
    retrieveLocale: lang => citeAssets.locales[lang] || citeAssets.locales["en-US"],
    retrieveItem: id => registry[id],
  }
  const engine = new CSL.Engine(sys, await cslXml(styleId), st.locale)
  engine.updateItems(ids)
  const [meta, entries] = engine.makeBibliography()
  return { entries, meta, ids }
}

export function bibHtmlToMd(h) {
  return h.replace(/<i>/g, "*").replace(/<\/i>/g, "*")
    .replace(/<b>/g, "**").replace(/<\/b>/g, "**")
    .replace(/<sup>/g, "^").replace(/<\/sup>/g, "")
    .replace(/<sub>/g, "_").replace(/<\/sub>/g, "")
    .replace(/<\/?span[^>]*>/g, "")
    .replace(/<\/div>/g, " ")
    .replace(/<div[^>]*>/g, "")
    .replace(/<a [^>]*href="([^"]*)"[^>]*>([^<]*)<\/a>/g, "[$2]($1)")
    .replace(/&#38;/g, "&").replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&nbsp;/g, " ")
    .replace(/\s{2,}/g, " ")
    .trim()
}
