import { Suspense } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

vi.mock('../lib/researchAppFetch', () => ({
  researchAppFetch: vi.fn(async () => new Response(JSON.stringify([{
    kind: 'entry',
    id: 'entry-1',
    title: '已归入研究方向的实验记录',
    version: '4',
    fingerprint: 'a'.repeat(64)
  }]), { status: 200, headers: { 'content-type': 'application/json' } }))
}));

vi.mock('../features/v2/WritingWorkspace', () => ({
  WritingWorkspace: ({
    initialDocumentId,
    availableAssets = [],
    assetsLoading = false,
    assetsError
  }: {
    initialDocumentId?: string;
    availableAssets?: Array<{ title: string; version: string }>;
    assetsLoading?: boolean;
    assetsError?: string;
  }) => (
    <div>
      <span>文稿 {initialDocumentId ?? '未选择'}</span>
      <span>{assetsLoading
        ? '来源加载中'
        : assetsError
          ? `来源失败 ${assetsError}`
          : `写作来源 ${availableAssets.map((asset) => `${asset.title}@${asset.version}`).join('、')}`}</span>
    </div>
  )
}));

import { researchAppFetch } from '../lib/researchAppFetch';
import { WritingRoute } from './ResearchWorkbenchApp';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('WritingRoute versioned assets', () => {
  it('loads the shared asset catalog and passes the selected document to the writing workspace', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/writing/doc-1']}>
          <Routes>
            <Route
              path="/writing/:documentId"
              element={<Suspense fallback={<span>加载</span>}><WritingRoute /></Suspense>}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText('文稿 doc-1')).toBeTruthy();
    expect(await screen.findByText('写作来源 已归入研究方向的实验记录@4')).toBeTruthy();
    expect(researchAppFetch).toHaveBeenCalledWith('/api/v1/assets', {
      headers: { accept: 'application/json' }
    });
  });
});
