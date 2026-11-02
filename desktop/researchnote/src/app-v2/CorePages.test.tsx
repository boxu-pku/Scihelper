import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { researchAppFetch } from '../lib/researchAppFetch';
import { DirectionsPage, RecordsPage, SearchPage, SettingsPage, SyncBackupPage } from './CorePages';

vi.mock('../lib/researchAppFetch', () => ({
  researchAppFetch: vi.fn(),
  resetResearchAppSessionForTests: vi.fn()
}));

vi.mock('./MigrationCenter', () => ({
  MigrationCenter: () => <div data-testid="migration-center" />
}));

const mockedFetch = vi.mocked(researchAppFetch);

const activeEntry = {
  id: 'entry-1',
  workspace_id: null,
  kind: 'experiment',
  title: '激光实验',
  content: { format: 'html', html: '<p>第一段<strong>强调</strong></p><script>unsafe()</script>' },
  revision: 3,
  updated_at: '2026-07-21T08:00:00.000Z'
};

const trashedEntry = {
  ...activeEntry,
  revision: 4,
  deleted_at: '2026-07-21T09:00:00.000Z'
};

function jsonResponse(value: unknown, init: ResponseInit = {}): Response {
  const headers = new Headers(init.headers);
  headers.set('content-type', 'application/json');
  return new Response(JSON.stringify(value), { ...init, headers });
}

function trashSummary(
  totalEntityRows = 0,
  etag = '"trash-empty"'
) {
  return {
    etag,
    canPurge: true,
    confirmationPhrase: '永久清空回收站',
    directCounts: totalEntityRows ? { documents: totalEntityRows } : {},
    dependencyCounts: {},
    entityCounts: totalEntityRows ? { documents: totalEntityRows } : {},
    totalEntityRows,
    ftsRows: 0,
    detachedReferences: {},
    jobs: { related: 0, statusCounts: {}, active: [] },
    files: {
      casBlobs: 0,
      casBytes: 0,
      vectorDirectories: 0,
      vectorFiles: 0,
      vectorBytes: 0,
      unsafePaths: 0
    },
    pendingGc: {
      items: 0,
      casBlobs: 0,
      vectorIndexes: 0,
      bytes: 0,
      maxAttempts: 0
    }
  };
}

function installApiRouter() {
  mockedFetch.mockImplementation(async (input, init = {}) => {
    const url = input instanceof Request ? input.url : String(input);
    const method = (init.method ?? 'GET').toUpperCase();

    if (url === '/api/v1/workspaces' && method === 'GET') return jsonResponse([]);
    if (url === '/api/v1/entries' && method === 'GET') return jsonResponse([activeEntry]);
    if (url === '/api/v1/entries/trash' && method === 'GET') return jsonResponse([trashedEntry]);
    if (url === '/api/v1/entries' && method === 'POST') {
      return jsonResponse({ ...activeEntry, id: 'entry-created', revision: 1 }, { status: 201 });
    }
    if (url === '/api/v1/entries/entry-1' && method === 'PATCH') {
      return jsonResponse({ ...activeEntry, title: '更新后的实验', revision: 4 });
    }
    if (url === '/api/v1/entries/entry-1' && method === 'DELETE') {
      return jsonResponse(trashedEntry);
    }
    if (url === '/api/v1/entries/entry-1/restore' && method === 'POST') {
      return jsonResponse({ ...activeEntry, revision: 5 });
    }
    if (url === '/api/v1/assets' && method === 'GET') {
      return jsonResponse([
        {
          kind: 'entry',
          id: 'entry-1',
          title: '激光实验',
          version: '3',
          fingerprint: 'sha256-entry-1'
        }
      ]);
    }
    if (url === '/api/v1/documents' && method === 'POST') {
      const body = JSON.parse(String(init.body)) as { title: string; content: string; assets?: unknown[] };
      return jsonResponse({
        id: 'doc-from-entry',
        title: body.title,
        content: body.content,
        assets: body.assets ?? [],
        revision: 1,
        current_revision_id: 'revision-doc-1',
        content_hash: 'sha256-document-1',
        created_at: '2026-07-21T10:00:00.000Z',
        updated_at: '2026-07-21T10:00:00.000Z'
      }, { status: 201, headers: { ETag: '"1-sha256-document-1"' } });
    }

    return jsonResponse({ message: `${method} ${url} was not mocked` }, { status: 500 });
  });
}

function renderRecordsPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } }
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/records']}>
        <Routes>
          <Route path="/records" element={<RecordsPage />} />
          <Route path="/writing/:documentId" element={<p>已进入独立写作文档</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

function renderSettingsPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } }
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter><SettingsPage /></MemoryRouter>
    </QueryClientProvider>
  );
}

function renderDirectionsPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } }
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/directions']}>
        <Routes><Route path="/directions" element={<DirectionsPage />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

function renderSearchPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } }
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/search']}>
        <Routes>
          <Route path="/search" element={<SearchPage />} />
          <Route path="/writing/:documentId" element={<p>已打开检索来源</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

function renderSyncBackupPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } }
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter><SyncBackupPage /></MemoryRouter>
    </QueryClientProvider>
  );
}

function requestCall(path: string, method: string) {
  return mockedFetch.mock.calls.find(([input, init]) =>
    String(input) === path && (init?.method ?? 'GET').toUpperCase() === method
  );
}

beforeEach(() => {
  mockedFetch.mockReset();
  installApiRouter();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('RecordsPage entry lifecycle', () => {
  it('creates records without a validator and edits with the current revision in If-Match', async () => {
    const user = userEvent.setup();
    renderRecordsPage();

    expect(await screen.findByText('激光实验')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: /新建记录/ }));
    await user.type(screen.getByLabelText('标题'), '新实验记录');
    await user.type(screen.getByLabelText('内容'), '实验内容');
    await user.click(screen.getByRole('button', { name: '保存记录' }));

    await waitFor(() => expect(requestCall('/api/v1/entries', 'POST')).toBeTruthy());
    const createInit = requestCall('/api/v1/entries', 'POST')?.[1];
    expect(new Headers(createInit?.headers).get('if-match')).toBeNull();
    expect(JSON.parse(String(createInit?.body))).toMatchObject({
      kind: 'experiment',
      title: '新实验记录',
      workspace_id: null,
      content: { format: 'html', html: '实验内容' }
    });

    await waitFor(() => expect(screen.queryByRole('heading', { name: '创建科研记录' })).toBeNull());
    await user.click(screen.getByRole('button', { name: '编辑' }));
    const titleInput = screen.getByLabelText('标题');
    await user.clear(titleInput);
    await user.type(titleInput, '更新后的实验');
    await user.click(screen.getByRole('button', { name: '保存记录' }));

    await waitFor(() => expect(requestCall('/api/v1/entries/entry-1', 'PATCH')).toBeTruthy());
    const editInit = requestCall('/api/v1/entries/entry-1', 'PATCH')?.[1];
    expect(new Headers(editInit?.headers).get('if-match')).toBe('"3"');
    expect(JSON.parse(String(editInit?.body))).toMatchObject({ title: '更新后的实验' });
  });

  it('soft-deletes with If-Match and restores the trashed revision', async () => {
    const user = userEvent.setup();
    renderRecordsPage();

    expect(await screen.findByText('激光实验')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '移入回收站' }));
    await waitFor(() => expect(requestCall('/api/v1/entries/entry-1', 'DELETE')).toBeTruthy());
    const deleteInit = requestCall('/api/v1/entries/entry-1', 'DELETE')?.[1];
    expect(new Headers(deleteInit?.headers).get('if-match')).toBe('"3"');

    await user.click(screen.getByRole('button', { name: '回收站' }));
    await user.click(await screen.findByRole('button', { name: '恢复' }));
    await waitFor(() => expect(requestCall('/api/v1/entries/entry-1/restore', 'POST')).toBeTruthy());
    const restoreInit = requestCall('/api/v1/entries/entry-1/restore', 'POST')?.[1];
    expect(new Headers(restoreInit?.headers).get('if-match')).toBe('"4"');
  });

  it('creates an independent Markdown document with the entry AssetRef, then navigates to it', async () => {
    const user = userEvent.setup();
    renderRecordsPage();

    expect(await screen.findByText('激光实验')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '发送到写作' }));
    expect(await screen.findByText('已进入独立写作文档')).toBeTruthy();

    const createDocumentInit = requestCall('/api/v1/documents', 'POST')?.[1];
    expect(createDocumentInit).toBeTruthy();
    const body = JSON.parse(String(createDocumentInit?.body));
    expect(body.title).toBe('激光实验');
    expect(body.content).toContain('# 激光实验\n\n第一段**强调**');
    expect(body.content).toContain('来源：ResearchApp 科研记录（只读副本）');
    expect(body.content).not.toContain('<script>');
    expect(body.assets).toEqual([
      {
        kind: 'entry',
        id: 'entry-1',
        title: '激光实验',
        version: '3',
        fingerprint: 'sha256-entry-1'
      }
    ]);
  });

  it('keeps migrated records read-only while retaining send-to-writing', async () => {
    mockedFetch.mockImplementation(async (input, init = {}) => {
      const url = String(input);
      const method = (init.method ?? 'GET').toUpperCase();
      if (url === '/api/v1/workspaces' && method === 'GET') return jsonResponse([]);
      if (url === '/api/v1/entries' && method === 'GET') {
        return jsonResponse([{
          ...activeEntry,
          content: {
            html: '<p>迁移正文</p>',
            attachments: [{ id: 'legacy-attachment' }],
            _migration: {
              source: 'keyDiaryModel',
              sourceVersion: '15.0-direction-binding',
              recordRole: 'record'
            }
          }
        }]);
      }
      if (url === '/api/v1/assets' && method === 'GET') {
        return jsonResponse([{
          kind: 'entry',
          id: 'entry-1',
          title: '激光实验',
          version: '3',
          fingerprint: 'sha256-entry-1'
        }]);
      }
      if (url.startsWith('/api/v1/assets/preview?') && method === 'POST') {
        return jsonResponse({
          assetRef: {
            kind: 'entry',
            id: 'entry-1',
            title: '激光实验',
            version: '3',
            fingerprint: 'sha256-entry-1',
            anchor: {
              sourceId: 'entry-1',
              sourceVersionId: 'entry-version-3',
              quoteHash: 'sha256-entry-1'
            }
          },
          title: '激光实验',
          content: '{"html":"<p>迁移正文</p>","attachments":[{"id":"legacy-attachment"}]}',
          contentFormat: 'json',
          offset: 0,
          limit: 8000,
          truncated: false,
          drifted: false,
          sourceDeleted: false
        });
      }
      return jsonResponse({ message: `${method} ${url} was not mocked` }, { status: 500 });
    });

    renderRecordsPage();

    expect(await screen.findByText(/迁移来源只读/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: '编辑' })).toBeNull();
    expect(screen.getByRole('button', { name: '发送到写作' })).toBeTruthy();
    await userEvent.click(screen.getByRole('button', { name: '查看固定版本' }));
    expect(await screen.findByRole('dialog', { name: '激光实验' })).toBeTruthy();
    expect(await screen.findByText(/legacy-attachment/)).toBeTruthy();
  });
});

describe('DirectionsPage lifecycle', () => {
  it('opens the cross-module activity aggregate for one research direction', async () => {
    const user = userEvent.setup();
    mockedFetch.mockImplementation(async (input, init = {}) => {
      const url = String(input);
      const method = (init.method ?? 'GET').toUpperCase();
      if (url === '/api/v1/workspaces' && method === 'GET') {
        return jsonResponse([{
          id: 'workspace-1',
          name: '冲击压缩',
          description: '聚合测试',
          revision: 2,
          assetCounts: {
            entry: 1,
            document: 1,
            knowledge_base: 1,
            notebook: 0,
            question: 0,
            book: 0
          },
          activityCount: 3,
          created_at: '2026-07-21T07:00:00.000Z',
          updated_at: '2026-07-21T08:00:00.000Z'
        }]);
      }
      if (url === '/api/v1/workspaces/workspace-1/activity?limit=100' && method === 'GET') {
        return jsonResponse([
          {
            kind: 'document',
            id: 'document-1',
            title: '冲击温度分析稿',
            href: '/writing/document-1',
            updated_at: '2026-07-22T08:00:00.000Z'
          },
          {
            kind: 'knowledge_base',
            id: 'knowledge-1',
            title: '冲击压缩资料',
            href: '/knowledge/knowledge-1',
            updated_at: '2026-07-21T08:00:00.000Z'
          }
        ]);
      }
      return jsonResponse({ message: `${method} ${url} was not mocked` }, { status: 500 });
    });
    renderDirectionsPage();

    expect(await screen.findByText((_content, element) => (
      element?.tagName === 'SMALL' && element.textContent?.includes('3 项关联活动') === true
    ))).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '聚合内容' }));

    expect(await screen.findByRole('region', { name: '研究方向聚合内容' })).toBeTruthy();
    expect(await screen.findByText('冲击温度分析稿')).toBeTruthy();
    expect(screen.getByText('冲击压缩资料')).toBeTruthy();
  });

  it('edits with If-Match, confirms detach-on-delete, and restores without rebinding history', async () => {
    const user = userEvent.setup();
    let active: Array<Record<string, unknown>> = [{
      id: 'workspace-1', name: '冲击压缩', description: '原说明', revision: 2,
      updated_at: '2026-07-21T08:00:00.000Z', deleted_at: null
    }];
    let deleted: Array<Record<string, unknown>> = [];
    mockedFetch.mockImplementation(async (input, init = {}) => {
      const url = String(input);
      const method = (init.method ?? 'GET').toUpperCase();
      if (url === '/api/v1/workspaces' && method === 'GET') return jsonResponse(active);
      if (url === '/api/v1/workspaces?include_deleted=true' && method === 'GET') {
        return jsonResponse([...active, ...deleted]);
      }
      if (url === '/api/v1/workspaces/workspace-1' && method === 'PATCH') {
        const body = JSON.parse(String(init.body));
        active = [{ ...active[0], ...body, revision: 3 }];
        return jsonResponse(active[0]);
      }
      if (url === '/api/v1/workspaces/workspace-1' && method === 'DELETE') {
        deleted = [{ ...active[0], revision: 4, deleted_at: '2026-07-21T09:00:00.000Z' }];
        active = [];
        return jsonResponse(deleted[0]);
      }
      if (url === '/api/v1/workspaces/workspace-1/restore' && method === 'POST') {
        active = [{ ...deleted[0], revision: 5, deleted_at: null }];
        deleted = [];
        return jsonResponse(active[0]);
      }
      return jsonResponse({ message: `${method} ${url} was not mocked` }, { status: 500 });
    });
    renderDirectionsPage();

    expect(await screen.findByText('冲击压缩')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '编辑' }));
    const nameInput = screen.getByLabelText('编辑方向 冲击压缩 名称');
    await user.clear(nameInput);
    await user.type(nameInput, '冲击压缩升级');
    await user.click(screen.getByRole('button', { name: '保存' }));
    await waitFor(() => expect(requestCall('/api/v1/workspaces/workspace-1', 'PATCH')).toBeTruthy());
    expect(new Headers(requestCall('/api/v1/workspaces/workspace-1', 'PATCH')?.[1]?.headers).get('if-match')).toBe('"2"');

    await user.click(await screen.findByRole('button', { name: '删除' }));
    expect(screen.getByRole('alert').textContent).toContain('转为“未分类”');
    await user.click(screen.getByRole('button', { name: '确认删除' }));
    await waitFor(() => expect(requestCall('/api/v1/workspaces/workspace-1', 'DELETE')).toBeTruthy());
    expect(new Headers(requestCall('/api/v1/workspaces/workspace-1', 'DELETE')?.[1]?.headers).get('if-match')).toBe('"3"');

    await user.click(screen.getByRole('button', { name: '回收站' }));
    await user.click(await screen.findByRole('button', { name: '恢复' }));
    await waitFor(() => expect(requestCall('/api/v1/workspaces/workspace-1/restore', 'POST')).toBeTruthy());
    expect(new Headers(requestCall('/api/v1/workspaces/workspace-1/restore', 'POST')?.[1]?.headers).get('if-match')).toBe('"4"');
    expect(await screen.findByText(/保持未分类/)).toBeTruthy();
  });
});

describe('SearchPage navigation', () => {
  it('searches learning-aware results and opens a safe internal target', async () => {
    const user = userEvent.setup();
    mockedFetch.mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/v1/search?q=%E8%B7%A8%E6%A8%A1%E5%9D%97') {
        return jsonResponse([{
          kind: 'document', id: 'doc-search', title: '跨模块写作文档',
          preview: '可追溯内容', href: '/writing/doc-search'
        }]);
      }
      return jsonResponse({ message: `GET ${url} was not mocked` }, { status: 500 });
    });
    renderSearchPage();

    await user.type(screen.getByRole('textbox', { name: '全局搜索关键词' }), '跨模块');
    await user.click(screen.getByRole('button', { name: '搜索' }));
    await user.click(await screen.findByRole('button', { name: '打开搜索结果 跨模块写作文档' }));

    expect(await screen.findByText('已打开检索来源')).toBeTruthy();
  });
});

describe('SyncBackupPage restore workflow', () => {
  it('verifies a catalog backup and schedules restore only after an exact inline filename confirmation', async () => {
    const user = userEvent.setup();
    const filename = 'research app 2026.zip';
    let scheduled = false;
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    mockedFetch.mockImplementation(async (input, init = {}) => {
      const url = String(input);
      const method = (init.method ?? 'GET').toUpperCase();
      if (url === '/api/v1/backups' && method === 'GET') {
        return jsonResponse([{
          filename,
          bytes: 1_572_864,
          modifiedAt: '2026-07-31T08:00:00.000Z'
        }]);
      }
      if (url === '/api/v1/backups/pending-restore' && method === 'GET') {
        if (!scheduled) return jsonResponse({ status: 'idle', restartRequired: false });
        return jsonResponse({
          status: 'pending',
          filename,
          archiveSha256: 'b'.repeat(64),
          requestedAt: '2026-07-31T09:00:00.000Z',
          restartRequired: true
        }, { headers: { ETag: '"pending-b"' } });
      }
      if (url === '/api/v1/trash/summary' && method === 'GET') {
        return jsonResponse(trashSummary(), { headers: { ETag: '"trash-empty"' } });
      }
      if (url === '/api/v1/backups/research%20app%202026.zip/verify' && method === 'GET') {
        return jsonResponse({
          filename,
          archiveSha256: 'a'.repeat(64),
          format: 'researchapp-backup-v3',
          createdAt: '2026-07-31T08:00:00.000Z',
          schemaVersion: 7,
          membersVerified: 27,
          counts: { entries: 8 },
          secretsIncluded: false
        }, { headers: { ETag: '"backup-a"' } });
      }
      if (url === '/api/v1/backups/research%20app%202026.zip/schedule-restore' && method === 'POST') {
        scheduled = true;
        return jsonResponse({
          status: 'staged',
          filename,
          archiveSha256: 'b'.repeat(64),
          restartRequired: true
        });
      }
      return jsonResponse({ message: `${method} ${url} was not mocked` }, { status: 500 });
    });

    renderSyncBackupPage();
    expect(await screen.findByText(filename)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: `验证备份 ${filename}` }));
    expect(await screen.findByRole('heading', { name: '备份验证通过' })).toBeTruthy();

    const scheduleButton = screen.getByRole('button', { name: '计划下次启动恢复' }) as HTMLButtonElement;
    expect(scheduleButton.disabled).toBe(true);
    const confirmationInput = screen.getByLabelText('输入完整文件名以确认计划下次启动恢复');
    await user.type(confirmationInput, 'research app');
    expect(scheduleButton.disabled).toBe(true);
    await user.clear(confirmationInput);
    await user.type(confirmationInput, filename);
    expect(scheduleButton.disabled).toBe(false);
    await user.click(scheduleButton);

    await waitFor(() => expect(requestCall(
      '/api/v1/backups/research%20app%202026.zip/schedule-restore',
      'POST'
    )).toBeTruthy());
    const scheduleInit = requestCall(
      '/api/v1/backups/research%20app%202026.zip/schedule-restore',
      'POST'
    )?.[1];
    expect(new Headers(scheduleInit?.headers).get('if-match')).toBe('"backup-a"');
    expect(JSON.parse(String(scheduleInit?.body))).toEqual({ confirmFilename: filename });
    expect(await screen.findByText(`下次启动将恢复 ${filename}`)).toBeTruthy();
    expect(screen.getByText(`已计划在下次启动时恢复 ${filename}。`)).toBeTruthy();
    expect(confirmSpy).not.toHaveBeenCalled();
  });

  it('shows the pending restore and cancels it with the current pending ETag', async () => {
    const user = userEvent.setup();
    const filename = 'researchapp-safe.zip';
    let pending = true;
    mockedFetch.mockImplementation(async (input, init = {}) => {
      const url = String(input);
      const method = (init.method ?? 'GET').toUpperCase();
      if (url === '/api/v1/backups' && method === 'GET') {
        return jsonResponse([{
          filename,
          bytes: 4_096,
          modifiedAt: '2026-07-31T08:00:00.000Z'
        }]);
      }
      if (url === '/api/v1/backups/pending-restore' && method === 'GET') {
        if (!pending) return jsonResponse({ status: 'idle', restartRequired: false });
        return jsonResponse({
          status: 'pending',
          filename,
          archiveSha256: 'c'.repeat(64),
          requestedAt: '2026-07-31T09:00:00.000Z',
          restartRequired: true
        }, { headers: { ETag: '"pending-c"' } });
      }
      if (url === '/api/v1/trash/summary' && method === 'GET') {
        return jsonResponse(trashSummary(), { headers: { ETag: '"trash-empty"' } });
      }
      if (url === '/api/v1/backups/pending-restore' && method === 'DELETE') {
        pending = false;
        return jsonResponse({ status: 'cancelled', filename });
      }
      return jsonResponse({ message: `${method} ${url} was not mocked` }, { status: 500 });
    });

    renderSyncBackupPage();
    expect(await screen.findByText(`下次启动将恢复 ${filename}`)).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '取消待恢复' }));

    await waitFor(() => expect(requestCall('/api/v1/backups/pending-restore', 'DELETE')).toBeTruthy());
    const cancelInit = requestCall('/api/v1/backups/pending-restore', 'DELETE')?.[1];
    expect(new Headers(cancelInit?.headers).get('if-match')).toBe('"pending-c"');
    expect(await screen.findByText('当前没有待执行的恢复。')).toBeTruthy();
    expect(screen.getByText('已取消下次启动恢复，备份文件仍保留在本机。')).toBeTruthy();
  });

  it('permanently empties only the previewed trash after typed confirmation', async () => {
    const user = userEvent.setup();
    let purged = false;
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    mockedFetch.mockImplementation(async (input, init = {}) => {
      const url = String(input);
      const method = (init.method ?? 'GET').toUpperCase();
      if (url === '/api/v1/backups' && method === 'GET') return jsonResponse([]);
      if (url === '/api/v1/backups/pending-restore' && method === 'GET') {
        return jsonResponse({ status: 'idle', restartRequired: false });
      }
      if (url === '/api/v1/trash/summary' && method === 'GET') {
        const etag = purged ? '"trash-empty"' : '"trash-preview"';
        return jsonResponse(
          trashSummary(purged ? 0 : 3, etag),
          { headers: { ETag: etag } }
        );
      }
      if (url === '/api/v1/trash/empty' && method === 'POST') {
        purged = true;
        return jsonResponse({
          status: 'completed',
          database: {
            tables: { documents: 3 },
            entityRows: 3,
            ftsRows: 0,
            jobs: 0
          },
          files: {
            deletedFiles: 1,
            deletedBytes: 2048,
            pendingItems: 0,
            failedItems: 0
          },
          remaining: {
            trashRows: 0,
            relatedJobs: 0,
            pendingGcItems: 0,
            etag: '"trash-empty"'
          }
        }, { headers: { ETag: '"trash-empty"' } });
      }
      return jsonResponse({ message: `${method} ${url} was not mocked` }, { status: 500 });
    });

    renderSyncBackupPage();
    await user.click(await screen.findByRole('button', { name: '进入永久清理确认' }));
    const purgeButton = screen.getByRole('button', { name: '永久清空回收站' }) as HTMLButtonElement;
    const input = screen.getByLabelText('输入确认短语');
    expect(purgeButton.disabled).toBe(true);
    await user.type(input, '永久清空');
    expect(purgeButton.disabled).toBe(true);
    await user.clear(input);
    await user.type(input, '永久清空回收站');
    expect(purgeButton.disabled).toBe(false);
    await user.click(purgeButton);

    await waitFor(() => expect(requestCall('/api/v1/trash/empty', 'POST')).toBeTruthy());
    const purgeInit = requestCall('/api/v1/trash/empty', 'POST')?.[1];
    expect(new Headers(purgeInit?.headers).get('if-match')).toBe('"trash-preview"');
    expect(JSON.parse(String(purgeInit?.body))).toEqual({
      confirmPhrase: '永久清空回收站'
    });
    expect(await screen.findByText('回收站已永久清理 3 行，释放 2.0 KiB。')).toBeTruthy();
    expect(screen.getByRole('button', { name: '回收站为空' })).toBeTruthy();
    expect(confirmSpy).not.toHaveBeenCalled();
  });
});

describe('SettingsPage provider diagnostics', () => {
  it('keeps configured distinct from ready and explicitly probes with If-Match', async () => {
    const user = userEvent.setup();
    let probed = false;
    mockedFetch.mockImplementation(async (input, init = {}) => {
      const url = String(input);
      const method = (init.method ?? 'GET').toUpperCase();
      if (url === '/api/v1/model-profiles' && method === 'GET') {
        return jsonResponse([{
          id: 'ollama', name: 'Ollama', provider: 'ollama',
          base_url: 'http://127.0.0.1:11434/v1', model: 'qwen3',
          embedding_model: 'nomic-embed-text', enabled: true,
          ready: probed, etag: '"profile-v1"',
          connection_status: probed ? 'ready' : 'configured',
          secret: { configured: false, source: 'none' },
          ...(probed ? { last_probe: {
            status: 'ready', configured: true, reachable: true,
            chat_status: 'ready', embedding_status: 'ready',
            checked_at: '2026-07-22T12:00:00.000Z', latency_ms: 6,
            detail: '模型端点可达。'
          } } : {})
        }]);
      }
      if (url === '/api/v1/capabilities' && method === 'GET') {
        return jsonResponse({ capabilities: [{
          id: 'model:ollama', name: 'Ollama', category: 'model',
          status: probed ? 'ready' : 'configured'
        }] });
      }
      if (url === '/api/v1/web-search/config' && method === 'GET') {
        return jsonResponse({
          provider: 'tavily', baseUrl: 'https://api.tavily.com',
          enabled: false, revision: 0, status: 'disabled', ready: false,
          etag: '"web-v0"', secret: { configured: false, source: 'none' }
        });
      }
      if (url === '/api/v1/model-profiles/ollama/probe' && method === 'POST') {
        expect(new Headers(init.headers).get('if-match')).toBe('"profile-v1"');
        expect(String(init.body)).not.toContain('secret');
        probed = true;
        return jsonResponse({
          profileId: 'ollama', status: 'ready', configured: true, reachable: true,
          chat: { status: 'ready' }, embedding: { status: 'ready', configured: true },
          checkedAt: '2026-07-22T12:00:00.000Z', latencyMs: 6,
          detail: '模型端点可达。', etag: '"profile-v1"'
        });
      }
      return jsonResponse({ message: `${method} ${url} was not mocked` }, { status: 500 });
    });

    renderSettingsPage();
    expect(await screen.findByText('已配置，尚未测试')).toBeTruthy();
    expect(screen.queryByText('连接就绪')).toBeNull();
    await user.click(screen.getByRole('button', { name: /测试连接/ }));
    expect(await screen.findByText(/模型端点可达。 对话：连接就绪/)).toBeTruthy();
    await waitFor(() => expect(screen.getAllByText('连接就绪').length).toBeGreaterThan(0));
  });

  it('saves the explicit Web search configuration with its ETag', async () => {
    const user = userEvent.setup();
    let enabled = false;
    mockedFetch.mockImplementation(async (input, init = {}) => {
      const url = String(input);
      const method = (init.method ?? 'GET').toUpperCase();
      if (url === '/api/v1/model-profiles' && method === 'GET') return jsonResponse([]);
      if (url === '/api/v1/capabilities' && method === 'GET') {
        return jsonResponse({ capabilities: [] });
      }
      if (url === '/api/v1/web-search/config' && method === 'GET') {
        return jsonResponse({
          provider: 'tavily', baseUrl: 'https://api.tavily.com',
          enabled, revision: enabled ? 1 : 0,
          status: enabled ? 'needs_key' : 'disabled', ready: false,
          etag: enabled ? '"web-v1"' : '"web-v0"',
          secret: { configured: false, source: 'none' }
        });
      }
      if (url === '/api/v1/web-search/config' && method === 'PUT') {
        expect(new Headers(init.headers).get('if-match')).toBe('"web-v0"');
        expect(JSON.parse(String(init.body))).toEqual({
          provider: 'tavily', base_url: 'https://api.tavily.com', enabled: true
        });
        enabled = true;
        return jsonResponse({
          provider: 'tavily', baseUrl: 'https://api.tavily.com',
          enabled: true, revision: 1, status: 'needs_key', ready: false,
          etag: '"web-v1"', secret: { configured: false, source: 'none' }
        });
      }
      return jsonResponse({ message: `${method} ${url} was not mocked` }, { status: 500 });
    });

    renderSettingsPage();
    const checkbox = await screen.findByRole('checkbox', { name: '启用 Web 搜索' });
    await user.click(checkbox);
    await user.click(screen.getByRole('button', { name: '保存 Web 配置' }));

    await waitFor(() => expect(enabled).toBe(true));
    expect(await screen.findByText('需要密钥')).toBeTruthy();
  });
});
