import { Suspense } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import type { AssetRef, Citation, SourceAnchor } from '../lib/v2';

vi.mock('../lib/researchAppFetch', () => ({
  researchAppFetch: vi.fn(async () => new Response(JSON.stringify([{
    kind: 'knowledge_source', id: 'source-1', title: '当前资料', version: 'current-version',
    fingerprint: 'a'.repeat(64),
    anchor: {
      sourceId: 'source-1', sourceVersionId: 'current-version', quoteHash: 'a'.repeat(64)
    }
  }]), { status: 200, headers: { 'content-type': 'application/json' } }))
}));

vi.mock('../features/v2/InteractiveBooks', () => ({
  InteractiveBooks: (props: {
    availableAssets?: unknown[];
    initialPageId?: string;
    onOpenCitation?: (citation: Citation, asset?: AssetRef) => void;
    onOpenSourceAnchor?: (
      anchor: SourceAnchor, label?: string, sourceKind?: AssetRef['kind'], asset?: AssetRef
    ) => void;
  }) => (
    <div>
      <span>资产数量 {props.availableAssets?.length ?? 0}</span>
      <span>初始书页 {props.initialPageId ?? '无'}</span>
      <button type="button" onClick={() => props.onOpenSourceAnchor?.({
        sourceId: 'source-1', sourceVersionId: 'historical-version', page: 2,
        quoteHash: 'b'.repeat(64)
      }, '历史区块来源', 'knowledge_source')}>打开区块来源</button>
      <button type="button" onClick={() => props.onOpenCitation?.({
        id: 'chat-citation', label: 'Page Chat 历史引用',
        anchor: {
          sourceId: 'source-1', sourceVersionId: 'chat-version', page: 3,
          quoteHash: 'c'.repeat(64)
        }
      })}>打开 Page Chat 引用</button>
      <button type="button" onClick={() => {
        const entry: AssetRef = {
          kind: 'entry', id: 'entry-1', title: '历史科研记录', version: '1',
          fingerprint: 'd'.repeat(64),
          anchor: {
            sourceId: 'entry-1', sourceVersionId: 'entry-version-1',
            quoteHash: 'd'.repeat(64)
          }
        };
        props.onOpenSourceAnchor?.(
          entry.anchor!, '科研记录来源', 'entry', entry
        );
      }}>打开科研记录来源</button>
    </div>
  )
}));

import { v2Api } from '../lib/v2';
import { BookRoute, bookSourceKind } from './ResearchWorkbenchApp';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function renderRoute() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } }
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/books/book-1?page=page-deep-link']}>
        <Routes>
          <Route path="/books/:bookId" element={<Suspense fallback={<span>加载</span>}><BookRoute /></Suspense>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe('BookRoute source preview wiring', () => {
  it('keeps the anchor sourceVersionId/page for block and Page Chat jumps', async () => {
    const preview = vi.spyOn(v2Api, 'previewKnowledgeSourceVersion').mockImplementation(
      async (sourceId, sourceVersionId, options) => ({
        sourceId, sourceVersionId, knowledgeBaseId: 'kb-1', versionNumber: 1,
        filename: 'history.pdf', mediaType: 'application/pdf', fingerprint: 'd'.repeat(64),
        textHash: 'e'.repeat(64), page: options?.page ?? 1, pageCount: 4, offset: 0,
        limit: options?.limit ?? 8000, truncated: false, text: '<b>escaped book source</b>',
        isCurrent: false, sourceDeleted: true
      })
    );
    renderRoute();
    await screen.findByText('资产数量 1');
    expect(screen.getByText('初始书页 page-deep-link')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '打开区块来源' }));
    expect(await screen.findByText('<b>escaped book source</b>')).toBeTruthy();
    expect(document.querySelector('.v2-source-preview-text b')).toBeNull();
    expect(preview).toHaveBeenLastCalledWith(
      'source-1', 'historical-version', { page: 2, limit: 8000 }
    );
    fireEvent.click(screen.getByRole('button', { name: '关闭来源预览' }));

    fireEvent.click(screen.getByRole('button', { name: '打开 Page Chat 引用' }));
    await waitFor(() => expect(preview).toHaveBeenLastCalledWith(
      'source-1', 'chat-version', { page: 3, limit: 8000 }
    ));
  });

  it('uses only an owning AssetRef or an explicit source kind to classify an anchor', () => {
    expect(bookSourceKind([{
      kind: 'entry', id: 'entry-1', title: '记录', version: '1', fingerprint: 'a'
    }], 'entry-1')).toBe('entry');
    expect(bookSourceKind([], 'missing')).toBeUndefined();
    expect(bookSourceKind([], 'deleted-source', 'knowledge_source')).toBe('knowledge_source');
  });

  it('opens an entry AssetRef through the generic immutable preview API', async () => {
    const preview = vi.spyOn(v2Api, 'previewAssetVersion').mockImplementation(
      async (asset, options) => ({
        assetRef: asset,
        title: '历史科研记录',
        content: '{"temperature":128}',
        contentFormat: 'json',
        offset: options?.offset ?? 0,
        limit: options?.limit ?? 8000,
        truncated: false,
        drifted: true,
        sourceDeleted: true
      })
    );
    renderRoute();
    await screen.findByText('资产数量 1');

    fireEvent.click(screen.getByRole('button', { name: '打开科研记录来源' }));
    expect(await screen.findByText(/"temperature": 128/)).toBeTruthy();
    expect(screen.getByText('当前实体已漂移')).toBeTruthy();
    expect(screen.getByText('来源在回收站')).toBeTruthy();
    expect(screen.queryByText('缺少可验证的固定版本身份')).toBeNull();
    expect(preview).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'entry', id: 'entry-1', version: '1' }),
      { offset: 0, limit: 8000 }
    );
  });
});
