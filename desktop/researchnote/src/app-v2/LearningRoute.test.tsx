import { Suspense } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';

vi.mock('../lib/researchAppFetch', () => ({
  researchAppFetch: vi.fn(async () => new Response(JSON.stringify([{
    kind: 'knowledge_source', id: 'source-1', title: '学习资料.md', version: 'version-3',
    fingerprint: 'a'.repeat(64),
    anchor: { sourceId: 'source-1', sourceVersionId: 'version-3', quoteHash: 'a'.repeat(64) }
  }]), { status: 200, headers: { 'content-type': 'application/json' } }))
}));

vi.mock('../features/v2/LearningSpace', () => ({
  LearningSpace: ({ availableAssets = [], assetsLoading = false, initialPanel = 'notebooks', initialNotebookId, initialRecordId, initialQuestionId, initialSessionId, initialMasteryPathId, initialPersonaId, initialSkillId }: {
    availableAssets?: Array<{ title: string; version: string }>;
    assetsLoading?: boolean;
    initialPanel?: string;
    initialNotebookId?: string;
    initialRecordId?: string;
    initialQuestionId?: string;
    initialSessionId?: string;
    initialMasteryPathId?: string;
    initialPersonaId?: string;
    initialSkillId?: string;
  }) => <div>{assetsLoading ? '来源加载中' : `学习来源 ${availableAssets.map((asset) => `${asset.title}@${asset.version}`).join('、')} · 面板 ${initialPanel} · Notebook ${initialNotebookId ?? '无'} · 记录 ${initialRecordId ?? '无'} · 问题 ${initialQuestionId ?? '无'} · 会话 ${initialSessionId ?? '无'} · 路径 ${initialMasteryPathId ?? '无'} · 模式 ${initialPersonaId ?? '无'} · Skill ${initialSkillId ?? '无'}`}</div>
}));

import { researchAppFetch } from '../lib/researchAppFetch';
import { LearningRoute } from './ResearchWorkbenchApp';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('LearningRoute versioned assets', () => {
  it('loads the shared /assets catalog and passes it to LearningSpace', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
    render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/learning?panel=questions&question=question-1']}>
          <Routes><Route path="/learning" element={<Suspense fallback={<span>加载</span>}><LearningRoute /></Suspense>} /></Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText('学习来源 学习资料.md@version-3 · 面板 questions · Notebook 无 · 记录 无 · 问题 question-1 · 会话 无 · 路径 无 · 模式 无 · Skill 无')).toBeTruthy();
    expect(researchAppFetch).toHaveBeenCalledWith('/api/v1/assets', {
      headers: { accept: 'application/json' }
    });
  });
});
