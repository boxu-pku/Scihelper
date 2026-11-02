// @ts-nocheck
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  QUICK_CAPTURE_TYPES,
  PROGRESS_STATUSES,
  UNCLASSIFIED_DIRECTION,
  createAppHistoryState,
  hydrateAppHistoryState,
  prepareAppHistoryPersistence,
  collectAppHistoryVersions,
  getAppHistoryVersion,
  APP_HISTORY_STORAGE_KEY,
  pushAppHistorySnapshot,
  undoAppHistory,
  redoAppHistory,
  APP_DATA_CURRENT_ID,
  APP_DATA_DB_NAME,
  APP_DATA_STORE_NAME,
  DRAFT_CANVAS_DB_NAME,
  DRAFT_CANVAS_STORE_NAME,
  EXPERIMENT_FIELD_HISTORY_KEY,
  EXPERIMENT_MODE_META,
  AUTO_BACKUPS_KEY,
  AUTO_BACKUP_DATE_KEY,
  CRASH_POINT_KEY,
  DATA_STORAGE_MODE_KEY,
  QUICK_CAPTURE_LAST_TYPE_KEY,
  REPORT_MODE_KEY,
  SEARCH_TYPE_OPTIONS,
  SECTION_TYPE_LABELS,
  STORAGE_KEY,
  SESSION_FLAG_KEY,
  SUBSECTION_CLIPBOARD_KEY,
  CLOUD_DRIVE_DB_NAME,
  CLOUD_DRIVE_STORE_NAME,
  CLOUD_DRIVE_HANDLE_ID,
  CLOUD_DRIVE_FILE_NAME,
  CLOUD_DRIVE_SYNC_BASELINE_KEY,
  THEME_KEY,
  THEME_OPTIONS,
  addDraftStickyNote,
  addQuickCapture,
  addPaperToLibrary,
  addRecentEdit,
  bindExperimentReference,
  buildEditableImageBlock,
  buildClosedSessionFlag,
  buildFormulaHtml,
  buildAnnotatedImageDataUrl,
  buildDraftCanvasRecords,
  buildDoiMetadataRequest,
  buildAbstractSourceRequests,
  buildTranslationRequests,
  buildLocalSnapshotExport,
  clampMobileQuickbarPosition,
  buildPersistenceEffects,
  buildResearchCopyJson,
  buildResearchCopyText,
  buildProgressOverview,
  buildWorkspaceOverview,
  buildWeeklyReport,
  buildTodayWrapUpSummary,
  buildCommandPaletteItems,
  buildCloudDriveSnapshot,
  buildSubsectionClipboard,
  collectBackupVersions,
  collectDiaryDateEntries,
  collectLocalImportSnapshots,
  collectRecycleBin,
  collectLiteratureTargets,
  collectGlobalSearchRecords,
  collectDirectionActivity,
  convertSubsectionType,
  clone,
  createManualBackupVersion,
  createDefaultData,
  createDiaryEntry,
  createExperimentTemplate,
  createBlankExperiment,
  createId,
  createSubsection,
  ensureExperimentIdentityUnique,
  addMindmapImageNode,
  calculateCentrifuge,
  calculateDilution,
  calculateSolutionMass,
  clampFloatingControlPosition,
  classifyCloudDriveSnapshotConflict,
  exportBibTeX,
  escapeHtml,
  exportMarkdown,
  exportReportHtml,
  formatDate,
  getDashboardStats,
  getDirectionSections,
  getKeyboardShortcuts,
  getExperimentModeMeta,
  hydrateDraftCanvasRecords,
  getSectionByKind,
  getTodayWrapUpData,
  deleteDraftStickyNote,
  addManualFailureRecord,
  collectFailureImportTargets,
  deleteSelectedDraftStrokes,
  deleteMindmapNode,
  duplicateSubsection,
  extractCloudDriveSnapshot,
  findDuplicatePaperDoiLocation,
  filterGlobalSearchRecords,
  filterCommandPaletteItems,
  permanentlyDeleteRecycleItem,
  pasteSubsectionClipboard,
  parseCrossrefMetadata,
  parseAbstractSourceResponse,
  parseTranslationResponse,
  pickBestAbstractCandidate,
  isUsefulTranslation,
  normalizeDraftState,
  normalizeDoi,
  normalizeExperimentFieldHistory,
  renameSectionTitle,
  prepareImportPayload,
  recoverFromCrashPoint,
  moveSubsectionToRecycleBin,
  moveDiaryEntryToRecycleBin,
  moveExperimentToRecycleBin,
  moveFailureRecordToRecycleBin,
  moveLiteraturePaperToRecycleBin,
  movePaperLibraryItemToRecycleBin,
  moveScheduleEventToRecycleBin,
  moveSection,
  moveSectionToRecycleBin,
  moveSectionToIndex,
  clearDirectionBindings,
  moveSubsection,
  moveSubsectionToIndex,
  normalizeData,
  plainTextToHtml,
  restoreRecycleItem,
  restoreLatestRecycleBinItem,
  rememberExperimentFieldValue,
  saveExperimentToFailureLibrary,
  saveScheduleEvent,
  saveProgressEntry,
  deleteProgressEntry,
  matchesDirection,
  getDirectionTitle,
  sendLibraryPaperToTarget,
  setExperimentMode,
  splitTextForTranslation,
  selectDraftStrokesInBounds,
  stripHtml,
  shiftIsoDate,
  todayIso,
  updatePaperLibraryEntry,
  updateFailureRecordField,
  updateDraftStickyNote,
  updateDiaryEntry,
  unbindExperimentReference,
  updateDraftViewport
} from './lib/keyDiaryModel.js';
import {
  getCalendarHolidayBadge,
  getHolidayDisplayName,
  getMonthCalendarTags,
  getSolarTermName,
  getUpcomingEvents
} from './lib/calendarModel.js';
import ResearchRichEditor from './components/ResearchRichEditor.tsx';

const RichEditor = ResearchRichEditor;

const icons = {
  dashboard: '▦',
  beaker: '⌬',
  schedule: '□',
  experimentDiary: '△',
  literatureDiary: '▤',
  calendar: '◷',
  inspiration: '✦',
  cpu: '◇',
  lightbulb: '◎',
  text: 'T',
  flow: '↧',
  table: '▦',
  mindmap: '⌘',
  experiment: 'E',
  literature: 'L',
  draft: '✎',
  progress: '%'
};

const monthNames = ['1 月', '2 月', '3 月', '4 月', '5 月', '6 月', '7 月', '8 月', '9 月', '10 月', '11 月', '12 月'];
const weekdayNames = ['日', '一', '二', '三', '四', '五', '六'];
const themePreviewPalettes = {
  light: ['#f4f7fb', '#ffffff', '#1d4ed8'],
  dark: ['#0f172a', '#1e293b', '#38bdf8'],
  sepia: ['#fdfbf7', '#faf5eb', '#b4820c'],
  rose: ['#fff1f2', '#ffffff', '#be123c'],
  coffee: ['#faf5f0', '#ffffff', '#b45309'],
  midnight: ['#000000', '#171717', '#60a5fa'],
  spongebob: ['#fffbe8', '#fff4bf', '#f59e0b'],
  'line-dog': ['#f8f7f5', '#ffffff', '#d97706'],
  'hello-kitty': ['#fff6fb', '#ffe8f3', '#ec4899'],
  'mint-latte': ['#f4fbf7', '#e7f7ef', '#059669'],
  'sky-breeze': ['#f6fbff', '#e9f4ff', '#3b82f6']
};

const sessionId = `session-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
const MOBILE_QUICKBAR_COLLAPSED_KEY = 'academicResearchMobileQuickbarCollapsed';
const MOBILE_QUICKBAR_POSITION_KEY = 'academicResearchMobileQuickbarPosition';
const QUICK_CAPTURE_FAB_POSITION_KEY = 'academicResearchQuickCaptureFabPosition';

function setLocalStorageSafely(key, value) {
  try {
    localStorage.setItem(key, value);
    return true;
  } catch (error) {
    console.warn(`Local storage write skipped for ${key}:`, error);
    return false;
  }
}

function TouchReorderHandle({ label, itemId, itemIndex, itemSelector, onReorder }) {
  const [active, setActive] = useState(false);
  const [targetIndex, setTargetIndex] = useState(itemIndex);
  const gestureRef = useRef(null);

  const clearTarget = () => {
    document.querySelectorAll('.touch-reorder-target').forEach((item) => item.classList.remove('touch-reorder-target'));
  };

  const finish = (event, cancelled = false) => {
    const gesture = gestureRef.current;
    if (!gesture || event.pointerId !== gesture.pointerId) return;
    window.clearTimeout(gesture.timer);
    if (gesture.active && !cancelled && gesture.targetIndex !== itemIndex) onReorder(itemId, gesture.targetIndex);
    clearTarget();
    document.body.classList.remove('touch-reorder-active');
    gestureRef.current = null;
    setActive(false);
    setTargetIndex(itemIndex);
  };

  useEffect(() => () => {
    const gesture = gestureRef.current;
    if (gesture) window.clearTimeout(gesture.timer);
    clearTarget();
    document.body.classList.remove('touch-reorder-active');
  }, []);

  return (
    <button
      type="button"
      className={`touch-reorder-handle edit-only ${active ? 'is-active' : ''}`}
      aria-label={label}
      aria-pressed={active}
      title={`${label}（长按后拖动）`}
      onClick={(event) => event.preventDefault()}
      onPointerDown={(event) => {
        if (event.pointerType === 'mouse' || event.button !== 0) return;
        const handle = event.currentTarget;
        const gesture = { pointerId: event.pointerId, startX: event.clientX, startY: event.clientY, active: false, targetIndex: itemIndex, timer: 0 };
        gesture.timer = window.setTimeout(() => {
          if (gestureRef.current !== gesture) return;
          gesture.active = true;
          document.body.classList.add('touch-reorder-active');
          try { handle.setPointerCapture?.(event.pointerId); } catch {}
          setActive(true);
          navigator.vibrate?.(20);
        }, 450);
        gestureRef.current = gesture;
      }}
      onPointerMove={(event) => {
        const gesture = gestureRef.current;
        if (!gesture || event.pointerId !== gesture.pointerId) return;
        if (!gesture.active) {
          if (Math.hypot(event.clientX - gesture.startX, event.clientY - gesture.startY) > 10) finish(event, true);
          return;
        }
        event.preventDefault();
        if (event.clientY < 96) window.scrollBy({ top: -28, behavior: 'auto' });
        else if (event.clientY > window.innerHeight - 84) window.scrollBy({ top: 28, behavior: 'auto' });
        const target = document.elementFromPoint(event.clientX, event.clientY)?.closest(itemSelector);
        const nextIndex = Number(target?.dataset?.reorderIndex);
        if (!Number.isInteger(nextIndex)) return;
        gesture.targetIndex = nextIndex;
        setTargetIndex(nextIndex);
        clearTarget();
        target.classList.add('touch-reorder-target');
      }}
      onPointerUp={(event) => finish(event)}
      onPointerCancel={(event) => finish(event, true)}
      onLostPointerCapture={(event) => finish(event)}
    >
      <span aria-hidden="true">⠿</span>
      {active && <em>{targetIndex + 1}</em>}
    </button>
  );
}

function openSnapshotDb(dbName, storeName) {
  return new Promise((resolve, reject) => {
    if (!('indexedDB' in window)) {
      reject(new Error('IndexedDB unavailable'));
      return;
    }
    const request = indexedDB.open(dbName, 1);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(storeName)) db.createObjectStore(storeName, { keyPath: 'id' });
    };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => resolve(request.result);
  });
}

async function putIndexedSnapshot(operation) {
  if (!operation) return;
  const db = await openSnapshotDb(operation.dbName, operation.storeName);
  await new Promise((resolve, reject) => {
    const tx = db.transaction(operation.storeName, 'readwrite');
    tx.objectStore(operation.storeName).put({
      id: operation.id,
      updatedAt: operation.updatedAt,
      data: operation.value
    });
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

async function getIndexedSnapshot() {
  const db = await openSnapshotDb(APP_DATA_DB_NAME, APP_DATA_STORE_NAME);
  const snapshot = await new Promise((resolve, reject) => {
    const tx = db.transaction(APP_DATA_STORE_NAME, 'readonly');
    const request = tx.objectStore(APP_DATA_STORE_NAME).get(APP_DATA_CURRENT_ID);
    request.onsuccess = () => resolve(request.result || null);
    request.onerror = () => reject(request.error);
  });
  db.close();
  return snapshot;
}

async function putDraftCanvasRecords(records) {
  const db = await openSnapshotDb(DRAFT_CANVAS_DB_NAME, DRAFT_CANVAS_STORE_NAME);
  await new Promise((resolve, reject) => {
    const tx = db.transaction(DRAFT_CANVAS_STORE_NAME, 'readwrite');
    const store = tx.objectStore(DRAFT_CANVAS_STORE_NAME);
    store.clear();
    for (const record of records) store.put(record);
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

async function getDraftCanvasRecords() {
  const db = await openSnapshotDb(DRAFT_CANVAS_DB_NAME, DRAFT_CANVAS_STORE_NAME);
  const records = await new Promise((resolve, reject) => {
    const tx = db.transaction(DRAFT_CANVAS_STORE_NAME, 'readonly');
    const request = tx.objectStore(DRAFT_CANVAS_STORE_NAME).getAll();
    request.onsuccess = () => resolve(request.result || []);
    request.onerror = () => reject(request.error);
  });
  db.close();
  return records;
}

async function saveCloudDirectoryHandle(handle) {
  const db = await openSnapshotDb(CLOUD_DRIVE_DB_NAME, CLOUD_DRIVE_STORE_NAME);
  await new Promise((resolve, reject) => {
    const tx = db.transaction(CLOUD_DRIVE_STORE_NAME, 'readwrite');
    tx.objectStore(CLOUD_DRIVE_STORE_NAME).put({ id: CLOUD_DRIVE_HANDLE_ID, handle, updatedAt: Date.now() });
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

async function loadCloudDirectoryHandle() {
  const db = await openSnapshotDb(CLOUD_DRIVE_DB_NAME, CLOUD_DRIVE_STORE_NAME);
  const record = await new Promise((resolve, reject) => {
    const tx = db.transaction(CLOUD_DRIVE_STORE_NAME, 'readonly');
    const request = tx.objectStore(CLOUD_DRIVE_STORE_NAME).get(CLOUD_DRIVE_HANDLE_ID);
    request.onsuccess = () => resolve(request.result || null);
    request.onerror = () => reject(request.error);
  });
  db.close();
  return record?.handle || null;
}

async function forgetCloudDirectoryHandle() {
  const db = await openSnapshotDb(CLOUD_DRIVE_DB_NAME, CLOUD_DRIVE_STORE_NAME);
  await new Promise((resolve, reject) => {
    const tx = db.transaction(CLOUD_DRIVE_STORE_NAME, 'readwrite');
    tx.objectStore(CLOUD_DRIVE_STORE_NAME).delete(CLOUD_DRIVE_HANDLE_ID);
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

async function ensureCloudDirectoryPermission(handle, mode = 'readwrite') {
  if (!handle) return false;
  if (await handle.queryPermission({ mode }) === 'granted') return true;
  return (await handle.requestPermission({ mode })) === 'granted';
}

function readJsonArray(key) {
  try {
    const value = JSON.parse(localStorage.getItem(key) || '[]');
    return Array.isArray(value) ? value : [];
  } catch {
    return [];
  }
}

function loadInitialState() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const data = raw ? normalizeData(JSON.parse(raw)) : createDefaultData();
    const crashRaw = localStorage.getItem('academicResearchCrashPoint');
    const recovered = crashRaw ? recoverFromCrashPoint(JSON.parse(crashRaw), {
      sessionFlag: localStorage.getItem(SESSION_FLAG_KEY) || ''
    }) : null;
    return { data, recovery: recovered?.shouldRecover ? recovered : null };
  } catch {
    return { data: createDefaultData(), recovery: null };
  }
}

export default function App() {
  const [startupState] = useState(loadInitialState);
  const [data, setData] = useState(startupState.data);
  const [storageHydrated, setStorageHydrated] = useState(() => localStorage.getItem(DATA_STORAGE_MODE_KEY) !== 'indexedDB');
  const [draftStorageHydrated, setDraftStorageHydrated] = useState(false);
  const [theme, setTheme] = useState(() => localStorage.getItem(THEME_KEY) || 'light');
  const [reportMode, setReportMode] = useState(() => localStorage.getItem(REPORT_MODE_KEY) === '1');
  const [currentSectionId, setCurrentSectionId] = useState('');
  const [currentSubId, setCurrentSubId] = useState('');
  const [tocCollapsed, setTocCollapsed] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [modal, setModal] = useState(() => startupState.recovery ? { type: 'crashRecovery', recovery: startupState.recovery } : null);
  const [notice, setNotice] = useState(startupState.recovery ? '检测到上次异常退出，可选择恢复未完成内容' : '已加载科研日记工作台');
  const [selectedDate, setSelectedDate] = useState(todayIso());
  const [calendarDate, setCalendarDate] = useState(() => new Date());
  const [search, setSearch] = useState('');
  const [dragging, setDragging] = useState(null);
  const dataRef = useRef(data);
  const appHistoryRef = useRef(hydrateAppHistoryState(localStorage.getItem(APP_HISTORY_STORAGE_KEY), startupState.data));

  const persistAppHistory = () => {
    const operation = prepareAppHistoryPersistence(appHistoryRef.current, dataRef.current);
    if (operation) setLocalStorageSafely(operation.key, operation.value);
  };

  const undoLastStep = () => {
    const snapshot = undoAppHistory(appHistoryRef.current);
    if (!snapshot) { setNotice('没有可撤销的操作'); return false; }
    const normalized = normalizeData(snapshot);
    dataRef.current = normalized;
    setData(normalized);
    persistAppHistory();
    setModal(null);
    setNotice('已撤销上一步');
    return true;
  };

  const redoLastStep = () => {
    const snapshot = redoAppHistory(appHistoryRef.current);
    if (!snapshot) { setNotice('没有可恢复的操作'); return false; }
    const normalized = normalizeData(snapshot);
    dataRef.current = normalized;
    setData(normalized);
    persistAppHistory();
    setModal(null);
    setNotice('已恢复撤销内容');
    return true;
  };

  const restoreHistoryVersion = (index) => {
    const snapshot = getAppHistoryVersion(appHistoryRef.current, index);
    if (!snapshot) { setNotice('历史版本不存在或已经损坏'); return false; }
    const normalized = normalizeData(snapshot);
    dataRef.current = normalized;
    pushAppHistorySnapshot(appHistoryRef.current, normalized);
    setData(normalized);
    persistAppHistory();
    setModal(null);
    setNotice('已恢复历史版本');
    return true;
  };

  const toggleAppFullscreen = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
      setNotice(document.fullscreenElement ? '已进入全屏' : '已退出全屏');
      return true;
    } catch {
      setNotice('当前浏览器未允许切换全屏');
      return false;
    }
  };


  useEffect(() => {
    document.body.dataset.theme = theme;
    localStorage.setItem(THEME_KEY, theme);
  }, [theme]);

  useEffect(() => {
    const markSessionClosed = () => {
      setLocalStorageSafely(SESSION_FLAG_KEY, buildClosedSessionFlag(sessionId));
    };
    window.addEventListener('pagehide', markSessionClosed);
    return () => window.removeEventListener('pagehide', markSessionClosed);
  }, []);

  useEffect(() => {
    dataRef.current = data;
  }, [data]);

  useEffect(() => {
    persistAppHistory();
  }, []);

  useEffect(() => {
    document.body.classList.toggle('report-mode', reportMode);
    localStorage.setItem(REPORT_MODE_KEY, reportMode ? '1' : '0');
  }, [reportMode]);

  useEffect(() => {
    if (storageHydrated) return;
    let alive = true;
    getIndexedSnapshot()
      .then((snapshot) => {
        if (!alive) return;
        if (snapshot?.data) setData(normalizeData(snapshot.data));
      })
      .finally(() => {
        if (alive) setStorageHydrated(true);
      });
    return () => { alive = false; };
  }, [storageHydrated]);

  useEffect(() => {
    if (!storageHydrated) return;
    const effects = buildPersistenceEffects(data, {
      sessionId,
      existingBackupDate: localStorage.getItem(AUTO_BACKUP_DATE_KEY) || '',
      existingBackups: readJsonArray(AUTO_BACKUPS_KEY)
    });
    let localStorageOverflow = false;
    for (const item of effects.localStorageSets) {
      const written = setLocalStorageSafely(item.key, item.value);
      if (!written) {
        localStorageOverflow = true;
        if (item.key === AUTO_BACKUPS_KEY) localStorage.removeItem(AUTO_BACKUP_DATE_KEY);
      }
    }
    for (const key of effects.localStorageRemoves) localStorage.removeItem(key);
    const indexedDbPut = effects.indexedDbPut || (localStorageOverflow ? {
      dbName: APP_DATA_DB_NAME,
      storeName: APP_DATA_STORE_NAME,
      id: APP_DATA_CURRENT_ID,
      value: data,
      updatedAt: Date.now()
    } : null);
    putIndexedSnapshot(indexedDbPut).catch(() => {
      setLocalStorageSafely('academicResearchPersistenceWarning', 'IndexedDB 与 localStorage 均无法写入，请尽快导出备份');
    });
  }, [data, storageHydrated]);

  useEffect(() => {
    if (!storageHydrated || draftStorageHydrated) return;
    let alive = true;
    getDraftCanvasRecords()
      .then((records) => {
        if (!alive || !records.length) return;
        setData((previous) => {
          const next = clone(previous);
          return hydrateDraftCanvasRecords(next, records) ? normalizeData(next) : previous;
        });
      })
      .catch(() => {})
      .finally(() => {
        if (alive) setDraftStorageHydrated(true);
      });
    return () => { alive = false; };
  }, [storageHydrated, draftStorageHydrated]);

  useEffect(() => {
    if (!draftStorageHydrated) return undefined;
    const timer = window.setTimeout(() => {
      putDraftCanvasRecords(buildDraftCanvasRecords(data)).catch(() => {});
    }, 350);
    return () => window.clearTimeout(timer);
  }, [data, draftStorageHydrated]);


  useEffect(() => {
    const isEditingTarget = (target) => {
      const tag = target?.tagName?.toLowerCase();
      return target?.isContentEditable || tag === 'input' || tag === 'textarea' || tag === 'select';
    };
    const handleKeydown = (event) => {
      const key = event.key.toLowerCase();
      const command = event.ctrlKey || event.metaKey;
      if (command && key === 'k') {
        event.preventDefault();
        setModal({ type: 'commandPalette' });
        return;
      }
      if (command && key === 's') {
        event.preventDefault();
        setNotice('已保存当前编辑状态');
        return;
      }
      if (command && event.shiftKey && key === 'f') {
        event.preventDefault();
        toggleAppFullscreen();
        return;
      }
      if (command && !event.shiftKey && key === 'f') {
        event.preventDefault();
        setModal({ type: 'search' });
        return;
      }
      if (command && key === '/') {
        event.preventDefault();
        setModal({ type: 'shortcuts' });
        return;
      }
      if (command && !event.shiftKey && key === 'z' && !isEditingTarget(event.target)) {
        event.preventDefault();
        undoLastStep();
        return;
      }
      if (command && ((event.shiftKey && key === 'z') || key === 'y') && !isEditingTarget(event.target)) {
        event.preventDefault();
        redoLastStep();
        return;
      }
      if (event.key === 'Escape') {
        setModal(null);
        setSidebarOpen(false);
        return;
      }
      if (!isEditingTarget(event.target) && (event.key === '?' || (event.key === '/' && event.shiftKey))) {
        event.preventDefault();
        setModal({ type: 'shortcuts' });
      }
    };
    window.addEventListener('keydown', handleKeydown);
    return () => window.removeEventListener('keydown', handleKeydown);
  }, []);

  const currentSection = useMemo(
    () => data.sections.find((section) => section.id === currentSectionId) || null,
    [data.sections, currentSectionId]
  );

  const saveData = (producer, message = '已保存') => {
    const next = clone(dataRef.current);
    producer(next);
    const normalized = normalizeData(next);
    dataRef.current = normalized;
    pushAppHistorySnapshot(appHistoryRef.current, normalized);
    setData(normalized);
    persistAppHistory();
    setNotice(message);
  };

  useEffect(() => {
    const isTypingTarget = (target) => {
      const tag = target?.tagName?.toLowerCase();
      return target?.isContentEditable || tag === 'input' || tag === 'textarea' || tag === 'select';
    };
    const handleSubsectionShortcut = (event) => {
      if (reportMode || isTypingTarget(event.target) || !currentSectionId || !currentSubId) return;
      const command = event.ctrlKey || event.metaKey;
      const key = event.key.toLowerCase();
      const section = (dataRef.current.sections || []).find((item) => item.id === currentSectionId);
      const subsection = (section?.subsections || []).find((item) => item.id === currentSubId);
      if (!section || !subsection) return;
      if (command && key === 'c') {
        event.preventDefault();
        const clipboard = buildSubsectionClipboard(subsection);
        setLocalStorageSafely(SUBSECTION_CLIPBOARD_KEY, JSON.stringify(clipboard));
        setNotice(`已复制卡片：${subsection.title}`);
        return;
      }
      if (command && key === 'v') {
        event.preventDefault();
        let clipboard = null;
        try { clipboard = JSON.parse(localStorage.getItem(SUBSECTION_CLIPBOARD_KEY) || 'null'); } catch { clipboard = null; }
        if (!clipboard?.subsection) { setNotice('剪贴板为空，请先复制卡片'); return; }
        let pasted = null;
        saveData((next) => { pasted = pasteSubsectionClipboard(next, currentSectionId, clipboard, { afterSubsectionId: currentSubId }); }, '已粘贴卡片');
        if (pasted) {
          setCurrentSubId(pasted.id);
          window.setTimeout(() => document.querySelector(`[data-subsection-id="${pasted.id}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 120);
        }
        return;
      }
      if (command && key === 'd') {
        event.preventDefault();
        let duplicated = null;
        saveData((next) => { duplicated = duplicateSubsection(next, currentSectionId, currentSubId); }, '已创建卡片副本');
        if (duplicated) {
          setCurrentSubId(duplicated.id);
          window.setTimeout(() => document.querySelector(`[data-subsection-id="${duplicated.id}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 120);
        }
        return;
      }
      if (event.key === 'Delete' || event.key === 'Backspace') {
        event.preventDefault();
        setModal({
          type: 'confirmAction', heading: '删除小节', itemTitle: subsection.title,
          description: `${SECTION_TYPE_LABELS[subsection.type] || '研究小节'}将连同内部内容进入回收站，可在工具中心恢复。`,
          consequence: '不会立即永久删除数据。', confirmLabel: '移入回收站',
          onConfirm: () => {
            saveData((next) => moveSubsectionToRecycleBin(next, currentSectionId, currentSubId), '已将小节移入回收站');
            setCurrentSubId('');
          }
        });
      }
    };
    window.addEventListener('keydown', handleSubsectionShortcut);
    return () => window.removeEventListener('keydown', handleSubsectionShortcut);
  }, [currentSectionId, currentSubId, reportMode]);

  const openSection = (id, subId = '') => {
    setCurrentSectionId(id);
    setCurrentSubId(subId);
    setSidebarOpen(false);
    if (subId) window.setTimeout(() => document.querySelector(`[data-subsection-id="${subId}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 120);
  };

  const openDashboard = () => {
    setCurrentSectionId('');
    setCurrentSubId('');
    setSidebarOpen(false);
  };

  const addSection = () => {
    saveData((next) => {
      const count = getDirectionSections(next).length + 1;
      next.sections.push({
        id: createId('section-direction'),
        kind: 'direction',
        title: `研究方向 ${count}`,
        icon: 'cpu',
        expanded: true,
        updatedAt: Date.now(),
        subsections: [
          createSubsection('text'),
          createSubsection('literature'),
          createSubsection('experiment'),
          createSubsection('mindmap')
        ]
      });
      addRecentEdit(next, '研究方向', `研究方向 ${count}`);
    }, '已新建研究方向');
  };

  const reorderDirection = (sectionId, delta) => saveData((next) => {
    moveSection(next, sectionId, delta);
  }, '已调整研究方向顺序');

  const deleteDirection = (sectionId) => {
    const section = data.sections.find((item) => item.id === sectionId);
    if (!section) return;
    setModal({
      type: 'confirmAction',
      heading: '删除研究方向',
      itemTitle: section.title,
      description: `该研究方向包含 ${section.subsections?.length || 0} 个小节。完整内容会进入回收站，之后仍可恢复。`,
      confirmLabel: '移入回收站',
      consequence: '不会立即永久删除数据。',
      onConfirm: () => {
        saveData((next) => {
          clearDirectionBindings(next, sectionId);
          moveSectionToRecycleBin(next, sectionId);
        }, '已将研究方向移入回收站');
        setCurrentSectionId('');
        setCurrentSubId('');
      }
    });
  };

  const reorderSubsection = (sectionId, subsectionId, delta) => saveData((next) => {
    moveSubsection(next, sectionId, subsectionId, delta);
  }, '已调整小节顺序');

  const startDirectionDrag = (event, sectionId) => {
    setDragging({ type: 'direction', id: sectionId });
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('application/x-keyandiary-direction', sectionId);
  };

  const dropDirection = (event, targetIndex) => {
    event.preventDefault();
    const sectionId = event.dataTransfer.getData('application/x-keyandiary-direction') || (dragging?.type === 'direction' ? dragging.id : '');
    if (!sectionId) return;
    saveData((next) => {
      moveSectionToIndex(next, sectionId, targetIndex);
    }, '已拖拽调整研究方向顺序');
    setDragging(null);
  };

  const startSubsectionDrag = (event, sectionId, subsectionId) => {
    setDragging({ type: 'subsection', sectionId, id: subsectionId });
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('application/x-keyandiary-subsection', JSON.stringify({ sectionId, subsectionId }));
  };

  const dropSubsection = (event, sectionId, targetIndex) => {
    event.preventDefault();
    let payload = dragging?.type === 'subsection' ? { sectionId: dragging.sectionId, subsectionId: dragging.id } : null;
    try {
      payload = JSON.parse(event.dataTransfer.getData('application/x-keyandiary-subsection') || 'null') || payload;
    } catch {
      payload = payload;
    }
    if (!payload?.subsectionId || payload.sectionId !== sectionId) return;
    saveData((next) => {
      moveSubsectionToIndex(next, sectionId, payload.subsectionId, targetIndex);
    }, '已拖拽调整小节顺序');
    setDragging(null);
  };

  const allowDrop = (event) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
  };

  const exportJson = () => {
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    downloadBlob(blob, `keyandiary-${todayIso()}.json`);
    setNotice('已导出 JSON 备份');
  };

  const copyTextOrDownload = async (text, filename, message) => {
    try {
      await navigator.clipboard.writeText(text);
      setNotice(message);
    } catch {
      downloadBlob(new Blob([text], { type: 'text/plain;charset=utf-8' }), filename);
      setNotice(`${message}；剪贴板不可用，已改为下载文件`);
    }
  };

  const copyResearchJson = () => {
    const payload = JSON.stringify(buildResearchCopyJson(data), null, 2);
    copyTextOrDownload(payload, `keyandiary-copy-${todayIso()}.json`, '已复制研究 JSON');
  };

  const copyResearchText = () => {
    const payload = buildResearchCopyText(data);
    copyTextOrDownload(payload, `keyandiary-copy-${todayIso()}.txt`, '已复制研究文本');
  };

  const exportLocalSnapshot = () => {
    const snapshot = buildLocalSnapshotExport(data);
    const blob = new Blob([JSON.stringify(snapshot, null, 2)], { type: 'application/json;charset=utf-8' });
    downloadBlob(blob, `keyandiary-snapshot-${todayIso()}.json`);
    setNotice('已导出本地快照文件');
  };

  const exportMd = () => {
    const blob = new Blob([exportMarkdown(data)], { type: 'text/markdown;charset=utf-8' });
    downloadBlob(blob, `keyandiary-${todayIso()}.md`);
    setNotice('已导出 Markdown');
  };

  const exportBib = () => {
    const bib = exportBibTeX(data);
    const blob = new Blob([bib || '% 暂无可导出的文献条目\n'], { type: 'application/x-bibtex;charset=utf-8' });
    downloadBlob(blob, `keyandiary-literature-${todayIso()}.bib`);
    setNotice(bib ? '已导出 BibTeX' : '暂无文献条目，已导出空模板');
  };

  const exportWord = () => {
    const blob = new Blob([exportReportHtml(data, { format: 'word' })], { type: 'application/msword;charset=utf-8' });
    downloadBlob(blob, `keyandiary-report-${todayIso()}.doc`);
    setNotice('已导出 Word 兼容文档');
  };

  const exportPpt = async () => {
    setNotice('正在生成 PPTX…');
    try {
      const { createResearchPptxBlob } = await import('./lib/pptxExport.js');
      const blob = await createResearchPptxBlob(data);
      downloadBlob(blob, `research-${todayIso()}.pptx`);
      setNotice('PPTX 导出成功');
    } catch (error) {
      setNotice(`PPTX 导出失败：${error?.message || '未知错误'}`);
    }
  };

  const printPdf = () => {
    const printWindow = window.open('', '_blank');
    if (!printWindow) {
      setNotice('请允许浏览器弹窗后重试 PDF 导出');
      return;
    }
    printWindow.document.open();
    printWindow.document.write(exportReportHtml(data, { format: 'pdf', title: '科研日记 PDF 导出' }));
    printWindow.document.close();
    printWindow.focus();
    setNotice('已打开打印预览，检查内容后可打印或另存为 PDF');
  };

  const applyImportRaw = (raw, message = '已导入数据') => {
    const prepared = prepareImportPayload(raw);
    if (!prepared.ok) {
      setNotice(prepared.error);
      return false;
    }
    setModal({ type: 'confirmImport', prepared, message });
    setNotice('已读取导入数据，请确认覆盖范围');
    return true;
  };

  const commitPreparedImport = (prepared, message = '已导入数据') => {
    if (!prepared?.ok || !prepared.data) {
      setNotice('导入内容已经失效，请重新选择文件');
      setModal(null);
      return;
    }
    const imported = normalizeData(prepared.data);
    dataRef.current = imported;
    pushAppHistorySnapshot(appHistoryRef.current, imported);
    setData(imported);
    persistAppHistory();
    setNotice(message);
    setModal(null);
  };

  const importJson = (file) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      applyImportRaw(String(reader.result || '{}'), '已从 JSON 文件导入数据');
    };
    reader.readAsText(file);
  };

  const importClipboard = async () => {
    if (!navigator.clipboard?.readText) {
      setNotice('当前浏览器不支持读取剪贴板');
      return;
    }
    try {
      const text = await navigator.clipboard.readText();
      if (!text.trim()) {
        setNotice('剪贴板为空，未导入');
        return;
      }
      applyImportRaw(text, '已从剪贴板导入数据');
    } catch {
      setNotice('读取剪贴板失败，请改用导入文本');
    }
  };

  return (
    <div className="app-shell">
      <div className={`overlay ${sidebarOpen ? 'show' : ''}`} onClick={() => setSidebarOpen(false)} />
      <SelectionToolbar />
      <QuickCaptureFab onOpen={() => setModal({ type: 'quickCapture' })} />

      <aside className={`main-sidebar ${sidebarOpen ? 'open' : ''}`}>
        <div className="sidebar-head">
          <div className="brand-row">
            <div className="brand-icon">{icons.beaker}</div>
            <div>
              <h1>科研日记</h1>
              <span>Research Diary</span>
            </div>
          </div>
          <button className="btn-icon mobile-only" onClick={() => setSidebarOpen(false)} aria-label="关闭侧边栏">×</button>
        </div>
        <div className="theme-row">
          <span>主题</span>
          <select value={theme} onChange={(event) => setTheme(event.target.value)}>
            {THEME_OPTIONS.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </div>
        <nav className="nav-list">
          <div className="nav-label">工作台</div>
          <button className={!currentSectionId ? 'active' : ''} onClick={openDashboard}>
            <span>{icons.dashboard}</span>工作台
          </button>
          <div className="nav-label">核心功能</div>
          {data.sections.filter((section) => section.kind !== 'direction' && section.kind !== 'thinking').map((section) => (
            <button key={section.id} className={section.id === currentSectionId ? 'active' : ''} onClick={() => openSection(section.id)}>
              <span>{icons[section.icon] || icons.beaker}</span>{section.title}
            </button>
          ))}
          <div className="nav-label">研究方向（{getDirectionSections(data).length}）</div>
          <button className="ghost-nav edit-only" onClick={addSection}><span>+</span>新建研究方向</button>
          {getDirectionSections(data).map((section, index, list) => (
            <div
              key={section.id}
              className={`nav-row ${section.id === currentSectionId ? 'active' : ''} ${dragging?.type === 'direction' && dragging.id === section.id ? 'dragging' : ''}`}
              data-touch-direction
              data-reorder-index={index}
              draggable
              aria-grabbed={dragging?.type === 'direction' && dragging.id === section.id}
              onDragStart={(event) => startDirectionDrag(event, section.id)}
              onDragOver={allowDrop}
              onDrop={(event) => dropDirection(event, index)}
              onDragEnd={() => setDragging(null)}
            >
              <button className="nav-main" onClick={() => openSection(section.id)}>
                <span>{icons.cpu}</span>{section.title}
              </button>
              <TouchReorderHandle label={`拖动排序：${section.title}`} itemId={section.id} itemIndex={index} itemSelector="[data-touch-direction]" onReorder={(sectionId, targetIndex) => saveData((next) => { moveSectionToIndex(next, sectionId, targetIndex); }, '已调整研究方向顺序')} />
              <button className="reorder-btn" disabled={index === 0} onClick={() => reorderDirection(section.id, -1)} title="上移研究方向">↑</button>
              <button className="reorder-btn" disabled={index === list.length - 1} onClick={() => reorderDirection(section.id, 1)} title="下移研究方向">↓</button>
            </div>
          ))}
          <div className="nav-label">思考沉淀</div>
          {data.sections.filter((section) => section.kind === 'thinking').map((section) => (
            <button key={section.id} className={section.id === currentSectionId ? 'active' : ''} onClick={() => openSection(section.id)}>
              <span>{icons[section.icon] || icons.lightbulb}</span>{section.title}
            </button>
          ))}
        </nav>
        <div className="sidebar-tools">
          <button onClick={() => setModal({ type: 'tools' })}>工具</button>
        </div>
      </aside>

      <aside className={`toc-sidebar ${tocCollapsed || !currentSection || isSpecialSection(currentSection) ? 'collapsed' : ''}`}>
        <div className="toc-head">
          <h2>{currentSection?.title || '目录'}</h2>
          <button className="btn-icon" onClick={() => setTocCollapsed(!tocCollapsed)}>{tocCollapsed ? '›' : '‹'}</button>
        </div>
        <div className="toc-list">
          {(currentSection?.subsections || []).map((subsection, index, list) => (
            <div
              key={subsection.id}
              className={`toc-row ${subsection.id === currentSubId ? 'active' : ''} ${dragging?.type === 'subsection' && dragging.id === subsection.id ? 'dragging' : ''}`}
              draggable
              aria-grabbed={dragging?.type === 'subsection' && dragging.id === subsection.id}
              onDragStart={(event) => startSubsectionDrag(event, currentSection.id, subsection.id)}
              onDragOver={allowDrop}
              onDrop={(event) => dropSubsection(event, currentSection.id, index)}
              onDragEnd={() => setDragging(null)}
            >
              <button
                className="toc-main"
                onClick={() => {
                  setCurrentSubId(subsection.id);
                  document.querySelector(`[data-subsection-id="${subsection.id}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
                }}
              >
                <span>{icons[subsection.type] || icons.text}</span>{subsection.title}
              </button>
              <button className="reorder-btn" disabled={index === 0} onClick={() => reorderSubsection(currentSection.id, subsection.id, -1)} title="上移小节">↑</button>
              <button className="reorder-btn" disabled={index === list.length - 1} onClick={() => reorderSubsection(currentSection.id, subsection.id, 1)} title="下移小节">↓</button>
            </div>
          ))}
        </div>
      </aside>

      <main className={`main-content ${tocCollapsed || !currentSection || isSpecialSection(currentSection) ? 'no-toc' : ''}`}>
        <header className="mobile-topbar">
          <button className="btn-icon" onClick={() => setSidebarOpen(true)}>☰</button>
          <div>
            <strong>{currentSection?.title || '科研日记'}</strong>
            <span>研究工作台</span>
          </div>
          <button className="btn-icon" onClick={() => setModal({ type: 'search' })}>⌕</button>
        </header>

        <div className="top-actions">
          <div className="command-search">
            <span>⌕</span>
            <input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索小节、日程、实验、文献" />
          </div>
          <button className="btn-ghost" onClick={() => setModal({ type: 'quickCapture' })}>快速记录</button>
          <button className="btn-ghost" onClick={() => setReportMode(!reportMode)}>{reportMode ? '退出汇报' : '汇报模式'}</button>
        </div>
        <div className="notice">{notice}</div>

        {!currentSection && (
          <Dashboard
            data={data}
            onOpenSection={openSection}
            onOpenModal={setModal}
            onQuickCapture={() => setModal({ type: 'quickCapture' })}
          />
        )}
        {currentSection?.kind === 'schedule' && (
          <ScheduleView
            section={currentSection}
            data={data}
            selectedDate={selectedDate}
            calendarDate={calendarDate}
            onSelectDate={setSelectedDate}
            onCalendarDate={setCalendarDate}
            onSave={saveData}
            onOpenModal={setModal}
            onOpenSection={openSection}
          />
        )}
        {currentSection?.kind === 'experiment-diary' && (
          <DiaryView kind="experiment" section={currentSection} data={data} selectedDate={selectedDate} onSelectDate={setSelectedDate} onSave={saveData} onOpenModal={setModal} />
        )}
        {currentSection?.kind === 'literature-diary' && (
          <DiaryView kind="literature" section={currentSection} data={data} selectedDate={selectedDate} onSelectDate={setSelectedDate} onSave={saveData} onOpenModal={setModal} />
        )}
        {currentSection && !isSpecialSection(currentSection) && (
          <SectionView
            section={currentSection}
            data={data}
            currentSubId={currentSubId}
            onSave={saveData}
            onCurrentSub={setCurrentSubId}
            onOpenModal={setModal}
            onOpenSection={openSection}
            onSelectDate={setSelectedDate}
            onDeleteSection={deleteDirection}
          />
        )}
      </main>

      <MobileQuickbar
        onRecent={() => setModal({ type: 'recent' })}
        onSchedule={() => openSection(getSectionByKind(data, 'schedule').id)}
        onSearch={() => setModal({ type: 'search' })}
        onSync={() => setModal({ type: 'sync' })}
      />

      {modal && (
        <ModalHost
          modal={modal}
          data={data}
          currentSectionId={currentSectionId}
          theme={theme}
          reportMode={reportMode}
          search={search}
          setSearch={setSearch}
          onClose={() => setModal(null)}
          onTheme={setTheme}
          onReportMode={setReportMode}
          onSave={saveData}
          onExportJson={exportJson}
          onCopyResearchJson={copyResearchJson}
          onCopyResearchText={copyResearchText}
          onExportLocalSnapshot={exportLocalSnapshot}
          onExportMarkdown={exportMd}
          onExportBibTeX={exportBib}
          onExportWord={exportWord}
          onExportPpt={exportPpt}
          onPrintPdf={printPdf}
          onImport={importJson}
          onImportRaw={applyImportRaw}
          onApplyPreparedImport={commitPreparedImport}
          onImportClipboard={importClipboard}
          onOpenModal={setModal}
          onOpenSection={openSection}
          onSelectDate={setSelectedDate}
          onOpenDashboard={openDashboard}
          onAddSection={addSection}
          onUndo={undoLastStep}
          onRedo={redoLastStep}
          onToggleFullscreen={toggleAppFullscreen}
          historyState={appHistoryRef.current}
          onRestoreHistoryVersion={restoreHistoryVersion}
          setNotice={setNotice}
        />
      )}
    </div>
  );
}

function Dashboard({ data, onOpenSection, onOpenModal, onQuickCapture }) {
  const stats = getDashboardStats(data);
  const overview = useMemo(() => buildWorkspaceOverview(data), [data]);
  const wrapUp = useMemo(() => getTodayWrapUpData(data), [data]);
  const [activityFilter, setActivityFilter] = useState('all');
  const schedule = getSectionByKind(data, 'schedule');
  const experimentDiary = getSectionByKind(data, 'experiment-diary');
  const literatureDiary = getSectionByKind(data, 'literature-diary');
  const directions = getDirectionSections(data);
  const filteredActivity = overview.activity.filter((item) => activityFilter === 'all' || item.type.includes(activityFilter));
  const priorityTasks = [...overview.tasks.overdue, ...overview.tasks.today, ...overview.tasks.upcoming]
    .filter((item, index, list) => list.findIndex((candidate) => candidate.id === item.id) === index);
  return (
    <div className="dashboard-shell">
      <section className="dashboard-hero">
        <div className="dashboard-hero-top">
          <div><div className="dashboard-kicker">Academic Research Workbench</div><h2 className="dashboard-hero-title">研究工作台</h2></div>
          <div className="dashboard-hero-actions">
            <button className="btn-primary" onClick={() => onOpenSection(schedule.id)}>打开今日日程</button>
            <button className="btn-ghost" onClick={onQuickCapture}>新增记录</button>
            <button className="btn-ghost" onClick={() => onOpenModal({ type: 'search' })}>搜索跳转</button>
            <button className="btn-ghost" onClick={() => onOpenModal({ type: 'sync' })}>同步 / 备份中心</button>
          </div>
        </div>
        <div className="dashboard-hero-meta">
          <DashboardMeta label="今日待办" value={stats.todayTasks} />
          <DashboardMeta label="7 天内待办" value={stats.weekTasks} />
          <DashboardMeta label="研究方向" value={stats.directions} />
          <DashboardMeta label="最近更新" value={overview.activity.length} />
        </div>
      </section>

      <section className="dashboard-command-grid">
        <DashboardCommand kicker="Today Focus" title="今日日程" foot={stats.todayTasks ? `今天待办 ${stats.todayTasks} 项` : '今天暂无待办，可直接补充新任务'} primary onClick={() => onOpenSection(schedule.id)} />
        <DashboardCommand kicker="Quick Create" title="新增记录" foot={`实验 ${wrapUp.experiments.length} · 阅读 ${wrapUp.literature.length}`} onClick={onQuickCapture} />
        <DashboardCommand kicker="Search & Jump" title="搜索跳转" foot="Ctrl / Cmd + K" onClick={() => onOpenModal({ type: 'search' })} />
        <DashboardCommand kicker="Sync Center" title="同步与备份" foot="本地优先 · 无需账号" onClick={() => onOpenModal({ type: 'sync' })} />
      </section>

      <div className="dashboard-stage-grid">
        <div className="dashboard-main-stack">
          <section className="dashboard-panel-card dashboard-wrapup-card">
            <DashboardSectionHead title="今日收工" note="把今天完成的任务、实验、阅读和小结自动汇总成一页。"><button className="btn-primary" onClick={() => onOpenModal({ type: 'todayWrapUp' })}>查看收工页</button></DashboardSectionHead>
            <div className="dashboard-wrapup-summary-grid"><DashboardSummary value={wrapUp.completedEvents.length} label="已完成任务" /><DashboardSummary value={wrapUp.pendingEvents.length} label="未完成任务" /><DashboardSummary value={wrapUp.experiments.length} label="今日实验" /><DashboardSummary value={wrapUp.literature.length} label="今日阅读" /></div>
            <div className="dashboard-wrapup-detail-grid"><DashboardBrief title="已完成任务" items={wrapUp.completedEvents.map((item) => item.text)} empty="先完成今天的一项任务" /><DashboardBrief title="今日实验" items={wrapUp.experiments.map((item) => item.title)} empty="先补一条今天的实验记录" /><DashboardBrief title="今日阅读" items={wrapUp.literature.map((item) => item.title)} empty="先补一条今天的阅读记录" /><DashboardBrief title="今日小结" items={wrapUp.note ? [wrapUp.note] : []} empty="先补一句今日小结" /></div>
          </section>
          <section className="dashboard-priority-card">
            <DashboardSectionHead title="近 7 天待办" note="优先看即将执行和已经逾期的任务。"><button className="btn-ghost" onClick={() => onOpenSection(schedule.id)}>打开日程规划</button></DashboardSectionHead>
            <div className="dashboard-priority-list">{priorityTasks.slice(0, 6).map((item) => <button key={item.id} className="dashboard-task-card" onClick={() => onOpenSection(schedule.id)}><span><strong>{item.text}</strong><em>{item.date}</em></span><b>{overview.tasks.overdue.some((task) => task.id === item.id) ? '已过期' : '待执行'}</b></button>)}{!priorityTasks.length && <EmptyState title="先新增今天的任务" note="近 7 天还没有待办，把最近节点写进日程后会显示在这里。" />}</div>
          </section>
          <div className="dashboard-journal-grid"><DashboardFocus title="今日实验记录" items={overview.experiments} empty="今天还没有实验记录" onClick={() => onOpenSection(experimentDiary.id)} /><DashboardFocus title="今日阅读记录" items={overview.literature} empty="今天还没有阅读记录" onClick={() => onOpenSection(literatureDiary.id)} /></div>
        </div>
        <div className="dashboard-side-stack">
          <section className="dashboard-panel-card dashboard-sync-hub">
            <DashboardSectionHead title="同步 / 备份中心" note="云盘、导出和恢复集中走同一条路径。"><button className="btn-ghost" onClick={() => onOpenModal({ type: 'sync' })}>进入中心</button></DashboardSectionHead>
            <div className="dashboard-sync-highlight is-good"><span>无需应用账号</span><strong>本地数据已启用</strong><p>可连接 iCloud Drive、OneDrive 或 Dropbox 的本地目录。</p></div>
            <div className="dashboard-sync-grid-compact"><DashboardInfo label="同步位置" value="系统云盘目录" /><DashboardInfo label="当前账号" value="无需账号" /><DashboardInfo label="数据主体" value="浏览器本地存储" /><DashboardInfo label="同步模式" value="手动快照" /></div>
          </section>
          <section className="dashboard-panel-card"><DashboardSectionHead title="最近更新时间线"><button className="btn-ghost" onClick={() => onOpenModal({ type: 'recent' })}>查看全部更新</button></DashboardSectionHead><div className="dashboard-filter-bar" aria-label="时间线筛选">{['all', '实验', '文献', '日程'].map((filter) => <button className={activityFilter === filter ? 'is-active' : ''} key={filter} onClick={() => setActivityFilter(filter)}>{filter === 'all' ? '全部' : filter}</button>)}</div><div className="dashboard-timeline-list">{(filteredActivity.length ? filteredActivity.slice(0, 6) : [{ id: 'empty', type: '提示', title: '当前筛选下暂无记录', date: todayIso() }]).map((item) => <div className="dashboard-timeline-item" key={item.id}><i /><span><em>{item.type} · {item.date}</em><strong>{item.title}</strong></span></div>)}</div></section>
        </div>
      </div>

      <section className="dashboard-section-card">
        <DashboardSectionHead title="常用研究方向" note="每个方向展示关键统计和最近入口。" />
        <div className="dashboard-direction-grid">
          {directions.map((section) => {
            const experimentCount = section.subsections.flatMap((sub) => sub.experiments || []).length;
            const paperCount = section.subsections.flatMap((sub) => sub.categories || []).flatMap((cat) => cat.papers || []).length;
            return (
              <article key={section.id} className="dashboard-direction-card"><div className="dashboard-direction-card-top"><div><button onClick={() => onOpenSection(section.id)}>{section.title}</button><p>{section.subsections[0]?.title || '继续补充目标、实验和文献'}</p></div><button className="btn-ghost" onClick={() => onOpenSection(section.id)}>进入方向</button></div><div className="dashboard-direction-card-stats"><span><strong>{section.subsections.length}</strong> 小节</span><span><strong>{experimentCount}</strong> 实验</span><span><strong>{paperCount}</strong> 文献</span></div><div className="dashboard-direction-card-links">{section.subsections.slice(0, 4).map((sub) => <button key={sub.id} onClick={() => onOpenSection(section.id)}>{sub.title}</button>)}</div></article>
            );
          })}
        </div>
      </section>
    </div>
  );
}

function DashboardMeta({ label, value }) { return <div className="dashboard-meta-card"><span>{label}</span><strong>{value}</strong></div>; }
function DashboardCommand({ kicker, title, foot, onClick, primary = false }) { return <button className={`dashboard-command-card ${primary ? 'is-primary' : ''}`} onClick={onClick}><span>{kicker}</span><strong>{title}</strong><em>{foot}</em></button>; }
function DashboardSectionHead({ title, note = '', children = null }) { return <div className="dashboard-section-head"><div><h3>{title}</h3>{note && <p>{note}</p>}</div>{children}</div>; }
function DashboardSummary({ value, label }) { return <div className="dashboard-wrapup-summary-card"><strong>{value}</strong><span>{label}</span></div>; }
function DashboardBrief({ title, items, empty }) { return <div className="dashboard-wrapup-block"><strong>{title}</strong>{items.length ? items.slice(0, 3).map((item, index) => <p key={`${title}-${index}`}>{stripHtml(item)}</p>) : <p>{empty}</p>}</div>; }
function DashboardFocus({ title, items, empty, onClick }) { return <section className="dashboard-focus-card"><DashboardSectionHead title={title}><button className="btn-ghost" onClick={onClick}>进入今日记录</button></DashboardSectionHead><div className="dashboard-focus-list">{items.slice(0, 3).map((item) => <button key={item.id} onClick={onClick}><strong>{item.title}</strong><span>{item.date}</span></button>)}{!items.length && <p>{empty}</p>}</div></section>; }
function DashboardInfo({ label, value }) { return <div className="dashboard-sync-info-card"><span>{label}</span><strong>{value}</strong></div>; }

function WorkspaceTaskList({ title, items, empty, danger = false }) {
  return (
    <section className={`workspace-list ${danger ? 'danger' : ''}`}>
      <header><strong>{title}</strong><span>{items.length}</span></header>
      <div>
        {items.slice(0, 5).map((item) => (
          <article key={item.id} className={item.done ? 'done' : ''}>
            <span>{item.done ? '✓' : item.date}</span><p>{item.text}</p>
          </article>
        ))}
        {!items.length && <p className="workspace-empty">{empty}</p>}
      </div>
    </section>
  );
}

function WorkspaceResearchList({ title, items, empty, onOpen }) {
  return (
    <section className="workspace-list research">
      <header><strong>{title}</strong><span>{items.length}</span></header>
      <div>
        {items.slice(0, 4).map((item) => (
          <button key={`${item.source}-${item.id}`} onClick={() => onOpen(item.sectionId)}>
            <span>{item.date}</span><strong>{item.title}</strong><p>{item.summary || item.detail || item.source}</p>
          </button>
        ))}
        {!items.length && <p className="workspace-empty">{empty}</p>}
      </div>
    </section>
  );
}

function DirectionSelect({ data, value = '', onChange, includeAll = false, ariaLabel = '研究方向' }) {
  return (
    <select aria-label={ariaLabel} value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="">{includeAll ? '全部方向' : '未分类（可选）'}</option>
      {includeAll && <option value={UNCLASSIFIED_DIRECTION}>未分类</option>}
      {getDirectionSections(data).map((direction) => <option key={direction.id} value={direction.id}>{direction.title}</option>)}
    </select>
  );
}

function ProgressOverview({ data, onOpenSection, limit = 120 }) {
  const progress = useMemo(() => buildProgressOverview(data, { timelineLimit: limit }), [data, limit]);
  return (
    <div className="progress-overview">
      <div className="progress-stat-grid">
        <div><strong>{progress.timeline.length}</strong><span>时间线总项</span></div>
        <div><strong>{progress.timelineExperimentCount}</strong><span>实验节点</span></div>
        <div><strong>{progress.timelineScheduleCount}</strong><span>日程节点</span></div>
        <div><strong>{progress.timelineSuccessCount}/{progress.timelineFailedCount}</strong><span>成功/失败</span></div>
      </div>
      <div className="progress-timeline-toolbar">
        <p>综合展示各研究方向实验进展，并联动日历任务。</p>
        <button className="btn-ghost" onClick={() => onOpenSection(getSectionByKind(data, 'schedule')?.id)}>打开日历</button>
      </div>
      <div className="overall-progress-wrap">
        <div className="overall-progress-line">
          {progress.timeline.length ? progress.timeline.map((item) => (
            <article className={`overall-progress-item is-${item.kind}`} key={item.id}>
              <i className="overall-progress-dot" />
              <div className="overall-progress-card">
                <div className="overall-progress-card-head"><div><span>{item.date} · {item.sectionTitle} / {item.subTitle}</span><strong>{item.title}</strong><em className={`status-${item.status}`}>{item.kind === 'experiment' ? `实验 · ${item.status}` : `日程 · ${item.status}`}</em></div><button className="btn-ghost" onClick={() => onOpenSection(item.sectionId, item.subId || '')}>{item.kind === 'experiment' ? '定位实验' : '查看日历'}</button></div>
                <p>{item.summary || '暂无描述'}</p>
              </div>
            </article>
          )) : <EmptyState title="暂无进度时间线" note="请先在研究方向中添加实验，或在日程中添加任务。" />}
        </div>
      </div>
    </div>
  );
}

function ProgressEntryManager({ data, onSave }) {
  const [directionFilter, setDirectionFilter] = useState('');
  const [form, setForm] = useState({ date: todayIso(), title: '', content: '', status: '待开始', directionId: '' });
  const section = getSectionByKind(data, 'progress-hub');
  const entries = (section?.entries || []).filter((entry) => matchesDirection(entry, directionFilter)).slice().sort((a, b) => b.date.localeCompare(a.date));
  const submit = (event) => {
    event.preventDefault();
    if (!form.title.trim()) return;
    onSave((next) => saveProgressEntry(next, form), form.id ? '已更新进度记录' : '已新增进度记录');
    setForm({ date: todayIso(), title: '', content: '', status: '待开始', directionId: '' });
  };
  return (
    <section className="progress-entry-manager">
      <div className="panel-head"><div><h3>逐条进度记录</h3><p>记录阶段推进、阻塞和完成节点，并按研究方向归档。</p></div><DirectionSelect data={data} value={directionFilter} onChange={setDirectionFilter} includeAll ariaLabel="筛选进度研究方向" /></div>
      <form className="progress-entry-form" onSubmit={submit}>
        <input type="date" value={form.date} onChange={(event) => setForm({ ...form, date: event.target.value })} required />
        <input value={form.title} onChange={(event) => setForm({ ...form, title: event.target.value })} placeholder="进度标题" required />
        <select value={form.status} onChange={(event) => setForm({ ...form, status: event.target.value })}>{PROGRESS_STATUSES.map((status) => <option key={status}>{status}</option>)}</select>
        <DirectionSelect data={data} value={form.directionId} onChange={(directionId) => setForm({ ...form, directionId })} />
        <textarea rows={3} value={form.content} onChange={(event) => setForm({ ...form, content: event.target.value })} placeholder="进展、证据、风险或下一步" />
        <div className="modal-actions">{form.id && <button type="button" className="btn-ghost" onClick={() => setForm({ date: todayIso(), title: '', content: '', status: '待开始', directionId: '' })}>取消编辑</button>}<button className="btn-primary" type="submit">{form.id ? '保存修改' : '新增进度'}</button></div>
      </form>
      <div className="progress-entry-list">
        {entries.map((entry) => <article key={entry.id}>
          <div><span>{entry.date} · {getDirectionTitle(data, entry.directionId)}</span><strong>{entry.title}</strong><em>{entry.status}</em><p>{stripHtml(entry.content || '') || '暂无说明'}</p></div>
          <div className="edit-only"><button className="btn-ghost" onClick={() => setForm({ ...entry })}>编辑</button><button className="btn-ghost danger" onClick={() => onSave((next) => deleteProgressEntry(next, entry.id), '已删除进度记录')}>删除</button></div>
        </article>)}
        {!entries.length && <EmptyState title="暂无进度记录" note="新增一条进度，建立项目推进时间线。" />}
      </div>
    </section>
  );
}

function DirectionActivity({ data, directionId, onOpenSection, onSelectDate }) {
  const [type, setType] = useState('all');
  const items = useMemo(() => collectDirectionActivity(data, directionId, { type }), [data, directionId, type]);
  const labels = { schedule: '日程', 'experiment-diary': '实验日记', 'literature-diary': '文献日记', 'progress-entry': '进度' };
  const open = (item) => { if (item.date) onSelectDate(item.date); onOpenSection(item.sourceSectionId); };
  return <section className="direction-activity"><div className="panel-head"><div><h3>项目动态</h3><p>集中查看绑定到当前研究方向的日程、日记和进度。</p></div><select value={type} onChange={(event) => setType(event.target.value)}><option value="all">全部类型</option>{Object.entries(labels).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></div><div className="direction-activity-list">{items.map((item) => <button key={`${item.type}-${item.id}`} onClick={() => open(item)}><span>{item.date} · {labels[item.type]}</span><strong>{item.title}</strong><p>{item.preview || '暂无摘要'}</p></button>)}{!items.length && <EmptyState title="暂无项目动态" note="为日程、日记或进度选择当前研究方向后，会汇总到这里。" />}</div></section>;
}

function SectionView({ section, data, currentSubId, onSave, onCurrentSub, onOpenModal, onOpenSection, onSelectDate, onDeleteSection }) {
  const [subsectionClipboard, setSubsectionClipboard] = useState(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(SUBSECTION_CLIPBOARD_KEY) || 'null');
      return saved?.subsection ? saved : null;
    } catch {
      return null;
    }
  });
  const summary = useMemo(() => {
    let experiments = 0;
    let papers = 0;
    for (const sub of section.subsections || []) {
      experiments += sub.experiments?.length || 0;
      for (const cat of sub.categories || []) papers += cat.papers?.length || 0;
    }
    const activity = section.kind === 'direction' ? collectDirectionActivity(data, section.id) : [];
    return { experiments, papers, activity };
  }, [section]);

  const updateSub = (subId, updater, message) => {
    onSave((next) => {
      const targetSection = next.sections.find((item) => item.id === section.id);
      const sub = targetSection.subsections.find((item) => item.id === subId);
      updater(sub, targetSection, next);
      sub.updatedAt = Date.now();
      targetSection.updatedAt = Date.now();
      addRecentEdit(next, SECTION_TYPE_LABELS[sub.type] || '小节', sub.title);
    }, message);
  };

  const copySubsection = (subsection) => {
    const clipboard = buildSubsectionClipboard(subsection);
    if (!clipboard) return;
    setSubsectionClipboard(clipboard);
    setLocalStorageSafely(SUBSECTION_CLIPBOARD_KEY, JSON.stringify(clipboard));
    onSave((next) => {
      addRecentEdit(next, '小节剪贴板', subsection.title);
    }, `已复制“${subsection.title}”，可到其他研究方向粘贴`);
  };

  const pasteSubsection = () => {
    if (!subsectionClipboard) return;
    let pasted = null;
    onSave((next) => {
      pasted = pasteSubsectionClipboard(next, section.id, subsectionClipboard, { afterSubsectionId: currentSubId });
      if (pasted) addRecentEdit(next, SECTION_TYPE_LABELS[pasted.type] || '小节', pasted.title);
    }, `已粘贴“${subsectionClipboard.subsection?.title || '小节'}”副本`);
    if (pasted) onCurrentSub(pasted.id);
  };

  const duplicateCurrentSubsection = (subsectionId) => {
    let duplicated = null;
    onSave((next) => { duplicated = duplicateSubsection(next, section.id, subsectionId); }, '已创建卡片副本');
    if (duplicated) onCurrentSub(duplicated.id);
  };

  return (
    <div className="section-shell">
      <section className="direction-header-card">
        <div className="direction-header-top">
          <div>
            <div className="eyebrow">{section.kind === 'progress-hub' ? 'Research Progress' : 'Research Direction'}</div>
            <DirectionTitleInput
              sectionId={section.id}
              title={section.title}
              onSave={onSave}
            />
            <p>{section.kind === 'progress-hub' ? '聚合任务完成情况、实验状态、文献积累和各研究方向进展。' : '围绕当前研究方向集中整理目标、实验、文献和阶段结论。'}</p>
            <div className="direction-stats">
              <Stat label="小节数" value={section.subsections.length} />
              <Stat label="实验记录" value={summary.experiments} />
              <Stat label="文献条目" value={summary.papers} />
              {section.kind === 'direction' && <Stat label="项目动态" value={summary.activity.length} />}
            </div>
          </div>
          <div className="quicknav">
            {section.subsections.slice(0, 8).map((sub) => (
              <button className="btn-ghost" key={sub.id} onClick={() => {
                onCurrentSub(sub.id);
                document.querySelector(`[data-subsection-id="${sub.id}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
              }}>{sub.title}</button>
            ))}
            {section.kind === 'direction' && (
              <button className="btn-ghost danger edit-only direction-delete-button" onClick={() => onDeleteSection(section.id)}>删除研究方向</button>
            )}
          </div>
        </div>
      </section>

      {section.kind === 'direction' && <DirectionActivity data={data} directionId={section.id} onOpenSection={onOpenSection} onSelectDate={onSelectDate} />}

      {section.kind === 'progress-hub' && <ProgressEntryManager data={data} onSave={onSave} />}

      {section.subsections.map((sub, index) => (
        <SubsectionCard
          key={sub.id}
          sub={sub}
          active={sub.id === currentSubId}
          index={index}
          total={section.subsections.length}
          data={data}
          updateSub={updateSub}
          onSave={onSave}
          onOpenModal={onOpenModal}
          onOpenSection={onOpenSection}
          onSelect={() => onCurrentSub(sub.id)}
          onCopy={() => copySubsection(sub)}
          onDuplicate={() => duplicateCurrentSubsection(sub.id)}
          onStyle={() => onOpenModal({ type: 'subsectionStyle', sectionId: section.id, subId: sub.id })}
          onToggle={() => updateSub(sub.id, (item) => { item.expanded = !item.expanded; }, '已切换展开状态')}
          onDelete={() => onOpenModal({
            type: 'confirmAction',
            heading: '删除小节',
            itemTitle: sub.title,
            description: `${SECTION_TYPE_LABELS[sub.type] || '研究小节'}将连同内部内容进入回收站，可在工具中心恢复。`,
            consequence: '不会立即永久删除数据。',
            confirmLabel: '移入回收站',
            onConfirm: () => onSave((next) => {
              moveSubsectionToRecycleBin(next, section.id, sub.id);
            }, '已将小节移入回收站')
          })}
          onMove={(delta) => onSave((next) => {
            const target = next.sections.find((item) => item.id === section.id);
            const idx = target.subsections.findIndex((item) => item.id === sub.id);
            const nextIdx = Math.max(0, Math.min(target.subsections.length - 1, idx + delta));
            const [moved] = target.subsections.splice(idx, 1);
            target.subsections.splice(nextIdx, 0, moved);
          }, '已调整小节顺序')}
          onReorderToIndex={(subsectionId, targetIndex) => onSave((next) => {
            moveSubsectionToIndex(next, section.id, subsectionId, targetIndex);
          }, '已调整小节顺序')}
        />
      ))}

      <section className="direction-add-strip edit-only">
        <div className="direction-add-head">
          <div>
            <strong>新增内容</strong>
            <p>继续围绕当前研究方向补充文本、流程、实验、文献、导图或草稿。</p>
          </div>
          {subsectionClipboard && (
            <button className="btn-ghost direction-paste-button" onClick={pasteSubsection}>
              粘贴：{subsectionClipboard.subsection?.title || '已复制小节'}
            </button>
          )}
        </div>
        <div className="direction-add-grid">
          {Object.entries(SECTION_TYPE_LABELS).filter(([type]) => type !== 'progress').map(([type, label]) => (
            <button key={type} className="direction-add-card" onClick={() => onOpenModal({ type: 'addSubsection', sectionId: section.id, subsectionType: type })}>
              <span>{icons[type]}</span>{label}
            </button>
          ))}
        </div>
      </section>
    </div>
  );
}

function DirectionTitleInput({ sectionId, title, onSave }) {
  const normalizedTitle = String(title || '');
  const [draftTitle, setDraftTitle] = useState(normalizedTitle);
  const cancelCommitRef = useRef(false);

  useEffect(() => {
    setDraftTitle(normalizedTitle);
  }, [sectionId, normalizedTitle]);

  const commitTitle = () => {
    if (cancelCommitRef.current) {
      cancelCommitRef.current = false;
      setDraftTitle(normalizedTitle);
      return;
    }
    const nextTitle = String(draftTitle || '').trim();
    if (!nextTitle || nextTitle === normalizedTitle) {
      setDraftTitle(normalizedTitle);
      return;
    }
    onSave((next) => {
      renameSectionTitle(next, sectionId, nextTitle);
    }, '已重命名栏目');
  };

  return (
    <input
      className="direction-title-input"
      aria-label="研究方向名称"
      value={draftTitle}
      onChange={(event) => setDraftTitle(event.target.value)}
      onBlur={commitTitle}
      onKeyDown={(event) => {
        if (event.key === 'Enter') event.currentTarget.blur();
        if (event.key === 'Escape') {
          cancelCommitRef.current = true;
          setDraftTitle(normalizedTitle);
          event.currentTarget.blur();
        }
      }}
    />
  );
}

function SubsectionTitleInput({ sub, updateSub }) {
  const [title, setTitle] = useState(sub.title || '未命名小节');
  const cancelCommitRef = useRef(false);
  useEffect(() => setTitle(sub.title || '未命名小节'), [sub.id, sub.title]);
  const commit = () => {
    if (cancelCommitRef.current) {
      cancelCommitRef.current = false;
      setTitle(sub.title || '未命名小节');
      return;
    }
    const nextTitle = title.trim();
    if (!nextTitle || nextTitle === sub.title) { setTitle(sub.title || '未命名小节'); return; }
    updateSub(sub.id, (item) => { item.title = nextTitle; }, '已重命名小节');
  };
  return <input className="subsection-title-input" aria-label="小节标题" value={title} onChange={(event) => setTitle(event.target.value)} onClick={(event) => event.stopPropagation()} onBlur={commit} onKeyDown={(event) => {
    if (event.key === 'Enter') event.currentTarget.blur();
    if (event.key === 'Escape') { cancelCommitRef.current = true; setTitle(sub.title || '未命名小节'); event.currentTarget.blur(); }
  }} />;
}

function SubsectionCard({ sub, active, index, total, data, updateSub, onSave, onOpenModal, onOpenSection, onSelect, onToggle, onCopy, onDuplicate, onStyle, onDelete, onMove, onReorderToIndex }) {
  const [actionsOpen, setActionsOpen] = useState(false);
  const actionsRef = useRef(null);
  useEffect(() => {
    if (!actionsOpen) return undefined;
    const closeOnOutside = (event) => {
      if (!actionsRef.current?.contains(event.target)) setActionsOpen(false);
    };
    const closeOnEscape = (event) => {
      if (event.key === 'Escape') setActionsOpen(false);
    };
    document.addEventListener('pointerdown', closeOnOutside);
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      document.removeEventListener('pointerdown', closeOnOutside);
      document.removeEventListener('keydown', closeOnEscape);
    };
  }, [actionsOpen]);
  const runMoreAction = (action) => {
    setActionsOpen(false);
    action();
  };
  return (
    <section className={`content-card ${active ? 'highlight-ring' : ''} ${sub.expanded ? '' : 'is-collapsed'}`} data-subsection-id={sub.id} data-touch-subsection data-reorder-index={index} onPointerDownCapture={onSelect}>
      <header className="subsection-header" onClick={onToggle}>
        <div>
          <span className={`arrow ${sub.expanded ? 'expanded' : ''}`}>›</span>
          <SubsectionTitleInput sub={sub} updateSub={updateSub} />
          <em>{SECTION_TYPE_LABELS[sub.type]}</em>
        </div>
        <div className="card-actions edit-only" ref={actionsRef} onClick={(event) => event.stopPropagation()}>
          <TouchReorderHandle label={`拖动排序：${sub.title}`} itemId={sub.id} itemIndex={index} itemSelector="[data-touch-subsection]" onReorder={onReorderToIndex} />
          <button className="sub-actions-toggle" aria-expanded={actionsOpen} aria-haspopup="menu" onClick={() => setActionsOpen((open) => !open)}>更多</button>
          {actionsOpen && <div className="sub-actions-menu" role="menu"><button role="menuitem" onClick={() => runMoreAction(onCopy)}>复制小节</button><button role="menuitem" onClick={() => runMoreAction(onDuplicate)}>创建副本</button><button role="menuitem" onClick={() => runMoreAction(onStyle)}>更改样式</button></div>}
          <button className="desktop-reorder-button" disabled={index === 0} onClick={() => onMove(-1)}>↑</button>
          <button className="desktop-reorder-button" disabled={index >= total - 1} onClick={() => onMove(1)}>↓</button>
          <button className="sub-actions-delete" onClick={onDelete}>删除</button>
        </div>
      </header>
      {sub.expanded && <div className="subsection-body">{renderSubsectionBody(sub, updateSub, data, onSave, onOpenModal, onOpenSection)}</div>}
    </section>
  );
}

function renderSubsectionBody(sub, updateSub, data, onSave, onOpenModal, onOpenSection) {
  if (sub.type === 'progress') {
    return <ProgressOverview data={data} onOpenSection={onOpenSection} limit={sub.limit} />;
  }
  if (sub.type === 'text') {
    return <RichEditor title={sub.title} html={sub.content || '<p>请补充内容。</p>'} placeholder="输入正文内容" onSave={(html) => updateSub(sub.id, (item) => { item.content = html; }, '已保存文本')} />;
  }
  if (sub.type === 'flow') {
    return (
      <div className="flow-shell">
        {(sub.flowSteps || []).map((step, idx) => (
          <div className="flow-unit" key={step.id}>
            <article className="flow-step">
              <header className="flow-step-head">
                <span>{idx + 1}</span>
                <input aria-label={`流程步骤 ${idx + 1} 标题`} value={step.title} onChange={(event) => {
                  const title = event.target.value;
                  updateSub(sub.id, (item) => {
                    const target = item.flowSteps.find((candidate) => candidate.id === step.id);
                    if (target) target.title = title;
                  }, '已保存流程标题');
                }} />
                <div className="flow-step-actions edit-only">
                  <button disabled={idx === 0} onClick={() => updateSub(sub.id, (item) => {
                    const index = item.flowSteps.findIndex((candidate) => candidate.id === step.id);
                    if (index > 0) item.flowSteps.splice(index - 1, 0, ...item.flowSteps.splice(index, 1));
                  }, '已上移流程步骤')} aria-label="上移流程步骤">↑</button>
                  <button disabled={idx === sub.flowSteps.length - 1} onClick={() => updateSub(sub.id, (item) => {
                    const index = item.flowSteps.findIndex((candidate) => candidate.id === step.id);
                    if (index >= 0 && index < item.flowSteps.length - 1) item.flowSteps.splice(index + 1, 0, ...item.flowSteps.splice(index, 1));
                  }, '已下移流程步骤')} aria-label="下移流程步骤">↓</button>
                  <button disabled={sub.flowSteps.length <= 1} className="danger" onClick={() => updateSub(sub.id, (item) => {
                    if (item.flowSteps.length > 1) item.flowSteps = item.flowSteps.filter((candidate) => candidate.id !== step.id);
                  }, '已删除流程步骤')} aria-label="删除流程步骤">删除</button>
                </div>
              </header>
              <RichEditor title={`${sub.title} · ${step.title}`} html={step.text} placeholder="输入这一步的说明" onSave={(html) => updateSub(sub.id, (item) => {
                const target = item.flowSteps.find((candidate) => candidate.id === step.id);
                if (target) target.text = html;
              }, '已保存流程说明')} />
            </article>
            {idx < sub.flowSteps.length - 1 && (
              <label className="flow-connector">
                <span aria-hidden="true" />
                <input value={step.connectorNote || ''} placeholder="填写进入下一步的条件或说明" onChange={(event) => {
                  const connectorNote = event.target.value;
                  updateSub(sub.id, (item) => {
                    const target = item.flowSteps.find((candidate) => candidate.id === step.id);
                    if (target) target.connectorNote = connectorNote;
                  }, '已保存流程连接说明');
                }} />
              </label>
            )}
          </div>
        ))}
        <button className="btn-ghost edit-only" onClick={() => updateSub(sub.id, (item) => {
          item.flowSteps.push({ id: createId('flow'), title: `步骤 ${item.flowSteps.length + 1}`, text: '', connectorNote: '' });
        }, '已添加流程步骤')}>+ 添加流程步骤</button>
      </div>
    );
  }
  if (sub.type === 'table') {
    return <TableEditor sub={sub} updateSub={updateSub} />;
  }
  if (sub.type === 'mindmap') {
    return <MindmapEditor sub={sub} updateSub={updateSub} />;
  }
  if (sub.type === 'experiment') {
    return <ExperimentEditor sub={sub} data={data} updateSub={updateSub} onSave={onSave} onOpenModal={onOpenModal} />;
  }
  if (sub.type === 'literature') {
    return <LiteratureEditor sub={sub} data={data} updateSub={updateSub} onSave={onSave} onOpenModal={onOpenModal} onOpenSection={onOpenSection} />;
  }
  if (sub.type === 'draft') {
    return <DraftEditor sub={sub} updateSub={updateSub} />;
  }
  return null;
}

function ImagePreviewDialog({ image, onClose }) {
  const [zoom, setZoom] = useState(1);

  useEffect(() => {
    setZoom(1);
  }, [image?.src]);

  if (!image) return null;
  return (
    <div className="image-preview-overlay" onMouseDown={onClose} role="dialog" aria-modal="true" aria-label="图片预览">
      <figure className="image-preview-dialog" onMouseDown={(event) => event.stopPropagation()}>
        <div className="image-preview-toolbar">
          <button type="button" onClick={() => setZoom((value) => Math.max(0.5, value - 0.25))} aria-label="缩小图片">−</button>
          <button type="button" onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</button>
          <button type="button" onClick={() => setZoom((value) => Math.min(3, value + 0.25))} aria-label="放大图片">+</button>
          <button type="button" onClick={onClose} aria-label="关闭图片预览">×</button>
        </div>
        <div className="image-preview-stage">
          <img src={image.src} alt={image.alt} style={{ transform: `scale(${zoom})` }} />
        </div>
        <figcaption>{image.caption || image.alt}</figcaption>
      </figure>
    </div>
  );
}

function MobileEditorFab({ onImage, onSave, onUndo }) {
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem('academicResearchMobileEditorCollapsed') === '1');
  const toggle = () => {
    const next = !collapsed;
    setCollapsed(next);
    localStorage.setItem('academicResearchMobileEditorCollapsed', next ? '1' : '0');
  };
  return (
    <div className={`mobile-editor-fab edit-only ${collapsed ? 'collapsed' : ''}`}>
      {collapsed ? (
        <button type="button" onClick={toggle} aria-label="展开移动编辑工具">✎</button>
      ) : (
        <>
          <button type="button" onClick={onImage}>插图</button>
          <button type="button" onClick={onSave}>保存</button>
          <button type="button" onClick={onUndo}>撤销</button>
          <button type="button" onClick={toggle}>收起</button>
        </>
      )}
    </div>
  );
}

function TableEditor({ sub, updateSub }) {
  const headers = sub.tableHeaders || ['项目', '数据', '备注'];
  const rows = sub.tableRows || [['', '', '']];
  const moveColumn = (from, to) => updateSub(sub.id, (item) => {
    if (to < 0 || to >= item.tableHeaders.length) return;
    item.tableHeaders.splice(to, 0, ...item.tableHeaders.splice(from, 1));
    item.tableRows.forEach((row) => row.splice(to, 0, ...row.splice(from, 1)));
  }, '已调整表格列顺序');
  const deleteColumn = (column) => updateSub(sub.id, (item) => {
    if (item.tableHeaders.length <= 1) return;
    item.tableHeaders.splice(column, 1);
    item.tableRows.forEach((row) => row.splice(column, 1));
  }, '已删除表格列');
  const moveRow = (from, to) => updateSub(sub.id, (item) => {
    if (to < 0 || to >= item.tableRows.length) return;
    item.tableRows.splice(to, 0, ...item.tableRows.splice(from, 1));
  }, '已调整表格行顺序');
  const deleteRow = (rowIndex) => updateSub(sub.id, (item) => {
    if (item.tableRows.length <= 1) return;
    item.tableRows.splice(rowIndex, 1);
  }, '已删除表格行');
  return (
    <div className="table-section-shell">
      <div className="table-scroll-region">
      <table className="research-data-table">
        <thead>
          <tr>
            {headers.map((header, col) => (
              <th key={col}>
                <input aria-label={`第 ${col + 1} 列标题`} value={header} onChange={(event) => {
                  const value = event.target.value;
                  updateSub(sub.id, (item) => { item.tableHeaders[col] = value; }, '已保存表头');
                }} />
                <div className="table-column-actions edit-only">
                  <button disabled={col === 0} onClick={() => moveColumn(col, col - 1)} aria-label="左移表格列">←</button>
                  <button disabled={col === headers.length - 1} onClick={() => moveColumn(col, col + 1)} aria-label="右移表格列">→</button>
                  <button disabled={headers.length <= 1} className="danger" onClick={() => deleteColumn(col)} aria-label="删除表格列">×</button>
                </div>
              </th>
            ))}
            <th className="table-row-action-head edit-only">行</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            <tr key={rowIndex}>
              {headers.map((_, col) => (
                <td key={col}>
                  <div
                    className="table-cell-input"
                    contentEditable
                    suppressContentEditableWarning
                    onBlur={(event) => {
                      const nextHtml = event.currentTarget.innerHTML;
                      updateSub(sub.id, (item) => { item.tableRows[rowIndex][col] = nextHtml; }, '已保存单元格');
                    }}
                    dangerouslySetInnerHTML={{ __html: row[col] || '' }}
                  />
                </td>
              ))}
              <td className="table-row-actions edit-only">
                <button disabled={rowIndex === 0} onClick={() => moveRow(rowIndex, rowIndex - 1)} aria-label="上移表格行">↑</button>
                <button disabled={rowIndex === rows.length - 1} onClick={() => moveRow(rowIndex, rowIndex + 1)} aria-label="下移表格行">↓</button>
                <button disabled={rows.length <= 1} className="danger" onClick={() => deleteRow(rowIndex)} aria-label="删除表格行">×</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
      <div className="inline-actions edit-only">
        <button onClick={() => updateSub(sub.id, (item) => { item.tableRows.push(new Array(item.tableHeaders.length).fill('')); }, '已添加行')}>+ 行</button>
        <button onClick={() => updateSub(sub.id, (item) => { item.tableHeaders.push('新列'); item.tableRows.forEach((row) => row.push('')); }, '已添加列')}>+ 列</button>
        <span className="table-size-label">{rows.length} 行 × {headers.length} 列</span>
      </div>
    </div>
  );
}

function MindmapEditor({ sub, updateSub }) {
  const imageInputRef = useRef(null);
  const imageTargetRef = useRef(null);
  const [previewImage, setPreviewImage] = useState(null);
  const chooseImage = (nodeId, mode = 'add') => {
    imageTargetRef.current = { nodeId, mode };
    imageInputRef.current?.click();
  };
  const handleImageFile = (event) => {
    const file = event.target.files?.[0];
    const target = imageTargetRef.current;
    event.target.value = '';
    if (!file || !target) return;
    const reader = new FileReader();
    reader.onload = () => {
      const source = String(reader.result || '');
      updateSub(sub.id, (item) => {
        if (target.mode === 'replace') {
          updateNode(item.nodes, target.nodeId, {
            kind: 'image',
            image: { src: source, alt: file.name, caption: file.name, width: 420 },
          });
        } else {
          addMindmapImageNode(item.nodes, target.nodeId, { source, alt: file.name, caption: file.name, width: 420 });
        }
      }, target.mode === 'replace' ? '已替换导图插图' : '已添加导图插图');
    };
    reader.readAsDataURL(file);
  };
  const renderNode = (node) => {
    const children = node.children || [];
    const isImage = node.kind === 'image' && node.image?.src;
    return (
      <div className="mindmap-node" key={node.id}>
        {isImage ? (
          <figure className="mindmap-image-card">
            <button type="button" className="mindmap-image-preview" onClick={() => setPreviewImage(node.image)} aria-label="预览导图图片">
              <img src={node.image.src} alt={node.image.alt || node.text || '导图插图'} style={{ width: Math.min(node.image.width || 420, 620) }} />
            </button>
            <input
              aria-label="导图图片说明"
              value={node.image.caption || ''}
              placeholder="图片说明"
              onChange={(event) => {
                const caption = event.target.value;
                updateSub(sub.id, (item) => updateNode(item.nodes, node.id, {
                  text: caption,
                  image: { ...node.image, caption },
                }), '已保存图片说明');
              }}
            />
            <div className="mindmap-node-actions edit-only">
              <button type="button" onClick={() => chooseImage(node.id, 'replace')}>替换</button>
              <button type="button" className="danger" onClick={() => updateSub(sub.id, (item) => deleteMindmapNode(item.nodes, node.id), '已删除导图插图')}>删除</button>
            </div>
          </figure>
        ) : (
          <div className="mindmap-node-main">
            <button
              type="button"
              className={`mindmap-collapse ${children.length ? '' : 'is-empty'}`}
              disabled={!children.length}
              onClick={() => updateSub(sub.id, (item) => updateNode(item.nodes, node.id, { collapsed: !node.collapsed }), '已切换导图分支')}
              aria-label={node.collapsed ? '展开导图分支' : '折叠导图分支'}
            >{node.collapsed ? '›' : '⌄'}</button>
            <div
              className="mindmap-node-text"
              contentEditable
              suppressContentEditableWarning
              onBlur={(event) => {
                const nextHtml = event.currentTarget.innerHTML;
                updateSub(sub.id, (item) => updateNode(item.nodes, node.id, { text: nextHtml }), '已保存导图节点');
              }}
              dangerouslySetInnerHTML={{ __html: node.text || '' }}
            />
            <div className="mindmap-node-actions edit-only">
              <button type="button" onClick={() => updateSub(sub.id, (item) => addMindmapChild(item.nodes, node.id), '已添加导图节点')}>+ 子节点</button>
              <button type="button" onClick={() => chooseImage(node.id)}>插图</button>
              <button type="button" className="danger" onClick={() => updateSub(sub.id, (item) => deleteMindmapNode(item.nodes, node.id), '已删除导图节点')}>删除</button>
            </div>
          </div>
        )}
        {!node.collapsed && children.length > 0 && <div className="mindmap-children">{children.map(renderNode)}</div>}
      </div>
    );
  };
  return (
    <div className="mindmap-container">
      {(sub.nodes || []).map((node) => renderNode(node))}
      <button className="btn-ghost edit-only mindmap-add-root" onClick={() => updateSub(sub.id, (item) => { item.nodes.push({ id: createId('node'), text: '新根节点', children: [] }); }, '已添加根节点')}>+ 添加根节点</button>
      <input ref={imageInputRef} className="visually-hidden" type="file" accept="image/*" onChange={handleImageFile} />
      <ImagePreviewDialog image={previewImage} onClose={() => setPreviewImage(null)} />
    </div>
  );
}

function DeferredValueInput({ value = '', onCommit, ariaLabel = '', ...props }) {
  const normalizedValue = String(value || '');
  const [draft, setDraft] = useState(normalizedValue);
  const cancelCommitRef = useRef(false);

  useEffect(() => setDraft(normalizedValue), [normalizedValue]);

  const commit = () => {
    if (cancelCommitRef.current) {
      cancelCommitRef.current = false;
      setDraft(normalizedValue);
      return;
    }
    if (draft !== normalizedValue) onCommit(draft);
  };

  return <input {...props} aria-label={ariaLabel || undefined} value={draft} onChange={(event) => setDraft(event.target.value)} onBlur={commit} onKeyDown={(event) => {
    if (event.key === 'Enter') event.currentTarget.blur();
    if (event.key === 'Escape') {
      cancelCommitRef.current = true;
      setDraft(normalizedValue);
      event.currentTarget.blur();
    }
  }} />;
}

function ExperimentEditor({ sub, data, updateSub, onSave, onOpenModal }) {
  const experiments = sub.experiments || [];
  const paperLibrary = data.paperLibrary || [];
  const paperById = new Map(paperLibrary.map((paper) => [paper.id, paper]));
  const [fieldHistory, setFieldHistory] = useState(() => {
    let stored = null;
    try {
      stored = JSON.parse(localStorage.getItem(EXPERIMENT_FIELD_HISTORY_KEY) || 'null');
    } catch {}
    return normalizeExperimentFieldHistory(stored, data);
  });
  const conditionHistoryId = `experiment-condition-history-${sub.id}`;

  const rememberCondition = (value) => {
    const next = rememberExperimentFieldValue(fieldHistory, 'conditions', value);
    setFieldHistory(next);
    setLocalStorageSafely(EXPERIMENT_FIELD_HISTORY_KEY, JSON.stringify(next));
  };

  return (
    <div className="experiment-list">
      <div className="inline-actions edit-only">
        <button onClick={() => updateSub(sub.id, (item) => {
          item.experiments.unshift(createExperimentTemplate('reaction'));
        }, '已添加反应实验')}>反应模板</button>
        <button onClick={() => updateSub(sub.id, (item) => {
          item.experiments.unshift(createExperimentTemplate('characterization'));
        }, '已添加表征记录')}>表征模板</button>
        <button onClick={() => updateSub(sub.id, (item) => {
          item.experiments.unshift(createExperimentTemplate('analysis'));
        }, '已添加数据分析')}>数据分析</button>
        <button onClick={() => updateSub(sub.id, (item) => {
          item.experiments.unshift(createExperimentTemplate('failure'));
        }, '已添加失败复盘')}>失败复盘</button>
        <button onClick={() => updateSub(sub.id, (item) => { item.timelineView = !item.timelineView; }, '已切换时间线视图')}>{sub.timelineView ? '收起时间线' : '时间线'}</button>
        <button onClick={() => updateSub(sub.id, (item) => { item.compareView = !item.compareView; }, '已切换对比视图')}>{sub.compareView ? '收起对比' : '对比视图'}</button>
      </div>
      <div className="experiment-create-row edit-only">
        <button className="btn-ghost" onClick={() => updateSub(sub.id, (item) => {
          item.experiments.unshift(createBlankExperiment(item, { inheritLast: true }));
        }, '已新建实验（沿用上次条件）')}>+ 一键新建（沿用上次条件）</button>
        <button className="btn-ghost" onClick={() => updateSub(sub.id, (item) => {
          item.experiments.unshift(createBlankExperiment(item));
        }, '已新建空白实验')}>+ 新建空白实验</button>
      </div>
      {sub.timelineView && (
        <div className="experiment-timeline">
          {experiments.length ? experiments.map((exp) => (
            <div className="experiment-timeline-item" key={exp.id}>
              <b>{exp.code || '待编号'}</b>
              <span>{exp.date || todayIso()}</span>
              <strong>{exp.title}</strong>
              <em>{exp.result || 'pending'}</em>
            </div>
          )) : <p className="muted">暂无实验可生成时间线。</p>}
        </div>
      )}
      {sub.compareView && (
        <div className="experiment-compare">
          <table>
            <thead><tr><th>编号</th><th>日期</th><th>标题</th><th>类型</th><th>状态</th><th>阶段结论</th></tr></thead>
            <tbody>
              {experiments.map((exp) => (
                <tr key={exp.id}>
                  <td>{exp.code || '待编号'}</td>
                  <td>{exp.date}</td>
                  <td>{exp.title}</td>
                  <td>{getExperimentModeMeta(exp).label}</td>
                  <td>{getExperimentModeMeta(exp)[exp.result || 'pending']}</td>
                  <td>{stripHtml(exp.stageConclusion || '').slice(0, 60)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {experiments.map((exp) => {
        const modeMeta = getExperimentModeMeta(exp);
        const mode = exp.fieldMode && EXPERIMENT_MODE_META[exp.fieldMode]
          ? exp.fieldMode
          : Object.keys(EXPERIMENT_MODE_META).find((key) => EXPERIMENT_MODE_META[key] === modeMeta) || 'reaction';
        const showFailureReason = modeMeta.showFailureReason === true || (modeMeta.showFailureReason === 'failed' && exp.result === 'failed');
        return (
        <article className="experiment-card" key={exp.id}>
          <div className="experiment-mode-row edit-only">
            <strong>{exp.code || '待编号'}</strong>
            <label>
              <span>实验类型</span>
              <select value={mode} onChange={(event) => updateSub(sub.id, (item) => {
                setExperimentMode(item.experiments.find((candidate) => candidate.id === exp.id), event.target.value);
              }, `已切换为${EXPERIMENT_MODE_META[event.target.value]?.label || '反应'}`)}>
                {Object.entries(EXPERIMENT_MODE_META).map(([value, meta]) => <option value={value} key={value}>{meta.label}</option>)}
              </select>
            </label>
            <span>{modeMeta.contentPlaceholder}</span>
          </div>
          <div className="experiment-top">
            <DeferredValueInput
              value={exp.title}
              ariaLabel="实验标题"
              onCommit={(value) => updateSub(sub.id, (item, section) => {
                const target = item.experiments.find((e) => e.id === exp.id);
                target.title = value;
                ensureExperimentIdentityUnique(section, target);
              }, '已保存实验标题')}
            />
            <DeferredValueInput type="date" ariaLabel="实验日期" value={exp.date || todayIso()} onCommit={(value) => updateSub(sub.id, (item, section) => {
              const target = item.experiments.find((e) => e.id === exp.id);
              target.date = value;
              ensureExperimentIdentityUnique(section, target);
            }, '已保存实验日期')} />
            <select value={exp.result || 'pending'} onChange={(event) => updateSub(sub.id, (item) => { item.experiments.find((e) => e.id === exp.id).result = event.target.value; }, '已保存实验状态')}>
              <option value="pending">{modeMeta.statusPrefix}：{modeMeta.pending}</option>
              <option value="success">{modeMeta.statusPrefix}：{modeMeta.success}</option>
              <option value="failed">{modeMeta.statusPrefix}：{modeMeta.failed}</option>
            </select>
          </div>
          <div className="experiment-field-grid edit-only">
            <DeferredValueInput
              ariaLabel={`${exp.title || '实验'}关键条件`}
              list={conditionHistoryId}
              value={exp.conditions || ''}
              placeholder={modeMeta.fields.conditions}
              onCommit={(value) => {
                updateSub(sub.id, (item) => { item.experiments.find((e) => e.id === exp.id).conditions = value; }, '已保存实验条件');
                rememberCondition(value);
              }}
            />
            <DeferredValueInput
              ariaLabel={`${exp.title || '实验'}收率`}
              type={mode === 'reaction' ? 'number' : 'text'}
              step={mode === 'reaction' ? '0.1' : undefined}
              min={mode === 'reaction' ? '0' : undefined}
              max={mode === 'reaction' ? '100' : undefined}
              value={exp.yield || ''}
              placeholder={modeMeta.fields.yield}
              onCommit={(value) => updateSub(sub.id, (item) => { item.experiments.find((e) => e.id === exp.id).yield = value; }, '已保存实验收率')}
            />
            <DeferredValueInput
              ariaLabel={`${exp.title || '实验'}选择性`}
              value={exp.selectivity || ''}
              placeholder={modeMeta.fields.selectivity}
              onCommit={(value) => updateSub(sub.id, (item) => { item.experiments.find((e) => e.id === exp.id).selectivity = value; }, '已保存实验选择性')}
            />
          </div>
          {showFailureReason && (
            <DeferredValueInput className="experiment-failure-reason edit-only" placeholder="失败原因与排查思路" value={exp.failureReason || ''} onCommit={(value) => updateSub(sub.id, (item) => { item.experiments.find((e) => e.id === exp.id).failureReason = value; }, '已保存失败原因')} />
          )}
          <div className="experiment-card-actions edit-only">
            <button className="btn-ghost danger" onClick={() => onOpenModal({
              type: 'confirmAction',
              heading: '删除实验记录',
              itemTitle: exp.title || '实验记录',
              description: `日期：${exp.date || todayIso()}。实验正文、排查记录、阶段结论和文献引用会一起进入回收站。`,
              consequence: '不会立即永久删除数据。',
              confirmLabel: '移入回收站',
              onConfirm: () => onSave((next) => {
                moveExperimentToRecycleBin(next, sub.id, exp.id);
              }, '已将实验记录移入回收站')
            })}>删除实验</button>
          </div>
          <div className="experiment-reference-panel edit-only">
            <select value="" onChange={(event) => {
              const paperId = event.target.value;
              if (!paperId) return;
              onSave((next) => {
                bindExperimentReference(next, sub.id, exp.id, paperId);
              }, '已绑定参考文献');
            }}>
              <option value="">绑定参考文献</option>
              {paperLibrary.map((paper) => <option value={paper.id} key={paper.id}>{paper.title || paper.doi || '未命名论文'}</option>)}
            </select>
            {modeMeta.showFailureButton && <button onClick={() => onSave((next) => {
              saveExperimentToFailureLibrary(next, sub.id, exp.id);
            }, '已保存到失败库')}>保存到失败库</button>}
          </div>
          {(exp.references || []).length ? (
            <div className="experiment-reference-list">
              {(exp.references || []).map((paperId) => {
                const paper = paperById.get(paperId);
                return (
                  <span key={paperId}>
                    {paper?.title || paper?.doi || paperId}
                    <button className="edit-only" onClick={() => onSave((next) => {
                      unbindExperimentReference(next, sub.id, exp.id, paperId);
                    }, '已解绑参考文献')}>×</button>
                  </span>
                );
              })}
            </div>
          ) : null}
          <RichEditor title={exp.title || '实验记录'} html={exp.content || ''} placeholder={modeMeta.contentPlaceholder} onSave={(html) => updateSub(sub.id, (item) => { item.experiments.find((e) => e.id === exp.id).content = html; }, '已保存实验内容')} />
          <div className="experiment-grid">
            <RichEditor title={`${exp.title || '实验'} · ${modeMeta.troubleshootingTitle}`} html={exp.troubleshooting || ''} placeholder={modeMeta.troubleshootingPlaceholder} onSave={(html) => updateSub(sub.id, (item) => { item.experiments.find((e) => e.id === exp.id).troubleshooting = html; }, '已保存排查记录')} />
            <RichEditor title={`${exp.title || '实验'} · ${modeMeta.conclusionTitle}`} html={exp.stageConclusion || ''} placeholder={modeMeta.conclusionPlaceholder} onSave={(html) => updateSub(sub.id, (item) => { item.experiments.find((e) => e.id === exp.id).stageConclusion = html; }, '已保存阶段结论')} />
          </div>
        </article>
        );
      })}
      <datalist id={conditionHistoryId}>
        {fieldHistory.conditions.map((condition) => <option value={condition} key={condition} />)}
      </datalist>
      {!experiments.length && <EmptyState title="暂无实验记录" note="先用反应、表征、数据分析或失败复盘模板记录一次实验。" />}
    </div>
  );
}

function LiteratureEditor({ sub, data, updateSub, onSave, onOpenModal, onOpenSection }) {
  const [busyPaperId, setBusyPaperId] = useState('');
  const [doiError, setDoiError] = useState('');
  const sourceSectionId = data.sections.find((section) => (section.subsections || []).some((item) => item.id === sub.id))?.id || '';
  const copyPaperToCategory = (item, paper, targetName) => {
    let target = item.categories.find((category) => category.name === targetName);
    if (!target) {
      target = { id: createId('cat'), name: targetName, papers: [] };
      item.categories.unshift(target);
    }
    const exists = target.papers.some((candidate) => candidate.doi && paper.doi && candidate.doi === paper.doi);
    if (!exists) target.papers.unshift({ ...paper, id: createId('paper'), favorite: targetName, expanded: false });
  };

  const focusDuplicate = (location) => {
    if (!location) return false;
    onSave((next) => {
      if (location.source === 'paperLibrary') {
        const paper = (next.paperLibrary || []).find((item) => item.id === location.paperId);
        if (paper) paper.expanded = true;
      } else {
        const section = next.sections.find((item) => item.id === location.sectionId);
        const subsection = section?.subsections?.find((item) => item.id === location.subId);
        const category = subsection?.categories?.find((item) => item.id === location.catId);
        const paper = category?.papers?.find((item) => item.id === location.paperId);
        if (paper) paper.expanded = true;
      }
    }, '检测到重复 DOI，已定位已有文献');
    if (location.source === 'paperLibrary') onOpenModal({ type: 'paperLibrary' });
    else {
      onOpenSection(location.sectionId);
      window.setTimeout(() => document.querySelector(`[data-subsection-id="${location.subId}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 120);
    }
    return true;
  };

  const refreshPaperByDoi = async (paper, categoryId) => {
    const normalized = normalizeDoi(paper.doi);
    if (!normalized) {
      setDoiError('请先填写 DOI');
      return;
    }
    const duplicate = findDuplicatePaperDoiLocation(data, normalized, paper.id);
    if (duplicate && focusDuplicate(duplicate)) return;
    setBusyPaperId(paper.id);
    setDoiError('');
    try {
      const metadata = await fetchDoiMetadata(normalized);
      updateSub(sub.id, (item) => Object.assign(findPaper(item, categoryId, paper.id), metadata), metadata.abstract ? '文献与摘要已抓取' : '文献元数据已抓取');
    } catch (error) {
      setDoiError(error?.message || 'DOI 抓取失败');
    } finally {
      setBusyPaperId('');
    }
  };

  const commitPaperDoi = (paper, categoryId, value) => {
    const normalized = normalizeDoi(value);
    const duplicate = normalized ? findDuplicatePaperDoiLocation(data, normalized, paper.id) : null;
    if (duplicate && focusDuplicate(duplicate)) return paper.doi || '';
    updateSub(sub.id, (item) => { findPaper(item, categoryId, paper.id).doi = normalized; }, '已规范化 DOI');
    return normalized;
  };

  return (
    <div className="literature-list">
      <div className="inline-actions edit-only">
        <button onClick={() => updateSub(sub.id, (item) => {
          item.categories.push({ id: createId('cat'), name: `新分类 ${item.categories.length + 1}`, papers: [] });
        }, '已添加分类')}>添加分类</button>
      </div>
      {doiError && <p className="doi-fetch-error" role="alert">{doiError}</p>}
      {(sub.categories || []).map((category) => (
        <section className="paper-category" key={category.id}>
          <div className="paper-category-head">
            <input value={category.name} onChange={(event) => updateSub(sub.id, (item) => { item.categories.find((cat) => cat.id === category.id).name = event.target.value; }, '已保存分类')} />
            <button className="btn-ghost edit-only" onClick={() => updateSub(sub.id, (item) => {
              item.categories.find((cat) => cat.id === category.id).papers.unshift({ id: createId('paper'), title: '未命名文献', authors: '', journal: '', year: '', doi: '', note: '', expanded: true });
            }, '已添加文献')}>+ 文献</button>
          </div>
          {(category.papers || []).map((paper) => (
            <article className={`paper-card ${paper.expanded === false ? 'is-collapsed' : ''}`} key={paper.id}>
              <div className="paper-card-head">
                <input value={paper.title} onChange={(event) => updateSub(sub.id, (item) => { findPaper(item, category.id, paper.id).title = event.target.value; }, '已保存文献标题')} />
                <div className="paper-actions edit-only">
                  <button onClick={() => updateSub(sub.id, (item) => { findPaper(item, category.id, paper.id).expanded = paper.expanded === false; }, paper.expanded === false ? '已展开文献' : '已收起文献')}>{paper.expanded === false ? '展开' : '收起'}</button>
                  <button onClick={() => updateSub(sub.id, (item) => copyPaperToCategory(item, paper, '核心文献'), '已收藏到核心')}>收藏到核心</button>
                  <button onClick={() => updateSub(sub.id, (item) => copyPaperToCategory(item, paper, '重点文献'), '已收藏到重点')}>收藏到重点</button>
                  <button onClick={() => onOpenModal({
                    type: 'confirmAction',
                    heading: '删除方向文献',
                    itemTitle: stripHtml(paper.title || '') || paper.doi || '未命名文献',
                    description: `来源分类：${category.name}。论文元数据、双语摘要和笔记会一起进入回收站。`,
                    consequence: '不会立即永久删除数据。',
                    confirmLabel: '移入回收站',
                    onConfirm: () => onSave((next) => {
                      moveLiteraturePaperToRecycleBin(next, sourceSectionId, sub.id, category.id, paper.id);
                    }, '已将方向文献移入回收站')
                  })}>删除文献</button>
                </div>
              </div>
              {paper.expanded === false ? (
                <p className="paper-summary">{[paper.authors, paper.journal, paper.year, paper.doi].filter(Boolean).join(' · ') || '已收起文献详情'}</p>
              ) : (
                <>
                  <div className="paper-meta">
                    <input placeholder="作者" value={paper.authors || ''} onChange={(event) => updateSub(sub.id, (item) => { findPaper(item, category.id, paper.id).authors = event.target.value; }, '已保存作者')} />
                    <input placeholder="期刊" value={paper.journal || ''} onChange={(event) => updateSub(sub.id, (item) => { findPaper(item, category.id, paper.id).journal = event.target.value; }, '已保存期刊')} />
                    <input placeholder="年份" value={paper.year || ''} onChange={(event) => updateSub(sub.id, (item) => { findPaper(item, category.id, paper.id).year = event.target.value; }, '已保存年份')} />
                    <div className="paper-doi-field">
                      <DoiInput value={paper.doi || ''} onCommit={(value) => commitPaperDoi(paper, category.id, value)} />
                      <button className="btn-ghost edit-only" disabled={Boolean(busyPaperId)} onClick={() => refreshPaperByDoi(paper, category.id)}>{busyPaperId === paper.id ? '抓取中…' : 'DOI 抓取'}</button>
                    </div>
                  </div>
                  {(paper.abstractEn || paper.abstract || paper.abstractZh) && (
                    <div className="paper-abstract-grid">
                      <textarea rows={4} value={paper.abstractEn || paper.abstract || ''} onChange={(event) => updateSub(sub.id, (item) => { const target = findPaper(item, category.id, paper.id); target.abstractEn = event.target.value; target.abstract = event.target.value; }, '已保存英文摘要')} placeholder="英文摘要" />
                      <textarea rows={4} value={paper.abstractZh || ''} onChange={(event) => updateSub(sub.id, (item) => { findPaper(item, category.id, paper.id).abstractZh = event.target.value; }, '已保存中文摘要')} placeholder="中文摘要" />
                    </div>
                  )}
                  <RichEditor title={paper.title || '文献笔记'} html={paper.note || ''} placeholder="摘要、笔记、可引用句子" onSave={(html) => updateSub(sub.id, (item) => { findPaper(item, category.id, paper.id).note = html; }, '已保存文献笔记')} />
                </>
              )}
            </article>
          ))}
        </section>
      ))}
    </div>
  );
}

function DoiInput({ value, onCommit }) {
  const [draft, setDraft] = useState(value || '');
  useEffect(() => setDraft(value || ''), [value]);
  const commit = () => setDraft(onCommit(draft));
  return (
    <input
      aria-label="DOI"
      placeholder="DOI 或 https://doi.org/..."
      value={draft}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={commit}
      onKeyDown={(event) => {
        if (event.key === 'Enter') event.currentTarget.blur();
        if (event.key === 'Escape') setDraft(value || '');
      }}
    />
  );
}

function DraftEditor({ sub, updateSub }) {
  const canvasRef = useRef(null);
  const boardWrapRef = useRef(null);
  const strokeRef = useRef(null);
  const panRef = useRef(null);
  const [drawing, setDrawing] = useState(false);
  const [noteEditor, setNoteEditor] = useState(null);
  const [draggingNote, setDraggingNote] = useState(null);
  const draftState = normalizeDraftState(sub.draftState || {});

  useEffect(() => {
    if (!draftState.fullscreen) return undefined;
    document.body.classList.add('draft-canvas-open');
    const handleFullscreenKey = (event) => {
      if (event.key !== 'Escape') return;
      updateSub(sub.id, (item) => {
        item.draftState = updateDraftViewport(item.draftState || {}, { fullscreen: false });
      }, '已退出全屏草稿');
    };
    window.addEventListener('keydown', handleFullscreenKey);
    return () => {
      document.body.classList.remove('draft-canvas-open');
      window.removeEventListener('keydown', handleFullscreenKey);
    };
  }, [draftState.fullscreen, sub.id, updateSub]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const paperColor = getComputedStyle(document.body).getPropertyValue('--bg-card') || '#fff';
    ctx.fillStyle = paperColor;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.save();
    ctx.translate(draftState.view.x, draftState.view.y);
    ctx.scale(draftState.view.scale, draftState.view.scale);
    for (const stroke of draftState.strokes) {
      ctx.fillStyle = stroke.tool === 'eraser' ? paperColor : stroke.color;
      for (const point of stroke.points) {
        ctx.beginPath();
        ctx.arc(point.x, point.y, stroke.tool === 'eraser' ? stroke.width * 2.4 : stroke.width, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    ctx.restore();
  }, [sub.id, sub.draftState?.storage?.updatedAt, sub.draftState?.strokes?.length, draftState.view.x, draftState.view.y, draftState.view.scale]);

  const getPoint = (event) => {
    const canvas = canvasRef.current;
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((((event.clientX - rect.left) / rect.width) * canvas.width) - draftState.view.x) / draftState.view.scale,
      y: ((((event.clientY - rect.top) / rect.height) * canvas.height) - draftState.view.y) / draftState.view.scale,
      p: event.pressure || 0.5
    };
  };

  const drawPoint = (point) => {
    const canvas = canvasRef.current;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = draftState.tool === 'eraser'
      ? (getComputedStyle(document.body).getPropertyValue('--bg-card') || '#fff')
      : draftState.color;
    ctx.save();
    ctx.translate(draftState.view.x, draftState.view.y);
    ctx.scale(draftState.view.scale, draftState.view.scale);
    ctx.beginPath();
    ctx.arc(point.x, point.y, draftState.tool === 'eraser' ? draftState.width * 2.4 : draftState.width, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  };

  const startDrawing = (event) => {
    event.currentTarget.setPointerCapture?.(event.pointerId);
    if (draftState.tool === 'pan') {
      panRef.current = { x: event.clientX, y: event.clientY, view: draftState.view };
      setDrawing(true);
      return;
    }
    const point = getPoint(event);
    if (draftState.tool === 'lasso') {
      strokeRef.current = { tool: 'lasso', points: [point] };
      setDrawing(true);
      return;
    }
    strokeRef.current = {
      id: createId('stroke'),
      tool: draftState.tool,
      color: draftState.color,
      width: draftState.tool === 'eraser' ? Math.max(4, draftState.width) : draftState.width,
      points: [point]
    };
    setDrawing(true);
    drawPoint(point);
  };

  const draw = (event) => {
    if (drawing && panRef.current) return;
    if (!drawing || !strokeRef.current) return;
    const point = getPoint(event);
    strokeRef.current.points.push(point);
    if (strokeRef.current.tool === 'lasso') return;
    drawPoint(point);
  };

  const finishDrawing = (event) => {
    if (panRef.current) {
      const pan = panRef.current;
      panRef.current = null;
      setDrawing(false);
      updateSub(sub.id, (item) => {
        item.draftState = updateDraftViewport(item.draftState || {}, {
          panBy: {
            x: event?.clientX ? event.clientX - pan.x : 0,
            y: event?.clientY ? event.clientY - pan.y : 0
          }
        });
      }, '已移动草稿视图');
      return;
    }
    if (!strokeRef.current) {
      setDrawing(false);
      return;
    }
    const stroke = strokeRef.current;
    strokeRef.current = null;
    setDrawing(false);
    if (stroke.tool === 'lasso') {
      const xs = stroke.points.map((point) => point.x);
      const ys = stroke.points.map((point) => point.y);
      updateSub(sub.id, (item) => {
        item.draftState = selectDraftStrokesInBounds(item.draftState || {}, {
          x1: Math.min(...xs),
          y1: Math.min(...ys),
          x2: Math.max(...xs),
          y2: Math.max(...ys)
        });
      }, '已套索选择草稿笔触');
      return;
    }
    updateSub(sub.id, (item) => {
      item.draftState = normalizeDraftState({
        ...(item.draftState || {}),
        strokes: [...(item.draftState?.strokes || []), stroke],
        undoStack: [],
        redoStack: [],
        storage: { updatedAt: Date.now() }
      });
    }, '已保存草稿笔触');
  };

  const openNewNote = (text = '') => {
    setNoteEditor({
      id: '',
      text,
      color: '#fef3c7',
      x: Math.max(24, Math.round((420 - draftState.view.x) / draftState.view.scale)),
      y: Math.max(24, Math.round((180 - draftState.view.y) / draftState.view.scale))
    });
  };

  const saveStickyNote = () => {
    if (!noteEditor?.text?.trim()) return;
    updateSub(sub.id, (item) => {
      item.draftState = noteEditor.id
        ? updateDraftStickyNote(item.draftState || {}, noteEditor.id, noteEditor)
        : addDraftStickyNote(item.draftState || {}, noteEditor);
    }, noteEditor.id ? '已更新草稿文字便签' : '已添加草稿文字便签');
    setNoteEditor(null);
  };

  const beginNoteDrag = (event, note) => {
    event.preventDefault();
    event.stopPropagation();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    setDraggingNote({ id: note.id, startX: event.clientX, startY: event.clientY, dx: 0, dy: 0 });
  };

  const moveNote = (event) => {
    if (!draggingNote) return;
    event.preventDefault();
    setDraggingNote((current) => current ? { ...current, dx: event.clientX - current.startX, dy: event.clientY - current.startY } : null);
  };

  const finishNoteDrag = (event, note) => {
    if (!draggingNote || draggingNote.id !== note.id) return;
    event.preventDefault();
    event.stopPropagation();
    const rect = boardWrapRef.current?.getBoundingClientRect();
    const ratioX = rect?.width ? 1100 / rect.width : 1;
    const ratioY = rect?.height ? 540 / rect.height : 1;
    const x = note.x + (draggingNote.dx * ratioX) / draftState.view.scale;
    const y = note.y + (draggingNote.dy * ratioY) / draftState.view.scale;
    updateSub(sub.id, (item) => {
      item.draftState = updateDraftStickyNote(item.draftState || {}, note.id, { x, y });
    }, '已移动草稿文字便签');
    setDraggingNote(null);
  };

  const notesToBody = () => {
    if (!draftState.stickyNotes.length) return;
    const noteHtml = draftState.stickyNotes.map((note) => `<blockquote>${escapeHtml(note.text).replace(/\n/g, '<br>')}</blockquote>`).join('');
    updateSub(sub.id, (item) => {
      const current = normalizeDraftState(item.draftState || {});
      item.draftState = normalizeDraftState({ ...current, notes: `${current.notes || ''}<h4>草稿便签</h4>${noteHtml}` });
    }, '已将便签写入正文');
  };

  const bodyToNote = () => {
    const text = stripHtml(draftState.notes || '').slice(0, 800);
    if (!text) return;
    openNewNote(text);
  };

  return (
    <div className={`draft-canvas-shell ${draftState.fullscreen ? 'draft-fullscreen' : ''}`}>
      <div className="draft-canvas-toolbar">
        <button className={`draft-chip ${draftState.tool === 'pen' ? 'active' : ''}`} onClick={() => updateSub(sub.id, (item) => {
          item.draftState = normalizeDraftState({ ...(item.draftState || {}), tool: 'pen' });
        }, '已切换画笔')}>画笔</button>
        <button className={`draft-chip ${draftState.tool === 'eraser' ? 'active' : ''}`} onClick={() => updateSub(sub.id, (item) => {
          item.draftState = normalizeDraftState({ ...(item.draftState || {}), tool: 'eraser' });
        }, '已切换橡皮擦')}>橡皮擦</button>
        <button className={`draft-chip ${draftState.tool === 'pan' ? 'active' : ''}`} onClick={() => updateSub(sub.id, (item) => {
          item.draftState = updateDraftViewport(item.draftState || {}, { tool: 'pan' });
        }, '已切换拖动画布')}>拖动</button>
        <button className={`draft-chip ${draftState.tool === 'lasso' ? 'active' : ''}`} onClick={() => updateSub(sub.id, (item) => {
          item.draftState = updateDraftViewport(item.draftState || {}, { tool: 'lasso' });
        }, '已切换套索')}>套索</button>
        <button className="draft-chip" onClick={() => openNewNote()}>草稿文字便签</button>
        <input type="color" value={draftState.color} onChange={(event) => updateSub(sub.id, (item) => {
          item.draftState = normalizeDraftState({ ...(item.draftState || {}), color: event.target.value });
        }, '已保存画笔颜色')} />
        <label className="draft-width">
          <span>{draftState.width.toFixed(1)}</span>
          <input type="range" min="1" max="12" step="0.5" value={draftState.width} onChange={(event) => updateSub(sub.id, (item) => {
            item.draftState = normalizeDraftState({ ...(item.draftState || {}), width: Number(event.target.value) });
          }, '已保存画笔粗细')} />
        </label>
        <button className="draft-chip" onClick={() => {
          const canvas = canvasRef.current;
          canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
          updateSub(sub.id, (item) => {
            item.draftState = normalizeDraftState({ ...(item.draftState || {}), strokes: [], undoStack: draftState.strokes, redoStack: [], storage: { updatedAt: Date.now() } });
          }, '已清空草稿');
        }}>清空</button>
        <button className="draft-chip" disabled={!draftState.strokes.length} onClick={() => updateSub(sub.id, (item) => {
          const current = normalizeDraftState(item.draftState || {});
          const strokes = current.strokes.slice();
          const removed = strokes.pop();
          item.draftState = normalizeDraftState({
            ...current,
            strokes,
            undoStack: removed ? [...current.undoStack, removed] : current.undoStack,
            storage: { updatedAt: Date.now() }
          });
        }, '已撤销草稿笔触')}>撤销</button>
        <button className="draft-chip" disabled={!draftState.undoStack.length} onClick={() => updateSub(sub.id, (item) => {
          const current = normalizeDraftState(item.draftState || {});
          const undoStack = current.undoStack.slice();
          const restored = undoStack.pop();
          item.draftState = normalizeDraftState({
            ...current,
            strokes: restored ? [...current.strokes, restored] : current.strokes,
            undoStack,
            storage: { updatedAt: Date.now() }
          });
        }, '已重做草稿笔触')}>重做</button>
        <button className="draft-chip" onClick={() => updateSub(sub.id, (item) => {
          item.draftState = updateDraftViewport(item.draftState || {}, { zoomDelta: -0.15 });
        }, '已缩小草稿')}>-</button>
        <button className="draft-chip" onClick={() => updateSub(sub.id, (item) => {
          item.draftState = updateDraftViewport(item.draftState || {}, { zoomDelta: 0.15 });
        }, '已放大草稿')}>+</button>
        <button className="draft-chip" onClick={() => updateSub(sub.id, (item) => {
          const current = normalizeDraftState(item.draftState || {});
          item.draftState = updateDraftViewport(current, { fullscreen: !current.fullscreen });
        }, draftState.fullscreen ? '已退出全屏草稿' : '已进入全屏草稿')}>{draftState.fullscreen ? '退出全屏' : '全屏'}</button>
        <button className="draft-chip" disabled={!draftState.selectedStrokeIds.length} onClick={() => updateSub(sub.id, (item) => {
          item.draftState = deleteSelectedDraftStrokes(item.draftState || {});
        }, '已删除选中笔触')}>删除选中</button>
        <button className="draft-chip" disabled={!draftState.stickyNotes.length} onClick={notesToBody}>便签写入正文</button>
        <button className="draft-chip" disabled={!stripHtml(draftState.notes || '')} onClick={bodyToNote}>正文贴回草稿</button>
      </div>
      <div className="draft-storage-meta">
        <span>笔触 {draftState.storage.strokeCount}</span>
        <span>便签 {draftState.storage.noteCount}</span>
        <span>IndexedDB 分片 {draftState.storage.chunkCount}</span>
        <span>缩放 {draftState.view.scale.toFixed(2)}x</span>
        <span>选择 {draftState.selectedStrokeIds.length}</span>
      </div>
      <div className="draft-board-wrap" ref={boardWrapRef}>
        <canvas
          ref={canvasRef}
          className="draft-board"
          width="1100"
          height="540"
          onPointerDown={startDrawing}
          onPointerMove={draw}
          onPointerUp={finishDrawing}
          onPointerCancel={finishDrawing}
          onPointerLeave={finishDrawing}
        />
        <div className="draft-sticky-layer">
          {draftState.stickyNotes.map((note) => {
            const dragging = draggingNote?.id === note.id ? draggingNote : null;
            return (
              <article
                className={`draft-sticky-note ${dragging ? 'dragging' : ''}`}
                key={note.id}
                style={{
                  left: `${((note.x * draftState.view.scale + draftState.view.x) / 1100) * 100}%`,
                  top: `${((note.y * draftState.view.scale + draftState.view.y) / 540) * 100}%`,
                  background: note.color,
                  transform: `translate(${dragging?.dx || 0}px, ${dragging?.dy || 0}px)`
                }}
              >
                <div
                  className="draft-sticky-handle"
                  onPointerDown={(event) => beginNoteDrag(event, note)}
                  onPointerMove={moveNote}
                  onPointerUp={(event) => finishNoteDrag(event, note)}
                  onPointerCancel={(event) => finishNoteDrag(event, note)}
                >
                  <span>拖动便签</span>
                  <button type="button" onPointerDown={(event) => event.stopPropagation()} onClick={() => setNoteEditor(note)}>编辑</button>
                </div>
                <p>{note.text}</p>
              </article>
            );
          })}
        </div>
      </div>
      <RichEditor title={`${sub.title} · 草稿旁注`} html={draftState.notes || ''} placeholder="草稿旁注和推演说明" onSave={(html) => updateSub(sub.id, (item) => {
        item.draftState = normalizeDraftState({ ...(item.draftState || {}), notes: html });
      }, '已保存草稿旁注')} />
      {noteEditor && (
        <div className="draft-note-overlay" onMouseDown={() => setNoteEditor(null)}>
          <div className="draft-note-dialog" onMouseDown={(event) => event.stopPropagation()}>
            <button type="button" className="modal-close" onClick={() => setNoteEditor(null)}>×</button>
            <h3>{noteEditor.id ? '编辑草稿文字便签' : '新增草稿文字便签'}</h3>
            <textarea rows={7} autoFocus value={noteEditor.text} onChange={(event) => setNoteEditor({ ...noteEditor, text: event.target.value })} placeholder="写下要贴在画布上的想法" />
            <div className="draft-note-fields">
              <label>颜色<input type="color" value={noteEditor.color} onChange={(event) => setNoteEditor({ ...noteEditor, color: event.target.value })} /></label>
              <label>X<input type="number" min="0" max="1040" value={Math.round(noteEditor.x)} onChange={(event) => setNoteEditor({ ...noteEditor, x: Number(event.target.value) })} /></label>
              <label>Y<input type="number" min="0" max="500" value={Math.round(noteEditor.y)} onChange={(event) => setNoteEditor({ ...noteEditor, y: Number(event.target.value) })} /></label>
            </div>
            <div className="modal-actions">
              {noteEditor.id && <button type="button" className="btn-ghost danger" onClick={() => {
                updateSub(sub.id, (item) => {
                  item.draftState = deleteDraftStickyNote(item.draftState || {}, noteEditor.id);
                }, '已删除草稿文字便签');
                setNoteEditor(null);
              }}>删除便签</button>}
              <button type="button" className="btn-ghost" onClick={() => setNoteEditor(null)}>取消</button>
              <button type="button" className="btn-primary" disabled={!noteEditor.text.trim()} onClick={saveStickyNote}>保存便签</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function ScheduleView({ section, data, selectedDate, calendarDate, onSelectDate, onCalendarDate, onSave, onOpenModal, onOpenSection }) {
  const [directionFilter, setDirectionFilter] = useState('');
  const year = calendarDate.getFullYear();
  const month = calendarDate.getMonth();
  const firstDay = new Date(year, month, 1).getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const monthPrefix = `${year}-${String(month + 1).padStart(2, '0')}-`;
  const events = (section.events || []).filter((event) => matchesDirection(event, directionFilter));
  const selectedEvents = events.filter((event) => event.date === selectedDate);
  const today = todayIso();
  const monthEvents = events.filter((event) => event.date?.startsWith(monthPrefix));
  const upcoming = getUpcomingEvents(events, today, 7);
  const monthTags = getMonthCalendarTags(year, month);
  const selectedDayMeta = [getHolidayDisplayName(selectedDate), getSolarTermName(selectedDate)].filter(Boolean).join(' / ');
  const expDiary = getSectionByKind(data, 'experiment-diary');
  const litDiary = getSectionByKind(data, 'literature-diary');
  const cells = [];
  for (let i = 0; i < firstDay; i += 1) cells.push(null);
  for (let day = 1; day <= daysInMonth; day += 1) cells.push(`${monthPrefix}${String(day).padStart(2, '0')}`);
  return (
    <div className="schedule-stage2-shell">
      <section className="schedule-hero">
        <div className="schedule-hero-main">
          <div className="schedule-hero-copy">
            <div className="schedule-hero-kicker">Schedule Desk</div>
            <h2>{section.title}</h2>
            <p className="schedule-hero-month">{year} 年 {month + 1} 月</p>
            <p className="schedule-hero-subtitle">先处理今天和未来 7 天的任务，再回看月历，把当日安排收拢到一个清晰视图里。</p>
          </div>
          <div className="schedule-hero-meta"><span className="schedule-chip">{selectedDate}</span><span className="schedule-chip">当日任务 {selectedEvents.length} 项</span><span className="schedule-chip">7 天内待办 {upcoming.length} 项</span></div>
        </div>
        <div className="schedule-hero-actions">
          <DirectionSelect data={data} value={directionFilter} onChange={setDirectionFilter} includeAll ariaLabel="筛选日程研究方向" />
          <button className="btn-primary" onClick={() => onSelectDate(today)}>回到今日</button>
          <button className="btn-ghost" onClick={() => onOpenModal({ type: 'scheduleTask', date: selectedDate })}>新增当天任务</button>
          <button className="btn-ghost" onClick={() => onOpenSection(expDiary.id)}>查看实验日记</button>
          <button className="btn-ghost" onClick={() => onOpenSection(litDiary.id)}>查看文献日记</button>
        </div>
        <div className="schedule-stat-grid schedule-stat-grid--four">
          <Stat label="本月安排" value={monthEvents.length} />
          <Stat label="当日待办" value={selectedEvents.filter((event) => !event.done).length} />
          <Stat label="当日完成" value={selectedEvents.filter((event) => event.done).length} />
          <Stat label="7 天内待办" value={upcoming.length} />
        </div>
      </section>
      <div className="schedule-main-grid">
        <div className="schedule-left-stack">
          <div className="month-strip schedule-month-strip">
            <div className="month-strip-heading"><strong>月份头部</strong><span>{monthNames[month]}</span></div>
            <div className="month-strip-items">
              {monthTags.length
                ? monthTags.map((item) => <span className={`${item.kind}-pill`} key={`${item.kind}-${item.text}`}>{item.text}</span>)
                : <span className="month-strip-empty">本月暂无已录入节假日与节气</span>}
            </div>
          </div>
          <section className="calendar-shell schedule-calendar-panel">
            <div className="schedule-calendar-toolbar">
              <div><strong>{year} 年 {month + 1} 月</strong><span>轻点日期查看当天安排与当日节奏</span></div>
              <div><button className="btn-icon" aria-label="上个月" onClick={() => onCalendarDate(new Date(year, month - 1, 1))}>‹</button><button className="btn-icon" aria-label="下个月" onClick={() => onCalendarDate(new Date(year, month + 1, 1))}>›</button></div>
            </div>
            <div className="calendar-weekdays">{weekdayNames.map((name) => <div key={name}>{name}</div>)}</div>
            <div className="calendar-grid">
            {cells.map((dateStr, index) => {
              if (!dateStr) return <div className="calendar-day other-month" key={`blank-${index}`} />;
              const dayEvents = events.filter((event) => event.date === dateStr);
              const expCount = expDiary.entries.filter((entry) => entry.date === dateStr).length;
              const litCount = litDiary.entries.filter((entry) => entry.date === dateStr).length;
              const holiday = getHolidayDisplayName(dateStr);
              const holidayBadge = getCalendarHolidayBadge(dateStr);
              const solarTerm = getSolarTermName(dateStr);
              return (
                <button key={dateStr} className={`calendar-day ${dateStr === today ? 'today' : ''} ${dateStr === selectedDate ? 'selected' : ''} ${holiday ? 'holiday' : ''} ${solarTerm ? 'solar-term' : ''}`} onClick={() => onSelectDate(dateStr)}>
                  <strong>{Number(dateStr.slice(-2))}</strong>
                  {holidayBadge && <span className="holiday-tag">{holidayBadge}</span>}
                  {solarTerm && <span className="solar-term-tag">{solarTerm}</span>}
                  <div className="calendar-task-list">{dayEvents.slice(0, 2).map((event) => <em key={event.id}>{event.text}</em>)}</div>
                  <div className="calendar-linked-pills">{expCount ? <span>E{expCount}</span> : null}{litCount ? <span>L{litCount}</span> : null}</div>
                  {dayEvents.length ? <small>{dayEvents.length} 项</small> : null}
                </button>
              );
            })}
            </div>
          </section>
        </div>
        <div className="schedule-right-stack">
          <section className="schedule-day-panel">
            <div className="panel-head">
              <div>
                <h3>当天安排</h3>
                <p>{selectedDate}{selectedDayMeta ? ` · ${selectedDayMeta}` : ''}</p>
              </div>
              <button onClick={() => onOpenModal({ type: 'scheduleTask', date: selectedDate })}>新增当天任务</button>
            </div>
            <div className="schedule-day-summary"><DashboardSummary value={selectedEvents.filter((event) => !event.done).length} label="待处理" /><DashboardSummary value={selectedEvents.filter((event) => event.done).length} label="已完成" /><DashboardSummary value={selectedEvents.length} label="当日总数" /></div>
            <div className="today-events-scroll">
              {selectedEvents.length ? selectedEvents.map((event) => (
                <article className="today-event-card" key={event.id}>
                  <label><input type="checkbox" checked={event.done} onChange={() => onSave((next) => {
                    const item = getSectionByKind(next, 'schedule').events.find((candidate) => candidate.id === event.id);
                    item.done = !item.done;
                  }, '已更新任务状态')} /> <span className={event.done ? 'done' : ''}>{event.text}</span></label>
                  <small>{getDirectionTitle(data, event.directionId)}</small>
                  <div className="today-event-actions edit-only">
                    <button className="btn-ghost" onClick={() => onOpenModal({ type: 'scheduleTask', date: event.date, eventId: event.id })}>编辑</button>
                    <button className="btn-ghost" onClick={() => onOpenModal({
                      type: 'confirmAction',
                      heading: '删除日程任务',
                      itemTitle: event.text,
                      description: `日期：${event.date}。删除后任务会进入回收站，可在工具中心恢复。`,
                      consequence: '不会立即永久删除数据。',
                      confirmLabel: '移入回收站',
                      onConfirm: () => onSave((next) => {
                        moveScheduleEventToRecycleBin(next, event.id);
                      }, '已将日程任务移入回收站')
                    })}>删除</button>
                  </div>
                </article>
              )) : <EmptyState title="当天还没有安排" note="先补一条最重要的任务会更容易开始。" />}
            </div>
          </section>
          <section className="schedule-upcoming-panel">
            <div className="panel-head"><div><h3>未来 7 天</h3><p>先盯住临近节点。</p></div></div>
            {upcoming.length ? upcoming.map((event) => <div className="upcoming-event-card" key={event.id}><span>{event.date}</span>{event.text}</div>) : <p className="muted">未来 7 天暂无安排</p>}
          </section>
          <section className="schedule-notes-panel">
            <div className="panel-head"><div><h3>今日小结</h3><p>写下今天的实验感受、问题、结论与下一步想法。</p></div></div>
            <RichEditor title={`${selectedDate} · 今日小结`} html={section.diaryNote || ''} placeholder="今天想记点什么？" onSave={(html) => onSave((next) => { getSectionByKind(next, 'schedule').diaryNote = html; }, '已保存今日小结')} />
          </section>
        </div>
      </div>
    </div>
  );
}

function DiaryEntryTextInput({ value = '', placeholder = '', ariaLabel = '', onCommit }) {
  const normalizedValue = String(value || '');
  const [draft, setDraft] = useState(normalizedValue);
  const cancelCommitRef = useRef(false);

  useEffect(() => setDraft(normalizedValue), [normalizedValue]);

  const commit = () => {
    if (cancelCommitRef.current) {
      cancelCommitRef.current = false;
      setDraft(normalizedValue);
      return;
    }
    if (draft !== normalizedValue) onCommit(draft);
  };

  return (
    <input
      aria-label={ariaLabel || undefined}
      placeholder={placeholder}
      value={draft}
      onChange={(event) => setDraft(event.target.value)}
      onBlur={commit}
      onKeyDown={(event) => {
        if (event.key === 'Enter') event.currentTarget.blur();
        if (event.key === 'Escape') {
          cancelCommitRef.current = true;
          setDraft(normalizedValue);
          event.currentTarget.blur();
        }
      }}
    />
  );
}

function DiaryView({ kind, section, data, selectedDate, onSelectDate, onSave, onOpenModal }) {
  const [directionFilter, setDirectionFilter] = useState('');
  const entries = (section.entries || []).filter((entry) => matchesDirection(entry, directionFilter));
  const [viewMode, setViewMode] = useState('month');
  const selectedEntries = entries.filter((entry) => entry.date === selectedDate);
  const latest = entries[0];
  const title = kind === 'experiment' ? '实验日记' : '文献日记';
  const copy = kind === 'experiment' ? '先把今天写完整，再切到附近日期，最后回看本周或本月实验流。' : '先看今天读了什么，再切换附近日期，最后回看本周或本月阅读流。';
  const selectedDateObject = new Date(`${selectedDate}T00:00:00`);
  const weekday = weekdayNames[selectedDateObject.getDay()];
  const activeDays = new Set(entries.map((entry) => entry.date)).size;
  const periodEntries = entries.filter((entry) => {
    if (viewMode === 'day') return entry.date === selectedDate;
    if (viewMode === 'month') return entry.date.slice(0, 7) === selectedDate.slice(0, 7);
    const diff = Math.round((new Date(`${entry.date}T00:00:00`).getTime() - selectedDateObject.getTime()) / 86400000);
    return diff >= -selectedDateObject.getDay() && diff < 7 - selectedDateObject.getDay();
  });
  const periodGroups = Object.values(periodEntries.reduce((groups, entry) => {
    (groups[entry.date] ||= { date: entry.date, entries: [] }).entries.push(entry);
    return groups;
  }, {})).sort((a, b) => b.date.localeCompare(a.date));
  const neighborDates = Array.from({ length: 7 }, (_, index) => shiftIsoDate(selectedDate, index - 3));
  const shiftPeriod = (direction) => {
    if (viewMode === 'day') onSelectDate(shiftIsoDate(selectedDate, direction));
    else if (viewMode === 'week') onSelectDate(shiftIsoDate(selectedDate, direction * 7));
    else {
      const date = new Date(`${selectedDate}T00:00:00`);
      date.setDate(1);
      date.setMonth(date.getMonth() + direction);
      onSelectDate(formatDate(date));
    }
  };
  const createSelectedDateEntry = () => onSave((next) => createDiaryEntry(next, kind, selectedDate), `已新增 ${selectedDate} 日记记录`);
  const createTodayEntry = () => {
    const today = todayIso();
    onSelectDate(today);
    onSave((next) => createDiaryEntry(next, kind, today), `已新增 ${today} 日记记录`);
  };
  const requestEntryDelete = (entry) => onOpenModal({
    type: 'confirmAction',
    heading: '删除日记记录',
    itemTitle: entry.title || `${selectedDate} 记录`,
    description: `日期：${entry.date}。删除后记录会进入回收站，可在工具中心恢复。`,
    consequence: '不会立即永久删除数据。',
    confirmLabel: '移入回收站',
    onConfirm: () => onSave((next) => {
      const target = getSectionByKind(next, section.kind);
      moveDiaryEntryToRecycleBin(next, target.id, entry.id);
    }, '已将日记记录移入回收站')
  });
  return (
    <div className="diary-stage2-shell">
      <section className={`diary-stage2-header ${kind === 'literature' ? 'diary-stage2-header--reading' : ''}`}>
        <div className="diary-stage2-top">
          <div className="diary-stage2-copy">
            <div className="diary-stage2-kicker">{kind === 'experiment' ? 'Experiment Diary' : 'Reading Ledger'}</div>
            <h2 className="diary-stage2-title">{title}</h2>
            <p className="diary-stage2-subtitle">{selectedDate} · {copy}</p>
          </div>
          <div className="diary-stage2-actions">
            <DirectionSelect data={data} value={directionFilter} onChange={setDirectionFilter} includeAll ariaLabel={`筛选${title}研究方向`} />
            {['month', 'week', 'day'].map((mode) => <button type="button" className={`btn-ghost ${viewMode === mode ? 'active' : ''}`} key={mode} onClick={() => setViewMode(mode)}>按{mode === 'month' ? '月' : mode === 'week' ? '周' : '日'}查看</button>)}
            <button type="button" className="btn-ghost" onClick={() => onOpenModal({ type: 'diaryMonthOverview', kind, month: selectedDate.slice(0, 7) })}>本月总览</button>
            <button type="button" className="btn-ghost" onClick={() => shiftPeriod(-1)}>上一{viewMode === 'month' ? '月' : viewMode === 'week' ? '周' : '天'}</button>
            <button type="button" className="btn-ghost" onClick={() => shiftPeriod(1)}>下一{viewMode === 'month' ? '月' : viewMode === 'week' ? '周' : '天'}</button>
            <button type="button" className="btn-ghost" onClick={() => onSelectDate(todayIso())}>回到今日</button>
            <button className="btn-primary" onClick={createTodayEntry}>记录今天</button>
          </div>
        </div>
        <div className="diary-stage2-statgrid">
          <Stat label={viewMode === 'month' ? '本月记录' : viewMode === 'week' ? '本周记录' : '当日记录'} value={periodEntries.length} />
          <Stat label="当前日期" value={selectedEntries.length} />
          <Stat label={kind === 'experiment' ? '累计实验天数' : '累计阅读天数'} value={activeDays} />
          <Stat label={kind === 'experiment' ? '累计实验记录' : '累计文献记录'} value={entries.length} />
        </div>
      </section>
      <div className="diary-focus-grid">
        <div className="diary-desktop-main-stack">
        <section className="diary-day-panel">
          <div className="diary-panel-head"><div><h3>{selectedDate}</h3><p>星期{weekday} · 当日共 {selectedEntries.length} 条{kind === 'experiment' ? '实验' : '文献'}记录</p></div><button className="btn-ghost" onClick={() => onOpenModal({ type: 'diaryDateDetail', kind, date: selectedDate })}>打开当天日期</button></div>
          {selectedEntries.length ? selectedEntries.map((entry) => (
            <article className="mobile-editor-entry" key={entry.id}>
              <div className="diary-entry-toolbar">
                <DiaryEntryTextInput ariaLabel="日记标题" value={entry.title} onCommit={(value) => onSave((next) => {
                  updateDiaryEntry(next, kind, entry.id, { title: value });
                }, '已保存标题')} />
                <button className="btn-ghost edit-only" onClick={() => requestEntryDelete(entry)}>删除</button>
              </div>
              <DirectionSelect data={data} value={entry.directionId || ''} onChange={(value) => onSave((next) => updateDiaryEntry(next, kind, entry.id, { directionId: value }), '已更新研究方向')} ariaLabel="日记所属研究方向" />
              {kind === 'experiment' && <DiaryEntryTextInput placeholder="实验摘要" value={entry.summary || ''} onCommit={(value) => onSave((next) => {
                updateDiaryEntry(next, kind, entry.id, { summary: value });
              }, '已保存实验摘要')} />}
              {kind === 'literature' && <DiaryEntryTextInput placeholder="DOI" value={entry.doi || ''} onCommit={(value) => onSave((next) => {
                updateDiaryEntry(next, kind, entry.id, { doi: value });
              }, '已保存 DOI')} />}
              <RichEditor title={entry.title || title} html={kind === 'experiment' ? entry.content : entry.note} placeholder="记录内容" onSave={(html) => onSave((next) => {
                updateDiaryEntry(next, kind, entry.id, kind === 'experiment' ? { content: html } : { note: html });
              }, '已保存日记内容')} />
            </article>
          )) : <EmptyState title="当天暂无记录" note="点击“新增当天记录”直接补写当前日期。" />}
          <button className="btn-ghost edit-only diary-add-selected" onClick={createSelectedDateEntry}>新增当前日期记录</button>
        </section>
        <section className="diary-flow-panel"><div className="diary-panel-head"><div><h3>{viewMode === 'month' ? '本月' : viewMode === 'week' ? '本周' : '近 7 天'}{kind === 'experiment' ? '实验流' : '阅读流'}</h3><p>把当前时间范围内有记录的日期串起来，适合连续回看和补写。</p></div></div><div className="diary-flow-list">{periodGroups.length ? periodGroups.map((group) => <button key={group.date} onClick={() => onSelectDate(group.date)}><span>{group.date}</span><strong>{group.entries.length} 条记录</strong><p>{group.entries.slice(0, 3).map((entry) => entry.title).join(' · ')}</p></button>) : <EmptyState title="当前范围还没有记录" note="点“记录今天”开始补充。" />}</div></section>
        </div>
        <div className="diary-desktop-side-stack"><aside className="diary-side-panel"><div className="diary-panel-head"><div><h3>邻近日期切换</h3><p>切到附近日期时，保持当日记录仍在首屏。</p></div></div><div className="diary-side-latest"><span>最近添加</span><strong>{latest?.title || '暂无新增记录'}</strong><p>{latest?.date || '点“记录今天”开始'}</p></div><div className="diary-neighbor-scroll"><div className="diary-neighbor-grid">{neighborDates.map((date) => { const dateEntries = entries.filter((entry) => entry.date === date); return <button className={date === selectedDate ? 'current' : ''} key={date} onClick={() => onSelectDate(date)}><span>{date}</span><strong>{Number(date.slice(-2))} 日 · {dateEntries.length} 条</strong><p>{dateEntries[0]?.title || '当天暂无记录，可直接补写'}</p></button>; })}</div></div></aside></div>
      </div>
    </div>
  );
}

async function executeJsonPlan(plan) {
  const controller = plan.timeoutMs ? new AbortController() : null;
  const timeout = controller ? window.setTimeout(() => controller.abort(), plan.timeoutMs) : null;
  try {
    const response = await fetch(plan.url, {
      method: plan.method || 'POST',
      headers: plan.headers || { 'Content-Type': 'application/json' },
      body: plan.body == null ? undefined : JSON.stringify(plan.body),
      signal: controller?.signal
    });
    const raw = await response.text();
    let payload = null;
    try {
      payload = raw ? JSON.parse(raw) : {};
    } catch {
      payload = { message: raw };
    }
    if (!response.ok) {
      const message = payload?.error?.message || payload?.error || payload?.message || `${response.status} ${response.statusText}`;
      throw new Error(String(message));
    }
    return payload;
  } finally {
    if (timeout) window.clearTimeout(timeout);
  }
}

async function fetchDoiMetadata(doi) {
  const plan = buildDoiMetadataRequest(doi);
  if (!plan) throw new Error('请先输入 DOI');
  const metadata = parseCrossrefMetadata(await executeJsonPlan(plan), doi);
  const sourceRequests = buildAbstractSourceRequests(metadata.doi || doi);
  const supplemental = await Promise.all(sourceRequests.map(async ({ source, plan: sourcePlan }) => {
    try {
      return parseAbstractSourceResponse(source, await executeJsonPlan(sourcePlan));
    } catch {
      return '';
    }
  }));
  const abstractEn = pickBestAbstractCandidate([metadata.abstractEn, ...supplemental], metadata.title);
  const abstractZh = abstractEn ? await translateTextToChinese(abstractEn) : '';
  return { ...metadata, abstract: abstractEn, abstractEn, abstractZh };
}

async function translateChunkToChinese(chunk) {
  for (const { source, plan } of buildTranslationRequests(chunk)) {
    try {
      const translated = parseTranslationResponse(source, await executeJsonPlan(plan));
      if (isUsefulTranslation(translated, chunk)) return translated;
    } catch {}
  }
  return '';
}

async function translateTextToChinese(value) {
  const source = String(value || '').trim();
  if (!source) return '';
  const translatedParts = [];
  for (const chunk of splitTextForTranslation(source, 1200)) {
    translatedParts.push((await translateChunkToChinese(chunk)) || chunk);
  }
  const merged = translatedParts.join('\n').trim();
  return isUsefulTranslation(merged, source) ? merged : '';
}

function SyncCenter({ data, onExportJson, onExportMarkdown, onImportRaw, setNotice }) {
  const [directoryHandle, setDirectoryHandle] = useState(null);
  const [busyAction, setBusyAction] = useState('');
  const [syncError, setSyncError] = useState('');
  const [lastSyncAt, setLastSyncAt] = useState(() => Number(localStorage.getItem(CLOUD_DRIVE_SYNC_BASELINE_KEY)) || 0);
  const [remoteConflict, setRemoteConflict] = useState(null);
  const directoryPickerSupported = typeof window.showDirectoryPicker === 'function';

  useEffect(() => {
    loadCloudDirectoryHandle().then(setDirectoryHandle).catch(() => {});
  }, []);

  const chooseDirectory = async () => {
    if (!directoryPickerSupported) {
      setSyncError('当前浏览器不支持直接选择同步目录，请使用导出备份与导入功能。');
      return;
    }
    setBusyAction('choose');
    setSyncError('');
    try {
      const handle = await window.showDirectoryPicker({ mode: 'readwrite' });
      await saveCloudDirectoryHandle(handle);
      setDirectoryHandle(handle);
      rememberSyncBaseline(0);
      setRemoteConflict(null);
      setNotice(`已连接云盘目录：${handle.name}`);
    } catch (error) {
      if (error?.name !== 'AbortError') setSyncError(error?.message || '无法选择同步目录');
    } finally {
      setBusyAction('');
    }
  };

  const rememberSyncBaseline = (value) => {
    const updatedAt = Math.max(0, Number(value) || 0);
    setLastSyncAt(updatedAt);
    if (updatedAt) localStorage.setItem(CLOUD_DRIVE_SYNC_BASELINE_KEY, String(updatedAt));
    else localStorage.removeItem(CLOUD_DRIVE_SYNC_BASELINE_KEY);
  };

  const inspectRemoteSnapshot = async () => {
    try {
      const fileHandle = await directoryHandle.getFileHandle(CLOUD_DRIVE_FILE_NAME);
      const file = await fileHandle.getFile();
      return extractCloudDriveSnapshot(await file.text());
    } catch (error) {
      if (error?.name === 'NotFoundError') return null;
      throw error;
    }
  };

  const writeSnapshot = async (force = false) => {
    if (!directoryHandle) { setSyncError('请先选择 iCloud Drive 等云盘中的同步目录'); return; }
    setBusyAction('write');
    setSyncError('');
    try {
      if (!await ensureCloudDirectoryPermission(directoryHandle)) throw new Error('未获得该目录的写入权限');
      const remoteSnapshot = await inspectRemoteSnapshot();
      const conflict = classifyCloudDriveSnapshotConflict(remoteSnapshot?.updatedAt, lastSyncAt, Boolean(remoteSnapshot));
      if (!force && conflict.requiresConfirmation) {
        setRemoteConflict(conflict);
        setSyncError('云盘中存在比本机同步基线更新的快照，已停止自动覆盖。');
        return;
      }
      const fileHandle = await directoryHandle.getFileHandle(CLOUD_DRIVE_FILE_NAME, { create: true });
      const writable = await fileHandle.createWritable();
      const snapshot = buildCloudDriveSnapshot(data);
      await writable.write(JSON.stringify(snapshot, null, 2));
      await writable.close();
      rememberSyncBaseline(snapshot.updatedAt);
      setRemoteConflict(null);
      setNotice(`已将同步快照写入 ${directoryHandle.name}/${CLOUD_DRIVE_FILE_NAME}`);
    } catch (error) {
      setSyncError(error?.message || '写入云盘快照失败');
    } finally {
      setBusyAction('');
    }
  };

  const readSnapshot = async () => {
    if (!directoryHandle) { setSyncError('请先选择包含同步快照的云盘目录'); return; }
    setBusyAction('read');
    setSyncError('');
    try {
      if (!await ensureCloudDirectoryPermission(directoryHandle, 'read')) throw new Error('未获得该目录的读取权限');
      const fileHandle = await directoryHandle.getFileHandle(CLOUD_DRIVE_FILE_NAME);
      const file = await fileHandle.getFile();
      const snapshot = extractCloudDriveSnapshot(await file.text());
      rememberSyncBaseline(snapshot.updatedAt);
      setRemoteConflict(null);
      onImportRaw(JSON.stringify(snapshot.data), `已从 ${directoryHandle.name} 读取云盘快照`);
    } catch (error) {
      setSyncError(error?.name === 'NotFoundError' ? `目录中尚无 ${CLOUD_DRIVE_FILE_NAME}` : error?.message || '读取云盘快照失败');
    } finally {
      setBusyAction('');
    }
  };

  const forgetDirectory = async () => {
    await forgetCloudDirectoryHandle();
    setDirectoryHandle(null);
    rememberSyncBaseline(0);
    setRemoteConflict(null);
    setSyncError('');
    setNotice('已断开云盘目录，不会删除目录中的同步文件');
  };

  return (
    <>
      <h3>云盘同步 / 备份</h3>
      <div className="sync-card">
        <span>无需应用账号</span>
        <strong>{directoryHandle ? `已连接：${directoryHandle.name}` : '尚未选择同步目录'}</strong>
        <p>选择 iCloud Drive、OneDrive 或 Dropbox 的本地同步目录，应用将在其中读写 {CLOUD_DRIVE_FILE_NAME}。云端传输由对应系统客户端完成。</p>
      </div>
      {!directoryPickerSupported && <div className="sync-error" role="status">当前浏览器不支持目录访问，可继续使用下方 JSON 导出与导入功能。</div>}
      {syncError && <div className="sync-error" role="alert">{syncError}</div>}
      {remoteConflict && <div className="sync-conflict" role="alert"><span>发现较新的云盘快照</span><strong>{remoteConflict.remoteUpdatedAt ? new Date(remoteConflict.remoteUpdatedAt).toLocaleString() : '旧版快照（未记录同步时间）'}</strong><p>为避免覆盖其他设备的修改，本次写入已暂停。可先读取远端并检查覆盖范围，或确认以本机数据覆盖云盘。</p><div><button className="btn-ghost" disabled={Boolean(busyAction)} onClick={readSnapshot}>先从云盘恢复</button><button className="btn-primary" disabled={Boolean(busyAction)} onClick={() => writeSnapshot(true)}>仍然覆盖云盘</button></div></div>}
      <div className="sync-status-grid">
        <Stat label="同步目录" value={directoryHandle?.name || '未连接'} />
        <Stat label="栏目" value={data.sections.length} />
        <Stat label="本次操作" value={lastSyncAt ? new Date(lastSyncAt).toLocaleTimeString() : '尚未同步'} />
      </div>
      <div className="modal-actions cloud-drive-actions">
        <button className="btn-primary" disabled={Boolean(busyAction)} onClick={chooseDirectory}>{busyAction === 'choose' ? '正在选择…' : directoryHandle ? '更换同步目录' : '选择云盘目录'}</button>
        <button className="btn-ghost" disabled={Boolean(busyAction) || !directoryHandle} onClick={() => writeSnapshot(false)}>{busyAction === 'write' ? '正在写入…' : '写入最新快照'}</button>
        <button className="btn-ghost" disabled={Boolean(busyAction) || !directoryHandle} onClick={readSnapshot}>{busyAction === 'read' ? '正在读取…' : '从云盘恢复'}</button>
        {directoryHandle && <button className="btn-ghost" disabled={Boolean(busyAction)} onClick={forgetDirectory}>断开目录</button>}
      </div>
      <p className="muted">从云盘恢复时会先显示覆盖范围确认。断开目录只会清除浏览器授权，不会删除云盘文件。</p>
      <div className="modal-actions">
        <button className="btn-ghost" onClick={onExportJson}>导出 JSON 备份</button>
        <button className="btn-ghost" onClick={onExportMarkdown}>导出 Markdown</button>
      </div>
    </>
  );
}

function RecycleBinPanel({ data, onSave, onConfirmAction }) {
  const trash = collectRecycleBin(data);
  const restoreLatest = () => onSave((next) => {
    restoreLatestRecycleBinItem(next);
  }, trash.length ? '已恢复最近删除的内容' : '回收站为空');
  return (
    <>
      <h3>回收站</h3>
      <p className="muted">删除的方向、小节、实验、文献、日记和日程会先进入这里，可恢复到原位置或彻底清理。</p>
      <div className="trash-toolbar"><button className="btn-primary" type="button" disabled={!trash.length} onClick={restoreLatest}>恢复最近删除</button><span>{trash.length} 项待处理</span></div>
      <div className="trash-list">
        {trash.length ? trash.map((item) => (
          <div className="trash-item" key={`${item.sourceSectionId}-${item.id}`}>
            <span>{item.sourceSectionTitle}</span>
            <strong>{item.title || item.type || item.id}</strong>
            <em>{item.deletedAt ? new Date(item.deletedAt).toLocaleString() : '未记录时间'}</em>
            <button className="btn-ghost" onClick={() => onSave((next) => {
              restoreRecycleItem(next, item);
            }, '已恢复回收站内容')}>恢复</button>
            <button className="btn-ghost danger" onClick={() => {
              onConfirmAction({
                heading: '彻底删除回收站内容',
                itemTitle: item.title || item.type || item.id,
                description: `来源：${item.sourceSectionTitle || '回收站'}。删除后无法通过应用恢复。`,
                consequence: '此操作不可撤销，请确认已经不再需要这份内容。',
                confirmLabel: '永久删除',
                permanent: true,
                onConfirm: () => onSave((next) => {
                  permanentlyDeleteRecycleItem(next, item);
                }, '已永久删除回收站内容')
              });
            }}>彻底删除</button>
          </div>
        )) : <EmptyState title="回收站为空" note="当前没有被删除的内容。" />}
      </div>
    </>
  );
}

function PaperLibraryPanel({ data, onSave, onOpenSection, onOpenModal, onClose, setNotice, highlightPaperId = '' }) {
  const [doi, setDoi] = useState('');
  const [busyPaperId, setBusyPaperId] = useState('');
  const [doiError, setDoiError] = useState('');
  const [targetSelections, setTargetSelections] = useState({});
  const [duplicateHighlightId, setDuplicateHighlightId] = useState('');
  const duplicateHighlightTimerRef = useRef(null);
  const papers = data.paperLibrary || [];
  const literatureTargets = useMemo(() => collectLiteratureTargets(data), [data]);
  useEffect(() => {
    if (!highlightPaperId) return;
    window.setTimeout(() => document.querySelector(`[data-library-paper-id="${highlightPaperId}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 100);
  }, [highlightPaperId]);
  useEffect(() => () => window.clearTimeout(duplicateHighlightTimerRef.current), []);
  const updatePaper = (paperId, patch, message = '已保存论文库') => {
    onSave((next) => {
      updatePaperLibraryEntry(next, paperId, patch);
    }, message);
  };

  const focusDuplicate = (location) => {
    if (!location) return false;
    onSave((next) => {
      if (location.source === 'paperLibrary') {
        const paper = (next.paperLibrary || []).find((item) => item.id === location.paperId);
        if (paper) paper.expanded = true;
        return;
      }
      const section = next.sections.find((item) => item.id === location.sectionId);
      const subsection = section?.subsections?.find((item) => item.id === location.subId);
      const category = subsection?.categories?.find((item) => item.id === location.catId);
      const paper = category?.papers?.find((item) => item.id === location.paperId);
      if (paper) paper.expanded = true;
    }, '检测到重复 DOI，已定位已有文献');
    if (location.source === 'paperLibrary') {
      setDuplicateHighlightId(location.paperId);
      window.clearTimeout(duplicateHighlightTimerRef.current);
      window.setTimeout(() => document.querySelector(`[data-library-paper-id="${location.paperId}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 80);
      duplicateHighlightTimerRef.current = window.setTimeout(() => setDuplicateHighlightId(''), 2200);
    } else if (location.source === 'sectionLiterature') {
      onClose();
      onOpenSection(location.sectionId);
      window.setTimeout(() => document.querySelector(`[data-subsection-id="${location.subId}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 120);
    }
    return true;
  };

  const addByDoi = async () => {
    const normalized = normalizeDoi(doi);
    if (!normalized) {
      setDoiError('请先输入有效 DOI');
      return;
    }
    if (focusDuplicate(findDuplicatePaperDoiLocation(data, normalized))) return;
    setBusyPaperId('new');
    setDoiError('');
    try {
      const metadata = await fetchDoiMetadata(normalized);
      if (focusDuplicate(findDuplicatePaperDoiLocation(data, metadata.doi || normalized))) return;
      onSave((next) => addPaperToLibrary(next, { ...metadata, expanded: true }), metadata.abstract ? '文献与摘要已抓取并入库' : '文献元数据已抓取并入库');
      setDoi('');
    } catch (error) {
      setDoiError(error?.message || 'DOI 抓取失败，请检查 DOI 或网络');
    } finally {
      setBusyPaperId('');
    }
  };

  const refreshByDoi = async (paper) => {
    const normalized = normalizeDoi(paper.doi);
    if (!normalized) {
      setDoiError('请先填写 DOI');
      return;
    }
    const duplicate = findDuplicatePaperDoiLocation(data, normalized, paper.id);
    if (duplicate && focusDuplicate(duplicate)) return;
    setBusyPaperId(paper.id);
    setDoiError('');
    try {
      const metadata = await fetchDoiMetadata(normalized);
      updatePaper(paper.id, metadata, metadata.abstract ? '文献元数据与摘要已更新' : '文献元数据已更新');
    } catch (error) {
      setDoiError(error?.message || 'DOI 刷新失败');
    } finally {
      setBusyPaperId('');
    }
  };

  const commitLibraryDoi = (paper, value) => {
    const normalized = normalizeDoi(value);
    const duplicate = normalized ? findDuplicatePaperDoiLocation(data, normalized, paper.id) : null;
    if (duplicate && focusDuplicate(duplicate)) return paper.doi || '';
    updatePaper(paper.id, { doi: normalized }, '已规范化 DOI');
    return normalized;
  };

  const sendToLiteratureTarget = (paper) => {
    const targetValue = targetSelections[paper.id] || literatureTargets[0]?.value || '';
    const preview = clone(data);
    const previewResult = sendLibraryPaperToTarget(preview, paper.id, targetValue);
    if (!previewResult.ok) {
      const messages = {
        'target-required': '请选择目标文献分类',
        'target-not-found': '目标文献分类已经失效',
        duplicate: '目标分类中已存在该文献',
        'paper-not-found': '全局论文已经不存在'
      };
      setNotice(messages[previewResult.reason] || '无法加入目标文献分类');
      return;
    }
    onSave((next) => {
      sendLibraryPaperToTarget(next, paper.id, targetValue);
    }, `已加入${literatureTargets.find((item) => item.value === targetValue)?.label || '目标方向文献'}`);
  };

  return (
    <>
      <h3>全局论文库</h3>
      <p className="muted">集中维护可跨研究方向引用的 DOI、摘要、笔记和 BibTeX 来源。</p>
      <div className="paper-library-add edit-only">
        <input value={doi} onChange={(event) => setDoi(event.target.value)} placeholder="输入 DOI 或论文标题" />
        <button className="btn-primary" disabled={Boolean(busyPaperId)} onClick={addByDoi}>{busyPaperId === 'new' ? '抓取中…' : '抓取入库'}</button>
      </div>
      {doiError && <p className="doi-fetch-error" role="alert">{doiError}</p>}
      <div className="paper-library-list">
        {papers.length ? papers.map((paper) => (
          <article data-library-paper-id={paper.id} className={`paper-card ${paper.expanded === false ? 'is-collapsed' : ''} ${paper.id === highlightPaperId || paper.id === duplicateHighlightId ? 'search-highlight' : ''}`} key={paper.id}>
            <div className="paper-card-head">
              <input value={paper.title || ''} onChange={(event) => updatePaper(paper.id, { title: event.target.value }, '已保存论文标题')} />
              <div className="paper-actions edit-only">
                <button onClick={() => updatePaper(paper.id, { expanded: paper.expanded === false }, paper.expanded === false ? '已展开论文' : '已收起论文')}>{paper.expanded === false ? '展开' : '收起'}</button>
                <button onClick={() => onOpenModal({
                  type: 'confirmAction',
                  heading: '删除全局论文',
                  itemTitle: stripHtml(paper.title || '') || paper.doi || '未命名论文',
                  description: '论文元数据、双语摘要和全局笔记会进入回收站。已经投递到研究方向的副本不会被删除。',
                  consequence: '不会立即永久删除数据。',
                  confirmLabel: '移入回收站',
                  onConfirm: () => onSave((next) => {
                    movePaperLibraryItemToRecycleBin(next, paper.id);
                  }, '已将全局论文移入回收站')
                })}>删除论文</button>
              </div>
            </div>
            {paper.expanded === false ? (
              <p className="paper-summary">{[paper.authors, paper.journal, paper.year, paper.doi].filter(Boolean).join(' · ') || '已收起论文详情'}</p>
            ) : (
              <>
                <div className="paper-meta">
                  <input placeholder="作者" value={paper.authors || ''} onChange={(event) => updatePaper(paper.id, { authors: event.target.value }, '已保存作者')} />
                  <input placeholder="期刊" value={paper.journal || ''} onChange={(event) => updatePaper(paper.id, { journal: event.target.value }, '已保存期刊')} />
                  <input placeholder="年份" value={paper.year || ''} onChange={(event) => updatePaper(paper.id, { year: event.target.value }, '已保存年份')} />
                  <div className="paper-doi-field">
                    <DoiInput value={paper.doi || ''} onCommit={(value) => commitLibraryDoi(paper, value)} />
                    <button className="btn-ghost edit-only" disabled={Boolean(busyPaperId)} onClick={() => refreshByDoi(paper)}>{busyPaperId === paper.id ? '刷新中…' : 'DOI 刷新'}</button>
                  </div>
                </div>
                <div className="paper-abstract-grid">
                  <textarea rows={4} value={paper.abstractEn || paper.abstract || ''} onChange={(event) => updatePaper(paper.id, { abstract: event.target.value, abstractEn: event.target.value }, '已保存英文摘要')} placeholder="英文摘要" />
                  <textarea rows={4} value={paper.abstractZh || ''} onChange={(event) => updatePaper(paper.id, { abstractZh: event.target.value }, '已保存中文摘要')} placeholder="中文摘要" />
                </div>
                <RichEditor title={paper.title || '全局论文笔记'} html={paper.note || ''} placeholder="阅读笔记、可引用句子、个人判断" onSave={(html) => updatePaper(paper.id, { note: html }, '已保存论文笔记')} />
                <div className="paper-library-target-row edit-only">
                  <select
                    aria-label={`${paper.title || '论文'}投递目标`}
                    value={targetSelections[paper.id] || literatureTargets[0]?.value || ''}
                    onChange={(event) => setTargetSelections({ ...targetSelections, [paper.id]: event.target.value })}
                    disabled={!literatureTargets.length}
                  >
                    {literatureTargets.length
                      ? literatureTargets.map((target) => <option value={target.value} key={target.value}>{target.label}</option>)
                      : <option value="">暂无可投递文献分类</option>}
                  </select>
                  <button className="btn-primary" disabled={!literatureTargets.length} onClick={() => sendToLiteratureTarget(paper)}>加入方向文献</button>
                </div>
              </>
            )}
          </article>
        )) : <EmptyState title="暂无全局论文" note="先添加 DOI，或把关键文献集中到论文库。" />}
      </div>
    </>
  );
}

function FailureRecordEditor({ item, onUpdate }) {
  const [draft, setDraft] = useState(() => ({
    expTitle: item.expTitle || item.title || '', date: item.date || '', conditions: item.conditions || '', yield: item.yield || '', reason: item.reason || item.failureReason || ''
  }));
  useEffect(() => setDraft({
    expTitle: item.expTitle || item.title || '', date: item.date || '', conditions: item.conditions || '', yield: item.yield || '', reason: item.reason || item.failureReason || ''
  }), [item.id, item.updatedAt]);
  const saveField = (field) => {
    const current = field === 'expTitle' ? (item.expTitle || item.title || '') : field === 'reason' ? (item.reason || item.failureReason || '') : (item[field] || '');
    if (String(current) !== String(draft[field])) onUpdate(field, draft[field]);
  };
  return (
    <div className="failure-record-editor edit-only">
      <label><span>实验标题</span><input value={draft.expTitle} onChange={(event) => setDraft({ ...draft, expTitle: event.target.value })} onBlur={() => saveField('expTitle')} /></label>
      <label><span>实验日期</span><input type="date" value={draft.date} onChange={(event) => setDraft({ ...draft, date: event.target.value })} onBlur={() => saveField('date')} /></label>
      <label><span>失败条件</span><input value={draft.conditions} onChange={(event) => setDraft({ ...draft, conditions: event.target.value })} onBlur={() => saveField('conditions')} placeholder="溶剂 / 温度 / 当量" /></label>
      <label><span>收率 (%)</span><input value={draft.yield} onChange={(event) => setDraft({ ...draft, yield: event.target.value })} onBlur={() => saveField('yield')} /></label>
      <label className="failure-record-reason"><span>失败原因与排查思路</span><textarea rows={4} value={draft.reason} onChange={(event) => setDraft({ ...draft, reason: event.target.value })} onBlur={() => saveField('reason')} /></label>
    </div>
  );
}

function FailureLibraryPanel({ data, onSave, onOpenModal, onOpenSection, onClose, setNotice, highlightFailureId = '' }) {
  const [form, setForm] = useState({ title: '', date: todayIso(), conditions: '', yield: '', reason: '', targetValue: '' });
  const [error, setError] = useState('');
  const failures = data.failureLibrary || [];
  const targets = useMemo(() => collectFailureImportTargets(data), [data]);
  useEffect(() => {
    if (!highlightFailureId) return;
    window.setTimeout(() => document.querySelector(`[data-failure-record-id="${highlightFailureId}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 100);
  }, [highlightFailureId]);
  const submitFailure = () => {
    if (!form.title.trim()) return setError('请输入实验名称');
    if (!stripHtml(form.reason).trim()) return setError('请输入失败原因');
    setError('');
    onSave((next) => {
      addManualFailureRecord(next, form);
    }, form.targetValue ? '已导入失败实验并关联目标小节' : '已导入到失败实验库');
    setForm({ title: '', date: todayIso(), conditions: '', yield: '', reason: '', targetValue: '' });
  };
  const updateFailure = (id, field, value) => onSave((next) => {
    updateFailureRecordField(next, id, field, value);
  }, '已更新失败实验记录');
  return (
    <>
      <h3>失败库</h3>
      <p className="muted">集中查看失败实验、失败原因、排查路径和后续可复用的经验记录。</p>
      <section className="failure-import-card">
        <div className="failure-import-title">
          <strong>导入新的失败实验</strong>
          <span>可仅保存到失败库，也可同步建立一条关联实验。</span>
        </div>
        <div className="failure-import-grid">
          <label><span>实验名称 *</span><input value={form.title} onChange={(event) => setForm({ ...form, title: event.target.value })} /></label>
          <label><span>实验日期</span><input type="date" value={form.date} onChange={(event) => setForm({ ...form, date: event.target.value })} /></label>
          <label><span>实验条件</span><input value={form.conditions} onChange={(event) => setForm({ ...form, conditions: event.target.value })} /></label>
          <label><span>产率</span><input value={form.yield} onChange={(event) => setForm({ ...form, yield: event.target.value })} /></label>
          <label className="failure-import-target"><span>关联实验小节（可选）</span><select value={form.targetValue} onChange={(event) => setForm({ ...form, targetValue: event.target.value })}><option value="">仅导入到失败库</option>{targets.map((target) => <option key={target.value} value={target.value}>{target.label}</option>)}</select></label>
          <label className="failure-import-reason"><span>失败原因 *</span><textarea rows={4} value={form.reason} onChange={(event) => setForm({ ...form, reason: event.target.value })} placeholder="记录失败现象、原因判断和后续排查思路" /></label>
        </div>
        {error && <p className="form-error">{error}</p>}
        <div className="modal-actions"><button className="btn-primary" type="button" onClick={submitFailure}>导入失败实验</button></div>
      </section>
      <div className="failure-library-list">
        {failures.length ? failures.map((item) => (
          <article data-failure-record-id={item.id} className={`failure-record ${item.id === highlightFailureId ? 'search-highlight' : ''}`} key={item.id}>
            <div className="failure-record-head">
              <div>
                <strong>{item.expTitle || item.title || '未命名失败记录'}</strong>
                <span>{[item.date, item.sectionTitle || item.sourceSectionTitle, item.subsectionTitle || item.sourceSubsectionTitle].filter(Boolean).join(' · ')}</span>
              </div>
              <div className="failure-record-actions">
                {(item.sectionId || item.sourceSectionId) && <button className="btn-ghost" onClick={() => { onClose(); onOpenSection(item.sectionId || item.sourceSectionId); setNotice('已定位到关联研究方向'); }}>定位实验</button>}
                <button className="btn-ghost danger edit-only" onClick={() => onOpenModal({
                  type: 'confirmAction', heading: '删除失败实验', itemTitle: item.expTitle || item.title || '未命名失败记录',
                  description: '记录将移入全局回收站，关联实验不会被删除。', consequence: '之后可从回收站恢复到失败实验库。',
                  confirmLabel: '移入回收站', onConfirm: () => onSave((next) => { moveFailureRecordToRecycleBin(next, item.id); }, '已将失败记录移入回收站')
                })}>删除失败实验</button>
              </div>
            </div>
            <FailureRecordEditor item={item} onUpdate={(field, value) => updateFailure(item.id, field, value)} />
            <div className="failure-record-grid">
              <section>
                <span>失败原因</span>
                <p>{stripHtml(item.reason || item.failureReason || '') || '未记录失败原因'}</p>
              </section>
              <section>
                <span>排查过程</span>
                <p>{stripHtml(item.troubleshooting || '') || '未记录排查过程'}</p>
              </section>
              <section>
                <span>阶段结论</span>
                <p>{item.stageConclusion || '未记录阶段结论'}</p>
              </section>
              <section>
                <span>参考文献</span>
                <p>{(item.references || []).length ? `${item.references.length} 篇关联文献` : '未绑定参考文献'}</p>
              </section>
              <section>
                <span>最近更新</span>
                <p>{item.updatedAt ? new Date(item.updatedAt).toLocaleString() : '未知'}</p>
              </section>
            </div>
          </article>
        )) : <EmptyState title="暂无失败记录" note="在失败实验卡片中点击保存到失败库后，会在这里形成可复盘的记录。" />}
      </div>
    </>
  );
}

function WeeklyReportList({ title, items, empty, renderItem }) {
  return (
    <section className="weekly-report-section">
      <div className="weekly-report-section-head">
        <strong>{title}</strong>
        <span>{items.length}</span>
      </div>
      {items.length ? (
        <div className="weekly-report-items">
          {items.map((item) => <div className="weekly-report-item" key={`${title}-${item.id}`}>{renderItem(item)}</div>)}
        </div>
      ) : <p className="muted">{empty}</p>}
    </section>
  );
}

function TodayWrapUpPanel({ data, onOpenSection, onClose, setNotice }) {
  const wrapUp = useMemo(() => getTodayWrapUpData(data), [data]);
  const summary = useMemo(() => buildTodayWrapUpSummary(data, { wrapUp }), [data, wrapUp]);
  const openDestination = (sectionId, message) => {
    onClose();
    if (sectionId) onOpenSection(sectionId);
    setNotice(message);
  };
  const copySummary = async () => {
    try {
      await navigator.clipboard.writeText(summary);
      setNotice('今日收工摘要已复制');
    } catch {
      setNotice('复制失败，请从摘要区域手动复制');
    }
  };
  return (
    <>
      <div className="wrapup-heading">
        <div><h3>今日收工</h3><p className="muted">{wrapUp.today} · 自动汇总今天完成的内容</p></div>
        <div className="wrapup-actions">
          <button className="btn-primary" type="button" onClick={copySummary}>复制收工摘要</button>
          <button className="btn-ghost" type="button" onClick={() => openDestination(wrapUp.scheduleId, '已打开今日日程')}>打开今日日程</button>
        </div>
      </div>
      <div className="wrapup-stat-grid">
        <Stat label="已完成任务" value={wrapUp.completedEvents.length} />
        <Stat label="未完成任务" value={wrapUp.pendingEvents.length} />
        <Stat label="今日实验" value={wrapUp.experiments.length} />
        <Stat label="今日阅读" value={wrapUp.literature.length} />
      </div>
      <div className="wrapup-detail-grid">
        <section><strong>已完成任务</strong>{wrapUp.completedEvents.length ? wrapUp.completedEvents.map((item) => <button key={item.id} onClick={() => openDestination(wrapUp.scheduleId, '已打开今日日程')}>{item.text || '未命名任务'}<span>{wrapUp.today}</span></button>) : <EmptyState title="先完成今天的一项任务" note="完成后会自动出现在这里。" />}</section>
        <section><strong>今日实验</strong>{wrapUp.experiments.length ? wrapUp.experiments.map((item) => <button key={item.id} onClick={() => openDestination(wrapUp.experimentDiaryId, '已打开今日实验日记')}>{item.title || '未命名实验'}<span>已收录到今日实验</span></button>) : <EmptyState title="先补一条实验记录" note="今日实验会自动汇总到这里。" />}</section>
        <section><strong>今日阅读</strong>{wrapUp.literature.length ? wrapUp.literature.map((item) => <button key={item.id} onClick={() => openDestination(wrapUp.literatureDiaryId, '已打开今日文献日记')}>{item.title || '未命名文献'}<span>已收录到今日阅读</span></button>) : <EmptyState title="先补一条阅读记录" note="今日文献会自动汇总到这里。" />}</section>
        <section><strong>今日小结</strong>{wrapUp.note ? <><p className="wrapup-note">{wrapUp.note}</p><button onClick={() => openDestination(wrapUp.scheduleId, '已打开今日小结')}>继续补充小结</button></> : <EmptyState title="先补一句今日小结" note="写下今天最重要的结论。" />}</section>
      </div>
      <section className="wrapup-summary-block">
        <strong>可直接复制到周报的摘要</strong>
        <pre>{summary}</pre>
      </section>
    </>
  );
}

function WeeklyReportPanel({ data, setNotice }) {
  const [referenceDate, setReferenceDate] = useState(todayIso());
  const report = useMemo(() => buildWeeklyReport(data, { referenceDate }), [data, referenceDate]);
  const copyReport = async () => {
    try {
      await navigator.clipboard.writeText(report.markdown);
      setNotice('已复制科研周报');
    } catch {
      setNotice('复制失败，请使用下载周报');
    }
  };
  const exportReport = () => {
    downloadBlob(new Blob([report.markdown], { type: 'text/markdown;charset=utf-8' }), `科研周报-${report.startDate}-${report.endDate}.md`);
    setNotice('已导出科研周报');
  };
  return (
    <>
      <div className="weekly-report-title-row">
        <div>
          <h3>科研周报</h3>
          <p className="muted">自动聚合所选周的日程、实验、文献与失败复盘。</p>
        </div>
        <label>选择周内日期<input type="date" value={referenceDate} onChange={(event) => setReferenceDate(event.target.value)} /></label>
      </div>
      <div className="weekly-report-period">{report.startDate} 至 {report.endDate}</div>
      <div className="weekly-report-stats">
        <Stat label="本周任务" value={report.tasks.total} />
        <Stat label="已完成" value={report.tasks.completed} />
        <Stat label="实验记录" value={report.experiments.length} />
        <Stat label="文献阅读" value={report.literature.length} />
      </div>
      <div className="weekly-report-grid">
        <WeeklyReportList
          title="日程完成情况"
          items={report.tasks.items}
          empty="本周暂无日程"
          renderItem={(item) => <><span>{item.date}</span><strong className={item.done ? 'done' : ''}>{item.text}</strong><em>{item.done ? '已完成' : '待完成'}</em></>}
        />
        <WeeklyReportList
          title="实验进展"
          items={report.experiments}
          empty="本周暂无实验记录"
          renderItem={(item) => <><span>{item.date} · {item.source}</span><strong>{item.title}</strong><p>{item.summary || '未填写摘要'}</p></>}
        />
        <WeeklyReportList
          title="文献阅读"
          items={report.literature}
          empty="本周暂无文献记录"
          renderItem={(item) => <><span>{item.date} · {item.source}</span><strong>{item.title}</strong><p>{item.doi || item.summary || '未填写 DOI 或摘要'}</p></>}
        />
        <WeeklyReportList
          title="失败与复盘"
          items={report.failures}
          empty="本周暂无失败记录"
          renderItem={(item) => <><span>{item.date}</span><strong>{item.title}</strong><p>{item.failureReason || '未填写失败原因'}</p></>}
        />
      </div>
      <div className="modal-actions">
        <button className="btn-ghost" onClick={copyReport}>复制 Markdown</button>
        <button className="btn-primary" onClick={exportReport}>下载周报</button>
      </div>
    </>
  );
}

function LabToolsPanel() {
  const [mode, setMode] = useState('dilution');
  const [dilution, setDilution] = useState({ stockConcentration: '10', targetConcentration: '1', targetVolume: '100' });
  const [solution, setSolution] = useState({ molarity: '0.1', volumeMl: '100', molecularWeight: '58.44' });
  const [centrifuge, setCentrifuge] = useState({ mode: 'rpm-to-rcf', rpm: '10000', rcf: '10000', radiusCm: '8' });
  const result = useMemo(() => {
    if (mode === 'dilution') return calculateDilution(dilution);
    if (mode === 'solution') return calculateSolutionMass(solution);
    return calculateCentrifuge(centrifuge);
  }, [mode, dilution, solution, centrifuge]);
  return (
    <>
      <h3>实验室工具</h3>
      <p className="muted">常用实验换算集中在一个面板，输入值变化后即时计算。</p>
      <div className="lab-tool-tabs" role="tablist">
        <button className={mode === 'dilution' ? 'active' : ''} onClick={() => setMode('dilution')}>溶液稀释</button>
        <button className={mode === 'solution' ? 'active' : ''} onClick={() => setMode('solution')}>配液质量</button>
        <button className={mode === 'centrifuge' ? 'active' : ''} onClick={() => setMode('centrifuge')}>离心换算</button>
      </div>
      {mode === 'dilution' && (
        <div className="lab-tool-form">
          <label><span>储备液浓度 C1</span><input type="number" min="0" step="any" value={dilution.stockConcentration} onChange={(event) => setDilution({ ...dilution, stockConcentration: event.target.value })} /></label>
          <label><span>目标浓度 C2</span><input type="number" min="0" step="any" value={dilution.targetConcentration} onChange={(event) => setDilution({ ...dilution, targetConcentration: event.target.value })} /></label>
          <label><span>目标体积 V2</span><input type="number" min="0" step="any" value={dilution.targetVolume} onChange={(event) => setDilution({ ...dilution, targetVolume: event.target.value })} /></label>
        </div>
      )}
      {mode === 'solution' && (
        <div className="lab-tool-form">
          <label><span>目标浓度 mol/L</span><input type="number" min="0" step="any" value={solution.molarity} onChange={(event) => setSolution({ ...solution, molarity: event.target.value })} /></label>
          <label><span>目标体积 mL</span><input type="number" min="0" step="any" value={solution.volumeMl} onChange={(event) => setSolution({ ...solution, volumeMl: event.target.value })} /></label>
          <label><span>分子量 g/mol</span><input type="number" min="0" step="any" value={solution.molecularWeight} onChange={(event) => setSolution({ ...solution, molecularWeight: event.target.value })} /></label>
        </div>
      )}
      {mode === 'centrifuge' && (
        <div className="lab-tool-form">
          <label><span>换算方向</span><select value={centrifuge.mode} onChange={(event) => setCentrifuge({ ...centrifuge, mode: event.target.value })}><option value="rpm-to-rcf">RPM 转 RCF</option><option value="rcf-to-rpm">RCF 转 RPM</option></select></label>
          <label><span>转子半径 cm</span><input type="number" min="0" step="any" value={centrifuge.radiusCm} onChange={(event) => setCentrifuge({ ...centrifuge, radiusCm: event.target.value })} /></label>
          {centrifuge.mode === 'rpm-to-rcf'
            ? <label><span>转速 RPM</span><input type="number" min="0" step="any" value={centrifuge.rpm} onChange={(event) => setCentrifuge({ ...centrifuge, rpm: event.target.value })} /></label>
            : <label><span>相对离心力 ×g</span><input type="number" min="0" step="any" value={centrifuge.rcf} onChange={(event) => setCentrifuge({ ...centrifuge, rcf: event.target.value })} /></label>}
        </div>
      )}
      <div className={`lab-tool-result ${result.ok ? 'valid' : 'invalid'}`}>
        {result.ok && mode === 'dilution' && <><span>取储备液</span><strong>{result.stockVolume} 体积单位</strong><p>再加入 {result.solventVolume} 体积单位溶剂。</p></>}
        {result.ok && mode === 'solution' && <><span>称取质量</span><strong>{result.massGrams} g</strong><p>溶解后定容至目标体积。</p></>}
        {result.ok && mode === 'centrifuge' && <><span>换算结果</span><strong>{centrifuge.mode === 'rpm-to-rcf' ? `${result.rcf} ×g` : `${result.rpm} RPM`}</strong><p>公式：RCF = 1.118 × 10⁻⁵ × r × RPM²</p></>}
        {!result.ok && <><span>无法计算</span><strong>{result.error}</strong></>}
      </div>
    </>
  );
}

function AutoBackupPanel({ data, onOpenModal, setNotice }) {
  const [backups, setBackups] = useState(() => readJsonArray(AUTO_BACKUPS_KEY));
  const versions = useMemo(() => collectBackupVersions(backups), [backups]);
  const createBackup = () => {
    const next = createManualBackupVersion(data, backups);
    if (!setLocalStorageSafely(AUTO_BACKUPS_KEY, JSON.stringify(next))) {
      setNotice('本地空间不足，未创建历史版本；当前数据仍保存在 IndexedDB，请先导出备份');
      return;
    }
    setBackups(next);
    setNotice('已立即创建历史备份');
  };
  return (
    <>
      <h3>自动备份</h3>
      <p className="muted">应用每天自动保存一个版本，最多保留最近 14 份；也可以立即创建一份手动版本。</p>
      <div className="backup-status-grid">
        <Stat label="已保留版本" value={versions.length} />
        <div className="backup-status-card"><span>最近自动备份日期</span><strong>{localStorage.getItem(AUTO_BACKUP_DATE_KEY) || '尚未生成'}</strong></div>
        <div className="backup-status-card"><span>最近版本时间</span><strong>{versions[0]?.createdAt ? new Date(versions[0].createdAt).toLocaleString() : '暂无版本'}</strong></div>
      </div>
      <div className="backup-policy-list">
        <span>每日首次保存时自动生成</span>
        <span>大数据主体使用 IndexedDB，版本摘要仍可追踪</span>
        <span>恢复操作会先显示覆盖范围确认</span>
      </div>
      <div className="modal-actions">
        <button className="btn-ghost" onClick={() => onOpenModal({ type: 'historyVersions' })}>查看历史版本</button>
        <button className="btn-primary" onClick={createBackup}>立即备份</button>
      </div>
    </>
  );
}

function OnboardingGuidePanel({ data, onOpenModal, onOpenSection }) {
  const schedule = getSectionByKind(data, 'schedule');
  const steps = [
    { number: '01', title: '快速记录', note: '把日程、实验、文献或灵感先放进正确位置。', action: '开始记录', run: () => onOpenModal({ type: 'quickCapture' }) },
    { number: '02', title: '安排今天', note: '在月历中查看任务、实验日记和文献日记关联。', action: '打开日程', run: () => onOpenSection(schedule.id) },
    { number: '03', title: '建立研究方向', note: '用文本、流程、实验、文献、导图和草稿组织课题。', action: '查看研究方向', run: () => onOpenSection(getDirectionSections(data)[0]?.id) },
    { number: '04', title: '备份与同步', note: '连接系统云盘目录，并用历史版本保护本地研究数据。', action: '同步设置', run: () => onOpenModal({ type: 'sync' }) }
  ];
  return (
    <>
      <h3>新手指导</h3>
      <p className="muted">从记录一条真实科研内容开始，四步熟悉工作台。</p>
      <div className="onboarding-guide-list">
        {steps.map((step) => (
          <section key={step.number}>
            <span>{step.number}</span>
            <div><strong>{step.title}</strong><p>{step.note}</p></div>
            <button className="btn-ghost" onClick={step.run}>{step.action}</button>
          </section>
        ))}
      </div>
    </>
  );
}

function HistoryVersionsPanel({ historyState, onRequestRestore }) {
  const versions = collectAppHistoryVersions(historyState);
  return (
    <>
      <h3>历史版本</h3>
      <p className="muted">查看最近保存形成的应用快照。恢复会覆盖当前工作区，但恢复操作本身也会形成新版本。</p>
      <div className="history-version-list">
        {versions.length ? versions.map((version) => (
          <article className="history-version-card" key={`${version.timestamp}-${version.index}`}>
            <div className="history-version-head">
              <div>
                <strong>{version.timestamp ? new Date(version.timestamp).toLocaleString() : '无时间信息'}</strong>
                <span>应用历史快照 #{versions.length - version.index}</span>
              </div>
              <div className="history-version-actions">
                <button className="btn-primary" onClick={() => onRequestRestore(version)}>恢复版本</button>
              </div>
            </div>
            <div className="history-version-summary">
              <span>{version.sectionCount} 个栏目</span>
              <span>{version.directionCount} 个研究方向</span>
              <span>{version.scheduleEventCount} 条日程</span>
            </div>
          </article>
        )) : <EmptyState title="暂无历史版本" note="完成一次保存后，会在这里形成可恢复的应用快照。" />}
      </div>
    </>
  );
}

function ScheduleTaskEditor({ data, modal, onSave, onClose }) {
  const [form, setForm] = useState({ id: '', date: modal.date || todayIso(), text: '', done: false, directionId: '' });

  useEffect(() => {
    const schedule = getSectionByKind(data, 'schedule');
    const event = modal.eventId ? schedule?.events?.find((item) => item.id === modal.eventId) : null;
    setForm(event
      ? { id: event.id, date: event.date, text: event.text, done: Boolean(event.done), directionId: event.directionId || '' }
      : { id: '', date: modal.date || todayIso(), text: '', done: false, directionId: modal.directionId || '' });
  }, [data, modal.date, modal.eventId]);

  const submit = (event) => {
    event.preventDefault();
    if (!form.date || !form.text.trim()) return;
    onSave((next) => {
      const saved = saveScheduleEvent(next, { ...form, text: form.text.trim() });
      if (saved) addRecentEdit(next, '日程', saved.text, saved.date);
    }, form.id ? '已更新日程任务' : '已添加日程任务');
    onClose();
  };

  return (
    <form className="schedule-task-form" onSubmit={submit}>
      <h3>{form.id ? '编辑日程任务' : '新增日程任务'}</h3>
      <p className="muted">为选定日期添加安排，也可以修改已有任务和完成状态。</p>
      <label>
        <span>日期</span>
        <input type="date" value={form.date} onChange={(event) => setForm({ ...form, date: event.target.value })} required />
      </label>
      <label>
        <span>任务内容</span>
        <textarea rows={4} autoFocus value={form.text} onChange={(event) => setForm({ ...form, text: event.target.value })} placeholder="写下要完成的任务" required />
      </label>
      <label><span>研究方向</span><DirectionSelect data={data} value={form.directionId} onChange={(directionId) => setForm({ ...form, directionId })} /></label>
      {form.id && (
        <label className="schedule-task-check">
          <input type="checkbox" checked={form.done} onChange={(event) => setForm({ ...form, done: event.target.checked })} />
          <span>标记为已完成</span>
        </label>
      )}
      <div className="modal-actions">
        <button type="button" className="btn-ghost" onClick={onClose}>取消</button>
        <button type="submit" className="btn-primary" disabled={!form.date || !form.text.trim()}>保存任务</button>
      </div>
    </form>
  );
}

function DiaryDateDetailPanel({ data, modal, onSave, onOpenModal }) {
  const [date, setDate] = useState(modal.date || todayIso());
  const kind = modal.kind === 'literature' ? 'literature' : 'experiment';
  const entries = useMemo(() => collectDiaryDateEntries(data, kind, date), [data, kind, date]);
  const title = kind === 'experiment' ? '实验日记日期详情' : '文献日记日期详情';
  const updateEntry = (entryId, patch, message) => onSave((next) => {
    updateDiaryEntry(next, kind, entryId, patch);
  }, message);
  const requestEntryDelete = (entry) => onOpenModal({
    type: 'confirmAction',
    heading: '删除日记记录',
    itemTitle: entry.title || `${date} 记录`,
    description: `日期：${entry.date}。删除后记录会进入回收站，可在工具中心恢复。`,
    consequence: '不会立即永久删除数据。',
    confirmLabel: '移入回收站',
    onConfirm: () => onSave((next) => {
      const section = getSectionByKind(next, kind === 'experiment' ? 'experiment-diary' : 'literature-diary');
      moveDiaryEntryToRecycleBin(next, section.id, entry.id);
    }, '已将日记记录移入回收站')
  });

  useEffect(() => {
    setDate(modal.date || todayIso());
  }, [modal.date]);

  return (
    <>
      <div className="diary-detail-head">
        <div>
          <h3>{title}</h3>
          <p className="muted">集中查看和编辑指定日期的全部{kind === 'experiment' ? '实验' : '阅读'}记录。</p>
        </div>
        <div className="diary-detail-date-nav">
          <button className="btn-ghost" onClick={() => setDate(shiftIsoDate(date, -1))}>上一天</button>
          <input type="date" value={date} onChange={(event) => setDate(event.target.value)} />
          <button className="btn-ghost" onClick={() => setDate(shiftIsoDate(date, 1))}>下一天</button>
        </div>
      </div>
      <div className="diary-detail-summary">
        <span>{date}</span>
        <strong>{entries.length} 条记录</strong>
        <button className="btn-primary" onClick={() => onSave((next) => createDiaryEntry(next, kind, date), '已新增日记记录')}>新增记录</button>
      </div>
      <div className="diary-detail-list">
        {entries.length ? entries.map((entry) => (
          <article className="diary-detail-entry" key={entry.id}>
            <div className="diary-entry-toolbar">
              <input value={entry.title || ''} onChange={(event) => updateEntry(entry.id, { title: event.target.value }, '已保存标题')} />
              <button className="btn-ghost edit-only" onClick={() => requestEntryDelete(entry)}>删除</button>
            </div>
            <DirectionSelect data={data} value={entry.directionId || ''} onChange={(directionId) => updateEntry(entry.id, { directionId }, '已更新研究方向')} ariaLabel="日记所属研究方向" />
            {kind === 'experiment' ? (
              <input className="diary-detail-meta-input" value={entry.summary || ''} onChange={(event) => updateEntry(entry.id, { summary: event.target.value }, '已保存实验摘要')} placeholder="实验摘要" />
            ) : (
              <input className="diary-detail-meta-input" value={entry.doi || ''} onChange={(event) => updateEntry(entry.id, { doi: event.target.value }, '已保存 DOI')} placeholder="DOI" />
            )}
            <RichEditor
              title={`${entry.title || title} · ${date}`}
              html={kind === 'experiment' ? entry.content || '' : entry.note || ''}
              placeholder={kind === 'experiment' ? '记录实验条件、现象、结论和下一步' : '记录核心结论、方法、疑问和可引用句子'}
              onSave={(html) => updateEntry(entry.id, kind === 'experiment' ? { content: html } : { note: html }, '已保存日记内容')}
            />
            <div className="diary-detail-time">创建 {entry.createdAt ? new Date(entry.createdAt).toLocaleString() : '未知'} · 更新 {entry.updatedAt ? new Date(entry.updatedAt).toLocaleString() : '未知'}</div>
          </article>
        )) : <EmptyState title="当天暂无记录" note="点击新增记录，开始整理这一天的科研活动。" />}
      </div>
    </>
  );
}

function DiaryMonthOverviewPanel({ data, modal, onSelectDate, onClose }) {
  const kind = modal.kind === 'literature' ? 'literature' : 'experiment';
  const [month, setMonth] = useState(modal.month || todayIso().slice(0, 7));
  const section = getSectionByKind(data, kind === 'experiment' ? 'experiment-diary' : 'literature-diary');
  const entries = (section?.entries || [])
    .filter((entry) => entry.date?.slice(0, 7) === month)
    .sort((a, b) => b.date.localeCompare(a.date) || String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')));
  const groups = Object.values(entries.reduce((result, entry) => {
    (result[entry.date] ||= { date: entry.date, entries: [] }).entries.push(entry);
    return result;
  }, {}));
  const shiftMonth = (offset) => {
    const date = new Date(`${month}-01T00:00:00`);
    date.setMonth(date.getMonth() + offset);
    setMonth(formatDate(date).slice(0, 7));
  };
  const openDate = (date) => {
    onSelectDate(date);
    onClose();
  };
  const label = kind === 'experiment' ? '实验' : '阅读';
  return (
    <div className="diary-month-overview">
      <header className="diary-month-head">
        <div><span>{kind === 'experiment' ? 'Experiment Archive' : 'Reading Archive'}</span><h3>{month} 月度总览</h3><p>按日期回看本月{label}记录，点击任意日期回到日记主页面继续编辑。</p></div>
        <div className="diary-month-nav"><button className="btn-ghost" onClick={() => shiftMonth(-1)}>上一月</button><input type="month" value={month} onChange={(event) => setMonth(event.target.value)} /><button className="btn-ghost" onClick={() => shiftMonth(1)}>下一月</button></div>
      </header>
      <div className="diary-month-stats">
        <Stat label="本月记录" value={entries.length} />
        <Stat label="活跃天数" value={groups.length} />
        <Stat label="最近记录" value={entries[0]?.date?.slice(5) || '—'} />
      </div>
      <div className="diary-month-list">
        {groups.length ? groups.map((group) => (
          <button key={group.date} className="diary-month-day" onClick={() => openDate(group.date)}>
            <span className="diary-month-date"><strong>{Number(group.date.slice(-2))}</strong><em>{group.date}</em></span>
            <span className="diary-month-day-content"><strong>{group.entries.length} 条{label}记录</strong><em>{group.entries.map((entry) => entry.title || '未命名记录').join(' · ')}</em><small>{group.entries.map((entry) => stripHtml(kind === 'experiment' ? entry.summary || entry.content : entry.note)).filter(Boolean).slice(0, 2).join(' / ') || '暂无摘要'}</small></span>
            <span className="diary-month-open">打开日期 ›</span>
          </button>
        )) : <EmptyState title="本月暂无记录" note={`切换月份查看历史，或关闭总览后新增${label}记录。`} />}
      </div>
    </div>
  );
}

function ThemeDisplayPanel({ theme, reportMode, onTheme, onReportMode }) {
  return (
    <>
      <h3>主题与显示</h3>
      <p className="muted">选择工作台配色，并控制是否进入只读汇报模式。</p>
      <div className="theme-display-grid">
        {THEME_OPTIONS.map((item) => {
          const palette = themePreviewPalettes[item.id] || themePreviewPalettes.light;
          return (
            <button
              type="button"
              className={`theme-display-option ${theme === item.id ? 'active' : ''}`}
              key={item.id}
              onClick={() => onTheme(item.id)}
              aria-pressed={theme === item.id}
            >
              <span className="theme-preview-swatch" style={{ background: palette[0] }}>
                <i style={{ background: palette[1] }} />
                <em style={{ background: palette[2] }} />
              </span>
              <strong>{item.name}</strong>
              <small>{theme === item.id ? '当前主题' : item.id}</small>
            </button>
          );
        })}
      </div>
      <label className="display-mode-toggle">
        <input type="checkbox" checked={reportMode} onChange={(event) => onReportMode(event.target.checked)} />
        <span><strong>汇报模式</strong><small>隐藏编辑控件，并阻止正文和输入框修改。</small></span>
      </label>
      <div className="modal-actions">
        <button className="btn-ghost" onClick={() => {
          onTheme('light');
          onReportMode(false);
        }}>恢复默认显示</button>
      </div>
    </>
  );
}

function AddSubsectionPanel({ data, modal, onSave, onClose }) {
  const initialType = SECTION_TYPE_LABELS[modal.subsectionType] ? modal.subsectionType : 'text';
  const [type, setType] = useState(initialType);
  const [title, setTitle] = useState('');
  const section = data.sections.find((item) => item.id === modal.sectionId);
  const availableTypes = Object.entries(SECTION_TYPE_LABELS).filter(([itemType]) => itemType !== 'progress');

  useEffect(() => {
    setType(initialType);
    setTitle('');
  }, [initialType, modal.sectionId]);

  const submit = (event) => {
    event.preventDefault();
    if (!section) return;
    const subsection = createSubsection(type, { title });
    onSave((next) => {
      const target = next.sections.find((item) => item.id === modal.sectionId);
      if (!target) return;
      target.subsections.push(subsection);
      target.updatedAt = Date.now();
      addRecentEdit(next, SECTION_TYPE_LABELS[type], subsection.title);
    }, `已新增${subsection.title}`);
    onClose();
  };

  return (
    <form className="add-subsection-form" onSubmit={submit}>
      <h3>新增小标题</h3>
      <p className="muted">添加到“{section?.title || '当前栏目'}”，先选择内容类型，再设置易于检索的标题。</p>
      <div className="add-subsection-type-grid">
        {availableTypes.map(([itemType, label]) => (
          <button type="button" className={type === itemType ? 'active' : ''} key={itemType} onClick={() => setType(itemType)}>
            <span>{icons[itemType]}</span><strong>{label}</strong>
          </button>
        ))}
      </div>
      <label>
        <span>小标题</span>
        <input autoFocus value={title} onChange={(event) => setTitle(event.target.value)} placeholder={SECTION_TYPE_LABELS[type]} />
      </label>
      <div className="add-subsection-preview">
        <span>将创建</span>
        <strong>{title.trim() || SECTION_TYPE_LABELS[type]}</strong>
        <em>{SECTION_TYPE_LABELS[type]}</em>
      </div>
      <div className="modal-actions">
        <button type="button" className="btn-ghost" onClick={onClose}>取消</button>
        <button type="submit" className="btn-primary">保存并创建</button>
      </div>
    </form>
  );
}

function SubsectionStylePanel({ data, modal, onSave, onClose }) {
  const section = data.sections.find((item) => item.id === modal.sectionId);
  const subsection = section?.subsections?.find((item) => item.id === modal.subId);
  const descriptions = {
    text: '连续撰写正文、结论和研究笔记', flow: '按步骤组织实验或分析流程', table: '用结构化行列整理参数与结果',
    mindmap: '用树状节点拆解概念和证据', experiment: '记录实验条件、结果与复盘', literature: '按分类管理 DOI、摘要和笔记', draft: '手写、便签和自由画布'
  };
  if (!section || !subsection) return <EmptyState title="未找到小节" note="该小节可能已经被移动或删除。" />;
  const convert = (type) => {
    if (type === subsection.type) return;
    onSave((next) => convertSubsectionType(next, section.id, subsection.id, type), '已更换卡片样式');
    onClose();
  };
  return (
    <>
      <h3>更换卡片样式</h3>
      <p className="muted">保留当前标题和卡片位置，并尽量把已有内容迁移到新样式中。</p>
      <div className="subsection-style-grid">
        {Object.entries(descriptions).map(([type, description]) => (
          <button type="button" className={subsection.type === type ? 'active' : ''} disabled={subsection.type === type} key={type} onClick={() => convert(type)}>
            <span>{icons[type]}</span><strong>{SECTION_TYPE_LABELS[type]}</strong><em>{description}</em>
          </button>
        ))}
      </div>
    </>
  );
}

function CommandPalettePanel({ data, currentSectionId, reportMode, onClose, onOpenModal, onOpenSection, onOpenDashboard, onAddSection, onReportMode, onSave, onRedo, onToggleFullscreen, setNotice }) {
  const [keyword, setKeyword] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const items = useMemo(() => buildCommandPaletteItems(data, { currentSectionId, reportMode }), [data, currentSectionId, reportMode]);
  const results = useMemo(() => filterCommandPaletteItems(items, keyword), [items, keyword]);
  useEffect(() => setActiveIndex(0), [keyword]);
  const execute = async (item) => {
    if (!item) return;
    if (item.modalType) return onOpenModal({ type: item.modalType });
    if (item.subsectionType) return onOpenModal({ type: 'addSubsection', sectionId: item.sectionId, subsectionType: item.subsectionType });
    if (item.id === 'go-dashboard') { onClose(); onOpenDashboard(); return; }
    if (item.sectionId) { onClose(); onOpenSection(item.sectionId); return; }
    if (item.id === 'add-section') { onClose(); onAddSection(); return; }
    if (item.id === 'trash-restore-latest') {
      const latest = collectRecycleBin(data).reduce((selected, entry) => !selected || Number(entry.deletedAt || 0) > Number(selected.deletedAt || 0) ? entry : selected, null);
      if (!latest) { onClose(); setNotice('回收站为空'); return; }
      onSave((next) => { restoreLatestRecycleBinItem(next); }, '已恢复最近删除的内容');
      onClose();
      setNotice(`已恢复：${latest.title || latest.type}`);
      return;
    }
    if (item.id === 'toggle-report-mode') { onReportMode(!reportMode); onClose(); setNotice(reportMode ? '已退出汇报模式' : '已开启汇报模式'); return; }
    if (item.id === 'redo-last-step') { onClose(); onRedo(); return; }
    if (item.id === 'save-now') { onClose(); setNotice('已保存当前编辑状态'); return; }
    if (item.id === 'toggle-fullscreen') {
      onClose();
      await onToggleFullscreen();
    }
  };
  const handleKeyDown = (event) => {
    if (event.key === 'ArrowDown') { event.preventDefault(); setActiveIndex((index) => Math.min(results.length - 1, index + 1)); }
    if (event.key === 'ArrowUp') { event.preventDefault(); setActiveIndex((index) => Math.max(0, index - 1)); }
    if (event.key === 'Enter') { event.preventDefault(); execute(results[activeIndex]); }
  };
  return (
    <div className="command-palette">
      <span className="command-palette-kicker">快速命令面板（Ctrl/Cmd + K）</span>
      <input autoFocus value={keyword} onChange={(event) => setKeyword(event.target.value)} onKeyDown={handleKeyDown} placeholder="输入命令，例如：打开日程 / 新增研究方向 / 打开失败库" />
      <div className="command-palette-list">
        {results.length ? results.map((item, index) => (
          <button className={index === activeIndex ? 'active' : ''} key={item.id} onMouseEnter={() => setActiveIndex(index)} onClick={() => execute(item)}>
            <strong>{item.title}</strong><span>{item.keywords}</span>
          </button>
        )) : <EmptyState title="没有匹配命令" note="换一个动作名称或关键词试试。" />}
      </div>
    </div>
  );
}

function GlobalSearchPanel({ data, search, setSearch, onClose, onOpenModal, onOpenSection, onSelectDate, setNotice }) {
  const [type, setType] = useState('all');
  const [directionId, setDirectionId] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const records = useMemo(() => collectGlobalSearchRecords(data), [data]);
  const results = useMemo(() => filterGlobalSearchRecords(records, { keyword: search, type, directionId, dateFrom, dateTo }), [records, search, type, directionId, dateFrom, dateTo]);
  const typeLabels = useMemo(() => Object.fromEntries(SEARCH_TYPE_OPTIONS), []);
  const goToResult = (item) => {
    if (item.type === 'paper-library') return onOpenModal({ type: 'paperLibrary', highlightPaperId: item.paperId });
    if (item.type === 'failure' && !item.sectionId) return onOpenModal({ type: 'failureLibrary', highlightFailureId: item.failureId });
    onClose();
    if (item.date && ['schedule', 'schedule-note', 'experiment-diary', 'literature-diary'].includes(item.type)) onSelectDate(item.date);
    if (item.sectionId) onOpenSection(item.sectionId, item.subId || '');
    if (item.type === 'schedule') window.setTimeout(() => onOpenModal({ type: 'scheduleTask', date: item.date, eventId: item.eventId }), 140);
    setNotice(`已定位：${item.title}`);
  };
  return (
    <>
      <h3>全局搜索与筛选</h3>
      <div className="global-search-filters">
        <label className="global-search-keyword"><span>关键词</span><input autoFocus value={search} onChange={(event) => setSearch(event.target.value)} placeholder="标题 / 内容 / 条件 / DOI" /></label>
        <label><span>内容类型</span><select value={type} onChange={(event) => setType(event.target.value)}>{SEARCH_TYPE_OPTIONS.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
        <label><span>研究方向</span><DirectionSelect data={data} value={directionId} onChange={setDirectionId} includeAll ariaLabel="筛选搜索研究方向" /></label>
        <label><span>开始日期</span><input type="date" value={dateFrom} onChange={(event) => setDateFrom(event.target.value)} /></label>
        <label><span>结束日期</span><input type="date" value={dateTo} onChange={(event) => setDateTo(event.target.value)} /></label>
      </div>
      <div className="global-search-summary"><span>{results.length} 条结果</span>{results.length === 100 ? <em>最多显示前 100 条</em> : null}</div>
      <div className="search-results global-search-results">
        {results.length ? results.map((item) => (
          <button key={`${item.type}-${item.id}`} onClick={() => goToResult(item)}>
            <div className="search-result-heading"><strong>{item.title || '未命名内容'}</strong><span>{typeLabels[item.type] || item.type}</span></div>
            <p>{[item.directionTitle, item.sectionTitle, item.subsectionTitle].filter(Boolean).join(' / ')}</p>
            <em>{String(item.preview || '无预览内容').replace(/\s+/g, ' ').slice(0, 220)}</em>
            <small>{item.date || '日期未知'}</small>
          </button>
        )) : <EmptyState title="没有匹配结果" note="尝试调整关键词、内容类型或日期范围。" />}
      </div>
    </>
  );
}

function ModalHost({ modal, data, currentSectionId, theme, reportMode, search, setSearch, onClose, onSave, onTheme, onReportMode, onExportJson, onCopyResearchJson, onCopyResearchText, onExportLocalSnapshot, onExportMarkdown, onExportBibTeX, onExportWord, onExportPpt, onPrintPdf, onImport, onImportRaw, onApplyPreparedImport, onImportClipboard, onOpenModal, onOpenSection, onSelectDate, onOpenDashboard, onAddSection, onUndo, onRedo, onToggleFullscreen, historyState, onRestoreHistoryVersion, setNotice }) {
  const [capture, setCapture] = useState(() => {
    const rememberedType = localStorage.getItem(QUICK_CAPTURE_LAST_TYPE_KEY) || 'inspiration';
    const type = QUICK_CAPTURE_TYPES.some((item) => item.type === rememberedType) ? rememberedType : 'inspiration';
    return { type, date: todayIso(), title: '', doi: '', content: '', directionId: '' };
  });
  const [importText, setImportText] = useState('');
  const [importDragActive, setImportDragActive] = useState(false);
  const localSnapshots = useMemo(() => {
    if (modal.type !== 'snapshotImport') return [];
    const records = [];
    for (let index = 0; index < localStorage.length; index += 1) {
      const key = localStorage.key(index);
      if (!key) continue;
      records.push({ key, value: localStorage.getItem(key) || '' });
    }
    return collectLocalImportSnapshots(records);
  }, [modal.type]);
  const saveQuickCapture = () => {
    localStorage.setItem(QUICK_CAPTURE_LAST_TYPE_KEY, capture.type);
    onSave((next) => addQuickCapture(next, capture), '已保存快速记录');
    onClose();
  };

  if (modal.type === 'quickCapture') {
    const captureMeta = QUICK_CAPTURE_TYPES.find((item) => item.type === capture.type) || QUICK_CAPTURE_TYPES[0];
    return (
      <div className="modal-overlay quick-capture-overlay" onMouseDown={onClose}>
        <form className="modal-content quick-capture-modal" onMouseDown={(event) => event.stopPropagation()} onSubmit={(event) => { event.preventDefault(); saveQuickCapture(); }} onKeyDown={(event) => {
          if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') { event.preventDefault(); saveQuickCapture(); }
        }}>
          <header className="quick-capture-head">
            <div className="quick-capture-head-icon">{icons.lightbulb}</div>
            <div><h3>快速记录</h3><p>把当天要写的东西直接放到正确位置，稍后再整理。</p></div>
            <button type="button" className="btn-icon" onClick={onClose} aria-label="关闭快速记录">×</button>
          </header>
          <div className="quick-capture-body">
            <div className="quick-capture-type-grid" aria-label="记录类型">
              {QUICK_CAPTURE_TYPES.map((item) => <button type="button" key={item.type} className={`quick-capture-type-option ${capture.type === item.type ? 'active' : ''}`} onClick={() => setCapture((previous) => ({ ...previous, type: item.type }))}><span>{item.label.slice(0, 1)}</span><strong>{item.label}</strong></button>)}
            </div>
            <label className="quick-capture-field"><span>记录日期</span><input className="input-field" type="date" value={capture.date} onChange={(event) => setCapture((previous) => ({ ...previous, date: event.target.value }))} /></label>
            {capture.type !== 'inspiration' && <label className="quick-capture-field"><span>研究方向</span><DirectionSelect data={data} value={capture.directionId} onChange={(directionId) => setCapture((previous) => ({ ...previous, directionId }))} /></label>}
            <label className="quick-capture-field"><span>{captureMeta.titleLabel || '标题'}</span><input className="input-field" autoFocus placeholder={captureMeta.titleLabel || '标题'} value={capture.title} onChange={(event) => setCapture((previous) => ({ ...previous, title: event.target.value }))} /></label>
            {capture.type === 'literature' && <label className="quick-capture-field"><span>DOI（可选）</span><input className="input-field" placeholder="10.xxxx/xxxxx" value={capture.doi} onChange={(event) => setCapture((previous) => ({ ...previous, doi: event.target.value }))} /></label>}
            <label className="quick-capture-field"><span>{captureMeta.contentLabel || '内容'}</span><textarea className="input-field quick-capture-textarea" rows={5} placeholder={captureMeta.contentLabel || '内容'} value={capture.content} onChange={(event) => setCapture((previous) => ({ ...previous, content: event.target.value }))} /></label>
            <div className="quick-capture-hint">按 Ctrl / Cmd + Enter 可以直接保存</div>
          </div>
          <footer className="quick-capture-footer"><button type="button" className="btn-ghost" onClick={onClose}>取消</button><button type="submit" className="btn-primary">保存记录</button></footer>
        </form>
      </div>
    );
  }

  return (
    <div className="modal-overlay" onMouseDown={onClose}>
      <div className="modal-content" onMouseDown={(event) => event.stopPropagation()}>
        <button className="modal-close" onClick={onClose}>×</button>
        {modal.type === 'commandPalette' && (
          <CommandPalettePanel data={data} currentSectionId={currentSectionId} reportMode={reportMode} onClose={onClose} onOpenModal={onOpenModal} onOpenSection={onOpenSection} onOpenDashboard={onOpenDashboard} onAddSection={onAddSection} onReportMode={onReportMode} onSave={onSave} onRedo={onRedo} onToggleFullscreen={onToggleFullscreen} setNotice={setNotice} />
        )}
        {modal.type === 'scheduleTask' && (
          <ScheduleTaskEditor data={data} modal={modal} onSave={onSave} onClose={onClose} />
        )}
        {modal.type === 'diaryDateDetail' && (
          <DiaryDateDetailPanel data={data} modal={modal} onSave={onSave} onOpenModal={onOpenModal} />
        )}
        {modal.type === 'diaryMonthOverview' && (
          <DiaryMonthOverviewPanel data={data} modal={modal} onSelectDate={onSelectDate} onClose={onClose} />
        )}
        {modal.type === 'themeDisplay' && (
          <ThemeDisplayPanel theme={theme} reportMode={reportMode} onTheme={onTheme} onReportMode={onReportMode} />
        )}
        {modal.type === 'addSubsection' && (
          <AddSubsectionPanel data={data} modal={modal} onSave={onSave} onClose={onClose} />
        )}
        {modal.type === 'subsectionStyle' && (
          <SubsectionStylePanel data={data} modal={modal} onSave={onSave} onClose={onClose} />
        )}
        {modal.type === 'crashRecovery' && (
          <>
            <h3>恢复未完成内容</h3>
            <p className="muted">检测到上次会话可能异常结束。恢复会用异常退出前的内容覆盖当前本地数据。</p>
            <div className="crash-recovery-summary">
              <span>保存时间</span>
              <strong>{modal.recovery?.updatedAt ? new Date(modal.recovery.updatedAt).toLocaleString() : '未知时间'}</strong>
              <span>栏目数量</span>
              <strong>{modal.recovery?.data?.sections?.length || 0}</strong>
            </div>
            <div className="modal-actions">
              <button type="button" className="btn-ghost" onClick={() => {
                localStorage.removeItem(CRASH_POINT_KEY);
                setNotice('已保留当前本地数据');
                onClose();
              }}>保留当前数据</button>
              <button type="button" className="btn-primary" onClick={() => {
                onSave((next) => {
                  const recovered = clone(modal.recovery.data);
                  Object.keys(next).forEach((key) => delete next[key]);
                  Object.assign(next, recovered);
                }, '已恢复异常退出前的内容');
                onClose();
              }}>恢复未完成内容</button>
            </div>
          </>
        )}
        {modal.type === 'tools' && (
          <>
            <h3>工具</h3>
            <div className="tool-grid">
              <button onClick={() => onOpenModal({ type: 'themeDisplay' })}>主题与显示</button>
              <button onClick={onExportJson}>导出 JSON</button>
              <button onClick={onCopyResearchJson}>复制研究 JSON</button>
              <button onClick={onCopyResearchText}>复制研究文本</button>
              <button onClick={onExportMarkdown}>导出 Markdown</button>
              <button onClick={onExportBibTeX}>导出 BibTeX</button>
              <button onClick={onExportWord}>导出 Word</button>
              <button onClick={onExportPpt}>导出 PPT</button>
              <button onClick={onPrintPdf}>打印 / PDF</button>
              <button onClick={onExportLocalSnapshot}>导出本地快照文件</button>
              <button onClick={() => onOpenModal({ type: 'failureLibrary' })}>失败库</button>
              <button onClick={() => onOpenModal({ type: 'paperLibrary' })}>全局论文库</button>
              <button onClick={() => onOpenModal({ type: 'weeklyReport' })}>周报</button>
              <button onClick={() => onOpenModal({ type: 'labTools' })}>实验室工具</button>
              <button onClick={() => onOpenModal({ type: 'onboardingGuide' })}>新手指导</button>
              <button onClick={() => onOpenModal({ type: 'shortcuts' })}>快捷键帮助</button>
              <label className="tool-upload">导入 JSON<input type="file" accept="application/json,.json" hidden onChange={(event) => { onImport(event.target.files?.[0]); event.target.value = ''; }} /></label>
              <button onClick={() => onOpenModal({ type: 'importText' })}>导入文本</button>
              <button onClick={onImportClipboard}>剪贴板导入</button>
              <button onClick={() => onOpenModal({ type: 'snapshotImport' })}>本地快照</button>
              <button onClick={() => onOpenModal({ type: 'historyVersions' })}>历史版本</button>
              <button onClick={() => onOpenModal({ type: 'autoBackup' })}>自动备份</button>
              <button onClick={() => onOpenModal({ type: 'recycleBin' })}>回收站</button>
            </div>
            <div
              className={`json-import-dropzone ${importDragActive ? 'is-active' : ''}`}
              onDragEnter={(event) => { if (event.dataTransfer?.types?.includes('Files')) { event.preventDefault(); setImportDragActive(true); } }}
              onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; }}
              onDragLeave={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) setImportDragActive(false); }}
              onDrop={(event) => {
                event.preventDefault();
                setImportDragActive(false);
                const file = [...(event.dataTransfer?.files || [])][0];
                if (!file || (!file.name.toLowerCase().endsWith('.json') && file.type !== 'application/json')) {
                  setNotice('请拖入 JSON 备份文件');
                  return;
                }
                onImport(file);
              }}
              role="button"
              tabIndex={0}
              aria-label="拖放 JSON 备份文件"
            >
              <strong>{importDragActive ? '释放以读取备份' : '拖放 JSON 备份到这里'}</strong>
              <span>读取后仍会显示覆盖范围确认，不会立即改写当前数据</span>
            </div>
          </>
        )}
        {modal.type === 'importText' && (
          <>
            <h3>导入文本</h3>
            <p className="muted">粘贴 JSON 数据、导出的备份内容，或包含 data 字段的本地快照。</p>
            <textarea className="import-textarea" rows={12} value={importText} onChange={(event) => setImportText(event.target.value)} placeholder='{"version":"14.0","sections":[...]}' />
            <div className="modal-actions">
              <button className="btn-ghost" onClick={onClose}>取消</button>
              <button className="btn-primary" onClick={() => {
                onImportRaw(importText, '已从文本导入数据');
              }}>导入文本</button>
            </div>
          </>
        )}
        {modal.type === 'confirmImport' && (
          <>
            <h3>确认覆盖本地数据</h3>
            <p className="muted">请核对导入内容。确认后会替换当前工作区，现有数据仍可从自动备份或已导出的文件恢复。</p>
            <div className="import-confirm-grid">
              <Stat label="栏目" value={modal.prepared.summary.sections} />
              <Stat label="日程" value={modal.prepared.summary.scheduleEvents} />
              <Stat label="实验日记" value={modal.prepared.summary.experimentEntries} />
              <Stat label="文献日记" value={modal.prepared.summary.literatureEntries} />
              <Stat label="回收站" value={modal.prepared.summary.recycleItems} />
            </div>
            <div className="import-warning">覆盖操作不会合并两份数据。建议先导出当前 JSON 作为独立备份。</div>
            <div className="modal-actions">
              <button type="button" className="btn-ghost" onClick={() => {
                setNotice('已取消导入，当前数据未改变');
                onClose();
              }}>取消</button>
              <button type="button" className="btn-primary danger" onClick={() => onApplyPreparedImport(modal.prepared, modal.message)}>确认覆盖</button>
            </div>
          </>
        )}
        {modal.type === 'shortcuts' && (
          <>
            <h3>快捷键帮助</h3>
            <p className="muted">这些快捷键用于快速执行命令、保存当前状态和关闭浮层。常用：Ctrl / Cmd + K 打开快速命令面板。</p>
            <div className="shortcut-list">
              {getKeyboardShortcuts().map((shortcut) => (
                <div className="shortcut-row" key={shortcut.keys}>
                  <kbd>{shortcut.keys}</kbd>
                  <span>{shortcut.action}</span>
                </div>
              ))}
            </div>
          </>
        )}
        {modal.type === 'paperLibrary' && (
          <PaperLibraryPanel data={data} onSave={onSave} onOpenSection={onOpenSection} onOpenModal={onOpenModal} onClose={onClose} setNotice={setNotice} highlightPaperId={modal.highlightPaperId} />
        )}
        {modal.type === 'failureLibrary' && (
          <FailureLibraryPanel data={data} onSave={onSave} onOpenModal={onOpenModal} onOpenSection={onOpenSection} onClose={onClose} setNotice={setNotice} highlightFailureId={modal.highlightFailureId} />
        )}
        {modal.type === 'weeklyReport' && (
          <WeeklyReportPanel data={data} setNotice={setNotice} />
        )}
        {modal.type === 'todayWrapUp' && (
          <TodayWrapUpPanel data={data} onOpenSection={onOpenSection} onClose={onClose} setNotice={setNotice} />
        )}
        {modal.type === 'labTools' && (
          <LabToolsPanel />
        )}
        {modal.type === 'autoBackup' && (
          <AutoBackupPanel data={data} onOpenModal={onOpenModal} setNotice={setNotice} />
        )}
        {modal.type === 'onboardingGuide' && (
          <OnboardingGuidePanel data={data} onOpenModal={onOpenModal} onOpenSection={(sectionId) => {
            onOpenSection(sectionId);
            onClose();
          }} />
        )}
        {modal.type === 'historyVersions' && (
          <HistoryVersionsPanel
            historyState={historyState}
            onRequestRestore={(version) => onOpenModal({
              type: 'confirmAction', heading: '恢复历史版本', itemTitle: version.timestamp ? new Date(version.timestamp).toLocaleString() : `版本 ${version.index + 1}`,
              description: `将当前工作区覆盖为该快照（${version.sectionCount} 个栏目）。`, consequence: '恢复操作会形成新的历史快照，之后仍可撤销。',
              confirmLabel: '确认恢复', onConfirm: () => onRestoreHistoryVersion(version.index)
            })}
          />
        )}
        {modal.type === 'snapshotImport' && (
          <>
            <h3>本地快照</h3>
            <p className="muted">从浏览器内保存的自动备份或手动备份中恢复，恢复前会再次确认覆盖范围。</p>
            <div className="snapshot-list">
              {localSnapshots.length ? localSnapshots.map((snapshot) => (
                <div className="snapshot-item" key={snapshot.id}>
                  <div>
                    <strong>{snapshot.label}</strong>
                    <span>{snapshot.source === 'auto' ? '自动备份' : '手动备份'}</span>
                  </div>
                  <button className="btn-ghost" onClick={() => {
                    onImportRaw(snapshot.raw, '已从本地快照导入数据');
                  }}>导入</button>
                </div>
              )) : <EmptyState title="暂无本地快照" note="先使用自动备份，或等待每日自动备份生成后再恢复。" />}
            </div>
          </>
        )}
        {modal.type === 'search' && (
          <GlobalSearchPanel data={data} search={search} setSearch={setSearch} onClose={onClose} onOpenModal={onOpenModal} onOpenSection={onOpenSection} onSelectDate={onSelectDate} setNotice={setNotice} />
        )}
        {modal.type === 'recent' && (
          <>
            <h3>最近编辑</h3>
            <div className="search-results">
              {(data.recentEdits || []).map((item) => ({ ...item, sectionId: '' })).map((item) => (
                <button key={item.id} onClick={() => { if (item.sectionId) onOpenSection(item.sectionId); onClose(); }}>
                  <span>{item.type}</span>
                  <strong>{item.title}</strong>
                </button>
              ))}
            </div>
          </>
        )}
        {modal.type === 'sync' && (
          <SyncCenter data={data} onExportJson={onExportJson} onExportMarkdown={onExportMarkdown} onImportRaw={onImportRaw} setNotice={setNotice} />
        )}
        {modal.type === 'confirmAction' && (
          <>
            <h3>{modal.heading || '确认操作'}</h3>
            <div className={`danger-confirm-card ${modal.permanent ? 'is-permanent' : ''}`}>
              <span>{modal.permanent ? '不可恢复操作' : '可恢复操作'}</span>
              <strong>{modal.itemTitle || '当前内容'}</strong>
              <p>{modal.description}</p>
              <em>{modal.consequence}</em>
            </div>
            <div className="modal-actions">
              <button type="button" className="btn-ghost" onClick={onClose}>取消</button>
              <button type="button" className={`btn-primary ${modal.permanent ? 'danger' : ''}`} onClick={() => {
                modal.onConfirm?.();
                onClose();
              }}>{modal.confirmLabel || '确认'}</button>
            </div>
          </>
        )}
        {modal.type === 'recycleBin' && (
          <RecycleBinPanel data={data} onSave={onSave} onConfirmAction={(action) => onOpenModal({ type: 'confirmAction', ...action })} />
        )}
      </div>
    </div>
  );
}

function SelectionToolbar() {
  const [toolbar, setToolbar] = useState({ show: false, left: 0, top: 0 });

  const updateToolbar = () => {
    const selection = window.getSelection();
    if (!selection || selection.rangeCount === 0 || selection.isCollapsed) {
      setToolbar((previous) => ({ ...previous, show: false }));
      return;
    }
    const node = selection.anchorNode?.nodeType === Node.TEXT_NODE ? selection.anchorNode.parentElement : selection.anchorNode;
    const editable = node?.closest?.('[contenteditable="true"]');
    if (!editable || editable.closest('.research-rich-editor') || editable.classList.contains('ProseMirror')) {
      setToolbar((previous) => ({ ...previous, show: false }));
      return;
    }
    const rect = selection.getRangeAt(0).getBoundingClientRect();
    if (!rect.width && !rect.height) {
      setToolbar((previous) => ({ ...previous, show: false }));
      return;
    }
    setToolbar({
      show: true,
      left: Math.round(rect.left + rect.width / 2),
      top: Math.max(12, Math.round(rect.top - 48))
    });
  };

  useEffect(() => {
    document.addEventListener('selectionchange', updateToolbar);
    window.addEventListener('mouseup', updateToolbar);
    window.addEventListener('keyup', updateToolbar);
    window.addEventListener('scroll', updateToolbar, true);
    return () => {
      document.removeEventListener('selectionchange', updateToolbar);
      window.removeEventListener('mouseup', updateToolbar);
      window.removeEventListener('keyup', updateToolbar);
      window.removeEventListener('scroll', updateToolbar, true);
    };
  }, []);

  const keepSelection = (event) => event.preventDefault();
  const runCommand = (command, value = null) => {
    document.execCommand(command, false, value);
    window.setTimeout(updateToolbar, 0);
  };
  const insertImage = () => {
    const source = window.prompt('插图 URL 或 data:image', '');
    if (!source) return;
    document.execCommand('insertHTML', false, buildEditableImageBlock({ source, alt: '选区插图', caption: '选区插图' }));
    window.setTimeout(updateToolbar, 0);
  };

  return (
    <div className={`selection-toolbar ${toolbar.show ? 'show' : ''}`} style={{ left: toolbar.left, top: toolbar.top }}>
      <button onMouseDown={keepSelection} onClick={() => document.execCommand('bold')}>B</button>
      <button onMouseDown={keepSelection} onClick={() => runCommand('foreColor', '#b45309')} style={{ color: '#f59e0b' }}>琥珀</button>
      <button onMouseDown={keepSelection} onClick={() => runCommand('foreColor', '#2563eb')} style={{ color: '#93c5fd' }}>海蓝</button>
      <button onMouseDown={keepSelection} onClick={() => runCommand('foreColor', '#059669')} style={{ color: '#6ee7b7' }}>青绿</button>
      <label onMouseDown={keepSelection}>自定<input type="color" onChange={(event) => runCommand('foreColor', event.target.value)} aria-label="自定义文字颜色" /></label>
      <button onMouseDown={keepSelection} onClick={() => runCommand('backColor', '#fef3c7')}>柔黄</button>
      <button onMouseDown={keepSelection} onClick={() => runCommand('backColor', '#dbeafe')}>浅蓝</button>
      <button onMouseDown={keepSelection} onClick={() => runCommand('backColor', '#dcfce7')}>浅绿</button>
      <button onMouseDown={keepSelection} onClick={() => document.execCommand('removeFormat')}>清除</button>
      <button onMouseDown={keepSelection} onClick={insertImage}>图片</button>
    </div>
  );
}

function getFloatingViewport() {
  if (typeof window === 'undefined') return { width: 1280, height: 800 };
  return { width: window.innerWidth, height: window.innerHeight };
}

function clampQuickCapturePosition(position) {
  const viewport = getFloatingViewport();
  const compact = viewport.width <= 768;
  const clamped = clampFloatingControlPosition(position, {
    ...viewport,
    controlWidth: compact ? 50 : 58,
    controlHeight: compact ? 50 : 58,
    margin: compact ? 14 : 16
  });
  if (compact) return clamped;

  const sidebarWidth = Math.min(252, Math.max(224, viewport.width * 0.148));
  const tocWidth = Math.min(232, Math.max(208, viewport.width * 0.144));
  const contentStart = sidebarWidth + tocWidth + 16;
  if (clamped.x < contentStart) {
    return clampFloatingControlPosition(
      { x: viewport.width - 80, y: viewport.height - 80 },
      { ...viewport, controlWidth: 58, controlHeight: 58, margin: 16 }
    );
  }
  return {
    ...clamped,
    x: Math.max(contentStart, clamped.x)
  };
}

function readQuickCapturePosition() {
  const viewport = getFloatingViewport();
  const fallback = clampQuickCapturePosition({
    x: viewport.width - 80,
    y: viewport.height - (viewport.width <= 768 ? 154 : 80)
  });
  if (typeof localStorage === 'undefined') return fallback;
  try {
    const saved = JSON.parse(localStorage.getItem(QUICK_CAPTURE_FAB_POSITION_KEY) || 'null');
    return saved ? clampQuickCapturePosition(saved) : fallback;
  } catch {
    return fallback;
  }
}

function QuickCaptureFab({ onOpen }) {
  const [position, setPosition] = useState(readQuickCapturePosition);
  const [draggingFab, setDraggingFab] = useState(false);
  const dragRef = useRef(null);
  const positionRef = useRef(position);
  const suppressClickRef = useRef(false);

  const updatePosition = (nextPosition) => {
    const clamped = clampQuickCapturePosition(nextPosition);
    positionRef.current = clamped;
    setPosition(clamped);
    return clamped;
  };

  const savePosition = (nextPosition) => {
    const clamped = updatePosition(nextPosition);
    setLocalStorageSafely(QUICK_CAPTURE_FAB_POSITION_KEY, JSON.stringify(clamped));
  };

  useEffect(() => {
    const handleResize = () => savePosition(position);
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [position.x, position.y]);

  const handlePointerDown = (event) => {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture?.(event.pointerId);
    dragRef.current = {
      startX: event.clientX,
      startY: event.clientY,
      offsetX: event.clientX - position.x,
      offsetY: event.clientY - position.y
    };
    suppressClickRef.current = false;
    setDraggingFab(true);
  };

  const handlePointerMove = (event) => {
    const drag = dragRef.current;
    if (!drag) return;
    if (Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < 5) return;
    event.preventDefault();
    suppressClickRef.current = true;
    updatePosition({ x: event.clientX - drag.offsetX, y: event.clientY - drag.offsetY });
  };

  const finishPointerDrag = () => {
    if (!dragRef.current) return;
    dragRef.current = null;
    setDraggingFab(false);
    setLocalStorageSafely(QUICK_CAPTURE_FAB_POSITION_KEY, JSON.stringify(positionRef.current));
  };

  const handlePointerEnd = (event) => {
    event.currentTarget.releasePointerCapture?.(event.pointerId);
    finishPointerDrag();
  };

  useEffect(() => {
    if (!draggingFab) return undefined;
    const move = (event) => handlePointerMove(event);
    const end = () => finishPointerDrag();
    window.addEventListener('pointermove', move, { passive: false });
    window.addEventListener('pointerup', end);
    window.addEventListener('pointercancel', end);
    window.addEventListener('blur', end);
    return () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', end);
      window.removeEventListener('pointercancel', end);
      window.removeEventListener('blur', end);
    };
  }, [draggingFab]);

  const handleClick = () => {
    if (suppressClickRef.current) {
      suppressClickRef.current = false;
      return;
    }
    onOpen();
  };

  return (
    <button
      className={`quick-capture-fab ${draggingFab ? 'is-dragging' : ''}`}
      style={{ left: `${position.x}px`, top: `${position.y}px`, right: 'auto', bottom: 'auto' }}
      onClick={handleClick}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerEnd}
      onPointerCancel={handlePointerEnd}
      onLostPointerCapture={finishPointerDrag}
      aria-label="快速记录；可拖动调整位置"
      title="快速记录（可拖动）"
    >
      ✦
    </button>
  );
}

function getMobileQuickbarViewport() {
  if (typeof window === 'undefined') return { width: 390, height: 844 };
  return { width: window.innerWidth, height: window.innerHeight };
}

function readMobileQuickbarPosition() {
  const viewport = getMobileQuickbarViewport();
  const fallback = clampMobileQuickbarPosition(
    { x: viewport.width - 76, y: viewport.height - 92 },
    viewport
  );
  if (typeof localStorage === 'undefined') return fallback;
  try {
    const saved = JSON.parse(localStorage.getItem(MOBILE_QUICKBAR_POSITION_KEY) || 'null');
    return saved ? clampMobileQuickbarPosition(saved, viewport) : fallback;
  } catch {
    return fallback;
  }
}

function MobileQuickbar({ onRecent, onSchedule, onSearch, onSync }) {
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(MOBILE_QUICKBAR_COLLAPSED_KEY) === '1');
  const [position, setPosition] = useState(readMobileQuickbarPosition);
  const [draggingQuickbar, setDraggingQuickbar] = useState(false);
  const quickbarDragRef = useRef(null);
  const quickbarPositionRef = useRef(position);
  const suppressQuickbarClickRef = useRef(false);

  useEffect(() => {
    localStorage.setItem(MOBILE_QUICKBAR_COLLAPSED_KEY, collapsed ? '1' : '0');
  }, [collapsed]);

  useEffect(() => {
    const handleResize = () => {
      setPosition((previous) => {
        const next = clampMobileQuickbarPosition(previous, getMobileQuickbarViewport());
        quickbarPositionRef.current = next;
        localStorage.setItem(MOBILE_QUICKBAR_POSITION_KEY, JSON.stringify(next));
        return next;
      });
    };
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  const updateQuickbarPosition = (next) => {
    quickbarPositionRef.current = next;
    setPosition(next);
  };

  const handlePointerDown = (event) => {
    if (!collapsed) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    quickbarDragRef.current = {
      offsetX: event.clientX - position.x,
      offsetY: event.clientY - position.y
    };
    suppressQuickbarClickRef.current = false;
    setDraggingQuickbar(true);
  };

  const handlePointerMove = (event) => {
    if (!quickbarDragRef.current) return;
    event.preventDefault();
    const next = clampMobileQuickbarPosition(
      {
        x: event.clientX - quickbarDragRef.current.offsetX,
        y: event.clientY - quickbarDragRef.current.offsetY
      },
      getMobileQuickbarViewport()
    );
    suppressQuickbarClickRef.current = true;
    updateQuickbarPosition(next);
  };

  const finishQuickbarDrag = () => {
    if (!quickbarDragRef.current) return;
    quickbarDragRef.current = null;
    setDraggingQuickbar(false);
    localStorage.setItem(MOBILE_QUICKBAR_POSITION_KEY, JSON.stringify(quickbarPositionRef.current));
  };

  const handlePointerEnd = (event) => {
    event.currentTarget.releasePointerCapture?.(event.pointerId);
    finishQuickbarDrag();
  };

  useEffect(() => {
    if (!draggingQuickbar) return undefined;
    const move = (event) => handlePointerMove(event);
    const end = () => finishQuickbarDrag();
    window.addEventListener('pointermove', move, { passive: false });
    window.addEventListener('pointerup', end);
    window.addEventListener('pointercancel', end);
    window.addEventListener('blur', end);
    return () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', end);
      window.removeEventListener('pointercancel', end);
      window.removeEventListener('blur', end);
    };
  }, [draggingQuickbar]);

  const handleCapsuleClick = () => {
    if (suppressQuickbarClickRef.current) {
      suppressQuickbarClickRef.current = false;
      return;
    }
    setCollapsed(false);
  };

  const quickbarStyle = collapsed
    ? { left: `${position.x}px`, top: `${position.y}px`, right: 'auto', bottom: 'auto' }
    : undefined;

  return (
    <div className={`mobile-quickbar ${collapsed ? 'is-collapsed' : ''} ${draggingQuickbar ? 'is-dragging' : ''}`} style={quickbarStyle}>
      {collapsed ? (
        <button
          className="mobile-quickbar-capsule"
          onClick={handleCapsuleClick}
          onPointerDown={handlePointerDown}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerEnd}
          onPointerCancel={handlePointerEnd}
          onLostPointerCapture={finishQuickbarDrag}
          aria-label="展开或拖动移动快捷栏"
        >
          ⌃
        </button>
      ) : (
        <>
          <button className="mobile-quickbar-toggle" onClick={() => setCollapsed(true)} aria-label="折叠移动快捷栏">⌄</button>
          <div className="mobile-quickbar-actions">
            <button onClick={onRecent}>最近编辑</button>
            <button onClick={onSchedule}>今日日程</button>
            <button onClick={onSearch}>搜索跳转</button>
            <button onClick={onSync}>同步导出</button>
          </div>
        </>
      )}
    </div>
  );
}

function Stat({ label, value }) {
  return <div className="stat-card"><strong>{value}</strong><span>{label}</span></div>;
}

function CommandCard({ title, note, onClick }) {
  return <button className="command-card" onClick={onClick}><strong>{title}</strong><span>{note}</span></button>;
}

function EmptyState({ title, note }) {
  return <div className="empty-state"><strong>{title}</strong><p>{note}</p></div>;
}

function isSpecialSection(section) {
  return ['schedule', 'experiment-diary', 'literature-diary'].includes(section.kind);
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.style.display = 'none';
  document.body.appendChild(link);
  link.click();
  window.setTimeout(() => {
    link.remove();
    URL.revokeObjectURL(url);
  }, 1000);
}

function updateNode(nodes, nodeId, patch) {
  for (const node of nodes) {
    if (node.id === nodeId) Object.assign(node, patch);
    if (node.children) updateNode(node.children, nodeId, patch);
  }
}

function addMindmapChild(nodes, nodeId) {
  for (const node of nodes) {
    if (node.id === nodeId) {
      node.children = node.children || [];
      node.children.push({ id: createId('node'), text: '新节点', children: [] });
    }
    if (node.children) addMindmapChild(node.children, nodeId);
  }
}

function findPaper(subsection, categoryId, paperId) {
  return subsection.categories.find((cat) => cat.id === categoryId).papers.find((paper) => paper.id === paperId);
}
