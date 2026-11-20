// api.js — 后端 API 封装（P2）：与老版 /api 契约一致
export async function apiGet(path) {
  const r = await fetch(path)
  if (!r.ok) throw new Error(`${path} -> HTTP ${r.status}`)
  return r.json()
}

export async function apiPost(path, body = {}, signal) {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  })
  const d = await r.json().catch(() => ({}))
  if (!r.ok || d.ok === false) {
    const err = new Error(d.error || (typeof d.detail === "string" && d.detail) || `${path} -> HTTP ${r.status}`)
    err.status = r.status
    err.payload = d   // 保留完整响应（journal 冲突流等需要 conflict/text/mtime）
    throw err
  }
  return d
}
