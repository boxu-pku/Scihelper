import { describe, expect, it, vi } from 'vitest';
import {
  V2ApiError,
  createV2ApiClient,
  isStaleRevisionError
} from './api';

function jsonResponse(value: unknown, init: ResponseInit = {}): Response {
  const headers = new Headers(init.headers);
  headers.set('content-type', 'application/json');
  return new Response(JSON.stringify(value), { ...init, headers });
}

function wireDocument(revision = 1, content = '# 初稿') {
  return {
    id: 'doc-1',
    title: '论文草稿',
    content,
    content_hash: `hash-${revision}`,
    revision,
    current_revision_id: `revision-${revision}`,
    created_at: '2026-07-21T01:00:00.000Z',
    updated_at: `2026-07-21T01:0${revision}:00.000Z`,
    deleted_at: null
  };
}

function queuedFetcher(...responses: Response[]) {
  const queue = [...responses];
  const mock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => {
    const response = queue.shift();
    if (!response) throw new Error('mock fetch response queue exhausted');
    return response;
  });
  return { mock, fetcher: mock as unknown as typeof fetch };
}

function sseResponse(...frames: Array<{ event: string; data: unknown }>): Response {
  const body = frames.map(({ event, data }, index) => (
    `id: ${index + 1}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`
  )).join('');
  return new Response(body, { headers: { 'content-type': 'text/event-stream; charset=utf-8' } });
}

function wireJob(status: string, overrides: Record<string, unknown> = {}) {
  return {
    id: 'stream-job', kind: 'knowledge_index', status,
    progress: status === 'completed' ? 1 : 0.4, stage: 'indexing',
    created_at: '2026-07-22T00:00:00.000Z',
    updated_at: '2026-07-22T00:00:01.000Z',
    ...overrides
  };
}

describe('ResearchApp v2 API document contract', () => {
  it('posts a complete AssetRef and normalizes immutable preview status', async () => {
    const source = {
      kind: 'entry' as const,
      id: 'entry-1',
      title: '实验记录',
      version: '1',
      fingerprint: 'a'.repeat(64),
      anchor: {
        sourceId: 'entry-1',
        sourceVersionId: 'entry-version-1',
        quoteHash: 'a'.repeat(64)
      }
    };
    const { mock, fetcher } = queuedFetcher(jsonResponse({
      assetRef: source,
      title: '实验记录',
      content: '{"temperature":128}',
      contentFormat: 'json',
      offset: 0,
      limit: 64,
      truncated: false,
      drifted: true,
      sourceDeleted: true
    }));
    const api = createV2ApiClient({ fetcher });

    await expect(api.previewAssetVersion(source, { offset: 0, limit: 64 })).resolves.toMatchObject({
      assetRef: source,
      contentFormat: 'json',
      drifted: true,
      sourceDeleted: true
    });
    expect(mock.mock.calls[0][0]).toBe('/api/v1/assets/preview?offset=0&limit=64');
    expect(JSON.parse(String(mock.mock.calls[0][1]?.body))).toEqual({
      kind: 'entry',
      id: 'entry-1',
      title: '实验记录',
      version: '1',
      fingerprint: 'a'.repeat(64),
      anchor: {
        source_id: 'entry-1',
        source_version_id: 'entry-version-1',
        quote_hash: 'a'.repeat(64)
      }
    });
  });

  it('normalizes snake_case documents and uses the server ETag for PATCH saves', async () => {
    const { mock, fetcher } = queuedFetcher(
      jsonResponse(wireDocument(), { status: 201, headers: { ETag: '"1-server-hash"' } }),
      jsonResponse(wireDocument(2, '# 第二稿'), { headers: { ETag: '"2-next-hash"' } })
    );
    const api = createV2ApiClient({ baseUrl: '/api/v1/', fetcher });

    const created = await api.createDocument({ title: '论文草稿', content: '# 初稿' });
    expect(created).toMatchObject({
      id: 'doc-1',
      revisionId: 'revision-1',
      revision: 1,
      contentHash: 'hash-1',
      createdAt: '2026-07-21T01:00:00.000Z',
      updatedAt: '2026-07-21T01:01:00.000Z',
      etag: '"1-server-hash"',
      assets: []
    });

    const saved = await api.saveDocument(
      created.id,
      { title: created.title, content: '# 第二稿' },
      created.revisionId
    );
    expect(saved).toMatchObject({ revisionId: 'revision-2', revision: 2, contentHash: 'hash-2' });

    expect(mock).toHaveBeenNthCalledWith(
      1,
      '/api/v1/documents',
      expect.objectContaining({ method: 'POST' })
    );
    const saveCall = mock.mock.calls[1];
    const saveUrl = saveCall[0];
    const saveInit = saveCall[1]!;
    expect(saveUrl).toBe('/api/v1/documents/doc-1');
    expect(saveInit.method).toBe('PATCH');
    expect(new Headers(saveInit.headers).get('if-match')).toBe('"1-server-hash"');
    expect(JSON.parse(String(saveInit.body))).toEqual({ title: '论文草稿', content: '# 第二稿' });
  });

  it('normalizes immutable document revisions', async () => {
    const { fetcher } = queuedFetcher(jsonResponse([
      {
        id: 'revision-2',
        document_id: 'doc-1',
        revision_number: 2,
        title: '论文草稿',
        content: '# 第二稿',
        content_hash: 'hash-2',
        label: '人工保存',
        created_at: '2026-07-21T01:02:00.000Z'
      }
    ]));
    const api = createV2ApiClient({ fetcher });

    await expect(api.listDocumentRevisions('doc-1')).resolves.toEqual([
      {
        id: 'revision-2',
        documentId: 'doc-1',
        revision: 2,
        title: '论文草稿',
        content: '# 第二稿',
        contentHash: 'hash-2',
        label: '人工保存',
        createdAt: '2026-07-21T01:02:00.000Z'
      }
    ]);
  });
});

describe('ResearchApp v2 API learning contract', () => {
  it('uses nested notebook routes and revision ETags for question and mastery updates', async () => {
    const timestamp = '2026-07-21T01:00:00.000Z';
    const { mock, fetcher } = queuedFetcher(
      jsonResponse([]),
      jsonResponse({
        id: 'record-1', notebookId: 'notebook/1', title: 'Shot 01', content: '测速记录',
        assets: [], revision: 1, createdAt: timestamp, updatedAt: timestamp
      }, { status: 201 }),
      jsonResponse({
        id: 'question-1', prompt: '如何反演？', answer: '先标定', favorite: true,
        wrong: false, assets: [], revision: 4, updatedAt: timestamp
      }),
      jsonResponse({
        id: 'path-1', title: '辐射温度', step: 'explanation', progress: 1 / 6,
        dueReviewCount: 1, unansweredCount: 0, revision: 3, updatedAt: timestamp
      }),
      jsonResponse({
        id: 'source-1', knowledgeBaseId: 'kb-1', filename: 'failed.md', mediaType: 'text/markdown',
        size: 12, versionId: 'source-version-1', fingerprint: 'a'.repeat(64), status: 'uploaded',
        jobId: 'parse-job-2', revision: 5, updatedAt: timestamp
      })
    );
    const api = createV2ApiClient({ fetcher });

    await api.listNotebookRecords('notebook/1');
    await api.createNotebookRecord('notebook/1', {
      title: 'Shot 01', content: '测速记录', assets: []
    }, 2);
    await api.updateQuestion('question-1', {
      answer: '先标定', favorite: true, reviewAt: null
    }, 3);
    await api.updateMasteryPath('path-1', {
      step: 'explanation'
    }, 2);
    await api.retryKnowledgeSource('kb/1', 'source/1', 4);

    expect(mock.mock.calls[0][0]).toBe('/api/v1/notebooks/notebook%2F1/records');
    expect(mock.mock.calls[1][0]).toBe('/api/v1/notebooks/notebook%2F1/records');
    expect(JSON.parse(String(mock.mock.calls[1][1]?.body))).toEqual({
      title: 'Shot 01', content: '测速记录', assets: []
    });
    expect(mock.mock.calls[2][0]).toBe('/api/v1/questions/question-1');
    expect(new Headers(mock.mock.calls[2][1]?.headers).get('if-match')).toBe('"3"');
    expect(JSON.parse(String(mock.mock.calls[2][1]?.body))).toEqual({
      answer: '先标定', favorite: true, reviewAt: null
    });
    expect(mock.mock.calls[3][0]).toBe('/api/v1/mastery-paths/path-1');
    expect(new Headers(mock.mock.calls[3][1]?.headers).get('if-match')).toBe('"2"');
    expect(mock.mock.calls[4][0]).toBe('/api/v1/knowledge-bases/kb%2F1/sources/source%2F1/retry');
    expect(new Headers(mock.mock.calls[4][1]?.headers).get('if-match')).toBe('"4"');
    expect(JSON.parse(String(mock.mock.calls[4][1]?.body))).toEqual({});
  });

  it('sends the current block revision when retrying one book block', async () => {
    const { mock, fetcher } = queuedFetcher(jsonResponse({
      id: 'job-1', kind: 'book_block_regenerate', status: 'queued', progress: 0,
      created_at: '2026-07-22T00:00:00.000Z', updated_at: '2026-07-22T00:00:00.000Z'
    }));
    const api = createV2ApiClient({ fetcher });

    await api.regenerateBookBlock('book/1', 'page/1', 'block/1', 7);

    expect(mock.mock.calls[0][0]).toBe(
      '/api/v1/books/book%2F1/pages/page%2F1/blocks/block%2F1/regenerate'
    );
    expect(new Headers(mock.mock.calls[0][1]?.headers).get('if-match')).toBe('"7"');
  });

  it('serializes Question Bank AssetRefs with immutable source anchors', async () => {
    const timestamp = '2026-07-22T00:00:00.000Z';
    const { mock, fetcher } = queuedFetcher(jsonResponse({
      id: 'question-1', prompt: '如何验证？', favorite: false, wrong: false,
      intervalDays: 0, correctStreak: 0, attemptCount: 0, assets: [], revision: 1,
      updatedAt: timestamp
    }, { status: 201 }));
    const api = createV2ApiClient({ fetcher });

    await api.createQuestion({
      prompt: '如何验证？',
      assets: [{
        kind: 'knowledge_source', id: 'source-1', title: '资料.md', version: 'version-2',
        fingerprint: 'a'.repeat(64),
        anchor: {
          sourceId: 'source-1', sourceVersionId: 'version-2', startOffset: 120,
          endOffset: 180, quoteHash: 'b'.repeat(64)
        }
      }]
    });

    expect(mock.mock.calls[0][0]).toBe('/api/v1/questions');
    expect(JSON.parse(String(mock.mock.calls[0][1]?.body))).toEqual({
      prompt: '如何验证？',
      assets: [{
        kind: 'knowledge_source', id: 'source-1', title: '资料.md', version: 'version-2',
        fingerprint: 'a'.repeat(64),
        anchor: {
          source_id: 'source-1', source_version_id: 'version-2', start_offset: 120,
          end_offset: 180, quote_hash: 'b'.repeat(64)
        }
      }]
    });
  });
});

describe('ResearchApp v2 API AI edit contract', () => {
  const input = {
    documentId: 'doc-1',
    baseRevisionId: 'revision-1',
    baseHash: 'hash-1',
    selection: { from: 0, to: 2, text: '初稿' },
    mode: 'polish' as const,
    instruction: '更学术',
    knowledgeBaseIds: ['kb-1'],
    useWeb: true,
    modelProfileId: 'openai'
  };

  it('uses the model-backed endpoint with a snake_case wire request', async () => {
    const { mock, fetcher } = queuedFetcher(jsonResponse({
      id: 'proposal-1',
      document_id: 'doc-1',
      base_revision_id: 'revision-1',
      base_hash: 'hash-1',
      mode: 'polish',
      selection_start: 0,
      selection_end: 2,
      original_text: '初稿',
      replacement: '研究初稿',
      citations: [],
      status: 'pending',
      created_at: '2026-07-21T02:00:00.000Z'
    }, { status: 201 }));
    const api = createV2ApiClient({ fetcher });

    await expect(api.createAIEdit(input)).resolves.toMatchObject({
      id: 'proposal-1',
      documentId: 'doc-1',
      baseRevisionId: 'revision-1',
      status: 'proposed',
      selection: { from: 0, to: 2, text: '初稿' },
      replacement: '研究初稿'
    });
    const preferredCall = mock.mock.calls[0];
    const url = preferredCall[0];
    const init = preferredCall[1]!;
    expect(url).toBe('/api/v1/ai-edits');
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({
      document_id: 'doc-1',
      base_revision_id: 'revision-1',
      base_hash: 'hash-1',
      selection: { start: 0, end: 2, text: '初稿' },
      mode: 'polish',
      instruction: '更学术',
      knowledge_base_ids: ['kb-1'],
      use_web: true,
      model_profile_id: 'openai'
    });
  });

  it('waits for a durable AI job and then loads the persisted proposal', async () => {
    const jobBase = {
      id: 'job-ai-1', kind: 'ai_edit', progress: 0,
      created_at: '2026-07-21T02:00:00.000Z', updated_at: '2026-07-21T02:00:00.000Z'
    };
    const { mock, fetcher } = queuedFetcher(
      jsonResponse({ ...jobBase, status: 'queued' }, { status: 202 }),
      jsonResponse({ ...jobBase, status: 'running', stage: 'provider', progress: 0.4 }),
      jsonResponse({
        ...jobBase, status: 'completed', progress: 1, resultId: 'proposal-1',
        result: { proposal_id: 'proposal-1', trace: ['provider:test'] }
      }),
      jsonResponse({
        id: 'proposal-1', document_id: 'doc-1', base_revision_id: 'revision-1',
        base_hash: 'hash-1', mode: 'polish', selection_start: 0, selection_end: 2,
        original_text: '初稿', replacement: '研究初稿', citations: [], status: 'pending',
        created_at: '2026-07-21T02:00:00.000Z'
      })
    );
    const api = createV2ApiClient({ fetcher, jobPollIntervalMs: 0 });

    await expect(api.createAIEdit(input)).resolves.toMatchObject({
      id: 'proposal-1', replacement: '研究初稿', trace: ['provider:test']
    });
    expect(mock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/ai-edits',
      '/api/v1/jobs/job-ai-1',
      '/api/v1/jobs/job-ai-1',
      '/api/v1/ai-edits/proposal-1'
    ]);
  });

  it('surfaces stale_revision from a failed durable AI job', async () => {
    const timestamp = '2026-07-21T02:00:00.000Z';
    const { fetcher } = queuedFetcher(
      jsonResponse({
        id: 'job-stale', kind: 'ai_edit', status: 'queued', progress: 0,
        created_at: timestamp, updated_at: timestamp
      }, { status: 202 }),
      jsonResponse({
        id: 'job-stale', kind: 'ai_edit', status: 'failed', progress: 0,
        error: 'stale_revision', created_at: timestamp, updated_at: timestamp
      })
    );
    const api = createV2ApiClient({ fetcher, jobPollIntervalMs: 0 });

    const error = await api.createAIEdit(input).catch((caught: unknown) => caught);
    expect(error).toMatchObject({ status: 409, code: 'stale_revision' });
    expect(isStaleRevisionError(error)).toBe(true);
  });

  it('only falls back to the persistence endpoint for an explicit replacement', async () => {
    const { mock, fetcher } = queuedFetcher(
      jsonResponse({ error: 'not_found', message: 'route not found' }, { status: 404 }),
      jsonResponse({
        id: 'proposal-fallback',
        document_id: 'doc-1',
        base_revision_id: 'revision-1',
        base_hash: 'hash-1',
        mode: 'polish',
        selection_start: 0,
        selection_end: 2,
        original_text: '初稿',
        replacement: '显式替换',
        citations: [],
        status: 'pending',
        created_at: '2026-07-21T02:00:00.000Z'
      }, { status: 201 })
    );
    const api = createV2ApiClient({ fetcher });

    await expect(api.createAIEdit({ ...input, replacement: '显式替换' })).resolves.toMatchObject({
      id: 'proposal-fallback',
      replacement: '显式替换'
    });
    const fallbackCall = mock.mock.calls[1];
    const url = fallbackCall[0];
    const init = fallbackCall[1]!;
    expect(url).toBe('/api/v1/documents/doc-1/ai-edits');
    expect(JSON.parse(String(init.body))).toEqual({
      base_revision_id: 'revision-1',
      base_hash: 'hash-1',
      selection: { start: 0, end: 2, text: '初稿' },
      mode: 'polish',
      replacement: '显式替换',
      instruction: '更学术'
    });
  });

  it('does not fabricate a no-op proposal when the model-backed route is missing', async () => {
    const { mock, fetcher } = queuedFetcher(
      jsonResponse({ error: 'not_found', message: 'route not found' }, { status: 404 })
    );
    const api = createV2ApiClient({ fetcher });

    const error = await api.createAIEdit(input).catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(V2ApiError);
    expect(error).toMatchObject({ status: 404, code: 'ai_edit_unavailable' });
    expect(mock).toHaveBeenCalledTimes(1);
  });

  it('unwraps accepted documents and preserves stale_revision conflicts', async () => {
    const success = queuedFetcher(
      jsonResponse(wireDocument(), { headers: { ETag: '"1-hash-1"' } }),
      jsonResponse(
        {
          proposal: { id: 'proposal-1', status: 'accepted' },
          document: wireDocument(2, '研究初稿')
        },
        { headers: { ETag: '"2-hash-2"' } }
      )
    );
    const successApi = createV2ApiClient({ fetcher: success.fetcher });
    const document = await successApi.getDocument('doc-1');
    await expect(successApi.acceptAIEdit(
      'doc-1', 'proposal-1', document.revisionId, ['change-2']
    )).resolves.toMatchObject({
      content: '研究初稿',
      revisionId: 'revision-2',
      etag: '"2-hash-2"'
    });
    const acceptInit = success.mock.mock.calls[1][1]!;
    expect(new Headers(acceptInit.headers).get('if-match')).toBe('"1-hash-1"');
    expect(JSON.parse(String(acceptInit.body))).toEqual({ change_ids: ['change-2'] });

    const stale = queuedFetcher(
      jsonResponse(wireDocument(), { headers: { ETag: '"1-hash-1"' } }),
      jsonResponse({ error: 'stale_revision', message: 'stale_revision' }, { status: 409 })
    );
    const staleApi = createV2ApiClient({ fetcher: stale.fetcher });
    const staleDocument = await staleApi.getDocument('doc-1');
    const staleError = await staleApi
      .acceptAIEdit('doc-1', 'proposal-1', staleDocument.revisionId)
      .catch((caught: unknown) => caught);
    expect(staleError).toMatchObject({ status: 409, code: 'stale_revision' });
    expect(isStaleRevisionError(staleError)).toBe(true);
  });

  it('normalizes server-owned change blocks and sends If-Match for undo and history restore', async () => {
    const { mock, fetcher } = queuedFetcher(
      jsonResponse({
        id: 'proposal-1', document_id: 'doc-1', base_revision_id: 'revision-1',
        base_hash: 'hash-1', mode: 'polish', selection_start: 0, selection_end: 2,
        original_text: '初稿', replacement: '研究初稿', citations: [], status: 'pending',
        change_blocks: [{
          id: 'change-1', from: 0, to: 2, original_text: '初稿',
          replacement: '研究初稿', citation_ids: ['citation-1']
        }],
        created_at: '2026-07-21T02:00:00.000Z'
      }),
      jsonResponse({
        proposal: { id: 'proposal-1', status: 'undone' },
        document: wireDocument(3, '初稿')
      }, { headers: { ETag: '"3-hash-3"' } }),
      jsonResponse(wireDocument(4, '历史正文'), { headers: { ETag: '"4-hash-4"' } })
    );
    const api = createV2ApiClient({ fetcher });

    await expect(api.getAIEdit('proposal-1')).resolves.toMatchObject({
      changeBlocks: [{
        id: 'change-1', from: 0, to: 2, originalText: '初稿',
        replacement: '研究初稿', citationIds: ['citation-1']
      }]
    });
    await expect(api.undoAIEdit('doc-1', 'proposal-1', 'revision-2')).resolves.toMatchObject({
      revisionId: 'revision-3', content: '初稿'
    });
    await expect(api.restoreDocumentRevision('doc-1', 'revision-1', 'revision-3')).resolves.toMatchObject({
      revisionId: 'revision-4', content: '历史正文'
    });

    expect(mock.mock.calls[1][0]).toBe('/api/v1/ai-edits/proposal-1/undo');
    expect(new Headers(mock.mock.calls[1][1]?.headers).get('if-match')).toBe('"revision-2"');
    expect(mock.mock.calls[2][0]).toBe('/api/v1/documents/doc-1/revisions/revision-1/restore');
    expect(new Headers(mock.mock.calls[2][1]?.headers).get('if-match')).toBe('"3-hash-3"');
  });
});

describe('ResearchApp v2 durable source and Page Chat jobs', () => {
  const timestamp = '2026-07-21T03:00:00.000Z';

  it('requests one exact bounded source version preview and normalizes its contract', async () => {
    const { mock, fetcher } = queuedFetcher(jsonResponse({
      sourceId: 'source/1', sourceVersionId: 'version/1', knowledgeBaseId: 'kb-1',
      versionNumber: 1, filename: 'evidence.pdf', mediaType: 'application/pdf',
      fingerprint: 'a'.repeat(64), textHash: 'b'.repeat(64), page: 2, pageCount: 4,
      offset: 0, limit: 8000, truncated: false, text: '<script>plain evidence</script>',
      isCurrent: false, sourceDeleted: true
    }));
    const api = createV2ApiClient({ fetcher });

    await expect(api.previewKnowledgeSourceVersion('source/1', 'version/1', {
      page: 2, limit: 8000
    })).resolves.toMatchObject({
      sourceId: 'source/1', sourceVersionId: 'version/1', page: 2, pageCount: 4,
      text: '<script>plain evidence</script>', isCurrent: false, sourceDeleted: true
    });
    expect(mock.mock.calls[0][0]).toBe(
      '/api/v1/knowledge-sources/source%2F1/versions/version%2F1/preview?page=2&limit=8000'
    );
  });

  it('uploads a source with its optional logical folder as multipart metadata', async () => {
    const { mock, fetcher } = queuedFetcher(jsonResponse({
      id: 'source-1', knowledgeBaseId: 'kb-1', filename: '实验/2026/evidence.md',
      logicalPath: '实验/2026/evidence.md', mediaType: 'text/markdown', size: 8,
      versionId: 'source-version-1', fingerprint: 'a'.repeat(64), status: 'uploaded',
      revision: 1, updatedAt: timestamp
    }, { status: 201 }));
    const api = createV2ApiClient({ fetcher });
    const file = new File(['evidence'], 'evidence.md', { type: 'text/markdown' });

    await expect(api.uploadKnowledgeSource('kb-1', file, 3, '实验/2026')).resolves.toMatchObject({
      logicalPath: '实验/2026/evidence.md'
    });
    expect(new Headers(mock.mock.calls[0][1]?.headers).get('if-match')).toBe('"3"');
    const body = mock.mock.calls[0][1]?.body as FormData;
    expect(body.get('file')).toBe(file);
    expect(body.get('logicalFolder')).toBe('实验/2026');
  });

  it('sends If-Match for replacement and reloads the source only after completion', async () => {
    const { mock, fetcher } = queuedFetcher(
      jsonResponse({
        id: 'replace-job', kind: 'knowledge_parse', status: 'queued', progress: 0,
        created_at: timestamp, updated_at: timestamp
      }, { status: 202 }),
      jsonResponse({
        id: 'replace-job', kind: 'knowledge_parse', status: 'completed', progress: 1,
        resultId: 'source-version-2', created_at: timestamp, updated_at: timestamp
      }),
      jsonResponse([{
        id: 'source-1', knowledgeBaseId: 'kb-1', filename: 'new.md', mediaType: 'text/markdown',
        size: 3, versionId: 'source-version-2', fingerprint: 'b'.repeat(64), status: 'ready',
        revision: 6, updatedAt: timestamp
      }])
    );
    const api = createV2ApiClient({ fetcher, jobPollIntervalMs: 0 });
    const file = new File(['new'], 'new.md', { type: 'text/markdown' });

    await expect(api.replaceKnowledgeSource('kb-1', 'source-1', file, 5)).resolves.toMatchObject({
      versionId: 'source-version-2', revision: 6
    });
    expect(new Headers(mock.mock.calls[0][1]?.headers).get('if-match')).toBe('"5"');
    expect((mock.mock.calls[0][1]?.body as FormData).has('logicalFolder')).toBe(false);
    expect(mock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/knowledge-bases/kb-1/sources/source-1',
      '/api/v1/jobs/replace-job',
      '/api/v1/knowledge-bases/kb-1/sources'
    ]);
  });

  it('waits for Page Chat, sends explicit sources and loads the persisted assistant message', async () => {
    const { mock, fetcher } = queuedFetcher(
      jsonResponse({
        id: 'chat-job', kind: 'page_chat', status: 'queued', progress: 0,
        userMessage: { id: 'user-1', role: 'user', content: '问题', citations: [], createdAt: timestamp },
        created_at: timestamp, updated_at: timestamp
      }, { status: 202 }),
      jsonResponse({
        id: 'chat-job', kind: 'page_chat', status: 'completed', progress: 1,
        resultId: 'assistant-1', created_at: timestamp, updated_at: timestamp
      }),
      jsonResponse({
        id: 'assistant-1', role: 'assistant', content: '回答', citations: [], createdAt: timestamp
      })
    );
    const api = createV2ApiClient({ fetcher, jobPollIntervalMs: 0 });

    const source = {
      kind: 'knowledge_source' as const, id: 'source-1', title: '固定证据',
      version: 'version-1', fingerprint: 'a'.repeat(64)
    };
    await expect(api.chatWithBookPage('book-1', 'page-1', '问题', [source])).resolves.toMatchObject({
      id: 'assistant-1', role: 'assistant', content: '回答'
    });
    expect(JSON.parse(String(mock.mock.calls[0][1]?.body))).toEqual({
      message: '问题', sourceRefs: [source]
    });
  });
});

describe('ResearchApp v2 API job event stream', () => {
  it('consumes stage, tool, citation and completed frames without polling', async () => {
    const running = wireJob('running');
    const completed = wireJob('completed', { resultId: 'index-version-1' });
    const { mock, fetcher } = queuedFetcher(sseResponse(
      { event: 'stage', data: running },
      { event: 'tool', data: { ...running, tool: { kind: 'provider', name: 'local' } } },
      { event: 'citation', data: { ...running, citation: { id: 'citation-1' } } },
      { event: 'completed', data: completed }
    ));
    const updates: string[] = [];
    const api = createV2ApiClient({ fetcher, jobEvents: true });

    await expect(api.waitForJob('stream-job', (job) => updates.push(job.status))).resolves.toMatchObject({
      id: 'stream-job', status: 'completed', resultId: 'index-version-1'
    });
    expect(mock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/jobs/stream-job/events'
    ]);
    expect(new Headers(mock.mock.calls[0][1]?.headers).get('accept')).toBe('text/event-stream');
    expect(updates).toEqual(['running', 'running', 'running', 'completed']);
  });

  it('falls back to polling after a clean SSE disconnect', async () => {
    const { mock, fetcher } = queuedFetcher(
      sseResponse({ event: 'stage', data: wireJob('running') }),
      jsonResponse(wireJob('completed'))
    );
    const api = createV2ApiClient({ fetcher, jobEvents: true, jobPollIntervalMs: 0 });

    await expect(api.waitForJob('stream-job')).resolves.toMatchObject({ status: 'completed' });
    expect(mock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/jobs/stream-job/events',
      '/api/v1/jobs/stream-job'
    ]);
  });

  it('falls back when the runtime does not provide an event-stream response', async () => {
    const { mock, fetcher } = queuedFetcher(
      jsonResponse({ message: 'stream transport unavailable' }),
      jsonResponse(wireJob('completed'))
    );
    const api = createV2ApiClient({ fetcher, jobEvents: true, jobPollIntervalMs: 0 });

    await expect(api.waitForJob('stream-job')).resolves.toMatchObject({ status: 'completed' });
    expect(mock.mock.calls.map((call) => call[0])).toEqual([
      '/api/v1/jobs/stream-job/events',
      '/api/v1/jobs/stream-job'
    ]);
  });

  it('surfaces a streamed cancellation as the stable job_cancelled error', async () => {
    const { fetcher } = queuedFetcher(sseResponse({
      event: 'cancelled', data: wireJob('cancelled', { progress: 0, stage: 'cancelled' })
    }));
    const api = createV2ApiClient({ fetcher, jobEvents: true });

    await expect(api.waitForJob('stream-job')).rejects.toMatchObject({
      status: 409, code: 'job_cancelled'
    });
  });

  it('surfaces a streamed failure without starting a second polling loop', async () => {
    const { mock, fetcher } = queuedFetcher(sseResponse({
      event: 'failed', data: wireJob('failed', { progress: 0, error: 'index_write_failed' })
    }));
    const api = createV2ApiClient({ fetcher, jobEvents: true });

    await expect(api.waitForJob('stream-job')).rejects.toMatchObject({
      status: 500, code: 'job_failed', detail: { error: 'index_write_failed' }
    });
    expect(mock).toHaveBeenCalledTimes(1);
  });

  it('reports a bounded timeout with the last durable polling snapshot', async () => {
    const now = vi.spyOn(Date, 'now').mockReturnValueOnce(0).mockReturnValue(1001);
    const { fetcher } = queuedFetcher(jsonResponse(wireJob('running')));
    const api = createV2ApiClient({ fetcher, jobEvents: false, jobTimeoutMs: 1000 });

    await expect(api.waitForJob('stream-job')).rejects.toMatchObject({
      status: 408, code: 'job_wait_timeout', detail: { id: 'stream-job', status: 'running' }
    });
    now.mockRestore();
  });
});

describe('ResearchApp v2 API runtime metadata', () => {
  it('updates complete model metadata and keeps secret writes on the write-only endpoint', async () => {
    const profile = {
      id: 'ollama',
      name: 'Local research model',
      provider: 'ollama',
      base_url: 'http://127.0.0.1:11434/v1',
      model: 'qwen3',
      embedding_model: 'nomic-embed-text',
      enabled: true,
      ready: true,
      etag: '"profile-v1"',
      connection_status: 'ready',
      secret: { configured: false, source: 'none' }
    };
    const { mock, fetcher } = queuedFetcher(
      jsonResponse(profile),
      jsonResponse({ id: 'ollama', etag: '"profile-v2"', secret: { configured: true, source: 'keyring' } }),
      jsonResponse({ id: 'ollama', etag: '"profile-v3"', secret: { configured: false, source: 'none' } }),
      jsonResponse({
        profileId: 'ollama', status: 'ready', configured: true, reachable: true,
        chat: { status: 'ready' }, embedding: { status: 'ready', configured: true },
        checkedAt: '2026-07-22T12:00:00.000Z', latencyMs: 8,
        detail: '模型端点可达。', etag: '"profile-v3"'
      })
    );
    const api = createV2ApiClient({ fetcher });

    await expect(api.updateModelProfile('ollama', {
      name: 'Local research model',
      provider: 'ollama',
      baseUrl: 'http://127.0.0.1:11434/v1',
      model: 'qwen3',
      embeddingModel: 'nomic-embed-text',
      enabled: true
    }, '"profile-v0"')).resolves.toMatchObject({
      id: 'ollama',
      embeddingModel: 'nomic-embed-text',
      enabled: true,
      ready: true,
      etag: '"profile-v1"',
      connectionStatus: 'ready',
      secretConfigured: false
    });
    await expect(api.writeModelProfileSecret('ollama', 'write-only-secret', '"profile-v1"')).resolves.toEqual({
      configured: true,
      source: 'keyring',
      etag: '"profile-v2"'
    });
    await expect(api.deleteModelProfileSecret('ollama', '"profile-v2"')).resolves.toEqual({
      configured: false,
      source: 'none',
      etag: '"profile-v3"'
    });
    await expect(api.probeModelProfile('ollama', '"profile-v3"')).resolves.toMatchObject({
      profileId: 'ollama', status: 'ready', chatStatus: 'ready', embeddingStatus: 'ready',
      latencyMs: 8, etag: '"profile-v3"'
    });

    expect(mock.mock.calls[0][0]).toBe('/api/v1/model-profiles/ollama');
    expect(JSON.parse(String(mock.mock.calls[0][1]?.body))).toEqual({
      name: 'Local research model',
      provider: 'ollama',
      base_url: 'http://127.0.0.1:11434/v1',
      model: 'qwen3',
      embedding_model: 'nomic-embed-text',
      enabled: true
    });
    expect(new Headers(mock.mock.calls[0][1]?.headers).get('if-match')).toBe('"profile-v0"');
    expect(JSON.parse(String(mock.mock.calls[1][1]?.body))).toEqual({ api_key: 'write-only-secret' });
    expect(new Headers(mock.mock.calls[1][1]?.headers).get('if-match')).toBe('"profile-v1"');
    expect(mock.mock.calls[2][1]?.method).toBe('DELETE');
    expect(mock.mock.calls[2][1]?.body).toBeUndefined();
    expect(new Headers(mock.mock.calls[2][1]?.headers).get('if-match')).toBe('"profile-v2"');
    expect(mock.mock.calls[3][0]).toBe('/api/v1/model-profiles/ollama/probe');
    expect(new Headers(mock.mock.calls[3][1]?.headers).get('if-match')).toBe('"profile-v3"');
  });

  it('configures and diagnoses Web search without returning its secret', async () => {
    const webConfig = (overrides: Record<string, unknown> = {}) => ({
      provider: 'tavily',
      baseUrl: 'https://api.tavily.com',
      enabled: true,
      revision: 2,
      updatedAt: '2026-07-30T12:00:00.000Z',
      secret: { configured: false, source: 'none' },
      status: 'needs_key',
      ready: false,
      etag: '"web-v2"',
      ...overrides
    });
    const { mock, fetcher } = queuedFetcher(
      jsonResponse(webConfig({ enabled: false, revision: 0, status: 'disabled', etag: '"web-v0"' })),
      jsonResponse(webConfig()),
      jsonResponse(webConfig({
        revision: 3, secret: { configured: true, source: 'keyring' },
        status: 'configured', etag: '"web-v3"'
      })),
      jsonResponse(webConfig({ revision: 4, etag: '"web-v4"' })),
      jsonResponse(webConfig({
        revision: 4, secret: { configured: true, source: 'keyring' },
        status: 'ready', ready: true, etag: '"web-v4"',
        lastProbe: {
          status: 'ready', reachable: true,
          checkedAt: '2026-07-30T12:01:00.000Z', latencyMs: 7,
          detail: 'Web search endpoint is ready.'
        }
      }))
    );
    const api = createV2ApiClient({ fetcher });

    await expect(api.getWebSearchConfig()).resolves.toMatchObject({
      enabled: false, status: 'disabled', etag: '"web-v0"'
    });
    await expect(api.updateWebSearchConfig({
      provider: 'tavily', baseUrl: 'https://api.tavily.com', enabled: true
    }, '"web-v0"')).resolves.toMatchObject({ status: 'needs_key', revision: 2 });
    await expect(api.writeWebSearchSecret('write-only-web-key', '"web-v2"')).resolves.toMatchObject({
      secretConfigured: true, secretSource: 'keyring', status: 'configured'
    });
    await expect(api.deleteWebSearchSecret('"web-v3"')).resolves.toMatchObject({
      secretConfigured: false, etag: '"web-v4"'
    });
    await expect(api.probeWebSearch('"web-v4"')).resolves.toMatchObject({
      ready: true, lastProbe: { status: 'ready', latencyMs: 7 }
    });

    expect(mock.mock.calls[0][0]).toBe('/api/v1/web-search/config');
    expect(JSON.parse(String(mock.mock.calls[1][1]?.body))).toEqual({
      provider: 'tavily', base_url: 'https://api.tavily.com', enabled: true
    });
    expect(new Headers(mock.mock.calls[1][1]?.headers).get('if-match')).toBe('"web-v0"');
    expect(JSON.parse(String(mock.mock.calls[2][1]?.body))).toEqual({
      api_key: 'write-only-web-key'
    });
    expect(mock.mock.calls[3][1]?.method).toBe('DELETE');
    expect(new Headers(mock.mock.calls[4][1]?.headers).get('if-match')).toBe('"web-v4"');
  });

  it('sends state ETags when rejecting proposals and cancelling jobs', async () => {
    const { mock, fetcher } = queuedFetcher(
      jsonResponse({ status: 'rejected' }),
      jsonResponse({
        id: 'job-1', kind: 'book_compile', status: 'cancelled', progress: 0,
        stage: 'cancelled', etag: '"job-v2"',
        createdAt: '2026-07-30T12:00:00.000Z',
        updatedAt: '2026-07-30T12:00:01.000Z'
      })
    );
    const api = createV2ApiClient({ fetcher });

    await api.rejectAIEdit('doc-1', 'proposal-1', '"proposal-v1"');
    await expect(api.cancelJob('job-1', '"job-v1"')).resolves.toMatchObject({
      status: 'cancelled', etag: '"job-v2"'
    });

    expect(new Headers(mock.mock.calls[0][1]?.headers).get('if-match')).toBe(
      '"proposal-v1"'
    );
    expect(new Headers(mock.mock.calls[1][1]?.headers).get('if-match')).toBe('"job-v1"');
  });

  it('flattens capability groups and normalizes model profiles and jobs', async () => {
    const { mock, fetcher } = queuedFetcher(
      jsonResponse({
        backend: { status: 'ready', sqlite: true, persisted_jobs: true },
        deeptutor: { status: 'vendored', commit: 'b728354' },
        providers: { openai_compatible: 'needs_key', ollama: 'disabled' },
        rag: { bm25: 'ready', llama_index: 'not_installed' }
      }),
      jsonResponse([
        {
          id: 'openai',
          name: 'OpenAI-compatible',
          provider: 'openai_compatible',
          base_url: 'https://api.openai.com/v1',
          model: 'gpt-4.1',
          embedding_model: 'text-embedding-3-small',
          enabled: 0,
          ready: false,
          etag: '"profile-openai"',
          connection_status: 'disabled',
          secret: { configured: true, source: 'keyring' },
          created_at: '2026-07-21T00:00:00.000Z',
          updated_at: '2026-07-21T00:00:00.000Z'
        }
      ]),
      jsonResponse({
        id: 'job-1',
        kind: 'index',
        status: 'completed',
        payload: { source_id: 'source-1', stage: 'indexing' },
        result: { id: 'index-1', message: '完成' },
        progress: 1,
        error: null,
        created_at: '2026-07-21T00:00:00.000Z',
        updated_at: '2026-07-21T00:01:00.000Z'
      })
    );
    const api = createV2ApiClient({ fetcher });

    await expect(api.getCapabilities()).resolves.toEqual(expect.arrayContaining([
      expect.objectContaining({ id: 'backend', category: 'runtime', status: 'ready' }),
      expect.objectContaining({ id: 'deeptutor', status: 'ready', detail: 'upstream b728354' }),
      expect.objectContaining({ id: 'openai_compatible', category: 'model', status: 'needs_key' }),
      expect.objectContaining({ id: 'llama_index', category: 'retrieval', status: 'not_installed' })
    ]));
    expect(mock.mock.calls[0][0]).toBe('/api/v1/capabilities');
    expect(new Headers(mock.mock.calls[0][1]?.headers).get('accept')).toBe('application/json');

    await expect(api.listModelProfiles()).resolves.toEqual([
      expect.objectContaining({
        id: 'openai',
        provider: 'openai_compatible',
        baseUrl: 'https://api.openai.com/v1',
        embeddingModel: 'text-embedding-3-small',
        secretConfigured: true,
        secretSource: 'keyring',
        ready: false,
        etag: '"profile-openai"',
        connectionStatus: 'disabled'
      })
    ]);
    await expect(api.getJob('job-1')).resolves.toMatchObject({
      id: 'job-1',
      status: 'completed',
      progress: 1,
      stage: 'indexing',
      message: '完成',
      resultId: 'index-1',
      createdAt: '2026-07-21T00:00:00.000Z',
      updatedAt: '2026-07-21T00:01:00.000Z'
    });
  });

  it('preserves v2 error details for generated-contract requests', async () => {
    const detail = {
      code: 'capabilities_unavailable',
      message: '能力检测暂不可用',
      retry_after: 5
    };
    const { fetcher } = queuedFetcher(jsonResponse({ detail }, { status: 503 }));
    const api = createV2ApiClient({ fetcher });

    const error = await api.getCapabilities().catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(V2ApiError);
    expect(error).toMatchObject({
      status: 503,
      code: 'capabilities_unavailable',
      message: '能力检测暂不可用',
      detail
    });
  });

  it('forwards AbortSignal through the generated-contract transport', async () => {
    const controller = new AbortController();
    const fetcher = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      expect(input).toBe('/api/v1/capabilities');
      expect(init?.signal?.aborted).toBe(false);
      controller.abort();
      expect(init?.signal?.aborted).toBe(true);
      throw init?.signal?.reason;
    }) as unknown as typeof fetch;
    const api = createV2ApiClient({ fetcher });

    await expect(api.getCapabilities(controller.signal)).rejects.toMatchObject({
      name: 'AbortError'
    });
  });
});
