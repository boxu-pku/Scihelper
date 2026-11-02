import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';

const mocks = vi.hoisted(() => ({
  fetch: vi.fn(),
  getCapabilities: vi.fn(),
  listWorkspaces: vi.fn(),
  listDocuments: vi.fn(),
  listKnowledgeBases: vi.fn(),
  listNotebooks: vi.fn(),
  listQuestions: vi.fn(),
  listBooks: vi.fn()
}));

vi.mock('../lib/researchAppFetch', () => ({
  researchAppFetch: mocks.fetch
}));

vi.mock('../lib/v2', () => ({
  v2Api: {
    getCapabilities: mocks.getCapabilities,
    listWorkspaces: mocks.listWorkspaces,
    listDocuments: mocks.listDocuments,
    listKnowledgeBases: mocks.listKnowledgeBases,
    listNotebooks: mocks.listNotebooks,
    listQuestions: mocks.listQuestions,
    listBooks: mocks.listBooks
  }
}));

vi.mock('./MigrationCenter', () => ({
  MigrationCenter: () => <div>迁移中心</div>
}));

import { Dashboard } from './Dashboard';

const timestamp = '2026-07-22T08:00:00.000Z';

function jsonResponse(value: unknown) {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { 'content-type': 'application/json' }
  });
}

function renderDashboard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } }
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Dashboard />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  mocks.fetch.mockImplementation(async (input: RequestInfo | URL) => {
    const path = String(input);
    if (path === '/api/v1/health') {
      return jsonResponse({ status: 'ok', version: '2.0.0a1', schema_version: 7 });
    }
    if (path === '/api/v1/workspaces') {
      return jsonResponse([
        { id: 'workspace-1', name: '辐射诊断' },
        { id: 'workspace-2', name: '材料响应' }
      ]);
    }
    if (path === '/api/v1/entries') {
      return jsonResponse([
        { id: 'entry-1', kind: 'experiment', title: '实验记录', updated_at: timestamp },
        { id: 'entry-2', kind: 'literature', title: '文献记录', updated_at: '2026-07-21T08:00:00.000Z' }
      ]);
    }
    throw new Error(`unexpected request ${path}`);
  });
  mocks.getCapabilities.mockResolvedValue([
    { id: 'bm25', name: '本地 BM25', category: 'retrieval', status: 'ready' }
  ]);
  mocks.listWorkspaces.mockResolvedValue([
    {
      id: 'workspace-1',
      name: '辐射诊断',
      revision: 1,
      assetCounts: {
        entry: 1,
        document: 1,
        knowledge_base: 0,
        notebook: 0,
        question: 0,
        book: 0
      },
      activityCount: 2,
      createdAt: timestamp,
      updatedAt: timestamp
    },
    {
      id: 'workspace-2',
      name: '材料响应',
      revision: 1,
      assetCounts: {
        entry: 1,
        document: 0,
        knowledge_base: 0,
        notebook: 0,
        question: 0,
        book: 0
      },
      activityCount: 1,
      createdAt: timestamp,
      updatedAt: timestamp
    }
  ]);
  mocks.listDocuments.mockResolvedValue([{
    id: 'document-1',
    title: '温度反演稿',
    excerpt: '摘要',
    revisionId: 'revision-1',
    revision: 1,
    contentHash: 'a'.repeat(64),
    updatedAt: '2026-07-23T08:00:00.000Z'
  }]);
  mocks.listKnowledgeBases.mockResolvedValue([{
    id: 'kb-1',
    name: '诊断资料',
    status: 'ready',
    sourceCount: 3,
    revision: 1,
    createdAt: timestamp,
    updatedAt: timestamp
  }]);
  mocks.listNotebooks.mockResolvedValue([{
    id: 'notebook-1',
    title: '实验笔记',
    recordCount: 4,
    revision: 1,
    updatedAt: timestamp
  }]);
  mocks.listQuestions.mockResolvedValue([
    {
      id: 'question-1',
      prompt: '如何校准？',
      favorite: false,
      wrong: false,
      intervalDays: 0,
      correctStreak: 0,
      attemptCount: 0,
      assets: [],
      revision: 1,
      updatedAt: timestamp
    },
    {
      id: 'question-2',
      prompt: '何时复查？',
      answer: '完成标定后',
      reviewAt: '2099-01-01T00:00:00.000Z',
      favorite: false,
      wrong: false,
      intervalDays: 1,
      correctStreak: 1,
      attemptCount: 1,
      assets: [],
      revision: 1,
      updatedAt: timestamp
    }
  ]);
  mocks.listBooks.mockResolvedValue([{
    id: 'book-1',
    title: '诊断读本',
    status: 'ready',
    pageCount: 5,
    progress: 0.4,
    revision: 1,
    updatedAt: timestamp
  }]);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('Dashboard research aggregation', () => {
  it('aggregates independent research assets and links recent work to exact records', async () => {
    renderDashboard();

    expect(await screen.findByText('2 / 3')).toBeTruthy();
    expect(screen.getByText('1 / 3')).toBeTruthy();
    expect(screen.getByText('4 / 5')).toBeTruthy();
    expect(screen.getByText('待答或到期复习').nextElementSibling?.textContent).toBe('1');
    expect(await screen.findByText('温度反演稿')).toBeTruthy();
    expect(screen.getAllByRole('link', { name: '继续工作', hidden: false })[0].getAttribute('href'))
      .toBe('/writing/document-1');
    expect(screen.getByText('实验记录')).toBeTruthy();
  });

  it('keeps successful cards visible when one aggregation endpoint fails', async () => {
    mocks.listKnowledgeBases.mockRejectedValue(new Error('knowledge unavailable'));
    renderDashboard();

    expect(await screen.findByText(
      /1 个聚合接口暂不可用/,
      {},
      { timeout: 3_000 }
    )).toBeTruthy();
    expect(screen.getByText('2 / 3')).toBeTruthy();
    expect(screen.getByText('温度反演稿')).toBeTruthy();
  });
});
