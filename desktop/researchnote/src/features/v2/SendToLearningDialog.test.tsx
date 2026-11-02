import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AssetRef, Question, WritingDocument } from '../../lib/v2';
import { createMockV2Api } from './__tests__/mockV2Api';
import { SendToLearningDialog, documentLearningAssets } from './SendToLearningDialog';

afterEach(cleanup);

const timestamp = '2026-07-22T00:00:00.000Z';
const knowledgeAsset: AssetRef = {
  kind: 'knowledge_source', id: 'source-1', title: '固定资料.pdf', version: 'source-version-4',
  fingerprint: 'a'.repeat(64),
  anchor: { sourceId: 'source-1', sourceVersionId: 'source-version-4', page: 3, quoteHash: 'a'.repeat(64) }
};
const document: WritingDocument = {
  id: 'document-1', title: '温度反演文稿', excerpt: '摘要', revisionId: 'revision-id-7', revision: 7,
  contentHash: 'b'.repeat(64), content: '# 温度反演\n\n完整正文', assets: [knowledgeAsset],
  createdAt: timestamp, updatedAt: timestamp
};

describe('SendToLearningDialog', () => {
  it('persists the current document ref and all bound assets to either learning target', async () => {
    const user = userEvent.setup();
    const notebook = { id: 'notebook-1', title: '研究 Notebook', recordCount: 0, revision: 5, updatedAt: timestamp };
    const combinedAssets = documentLearningAssets(document);
    const createNotebookRecord = vi.fn(async (_notebookId, input) => ({
      id: 'record-new', notebookId: notebook.id, title: input.title ?? '', content: input.content,
      assets: input.assets ?? [], revision: 1, createdAt: timestamp, updatedAt: timestamp
    }));
    const createQuestion = vi.fn(async (input): Promise<Question> => ({
      id: 'question-new', prompt: input.prompt, referenceAnswer: input.referenceAnswer,
      favorite: false, wrong: false, intervalDays: 0, correctStreak: 0, attemptCount: 0,
      assets: input.assets ?? [], revision: 1, updatedAt: timestamp
    }));
    const api = createMockV2Api({
      listNotebooks: async () => [notebook], createNotebookRecord, createQuestion
    });

    render(<SendToLearningDialog open document={document} api={api} onClose={vi.fn()} />);
    await waitFor(() => expect((screen.getByLabelText('目标 Notebook') as HTMLSelectElement).value).toBe(notebook.id));
    expect(screen.getByText('固定资料.pdf')).toBeTruthy();
    expect(screen.getByText('document · 版本 7')).toBeTruthy();
    await user.click(screen.getByRole('button', { name: '确认发送' }));
    await waitFor(() => expect(createNotebookRecord).toHaveBeenCalledWith(notebook.id, {
      title: document.title,
      content: document.content,
      assets: combinedAssets
    }, notebook.revision));

    await user.click(screen.getByRole('radio', { name: 'Question Bank' }));
    await user.type(screen.getByLabelText('发送到 Question Bank 的研究问题'), '如何复核反演误差？');
    await user.click(screen.getByRole('button', { name: '确认发送' }));
    await waitFor(() => expect(createQuestion).toHaveBeenCalledWith({
      prompt: '如何复核反演误差？',
      assets: combinedAssets
    }));
  });
});
