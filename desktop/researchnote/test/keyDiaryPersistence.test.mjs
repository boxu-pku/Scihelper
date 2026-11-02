import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import test from 'node:test';

import {
  APP_DATA_DB_NAME,
  APP_DATA_STORE_NAME,
  AUTO_BACKUPS_KEY,
  AUTO_BACKUP_DATE_KEY,
  CRASH_POINT_KEY,
  DATA_INDEXEDDB_UPDATED_AT_KEY,
  DATA_STORAGE_MODE_KEY,
  INDEXEDDB_SAFE_LIMIT_BYTES,
  SESSION_FLAG_KEY,
  STORAGE_KEY,
  buildPersistenceEffects,
  buildCrashPoint,
  buildClosedSessionFlag,
  addManualFailureRecord,
  collectFailureImportTargets,
  collectBackupVersions,
  createAutoBackupState,
  createDefaultData,
  deleteBackupVersion,
  getSectionByKind,
  moveFailureRecordToRecycleBin,
  permanentlyDeleteRecycleItem,
  planDataPersistence,
  recoverFromCrashPoint,
  restoreRecycleItem,
  updateFailureRecordField
} from '../src/lib/keyDiaryModel.js';

test('manual failure imports support optional experiment targets and recycle restoration', () => {
  const data = createDefaultData();
  const targets = collectFailureImportTargets(data);
  assert.ok(targets.length > 0);

  assert.equal(addManualFailureRecord(data, { reason: '温度失控' }).reason, 'title-required');
  assert.equal(addManualFailureRecord(data, { title: '空原因' }).reason, 'reason-required');

  const standalone = addManualFailureRecord(data, {
    title: '独立失败记录', date: '2026-07-10', reason: '未找到稳定窗口'
  }, { now: 1000, failureId: 'failure-standalone' });
  assert.equal(standalone.ok, true);
  assert.equal(standalone.experiment, null);
  assert.equal(standalone.record.sectionTitle, '未关联方向');

  const target = targets[0];
  const section = data.sections.find((item) => item.id === target.sectionId);
  const subsection = section.subsections.find((item) => item.id === target.subsectionId);
  const beforeExperiments = subsection.experiments.length;
  const linked = addManualFailureRecord(data, {
    title: '关联失败实验', date: '2026-07-11', conditions: '80 C', yield: '12%',
    reason: '<p>样品发生分解</p>', targetValue: target.value
  }, { now: 2000, failureId: 'failure-linked', experimentId: 'experiment-linked' });
  assert.equal(linked.ok, true);
  assert.equal(subsection.experiments.length, beforeExperiments + 1);
  assert.equal(linked.experiment.result, 'failed');
  assert.equal(linked.record.sourceKey, `${section.id}:${subsection.id}:experiment-linked`);

  const originalOrder = data.failureLibrary.map((item) => item.id);
  const recycled = moveFailureRecordToRecycleBin(data, 'failure-linked', { now: 3000 });
  assert.equal(recycled.type, 'failure-record');
  assert.ok(subsection.experiments.some((item) => item.id === 'experiment-linked'));
  restoreRecycleItem(data, recycled);
  assert.deepEqual(data.failureLibrary.map((item) => item.id), originalOrder);

  const recycledAgain = moveFailureRecordToRecycleBin(data, 'failure-linked', { now: 4000 });
  permanentlyDeleteRecycleItem(data, recycledAgain);
  assert.equal(data.recycleBin.some((item) => item.id === 'failure-linked'), false);
});

test('failure library edits synchronize linked experiments while standalone records remain editable', () => {
  const data = createDefaultData();
  const target = collectFailureImportTargets(data)[0];
  const linked = addManualFailureRecord(data, {
    title: '原始失败实验', date: '2026-07-10', reason: '原始原因', targetValue: target.value
  }, { now: 1000, failureId: 'failure-edit-linked', experimentId: 'experiment-edit-linked' });

  updateFailureRecordField(data, linked.record.id, 'expTitle', '更新后的实验', { now: 2000 });
  updateFailureRecordField(data, linked.record.id, 'date', '2026-07-11', { now: 2100 });
  updateFailureRecordField(data, linked.record.id, 'conditions', '120 C / 2 h', { now: 2200 });
  updateFailureRecordField(data, linked.record.id, 'yield', '8%', { now: 2300 });
  const updated = updateFailureRecordField(data, linked.record.id, 'reason', '<p>样品过热分解</p>', { now: 2400 });
  assert.equal(updated.record.title, '更新后的实验');
  assert.equal(updated.record.updatedAt, 2400);
  assert.equal(updated.experiment.title, '更新后的实验');
  assert.equal(updated.experiment.date, '2026-07-11');
  assert.equal(updated.experiment.conditions, '120 C / 2 h');
  assert.equal(updated.experiment.yield, '8%');
  assert.equal(updated.experiment.failureReason, '<p>样品过热分解</p>');
  assert.equal(updated.experiment.result, 'failed');

  const standalone = addManualFailureRecord(data, { title: '独立记录', reason: '待复查' }, { now: 3000, failureId: 'failure-edit-standalone' });
  assert.equal(updateFailureRecordField(data, standalone.record.id, 'conditions', '室温', { now: 3100 }).experiment, null);
  assert.equal(standalone.record.conditions, '室温');
  assert.equal(updateFailureRecordField(data, standalone.record.id, 'unknown', 'x'), null);
});

test('storage planner switches large payloads to the target IndexedDB contract', () => {
  const small = createDefaultData();
  const smallPlan = planDataPersistence(small, { safeLimitBytes: 100_000 });

  assert.equal(smallPlan.mode, 'localStorage');
  assert.equal(smallPlan.localStorageKey, STORAGE_KEY);
  assert.equal(smallPlan.storageModeKey, DATA_STORAGE_MODE_KEY);

  const large = { ...small, huge: 'x'.repeat(128) };
  const largePlan = planDataPersistence(large, { safeLimitBytes: 64, now: 1234 });

  assert.equal(largePlan.mode, 'indexedDB');
  assert.equal(largePlan.dbName, APP_DATA_DB_NAME);
  assert.equal(largePlan.storeName, APP_DATA_STORE_NAME);
  assert.equal(largePlan.currentId, 'current');
  assert.equal(largePlan.updatedAtKey, DATA_INDEXEDDB_UPDATED_AT_KEY);
  assert.equal(largePlan.updatedAt, 1234);
  assert.ok(INDEXEDDB_SAFE_LIMIT_BYTES >= 3_000_000);
});

test('auto backup and crash point helpers preserve daily recovery state', () => {
  const data = createDefaultData();
  const backup = createAutoBackupState(data, { today: '2026-07-09', now: 1234 });

  assert.equal(backup.storageKeys.backups, AUTO_BACKUPS_KEY);
  assert.equal(backup.storageKeys.date, AUTO_BACKUP_DATE_KEY);
  assert.equal(backup.shouldWrite, true);
  assert.equal(backup.date, '2026-07-09');
  assert.equal(backup.backups[0].createdAt, 1234);
  assert.equal(backup.backups[0].data.sections.length, data.sections.length);

  const unchanged = createAutoBackupState(data, { today: '2026-07-09', existingDate: '2026-07-09', existingBackups: backup.backups, now: 9999 });
  assert.equal(unchanged.shouldWrite, false);
  assert.equal(unchanged.backups[0].createdAt, 1234);

  const crash = buildCrashPoint(data, { sessionId: 'session-1', now: 2345 });
  assert.equal(crash.key, CRASH_POINT_KEY);
  assert.equal(crash.sessionFlagKey, SESSION_FLAG_KEY);
  assert.equal(crash.value.sessionId, 'session-1');

  const recovered = recoverFromCrashPoint(crash.value, { currentSessionClosed: false });
  assert.equal(recovered.shouldRecover, true);
  assert.equal(recovered.data.sections.length, data.sections.length);

  const matchedActiveSession = recoverFromCrashPoint(crash.value, { sessionFlag: 'session-1' });
  assert.equal(matchedActiveSession.shouldRecover, true);
  assert.equal(recoverFromCrashPoint(crash.value, { sessionFlag: buildClosedSessionFlag('session-1') }).shouldRecover, false);
  assert.equal(recoverFromCrashPoint(crash.value, { sessionFlag: 'different-session' }).shouldRecover, false);
});

test('backup versions expose summaries and deletion by id', () => {
  const data = createDefaultData();
  const second = { ...createDefaultData(), title: '第二版本' };
  const versions = collectBackupVersions([
    { id: 'older', date: '2026-07-08', createdAt: 1000, data },
    { id: 'newer', date: '2026-07-09', createdAt: 2000, data: second }
  ]);

  assert.deepEqual(versions.map((item) => item.id), ['newer', 'older']);
  assert.equal(versions[0].date, '2026-07-09');
  assert.equal(versions[0].summary.sections, data.sections.length);
  assert.equal(versions[0].summary.scheduleEvents, getSectionByKind(second, 'schedule').events.length);

  const backups = [
    { id: 'older', createdAt: 1000, data },
    { id: 'newer', createdAt: 2000, data: second }
  ];
  const removed = deleteBackupVersion(backups, 'older');
  assert.equal(removed.id, 'older');
  assert.deepEqual(backups.map((item) => item.id), ['newer']);
});

test('service worker asset caches the shell and supports navigation fallback', () => {
  const swPath = path.join(process.cwd(), 'public', 'sw.js');
  assert.equal(existsSync(swPath), true);

  const source = readFileSync(swPath, 'utf8');
  assert.match(source, /research-diary-cache-v4-workbench/);
  assert.match(source, /manifest\.webmanifest/);
  assert.match(source, /\/icons\/v2\/icon-192\.png/);
  assert.match(source, /event\.request\.mode === ['"]navigate['"]/);
  assert.match(source, /url\.pathname\.startsWith\(['"]\/src\/['"]\)/);
  assert.match(source, /respondNetworkFirst\(event, ['"]\/index\.html['"]\)/);
  assert.match(source, /event\.waitUntil\(/);
  assert.match(source, /networkResponse\.catch/);
  assert.match(source, /caches\.match\(fallbackRequest\)/);
  assert.match(source, /caches\.open/);
});

test('application entry isolates development, keeps legacy data read-only, and App persistence remains testable', () => {
  const bootstrapSource = readFileSync(path.join(process.cwd(), 'src', 'bootstrap.ts'), 'utf8');
  const mainSource = readFileSync(path.join(process.cwd(), 'src', 'main.tsx'), 'utf8');
  const workbenchEntrySource = readFileSync(path.join(process.cwd(), 'src', 'app-v2', 'ResearchWorkbenchApp.tsx'), 'utf8');
  const devServerSource = readFileSync(path.join(process.cwd(), 'server', 'dev.mjs'), 'utf8');
  const viteSource = readFileSync(path.join(process.cwd(), 'vite.config.ts'), 'utf8');
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const cssSource = readFileSync(path.join(process.cwd(), 'src', 'styles.css'), 'utf8');

  assert.match(bootstrapSource, /serviceWorker\.register\(['"]\/sw\.js['"]\)/);
  assert.match(bootstrapSource, /import\.meta\.env\.DEV/);
  assert.match(bootstrapSource, /getRegistrations\(\)/);
  assert.match(bootstrapSource, /registration\.unregister\(\)/);
  assert.match(bootstrapSource, /cacheName\.startsWith\(APP_CACHE_PREFIX\)/);
  assert.match(bootstrapSource, /await import\(['"]\.\/main['"]\)/);
  assert.doesNotMatch(bootstrapSource, /from ['"]react['"]/);
  assert.match(mainSource, /import ResearchWorkbenchApp from ['"]\.\/app-v2\/ResearchWorkbenchApp['"]/);
  assert.match(workbenchEntrySource, /LegacyReadOnlySnapshot/);
  assert.doesNotMatch(workbenchEntrySource, /import\(['"]\.\.\/App['"]\)/);
  assert.match(workbenchEntrySource, /location\.pathname\.startsWith\(['"]\/legacy['"]\)/);
  assert.match(mainSource, /createRoot/);
  assert.match(devServerSource, /readHealthyApi/);
  assert.match(devServerSource, /assertMatchingDataRoot/);
  assert.match(devServerSource, /expectedDataRootFingerprint/);
  assert.match(devServerSource, /hasHealthyFrontend/);
  assert.match(devServerSource, /['"]--force['"]/);
  assert.match(devServerSource, /['"]--strictPort['"]/);
  assert.match(viteSource, /dedupe:\s*\[['"]react['"], ['"]react-dom['"]\]/);
  assert.match(viteSource, /entries:\s*\[['"]src\/main\.tsx['"]\]/);
  assert.match(appSource, /buildPersistenceEffects/);
  assert.match(appSource, /setLocalStorageSafely/);
  assert.match(appSource, /localStorageOverflow/);
  assert.match(appSource, /getIndexedSnapshot/);
  assert.match(appSource, /storageHydrated/);
  assert.match(appSource, /MobileEditorFab/);
  assert.match(appSource, /mobile-editor-fab/);
  assert.match(appSource, /导入文本/);
  assert.match(appSource, /剪贴板导入/);
  assert.match(appSource, /本地快照/);
  assert.match(appSource, /历史版本/);
  assert.match(appSource, /HistoryVersionsPanel/);
  assert.match(appSource, /恢复版本/);
  assert.doesNotMatch(appSource, /删除历史版本/);
  assert.match(appSource, /collectBackupVersions/);
  assert.match(appSource, /AutoBackupPanel/);
  assert.match(appSource, /ScheduleTaskEditor/);
  assert.match(appSource, /编辑日程任务/);
  assert.match(appSource, /保存任务/);
  assert.match(appSource, /saveScheduleEvent/);
  assert.match(appSource, /WeeklyReportPanel/);
  assert.match(appSource, /实验室工具/);
  assert.match(appSource, /LabToolsPanel/);
  assert.match(appSource, /AutoBackupPanel/);
  assert.match(appSource, /新手指导/);
  assert.match(appSource, /OnboardingGuidePanel/);
  assert.match(appSource, /createManualBackupVersion/);
  assert.match(appSource, /ImagePreviewDialog/);
  assert.match(appSource, /草稿文字便签/);
  assert.match(appSource, /addDraftStickyNote/);
  assert.match(appSource, /updateDraftStickyNote/);
  assert.match(appSource, /deleteDraftStickyNote/);
  assert.match(appSource, /便签写入正文/);
  assert.match(appSource, /正文贴回草稿/);
  assert.match(appSource, /DiaryDateDetailPanel/);
  assert.match(appSource, /日期详情/);
  assert.match(appSource, /上一天/);
  assert.match(appSource, /下一天/);
  assert.match(appSource, /collectDiaryDateEntries/);
  assert.match(appSource, /createDiaryEntry/);
  assert.match(appSource, /updateDiaryEntry/);
  assert.match(appSource, /ThemeDisplayPanel/);
  assert.match(appSource, /主题与显示/);
  assert.match(appSource, /恢复默认显示/);
  assert.match(appSource, /AddSubsectionPanel/);
  assert.match(appSource, /新增小标题/);
  assert.match(appSource, /保存并创建/);
  assert.doesNotMatch(appSource, /window\.prompt\(['"]添加新计划/);
  assert.match(appSource, /复制研究 JSON/);
  assert.match(appSource, /复制研究文本/);
  assert.match(appSource, /导出本地快照文件/);
  assert.match(appSource, /navigator\.clipboard\.writeText/);
  assert.match(appSource, /buildLocalSnapshotExport/);
  assert.match(appSource, /draggable/);
  assert.match(appSource, /onDragStart/);
  assert.match(appSource, /onDrop/);
  assert.match(appSource, /选择云盘目录/);
  assert.match(appSource, /写入最新快照/);
  assert.match(appSource, /从云盘恢复/);
  assert.doesNotMatch(appSource, /登录账号/);
  assert.doesNotMatch(appSource, /注册账号/);
  assert.match(appSource, /addEventListener\(['"]keydown['"]/);
  assert.match(appSource, /快捷键帮助/);
  assert.match(appSource, /Ctrl \/ Cmd \+ K/);
  assert.match(appSource, /getKeyboardShortcuts/);
  assert.match(appSource, /window\.getSelection/);
  assert.match(appSource, /selectionchange/);
  assert.match(appSource, /document\.execCommand\('bold'\)/);
  assert.match(appSource, /document\.execCommand\('removeFormat'\)/);
  assert.match(appSource, /document\.execCommand\('insertHTML'/);
  assert.match(appSource, /#059669/);
  assert.match(appSource, /type="color"/);
  assert.match(cssSource, /\.selection-toolbar\.show/);
  assert.match(appSource, /添加分类/);
  assert.match(appSource, /paper\.expanded/);
  assert.match(appSource, /收藏到核心/);
  assert.match(appSource, /收藏到重点/);
  assert.match(appSource, /删除文献/);
  assert.match(appSource, /全局论文库/);
  assert.match(appSource, /PaperLibraryPanel/);
  assert.match(appSource, /添加 DOI/);
  assert.match(appSource, /删除论文/);
  assert.match(appSource, /addPaperToLibrary/);
  assert.match(appSource, /保存到失败库/);
  assert.match(appSource, /参考文献/);
  assert.match(appSource, /bindExperimentReference/);
  assert.match(appSource, /saveExperimentToFailureLibrary/);
  assert.match(appSource, /FailureLibraryPanel/);
  assert.match(appSource, /导入新的失败实验/);
  assert.match(appSource, /仅导入到失败库/);
  assert.match(appSource, /删除失败实验/);
  assert.match(appSource, /moveFailureRecordToRecycleBin/);
  assert.match(appSource, /今日收工/);
  assert.match(appSource, /复制收工摘要/);
  assert.match(appSource, /buildTodayWrapUpSummary/);
  assert.match(appSource, /全局搜索与筛选/);
  assert.match(appSource, /SEARCH_TYPE_OPTIONS/);
  assert.match(appSource, /collectGlobalSearchRecords/);
  assert.match(appSource, /filterGlobalSearchRecords/);
  assert.match(appSource, /type: 'commandPalette'/);
  assert.match(appSource, /快速命令面板（Ctrl\/Cmd \+ K）/);
  assert.match(appSource, /ArrowDown/);
  assert.match(appSource, /filterCommandPaletteItems/);
  assert.match(appSource, /FailureRecordEditor/);
  assert.match(appSource, /updateFailureRecordField/);
  assert.match(appSource, /失败原因与排查思路/);
  assert.match(appSource, /恢复最近删除/);
  assert.match(appSource, /restoreLatestRecycleBinItem/);
  assert.match(appSource, /undoAppHistory/);
  assert.match(appSource, /redoAppHistory/);
  assert.match(appSource, /redo-last-step/);
  assert.match(appSource, /event\.shiftKey && key === 'z'/);
  assert.match(appSource, /handleSubsectionShortcut/);
  assert.match(appSource, /command && key === 'd'/);
  assert.match(appSource, /剪贴板为空，请先复制卡片/);
  assert.match(appSource, /已创建卡片副本/);
  assert.match(appSource, /event\.key === 'Delete' \|\| event\.key === 'Backspace'/);
  assert.match(appSource, /event\.shiftKey && key === 'f'/);
  assert.match(appSource, /setModal\(\{ type: 'search' \}\)/);
  assert.match(appSource, /setModal\(\{ type: 'shortcuts' \}\)/);
  assert.match(appSource, /toggleAppFullscreen/);
  assert.match(appSource, /SubsectionTitleInput/);
  assert.match(appSource, /更换卡片样式/);
  assert.match(appSource, /convertSubsectionType/);
  assert.doesNotMatch(appSource, /<strong\s+contentEditable/);
  assert.match(appSource, /APP_HISTORY_STORAGE_KEY/);
  assert.match(appSource, /hydrateAppHistoryState/);
  assert.match(appSource, /prepareAppHistoryPersistence/);
  assert.match(appSource, /collectAppHistoryVersions/);
  assert.match(appSource, /getAppHistoryVersion/);
  assert.match(appSource, /heading: '恢复历史版本'/);
  assert.doesNotMatch(appSource, /<HistoryVersionsPanel\s+backups=/);
  assert.match(appSource, /buildFormulaHtml/);
  assert.match(appSource, /academicResearchMobileQuickbarCollapsed/);
  assert.match(appSource, /academicResearchMobileQuickbarPosition/);
  assert.match(appSource, /onPointerDown/);
  assert.match(appSource, /onPointerMove/);
  assert.match(appSource, /is-dragging/);
  assert.match(cssSource, /\.dragging/);
  assert.match(cssSource, /\.report-mode input/);
  assert.match(cssSource, /\.report-mode textarea/);
  assert.match(cssSource, /\.report-mode select/);
  assert.match(cssSource, /pointer-events:\s*none/);
  assert.match(cssSource, /\.mobile-quickbar-capsule/);
  assert.match(cssSource, /\.mobile-quickbar\.is-dragging/);
  assert.match(cssSource, /\.math-formula/);
  assert.match(cssSource, /\.block-formula/);
  assert.match(cssSource, /\.mobile-editor-fab/);
  assert.doesNotMatch(appSource, /localStorage\.setItem\(STORAGE_KEY,\s*JSON\.stringify\(data\)\)/);
});

test('research writing uses Tiptap with KaTeX, formula editing, focus mode, and resizable images', () => {
  const editorSource = readFileSync(path.join(process.cwd(), 'src', 'components', 'ResearchRichEditor.tsx'), 'utf8');
  const mathBridgeSource = readFileSync(path.join(process.cwd(), 'src', 'components', 'extensions', 'MarkdownMathBridge.js'), 'utf8');
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const modelSource = readFileSync(path.join(process.cwd(), 'src', 'lib', 'keyDiaryModel.js'), 'utf8');
  const cssSource = readFileSync(path.join(process.cwd(), 'src', 'styles.css'), 'utf8');
  const packageJson = JSON.parse(readFileSync(path.join(process.cwd(), 'package.json'), 'utf8'));

  assert.ok(packageJson.dependencies['@tiptap/react']);
  assert.ok(packageJson.dependencies['@tiptap/starter-kit']);
  assert.ok(packageJson.dependencies['@tiptap/extension-mathematics']);
  assert.ok(packageJson.dependencies.katex);
  assert.equal(packageJson.dependencies['@bytemd/react'], undefined);
  assert.equal(packageJson.dependencies.turndown, undefined);
  assert.match(editorSource, /from '@tiptap\/react'/);
  assert.match(editorSource, /from '@tiptap\/react\/menus'/);
  assert.doesNotMatch(editorSource, /from '@tiptap\/extension-bubble-menu'/);
  assert.match(editorSource, /useEditor/);
  assert.match(editorSource, /InlineMath/);
  assert.match(editorSource, /BlockMath/);
  assert.match(editorSource, /Image\.configure\(\{/);
  assert.match(editorSource, /calculateInsertedImageSize/);
  assert.match(editorSource, /naturalSize/);
  assert.match(editorSource, /canvasWidth/);
  assert.match(editorSource, /image-annotation-marker/);
  assert.match(editorSource, /resize:\s*\{/);
  assert.match(editorSource, /alwaysPreserveAspectRatio:\s*true/);
  assert.match(editorSource, /katex\.renderToString/);
  assert.match(editorSource, /renderEditorDocument/);
  assert.match(editorSource, /行内公式/);
  assert.match(editorSource, /块级公式/);
  assert.match(editorSource, /buildAnnotatedImageDataUrl/);
  assert.match(editorSource, /专注写作/);
  assert.match(editorSource, /aria-label=\{label\}/);
  assert.match(editorSource, /已自动保存/);
  assert.match(editorSource, /setImage/);
  assert.match(editorSource, /handleReplaceImage/);
  assert.match(editorSource, /replaceImageRef/);
  assert.match(editorSource, /imageUrlDialog/);
  assert.match(editorSource, /通过链接插图/);
  assert.match(editorSource, /insertImageFromUrl/);
  assert.match(editorSource, /function updateImageNodeAtPosition/);
  assert.match(editorSource, /setNodeMarkup/);
  assert.match(editorSource, /setPreviewImage/);
  assert.match(editorSource, /editor\.view\.nodeDOM/);
  assert.match(editorSource, /imageElement\.style\.width/);
  assert.match(editorSource, /琥珀文字/);
  assert.match(editorSource, /海蓝文字/);
  assert.match(editorSource, /青绿文字/);
  assert.match(editorSource, /柔黄高亮/);
  assert.match(editorSource, /浅蓝高亮/);
  assert.match(editorSource, /浅绿高亮/);
  assert.match(editorSource, /insertInlineMath/);
  assert.match(editorSource, /insertBlockMath/);
  assert.match(editorSource, /updateInlineMath/);
  assert.match(editorSource, /updateBlockMath/);
  assert.match(editorSource, /editor-modal-open/);
  assert.match(mathBridgeSource, /appendTransaction/);
  assert.match(mathBridgeSource, /parseBlockMarkdownMath/);
  assert.match(mathBridgeSource, /findInlineMarkdownMath/);
  assert.match(appSource, /ResearchRichEditor/);
  assert.match(appSource, /className="btn-ghost" onClick=\{\(\) => onOpenSection\(schedule\.id\)\}>打开日程/);
  assert.match(appSource, /academicResearchQuickCaptureFabPosition/);
  assert.match(appSource, /const contentStart = sidebarWidth \+ tocWidth \+ 16/);
  assert.match(appSource, /SUBSECTION_CLIPBOARD_KEY/);
  assert.match(modelSource, /academicResearchSubsectionClipboard/);
  assert.match(modelSource, /academicResearchExperimentFieldHistory/);
  assert.match(appSource, /buildSubsectionClipboard/);
  assert.match(appSource, /pasteSubsectionClipboard/);
  assert.match(appSource, /粘贴：/);
  assert.match(appSource, /experiment-condition-history-/);
  assert.match(appSource, /function DeferredValueInput/);
  assert.match(appSource, /ariaLabel="实验标题"/);
  assert.match(appSource, /一键新建（沿用上次条件）/);
  assert.match(appSource, /新建空白实验/);
  assert.match(modelSource, /关键条件（溶剂\/温度\/当量）/);
  assert.match(modelSource, /选择性 \(dr\/ee\/产物比\)/);
  assert.match(appSource, /modeMeta\.fields\.conditions/);
  assert.match(appSource, /modeMeta\.fields\.selectivity/);
  assert.match(appSource, /实验类型/);
  assert.match(appSource, /EXPERIMENT_MODE_META/);
  assert.match(appSource, /setExperimentMode/);
  assert.match(appSource, /modeMeta\.troubleshootingTitle/);
  assert.match(appSource, /modeMeta\.conclusionTitle/);
  assert.match(appSource, /exp\.code \|\| '待编号'/);
  assert.match(appSource, /ensureExperimentIdentityUnique/);
  assert.match(modelSource, /assignMissingExperimentCodes\(next\)/);
  assert.match(modelSource, /padStart\(3, '0'\)/);
  assert.match(modelSource, /api\.crossref\.org\/works/);
  assert.match(modelSource, /findDuplicatePaperDoiLocation/);
  assert.match(modelSource, /parseCrossrefMetadata/);
  assert.match(modelSource, /api\.openalex\.org/);
  assert.match(modelSource, /api\.semanticscholar\.org/);
  assert.match(modelSource, /europepmc\/webservices\/rest\/search/);
  assert.match(modelSource, /pickBestAbstractCandidate/);
  assert.match(appSource, /buildAbstractSourceRequests/);
  assert.match(appSource, /parseAbstractSourceResponse/);
  assert.match(modelSource, /translate\.googleapis\.com/);
  assert.match(modelSource, /mymemory\.translated\.net/);
  assert.match(modelSource, /splitTextForTranslation/);
  assert.match(appSource, /translateTextToChinese/);
  assert.match(appSource, /translateChunkToChinese/);
  assert.match(appSource, /new AbortController\(\)/);
  assert.match(appSource, /controller\.abort\(\)/);
  assert.match(appSource, /抓取入库/);
  assert.match(appSource, /DOI 抓取/);
  assert.match(appSource, /DOI 刷新/);
  assert.match(appSource, /function DoiInput/);
  assert.match(appSource, /paper-abstract-grid/);
  assert.match(modelSource, /collectLiteratureTargets/);
  assert.match(modelSource, /sendLibraryPaperToTarget/);
  assert.match(appSource, /加入方向文献/);
  assert.match(appSource, /duplicateHighlightId/);
  assert.match(appSource, /已定位已有文献/);
  assert.match(appSource, /暂无可投递文献分类/);
  assert.match(appSource, /targetSelections/);
  assert.match(appSource, /moveLiteraturePaperToRecycleBin/);
  assert.match(appSource, /movePaperLibraryItemToRecycleBin/);
  assert.match(appSource, /删除方向文献/);
  assert.match(appSource, /删除全局论文/);
  assert.doesNotMatch(appSource, /deletePaperFromLibrary/);
  assert.match(appSource, /aria-label="快速记录；可拖动调整位置"/);
  assert.match(appSource, /setPointerCapture/);
  assert.match(appSource, /window\.addEventListener\('pointermove'/);
  assert.match(appSource, /onLostPointerCapture=\{finishPointerDrag\}/);
  assert.match(appSource, /onLostPointerCapture=\{finishQuickbarDrag\}/);
  assert.match(appSource, /className="direction-title-input"/);
  assert.match(appSource, /aria-label="研究方向名称"/);
  assert.match(appSource, /cancelCommitRef\.current = true/);
  assert.match(appSource, /const nextTitle = String\(draftTitle \|\| ''\)\.trim\(\)/);
  assert.match(appSource, /renameSectionTitle\(next, sectionId, nextTitle\)/);
  assert.doesNotMatch(appSource, /<h2\s+contentEditable/);
  assert.match(appSource, /const nextHtml = event\.currentTarget\.innerHTML/);
  assert.doesNotMatch(appSource, /title = event\.currentTarget\.textContent/);
  assert.doesNotMatch(appSource, /tableRows\[rowIndex\]\[col\] = event\.currentTarget\.innerHTML/);
  assert.doesNotMatch(appSource, /updateNode\([^\n]+event\.currentTarget\.innerHTML/);
  assert.match(cssSource, /editor-focus-overlay/);
  assert.match(cssSource, /\.editor-tool-actions \{ order: -1;/);
  assert.match(cssSource, /\.editor-focus-main > \.rich-editor-shell/);
  assert.match(cssSource, /overscroll-behavior:\s*contain/);
  assert.match(cssSource, /formula-workspace/);
  assert.match(cssSource, /ProseMirror/);
  assert.match(cssSource, /tiptap-mathematics-render/);
  assert.match(cssSource, /block-math/);
  assert.match(cssSource, /formula-workspace-backdrop/);
  assert.match(cssSource, /body\.editor-modal-open\s*\{\s*overflow:\s*hidden/);
  assert.match(cssSource, /editor-bubble-swatch/);
  assert.match(editorSource, /handleImageDrop/);
  assert.match(editorSource, /释放以替换所选图片/);
  assert.match(editorSource, /editor-image-dropzone/);
  assert.match(cssSource, /editor-image-drop-overlay/);
  assert.match(editorSource, /downloadImageSource/);
  assert.match(editorSource, /保存图片/);
  assert.match(editorSource, /缩小预览图片/);
  assert.match(editorSource, /放大标注图片/);
  assert.match(editorSource, /URL\.createObjectURL/);
  assert.match(cssSource, /image-annotation-canvas/);
});

test('file import supports picker and drag-drop without dismissing overwrite confirmation', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const cssSource = readFileSync(path.join(process.cwd(), 'src', 'styles.css'), 'utf8');

  assert.match(appSource, /拖放 JSON 备份到这里/);
  assert.match(appSource, /请拖入 JSON 备份文件/);
  assert.match(appSource, /onImport\(event\.target\.files\?\.\[0\]\); event\.target\.value = ''/);
  assert.doesNotMatch(appSource, /onImport\(event\.target\.files\?\.\[0\]\); onClose\(\)/);
  assert.match(cssSource, /json-import-dropzone/);
});

test('dashboard follows the current target workbench hierarchy', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const cssSource = readFileSync(path.join(process.cwd(), 'src', 'styles.css'), 'utf8');
  const htmlSource = readFileSync(path.join(process.cwd(), 'index.html'), 'utf8');

  assert.match(appSource, /Academic Research Workbench/);
  assert.match(appSource, /dashboard-stage-grid/);
  assert.match(appSource, /dashboard-wrapup-summary-grid/);
  assert.match(appSource, /dashboard-journal-grid/);
  assert.match(appSource, /dashboard-sync-highlight/);
  assert.match(appSource, /dashboard-direction-grid/);
  assert.match(cssSource, /dashboard-main-stack/);
  assert.match(cssSource, /dashboard-side-stack/);
  const workbenchCss = readFileSync(path.join(process.cwd(), 'src', 'workbench', 'workbench.css'), 'utf8');
  assert.doesNotMatch(htmlSource, /fonts\.googleapis\.com/);
  assert.match(workbenchCss, /font-family:/);
  assert.match(workbenchCss, /Noto Serif SC/);
});

test('schedule follows the target hero, summary, and mobile ordering structure', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const cssSource = readFileSync(path.join(process.cwd(), 'src', 'styles.css'), 'utf8');

  assert.match(appSource, /schedule-hero-main/);
  assert.match(appSource, /schedule-hero-meta/);
  assert.match(appSource, /schedule-stat-grid--four/);
  assert.match(appSource, /schedule-left-stack/);
  assert.match(appSource, /schedule-day-summary/);
  assert.match(cssSource, /\.schedule-left-stack \{ order: 2; \}/);
  assert.match(cssSource, /\.schedule-day-panel \{ order: 1; \}/);
  assert.match(cssSource, /\.schedule-upcoming-panel \{ order: 3; \}/);
  assert.match(cssSource, /\.schedule-notes-panel \{ order: 4; \}/);
});

test('experiment and literature diaries preserve period views and mobile reading order', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const cssSource = readFileSync(path.join(process.cwd(), 'src', 'styles.css'), 'utf8');

  assert.match(appSource, /diary-stage2-actions/);
  assert.match(appSource, /\['month', 'week', 'day'\]/);
  assert.match(appSource, /diary-desktop-main-stack/);
  assert.match(appSource, /diary-flow-panel/);
  assert.match(appSource, /diary-neighbor-grid/);
  assert.match(appSource, /type: 'diaryMonthOverview'/);
  assert.match(appSource, /function DiaryMonthOverviewPanel/);
  assert.match(appSource, /Experiment Archive/);
  assert.doesNotMatch(appSource, /type: 'diaryDateDetail', kind, date: selectedDate \}\)>本月总览/);
  assert.match(appSource, /date\.setDate\(1\);\s*date\.setMonth/);
  assert.match(cssSource, /\.diary-day-panel \{ order: 1; \}/);
  assert.match(cssSource, /\.diary-desktop-side-stack \.diary-side-panel \{ order: 2;/);
  assert.match(cssSource, /\.diary-flow-panel \{ order: 3; \}/);
  assert.match(cssSource, /\.diary-month-day \{ display: grid;/);
});

test('PWA manifest and service worker provide an installable offline shell', () => {
  const manifest = JSON.parse(readFileSync(path.join(process.cwd(), 'public', 'manifest.webmanifest'), 'utf8'));
  const serviceWorker = readFileSync(path.join(process.cwd(), 'public', 'sw.js'), 'utf8');
  const bootstrap = readFileSync(path.join(process.cwd(), 'src', 'bootstrap.ts'), 'utf8');

  assert.equal(manifest.display, 'standalone');
  assert.equal(manifest.orientation, 'any');
  assert.deepEqual(manifest.icons.map((icon) => icon.sizes), ['192x192', '512x512', '192x192', '512x512']);
  assert.deepEqual(manifest.icons.map((icon) => icon.purpose), ['any', 'any', 'maskable', 'maskable']);
  assert.match(serviceWorker, /event\.request\.mode === 'navigate'/);
  assert.match(serviceWorker, /respondNetworkFirst\(event, '\/index\.html'\)/);
  assert.match(serviceWorker, /caches\.match\(fallbackRequest\)/);
  assert.match(serviceWorker, /icon-512\.png/);
  assert.match(serviceWorker, /url\.pathname\.startsWith\('\/api\/'\)/);
  assert.match(serviceWorker, /event\.respondWith\(fetch\(event\.request\)\)/);
  assert.match(bootstrap, /navigator\.serviceWorker\.register\('\/sw\.js'\)/);
  assert.match(bootstrap, /import\.meta\.env\.PROD/);
});

test('office export uses a real PPTX generator and isolates PDF printing from the editor', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const pptxSource = readFileSync(path.join(process.cwd(), 'src', 'lib', 'pptxExport.js'), 'utf8');
  const packageJson = JSON.parse(readFileSync(path.join(process.cwd(), 'package.json'), 'utf8'));

  assert.ok(packageJson.dependencies.pptxgenjs);
  assert.match(appSource, /import\('\.\/lib\/pptxExport\.js'\)/);
  assert.match(appSource, /research-\$\{todayIso\(\)\}\.pptx/);
  assert.match(appSource, /window\.open\('', '_blank'\)/);
  assert.match(appSource, /printWindow\.document\.write\(exportReportHtml/);
  assert.doesNotMatch(appSource, /printWindow\.setTimeout/);
  assert.match(appSource, /已打开打印预览/);
  assert.doesNotMatch(appSource, /document\.body\.classList\.add\('report-mode'\)/);
  assert.match(pptxSource, /new PptxGenJS\(\)/);
  assert.match(pptxSource, /LAYOUT_WIDE/);
});

test('draft canvases use a dedicated chunked IndexedDB lifecycle', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const modelSource = readFileSync(path.join(process.cwd(), 'src', 'lib', 'keyDiaryModel.js'), 'utf8');

  assert.match(modelSource, /academicResearchDraftCanvasDB/);
  assert.match(modelSource, /DRAFT_CANVAS_CHUNK_SIZE\s*=\s*80/);
  assert.match(modelSource, /buildDraftCanvasRecords/);
  assert.match(modelSource, /hydrateDraftCanvasRecords/);
  assert.match(appSource, /putDraftCanvasRecords/);
  assert.match(appSource, /getDraftCanvasRecords/);
  assert.match(appSource, /draftStorageHydrated/);
  assert.match(appSource, /draft-canvas-open/);
  assert.match(appSource, /已退出全屏草稿/);
});

test('sync center uses a persisted cloud-drive directory without app accounts', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');

  assert.match(appSource, /showDirectoryPicker/);
  assert.match(appSource, /saveCloudDirectoryHandle/);
  assert.match(appSource, /getFileHandle\(CLOUD_DRIVE_FILE_NAME/);
  assert.match(appSource, /createWritable/);
  assert.match(appSource, /extractCloudDriveSnapshot/);
  assert.doesNotMatch(appSource, /runBackgroundSync/);
  assert.doesNotMatch(appSource, /type: 'account'/);
  assert.match(appSource, /发现较新的云盘快照/);
  assert.match(appSource, /仍然覆盖云盘/);
  assert.match(appSource, /classifyCloudDriveSnapshotConflict/);
});

test('touch long-press reorder handles cover directions and subsection cards', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const cssSource = readFileSync(path.join(process.cwd(), 'src', 'styles.css'), 'utf8');

  assert.match(appSource, /function TouchReorderHandle/);
  assert.match(appSource, /window\.setTimeout\(\(\) => \{/);
  assert.match(appSource, /}, 450\)/);
  assert.match(appSource, /data-touch-direction/);
  assert.match(appSource, /data-touch-subsection/);
  assert.match(appSource, /moveSectionToIndex\(next, sectionId, targetIndex\)/);
  assert.match(appSource, /moveSubsectionToIndex\(next, section\.id, subsectionId, targetIndex\)/);
  assert.match(appSource, /window\.scrollBy\(\{ top: -28, behavior: 'auto' \}\)/);
  assert.match(appSource, /window\.scrollBy\(\{ top: 28, behavior: 'auto' \}\)/);
  assert.match(cssSource, /\.touch-reorder-handle \{ display: none !important;/);
  assert.match(cssSource, /\.touch-reorder-handle \{ display: inline-grid !important; \}/);
  assert.match(cssSource, /touch-action: none/);
});

test('overall progress mirrors the target experiment and schedule timeline', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const cssSource = readFileSync(path.join(process.cwd(), 'src', 'styles.css'), 'utf8');

  assert.match(appSource, /时间线总项/);
  assert.match(appSource, /实验节点/);
  assert.match(appSource, /日程节点/);
  assert.match(appSource, /成功\/失败/);
  assert.match(appSource, /overall-progress-line/);
  assert.match(appSource, /定位实验/);
  assert.match(appSource, /查看日历/);
  assert.match(cssSource, /\.overall-progress-line::before/);
  assert.match(cssSource, /\.overall-progress-item\.is-experiment/);
  assert.match(cssSource, /\.progress-stat-grid \{ grid-template-columns: repeat\(2, minmax\(0, 1fr\)\); \}/);
});

test('subsection cards use the target compact more-actions menu', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const cssSource = readFileSync(path.join(process.cwd(), 'src', 'styles.css'), 'utf8');

  assert.match(appSource, /className="sub-actions-toggle"/);
  assert.match(appSource, /aria-haspopup="menu"/);
  assert.match(appSource, /role="menuitem"/);
  assert.match(appSource, />复制小节<\/button>/);
  assert.match(appSource, />创建副本<\/button>/);
  assert.match(appSource, />更改样式<\/button>/);
  assert.match(appSource, /document\.addEventListener\('pointerdown', closeOnOutside\)/);
  assert.match(appSource, /event\.key === 'Escape'/);
  assert.match(cssSource, /\.sub-actions-menu \{ position: absolute;/);
});

test('browser persistence effects write local, indexeddb, backup, and crash operations', () => {
  const data = createDefaultData();
  const small = buildPersistenceEffects(data, {
    safeLimitBytes: 100_000,
    today: '2026-07-09',
    sessionId: 'session-1',
    now: 5000
  });

  assert.equal(small.localStorageSets.find((item) => item.key === DATA_STORAGE_MODE_KEY).value, 'localStorage');
  assert.equal(JSON.parse(small.localStorageSets.find((item) => item.key === STORAGE_KEY).value).sections.length, data.sections.length);
  assert.equal(small.indexedDbPut, null);
  assert.equal(small.localStorageSets.find((item) => item.key === SESSION_FLAG_KEY).value, 'session-1');
  assert.ok(small.localStorageSets.some((item) => item.key === CRASH_POINT_KEY));
  assert.ok(small.localStorageSets.some((item) => item.key === AUTO_BACKUPS_KEY));

  const large = buildPersistenceEffects({ ...data, huge: 'x'.repeat(128) }, {
    safeLimitBytes: 64,
    today: '2026-07-09',
    existingBackupDate: '2026-07-09',
    existingBackups: [{ id: 'existing' }],
    sessionId: 'session-2',
    now: 6000
  });

  assert.equal(large.localStorageSets.find((item) => item.key === DATA_STORAGE_MODE_KEY).value, 'indexedDB');
  assert.equal(large.indexedDbPut.dbName, APP_DATA_DB_NAME);
  assert.equal(large.indexedDbPut.id, 'current');
  assert.deepEqual(large.localStorageRemoves, [STORAGE_KEY]);
  assert.equal(large.localStorageSets.find((item) => item.key === DATA_INDEXEDDB_UPDATED_AT_KEY).value, '6000');
  assert.equal(large.localStorageSets.some((item) => item.key === AUTO_BACKUPS_KEY), false);
});

test('app distinguishes clean shutdown recovery and supports quick-capture keyboard saving', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');
  const cssSource = readFileSync(path.join(process.cwd(), 'src', 'styles.css'), 'utf8');

  assert.match(appSource, /window\.addEventListener\('pagehide', markSessionClosed\)/);
  assert.match(appSource, /type: 'crashRecovery'/);
  assert.match(appSource, /恢复未完成内容/);
  assert.match(appSource, /QUICK_CAPTURE_LAST_TYPE_KEY/);
  assert.match(appSource, /setCapture\(\(previous\) => \(\{ \.\.\.previous, date: event\.target\.value \}\)\)/);
  assert.match(appSource, /event\.key === 'Enter'/);
  assert.match(appSource, /type="button" key=\{item\.type\}/);
  assert.match(appSource, /quick-capture-overlay/);
  assert.match(appSource, /quick-capture-head-icon/);
  assert.match(appSource, /quick-capture-type-option/);
  assert.match(appSource, /quick-capture-hint/);
  assert.match(cssSource, /quick-capture-modal/);
  assert.match(cssSource, /quick-capture-footer/);
});

test('all import surfaces stage an in-app overwrite summary before replacing data', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');

  assert.match(appSource, /type: 'confirmImport', prepared, message/);
  assert.match(appSource, /确认覆盖本地数据/);
  assert.match(appSource, /modal\.prepared\.summary\.scheduleEvents/);
  assert.match(appSource, /commitPreparedImport/);
  assert.match(appSource, /已从 \$\{directoryHandle\.name\} 读取云盘快照/);
  assert.match(appSource, /document\.body\.appendChild\(link\)/);
  assert.match(appSource, /window\.setTimeout\(\(\) => \{/);
  assert.doesNotMatch(appSource, /window\.confirm\(prepared\.confirmMessage\)/);
});

test('destructive actions use in-app risk-aware confirmation instead of native confirm', () => {
  const appSource = readFileSync(path.join(process.cwd(), 'src', 'App.tsx'), 'utf8');

  assert.match(appSource, /type: 'confirmAction'/);
  assert.match(appSource, /可恢复操作/);
  assert.match(appSource, /不可恢复操作/);
  assert.match(appSource, /移入回收站/);
  assert.match(appSource, /永久删除/);
  assert.match(appSource, /heading: '删除日记记录'/);
  assert.match(appSource, /新增当天记录/);
  assert.match(appSource, /function DiaryEntryTextInput/);
  assert.match(appSource, /ariaLabel="日记标题"/);
  assert.doesNotMatch(appSource, /window\.confirm/);
});
