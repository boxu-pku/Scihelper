import { useMemo, useState } from 'react';
import { Eye, Link2, Search } from 'lucide-react';
import type { AssetRef, SourceAnchor } from '../../lib/v2';
import type { KnowledgePreviewTarget } from './KnowledgeSourcePreviewDialog';

export function assetRefKey(asset: AssetRef): string {
  return `${asset.kind}:${asset.id}:${asset.version}:${asset.fingerprint}`;
}

export function knowledgePreviewTargetFromAsset(asset: AssetRef): KnowledgePreviewTarget | undefined {
  const anchor = asset.anchor;
  return {
    sourceId: asset.id,
    sourceVersionId: anchor?.sourceVersionId ?? asset.version,
    sourceKind: asset.kind,
    ...(anchor?.page !== undefined ? { page: anchor.page } : {}),
    ...(anchor?.startOffset !== undefined ? { offset: anchor.startOffset } : {}),
    label: asset.title,
    asset
  };
}

interface VersionedAssetSelectorProps {
  assets: AssetRef[];
  value: AssetRef[];
  onChange: (assets: AssetRef[]) => void;
  label: string;
  requireAnchor?: boolean;
  disabled?: boolean;
}

export function VersionedAssetSelector({
  assets,
  value,
  onChange,
  label,
  requireAnchor = false,
  disabled = false
}: VersionedAssetSelectorProps) {
  const [query, setQuery] = useState('');
  const selected = useMemo(() => new Set(value.map(assetRefKey)), [value]);
  const visibleAssets = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    if (!needle) return assets;
    return assets.filter((asset) => `${asset.title} ${asset.kind} ${asset.version}`.toLocaleLowerCase().includes(needle));
  }, [assets, query]);

  function toggle(asset: AssetRef, checked: boolean) {
    const key = assetRefKey(asset);
    if (checked) onChange([...value.filter((item) => assetRefKey(item) !== key), asset]);
    else onChange(value.filter((item) => assetRefKey(item) !== key));
  }

  return (
    <fieldset className="v2-asset-selector" disabled={disabled}>
      <legend>{label}</legend>
      <p>{requireAnchor
        ? '只允许选择后端提供了可验证锚点的来源；没有锚点的实体不会被伪造成引用。'
        : '选择会连同不可变版本号和内容指纹一起保存。'}</p>
      <label className="v2-search v2-asset-selector__search">
        <Search aria-hidden="true" />
        <span className="v2-visually-hidden">筛选版本化来源</span>
        <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="按标题、类型或版本筛选" />
      </label>
      <div className="v2-asset-selector__options" role="group" aria-label={`${label}可选项`} tabIndex={0}>
        {visibleAssets.map((asset) => {
          const key = assetRefKey(asset);
          const unavailable = requireAnchor && !asset.anchor;
          return (
            <label key={key} className={unavailable ? 'is-unavailable' : undefined}>
              <input
                type="checkbox"
                checked={selected.has(key)}
                disabled={unavailable}
                onChange={(event) => toggle(asset, event.target.checked)}
              />
              <span>
                <strong>{asset.title}</strong>
                <small>{asset.kind} · 版本 {asset.version}{unavailable ? ' · 无可验证锚点' : ''}</small>
              </span>
            </label>
          );
        })}
        {!visibleAssets.length && <span className="v2-muted-copy">没有符合条件的版本化来源。</span>}
      </div>
      <small className="v2-asset-selector__summary" role="status">已选择 {value.length} 个来源</small>
    </fieldset>
  );
}

export function BoundAssetRefs({
  assets,
  label = '已绑定来源',
  onOpenKnowledge
}: {
  assets: AssetRef[];
  label?: string;
  onOpenKnowledge?: (asset: AssetRef) => void;
}) {
  if (!assets.length) return <small className="v2-muted-copy">未绑定来源</small>;
  return (
    <ul className="v2-bound-assets" aria-label={label}>
      {assets.map((asset) => {
        const previewable = Boolean(onOpenKnowledge);
        return (
          <li key={assetRefKey(asset)}>
            <Link2 aria-hidden="true" />
            <span><strong>{asset.title}</strong><small>{asset.kind} · 版本 {asset.version}</small></span>
            {previewable && <button type="button" className="v2-button v2-button--quiet" onClick={() => onOpenKnowledge?.(asset)} aria-label={`预览固定版本 ${asset.title}`}><Eye />预览</button>}
          </li>
        );
      })}
    </ul>
  );
}

export function BoundSourceAnchors({
  anchors,
  catalog,
  label = '已绑定来源锚点',
  onOpenKnowledge
}: {
  anchors: SourceAnchor[];
  catalog: AssetRef[];
  label?: string;
  onOpenKnowledge?: (asset: AssetRef) => void;
}) {
  if (!anchors.length) return <small className="v2-muted-copy">未绑定来源锚点</small>;
  return (
    <ul className="v2-bound-assets" aria-label={label}>
      {anchors.map((anchor, index) => {
        const exactOwner = catalog.find((asset) => asset.id === anchor.sourceId
          && (asset.anchor?.sourceVersionId === anchor.sourceVersionId || asset.version === anchor.sourceVersionId))
        const owner = exactOwner ?? catalog.find((asset) => asset.id === anchor.sourceId);
        const title = owner?.title ?? `来源 ${anchor.sourceId}`;
        const previewAsset = exactOwner
          ? { ...exactOwner, anchor }
          : owner?.kind === 'knowledge_source'
            ? {
                ...owner,
                version: anchor.sourceVersionId,
                fingerprint: anchor.quoteHash,
                anchor
              }
            : undefined;
        return (
          <li key={`${anchor.sourceId}:${anchor.sourceVersionId}:${anchor.chunkId ?? anchor.page ?? anchor.startOffset ?? index}`}>
            <Link2 aria-hidden="true" />
            <span><strong>{title}</strong><small>{owner?.kind ?? 'source_anchor'} · 版本 {anchor.sourceVersionId}</small></span>
            {previewAsset && onOpenKnowledge && <button type="button" className="v2-button v2-button--quiet" onClick={() => onOpenKnowledge(previewAsset)} aria-label={`预览固定版本 ${title}`}><Eye />预览</button>}
          </li>
        );
      })}
    </ul>
  );
}
