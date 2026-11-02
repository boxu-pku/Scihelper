import { useCallback, useEffect, useState } from 'react';
import {
  downloadLegacySnapshot,
  importLegacyMigration,
  importLegacyWritingMigration,
  parseLegacyWritingExport,
  previewLegacyMigration,
  previewLegacyWritingMigration,
  scanLegacySnapshots,
  type LegacySnapshotCandidate,
  type LegacyWritingExport
} from './legacyMigration';

type MigrationCenterProps = {
  compact?: boolean;
  onImported?: () => void;
};

function formatCandidateTime(value: number | null) {
  return value ? new Date(value).toLocaleString('zh-CN') : '未记录';
}

function formatCandidateBytes(value: number) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function formatCandidateSource(candidate: LegacySnapshotCandidate) {
  if (candidate.kind === 'draft-recovery') return '主快照 + IndexedDB 草稿';
  if (candidate.source === 'cloud-drive') return '云盘同步文件';
  return candidate.source === 'indexeddb' ? 'IndexedDB' : 'localStorage';
}

function previewBlockingReasons(result: Record<string, unknown> | undefined): string[] {
  if (!result) return [];
  const reasons: string[] = [];
  if (result.supported_version === false) reasons.push('该快照版本不在当前支持范围内');
  if (Array.isArray(result.schema_errors)) {
    reasons.push(...result.schema_errors.filter((item): item is string => typeof item === 'string'));
  }
  return reasons;
}

export function MigrationCenter({ compact = false, onImported }: MigrationCenterProps) {
  const [candidates, setCandidates] = useState<LegacySnapshotCandidate[]>([]);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [preview, setPreview] = useState<{ candidateId: string; result: Record<string, unknown> } | null>(null);
  const [status, setStatus] = useState<'loading' | 'idle' | 'previewing' | 'importing' | 'done'>('loading');
  const [error, setError] = useState('');
  const [writingExport, setWritingExport] = useState<LegacyWritingExport | null>(null);
  const [writingFilename, setWritingFilename] = useState('');
  const [writingPreview, setWritingPreview] = useState<Record<string, unknown> | null>(null);
  const [writingResult, setWritingResult] = useState<Record<string, unknown> | null>(null);
  const [writingStatus, setWritingStatus] = useState<'idle' | 'previewing' | 'importing' | 'done'>('idle');
  const [writingError, setWritingError] = useState('');
  const selected = candidates.find((candidate) => candidate.id === selectedId) ?? null;
  const blockingReasons = preview?.candidateId === selectedId
    ? previewBlockingReasons(preview.result)
    : [];

  const refresh = useCallback(async () => {
    setStatus('loading');
    setError('');
    try {
      const scan = await scanLegacySnapshots();
      setCandidates(scan.candidates);
      setWarnings(scan.warnings);
      setSelectedId('');
      setPreview(null);
    } catch (scanError) {
      setCandidates([]);
      setWarnings([]);
      setError(scanError instanceof Error ? scanError.message : '本地快照扫描失败');
    } finally {
      setStatus('idle');
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const runPreview = async () => {
    if (!selected) return;
    const candidate = selected;
    setError('');
    setStatus('previewing');
    try {
      const result = await previewLegacyMigration(candidate.snapshot);
      setPreview({ candidateId: candidate.id, result });
    } catch (migrationError) {
      setError(migrationError instanceof Error ? migrationError.message : '迁移预检失败');
    } finally {
      setStatus('idle');
    }
  };

  const runImport = async () => {
    if (!selected || preview?.candidateId !== selected.id) return;
    const candidate = selected;
    setError('');
    setStatus('importing');
    try {
      await importLegacyMigration(candidate.snapshot);
      setStatus('done');
      onImported?.();
    } catch (migrationError) {
      setError(migrationError instanceof Error ? migrationError.message : '迁移失败，旧数据未被修改');
      setStatus('idle');
    }
  };

  const chooseWritingExport = async (file: File | undefined) => {
    setWritingExport(null);
    setWritingFilename('');
    setWritingPreview(null);
    setWritingResult(null);
    setWritingError('');
    setWritingStatus('idle');
    if (!file) return;
    try {
      const parsed = parseLegacyWritingExport(await file.text());
      setWritingExport(parsed);
      setWritingFilename(file.name);
    } catch (fileError) {
      setWritingError(fileError instanceof Error ? fileError.message : '无法读取原版写作 JSON');
    }
  };

  const runWritingPreview = async () => {
    if (!writingExport) return;
    setWritingStatus('previewing');
    setWritingError('');
    try {
      setWritingPreview(await previewLegacyWritingMigration(writingExport));
    } catch (migrationError) {
      setWritingError(migrationError instanceof Error ? migrationError.message : '原版写作预检失败');
    } finally {
      setWritingStatus('idle');
    }
  };

  const runWritingImport = async () => {
    if (!writingExport || !writingPreview) return;
    setWritingStatus('importing');
    setWritingError('');
    try {
      setWritingResult(await importLegacyWritingMigration(writingExport));
      setWritingStatus('done');
      onImported?.();
    } catch (migrationError) {
      setWritingError(migrationError instanceof Error ? migrationError.message : '原版写作导入失败，源文件未被修改');
      setWritingStatus('idle');
    }
  };

  return (
    <section className={`v2-migration-card ${compact ? 'is-compact' : ''}`} aria-labelledby="migration-title">
      <div>
        <p className="v2-eyebrow">数据迁移</p>
        <h2 id="migration-title">浏览器 v15 数据</h2>
        <p className="v2-muted">
          先下载原始备份，再由本机后端预检和事务导入。预检与导入不会删除当前浏览器数据。
        </p>
      </div>

      {status === 'loading' ? <p role="status">正在只读扫描本地快照…</p> : null}
      {status !== 'loading' && candidates.length === 0 ? <p className="v2-empty">未发现可迁移的浏览器快照。</p> : null}
      {warnings.map((warning) => <p className="v2-empty" role="status" key={warning}>{warning}</p>)}

      {candidates.length ? (
        <>
          <fieldset className="v2-migration-candidates">
            <legend>选择一个主快照</legend>
            <p className="v2-muted">扫描只读取旧存储。必须由你明确选择；下载、预检和导入始终使用同一个候选。</p>
            <div className="v2-migration-candidate-list">
              {candidates.map((candidate, index) => {
                const descriptionId = `migration-candidate-${index}`;
                return (
                  <label key={candidate.id} className={candidate.id === selectedId ? 'is-selected' : ''}>
                    <input
                      type="radio"
                      name="legacy-primary-snapshot"
                      value={candidate.id}
                      checked={candidate.id === selectedId}
                      disabled={status === 'previewing' || status === 'importing'}
                      aria-describedby={descriptionId}
                      onChange={() => {
                        setSelectedId(candidate.id);
                        setPreview(null);
                        setError('');
                        setStatus('idle');
                      }}
                    />
                    <span>
                      <strong>{candidate.label}</strong>
                      <small id={descriptionId}>
                        {formatCandidateSource(candidate)} · 键 <code>{candidate.sourceKey}</code><br />
                        时间 {formatCandidateTime(candidate.updatedAt)} · 大小 {formatCandidateBytes(candidate.sizeBytes)} ·
                        摘要：{candidate.summary.sectionCount} 栏目 / {candidate.summary.subsectionCount} 小节 / {candidate.summary.directionCount} 方向
                      </small>
                    </span>
                  </label>
                );
              })}
            </div>
          </fieldset>
          {selected ? <dl className="v2-migration-stats" aria-label="已选快照摘要">
            <div><dt>来源</dt><dd>{formatCandidateSource(selected)}</dd></div>
            <div><dt>版本</dt><dd>{selected.summary.version}</dd></div>
            <div><dt>栏目 / 小节</dt><dd>{selected.summary.sectionCount} / {selected.summary.subsectionCount}</dd></div>
            <div><dt>内嵌图片</dt><dd>{selected.summary.embeddedImageCount}</dd></div>
          </dl> : <p className="v2-empty" role="status">尚未选择主快照，操作按钮保持禁用。</p>}
          <div className="v2-action-row">
            <button type="button" className="v2-button secondary" disabled={!selected || status !== 'idle'} onClick={() => selected && downloadLegacySnapshot(selected.snapshot)}>
              1. 下载原始备份
            </button>
            <button type="button" className="v2-button secondary" onClick={runPreview} disabled={!selected || status !== 'idle'}>
              2. {status === 'previewing' ? '正在预检…' : '迁移预检'}
            </button>
            <button type="button" className="v2-button primary" onClick={runImport} disabled={!selected || preview?.candidateId !== selected.id || blockingReasons.length > 0 || status !== 'idle'}>
              3. {status === 'importing' ? '正在导入…' : '确认事务导入'}
            </button>
          </div>
        </>
      ) : null}

      {preview ? (
        <details className="v2-migration-preview" open>
          <summary>{blockingReasons.length ? '预检发现阻断项，不能导入' : '预检已完成，查看范围、警告与图片边界'}</summary>
          {blockingReasons.length ? <div className="v2-error" role="alert"><strong>请改选完整且受支持的 v15 快照：</strong><ul>{blockingReasons.map((reason) => <li key={reason}>{reason}</li>)}</ul></div> : null}
          {!blockingReasons.length && typeof preview.result.writing_documents === 'number' ? <p className="v2-success" role="status">
            将自动导入 {preview.result.writing_documents} 篇带明确旧 Markdown 标记的文稿；其余 HTML 日记和研究记录保留原样，可在记录页逐篇“发送到写作”。
          </p> : null}
          <pre>{JSON.stringify(preview.result, null, 2)}</pre>
        </details>
      ) : null}
      {status === 'done' ? <p className="v2-success" role="status">事务导入与已知字段逐项对账已完成。旧浏览器数据仍会保留一个发布周期；确认预检警告及外部附件均已处理前，请勿清理旧数据。</p> : null}
      {error ? <p className="v2-error" role="alert">{error}</p> : null}

      <hr />
      <div>
        <p className="v2-eyebrow">原版写作保护导入</p>
        <h3>Research Diary Markdown JSON</h3>
        <p className="v2-muted">
          原版“Markdown + 自动保存”中的每条写作会成为独立文稿，并保留日期、项目映射、附件引用、原文哈希和只读校验副本；后端确认导入前会先备份当前 v2 目标。普通 v15 HTML 日记不会被误判为文稿。
        </p>
        <label>
          <span>选择原版 JSON 导出</span>
          <input
            type="file"
            accept="application/json,.json"
            disabled={writingStatus === 'previewing' || writingStatus === 'importing'}
            onChange={(event) => void chooseWritingExport(event.currentTarget.files?.[0])}
          />
        </label>
        <p className="v2-muted">若只有旧 <code>database.sqlite</code>，请使用 <code>researchapp --data-dir &lt;新数据目录&gt; import-legacy-writing &lt;旧库&gt;</code> 先做只读预检。</p>
      </div>
      {writingExport ? <dl className="v2-migration-stats" aria-label="原版写作文件摘要">
        <div><dt>文件</dt><dd>{writingFilename}</dd></div>
        <div><dt>写作条目</dt><dd>{writingExport.entries.length}</dd></div>
        <div><dt>旧项目</dt><dd>{writingExport.projects.length}</dd></div>
        <div><dt>附件元数据</dt><dd>{writingExport.attachments.length}</dd></div>
      </dl> : null}
      <div className="v2-action-row">
        <button type="button" className="v2-button secondary" disabled={!writingExport || writingStatus !== 'idle'} onClick={() => void runWritingPreview()}>
          {writingStatus === 'previewing' ? '正在预检…' : '1. 预检写作文档'}
        </button>
        <button
          type="button"
          className="v2-button primary"
          disabled={!writingExport || !writingPreview || previewBlockingReasons(writingPreview).length > 0 || writingStatus !== 'idle'}
          onClick={() => void runWritingImport()}
        >
          {writingStatus === 'importing' ? '正在导入…' : '2. 确认导入写作'}
        </button>
      </div>
      {writingPreview ? <details className="v2-migration-preview" open>
        <summary>将创建 {String(writingPreview.writing_documents ?? 0)} 篇独立 Markdown 文稿</summary>
        <pre>{JSON.stringify(writingPreview, null, 2)}</pre>
      </details> : null}
      {writingStatus === 'done' ? <p className="v2-success" role="status">
        原版写作已幂等导入 {String(writingResult?.documents_created ?? 0)} 篇；源 JSON/SQLite 保持只读，原文校验副本已保存。
        {writingResult?.pre_import_backup ? <> 导入前目标备份：<code>{String(writingResult.pre_import_backup)}</code>。</> : null}
      </p> : null}
      {writingError ? <p className="v2-error" role="alert">{writingError}</p> : null}
    </section>
  );
}
