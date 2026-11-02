import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { LegacySnapshotCandidate } from './legacyMigration';
import { MigrationCenter } from './MigrationCenter';

const migrationMocks = vi.hoisted(() => ({
  scan: vi.fn(),
  download: vi.fn(),
  preview: vi.fn(),
  importSnapshot: vi.fn(),
  previewWriting: vi.fn(),
  importWriting: vi.fn()
}));

vi.mock('./legacyMigration', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./legacyMigration')>();
  return {
    ...actual,
    scanLegacySnapshots: migrationMocks.scan,
    downloadLegacySnapshot: migrationMocks.download,
    previewLegacyMigration: migrationMocks.preview,
    importLegacyMigration: migrationMocks.importSnapshot,
    previewLegacyWritingMigration: migrationMocks.previewWriting,
    importLegacyWritingMigration: migrationMocks.importWriting
  };
});

function candidate(id: string, label: string, title: string, updatedAt: number): LegacySnapshotCandidate {
  const snapshot = {
    dataVersion: '15.0-direction-binding',
    sections: [{ id: title, kind: 'direction', title, subsections: [] }]
  };
  return {
    id,
    kind: id === 'main' ? 'primary' : 'crash-recovery',
    label,
    source: 'localstorage',
    sourceKey: id === 'main' ? 'academicResearchData' : 'academicResearchCrashPoint',
    updatedAt,
    sizeBytes: JSON.stringify(snapshot).length,
    summary: {
      source: 'localstorage',
      version: '15.0-direction-binding',
      sectionCount: 1,
      subsectionCount: 0,
      directionCount: 1,
      embeddedImageCount: 0,
      bytes: JSON.stringify(snapshot).length
    },
    snapshot
  };
}

const mainCandidate = candidate('main', '浏览器主快照', '主数据', 1000);
const crashCandidate = candidate('crash', '异常退出恢复点', '恢复数据', 2000);

beforeEach(() => {
  migrationMocks.scan.mockReset().mockResolvedValue({ candidates: [mainCandidate, crashCandidate], warnings: [] });
  migrationMocks.download.mockReset();
  migrationMocks.preview.mockReset().mockResolvedValue({ status: 'ready', entries: 1 });
  migrationMocks.importSnapshot.mockReset().mockResolvedValue({ status: 'imported' });
  migrationMocks.previewWriting.mockReset().mockResolvedValue({
    supported_version: true, schema_errors: [], writing_documents: 1,
    projects: 0, attachments: 0, warnings: []
  });
  migrationMocks.importWriting.mockReset().mockResolvedValue({ documents_created: 1 });
});

afterEach(cleanup);

describe('MigrationCenter candidate selection', () => {
  it('requires an explicit choice and keeps that exact snapshot through download, preview and import', async () => {
    const user = userEvent.setup();
    render(<MigrationCenter />);

    const mainRadio = await screen.findByRole('radio', { name: /浏览器主快照/ });
    const crashRadio = screen.getByRole('radio', { name: /异常退出恢复点/ });
    const download = screen.getByRole('button', { name: /下载原始备份/ });
    const preview = screen.getByRole('button', { name: /迁移预检/ });
    const importButton = screen.getByRole('button', { name: /确认事务导入/ });

    expect((mainRadio as HTMLInputElement).checked).toBe(false);
    expect((crashRadio as HTMLInputElement).checked).toBe(false);
    expect((download as HTMLButtonElement).disabled).toBe(true);
    expect((preview as HTMLButtonElement).disabled).toBe(true);
    expect((importButton as HTMLButtonElement).disabled).toBe(true);

    await user.click(crashRadio);
    expect((crashRadio as HTMLInputElement).checked).toBe(true);
    expect((download as HTMLButtonElement).disabled).toBe(false);

    await user.click(download);
    expect(migrationMocks.download).toHaveBeenCalledWith(crashCandidate.snapshot);
    expect((crashRadio as HTMLInputElement).checked).toBe(true);

    await user.click(preview);
    expect(await screen.findByText(/预检已完成/)).toBeTruthy();
    expect(migrationMocks.preview).toHaveBeenCalledWith(crashCandidate.snapshot);
    expect((crashRadio as HTMLInputElement).checked).toBe(true);

    await waitFor(() => expect((importButton as HTMLButtonElement).disabled).toBe(false));
    await user.click(importButton);
    await waitFor(() => expect(migrationMocks.importSnapshot).toHaveBeenCalledWith(crashCandidate.snapshot));
    expect(await screen.findByText(/事务导入与已知字段逐项对账已完成/)).toBeTruthy();
    expect((crashRadio as HTMLInputElement).checked).toBe(true);
    expect(migrationMocks.preview).not.toHaveBeenCalledWith(mainCandidate.snapshot);
    expect(migrationMocks.importSnapshot).not.toHaveBeenCalledWith(mainCandidate.snapshot);
  });

  it('keeps import disabled when preview reports an unsupported or malformed snapshot', async () => {
    migrationMocks.preview.mockResolvedValue({
      supported_version: false,
      schema_errors: ['$.paperLibrary must be a list']
    });
    const user = userEvent.setup();
    render(<MigrationCenter />);

    await user.click(await screen.findByRole('radio', { name: /浏览器主快照/ }));
    await user.click(screen.getByRole('button', { name: /迁移预检/ }));

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('该快照版本不在当前支持范围内');
    expect(alert.textContent).toContain('$.paperLibrary must be a list');
    expect((screen.getByRole('button', { name: /确认事务导入/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(migrationMocks.importSnapshot).not.toHaveBeenCalled();
  });

  it('previews and imports an explicitly selected original Markdown JSON export', async () => {
    const user = userEvent.setup();
    render(<MigrationCenter />);
    await screen.findByText(/选择一个主快照/);
    const exportData = {
      exportedAt: '2026-07-22T00:00:00Z',
      entries: [{ id: 'entry-1', content: '# 正文' }],
      projects: [], tasks: [], attachments: []
    };
    const file = new File([JSON.stringify(exportData)], 'research-diary-export.json', { type: 'application/json' });
    Object.defineProperty(file, 'text', { value: async () => JSON.stringify(exportData) });
    await user.upload(screen.getByLabelText(/选择原版 JSON 导出/), file);
    expect(await screen.findByText('research-diary-export.json')).toBeTruthy();
    expect(screen.getByLabelText('原版写作文件摘要').textContent).toContain('写作条目1');

    await user.click(screen.getByRole('button', { name: /预检写作文档/ }));
    expect(await screen.findByText(/将创建 1 篇独立 Markdown 文稿/)).toBeTruthy();
    expect(migrationMocks.previewWriting).toHaveBeenCalledWith(expect.objectContaining({ entries: exportData.entries }));
    await user.click(screen.getByRole('button', { name: /确认导入写作/ }));
    await waitFor(() => expect(migrationMocks.importWriting).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/原版写作已幂等导入/)).toBeTruthy();
  });
});
