import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Job, JobStatus, KnowledgeBase, KnowledgeSource } from '../../lib/v2';
import { createMockV2Api } from './__tests__/mockV2Api';
import { KnowledgeCenter } from './KnowledgeCenter';

const knowledgeBases: KnowledgeBase[] = [
  { id: 'kb-a', name: '知识库 A', description: 'A 资料', sourceCount: 1, status: 'ready', revision: 3, updatedAt: '2026-07-21T00:00:00.000Z' },
  { id: 'kb-b', name: '知识库 B', description: 'B 资料', sourceCount: 0, status: 'empty', revision: 1, updatedAt: '2026-07-21T00:00:00.000Z' }
];

function indexJob(status: JobStatus, overrides: Partial<Job> = {}): Job {
  return {
    id: 'index-job-a',
    kind: 'knowledge_index',
    status,
    progress: status === 'queued' ? 0 : status === 'running' ? 0.5 : 1,
    stage: '构建 BM25 索引',
    message: status === 'queued' ? '等待后台工作进程' : status === 'running' ? '正在解析分块' : '索引任务结束',
    createdAt: '2026-07-21T00:00:00.000Z',
    updatedAt: '2026-07-21T00:00:01.000Z',
    ...overrides
  };
}

function createKnowledgeApi(overrides: Parameters<typeof createMockV2Api>[0] = {}) {
  return createMockV2Api({
    getCapabilities: async () => [{ id: 'bm25', name: 'BM25', category: 'retrieval', status: 'ready' }],
    listKnowledgeBases: async () => knowledgeBases,
    listKnowledgeSources: async () => [],
    listIndexVersions: async () => [],
    ...overrides
  });
}

async function startIndexBuild() {
  const engine = await screen.findByRole('combobox', { name: '构建索引引擎' });
  fireEvent.change(engine, { target: { value: 'bm25' } });
  expect(await screen.findByText('queued')).toBeTruthy();
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('KnowledgeCenter background index jobs', () => {
  it('opens the ready source at its exact current version and renders text safely', async () => {
    const source = {
      id: 'source-ready', knowledgeBaseId: 'kb-a', filename: 'safe.md', mediaType: 'text/markdown',
      size: 20, versionId: 'immutable-version-1', fingerprint: 'a'.repeat(64), status: 'ready' as const,
      revision: 2, updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const previewKnowledgeSourceVersion = vi.fn(async () => ({
      sourceId: source.id, sourceVersionId: source.versionId, knowledgeBaseId: 'kb-a',
      versionNumber: 1, filename: source.filename, mediaType: source.mediaType,
      fingerprint: source.fingerprint, textHash: 'b'.repeat(64), offset: 0, limit: 8000,
      truncated: true, text: '<img src=x onerror=alert(1)>', isCurrent: true,
      sourceDeleted: false
    }));
    render(<KnowledgeCenter api={createKnowledgeApi({
      listKnowledgeSources: async () => [source], previewKnowledgeSourceVersion
    })} initialKnowledgeBaseId="kb-a" />);

    expect(await screen.findByRole('region', { name: '研究方向绑定' })).toBeTruthy();
    expect(await screen.findByRole('region', { name: '知识库资料树，可横向滚动' })).toBeTruthy();
    expect(screen.getByRole('treegrid', { name: '知识库资料与解析状态' })).toBeTruthy();
    fireEvent.click(await screen.findByRole('button', { name: '预览固定版本 safe.md' }));
    expect(await screen.findByText('<img src=x onerror=alert(1)>')).toBeTruthy();
    expect(document.querySelector('.v2-source-preview-text img')).toBeNull();
    expect(screen.getByText('本段已截断')).toBeTruthy();
    expect(previewKnowledgeSourceVersion).toHaveBeenCalledWith(
      source.id, source.versionId, { offset: 0, limit: 8000 }
    );
  });

  it('opens an exact source deep link without falling back to another version', async () => {
    const source = {
      id: 'source-deep-link', knowledgeBaseId: 'kb-a', filename: 'deep-link.md',
      mediaType: 'text/markdown', size: 20, versionId: 'immutable-deep-version',
      fingerprint: 'c'.repeat(64), status: 'ready' as const, revision: 2,
      updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const previewKnowledgeSourceVersion = vi.fn(async () => ({
      sourceId: source.id, sourceVersionId: source.versionId, knowledgeBaseId: 'kb-a',
      versionNumber: 1, filename: source.filename, mediaType: source.mediaType,
      fingerprint: source.fingerprint, textHash: 'd'.repeat(64), offset: 0, limit: 8000,
      truncated: false, text: '精确深链接内容', isCurrent: true, sourceDeleted: false
    }));
    render(<KnowledgeCenter api={createKnowledgeApi({
      listKnowledgeSources: async () => [source], previewKnowledgeSourceVersion
    })} initialKnowledgeBaseId="kb-a" initialSourceId={source.id} />);

    expect(await screen.findByText('精确深链接内容')).toBeTruthy();
    expect(previewKnowledgeSourceVersion).toHaveBeenCalledWith(
      source.id, source.versionId, { offset: 0, limit: 8000 }
    );
  });

  it('keeps ready files visible and retries one failed parser with its revision', async () => {
    const failed = {
      id: 'source-failed', knowledgeBaseId: 'kb-a', filename: 'broken.md', mediaType: 'text/markdown',
      size: 12, versionId: 'version-failed', fingerprint: 'a'.repeat(64), status: 'error' as const,
      error: 'PDF parsing failed: injected fault', revision: 4, updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const ready = {
      id: 'source-ready', knowledgeBaseId: 'kb-a', filename: 'ready.md', mediaType: 'text/markdown',
      size: 20, versionId: 'version-ready', fingerprint: 'b'.repeat(64), status: 'ready' as const,
      revision: 2, updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const retryKnowledgeSource = vi.fn(async () => ({
      ...failed, status: 'uploaded' as const, error: undefined, jobId: 'parse-job-retry', revision: 5
    }));
    const api = createKnowledgeApi({
      listKnowledgeSources: async () => [failed, ready],
      retryKnowledgeSource,
      waitForJob: () => new Promise<Job>(() => {})
    });

    render(<KnowledgeCenter api={api} initialKnowledgeBaseId="kb-a" />);
    expect(await screen.findByText('PDF parsing failed: injected fault')).toBeTruthy();
    expect(screen.getByText('ready.md')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '重试解析 broken.md' }));

    await waitFor(() => expect(retryKnowledgeSource).toHaveBeenCalledWith('kb-a', 'source-failed', 4));
    expect(await screen.findByText('等待解析')).toBeTruthy();
    expect((screen.getByRole('combobox', { name: '构建索引引擎' }) as HTMLSelectElement).disabled).toBe(true);
    expect(screen.getByText(/重试任务 parse-job-retry 已入队/)).toBeTruthy();
  });

  it('groups logical paths into a collapsible tree and supports arrow-key navigation', async () => {
    const timestamp = '2026-07-21T00:00:00.000Z';
    const nested: KnowledgeSource = {
      id: 'source-nested', knowledgeBaseId: 'kb-a', filename: '实验/2026/evidence.md',
      logicalPath: '实验/2026/evidence.md', mediaType: 'text/markdown', size: 20,
      versionId: 'version-nested', fingerprint: 'a'.repeat(64), status: 'ready',
      revision: 2, updatedAt: timestamp
    };
    const root: KnowledgeSource = {
      id: 'source-root', knowledgeBaseId: 'kb-a', filename: 'readme.txt',
      logicalPath: 'readme.txt', mediaType: 'text/plain', size: 8,
      versionId: 'version-root', fingerprint: 'b'.repeat(64), status: 'ready',
      revision: 1, updatedAt: timestamp
    };
    render(<KnowledgeCenter api={createKnowledgeApi({
      listKnowledgeSources: async () => [root, nested]
    })} initialKnowledgeBaseId="kb-a" />);

    const experiment = await screen.findByRole('button', { name: '折叠文件夹 实验' });
    const year = screen.getByRole('button', { name: '折叠文件夹 实验/2026' });
    const nestedFile = screen.getByRole('button', { name: '资料 实验/2026/evidence.md' });
    expect(experiment.closest('tr')?.getAttribute('aria-level')).toBe('1');
    expect(year.closest('tr')?.getAttribute('aria-level')).toBe('2');
    expect(nestedFile.closest('tr')?.getAttribute('aria-level')).toBe('3');

    fireEvent.click(experiment);
    expect(screen.queryByRole('button', { name: '资料 实验/2026/evidence.md' })).toBeNull();
    const collapsed = screen.getByRole('button', { name: '展开文件夹 实验' });
    collapsed.focus();
    fireEvent.keyDown(collapsed, { key: 'ArrowRight' });
    expect(await screen.findByRole('button', { name: '折叠文件夹 实验/2026' })).toBeTruthy();
    fireEvent.keyDown(collapsed, { key: 'ArrowDown' });
    expect(document.activeElement).toBe(
      screen.getByRole('button', { name: '折叠文件夹 实验/2026' })
    );
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(
      screen.getByRole('button', { name: '资料 实验/2026/evidence.md' })
    );
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(
      screen.getByRole('button', { name: '折叠文件夹 实验/2026' })
    );
  });

  it('submits an optional logical folder and rejects ambiguous empty path segments', async () => {
    const uploaded: KnowledgeSource = {
      id: 'source-uploaded', knowledgeBaseId: 'kb-a', filename: '实验/2026/evidence.md',
      logicalPath: '实验/2026/evidence.md', mediaType: 'text/markdown', size: 8,
      versionId: 'version-uploaded', fingerprint: 'a'.repeat(64), status: 'uploaded',
      jobId: 'parse-uploaded', revision: 1, updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const uploadKnowledgeSource = vi.fn(async () => uploaded);
    render(<KnowledgeCenter api={createKnowledgeApi({
      uploadKnowledgeSource,
      waitForJob: () => new Promise<Job>(() => {})
    })} initialKnowledgeBaseId="kb-a" />);

    const folder = await screen.findByRole('textbox', { name: '逻辑文件夹，可选' });
    fireEvent.change(folder, { target: { value: '实验/2026' } });
    const uploadInput = document.querySelector<HTMLInputElement>(
      '.v2-source-upload input[type="file"]'
    );
    const validFile = new File(['evidence'], 'evidence.md', { type: 'text/markdown' });
    fireEvent.change(uploadInput!, { target: { files: [validFile] } });
    await waitFor(() => expect(uploadKnowledgeSource).toHaveBeenCalledWith(
      'kb-a', validFile, 3, '实验/2026'
    ));

    fireEvent.change(folder, { target: { value: '实验//2027' } });
    const invalidFile = new File(['invalid'], 'invalid.md', { type: 'text/markdown' });
    fireEvent.change(uploadInput!, { target: { files: [invalidFile] } });
    expect(await screen.findByText('逻辑文件夹不能包含空路径段。')).toBeTruthy();
    expect(uploadKnowledgeSource).toHaveBeenCalledTimes(1);
  });

  it('replaces a nested source without supplying a new logical folder', async () => {
    const source: KnowledgeSource = {
      id: 'source-replace', knowledgeBaseId: 'kb-a', filename: '实验/2026/evidence.md',
      logicalPath: '实验/2026/evidence.md', mediaType: 'text/markdown', size: 8,
      versionId: 'version-1', fingerprint: 'a'.repeat(64), status: 'ready',
      revision: 5, updatedAt: '2026-07-21T00:00:00.000Z'
    };
    const replaceKnowledgeSource = vi.fn(async (_kb, _source, file: File) => ({
      ...source,
      filename: `实验/2026/${file.name}`,
      logicalPath: `实验/2026/${file.name}`,
      versionId: 'version-2',
      revision: 6
    }));
    render(<KnowledgeCenter api={createKnowledgeApi({
      listKnowledgeSources: async () => [source],
      replaceKnowledgeSource
    })} initialKnowledgeBaseId="kb-a" />);

    const replacement = new File(['new'], 'new.md', { type: 'text/markdown' });
    const replacementLabel = await screen.findByLabelText(
      '替换 实验/2026/evidence.md，保留逻辑文件夹'
    );
    const replacementInput = replacementLabel.matches('input')
      ? replacementLabel
      : replacementLabel.querySelector('input');
    fireEvent.change(replacementInput!, { target: { files: [replacement] } });
    await waitFor(() => expect(replaceKnowledgeSource).toHaveBeenCalledWith(
      'kb-a', source.id, replacement, source.revision
    ));
  });

  it('subscribes to queued and running jobs, then refreshes index versions and knowledge bases on completion', async () => {
    const listKnowledgeBases = vi.fn(async () => knowledgeBases);
    const listIndexVersions = vi.fn(async () => []);
    const buildKnowledgeIndex = vi.fn(async () => indexJob('queued'));
    let publish: ((job: Job) => void) | undefined;
    let complete: ((job: Job) => void) | undefined;
    const waitForJob = vi.fn((_id: string, onUpdate?: (job: Job) => void) => {
      publish = onUpdate;
      return new Promise<Job>((resolve) => { complete = resolve; });
    });
    const api = createKnowledgeApi({ listKnowledgeBases, listIndexVersions, buildKnowledgeIndex, waitForJob });

    render(<KnowledgeCenter api={api} initialKnowledgeBaseId="kb-a" />);
    await startIndexBuild();
    expect(buildKnowledgeIndex).toHaveBeenCalledWith('kb-a', 'bm25', 3);

    await waitFor(() => expect(waitForJob).toHaveBeenCalledWith('index-job-a', expect.any(Function)));
    act(() => publish?.(indexJob('running')));
    expect(await screen.findByText('running')).toBeTruthy();

    await act(async () => {
      const terminal = indexJob('completed');
      publish?.(terminal);
      complete?.(terminal);
      await Promise.resolve();
    });
    expect(await screen.findByText('completed')).toBeTruthy();
    await waitFor(() => {
      expect(listIndexVersions).toHaveBeenCalledTimes(2);
      expect(listKnowledgeBases).toHaveBeenCalledTimes(2);
    });
    expect(waitForJob).toHaveBeenCalledTimes(1);
  });

  it('shows failed as a terminal state and still refreshes both index resources', async () => {
    const listKnowledgeBases = vi.fn(async () => knowledgeBases);
    const listIndexVersions = vi.fn(async () => []);
    const waitForJob = vi.fn(async (_id: string, onUpdate?: (job: Job) => void) => {
      onUpdate?.(indexJob('failed', { progress: 0.35, error: '分块解析失败' }));
      throw new Error('分块解析失败');
    });
    const api = createKnowledgeApi({
      listKnowledgeBases,
      listIndexVersions,
      buildKnowledgeIndex: async () => indexJob('queued'),
      waitForJob
    });

    render(<KnowledgeCenter api={api} initialKnowledgeBaseId="kb-a" />);
    await startIndexBuild();

    expect(await screen.findByText('failed')).toBeTruthy();
    expect(screen.getAllByText('分块解析失败').length).toBeGreaterThan(0);
    await waitFor(() => {
      expect(listIndexVersions).toHaveBeenCalledTimes(2);
      expect(listKnowledgeBases).toHaveBeenCalledTimes(2);
    });
  });

  it('ignores an in-flight subscription result after switching libraries', async () => {
    let resolveJob: ((job: Job) => void) | undefined;
    const pendingJob = new Promise<Job>((resolve) => { resolveJob = resolve; });
    const listKnowledgeBases = vi.fn(async () => knowledgeBases);
    const listIndexVersions = vi.fn(async () => []);
    const waitForJob = vi.fn(() => pendingJob);
    const api = createKnowledgeApi({
      listKnowledgeBases,
      listIndexVersions,
      buildKnowledgeIndex: async () => indexJob('queued'),
      waitForJob
    });

    const view = render(<KnowledgeCenter api={api} initialKnowledgeBaseId="kb-a" />);
    await startIndexBuild();
    await waitFor(() => expect(waitForJob).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole('button', { name: /知识库 B/ }));
    expect(await screen.findByRole('heading', { name: '知识库 B' })).toBeTruthy();
    expect(screen.queryByText('queued')).toBeNull();

    await act(async () => {
      resolveJob?.(indexJob('completed'));
      await pendingJob;
      await Promise.resolve();
    });
    expect(screen.queryByText('completed')).toBeNull();
    expect(listIndexVersions).toHaveBeenCalledTimes(2);
    expect(listKnowledgeBases).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /知识库 A/ }));
    expect(await screen.findByText('queued')).toBeTruthy();
    await waitFor(() => expect(waitForJob).toHaveBeenCalledTimes(2));
    view.unmount();
  });

  it('confirms knowledge-base deletion and restores the preserved container from trash', async () => {
    const source = knowledgeBases[0];
    const deleted = { ...source, revision: source.revision + 1, deletedAt: '2026-07-22T00:00:00.000Z' };
    let active = true;
    const listKnowledgeBases = vi.fn(async (includeDeleted = false) => includeDeleted
      ? (active ? [] : [deleted])
      : (active ? [source] : []));
    const deleteKnowledgeBase = vi.fn(async () => { active = false; return deleted; });
    const restoreKnowledgeBase = vi.fn(async () => { active = true; return { ...source, revision: deleted.revision + 1 }; });
    render(<KnowledgeCenter api={createKnowledgeApi({
      listKnowledgeBases, deleteKnowledgeBase, restoreKnowledgeBase
    })} initialKnowledgeBaseId={source.id} />);

    fireEvent.click(await screen.findByRole('button', { name: '删除知识库' }));
    fireEvent.click(screen.getByRole('button', { name: '确认删除' }));
    await waitFor(() => expect(deleteKnowledgeBase).toHaveBeenCalledWith(source.id, source.revision));

    fireEvent.click(screen.getByRole('button', { name: '知识库回收站' }));
    fireEvent.click(await screen.findByRole('button', { name: '恢复' }));
    await waitFor(() => expect(restoreKnowledgeBase).toHaveBeenCalledWith(source.id, deleted.revision));
  });
});
