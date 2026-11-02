import { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  ArchiveRestore,
  CheckCircle2,
  Database,
  FolderPlus,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  Trash2,
  Upload
} from 'lucide-react';
import {
  v2Api,
  type Capability,
  type CapabilityStatus,
  type IndexVersion,
  type Job,
  type KnowledgeBase,
  type KnowledgeSource,
  type V2ApiClient
} from '../../lib/v2';
import {
  KnowledgeSourcePreviewDialog,
  type KnowledgePreviewTarget
} from './KnowledgeSourcePreviewDialog';
import { KnowledgeSourceTree } from './KnowledgeSourceTree';
import { WorkspaceBindingSelect } from './WorkspaceBindingSelect';
import { formatTime, useAsyncResource } from './useAsyncResource';
import './v2.css';

export interface KnowledgeCenterProps {
  api?: V2ApiClient;
  initialKnowledgeBaseId?: string;
  initialSourceId?: string;
}

const capabilityLabel: Record<CapabilityStatus, string> = {
  ready: '可用',
  configured: '已配置',
  unreachable: '不可连接',
  needs_key: '需要密钥',
  not_installed: '未安装',
  disabled: '未启用'
};

const activeIndexJobStatuses = new Set(['queued', 'running']);
const terminalIndexJobStatuses = new Set(['completed', 'failed', 'cancelled']);
function sourcePath(source: KnowledgeSource): string {
  return source.logicalPath || source.filename;
}

export function normalizeLogicalFolderInput(value: string): string {
  if (value.includes('\0') || Array.from(value).some((character) => character.charCodeAt(0) < 32)) {
    throw new Error('逻辑文件夹不能包含控制字符。');
  }
  const candidate = value.trim();
  if (!candidate) return '';
  if (candidate.length > 1024) throw new Error('逻辑文件夹不能超过 1024 个字符。');
  if (
    candidate.startsWith('/') ||
    candidate.startsWith('\\') ||
    candidate.includes('\\') ||
    /^[A-Za-z]:/.test(candidate)
  ) {
    throw new Error('逻辑文件夹必须是使用 / 分隔的相对路径。');
  }
  const segments = candidate.split('/').map((segment) => segment.trim());
  if (segments.some((segment) => !segment)) {
    throw new Error('逻辑文件夹不能包含空路径段。');
  }
  if (segments.some((segment) => segment === '.' || segment === '..')) {
    throw new Error('逻辑文件夹不能包含 . 或 .. 路径段。');
  }
  if (segments.some((segment) => segment.length > 255)) {
    throw new Error('逻辑文件夹的单个路径段不能超过 255 个字符。');
  }
  return segments.join('/');
}

function CapabilityCard({ capability }: { capability: Capability }) {
  return (
    <article className="v2-card v2-capability-card">
      <div className="v2-card__icon"><Database /></div>
      <div><strong>{capability.name}</strong><span>{capability.category}</span></div>
      <span className={`v2-status is-${capability.status}`}>{capabilityLabel[capability.status]}</span>
      {capability.detail && <p>{capability.detail}</p>}
    </article>
  );
}

export function KnowledgeCenter({
  api = v2Api, initialKnowledgeBaseId, initialSourceId
}: KnowledgeCenterProps) {
  const [showTrash, setShowTrash] = useState(false);
  const [showSourceTrash, setShowSourceTrash] = useState(false);
  const capabilities = useAsyncResource(() => api.getCapabilities(), [api]);
  const knowledgeBases = useAsyncResource(() => api.listKnowledgeBases(), [api]);
  const trashedKnowledgeBases = useAsyncResource(
    () => showTrash
      ? api.listKnowledgeBases(true).then((items) => items.filter((item) => item.deletedAt))
      : Promise.resolve([]),
    [api, showTrash]
  );
  const [selectedId, setSelectedId] = useState(initialKnowledgeBaseId ?? '');
  const [newName, setNewName] = useState('');
  const [uploadFolder, setUploadFolder] = useState('');
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');
  const [pendingSourceDelete, setPendingSourceDelete] = useState('');
  const [pendingKnowledgeBaseDelete, setPendingKnowledgeBaseDelete] = useState(false);
  const [previewTarget, setPreviewTarget] = useState<KnowledgePreviewTarget>();
  const [indexJobs, setIndexJobs] = useState<Record<string, Job>>({});
  const selectedIdRef = useRef(selectedId);
  const openedInitialSourceRef = useRef('');
  selectedIdRef.current = selectedId;

  useEffect(() => {
    if (!selectedId && knowledgeBases.data?.length) setSelectedId(knowledgeBases.data[0].id);
  }, [knowledgeBases.data, selectedId]);

  useEffect(() => {
    setPendingSourceDelete('');
    setPreviewTarget(undefined);
    setNotice('');
    openedInitialSourceRef.current = '';
  }, [selectedId]);

  const sources = useAsyncResource(
    () => (selectedId ? api.listKnowledgeSources(selectedId) : Promise.resolve([])),
    [api, selectedId]
  );
  const trashedSources = useAsyncResource(
    () => (selectedId && showSourceTrash
      ? api.listKnowledgeSources(selectedId, true).then((items) => items.filter((item) => item.deletedAt))
      : Promise.resolve([])),
    [api, selectedId, showSourceTrash]
  );
  const indexVersions = useAsyncResource(
    () => (selectedId ? api.listIndexVersions(selectedId) : Promise.resolve([])),
    [api, selectedId]
  );
  const selected = knowledgeBases.data?.find((item) => item.id === selectedId);
  const indexJob = selectedId ? indexJobs[selectedId] : undefined;
  const pendingSources = (sources.data ?? []).filter(
    (source) => source.status === 'uploaded' || source.status === 'parsing'
  );
  const hasPendingSource = pendingSources.length > 0;
  const pendingSourceJobIds = useMemo(() => Array.from(new Set(
    (sources.data ?? [])
      .filter((source) => source.status === 'uploaded' || source.status === 'parsing')
      .map((source) => source.jobId)
      .filter((id): id is string => !!id)
  )).sort(), [sources.data]);
  const hasUntrackedPendingSource = pendingSources.some((source) => !source.jobId);

  useEffect(() => {
    if (!initialSourceId || !selectedId) return;
    const identity = `${selectedId}:${initialSourceId}`;
    if (openedInitialSourceRef.current === identity) return;
    const source = (sources.data ?? []).find((item) => item.id === initialSourceId);
    if (!source || source.status !== 'ready') return;
    openedInitialSourceRef.current = identity;
    setPreviewTarget({
      sourceId: source.id,
      sourceVersionId: source.versionId,
      sourceKind: 'knowledge_source',
      ...(source.pageCount ? { page: 1 } : {}),
      label: sourcePath(source)
    });
  }, [initialSourceId, selectedId, sources.data]);

  useEffect(() => {
    if (!selectedId || !hasUntrackedPendingSource) return;
    let current = true;
    const timer = window.setInterval(() => {
      void Promise.all([sources.reload(), knowledgeBases.reload()]).catch((error: unknown) => {
        if (current) setNotice(error instanceof Error ? error.message : '解析状态刷新失败');
      });
    }, 1200);
    return () => {
      current = false;
      window.clearInterval(timer);
    };
  }, [hasUntrackedPendingSource, knowledgeBases.reload, selectedId, sources.reload]);

  useEffect(() => {
    if (!selectedId || !pendingSourceJobIds.length) return;
    const knowledgeBaseId = selectedId;
    let current = true;
    pendingSourceJobIds.forEach((jobId) => {
      void api.waitForJob(jobId).then(async () => {
        if (!current || selectedIdRef.current !== knowledgeBaseId) return;
        await Promise.all([sources.reload(), knowledgeBases.reload()]);
      }).catch(async (error: unknown) => {
        if (!current || selectedIdRef.current !== knowledgeBaseId) return;
        await Promise.all([sources.reload(), knowledgeBases.reload()]);
        if (current && selectedIdRef.current === knowledgeBaseId) {
          setNotice(error instanceof Error ? error.message : '资料解析任务失败');
        }
      });
    });
    return () => { current = false; };
  }, [api, knowledgeBases.reload, pendingSourceJobIds.join('|'), selectedId, sources.reload]);

  useEffect(() => {
    if (!selectedId || !indexJob || !activeIndexJobStatuses.has(indexJob.status)) return;
    const knowledgeBaseId = selectedId;
    const jobId = indexJob.id;
    let current = true;
    void api.waitForJob(jobId, (next) => {
        if (!current || selectedIdRef.current !== knowledgeBaseId) return;
        setIndexJobs((jobs) => jobs[knowledgeBaseId]?.id === jobId
          ? { ...jobs, [knowledgeBaseId]: next }
          : jobs);
      }).then(async () => {
        if (!current || selectedIdRef.current !== knowledgeBaseId) return;
        await Promise.all([indexVersions.reload(), knowledgeBases.reload()]);
      }).catch(async (error: unknown) => {
        if (current && selectedIdRef.current === knowledgeBaseId) {
          await Promise.all([indexVersions.reload(), knowledgeBases.reload()]);
          setNotice(error instanceof Error ? error.message : '索引任务状态读取失败');
        }
      });
    return () => { current = false; };
  }, [api, indexJob?.id, indexVersions.reload, knowledgeBases.reload, selectedId]);

  async function createKnowledgeBase() {
    if (!newName.trim()) return;
    setCreating(true);
    setNotice('');
    try {
      const created = await api.createKnowledgeBase({ name: newName.trim() });
      knowledgeBases.setData((items) => [...(items ?? []), created]);
      setSelectedId(created.id);
      setNewName('');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '知识库创建失败');
    } finally {
      setCreating(false);
    }
  }

  async function upload(file?: File) {
    if (!file || !selectedId) return;
    if (!/\.(pdf|md|markdown|txt)$/i.test(file.name)) {
      setNotice('首发仅支持 PDF、Markdown 和 TXT 文件。');
      return;
    }
    setBusy(`upload:${file.name}`);
    setNotice('');
    try {
      if (!selected) throw new Error('知识库已变化，请刷新后重试。');
      const logicalFolder = normalizeLogicalFolderInput(uploadFolder);
      const source = await api.uploadKnowledgeSource(
        selectedId, file, selected.revision, logicalFolder || undefined
      );
      await sources.reload();
      await knowledgeBases.reload();
      setUploadFolder('');
      setNotice(source.jobId ? `资料已保存，后台解析任务 ${source.jobId} 已入队。` : '资料已保存并进入后台解析队列。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '文件上传失败');
    } finally {
      setBusy('');
    }
  }

  async function retrySource(source: KnowledgeSource) {
    if (!selectedId) return;
    const busyKey = `retry:${source.id}`;
    setBusy(busyKey);
    setNotice('');
    try {
      const retried = await api.retryKnowledgeSource(selectedId, source.id, source.revision);
      sources.setData((items) => items?.map((item) => item.id === retried.id ? retried : item));
      await knowledgeBases.reload();
      setNotice(retried.jobId ? `重试任务 ${retried.jobId} 已入队。` : '资料解析重试已入队。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '资料解析重试失败');
      await sources.reload();
    } finally {
      setBusy((value) => value === busyKey ? '' : value);
    }
  }

  async function replaceSource(source: KnowledgeSource, file?: File) {
    if (!selectedId || !file) return;
    if (!/\.(pdf|md|markdown|txt)$/i.test(file.name)) {
      setNotice('首发仅支持 PDF、Markdown 和 TXT 文件。');
      return;
    }
    const busyKey = `replace:${source.id}`;
    setBusy(busyKey);
    setNotice('新版本已进入后台解析；解析成功前旧版本与现有索引继续服务。');
    try {
      const replaced = await api.replaceKnowledgeSource(
        selectedId, source.id, file, source.revision
      );
      sources.setData((items) => items?.map((item) => item.id === replaced.id ? replaced : item));
      await knowledgeBases.reload();
      setNotice('新资料版本解析完成并已原子切换；请按需构建新索引。');
    } catch (error) {
      setNotice(`${error instanceof Error ? error.message : '资料替换失败'}；旧版本仍保持可用。`);
      await sources.reload();
    } finally {
      setBusy((value) => value === busyKey ? '' : value);
    }
  }

  function previewSource(source: KnowledgeSource) {
    setPreviewTarget({
      sourceId: source.id,
      sourceVersionId: source.versionId,
      sourceKind: 'knowledge_source',
      ...(source.pageCount ? { page: 1 } : {}),
      label: sourcePath(source)
    });
  }

  async function removeSource(sourceId: string) {
    if (!selectedId) return;
    setBusy(`delete:${sourceId}`);
    setNotice('');
    try {
      const source = (sources.data ?? []).find((item) => item.id === sourceId);
      if (!source) throw new Error('资料已变化，请刷新后重试。');
      await api.deleteKnowledgeSource(selectedId, sourceId, source.revision);
      setPendingSourceDelete('');
      await Promise.all([sources.reload(), trashedSources.reload()]);
      await knowledgeBases.reload();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '删除资料失败');
    } finally {
      setBusy('');
    }
  }

  async function restoreSource(source: KnowledgeSource) {
    if (!selectedId) return;
    setBusy(`restore:${source.id}`);
    setNotice('');
    try {
      await api.restoreKnowledgeSource(selectedId, source.id, source.revision);
      await Promise.all([sources.reload(), trashedSources.reload(), knowledgeBases.reload()]);
      setNotice('资料及其原始 CAS、版本和来源锚点已恢复。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '资料恢复失败');
      await trashedSources.reload();
    } finally {
      setBusy('');
    }
  }

  async function trashKnowledgeBase() {
    if (!selected) return;
    setBusy(`delete-kb:${selected.id}`);
    setNotice('');
    try {
      await api.deleteKnowledgeBase(selected.id, selected.revision);
      setSelectedId('');
      setPendingKnowledgeBaseDelete(false);
      await Promise.all([knowledgeBases.reload(), trashedKnowledgeBases.reload()]);
      setNotice('知识库已移入回收站；子资料、版本、索引和 CAS 均完整保留。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '知识库移入回收站失败');
      await knowledgeBases.reload();
    } finally {
      setBusy('');
    }
  }

  async function restoreKnowledgeBase(item: KnowledgeBase) {
    setBusy(`restore-kb:${item.id}`);
    setNotice('');
    try {
      const restored = await api.restoreKnowledgeBase(item.id, item.revision);
      await Promise.all([knowledgeBases.reload(), trashedKnowledgeBases.reload()]);
      setSelectedId(restored.id);
      setShowTrash(false);
      setNotice('知识库及全部子内容已恢复。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '知识库恢复失败');
      await trashedKnowledgeBases.reload();
    } finally {
      setBusy('');
    }
  }

  async function buildIndex(engine: string) {
    if (!selectedId) return;
    const knowledgeBaseId = selectedId;
    const busyKey = `build-index:${knowledgeBaseId}`;
    setBusy(busyKey);
    setNotice('');
    try {
      if (!selected) throw new Error('知识库已变化，请刷新后重试。');
      const job = await api.buildKnowledgeIndex(knowledgeBaseId, engine, selected.revision);
      setIndexJobs((jobs) => ({ ...jobs, [knowledgeBaseId]: job }));
      if (terminalIndexJobStatuses.has(job.status)) {
        const reloads: Array<Promise<void>> = [knowledgeBases.reload()];
        if (selectedIdRef.current === knowledgeBaseId) reloads.push(indexVersions.reload());
        await Promise.all(reloads);
        if (selectedIdRef.current === knowledgeBaseId && job.status === 'failed') {
          setNotice(job.error || '索引任务失败；当前活动索引未改变。');
        }
      } else if (selectedIdRef.current === knowledgeBaseId) {
        setNotice(`索引任务已进入队列：${job.id}`);
      }
    } catch (error) {
      if (selectedIdRef.current === knowledgeBaseId) {
        setNotice(error instanceof Error ? error.message : '索引任务创建失败');
      }
    } finally {
      setBusy((value) => value === busyKey ? '' : value);
    }
  }

  async function activateIndex(version: IndexVersion) {
    if (!selectedId) return;
    setBusy(`activate:${version.id}`);
    setNotice('');
    try {
      if (!selected) throw new Error('知识库已变化，请刷新后重试。');
      await api.activateIndexVersion(selectedId, version.id, selected.revision);
      await Promise.all([indexVersions.reload(), knowledgeBases.reload()]);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '索引切换失败；当前活动索引未改变');
    } finally {
      setBusy('');
    }
  }

  const retrievalCapabilities = (capabilities.data ?? []).filter((item) => item.category === 'retrieval');
  const readyEngines = retrievalCapabilities.filter((item) => item.status === 'ready');

  return (
    <section className="v2-surface v2-knowledge" aria-label="知识中心">
      <header className="v2-page-header">
        <div><span className="v2-eyebrow">Research Knowledge</span><h1>知识中心</h1><p>统一管理来源、解析状态和可回滚的检索索引。</p></div>
        <div className="v2-inline-actions"><button className="v2-button" onClick={() => setShowTrash((value) => !value)} aria-pressed={showTrash}><Trash2 />知识库回收站</button><button className="v2-button" onClick={() => void Promise.all([capabilities.reload(), knowledgeBases.reload()])}><RefreshCw />刷新状态</button></div>
      </header>
      {notice && <div className="v2-banner" role="status">{notice}</div>}

      <section className="v2-section">
        <div className="v2-section__heading"><div><h2>检索能力</h2><p>不可用的引擎保留能力声明，但不会显示为已就绪。</p></div></div>
        {capabilities.error && <button className="v2-error" onClick={() => void capabilities.reload()}>能力检测失败：{capabilities.error}（重试）</button>}
        <div className="v2-card-grid v2-card-grid--capabilities">
          {(capabilities.data ?? []).map((capability) => <CapabilityCard key={capability.id} capability={capability} />)}
        </div>
      </section>

      <div className="v2-knowledge__workspace">
        <aside className="v2-panel v2-kb-list">
          <div className="v2-panel__heading"><strong>知识库</strong><span>{knowledgeBases.data?.length ?? 0}</span></div>
          <div className="v2-inline-form"><input aria-label="新知识库名称" value={newName} onChange={(event) => setNewName(event.target.value)} placeholder="新知识库名称" onKeyDown={(event) => { if (event.key === 'Enter') void createKnowledgeBase(); }} /><button className="v2-icon-button" onClick={() => void createKnowledgeBase()} disabled={creating || !newName.trim()} aria-label="创建知识库"><FolderPlus /></button></div>
          {knowledgeBases.error && <button className="v2-error" onClick={() => void knowledgeBases.reload()}>{knowledgeBases.error}</button>}
          <div className="v2-list">
            {(knowledgeBases.data ?? []).map((kb: KnowledgeBase) => (
              <button key={kb.id} className={`v2-list-item ${kb.id === selectedId ? 'is-active' : ''}`} onClick={() => setSelectedId(kb.id)}>
                <span className="v2-list-item__row"><strong>{kb.name}</strong><span className={`v2-dot is-${kb.status}`} /></span>
                <span>{kb.sourceCount} 个来源 · {kb.status}</span><small>{formatTime(kb.updatedAt)}</small>
              </button>
            ))}
          </div>
          {showTrash && <section className="v2-trash-panel" aria-label="知识库回收站">{(trashedKnowledgeBases.data ?? []).map((item) => <article key={item.id}><div><strong>{item.name}</strong><small>{item.sourceCount} 个保留来源 · {formatTime(item.deletedAt)}</small></div><button className="v2-button v2-button--quiet" onClick={() => void restoreKnowledgeBase(item)} disabled={!!busy}><ArchiveRestore />恢复</button></article>)}{!trashedKnowledgeBases.loading && !(trashedKnowledgeBases.data ?? []).length && <p>回收站为空。</p>}</section>}
        </aside>

        <main className="v2-kb-detail">
          {!selected ? <div className="v2-empty"><Database /><strong>创建或选择知识库</strong></div> : (
            <>
              <div className="v2-section__heading"><div><span className="v2-eyebrow">Knowledge Base</span><h2>{selected.name}</h2><p>{selected.description || '暂无说明'}</p></div><div className="v2-source-upload"><input aria-label="逻辑文件夹，可选" value={uploadFolder} onChange={(event) => setUploadFolder(event.target.value)} placeholder="逻辑文件夹，例如 实验/2026" disabled={!!busy} /><div className="v2-inline-actions"><button className="v2-button v2-button--quiet" onClick={() => setPendingKnowledgeBaseDelete(true)} disabled={!!busy}><Trash2 />删除知识库</button><label className="v2-button v2-button--primary"><Upload />{busy.startsWith('upload:') ? '上传中…' : '添加资料'}<input className="v2-visually-hidden" type="file" accept=".pdf,.md,.markdown,.txt" disabled={!!busy} onChange={(event) => { void upload(event.target.files?.[0]); event.target.value = ''; }} /></label></div></div></div>
              <WorkspaceBindingSelect
                api={api}
                assetKind="knowledge_base"
                assetId={selected.id}
                initialWorkspaceIds={selected.workspaceIds}
              />
              {pendingKnowledgeBaseDelete && <div className="v2-inline-confirm" role="alert"><span>只移入回收站，不会删除任何子资料、索引或 CAS 文件。</span><button className="v2-button v2-button--danger" onClick={() => void trashKnowledgeBase()}>确认删除</button><button className="v2-button v2-button--quiet" onClick={() => setPendingKnowledgeBaseDelete(false)}>取消</button></div>}

              <div className="v2-tabs" aria-label="知识库内容概览"><span className="is-active">资料 {sources.data?.length ?? 0}</span><span>索引版本 {indexVersions.data?.length ?? 0}</span></div>
              <section className="v2-subsection">
                <div className="v2-subsection__heading"><h3>来源与解析</h3><div className="v2-inline-actions"><button className="v2-button v2-button--quiet" onClick={() => setShowSourceTrash((value) => !value)} aria-pressed={showSourceTrash}><Trash2 />资料回收站</button><button className="v2-icon-button" onClick={() => void sources.reload()} aria-label="刷新资料"><RefreshCw /></button></div></div>
                {sources.loading && <div className="v2-loading"><LoaderCircle />加载资料…</div>}
                {sources.error && <button className="v2-error" onClick={() => void sources.reload()}>{sources.error}（重试）</button>}
                <KnowledgeSourceTree
                  sources={sources.data ?? []}
                  busy={busy}
                  pendingDeleteId={pendingSourceDelete}
                  onPreview={previewSource}
                  onRetry={(source) => void retrySource(source)}
                  onReplace={(source, file) => void replaceSource(source, file)}
                  onRequestDelete={setPendingSourceDelete}
                  onConfirmDelete={(sourceId) => void removeSource(sourceId)}
                  onCancelDelete={() => setPendingSourceDelete('')}
                />
                {showSourceTrash && <section className="v2-trash-panel" aria-label="资料回收站">{(trashedSources.data ?? []).map((source) => <article key={source.id}><div><strong>{source.filename}</strong><small>v{source.versionId} · {formatTime(source.deletedAt)}</small></div><button className="v2-button v2-button--quiet" onClick={() => void restoreSource(source)} disabled={!!busy}><ArchiveRestore />恢复</button></article>)}{!trashedSources.loading && !(trashedSources.data ?? []).length && <p>资料回收站为空。</p>}</section>}
              </section>

              <section className="v2-subsection">
                <div className="v2-subsection__heading"><div><h3>索引版本</h3><p>新索引完成并手动激活前，当前版本继续服务。</p></div><select aria-label="构建索引引擎" defaultValue="" onChange={(event) => { if (event.target.value) void buildIndex(event.target.value); event.target.value = ''; }} disabled={hasPendingSource || busy === `build-index:${selectedId}` || Boolean(indexJob && activeIndexJobStatuses.has(indexJob.status))}><option value="">构建新索引…</option>{readyEngines.map((engine) => <option key={engine.id} value={engine.id}>{engine.name}</option>)}</select></div>
                {hasPendingSource && <div className="v2-banner v2-banner--warning"><LoaderCircle />资料仍在后台解析；完成后才可构建新索引。</div>}
                {!readyEngines.length && !capabilities.loading && <div className="v2-banner v2-banner--warning"><AlertTriangle />没有可用检索引擎；请运行 doctor 或配置所需密钥。</div>}
                {indexVersions.error && <button className="v2-error" onClick={() => void indexVersions.reload()}>{indexVersions.error}（重试）</button>}
                {indexJob && <div className={`v2-job v2-index-job is-${indexJob.status}`} role="status" aria-live="polite">{indexJob.status === 'failed' || indexJob.status === 'cancelled' ? <AlertTriangle /> : indexJob.status === 'completed' ? <CheckCircle2 /> : <LoaderCircle />}<div><strong>{indexJob.stage || '构建检索索引'}</strong><span>{indexJob.error || indexJob.message || indexJob.status}</span><progress value={indexJob.progress} max={1} aria-label={`${selected.name} 索引构建进度`} /></div><span className={`v2-status is-${indexJob.status}`}>{indexJob.status}</span></div>}
                <div className="v2-version-list">{(indexVersions.data ?? []).map((version) => <article key={version.id} className="v2-version"><div>{version.status === 'active' ? <CheckCircle2 /> : version.status === 'failed' ? <AlertTriangle /> : <Database />}<span><strong>v{version.version} · {version.engine}</strong><small>{version.documentCount} 文档 / {version.chunkCount} 分块 · {formatTime(version.createdAt)}</small>{version.error && <em>{version.error}</em>}</span></div><span className={`v2-status is-${version.status}`}>{version.status}</span>{version.status === 'ready' && <button className="v2-button v2-button--quiet" onClick={() => void activateIndex(version)} disabled={busy === `activate:${version.id}`}><RotateCcw />切换到此版本</button>}</article>)}</div>
              </section>
            </>
          )}
        </main>
      </div>
      <KnowledgeSourcePreviewDialog api={api} target={previewTarget} onClose={() => setPreviewTarget(undefined)} />
    </section>
  );
}
