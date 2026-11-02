import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AssetKind, AssetRef } from '../../lib/v2';
import { KnowledgeSourcePreviewDialog } from './KnowledgeSourcePreviewDialog';
import {
  BoundAssetRefs,
  knowledgePreviewTargetFromAsset
} from './VersionedAssetRefs';
import { createMockV2Api } from './__tests__/mockV2Api';

afterEach(cleanup);

const kinds: AssetKind[] = [
  'entry',
  'document',
  'knowledge_source',
  'notebook_record',
  'question',
  'book_page'
];

function asset(kind: AssetKind): AssetRef {
  return {
    kind,
    id: `${kind}-1`,
    title: `${kind} 固定来源`,
    version: '1',
    fingerprint: 'a'.repeat(64),
    anchor: {
      sourceId: `${kind}-1`,
      sourceVersionId: `${kind}-version-1`,
      quoteHash: 'a'.repeat(64)
    }
  };
}

describe('versioned AssetRef previews', () => {
  it('offers the preview action for every supported AssetRef kind', async () => {
    const user = userEvent.setup();
    const open = vi.fn();
    const assets = kinds.map(asset);
    render(<BoundAssetRefs assets={assets} onOpenKnowledge={open} />);

    const buttons = screen.getAllByRole('button', { name: /预览固定版本/ });
    expect(buttons).toHaveLength(6);
    for (const button of buttons) await user.click(button);
    expect(open.mock.calls.map((call) => (call[0] as AssetRef).kind)).toEqual(kinds);
  });

  it('opens an entry historical snapshot and reports drift plus deletion', async () => {
    const entry = asset('entry');
    const previewAssetVersion = vi.fn(async () => ({
      assetRef: entry,
      title: '科研记录 v1',
      content: '{"temperature":128,"unit":"eV"}',
      contentFormat: 'json' as const,
      offset: 0,
      limit: 8000,
      truncated: false,
      drifted: true,
      sourceDeleted: true
    }));
    const api = createMockV2Api({ previewAssetVersion });

    render(
      <KnowledgeSourcePreviewDialog
        api={api}
        target={knowledgePreviewTargetFromAsset(entry)}
        onClose={() => undefined}
      />
    );

    expect(await screen.findByText(/"temperature": 128/)).toBeTruthy();
    expect(screen.getByText('当前实体已漂移')).toBeTruthy();
    expect(screen.getByText('来源在回收站')).toBeTruthy();
    expect(screen.queryByText('缺少可验证的固定版本身份')).toBeNull();
    expect(previewAssetVersion).toHaveBeenCalledWith(entry, { offset: 0, limit: 8000 });
  });

  it('renders document history with the safe Markdown renderer', async () => {
    const document = asset('document');
    const api = createMockV2Api({
      previewAssetVersion: async () => ({
        assetRef: document,
        title: '文稿 v1',
        content: '# 固定标题\n\n<script>window.compromised = true</script>',
        contentFormat: 'markdown',
        offset: 0,
        limit: 8000,
        truncated: false,
        drifted: false,
        sourceDeleted: false
      })
    });

    const { container } = render(
      <KnowledgeSourcePreviewDialog
        api={api}
        target={knowledgePreviewTargetFromAsset(document)}
        onClose={() => undefined}
      />
    );

    expect(await screen.findByRole('heading', { name: '固定标题' })).toBeTruthy();
    expect(container.querySelector('.v2-source-preview-markdown script')).toBeNull();
    expect(screen.getByText('与当前实体一致')).toBeTruthy();
  });
});
