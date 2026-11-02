import { describe, expect, it, vi } from 'vitest';
import { parseLegacyWritingExport, scanLegacySnapshots, summarizeLegacySnapshot } from './legacyMigration';

function createReadonlyStorage(entries: Record<string, string>) {
  const keys = Object.keys(entries);
  const storage = {
    get length() { return keys.length; },
    getItem: vi.fn((key: string) => entries[key] ?? null),
    key: vi.fn((index: number) => keys[index] ?? null),
    setItem: vi.fn(() => { throw new Error('scanner must not write'); }),
    removeItem: vi.fn(() => { throw new Error('scanner must not remove'); }),
    clear: vi.fn(() => { throw new Error('scanner must not clear'); })
  } as unknown as Storage;
  return storage;
}

function snapshot(title: string, updatedAt: number) {
  return {
    dataVersion: '15.0-direction-binding',
    sections: [{ id: title, kind: 'direction', title, updatedAt, subsections: [{ id: `${title}-sub` }] }]
  };
}

function createMultiStoreFactory(stores: Record<string, { store: string; records: unknown[] }>) {
  const open = vi.fn((databaseName: string) => {
    const request: Record<string, unknown> = {};
    queueMicrotask(() => {
      const definition = stores[databaseName];
      request.result = {
        objectStoreNames: { contains: (name: string) => name === definition.store },
        transaction: () => ({
          objectStore: () => ({
            getAll: () => {
              const getAllRequest: Record<string, unknown> = {};
              queueMicrotask(() => {
                getAllRequest.result = definition.records;
                (getAllRequest.onsuccess as (() => void) | undefined)?.();
              });
              return getAllRequest;
            }
          })
        }),
        close: vi.fn()
      };
      (request.onsuccess as (() => void) | undefined)?.();
    });
    return request;
  });
  return {
    factory: {
      databases: vi.fn(async () => Object.keys(stores).map((name) => ({ name, version: 1 }))),
      open
    } as unknown as IDBFactory & { databases: () => Promise<Array<{ name?: string; version?: number }>> },
    open
  };
}

describe('v15 migration summary', () => {
  it('counts sections, subsections, directions and embedded images without mutating input', () => {
    const snapshot = {
      dataVersion: '15.0-direction-binding',
      sections: [
        { id: 'd1', kind: 'direction', title: '方向 A', subsections: [{ id: 's1', content: '<img src="data:image/png;base64,abc">' }] },
        { id: 'e1', kind: 'experiment-diary', subsections: [{ id: 's2' }, { id: 's3' }] }
      ]
    };

    const before = JSON.stringify(snapshot);
    const summary = summarizeLegacySnapshot(snapshot, 'indexeddb');

    expect(summary.version).toBe('15.0-direction-binding');
    expect(summary.sectionCount).toBe(2);
    expect(summary.subsectionCount).toBe(3);
    expect(summary.directionCount).toBe(1);
    expect(summary.embeddedImageCount).toBe(1);
    expect(summary.bytes).toBeGreaterThan(0);
    expect(JSON.stringify(snapshot)).toBe(before);
  });
});

describe('original writing export parser', () => {
  it('accepts only the exact old JSON export collections', () => {
    const value = parseLegacyWritingExport(JSON.stringify({
      exportedAt: '2026-07-22T00:00:00Z',
      entries: [{ id: 'entry-1', content: '# 正文' }],
      projects: [], tasks: [], attachments: []
    }));
    expect(value.entries).toHaveLength(1);
    expect(() => parseLegacyWritingExport('{"entries":[]}')).toThrow(/不是原版 Research Diary JSON/);
  });
});

describe('read-only v15 candidate scanning', () => {
  it('returns main, crash, history draft, auto and manual localStorage candidates without writing legacy storage', async () => {
    const main = snapshot('main', 1000);
    const crash = snapshot('crash', 2000);
    const auto = snapshot('auto', 3000);
    const history = snapshot('history', 4000);
    const manual = snapshot('manual', 5000);
    const entries = {
      academicResearchData: JSON.stringify(main),
      academicResearchCrashPoint: JSON.stringify({ sessionId: 'session-1', updatedAt: 2000, data: crash }),
      academicResearchAutoBackups: JSON.stringify([{ id: 'daily-1', date: '2026-07-20', createdAt: 3000, data: auto }]),
      historyData: JSON.stringify([{ timestamp: 4000, data: history }]),
      'academicResearchBackup-5000': JSON.stringify(manual),
      academicResearchTheme: 'dark'
    };
    const storage = createReadonlyStorage(entries);
    const before = JSON.stringify(entries);

    const result = await scanLegacySnapshots({ storage, indexedDBFactory: null });

    expect(result.warnings).toEqual([]);
    expect(result.candidates.map((candidate) => candidate.kind)).toEqual([
      'primary',
      'crash-recovery',
      'auto-backup',
      'history-draft',
      'manual-backup'
    ]);
    expect(result.candidates.map((candidate) => candidate.sourceKey)).toEqual([
      'academicResearchData',
      'academicResearchCrashPoint',
      'academicResearchAutoBackups[0]',
      'historyData[0]',
      'academicResearchBackup-5000'
    ]);
    expect(result.candidates.map((candidate) => candidate.updatedAt)).toEqual([1000, 2000, 3000, 4000, 5000]);
    expect(result.candidates.every((candidate) => candidate.sizeBytes > 0)).toBe(true);
    expect(result.candidates.every((candidate) => candidate.summary.sectionCount === 1)).toBe(true);
    expect((storage.setItem as ReturnType<typeof vi.fn>)).not.toHaveBeenCalled();
    expect((storage.removeItem as ReturnType<typeof vi.fn>)).not.toHaveBeenCalled();
    expect((storage.clear as ReturnType<typeof vi.fn>)).not.toHaveBeenCalled();
    expect(JSON.stringify(entries)).toBe(before);
  });

  it('does not open or create the legacy database when enumeration says it does not exist', async () => {
    const open = vi.fn();
    const factory = {
      databases: vi.fn(async () => []),
      open
    } as unknown as IDBFactory & { databases: () => Promise<Array<{ name?: string; version?: number }>> };

    const result = await scanLegacySnapshots({ storage: null, indexedDBFactory: factory });

    expect(result.candidates).toEqual([]);
    expect(open).not.toHaveBeenCalled();
  });

  it('skips IndexedDB instead of opening blindly when safe database enumeration is unavailable', async () => {
    const open = vi.fn();
    const factory = { open } as unknown as IDBFactory;

    const result = await scanLegacySnapshots({ storage: null, indexedDBFactory: factory });

    expect(open).not.toHaveBeenCalled();
    expect(result.warnings.join(' ')).toContain('避免创建不存在的旧数据库');
  });

  it('reads every record from the existing snapshots store in one readonly transaction', async () => {
    const records = [
      { id: 'current', updatedAt: 6000, data: snapshot('indexed-current', 5000) },
      { id: 'checkpoint-1', updatedAt: 4000, data: snapshot('indexed-older', 3000) }
    ];
    const close = vi.fn();
    const transaction = vi.fn(() => ({
      objectStore: () => ({
        getAll: () => {
          const getAllRequest: Record<string, unknown> = {};
          queueMicrotask(() => {
            getAllRequest.result = records;
            (getAllRequest.onsuccess as (() => void) | undefined)?.();
          });
          return getAllRequest;
        }
      })
    }));
    const database = {
      objectStoreNames: { contains: (name: string) => name === 'snapshots' },
      transaction,
      close
    };
    const open = vi.fn(() => {
      const openRequest: Record<string, unknown> = {};
      queueMicrotask(() => {
        openRequest.result = database;
        (openRequest.onsuccess as (() => void) | undefined)?.();
      });
      return openRequest;
    });
    const factory = {
      databases: vi.fn(async () => [{ name: 'academicResearchAppDataDB', version: 1 }]),
      open
    } as unknown as IDBFactory & { databases: () => Promise<Array<{ name?: string; version?: number }>> };

    const result = await scanLegacySnapshots({ storage: null, indexedDBFactory: factory });

    expect(open).toHaveBeenCalledWith('academicResearchAppDataDB');
    expect(transaction).toHaveBeenCalledWith('snapshots', 'readonly');
    expect(close).toHaveBeenCalledTimes(1);
    expect(result.candidates).toHaveLength(2);
    expect(result.candidates.map((candidate) => candidate.sourceKey)).toEqual([
      'academicResearchAppDataDB/snapshots/current',
      'academicResearchAppDataDB/snapshots/checkpoint-1'
    ]);
    expect(result.candidates.map((candidate) => candidate.updatedAt)).toEqual([6000, 4000]);
  });

  it('offers a separate recovery candidate with complete draft canvas shards', async () => {
    const primary = {
      id: 'current',
      updatedAt: 6000,
      data: {
        dataVersion: '15.0-direction-binding',
        sections: [{
          id: 'direction-a',
          kind: 'direction',
          title: '方向 A',
          subsections: [{
            id: 'draft-a',
            type: 'draft',
            title: '草稿',
            draftState: { strokes: [], storage: { updatedAt: 0 } }
          }]
        }]
      }
    };
    const draftRecords = [
      {
        id: 'meta:draft-a',
        kind: 'meta',
        subsectionId: 'draft-a',
        sectionId: 'direction-a',
        updatedAt: 7000,
        chunkCount: 1,
        state: { notes: '恢复说明', storage: { updatedAt: 7000 } }
      },
      {
        id: 'chunk:draft-a:0',
        kind: 'chunk',
        subsectionId: 'draft-a',
        sectionId: 'direction-a',
        chunkIndex: 0,
        updatedAt: 7000,
        strokes: [{ id: 'stroke-1', points: [{ x: 1, y: 2 }] }]
      }
    ];
    const stores: Record<string, { store: string; records: unknown[] }> = {
      academicResearchAppDataDB: { store: 'snapshots', records: [primary] },
      academicResearchDraftCanvasDB: { store: 'draftChunks', records: draftRecords }
    };
    const open = vi.fn((databaseName: string) => {
      const request: Record<string, unknown> = {};
      queueMicrotask(() => {
        const definition = stores[databaseName];
        request.result = {
          objectStoreNames: { contains: (name: string) => name === definition.store },
          transaction: (_store: string, mode: string) => ({
            objectStore: () => ({
              getAll: () => {
                const getAllRequest: Record<string, unknown> = {};
                queueMicrotask(() => {
                  getAllRequest.result = definition.records;
                  (getAllRequest.onsuccess as (() => void) | undefined)?.();
                });
                return getAllRequest;
              }
            }),
            mode
          }),
          close: vi.fn()
        };
        (request.onsuccess as (() => void) | undefined)?.();
      });
      return request;
    });
    const factory = {
      databases: vi.fn(async () => Object.keys(stores).map((name) => ({ name, version: 1 }))),
      open
    } as unknown as IDBFactory & { databases: () => Promise<Array<{ name?: string; version?: number }>> };

    const result = await scanLegacySnapshots({ storage: null, indexedDBFactory: factory });

    const recovery = result.candidates.find((candidate) => candidate.kind === 'draft-recovery');
    expect(recovery).toBeTruthy();
    expect(recovery?.updatedAt).toBe(7000);
    const subsection = recovery?.snapshot.sections?.[0]?.subsections as Array<Record<string, unknown>>;
    const draftState = subsection[0].draftState as Record<string, unknown>;
    expect(draftState.notes).toBe('恢复说明');
    expect(draftState.strokes).toEqual([{ id: 'stroke-1', points: [{ x: 1, y: 2 }] }]);
    expect(result.candidates.find((candidate) => candidate.id === 'indexeddb:snapshots:current')?.snapshot)
      .toEqual(primary.data);
    expect(open).toHaveBeenCalledTimes(2);
  });

  it('does not revive stale draft shards after a newer localStorage canvas clear', async () => {
    const local = {
      dataVersion: '15.0-direction-binding',
      updatedAt: 8000,
      sections: [{
        id: 'direction-local',
        kind: 'direction',
        title: '本机新快照',
        updatedAt: 8000,
        subsections: [{
          id: 'draft-a',
          type: 'draft',
          title: '已清空草稿',
          draftState: { strokes: [], storage: { updatedAt: 8000 } }
        }]
      }]
    };
    const staleIndexed = {
      id: 'current',
      updatedAt: 6000,
      data: {
        ...local,
        updatedAt: 6000,
        sections: [{ ...local.sections[0], title: '残留 IndexedDB', updatedAt: 6000 }]
      }
    };
    const draftRecords = [
      {
        id: 'meta:draft-a', kind: 'meta', subsectionId: 'draft-a', sectionId: 'direction-local',
        updatedAt: 7000, chunkCount: 1, state: { storage: { updatedAt: 7000 } }
      },
      {
        id: 'chunk:draft-a:0', kind: 'chunk', subsectionId: 'draft-a', sectionId: 'direction-local',
        chunkIndex: 0, updatedAt: 7000, strokes: [{ id: 'stale-stroke' }]
      }
    ];
    const storage = createReadonlyStorage({
      academicResearchData: JSON.stringify(local),
      academicResearchDataStorageMode: 'localStorage'
    });
    const { factory } = createMultiStoreFactory({
      academicResearchAppDataDB: { store: 'snapshots', records: [staleIndexed] },
      academicResearchDraftCanvasDB: { store: 'draftChunks', records: draftRecords }
    });

    const result = await scanLegacySnapshots({ storage, indexedDBFactory: factory });

    expect(result.candidates.some((candidate) => candidate.kind === 'draft-recovery')).toBe(false);
    expect(result.warnings.join(' ')).toContain('不比主快照新');
    const localCandidate = result.candidates.find((candidate) => candidate.sourceKey === 'academicResearchData');
    const subsections = localCandidate?.snapshot.sections?.[0]?.subsections as Array<Record<string, unknown>>;
    expect((subsections[0].draftState as Record<string, unknown>).strokes).toEqual([]);
  });

  it('rejects duplicate or non-contiguous draft chunk indexes', async () => {
    const primary = {
      id: 'current',
      updatedAt: 6000,
      data: {
        dataVersion: '15.0-direction-binding',
        sections: [{
          id: 'direction-a', kind: 'direction', title: '方向 A',
          subsections: [{ id: 'draft-a', type: 'draft', title: '草稿', draftState: { storage: { updatedAt: 0 } } }]
        }]
      }
    };
    const { factory } = createMultiStoreFactory({
      academicResearchAppDataDB: { store: 'snapshots', records: [primary] },
      academicResearchDraftCanvasDB: {
        store: 'draftChunks',
        records: [
          { id: 'meta:draft-a', kind: 'meta', subsectionId: 'draft-a', updatedAt: 7000, chunkCount: 2, state: {} },
          { id: 'chunk:draft-a:0', kind: 'chunk', subsectionId: 'draft-a', chunkIndex: 0, strokes: [] },
          { id: 'chunk:draft-a:duplicate', kind: 'chunk', subsectionId: 'draft-a', chunkIndex: 0, strokes: [] }
        ]
      }
    });

    const result = await scanLegacySnapshots({ storage: null, indexedDBFactory: factory });

    expect(result.candidates.some((candidate) => candidate.kind === 'draft-recovery')).toBe(false);
    expect(result.warnings.join(' ')).toContain('分片索引不完整或重复');
  });

  it('reads an already-authorized cloud-drive snapshot without requesting permission or writing', async () => {
    const getFileHandle = vi.fn(async () => ({
      getFile: async () => ({
        text: async () => JSON.stringify({
          schema: 'research-diary-cloud-drive-v1',
          updatedAt: 9000,
          data: snapshot('cloud', 8000)
        })
      })
    }));
    const handle = {
      name: 'ResearchApp Sync',
      queryPermission: vi.fn(async () => 'granted'),
      getFileHandle
    };
    const open = vi.fn(() => {
      const request: Record<string, unknown> = {};
      queueMicrotask(() => {
        request.result = {
          objectStoreNames: { contains: (name: string) => name === 'directoryHandles' },
          transaction: () => ({
            objectStore: () => ({
              getAll: () => {
                const getAllRequest: Record<string, unknown> = {};
                queueMicrotask(() => {
                  getAllRequest.result = [{ id: 'sync-directory', handle, updatedAt: 8500 }];
                  (getAllRequest.onsuccess as (() => void) | undefined)?.();
                });
                return getAllRequest;
              }
            })
          }),
          close: vi.fn()
        };
        (request.onsuccess as (() => void) | undefined)?.();
      });
      return request;
    });
    const factory = {
      databases: vi.fn(async () => [{ name: 'academicResearchCloudDriveDB', version: 1 }]),
      open
    } as unknown as IDBFactory & { databases: () => Promise<Array<{ name?: string; version?: number }>> };

    const result = await scanLegacySnapshots({ storage: null, indexedDBFactory: factory });

    expect(result.candidates).toHaveLength(1);
    expect(result.candidates[0]).toMatchObject({
      kind: 'cloud-drive',
      source: 'cloud-drive',
      updatedAt: 9000,
      sourceKey: 'ResearchApp Sync/keyandiary-sync.json'
    });
    expect(handle.queryPermission).toHaveBeenCalledWith({ mode: 'read' });
    expect(getFileHandle).toHaveBeenCalledWith('keyandiary-sync.json');
  });

  it('does not request cloud-drive permission during read-only scanning', async () => {
    const getFileHandle = vi.fn();
    const handle = {
      queryPermission: vi.fn(async () => 'prompt'),
      requestPermission: vi.fn(),
      getFileHandle
    };
    const open = vi.fn(() => {
      const request: Record<string, unknown> = {};
      queueMicrotask(() => {
        request.result = {
          objectStoreNames: { contains: () => true },
          transaction: () => ({ objectStore: () => ({ getAll: () => {
            const getAllRequest: Record<string, unknown> = {};
            queueMicrotask(() => {
              getAllRequest.result = [{ id: 'sync-directory', handle }];
              (getAllRequest.onsuccess as (() => void) | undefined)?.();
            });
            return getAllRequest;
          } }) }),
          close: vi.fn()
        };
        (request.onsuccess as (() => void) | undefined)?.();
      });
      return request;
    });
    const factory = {
      databases: vi.fn(async () => [{ name: 'academicResearchCloudDriveDB' }]),
      open
    } as unknown as IDBFactory & { databases: () => Promise<Array<{ name?: string; version?: number }>> };

    const result = await scanLegacySnapshots({ storage: null, indexedDBFactory: factory });

    expect(result.candidates).toEqual([]);
    expect(result.warnings.join(' ')).toContain('不会主动申请或写入');
    expect(handle.requestPermission).not.toHaveBeenCalled();
    expect(getFileHandle).not.toHaveBeenCalled();
  });
});
