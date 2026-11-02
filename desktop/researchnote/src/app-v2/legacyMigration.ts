import { researchAppFetch } from '../lib/researchAppFetch';

const LEGACY_STORAGE_KEY = 'academicResearchData';
const LEGACY_CRASH_POINT_KEY = 'academicResearchCrashPoint';
const LEGACY_AUTO_BACKUPS_KEY = 'academicResearchAutoBackups';
const LEGACY_HISTORY_DRAFTS_KEY = 'historyData';
const LEGACY_MANUAL_BACKUP_PREFIX = 'academicResearchBackup-';
const LEGACY_STORAGE_MODE_KEY = 'academicResearchDataStorageMode';
const LEGACY_DB_NAME = 'academicResearchAppDataDB';
const LEGACY_STORE_NAME = 'snapshots';
const LEGACY_CURRENT_ID = 'current';
const LEGACY_DRAFT_DB_NAME = 'academicResearchDraftCanvasDB';
const LEGACY_DRAFT_STORE_NAME = 'draftChunks';
const LEGACY_CLOUD_DB_NAME = 'academicResearchCloudDriveDB';
const LEGACY_CLOUD_STORE_NAME = 'directoryHandles';
const LEGACY_CLOUD_HANDLE_ID = 'sync-directory';
const LEGACY_CLOUD_FILE_NAME = 'keyandiary-sync.json';

export type LegacySnapshot = Record<string, unknown> & {
  version?: string;
  dataVersion?: string;
  sections?: Array<Record<string, unknown>>;
};

export type LegacyWritingExport = Record<string, unknown> & {
  format?: string;
  exportedAt?: string;
  entries: Array<Record<string, unknown>>;
  projects: Array<Record<string, unknown>>;
  tasks: Array<Record<string, unknown>>;
  attachments: Array<Record<string, unknown>>;
};

export type LegacySnapshotSummary = {
  source: 'indexeddb' | 'localstorage' | 'cloud-drive' | 'none';
  version: string;
  sectionCount: number;
  subsectionCount: number;
  directionCount: number;
  embeddedImageCount: number;
  bytes: number;
};

export type LegacySnapshotCandidate = {
  id: string;
  kind: 'primary' | 'crash-recovery' | 'auto-backup' | 'history-draft' | 'manual-backup'
    | 'indexeddb-record' | 'draft-recovery' | 'cloud-drive';
  label: string;
  source: Exclude<LegacySnapshotSummary['source'], 'none'>;
  sourceKey: string;
  updatedAt: number | null;
  sizeBytes: number;
  summary: LegacySnapshotSummary;
  snapshot: LegacySnapshot;
};

export type LegacySnapshotScan = {
  candidates: LegacySnapshotCandidate[];
  warnings: string[];
};

type SafeIndexedDbFactory = IDBFactory & {
  databases?: () => Promise<Array<{ name?: string; version?: number }>>;
};

type LegacyScannerOptions = {
  storage?: Storage | null;
  indexedDBFactory?: SafeIndexedDbFactory | null;
};

type ReadableDirectoryHandle = {
  name?: string;
  queryPermission?: (options: { mode: 'read' }) => Promise<string>;
  getFileHandle: (name: string) => Promise<{ getFile: () => Promise<{ text: () => Promise<string> }> }>;
};

function parseJson(value: unknown): unknown {
  if (typeof value !== 'string') return value;
  try {
    return JSON.parse(value);
  } catch {
    return null;
  }
}

function parseSnapshot(value: unknown): LegacySnapshot | null {
  if (!value) return null;
  const parsed = parseJson(value);
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
  const wrapper = parsed as Record<string, unknown>;
  const candidate = wrapper.data && typeof wrapper.data === 'object' && !Array.isArray(wrapper.data)
    ? wrapper.data
    : wrapper;
  if (!Array.isArray((candidate as LegacySnapshot).sections)) return null;
  return candidate as LegacySnapshot;
}

function numberAsTimestamp(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value) && value > 0) return value;
  if (typeof value === 'string' && value.trim()) {
    const numeric = Number(value);
    if (Number.isFinite(numeric) && numeric > 0) return numeric;
    const parsed = Date.parse(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return null;
}

function snapshotUpdatedAt(snapshot: LegacySnapshot): number | null {
  const direct = numberAsTimestamp(snapshot.updatedAt ?? snapshot.updated_at ?? snapshot.createdAt);
  if (direct) return direct;
  const sectionTimes = (snapshot.sections ?? [])
    .map((section) => numberAsTimestamp(section.updatedAt ?? section.updated_at ?? section.createdAt))
    .filter((value): value is number => value !== null);
  return sectionTimes.length ? Math.max(...sectionTimes) : null;
}

function wrapperUpdatedAt(value: unknown, snapshot: LegacySnapshot): number | null {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    const wrapper = value as Record<string, unknown>;
    const direct = numberAsTimestamp(wrapper.updatedAt ?? wrapper.updated_at ?? wrapper.createdAt ?? wrapper.timestamp ?? wrapper.date);
    if (direct) return direct;
  }
  return snapshotUpdatedAt(snapshot);
}

function makeCandidate(input: Omit<LegacySnapshotCandidate, 'sizeBytes' | 'summary'>): LegacySnapshotCandidate {
  const summary = summarizeLegacySnapshot(input.snapshot, input.source);
  return { ...input, sizeBytes: summary.bytes, summary };
}

function safeStorageGet(storage: Storage, key: string): string | null {
  try {
    return storage.getItem(key);
  } catch {
    return null;
  }
}

function localStorageKeys(storage: Storage): string[] {
  const keys: string[] = [];
  try {
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index);
      if (key) keys.push(key);
    }
  } catch {
    return keys;
  }
  return keys;
}

function readLocalStorageCandidates(storage: Storage): LegacySnapshotCandidate[] {
  const candidates: LegacySnapshotCandidate[] = [];
  const add = (
    raw: unknown,
    input: Omit<LegacySnapshotCandidate, 'snapshot' | 'sizeBytes' | 'summary' | 'updatedAt'> & { updatedAt?: number | null }
  ) => {
    const parsed = parseJson(raw);
    const snapshot = parseSnapshot(parsed);
    if (!snapshot) return;
    candidates.push(makeCandidate({
      ...input,
      snapshot,
      updatedAt: input.updatedAt ?? wrapperUpdatedAt(parsed, snapshot)
    }));
  };

  add(safeStorageGet(storage, LEGACY_STORAGE_KEY), {
    id: `localstorage:${LEGACY_STORAGE_KEY}`,
    kind: 'primary',
    label: '浏览器主快照',
    source: 'localstorage',
    sourceKey: LEGACY_STORAGE_KEY
  });

  add(safeStorageGet(storage, LEGACY_CRASH_POINT_KEY), {
    id: `localstorage:${LEGACY_CRASH_POINT_KEY}`,
    kind: 'crash-recovery',
    label: '异常退出恢复点',
    source: 'localstorage',
    sourceKey: LEGACY_CRASH_POINT_KEY
  });

  const backups = parseJson(safeStorageGet(storage, LEGACY_AUTO_BACKUPS_KEY));
  if (Array.isArray(backups)) {
    backups.forEach((backup, index) => {
      if (!backup || typeof backup !== 'object') return;
      const record = backup as Record<string, unknown>;
      add(record, {
        id: `localstorage:${LEGACY_AUTO_BACKUPS_KEY}:${String(record.id ?? index)}`,
        kind: 'auto-backup',
        label: `自动备份 ${String(record.date ?? index + 1)}`,
        source: 'localstorage',
        sourceKey: `${LEGACY_AUTO_BACKUPS_KEY}[${index}]`
      });
    });
  }

  const historyDrafts = parseJson(safeStorageGet(storage, LEGACY_HISTORY_DRAFTS_KEY));
  if (Array.isArray(historyDrafts)) {
    historyDrafts.forEach((draft, index) => {
      add(draft, {
        id: `localstorage:${LEGACY_HISTORY_DRAFTS_KEY}:${index}`,
        kind: 'history-draft',
        label: `编辑历史草稿 ${index + 1}`,
        source: 'localstorage',
        sourceKey: `${LEGACY_HISTORY_DRAFTS_KEY}[${index}]`
      });
    });
  }

  localStorageKeys(storage)
    .filter((key) => key.startsWith(LEGACY_MANUAL_BACKUP_PREFIX))
    .sort()
    .forEach((key) => {
      add(safeStorageGet(storage, key), {
        id: `localstorage:${key}`,
        kind: 'manual-backup',
        label: '浏览器手动备份',
        source: 'localstorage',
        sourceKey: key,
        updatedAt: numberAsTimestamp(key.slice(LEGACY_MANUAL_BACKUP_PREFIX.length))
      });
    });

  return candidates;
}

async function enumerateLegacyDatabases(factory: SafeIndexedDbFactory): Promise<{
  names: Set<string>;
  warnings: string[];
}> {
  if (typeof factory.databases !== 'function') {
    return {
      names: new Set(),
      warnings: ['当前浏览器不能安全枚举 IndexedDB；为避免创建不存在的旧数据库，本次未读取 IndexedDB 候选。']
    };
  }
  try {
    const databases = await factory.databases.call(factory);
    return {
      names: new Set(databases.map((database) => database.name).filter((name): name is string => Boolean(name))),
      warnings: []
    };
  } catch {
    return { names: new Set(), warnings: ['无法只读枚举 IndexedDB；本次未读取 IndexedDB 候选。'] };
  }
}

async function readExistingStore(
  factory: SafeIndexedDbFactory,
  databaseNames: Set<string>,
  databaseName: string,
  storeName: string
): Promise<{ records: unknown[]; warnings: string[] }> {
  if (!databaseNames.has(databaseName)) return { records: [], warnings: [] };
  return new Promise((resolve) => {
    let settled = false;
    const finish = (records: unknown[], warning?: string) => {
      if (settled) return;
      settled = true;
      resolve({ records, warnings: warning ? [warning] : [] });
    };
    const request = factory.open(databaseName);
    request.onerror = () => finish([], `${databaseName} 无法以只读方式打开。`);
    request.onblocked = () => finish([], `${databaseName} 正被其他页面占用，本次未读取。`);
    request.onupgradeneeded = () => {
      try {
        request.transaction?.abort();
        request.result.close();
      } catch {
        // The only safe response to a newly-created or version-changing open is to abandon it.
      }
      finish([], `${databaseName} 状态已变化；为避免创建或升级数据库，本次读取已取消。`);
    };
    request.onsuccess = () => {
      const db = request.result;
      if (settled) {
        db.close();
        return;
      }
      if (!db.objectStoreNames.contains(storeName)) {
        db.close();
        finish([], `${databaseName} 不包含 ${storeName} 存储。`);
        return;
      }
      const transaction = db.transaction(storeName, 'readonly');
      transaction.onerror = () => {
        db.close();
        finish([], `${databaseName}/${storeName} 只读事务失败。`);
      };
      transaction.onabort = () => {
        db.close();
        finish([], `${databaseName}/${storeName} 只读事务已取消。`);
      };
      const getRequest = transaction.objectStore(storeName).getAll();
      getRequest.onerror = () => {
        db.close();
        finish([], `${databaseName}/${storeName} 清单读取失败。`);
      };
      getRequest.onsuccess = () => {
        db.close();
        finish(Array.isArray(getRequest.result) ? getRequest.result : []);
      };
    };
  });
}

function indexedDbSnapshotCandidates(records: unknown[]): LegacySnapshotCandidate[] {
  return records.flatMap((value, index): LegacySnapshotCandidate[] => {
    const snapshot = parseSnapshot(value);
    if (!snapshot) return [];
    const record = value && typeof value === 'object' && !Array.isArray(value)
      ? value as Record<string, unknown>
      : {};
    const key = String(record.id ?? index);
    return [makeCandidate({
      id: `indexeddb:${LEGACY_STORE_NAME}:${key}`,
      kind: key === LEGACY_CURRENT_ID ? 'primary' : 'indexeddb-record',
      label: key === LEGACY_CURRENT_ID ? 'IndexedDB 当前主快照' : `IndexedDB 快照 ${key}`,
      source: 'indexeddb',
      sourceKey: `${LEGACY_DB_NAME}/${LEGACY_STORE_NAME}/${key}`,
      updatedAt: wrapperUpdatedAt(record, snapshot),
      snapshot
    })];
  });
}

function cloneSnapshot(snapshot: LegacySnapshot): LegacySnapshot {
  return JSON.parse(JSON.stringify(snapshot)) as LegacySnapshot;
}

type DraftRecoveryResult = {
  candidate: LegacySnapshotCandidate | null;
  incomplete: number;
  unmatched: number;
  stale: number;
};

function buildDraftRecoveryCandidate(
  candidates: LegacySnapshotCandidate[],
  records: unknown[],
  preferredSource?: 'indexeddb' | 'localstorage'
): DraftRecoveryResult {
  const empty = { candidate: null, incomplete: 0, unmatched: 0, stale: 0 };
  if (!records.length) return empty;
  const primaryCandidates = candidates.filter((candidate) => candidate.kind === 'primary');
  const preferredCandidates = preferredSource
    ? primaryCandidates.filter((candidate) => candidate.source === preferredSource)
    : [];
  const base = [...(preferredCandidates.length ? preferredCandidates : primaryCandidates)]
    .sort((left, right) => (right.updatedAt ?? 0) - (left.updatedAt ?? 0))[0];
  if (!base) return { ...empty, unmatched: records.length };

  const metaBySubsection = new Map<string, Record<string, unknown>>();
  const chunksBySubsection = new Map<string, Array<Record<string, unknown>>>();
  for (const value of records) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) continue;
    const record = value as Record<string, unknown>;
    const subsectionId = typeof record.subsectionId === 'string' ? record.subsectionId : '';
    if (!subsectionId) continue;
    if (record.kind === 'meta') metaBySubsection.set(subsectionId, record);
    if (record.kind === 'chunk') {
      const chunks = chunksBySubsection.get(subsectionId) ?? [];
      chunks.push(record);
      chunksBySubsection.set(subsectionId, chunks);
    }
  }

  const snapshot = cloneSnapshot(base.snapshot);
  let hydrated = 0;
  let incomplete = 0;
  let stale = 0;
  const matchedMeta = new Set<string>();
  let newest = base.updatedAt ?? 0;
  for (const section of snapshot.sections ?? []) {
    const subsections = Array.isArray(section.subsections) ? section.subsections : [];
    for (const subsection of subsections) {
      if (subsection.type !== 'draft' || typeof subsection.id !== 'string') continue;
      const meta = metaBySubsection.get(subsection.id);
      const state = meta?.state;
      if (!meta || !state || typeof state !== 'object' || Array.isArray(state)) continue;
      matchedMeta.add(subsection.id);
      const chunks = (chunksBySubsection.get(subsection.id) ?? [])
        .sort((left, right) => Number(left.chunkIndex ?? 0) - Number(right.chunkIndex ?? 0));
      const expectedChunkCount = Math.max(0, Math.floor(Number(meta.chunkCount ?? 0)));
      const chunkIndexes = chunks.map((chunk) => Number(chunk.chunkIndex));
      if (
        chunks.length !== expectedChunkCount
        || chunkIndexes.some((index, position) => index !== position)
      ) {
        incomplete += 1;
        continue;
      }
      const existing = subsection.draftState && typeof subsection.draftState === 'object'
        ? subsection.draftState as Record<string, unknown>
        : {};
      const existingStorage = existing.storage && typeof existing.storage === 'object'
        ? existing.storage as Record<string, unknown>
        : {};
      const storedUpdatedAt = numberAsTimestamp(meta.updatedAt) ?? 0;
      const existingUpdatedAt = numberAsTimestamp(existingStorage.updatedAt) ?? 0;
      const hasExplicitStrokes = Object.prototype.hasOwnProperty.call(existing, 'strokes');
      if (
        existingUpdatedAt > storedUpdatedAt
        || (hasExplicitStrokes && existingUpdatedAt === storedUpdatedAt)
      ) {
        stale += 1;
        continue;
      }
      const storedState = state as Record<string, unknown>;
      const storedStorage = storedState.storage && typeof storedState.storage === 'object'
        ? storedState.storage as Record<string, unknown>
        : {};
      subsection.draftState = {
        ...storedState,
        strokes: chunks.flatMap((chunk) => Array.isArray(chunk.strokes) ? chunk.strokes : []),
        storage: { ...storedStorage, updatedAt: storedUpdatedAt }
      };
      newest = Math.max(newest, storedUpdatedAt);
      hydrated += 1;
    }
  }
  const unmatched = Math.max(0, metaBySubsection.size - matchedMeta.size);
  if (!hydrated) return { candidate: null, incomplete, unmatched, stale };
  return { candidate: makeCandidate({
    id: `draft-recovery:${base.id}`,
    kind: 'draft-recovery',
    label: '主快照 + 最新草稿分片',
    source: base.source,
    sourceKey: `${base.sourceKey} + ${LEGACY_DRAFT_DB_NAME}/${LEGACY_DRAFT_STORE_NAME}`,
    updatedAt: newest || base.updatedAt,
    snapshot
  }), incomplete, unmatched, stale };
}

async function cloudDriveCandidates(records: unknown[]): Promise<LegacySnapshotScan> {
  const record = records.find((value) =>
    value && typeof value === 'object' && !Array.isArray(value)
    && (value as Record<string, unknown>).id === LEGACY_CLOUD_HANDLE_ID
  ) as Record<string, unknown> | undefined;
  const handle = record?.handle as ReadableDirectoryHandle | undefined;
  if (!handle || typeof handle.getFileHandle !== 'function') return { candidates: [], warnings: [] };
  if (typeof handle.queryPermission !== 'function') {
    return { candidates: [], warnings: ['云盘目录句柄无法只读确认权限，本次未读取云盘快照。'] };
  }
  try {
    if (await handle.queryPermission({ mode: 'read' }) !== 'granted') {
      return { candidates: [], warnings: ['云盘目录尚未授予读取权限；本次扫描不会主动申请或写入。'] };
    }
    const fileHandle = await handle.getFileHandle(LEGACY_CLOUD_FILE_NAME);
    const file = await fileHandle.getFile();
    const raw = await file.text();
    const parsed = parseJson(raw);
    const snapshot = parseSnapshot(parsed);
    if (!snapshot) {
      return { candidates: [], warnings: [`云盘中的 ${LEGACY_CLOUD_FILE_NAME} 不是有效 v15 快照。`] };
    }
    return {
      candidates: [makeCandidate({
        id: `cloud-drive:${LEGACY_CLOUD_FILE_NAME}`,
        kind: 'cloud-drive',
        label: '当前云盘同步快照',
        source: 'cloud-drive',
        sourceKey: `${handle.name ?? '云盘目录'}/${LEGACY_CLOUD_FILE_NAME}`,
        updatedAt: wrapperUpdatedAt(parsed, snapshot),
        snapshot
      })],
      warnings: []
    };
  } catch (error) {
    const name = error && typeof error === 'object' && 'name' in error ? String(error.name) : '';
    const detail = name === 'NotFoundError' ? '云盘目录中没有同步快照。' : '云盘同步快照只读扫描失败。';
    return { candidates: [], warnings: [detail] };
  }
}

export async function scanLegacySnapshots(options: LegacyScannerOptions = {}): Promise<LegacySnapshotScan> {
  const storage = options.storage !== undefined
    ? options.storage
    : (typeof window !== 'undefined' ? window.localStorage : null);
  const factory = options.indexedDBFactory !== undefined
    ? options.indexedDBFactory
    : (typeof window !== 'undefined' && 'indexedDB' in window ? window.indexedDB as SafeIndexedDbFactory : null);
  const localCandidates = storage ? readLocalStorageCandidates(storage) : [];
  if (!factory) return { candidates: localCandidates, warnings: [] };

  const enumeration = await enumerateLegacyDatabases(factory);
  if (enumeration.warnings.length) {
    return { candidates: localCandidates, warnings: enumeration.warnings };
  }
  const [mainStore, draftStore, cloudStore] = await Promise.all([
    readExistingStore(factory, enumeration.names, LEGACY_DB_NAME, LEGACY_STORE_NAME),
    readExistingStore(factory, enumeration.names, LEGACY_DRAFT_DB_NAME, LEGACY_DRAFT_STORE_NAME),
    readExistingStore(factory, enumeration.names, LEGACY_CLOUD_DB_NAME, LEGACY_CLOUD_STORE_NAME)
  ]);
  const indexedCandidates = indexedDbSnapshotCandidates(mainStore.records);
  const baseCandidates = [...indexedCandidates, ...localCandidates];
  const storageMode = storage ? safeStorageGet(storage, LEGACY_STORAGE_MODE_KEY) : null;
  const preferredDraftBase = storageMode === 'localStorage'
    ? 'localstorage'
    : storageMode === 'indexedDB' ? 'indexeddb' : undefined;
  const draftRecovery = buildDraftRecoveryCandidate(
    baseCandidates,
    draftStore.records,
    preferredDraftBase
  );
  const cloud = await cloudDriveCandidates(cloudStore.records);
  const warnings = [
    ...enumeration.warnings,
    ...mainStore.warnings,
    ...draftStore.warnings,
    ...cloudStore.warnings,
    ...cloud.warnings
  ];
  if (draftRecovery.incomplete) {
    warnings.push(`有 ${draftRecovery.incomplete} 个草稿的分片索引不完整或重复，未合并。`);
  }
  if (draftRecovery.unmatched) {
    warnings.push(`有 ${draftRecovery.unmatched} 组草稿分片在主快照中找不到对应小节，未合并。`);
  }
  if (draftRecovery.stale) {
    warnings.push(`有 ${draftRecovery.stale} 个草稿分片不比主快照新，未覆盖主快照。`);
  }
  if (draftStore.records.length && !draftRecovery.candidate && !warnings.some((warning) => warning.includes('草稿'))) {
    warnings.push('发现草稿分片，但没有可安全合并的主快照或完整草稿元数据。');
  }
  return {
    candidates: [...cloud.candidates, ...(draftRecovery.candidate ? [draftRecovery.candidate] : []), ...baseCandidates],
    warnings: Array.from(new Set(warnings))
  };
}

export async function readLegacySnapshot(): Promise<{
  source: LegacySnapshotSummary['source'];
  snapshot: LegacySnapshot | null;
}> {
  const { candidates } = await scanLegacySnapshots();
  const selected = candidates.find((candidate) =>
    candidate.source === 'indexeddb' && candidate.sourceKey.endsWith(`/${LEGACY_CURRENT_ID}`)
  ) ?? candidates.find((candidate) => candidate.kind === 'primary') ?? candidates[0];
  if (selected) return { source: selected.source, snapshot: selected.snapshot };
  return { source: 'none', snapshot: null };
}

export function summarizeLegacySnapshot(
  snapshot: LegacySnapshot | null,
  source: LegacySnapshotSummary['source']
): LegacySnapshotSummary {
  if (!snapshot) {
    return {
      source: 'none',
      version: 'unknown',
      sectionCount: 0,
      subsectionCount: 0,
      directionCount: 0,
      embeddedImageCount: 0,
      bytes: 0
    };
  }

  const sections = Array.isArray(snapshot.sections) ? snapshot.sections : [];
  const serialized = JSON.stringify(snapshot);
  const subsectionCount = sections.reduce((total, section) => {
    const subsections = Array.isArray(section.subsections) ? section.subsections : [];
    return total + subsections.length;
  }, 0);
  const directionCount = sections.filter((section) => {
    const kind = String(section.kind ?? section.type ?? '');
    return kind === 'direction' || kind === 'research-direction';
  }).length;

  return {
    source,
    version: String(snapshot.dataVersion ?? snapshot.version ?? '15.0-direction-binding'),
    sectionCount: sections.length,
    subsectionCount,
    directionCount,
    embeddedImageCount: (serialized.match(/data:image\//g) ?? []).length,
    bytes: new TextEncoder().encode(serialized).byteLength
  };
}

export function downloadLegacySnapshot(snapshot: LegacySnapshot) {
  const payload = JSON.stringify(
    {
      format: 'researchapp-browser-v15-backup',
      exportedAt: new Date().toISOString(),
      data: snapshot
    },
    null,
    2
  );
  const blob = new Blob([payload], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `researchapp-v15-${new Date().toISOString().slice(0, 10)}.json`;
  anchor.click();
  URL.revokeObjectURL(url);
}

async function migrationRequest<T>(path: string, snapshot: LegacySnapshot): Promise<T> {
  const response = await researchAppFetch(path, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ schema_version: '15.0-direction-binding', snapshot })
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const problem = payload as { detail?: string | { message?: string }; message?: string };
    const detail = typeof problem.detail === 'string' ? problem.detail : problem.detail?.message;
    throw new Error(detail || problem.message || `迁移服务返回 ${response.status}`);
  }
  return payload as T;
}

export function previewLegacyMigration(snapshot: LegacySnapshot) {
  return migrationRequest<Record<string, unknown>>('/api/v1/migrations/browser-v15/preview', snapshot);
}

export function importLegacyMigration(snapshot: LegacySnapshot) {
  return migrationRequest<Record<string, unknown>>('/api/v1/migrations/browser-v15/import', snapshot);
}

export function parseLegacyWritingExport(value: unknown): LegacyWritingExport {
  const parsed = parseJson(value);
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('原版写作 JSON 根节点必须是对象');
  }
  const candidate = parsed as Record<string, unknown>;
  const required = ['entries', 'projects', 'tasks', 'attachments'] as const;
  if (!required.every((key) => Array.isArray(candidate[key])) || typeof candidate.exportedAt !== 'string') {
    throw new Error('文件不是原版 Research Diary JSON 导出（缺少 entries/projects/tasks/attachments/exportedAt）');
  }
  return candidate as LegacyWritingExport;
}

async function writingMigrationRequest<T>(path: string, exportData: LegacyWritingExport): Promise<T> {
  const response = await researchAppFetch(path, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ export: exportData })
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const problem = payload as { detail?: string | { message?: string }; message?: string };
    const detail = typeof problem.detail === 'string' ? problem.detail : problem.detail?.message;
    throw new Error(detail || problem.message || `原版写作迁移服务返回 ${response.status}`);
  }
  return payload as T;
}

export function previewLegacyWritingMigration(exportData: LegacyWritingExport) {
  return writingMigrationRequest<Record<string, unknown>>(
    '/api/v1/migrations/research-diary-v1/preview', exportData
  );
}

export function importLegacyWritingMigration(exportData: LegacyWritingExport) {
  return writingMigrationRequest<Record<string, unknown>>(
    '/api/v1/migrations/research-diary-v1/import', exportData
  );
}
