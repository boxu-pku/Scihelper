import PptxGenJS from 'pptxgenjs';
import { normalizeDraftState, stripHtml } from './keyDiaryModel.js';

const PINNED_KINDS = new Set(['foundation', 'schedule', 'experiment-diary', 'literature-diary', 'inspiration']);

function normalizePptText(text, maxLength = 800) {
  const compact = String(text || '')
    .replace(/\t/g, ' ')
    .replace(/\r/g, '\n')
    .replace(/[ ]{2,}/g, ' ')
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .join('\n');
  return compact.length > maxLength ? `${compact.slice(0, maxLength)}...` : compact;
}

function mindmapText(nodes = [], level = 0) {
  return nodes.map((node) => {
    const current = `${'  '.repeat(level)}* ${stripHtml(node.text || '')}`;
    const children = mindmapText(node.children || [], level + 1);
    return children ? `${current}\n${children}` : current;
  }).join('\n');
}

function progressText(data) {
  const items = [];
  for (const section of data.sections || []) {
    for (const subsection of section.subsections || []) {
      for (const experiment of subsection.experiments || []) {
        items.push({
          date: experiment.date || '日期未知',
          title: experiment.title || '未命名实验',
          status: experiment.result || '未标记',
          sectionTitle: section.title || ''
        });
      }
    }
  }
  return items
    .sort((a, b) => String(b.date).localeCompare(String(a.date)))
    .slice(0, 16)
    .map((item, index) => `${index + 1}) ${item.date} | ${item.title} (${item.status}) | ${item.sectionTitle}`)
    .join('\n');
}

export function getSubsectionPptSummary(subsection, data) {
  if (!subsection) return '';
  if (subsection.type === 'text') return normalizePptText(stripHtml(subsection.content || ''), 1100);
  if (subsection.type === 'flow') {
    const lines = (subsection.flowSteps || []).map((step, index) => `${index + 1}. ${stripHtml(step.text || step.title || '')}`).join('\n');
    return normalizePptText(lines || '暂无流程内容', 1200);
  }
  if (subsection.type === 'table') {
    const headers = (subsection.tableHeaders || []).join(' | ');
    const rows = (subsection.tableRows || []).slice(0, 12).map((row) => (row || []).join(' | ')).join('\n');
    return normalizePptText(`${headers}\n${rows}` || '暂无表格内容', 1200);
  }
  if (subsection.type === 'draft') {
    const draft = normalizeDraftState(subsection.draftState || {});
    return normalizePptText(`草稿小节\n手写笔迹：${draft.strokes.length} 笔\n视图缩放：${Math.round((draft.view.scale || 1) * 100)}%\n此类内容建议在应用内直接查看原始手写画布。`, 1200);
  }
  if (subsection.type === 'mindmap') return normalizePptText(mindmapText(subsection.nodes || []), 1100);
  if (subsection.type === 'experiment') {
    const experiments = (subsection.experiments || []).slice(0, 8).map((experiment, index) => {
      const status = experiment.result === 'success' ? '成功' : experiment.result === 'failed' ? '失败' : '未标记';
      return `${index + 1}) ${experiment.date || '日期未知'} | ${experiment.title || '未命名'} | ${status} | 收率:${experiment.yield || '-'}`;
    }).join('\n');
    const notes = (subsection.experiments || []).slice(0, 6).map((experiment) => {
      const troubleshooting = stripHtml(experiment.troubleshooting || '').trim();
      const conclusion = stripHtml(experiment.stageConclusion || '').trim();
      if (!troubleshooting && !conclusion) return '';
      return [
        experiment.title || '未命名实验',
        troubleshooting ? `问题与排查：${troubleshooting}` : '',
        conclusion ? `阶段结论：${conclusion}` : ''
      ].filter(Boolean).join('\n');
    }).filter(Boolean).join('\n\n');
    return normalizePptText(`实验概览\n${experiments || '暂无实验'}\n\n实验附加记录\n${notes || '-'}`, 1300);
  }
  if (subsection.type === 'progress') return normalizePptText(`整体进度时间线\n${progressText(data) || '暂无进度数据'}`, 1300);
  if (subsection.type === 'literature') {
    const papers = [];
    for (const category of subsection.categories || []) {
      for (const paper of (category.papers || []).slice(0, 5)) papers.push(`[${category.name}] ${stripHtml(paper.title || '未命名文献')}`);
    }
    return normalizePptText(papers.join('\n') || '暂无文献', 1300);
  }
  return '';
}

export function buildResearchPresentationModel(data, options = {}) {
  const generatedAt = Number(options.generatedAt || Date.now());
  const sections = (data.sections || []).filter((section) => !PINNED_KINDS.has(section.kind || section.type));
  const slides = [{
    kind: 'cover',
    title: '科研日记汇报',
    date: new Date(generatedAt).toLocaleDateString('zh-CN'),
    subtitle: `方向：${sections.map((section) => section.title).join(' / ') || '未命名方向'}`
  }];

  for (const section of sections) {
    slides.push({
      kind: 'section',
      title: section.title || '未命名栏目',
      count: (section.subsections || []).length,
      items: (section.subsections || []).slice(0, 10).map((subsection) => normalizePptText(subsection.title || '未命名小节', 48))
    });
    for (const subsection of section.subsections || []) {
      slides.push({
        kind: 'detail',
        title: `${section.title || '未命名栏目'} / ${subsection.title || '未命名小节'}`,
        type: subsection.type || 'unknown',
        detail: getSubsectionPptSummary(subsection, data) || '暂无内容'
      });
    }
  }
  return { generatedAt, sections, slides };
}

export function createResearchPresentation(data, options = {}) {
  const model = buildResearchPresentationModel(data, options);
  const pptx = new PptxGenJS();
  pptx.layout = 'LAYOUT_WIDE';
  pptx.author = '科研日记';
  pptx.subject = '科研进展';
  pptx.company = 'Academic Research';
  pptx.title = '科研日记汇报';
  pptx.lang = 'zh-CN';

  for (const item of model.slides) {
    const slide = pptx.addSlide();
    if (item.kind === 'cover') {
      slide.background = { color: '0EA5E9' };
      slide.addText(item.title, { x: 0.7, y: 1.1, w: 11.5, h: 0.8, color: 'FFFFFF', fontSize: 34, bold: true });
      slide.addText(item.date, { x: 0.7, y: 2.1, w: 6, h: 0.4, color: 'E0F2FE', fontSize: 18 });
      slide.addText(item.subtitle, { x: 0.7, y: 2.7, w: 12, h: 1, color: 'E0F2FE', fontSize: 16 });
      continue;
    }
    if (item.kind === 'section') {
      slide.background = { color: '0F172A' };
      slide.addText(item.title, { x: 0.6, y: 0.45, w: 12.2, h: 0.7, color: '7DD3FC', fontSize: 28, bold: true });
      slide.addText(`小节总数：${item.count}`, { x: 0.6, y: 1.2, w: 4, h: 0.4, color: '94A3B8', fontSize: 14 });
      item.items.forEach((title, index) => slide.addText(`${index + 1}. ${title}`, { x: 0.9, y: 1.85 + index * 0.44, w: 11.7, h: 0.34, color: 'E2E8F0', fontSize: 16 }));
      continue;
    }
    slide.background = { color: '111827' };
    slide.addText(item.title, { x: 0.55, y: 0.35, w: 12.3, h: 0.7, color: 'BAE6FD', fontSize: 22, bold: true });
    slide.addText(`类型：${item.type}`, { x: 0.55, y: 1.05, w: 4, h: 0.3, color: '94A3B8', fontSize: 12 });
    slide.addShape(pptx.ShapeType.roundRect, { x: 0.55, y: 1.45, w: 12.2, h: 5.35, fill: { color: '1F2937', transparency: 5 }, line: { color: '334155', pt: 1.2 } });
    slide.addText(item.detail, { x: 0.8, y: 1.7, w: 11.7, h: 4.85, color: 'F8FAFC', fontSize: 14, valign: 'top', breakLine: false, margin: 0.08, fit: 'shrink' });
  }
  return { pptx, model };
}

export async function createResearchPptxBlob(data, options = {}) {
  const { pptx } = createResearchPresentation(data, options);
  return pptx.write({ outputType: 'blob', compression: true });
}

export async function createResearchPptxBytes(data, options = {}) {
  const { pptx } = createResearchPresentation(data, options);
  return pptx.write({ outputType: 'uint8array', compression: true });
}
