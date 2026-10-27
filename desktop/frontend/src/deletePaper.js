// deletePaper.js — 删除文献共享流程（回收站）：确认 → 移入 → 刷新全局数据
// paper 只需 { file, ref?, author_year?, keywords? }；返回是否删除成功
import { apiPost } from "./api"
import { refreshData } from "./store"

export function paperLabel(p) {
  return p.ref?.title || ((p.author_year || "") + " " + (p.keywords || "")).trim() || p.file
}

export async function deletePaperFlow(paper) {
  const label = paperLabel(paper)
  if (!confirm(`删除文献「${label}」？\n\nPDF 将移入回收站（左侧 智能集合 › 回收站，可还原/彻底删除）；题录、星级、标签、笔记一并快照暂存。`)) return false
  try {
    await apiPost("/api/paper/delete", { file: paper.file })
    await refreshData()
    return true
  } catch (e) {
    alert("删除失败：" + e.message)
    return false
  }
}
