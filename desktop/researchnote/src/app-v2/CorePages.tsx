import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Archive, ArchiveRestore, CheckCircle2, FilePenLine, KeyRound, Pencil, Plus, RefreshCw, Search, Server, Shield, Trash2, UploadCloud, X } from 'lucide-react';
import { type FormEvent, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  v2Api,
  type AssetRef,
  type ModelProfile,
  type ModelProfileInput,
  type WebSearchConfig
} from '../lib/v2';
import {
  KnowledgeSourcePreviewDialog,
  type KnowledgePreviewTarget
} from '../features/v2/KnowledgeSourcePreviewDialog';
import { knowledgePreviewTargetFromAsset } from '../features/v2/VersionedAssetRefs';
import { MigrationCenter } from './MigrationCenter';
import { researchAppFetch } from '../lib/researchAppFetch';

type ApiRecord = Record<string, unknown>;

async function requestWithResponse<T>(
  path: string,
  init?: RequestInit
): Promise<{ data: T; response: Response }> {
  const headers = new Headers(init?.headers);
  headers.set('accept', 'application/json');
  if (init?.body && !(init.body instanceof FormData)) headers.set('content-type', 'application/json');
  const response = await researchAppFetch(path, { ...init, headers });
  const payload = await response.json().catch(() => null) as ApiRecord | T | null;
  if (!response.ok) {
    const errorPayload = payload && typeof payload === 'object' ? payload as ApiRecord : {};
    const detail = errorPayload.detail;
    const nestedMessage =
      detail &&
      typeof detail === 'object' &&
      'message' in detail &&
      typeof detail.message === 'string'
        ? detail.message
        : '';
    const message =
      (typeof detail === 'string' && detail) ||
      (typeof errorPayload.message === 'string' && errorPayload.message) ||
      nestedMessage ||
      `请求失败（${response.status}）`;
    throw new Error(message);
  }
  return { data: payload as T, response };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await requestWithResponse<T>(path, init)).data;
}

function toList<T>(payload: T[] | { items?: T[]; capabilities?: T[] }): T[] {
  if (Array.isArray(payload)) return payload;
  return payload.items ?? payload.capabilities ?? [];
}

function formatTime(value: unknown): string {
  if (typeof value !== 'string') return '';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN');
}

function useHashTarget(itemCount: number) {
  const location = useLocation();
  useEffect(() => {
    if (!location.hash || itemCount < 1) return;
    let identifier = location.hash.slice(1);
    try { identifier = decodeURIComponent(identifier); } catch { /* keep the literal safe id */ }
    const frame = window.requestAnimationFrame(() => {
      const target = document.getElementById(identifier);
      target?.scrollIntoView?.({ block: 'center' });
      target?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [itemCount, location.hash]);
}

function entryContentText(value: unknown): string {
  if (typeof value === 'string') return value;
  if (!value || typeof value !== 'object') return '';
  const record = value as ApiRecord;
  for (const key of ['html', 'markdown', 'text', 'summary', 'note', 'content', 'description']) {
    if (typeof record[key] === 'string' && record[key]) return record[key] as string;
  }
  return JSON.stringify(value, null, 2);
}

function isImportedEntry(item: ApiRecord): boolean {
  const content = item.content;
  if (!content || typeof content !== 'object') return false;
  const migration = (content as ApiRecord)._migration;
  if (!migration || typeof migration !== 'object') return false;
  const source = (migration as ApiRecord).source;
  return source === 'keyDiaryModel' || source === 'researchDiaryLocalV1';
}

function htmlToMarkdownSource(value: string): string {
  if (!value.includes('<')) return value;
  const root = new DOMParser().parseFromString(value, 'text/html').body;
  root.querySelectorAll('script,style,iframe,object,embed').forEach((node) => node.remove());
  const render = (node: Node): string => {
    if (node.nodeType === Node.TEXT_NODE) return node.textContent ?? '';
    if (!(node instanceof HTMLElement)) return '';
    const children = Array.from(node.childNodes).map(render).join('');
    const tag = node.tagName.toLowerCase();
    if (/^h[1-6]$/.test(tag)) return `${'#'.repeat(Number(tag[1]))} ${children.trim()}\n\n`;
    if (tag === 'p' || tag === 'div' || tag === 'section' || tag === 'article') return `${children.trim()}\n\n`;
    if (tag === 'br') return '\n';
    if (tag === 'strong' || tag === 'b') return `**${children}**`;
    if (tag === 'em' || tag === 'i') return `*${children}*`;
    if (tag === 'code') return `\`${children}\``;
    if (tag === 'li') return `- ${children.trim()}\n`;
    if (tag === 'blockquote') return `${children.trim().split('\n').map((line) => `> ${line}`).join('\n')}\n\n`;
    if (tag === 'a') return `[${children || node.getAttribute('href') || '链接'}](${node.getAttribute('href') || '#'})`;
    return children;
  };
  return render(root).replace(/\n{3,}/g, '\n\n').trim();
}

export function DirectionsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [title, setTitle] = useState('');
  const [editingId, setEditingId] = useState('');
  const [editingName, setEditingName] = useState('');
  const [editingDescription, setEditingDescription] = useState('');
  const [confirmDeleteId, setConfirmDeleteId] = useState('');
  const [showTrash, setShowTrash] = useState(false);
  const [notice, setNotice] = useState('');
  const [activeWorkspaceId, setActiveWorkspaceId] = useState('');
  const workspaces = useQuery({
    queryKey: ['workspaces'],
    queryFn: () => request<ApiRecord[] | { items: ApiRecord[] }>('/api/v1/workspaces')
  });
  const trash = useQuery({
    queryKey: ['workspaces', 'trash'],
    queryFn: async () => toList(await request<ApiRecord[] | { items: ApiRecord[] }>('/api/v1/workspaces?include_deleted=true'))
      .filter((item) => Boolean(item.deleted_at ?? item.deletedAt)),
    enabled: showTrash
  });
  const activity = useQuery({
    queryKey: ['workspace-activity', activeWorkspaceId],
    queryFn: () => v2Api.listWorkspaceActivity(activeWorkspaceId),
    enabled: Boolean(activeWorkspaceId)
  });
  const createWorkspace = useMutation({
    mutationFn: (name: string) => request('/api/v1/workspaces', {
      method: 'POST',
      body: JSON.stringify({ name, description: '' })
    }),
    onSuccess: async () => {
      setTitle('');
      setNotice('研究方向已创建。');
      await queryClient.invalidateQueries({ queryKey: ['workspaces'] });
    }
  });
  const updateWorkspace = useMutation({
    mutationFn: (item: ApiRecord) => request(`/api/v1/workspaces/${encodeURIComponent(String(item.id))}`, {
      method: 'PATCH',
      headers: { 'If-Match': `"${String(item.revision)}"` },
      body: JSON.stringify({ name: editingName.trim(), description: editingDescription })
    }),
    onSuccess: async () => {
      setEditingId('');
      setNotice('研究方向已更新。');
      await queryClient.invalidateQueries({ queryKey: ['workspaces'] });
    }
  });
  const deleteWorkspace = useMutation({
    mutationFn: (item: ApiRecord) => request(`/api/v1/workspaces/${encodeURIComponent(String(item.id))}`, {
      method: 'DELETE', headers: { 'If-Match': `"${String(item.revision)}"` }
    }),
    onSuccess: async () => {
      setConfirmDeleteId('');
      setActiveWorkspaceId('');
      setNotice('研究方向已移入回收站；历史记录已保留并转为“未分类”。');
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['workspaces'] }),
        queryClient.invalidateQueries({ queryKey: ['entries'] }),
        queryClient.invalidateQueries({ queryKey: ['workspaces', 'trash'] })
      ]);
    }
  });
  const restoreWorkspace = useMutation({
    mutationFn: (item: ApiRecord) => request(`/api/v1/workspaces/${encodeURIComponent(String(item.id))}/restore`, {
      method: 'POST', headers: { 'If-Match': `"${String(item.revision)}"` }, body: '{}'
    }),
    onSuccess: async () => {
      setNotice('研究方向已恢复；此前转为未分类的记录保持未分类，避免猜测性重绑定。');
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['workspaces'] }),
        queryClient.invalidateQueries({ queryKey: ['workspaces', 'trash'] })
      ]);
    }
  });

  function beginEdit(item: ApiRecord) {
    setEditingId(String(item.id));
    setEditingName(String(item.name ?? item.title ?? ''));
    setEditingDescription(String(item.description ?? ''));
    setConfirmDeleteId('');
  }

  const items = workspaces.data ? toList(workspaces.data) : [];
  useHashTarget(items.length);
  return (
    <div className="v2-page-stack">
      <header className="v2-page-header">
        <div><p className="v2-eyebrow">Project Axis</p><h1>研究方向</h1><p>方向继续作为日程、实验、文献、进度、写作和资料的统一项目轴。</p></div>
        <form className="v2-inline-create" onSubmit={(event) => {
          event.preventDefault();
          if (title.trim()) createWorkspace.mutate(title.trim());
        }}>
          <input value={title} onChange={(event) => setTitle(event.target.value)} placeholder="新研究方向名称" aria-label="新研究方向名称" />
          <button className="v2-button primary" disabled={!title.trim() || createWorkspace.isPending}><Plus size={18} /> 新建方向</button>
          <button type="button" className="v2-button secondary" aria-pressed={showTrash} onClick={() => setShowTrash((value) => !value)}><Trash2 size={18} />回收站</button>
        </form>
      </header>
      {notice ? <p className="v2-success" role="status">{notice}</p> : null}
      {workspaces.isError ? <p className="v2-error" role="alert">无法读取研究方向：{workspaces.error.message}</p> : null}
      {[createWorkspace, updateWorkspace, deleteWorkspace, restoreWorkspace].some((mutation) => mutation.isError) ? <p className="v2-error" role="alert">方向操作失败，请刷新最新修订后重试。</p> : null}
      <section className="v2-entity-grid">
        {items.map((item) => (
          <article key={String(item.id)} id={`workspace-${String(item.id)}`} tabIndex={-1}>
            <span className="v2-entity-icon"><Archive /></span>
            {editingId === String(item.id) ? <form className="v2-direction-edit" onSubmit={(event) => { event.preventDefault(); if (editingName.trim()) updateWorkspace.mutate(item); }}>
              <label>方向名称<input aria-label={`编辑方向 ${String(item.name ?? item.title)} 名称`} value={editingName} onChange={(event) => setEditingName(event.target.value)} /></label>
              <label>方向说明<textarea aria-label={`编辑方向 ${String(item.name ?? item.title)} 说明`} rows={3} value={editingDescription} onChange={(event) => setEditingDescription(event.target.value)} /></label>
              <div className="v2-action-row"><button className="v2-button primary" disabled={!editingName.trim() || updateWorkspace.isPending}>保存</button><button type="button" className="v2-button secondary" onClick={() => setEditingId('')}>取消</button></div>
            </form> : <>
              <h2>{String(item.title ?? item.name ?? '未命名方向')}</h2>
              <p>{String(item.description ?? '尚未添加方向说明')}</p>
              <small>{Number(item.activityCount ?? 0)} 项关联活动 · {formatTime(item.updated_at ?? item.updatedAt)}</small>
              <div className="v2-action-row"><button className="v2-button secondary" aria-pressed={activeWorkspaceId === String(item.id)} onClick={() => setActiveWorkspaceId((current) => current === String(item.id) ? '' : String(item.id))}><Search size={16} />聚合内容</button><button className="v2-button secondary" onClick={() => beginEdit(item)}><Pencil size={16} />编辑</button><button className="v2-button danger" onClick={() => { setConfirmDeleteId(String(item.id)); setEditingId(''); }}><Trash2 size={16} />删除</button></div>
              {confirmDeleteId === String(item.id) ? <div className="v2-inline-confirm" role="alert"><span>删除方向后，关联记录会保留并转为“未分类”。</span><button className="v2-button danger" disabled={deleteWorkspace.isPending} onClick={() => deleteWorkspace.mutate(item)}>确认删除</button><button className="v2-button secondary" onClick={() => setConfirmDeleteId('')}>取消</button></div> : null}
            </>}
          </article>
        ))}
        {!workspaces.isLoading && !workspaces.isError && items.length === 0 ? <p className="v2-empty">尚无方向。可先迁移旧数据或创建新方向。</p> : null}
      </section>
      {activeWorkspaceId ? <section className="v2-trash-panel" aria-label="研究方向聚合内容">
        <div className="v2-page-header">
          <div><p className="v2-eyebrow">Direction Activity</p><h2>{String(items.find((item) => String(item.id) === activeWorkspaceId)?.name ?? '研究方向')}的聚合内容</h2><p>科研记录与写作、知识、学习和书本资产按最近更新时间排列。</p></div>
          <button className="v2-button secondary" onClick={() => void activity.refetch()} disabled={activity.isFetching}><RefreshCw size={16} />刷新</button>
        </div>
        {activity.isError ? <p className="v2-error" role="alert">方向聚合读取失败：{activity.error.message}</p> : null}
        <div className="v2-record-list">
          {(activity.data ?? []).map((item) => <article key={`${item.kind}:${item.id}`}><span className="v2-record-kind">{item.kind}</span><div><h3>{item.title}</h3><button className="v2-button secondary" onClick={() => navigate(item.href)}>打开内容</button></div><time>{formatTime(item.updatedAt)}</time></article>)}
          {!activity.isLoading && !activity.isError && !(activity.data ?? []).length ? <p className="v2-empty">这个方向尚无关联内容。</p> : null}
        </div>
      </section> : null}
      {showTrash ? <section className="v2-trash-panel" aria-label="研究方向回收站"><h2>研究方向回收站</h2>{trash.isError ? <p className="v2-error">回收站读取失败：{trash.error.message}</p> : null}{(trash.data ?? []).map((item) => <article key={String(item.id)}><div><strong>{String(item.name ?? item.title ?? '未命名方向')}</strong><span>{formatTime(item.deleted_at ?? item.deletedAt)}</span></div><button className="v2-button secondary" disabled={restoreWorkspace.isPending} onClick={() => restoreWorkspace.mutate(item)}><ArchiveRestore size={16} />恢复</button></article>)}{!trash.isLoading && !(trash.data ?? []).length ? <p className="v2-empty">回收站为空。</p> : null}</section> : null}
    </div>
  );
}

export function RecordsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<ApiRecord | null>(null);
  const [showTrash, setShowTrash] = useState(false);
  const [kind, setKind] = useState('experiment');
  const [title, setTitle] = useState('');
  const [workspaceId, setWorkspaceId] = useState('');
  const [content, setContent] = useState('');
  const [previewTarget, setPreviewTarget] = useState<KnowledgePreviewTarget>();
  const entries = useQuery({
    queryKey: ['entries'],
    queryFn: () => request<ApiRecord[] | { items: ApiRecord[] }>('/api/v1/entries')
  });
  const workspaces = useQuery({
    queryKey: ['workspaces'],
    queryFn: () => request<ApiRecord[]>('/api/v1/workspaces')
  });
  const assetRefs = useQuery({
    queryKey: ['asset-refs'],
    queryFn: () => request<AssetRef[]>('/api/v1/assets')
  });
  const trash = useQuery({
    queryKey: ['entries', 'trash'],
    queryFn: () => request<ApiRecord[]>('/api/v1/entries/trash'),
    enabled: showTrash
  });
  const clearEditor = () => {
    setEditing(null); setKind('experiment'); setTitle(''); setWorkspaceId(''); setContent('');
  };
  const saveEntry = useMutation({
    mutationFn: () => {
      const body = JSON.stringify({ kind, title: title.trim(), workspace_id: workspaceId || null, content: { format: 'html', html: content } });
      return editing?.id
        ? request<ApiRecord>(`/api/v1/entries/${encodeURIComponent(String(editing.id))}`, {
            method: 'PATCH', headers: { 'If-Match': `"${String(editing.revision)}"` }, body
          })
        : request<ApiRecord>('/api/v1/entries', { method: 'POST', body });
    },
    onSuccess: async () => {
      clearEditor();
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['entries'] }),
        queryClient.invalidateQueries({ queryKey: ['asset-refs'] })
      ]);
    }
  });
  const deleteEntry = useMutation({
    mutationFn: (item: ApiRecord) => request(`/api/v1/entries/${encodeURIComponent(String(item.id))}`, {
      method: 'DELETE', headers: { 'If-Match': `"${String(item.revision)}"` }
    }),
    onSuccess: async () => {
      clearEditor();
      await queryClient.invalidateQueries({ queryKey: ['entries'] });
    }
  });
  const restoreEntry = useMutation({
    mutationFn: (item: ApiRecord) => request(`/api/v1/entries/${encodeURIComponent(String(item.id))}/restore`, {
      method: 'POST', headers: { 'If-Match': `"${String(item.revision)}"` }, body: '{}'
    }),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['entries'] }),
        queryClient.invalidateQueries({ queryKey: ['entries', 'trash'] })
      ]);
    }
  });
  const sendToWriting = useMutation({
    mutationFn: async (item: ApiRecord) => {
      const raw = entryContentText(item.content);
      const markdown = htmlToMarkdownSource(raw);
      const assets = await request<AssetRef[]>('/api/v1/assets');
      const source = assets.find((asset) => asset.kind === 'entry' && asset.id === String(item.id));
      return v2Api.createDocument({
        title: String(item.title || '未命名记录'),
        content: `# ${String(item.title || '未命名记录')}\n\n${markdown}\n\n---\n\n> 来源：ResearchApp 科研记录（只读副本）`,
        assets: source ? [source] : []
      });
    },
    onSuccess: (document) => navigate(`/writing/${document.id}`)
  });
  const beginEdit = (item?: ApiRecord) => {
    setEditing(item ?? {});
    setKind(String(item?.kind ?? 'experiment'));
    setTitle(String(item?.title ?? ''));
    setWorkspaceId(String(item?.workspace_id ?? ''));
    setContent(entryContentText(item?.content));
  };
  const items = entries.data ? toList(entries.data) : [];
  useHashTarget(items.length);
  return (
    <div className="v2-page-stack">
      <header className="v2-page-header"><div><p className="v2-eyebrow">Research Log</p><h1>日程与研究记录</h1><p>统一查看按方向绑定的实验、文献、进度、日程和灵感。</p></div><div className="v2-action-row"><button className="v2-button secondary" onClick={() => setShowTrash((value) => !value)}><ArchiveRestore size={18} />{showTrash ? '收起回收站' : '回收站'}</button><button className="v2-button primary" onClick={() => beginEdit()}><Plus size={18} />新建记录</button></div></header>
      {entries.isError ? <p className="v2-error">无法读取记录：{entries.error.message}</p> : null}
      {editing ? <form className="v2-record-editor" onSubmit={(event) => { event.preventDefault(); if (title.trim()) saveEntry.mutate(); }}>
        <div className="v2-record-editor__heading"><div><p className="v2-eyebrow">{editing.id ? 'Edit Entry' : 'New Entry'}</p><h2>{editing.id ? '编辑科研记录' : '创建科研记录'}</h2></div><button type="button" className="v2-icon-button" onClick={clearEditor} aria-label="关闭记录编辑器"><X /></button></div>
        <label>类型<select value={kind} onChange={(event) => setKind(event.target.value)}><option value="schedule">日程</option><option value="experiment">实验</option><option value="literature">文献</option><option value="progress">进度</option><option value="inspiration">灵感</option><option value="note">笔记</option><option value="flow">流程图</option><option value="table">表格</option><option value="mindmap">思维导图</option><option value="draft">草稿</option><option value="failure">失败复盘</option></select></label>
        <label>研究方向<select value={workspaceId} onChange={(event) => setWorkspaceId(event.target.value)}><option value="">未分类</option>{(workspaces.data ?? []).map((workspace) => <option key={String(workspace.id)} value={String(workspace.id)}>{String(workspace.name ?? workspace.title)}</option>)}</select></label>
        <label className="is-wide">标题<input value={title} onChange={(event) => setTitle(event.target.value)} required /></label>
        <label className="is-wide">内容<textarea rows={10} value={content} onChange={(event) => setContent(event.target.value)} placeholder="可粘贴现有 HTML；旧日记不会被改写" /></label>
        <div className="v2-action-row is-wide"><button className="v2-button primary" disabled={!title.trim() || saveEntry.isPending}>{saveEntry.isPending ? '保存中…' : '保存记录'}</button><button type="button" className="v2-button secondary" onClick={clearEditor}>取消</button></div>
        {saveEntry.isError ? <p className="v2-error is-wide" role="alert">保存失败：{saveEntry.error.message}</p> : null}
      </form> : null}
      <section className="v2-record-list">
        {items.map((item) => {
          const imported = isImportedEntry(item);
          const sourceAsset = (assetRefs.data ?? []).find(
            (asset) => asset.kind === 'entry' && asset.id === String(item.id)
          );
          return (
            <article key={String(item.id)} id={`entry-${String(item.id)}`} tabIndex={-1}>
              <span className="v2-record-kind">{String(item.kind ?? item.type ?? '记录')}</span>
              <div><h2>{String(item.title ?? '未命名记录')}</h2><p>{entryContentText(item.content).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').slice(0, 180)}</p>{imported ? <small className="v2-muted-copy">迁移来源只读，完整结构与来源信息保留在固定版本中。</small> : null}<div className="v2-record-actions">{!imported ? <button className="v2-button secondary" onClick={() => beginEdit(item)}><Pencil size={16} />编辑</button> : null}{imported ? <button className="v2-button secondary" disabled={!sourceAsset} onClick={() => { if (sourceAsset) setPreviewTarget(knowledgePreviewTargetFromAsset(sourceAsset)); }}><Search size={16} />查看固定版本</button> : null}<button className="v2-button secondary" onClick={() => sendToWriting.mutate(item)} disabled={sendToWriting.isPending}><FilePenLine size={16} />发送到写作</button><button className="v2-button danger" onClick={() => deleteEntry.mutate(item)} disabled={deleteEntry.isPending}><Trash2 size={16} />移入回收站</button></div></div>
              <time>{formatTime(item.updated_at ?? item.updatedAt ?? item.date)}</time>
            </article>
          );
        })}
        {!entries.isLoading && !entries.isError && items.length === 0 ? <p className="v2-empty">后端尚无记录。迁移旧数据后会在这里统一检索。</p> : null}
      </section>
      {deleteEntry.isError ? <p className="v2-error" role="alert">移入回收站失败：{deleteEntry.error.message}</p> : null}
      {showTrash ? <section className="v2-trash-panel" aria-label="科研记录回收站"><h2>回收站</h2>{trash.isError ? <p className="v2-error">回收站读取失败：{trash.error.message}</p> : null}{(trash.data ?? []).map((item) => <article key={String(item.id)}><div><strong>{String(item.title ?? '未命名记录')}</strong><span>{formatTime(item.deleted_at)}</span></div><button className="v2-button secondary" onClick={() => restoreEntry.mutate(item)} disabled={restoreEntry.isPending}><ArchiveRestore size={16} />恢复</button></article>)}{!trash.isLoading && !trash.data?.length ? <p className="v2-empty">回收站为空。</p> : null}</section> : null}
      {restoreEntry.isError ? <p className="v2-error" role="alert">恢复失败：{restoreEntry.error.message}</p> : null}
      {sendToWriting.isError ? <p className="v2-error" role="alert">发送到写作失败：{sendToWriting.error.message}</p> : null}
      <KnowledgeSourcePreviewDialog api={v2Api} target={previewTarget} onClose={() => setPreviewTarget(undefined)} />
    </div>
  );
}

export function SearchPage() {
  const navigate = useNavigate();
  const [draft, setDraft] = useState('');
  const [query, setQuery] = useState('');
  const results = useQuery({
    queryKey: ['global-search', query],
    queryFn: () => request<ApiRecord[] | { items: ApiRecord[] }>(`/api/v1/search?q=${encodeURIComponent(query)}`),
    enabled: Boolean(query)
  });
  const items = results.data ? toList(results.data) : [];
  return (
    <div className="v2-page-stack">
      <header className="v2-page-header"><div><p className="v2-eyebrow">Search & Trace</p><h1>全局搜索</h1><p>结果保留研究方向、对象版本和可跳转来源。</p></div></header>
      <form className="v2-search-box" onSubmit={(event) => { event.preventDefault(); setQuery(draft.trim()); }}>
        <Search aria-hidden="true" /><input autoFocus value={draft} onChange={(event) => setDraft(event.target.value)} placeholder="搜索记录、写作、知识、学习空间和书页" aria-label="全局搜索关键词" /><button className="v2-button primary">搜索</button>
      </form>
      {results.isError ? <p className="v2-error">搜索失败：{results.error.message}</p> : null}
      <section className="v2-record-list">
        {items.map((item) => {
          const resultTitle = String(item.title ?? '未命名');
          const href = typeof item.href === 'string' && item.href.startsWith('/') ? item.href : '';
          return <article key={`${String(item.kind ?? item.type)}-${String(item.id)}`}><span className="v2-record-kind">{String(item.kind ?? item.type ?? '内容')}</span><div><h2>{resultTitle}</h2><p>{String(item.preview ?? item.content ?? '')}</p>{href ? <button className="v2-button secondary" onClick={() => navigate(href)} aria-label={`打开搜索结果 ${resultTitle}`}>打开来源</button> : null}</div></article>;
        })}
        {query && !results.isLoading && !results.isError && items.length === 0 ? <p className="v2-empty">没有匹配结果。</p> : null}
      </section>
    </div>
  );
}

export function SyncBackupPage() {
  type BackupCatalogItem = {
    filename: string;
    bytes: number;
    modifiedAt: string;
  };
  type BackupVerification = {
    filename: string;
    archiveSha256: string;
    format: string;
    createdAt?: string | null;
    schemaVersion?: number | null;
    membersVerified: number;
    counts?: Record<string, number> | null;
    secretsIncluded: boolean;
  };
  type PendingRestore = {
    status: 'pending';
    filename: string;
    archiveSha256: string;
    requestedAt: string;
    restartRequired: boolean;
  };
  type PendingRestoreResponse = PendingRestore | {
    status: 'idle';
    restartRequired: false;
  };
  type RestoreMutationResult = {
    status: string;
    filename?: string;
    archive?: string;
    archiveSha256?: string;
    restartRequired?: boolean;
  };
  type TrashSummary = {
    etag: string;
    canPurge: boolean;
    confirmationPhrase: string;
    directCounts: Record<string, number>;
    dependencyCounts: Record<string, number>;
    entityCounts: Record<string, number>;
    totalEntityRows: number;
    ftsRows: number;
    detachedReferences: Record<string, number>;
    jobs: {
      related: number;
      statusCounts: Record<string, number>;
      active: Array<{ id: string; kind: string; status: string }>;
    };
    files: {
      casBlobs: number;
      casBytes: number;
      vectorDirectories: number;
      vectorFiles: number;
      vectorBytes: number;
      unsafePaths: number;
    };
    pendingGc: {
      items: number;
      casBlobs: number;
      vectorIndexes: number;
      bytes: number;
      maxAttempts: number;
    };
  };
  type TrashPurgeResult = {
    status: 'completed' | 'pending_gc';
    database: {
      tables: Record<string, number>;
      entityRows: number;
      ftsRows: number;
      jobs: number;
    };
    files: {
      deletedFiles: number;
      deletedBytes: number;
      pendingItems: number;
      failedItems: number;
    };
    remaining: {
      trashRows: number;
      relatedJobs: number;
      pendingGcItems: number;
      etag: string;
    };
  };

  const queryClient = useQueryClient();
  const [verifiedBackup, setVerifiedBackup] = useState<{
    verification: BackupVerification;
    etag: string;
  } | null>(null);
  const [confirmation, setConfirmation] = useState('');
  const [trashConfirmation, setTrashConfirmation] = useState('');
  const [trashArmed, setTrashArmed] = useState(false);
  const [notice, setNotice] = useState('');
  const backups = useQuery({
    queryKey: ['backups'],
    queryFn: () => request<BackupCatalogItem[] | { items?: BackupCatalogItem[]; backups?: BackupCatalogItem[] }>(
      '/api/v1/backups'
    )
  });
  const pendingRestore = useQuery({
    queryKey: ['backups', 'pending-restore'],
    queryFn: async () => {
      const { data, response } = await requestWithResponse<PendingRestoreResponse | null>(
        '/api/v1/backups/pending-restore'
      );
      if (
        response.status === 204 ||
        !data ||
        typeof data !== 'object' ||
        !('filename' in data)
      ) {
        return { restore: null, etag: '' };
      }
      return { restore: data, etag: response.headers.get('etag') ?? '' };
    }
  });
  const trash = useQuery({
    queryKey: ['trash', 'summary'],
    queryFn: async () => {
      const { data, response } = await requestWithResponse<TrashSummary>(
        '/api/v1/trash/summary'
      );
      const etag = response.headers.get('etag') ?? '';
      if (!etag || etag.startsWith('W/') || data.etag !== etag) {
        throw new Error('回收站预检缺少一致的强 ETag，已禁止永久清理。');
      }
      return { summary: data, etag };
    }
  });
  const backup = useMutation({
    mutationFn: () => request<{ filename: string }>(
      '/api/v1/backups',
      { method: 'POST', body: '{}' }
    ),
    onSuccess: async (data) => {
      setNotice(`备份已创建：${data.filename}`);
      await queryClient.invalidateQueries({ queryKey: ['backups'] });
    }
  });
  const verify = useMutation({
    mutationFn: async (filename: string) => {
      const { data, response } = await requestWithResponse<BackupVerification>(
        `/api/v1/backups/${encodeURIComponent(filename)}/verify`
      );
      const etag = response.headers.get('etag') ?? '';
      if (!etag || etag.startsWith('W/')) {
        throw new Error('验证响应缺少强 ETag，不能安全计划恢复。');
      }
      return { verification: data, etag };
    },
    onSuccess: (data) => {
      setVerifiedBackup(data);
      setConfirmation('');
      setNotice(`备份 ${data.verification.filename} 已通过完整性验证。`);
    }
  });
  const scheduleRestore = useMutation({
    mutationFn: async () => {
      if (!verifiedBackup) throw new Error('请先验证备份。');
      const filename = verifiedBackup.verification.filename;
      if (confirmation !== filename) throw new Error('确认文件名与待恢复备份不一致。');
      return request<RestoreMutationResult>(
        `/api/v1/backups/${encodeURIComponent(filename)}/schedule-restore`,
        {
          method: 'POST',
          headers: { 'If-Match': verifiedBackup.etag },
          body: JSON.stringify({ confirmFilename: filename })
        }
      );
    },
    onSuccess: async () => {
      const filename = verifiedBackup?.verification.filename ?? confirmation;
      setNotice(`已计划在下次启动时恢复 ${filename}。`);
      setVerifiedBackup(null);
      setConfirmation('');
      await pendingRestore.refetch();
    }
  });
  const cancelRestore = useMutation({
    mutationFn: async () => {
      const current = pendingRestore.data;
      if (!current?.restore || !current.etag) {
        throw new Error('待恢复状态缺少并发校验信息，请刷新后重试。');
      }
      return request<RestoreMutationResult>('/api/v1/backups/pending-restore', {
        method: 'DELETE',
        headers: { 'If-Match': current.etag }
      });
    },
    onSuccess: async () => {
      setNotice('已取消下次启动恢复，备份文件仍保留在本机。');
      await pendingRestore.refetch();
    }
  });
  const emptyTrash = useMutation({
    mutationFn: async () => {
      const current = trash.data;
      if (!current) throw new Error('请先完成回收站预检。');
      if (!current.summary.canPurge) throw new Error('仍有关联任务运行，不能永久清理。');
      if (trashConfirmation !== current.summary.confirmationPhrase) {
        throw new Error('确认短语不一致。');
      }
      return requestWithResponse<TrashPurgeResult>('/api/v1/trash/empty', {
        method: 'POST',
        headers: { 'If-Match': current.etag },
        body: JSON.stringify({ confirmPhrase: trashConfirmation })
      });
    },
    onSuccess: async ({ data }) => {
      const fileNote = data.status === 'pending_gc'
        ? `；${data.remaining.pendingGcItems} 个文件等待下次启动重试`
        : `，释放 ${formatBytes(data.files.deletedBytes)}`;
      setNotice(`回收站已永久清理 ${data.database.entityRows} 行${fileNote}。`);
      setTrashArmed(false);
      setTrashConfirmation('');
      await queryClient.invalidateQueries();
    }
  });

  const backupItems = backups.data
    ? Array.isArray(backups.data)
      ? backups.data
      : backups.data.items ?? backups.data.backups ?? []
    : [];
  const pending = pendingRestore.data?.restore ?? null;
  const formatBytes = (value: number) => {
    if (!Number.isFinite(value) || value < 0) return '未知大小';
    if (value < 1024) return `${value} B`;
    if (value < 1024 ** 2) return `${(value / 1024).toFixed(1)} KiB`;
    if (value < 1024 ** 3) return `${(value / 1024 ** 2).toFixed(1)} MiB`;
    return `${(value / 1024 ** 3).toFixed(1)} GiB`;
  };

  return (
    <div className="v2-page-stack">
      <header className="v2-page-header"><div><p className="v2-eyebrow">Data Safety</p><h1>同步与备份</h1><p>备份包含版本化清单、实体与内容文件，不包含模型密钥和可重建索引。</p></div>
        <button className="v2-button primary" onClick={() => backup.mutate()} disabled={backup.isPending}><UploadCloud size={18} /> {backup.isPending ? '正在备份…' : '创建备份'}</button>
      </header>
      {notice ? <p className="v2-success" role="status">{notice}</p> : null}
      {backup.isError ? <p className="v2-error" role="alert">备份失败：{backup.error.message}</p> : null}

      <section className="v2-backup-grid" aria-label="备份与恢复">
        <article className="v2-backup-card">
          <div className="v2-settings-title">
            <Archive aria-hidden="true" />
            <div><h2>本机备份目录</h2><p>恢复前先执行完整性验证。目录只显示本机后端管理的 ZIP 备份。</p></div>
          </div>
          {backups.isLoading ? <p className="v2-empty">正在读取备份目录…</p> : null}
          {backups.isError ? <p className="v2-error" role="alert">备份目录读取失败：{backups.error.message}</p> : null}
          {!backups.isLoading && !backups.isError && backupItems.length === 0
            ? <p className="v2-empty">尚无可恢复备份。</p>
            : null}
          <div className="v2-backup-list">
            {backupItems.map((item) => (
              <div key={item.filename} className="v2-backup-item">
                <div>
                  <strong>{item.filename}</strong>
                  <span>{formatBytes(item.bytes)} · 修改于 {formatTime(item.modifiedAt)}</span>
                </div>
                <button
                  className="v2-button secondary"
                  disabled={verify.isPending}
                  onClick={() => verify.mutate(item.filename)}
                  aria-label={`验证备份 ${item.filename}`}
                >
                  <Shield size={16} aria-hidden="true" />
                  {verify.isPending && verify.variables === item.filename ? '正在验证…' : '验证'}
                </button>
              </div>
            ))}
          </div>
          {verify.isError ? <p className="v2-error" role="alert">备份验证失败：{verify.error.message}</p> : null}
        </article>

        <article className="v2-backup-card">
          <div className="v2-settings-title">
            <ArchiveRestore aria-hidden="true" />
            <div><h2>下次启动恢复</h2><p>计划恢复不会立即替换当前数据。应用下次启动时才会校验并执行恢复。</p></div>
          </div>
          {pendingRestore.isLoading ? <p className="v2-empty">正在读取待恢复状态…</p> : null}
          {pendingRestore.isError
            ? <p className="v2-error" role="alert">待恢复状态读取失败：{pendingRestore.error.message}</p>
            : null}
          {!pendingRestore.isLoading && !pendingRestore.isError && !pending
            ? <p className="v2-empty">当前没有待执行的恢复。</p>
            : null}
          {pending ? (
            <div className="v2-pending-restore" role="status">
              <strong>下次启动将恢复 {pending.filename}</strong>
              <span>计划时间：{formatTime(pending.requestedAt)}</span>
              <code>SHA-256 {pending.archiveSha256}</code>
              <p>关闭并重新启动 ResearchApp 后生效。恢复执行前仍会重新验证备份；取消计划不会删除备份文件。</p>
              <button
                className="v2-button danger"
                disabled={cancelRestore.isPending || !pendingRestore.data?.etag}
                onClick={() => cancelRestore.mutate()}
              >
                <X size={16} aria-hidden="true" />
                {cancelRestore.isPending ? '正在取消…' : '取消待恢复'}
              </button>
            </div>
          ) : null}
          {cancelRestore.isError
            ? <p className="v2-error" role="alert">取消待恢复失败：{cancelRestore.error.message}</p>
            : null}
        </article>
      </section>

      {verifiedBackup ? (
        <section className="v2-restore-confirmation" aria-labelledby="restore-confirmation-title">
          <div className="v2-settings-title">
            <CheckCircle2 aria-hidden="true" />
            <div>
              <h2 id="restore-confirmation-title">备份验证通过</h2>
              <p>格式 {verifiedBackup.verification.format}，已核验 {verifiedBackup.verification.membersVerified} 个归档成员。</p>
            </div>
          </div>
          <dl className="v2-backup-details">
            <div><dt>文件名</dt><dd>{verifiedBackup.verification.filename}</dd></div>
            <div><dt>创建时间</dt><dd>{formatTime(verifiedBackup.verification.createdAt) || '未记录'}</dd></div>
            <div><dt>数据库架构</dt><dd>{verifiedBackup.verification.schemaVersion ?? '未记录'}</dd></div>
            <div><dt>密钥</dt><dd>{verifiedBackup.verification.secretsIncluded ? '异常：归档声明包含密钥' : '未包含'}</dd></div>
          </dl>
          {pending ? <p className="v2-backup-warning" role="alert">已有待恢复计划。请先取消当前计划，再安排另一份备份。</p> : null}
          <label className="v2-backup-confirm-label">
            输入完整文件名以确认计划下次启动恢复
            <input
              value={confirmation}
              onChange={(event) => setConfirmation(event.target.value)}
              autoComplete="off"
              spellCheck={false}
              aria-describedby="restore-confirmation-hint"
            />
          </label>
          <p id="restore-confirmation-hint" className="v2-backup-confirm-hint">
            必须精确输入 <code>{verifiedBackup.verification.filename}</code>
          </p>
          <div className="v2-action-row">
            <button
              className="v2-button danger"
              disabled={
                scheduleRestore.isPending ||
                Boolean(pending) ||
                confirmation !== verifiedBackup.verification.filename ||
                verifiedBackup.verification.secretsIncluded
              }
              onClick={() => scheduleRestore.mutate()}
            >
              <ArchiveRestore size={16} aria-hidden="true" />
              {scheduleRestore.isPending ? '正在安排…' : '计划下次启动恢复'}
            </button>
            <button
              className="v2-button secondary"
              onClick={() => {
                setVerifiedBackup(null);
                setConfirmation('');
              }}
            >
              取消
            </button>
          </div>
          {scheduleRestore.isError
            ? <p className="v2-error" role="alert">计划恢复失败：{scheduleRestore.error.message}</p>
            : null}
        </section>
      ) : null}
      <section className="v2-trash-empty-card" aria-labelledby="trash-empty-title">
        <div className="v2-settings-title">
          <Trash2 aria-hidden="true" />
          <div>
            <h2 id="trash-empty-title">永久清空回收站</h2>
            <p>只处理已经软删除的内容及其依赖。现有数据和本机备份不参与清理。</p>
          </div>
        </div>
        {trash.isLoading ? <p className="v2-empty">正在核对回收站、关联任务和文件引用…</p> : null}
        {trash.isError
          ? <p className="v2-error" role="alert">回收站预检失败：{trash.error.message}</p>
          : null}
        {trash.data ? (
          <>
            <dl className="v2-backup-details">
              <div>
                <dt>直接回收项</dt>
                <dd>{Object.values(trash.data.summary.directCounts).reduce((sum, value) => sum + value, 0)}</dd>
              </div>
              <div><dt>数据库总行数</dt><dd>{trash.data.summary.totalEntityRows}</dd></div>
              <div>
                <dt>候选文件</dt>
                <dd>{trash.data.summary.files.casBlobs + trash.data.summary.files.vectorDirectories}</dd>
              </div>
              <div>
                <dt>预计文件大小</dt>
                <dd>{formatBytes(trash.data.summary.files.casBytes + trash.data.summary.files.vectorBytes)}</dd>
              </div>
            </dl>
            {trash.data.summary.jobs.active.length > 0 ? (
              <p className="v2-backup-warning" role="alert">
                有 {trash.data.summary.jobs.active.length} 个关联任务仍在运行或等待，须先完成或取消。
              </p>
            ) : null}
            {trash.data.summary.files.unsafePaths > 0 ? (
              <p className="v2-backup-warning" role="alert">
                发现 {trash.data.summary.files.unsafePaths} 个不安全文件路径，后端将拒绝处理这些路径。
              </p>
            ) : null}
            {trash.data.summary.pendingGc.items > 0 ? (
              <p className="v2-backup-warning" role="status">
                上次清理仍有 {trash.data.summary.pendingGc.items} 个文件等待安全重试。
              </p>
            ) : null}
            {!trashArmed ? (
              <div className="v2-action-row">
                <button
                  type="button"
                  className="v2-button danger"
                  disabled={
                    trash.data.summary.totalEntityRows === 0 ||
                    !trash.data.summary.canPurge ||
                    trash.data.summary.files.unsafePaths > 0
                  }
                  onClick={() => {
                    setTrashArmed(true);
                    setTrashConfirmation('');
                  }}
                >
                  <Trash2 size={16} aria-hidden="true" />
                  {trash.data.summary.totalEntityRows === 0 ? '回收站为空' : '进入永久清理确认'}
                </button>
                <button
                  type="button"
                  className="v2-button secondary"
                  onClick={() => trash.refetch()}
                  disabled={trash.isFetching}
                >
                  <RefreshCw size={16} aria-hidden="true" />
                  重新预检
                </button>
              </div>
            ) : (
              <div className="v2-trash-final-confirmation" role="group" aria-label="永久清空回收站确认">
                <p className="v2-backup-warning" role="alert">
                  此操作不可撤销。需要保留的内容应先恢复；建议先在上方创建并验证备份。
                </p>
                <label className="v2-backup-confirm-label">
                  输入确认短语
                  <input
                    value={trashConfirmation}
                    onChange={(event) => setTrashConfirmation(event.target.value)}
                    autoComplete="off"
                    spellCheck={false}
                  />
                </label>
                <p className="v2-backup-confirm-hint">
                  必须精确输入 <code>{trash.data.summary.confirmationPhrase}</code>
                </p>
                <div className="v2-action-row">
                  <button
                    type="button"
                    className="v2-button danger"
                    disabled={
                      emptyTrash.isPending ||
                      trashConfirmation !== trash.data.summary.confirmationPhrase
                    }
                    onClick={() => emptyTrash.mutate()}
                  >
                    <Trash2 size={16} aria-hidden="true" />
                    {emptyTrash.isPending ? '正在永久清理…' : '永久清空回收站'}
                  </button>
                  <button
                    type="button"
                    className="v2-button secondary"
                    disabled={emptyTrash.isPending}
                    onClick={() => {
                      setTrashArmed(false);
                      setTrashConfirmation('');
                    }}
                  >
                    取消
                  </button>
                </div>
              </div>
            )}
            {emptyTrash.isError
              ? <p className="v2-error" role="alert">永久清理失败：{emptyTrash.error.message}</p>
              : null}
          </>
        ) : null}
      </section>
      <MigrationCenter />
    </div>
  );
}

type ProfileDraft = ModelProfileInput & { id: string };

const capabilityStatusLabel = {
  ready: '就绪',
  configured: '已配置，待诊断',
  needs_key: '需要密钥',
  unreachable: '连接未通过',
  not_installed: '未安装',
  disabled: '未启用'
} as const;

const providerStatusLabel = {
  ready: '连接就绪',
  configured: '已配置，尚未测试',
  disabled: '未启用',
  not_configured: '配置不完整',
  needs_key: '需要密钥',
  unreachable: '端点不可达',
  authentication_failed: '凭据被拒绝',
  model_missing: '未找到模型',
  invalid_response: '响应不兼容',
  redirect_refused: '已拒绝重定向',
  http_error: '端点返回错误',
  unverified: '尚未验证',
  not_installed: '缺少诊断组件'
} as const;

function profileToDraft(profile: ModelProfile): ProfileDraft {
  return {
    id: profile.id,
    name: profile.name,
    provider: profile.provider,
    baseUrl: profile.baseUrl ?? '',
    model: profile.model,
    embeddingModel: profile.embeddingModel ?? '',
    enabled: profile.enabled ?? false
  };
}

function secretStatusLabel(profile: ModelProfile): string {
  if (!profile.secretConfigured) return '未配置';
  if (profile.secretSource === 'environment') return '环境变量';
  if (profile.secretSource === 'keyring') return '系统钥匙串';
  return '已配置';
}

export function SettingsPage() {
  const queryClient = useQueryClient();
  const [selectedId, setSelectedId] = useState('');
  const [draft, setDraft] = useState<ProfileDraft | null>(null);
  const secretInputRef = useRef<HTMLInputElement>(null);
  const webSecretInputRef = useRef<HTMLInputElement>(null);
  const profiles = useQuery({ queryKey: ['model-profiles'], queryFn: () => v2Api.listModelProfiles() });
  const webSearch = useQuery({
    queryKey: ['web-search-config'],
    queryFn: () => v2Api.getWebSearchConfig()
  });
  const capabilities = useQuery({ queryKey: ['capabilities'], queryFn: () => v2Api.getCapabilities() });
  const [webDraft, setWebDraft] = useState<Pick<
    WebSearchConfig, 'provider' | 'baseUrl' | 'enabled'
  > | null>(null);
  const profileItems = profiles.data ?? [];
  const selectedProfile = profileItems.find((profile) => profile.id === selectedId);

  useEffect(() => {
    if (!profileItems.length) {
      setSelectedId('');
      setDraft(null);
      return;
    }
    if (!profileItems.some((profile) => profile.id === selectedId)) setSelectedId(profileItems[0].id);
  }, [profileItems, selectedId]);

  useEffect(() => {
    if (!selectedProfile) return;
    setDraft(profileToDraft(selectedProfile));
    if (secretInputRef.current) secretInputRef.current.value = '';
  }, [selectedProfile]);

  useEffect(() => {
    if (!webSearch.data) return;
    setWebDraft({
      provider: webSearch.data.provider,
      baseUrl: webSearch.data.baseUrl,
      enabled: webSearch.data.enabled
    });
    if (webSecretInputRef.current) webSecretInputRef.current.value = '';
  }, [webSearch.data]);

  const refreshModelState = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['model-profiles'] }),
      queryClient.invalidateQueries({ queryKey: ['web-search-config'] }),
      queryClient.invalidateQueries({ queryKey: ['capabilities'] })
    ]);
  };

  const saveProfile = useMutation({
    mutationFn: async (value: ProfileDraft) => {
      if (!selectedProfile?.etag) throw new Error('Profile 缺少并发校验信息，请刷新后重试');
      return v2Api.updateModelProfile(value.id, value, selectedProfile.etag);
    },
    onSuccess: async (profile) => {
      setDraft(profileToDraft(profile));
      await refreshModelState();
    }
  });

  const writeSecret = useMutation({
    mutationFn: async () => {
      if (!selectedId) throw new Error('请先选择 Profile');
      const secret = secretInputRef.current?.value ?? '';
      if (!secret.trim()) throw new Error('请输入密钥');
      if (!selectedProfile?.etag) throw new Error('Profile 缺少并发校验信息，请刷新后重试');
      return v2Api.writeModelProfileSecret(selectedId, secret, selectedProfile.etag);
    },
    onSuccess: refreshModelState,
    onSettled: () => {
      if (secretInputRef.current) secretInputRef.current.value = '';
    }
  });

  const deleteSecret = useMutation({
    mutationFn: async () => {
      if (!selectedId) throw new Error('请先选择 Profile');
      if (!selectedProfile?.etag) throw new Error('Profile 缺少并发校验信息，请刷新后重试');
      return v2Api.deleteModelProfileSecret(selectedId, selectedProfile.etag);
    },
    onSuccess: refreshModelState
  });

  const probeProfile = useMutation({
    mutationFn: async () => {
      if (!selectedProfile?.etag) throw new Error('Profile 缺少并发校验信息，请刷新后重试');
      return v2Api.probeModelProfile(selectedProfile.id, selectedProfile.etag);
    },
    onSuccess: refreshModelState
  });

  const saveWebSearch = useMutation({
    mutationFn: async () => {
      if (!webDraft || !webSearch.data?.etag) {
        throw new Error('Web 搜索配置缺少并发校验信息，请刷新后重试');
      }
      return v2Api.updateWebSearchConfig(webDraft, webSearch.data.etag);
    },
    onSuccess: refreshModelState
  });

  const writeWebSecret = useMutation({
    mutationFn: async () => {
      const secret = webSecretInputRef.current?.value ?? '';
      if (!secret.trim()) throw new Error('请输入 Web 搜索密钥');
      if (!webSearch.data?.etag) throw new Error('Web 搜索配置缺少并发校验信息');
      return v2Api.writeWebSearchSecret(secret, webSearch.data.etag);
    },
    onSuccess: refreshModelState,
    onSettled: () => {
      if (webSecretInputRef.current) webSecretInputRef.current.value = '';
    }
  });

  const deleteWebSecret = useMutation({
    mutationFn: async () => {
      if (!webSearch.data?.etag) throw new Error('Web 搜索配置缺少并发校验信息');
      return v2Api.deleteWebSearchSecret(webSearch.data.etag);
    },
    onSuccess: refreshModelState
  });

  const probeWebSearch = useMutation({
    mutationFn: async () => {
      if (!webSearch.data?.etag) throw new Error('Web 搜索配置缺少并发校验信息');
      return v2Api.probeWebSearch(webSearch.data.etag);
    },
    onSuccess: refreshModelState
  });

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (draft) saveProfile.mutate(draft);
  };
  const capabilityItems = capabilities.data ? toList(capabilities.data) : [];
  const isLocalProfile = draft?.provider === 'ollama' || draft?.provider === 'lm_studio';
  const secretBusy = writeSecret.isPending || deleteSecret.isPending;
  const profileDraftDirty = Boolean(draft && selectedProfile && (
    draft.name !== selectedProfile.name || draft.provider !== selectedProfile.provider ||
    draft.baseUrl !== (selectedProfile.baseUrl ?? '') || draft.model !== selectedProfile.model ||
    draft.embeddingModel !== (selectedProfile.embeddingModel ?? '') ||
    draft.enabled !== (selectedProfile.enabled ?? false)
  ));
  const webDraftDirty = Boolean(webDraft && webSearch.data && (
    webDraft.provider !== webSearch.data.provider ||
    webDraft.baseUrl !== webSearch.data.baseUrl ||
    webDraft.enabled !== webSearch.data.enabled
  ));
  return (
    <div className="v2-page-stack">
      <header className="v2-page-header"><div><p className="v2-eyebrow">Local Control</p><h1>模型与运行设置</h1><p>密钥只写入系统钥匙串；界面和 API 永远不回显密钥原文。</p></div></header>
      <section className="v2-settings-grid">
        <form className="v2-settings-card" onSubmit={onSubmit}>
          <div className="v2-settings-title"><KeyRound /><div><h2>Provider Profile</h2><p>选择并编辑本机已有 Profile；Ollama/LM Studio 不需要云端密钥。</p></div></div>
          {profiles.isError ? <p className="v2-error">Profile 读取失败：{profiles.error.message}</p> : null}
          <label>选择 Profile
            <select aria-label="选择 Profile" value={selectedId} onChange={(event) => setSelectedId(event.target.value)} disabled={!profileItems.length || profiles.isLoading}>
              {profileItems.map((profile) => <option key={profile.id} value={profile.id}>{profile.name} · {providerStatusLabel[profile.connectionStatus]}</option>)}
            </select>
          </label>
          {draft ? <>
            <div className="v2-profile-status" role="status">
              <span><strong>连接状态</strong>{selectedProfile ? providerStatusLabel[selectedProfile.connectionStatus] : '未诊断'}</span>
              <span><strong>密钥状态</strong>{selectedProfile ? secretStatusLabel(selectedProfile) : '未配置'}</span>
            </div>
            {selectedProfile?.lastProbe ? <p className={selectedProfile.ready ? 'v2-success' : 'v2-error'} role="status">
              最近诊断：{selectedProfile.lastProbe.detail}（{selectedProfile.lastProbe.latencyMs} ms）
            </p> : <p className="v2-empty">保存配置后请显式测试连接；系统不会仅凭字段存在宣称模型就绪。</p>}
            <label>名称<input value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} /></label>
            <label>Provider<select value={draft.provider} onChange={(event) => setDraft({ ...draft, provider: event.target.value })}><option value="openai_compatible">OpenAI Compatible</option><option value="ollama">Ollama</option><option value="lm_studio">LM Studio</option></select></label>
            <label>Base URL<input value={draft.baseUrl} onChange={(event) => setDraft({ ...draft, baseUrl: event.target.value })} /></label>
            <label>对话模型<input value={draft.model} onChange={(event) => setDraft({ ...draft, model: event.target.value })} placeholder="例如 gpt-5.2 或本地模型名" /></label>
            <label>Embedding 模型<input value={draft.embeddingModel} onChange={(event) => setDraft({ ...draft, embeddingModel: event.target.value })} placeholder="可选，用于向量检索" /></label>
            <label className="v2-settings-toggle"><input type="checkbox" checked={draft.enabled} onChange={(event) => setDraft({ ...draft, enabled: event.target.checked })} />启用此 Profile</label>
            <div className="v2-action-row">
              <button className="v2-button primary" disabled={saveProfile.isPending || !draft.name.trim()}>{saveProfile.isPending ? '正在保存…' : '保存 Profile'}</button>
              <button className="v2-button secondary" type="button" onClick={() => probeProfile.mutate()} disabled={!selectedProfile || profileDraftDirty || probeProfile.isPending}><RefreshCw size={16} />{probeProfile.isPending ? '测试中…' : '测试连接'}</button>
            </div>
            {profileDraftDirty ? <p className="v2-empty">请先保存当前修改，再测试已保存的端点和模型。</p> : null}
            {probeProfile.isSuccess ? <p className={probeProfile.data.status === 'ready' ? 'v2-success' : 'v2-error'}>{probeProfile.data.detail} 对话：{providerStatusLabel[probeProfile.data.chatStatus]}；Embedding：{providerStatusLabel[probeProfile.data.embeddingStatus]}。</p> : null}
            {probeProfile.isError ? <p className="v2-error">连接诊断失败：{probeProfile.error.message}</p> : null}
          </> : <p className="v2-empty">{profiles.isLoading ? '正在读取 Profile…' : '没有可编辑的 Profile。'}</p>}
          {saveProfile.isSuccess ? <p className="v2-success"><CheckCircle2 size={16} /> 配置已保存。</p> : null}
          {saveProfile.isError ? <p className="v2-error">保存失败：{saveProfile.error.message}</p> : null}
          <div className="v2-secret-panel">
            <h3>系统钥匙串</h3>
            <p>{isLocalProfile ? '本地 Provider 可留空；只要服务地址和模型名正确即可使用。' : '云端 Provider 需要 BYOK 密钥。密钥提交后立即从输入框清除。'}</p>
            <label>API Key<input key={selectedId} ref={secretInputRef} type="password" autoComplete="new-password" spellCheck={false} placeholder="仅写入系统钥匙串" disabled={!selectedProfile || secretBusy} /></label>
            <div className="v2-action-row">
              <button className="v2-button secondary" type="button" onClick={() => writeSecret.mutate()} disabled={!selectedProfile || secretBusy}>写入或替换密钥</button>
              <button className="v2-button danger" type="button" onClick={() => deleteSecret.mutate()} disabled={!selectedProfile?.secretConfigured || selectedProfile.secretSource === 'environment' || secretBusy}><Trash2 size={16} />删除钥匙串密钥</button>
            </div>
            {selectedProfile?.secretSource === 'environment' ? <p className="v2-empty">当前密钥来自启动环境，请在环境变量中移除，界面不会尝试覆盖它。</p> : null}
            {writeSecret.isSuccess ? <p className="v2-success"><CheckCircle2 size={16} /> 密钥已安全写入。</p> : null}
            {writeSecret.isError ? <p className="v2-error">密钥写入失败：{writeSecret.error.message}</p> : null}
            {deleteSecret.isSuccess ? <p className="v2-success"><CheckCircle2 size={16} /> 钥匙串密钥已删除。</p> : null}
            {deleteSecret.isError ? <p className="v2-error">密钥删除失败：{deleteSecret.error.message}</p> : null}
          </div>
        </form>
        <form className="v2-settings-card" onSubmit={(event) => {
          event.preventDefault();
          saveWebSearch.mutate();
        }}>
          <div className="v2-settings-title"><Search /><div><h2>Web 搜索</h2><p>支持 Tavily 云检索与本机 SearXNG。每次启用均会把检索结果和来源 URL 写入 AI 提案，失败不会改动正文。</p></div></div>
          {webSearch.isError ? <p className="v2-error">Web 搜索配置读取失败：{webSearch.error.message}</p> : null}
          {webDraft ? <>
            <div className="v2-profile-status" role="status">
              <span><strong>连接状态</strong>{providerStatusLabel[webSearch.data?.status ?? 'unverified']}</span>
              <span><strong>密钥状态</strong>{webSearch.data?.secretConfigured ? (webSearch.data.secretSource === 'environment' ? '环境变量' : '系统钥匙串') : '未配置'}</span>
            </div>
            <label>搜索 Provider
              <select value={webDraft.provider} onChange={(event) => {
                const provider = event.target.value as WebSearchConfig['provider'];
                setWebDraft({
                  ...webDraft,
                  provider,
                  baseUrl: provider === 'tavily'
                    ? 'https://api.tavily.com'
                    : 'http://127.0.0.1:8080'
                });
              }}>
                <option value="tavily">Tavily</option>
                <option value="searxng">本机 SearXNG</option>
              </select>
            </label>
            <label>Base URL<input value={webDraft.baseUrl} onChange={(event) => setWebDraft({ ...webDraft, baseUrl: event.target.value })} /></label>
            <label className="v2-settings-toggle"><input type="checkbox" checked={webDraft.enabled} onChange={(event) => setWebDraft({ ...webDraft, enabled: event.target.checked })} />启用 Web 搜索</label>
            <div className="v2-action-row">
              <button className="v2-button primary" disabled={saveWebSearch.isPending || !webDraft.baseUrl.trim()}>{saveWebSearch.isPending ? '正在保存…' : '保存 Web 配置'}</button>
              <button className="v2-button secondary" type="button" onClick={() => probeWebSearch.mutate()} disabled={!webSearch.data?.enabled || webDraftDirty || probeWebSearch.isPending}><RefreshCw size={16} />{probeWebSearch.isPending ? '诊断中…' : '测试 Web 搜索'}</button>
            </div>
            {webDraftDirty ? <p className="v2-empty">请先保存当前修改，再诊断已保存的搜索端点。</p> : null}
            {webSearch.data?.lastProbe ? <p className={webSearch.data.ready ? 'v2-success' : 'v2-error'}>最近诊断：{webSearch.data.lastProbe.detail}（{webSearch.data.lastProbe.latencyMs} ms）</p> : null}
            {probeWebSearch.isError ? <p className="v2-error">Web 搜索诊断失败：{probeWebSearch.error.message}</p> : null}
            <div className="v2-secret-panel">
              <h3>搜索密钥</h3>
              <p>{webDraft.provider === 'tavily' ? 'Tavily 密钥只写入系统钥匙串。' : '本机 SearXNG 无需密钥。'}</p>
              <label>API Key<input ref={webSecretInputRef} type="password" autoComplete="new-password" spellCheck={false} placeholder="仅写入系统钥匙串" disabled={webDraft.provider !== 'tavily' || writeWebSecret.isPending} /></label>
              <div className="v2-action-row">
                <button className="v2-button secondary" type="button" onClick={() => writeWebSecret.mutate()} disabled={webDraft.provider !== 'tavily' || writeWebSecret.isPending}>写入或替换搜索密钥</button>
                <button className="v2-button danger" type="button" onClick={() => deleteWebSecret.mutate()} disabled={!webSearch.data?.secretConfigured || webSearch.data.secretSource === 'environment' || deleteWebSecret.isPending}><Trash2 size={16} />删除搜索密钥</button>
              </div>
              {webSearch.data?.secretSource === 'environment' ? <p className="v2-empty">当前搜索密钥来自启动环境，只能在环境变量中移除。</p> : null}
              {writeWebSecret.isError ? <p className="v2-error">搜索密钥写入失败：{writeWebSecret.error.message}</p> : null}
              {deleteWebSecret.isError ? <p className="v2-error">搜索密钥删除失败：{deleteWebSecret.error.message}</p> : null}
            </div>
          </> : <p className="v2-empty">{webSearch.isLoading ? '正在读取 Web 搜索配置…' : '没有可用的 Web 搜索配置。'}</p>}
        </form>
        <section className="v2-settings-card">
          <div className="v2-settings-title"><Server /><div><h2>能力诊断</h2><p>功能依据实际安装和密钥状态开放，不展示伪就绪状态。</p></div></div>
          {capabilities.isError ? <p className="v2-error">能力诊断失败：{capabilities.error.message}</p> : null}
          <div className="v2-capability-list">
            {capabilityItems.map((item) => <div key={String(item.id)}><Shield /><span>{String(item.name ?? item.id)}</span><strong data-status={String(item.status)}>{capabilityStatusLabel[item.status]}</strong></div>)}
            {!capabilities.isLoading && capabilityItems.length === 0 ? <p className="v2-empty">尚未读取到能力信息。</p> : null}
          </div>
          <h3>已配置 Profile</h3>
          <ul>{profileItems.map((item) => <li key={String(item.id)}>{String(item.name ?? item.id)} · {String(item.model ?? '未选择模型')}</li>)}</ul>
        </section>
      </section>
    </div>
  );
}
