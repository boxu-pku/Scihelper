import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { WorkspaceSummary } from '../../lib/v2';
import { createMockV2Api } from './__tests__/mockV2Api';
import { WorkspaceBindingSelect } from './WorkspaceBindingSelect';


const workspaces: WorkspaceSummary[] = [
  {
    id: 'workspace-1',
    name: '高能量密度物理',
    revision: 1,
    assetCounts: {
      entry: 0,
      document: 1,
      knowledge_base: 0,
      notebook: 0,
      question: 0,
      book: 0
    },
    activityCount: 1,
    createdAt: '2026-07-31T00:00:00.000Z',
    updatedAt: '2026-07-31T00:00:00.000Z'
  },
  {
    id: 'workspace-2',
    name: '诊断方法',
    revision: 1,
    assetCounts: {
      entry: 0,
      document: 0,
      knowledge_base: 0,
      notebook: 0,
      question: 0,
      book: 0
    },
    activityCount: 0,
    createdAt: '2026-07-31T00:00:00.000Z',
    updatedAt: '2026-07-31T00:00:00.000Z'
  }
];


describe('WorkspaceBindingSelect', () => {
  it('loads the current strong validator and saves an explicit multi-direction set', async () => {
    const update = vi.fn(async (
      assetKind: 'document',
      assetId: string,
      workspaceIds: string[]
    ) => ({
      assetKind,
      assetId,
      workspaceIds,
      etag: '"workspace-links-next"'
    }));
    const api = createMockV2Api({
      listWorkspaces: async () => workspaces,
      getWorkspaceAssetBinding: async () => ({
        assetKind: 'document',
        assetId: 'document-1',
        workspaceIds: ['workspace-1'],
        etag: '"workspace-links-current"'
      }),
      updateWorkspaceAssetBinding: update
    });

    render(
      <WorkspaceBindingSelect
        api={api}
        assetKind="document"
        assetId="document-1"
      />
    );

    const first = await screen.findByLabelText('高能量密度物理');
    const second = screen.getByLabelText('诊断方法');
    expect((first as HTMLInputElement).checked).toBe(true);
    expect((second as HTMLInputElement).checked).toBe(false);

    fireEvent.click(second);
    fireEvent.click(screen.getByRole('button', { name: '保存方向' }));

    await waitFor(() => expect(update).toHaveBeenCalledWith(
      'document',
      'document-1',
      ['workspace-1', 'workspace-2'],
      '"workspace-links-current"'
    ));
    expect(await screen.findByText('研究方向已更新。')).toBeTruthy();
  });
});
