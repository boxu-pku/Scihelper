// openPaper.js — 打开库内文献/文件夹（fetch 调 /open，不导航）
// 桌面窗口（pywebview）会把 window.open 转交系统浏览器——/open 是动作型端点，
// 其 JSON 响应会被浏览器当页面显示（用户反馈的 {"ok":true,...} 标签即此）
export function readerHref(path, page) {
  const query = new URLSearchParams({ path })
  if (page) query.set("page", String(page))
  return "#/reader?" + query
}

export function workbenchHref(paper) {
  return "#/workbench/" + encodeURIComponent(paper.file) + "?" + new URLSearchParams({ path: paper.path })
}

export async function openPaper(path) {
  if (!path) return
  try {
    const r = await fetch("/open?path=" + encodeURIComponent(path))
    const d = await r.json().catch(() => ({}))
    if (d.ok === false) alert("打开失败：" + (d.error || ("HTTP " + r.status)))
  } catch (e) {
    alert("打开失败：" + (e.message || e))
  }
}
