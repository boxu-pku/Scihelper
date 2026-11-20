import { useEffect } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type {
  AIEditProposal,
  AIEditRequest,
  AssetRef,
  TextSelection,
  WritingDocument
} from '../../lib/v2';
import { readWritingDraft, removeWritingDraft, sha256 } from '../../lib/v2';
import {
  WritingWorkspace,
  safeExternalCitationUrl,
  type MarkdownEditorAdapterProps
} from './WritingWorkspace';
import { createMockV2Api } from './__tests__/mockV2Api';
import v2Styles from './v2.css?raw';

afterEach(async () => {
  cleanup();
  await removeWritingDraft('doc-1');
});

const originalContent = '原始研究结论';

function relativeLuminance(hex: string) {
  const channels = hex.match(/[0-9a-f]{2}/gi)?.map((channel) => Number.parseInt(channel, 16) / 255) ?? [];
  const linear = channels.map((channel) => channel <= 0.04045
    ? channel / 12.92
    : ((channel + 0.055) / 1.055) ** 2.4);
  return 0.2126 * (linear[0] ?? 0) + 0.7152 * (linear[1] ?? 0) + 0.0722 * (linear[2] ?? 0);
}

function contrastRatio(foreground: string, background: string) {
  const foregroundLuminance = relativeLuminance(foreground);
  const backgroundLuminance = relativeLuminance(background);
  return (Math.max(foregroundLuminance, backgroundLuminance) + 0.05)
    / (Math.min(foregroundLuminance, backgroundLuminance) + 0.05);
}

function TestEditor({ value, onChange, onSelectionChange, ariaLabel }: MarkdownEditorAdapterProps) {
  useEffect(() => {
    onSelectionChange({ from: 0, to: value.length, text: value });
  }, [onSelectionChange, value]);
  return <textarea aria-label={ariaLabel} value={value} onChange={(event) => onChange(event.target.value)} />;
}

async function documentFixture(content = originalContent): Promise<WritingDocument> {
  return {
    id: 'doc-1',
    title: '测试文稿',
    excerpt: content,
    revisionId: 'rev-1',
    revision: 1,
    contentHash: await sha256(content),
    content,
    assets: [],
    createdAt: '2026-07-21T00:00:00.000Z',
    updatedAt: '2026-07-21T00:00:00.000Z'
  };
}

function proposalFor(input: AIEditRequest, replacement = '更严谨的研究结论'): AIEditProposal {
  return {
    id: 'proposal-1',
    documentId: input.documentId,
    status: 'proposed',
    mode: input.mode,
    baseRevisionId: input.baseRevisionId,
    baseHash: input.baseHash,
    selection: input.selection,
    replacement,
    changeBlocks: [{
      id: 'change-1',
      from: input.selection.from,
      to: input.selection.to,
      originalText: input.selection.text,
      replacement,
      citationIds: []
    }],
    citations: [],
    trace: ['selection', 'model'],
    createdAt: '2026-07-21T00:00:01.000Z',
    etag: '"proposal-v1"'
  };
}

async function renderWorkspace(overrides: Parameters<typeof createMockV2Api>[0]) {
  const document = await documentFixture();
  const api = createMockV2Api({
    listDocuments: async () => [document],
    getDocument: async () => document,
    listModelProfiles: async () => [{
      id: 'model-1', name: 'Local model', provider: 'ollama', model: 'test', ready: true,
      etag: '"profile-test"', connectionStatus: 'ready'
    }],
    listKnowledgeBases: async () => [],
    saveDocument: async () => document,
    ...overrides
  });
  render(<WritingWorkspace api={api} Editor={TestEditor} initialDocumentId={document.id} />);
  await screen.findByDisplayValue(originalContent);
  await waitFor(() => expect((screen.getByLabelText('模型') as HTMLSelectElement).value).toBe('model-1'));
  return { api, document };
}

describe('WritingWorkspace AI proposals', () => {
  it('keeps warning text AA-safe on paper and forces CodeMirror onto theme surfaces', () => {
    expect(contrastRatio('#795608', '#f6f0e2')).toBeGreaterThanOrEqual(4.5);
    expect(v2Styles).toContain('--v2-warning: var(--ra-warning-text, #795608);');
    expect(v2Styles).toContain('.v2-editor-pane .cm-editor.cm-editor { background-color: var(--v2-card); color: var(--v2-fg); }');
    expect(v2Styles).toContain('.v2-editor-pane .cm-editor.cm-editor .cm-activeLine,');
  });

  it('resets editor and preview scroll to the top after opening another document', async () => {
    const first = await documentFixture('文档一正文');
    const second: WritingDocument = {
      ...first,
      id: 'doc-2',
      title: '第二篇文稿',
      excerpt: '文档二正文',
      revisionId: 'rev-2',
      content: '文档二正文'
    };

    // 用带 .cm-scroller 的假编辑器复现 CodeMirror 的滚动容器。切换文档时组件因 key
    // 重建，新实例的滚动容器应为全新的（scrollTop=0）；预览容器不重建，由归零 effect 复位。
    const ScrollerEditor = ({ value, onChange, ariaLabel }: MarkdownEditorAdapterProps) => (
      <div className="cm-scroller" data-testid="editor-scroller">
        <textarea aria-label={ariaLabel} value={value} onChange={(event) => onChange(event.target.value)} />
      </div>
    );

    const api = createMockV2Api({
      listDocuments: async () => [first, second],
      getDocument: async (id: string) => (id === second.id ? second : first),
      listModelProfiles: async () => [{
        id: 'model-1', name: 'Local model', provider: 'ollama', model: 'test', ready: true,
        etag: '"profile-test"', connectionStatus: 'ready'
      }]
    });
    render(<WritingWorkspace api={api} Editor={ScrollerEditor} initialDocumentId={first.id} />);
    await screen.findByDisplayValue('文档一正文');

    const firstScroller = screen.getByTestId('editor-scroller');
    const preview = document.getElementById('v2-writing-preview') as HTMLElement;
    firstScroller.scrollTop = 420;
    preview.scrollTop = 320;
    expect(firstScroller.scrollTop).toBe(420);
    expect(preview.scrollTop).toBe(320);

    fireEvent.click(screen.getByRole('button', { name: /第二篇文稿/ }));
    await screen.findByDisplayValue('文档二正文');
    await waitFor(() => {
      // 编辑器因 key 重建，拿到的是全新 DOM，天然位于顶部
      const newScroller = screen.getByTestId('editor-scroller');
      expect(newScroller).not.toBe(firstScroller);
      expect(newScroller.scrollTop).toBe(0);
      // 预览区不重建，靠归零 effect 复位
      expect(preview.scrollTop).toBe(0);
    });
  });

  it('uses roving focus and automatic activation for the compact writing tabs', async () => {
    await renderWorkspace({});

    expect(await screen.findByRole('region', { name: '研究方向绑定' })).toBeTruthy();
    const tabs = screen.getAllByRole('tab', { hidden: true });
    expect(tabs.map((tab) => tab.getAttribute('tabindex'))).toEqual(['0', '-1', '-1']);
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
    expect(tabs[0].getAttribute('aria-controls')).toBe('v2-writing-editor');
    expect(document.getElementById('v2-writing-editor')?.getAttribute('aria-labelledby')).toBe(tabs[0].id);
    tabs[0].focus();

    fireEvent.keyDown(tabs[0], { key: 'ArrowRight' });
    expect(document.activeElement).toBe(tabs[1]);
    expect(tabs[1].getAttribute('aria-selected')).toBe('true');
    expect(tabs.map((tab) => tab.getAttribute('tabindex'))).toEqual(['-1', '0', '-1']);
    expect(document.getElementById('v2-writing-preview')?.getAttribute('aria-labelledby')).toBe(tabs[1].id);

    fireEvent.keyDown(tabs[1], { key: 'End' });
    expect(document.activeElement).toBe(tabs[2]);
    expect(tabs[2].getAttribute('aria-selected')).toBe('true');
    expect(document.getElementById('v2-writing-ai')?.getAttribute('aria-labelledby')).toBe(tabs[2].id);

    fireEvent.keyDown(tabs[2], { key: 'Home' });
    expect(document.activeElement).toBe(tabs[0]);
    fireEvent.keyDown(tabs[0], { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(tabs[2]);
    expect(tabs[2].getAttribute('aria-selected')).toBe('true');
  });

  it('persists an explicitly selected research record before AI can use the new source revision', async () => {
    const source: AssetRef = {
      kind: 'entry',
      id: 'entry-1',
      title: '方向 A 的实验记录',
      version: '3',
      fingerprint: 'a'.repeat(64)
    };
    const initial = await documentFixture();
    const saved: WritingDocument = {
      ...initial,
      revisionId: 'rev-2',
      revision: 2,
      assets: [source],
      updatedAt: '2026-07-21T00:01:00.000Z'
    };
    const saveDocument = vi.fn(async () => saved);
    const createAIEdit = vi.fn(async (input: AIEditRequest) => proposalFor(input));
    const api = createMockV2Api({
      listDocuments: async () => [initial],
      getDocument: async () => initial,
      listModelProfiles: async () => [{
        id: 'model-1', name: 'Local model', provider: 'ollama', model: 'test', ready: true,
        etag: '"profile-test"', connectionStatus: 'ready'
      }],
      listKnowledgeBases: async () => [],
      saveDocument,
      createAIEdit
    });
    render(
      <WritingWorkspace
        api={api}
        Editor={TestEditor}
        initialDocumentId={initial.id}
        availableAssets={[source]}
      />
    );
    await screen.findByDisplayValue(originalContent);
    await waitFor(() => expect((screen.getByLabelText('模型') as HTMLSelectElement).value).toBe('model-1'));

    fireEvent.click(screen.getByText('研究资料'));
    fireEvent.click(screen.getByRole('checkbox', { name: /方向 A 的实验记录/ }));
    expect((screen.getByRole('button', { name: '生成提案' }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: '保存来源版本' }));
    await waitFor(() => expect(saveDocument).toHaveBeenCalledWith(
      'doc-1',
      expect.objectContaining({
        title: '测试文稿',
        content: originalContent,
        assets: [source],
        label: '更新写作来源'
      }),
      'rev-1'
    ));
    expect(await screen.findByText(/已固定 1 个写作来源/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '生成提案' }));
    await waitFor(() => expect(createAIEdit).toHaveBeenCalledWith(expect.objectContaining({
      documentId: 'doc-1',
      baseRevisionId: 'rev-2'
    })));
  });

  it('shows a diff, rejects without changing content, then accepts and can undo the reviewed proposal', async () => {
    const createAIEdit = vi.fn(async (input: AIEditRequest) => proposalFor(input));
    const rejectAIEdit = vi.fn(async () => undefined);
    const acceptedDocument = await documentFixture('更严谨的研究结论');
    acceptedDocument.revisionId = 'rev-2';
    acceptedDocument.revision = 2;
    acceptedDocument.contentHash = await sha256(acceptedDocument.content);
    const acceptAIEdit = vi.fn(async () => acceptedDocument);
    const undoneDocument = await documentFixture();
    undoneDocument.revisionId = 'rev-3';
    undoneDocument.revision = 3;
    const undoAIEdit = vi.fn(async () => undoneDocument);

    await renderWorkspace({ createAIEdit, rejectAIEdit, acceptAIEdit, undoAIEdit });
    fireEvent.click(screen.getByRole('button', { name: '生成提案' }));
    await screen.findByText('待审阅差异');
    expect(Array.from(document.querySelectorAll('.v2-diff .is-removed')).map((node) => node.textContent).join('')).toBe('原始');
    expect(Array.from(document.querySelectorAll('.v2-diff .is-added')).map((node) => node.textContent).join('')).toBe('更严谨的');
    expect(document.querySelector('.v2-diff')?.textContent).toContain('研究结论');

    fireEvent.click(screen.getByRole('button', { name: '全部拒绝' }));
    await waitFor(() => expect(rejectAIEdit).toHaveBeenCalledWith(
      'doc-1', 'proposal-1', '"proposal-v1"'
    ));
    expect((screen.getByLabelText('Markdown 源码') as HTMLTextAreaElement).value).toBe(originalContent);
    expect(screen.queryByText('待审阅差异')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '生成提案' }));
    await screen.findByText('待审阅差异');
    fireEvent.click(screen.getByRole('button', { name: '应用所选变更' }));
    await waitFor(() => expect(acceptAIEdit).toHaveBeenCalledWith(
      'doc-1', 'proposal-1', 'rev-1', ['change-1']
    ));
    expect((screen.getByLabelText('Markdown 源码') as HTMLTextAreaElement).value).toBe('更严谨的研究结论');

    fireEvent.click(await screen.findByRole('button', { name: '撤销本次 AI 修改' }));
    await waitFor(() => expect(undoAIEdit).toHaveBeenCalledWith('doc-1', 'proposal-1', 'rev-2'));
    expect((screen.getByLabelText('Markdown 源码') as HTMLTextAreaElement).value).toBe(originalContent);
  });

  it('lets the user reject individual change blocks and atomically applies only selected IDs', async () => {
    const createAIEdit = vi.fn(async (input: AIEditRequest): Promise<AIEditProposal> => ({
      ...proposalFor(input, '严谨研究证据'),
      changeBlocks: [{
        id: 'change-1', from: 0, to: 2, originalText: '原始', replacement: '严谨', citationIds: []
      }, {
        id: 'change-2', from: 4, to: 6, originalText: '结论', replacement: '证据', citationIds: []
      }]
    }));
    const partial = await documentFixture('原始研究证据');
    partial.revisionId = 'rev-2';
    partial.revision = 2;
    partial.contentHash = await sha256(partial.content);
    const acceptAIEdit = vi.fn(async () => partial);
    await renderWorkspace({ createAIEdit, acceptAIEdit });

    fireEvent.click(screen.getByRole('button', { name: '生成提案' }));
    const first = await screen.findByRole('checkbox', { name: '接受变更 1' });
    expect((first as HTMLInputElement).checked).toBe(true);
    fireEvent.click(first);
    expect((first as HTMLInputElement).checked).toBe(false);
    expect((screen.getByRole('checkbox', { name: '接受变更 2' }) as HTMLInputElement).checked).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: '应用所选变更' }));
    await waitFor(() => expect(acceptAIEdit).toHaveBeenCalledWith(
      'doc-1', 'proposal-1', 'rev-1', ['change-2']
    ));
    expect((screen.getByLabelText('Markdown 源码') as HTMLTextAreaElement).value).toBe('原始研究证据');
  });

  it('restores a historical snapshot as a new revision with the current validator', async () => {
    const source = await documentFixture();
    const restored = await documentFixture('历史正文');
    restored.revisionId = 'rev-2';
    restored.revision = 2;
    restored.contentHash = await sha256(restored.content);
    const restoreDocumentRevision = vi.fn(async () => restored);
    await renderWorkspace({
      listDocumentRevisions: async () => [{
        id: 'history-1', documentId: 'doc-1', revision: 1,
        title: source.title, content: '历史正文', contentHash: await sha256('历史正文'),
        label: '初始版本', createdAt: source.createdAt
      }],
      restoreDocumentRevision
    });

    fireEvent.click(screen.getByText('修订'));
    fireEvent.click(await screen.findByRole('button', { name: '恢复 v1' }));
    await waitFor(() => expect(restoreDocumentRevision).toHaveBeenCalledWith(
      'doc-1', 'history-1', 'rev-1'
    ));
    expect((screen.getByLabelText('Markdown 源码') as HTMLTextAreaElement).value).toBe('历史正文');
  });

  it('opens Send to Learning only for the saved conflict-free document snapshot', async () => {
    await renderWorkspace({
      listNotebooks: async () => [{
        id: 'notebook-1', title: '研究 Notebook', recordCount: 0, revision: 1,
        updatedAt: '2026-07-21T00:00:00.000Z'
      }]
    });

    const send = screen.getByRole('button', { name: '发送到学习空间' }) as HTMLButtonElement;
    expect(send.disabled).toBe(false);
    fireEvent.click(send);
    expect(await screen.findByRole('dialog', { name: '发送到学习空间' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '关闭发送到学习空间' }));

    fireEvent.change(screen.getByLabelText('Markdown 源码'), { target: { value: '尚未保存的新正文' } });
    expect(send.disabled).toBe(true);
  });

  it('marks an in-flight proposal stale when the local body changes and never calls accept', async () => {
    let resolveProposal: ((proposal: AIEditProposal) => void) | undefined;
    let capturedRequest: AIEditRequest | undefined;
    const createAIEdit = vi.fn((input: AIEditRequest) => {
      capturedRequest = input;
      return new Promise<AIEditProposal>((resolve) => { resolveProposal = resolve; });
    });
    const acceptAIEdit = vi.fn();

    await renderWorkspace({ createAIEdit, acceptAIEdit });
    fireEvent.click(screen.getByRole('button', { name: '生成提案' }));
    await waitFor(() => expect(createAIEdit).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText('Markdown 源码'), { target: { value: '生成期间被用户修改' } });
    await act(async () => {
      if (!resolveProposal || !capturedRequest) throw new Error('proposal request was not captured');
      resolveProposal(proposalFor(capturedRequest));
    });

    await screen.findByText('已过期');
    expect((screen.getByRole('button', { name: '应用所选变更' }) as HTMLButtonElement).disabled).toBe(true);
    expect(acceptAIEdit).not.toHaveBeenCalled();
    expect((screen.getByLabelText('Markdown 源码') as HTMLTextAreaElement).value).toBe('生成期间被用户修改');
  });

  it('rebases the newer crash draft when editing continues during a server save', async () => {
    let resolveSave: ((document: WritingDocument) => void) | undefined;
    const saveDocument = vi.fn(() => new Promise<WritingDocument>((resolve) => { resolveSave = resolve; }));
    await renderWorkspace({ saveDocument });

    fireEvent.change(screen.getByLabelText('Markdown 源码'), { target: { value: '第一次编辑' } });
    await waitFor(() => expect(saveDocument).toHaveBeenCalledTimes(1), { timeout: 2500 });
    fireEvent.change(screen.getByLabelText('Markdown 源码'), { target: { value: '保存途中继续编辑' } });

    const saved = await documentFixture('第一次编辑');
    saved.revisionId = 'rev-2';
    saved.revision = 2;
    saved.contentHash = await sha256(saved.content);
    await act(async () => {
      resolveSave?.(saved);
    });

    await waitFor(async () => {
      const draft = await readWritingDraft('doc-1');
      expect(draft?.content).toBe('保存途中继续编辑');
      expect(draft?.baseRevisionId).toBe('rev-2');
    });
  });

  it('never overwrites edits made while an accepted AI proposal is in flight', async () => {
    let resolveAccept: ((document: WritingDocument) => void) | undefined;
    const createAIEdit = vi.fn(async (input: AIEditRequest) => proposalFor(input));
    const acceptAIEdit = vi.fn(() => new Promise<WritingDocument>((resolve) => { resolveAccept = resolve; }));
    await renderWorkspace({ createAIEdit, acceptAIEdit });

    fireEvent.click(screen.getByRole('button', { name: '生成提案' }));
    await screen.findByText('待审阅差异');
    fireEvent.click(screen.getByRole('button', { name: '应用所选变更' }));
    await waitFor(() => expect(acceptAIEdit).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByLabelText('Markdown 源码'), { target: { value: '接受请求期间的新编辑' } });
    const accepted = await documentFixture('更严谨的研究结论');
    accepted.revisionId = 'rev-2';
    accepted.revision = 2;
    accepted.contentHash = await sha256(accepted.content);
    await act(async () => { resolveAccept?.(accepted); });

    await screen.findByText('需要人工合并');
    expect((screen.getByLabelText('Markdown 源码') as HTMLTextAreaElement).value).toBe('接受请求期间的新编辑');
    await waitFor(async () => {
      const draft = await readWritingDraft('doc-1');
      expect(draft?.content).toBe('接受请求期间的新编辑');
      expect(draft?.baseRevisionId).toBe('rev-2');
    });
    expect(screen.getByText('已接受，待人工合并')).toBeTruthy();
  });

  it('requires an explicit confirmation and moves the current document to trash with its revision', async () => {
    const source = await documentFixture();
    const deleted = { ...source, revision: 2, deletedAt: '2026-07-22T00:00:00.000Z' };
    let trashed = false;
    const deleteDocument = vi.fn(async () => { trashed = true; return deleted; });
    await renderWorkspace({
      deleteDocument,
      listDocuments: async (includeDeleted = false) => trashed
        ? (includeDeleted ? [deleted] : [])
        : [source]
    });

    fireEvent.click(screen.getByRole('button', { name: '删除当前文稿' }));
    expect(screen.getByRole('alert').textContent).toContain('移入回收站');
    fireEvent.click(screen.getByRole('button', { name: '确认删除' }));

    await waitFor(() => expect(deleteDocument).toHaveBeenCalledWith('doc-1', 1));
    expect(await screen.findByText(/文稿已移入回收站/)).toBeTruthy();
  });

  it('enables Web search only when the capability is actually ready', async () => {
    await renderWorkspace({
      getCapabilities: async () => [{
        id: 'web', name: 'Web 搜索', category: 'web', status: 'disabled',
        detail: '首发未启用'
      }]
    });
    const disabled = screen.getByLabelText('使用 Web 搜索') as HTMLInputElement;
    expect(disabled.disabled).toBe(true);
    expect(screen.getByText(/Web 搜索不可用：首发未启用/)).toBeTruthy();

    cleanup();
    await renderWorkspace({
      getCapabilities: async () => [{
        id: 'web', name: 'Web 搜索', category: 'web', status: 'ready'
      }]
    });
    expect((screen.getByLabelText('使用 Web 搜索') as HTMLInputElement).disabled).toBe(false);
  });

  it('allows only explicit HTTP(S) citation links', () => {
    expect(safeExternalCitationUrl('https://example.org/evidence')).toBe(
      'https://example.org/evidence'
    );
    expect(safeExternalCitationUrl('javascript:alert(1)')).toBeUndefined();
    expect(safeExternalCitationUrl('not a URL')).toBeUndefined();
  });

  it('opens exact knowledge and entry citations without falling back to current content', async () => {
    const previewKnowledgeSourceVersion = vi.fn(async () => ({
      sourceId: 'source-1', sourceVersionId: 'source-version-1', knowledgeBaseId: 'kb-1',
      versionNumber: 1, filename: 'evidence.md', mediaType: 'text/markdown',
      fingerprint: 'a'.repeat(64), textHash: 'b'.repeat(64), offset: 0, limit: 8000,
      truncated: false, text: '<script>never execute</script>', isCurrent: false,
      sourceDeleted: false
    }));
    const previewAssetVersion = vi.fn(async (asset: AssetRef) => ({
      assetRef: asset,
      title: asset.title,
      content: '{"temperature":128}',
      contentFormat: 'json' as const,
      offset: 0,
      limit: 8000,
      truncated: false,
      drifted: true,
      sourceDeleted: false
    }));
    const createAIEdit = vi.fn(async (input: AIEditRequest) => ({
      ...proposalFor(input),
      citations: [{
        id: 'knowledge-citation', label: '固定证据', sourceKind: 'knowledge_source' as const,
        excerpt: 'evidence',
        anchor: {
          sourceId: 'source-1', sourceVersionId: 'source-version-1', quoteHash: 'b'.repeat(64)
        }
      }, {
        id: 'entry-citation', label: '科研记录来源', sourceKind: 'entry' as const,
        anchor: { sourceId: 'entry-1', sourceVersionId: '1', quoteHash: 'c'.repeat(64) }
      }, {
        id: 'web-citation', label: '外部检索资料',
        externalUrl: 'https://example.org/evidence',
        anchor: {
          sourceId: 'https://example.org/evidence',
          sourceVersionId: `web-${'d'.repeat(64)}`,
          quoteHash: 'd'.repeat(64)
        }
      }]
    }));
    await renderWorkspace({
      createAIEdit,
      previewKnowledgeSourceVersion,
      previewAssetVersion
    });

    fireEvent.click(screen.getByRole('button', { name: '生成提案' }));
    fireEvent.click(await screen.findByRole('button', { name: '查看来源 固定证据' }));
    expect(await screen.findByText('<script>never execute</script>')).toBeTruthy();
    expect(document.querySelector('.v2-source-preview-text script')).toBeNull();
    expect(previewKnowledgeSourceVersion).toHaveBeenCalledWith(
      'source-1', 'source-version-1', { offset: 0, limit: 8000 }
    );
    fireEvent.click(screen.getByRole('button', { name: '关闭来源预览' }));

    const externalLink = screen.getByRole('link', { name: '打开外部来源 外部检索资料' });
    expect(externalLink.getAttribute('href')).toBe('https://example.org/evidence');
    expect(externalLink.getAttribute('rel')).toContain('noreferrer');

    fireEvent.click(screen.getByRole('button', { name: '查看来源 科研记录来源' }));
    expect(await screen.findByText(/"temperature": 128/)).toBeTruthy();
    expect(screen.getByText('当前实体已漂移')).toBeTruthy();
    expect(previewAssetVersion).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: 'entry',
        id: 'entry-1',
        version: '1',
        fingerprint: 'c'.repeat(64)
      }),
      { offset: 0, limit: 8000 }
    );
    expect(previewKnowledgeSourceVersion).toHaveBeenCalledTimes(1);
  });
});
