import { Check, RefreshCw } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import {
  v2Api,
  type V2ApiClient,
  type WorkspaceAssetBinding,
  type WorkspaceAssetKind,
  type WorkspaceSummary
} from '../../lib/v2';
import './v2.css';


export interface WorkspaceBindingSelectProps {
  assetKind: WorkspaceAssetKind;
  assetId: string;
  initialWorkspaceIds?: string[];
  api?: V2ApiClient;
  onSaved?: (workspaceIds: string[]) => void;
}


export function WorkspaceBindingSelect({
  assetKind,
  assetId,
  initialWorkspaceIds = [],
  api = v2Api,
  onSaved
}: WorkspaceBindingSelectProps) {
  const [workspaces, setWorkspaces] = useState<WorkspaceSummary[]>([]);
  const [binding, setBinding] = useState<WorkspaceAssetBinding>();
  const [draft, setDraft] = useState<string[]>(initialWorkspaceIds);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    setLoading(true);
    setError('');
    setNotice('');
    void Promise.all([
      api.listWorkspaces(),
      api.getWorkspaceAssetBinding(assetKind, assetId)
    ]).then(([workspaceRecords, currentBinding]) => {
      if (!current) return;
      setWorkspaces(workspaceRecords);
      setBinding(currentBinding);
      setDraft(currentBinding.workspaceIds);
    }).catch((reason: unknown) => {
      if (!current) return;
      setDraft(initialWorkspaceIds);
      setError(reason instanceof Error ? reason.message : '研究方向绑定读取失败');
    }).finally(() => {
      if (current) setLoading(false);
    });
    return () => {
      current = false;
    };
  }, [api, assetId, assetKind, initialWorkspaceIds.join('\n')]);

  const dirty = useMemo(() => (
    [...draft].sort().join('\n') !== [...(binding?.workspaceIds ?? initialWorkspaceIds)].sort().join('\n')
  ), [binding?.workspaceIds, draft, initialWorkspaceIds]);

  function toggle(identifier: string, checked: boolean) {
    setDraft((current) => checked
      ? [...new Set([...current, identifier])]
      : current.filter((item) => item !== identifier));
    setNotice('');
  }

  async function save() {
    if (!binding || saving) return;
    setSaving(true);
    setError('');
    try {
      const updated = await api.updateWorkspaceAssetBinding(
        assetKind,
        assetId,
        draft,
        binding.etag
      );
      setBinding(updated);
      setDraft(updated.workspaceIds);
      setNotice('研究方向已更新。');
      onSaved?.(updated.workspaceIds);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : '研究方向绑定保存失败');
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="v2-workspace-binding" aria-label="研究方向绑定">
      <div className="v2-workspace-binding__heading">
        <div>
          <strong>研究方向</strong>
          <span>可同时归入多个研究方向</span>
        </div>
        {loading ? <RefreshCw className="is-spinning" aria-label="正在读取研究方向" /> : null}
      </div>
      {!loading && workspaces.length ? (
        <fieldset>
          <legend className="v2-sr-only">选择研究方向</legend>
          {workspaces.map((workspace) => (
            <label key={workspace.id}>
              <input
                type="checkbox"
                checked={draft.includes(workspace.id)}
                onChange={(event) => toggle(workspace.id, event.target.checked)}
              />
              <span>{workspace.name}</span>
            </label>
          ))}
        </fieldset>
      ) : null}
      {!loading && !workspaces.length && !error
        ? <p className="v2-empty">尚无研究方向。</p>
        : null}
      <div className="v2-workspace-binding__actions">
        <button
          type="button"
          className="v2-button v2-button--quiet"
          disabled={!binding || !dirty || saving}
          onClick={() => void save()}
        >
          <Check />
          {saving ? '保存中…' : '保存方向'}
        </button>
        {notice ? <span className="v2-success" role="status">{notice}</span> : null}
      </div>
      {error ? <p className="v2-error" role="alert">{error}</p> : null}
    </section>
  );
}

