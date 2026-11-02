import assert from 'node:assert/strict';
import test from 'node:test';
import JSZip from 'jszip';

import { createDefaultData, getSectionByKind } from '../src/lib/keyDiaryModel.js';
import {
  buildResearchPresentationModel,
  createResearchPptxBytes,
  getSubsectionPptSummary
} from '../src/lib/pptxExport.js';

test('PPT model follows the target cover, section overview, and subsection detail structure', () => {
  const data = createDefaultData();
  const direction = getSectionByKind(data, 'direction');
  direction.subsections[0].content = '<p>验证<strong>高压相变</strong>路径。</p>';

  const model = buildResearchPresentationModel(data, { generatedAt: Date.UTC(2026, 6, 10) });

  assert.equal(model.slides[0].kind, 'cover');
  assert.equal(model.slides[0].title, '科研日记汇报');
  assert.deepEqual(model.sections.map((section) => section.kind), ['progress-hub', 'direction', 'thinking']);
  assert.equal(model.slides.length, 23);
  assert.ok(model.slides.some((slide) => slide.kind === 'section' && slide.title === '研究方向 1' && slide.count === 8));
  assert.ok(model.slides.some((slide) => slide.kind === 'detail' && slide.title === '研究方向 1 / 课题背景与目标' && slide.detail.includes('高压相变')));
});

test('PPT summaries preserve flow, table, draft, mindmap, experiment, progress, and literature meaning', () => {
  const data = createDefaultData();
  const samples = {
    flow: { type: 'flow', flowSteps: [{ text: '<p>配制样品</p>' }, { text: '<p>升温反应</p>' }] },
    table: { type: 'table', tableHeaders: ['样品', '温度'], tableRows: [['A', '300 K']] },
    draft: { type: 'draft', draftState: { strokes: [{ id: 's1', points: [] }], view: { scale: 1.25 } } },
    mindmap: { type: 'mindmap', nodes: [{ text: '根节点', children: [{ text: '子节点', children: [] }] }] },
    experiment: { type: 'experiment', experiments: [{ title: '预实验', date: '2026-07-10', result: 'success', yield: '88%' }] },
    progress: { type: 'progress' },
    literature: { type: 'literature', categories: [{ name: '核心', papers: [{ title: '关键论文' }] }] }
  };

  assert.match(getSubsectionPptSummary(samples.flow, data), /配制样品/);
  assert.match(getSubsectionPptSummary(samples.table, data), /样品 \| 温度/);
  assert.match(getSubsectionPptSummary(samples.draft, data), /125%/);
  assert.match(getSubsectionPptSummary(samples.mindmap, data), /子节点/);
  assert.match(getSubsectionPptSummary(samples.experiment, data), /88%/);
  assert.match(getSubsectionPptSummary(samples.progress, data), /整体进度时间线/);
  assert.match(getSubsectionPptSummary(samples.literature, data), /\[核心\] 关键论文/);
});

test('PPT export produces a real Office Open XML presentation', async () => {
  const data = createDefaultData();
  const bytes = await createResearchPptxBytes(data, { generatedAt: Date.UTC(2026, 6, 10) });

  assert.ok(bytes instanceof Uint8Array);
  assert.deepEqual([...bytes.slice(0, 2)], [0x50, 0x4b]);

  const zip = await JSZip.loadAsync(bytes);
  assert.ok(zip.file('[Content_Types].xml'));
  assert.ok(zip.file('ppt/presentation.xml'));
  const slideFiles = Object.keys(zip.files).filter((name) => /^ppt\/slides\/slide\d+\.xml$/.test(name));
  assert.equal(slideFiles.length, 23);
  const coverXml = await zip.file('ppt/slides/slide1.xml').async('string');
  assert.match(coverXml, /科研日记汇报/);
});
