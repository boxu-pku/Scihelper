import { useEffect, useRef, useState } from 'react';
import { AlertTriangle, ChevronLeft, ChevronRight, FileSearch, LoaderCircle, X } from 'lucide-react';
import {
  type AssetRef,
  type AssetVersionPreview,
  type AssetKind,
  type Citation,
  type KnowledgeSourcePreview,
  type SourceAnchor,
  type V2ApiClient
} from '../../lib/v2';
import { SafeMarkdown } from './SafeMarkdown';

export interface KnowledgePreviewTarget {
  sourceId: string;
  sourceVersionId: string;
  sourceKind?: AssetKind;
  page?: number;
  offset?: number;
  label?: string;
  asset?: AssetRef;
}

export interface KnowledgeSourcePreviewDialogProps {
  api: V2ApiClient;
  target?: KnowledgePreviewTarget;
  onClose(): void;
}

function assetFromVerifiedAnchor(
  anchor: SourceAnchor,
  sourceKind?: AssetKind,
  label?: string
): AssetRef | undefined {
  if (!sourceKind || sourceKind === 'knowledge_source') return undefined;
  return {
    kind: sourceKind,
    id: anchor.sourceId,
    title: label || anchor.sourceId,
    version: anchor.sourceVersionId,
    fingerprint: anchor.quoteHash,
    anchor
  };
}

export function previewTargetFromCitation(
  citation: Citation,
  asset?: AssetRef
): KnowledgePreviewTarget {
  const resolvedAsset = asset
    ? { ...asset, anchor: citation.anchor }
    : assetFromVerifiedAnchor(citation.anchor, citation.sourceKind, citation.label);
  return {
    sourceId: citation.anchor.sourceId,
    sourceVersionId: citation.anchor.sourceVersionId,
    sourceKind: citation.sourceKind,
    ...(citation.anchor.page !== undefined ? { page: citation.anchor.page } : {}),
    ...(citation.anchor.startOffset !== undefined ? { offset: citation.anchor.startOffset } : {}),
    label: citation.label,
    ...(resolvedAsset ? { asset: resolvedAsset } : {})
  };
}

export function previewTargetFromAnchor(
  anchor: SourceAnchor,
  sourceKind?: AssetKind,
  label?: string,
  asset?: AssetRef
): KnowledgePreviewTarget {
  const resolvedAsset = asset
    ? { ...asset, anchor }
    : assetFromVerifiedAnchor(anchor, sourceKind, label);
  return {
    sourceId: anchor.sourceId,
    sourceVersionId: anchor.sourceVersionId,
    sourceKind,
    ...(anchor.page !== undefined ? { page: anchor.page } : {}),
    ...(anchor.startOffset !== undefined ? { offset: anchor.startOffset } : {}),
    label,
    ...(resolvedAsset ? { asset: resolvedAsset } : {})
  };
}

function readableJson(content: string): string {
  try {
    return JSON.stringify(JSON.parse(content), null, 2);
  } catch {
    return content;
  }
}

export function KnowledgeSourcePreviewDialog({
  api,
  target,
  onClose
}: KnowledgeSourcePreviewDialogProps) {
  const dialogRef = useRef<HTMLElement>(null);
  const closeRef = useRef(onClose);
  const [preview, setPreview] = useState<KnowledgeSourcePreview>();
  const [assetPreview, setAssetPreview] = useState<AssetVersionPreview>();
  const [page, setPage] = useState<number | undefined>(target?.page);
  const [offset, setOffset] = useState(target?.offset ?? 0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    setPreview(undefined);
    setAssetPreview(undefined);
    setPage(target?.page);
    setOffset(target?.offset ?? 0);
    setError('');
  }, [target?.sourceId, target?.sourceVersionId, target?.page, target?.offset]);

  useEffect(() => {
    if (!target) return;
    if (target.sourceKind !== 'knowledge_source' && !target.asset) return;
    let current = true;
    setLoading(true);
    setError('');
    const request = target.sourceKind === 'knowledge_source'
      ? api.previewKnowledgeSourceVersion(
          target.sourceId,
          target.sourceVersionId,
          page === undefined ? { offset, limit: 8000 } : { page, limit: 8000 }
        )
      : api.previewAssetVersion(target.asset!, { offset, limit: 8000 });
    void request.then((result) => {
      if (!current) return;
      if ('sourceVersionId' in result) {
        setPreview(result);
        setAssetPreview(undefined);
        if (result.page !== undefined && page === undefined) setPage(result.page);
      } else {
        setAssetPreview(result);
        setPreview(undefined);
      }
    }).catch((reason: unknown) => {
      if (!current) return;
      setPreview(undefined);
      setAssetPreview(undefined);
      setError(reason instanceof Error ? reason.message : '固定版本预览读取失败');
    }).finally(() => {
      if (current) setLoading(false);
    });
    return () => { current = false; };
  }, [api, offset, page, target]);

  useEffect(() => {
    if (!target) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const frame = window.requestAnimationFrame(() => {
      dialogRef.current?.querySelector<HTMLElement>('button:not(:disabled)')?.focus();
    });
    const keepFocusInside = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeRef.current();
        return;
      }
      if (event.key !== 'Tab' || !dialogRef.current) return;
      const controls = Array.from(dialogRef.current.querySelectorAll<HTMLElement>(
        'button:not(:disabled), [href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'
      )).filter((control) => control.getClientRects().length > 0);
      if (!controls.length) {
        event.preventDefault();
        dialogRef.current.focus();
        return;
      }
      const first = controls[0];
      const last = controls.at(-1)!;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', keepFocusInside);
    return () => {
      window.cancelAnimationFrame(frame);
      document.removeEventListener('keydown', keepFocusInside);
      if (previous && document.contains(previous)) previous.focus();
    };
  }, [target?.sourceId, target?.sourceVersionId, target?.page, target?.offset]);

  if (!target) return null;
  const unavailable = target.sourceKind !== 'knowledge_source' && !target.asset;
  const isPdf = preview?.page !== undefined;
  const canPrevious = isPdf ? (preview?.page ?? 1) > 1 : offset > 0;
  const canNext = isPdf
    ? Boolean(preview?.pageCount && preview.page && preview.page < preview.pageCount)
    : Boolean(preview?.truncated || assetPreview?.truncated);

  function movePrevious() {
    if (isPdf && preview?.page) setPage(Math.max(1, preview.page - 1));
    else setOffset(Math.max(0, offset - (preview?.limit ?? assetPreview?.limit ?? 8000)));
  }

  function moveNext() {
    if (isPdf && preview?.page) setPage(preview.page + 1);
    else setOffset(offset + (
      preview?.text.length ?? assetPreview?.content.length ?? preview?.limit ?? assetPreview?.limit ?? 8000
    ));
  }

  return (
    <div className="v2-source-preview-backdrop" role="presentation" onMouseDown={onClose}>
      <section
        ref={dialogRef}
        className="v2-source-preview-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="v2-source-preview-title"
        tabIndex={-1}
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header>
          <div>
            <span className="v2-eyebrow">固定版本预览</span>
            <h2 id="v2-source-preview-title">{target.label || '来源固定版本'}</h2>
          </div>
          <button className="v2-icon-button" type="button" onClick={onClose} aria-label="关闭来源预览">
            <X />
          </button>
        </header>

        {unavailable ? (
          <div className="v2-source-preview-unavailable" role="status">
            <AlertTriangle aria-hidden="true" />
            <div>
              <strong>缺少可验证的固定版本身份</strong>
              <p>这条锚点没有携带完整 AssetRef，无法核对内容指纹。系统不会回退到当前版本。</p>
            </div>
          </div>
        ) : loading ? (
          <div className="v2-loading"><LoaderCircle aria-hidden="true" />读取固定版本…</div>
        ) : error ? (
          <div className="v2-source-preview-unavailable" role="alert">
            <AlertTriangle aria-hidden="true" />
            <div><strong>无法读取请求的固定版本</strong><p>{error}。系统没有回退到当前版本。</p></div>
          </div>
        ) : preview ? (
          <>
            <dl className="v2-source-preview-meta">
              <div><dt>文件</dt><dd>{preview.filename}</dd></div>
              <div><dt>版本</dt><dd>v{preview.versionNumber} · {preview.sourceVersionId}</dd></div>
              <div><dt>文件指纹</dt><dd><code>{preview.fingerprint}</code></dd></div>
              <div><dt>文本哈希</dt><dd><code>{preview.textHash}</code></dd></div>
            </dl>
            <div className="v2-source-preview-flags" aria-label="版本状态">
              <span className={`v2-status ${preview.isCurrent ? 'is-ready' : 'is-disabled'}`}>
                {preview.isCurrent ? '与当前实体一致' : '当前实体已漂移'}
              </span>
              {preview.sourceDeleted && <span className="v2-status is-disabled">来源在回收站</span>}
              {preview.truncated && <span className="v2-status is-needs_key">本段已截断</span>}
            </div>
            <pre className="v2-source-preview-text" aria-label="来源文本预览">{preview.text || '（此范围没有可显示文本）'}</pre>
            <footer>
              <span>{isPdf ? `第 ${preview.page} / ${preview.pageCount ?? '?'} 页` : `文本偏移 ${preview.offset}`}</span>
              <div className="v2-inline-actions">
                <button className="v2-button v2-button--quiet" type="button" disabled={!canPrevious || loading} onClick={movePrevious}><ChevronLeft />上一段</button>
                <button className="v2-button v2-button--quiet" type="button" disabled={!canNext || loading} onClick={moveNext}>下一段<ChevronRight /></button>
              </div>
            </footer>
          </>
        ) : assetPreview ? (
          <>
            <dl className="v2-source-preview-meta">
              <div><dt>来源类型</dt><dd>{assetPreview.assetRef.kind}</dd></div>
              <div><dt>固定版本</dt><dd>{assetPreview.assetRef.version}</dd></div>
              <div><dt>内容指纹</dt><dd><code>{assetPreview.assetRef.fingerprint}</code></dd></div>
              <div><dt>版本标识</dt><dd><code>{assetPreview.assetRef.anchor?.sourceVersionId ?? '未提供'}</code></dd></div>
            </dl>
            <div className="v2-source-preview-flags" aria-label="版本状态">
              <span className={`v2-status ${assetPreview.drifted ? 'is-disabled' : 'is-ready'}`}>
                {assetPreview.drifted ? '当前实体已漂移' : '与当前实体一致'}
              </span>
              {assetPreview.sourceDeleted && <span className="v2-status is-disabled">来源在回收站</span>}
              {assetPreview.truncated && <span className="v2-status is-needs_key">本段已截断</span>}
            </div>
            {assetPreview.contentFormat === 'markdown' ? (
              <div className="v2-source-preview-text v2-source-preview-markdown markdown-body" aria-label="来源 Markdown 安全预览" tabIndex={0}>
                <SafeMarkdown>{assetPreview.content || '（此范围没有可显示文本）'}</SafeMarkdown>
              </div>
            ) : (
              <pre className="v2-source-preview-text" aria-label="来源纯文本预览">
                {assetPreview.content
                  ? assetPreview.contentFormat === 'json'
                    ? readableJson(assetPreview.content)
                    : assetPreview.content
                  : '（此范围没有可显示文本）'}
              </pre>
            )}
            <footer>
              <span>文本偏移 {assetPreview.offset}</span>
              <div className="v2-inline-actions">
                <button className="v2-button v2-button--quiet" type="button" disabled={!canPrevious || loading} onClick={movePrevious}><ChevronLeft />上一段</button>
                <button className="v2-button v2-button--quiet" type="button" disabled={!canNext || loading} onClick={moveNext}>下一段<ChevronRight /></button>
              </div>
            </footer>
          </>
        ) : (
          <div className="v2-empty"><FileSearch aria-hidden="true" /><span>等待读取固定版本。</span></div>
        )}
      </section>
    </div>
  );
}
