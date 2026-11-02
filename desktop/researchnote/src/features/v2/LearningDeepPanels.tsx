import { useEffect, useState } from 'react';
import { Bot, Plus, RotateCcw, Star, Trash2, Wrench } from 'lucide-react';
import { isStaleRevisionError, type V2ApiClient } from '../../lib/v2';
import type {
  AssetRef,
  Persona,
  ResearchQAMessage,
  ResearchQASession,
  ResearchSkill
} from '../../lib/v2/types';
import { formatTime, useAsyncResource, type AsyncResource } from './useAsyncResource';
import { BoundSourceAnchors, VersionedAssetSelector } from './VersionedAssetRefs';

function failureMessage(error: unknown): string {
  if (isStaleRevisionError(error)) return '数据已在其他操作中更新；请刷新后重试。';
  return error instanceof Error ? error.message : '操作失败';
}

export function ResearchQAPanel({
  api,
  sessions,
  availableAssets,
  onOpenKnowledge,
  initialSessionId
}: {
  api: V2ApiClient;
  sessions: AsyncResource<ResearchQASession[]>;
  availableAssets: AssetRef[];
  onOpenKnowledge: (asset: AssetRef) => void;
  initialSessionId?: string;
}) {
  const [selectedId, setSelectedId] = useState<string>();
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [role, setRole] = useState<'user' | 'note'>('user');
  const [messageAssets, setMessageAssets] = useState<AssetRef[]>([]);
  const [trash, setTrash] = useState<ResearchQASession[]>([]);
  const [showMessageTrash, setShowMessageTrash] = useState(false);
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [appliedInitialSession, setAppliedInitialSession] = useState('');

  useEffect(() => {
    const available = sessions.data ?? [];
    if (!available.length) setSelectedId(undefined);
    else if (
      initialSessionId
      && appliedInitialSession !== initialSessionId
      && available.some((item) => item.id === initialSessionId)
    ) {
      setAppliedInitialSession(initialSessionId);
      setSelectedId(initialSessionId);
    }
    else if (!selectedId || !available.some((item) => item.id === selectedId)) setSelectedId(available[0].id);
  }, [appliedInitialSession, initialSessionId, sessions.data, selectedId]);

  useEffect(() => { setMessageAssets([]); setShowMessageTrash(false); }, [selectedId]);

  const selected = (sessions.data ?? []).find((item) => item.id === selectedId);
  const messages = useAsyncResource<ResearchQAMessage[]>(
    () => selectedId ? api.listResearchQAMessages(selectedId) : Promise.resolve([]),
    [api, selectedId]
  );
  const trashedMessages = useAsyncResource<ResearchQAMessage[]>(
    () => selectedId && showMessageTrash
      ? api.listResearchQAMessages(selectedId, true).then((items) => items.filter((item) => item.deletedAt))
      : Promise.resolve([]),
    [api, selectedId, showMessageTrash]
  );

  async function run(operation: () => Promise<void>) {
    setBusy(true);
    setNotice('');
    try {
      await operation();
    } catch (error) {
      setNotice(failureMessage(error));
      if (isStaleRevisionError(error)) await sessions.reload();
    } finally {
      setBusy(false);
    }
  }

  async function refreshTrash() {
    const all = await api.listResearchQASessions(true);
    setTrash(all.filter((item) => item.deletedAt));
  }

  return (
    <div id="v2-learning-panel-qa" role="tabpanel" aria-labelledby="v2-learning-tab-qa" className="v2-detail-grid">
      {notice && <div className="v2-banner" role="status">{notice}</div>}
      <div className="v2-inline-form">
        <input aria-label="新问答会话名称" value={title} onChange={(event) => setTitle(event.target.value)} placeholder="例如：本周实验问题" />
        <button className="v2-button v2-button--primary" disabled={busy || !title.trim()} onClick={() => void run(async () => {
          const created = await api.createResearchQASession({ title: title.trim() });
          setTitle('');
          await sessions.reload();
          setSelectedId(created.id);
          setNotice('问答会话已在本机持久保存。');
        })}><Plus />创建会话</button>
        <button className="v2-button" disabled={busy} onClick={() => void run(refreshTrash)}><Trash2 />回收站</button>
      </div>
      <div className="v2-learning-split">
        <nav className="v2-learning-selector" aria-label="研究问答会话列表">
          {(sessions.data ?? []).map((item) => (
            <button key={item.id} className={item.id === selectedId ? 'is-active' : ''} onClick={() => setSelectedId(item.id)}>
              <Bot aria-hidden="true" />
              <span><strong>{item.title}</strong><small>{item.messageCount} 条消息 · {formatTime(item.updatedAt)}</small></span>
            </button>
          ))}
        </nav>
        <section className="v2-learning-editor" aria-label="研究问答消息">
          <header>
            <div><h3>{selected?.title ?? '研究问答历史'}</h3><p>本地记录支持来源锚点；此入口不会伪造 AI 回答。</p></div>
            {selected && <div className="v2-inline-actions"><button className="v2-button" disabled={busy} aria-pressed={showMessageTrash} onClick={() => setShowMessageTrash((value) => !value)}><Trash2 />消息回收站</button><button className="v2-button v2-button--danger" disabled={busy} onClick={() => void run(async () => {
              await api.deleteResearchQASession(selected.id, selected.revision);
              await sessions.reload();
              await refreshTrash();
              setNotice('会话已移入回收站，可恢复。');
            })}><Trash2 />删除会话</button></div>}
          </header>
          {selected && <div className="v2-learning-form">
            <label className="v2-field"><span>记录类型</span><select aria-label="研究问答消息类型" value={role} onChange={(event) => setRole(event.target.value as 'user' | 'note')}><option value="user">研究问题</option><option value="note">研究笔记</option></select></label>
            <label className="v2-field"><span>内容</span><textarea aria-label="研究问答消息内容" rows={3} value={content} onChange={(event) => setContent(event.target.value)} /></label>
            <VersionedAssetSelector assets={availableAssets} value={messageAssets} onChange={setMessageAssets} label="研究问答来源" requireAnchor disabled={busy} />
            <button className="v2-button v2-button--primary" disabled={busy || !content.trim()} onClick={() => void run(async () => {
              const sourceAnchors = messageAssets.flatMap((asset) => asset.anchor ? [asset.anchor] : []);
              await api.createResearchQAMessage(selected.id, { role, content: content.trim(), sourceAnchors }, selected.revision);
              setContent('');
              setMessageAssets([]);
              await Promise.all([messages.reload(), sessions.reload()]);
              setNotice('消息已持久保存。');
            })}><Plus />保存消息</button>
          </div>}
          {messages.error ? <button className="v2-error" onClick={() => void messages.reload()}>消息加载失败：{messages.error}（重试）</button> : (
            <div className="v2-record-list">{(messages.data ?? []).map((message) => <article key={message.id}><strong>{message.role === 'user' ? '研究问题' : message.role === 'note' ? '研究笔记' : 'AI 回答'}</strong><p>{message.content}</p><small>{message.sourceAnchors.length} 个来源锚点 · {formatTime(message.createdAt)}</small><BoundSourceAnchors anchors={message.sourceAnchors} catalog={availableAssets} label={`${message.content} 已绑定来源锚点`} onOpenKnowledge={onOpenKnowledge} /><button className="v2-icon-button v2-icon-button--danger" disabled={busy} aria-label={`删除消息 ${message.content}`} onClick={() => void run(async () => { if (!selectedId) return; await api.deleteResearchQAMessage(selectedId, message.id, message.revision); await Promise.all([messages.reload(), trashedMessages.reload(), sessions.reload()]); setNotice('消息已移入回收站，来源锚点仍保留。'); })}><Trash2 /></button></article>)}</div>
          )}
          {showMessageTrash && <section className="v2-trash-panel" aria-label="研究问答消息回收站">{(trashedMessages.data ?? []).map((message) => <article key={message.id}><div><strong>{message.content}</strong><small>删除于 {formatTime(message.deletedAt)}</small></div><button className="v2-button" disabled={busy} onClick={() => void run(async () => { if (!selectedId) return; await api.restoreResearchQAMessage(selectedId, message.id, message.revision); await Promise.all([messages.reload(), trashedMessages.reload(), sessions.reload()]); setNotice('研究问答消息已恢复。'); })}><RotateCcw />恢复</button></article>)}{trashedMessages.error && <button className="v2-error" onClick={() => void trashedMessages.reload()}>消息回收站加载失败：{trashedMessages.error}（重试）</button>}{!trashedMessages.loading && !trashedMessages.error && !(trashedMessages.data ?? []).length && <p>消息回收站为空。</p>}</section>}
        </section>
      </div>
      {trash.length > 0 && <section className="v2-learning-editor" aria-label="问答会话回收站"><header><div><h3>回收站</h3><p>恢复后仍保留全部消息。</p></div></header>{trash.map((item) => <article className="v2-row-card" key={item.id}><Trash2 aria-hidden="true" /><div><strong>{item.title}</strong><span>删除于 {formatTime(item.deletedAt)}</span></div><button className="v2-button" onClick={() => void run(async () => { await api.restoreResearchQASession(item.id, item.revision); await Promise.all([sessions.reload(), refreshTrash()]); })}><RotateCcw />恢复</button></article>)}</section>}
    </div>
  );
}

function PersonaEditor({ api, item, reload }: { api: V2ApiClient; item: Persona; reload: () => Promise<void> }) {
  const [name, setName] = useState(item.name);
  const [description, setDescription] = useState(item.description ?? '');
  const [instructions, setInstructions] = useState(item.instructions);
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [versions, setVersions] = useState<number[]>();

  useEffect(() => { setName(item.name); setDescription(item.description ?? ''); setInstructions(item.instructions); }, [item]);

  async function mutate(operation: () => Promise<unknown>, success: string) {
    setBusy(true); setNotice('');
    try { await operation(); await reload(); setNotice(success); } catch (error) { setNotice(failureMessage(error)); if (isStaleRevisionError(error)) await reload(); } finally { setBusy(false); }
  }

  return <article className="v2-learning-editor" id={`persona-${item.id}`} tabIndex={-1} aria-label={`工作模式：${item.name}`}>
    <header><div><h3>{item.name}</h3><p>修订 {item.revision} · {item.active ? '当前激活' : '未激活'}</p></div><span className={`v2-status ${item.active ? 'is-ready' : 'is-disabled'}`}>{item.active ? '激活' : '停用'}</span></header>
    {notice && <div className="v2-banner" role="status">{notice}</div>}
    <div className="v2-learning-form">
      <label className="v2-field"><span>名称</span><input value={name} onChange={(event) => setName(event.target.value)} /></label>
      <label className="v2-field"><span>说明</span><input value={description} onChange={(event) => setDescription(event.target.value)} /></label>
      <label className="v2-field"><span>行为边界</span><textarea rows={3} value={instructions} onChange={(event) => setInstructions(event.target.value)} /></label>
      <div className="v2-inline-actions">
        <button className="v2-button v2-button--primary" disabled={busy || !name.trim()} onClick={() => void mutate(() => api.updatePersona(item.id, { name, description, instructions }, item.revision), '工作模式已保存，并创建不可变版本。')}>保存版本</button>
        <button className="v2-button" disabled={busy || item.active} onClick={() => void mutate(() => api.updatePersona(item.id, { active: true }, item.revision), '已激活该工作模式。')}><Star />激活</button>
        <button className="v2-button" disabled={busy} onClick={() => void api.listPersonaVersions(item.id).then((items) => setVersions(items.map((value) => value.revision)))}>版本历史</button>
        <button className="v2-button v2-button--danger" disabled={busy} onClick={() => void mutate(() => api.deletePersona(item.id, item.revision), '工作模式已移入回收站。')}><Trash2 />删除</button>
      </div>
      {versions && <small>不可变版本：{versions.join('、')}</small>}
    </div>
  </article>;
}

export function PersonasPanel({ api, personas }: { api: V2ApiClient; personas: AsyncResource<Persona[]> }) {
  const [name, setName] = useState('');
  const [trash, setTrash] = useState<Persona[]>([]);
  const [notice, setNotice] = useState('');
  async function refreshTrash() { setTrash((await api.listPersonas(true)).filter((item) => item.deletedAt)); }
  return <div id="v2-learning-panel-personas" role="tabpanel" aria-labelledby="v2-learning-tab-personas" className="v2-detail-grid">
    {notice && <div className="v2-banner" role="status">{notice}</div>}
    <div className="v2-inline-form"><input aria-label="新工作模式名称" value={name} onChange={(event) => setName(event.target.value)} /><button className="v2-button v2-button--primary" disabled={!name.trim()} onClick={() => void api.createPersona({ name: name.trim() }).then(async () => { setName(''); await personas.reload(); setNotice('工作模式已创建。'); }).catch((error) => setNotice(failureMessage(error)))}><Plus />创建模式</button><button className="v2-button" onClick={() => void refreshTrash()}><Trash2 />回收站</button></div>
    {(personas.data ?? []).map((item) => <PersonaEditor key={item.id} api={api} item={item} reload={personas.reload} />)}
    {trash.map((item) => <article className="v2-row-card" key={item.id}><Bot aria-hidden="true" /><div><strong>{item.name}</strong><span>已删除，可恢复</span></div><button className="v2-button" onClick={() => void api.restorePersona(item.id, item.revision).then(async () => { await Promise.all([personas.reload(), refreshTrash()]); })}><RotateCcw />恢复</button></article>)}
  </div>;
}

function SkillEditor({ api, item, reload }: { api: V2ApiClient; item: ResearchSkill; reload: () => Promise<void> }) {
  const [name, setName] = useState(item.name);
  const [description, setDescription] = useState(item.description ?? '');
  const [content, setContent] = useState(item.content);
  const [version, setVersion] = useState(item.version);
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [versions, setVersions] = useState<string[]>();
  useEffect(() => { setName(item.name); setDescription(item.description ?? ''); setContent(item.content); setVersion(item.version); }, [item]);
  async function mutate(operation: () => Promise<unknown>, success: string) { setBusy(true); setNotice(''); try { await operation(); await reload(); setNotice(success); } catch (error) { setNotice(failureMessage(error)); if (isStaleRevisionError(error)) await reload(); } finally { setBusy(false); } }
  return <article className="v2-learning-editor" id={`skill-${item.id}`} tabIndex={-1} aria-label={`Skill：${item.name}`}><header><div><h3>{item.name}</h3><p>v{item.version} · 修订 {item.revision}</p></div><span className={`v2-status ${item.enabled ? 'is-ready' : 'is-disabled'}`}>{item.enabled ? '启用' : '停用'}</span></header>{notice && <div className="v2-banner" role="status">{notice}</div>}<div className="v2-learning-form"><label className="v2-field"><span>名称</span><input value={name} onChange={(event) => setName(event.target.value)} /></label><label className="v2-field"><span>说明</span><input value={description} onChange={(event) => setDescription(event.target.value)} /></label><label className="v2-field"><span>SOP 内容</span><textarea rows={5} value={content} onChange={(event) => setContent(event.target.value)} /></label><label className="v2-field"><span>版本号</span><input value={version} onChange={(event) => setVersion(event.target.value)} /></label><div className="v2-inline-actions"><button className="v2-button v2-button--primary" disabled={busy || !name.trim() || !version.trim()} onClick={() => void mutate(() => api.updateSkill(item.id, { name, description, content, version }, item.revision), 'Skill 已保存并创建不可变版本。')}>保存版本</button><button className="v2-button" disabled={busy} onClick={() => void mutate(() => api.updateSkill(item.id, { enabled: !item.enabled }, item.revision), item.enabled ? 'Skill 已停用。' : 'Skill 已启用。')}>{item.enabled ? '停用' : '启用'}</button><button className="v2-button" onClick={() => void api.listSkillVersions(item.id).then((items) => setVersions(items.map((value) => value.version)))}>版本历史</button><button className="v2-button v2-button--danger" disabled={busy} onClick={() => void mutate(() => api.deleteSkill(item.id, item.revision), 'Skill 已移入回收站。')}><Trash2 />删除</button></div>{versions && <small>版本：{versions.join('、')}</small>}</div></article>;
}

export function SkillsPanel({ api, skills }: { api: V2ApiClient; skills: AsyncResource<ResearchSkill[]> }) {
  const [name, setName] = useState('');
  const [trash, setTrash] = useState<ResearchSkill[]>([]);
  const [notice, setNotice] = useState('');
  async function refreshTrash() { setTrash((await api.listSkills(true)).filter((item) => item.deletedAt)); }
  return <div id="v2-learning-panel-skills" role="tabpanel" aria-labelledby="v2-learning-tab-skills" className="v2-detail-grid">{notice && <div className="v2-banner" role="status">{notice}</div>}<div className="v2-inline-form"><input aria-label="新 Skill 名称" value={name} onChange={(event) => setName(event.target.value)} /><button className="v2-button v2-button--primary" disabled={!name.trim()} onClick={() => void api.createSkill({ name: name.trim() }).then(async () => { setName(''); await skills.reload(); setNotice('Skill / SOP 已创建。'); }).catch((error) => setNotice(failureMessage(error)))}><Plus />创建 Skill</button><button className="v2-button" onClick={() => void refreshTrash()}><Trash2 />回收站</button></div>{(skills.data ?? []).map((item) => <SkillEditor key={item.id} api={api} item={item} reload={skills.reload} />)}{trash.map((item) => <article className="v2-row-card" key={item.id}><Wrench aria-hidden="true" /><div><strong>{item.name}</strong><span>已删除，可恢复</span></div><button className="v2-button" onClick={() => void api.restoreSkill(item.id, item.revision).then(async () => { await Promise.all([skills.reload(), refreshTrash()]); })}><RotateCcw />恢复</button></article>)}</div>;
}
