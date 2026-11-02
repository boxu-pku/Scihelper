import { marked } from 'marked';
import { editorMathHtmlToDelimitedText, renderMathHtmlForExport } from './editorMathModel.js';

export const DATA_VERSION = '15.0-direction-binding';
export const STORAGE_KEY = 'academicResearchData';
export const DATA_STORAGE_MODE_KEY = 'academicResearchDataStorageMode';
export const DATA_INDEXEDDB_UPDATED_AT_KEY = 'academicResearchDataIndexedDbUpdatedAt';
export const AUTO_BACKUPS_KEY = 'academicResearchAutoBackups';
export const AUTO_BACKUP_DATE_KEY = 'academicResearchAutoBackupDate';
export const CRASH_POINT_KEY = 'academicResearchCrashPoint';
export const SESSION_FLAG_KEY = 'academicResearchSessionFlag';
export const QUICK_CAPTURE_LAST_TYPE_KEY = 'academicResearchQuickCaptureLastType';
export const SUBSECTION_CLIPBOARD_KEY = 'academicResearchSubsectionClipboard';
export const EXPERIMENT_FIELD_HISTORY_KEY = 'academicResearchExperimentFieldHistory';
export const THEME_KEY = 'academicResearchTheme';
export const REPORT_MODE_KEY = 'academicResearchReportMode';
export const SUPABASE_KEY = 'academicResearchSupabaseConfig';
export const SUPABASE_SYNC_STATE_KEY = 'academicResearchSupabaseSyncState';
export const SUPABASE_CLIENT_ID_KEY = 'academicResearchSupabaseClientId';
export const SUPABASE_AUTH_TOKEN_KEY = 'academicResearchSupabaseAuthToken';
export const SUPABASE_AUTH_USER_KEY = 'academicResearchSupabaseAuthUser';
export const PROFILE_KEY = 'academicResearchUserProfile';
export const DEFAULT_SYNC_SERVER_URL = 'https://api.keyandiary.site';
export const APP_DATA_DB_NAME = 'academicResearchAppDataDB';
export const APP_DATA_STORE_NAME = 'snapshots';
export const APP_DATA_CURRENT_ID = 'current';
export const INDEXEDDB_SAFE_LIMIT_BYTES = 3_200_000;
export const DRAFT_CANVAS_CHUNK_SIZE = 80;
export const DRAFT_CANVAS_DB_NAME = 'academicResearchDraftCanvasDB';
export const DRAFT_CANVAS_STORE_NAME = 'draftChunks';
export const CLOUD_DRIVE_DB_NAME = 'academicResearchCloudDriveDB';
export const CLOUD_DRIVE_STORE_NAME = 'directoryHandles';
export const CLOUD_DRIVE_HANDLE_ID = 'sync-directory';
export const CLOUD_DRIVE_FILE_NAME = 'keyandiary-sync.json';
export const CLOUD_DRIVE_SYNC_BASELINE_KEY = 'academicResearchCloudDriveSyncBaseline';
export const MARKDOWN_DOCUMENT_PREFIX = '<!--keyandiary-markdown-v1-->\n';

export const THEME_OPTIONS = [
  { id: 'light', name: '默认浅色' },
  { id: 'dark', name: '深空灰' },
  { id: 'sepia', name: '羊皮纸' },
  { id: 'rose', name: '玫瑰粉' },
  { id: 'coffee', name: '复古咖啡' },
  { id: 'midnight', name: '午夜黑' },
  { id: 'spongebob', name: '海绵宝宝' },
  { id: 'line-dog', name: '线条小狗' },
  { id: 'hello-kitty', name: 'Hello Kitty' },
  { id: 'mint-latte', name: '抹茶拿铁' },
  { id: 'sky-breeze', name: '晴空微风' }
];

export const SECTION_TYPE_LABELS = {
  text: '文本小节',
  flow: '流程小节',
  table: '表格小节',
  mindmap: '思维导图',
  experiment: '实验小节',
  literature: '文献小节',
  draft: '草稿小节',
  progress: '整体进度'
};

export const QUICK_CAPTURE_TYPES = [
  { type: 'schedule', label: '日程', titleLabel: '安排标题', contentLabel: '安排细节' },
  { type: 'experiment', label: '实验', titleLabel: '实验标题', contentLabel: '实验记录' },
  { type: 'literature', label: '文献', titleLabel: '文献标题', contentLabel: '阅读笔记' },
  { type: 'inspiration', label: '灵感', titleLabel: '灵感标题', contentLabel: '灵感内容' }
];

export const PROGRESS_STATUSES = ['待开始', '进行中', '受阻', '已完成'];
export const UNCLASSIFIED_DIRECTION = '__unclassified__';

export const APP_HISTORY_LIMIT = 18;
export const APP_HISTORY_STORAGE_KEY = 'historyData';

export function createAppHistoryState(data, options = {}) {
  return {
    history: [{ timestamp: Number(options.now || Date.now()), data: clone(data) }],
    redo: []
  };
}

export function pushAppHistorySnapshot(state, data, options = {}) {
  const target = state || createAppHistoryState(data, options);
  target.history = Array.isArray(target.history) ? target.history : [];
  target.redo = [];
  target.history.unshift({ timestamp: Number(options.now || Date.now()), data: clone(data) });
  if (target.history.length > APP_HISTORY_LIMIT) target.history.length = APP_HISTORY_LIMIT;
  return target;
}

export function undoAppHistory(state) {
  if (!state || !Array.isArray(state.history) || state.history.length < 2) return null;
  state.redo = Array.isArray(state.redo) ? state.redo : [];
  const current = state.history.shift();
  state.redo.unshift(current);
  if (state.redo.length > APP_HISTORY_LIMIT) state.redo.length = APP_HISTORY_LIMIT;
  return clone(state.history[0].data);
}

export function redoAppHistory(state) {
  if (!state || !Array.isArray(state.redo) || !state.redo.length) return null;
  state.history = Array.isArray(state.history) ? state.history : [];
  const next = state.redo.shift();
  state.history.unshift(next);
  if (state.history.length > APP_HISTORY_LIMIT) state.history.length = APP_HISTORY_LIMIT;
  return clone(next.data);
}

export function hydrateAppHistoryState(raw, currentData, options = {}) {
  let history = [];
  try {
    const parsed = typeof raw === 'string' ? JSON.parse(raw || '[]') : raw;
    if (Array.isArray(parsed)) history = parsed.filter((item) => item?.data && Array.isArray(item.data.sections)).slice(0, APP_HISTORY_LIMIT).map((item) => ({ timestamp: Number(item.timestamp || Date.now()), data: clone(item.data) }));
  } catch {
    history = [];
  }
  if (!history.length) return createAppHistoryState(currentData, options);
  return { history, redo: [] };
}

export function prepareAppHistoryPersistence(state, currentData) {
  try {
    if (JSON.stringify(currentData || {}).includes('data:image/')) return null;
    const history = (Array.isArray(state?.history) ? state.history : []).slice(0, APP_HISTORY_LIMIT);
    return { key: APP_HISTORY_STORAGE_KEY, value: JSON.stringify(history) };
  } catch {
    return null;
  }
}

export function collectAppHistoryVersions(state) {
  return (Array.isArray(state?.history) ? state.history : []).map((item, index) => ({
    index,
    timestamp: Number(item.timestamp || 0),
    sectionCount: Array.isArray(item.data?.sections) ? item.data.sections.length : 0,
    directionCount: (item.data?.sections || []).filter((section) => section.kind === 'direction').length,
    scheduleEventCount: getSectionByKind(item.data || {}, 'schedule')?.events?.length || 0
  }));
}

export function getAppHistoryVersion(state, index) {
  const item = Array.isArray(state?.history) ? state.history[Number(index)] : null;
  return item?.data && Array.isArray(item.data.sections) ? clone(item.data) : null;
}

export function getKeyboardShortcuts() {
  return [
    { keys: '?', action: '打开快捷键帮助' },
    { keys: 'Ctrl / Cmd + K', action: '打开快速命令面板' },
    { keys: 'Ctrl / Cmd + S', action: '保存当前编辑状态' },
    { keys: 'Ctrl / Cmd + Z', action: '撤销上一步应用操作' },
    { keys: 'Ctrl / Cmd + Shift + Z / Y', action: '恢复撤销内容' },
    { keys: 'Ctrl / Cmd + Shift + F', action: '切换网页全屏' },
    { keys: 'Ctrl / Cmd + F', action: '打开全局搜索' },
    { keys: 'Ctrl / Cmd + /', action: '查看快捷键帮助' },
    { keys: 'Ctrl / Cmd + C / V / D', action: '复制、粘贴或创建当前小节副本' },
    { keys: 'Delete / Backspace', action: '删除当前选中的小节' },
    { keys: 'Ctrl / Cmd + Enter', action: '保存快速记录或当前公式' },
    { keys: 'Esc', action: '关闭弹窗或浮层' }
  ];
}

export function buildCommandPaletteItems(data, options = {}) {
  const currentSection = (data.sections || []).find((item) => item.id === options.currentSectionId);
  const sectionIdByKind = (kind) => getSectionByKind(data, kind)?.id || '';
  const items = [
    { id: 'go-dashboard', title: '打开概览', keywords: '首页 dashboard' },
    { id: 'go-schedule', title: '打开日程规划', keywords: '日程 计划 日历', sectionId: sectionIdByKind('schedule') },
    { id: 'go-experiment-diary', title: '打开实验日记', keywords: '实验 日记 时间线', sectionId: sectionIdByKind('experiment-diary') },
    { id: 'go-literature-diary', title: '打开文献日记', keywords: '文献 日记 阅读 记录', sectionId: sectionIdByKind('literature-diary') },
    { id: 'go-inspiration', title: '打开灵光一现', keywords: '灵感 点子 随想', sectionId: sectionIdByKind('inspiration') },
    { id: 'open-search', title: '打开全局搜索', keywords: '搜索 查找', modalType: 'search' },
    { id: 'open-paper-library', title: '打开文献库', keywords: '文献库 doi 抓取', modalType: 'paperLibrary' },
    { id: 'open-failure', title: '打开失败库', keywords: '失败 实验 排查', modalType: 'failureLibrary' },
    { id: 'open-sync', title: '打开云盘同步', keywords: '云同步 同步 iCloud OneDrive Dropbox 备份', modalType: 'sync' },
    { id: 'open-guide', title: '打开新手引导', keywords: '教程 上手 引导', modalType: 'onboardingGuide' },
    { id: 'add-section', title: '新增研究方向', keywords: '添加 方向 板块' },
    { id: 'trash-restore-latest', title: '恢复最近删除', keywords: '回收站 删除 恢复' },
    { id: 'open-trash', title: '打开回收站', keywords: '回收站 删除 恢复', modalType: 'recycleBin' },
    { id: 'open-weekly', title: '生成周报', keywords: '周报 汇总', modalType: 'weeklyReport' },
    { id: 'open-shortcuts', title: '查看快捷键', keywords: '快捷键 帮助 ctrl 全屏', modalType: 'shortcuts' },
    { id: 'toggle-fullscreen', title: '切换全屏', keywords: '全屏 fullscreen 专注' },
    { id: 'redo-last-step', title: '恢复撤销内容', keywords: '恢复 redo 重做' },
    { id: 'toggle-report-mode', title: options.reportMode ? '退出汇报模式' : '开启汇报模式', keywords: '只读 汇报 演示' },
    { id: 'save-now', title: '手动保存', keywords: '保存' }
  ].filter((item) => item.id === 'go-dashboard' || item.modalType || item.sectionId || !item.id.startsWith('go-'));
  if (currentSection && !['schedule', 'experiment-diary', 'literature-diary'].includes(currentSection.kind)) {
    [['text', '文本'], ['experiment', '实验'], ['literature', '文献'], ['flow', '流程'], ['table', '表格']].forEach(([type, label]) => items.push({ id: `add-${type}-sub`, title: `添加${label}小节`, keywords: `${label} 小节`, subsectionType: type, sectionId: currentSection.id }));
  }
  return items;
}

export function filterCommandPaletteItems(items, keyword = '') {
  const query = String(keyword || '').trim().toLowerCase();
  if (!query) return [...(items || [])];
  return (items || []).filter((item) => `${item.title || ''} ${item.keywords || ''}`.toLowerCase().includes(query));
}

export function createId(prefix) {
  return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
}

export function todayIso(date = new Date()) {
  return formatDate(date);
}

export function shiftIsoDate(value, delta = 0) {
  const date = new Date(`${String(value || '').slice(0, 10)}T12:00:00`);
  if (Number.isNaN(date.getTime())) return todayIso();
  date.setDate(date.getDate() + Number(delta || 0));
  return formatDate(date);
}

export function formatDate(date) {
  const d = date instanceof Date ? date : new Date(date);
  const year = d.getFullYear();
  const month = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

export function isMarkdownDocument(value = '') {
  return String(value).startsWith(MARKDOWN_DOCUMENT_PREFIX);
}

export function extractMarkdownSource(value = '') {
  const source = String(value || '');
  return isMarkdownDocument(source) ? source.slice(MARKDOWN_DOCUMENT_PREFIX.length) : '';
}

// @deprecated — Tiptap 直接存储 HTML；保留此函数仅为兼容旧 markdown 前缀内容
export function serializeMarkdownDocument(markdown = '') {
  return `${MARKDOWN_DOCUMENT_PREFIX}${String(markdown || '').replace(/^\s+/, '')}`;
}

export function renderEditorDocument(value = '') {
  const source = String(value || '');
  if (!isMarkdownDocument(source)) return source;
  return String(marked.parse(extractMarkdownSource(source), { gfm: true, breaks: true }));
}

export function stripHtml(html = '') {
  const rendered = editorMathHtmlToDelimitedText(renderEditorDocument(html));
  return String(rendered)
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/\s+/g, ' ')
    .trim();
}

export function escapeHtml(text = '') {
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function plainTextToHtml(text = '') {
  return String(text)
    .replace(/\r/g, '')
    .split(/\n{2,}/)
    .map((paragraph) => paragraph.trim())
    .filter(Boolean)
    .map((paragraph) => `<p>${escapeHtml(paragraph).replace(/\n/g, '<br>')}</p>`)
    .join('');
}

export function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

export function estimateJsonBytes(value) {
  return new TextEncoder().encode(JSON.stringify(value)).length;
}

export function planDataPersistence(data, options = {}) {
  const safeLimitBytes = Number(options.safeLimitBytes) || INDEXEDDB_SAFE_LIMIT_BYTES;
  const sizeBytes = estimateJsonBytes(data);
  const now = Number(options.now) || Date.now();
  if (sizeBytes > safeLimitBytes) {
    return {
      mode: 'indexedDB',
      sizeBytes,
      dbName: APP_DATA_DB_NAME,
      storeName: APP_DATA_STORE_NAME,
      currentId: APP_DATA_CURRENT_ID,
      localStorageKey: STORAGE_KEY,
      storageModeKey: DATA_STORAGE_MODE_KEY,
      updatedAtKey: DATA_INDEXEDDB_UPDATED_AT_KEY,
      updatedAt: now,
      data: clone(data)
    };
  }
  return {
    mode: 'localStorage',
    sizeBytes,
    localStorageKey: STORAGE_KEY,
    storageModeKey: DATA_STORAGE_MODE_KEY,
    updatedAtKey: DATA_INDEXEDDB_UPDATED_AT_KEY,
    updatedAt: now,
    data: clone(data)
  };
}

export function createAutoBackupState(data, options = {}) {
  const date = options.today || todayIso();
  const existingDate = options.existingDate || '';
  const existingBackups = Array.isArray(options.existingBackups) ? options.existingBackups : [];
  const now = Number(options.now) || Date.now();
  if (existingDate === date && existingBackups.length) {
    return {
      shouldWrite: false,
      date,
      backups: existingBackups,
      storageKeys: { backups: AUTO_BACKUPS_KEY, date: AUTO_BACKUP_DATE_KEY }
    };
  }
  const backups = [
    { id: `backup-${date}`, date, createdAt: now, data: clone(data) },
    ...existingBackups
  ].slice(0, 14);
  return {
    shouldWrite: true,
    date,
    backups,
    storageKeys: { backups: AUTO_BACKUPS_KEY, date: AUTO_BACKUP_DATE_KEY }
  };
}

export function createManualBackupVersion(data, existingBackups = [], options = {}) {
  const now = Number(options.now) || Date.now();
  const date = options.date || todayIso(new Date(now));
  return [
    {
      id: `backup-manual-${now}`,
      kind: 'manual',
      date,
      createdAt: now,
      data: clone(data)
    },
    ...(Array.isArray(existingBackups) ? existingBackups : [])
  ].slice(0, 14);
}

export function summarizeBackupData(data = {}) {
  const sections = Array.isArray(data.sections) ? data.sections : [];
  const sectionByKind = (kind) => sections.find((section) => section.kind === kind);
  return {
    sections: sections.length,
    researchDirections: sections.filter((section) => section.kind === 'direction').length,
    scheduleEvents: sectionByKind('schedule')?.events?.length || 0,
    experimentEntries: sectionByKind('experiment-diary')?.entries?.length || 0,
    literatureEntries: sectionByKind('literature-diary')?.entries?.length || 0
  };
}

export function collectBackupVersions(backups = []) {
  return (Array.isArray(backups) ? backups : [])
    .filter((item) => item?.data?.sections)
    .map((item, index) => {
      const createdAt = Number(item.createdAt || 0);
      const id = item.id || `backup-${createdAt || index}`;
      const date = item.date || (createdAt ? new Date(createdAt).toISOString().slice(0, 10) : '');
      return {
        id,
        date,
        createdAt,
        label: `历史版本 ${date || '未标注日期'}`,
        summary: summarizeBackupData(item.data),
        raw: JSON.stringify(item),
        data: clone(item.data)
      };
    })
    .sort((a, b) => b.createdAt - a.createdAt);
}

export function deleteBackupVersion(backups = [], backupId) {
  if (!Array.isArray(backups)) return null;
  const index = backups.findIndex((item, itemIndex) => {
    const id = item?.id || `backup-${Number(item?.createdAt || 0) || itemIndex}`;
    return id === backupId;
  });
  if (index < 0) return null;
  return backups.splice(index, 1)[0];
}

export function buildCrashPoint(data, options = {}) {
  return {
    key: CRASH_POINT_KEY,
    sessionFlagKey: SESSION_FLAG_KEY,
    value: {
      sessionId: options.sessionId || createId('session'),
      updatedAt: Number(options.now) || Date.now(),
      data: clone(data)
    }
  };
}

export function buildClosedSessionFlag(sessionId = '') {
  return sessionId ? `closed:${sessionId}` : 'closed';
}

export function isClosedSessionFlag(value = '') {
  return String(value).startsWith('closed');
}

export function recoverFromCrashPoint(crashPoint, options = {}) {
  const sessionFlag = String(options.sessionFlag || '');
  const currentSessionClosed = options.currentSessionClosed ?? isClosedSessionFlag(sessionFlag);
  const sessionMatches = !sessionFlag || sessionFlag === crashPoint?.sessionId;
  if (!crashPoint?.data || currentSessionClosed || !sessionMatches) {
    return { shouldRecover: false, data: null };
  }
  return {
    shouldRecover: true,
    data: normalizeData(crashPoint.data),
    updatedAt: Number(crashPoint.updatedAt) || 0,
    sessionId: crashPoint.sessionId || ''
  };
}

export function buildPersistenceEffects(data, options = {}) {
  const plan = planDataPersistence(data, options);
  const sessionId = options.sessionId || createId('session');
  const backup = createAutoBackupState(data, {
    today: options.today,
    existingDate: options.existingBackupDate,
    existingBackups: options.existingBackups,
    now: plan.updatedAt
  });
  const crash = buildCrashPoint(data, { sessionId, now: plan.updatedAt });
  const localStorageSets = [
    { key: DATA_STORAGE_MODE_KEY, value: plan.mode },
    { key: SESSION_FLAG_KEY, value: sessionId },
    { key: CRASH_POINT_KEY, value: JSON.stringify(crash.value) }
  ];
  const localStorageRemoves = [];
  let indexedDbPut = null;

  if (plan.mode === 'indexedDB') {
    indexedDbPut = {
      dbName: plan.dbName,
      storeName: plan.storeName,
      id: plan.currentId,
      value: plan.data,
      updatedAt: plan.updatedAt
    };
    localStorageSets.push({ key: DATA_INDEXEDDB_UPDATED_AT_KEY, value: String(plan.updatedAt) });
    localStorageRemoves.push(STORAGE_KEY);
  } else {
    localStorageSets.push({ key: STORAGE_KEY, value: JSON.stringify(plan.data) });
  }

  if (backup.shouldWrite) {
    localStorageSets.push({ key: AUTO_BACKUP_DATE_KEY, value: backup.date });
    localStorageSets.push({ key: AUTO_BACKUPS_KEY, value: JSON.stringify(backup.backups) });
  }

  return {
    mode: plan.mode,
    localStorageSets,
    localStorageRemoves,
    indexedDbPut,
    backup,
    crash: crash.value
  };
}

function makeSubsection(type, title, extra = {}) {
  const base = {
    id: createId('sub'),
    type,
    title,
    expanded: true,
    updatedAt: Date.now(),
    ...extra
  };
  if (type === 'text') base.content ??= '<p>请补充内容。</p>';
  if (type === 'flow') {
    base.flowSteps ??= [
      { id: createId('flow'), title: '准备', text: '写下前置条件、试剂或样品准备。', connectorNote: '' },
      { id: createId('flow'), title: '执行', text: '记录关键步骤、操作顺序与观察现象。', connectorNote: '' },
      { id: createId('flow'), title: '记录结果', text: '整理得到的数据、产物信息或后续动作。', connectorNote: '' }
    ];
  }
  if (type === 'table') {
    base.tableHeaders ??= ['项目', '数据', '备注'];
    base.tableRows ??= [['', '', '']];
  }
  if (type === 'mindmap') {
    base.nodes ??= [{ id: createId('node'), text: extra.rootText || '中心主题', children: [] }];
  }
  if (type === 'experiment') {
    base.experiments ??= [];
    base.timelineView ??= false;
    base.compareView ??= false;
  }
  if (type === 'literature') {
    base.categories ??= [
      { id: createId('cat'), name: extra.primaryCategory || '当前方向文献', papers: [] },
      ...(extra.onlyPrimaryCategory ? [] : [{ id: createId('cat'), name: extra.secondaryCategory || '重点文献', papers: [] }])
    ];
  }
  if (type === 'draft') {
    base.draftState ??= {
      strokes: [],
      notes: '',
      tool: 'pen',
      color: '#1d4ed8',
      width: 2.6,
      updatedAt: 0
    };
  }
  if (type === 'progress') base.limit ??= 120;
  return base;
}

function foundationSubsections() {
  return [
    makeSubsection('text', '核心概念卡片', { content: '<p>整理本领域的核心概念、常见术语与基础规律。</p>' }),
    makeSubsection('text', '理论框架与知识地图', { content: '<p>梳理本主题的分类、命名规则、结构关系或总体框架。</p>' }),
    makeSubsection('mindmap', '方法与机理速览', { rootText: '核心知识结构' }),
    makeSubsection('text', '常见误区与易混点', { content: '<p>记录学习中反复出错的概念、典型误区和纠正结论。</p>' }),
    makeSubsection('text', '常用方法速查', { content: '<p>总结常用方法、关键判据和快速判断要点。</p>' }),
    makeSubsection('literature', '基础资料与综述清单', { primaryCategory: '基础资料', secondaryCategory: '重点阅读' })
  ];
}

function directionSubsections() {
  return [
    makeSubsection('text', '课题背景与目标', { content: '<p>在此梳理研究背景、核心问题与阶段目标。</p>' }),
    makeSubsection('literature', '相关文献', { primaryCategory: '领域综述', secondaryCategory: '代表论文' }),
    makeSubsection('text', '研究方案', { content: '<p>记录整体研究路径、实验或分析方案。</p>' }),
    makeSubsection('experiment', '研究记录'),
    makeSubsection('mindmap', '研究思路', { rootText: '研究主题' }),
    makeSubsection('mindmap', '资源与材料', { rootText: '资源清单' }),
    makeSubsection('mindmap', '方法与处理', { rootText: '方法流程' }),
    makeSubsection('mindmap', '结果分析', { rootText: '分析框架' })
  ];
}

function thinkingSubsections() {
  return [
    makeSubsection('text', '核心科学问题清单', { content: '<p>列出当前最关键的科学问题，并按“重要性×可验证性”排序。</p>' }),
    makeSubsection('text', '机理假设与证据链', { content: '<p>写下机理假设，整理支持证据、反证与仍缺失的关键证据。</p>' }),
    makeSubsection('text', '异常现象与解释候选', { content: '<p>记录异常结果，并给出至少两种解释及验证路径。</p>' }),
    makeSubsection('mindmap', '思路分叉与决策树', { rootText: '可行思路分叉' }),
    makeSubsection('text', '下周最小验证行动', { content: '<p>明确 1-3 个最小可执行验证动作（变量、预期、判断标准）。</p>' }),
    makeSubsection('text', '组会提问与答辩准备', { content: '<p>预设导师/同学可能提问，并准备数据与逻辑回应。</p>' }),
    makeSubsection('text', '阶段反思与取舍', { content: '<p>总结“继续/暂停/放弃”的依据，减少低效重复试错。</p>' }),
    makeSubsection('literature', '启发来源文献', { primaryCategory: '启发线索', secondaryCategory: '待验证观点' })
  ];
}

export function createDefaultData() {
  return {
    version: DATA_VERSION,
    failureLibrary: [],
    paperLibrary: [],
    recycleBin: [],
    recentEdits: [],
    sections: [
      { id: 'section-foundation', kind: 'foundation', title: '基础知识学习', icon: 'beaker', expanded: true, updatedAt: Date.now(), subsections: foundationSubsections() },
      { id: 'section-schedule', kind: 'schedule', type: 'schedule', title: '日程规划', icon: 'schedule', events: [], diaryNote: '', expanded: true, updatedAt: Date.now() },
      { id: 'section-experiment-diary', kind: 'experiment-diary', type: 'experiment-diary', title: '实验日记', icon: 'experimentDiary', entries: [], expanded: true, updatedAt: Date.now() },
      { id: 'section-literature-diary', kind: 'literature-diary', type: 'literature-diary', title: '文献日记', icon: 'literatureDiary', entries: [], expanded: true, updatedAt: Date.now() },
      { id: 'section-progress', kind: 'progress-hub', title: '科研进度记录', icon: 'calendar', entries: [], expanded: true, updatedAt: Date.now(), subsections: [
        makeSubsection('progress', '整体进度'),
        makeSubsection('text', '阶段里程碑', { content: '<p>记录关键节点（已完成/进行中/待开始）及目标日期。</p>' }),
        makeSubsection('text', '本周重点与风险', { content: '<p>本周最重要的 1-3 个推进动作，以及对应风险与应对策略。</p>' })
      ] },
      { id: 'section-inspiration', kind: 'inspiration', title: '灵光一现', icon: 'inspiration', expanded: true, updatedAt: Date.now(), subsections: [
        makeSubsection('text', '灵感快照', { content: '<p>快速记录突然想到的假设、反应路径或结构设计。</p>' }),
        makeSubsection('literature', '灵感来源', { primaryCategory: '启发线索', onlyPrimaryCategory: true })
      ] },
      { id: 'section-direction-1', kind: 'direction', title: '研究方向 1', icon: 'cpu', expanded: true, updatedAt: Date.now(), subsections: directionSubsections() },
      { id: 'section-thinking', kind: 'thinking', title: '文献与思考', icon: 'lightbulb', expanded: true, updatedAt: Date.now(), subsections: thinkingSubsections() }
    ]
  };
}

export function normalizeData(data) {
  if (!data || !Array.isArray(data.sections)) return createDefaultData();
  const next = { ...createDefaultData(), ...data, version: DATA_VERSION };
  next.sections = data.sections.map((section) => {
    if (section.kind === 'schedule' || section.type === 'schedule') return { ...section, kind: 'schedule', type: 'schedule', events: (Array.isArray(section.events) ? section.events : []).map((item) => ({ ...item, directionId: item.directionId || '' })), diaryNote: section.diaryNote || '' };
    if (section.kind === 'experiment-diary' || section.type === 'experiment-diary') return { ...section, kind: 'experiment-diary', type: 'experiment-diary', entries: (Array.isArray(section.entries) ? section.entries : []).map((item) => ({ ...item, directionId: item.directionId || '' })) };
    if (section.kind === 'literature-diary' || section.type === 'literature-diary') return { ...section, kind: 'literature-diary', type: 'literature-diary', entries: (Array.isArray(section.entries) ? section.entries : []).map((item) => ({ ...item, directionId: item.directionId || '' })) };
    if (section.kind === 'progress-hub') return { ...section, entries: (Array.isArray(section.entries) ? section.entries : []).map((item) => ({ ...item, directionId: item.directionId || '', status: PROGRESS_STATUSES.includes(item.status) ? item.status : '待开始' })), subsections: Array.isArray(section.subsections) ? section.subsections : [] };
    return { ...section, subsections: Array.isArray(section.subsections) ? section.subsections : [] };
  });
  const directionIds = new Set(getDirectionSections(next).map((section) => section.id));
  const normalizeBindings = (items = []) => items.forEach((item) => { if (!directionIds.has(item.directionId)) item.directionId = ''; });
  normalizeBindings(getSectionByKind(next, 'schedule')?.events);
  normalizeBindings(getSectionByKind(next, 'experiment-diary')?.entries);
  normalizeBindings(getSectionByKind(next, 'literature-diary')?.entries);
  normalizeBindings(getSectionByKind(next, 'progress-hub')?.entries);
  assignMissingExperimentCodes(next);
  return next;
}

export function getSectionByKind(data, kind) {
  return data.sections.find((section) => section.kind === kind || section.type === kind);
}

export function getDirectionSections(data) {
  return data.sections.filter((section) => section.kind === 'direction');
}

export function getDirectionTitle(data, directionId, fallback = '未分类') {
  return getDirectionSections(data).find((section) => section.id === directionId)?.title || fallback;
}

export function matchesDirection(record, directionId = '') {
  if (!directionId) return true;
  if (directionId === UNCLASSIFIED_DIRECTION) return !record?.directionId;
  return record?.directionId === directionId;
}

export function renameSectionTitle(data, sectionId, value, options = {}) {
  const section = (data?.sections || []).find((item) => item?.id === sectionId);
  if (!section) return { ok: false, reason: 'section-not-found' };

  const previousTitle = String(section.title || '').trim();
  const nextTitle = String(value ?? '').trim();
  if (!nextTitle) return { ok: false, reason: 'title-required', title: previousTitle };
  if (nextTitle === previousTitle) return { ok: true, changed: false, title: previousTitle };

  section.title = nextTitle;
  section.updatedAt = Number(options.now) || Date.now();
  return { ok: true, changed: true, title: nextTitle };
}

export function createSubsection(type, options = {}) {
  const titles = {
    text: '文本小节',
    flow: '流程小节',
    table: '表格小节',
    mindmap: '思维导图',
    experiment: '实验记录',
    literature: '文献小节',
    draft: '草稿小节',
    progress: '整体进度'
  };
  const { title, ...extra } = options && typeof options === 'object' ? options : {};
  const configuredTitle = String(title || '').trim() || titles[type] || '文本小节';
  return makeSubsection(type, configuredTitle, extra);
}

function rekeyMindmapNodes(nodes, idFactory) {
  return (nodes || []).map((node) => ({
    ...node,
    id: idFactory('node'),
    children: rekeyMindmapNodes(node.children, idFactory)
  }));
}

function cloneDraftForSubsectionPaste(draftState, idFactory) {
  if (!draftState || typeof draftState !== 'object') return draftState;
  const next = clone(draftState);
  next.strokes = (next.strokes || []).map((stroke) => ({ ...stroke, id: idFactory('stroke') }));
  next.stickyNotes = (next.stickyNotes || []).map((note) => ({ ...note, id: idFactory('note') }));
  next.selectedStrokeIds = [];
  next.undoStack = [];
  next.redoStack = [];
  return next;
}

export function buildSubsectionClipboard(subsection, options = {}) {
  if (!subsection || typeof subsection !== 'object') return null;
  return {
    schema: 'research-subsection-clipboard-v1',
    copiedAt: Number(options.now) || Date.now(),
    subsection: clone(subsection)
  };
}

export function pasteSubsectionClipboard(data, sectionId, clipboard, options = {}) {
  const section = (data.sections || []).find((item) => item.id === sectionId);
  const source = clipboard?.schema === 'research-subsection-clipboard-v1' ? clipboard.subsection : clipboard?.subsection;
  if (!section || !Array.isArray(section.subsections) || !source || typeof source !== 'object') return null;
  const idFactory = typeof options.idFactory === 'function' ? options.idFactory : createId;
  const pasted = clone(source);
  pasted.id = idFactory(`sub-${pasted.type || 'text'}`);
  pasted.title = String(options.title || `${pasted.title || '未命名小节'} 副本`).trim();
  pasted.expanded = true;
  pasted.updatedAt = Number(options.now) || Date.now();
  pasted.flowSteps = (pasted.flowSteps || []).map((step) => ({ ...step, id: idFactory('flow') }));
  pasted.experiments = (pasted.experiments || []).map((experiment) => ({ ...experiment, id: idFactory('experiment'), code: '' }));
  pasted.categories = (pasted.categories || []).map((category) => ({
    ...category,
    id: idFactory('category'),
    papers: (category.papers || []).map((paper) => ({ ...paper, id: idFactory('paper') }))
  }));
  pasted.nodes = rekeyMindmapNodes(pasted.nodes, idFactory);
  if (pasted.draftState) pasted.draftState = cloneDraftForSubsectionPaste(pasted.draftState, idFactory);
  const afterIndex = options.afterSubsectionId
    ? section.subsections.findIndex((item) => item.id === options.afterSubsectionId)
    : -1;
  if (afterIndex >= 0) section.subsections.splice(afterIndex + 1, 0, pasted);
  else section.subsections.push(pasted);
  section.updatedAt = pasted.updatedAt;
  return pasted;
}

export function duplicateSubsection(data, sectionId, subsectionId, options = {}) {
  const section = (data.sections || []).find((item) => item.id === sectionId);
  const source = (section?.subsections || []).find((item) => item.id === subsectionId);
  if (!source) return null;
  const clipboard = buildSubsectionClipboard(source, options);
  return pasteSubsectionClipboard(data, sectionId, clipboard, { ...options, afterSubsectionId: subsectionId });
}

export function subsectionContentToPlainText(subsection) {
  if (!subsection) return '';
  if (subsection.type === 'text') return stripHtml(subsection.content || '').trim();
  if (subsection.type === 'flow') return (subsection.flowSteps || []).map((step, index) => [step.title || `步骤 ${index + 1}`, stripHtml(step.text || step.content || ''), stripHtml(step.connectorNote || '')].filter(Boolean).join('\n')).join('\n\n').trim();
  if (subsection.type === 'table') return [(subsection.tableHeaders || []).join(' | '), ...(subsection.tableRows || []).map((row) => (row || []).map(stripHtml).join(' | '))].filter(Boolean).join('\n');
  if (subsection.type === 'mindmap') {
    const lines = [];
    const visit = (nodes, depth = 0) => (nodes || []).forEach((node) => { lines.push(`${'  '.repeat(depth)}${node.text || '未命名节点'}`); visit(node.children, depth + 1); });
    visit(subsection.nodes);
    return lines.join('\n');
  }
  if (subsection.type === 'experiment') return (subsection.experiments || []).map((item) => [[item.date, item.title].filter(Boolean).join(' '), stripHtml(item.content || ''), stripHtml(item.stageConclusion || '')].filter(Boolean).join('\n')).join('\n\n');
  if (subsection.type === 'literature') return (subsection.categories || []).flatMap((category) => (category.papers || []).map((paper) => `${stripHtml(paper.title || '未命名文献')} ${normalizeDoi(paper.doi || '')}`.trim())).join('\n');
  if (subsection.type === 'draft') {
    const draft = normalizeDraftState(subsection.draftState || {});
    return `草稿小节 · 手写 ${draft.strokes.length} 笔 · 缩放 ${Math.round((draft.view.scale || 1) * 100)}%`;
  }
  return '';
}

export function convertSubsectionType(data, sectionId, subsectionId, nextType, options = {}) {
  const allowed = new Set(['text', 'flow', 'table', 'mindmap', 'experiment', 'literature', 'draft']);
  if (!allowed.has(nextType)) return null;
  const section = (data.sections || []).find((item) => item.id === sectionId);
  const index = (section?.subsections || []).findIndex((item) => item.id === subsectionId) ?? -1;
  if (!section || index < 0) return null;
  const current = section.subsections[index];
  if (current.type === nextType) return current;
  const now = Number(options.now || Date.now());
  const summary = subsectionContentToPlainText(current);
  const replacement = createSubsection(nextType, { title: current.title });
  replacement.id = current.id;
  replacement.title = current.title;
  replacement.expanded = current.expanded !== false;
  replacement.updatedAt = now;
  if (nextType === 'text') replacement.content = plainTextToHtml(summary);
  if (nextType === 'flow') {
    replacement.flowSteps = replacement.flowSteps.slice(0, 2);
    replacement.flowSteps[0].title = '步骤 1';
    replacement.flowSteps[0].text = plainTextToHtml(summary);
    replacement.flowSteps[1].title = '步骤 2';
  }
  if (nextType === 'table') replacement.tableRows = [[replacement.title, summary.slice(0, 180), '']];
  if (nextType === 'mindmap') replacement.nodes = [{ id: createId('node'), text: summary.split('\n')[0]?.trim() || '新节点', children: [] }];
  if (nextType === 'experiment') {
    const experiment = createExperimentTemplate('reaction', { date: options.date || todayIso() });
    experiment.title = replacement.title || '实验记录';
    experiment.content = plainTextToHtml(summary);
    experiment.updatedAt = now;
    replacement.experiments = [experiment];
  }
  section.subsections.splice(index, 1, replacement);
  section.updatedAt = now;
  return replacement;
}

export function moveSection(data, sectionId, delta) {
  const directionSections = (data.sections || []).filter((section) => section.kind === 'direction');
  const groupIndex = directionSections.findIndex((section) => section.id === sectionId);
  return moveSectionToIndex(data, sectionId, groupIndex + delta);
}

export function moveSectionToIndex(data, sectionId, targetGroupIndex) {
  const directionSlots = (data.sections || [])
    .map((section, index) => (section.kind === 'direction' ? index : -1))
    .filter((index) => index >= 0);
  const directionSections = directionSlots.map((index) => data.sections[index]);
  const groupIndex = directionSections.findIndex((section) => section.id === sectionId);
  if (groupIndex < 0 || targetGroupIndex < 0 || targetGroupIndex >= directionSections.length || groupIndex === targetGroupIndex) return false;
  const [moved] = directionSections.splice(groupIndex, 1);
  directionSections.splice(targetGroupIndex, 0, moved);
  directionSlots.forEach((slot, index) => {
    data.sections[slot] = directionSections[index];
  });
  moved.updatedAt = Date.now();
  return true;
}

export function moveSubsection(data, sectionId, subsectionId, delta) {
  const section = (data.sections || []).find((item) => item.id === sectionId);
  if (!section || !Array.isArray(section.subsections)) return false;
  const index = section.subsections.findIndex((subsection) => subsection.id === subsectionId);
  return moveSubsectionToIndex(data, sectionId, subsectionId, index + delta);
}

export function moveSubsectionToIndex(data, sectionId, subsectionId, targetIndex) {
  const section = (data.sections || []).find((item) => item.id === sectionId);
  if (!section || !Array.isArray(section.subsections)) return false;
  const index = section.subsections.findIndex((subsection) => subsection.id === subsectionId);
  if (index < 0 || targetIndex < 0 || targetIndex >= section.subsections.length || index === targetIndex) return false;
  const [moved] = section.subsections.splice(index, 1);
  section.subsections.splice(targetIndex, 0, moved);
  section.updatedAt = Date.now();
  return true;
}

export function createExperimentTemplate(kind = 'reaction', options = {}) {
  const date = options.date || todayIso();
  const templates = {
    reaction: {
      title: '反应实验',
      result: 'pending',
      fieldMode: 'reaction',
      content: '<p><strong>实验目的：</strong></p><p><strong>样品 / 试剂：</strong></p><p><strong>反应条件：</strong></p><p><strong>观察现象：</strong></p><p><strong>产物与结论：</strong></p>',
      troubleshooting: '',
      stageConclusion: ''
    },
    characterization: {
      title: '表征记录',
      result: 'pending',
      fieldMode: 'characterization',
      content: '<p><strong>样品信息：</strong></p><p><strong>仪器参数：</strong></p><p><strong>原始数据位置：</strong></p><p><strong>主要峰位 / 图像特征：</strong></p><p><strong>初步判断：</strong></p>',
      troubleshooting: '',
      stageConclusion: ''
    },
    analysis: {
      title: '数据分析',
      result: 'pending',
      fieldMode: 'analysis',
      content: '<p><strong>数据来源：</strong></p><p><strong>处理脚本 / 方法：</strong></p><p><strong>关键变量：</strong></p><p><strong>图表结论：</strong></p><p><strong>待复核问题：</strong></p>',
      troubleshooting: '',
      stageConclusion: ''
    },
    failure: {
      title: '失败复盘',
      result: 'failed',
      fieldMode: 'failure',
      content: '<p><strong>失败现象：</strong></p><p><strong>影响范围：</strong></p><p><strong>当时条件：</strong></p>',
      troubleshooting: '<p><strong>原因假设：</strong></p><p><strong>排查动作：</strong></p><p><strong>下次规避：</strong></p>',
      stageConclusion: '<p><strong>阶段结论：</strong></p>'
    }
  };
  const template = templates[kind] || templates.reaction;
  return {
    id: createId('exp'),
    date,
    expanded: true,
    createdAt: Date.now(),
    updatedAt: Date.now(),
    references: [],
    failureReason: '',
    ...template,
    ...options
  };
}

export const EXPERIMENT_MODE_META = {
  reaction: {
    label: '反应', statusPrefix: '结果状态', pending: '未标记', success: '成功', failed: '失败',
    contentPlaceholder: '实验内容：目的、步骤、现象、结果',
    fields: { conditions: '关键条件（溶剂/温度/当量）', yield: '收率 (%)', selectivity: '选择性 (dr/ee/产物比)' },
    showFailureReason: 'failed', showFailureButton: true,
    troubleshootingTitle: '问题与排查（对应当前实验）', troubleshootingPlaceholder: '记录遇到的问题、排查思路与调整方向',
    conclusionTitle: '阶段结论（对应当前实验）', conclusionPlaceholder: '记录本阶段的判断、结论与下一步计划'
  },
  characterization: {
    label: '表征', statusPrefix: '确认状态', pending: '待判断', success: '已确认', failed: '需复测',
    contentPlaceholder: '表征内容：样品、谱图/图像、关键峰和结构判断',
    fields: { conditions: '样品编号 / 仪器 / 测试参数', yield: '数据质量 / 信噪比（可选）', selectivity: '结构判断 / 匹配结论' },
    showFailureReason: 'failed', showFailureButton: false,
    troubleshootingTitle: '谱图问题与复测', troubleshootingPlaceholder: '记录峰重叠、杂峰、样品纯度、仪器条件或复测方案',
    conclusionTitle: '表征结论', conclusionPlaceholder: '写下结构是否确认、证据是否充分、还缺哪类表征'
  },
  analysis: {
    label: '数据分析', statusPrefix: '分析状态', pending: '分析中', success: '结论明确', failed: '需补数据',
    contentPlaceholder: '分析内容：数据来源、处理方法、图表结果和初步结论',
    fields: { conditions: '数据来源 / 样本范围', yield: '关键指标 / 模型参数', selectivity: '结论可信度 / 下一步' },
    showFailureReason: false, showFailureButton: false,
    troubleshootingTitle: '数据问题与校验', troubleshootingPlaceholder: '记录异常点、统计假设、拟合偏差、重复性或补充分析需求',
    conclusionTitle: '分析结论', conclusionPlaceholder: '写下当前数据支持什么结论、可信度如何、下一步补什么'
  },
  failure: {
    label: '失败复盘', statusPrefix: '复盘状态', pending: '待复盘', success: '已归因', failed: '失败',
    contentPlaceholder: '失败复盘：现象、原因假设、排查过程和下一轮调整',
    fields: { conditions: '失败场景 / 关键变量', yield: '异常结果 / 损失', selectivity: '下一轮调整' },
    showFailureReason: true, showFailureButton: true,
    troubleshootingTitle: '排查动作', troubleshootingPlaceholder: '记录空白对照、单变量测试、纯度复核、仪器检查等动作',
    conclusionTitle: '复盘结论', conclusionPlaceholder: '明确最可能原因和下一轮最小验证实验'
  }
};

export function normalizeExperimentMode(experiment) {
  if (!experiment) return 'reaction';
  const configured = experiment.fieldMode || experiment.templateKey || '';
  if (EXPERIMENT_MODE_META[configured]) return configured;
  const text = `${stripHtml(experiment.title || '')} ${stripHtml(experiment.content || '')}`;
  if (/表征|谱图|NMR|MS|IR|XRD|测试项目|结构判断/i.test(text)) return 'characterization';
  if (/数据|分析|拟合|统计|图表|模型/.test(text)) return 'analysis';
  if ((experiment.result || '') === 'failed' || /失败|复盘|异常|排查/.test(text)) return 'failure';
  return 'reaction';
}

export function getExperimentModeMeta(experiment) {
  return EXPERIMENT_MODE_META[normalizeExperimentMode(experiment)];
}

export function setExperimentMode(experiment, mode) {
  const nextMode = EXPERIMENT_MODE_META[mode] ? mode : 'reaction';
  experiment.fieldMode = nextMode;
  experiment.templateKey = nextMode;
  if (nextMode === 'failure' && (experiment.result || 'pending') === 'pending') experiment.result = 'failed';
  if (nextMode !== 'failure' && experiment.result === 'failed' && !stripHtml(experiment.failureReason || '').trim()) experiment.failureReason = '';
  experiment.updatedAt = Date.now();
  return experiment;
}

export function indexToAlphaCode(index = 0) {
  let value = Math.max(0, Number(index) || 0) + 1;
  let result = '';
  while (value > 0) {
    result = String.fromCharCode(65 + ((value - 1) % 26)) + result;
    value = Math.floor((value - 1) / 26);
  }
  return result || 'A';
}

export function getSectionExperimentPrefix(data, sectionId) {
  const directions = (data?.sections || []).filter((section) => section.kind === 'direction');
  const index = directions.findIndex((section) => section.id === sectionId);
  return indexToAlphaCode(index >= 0 ? index : 0);
}

export function getNextExperimentCode(data, section, dateValue = '', skipExperimentId = '') {
  if (!section) return '';
  const prefix = getSectionExperimentPrefix(data, section.id);
  const match = String(dateValue || '').match(/^(\d{4})-\d{2}-\d{2}$/);
  const year = match ? Number(match[1]) : new Date().getFullYear();
  const pattern = new RegExp(`^${prefix}-${year}-(\\d{3,})$`);
  let maxSerial = 0;
  for (const subsection of section.subsections || []) {
    if (subsection.type !== 'experiment') continue;
    for (const experiment of subsection.experiments || []) {
      if (skipExperimentId && experiment.id === skipExperimentId) continue;
      const codeMatch = String(experiment.code || '').match(pattern);
      const serial = codeMatch ? Number.parseInt(codeMatch[1], 10) : 0;
      if (Number.isFinite(serial)) maxSerial = Math.max(maxSerial, serial);
    }
  }
  return `${prefix}-${year}-${String(maxSerial + 1).padStart(3, '0')}`;
}

export function assignMissingExperimentCodes(data) {
  for (const section of data?.sections || []) {
    if (section.kind !== 'direction') continue;
    for (const subsection of section.subsections || []) {
      if (subsection.type !== 'experiment') continue;
      for (const experiment of subsection.experiments || []) {
        if (/^[A-Z]+-\d{4}-\d{3,}$/.test(String(experiment.code || '').trim())) continue;
        experiment.code = getNextExperimentCode(data, section, experiment.date, experiment.id);
      }
    }
  }
  return data;
}

function normalizeExperimentIdentityText(value = '') {
  return String(value || '').replace(/\s+/g, ' ').trim().toLowerCase();
}

export function ensureExperimentIdentityUnique(section, experiment) {
  if (!section || !experiment || !experiment.date) return experiment;
  const hasDuplicate = (title) => (section.subsections || []).some((subsection) =>
    subsection.type === 'experiment' && (subsection.experiments || []).some((candidate) =>
      candidate.id !== experiment.id &&
      String(candidate.date || '').trim() === String(experiment.date || '').trim() &&
      normalizeExperimentIdentityText(candidate.title) === normalizeExperimentIdentityText(title)
    )
  );
  const baseTitle = String(experiment.title || '').trim() || '实验';
  if (!hasDuplicate(baseTitle)) return experiment;
  const pureBase = baseTitle.replace(/（副本\d*）$/g, '').trim() || baseTitle;
  let suffix = 2;
  while (hasDuplicate(`${pureBase}（副本${suffix}）`)) suffix += 1;
  experiment.title = `${pureBase}（副本${suffix}）`;
  return experiment;
}

export function normalizeExperimentFieldHistory(stored, data) {
  const configured = Array.isArray(stored?.conditions) ? stored.conditions : [];
  let conditions = configured.map((item) => String(item || '').trim()).filter(Boolean);
  if (!conditions.length && data?.sections) {
    const collected = [];
    for (const section of data.sections) {
      for (const subsection of section.subsections || []) {
        if (subsection.type !== 'experiment') continue;
        for (const experiment of subsection.experiments || []) {
          const value = String(experiment.conditions || '').trim();
          if (value) collected.push(value);
        }
      }
    }
    conditions = collected.reverse();
  }
  return { conditions: Array.from(new Set(conditions)).slice(0, 20) };
}

export function rememberExperimentFieldValue(history, field, value) {
  const next = normalizeExperimentFieldHistory(history);
  if (field !== 'conditions') return next;
  const plain = String(value || '').trim();
  if (!plain) return next;
  next.conditions = [plain, ...next.conditions.filter((item) => item !== plain)].slice(0, 20);
  return next;
}

export function createBlankExperiment(subsection, options = {}) {
  const experiments = Array.isArray(subsection?.experiments) ? subsection.experiments : [];
  const latest = experiments[0] || null;
  const experiment = createExperimentTemplate('reaction', { date: options.date || todayIso() });
  experiment.title = `实验${experiments.length + 1}`;
  experiment.content = '';
  experiment.templateKey = '';
  experiment.conditions = options.inheritLast && latest ? String(latest.conditions || '') : '';
  experiment.yield = '';
  experiment.selectivity = '';
  experiment.failureReason = '';
  experiment.troubleshooting = '';
  experiment.stageConclusion = '';
  return experiment;
}

function findExperimentInData(data, subsectionId, experimentId) {
  for (const section of data.sections || []) {
    const subsection = (section.subsections || []).find((item) => item.id === subsectionId);
    if (!subsection) continue;
    const experiment = (subsection.experiments || []).find((item) => item.id === experimentId);
    if (experiment) return { section, subsection, experiment };
  }
  return null;
}

export function bindExperimentReference(data, subsectionId, experimentId, paperId, options = {}) {
  const found = findExperimentInData(data, subsectionId, experimentId);
  if (!found || !paperId) return null;
  found.experiment.references ??= [];
  if (!found.experiment.references.includes(paperId)) found.experiment.references.push(paperId);
  found.experiment.updatedAt = Number(options.now || Date.now());
  return found.experiment;
}

export function unbindExperimentReference(data, subsectionId, experimentId, paperId, options = {}) {
  const found = findExperimentInData(data, subsectionId, experimentId);
  if (!found) return null;
  found.experiment.references = (found.experiment.references || []).filter((id) => id !== paperId);
  found.experiment.updatedAt = Number(options.now || Date.now());
  return found.experiment;
}

export function saveExperimentToFailureLibrary(data, subsectionId, experimentId, options = {}) {
  data.failureLibrary ??= [];
  const found = findExperimentInData(data, subsectionId, experimentId);
  if (!found) return null;
  const now = Number(options.now || Date.now());
  const existing = data.failureLibrary.find((item) => item.experimentId === experimentId);
  const record = {
    id: existing?.id || createId('failure'),
    experimentId,
    sourceSectionId: found.section.id,
    sourceSubsectionId: found.subsection.id,
    sourceSectionTitle: found.section.title,
    sourceSubsectionTitle: found.subsection.title,
    title: found.experiment.title || '未命名失败实验',
    date: found.experiment.date || '',
    failureReason: found.experiment.failureReason || stripHtml(found.experiment.troubleshooting || ''),
    troubleshooting: found.experiment.troubleshooting || '',
    stageConclusion: found.experiment.stageConclusion || '',
    references: [...(found.experiment.references || [])],
    savedAt: now,
    payload: clone(found.experiment)
  };
  if (existing) Object.assign(existing, record);
  else data.failureLibrary.unshift(record);
  return existing || record;
}

export function deleteFailureLibraryEntry(data, failureId) {
  data.failureLibrary ??= [];
  const index = data.failureLibrary.findIndex((item) => item.id === failureId);
  if (index < 0) return null;
  return data.failureLibrary.splice(index, 1)[0];
}

export function collectFailureImportTargets(data) {
  const targets = [];
  for (const section of data.sections || []) {
    if (section.kind === 'schedule') continue;
    for (const subsection of section.subsections || []) {
      if (subsection.type !== 'experiment') continue;
      targets.push({
        sectionId: section.id,
        subsectionId: subsection.id,
        value: `${section.id}::${subsection.id}`,
        label: `${section.title || '未命名方向'} / ${subsection.title || '未命名小节'}`
      });
    }
  }
  return targets;
}

export function addManualFailureRecord(data, input = {}, options = {}) {
  const title = String(input.title || '').trim();
  const reasonHtml = String(input.reason || '').trim();
  const reason = stripHtml(reasonHtml).trim();
  if (!title) return { ok: false, reason: 'title-required' };
  if (!reason) return { ok: false, reason: 'reason-required' };

  const now = Number(options.now || Date.now());
  const date = String(input.date || todayIso()).trim() || todayIso();
  const targetValue = String(input.targetValue || '').trim();
  let section = null;
  let subsection = null;
  if (targetValue) {
    const [sectionId, subsectionId] = targetValue.split('::');
    section = (data.sections || []).find((item) => item.id === sectionId);
    subsection = (section?.subsections || []).find((item) => item.id === subsectionId && item.type === 'experiment');
    if (!section || !subsection) return { ok: false, reason: 'target-not-found' };
  }

  let experiment = null;
  if (subsection) {
    experiment = createExperimentTemplate('failure', { date });
    Object.assign(experiment, {
      id: options.experimentId || createId('exp-manual'),
      title,
      content: '',
      date,
      result: 'failed',
      conditions: String(input.conditions || '').trim(),
      yield: String(input.yield || '').trim(),
      selectivity: '',
      failureReason: reason,
      references: [],
      troubleshooting: reasonHtml,
      stageConclusion: '',
      createdAt: now,
      updatedAt: now
    });
    subsection.experiments = Array.isArray(subsection.experiments) ? subsection.experiments : [];
    subsection.experiments.unshift(experiment);
    subsection.updatedAt = now;
    section.updatedAt = now;
  }

  const sectionTitle = section?.title || '未关联方向';
  const subsectionTitle = subsection?.title || '未关联小节';
  const sourceKey = experiment ? `${section.id}:${subsection.id}:${experiment.id}` : `manual:${now}`;
  const record = {
    id: options.failureId || createId('failure'),
    sourceKey,
    sectionId: section?.id || '',
    subId: subsection?.id || '',
    expId: experiment?.id || '',
    experimentId: experiment?.id || '',
    sourceSectionId: section?.id || '',
    sourceSubsectionId: subsection?.id || '',
    sectionTitle,
    subsectionTitle,
    sourceSectionTitle: sectionTitle,
    sourceSubsectionTitle: subsectionTitle,
    title,
    expTitle: title,
    date,
    conditions: String(input.conditions || '').trim(),
    yield: String(input.yield || '').trim(),
    selectivity: '',
    failureReason: reason,
    reason: reasonHtml,
    troubleshooting: reasonHtml,
    stageConclusion: '',
    references: [],
    savedAt: now,
    createdAt: now,
    updatedAt: now,
    payload: experiment ? clone(experiment) : null
  };
  data.failureLibrary = Array.isArray(data.failureLibrary) ? data.failureLibrary : [];
  data.failureLibrary.unshift(record);
  return { ok: true, record, experiment };
}

export function moveFailureRecordToRecycleBin(data, failureId, options = {}) {
  data.failureLibrary = Array.isArray(data.failureLibrary) ? data.failureLibrary : [];
  const sourceIndex = data.failureLibrary.findIndex((item) => item.id === failureId);
  if (sourceIndex < 0) return null;
  const [removed] = data.failureLibrary.splice(sourceIndex, 1);
  const sectionTitle = removed.sectionTitle || removed.sourceSectionTitle || '失败实验库';
  const subsectionTitle = removed.subsectionTitle || removed.sourceSubsectionTitle || '未关联小节';
  const recycleItem = {
    id: removed.id,
    type: 'failure-record',
    title: removed.expTitle || removed.title || '未命名失败记录',
    sourceSectionId: '',
    sourceSectionTitle: `${sectionTitle} / ${subsectionTitle}`,
    sourceIndex,
    deletedAt: Number(options.now || Date.now()),
    payload: clone(removed)
  };
  data.recycleBin = Array.isArray(data.recycleBin) ? data.recycleBin : [];
  data.recycleBin.push(recycleItem);
  return recycleItem;
}

export function updateFailureRecordField(data, failureId, field, value, options = {}) {
  const editableFields = new Set(['expTitle', 'date', 'conditions', 'yield', 'reason']);
  if (!editableFields.has(field)) return null;
  const item = (data.failureLibrary || []).find((record) => record.id === failureId);
  if (!item) return null;
  const nextValue = String(value || '').trim();
  item[field] = nextValue;
  if (field === 'expTitle') item.title = nextValue;
  if (field === 'reason') {
    item.failureReason = stripHtml(nextValue).trim();
    item.troubleshooting = nextValue;
  }
  item.updatedAt = Number(options.now || Date.now());

  const sectionId = item.sectionId || item.sourceSectionId;
  const subsectionId = item.subId || item.sourceSubsectionId;
  const experimentId = item.expId || item.experimentId;
  const section = (data.sections || []).find((candidate) => candidate.id === sectionId);
  const subsection = (section?.subsections || []).find((candidate) => candidate.id === subsectionId);
  const experiment = (subsection?.experiments || []).find((candidate) => candidate.id === experimentId);
  if (experiment && subsection) {
    if (field === 'expTitle') experiment.title = nextValue;
    if (field === 'date') experiment.date = nextValue;
    if (field === 'conditions') experiment.conditions = nextValue;
    if (field === 'yield') experiment.yield = nextValue;
    if (field === 'reason') {
      experiment.failureReason = nextValue;
      experiment.troubleshooting = nextValue;
    }
    experiment.result = 'failed';
    experiment.updatedAt = item.updatedAt;
    subsection.updatedAt = item.updatedAt;
    if (section) section.updatedAt = item.updatedAt;
  }
  return { record: item, experiment: experiment || null };
}

export function saveScheduleEvent(data, input = {}, options = {}) {
  const schedule = getSectionByKind(data, 'schedule');
  const date = String(input.date || '').trim();
  const text = String(input.text || '').trim();
  if (!schedule || !date || !text) return null;
  const now = Number(options.now || Date.now());
  const existing = input.id ? schedule.events.find((event) => event.id === input.id) : null;
  if (existing) {
    existing.date = date;
    existing.text = text;
    existing.done = Boolean(input.done);
    existing.directionId = String(input.directionId || '');
    existing.updatedAt = now;
    schedule.updatedAt = now;
    return existing;
  }
  const event = {
    id: createId('evt'),
    date,
    text,
    done: Boolean(input.done),
    directionId: String(input.directionId || ''),
    createdAt: now,
    updatedAt: now
  };
  schedule.events.unshift(event);
  schedule.updatedAt = now;
  return event;
}

function diarySectionKind(kind) {
  return kind === 'literature' || kind === 'literature-diary' ? 'literature-diary' : 'experiment-diary';
}

export function collectDiaryDateEntries(data, kind, date) {
  const section = getSectionByKind(data, diarySectionKind(kind));
  return (section?.entries || [])
    .filter((entry) => entry.date === date)
    .slice()
    .sort((a, b) => Number(b.createdAt || 0) - Number(a.createdAt || 0));
}

export function createDiaryEntry(data, kind, date = todayIso(), options = {}) {
  const sectionKind = diarySectionKind(kind);
  const section = getSectionByKind(data, sectionKind);
  if (!section) return null;
  const literature = sectionKind === 'literature-diary';
  const now = Number(options.now) || Date.now();
  const title = literature ? '文献记录' : '实验记录';
  const entry = {
    id: options.id || createId(literature ? 'lday' : 'eday'),
    date: String(date || todayIso()).slice(0, 10),
    title,
    directionId: String(options.directionId || ''),
    summary: literature ? undefined : '',
    content: literature ? undefined : '<p>记录实验条件、现象、结论或下一步。</p>',
    note: literature ? '<p>记录核心结论、方法、疑问或可引用句子。</p>' : undefined,
    doi: literature ? '' : undefined,
    createdAt: now,
    updatedAt: now
  };
  section.entries.unshift(entry);
  section.updatedAt = now;
  addRecentEdit(data, section.title, title, entry.date);
  return entry;
}

export function updateDiaryEntry(data, kind, entryId, patch = {}, options = {}) {
  const sectionKind = diarySectionKind(kind);
  const section = getSectionByKind(data, sectionKind);
  const entry = section?.entries?.find((item) => item.id === entryId);
  if (!entry) return null;
  const allowed = sectionKind === 'literature-diary'
    ? ['date', 'title', 'doi', 'note', 'directionId']
    : ['date', 'title', 'summary', 'content', 'directionId'];
  for (const key of allowed) {
    if (Object.hasOwn(patch, key)) entry[key] = patch[key];
  }
  const now = Number(options.now) || Date.now();
  entry.updatedAt = now;
  section.updatedAt = now;
  return entry;
}

export function saveProgressEntry(data, input = {}, options = {}) {
  const section = getSectionByKind(data, 'progress-hub');
  const date = String(input.date || todayIso()).slice(0, 10);
  const title = String(input.title || '').trim();
  if (!section || !date || !title) return null;
  section.entries = Array.isArray(section.entries) ? section.entries : [];
  const now = Number(options.now) || Date.now();
  const status = PROGRESS_STATUSES.includes(input.status) ? input.status : '待开始';
  const existing = input.id ? section.entries.find((item) => item.id === input.id) : null;
  if (existing) {
    Object.assign(existing, { date, title, content: String(input.content || ''), status, directionId: String(input.directionId || ''), updatedAt: now });
    section.updatedAt = now;
    return existing;
  }
  const entry = { id: input.id || options.id || createId('progress'), date, title, content: String(input.content || ''), status, directionId: String(input.directionId || ''), createdAt: now, updatedAt: now };
  section.entries.unshift(entry);
  section.updatedAt = now;
  addRecentEdit(data, '科研进度', title, date);
  return entry;
}

export function deleteProgressEntry(data, entryId, options = {}) {
  const section = getSectionByKind(data, 'progress-hub');
  const index = section?.entries?.findIndex((item) => item.id === entryId) ?? -1;
  if (index < 0) return null;
  const [removed] = section.entries.splice(index, 1);
  data.recycleBin = Array.isArray(data.recycleBin) ? data.recycleBin : [];
  data.recycleBin.unshift({ id: removed.id, type: 'progress-entry', title: removed.title || '未命名进度', sourceSectionId: section.id, sourceSectionTitle: section.title, sourceIndex: index, deletedAt: Number(options.now) || Date.now(), payload: clone(removed) });
  section.updatedAt = Date.now();
  return removed;
}

export function clearDirectionBindings(data, directionId) {
  let count = 0;
  const clear = (items = []) => items.forEach((item) => {
    if (item.directionId === directionId) { item.directionId = ''; item.updatedAt = Date.now(); count += 1; }
  });
  clear(getSectionByKind(data, 'schedule')?.events);
  clear(getSectionByKind(data, 'experiment-diary')?.entries);
  clear(getSectionByKind(data, 'literature-diary')?.entries);
  clear(getSectionByKind(data, 'progress-hub')?.entries);
  return count;
}

export function collectDirectionActivity(data, directionId, options = {}) {
  const type = options.type || 'all';
  const items = [];
  const add = (item) => { if (type === 'all' || type === item.type) items.push(item); };
  for (const event of getSectionByKind(data, 'schedule')?.events || []) if (event.directionId === directionId) add({ ...event, type: 'schedule', title: event.text || '未命名日程', preview: event.done ? '已完成' : '待完成', sourceSectionId: 'section-schedule' });
  for (const entry of getSectionByKind(data, 'experiment-diary')?.entries || []) if (entry.directionId === directionId) add({ ...entry, type: 'experiment-diary', preview: stripHtml(entry.summary || entry.content || ''), sourceSectionId: 'section-experiment-diary' });
  for (const entry of getSectionByKind(data, 'literature-diary')?.entries || []) if (entry.directionId === directionId) add({ ...entry, type: 'literature-diary', preview: `${entry.doi || ''} ${stripHtml(entry.note || '')}`.trim(), sourceSectionId: 'section-literature-diary' });
  for (const entry of getSectionByKind(data, 'progress-hub')?.entries || []) if (entry.directionId === directionId) add({ ...entry, type: 'progress-entry', preview: stripHtml(entry.content || ''), sourceSectionId: 'section-progress' });
  return items.sort((a, b) => String(b.date || '').localeCompare(String(a.date || '')) || Number(b.updatedAt || 0) - Number(a.updatedAt || 0));
}

export function addQuickCapture(data, capture) {
  const date = capture.date || todayIso();
  const title = String(capture.title || '').trim() || '快速记录';
  const content = String(capture.content || '').trim();
  const now = Date.now();
  if (capture.type === 'schedule') {
    const schedule = getSectionByKind(data, 'schedule');
    saveScheduleEvent(data, { date, text: content ? `${title}：${content}` : title, directionId: capture.directionId || '' }, { now });
    addRecentEdit(data, '日程', title, date);
    return schedule;
  }
  if (capture.type === 'experiment') {
    const section = getSectionByKind(data, 'experiment-diary');
    section.entries.unshift({ id: createId('eday'), date, title, directionId: capture.directionId || '', summary: '', content: plainTextToHtml(content), createdAt: now, updatedAt: now });
    section.updatedAt = now;
    addRecentEdit(data, '实验日记', title, date);
    return section;
  }
  if (capture.type === 'literature') {
    const section = getSectionByKind(data, 'literature-diary');
    section.entries.unshift({ id: createId('lday'), date, title, directionId: capture.directionId || '', doi: String(capture.doi || '').trim(), note: plainTextToHtml(content), createdAt: now, updatedAt: now });
    section.updatedAt = now;
    addRecentEdit(data, '文献日记', title, date);
    return section;
  }
  const inspiration = getSectionByKind(data, 'inspiration');
  const subsection = inspiration.subsections.find((sub) => sub.type === 'text') || inspiration.subsections[0];
  if (isMarkdownDocument(subsection.content)) {
    const existing = extractMarkdownSource(subsection.content).trimEnd();
    const entry = [`### ${title}`, `*${date}*`, '', content].join('\n');
    subsection.content = serializeMarkdownDocument(`${existing}${existing ? '\n\n' : ''}${entry}`);
  } else {
    const html = `<div class="quick-capture-entry"><p><strong>${escapeHtml(title)}</strong><span class="quick-capture-entry-meta"> · ${escapeHtml(date)}</span></p>${plainTextToHtml(content)}</div>`;
    subsection.content = `${subsection.content || ''}${html}`;
  }
  subsection.updatedAt = now;
  inspiration.updatedAt = now;
  addRecentEdit(data, '灵感', title, date);
  return inspiration;
}

export function addRecentEdit(data, type, title, date = todayIso()) {
  data.recentEdits = [
    { id: createId('edit'), type, title, date, updatedAt: Date.now() },
    ...(Array.isArray(data.recentEdits) ? data.recentEdits : [])
  ].slice(0, 30);
}

export function moveSectionToRecycleBin(data, sectionId, options = {}) {
  if (!Array.isArray(data.sections)) return null;
  const index = data.sections.findIndex((item) => item.id === sectionId);
  if (index < 0) return null;
  const section = data.sections[index];
  if (section.kind !== 'direction') return null;
  const [removed] = data.sections.splice(index, 1);
  const deletedAt = Number(options.now) || Date.now();
  data.recycleBin = Array.isArray(data.recycleBin) ? data.recycleBin : [];
  data.recycleBin.unshift({
    id: removed.id,
    type: 'section',
    title: removed.title,
    sourceSectionId: removed.id,
    sourceSectionTitle: '研究方向',
    sourceIndex: index,
    deletedAt,
    payload: clone(removed)
  });
  addRecentEdit(data, '删除研究方向', removed.title, todayIso(new Date(deletedAt)));
  return removed;
}

export function moveSubsectionToRecycleBin(data, sectionId, subsectionId, options = {}) {
  const section = data.sections?.find((item) => item.id === sectionId);
  if (!section || !Array.isArray(section.subsections)) return null;
  const index = section.subsections.findIndex((item) => item.id === subsectionId);
  if (index < 0) return null;
  const [removed] = section.subsections.splice(index, 1);
  section.recycleBin = Array.isArray(section.recycleBin) ? section.recycleBin : [];
  section.recycleBin.unshift({
    id: removed.id,
    type: 'subsection',
    title: removed.title,
    deletedAt: Number(options.now) || Date.now(),
    payload: clone(removed)
  });
  section.updatedAt = Number(options.now) || Date.now();
  return removed;
}

export function moveDiaryEntryToRecycleBin(data, sectionId, entryId, options = {}) {
  const section = data.sections?.find((item) => item.id === sectionId);
  if (!section || !Array.isArray(section.entries)) return null;
  const index = section.entries.findIndex((item) => item.id === entryId);
  if (index < 0) return null;
  const [removed] = section.entries.splice(index, 1);
  data.recycleBin = Array.isArray(data.recycleBin) ? data.recycleBin : [];
  data.recycleBin.unshift({
    id: removed.id,
    type: `${section.kind || section.type || 'diary'}-entry`,
    title: removed.title,
    sourceSectionId: section.id,
    sourceSectionTitle: section.title,
    deletedAt: Number(options.now) || Date.now(),
    payload: clone(removed)
  });
  section.updatedAt = Number(options.now) || Date.now();
  return removed;
}

export function moveScheduleEventToRecycleBin(data, eventId, options = {}) {
  const section = getSectionByKind(data, 'schedule');
  if (!section || !Array.isArray(section.events)) return null;
  const index = section.events.findIndex((item) => item.id === eventId);
  if (index < 0) return null;
  const [removed] = section.events.splice(index, 1);
  data.recycleBin = Array.isArray(data.recycleBin) ? data.recycleBin : [];
  data.recycleBin.unshift({
    id: removed.id,
    type: 'schedule-entry',
    title: removed.text || '日程任务',
    sourceSectionId: section.id,
    sourceSectionTitle: section.title,
    sourceIndex: index,
    deletedAt: Number(options.now) || Date.now(),
    payload: clone(removed)
  });
  section.updatedAt = Number(options.now) || Date.now();
  return removed;
}

export function moveExperimentToRecycleBin(data, subsectionId, experimentId, options = {}) {
  for (const section of data.sections || []) {
    const subsection = (section.subsections || []).find((item) => item.id === subsectionId);
    if (!subsection || !Array.isArray(subsection.experiments)) continue;
    const index = subsection.experiments.findIndex((item) => item.id === experimentId);
    if (index < 0) return null;
    const [removed] = subsection.experiments.splice(index, 1);
    data.recycleBin = Array.isArray(data.recycleBin) ? data.recycleBin : [];
    data.recycleBin.unshift({
      id: removed.id,
      type: 'experiment',
      title: removed.title || '实验记录',
      sourceSectionId: section.id,
      sourceSectionTitle: section.title,
      sourceSubsectionId: subsection.id,
      sourceSubsectionTitle: subsection.title,
      sourceIndex: index,
      deletedAt: Number(options.now) || Date.now(),
      payload: clone(removed)
    });
    subsection.updatedAt = Number(options.now) || Date.now();
    return removed;
  }
  return null;
}

export function moveLiteraturePaperToRecycleBin(data, sectionId, subsectionId, categoryId, paperId, options = {}) {
  const section = (data.sections || []).find((item) => item.id === sectionId);
  const subsection = (section?.subsections || []).find((item) => item.id === subsectionId && item.type === 'literature');
  const category = (subsection?.categories || []).find((item) => item.id === categoryId);
  if (!section || !subsection || !category || !Array.isArray(category.papers)) return null;
  const index = category.papers.findIndex((item) => item.id === paperId);
  if (index < 0) return null;
  const [removed] = category.papers.splice(index, 1);
  const now = Number(options.now) || Date.now();
  data.recycleBin = Array.isArray(data.recycleBin) ? data.recycleBin : [];
  data.recycleBin.unshift({
    id: removed.id,
    type: 'paper',
    title: stripHtml(removed.title || '') || removed.doi || '未命名文献',
    sourceSectionId: section.id,
    sourceSectionTitle: section.title,
    sourceSubsectionId: subsection.id,
    sourceSubsectionTitle: subsection.title,
    sourceCategoryId: category.id,
    sourceCategoryTitle: category.name,
    sourceIndex: index,
    deletedAt: now,
    payload: clone(removed)
  });
  subsection.updatedAt = now;
  section.updatedAt = now;
  return removed;
}

export function movePaperLibraryItemToRecycleBin(data, paperId, options = {}) {
  data.paperLibrary = Array.isArray(data.paperLibrary) ? data.paperLibrary : [];
  const index = data.paperLibrary.findIndex((item) => item.id === paperId);
  if (index < 0) return null;
  const [removed] = data.paperLibrary.splice(index, 1);
  data.recycleBin = Array.isArray(data.recycleBin) ? data.recycleBin : [];
  data.recycleBin.unshift({
    id: removed.id,
    type: 'paper-library-item',
    title: stripHtml(removed.title || '') || removed.doi || '未命名文献',
    sourceSectionId: '',
    sourceSectionTitle: '文献库 / DOI 抓取',
    sourceIndex: index,
    deletedAt: Number(options.now) || Date.now(),
    payload: clone(removed)
  });
  return removed;
}

export function getDashboardStats(data) {
  const schedule = getSectionByKind(data, 'schedule');
  const today = todayIso();
  const weekEnd = new Date();
  weekEnd.setDate(weekEnd.getDate() + 7);
  const events = schedule?.events || [];
  const directions = getDirectionSections(data);
  let experiments = 0;
  let papers = 0;
  for (const section of data.sections) {
    for (const subsection of section.subsections || []) {
      if (subsection.type === 'experiment') experiments += subsection.experiments?.length || 0;
      if (subsection.type === 'literature') {
        for (const category of subsection.categories || []) papers += category.papers?.length || 0;
      }
    }
  }
  experiments += getSectionByKind(data, 'experiment-diary')?.entries?.length || 0;
  papers += getSectionByKind(data, 'literature-diary')?.entries?.length || 0;
  return {
    todayTasks: events.filter((event) => event.date === today && !event.done).length,
    weekTasks: events.filter((event) => !event.done && event.date >= today && event.date <= formatDate(weekEnd)).length,
    overdue: events.filter((event) => !event.done && event.date < today).length,
    directions: directions.length,
    experiments,
    papers,
    recentEdits: data.recentEdits || []
  };
}

function datePlusDays(value, days) {
  const date = new Date(`${String(value || todayIso()).slice(0, 10)}T12:00:00`);
  date.setDate(date.getDate() + days);
  return formatDate(date);
}

function newestFirst(a, b) {
  const dateOrder = String(b.date || '').localeCompare(String(a.date || ''));
  if (dateOrder) return dateOrder;
  return Number(b.updatedAt || b.createdAt || 0) - Number(a.updatedAt || a.createdAt || 0);
}

export function buildWorkspaceOverview(data, options = {}) {
  const today = String(options.today || todayIso()).slice(0, 10);
  const limit = Math.max(1, Number(options.limit) || 6);
  const weekEnd = datePlusDays(today, 7);
  const schedule = getSectionByKind(data, 'schedule');
  const events = clone(schedule?.events || []).sort((a, b) => String(a.date).localeCompare(String(b.date)));
  const experiments = [];
  const literature = [];

  const experimentDiary = getSectionByKind(data, 'experiment-diary');
  for (const entry of experimentDiary?.entries || []) {
    experiments.push({
      id: entry.id,
      date: entry.date,
      title: entry.title || '实验日记',
      summary: entry.summary || stripHtml(entry.content || '').slice(0, 120),
      result: entry.result || 'recorded',
      source: '实验日记',
      sectionId: experimentDiary.id,
      updatedAt: entry.updatedAt || entry.createdAt || 0
    });
  }

  const literatureDiary = getSectionByKind(data, 'literature-diary');
  for (const entry of literatureDiary?.entries || []) {
    literature.push({
      id: entry.id,
      date: entry.date,
      title: entry.title || '文献日记',
      detail: entry.doi || stripHtml(entry.note || '').slice(0, 120),
      source: '文献日记',
      sectionId: literatureDiary.id,
      updatedAt: entry.updatedAt || entry.createdAt || 0
    });
  }

  for (const section of data.sections || []) {
    for (const subsection of section.subsections || []) {
      for (const experiment of subsection.experiments || []) {
        experiments.push({
          id: experiment.id,
          date: experiment.date || formatDate(new Date(experiment.updatedAt || experiment.createdAt || Date.now())),
          title: experiment.title || '实验记录',
          summary: experiment.summary || stripHtml(experiment.stageConclusion || experiment.content || '').slice(0, 120),
          result: experiment.result || 'pending',
          source: `${section.title} / ${subsection.title}`,
          sectionId: section.id,
          subsectionId: subsection.id,
          updatedAt: experiment.updatedAt || experiment.createdAt || subsection.updatedAt || 0
        });
      }
      for (const category of subsection.categories || []) {
        for (const paper of category.papers || []) {
          literature.push({
            id: paper.id,
            date: paper.readDate || paper.date || formatDate(new Date(paper.updatedAt || paper.createdAt || subsection.updatedAt || Date.now())),
            title: paper.title || paper.doi || '论文记录',
            detail: paper.doi || paper.abstract || stripHtml(paper.note || '').slice(0, 120),
            source: `${section.title} / ${subsection.title}`,
            sectionId: section.id,
            subsectionId: subsection.id,
            updatedAt: paper.updatedAt || paper.createdAt || subsection.updatedAt || 0
          });
        }
      }
    }
  }

  experiments.sort(newestFirst);
  literature.sort(newestFirst);
  const completedTasks = events.filter((event) => event.done).length;
  const experimentStatus = {
    success: experiments.filter((item) => item.result === 'success').length,
    failed: experiments.filter((item) => item.result === 'failed').length,
    pending: experiments.filter((item) => !['success', 'failed', 'recorded'].includes(item.result)).length
  };
  return {
    today,
    weekEnd,
    tasks: {
      total: events.length,
      completed: completedTasks,
      completionPercent: events.length ? Math.round((completedTasks / events.length) * 100) : 0,
      today: events.filter((event) => event.date === today),
      overdue: events.filter((event) => !event.done && event.date < today),
      upcoming: events.filter((event) => !event.done && event.date > today && event.date <= weekEnd).slice(0, limit)
    },
    experimentTotal: experiments.length,
    experimentStatus,
    literatureTotal: literature.length,
    experiments: experiments.slice(0, limit),
    literature: literature.slice(0, limit),
    activity: clone(data.recentEdits || []).sort(newestFirst).slice(0, Math.max(limit, 12))
  };
}

export function getTodayWrapUpData(data, options = {}) {
  const today = String(options.today || todayIso()).slice(0, 10);
  const schedule = getSectionByKind(data, 'schedule');
  const experimentDiary = getSectionByKind(data, 'experiment-diary');
  const literatureDiary = getSectionByKind(data, 'literature-diary');
  const newestUpdatedFirst = (a, b) => Number(b.updatedAt || b.createdAt || 0) - Number(a.updatedAt || a.createdAt || 0);
  const events = (schedule?.events || []).filter((item) => item?.date === today);
  return {
    today,
    scheduleId: schedule?.id || '',
    experimentDiaryId: experimentDiary?.id || '',
    literatureDiaryId: literatureDiary?.id || '',
    completedEvents: clone(events.filter((item) => item.done).sort(newestUpdatedFirst)),
    pendingEvents: clone(events.filter((item) => !item.done).sort(newestUpdatedFirst)),
    experiments: clone((experimentDiary?.entries || []).filter((item) => item?.date === today).sort(newestUpdatedFirst)),
    literature: clone((literatureDiary?.entries || []).filter((item) => item?.date === today).sort(newestUpdatedFirst)),
    note: stripHtml(schedule?.diaryNote || '').replace(/\n{3,}/g, '\n\n').trim(),
    noteUpdatedAt: Number(schedule?.updatedAt || 0)
  };
}

export function buildTodayWrapUpSummary(data, options = {}) {
  const wrapUp = options.wrapUp || getTodayWrapUpData(data, options);
  const lines = [`${wrapUp.today} 今日收工`, ''];
  if (wrapUp.completedEvents.length) {
    lines.push(`已完成任务（${wrapUp.completedEvents.length}）`);
    wrapUp.completedEvents.forEach((item) => lines.push(`- ${String(item.text || '未命名任务').trim() || '未命名任务'}`));
  } else lines.push('已完成任务：今天还没有勾选完成的任务');
  lines.push('');
  if (wrapUp.experiments.length) {
    lines.push(`今日实验（${wrapUp.experiments.length}）`);
    wrapUp.experiments.forEach((item) => lines.push(`- ${String(item.title || '未命名实验').trim() || '未命名实验'}`));
  } else lines.push('今日实验：还没有实验记录');
  lines.push('');
  if (wrapUp.literature.length) {
    lines.push(`今日阅读（${wrapUp.literature.length}）`);
    wrapUp.literature.forEach((item) => lines.push(`- ${String(item.title || '未命名文献').trim() || '未命名文献'}`));
  } else lines.push('今日阅读：还没有阅读记录');
  lines.push('', '今日小结', wrapUp.note || '今天的小结还没补，建议先写一句今天最重要的结论。', '');
  lines.push(wrapUp.pendingEvents.length
    ? `明日开工提醒：今天还有 ${wrapUp.pendingEvents.length} 项未完成任务，可以先确定明天的第一件事。`
    : '明日开工提醒：今天的任务已经清空，可以直接安排明天的重点。');
  return lines.join('\n');
}

export const SEARCH_TYPE_OPTIONS = [
  ['all', '全部类型'], ['text', '文本'], ['flow', '流程'], ['table', '表格'], ['draft', '草稿小节'],
  ['experiment', '实验'], ['literature', '方向文献'], ['failure', '失败实验'], ['schedule', '日程'],
  ['schedule-note', '日程日记'], ['experiment-diary', '实验日记'], ['literature-diary', '文献日记'], ['progress-entry', '进度记录'], ['paper-library', '文献库']
];

function searchRecordDate(value) {
  const timestamp = Number(value || 0);
  if (!timestamp) return '';
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? '' : formatDate(date);
}

export function collectGlobalSearchRecords(data) {
  const records = [];
  for (const section of data.sections || []) {
    if (section.kind === 'schedule') {
      const note = stripHtml(section.diaryNote || '').trim();
      if (note) records.push({ id: `${section.id}-note`, type: 'schedule-note', sectionId: section.id, title: '科研日记小框', preview: note, date: searchRecordDate(section.updatedAt), sectionTitle: section.title, subsectionTitle: '科研日记小框' });
      for (const event of section.events || []) records.push({ id: event.id, type: 'schedule', sectionId: section.id, eventId: event.id, directionId: event.directionId || '', directionTitle: getDirectionTitle(data, event.directionId), title: event.text || '未命名日程', preview: `日程事件：${event.text || ''}`, date: event.date || '', sectionTitle: section.title, subsectionTitle: '' });
      continue;
    }
    if (section.kind === 'experiment-diary' || section.kind === 'literature-diary') {
      const type = section.kind;
      for (const entry of section.entries || []) records.push({
        id: entry.id, type, sectionId: section.id, entryId: entry.id,
        title: entry.title || (type === 'experiment-diary' ? '未命名实验' : '未命名文献'),
        preview: type === 'experiment-diary' ? stripHtml(entry.content || entry.summary || '') : `${normalizeDoi(entry.doi || '')} ${stripHtml(entry.note || entry.content || '')}`.trim(),
        date: entry.date || '', directionId: entry.directionId || '', directionTitle: getDirectionTitle(data, entry.directionId), sectionTitle: section.title, subsectionTitle: entry.date || ''
      });
      continue;
    }
    if (section.kind === 'progress-hub') {
      for (const entry of section.entries || []) records.push({
        id: entry.id, entryId: entry.id, type: 'progress-entry', sectionId: section.id,
        title: entry.title || '未命名进度', preview: `${entry.status || ''} ${stripHtml(entry.content || '')}`.trim(), date: entry.date || '',
        directionId: entry.directionId || '', directionTitle: getDirectionTitle(data, entry.directionId), sectionTitle: section.title, subsectionTitle: entry.status || ''
      });
    }
    for (const subsection of section.subsections || []) {
      const directionId = section.kind === 'direction' ? section.id : '';
      const base = { sectionId: section.id, subId: subsection.id, directionId, directionTitle: directionId ? section.title : '', sectionTitle: section.title, subsectionTitle: subsection.title };
      const date = searchRecordDate(subsection.updatedAt);
      if (subsection.type === 'text') records.push({ ...base, id: subsection.id, type: 'text', title: subsection.title, preview: stripHtml(subsection.content || ''), date });
      if (subsection.type === 'flow') records.push({ ...base, id: subsection.id, type: 'flow', title: subsection.title, preview: (subsection.flowSteps || []).map((item) => stripHtml(item.text || item.content || '')).join(' > '), date });
      if (subsection.type === 'table') records.push({ ...base, id: subsection.id, type: 'table', title: subsection.title, preview: `${(subsection.tableHeaders || []).join(' / ')} ${(subsection.tableRows || []).flat().map(stripHtml).join(' ')}`.trim(), date });
      if (subsection.type === 'draft') {
        const draft = normalizeDraftState(subsection.draftState || subsection.draft || {});
        records.push({ ...base, id: subsection.id, type: 'draft', title: subsection.title, preview: `手写 ${draft.strokes.length} 笔 · 当前缩放 ${Math.round((draft.view.scale || 1) * 100)}%`, date });
      }
      if (subsection.type === 'experiment') {
        for (const experiment of subsection.experiments || []) {
          records.push({ ...base, id: experiment.id, experimentId: experiment.id, type: 'experiment', title: experiment.title || '未命名实验', preview: `${experiment.code || ''} ${experiment.conditions || ''} ${stripHtml(experiment.content || '')}`.trim(), date: experiment.date || date });
          const troubleshooting = stripHtml(experiment.troubleshooting || '').trim();
          const conclusion = stripHtml(experiment.stageConclusion || '').trim();
          if (troubleshooting) records.push({ ...base, id: `${experiment.id}-troubleshooting`, experimentId: experiment.id, type: 'text', title: `${experiment.title || '实验'} / 问题与排查`, preview: troubleshooting, date: experiment.date || date });
          if (conclusion) records.push({ ...base, id: `${experiment.id}-conclusion`, experimentId: experiment.id, type: 'text', title: `${experiment.title || '实验'} / 阶段结论`, preview: conclusion, date: experiment.date || date });
        }
      }
      if (subsection.type === 'literature') {
        for (const category of subsection.categories || []) for (const paper of category.papers || []) records.push({
          ...base, id: paper.id, paperId: paper.id, categoryId: category.id, type: 'literature', title: stripHtml(paper.title || paper.doi || '未命名文献'),
          preview: `${paper.authors || ''} ${paper.journal || ''} ${paper.doi || ''} ${paper.abstractEn || paper.abstract || ''} ${paper.abstractZh || ''} ${stripHtml(paper.note || '')}`.trim(),
          date: paper.date || paper.readDate || date, subsectionTitle: `${subsection.title} / ${category.name || '未命名分类'}`
        });
      }
    }
  }
  for (const item of data.failureLibrary || []) records.push({
    id: item.id, type: 'failure', sectionId: item.sectionId || item.sourceSectionId || '', subId: item.subId || item.sourceSubsectionId || '', failureId: item.id,
    title: item.expTitle || item.title || '未命名失败实验', preview: `${stripHtml(item.reason || item.failureReason || '')} ${item.conditions || ''}`.trim(),
    date: item.date || searchRecordDate(item.updatedAt || item.savedAt), sectionTitle: item.sectionTitle || item.sourceSectionTitle || '未关联方向', subsectionTitle: item.subsectionTitle || item.sourceSubsectionTitle || '未关联小节'
  });
  for (const paper of data.paperLibrary || []) records.push({
    id: paper.id, paperId: paper.id, type: 'paper-library', sectionId: '', title: stripHtml(paper.title || paper.doi || '未命名文献'),
    preview: `${paper.authors || ''} ${paper.journal || ''} ${paper.doi || ''} ${paper.abstractEn || paper.abstract || ''} ${paper.abstractZh || ''} ${stripHtml(paper.note || '')}`.trim(),
    date: searchRecordDate(paper.updatedAt || paper.createdAt), sectionTitle: '文献库', subsectionTitle: 'DOI 抓取'
  });
  return records;
}

export function filterGlobalSearchRecords(records, filters = {}) {
  const keyword = String(filters.keyword || '').trim().toLowerCase();
  const type = String(filters.type || 'all');
  const dateFrom = String(filters.dateFrom || '').slice(0, 10);
  const dateTo = String(filters.dateTo || '').slice(0, 10);
  const directionId = String(filters.directionId || '');
  const limit = Math.max(1, Number(filters.limit) || 100);
  return (records || []).filter((record) => {
    if (type !== 'all' && record.type !== type) return false;
    if (!matchesDirection(record, directionId)) return false;
    if ((dateFrom || dateTo) && !record.date) return false;
    if (dateFrom && record.date < dateFrom) return false;
    if (dateTo && record.date > dateTo) return false;
    if (!keyword) return true;
    return `${record.title || ''} ${record.preview || ''} ${record.sectionTitle || ''} ${record.subsectionTitle || ''}`.toLowerCase().includes(keyword);
  }).slice(0, limit);
}

export function collectOverallProgressItems(data, limit = 120) {
  const items = [];
  for (const section of getDirectionSections(data)) {
    for (const subsection of section.subsections || []) {
      if (subsection.type !== 'experiment') continue;
      for (const experiment of subsection.experiments || []) {
        const date = String(experiment.date || '').slice(0, 10);
        if (!date) continue;
        const status = experiment.result === 'success' ? '成功' : experiment.result === 'failed' ? '失败' : '未标记';
        const summary = [];
        if (experiment.conditions) summary.push(`条件：${experiment.conditions}`);
        if (experiment.yield !== undefined && experiment.yield !== null && String(experiment.yield).trim()) summary.push(`收率：${experiment.yield}%`);
        if (experiment.selectivity) summary.push(`选择性：${experiment.selectivity}`);
        const fallback = stripHtml(experiment.content || '').replace(/\s+/g, ' ').trim();
        items.push({
          id: `experiment-${section.id}-${subsection.id}-${experiment.id}`,
          kind: 'experiment',
          sectionId: section.id,
          subId: subsection.id,
          experimentId: experiment.id,
          date,
          title: experiment.title || '未命名实验',
          sectionTitle: section.title || '未命名方向',
          subTitle: subsection.title || '实验记录',
          status,
          summary: summary.join(' | ') || (fallback.length > 80 ? `${fallback.slice(0, 80)}...` : fallback)
        });
      }
    }
  }
  const schedule = getSectionByKind(data, 'schedule');
  for (const event of schedule?.events || []) {
    const date = String(event.date || '').slice(0, 10);
    if (!date) continue;
    items.push({
      id: `schedule-${event.id}`,
      kind: 'schedule',
      sectionId: schedule.id,
      eventId: event.id,
      date,
      title: event.text || '未命名日程',
      sectionTitle: '日程规划',
      subTitle: '任务安排',
      status: event.done ? '已完成' : '待推进',
      summary: event.done ? '来自日历待办 · 已完成' : '来自日历待办'
    });
  }
  for (const entry of getSectionByKind(data, 'progress-hub')?.entries || []) {
    items.push({
      id: `progress-${entry.id}`, kind: 'progress-entry', sectionId: 'section-progress', entryId: entry.id,
      date: entry.date, title: entry.title || '未命名进度', sectionTitle: getDirectionTitle(data, entry.directionId),
      subTitle: '手写进度', status: entry.status || '待开始', summary: stripHtml(entry.content || ''), directionId: entry.directionId || ''
    });
  }
  return items.sort((a, b) => b.date.localeCompare(a.date) || a.kind.localeCompare(b.kind)).slice(0, Math.max(1, Number(limit) || 120));
}

export function buildProgressOverview(data, options = {}) {
  const workspace = buildWorkspaceOverview(data, { ...options, limit: Math.max(8, Number(options.limit) || 8) });
  const directions = getDirectionSections(data).map((section) => {
    const experiments = (section.subsections || []).flatMap((subsection) => subsection.experiments || []);
    const papers = (section.subsections || []).flatMap((subsection) => (subsection.categories || []).flatMap((category) => category.papers || []));
    return {
      id: section.id,
      title: section.title,
      subsectionCount: section.subsections?.length || 0,
      experimentCount: experiments.length,
      successCount: experiments.filter((item) => item.result === 'success').length,
      failedCount: experiments.filter((item) => item.result === 'failed').length,
      paperCount: papers.length,
      updatedAt: section.updatedAt || 0
    };
  });
  const timeline = collectOverallProgressItems(data, options.timelineLimit || 120);
  return {
    taskCompletionPercent: workspace.tasks.completionPercent,
    taskTotal: workspace.tasks.total,
    taskCompleted: workspace.tasks.completed,
    taskPending: workspace.tasks.total - workspace.tasks.completed,
    experimentTotal: workspace.experimentTotal,
    experimentSuccess: workspace.experimentStatus.success,
    experimentFailed: workspace.experimentStatus.failed,
    literatureTotal: workspace.literatureTotal,
    directions,
    milestones: [...workspace.tasks.today, ...workspace.tasks.upcoming].slice(0, 8),
    activity: workspace.activity,
    timeline,
    timelineExperimentCount: timeline.filter((item) => item.kind === 'experiment').length,
    timelineScheduleCount: timeline.filter((item) => item.kind === 'schedule').length,
    timelineSuccessCount: timeline.filter((item) => item.kind === 'experiment' && item.status === '成功').length,
    timelineFailedCount: timeline.filter((item) => item.kind === 'experiment' && item.status === '失败').length
  };
}

function localDateFromIso(value) {
  const date = new Date(`${String(value || '').slice(0, 10)}T12:00:00`);
  return Number.isNaN(date.getTime()) ? new Date() : date;
}

export function getWeekRange(referenceDate = todayIso()) {
  const reference = localDateFromIso(referenceDate);
  const day = reference.getDay();
  const mondayOffset = day === 0 ? -6 : 1 - day;
  const start = new Date(reference);
  start.setDate(reference.getDate() + mondayOffset);
  const end = new Date(start);
  end.setDate(start.getDate() + 6);
  return { startDate: formatDate(start), endDate: formatDate(end) };
}

function isDateInRange(value, startDate, endDate) {
  const date = String(value || '').slice(0, 10);
  return Boolean(date && date >= startDate && date <= endDate);
}

function weeklyReportMarkdown(report) {
  const lines = [
    '# 科研周报',
    '',
    `周期：${report.startDate} 至 ${report.endDate}`,
    '',
    '## 日程完成情况',
    '',
    `- 总任务：${report.tasks.total}`,
    `- 已完成：${report.tasks.completed}`,
    `- 待完成：${report.tasks.pending}`,
    ''
  ];
  for (const item of report.tasks.items) lines.push(`- [${item.done ? 'x' : ' '}] ${item.date} [${item.directionTitle}] ${item.text}`);
  lines.push('', '## 实验进展', '');
  if (report.experiments.length) {
    for (const item of report.experiments) lines.push(`- ${item.date} [${item.directionTitle || '未分类'}] ${item.title}${item.summary ? `：${item.summary}` : ''}`);
  } else lines.push('- 本周暂无实验记录');
  lines.push('', '## 文献阅读', '');
  if (report.literature.length) {
    for (const item of report.literature) lines.push(`- ${item.date} [${item.directionTitle || '未分类'}] ${item.title}${item.doi ? `（DOI: ${item.doi}）` : ''}`);
  } else lines.push('- 本周暂无文献记录');
  lines.push('', '## 项目进度', '');
  if (report.progress.length) for (const item of report.progress) lines.push(`- ${item.date} [${item.directionTitle}] ${item.title}（${item.status}）${item.content ? `：${stripHtml(item.content)}` : ''}`);
  else lines.push('- 本周暂无手写进度记录');
  lines.push('', '## 失败与复盘', '');
  if (report.failures.length) {
    for (const item of report.failures) lines.push(`- ${item.date} ${item.title}${item.failureReason ? `：${item.failureReason}` : ''}`);
  } else lines.push('- 本周暂无失败记录');
  return `${lines.join('\n').trim()}\n`;
}

export function buildWeeklyReport(data, options = {}) {
  const { startDate, endDate } = getWeekRange(options.referenceDate || todayIso());
  const schedule = getSectionByKind(data, 'schedule');
  const tasks = (schedule?.events || [])
    .filter((item) => isDateInRange(item.date, startDate, endDate))
    .sort((a, b) => String(a.date).localeCompare(String(b.date)));
  for (const item of tasks) item.directionTitle = getDirectionTitle(data, item.directionId);
  const experiments = [];
  const experimentDiary = getSectionByKind(data, 'experiment-diary');
  for (const entry of experimentDiary?.entries || []) {
    if (!isDateInRange(entry.date, startDate, endDate)) continue;
    experiments.push({
      id: entry.id,
      date: entry.date,
      title: entry.title || '实验日记',
      summary: entry.summary || stripHtml(entry.content || ''),
      source: '实验日记'
      , directionTitle: getDirectionTitle(data, entry.directionId)
    });
  }
  const literature = [];
  const literatureDiary = getSectionByKind(data, 'literature-diary');
  for (const entry of literatureDiary?.entries || []) {
    if (!isDateInRange(entry.date, startDate, endDate)) continue;
    literature.push({
      id: entry.id,
      date: entry.date,
      title: entry.title || '文献日记',
      doi: entry.doi || '',
      summary: stripHtml(entry.note || ''),
      source: '文献日记'
      , directionTitle: getDirectionTitle(data, entry.directionId)
    });
  }
  for (const section of data.sections || []) {
    for (const subsection of section.subsections || []) {
      for (const experiment of subsection.experiments || []) {
        if (!isDateInRange(experiment.date, startDate, endDate)) continue;
        experiments.push({
          id: experiment.id,
          date: experiment.date,
          title: experiment.title || '实验记录',
          summary: experiment.summary || experiment.status || stripHtml(experiment.content || ''),
          source: `${section.title} / ${subsection.title}`
        });
      }
      for (const category of subsection.categories || []) {
        for (const paper of category.papers || []) {
          const date = paper.readDate || paper.date || (paper.createdAt ? formatDate(new Date(paper.createdAt)) : '');
          if (!isDateInRange(date, startDate, endDate)) continue;
          literature.push({
            id: paper.id,
            date,
            title: paper.title || paper.doi || '论文记录',
            doi: paper.doi || '',
            summary: paper.abstract || stripHtml(paper.note || ''),
            source: `${section.title} / ${subsection.title} / ${category.name}`
          });
        }
      }
    }
  }
  experiments.sort((a, b) => String(a.date).localeCompare(String(b.date)));
  literature.sort((a, b) => String(a.date).localeCompare(String(b.date)));
  const failures = (data.failureLibrary || [])
    .filter((item) => isDateInRange(item.date, startDate, endDate))
    .sort((a, b) => String(a.date).localeCompare(String(b.date)));
  const progress = (getSectionByKind(data, 'progress-hub')?.entries || []).filter((item) => isDateInRange(item.date, startDate, endDate)).map((item) => ({ ...clone(item), directionTitle: getDirectionTitle(data, item.directionId) }));
  const report = {
    startDate,
    endDate,
    tasks: {
      total: tasks.length,
      completed: tasks.filter((item) => item.done).length,
      pending: tasks.filter((item) => !item.done).length,
      items: clone(tasks)
    },
    experiments,
    literature,
    progress,
    failures: clone(failures),
    recentEdits: (data.recentEdits || []).filter((item) => isDateInRange(item.date, startDate, endDate))
  };
  report.markdown = weeklyReportMarkdown(report);
  return report;
}

function rounded(value, digits = 6) {
  const factor = 10 ** digits;
  return Math.round((value + Number.EPSILON) * factor) / factor;
}

export function calculateDilution(input = {}) {
  const stock = Number(input.stockConcentration);
  const target = Number(input.targetConcentration);
  const volume = Number(input.targetVolume);
  if (!(stock > 0) || !(target > 0) || !(volume > 0)) return { ok: false, error: '请输入大于 0 的浓度和体积' };
  if (target > stock) return { ok: false, error: '目标浓度不能高于储备液浓度' };
  const stockVolume = target * volume / stock;
  return {
    ok: true,
    stockVolume: rounded(stockVolume),
    solventVolume: rounded(volume - stockVolume)
  };
}

export function calculateSolutionMass(input = {}) {
  const molarity = Number(input.molarity);
  const volumeMl = Number(input.volumeMl);
  const molecularWeight = Number(input.molecularWeight);
  if (!(molarity > 0) || !(volumeMl > 0) || !(molecularWeight > 0)) return { ok: false, error: '请输入大于 0 的浓度、体积和分子量' };
  return {
    ok: true,
    massGrams: rounded(molarity * (volumeMl / 1000) * molecularWeight)
  };
}

export function calculateCentrifuge(input = {}) {
  const radiusCm = Number(input.radiusCm);
  if (!(radiusCm > 0)) return { ok: false, error: '请输入大于 0 的转子半径' };
  if (input.mode === 'rcf-to-rpm') {
    const rcf = Number(input.rcf);
    if (!(rcf > 0)) return { ok: false, error: '请输入大于 0 的相对离心力' };
    return { ok: true, rpm: rounded(Math.sqrt(rcf / (1.118e-5 * radiusCm)), 3) };
  }
  const rpm = Number(input.rpm);
  if (!(rpm > 0)) return { ok: false, error: '请输入大于 0 的转速' };
  return { ok: true, rcf: rounded(1.118e-5 * radiusCm * rpm ** 2, 3) };
}

export function exportMarkdown(data) {
  const lines = ['# 科研日记', ''];
  for (const section of data.sections) {
    lines.push(`## ${section.title}`, '');
    if (section.kind === 'schedule') {
      for (const event of section.events || []) lines.push(`- [${event.done ? 'x' : ' '}] ${event.date} ${event.text}（研究方向：${getDirectionTitle(data, event.directionId)}）`);
      lines.push('');
      continue;
    }
    if (section.kind?.includes('diary')) {
      for (const entry of section.entries || []) lines.push(`- ${entry.date} [${getDirectionTitle(data, entry.directionId)}] ${entry.title}`);
      lines.push('');
      continue;
    }
    if (section.kind === 'progress-hub') {
      for (const entry of section.entries || []) lines.push(`- ${entry.date} [${getDirectionTitle(data, entry.directionId)}] ${entry.title}（${entry.status}）${entry.content ? `：${stripHtml(entry.content)}` : ''}`);
      lines.push('');
    }
    for (const subsection of section.subsections || []) {
      const document = subsection.content || subsection.note || '';
      lines.push(`### ${subsection.title}`, isMarkdownDocument(document) ? extractMarkdownSource(document) : stripHtml(document), '');
    }
  }
  return lines.join('\n');
}

export function buildResearchCopyText(data, options = {}) {
  const generatedAt = Number(options.generatedAt || Date.now());
  return [
    '科研日记研究文本',
    `生成时间：${new Date(generatedAt).toISOString()}`,
    '',
    exportMarkdown(data)
  ].join('\n');
}

export function buildResearchCopyJson(data, options = {}) {
  const generatedAt = Number(options.generatedAt || Date.now());
  return {
    schema: 'keyandiary-research-copy-v1',
    generatedAt,
    markdown: exportMarkdown(data),
    data: clone(data)
  };
}

export function buildLocalSnapshotExport(data, options = {}) {
  const createdAt = Number(options.generatedAt || options.createdAt || Date.now());
  const id = options.id || `snapshot-${createdAt}`;
  return {
    schema: 'keyandiary-local-snapshot-v1',
    id,
    label: `科研日记本地快照 ${new Date(createdAt).toISOString()}`,
    createdAt,
    app: 'keyandiary-local-replica',
    version: data.version || DATA_VERSION,
    data: clone(data)
  };
}

export function exportReportHtml(data, options = {}) {
  const format = options.format || 'word';
  const title = escapeHtml(options.title || '科研日记');
  const isPrintPreview = format === 'pdf';
  const body = [];
  for (const section of data.sections || []) {
    body.push(`<section class="report-section"><h2>${escapeHtml(section.title)}</h2>`);
    if (section.kind === 'schedule') {
      body.push('<ul>');
      for (const event of section.events || []) body.push(`<li>${event.done ? '[x]' : '[ ]'} ${escapeHtml(event.date || '')} [${escapeHtml(getDirectionTitle(data, event.directionId))}] ${escapeHtml(event.text || '')}</li>`);
      body.push('</ul>');
    } else if (section.kind === 'experiment-diary' || section.kind === 'literature-diary') {
      for (const entry of section.entries || []) {
        body.push(`<article><h3>${escapeHtml(entry.title || '未命名记录')}</h3><p>${escapeHtml(entry.date || '')} · ${escapeHtml(getDirectionTitle(data, entry.directionId))}</p>${renderMathHtmlForExport(renderEditorDocument(entry.content || entry.note || ''))}</article>`);
      }
    } else {
      if (section.kind === 'progress-hub') for (const entry of section.entries || []) body.push(`<article><h3>${escapeHtml(entry.title || '未命名进度')}</h3><p>${escapeHtml(entry.date || '')} · ${escapeHtml(getDirectionTitle(data, entry.directionId))} · ${escapeHtml(entry.status || '待开始')}</p><p>${escapeHtml(stripHtml(entry.content || ''))}</p></article>`);
      for (const subsection of section.subsections || []) {
        body.push(`<article><h3>${escapeHtml(subsection.title || '未命名小节')}</h3>`);
        if (subsection.content) body.push(renderMathHtmlForExport(renderEditorDocument(subsection.content)));
        if (subsection.flowSteps) for (const step of subsection.flowSteps) body.push(`<h4>${escapeHtml(step.title)}</h4>${renderMathHtmlForExport(renderEditorDocument(step.text || ''))}`);
        if (subsection.categories) {
          for (const category of subsection.categories) {
            body.push(`<h4>${escapeHtml(category.name)}</h4><ul>`);
            for (const paper of category.papers || []) body.push(`<li>${escapeHtml(paper.title || '')}${paper.doi ? ` DOI: ${escapeHtml(paper.doi)}` : ''}</li>`);
            body.push('</ul>');
          }
        }
        if (subsection.experiments) {
          for (const exp of subsection.experiments) body.push(`<h4>${escapeHtml(exp.title || '')}</h4><p>${escapeHtml(exp.date || '')} · ${escapeHtml(exp.result || '')}</p>${renderMathHtmlForExport(renderEditorDocument(exp.content || ''))}${renderMathHtmlForExport(renderEditorDocument(exp.troubleshooting || ''))}${renderMathHtmlForExport(renderEditorDocument(exp.stageConclusion || ''))}`);
        }
        body.push('</article>');
      }
    }
    body.push('</section>');
  }
  const slideCss = format === 'ppt'
    ? '.report-section{page-break-after:always;min-height:520pt;padding:36pt;}'
    : '.report-section{page-break-inside:avoid;margin-bottom:24pt;}';
  const printToolbar = isPrintPreview
    ? '<div class="print-preview-toolbar"><strong>打印预览</strong><span>检查内容后，可打印或另存为 PDF。</span><div><button type="button" onclick="window.print()">打印 / 另存为 PDF</button><button type="button" class="secondary" onclick="window.close()">关闭预览</button></div></div>'
    : '';
  return `<!doctype html>
<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word">
<head>
<meta charset="utf-8">
<title>${title}</title>
<style>
*{box-sizing:border-box;}body{max-width:960px;margin:0 auto;padding:32px;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif;line-height:1.65;color:#111827;overflow-wrap:anywhere;}
h1,h2,h3{color:#0f172a;} table{border-collapse:collapse;width:100%;} td,th{border:1px solid #d1d5db;padding:6pt;}
p{mso-margin-top-alt:auto;mso-margin-bottom-alt:auto;}img{display:block;max-width:100%;height:auto;}pre{max-width:100%;white-space:pre-wrap;overflow-wrap:anywhere;} ${slideCss}
.print-preview-toolbar{position:sticky;top:0;z-index:10;display:flex;align-items:center;gap:12px;margin:0 0 24px;border:1px solid #cbd5e1;background:#fff;padding:10px 12px;box-shadow:0 8px 20px rgba(15,23,42,.08);}
.print-preview-toolbar strong{color:#0f172a;}.print-preview-toolbar span{flex:1;color:#64748b;font-size:12px;}.print-preview-toolbar div{display:flex;gap:8px;}.print-preview-toolbar button{border:1px solid #1d4ed8;background:#1d4ed8;color:#fff;padding:8px 12px;font:inherit;font-size:12px;font-weight:700;cursor:pointer;}.print-preview-toolbar button.secondary{border-color:#cbd5e1;background:#fff;color:#334155;}
@media print{.print-preview-toolbar{display:none!important;}body{max-width:none;margin:0;padding:0;}a{color:inherit;text-decoration:none;}.report-section{break-inside:auto;}}
</style>
</head>
<body>${printToolbar}<h1>${title}</h1>${body.join('\n')}</body></html>`;
}

function escapeBibField(value = '') {
  return String(value).replace(/[{}]/g, '').trim();
}

function bibKeyFor(item) {
  const firstAuthor = String(item.authors || item.author || 'researcher')
    .split(/\s+and\s+|,|；|;/i)[0]
    .trim();
  const authorParts = firstAuthor.split(/\s+/).filter(Boolean);
  const chineseSurnamePinyin = new Set(['chen', 'li', 'wang', 'zhang', 'liu', 'yang', 'huang', 'zhao', 'wu', 'zhou', 'xu', 'sun', 'ma', 'zhu', 'hu', 'guo', 'he', 'gao', 'lin', 'luo']);
  const firstToken = (authorParts[0] || '').toLowerCase();
  const author = authorParts.length === 2 && chineseSurnamePinyin.has(firstToken)
    ? authorParts[0]
    : (authorParts.pop() || 'researcher');
  const year = String(item.year || item.date || 'n.d.').match(/\d{4}/)?.[0] || 'nodate';
  const titleWord = String(item.title || 'note').toLowerCase().match(/[a-z0-9]+|[\u4e00-\u9fa5]+/)?.[0] || 'note';
  return `${author.toLowerCase().replace(/[^a-z0-9]+/g, '')}${year}${titleWord.replace(/[^a-z0-9\u4e00-\u9fa5]+/g, '')}`;
}

export function exportBibTeX(data) {
  const items = [];
  for (const section of data.sections || []) {
    for (const subsection of section.subsections || []) {
      for (const category of subsection.categories || []) {
        for (const paper of category.papers || []) items.push({ ...paper, sectionTitle: section.title, categoryName: category.name });
      }
    }
    if (section.kind === 'literature-diary' || section.type === 'literature-diary') {
      for (const entry of section.entries || []) items.push({ ...entry, sectionTitle: section.title });
    }
  }
  for (const paper of data.paperLibrary || []) items.push(paper);

  const used = new Map();
  return items
    .filter((item) => item.title || item.doi)
    .map((item) => {
      const baseKey = bibKeyFor(item);
      const count = used.get(baseKey) || 0;
      used.set(baseKey, count + 1);
      const key = count ? `${baseKey}${count + 1}` : baseKey;
      const fields = [
        ['title', item.title],
        ['author', item.authors || item.author],
        ['journal', item.journal || item.publication],
        ['year', item.year || String(item.date || '').slice(0, 4)],
        ['doi', item.doi],
        ['note', item.note ? stripHtml(item.note) : item.categoryName || item.sectionTitle]
      ].filter(([, value]) => String(value || '').trim());
      return [
        `@article{${key},`,
        ...fields.map(([field, value]) => `  ${field} = {${escapeBibField(value)}},`),
        '}'
      ].join('\n');
    })
    .join('\n\n');
}

export function addPaperToLibrary(data, paper = {}, options = {}) {
  data.paperLibrary ??= [];
  const now = Number(options.now || Date.now());
  const item = {
    id: paper.id || createId('paper-library'),
    title: String(paper.title || '').trim() || '未命名论文',
    authors: String(paper.authors || paper.author || '').trim(),
    journal: String(paper.journal || paper.publication || '').trim(),
    year: String(paper.year || '').trim(),
    doi: normalizeDoi(paper.doi || ''),
    abstract: paper.abstract || paper.abstractEn || '',
    abstractEn: paper.abstractEn || paper.abstract || '',
    abstractZh: paper.abstractZh || '',
    note: paper.note || '',
    expanded: paper.expanded !== false,
    createdAt: Number(paper.createdAt || now),
    updatedAt: now
  };
  data.paperLibrary.unshift(item);
  return item;
}

export function updatePaperLibraryEntry(data, paperId, patch = {}, options = {}) {
  const item = (data.paperLibrary || []).find((paper) => paper.id === paperId);
  if (!item) return null;
  Object.assign(item, patch, { updatedAt: Number(options.now || Date.now()) });
  return item;
}

export function normalizeDoi(value = '') {
  return String(value || '')
    .trim()
    .replace(/^doi:\s*/i, '')
    .replace(/^https?:\/\/(dx\.)?doi\.org\//i, '')
    .trim();
}

export function findDuplicatePaperDoiLocation(data, doi, skipPaperId = '') {
  const normalized = normalizeDoi(doi).toLowerCase();
  if (!normalized) return null;
  for (const paper of data?.paperLibrary || []) {
    if (skipPaperId && paper.id === skipPaperId) continue;
    if (normalizeDoi(paper.doi).toLowerCase() === normalized) return { source: 'paperLibrary', paperId: paper.id };
  }
  for (const section of data?.sections || []) {
    for (const subsection of section.subsections || []) {
      if (subsection.type !== 'literature') continue;
      for (const category of subsection.categories || []) {
        for (const paper of category.papers || []) {
          if (skipPaperId && paper.id === skipPaperId) continue;
          if (normalizeDoi(paper.doi).toLowerCase() === normalized) {
            return { source: 'sectionLiterature', sectionId: section.id, subId: subsection.id, catId: category.id, paperId: paper.id };
          }
        }
      }
    }
  }
  return null;
}

export function buildDoiMetadataRequest(doi) {
  const normalized = normalizeDoi(doi);
  if (!normalized) return null;
  return {
    kind: 'doi-metadata',
    method: 'GET',
    url: `https://api.crossref.org/works/${encodeURIComponent(normalized)}`,
    headers: { Accept: 'application/json' }
  };
}

export function parseCrossrefMetadata(payload, fallbackDoi = '') {
  const message = payload?.message || {};
  const authors = (message.author || [])
    .map((author) => [author.family, author.given].filter(Boolean).join(' '))
    .filter(Boolean)
    .join(', ');
  const abstractEn = stripHtml(message.abstract || '')
    .replace(/\s+/g, ' ')
    .replace(/\s+([,.;:!?])/g, '$1')
    .trim();
  const issuedParts = message.issued?.['date-parts']?.[0] || message.published?.['date-parts']?.[0] || [];
  return {
    doi: normalizeDoi(message.DOI || fallbackDoi),
    title: String(message.title?.[0] || '').trim(),
    authors,
    journal: String(message['container-title']?.[0] || '').trim(),
    year: issuedParts[0] ? String(issuedParts[0]) : '',
    abstract: abstractEn,
    abstractEn,
    abstractZh: ''
  };
}

export function collectLiteratureTargets(data) {
  const targets = [];
  for (const section of data?.sections || []) {
    if (section.kind === 'schedule' || section.type === 'schedule') continue;
    for (const subsection of section.subsections || []) {
      if (subsection.type !== 'literature') continue;
      for (const category of subsection.categories || []) {
        targets.push({
          value: `${section.id}::${subsection.id}::${category.id}`,
          label: `${section.title} / ${subsection.title} / ${category.name}`,
          sectionId: section.id,
          subId: subsection.id,
          catId: category.id
        });
      }
    }
  }
  return targets;
}

export function sendLibraryPaperToTarget(data, paperId, targetValue, options = {}) {
  const paper = (data?.paperLibrary || []).find((item) => item.id === paperId);
  if (!paper) return { ok: false, reason: 'paper-not-found' };
  const [sectionId, subId, catId] = String(targetValue || '').split('::');
  if (!sectionId || !subId || !catId) return { ok: false, reason: 'target-required' };
  const section = (data.sections || []).find((item) => item.id === sectionId);
  const subsection = section?.subsections?.find((item) => item.id === subId && item.type === 'literature');
  const category = subsection?.categories?.find((item) => item.id === catId);
  if (!section || !subsection || !category) return { ok: false, reason: 'target-not-found' };
  category.papers ??= [];
  const title = stripHtml(paper.title || '').replace(/\s+/g, ' ').trim();
  const doi = normalizeDoi(paper.doi || '');
  const duplicate = category.papers.find((item) =>
    stripHtml(item.title || '').replace(/\s+/g, ' ').trim() === title && normalizeDoi(item.doi || '') === doi
  );
  if (duplicate) return { ok: false, reason: 'duplicate', paper: duplicate, section, subsection, category };
  const abstractEn = paper.abstractEn || paper.abstract || '';
  const inserted = {
    id: options.id || createId('paper'),
    title: paper.title || '未命名文献',
    authors: paper.authors || '',
    journal: paper.journal || '',
    year: paper.year || '',
    doi,
    note: paper.note || '',
    abstract: abstractEn,
    abstractEn,
    abstractZh: abstractEn ? (paper.abstractZh || '') : '',
    expanded: false,
    createdAt: Number(options.now) || Date.now(),
    updatedAt: Number(options.now) || Date.now()
  };
  category.papers.unshift(inserted);
  subsection.updatedAt = inserted.updatedAt;
  section.updatedAt = inserted.updatedAt;
  return { ok: true, paper: inserted, section, subsection, category };
}

function decodeAbstractEntities(value = '') {
  return String(value || '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&#(\d+);/g, (_, code) => String.fromCodePoint(Number(code) || 32));
}

export function normalizeAbstractText(value = '') {
  const cleaned = String(value || '')
    .replace(/<\/?jats:[^>]*>/gi, ' ')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/p>/gi, '\n')
    .replace(/<[^>]+>/g, ' ');
  return decodeAbstractEntities(cleaned)
    .replace(/^\s*abstract\s*[:：]?\s*/i, '')
    .replace(/^\s*摘要\s*[:：]?\s*/, '')
    .replace(/\u00a0/g, ' ')
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n[ \t]+/g, '\n')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .replace(/\s+([,.;:!?])/g, '$1')
    .trim();
}

export function looksLikeRealAbstract(value = '', title = '') {
  const plain = normalizeAbstractText(value).replace(/\s+/g, ' ').trim();
  if (plain.length < 45 || plain.split(/\s+/).filter(Boolean).length < 10) return false;
  const normalizedTitle = String(title || '').replace(/\s+/g, ' ').trim().toLowerCase();
  if (normalizedTitle && plain.toLowerCase() === normalizedTitle) return false;
  if (/^(doi|author|authors|journal|published)\s*[:：]/i.test(plain)) return false;
  if (/^https?:\/\//i.test(plain)) return false;
  return true;
}

export function pickBestAbstractCandidate(candidates = [], title = '') {
  return candidates
    .map(normalizeAbstractText)
    .filter((candidate) => looksLikeRealAbstract(candidate, title))
    .sort((left, right) => right.length - left.length)[0] || '';
}

export function decodeOpenAlexInvertedIndex(index) {
  if (!index || typeof index !== 'object') return '';
  const words = [];
  for (const [word, positions] of Object.entries(index)) {
    for (const position of positions || []) if (Number.isInteger(position) && position >= 0) words[position] = word;
  }
  return words.map((word) => word || '').join(' ').replace(/\s+([,.;:!?])/g, '$1').replace(/\s{2,}/g, ' ').trim();
}

export function buildAbstractSourceRequests(doi) {
  const normalized = normalizeDoi(doi);
  if (!normalized) return [];
  return [
    {
      source: 'openalex',
      plan: { method: 'GET', url: `https://api.openalex.org/works/https://doi.org/${encodeURIComponent(normalized)}`, headers: { Accept: 'application/json' }, timeoutMs: 7000 }
    },
    {
      source: 'semantic-scholar',
      plan: { method: 'GET', url: `https://api.semanticscholar.org/graph/v1/paper/DOI:${encodeURIComponent(normalized)}?fields=abstract`, headers: { Accept: 'application/json' }, timeoutMs: 7000 }
    },
    {
      source: 'europe-pmc',
      plan: { method: 'GET', url: `https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=${encodeURIComponent(`DOI:"${normalized}"`)}&format=json&pageSize=1`, headers: { Accept: 'application/json' }, timeoutMs: 7000 }
    }
  ];
}

export function parseAbstractSourceResponse(source, payload) {
  if (source === 'openalex') return decodeOpenAlexInvertedIndex(payload?.abstract_inverted_index);
  if (source === 'semantic-scholar') return normalizeAbstractText(payload?.abstract || '');
  if (source === 'europe-pmc') return normalizeAbstractText(payload?.resultList?.result?.[0]?.abstractText || '');
  return '';
}

export function splitTextForTranslation(value, maxLength = 1200) {
  const source = String(value || '').replace(/\r/g, '').trim();
  if (!source) return [];
  const breakCharacters = ['\n', '。', '！', '？', ';', '；', '.', '!', '?', ','];
  const chunks = [];
  let cursor = 0;
  while (cursor < source.length) {
    let end = Math.min(cursor + maxLength, source.length);
    if (end < source.length) {
      const windowText = source.slice(cursor, end);
      let bestOffset = -1;
      for (const character of breakCharacters) bestOffset = Math.max(bestOffset, windowText.lastIndexOf(character));
      if (bestOffset > Math.floor(maxLength * 0.45)) end = cursor + bestOffset + 1;
    }
    const chunk = source.slice(cursor, end).trim();
    if (chunk) chunks.push(chunk);
    cursor = end;
  }
  return chunks;
}

export function buildTranslationRequests(value) {
  const source = String(value || '').trim();
  if (!source) return [];
  const query = encodeURIComponent(source);
  return [
    {
      source: 'google',
      plan: { method: 'GET', url: `https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=zh-CN&dt=t&q=${query}`, headers: { Accept: 'application/json' }, timeoutMs: 5000 }
    },
    {
      source: 'mymemory',
      plan: { method: 'GET', url: `https://api.mymemory.translated.net/get?q=${query}&langpair=en|zh-CN`, headers: { Accept: 'application/json' }, timeoutMs: 5000 }
    }
  ];
}

export function parseTranslationResponse(source, payload) {
  if (source === 'google') {
    return Array.isArray(payload?.[0]) ? payload[0].map((part) => part?.[0] || '').join('').trim() : '';
  }
  if (source === 'mymemory') return String(payload?.responseData?.translatedText || '').trim();
  return '';
}

export function isUsefulTranslation(translated, source) {
  const normalizedTranslation = String(translated || '').replace(/\s+/g, ' ').trim().toLowerCase();
  const normalizedSource = String(source || '').replace(/\s+/g, ' ').trim().toLowerCase();
  return Boolean(normalizedTranslation && normalizedTranslation !== normalizedSource);
}

export function deletePaperFromLibrary(data, paperId) {
  data.paperLibrary ??= [];
  const index = data.paperLibrary.findIndex((paper) => paper.id === paperId);
  if (index < 0) return null;
  return data.paperLibrary.splice(index, 1)[0];
}

export function normalizeProfile(profile = {}) {
  return {
    displayName: String(profile.displayName || profile.name || '本地科研用户').trim() || '本地科研用户',
    institution: String(profile.institution || profile.lab || '').trim(),
    email: String(profile.email || '').trim(),
    avatar: typeof profile.avatar === 'string' && profile.avatar.startsWith('data:image/') ? profile.avatar : '',
    bio: String(profile.bio || '').trim(),
    updatedAt: Number(profile.updatedAt) || Date.now()
  };
}

export function collectRecycleBin(data) {
  const topLevel = (Array.isArray(data.recycleBin) ? data.recycleBin : []).map((item) => ({
    ...item,
    sourceSectionId: item.sourceSectionId || '',
    sourceSectionTitle: item.sourceSectionTitle || '全局回收站'
  }));
  const nested = [];
  for (const section of data.sections || []) {
    for (const item of section.recycleBin || []) {
      nested.push({
        ...item,
        sourceSectionId: section.id,
        sourceSectionTitle: section.title
      });
    }
  }
  return [...topLevel, ...nested].sort((a, b) => Number(a.deletedAt || 0) - Number(b.deletedAt || 0));
}

export function restoreLatestRecycleBinItem(data) {
  const latest = collectRecycleBin(data).reduce((selected, item) => {
    if (!selected) return item;
    return Number(item.deletedAt || 0) > Number(selected.deletedAt || 0) ? item : selected;
  }, null);
  if (!latest) return null;
  const restored = restoreRecycleItem(data, latest);
  return restored ? { item: latest, restored } : null;
}

export function restoreRecycleItem(data, recycleItem) {
  if (!recycleItem?.id || !recycleItem.payload) return null;
  const payload = clone(recycleItem.payload);

  const removeFromTopLevel = () => {
    data.recycleBin = (Array.isArray(data.recycleBin) ? data.recycleBin : []).filter((item) => item.id !== recycleItem.id);
  };
  const removeFromSectionBin = (section) => {
    section.recycleBin = (Array.isArray(section.recycleBin) ? section.recycleBin : []).filter((item) => item.id !== recycleItem.id);
  };

  if (recycleItem.type === 'subsection') {
    const section = (data.sections || []).find((item) => item.id === recycleItem.sourceSectionId)
      || (data.sections || []).find((item) => (item.recycleBin || []).some((trash) => trash.id === recycleItem.id));
    if (!section) return null;
    section.subsections = Array.isArray(section.subsections) ? section.subsections : [];
    if (!section.subsections.some((item) => item.id === payload.id)) section.subsections.push(payload);
    removeFromSectionBin(section);
    section.updatedAt = Date.now();
    return payload;
  }

  if (recycleItem.type === 'schedule-entry') {
    const section = (data.sections || []).find((item) => item.id === recycleItem.sourceSectionId)
      || getSectionByKind(data, 'schedule');
    if (!section) return null;
    section.events = Array.isArray(section.events) ? section.events : [];
    if (!section.events.some((item) => item.id === payload.id)) {
      const targetIndex = Math.min(section.events.length, Math.max(0, Number(recycleItem.sourceIndex) || 0));
      section.events.splice(targetIndex, 0, payload);
    }
    removeFromTopLevel();
    section.updatedAt = Date.now();
    return payload;
  }

  if (recycleItem.type === 'experiment') {
    const section = (data.sections || []).find((item) => item.id === recycleItem.sourceSectionId);
    const subsection = (section?.subsections || []).find((item) => item.id === recycleItem.sourceSubsectionId);
    if (!subsection) return null;
    subsection.experiments = Array.isArray(subsection.experiments) ? subsection.experiments : [];
    if (!subsection.experiments.some((item) => item.id === payload.id)) {
      const targetIndex = Math.min(subsection.experiments.length, Math.max(0, Number(recycleItem.sourceIndex) || 0));
      subsection.experiments.splice(targetIndex, 0, payload);
    }
    removeFromTopLevel();
    subsection.updatedAt = Date.now();
    return payload;
  }

  if (recycleItem.type === 'paper') {
    const section = (data.sections || []).find((item) => item.id === recycleItem.sourceSectionId);
    const subsection = (section?.subsections || []).find((item) => item.id === recycleItem.sourceSubsectionId && item.type === 'literature');
    const category = (subsection?.categories || []).find((item) => item.id === recycleItem.sourceCategoryId);
    if (!section || !subsection || !category) return null;
    category.papers = Array.isArray(category.papers) ? category.papers : [];
    if (!category.papers.some((item) => item.id === payload.id)) {
      const targetIndex = Math.min(category.papers.length, Math.max(0, Number(recycleItem.sourceIndex) || 0));
      category.papers.splice(targetIndex, 0, payload);
    }
    removeFromTopLevel();
    subsection.updatedAt = Date.now();
    section.updatedAt = Date.now();
    return payload;
  }

  if (recycleItem.type === 'paper-library-item') {
    data.paperLibrary = Array.isArray(data.paperLibrary) ? data.paperLibrary : [];
    if (!data.paperLibrary.some((item) => item.id === payload.id)) {
      const targetIndex = Math.min(data.paperLibrary.length, Math.max(0, Number(recycleItem.sourceIndex) || 0));
      data.paperLibrary.splice(targetIndex, 0, payload);
    }
    removeFromTopLevel();
    return payload;
  }

  if (recycleItem.type === 'failure-record') {
    data.failureLibrary = Array.isArray(data.failureLibrary) ? data.failureLibrary : [];
    if (!data.failureLibrary.some((item) => item.id === payload.id)) {
      const targetIndex = Math.min(data.failureLibrary.length, Math.max(0, Number(recycleItem.sourceIndex) || 0));
      data.failureLibrary.splice(targetIndex, 0, payload);
    }
    removeFromTopLevel();
    return payload;
  }

  if (String(recycleItem.type || '').endsWith('-entry')) {
    const section = (data.sections || []).find((item) => item.id === recycleItem.sourceSectionId);
    if (!section) return null;
    section.entries = Array.isArray(section.entries) ? section.entries : [];
    if (!section.entries.some((item) => item.id === payload.id)) {
      const targetIndex = Math.min(section.entries.length, Math.max(0, Number(recycleItem.sourceIndex) || 0));
      section.entries.splice(targetIndex, 0, payload);
    }
    removeFromTopLevel();
    section.updatedAt = Date.now();
    return payload;
  }

  if (recycleItem.type === 'section') {
    data.sections = Array.isArray(data.sections) ? data.sections : [];
    if (!data.sections.some((item) => item.id === payload.id)) {
      const targetIndex = Math.min(data.sections.length, Math.max(0, Number(recycleItem.sourceIndex) || 0));
      data.sections.splice(targetIndex, 0, payload);
    }
    removeFromTopLevel();
    return payload;
  }

  return null;
}

export function permanentlyDeleteRecycleItem(data, recycleItem) {
  if (!recycleItem?.id) return null;
  let removed = null;
  const sectionsToCheck = recycleItem.sourceSectionId
    ? (data.sections || []).filter((item) => item.id === recycleItem.sourceSectionId)
    : (data.sections || []);
  for (const section of sectionsToCheck) {
    if (!Array.isArray(section.recycleBin)) continue;
    const index = section.recycleBin.findIndex((item) => item.id === recycleItem.id);
    if (index >= 0) {
      [removed] = section.recycleBin.splice(index, 1);
      break;
    }
  }
  if (!removed && Array.isArray(data.recycleBin)) {
    const index = data.recycleBin.findIndex((item) => item.id === recycleItem.id);
    if (index >= 0) [removed] = data.recycleBin.splice(index, 1);
  }
  return removed;
}

function unwrapImportData(parsed) {
  if (parsed?.sections) return parsed;
  if (parsed?.data?.sections) return parsed.data;
  if (parsed?.payload?.data?.sections) return parsed.payload.data;
  if (parsed?.value?.data?.sections) return parsed.value.data;
  return parsed;
}

export function prepareImportPayload(raw) {
  try {
    const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
    const data = normalizeData(unwrapImportData(parsed));
    const summary = {
      sections: data.sections.length,
      scheduleEvents: getSectionByKind(data, 'schedule')?.events?.length || 0,
      experimentEntries: getSectionByKind(data, 'experiment-diary')?.entries?.length || 0,
      literatureEntries: getSectionByKind(data, 'literature-diary')?.entries?.length || 0,
      recycleItems: collectRecycleBin(data).length
    };
    return {
      ok: true,
      data,
      summary,
      confirmMessage: `导入将覆盖当前本地数据：${summary.sections} 个栏目、${summary.scheduleEvents} 条日程、${summary.experimentEntries + summary.literatureEntries} 条日记。是否继续？`
    };
  } catch (error) {
    return {
      ok: false,
      error: `JSON 导入失败：${error?.message || '无法解析'}`
    };
  }
}

export function collectLocalImportSnapshots(records = []) {
  const snapshots = [];
  for (const record of records) {
    if (!record?.key || typeof record.value !== 'string') continue;
    try {
      const parsed = JSON.parse(record.value);
      if (record.key === AUTO_BACKUPS_KEY && Array.isArray(parsed)) {
        for (const item of parsed) {
          if (!item?.data?.sections) continue;
          snapshots.push({
            id: item.id || `auto-${item.createdAt || snapshots.length}`,
            source: 'auto',
            label: `自动备份 ${item.createdAt ? new Date(item.createdAt).toLocaleString() : ''}`.trim(),
            createdAt: Number(item.createdAt || 0),
            raw: JSON.stringify(item)
          });
        }
      } else if (record.key.startsWith('academicResearchBackup-')) {
        const data = unwrapImportData(parsed);
        if (!data?.sections) continue;
        const createdAt = Number(record.key.replace('academicResearchBackup-', '')) || 0;
        snapshots.push({
          id: record.key,
          source: 'manual',
          label: `浏览器本地备份 ${createdAt ? new Date(createdAt).toLocaleString() : record.key}`,
          createdAt,
          raw: JSON.stringify(parsed)
        });
      }
    } catch {
      continue;
    }
  }
  return snapshots.sort((a, b) => b.createdAt - a.createdAt);
}

export function normalizeSupabaseConfig(config = {}) {
  const rawUrl = String(config.url || config.serverUrl || DEFAULT_SYNC_SERVER_URL).trim();
  const normalizedUrl = rawUrl.replace(/\/+$/, '') || DEFAULT_SYNC_SERVER_URL;
  const interval = Number(config.syncIntervalSec);
  return {
    url: normalizedUrl,
    anonKey: String(config.anonKey || '').trim(),
    email: String(config.email || '').trim(),
    autoSync: Boolean(config.autoSync),
    syncOnSave: Boolean(config.syncOnSave),
    syncIntervalSec: Math.min(120, Math.max(5, Number.isFinite(interval) ? interval : 10)),
    lastSyncAt: Number(config.lastSyncAt) || 0
  };
}

export function normalizeSupabaseSession(session = {}) {
  const token = String(session.token || session.accessToken || '').trim();
  const user = session.user && typeof session.user === 'object'
    ? {
      id: String(session.user.id || session.user.user_id || '').trim(),
      email: String(session.user.email || session.email || '').trim(),
      displayName: String(session.user.displayName || session.user.name || '').trim()
    }
    : {
      id: String(session.userId || '').trim(),
      email: String(session.email || '').trim(),
      displayName: String(session.displayName || '').trim()
    };
  const clientId = String(session.clientId || user.id || user.email || createId('client')).trim();
  return {
    token,
    user,
    clientId,
    expiresAt: Number(session.expiresAt || 0),
    isAuthenticated: Boolean(token && (user.email || user.id))
  };
}

export function normalizeSupabaseAuthResponse(response = {}, fallback = {}) {
  const source = response?.data && typeof response.data === 'object' ? response.data : response;
  const nestedSession = source?.session && typeof source.session === 'object' ? source.session : {};
  const user = source?.user || nestedSession.user || fallback.user || {};
  return normalizeSupabaseSession({
    token: source?.access_token || source?.accessToken || source?.token || nestedSession.access_token || nestedSession.accessToken || nestedSession.token || '',
    user: {
      ...user,
      email: user?.email || source?.email || fallback.email || ''
    },
    clientId: source?.clientId || source?.client_id || user?.id || user?.email || fallback.clientId || '',
    expiresAt: source?.expires_at || source?.expiresAt || nestedSession.expires_at || nestedSession.expiresAt || 0
  });
}

export function extractSupabaseSyncData(response = {}) {
  const candidates = [
    response?.payload?.data,
    response?.data?.payload?.data,
    response?.remote?.payload?.data,
    response?.cloud?.payload?.data,
    response?.data?.data,
    response?.remote?.data,
    response?.cloud?.data,
    response?.data
  ];
  return candidates.find((candidate) => candidate && Array.isArray(candidate.sections)) || null;
}

export function buildSupabaseAuthRequest(action, config = {}, credentials = {}) {
  const normalized = normalizeSupabaseConfig(config);
  const cleanAction = action === 'register' ? 'register' : action === 'logout' ? 'logout' : 'login';
  const body = cleanAction === 'logout'
    ? null
    : {
      email: String(credentials.email || normalized.email || '').trim(),
      password: String(credentials.password || '')
    };
  const headers = {
    'Content-Type': 'application/json',
    ...(normalized.anonKey ? { apikey: normalized.anonKey } : {}),
    ...(credentials.token ? { Authorization: `Bearer ${String(credentials.token).trim()}` } : {})
  };
  return {
    kind: 'auth',
    action: cleanAction,
    method: 'POST',
    url: `${normalized.url}/auth/${cleanAction}`,
    headers,
    body
  };
}

export function buildSupabaseSyncPayload(data, options = {}) {
  return {
    schema: 'research-diary-sync-v2',
    clientId: options.clientId || createId('client'),
    updatedAt: Number(options.updatedAt) || Date.now(),
    version: data.version || DATA_VERSION,
    data: clone(data)
  };
}

export function buildSupabaseSyncRequest(mode, data, config = {}, session = {}, options = {}) {
  const normalized = normalizeSupabaseConfig(config);
  const normalizedSession = normalizeSupabaseSession(session);
  const cleanMode = ['upload', 'download', 'bidirectional'].includes(mode) ? mode : 'bidirectional';
  const updatedAt = Number(options.updatedAt || (cleanMode === 'download' ? 0 : Date.now()));
  const cloudUpdatedAt = Number(options.cloudUpdatedAt || 0);
  const payload = buildSupabaseSyncPayload(data, {
    clientId: normalizedSession.clientId || normalized.email || undefined,
    updatedAt
  });
  const headers = {
    'Content-Type': 'application/json',
    ...(normalized.anonKey ? { apikey: normalized.anonKey } : {}),
    ...(normalizedSession.token ? { Authorization: `Bearer ${normalizedSession.token}` } : {})
  };
  return {
    kind: 'sync',
    mode: cleanMode,
    method: 'POST',
    url: `${normalized.url}/sync/${cleanMode}`,
    headers,
    body: {
      mode: cleanMode,
      clientId: payload.clientId,
      payload
    },
    conflict: cloudUpdatedAt > updatedAt ? 'cloud-newer' : updatedAt > cloudUpdatedAt ? 'local-newer' : 'none'
  };
}

export function buildCloudDriveSnapshot(data, options = {}) {
  return {
    schema: 'research-diary-cloud-drive-v1',
    updatedAt: Number(options.updatedAt) || Date.now(),
    version: data?.version || DATA_VERSION,
    data: clone(data)
  };
}

export function extractCloudDriveSnapshot(raw) {
  const parsed = typeof raw === 'string' ? JSON.parse(raw) : raw;
  const data = parsed?.schema === 'research-diary-cloud-drive-v1' ? parsed.data : parsed;
  if (!data || !Array.isArray(data.sections)) throw new Error('所选文件不是有效的科研日记同步快照');
  return { data: clone(data), updatedAt: Number(parsed?.updatedAt) || 0 };
}

export function classifyCloudDriveSnapshotConflict(remoteUpdatedAt, baselineUpdatedAt, remotePresent = Number(remoteUpdatedAt) > 0) {
  const remote = Math.max(0, Number(remoteUpdatedAt) || 0);
  const baseline = Math.max(0, Number(baselineUpdatedAt) || 0);
  return {
    remoteUpdatedAt: remote,
    baselineUpdatedAt: baseline,
    hasRemoteSnapshot: Boolean(remotePresent),
    requiresConfirmation: Boolean(remotePresent) && (baseline === 0 || remote > baseline)
  };
}

export function buildFormulaHtml(formula, options = {}) {
  const raw = String(formula || '').trim();
  if (!raw) return '';
  const safeFormula = escapeHtml(raw);
  const display = Boolean(options.display);
  const delimiter = display ? '$$' : '$';
  const className = display ? 'math-formula block-formula' : 'math-formula inline-formula';
  return `<span class="${className}" data-formula="${safeFormula}" data-display="${display ? 'true' : 'false'}" contenteditable="false">${delimiter}${safeFormula}${delimiter}</span>`;
}

export function clampFloatingControlPosition(position = {}, viewport = {}) {
  const width = Math.max(0, Number(viewport.width) || 390);
  const height = Math.max(0, Number(viewport.height) || 844);
  const capsuleWidth = Math.max(1, Number(viewport.controlWidth ?? viewport.capsuleWidth) || 64);
  const capsuleHeight = Math.max(1, Number(viewport.controlHeight ?? viewport.capsuleHeight) || 64);
  const margin = Math.max(0, Number(viewport.margin) || 12);
  const maxX = Math.max(margin, width - capsuleWidth - margin);
  const maxY = Math.max(margin, height - capsuleHeight - margin);
  const x = Math.min(maxX, Math.max(margin, Number(position.x) || margin));
  const y = Math.min(maxY, Math.max(margin, Number(position.y) || maxY));
  return { x: Math.round(x), y: Math.round(y) };
}

export function clampMobileQuickbarPosition(position = {}, viewport = {}) {
  return clampFloatingControlPosition(position, viewport);
}

export function buildEditableImageBlock({ source, alt = '插图', caption = '', width = 720 } = {}) {
  if (!source) return '';
  const safeWidth = Math.min(1200, Math.max(160, Number(width) || 720));
  const safeCaption = String(caption || '').trim();
  return [
    `<figure class="editable-image-block" data-image-block="1" style="max-width:100%;width:${safeWidth}px">`,
    `<img class="editable-image-preview" src="${escapeHtml(source)}" alt="${escapeHtml(alt)}" loading="lazy">`,
    '<figcaption class="editable-image-caption">',
    safeCaption ? escapeHtml(safeCaption) : escapeHtml(alt),
    '</figcaption>',
    '<div class="editable-image-actions" contenteditable="false">',
    '<button type="button" class="editable-image-action tool" data-image-action="preview">预览</button>',
    '<button type="button" class="editable-image-action tool" data-image-action="replace">替换</button>',
    '<button type="button" class="editable-image-action tool" data-image-action="narrower">缩小</button>',
    '<button type="button" class="editable-image-action tool" data-image-action="wider">放大</button>',
    '<button type="button" class="editable-image-action tool" data-image-action="edit-caption">标题</button>',
    '<button type="button" class="editable-image-action tool" data-image-action="annotate">标注</button>',
    '<button type="button" class="editable-image-action danger" data-image-action="delete">删除</button>',
    '</div>',
    '<span class="editable-image-resize-handle" contenteditable="false" aria-hidden="true"></span>',
    '</figure>'
  ].join('');
}

export function buildAnnotatedImageDataUrl({ source, width = 960, height = 640, annotations = [] } = {}) {
  if (!source) return '';
  const safeWidth = Math.min(2400, Math.max(32, Number(width) || 960));
  const safeHeight = Math.min(2400, Math.max(32, Number(height) || 640));
  const items = (Array.isArray(annotations) ? annotations : []).slice(0, 24).map((annotation, index) => {
    const x = Math.min(safeWidth - 8, Math.max(8, Number(annotation.x) || 24));
    const y = Math.min(safeHeight - 8, Math.max(24, Number(annotation.y) || 32));
    const text = escapeHtml(annotation.text || `标注 ${index + 1}`);
    const color = /^#[0-9a-f]{3,8}$/i.test(annotation.color || '') ? annotation.color : '#ef4444';
    return [
      `<g class="annotation" transform="translate(${x} ${y})">`,
      `<rect x="-8" y="-22" width="${Math.max(64, text.length * 14)}" height="28" rx="8" fill="white" stroke="${color}" stroke-width="3" opacity="0.92"/>`,
      `<circle cx="0" cy="0" r="5" fill="${color}"/>`,
      `<path d="M0 0 L14 -12" stroke="${color}" stroke-width="3" stroke-linecap="round"/>`,
      `<text x="18" y="-5" fill="${color}" font-size="18" font-weight="700" font-family="Arial, sans-serif">${text}</text>`,
      '</g>'
    ].join('');
  }).join('');
  const svg = [
    `<svg xmlns="http://www.w3.org/2000/svg" width="${safeWidth}" height="${safeHeight}" viewBox="0 0 ${safeWidth} ${safeHeight}">`,
    `<rect width="100%" height="100%" fill="white"/>`,
    `<image href="${escapeHtml(source)}" x="0" y="0" width="${safeWidth}" height="${safeHeight}" preserveAspectRatio="xMidYMid meet"/>`,
    items,
    '</svg>'
  ].join('');
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

export function calculateInsertedImageSize(naturalWidth, naturalHeight, options = {}) {
  const maxWidth = Math.min(1600, Math.max(120, Number(options.maxWidth) || 640));
  const sourceWidth = Math.max(1, Number(naturalWidth) || maxWidth);
  const sourceHeight = Math.max(1, Number(naturalHeight) || Math.round(sourceWidth * 0.75));
  const width = Math.min(maxWidth, sourceWidth);
  return {
    width: Math.round(width),
    height: Math.max(1, Math.round(width * sourceHeight / sourceWidth))
  };
}

function normalizeDraftStickyNote(note = {}, index = 0) {
  const color = /^#[0-9a-f]{6}$/i.test(String(note.color || '')) ? String(note.color) : '#fef3c7';
  const createdAt = Number(note.createdAt) || Date.now();
  return {
    id: note.id || `draft-note-${index}`,
    text: String(note.text || '').slice(0, 4000),
    x: Math.min(1040, Math.max(0, Number(note.x) || 0)),
    y: Math.min(500, Math.max(0, Number(note.y) || 0)),
    color,
    createdAt,
    updatedAt: Number(note.updatedAt) || createdAt
  };
}

export function normalizeDraftState(state = {}) {
  const strokes = Array.isArray(state.strokes)
    ? state.strokes.map((stroke, index) => ({
      id: stroke?.id || `stroke-${index}`,
      tool: stroke?.tool === 'eraser' || stroke?.tool === 'note' ? stroke.tool : 'pen',
      color: typeof stroke?.color === 'string' && stroke.color ? stroke.color : '#1d4ed8',
      width: Math.min(12, Math.max(1, Number(stroke?.width) || 2.6)),
      points: Array.isArray(stroke?.points)
        ? stroke.points.map((point) => ({
          x: Number(point?.x) || 0,
          y: Number(point?.y) || 0,
          p: Math.min(1, Math.max(0.05, Number(point?.p) || 0.5))
        }))
        : []
    })).filter((stroke) => stroke.points.length || stroke.tool === 'note')
    : [];
  const stickyNotes = Array.isArray(state.stickyNotes)
    ? state.stickyNotes.map(normalizeDraftStickyNote).filter((note) => note.text.trim())
    : [];
  const chunkCount = Math.ceil(strokes.length / DRAFT_CANVAS_CHUNK_SIZE);
  return {
    strokes,
    stickyNotes,
    undoStack: Array.isArray(state.undoStack) ? state.undoStack.slice(-24) : [],
    redoStack: Array.isArray(state.redoStack) ? state.redoStack.slice(-24) : [],
    selectedStrokeIds: Array.isArray(state.selectedStrokeIds) ? state.selectedStrokeIds.filter((id) => typeof id === 'string').slice(0, 200) : [],
    view: {
      x: Number(state.view?.x) || 0,
      y: Number(state.view?.y) || 0,
      scale: Math.min(4, Math.max(0.35, Number(state.view?.scale) || 1))
    },
    tool: ['pen', 'eraser', 'lasso', 'pan'].includes(state.tool) ? state.tool : 'pen',
    color: typeof state.color === 'string' && state.color ? state.color : '#1d4ed8',
    width: Math.min(12, Math.max(1, Number(state.width) || 2.6)),
    notes: typeof state.notes === 'string' ? state.notes : '',
    fullscreen: Boolean(state.fullscreen),
    storage: {
      driver: 'indexeddb',
      chunkSize: DRAFT_CANVAS_CHUNK_SIZE,
      chunkCount,
      strokeCount: strokes.length,
      noteCount: stickyNotes.length,
      updatedAt: Number(state.storage?.updatedAt) || 0
    }
  };
}

export function buildDraftCanvasRecords(data, options = {}) {
  const records = [];
  const generatedAt = Number(options.now) || Date.now();
  for (const section of data?.sections || []) {
    for (const subsection of section.subsections || []) {
      if (subsection.type !== 'draft') continue;
      const draft = normalizeDraftState(subsection.draftState || {});
      const updatedAt = Number(draft.storage.updatedAt) || generatedAt;
      const { strokes, ...stateWithoutStrokes } = draft;
      records.push({
        id: `meta:${subsection.id}`,
        kind: 'meta',
        subsectionId: subsection.id,
        sectionId: section.id,
        updatedAt,
        chunkCount: Math.ceil(strokes.length / DRAFT_CANVAS_CHUNK_SIZE),
        state: stateWithoutStrokes
      });
      for (let index = 0; index < strokes.length; index += DRAFT_CANVAS_CHUNK_SIZE) {
        const chunkIndex = Math.floor(index / DRAFT_CANVAS_CHUNK_SIZE);
        records.push({
          id: `chunk:${subsection.id}:${chunkIndex}`,
          kind: 'chunk',
          subsectionId: subsection.id,
          sectionId: section.id,
          chunkIndex,
          updatedAt,
          strokes: clone(strokes.slice(index, index + DRAFT_CANVAS_CHUNK_SIZE))
        });
      }
    }
  }
  return records;
}

export function hydrateDraftCanvasRecords(data, records = []) {
  if (!data || !Array.isArray(records) || !records.length) return 0;
  const metaBySubsection = new Map();
  const chunksBySubsection = new Map();
  for (const record of records) {
    if (!record?.subsectionId) continue;
    if (record.kind === 'meta') metaBySubsection.set(record.subsectionId, record);
    if (record.kind === 'chunk') {
      const list = chunksBySubsection.get(record.subsectionId) || [];
      list.push(record);
      chunksBySubsection.set(record.subsectionId, list);
    }
  }
  let hydrated = 0;
  for (const section of data.sections || []) {
    for (const subsection of section.subsections || []) {
      if (subsection.type !== 'draft') continue;
      const meta = metaBySubsection.get(subsection.id);
      if (!meta?.state) continue;
      const chunks = (chunksBySubsection.get(subsection.id) || []).sort((a, b) => Number(a.chunkIndex) - Number(b.chunkIndex));
      if (chunks.length < Number(meta.chunkCount || 0)) continue;
      const current = normalizeDraftState(subsection.draftState || {});
      const storedUpdatedAt = Number(meta.updatedAt || meta.state.storage?.updatedAt) || 0;
      if (current.strokes.length && Number(current.storage.updatedAt) > storedUpdatedAt) continue;
      subsection.draftState = normalizeDraftState({
        ...meta.state,
        strokes: chunks.flatMap((chunk) => Array.isArray(chunk.strokes) ? chunk.strokes : []),
        storage: { ...(meta.state.storage || {}), updatedAt: storedUpdatedAt }
      });
      hydrated += 1;
    }
  }
  return hydrated;
}

export function addDraftStickyNote(state = {}, input = {}, options = {}) {
  const current = normalizeDraftState(state);
  const text = String(input.text || '').trim();
  if (!text) return current;
  const now = Number(options.now) || Date.now();
  const note = normalizeDraftStickyNote({
    id: options.id || createId('draft-note'),
    text,
    x: input.x,
    y: input.y,
    color: input.color,
    createdAt: now,
    updatedAt: now
  });
  return normalizeDraftState({
    ...current,
    stickyNotes: [...current.stickyNotes, note],
    storage: { ...current.storage, updatedAt: now }
  });
}

export function updateDraftStickyNote(state = {}, noteId, patch = {}, options = {}) {
  const current = normalizeDraftState(state);
  const index = current.stickyNotes.findIndex((note) => note.id === noteId);
  if (index < 0) return current;
  const now = Number(options.now) || Date.now();
  const stickyNotes = current.stickyNotes.slice();
  stickyNotes[index] = normalizeDraftStickyNote({
    ...stickyNotes[index],
    ...patch,
    id: stickyNotes[index].id,
    createdAt: stickyNotes[index].createdAt,
    updatedAt: now
  }, index);
  return normalizeDraftState({
    ...current,
    stickyNotes,
    storage: { ...current.storage, updatedAt: now }
  });
}

export function deleteDraftStickyNote(state = {}, noteId, options = {}) {
  const current = normalizeDraftState(state);
  const stickyNotes = current.stickyNotes.filter((note) => note.id !== noteId);
  if (stickyNotes.length === current.stickyNotes.length) return current;
  return normalizeDraftState({
    ...current,
    stickyNotes,
    storage: { ...current.storage, updatedAt: Number(options.now) || Date.now() }
  });
}

export function updateDraftViewport(state = {}, action = {}) {
  const current = normalizeDraftState(state);
  const nextView = { ...current.view };
  if (action.panBy) {
    nextView.x += Number(action.panBy.x) || 0;
    nextView.y += Number(action.panBy.y) || 0;
  }
  if (Number.isFinite(Number(action.zoomDelta))) {
    nextView.scale = Math.min(4, Math.max(0.35, nextView.scale + Number(action.zoomDelta)));
  }
  if (Number.isFinite(Number(action.scale))) {
    nextView.scale = Math.min(4, Math.max(0.35, Number(action.scale)));
  }
  return normalizeDraftState({
    ...current,
    view: nextView,
    tool: action.tool || current.tool,
    fullscreen: typeof action.fullscreen === 'boolean' ? action.fullscreen : current.fullscreen,
    storage: { updatedAt: Date.now() }
  });
}

export function selectDraftStrokesInBounds(state = {}, bounds = {}) {
  const current = normalizeDraftState(state);
  const xMin = Math.min(Number(bounds.x1) || 0, Number(bounds.x2) || 0);
  const xMax = Math.max(Number(bounds.x1) || 0, Number(bounds.x2) || 0);
  const yMin = Math.min(Number(bounds.y1) || 0, Number(bounds.y2) || 0);
  const yMax = Math.max(Number(bounds.y1) || 0, Number(bounds.y2) || 0);
  const selectedStrokeIds = current.strokes
    .filter((stroke) => stroke.points.some((point) => point.x >= xMin && point.x <= xMax && point.y >= yMin && point.y <= yMax))
    .map((stroke) => stroke.id);
  return normalizeDraftState({
    ...current,
    tool: 'lasso',
    selectedStrokeIds,
    storage: { updatedAt: Date.now() }
  });
}

export function deleteSelectedDraftStrokes(state = {}) {
  const current = normalizeDraftState(state);
  const selected = new Set(current.selectedStrokeIds);
  if (!selected.size) return current;
  const removed = current.strokes.filter((stroke) => selected.has(stroke.id));
  const strokes = current.strokes.filter((stroke) => !selected.has(stroke.id));
  return normalizeDraftState({
    ...current,
    strokes,
    undoStack: [...current.undoStack, ...removed],
    selectedStrokeIds: [],
    storage: { updatedAt: Date.now() }
  });
}

export function deleteMindmapNode(nodes = [], nodeId) {
  if (!Array.isArray(nodes) || !nodeId) return null;
  const index = nodes.findIndex((node) => node.id === nodeId);
  if (index >= 0) {
    const [removed] = nodes.splice(index, 1);
    return removed;
  }
  for (const node of nodes) {
    const removed = deleteMindmapNode(node.children || [], nodeId);
    if (removed) return removed;
  }
  return null;
}

export function addMindmapImageNode(nodes = [], nodeId, options = {}) {
  if (!Array.isArray(nodes) || !nodeId) return null;
  for (const node of nodes) {
    if (node.id === nodeId) {
      node.children = Array.isArray(node.children) ? node.children : [];
      const imageNode = {
        id: options.id || createId('node-image'),
        kind: 'image',
        text: options.caption || options.alt || '导图插图',
        image: {
          src: String(options.source || ''),
          alt: options.alt || options.caption || '导图插图',
          caption: options.caption || '导图插图',
          width: Math.min(960, Math.max(160, Number(options.width) || 360))
        },
        children: []
      };
      node.children.push(imageNode);
      return imageNode;
    }
    const added = addMindmapImageNode(node.children || [], nodeId, options);
    if (added) return added;
  }
  return null;
}
