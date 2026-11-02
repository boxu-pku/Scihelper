import assert from 'node:assert/strict';
import test from 'node:test';

import {
  SECTION_TYPE_LABELS,
  SUBSECTION_CLIPBOARD_KEY,
  EXPERIMENT_FIELD_HISTORY_KEY,
  EXPERIMENT_MODE_META,
  SUPABASE_AUTH_TOKEN_KEY,
  SUPABASE_AUTH_USER_KEY,
  SUPABASE_CLIENT_ID_KEY,
  THEME_OPTIONS,
  APP_HISTORY_LIMIT,
  APP_HISTORY_STORAGE_KEY,
  addDraftStickyNote,
  createAppHistoryState,
  pushAppHistorySnapshot,
  undoAppHistory,
  redoAppHistory,
  hydrateAppHistoryState,
  prepareAppHistoryPersistence,
  collectAppHistoryVersions,
  getAppHistoryVersion,
  assignMissingExperimentCodes,
  addQuickCapture,
  addPaperToLibrary,
  bindExperimentReference,
  buildEditableImageBlock,
  buildAnnotatedImageDataUrl,
  buildDraftCanvasRecords,
  buildDoiMetadataRequest,
  buildAbstractSourceRequests,
  buildTranslationRequests,
  buildFormulaHtml,
  buildLocalSnapshotExport,
  buildResearchCopyJson,
  buildResearchCopyText,
  buildTodayWrapUpSummary,
  buildCommandPaletteItems,
  collectGlobalSearchRecords,
  collectDirectionActivity,
  collectOverallProgressItems,
  convertSubsectionType,
  subsectionContentToPlainText,
  buildProgressOverview,
  buildWorkspaceOverview,
  buildWeeklyReport,
  buildSubsectionClipboard,
  calculateCentrifuge,
  calculateInsertedImageSize,
  calculateDilution,
  calculateSolutionMass,
  clampMobileQuickbarPosition,
  clampFloatingControlPosition,
  extractMarkdownSource,
  findDuplicatePaperDoiLocation,
  filterGlobalSearchRecords,
  clearDirectionBindings,
  filterCommandPaletteItems,
  getTodayWrapUpData,
  getDirectionTitle,
  getKeyboardShortcuts,
  buildSupabaseAuthRequest,
  buildSupabaseSyncRequest,
  buildSupabaseSyncPayload,
  buildCloudDriveSnapshot,
  classifyCloudDriveSnapshotConflict,
  collectRecycleBin,
  collectLiteratureTargets,
  collectDiaryDateEntries,
  createDiaryEntry,
  normalizeData,
  createManualBackupVersion,
  createDefaultData,
  createExperimentTemplate,
  createBlankExperiment,
  createSubsection,
  duplicateSubsection,
  ensureExperimentIdentityUnique,
  saveExperimentToFailureLibrary,
  saveScheduleEvent,
  saveProgressEntry,
  deleteProgressEntry,
  setExperimentMode,
  sendLibraryPaperToTarget,
  exportBibTeX,
  exportMarkdown,
  exportReportHtml,
  extractSupabaseSyncData,
  extractCloudDriveSnapshot,
  getSectionByKind,
  getExperimentModeMeta,
  getNextExperimentCode,
  getSectionExperimentPrefix,
  hydrateDraftCanvasRecords,
  normalizeDraftState,
  normalizeDoi,
  normalizeAbstractText,
  normalizeExperimentFieldHistory,
  normalizeExperimentMode,
  normalizeProfile,
  renameSectionTitle,
  normalizeSupabaseAuthResponse,
  normalizeSupabaseSession,
  normalizeSupabaseConfig,
  pasteSubsectionClipboard,
  parseCrossrefMetadata,
  parseAbstractSourceResponse,
  parseTranslationResponse,
  pickBestAbstractCandidate,
  decodeOpenAlexInvertedIndex,
  isUsefulTranslation,
  splitTextForTranslation,
  rememberExperimentFieldValue,
  isMarkdownDocument,
  indexToAlphaCode,
  moveSubsectionToRecycleBin,
  moveDiaryEntryToRecycleBin,
  moveExperimentToRecycleBin,
  moveLiteraturePaperToRecycleBin,
  movePaperLibraryItemToRecycleBin,
  moveScheduleEventToRecycleBin,
  moveSection,
  moveSectionToRecycleBin,
  moveSectionToIndex,
  moveSubsection,
  moveSubsectionToIndex,
  restoreRecycleItem,
  restoreLatestRecycleBinItem,
  renderEditorDocument,
  serializeMarkdownDocument,
  shiftIsoDate,
  stripHtml,
  permanentlyDeleteRecycleItem,
  collectLocalImportSnapshots,
  prepareImportPayload,
  deleteSelectedDraftStrokes,
  deleteDraftStickyNote,
  deleteFailureLibraryEntry,
  deletePaperFromLibrary,
  deleteMindmapNode,
  addMindmapImageNode,
  selectDraftStrokesInBounds,
  updatePaperLibraryEntry,
  unbindExperimentReference,
  updateDraftStickyNote,
  updateDiaryEntry,
  updateDraftViewport
} from '../src/lib/keyDiaryModel.js';

test('renaming a research direction normalizes legacy titles and rejects blank values', () => {
  const data = createDefaultData();
  const direction = data.sections.find((section) => section.kind === 'direction');
  direction.title = 42;

  const renamed = renameSectionTitle(data, direction.id, '  新研究方向  ', { now: 1234 });
  assert.deepEqual(renamed, { ok: true, changed: true, title: '新研究方向' });
  assert.equal(direction.title, '新研究方向');
  assert.equal(direction.updatedAt, 1234);

  const blank = renameSectionTitle(data, direction.id, '   ');
  assert.deepEqual(blank, { ok: false, reason: 'title-required', title: '新研究方向' });
  assert.equal(direction.title, '新研究方向');
});

test('default data mirrors the keyandiary section order and subsection templates', () => {
  const data = createDefaultData();
  const titles = data.sections.map((section) => section.title);

  assert.deepEqual(titles, [
    '基础知识学习',
    '日程规划',
    '实验日记',
    '文献日记',
    '科研进度记录',
    '灵光一现',
    '研究方向 1',
    '文献与思考'
  ]);

  assert.deepEqual(
    getSectionByKind(data, 'direction').subsections.map((subsection) => subsection.title),
    ['课题背景与目标', '相关文献', '研究方案', '研究记录', '研究思路', '资源与材料', '方法与处理', '结果分析']
  );

  assert.equal(SECTION_TYPE_LABELS.draft, '草稿小节');
  assert.equal(THEME_OPTIONS.length, 11);
});

test('configured subsection creation preserves type defaults and a custom title', () => {
  const flow = createSubsection('flow', { title: '样品制备流程' });
  const literature = createSubsection('literature', { title: '催化机理文献' });

  assert.equal(flow.type, 'flow');
  assert.equal(flow.title, '样品制备流程');
  assert.equal(flow.flowSteps.length, 3);
  assert.equal(literature.type, 'literature');
  assert.equal(literature.title, '催化机理文献');
  assert.equal(literature.categories.length, 2);

  const fallback = createSubsection('text', { title: '   ' });
  assert.equal(fallback.title, '文本小节');
});

test('subsection clipboard recreates owned ids while preserving complete cross-direction content', () => {
  assert.equal(SUBSECTION_CLIPBOARD_KEY, 'academicResearchSubsectionClipboard');
  const data = createDefaultData();
  const sourceDirection = getSectionByKind(data, 'direction');
  const targetDirection = {
    ...sourceDirection,
    id: 'section-direction-target',
    title: '研究方向 2',
    subsections: []
  };
  data.sections.push(targetDirection);
  let sequence = 0;
  const idFactory = (prefix) => `${prefix}-copy-${++sequence}`;

  const experiment = createSubsection('experiment', { title: '高压实验' });
  experiment.experiments = [{
    id: 'experiment-original',
    title: '冲击实验',
    content: '<p>完整正文</p>',
    troubleshooting: '<p>排查记录</p>',
    references: ['global-paper-1']
  }];
  const pastedExperiment = pasteSubsectionClipboard(data, targetDirection.id, buildSubsectionClipboard(experiment, { now: 100 }), { idFactory, now: 200 });
  assert.equal(pastedExperiment.title, '高压实验 副本');
  assert.notEqual(pastedExperiment.id, experiment.id);
  assert.notEqual(pastedExperiment.experiments[0].id, experiment.experiments[0].id);
  assert.deepEqual(pastedExperiment.experiments[0].references, ['global-paper-1']);
  assert.equal(pastedExperiment.experiments[0].troubleshooting, '<p>排查记录</p>');

  const mindmap = createSubsection('mindmap', { title: '机理图' });
  mindmap.nodes = [{ id: 'root-old', text: '根', children: [{ id: 'child-old', text: '子', children: [] }] }];
  const pastedMindmap = pasteSubsectionClipboard(data, targetDirection.id, buildSubsectionClipboard(mindmap), { idFactory });
  assert.notEqual(pastedMindmap.nodes[0].id, 'root-old');
  assert.notEqual(pastedMindmap.nodes[0].children[0].id, 'child-old');

  const draft = createSubsection('draft', { title: '推导草稿' });
  draft.draftState = normalizeDraftState({
    strokes: [{ id: 'stroke-old', tool: 'pen', points: [{ x: 1, y: 2, p: 0.5 }] }],
    stickyNotes: [{ id: 'note-old', text: '待验证', x: 10, y: 20 }],
    selectedStrokeIds: ['stroke-old'],
    undoStack: [[{ id: 'undo-old' }]],
    redoStack: [[{ id: 'redo-old' }]]
  });
  const pastedDraft = pasteSubsectionClipboard(data, targetDirection.id, buildSubsectionClipboard(draft), { idFactory });
  assert.notEqual(pastedDraft.draftState.strokes[0].id, 'stroke-old');
  assert.notEqual(pastedDraft.draftState.stickyNotes[0].id, 'note-old');
  assert.deepEqual(pastedDraft.draftState.selectedStrokeIds, []);
  assert.deepEqual(pastedDraft.draftState.undoStack, []);
  assert.deepEqual(pastedDraft.draftState.redoStack, []);
  assert.equal(targetDirection.subsections.length, 3);
  assert.equal(experiment.experiments[0].id, 'experiment-original');
});

test('subsection paste and duplicate insert directly after the active card', () => {
  const data = createDefaultData();
  const direction = getSectionByKind(data, 'direction');
  const source = direction.subsections[1];
  const originalNextId = direction.subsections[2].id;
  let sequence = 0;
  const idFactory = (prefix) => `${prefix}-shortcut-${++sequence}`;
  const clipboard = buildSubsectionClipboard(source, { now: 100 });
  const pasted = pasteSubsectionClipboard(data, direction.id, clipboard, { afterSubsectionId: source.id, idFactory, now: 200 });
  assert.deepEqual(direction.subsections.slice(1, 4).map((item) => item.id), [source.id, pasted.id, originalNextId]);
  const duplicated = duplicateSubsection(data, direction.id, pasted.id, { idFactory, now: 300 });
  assert.equal(direction.subsections[3].id, duplicated.id);
  assert.notEqual(duplicated.id, pasted.id);
  assert.match(duplicated.title, /副本/);
});

test('subsection style conversion preserves identity and migrates existing content', () => {
  const makeData = () => {
    const data = createDefaultData();
    const direction = getSectionByKind(data, 'direction');
    const subsection = direction.subsections[0];
    subsection.type = 'text';
    subsection.title = '冲击实验方案';
    subsection.content = '<p>第一步制备样品</p><p>第二步完成标定</p>';
    subsection.expanded = false;
    return { data, direction, subsection };
  };
  assert.match(subsectionContentToPlainText(makeData().subsection), /第一步制备样品/);
  for (const type of ['flow', 'table', 'mindmap', 'experiment', 'literature', 'draft']) {
    const { data, direction, subsection } = makeData();
    const originalIndex = direction.subsections.findIndex((item) => item.id === subsection.id);
    const converted = convertSubsectionType(data, direction.id, subsection.id, type, { now: 500, date: '2026-07-12' });
    assert.equal(converted.id, subsection.id);
    assert.equal(converted.title, '冲击实验方案');
    assert.equal(converted.type, type);
    assert.equal(converted.expanded, false);
    assert.equal(direction.subsections[originalIndex].id, subsection.id);
    if (type === 'flow') assert.match(stripHtml(converted.flowSteps[0].text), /第一步制备样品/);
    if (type === 'table') assert.match(converted.tableRows[0][1], /第一步制备样品/);
    if (type === 'mindmap') assert.match(converted.nodes[0].text, /第一步制备样品/);
    if (type === 'experiment') assert.match(stripHtml(converted.experiments[0].content), /第一步制备样品/);
  }
  const { data, direction, subsection } = makeData();
  assert.equal(convertSubsectionType(data, direction.id, subsection.id, 'unknown'), null);
  assert.equal(direction.subsections[0].type, 'text');
});

test('workspace and progress overviews aggregate tasks, diaries, experiments, literature, and directions', () => {
  const data = createDefaultData();
  const schedule = getSectionByKind(data, 'schedule');
  schedule.events = [
    { id: 'today', date: '2026-07-11', text: '处理今日数据', done: false },
    { id: 'overdue', date: '2026-07-10', text: '补做标定', done: false },
    { id: 'upcoming', date: '2026-07-14', text: '安排下一轮实验', done: false },
    { id: 'done', date: '2026-07-09', text: '完成样品制备', done: true }
  ];
  getSectionByKind(data, 'experiment-diary').entries.push({ id: 'diary-exp', date: '2026-07-11', title: '冲击实验', summary: '完成首轮测试' });
  getSectionByKind(data, 'literature-diary').entries.push({ id: 'diary-lit', date: '2026-07-11', title: '阅读 EOS 论文', doi: '10.1000/test' });
  const direction = getSectionByKind(data, 'direction');
  const experimentSubsection = direction.subsections.find((item) => item.type === 'experiment');
  experimentSubsection.experiments.push({ id: 'exp-success', date: '2026-07-10', title: '标定实验', result: 'success' });
  const literatureSubsection = direction.subsections.find((item) => item.type === 'literature');
  literatureSubsection.categories[0].papers.push({ id: 'paper-1', title: '参考论文', doi: '10.1000/paper', createdAt: new Date('2026-07-10T12:00:00').getTime() });
  data.recentEdits = [{ id: 'edit-1', type: '实验', title: '标定实验', date: '2026-07-11', updatedAt: 10 }];

  const workspace = buildWorkspaceOverview(data, { today: '2026-07-11', limit: 8 });
  assert.deepEqual(workspace.tasks.today.map((item) => item.id), ['today']);
  assert.deepEqual(workspace.tasks.overdue.map((item) => item.id), ['overdue']);
  assert.deepEqual(workspace.tasks.upcoming.map((item) => item.id), ['upcoming']);
  assert.equal(workspace.tasks.completionPercent, 25);
  assert.equal(workspace.experimentTotal, 2);
  assert.equal(workspace.experimentStatus.success, 1);
  assert.equal(workspace.literatureTotal, 2);

  const progress = buildProgressOverview(data, { today: '2026-07-11' });
  assert.equal(progress.taskCompletionPercent, 25);
  assert.equal(progress.experimentTotal, 2);
  assert.equal(progress.literatureTotal, 2);
  assert.equal(progress.directions[0].experimentCount, 1);
  assert.equal(progress.directions[0].paperCount, 1);
  assert.deepEqual(progress.milestones.map((item) => item.id), ['today', 'upcoming']);
  assert.equal(progress.timeline.length, 5);
  assert.equal(progress.timelineExperimentCount, 1);
  assert.equal(progress.timelineScheduleCount, 4);
  assert.equal(progress.timelineSuccessCount, 1);
  assert.equal(progress.timelineFailedCount, 0);
  assert.deepEqual(collectOverallProgressItems(data, 2).map((item) => item.date), ['2026-07-14', '2026-07-11']);
  assert.equal(progress.timeline.find((item) => item.kind === 'experiment').status, '成功');
});

test('today wrap-up aggregates current work and produces a weekly-report-ready summary', () => {
  const data = createDefaultData();
  const schedule = getSectionByKind(data, 'schedule');
  schedule.diaryNote = '<p>完成冲击速度标定，明天复核误差。</p>';
  schedule.events = [
    { id: 'done', date: '2026-07-11', text: '完成样品制备', done: true, updatedAt: 20 },
    { id: 'pending', date: '2026-07-11', text: '整理标定结果', done: false, updatedAt: 10 },
    { id: 'other', date: '2026-07-10', text: '前一天任务', done: true }
  ];
  getSectionByKind(data, 'experiment-diary').entries.push({ id: 'exp', date: '2026-07-11', title: '冲击实验' });
  getSectionByKind(data, 'literature-diary').entries.push({ id: 'lit', date: '2026-07-11', title: '阅读状态方程论文' });

  const wrapUp = getTodayWrapUpData(data, { today: '2026-07-11' });
  assert.deepEqual(wrapUp.completedEvents.map((item) => item.id), ['done']);
  assert.deepEqual(wrapUp.pendingEvents.map((item) => item.id), ['pending']);
  assert.deepEqual(wrapUp.experiments.map((item) => item.id), ['exp']);
  assert.deepEqual(wrapUp.literature.map((item) => item.id), ['lit']);
  assert.equal(wrapUp.note, '完成冲击速度标定，明天复核误差。');

  const summary = buildTodayWrapUpSummary(data, { wrapUp });
  assert.match(summary, /2026-07-11 今日收工/);
  assert.match(summary, /已完成任务（1）/);
  assert.match(summary, /今日实验（1）/);
  assert.match(summary, /今日阅读（1）/);
  assert.match(summary, /今天还有 1 项未完成任务/);
});

test('global search indexes all research surfaces and filters by type, keyword, and date', () => {
  const data = createDefaultData();
  const schedule = getSectionByKind(data, 'schedule');
  schedule.events.push({ id: 'schedule-search', date: '2026-07-11', text: '校准示波器', done: false });
  schedule.diaryNote = '<p>今天完成阻抗匹配检查</p>';
  schedule.updatedAt = new Date('2026-07-11T12:00:00').getTime();
  getSectionByKind(data, 'experiment-diary').entries.push({ id: 'experiment-diary-search', date: '2026-07-11', title: '石英窗口实验', content: '<p>速度稳定</p>' });
  getSectionByKind(data, 'literature-diary').entries.push({ id: 'literature-diary-search', date: '2026-07-12', title: '阅读冲击压缩论文', doi: '10.1000/search' });
  data.paperLibrary.push({ id: 'paper-search', title: 'Impedance matching methods', doi: '10.1000/library', updatedAt: new Date('2026-07-13T12:00:00').getTime() });
  data.failureLibrary.push({ id: 'failure-search', expTitle: '温控失败', reason: '过热分解', date: '2026-07-14' });

  const records = collectGlobalSearchRecords(data);
  assert.ok(records.some((item) => item.type === 'schedule' && item.id === 'schedule-search'));
  assert.ok(records.some((item) => item.type === 'schedule-note'));
  assert.ok(records.some((item) => item.type === 'experiment-diary' && item.id === 'experiment-diary-search'));
  assert.ok(records.some((item) => item.type === 'literature-diary' && item.id === 'literature-diary-search'));
  assert.ok(records.some((item) => item.type === 'paper-library' && item.id === 'paper-search'));
  assert.ok(records.some((item) => item.type === 'failure' && item.id === 'failure-search'));

  assert.deepEqual(filterGlobalSearchRecords(records, { keyword: '示波器', type: 'schedule' }).map((item) => item.id), ['schedule-search']);
  assert.deepEqual(filterGlobalSearchRecords(records, { type: 'literature-diary', dateFrom: '2026-07-12', dateTo: '2026-07-12' }).map((item) => item.id), ['literature-diary-search']);
  assert.equal(filterGlobalSearchRecords(records, { keyword: '过热分解', dateTo: '2026-07-13' }).length, 0);
});

test('command palette exposes target navigation, tools, and context-sensitive subsection commands', () => {
  const data = createDefaultData();
  const base = buildCommandPaletteItems(data, { reportMode: false });
  assert.ok(base.some((item) => item.id === 'go-dashboard'));
  assert.ok(base.some((item) => item.id === 'go-schedule' && item.sectionId));
  assert.ok(base.some((item) => item.id === 'open-search' && item.modalType === 'search'));
  assert.ok(base.some((item) => item.id === 'open-failure'));
  assert.ok(base.some((item) => item.id === 'trash-restore-latest'));
  assert.ok(base.some((item) => item.id === 'redo-last-step'));
  assert.ok(base.some((item) => item.id === 'toggle-fullscreen'));
  assert.equal(base.some((item) => item.subsectionType), false);

  const direction = getSectionByKind(data, 'direction');
  const contextual = buildCommandPaletteItems(data, { currentSectionId: direction.id, reportMode: true });
  assert.deepEqual(contextual.filter((item) => item.subsectionType).map((item) => item.subsectionType), ['text', 'experiment', 'literature', 'flow', 'table']);
  assert.equal(contextual.find((item) => item.id === 'toggle-report-mode').title, '退出汇报模式');
  assert.deepEqual(filterCommandPaletteItems(contextual, 'doi').map((item) => item.id), ['open-paper-library']);
});

test('application history supports bounded undo and redo with isolated snapshots', () => {
  const initial = createDefaultData();
  const state = createAppHistoryState(initial, { now: 1 });
  for (let index = 1; index <= APP_HISTORY_LIMIT + 4; index += 1) {
    const next = structuredClone(initial);
    next.title = `版本 ${index}`;
    pushAppHistorySnapshot(state, next, { now: index + 1 });
  }
  assert.equal(state.history.length, APP_HISTORY_LIMIT);
  assert.equal(state.history[0].data.title, `版本 ${APP_HISTORY_LIMIT + 4}`);
  const undone = undoAppHistory(state);
  assert.equal(undone.title, `版本 ${APP_HISTORY_LIMIT + 3}`);
  undone.title = '外部修改';
  assert.equal(state.history[0].data.title, `版本 ${APP_HISTORY_LIMIT + 3}`);
  assert.equal(state.redo.length, 1);
  assert.equal(redoAppHistory(state).title, `版本 ${APP_HISTORY_LIMIT + 4}`);
  assert.equal(redoAppHistory(state), null);
  undoAppHistory(state);
  const replacement = structuredClone(initial);
  replacement.title = '分支版本';
  pushAppHistorySnapshot(state, replacement, { now: 999 });
  assert.equal(state.redo.length, 0);
});

test('application history persists valid snapshots and skips embedded image payloads', () => {
  const data = createDefaultData();
  const state = createAppHistoryState(data, { now: 100 });
  const changed = structuredClone(data);
  changed.title = '可持久化版本';
  pushAppHistorySnapshot(state, changed, { now: 200 });
  state.redo.push({ timestamp: 300, data: structuredClone(data) });

  const operation = prepareAppHistoryPersistence(state, changed);
  assert.equal(operation.key, APP_HISTORY_STORAGE_KEY);
  const serialized = JSON.parse(operation.value);
  assert.equal(serialized.length, 2);
  assert.equal(serialized[0].data.title, '可持久化版本');
  assert.equal(operation.value.includes('"redo"'), false);

  const hydrated = hydrateAppHistoryState(operation.value, data);
  assert.equal(hydrated.history[0].data.title, '可持久化版本');
  assert.deepEqual(hydrated.redo, []);
  const fallback = hydrateAppHistoryState('{broken', data, { now: 400 });
  assert.equal(fallback.history.length, 1);
  assert.equal(fallback.history[0].timestamp, 400);

  const withImage = structuredClone(changed);
  withImage.avatar = 'data:image/png;base64,AAAA';
  assert.equal(prepareAppHistoryPersistence(state, withImage), null);
});

test('application history versions expose summaries and isolated restore payloads', () => {
  const data = createDefaultData();
  const state = createAppHistoryState(data, { now: 100 });
  const changed = structuredClone(data);
  changed.sections.find((item) => item.kind === 'schedule').events.push({ id: 'history-event', date: '2026-07-12', text: '历史任务' });
  pushAppHistorySnapshot(state, changed, { now: 200 });
  const versions = collectAppHistoryVersions(state);
  assert.deepEqual(versions.map((item) => item.timestamp), [200, 100]);
  assert.equal(versions[0].sectionCount, data.sections.length);
  assert.equal(versions[0].directionCount, data.sections.filter((item) => item.kind === 'direction').length);
  assert.equal(versions[0].scheduleEventCount, 1);
  const restored = getAppHistoryVersion(state, 1);
  restored.sections[0].title = '外部改写';
  assert.notEqual(state.history[1].data.sections[0].title, '外部改写');
  assert.equal(getAppHistoryVersion(state, 99), null);
});

test('quick capture routes records into schedule, experiment diary, literature diary, and inspiration', () => {
  const data = createDefaultData();

  addQuickCapture(data, { type: 'schedule', date: '2026-07-09', title: '整理实验数据', content: '上午完成' });
  addQuickCapture(data, { type: 'experiment', date: '2026-07-09', title: 'PCR 条件预实验', content: '温度梯度' });
  addQuickCapture(data, { type: 'literature', date: '2026-07-09', title: 'Transformer 综述', doi: '10.1000/demo', content: '核心结论' });
  addQuickCapture(data, { type: 'inspiration', date: '2026-07-09', title: '失败样本做对照', content: '下次验证' });

  assert.equal(getSectionByKind(data, 'schedule').events[0].text, '整理实验数据：上午完成');
  assert.equal(getSectionByKind(data, 'experiment-diary').entries[0].title, 'PCR 条件预实验');
  assert.equal(getSectionByKind(data, 'literature-diary').entries[0].doi, '10.1000/demo');

  const inspiration = getSectionByKind(data, 'inspiration').subsections.find((subsection) => subsection.title === '灵感快照');
  assert.match(inspiration.content, /失败样本做对照/);
  assert.match(inspiration.content, /下次验证/);
});

test('schedule event helper creates and edits a dated task without duplication', () => {
  const data = createDefaultData();
  const created = saveScheduleEvent(data, {
    date: '2026-07-10',
    text: '整理实验记录'
  }, { now: 1000 });

  assert.equal(created.date, '2026-07-10');
  assert.equal(created.text, '整理实验记录');
  assert.equal(created.done, false);
  assert.equal(created.createdAt, 1000);

  const updated = saveScheduleEvent(data, {
    id: created.id,
    date: '2026-07-11',
    text: '整理并复核实验记录',
    done: true
  }, { now: 2000 });

  assert.equal(updated.id, created.id);
  assert.equal(updated.date, '2026-07-11');
  assert.equal(updated.text, '整理并复核实验记录');
  assert.equal(updated.done, true);
  assert.equal(updated.updatedAt, 2000);
  assert.equal(getSectionByKind(data, 'schedule').events.length, 1);
});

test('schedule task deletion round-trips through recycle bin at its original position', () => {
  const data = createDefaultData();
  const first = saveScheduleEvent(data, { text: '第一项任务', date: '2026-07-11' }, { now: 1000 });
  const second = saveScheduleEvent(data, { text: '第二项任务', date: '2026-07-12', done: true }, { now: 1100 });

  const removed = moveScheduleEventToRecycleBin(data, first.id, { now: 1200 });
  assert.equal(removed.id, first.id);
  assert.deepEqual(getSectionByKind(data, 'schedule').events.map((item) => item.id), [second.id]);

  const trash = collectRecycleBin(data).find((item) => item.id === first.id);
  assert.equal(trash.type, 'schedule-entry');
  assert.equal(trash.sourceIndex, 1);
  assert.equal(trash.payload.date, '2026-07-11');

  const restored = restoreRecycleItem(data, trash);
  assert.equal(restored.id, first.id);
  assert.deepEqual(getSectionByKind(data, 'schedule').events.map((item) => item.id), [second.id, first.id]);
  assert.equal(collectRecycleBin(data).some((item) => item.id === first.id), false);

  moveScheduleEventToRecycleBin(data, first.id, { now: 1300 });
  const permanentTrash = collectRecycleBin(data).find((item) => item.id === first.id);
  assert.equal(permanentlyDeleteRecycleItem(data, permanentTrash).id, first.id);
  assert.equal(collectRecycleBin(data).some((item) => item.id === first.id), false);
});

test('diary date helpers create, collect, and update experiment and literature entries', () => {
  const data = createDefaultData();
  const experiment = createDiaryEntry(data, 'experiment', '2026-07-10', { now: 1000 });
  const literature = createDiaryEntry(data, 'literature', '2026-07-10', { now: 1100 });

  assert.equal(experiment.title, '实验记录');
  assert.equal(experiment.summary, '');
  assert.match(experiment.content, /记录实验条件/);
  assert.equal(literature.title, '文献记录');
  assert.match(literature.note, /记录核心结论/);

  const experimentEntries = collectDiaryDateEntries(data, 'experiment', '2026-07-10');
  const literatureEntries = collectDiaryDateEntries(data, 'literature', '2026-07-10');
  assert.deepEqual(experimentEntries.map((item) => item.id), [experiment.id]);
  assert.deepEqual(literatureEntries.map((item) => item.id), [literature.id]);

  const updatedExperiment = updateDiaryEntry(data, 'experiment', experiment.id, {
    title: '温度梯度实验',
    summary: '完成三组条件'
  }, { now: 2000 });
  const updatedLiterature = updateDiaryEntry(data, 'literature', literature.id, {
    doi: '10.1000/example',
    note: '<p>核心方法</p>'
  }, { now: 2100 });

  assert.equal(updatedExperiment.summary, '完成三组条件');
  assert.equal(updatedExperiment.updatedAt, 2000);
  assert.equal(updatedLiterature.doi, '10.1000/example');
  assert.equal(updatedLiterature.note, '<p>核心方法</p>');
  assert.equal(updatedLiterature.updatedAt, 2100);

  assert.equal(shiftIsoDate('2026-07-31', 1), '2026-08-01');
  assert.equal(shiftIsoDate('2026-01-01', -1), '2025-12-31');
  assert.equal(shiftIsoDate('2024-02-28', 1), '2024-02-29');
});

test('weekly report aggregates tasks, diaries, experiments, literature, and failures', () => {
  const data = createDefaultData();
  const schedule = getSectionByKind(data, 'schedule');
  schedule.events.push(
    { id: 'task-1', date: '2026-07-06', text: '完成样品制备', done: true },
    { id: 'task-2', date: '2026-07-12', text: '复核谱图', done: false },
    { id: 'task-outside', date: '2026-07-13', text: '下周任务', done: false }
  );
  getSectionByKind(data, 'experiment-diary').entries.push({ id: 'eday-1', date: '2026-07-08', title: '温度梯度实验', content: '<p>条件稳定</p>' });
  getSectionByKind(data, 'literature-diary').entries.push({ id: 'lday-1', date: '2026-07-09', title: '催化综述', doi: '10.1000/review', note: '<p>记录机理</p>' });
  const direction = getSectionByKind(data, 'direction');
  direction.subsections.find((item) => item.type === 'experiment').experiments.push({ id: 'exp-1', date: '2026-07-10', title: '重复性验证', status: '成功' });
  data.failureLibrary.push({ id: 'failure-1', date: '2026-07-11', title: '空白对照异常', failureReason: '污染' });

  const report = buildWeeklyReport(data, { referenceDate: '2026-07-09' });

  assert.equal(report.startDate, '2026-07-06');
  assert.equal(report.endDate, '2026-07-12');
  assert.equal(report.tasks.total, 2);
  assert.equal(report.tasks.completed, 1);
  assert.equal(report.tasks.pending, 1);
  assert.equal(report.experiments.length, 2);
  assert.equal(report.literature.length, 1);
  assert.equal(report.failures.length, 1);
  assert.match(report.markdown, /# 科研周报/);
  assert.match(report.markdown, /温度梯度实验/);
  assert.doesNotMatch(report.markdown, /下周任务/);
});

test('laboratory calculators return dilution, solution mass, and centrifuge conversions', () => {
  assert.deepEqual(calculateDilution({ stockConcentration: 10, targetConcentration: 2, targetVolume: 50 }), {
    ok: true,
    stockVolume: 10,
    solventVolume: 40
  });
  assert.equal(calculateDilution({ stockConcentration: 1, targetConcentration: 2, targetVolume: 50 }).ok, false);

  const solution = calculateSolutionMass({ molarity: 0.5, volumeMl: 100, molecularWeight: 58.44 });
  assert.equal(solution.ok, true);
  assert.equal(solution.massGrams, 2.922);

  const rcf = calculateCentrifuge({ mode: 'rpm-to-rcf', rpm: 10000, radiusCm: 8 });
  assert.equal(rcf.ok, true);
  assert.equal(Math.round(rcf.rcf), 8944);
  const rpm = calculateCentrifuge({ mode: 'rcf-to-rpm', rcf: rcf.rcf, radiusCm: 8 });
  assert.equal(Math.round(rpm.rpm), 10000);
});

test('manual backup helper appends a restorable version and enforces retention', () => {
  const data = createDefaultData();
  const existing = Array.from({ length: 14 }, (_, index) => ({
    id: `old-${index}`,
    createdAt: index,
    data
  }));
  const backups = createManualBackupVersion(data, existing, { now: 123456, date: '2026-07-10' });

  assert.equal(backups.length, 14);
  assert.equal(backups[0].id, 'backup-manual-123456');
  assert.equal(backups[0].date, '2026-07-10');
  assert.equal(backups[0].kind, 'manual');
  assert.notEqual(backups[0].data, data);
});

test('reorder helpers move research directions and subsections within their editable groups', () => {
  const data = createDefaultData();
  data.sections.splice(7, 0, {
    ...getSectionByKind(createDefaultData(), 'direction'),
    id: 'section-direction-2',
    title: '研究方向 2'
  });
  const firstDirection = data.sections.find((section) => section.id === 'section-direction-1');
  const secondDirection = data.sections.find((section) => section.id === 'section-direction-2');
  const firstSub = firstDirection.subsections[0];
  const secondSub = firstDirection.subsections[1];

  moveSection(data, secondDirection.id, -1);
  moveSubsection(data, firstDirection.id, secondSub.id, -1);

  assert.deepEqual(data.sections.filter((section) => section.kind === 'direction').map((section) => section.title), ['研究方向 2', '研究方向 1']);
  assert.deepEqual(firstDirection.subsections.slice(0, 2).map((subsection) => subsection.title), [secondSub.title, firstSub.title]);

  moveSection(data, secondDirection.id, -1);
  moveSubsection(data, firstDirection.id, secondSub.id, -1);

  assert.deepEqual(data.sections.filter((section) => section.kind === 'direction').map((section) => section.title), ['研究方向 2', '研究方向 1']);
  assert.deepEqual(firstDirection.subsections.slice(0, 2).map((subsection) => subsection.title), [secondSub.title, firstSub.title]);
});

test('drag reorder helpers move directions and subsections directly to target indexes', () => {
  const data = createDefaultData();
  data.sections.splice(7, 0,
    { ...getSectionByKind(createDefaultData(), 'direction'), id: 'section-direction-2', title: '研究方向 2' },
    { ...getSectionByKind(createDefaultData(), 'direction'), id: 'section-direction-3', title: '研究方向 3' }
  );
  const direction = data.sections.find((section) => section.id === 'section-direction-1');
  const draggedSubsection = direction.subsections[0];

  assert.equal(moveSectionToIndex(data, 'section-direction-3', 0), true);
  assert.deepEqual(data.sections.filter((section) => section.kind === 'direction').map((section) => section.title), ['研究方向 3', '研究方向 1', '研究方向 2']);

  assert.equal(moveSectionToIndex(data, 'section-direction-3', 99), false);
  assert.deepEqual(data.sections.filter((section) => section.kind === 'direction').map((section) => section.title), ['研究方向 3', '研究方向 1', '研究方向 2']);

  assert.equal(moveSubsectionToIndex(data, direction.id, draggedSubsection.id, 4), true);
  assert.equal(direction.subsections[4].id, draggedSubsection.id);

  assert.equal(moveSubsectionToIndex(data, direction.id, draggedSubsection.id, -1), false);
  assert.equal(direction.subsections[4].id, draggedSubsection.id);
});

test('sync config and payload mirror the target Supabase workspace contract', () => {
  const data = createDefaultData();
  const config = normalizeSupabaseConfig({
    serverUrl: 'https://api.keyandiary.site/',
    email: 'lab@example.com',
    autoSync: true,
    syncOnSave: true,
    syncIntervalSec: 999
  });
  const payload = buildSupabaseSyncPayload(data, { clientId: 'client-1', updatedAt: 1234 });

  assert.equal(config.url, 'https://api.keyandiary.site');
  assert.equal(config.email, 'lab@example.com');
  assert.equal(config.syncIntervalSec, 120);
  assert.equal(payload.schema, 'research-diary-sync-v2');
  assert.equal(payload.clientId, 'client-1');
  assert.equal(payload.version, data.version);
  assert.equal(payload.data.sections.length, data.sections.length);
});

test('sync auth helpers mirror account login and cloud operation contracts', () => {
  const data = createDefaultData();
  const config = normalizeSupabaseConfig({
    serverUrl: 'https://api.keyandiary.site/',
    email: 'lab@example.com',
    anonKey: 'anon-public',
    syncIntervalSec: 15
  });
  const session = normalizeSupabaseSession({
    token: ' token-1 ',
    user: { id: 'user-1', email: 'lab@example.com' },
    clientId: 'client-1',
    expiresAt: 2000
  });
  const login = buildSupabaseAuthRequest('login', config, { email: 'lab@example.com', password: 'secret' });
  const register = buildSupabaseAuthRequest('register', config, { email: 'new@example.com', password: 'secret' });
  const logout = buildSupabaseAuthRequest('logout', config, { token: session.token });
  const upload = buildSupabaseSyncRequest('upload', data, config, session, { updatedAt: 3000 });
  const download = buildSupabaseSyncRequest('download', data, config, session, { cloudUpdatedAt: 2500 });

  assert.equal(SUPABASE_CLIENT_ID_KEY, 'academicResearchSupabaseClientId');
  assert.equal(SUPABASE_AUTH_TOKEN_KEY, 'academicResearchSupabaseAuthToken');
  assert.equal(SUPABASE_AUTH_USER_KEY, 'academicResearchSupabaseAuthUser');
  assert.equal(session.isAuthenticated, true);
  assert.equal(login.method, 'POST');
  assert.equal(login.url, 'https://api.keyandiary.site/auth/login');
  assert.equal(register.url, 'https://api.keyandiary.site/auth/register');
  assert.equal(logout.headers.Authorization, 'Bearer token-1');
  assert.equal(upload.url, 'https://api.keyandiary.site/sync/upload');
  assert.equal(upload.headers.Authorization, 'Bearer token-1');
  assert.equal(upload.body.payload.schema, 'research-diary-sync-v2');
  assert.equal(upload.body.mode, 'upload');
  assert.equal(download.url, 'https://api.keyandiary.site/sync/download');
  assert.equal(download.conflict, 'cloud-newer');
  assert.equal(buildSupabaseSyncRequest('bidirectional', data, config, session).url, 'https://api.keyandiary.site/sync/bidirectional');
});

test('cloud-drive snapshots round-trip without an application account', () => {
  const data = createDefaultData();
  const snapshot = buildCloudDriveSnapshot(data, { updatedAt: 1234 });
  const restored = extractCloudDriveSnapshot(JSON.stringify(snapshot));
  const legacy = extractCloudDriveSnapshot(JSON.stringify(data));

  assert.equal(snapshot.schema, 'research-diary-cloud-drive-v1');
  assert.equal(snapshot.updatedAt, 1234);
  assert.equal(restored.updatedAt, 1234);
  assert.equal(restored.data.sections.length, data.sections.length);
  assert.equal(legacy.data.sections.length, data.sections.length);
  assert.throws(() => extractCloudDriveSnapshot('{"bad":true}'), /有效的科研日记同步快照/);
});

test('cloud-drive conflict detection protects newer remote snapshots', () => {
  assert.equal(classifyCloudDriveSnapshotConflict(3000, 2000).requiresConfirmation, true);
  assert.equal(classifyCloudDriveSnapshotConflict(2000, 2000).requiresConfirmation, false);
  assert.equal(classifyCloudDriveSnapshotConflict(1000, 2000).requiresConfirmation, false);
  assert.equal(classifyCloudDriveSnapshotConflict(3000, 0).requiresConfirmation, true);
  assert.equal(classifyCloudDriveSnapshotConflict(0, 0).hasRemoteSnapshot, false);
  assert.equal(classifyCloudDriveSnapshotConflict(0, 0, true).requiresConfirmation, true);
});

test('sync response helpers accept common token and cloud payload envelopes', () => {
  const data = createDefaultData();
  const session = normalizeSupabaseAuthResponse({
    data: {
      session: { access_token: 'cloud-token', expires_at: 12345 },
      user: { id: 'user-1', email: 'lab@example.com' }
    }
  });
  assert.equal(session.isAuthenticated, true);
  assert.equal(session.token, 'cloud-token');
  assert.equal(session.user.email, 'lab@example.com');
  assert.equal(session.expiresAt, 12345);

  assert.equal(extractSupabaseSyncData({ payload: { data } }), data);
  assert.equal(extractSupabaseSyncData({ data: { payload: { data } } }), data);
  assert.equal(extractSupabaseSyncData({ remote: { data } }), data);
  assert.equal(extractSupabaseSyncData({ data: { message: 'ok' } }), null);
});

test('rich text image blocks and draft metadata preserve target editor semantics', () => {
  const imageHtml = buildEditableImageBlock({
    source: 'data:image/png;base64,AAA',
    alt: '示意图',
    caption: '图 1：实验装置',
    width: 640
  });

  assert.match(imageHtml, /editable-image-block/);
  assert.match(imageHtml, /editable-image-preview/);
  assert.match(imageHtml, /图 1：实验装置/);
  assert.match(imageHtml, /width:640px/);
  assert.match(imageHtml, /data-image-action="replace"/);
  assert.match(imageHtml, /data-image-action="narrower"/);
  assert.match(imageHtml, /data-image-action="wider"/);
  assert.match(imageHtml, /data-image-action="edit-caption"/);
  assert.match(imageHtml, /data-image-action="annotate"/);
  assert.match(imageHtml, /editable-image-resize-handle/);

  const annotated = buildAnnotatedImageDataUrl({
    source: 'data:image/png;base64,AAA',
    width: 320,
    height: 200,
    annotations: [{ text: '关键区域', x: 40, y: 50, color: '#ef4444' }]
  });
  const decodedSvg = decodeURIComponent(annotated.replace('data:image/svg+xml;charset=utf-8,', ''));
  assert.match(annotated, /^data:image\/svg\+xml;charset=utf-8,/);
  assert.match(decodedSvg, /关键区域/);
  assert.match(decodedSvg, /#ef4444/);
  assert.match(decodedSvg, /data:image\/png;base64,AAA/);

  const smallAnnotated = decodeURIComponent(buildAnnotatedImageDataUrl({
    source: 'data:image/png;base64,AAA',
    width: 96,
    height: 64,
    annotations: []
  }).replace('data:image/svg+xml;charset=utf-8,', ''));
  assert.match(smallAnnotated, /width="96" height="64"/);

  const draft = normalizeDraftState({
    strokes: new Array(161).fill(null).map((_, index) => ({ id: `s${index}`, tool: 'pen', points: [{ x: index, y: index, p: 0.5 }] })),
    view: { x: 2, y: 3, scale: 9 }
  });

  assert.equal(draft.storage.driver, 'indexeddb');
  assert.equal(draft.storage.chunkSize, 80);
  assert.equal(draft.storage.chunkCount, 3);
  assert.equal(draft.view.scale, 4);
});

test('inserted images preserve small natural sizes and scale large images proportionally', () => {
  assert.deepEqual(calculateInsertedImageSize(96, 64), { width: 96, height: 64 });
  assert.deepEqual(calculateInsertedImageSize(1920, 1080), { width: 640, height: 360 });
  assert.deepEqual(calculateInsertedImageSize(1600, 1200, { maxWidth: 480 }), { width: 480, height: 360 });
});

test('draft canvas records persist strokes in 80-item IndexedDB chunks and hydrate them', () => {
  const data = createDefaultData();
  const direction = getSectionByKind(data, 'direction');
  const draft = createSubsection('draft', { title: '分片草稿' });
  draft.draftState = normalizeDraftState({
    strokes: new Array(205).fill(null).map((_, index) => ({
      id: `stroke-${index}`,
      tool: 'pen',
      color: '#1d4ed8',
      width: 2,
      points: [{ x: index, y: index + 1, p: 0.5 }]
    })),
    storage: { updatedAt: 9876 }
  });
  direction.subsections.push(draft);

  const records = buildDraftCanvasRecords(data, { now: 9999 });
  const draftRecords = records.filter((record) => record.subsectionId === draft.id);
  const meta = draftRecords.find((record) => record.kind === 'meta');
  const chunks = draftRecords.filter((record) => record.kind === 'chunk');
  assert.equal(meta.chunkCount, 3);
  assert.deepEqual(chunks.map((chunk) => chunk.strokes.length), [80, 80, 45]);
  assert.equal(meta.state.strokes, undefined);

  draft.draftState = normalizeDraftState({ strokes: [], storage: { updatedAt: 0 } });
  assert.equal(hydrateDraftCanvasRecords(data, records), 1);
  assert.equal(draft.draftState.strokes.length, 205);
  assert.equal(draft.draftState.strokes[204].id, 'stroke-204');
  assert.equal(draft.draftState.storage.chunkCount, 3);
  assert.equal(draft.draftState.storage.updatedAt, 9876);
});

test('formula blocks preserve KaTeX-compatible math delimiters and safe rendering metadata', () => {
  const inline = buildFormulaHtml('E = mc^2 <script>', { display: false });
  const block = buildFormulaHtml('\\int_0^1 x^2 dx', { display: true });

  assert.match(inline, /class="math-formula inline-formula"/);
  assert.match(inline, /data-formula="E = mc\^2 &lt;script&gt;"/);
  assert.match(inline, /\$E = mc\^2 &lt;script&gt;\$/);
  assert.doesNotMatch(inline, /<script>/);

  assert.match(block, /class="math-formula block-formula"/);
  assert.match(block, /data-display="true"/);
  assert.match(block, /\$\$\\int_0\^1 x\^2 dx\$\$/);
});

test('versioned Markdown documents preserve formulas across storage, search text, and export rendering', () => {
  const markdown = [
    '# 公式记录',
    '',
    '行内公式 $E = mc^2$。',
    '',
    '$$',
    '\\int_0^1 x^2 \\, dx = \\frac{1}{3}',
    '$$',
    '',
    '| 参数 | 数值 |',
    '| --- | --- |',
    '| $x$ | 1 |'
  ].join('\n');
  const stored = serializeMarkdownDocument(markdown);

  assert.equal(isMarkdownDocument(stored), true);
  assert.equal(extractMarkdownSource(stored), markdown);
  assert.match(stripHtml(stored), /E = mc\^2/);
  assert.match(stripHtml(stored), /参数/);
  assert.match(renderEditorDocument(stored), /<h1>公式记录<\/h1>/);

  const data = createDefaultData();
  const direction = getSectionByKind(data, 'direction');
  direction.subsections[0].content = stored;
  const exported = exportMarkdown(data);
  assert.match(exported, /行内公式 \$E = mc\^2\$/);
  assert.match(exported, /\\int_0\^1/);

  const inspiration = getSectionByKind(data, 'inspiration');
  inspiration.subsections[0].content = serializeMarkdownDocument('# 灵感');
  addQuickCapture(data, { type: 'inspiration', date: '2026-07-10', title: '公式灵感', content: '$a^2+b^2=c^2$' });
  const appended = extractMarkdownSource(inspiration.subsections[0].content);
  assert.match(appended, /### 公式灵感/);
  assert.match(appended, /\$a\^2\+b\^2=c\^2\$/);
});

test('mobile quickbar position helper clamps collapsed capsule inside viewport', () => {
  assert.deepEqual(
    clampMobileQuickbarPosition({ x: -50, y: 900 }, { width: 390, height: 844 }),
    { x: 12, y: 768 }
  );
  assert.deepEqual(
    clampMobileQuickbarPosition({ x: 999, y: -10 }, { width: 390, height: 844, capsuleWidth: 72, capsuleHeight: 58, margin: 16 }),
    { x: 302, y: 16 }
  );
});

test('floating control position helper keeps a draggable quick capture button inside the viewport', () => {
  assert.deepEqual(
    clampFloatingControlPosition({ x: 500, y: -20 }, { width: 390, height: 844, controlWidth: 50, controlHeight: 50, margin: 14 }),
    { x: 326, y: 14 }
  );
  assert.deepEqual(
    clampFloatingControlPosition({ x: 120, y: 700 }, { width: 1280, height: 800, controlWidth: 58, controlHeight: 58, margin: 16 }),
    { x: 120, y: 700 }
  );
});

test('literature, profile, and recycle helpers preserve target export surfaces', () => {
  const data = createDefaultData();
  const direction = getSectionByKind(data, 'direction');
  const literature = direction.subsections.find((subsection) => subsection.type === 'literature');
  literature.categories[0].papers.push({
    id: 'paper-1',
    title: 'A Better Research Diary',
    authors: 'Yang Yi and Chen Li',
    journal: 'Nature Methods',
    year: '2026',
    doi: '10.1038/demo'
  });
  getSectionByKind(data, 'literature-diary').entries.push({
    id: 'ld-1',
    title: 'Daily Reading Note',
    authors: 'Ada Lovelace',
    journal: 'Science',
    year: '1843',
    doi: '10.1126/demo'
  });
  data.recycleBin.push({ id: 'trash-1', type: 'section', title: '旧方向', deletedAt: 123 });
  direction.recycleBin = [{ id: 'trash-2', type: 'subsection', title: '旧小节', deletedAt: 456 }];

  const bib = exportBibTeX(data);
  assert.match(bib, /@article\{yang2026a/);
  assert.match(bib, /doi = \{10.1038\/demo\}/);
  assert.match(bib, /@article\{lovelace1843daily/);

  const profile = normalizeProfile({ displayName: '  YY  ', institution: 'Lab', avatar: 'data:image/png;base64,AAA' });
  assert.equal(profile.displayName, 'YY');
  assert.equal(profile.institution, 'Lab');
  assert.equal(profile.avatar.startsWith('data:image/png'), true);

  const trash = collectRecycleBin(data);
  assert.deepEqual(trash.map((item) => item.id), ['trash-1', 'trash-2']);
  assert.equal(trash[1].sourceSectionTitle, '研究方向 1');
});

test('global paper library helpers add, update, delete, and export entries', () => {
  const data = createDefaultData();
  const added = addPaperToLibrary(data, {
    doi: '10.1038/library-demo',
    title: 'Global Paper Library',
    authors: 'Ada Lovelace',
    journal: 'Nature',
    year: '2026'
  }, { now: 1234 });

  assert.equal(data.paperLibrary.length, 1);
  assert.equal(added.expanded, true);
  assert.equal(added.createdAt, 1234);
  assert.equal(added.updatedAt, 1234);

  const updated = updatePaperLibraryEntry(data, added.id, { expanded: false, note: '<p>重点方法</p>' }, { now: 2345 });
  assert.equal(updated.expanded, false);
  assert.equal(updated.note, '<p>重点方法</p>');
  assert.equal(updated.updatedAt, 2345);
  assert.match(exportBibTeX(data), /library-demo/);

  const removed = deletePaperFromLibrary(data, added.id);
  assert.equal(removed.title, 'Global Paper Library');
  assert.equal(data.paperLibrary.length, 0);
});

test('global papers can be delivered to any literature category without duplicate copies', () => {
  const data = createDefaultData();
  const globalPaper = addPaperToLibrary(data, {
    id: 'paper-library-source',
    title: 'Reusable <sub>CO2</sub> workflow',
    authors: 'Ada Lovelace',
    journal: 'Nature',
    year: '2026',
    doi: 'https://doi.org/10.1038/reusable',
    abstractEn: 'A complete English abstract with sufficient scientific evidence for reuse.',
    abstractZh: '一份可复用的中文摘要。',
    note: '<p>关键笔记</p>'
  });
  const targets = collectLiteratureTargets(data);
  const target = targets.find((item) => item.sectionId === 'section-direction-1');
  assert.ok(target);
  assert.match(target.label, /研究方向 1 \/ 相关文献/);

  const delivered = sendLibraryPaperToTarget(data, globalPaper.id, target.value, { id: 'delivered-paper', now: 1234 });
  assert.equal(delivered.ok, true);
  assert.equal(delivered.paper.id, 'delivered-paper');
  assert.equal(delivered.paper.doi, '10.1038/reusable');
  assert.equal(delivered.paper.abstractEn, globalPaper.abstractEn);
  assert.equal(delivered.paper.abstractZh, globalPaper.abstractZh);
  assert.equal(delivered.paper.note, '<p>关键笔记</p>');
  assert.equal(delivered.paper.expanded, false);
  assert.equal(data.paperLibrary.length, 1);
  assert.equal(delivered.subsection.updatedAt, 1234);

  const duplicate = sendLibraryPaperToTarget(data, globalPaper.id, target.value);
  assert.equal(duplicate.ok, false);
  assert.equal(duplicate.reason, 'duplicate');
  assert.equal(delivered.category.papers.length, 1);
  assert.deepEqual(sendLibraryPaperToTarget(data, globalPaper.id, ''), { ok: false, reason: 'target-required' });
  assert.deepEqual(sendLibraryPaperToTarget(data, 'missing-paper', target.value), { ok: false, reason: 'paper-not-found' });
});

test('global and direction papers round-trip through recycle bin at their original positions', () => {
  const data = createDefaultData();
  addPaperToLibrary(data, { id: 'global-first', title: 'First', doi: '10.1/first', abstractZh: '摘要一' }, { now: 1 });
  addPaperToLibrary(data, { id: 'global-second', title: 'Second', doi: '10.1/second', note: '<p>笔记二</p>' }, { now: 2 });
  const direction = getSectionByKind(data, 'direction');
  const literature = direction.subsections.find((item) => item.type === 'literature');
  const category = literature.categories[0];
  category.papers = [
    { id: 'direction-first', title: 'Direction First', doi: '10.2/first', abstractEn: 'English abstract' },
    { id: 'direction-second', title: 'Direction Second', doi: '10.2/second', abstractZh: '中文摘要', note: '<p>方向笔记</p>' }
  ];

  const removedGlobal = movePaperLibraryItemToRecycleBin(data, 'global-first', { now: 100 });
  assert.equal(removedGlobal.title, 'First');
  const globalTrash = data.recycleBin[0];
  assert.equal(globalTrash.type, 'paper-library-item');
  assert.equal(globalTrash.sourceIndex, 1);
  assert.equal(globalTrash.sourceSectionTitle, '文献库 / DOI 抓取');
  restoreRecycleItem(data, globalTrash);
  assert.deepEqual(data.paperLibrary.map((item) => item.id), ['global-second', 'global-first']);
  assert.equal(data.paperLibrary[1].abstractZh, '摘要一');

  const removedDirection = moveLiteraturePaperToRecycleBin(data, direction.id, literature.id, category.id, 'direction-first', { now: 200 });
  assert.equal(removedDirection.abstractEn, 'English abstract');
  const directionTrash = data.recycleBin[0];
  assert.equal(directionTrash.type, 'paper');
  assert.equal(directionTrash.sourceCategoryId, category.id);
  assert.equal(directionTrash.sourceIndex, 0);
  restoreRecycleItem(data, directionTrash);
  assert.deepEqual(category.papers.map((item) => item.id), ['direction-first', 'direction-second']);

  moveLiteraturePaperToRecycleBin(data, direction.id, literature.id, category.id, 'direction-first', { now: 300 });
  const permanentTrash = data.recycleBin[0];
  permanentlyDeleteRecycleItem(data, permanentTrash);
  assert.equal(data.recycleBin.some((item) => item.id === permanentTrash.id), false);
  assert.equal(category.papers.some((item) => item.id === 'direction-first'), false);
});

test('DOI metadata workflow normalizes identifiers, maps Crossref fields, and locates duplicates across libraries', () => {
  assert.equal(normalizeDoi(' https://doi.org/10.1038/S41586-026-00001-2 '), '10.1038/S41586-026-00001-2');
  assert.equal(normalizeDoi('doi:10.1126/demo'), '10.1126/demo');
  assert.deepEqual(buildDoiMetadataRequest('https://doi.org/10.1038/demo test'), {
    kind: 'doi-metadata',
    method: 'GET',
    url: 'https://api.crossref.org/works/10.1038%2Fdemo%20test',
    headers: { Accept: 'application/json' }
  });
  assert.equal(buildDoiMetadataRequest(''), null);

  const metadata = parseCrossrefMetadata({
    message: {
      DOI: '10.1038/demo',
      title: ['A precise research workflow'],
      author: [{ family: 'Lovelace', given: 'Ada' }, { family: 'Tu', given: 'Youyou' }],
      'container-title': ['Nature Methods'],
      issued: { 'date-parts': [[2026, 7, 11]] },
      abstract: '<jats:p>Measured <b>carefully</b>.</jats:p>'
    }
  });
  assert.equal(metadata.title, 'A precise research workflow');
  assert.equal(metadata.authors, 'Lovelace Ada, Tu Youyou');
  assert.equal(metadata.journal, 'Nature Methods');
  assert.equal(metadata.year, '2026');
  assert.equal(metadata.abstractEn, 'Measured carefully.');

  const data = createDefaultData();
  addPaperToLibrary(data, { id: 'global-doi', doi: 'https://doi.org/10.1038/global', title: 'Global' });
  const literature = getSectionByKind(data, 'direction').subsections.find((item) => item.type === 'literature');
  literature.categories[0].papers.push({ id: 'section-doi', doi: '10.1126/section', title: 'Section' });
  assert.deepEqual(findDuplicatePaperDoiLocation(data, 'DOI:10.1038/GLOBAL'), { source: 'paperLibrary', paperId: 'global-doi' });
  assert.deepEqual(findDuplicatePaperDoiLocation(data, 'https://doi.org/10.1126/section'), {
    source: 'sectionLiterature',
    sectionId: 'section-direction-1',
    subId: literature.id,
    catId: literature.categories[0].id,
    paperId: 'section-doi'
  });
  assert.equal(findDuplicatePaperDoiLocation(data, '10.1126/section', 'section-doi'), null);
});

test('multi-source abstract fallback rebuilds and selects the strongest valid abstract', () => {
  const requests = buildAbstractSourceRequests('10.1038/demo');
  assert.deepEqual(requests.map((item) => item.source), ['openalex', 'semantic-scholar', 'europe-pmc']);
  assert.match(requests[0].plan.url, /api\.openalex\.org/);
  assert.match(requests[1].plan.url, /api\.semanticscholar\.org/);
  assert.match(requests[2].plan.url, /ebi\.ac\.uk\/europepmc/);
  assert.ok(requests.every((item) => item.plan.timeoutMs === 7000));

  const openAlex = parseAbstractSourceResponse('openalex', {
    abstract_inverted_index: {
      This: [0], study: [1], reports: [2], a: [3], reproducible: [4], scientific: [5], workflow: [6], with: [7], enough: [8], detail: [9], for: [10], validation: [11], '.': [12]
    }
  });
  assert.equal(openAlex, 'This study reports a reproducible scientific workflow with enough detail for validation.');
  assert.equal(decodeOpenAlexInvertedIndex({ Alpha: [0], beta: [1], '.': [2] }), 'Alpha beta.');
  const semantic = parseAbstractSourceResponse('semantic-scholar', { abstract: 'Abstract: This semantic source provides a substantially longer description of the scientific method, validation evidence, limitations, and reproducibility outcomes for readers.' });
  const europePmc = parseAbstractSourceResponse('europe-pmc', { resultList: { result: [{ abstractText: '<p>This European source contains ten useful words for a valid scientific abstract candidate.</p>' }] } });
  assert.equal(normalizeAbstractText('<jats:p>Abstract: Clean&nbsp;text with enough spacing.</jats:p>'), 'Clean text with enough spacing.');
  assert.equal(pickBestAbstractCandidate(['too short', openAlex, semantic, europePmc], 'Different title'), semantic);
  assert.equal(pickBestAbstractCandidate(['DOI: 10.1038/demo', 'https://example.com'], ''), '');
});

test('abstract translation splits naturally, maps both providers, and rejects unchanged output', () => {
  const longText = `${'A'.repeat(690)}. ${'B'.repeat(690)}. ${'C'.repeat(300)}`;
  const chunks = splitTextForTranslation(longText, 1200);
  assert.equal(chunks.length, 2);
  assert.ok(chunks[0].endsWith('.'));
  assert.ok(chunks.every((chunk) => chunk.length <= 1200));
  assert.deepEqual(splitTextForTranslation(''), []);

  const requests = buildTranslationRequests('Scientific evidence');
  assert.deepEqual(requests.map((item) => item.source), ['google', 'mymemory']);
  assert.match(requests[0].plan.url, /translate\.googleapis\.com/);
  assert.match(requests[1].plan.url, /mymemory\.translated\.net/);
  assert.ok(requests.every((item) => item.plan.timeoutMs === 5000));
  assert.equal(parseTranslationResponse('google', [[['科学证据', 'Scientific evidence']]]), '科学证据');
  assert.equal(parseTranslationResponse('mymemory', { responseData: { translatedText: '科研证据' } }), '科研证据');
  assert.equal(isUsefulTranslation('科学证据', 'Scientific evidence'), true);
  assert.equal(isUsefulTranslation('  SCIENTIFIC   EVIDENCE ', 'Scientific evidence'), false);
  assert.equal(isUsefulTranslation('', 'Scientific evidence'), false);
});

test('experiment templates cover reaction, characterization, analysis, and failure records', () => {
  const reaction = createExperimentTemplate('reaction', { date: '2026-07-09' });
  const characterization = createExperimentTemplate('characterization');
  const analysis = createExperimentTemplate('analysis');
  const failure = createExperimentTemplate('failure');

  assert.equal(reaction.fieldMode, 'reaction');
  assert.equal(reaction.date, '2026-07-09');
  assert.match(reaction.content, /实验目的/);
  assert.equal(characterization.fieldMode, 'characterization');
  assert.match(characterization.content, /仪器参数/);
  assert.equal(analysis.fieldMode, 'analysis');
  assert.match(analysis.content, /数据来源/);
  assert.equal(failure.result, 'failed');
  assert.match(failure.troubleshooting, /原因假设/);
});

test('experiment modes migrate legacy records and expose target-specific editing semantics', () => {
  assert.deepEqual(Object.keys(EXPERIMENT_MODE_META), ['reaction', 'characterization', 'analysis', 'failure']);
  assert.equal(normalizeExperimentMode({ title: 'XRD 谱图测试', content: '' }), 'characterization');
  assert.equal(normalizeExperimentMode({ title: '动力学拟合', content: '<p>统计模型</p>' }), 'analysis');
  assert.equal(normalizeExperimentMode({ title: '异常复盘', result: 'failed' }), 'failure');
  assert.equal(normalizeExperimentMode({ title: '催化反应', result: 'pending' }), 'reaction');

  const experiment = { title: '待处理实验', result: 'pending', failureReason: '' };
  setExperimentMode(experiment, 'failure');
  assert.equal(experiment.fieldMode, 'failure');
  assert.equal(experiment.templateKey, 'failure');
  assert.equal(experiment.result, 'failed');
  assert.equal(getExperimentModeMeta(experiment).troubleshootingTitle, '排查动作');

  setExperimentMode(experiment, 'analysis');
  assert.equal(experiment.fieldMode, 'analysis');
  assert.equal(getExperimentModeMeta(experiment).pending, '分析中');
  assert.equal(getExperimentModeMeta(experiment).fields.yield, '关键指标 / 模型参数');
  assert.equal(getExperimentModeMeta(experiment).showFailureButton, false);
});

test('experiment identity assigns stable direction-year serial codes and resolves duplicate titles', () => {
  assert.equal(indexToAlphaCode(0), 'A');
  assert.equal(indexToAlphaCode(25), 'Z');
  assert.equal(indexToAlphaCode(26), 'AA');
  const data = createDefaultData();
  const firstDirection = getSectionByKind(data, 'direction');
  const secondDirection = {
    ...firstDirection,
    id: 'section-direction-2',
    title: '研究方向 2',
    subsections: [createSubsection('experiment', { title: '实验记录' })]
  };
  data.sections.push(secondDirection);
  const firstExperimentSubsection = firstDirection.subsections.find((item) => item.type === 'experiment');
  firstExperimentSubsection.experiments = [
    { id: 'exp-a', title: '重复实验', date: '2026-03-01', code: '' },
    { id: 'exp-b', title: '重复实验', date: '2026-03-01', code: 'bad-code' },
    { id: 'exp-c', title: '旧编号', date: '2025-12-01', code: 'A-2025-004' }
  ];
  secondDirection.subsections[0].experiments = [{ id: 'exp-d', title: '方向二实验', date: '2026-04-01', code: '' }];

  assignMissingExperimentCodes(data);
  assert.equal(getSectionExperimentPrefix(data, firstDirection.id), 'A');
  assert.equal(getSectionExperimentPrefix(data, secondDirection.id), 'B');
  assert.deepEqual(firstExperimentSubsection.experiments.map((item) => item.code), ['A-2026-001', 'A-2026-002', 'A-2025-004']);
  assert.equal(secondDirection.subsections[0].experiments[0].code, 'B-2026-001');
  assert.equal(getNextExperimentCode(data, firstDirection, '2026-05-01'), 'A-2026-003');

  ensureExperimentIdentityUnique(firstDirection, firstExperimentSubsection.experiments[1]);
  assert.equal(firstExperimentSubsection.experiments[1].title, '重复实验（副本2）');
  const pasted = pasteSubsectionClipboard(data, secondDirection.id, buildSubsectionClipboard(firstExperimentSubsection), { idFactory: (prefix) => `${prefix}-pasted` });
  assert.ok(pasted.experiments.every((item) => item.code === ''));
});

test('experiment field history mirrors target condition suggestions and inherit-last creation', () => {
  assert.equal(EXPERIMENT_FIELD_HISTORY_KEY, 'academicResearchExperimentFieldHistory');
  const data = createDefaultData();
  const direction = getSectionByKind(data, 'direction');
  const subsection = direction.subsections.find((item) => item.type === 'experiment');
  subsection.experiments = [
    { id: 'old-1', conditions: 'THF, -78 C, 1.2 eq' },
    { id: 'old-2', conditions: 'DCM, 25 C' },
    { id: 'old-3', conditions: 'THF, -78 C, 1.2 eq' }
  ];

  const collected = normalizeExperimentFieldHistory(null, data);
  assert.deepEqual(collected.conditions, ['THF, -78 C, 1.2 eq', 'DCM, 25 C']);
  let history = rememberExperimentFieldValue(collected, 'conditions', 'MeOH, reflux');
  history = rememberExperimentFieldValue(history, 'conditions', 'DCM, 25 C');
  assert.deepEqual(history.conditions.slice(0, 3), ['DCM, 25 C', 'MeOH, reflux', 'THF, -78 C, 1.2 eq']);
  for (let index = 0; index < 25; index += 1) history = rememberExperimentFieldValue(history, 'conditions', `condition-${index}`);
  assert.equal(history.conditions.length, 20);
  assert.equal(history.conditions[0], 'condition-24');

  const inherited = createBlankExperiment(subsection, { inheritLast: true, date: '2026-07-11' });
  const blank = createBlankExperiment(subsection, { date: '2026-07-11' });
  assert.equal(inherited.title, '实验4');
  assert.equal(inherited.date, '2026-07-11');
  assert.equal(inherited.conditions, 'THF, -78 C, 1.2 eq');
  assert.equal(inherited.content, '');
  assert.equal(blank.conditions, '');
});

test('experiment records preserve rich content and references through recycle restore', () => {
  const data = createDefaultData();
  const subsection = getSectionByKind(data, 'direction').subsections.find((item) => item.type === 'experiment');
  const experiment = createExperimentTemplate('failure', { now: 1000 });
  experiment.title = '失败实验完整记录';
  experiment.content = '<p>实验正文</p>';
  experiment.troubleshooting = '<p>排查路径</p>';
  experiment.stageConclusion = '<p>阶段结论</p>';
  experiment.references = ['paper-1'];
  subsection.experiments.push(experiment);

  const removed = moveExperimentToRecycleBin(data, subsection.id, experiment.id, { now: 2000 });
  assert.equal(removed.id, experiment.id);
  assert.equal(subsection.experiments.length, 0);

  const trash = collectRecycleBin(data).find((item) => item.id === experiment.id);
  assert.equal(trash.type, 'experiment');
  assert.equal(trash.sourceSubsectionId, subsection.id);
  assert.equal(trash.payload.troubleshooting, '<p>排查路径</p>');
  assert.deepEqual(trash.payload.references, ['paper-1']);

  const restored = restoreRecycleItem(data, trash);
  assert.equal(restored.stageConclusion, '<p>阶段结论</p>');
  assert.equal(subsection.experiments[0].title, '失败实验完整记录');
  assert.equal(collectRecycleBin(data).some((item) => item.id === experiment.id), false);
});

test('experiment helpers save failures and bind references', () => {
  const data = createDefaultData();
  const direction = getSectionByKind(data, 'direction');
  const experimentSub = direction.subsections.find((subsection) => subsection.type === 'experiment');
  const experiment = createExperimentTemplate('failure', {
    id: 'exp-failed-1',
    title: '失败样本',
    failureReason: '温度过高'
  });
  experimentSub.experiments.unshift(experiment);
  const paper = addPaperToLibrary(data, { id: 'paper-ref-1', title: 'Failure Analysis', doi: '10.1000/failure' }, { now: 123 });

  const linked = bindExperimentReference(data, experimentSub.id, experiment.id, paper.id, { now: 456 });
  assert.deepEqual(linked.references, ['paper-ref-1']);
  assert.equal(linked.updatedAt, 456);

  const unlinked = unbindExperimentReference(data, experimentSub.id, experiment.id, paper.id, { now: 567 });
  assert.deepEqual(unlinked.references, []);

  const saved = saveExperimentToFailureLibrary(data, experimentSub.id, experiment.id, { now: 678 });
  assert.equal(data.failureLibrary.length, 1);
  assert.equal(saved.experimentId, experiment.id);
  assert.equal(saved.title, '失败样本');
  assert.equal(saved.failureReason, '温度过高');
  assert.equal(saved.savedAt, 678);

  const removedFailure = deleteFailureLibraryEntry(data, saved.id);
  assert.equal(removedFailure.experimentId, experiment.id);
  assert.equal(data.failureLibrary.length, 0);
});

test('report html export produces office-compatible section content', () => {
  const data = createDefaultData();
  const html = exportReportHtml(data, { format: 'word' });
  const printHtml = exportReportHtml(data, { format: 'pdf', title: '科研日记 PDF 导出' });

  assert.match(html, /<html/);
  assert.match(html, /科研日记/);
  assert.match(html, /基础知识学习/);
  assert.match(html, /研究方向 1/);
  assert.match(html, /mso-/);
  assert.doesNotMatch(html, /<div class="print-preview-toolbar">/);
  assert.match(printHtml, /<div class="print-preview-toolbar">/);
  assert.match(printHtml, /onclick="window\.print\(\)"/);
  assert.match(printHtml, /@media print\{\.print-preview-toolbar\{display:none!important;/);
  assert.match(printHtml, /img\{display:block;max-width:100%;height:auto;\}/);
  assert.match(printHtml, /body\{max-width:960px;/);
});

test('copy and snapshot export helpers mirror target import export surfaces', () => {
  const data = createDefaultData();
  addQuickCapture(data, { type: 'schedule', date: '2026-07-09', title: '组会', content: '汇报最新进展' });

  const text = buildResearchCopyText(data, { generatedAt: 1234 });
  assert.match(text, /^科研日记研究文本/);
  assert.match(text, /基础知识学习/);
  assert.match(text, /2026-07-09 组会：汇报最新进展/);

  const copyJson = buildResearchCopyJson(data, { generatedAt: 1234 });
  assert.equal(copyJson.schema, 'keyandiary-research-copy-v1');
  assert.equal(copyJson.generatedAt, 1234);
  assert.equal(copyJson.data.sections.length, data.sections.length);
  assert.equal(copyJson.markdown.startsWith('# 科研日记'), true);

  const snapshot = buildLocalSnapshotExport(data, { id: 'snapshot-1', generatedAt: 5678 });
  assert.equal(snapshot.schema, 'keyandiary-local-snapshot-v1');
  assert.equal(snapshot.id, 'snapshot-1');
  assert.equal(snapshot.createdAt, 5678);
  assert.equal(snapshot.data.sections.length, data.sections.length);
  assert.match(snapshot.label, /科研日记本地快照/);
});

test('keyboard shortcut helper documents the target app shortcuts', () => {
  const shortcuts = getKeyboardShortcuts();
  const labels = shortcuts.map((item) => item.keys);

  assert.deepEqual(labels, ['?', 'Ctrl / Cmd + K', 'Ctrl / Cmd + S', 'Ctrl / Cmd + Z', 'Ctrl / Cmd + Shift + Z / Y', 'Ctrl / Cmd + Shift + F', 'Ctrl / Cmd + F', 'Ctrl / Cmd + /', 'Ctrl / Cmd + C / V / D', 'Delete / Backspace', 'Ctrl / Cmd + Enter', 'Esc']);
  assert.equal(shortcuts.find((item) => item.keys === 'Ctrl / Cmd + K').action, '打开快速命令面板');
  assert.equal(shortcuts.find((item) => item.keys === 'Ctrl / Cmd + S').action, '保存当前编辑状态');
});

test('subsection deletion moves the full record into section recycle bin', () => {
  const data = createDefaultData();
  const direction = getSectionByKind(data, 'direction');
  const removed = direction.subsections[0];

  const result = moveSubsectionToRecycleBin(data, direction.id, removed.id, { now: 1234 });

  assert.equal(result?.id, removed.id);
  assert.equal(direction.subsections.some((subsection) => subsection.id === removed.id), false);
  assert.equal(direction.recycleBin.length, 1);
  assert.equal(direction.recycleBin[0].id, removed.id);
  assert.equal(direction.recycleBin[0].title, removed.title);
  assert.equal(direction.recycleBin[0].type, 'subsection');
  assert.equal(direction.recycleBin[0].deletedAt, 1234);
  assert.equal(direction.recycleBin[0].payload.title, removed.title);
});

test('direction deletion preserves the full section and restores it at the original position', () => {
  const data = createDefaultData();
  const direction = data.sections.find((section) => section.kind === 'direction');
  const originalIndex = data.sections.findIndex((section) => section.id === direction.id);
  const originalSubsectionIds = direction.subsections.map((subsection) => subsection.id);

  const removed = moveSectionToRecycleBin(data, direction.id, { now: 123456 });
  assert.equal(removed.id, direction.id);
  assert.equal(data.sections.some((section) => section.id === direction.id), false);
  assert.equal(data.recycleBin[0].type, 'section');
  assert.equal(data.recycleBin[0].sourceIndex, originalIndex);
  assert.deepEqual(data.recycleBin[0].payload.subsections.map((subsection) => subsection.id), originalSubsectionIds);
  assert.equal(moveSectionToRecycleBin(data, 'section-schedule'), null);

  const restored = restoreRecycleItem(data, data.recycleBin[0]);
  assert.equal(restored.id, direction.id);
  assert.equal(data.sections[originalIndex].id, direction.id);
  assert.deepEqual(data.sections[originalIndex].subsections.map((subsection) => subsection.id), originalSubsectionIds);
  assert.equal(data.recycleBin.length, 0);
});

test('diary entry deletion moves the full entry into global recycle bin', () => {
  const data = createDefaultData();
  const diary = getSectionByKind(data, 'experiment-diary');
  addQuickCapture(data, { type: 'experiment', date: '2026-07-09', title: '删除测试', content: '记录正文' });
  const entry = diary.entries[0];

  const removed = moveDiaryEntryToRecycleBin(data, diary.id, entry.id, { now: 5678 });

  assert.equal(removed.id, entry.id);
  assert.equal(diary.entries.some((item) => item.id === entry.id), false);
  assert.equal(data.recycleBin[0].id, entry.id);
  assert.equal(data.recycleBin[0].type, 'experiment-diary-entry');
  assert.equal(data.recycleBin[0].sourceSectionId, diary.id);
  assert.equal(data.recycleBin[0].deletedAt, 5678);
  assert.equal(data.recycleBin[0].payload.title, '删除测试');
});

test('recycle bin restore returns subsection and diary entries to their source', () => {
  const data = createDefaultData();
  const direction = getSectionByKind(data, 'direction');
  const subsection = direction.subsections[0];
  moveSubsectionToRecycleBin(data, direction.id, subsection.id, { now: 1234 });

  const restoredSubsection = restoreRecycleItem(data, direction.recycleBin[0]);
  assert.equal(restoredSubsection.id, subsection.id);
  assert.equal(direction.subsections.some((item) => item.id === subsection.id), true);
  assert.equal(direction.recycleBin.length, 0);

  const diary = getSectionByKind(data, 'literature-diary');
  addQuickCapture(data, { type: 'literature', date: '2026-07-09', title: '恢复文献', content: 'note' });
  const entry = diary.entries[0];
  moveDiaryEntryToRecycleBin(data, diary.id, entry.id, { now: 5678 });

  const restoredEntry = restoreRecycleItem(data, data.recycleBin[0]);
  assert.equal(restoredEntry.id, entry.id);
  assert.equal(diary.entries.some((item) => item.id === entry.id), true);
  assert.equal(data.recycleBin.length, 0);
});

test('recycle bin permanent delete removes only the selected trash item', () => {
  const data = createDefaultData();
  const direction = getSectionByKind(data, 'direction');
  const first = direction.subsections[0];
  const second = direction.subsections[1];
  moveSubsectionToRecycleBin(data, direction.id, first.id, { now: 111 });
  moveSubsectionToRecycleBin(data, direction.id, second.id, { now: 222 });

  const removed = permanentlyDeleteRecycleItem(data, direction.recycleBin[0]);

  assert.equal(removed.id, second.id);
  assert.deepEqual(direction.recycleBin.map((item) => item.id), [first.id]);
  assert.equal(direction.subsections.some((item) => item.id === second.id), false);
});

test('restore latest deleted selects the newest item across global and section recycle bins', () => {
  const data = createDefaultData();
  const schedule = getSectionByKind(data, 'schedule');
  schedule.events.push({ id: 'old-global-trash', date: '2026-07-11', text: '旧日程', done: false });
  moveScheduleEventToRecycleBin(data, 'old-global-trash', { now: 100 });

  const direction = getSectionByKind(data, 'direction');
  const newestSubsection = direction.subsections[0];
  moveSubsectionToRecycleBin(data, direction.id, newestSubsection.id, { now: 200 });

  const result = restoreLatestRecycleBinItem(data);
  assert.equal(result.item.id, newestSubsection.id);
  assert.equal(direction.subsections.some((item) => item.id === newestSubsection.id), true);
  assert.equal(collectRecycleBin(data).some((item) => item.id === 'old-global-trash'), true);
  assert.equal(restoreLatestRecycleBinItem(createDefaultData()), null);
});

test('import payload preparation validates JSON and summarizes overwrite scope', () => {
  const original = createDefaultData();
  addQuickCapture(original, { type: 'schedule', date: '2026-07-09', title: '任务', content: '内容' });

  const prepared = prepareImportPayload(JSON.stringify(original));

  assert.equal(prepared.ok, true);
  assert.equal(prepared.data.sections.length, original.sections.length);
  assert.equal(prepared.summary.sections, original.sections.length);
  assert.equal(prepared.summary.scheduleEvents, 1);
  assert.match(prepared.confirmMessage, /导入将覆盖当前本地数据/);
  assert.match(prepared.confirmMessage, /8 个栏目/);

  const invalid = prepareImportPayload('{bad json');
  assert.equal(invalid.ok, false);
  assert.match(invalid.error, /JSON/);
});

test('import helpers accept backup wrappers and discover local snapshots', () => {
  const data = createDefaultData();
  addQuickCapture(data, { type: 'schedule', date: '2026-07-09', title: '来自备份', content: '恢复内容' });

  const wrapped = prepareImportPayload(JSON.stringify({ id: 'backup-1', createdAt: 1234, data }));

  assert.equal(wrapped.ok, true);
  assert.equal(wrapped.data.sections.length, data.sections.length);
  assert.equal(wrapped.summary.scheduleEvents, 1);

  const snapshots = collectLocalImportSnapshots([
    { key: 'academicResearchBackup-1000', value: JSON.stringify(data) },
    { key: 'academicResearchBackup-bad', value: '{bad json' },
    { key: 'academicResearchAutoBackups', value: JSON.stringify([{ id: 'daily-1', createdAt: 3000, data }, { id: 'daily-2', createdAt: 2000, data }]) }
  ]);

  assert.deepEqual(snapshots.map((item) => item.id), ['daily-1', 'daily-2', 'academicResearchBackup-1000']);
  assert.equal(snapshots[0].source, 'auto');
  assert.match(snapshots[2].label, /浏览器本地备份/);
  assert.equal(prepareImportPayload(snapshots[0].raw).ok, true);
});

test('draft viewport updates support zoom, pan, fullscreen, and lasso mode', () => {
  const base = normalizeDraftState({ view: { x: 5, y: 7, scale: 1 } });

  const zoomed = updateDraftViewport(base, { zoomDelta: 0.5 });
  assert.equal(zoomed.view.scale, 1.5);

  const panned = updateDraftViewport(zoomed, { panBy: { x: -30, y: 20 } });
  assert.equal(panned.view.x, -25);
  assert.equal(panned.view.y, 27);

  const fullscreen = updateDraftViewport(panned, { fullscreen: true });
  assert.equal(fullscreen.fullscreen, true);

  const lasso = updateDraftViewport(fullscreen, { tool: 'lasso' });
  assert.equal(lasso.tool, 'lasso');

  const clamped = updateDraftViewport(lasso, { zoomDelta: 99 });
  assert.equal(clamped.view.scale, 4);
});

test('draft lasso selects strokes intersecting the selection bounds', () => {
  const state = normalizeDraftState({
    strokes: [
      { id: 'inside', tool: 'pen', points: [{ x: 10, y: 10, p: 0.5 }, { x: 12, y: 12, p: 0.5 }] },
      { id: 'crossing', tool: 'pen', points: [{ x: 45, y: 45, p: 0.5 }, { x: 80, y: 80, p: 0.5 }] },
      { id: 'outside', tool: 'pen', points: [{ x: 120, y: 120, p: 0.5 }] }
    ]
  });

  const selected = selectDraftStrokesInBounds(state, { x1: 0, y1: 0, x2: 50, y2: 50 });

  assert.deepEqual(selected.selectedStrokeIds, ['inside', 'crossing']);
  assert.equal(selected.tool, 'lasso');
});

test('draft delete selected removes selected strokes and keeps undo history', () => {
  const selected = normalizeDraftState({
    selectedStrokeIds: ['inside'],
    strokes: [
      { id: 'inside', tool: 'pen', points: [{ x: 10, y: 10, p: 0.5 }] },
      { id: 'outside', tool: 'pen', points: [{ x: 120, y: 120, p: 0.5 }] }
    ]
  });

  const next = deleteSelectedDraftStrokes(selected);

  assert.deepEqual(next.strokes.map((stroke) => stroke.id), ['outside']);
  assert.deepEqual(next.undoStack.map((stroke) => stroke.id), ['inside']);
  assert.deepEqual(next.selectedStrokeIds, []);
  assert.equal(next.storage.strokeCount, 1);
});

test('draft sticky note helpers preserve text, position, color, edits, and deletion', () => {
  const created = addDraftStickyNote(normalizeDraftState({}), {
    text: '验证温度梯度',
    x: 120,
    y: 80,
    color: '#fef3c7'
  }, { id: 'note-1', now: 1000 });

  assert.equal(created.stickyNotes.length, 1);
  assert.deepEqual(created.stickyNotes[0], {
    id: 'note-1',
    text: '验证温度梯度',
    x: 120,
    y: 80,
    color: '#fef3c7',
    createdAt: 1000,
    updatedAt: 1000
  });
  assert.equal(created.storage.noteCount, 1);

  const updated = updateDraftStickyNote(created, 'note-1', { text: '验证三个温度梯度', x: 260, y: 160 }, { now: 2000 });
  assert.equal(updated.stickyNotes[0].text, '验证三个温度梯度');
  assert.equal(updated.stickyNotes[0].x, 260);
  assert.equal(updated.stickyNotes[0].y, 160);
  assert.equal(updated.stickyNotes[0].updatedAt, 2000);

  const deleted = deleteDraftStickyNote(updated, 'note-1');
  assert.equal(deleted.stickyNotes.length, 0);
  assert.equal(deleted.storage.noteCount, 0);
});

test('mindmap helpers delete nested nodes and add image nodes', () => {
  const nodes = [
    { id: 'root', text: '根节点', children: [
      { id: 'child', text: '子节点', children: [] }
    ] }
  ];

  const imageNode = addMindmapImageNode(nodes, 'root', {
    id: 'img-node',
    source: 'data:image/png;base64,AAA',
    caption: '图示'
  });

  assert.equal(imageNode.id, 'img-node');
  assert.equal(nodes[0].children[1].kind, 'image');
  assert.equal(nodes[0].children[1].image.src, 'data:image/png;base64,AAA');
  assert.equal(nodes[0].children[1].image.caption, '图示');

  const deleted = deleteMindmapNode(nodes, 'child');
  assert.equal(deleted.id, 'child');
  assert.deepEqual(nodes[0].children.map((node) => node.id), ['img-node']);
});

test('legacy data migrates direction bindings and progress entries safely', () => {
  const legacy = createDefaultData();
  legacy.version = '14.0-local-replica';
  const schedule = legacy.sections.find((section) => section.kind === 'schedule');
  schedule.events.push({ id: 'old-task', date: '2026-07-13', text: '旧任务', done: false });
  const progress = legacy.sections.find((section) => section.kind === 'progress-hub');
  delete progress.entries;
  const normalized = normalizeData(legacy);
  assert.equal(normalized.version, '15.0-direction-binding');
  assert.equal(normalized.sections.find((section) => section.kind === 'schedule').events[0].directionId, '');
  assert.deepEqual(normalized.sections.find((section) => section.kind === 'progress-hub').entries, []);
});

test('direction bindings aggregate four record types and support project search', () => {
  const data = createDefaultData();
  const direction = data.sections.find((section) => section.kind === 'direction');
  saveScheduleEvent(data, { id: 'task-one', date: '2026-07-13', text: '项目任务', directionId: direction.id });
  const experiment = createDiaryEntry(data, 'experiment', '2026-07-12', { id: 'experiment-one', directionId: direction.id });
  const literature = createDiaryEntry(data, 'literature', '2026-07-11', { id: 'literature-one', directionId: direction.id });
  saveProgressEntry(data, { id: 'progress-one', date: '2026-07-10', title: '完成标定', status: '已完成', content: '完成第一轮', directionId: direction.id });
  const activity = collectDirectionActivity(data, direction.id);
  assert.deepEqual(activity.map((item) => item.type), ['schedule', 'experiment-diary', 'literature-diary', 'progress-entry']);
  const search = filterGlobalSearchRecords(collectGlobalSearchRecords(data), { directionId: direction.id });
  assert.ok(search.some((item) => item.id === 'progress-one'));
  assert.ok(search.every((item) => item.directionId === direction.id));
  assert.equal(getDirectionTitle(data, experiment.directionId), direction.title);
  assert.equal(literature.directionId, direction.id);
});

test('deleting a direction unclassifies bound records while progress deletion restores from trash', () => {
  const data = createDefaultData();
  const direction = data.sections.find((section) => section.kind === 'direction');
  saveScheduleEvent(data, { date: '2026-07-13', text: '任务', directionId: direction.id });
  createDiaryEntry(data, 'experiment', '2026-07-13', { directionId: direction.id });
  createDiaryEntry(data, 'literature', '2026-07-13', { directionId: direction.id });
  const progress = saveProgressEntry(data, { date: '2026-07-13', title: '节点', directionId: direction.id });
  assert.equal(clearDirectionBindings(data, direction.id), 4);
  assert.equal(collectDirectionActivity(data, direction.id).length, 0);
  deleteProgressEntry(data, progress.id, { now: 1000 });
  const trash = data.recycleBin.find((item) => item.id === progress.id);
  assert.equal(trash.type, 'progress-entry');
  assert.equal(restoreRecycleItem(data, trash).id, progress.id);
});
