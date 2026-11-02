import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import {
  ArchiveRestore,
  BookOpen,
  Bot,
  BrainCircuit,
  CalendarClock,
  ChevronRight,
  CircleHelp,
  ClipboardList,
  NotebookPen,
  Plus,
  RefreshCw,
  Sparkles,
  Star,
  Trash2,
  Wrench
} from 'lucide-react';
import { isStaleRevisionError, v2Api, type V2ApiClient } from '../../lib/v2';
import type { AssetRef, MasteryPath, MasteryStep, Notebook, NotebookRecord, Question } from '../../lib/v2/types';
import { PersonasPanel, ResearchQAPanel, SkillsPanel } from './LearningDeepPanels';
import { KnowledgeSourcePreviewDialog, type KnowledgePreviewTarget } from './KnowledgeSourcePreviewDialog';
import { formatTime, useAsyncResource, type AsyncResource } from './useAsyncResource';
import {
  BoundAssetRefs,
  VersionedAssetSelector,
  knowledgePreviewTargetFromAsset
} from './VersionedAssetRefs';
import { WorkspaceBindingSelect } from './WorkspaceBindingSelect';
import './v2.css';

export interface LearningSpaceProps {
  api?: V2ApiClient;
  availableAssets?: AssetRef[];
  assetsLoading?: boolean;
  assetsError?: string;
  initialPanel?: LearningPanel;
  initialNotebookId?: string;
  initialRecordId?: string;
  initialQuestionId?: string;
  initialSessionId?: string;
  initialMasteryPathId?: string;
  initialPersonaId?: string;
  initialSkillId?: string;
}

type LearningPanel = 'notebooks' | 'questions' | 'qa' | 'mastery' | 'personas' | 'skills';

interface TileProps<T> {
  title: string;
  description: string;
  icon: ReactNode;
  resource: AsyncResource<T[]>;
  preview: (item: T) => ReactNode;
  empty: string;
  onOpen: () => void;
}

const MASTERY_STAGES: { id: MasteryStep; label: string }[] = [
  { id: 'diagnosis', label: '诊断' },
  { id: 'explanation', label: '讲解' },
  { id: 'feynman_check', label: '费曼检查' },
  { id: 'practice', label: '练习' },
  { id: 'error_diagnosis', label: '错误诊断' },
  { id: 'review', label: '复习' },
  { id: 'completed', label: '完成' }
];

function LearningTile<T>({ title, description, icon, resource, preview, empty, onOpen }: TileProps<T>) {
  return (
    <article className="v2-learning-tile">
      <button className="v2-learning-tile__body" onClick={onOpen} aria-label={`打开${title}`}>
        <span className="v2-card__icon" aria-hidden="true">{icon}</span>
        <span><strong>{title}</strong><small>{description}</small></span>
        <span className="v2-count">{resource.loading ? '…' : resource.error ? '!' : resource.data?.length ?? 0}</span>
        <ChevronRight />
      </button>
      {resource.error ? (
        <button className="v2-tile-error" onClick={() => void resource.reload()} aria-label={`重试加载${title}`}>
          该模块加载失败：{resource.error}（重试）
        </button>
      ) : (
        <div className="v2-learning-tile__preview" aria-live="polite">
          {resource.loading ? <span>独立加载中…</span> : resource.data?.length ? resource.data.slice(0, 2).map((item, index) => <div key={index}>{preview(item)}</div>) : <span>{empty}</span>}
        </div>
      )}
    </article>
  );
}

function mutationMessage(error: unknown): string {
  if (isStaleRevisionError(error)) return '记录已在其他操作中更新；已刷新最新版本，请重新确认后提交。';
  return error instanceof Error ? error.message : '保存失败';
}

function NotebookPanel({
  api, notebooks, availableAssets, onOpenKnowledge, initialNotebookId, initialRecordId
}: {
  api: V2ApiClient;
  notebooks: AsyncResource<Notebook[]>;
  availableAssets: AssetRef[];
  onOpenKnowledge: (asset: AssetRef) => void;
  initialNotebookId?: string;
  initialRecordId?: string;
}) {
  const [showTrash, setShowTrash] = useState(false);
  const [showRecordTrash, setShowRecordTrash] = useState(false);
  const trashedNotebooks = useAsyncResource(
    () => showTrash
      ? api.listNotebooks(true).then((items) => items.filter((item) => item.deletedAt))
      : Promise.resolve([]),
    [api, showTrash]
  );
  const [selectedId, setSelectedId] = useState<string>();
  const [newNotebook, setNewNotebook] = useState('');
  const [recordTitle, setRecordTitle] = useState('');
  const [recordContent, setRecordContent] = useState('');
  const [recordAssets, setRecordAssets] = useState<AssetRef[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [confirmNotebookDelete, setConfirmNotebookDelete] = useState(false);
  const appliedInitialNotebookRef = useRef('');

  useEffect(() => {
    const available = notebooks.data ?? [];
    if (!available.length) {
      setSelectedId(undefined);
    } else if (
      initialNotebookId
      && appliedInitialNotebookRef.current !== initialNotebookId
      && available.some((item) => item.id === initialNotebookId)
    ) {
      appliedInitialNotebookRef.current = initialNotebookId;
      setSelectedId(initialNotebookId);
    } else if (!selectedId || !available.some((item) => item.id === selectedId)) {
      setSelectedId(available[0].id);
    }
  }, [initialNotebookId, notebooks.data, selectedId]);

  const records = useAsyncResource(
    () => selectedId ? api.listNotebookRecords(selectedId) : Promise.resolve([]),
    [api, selectedId]
  );
  const trashedRecords = useAsyncResource(
    () => selectedId && showRecordTrash
      ? api.listNotebookRecords(selectedId, true).then((items) => items.filter((item) => item.deletedAt))
      : Promise.resolve([]),
    [api, selectedId, showRecordTrash]
  );
  const selected = (notebooks.data ?? []).find((item) => item.id === selectedId);

  useEffect(() => {
    if (!initialRecordId || !(records.data ?? []).some((item) => item.id === initialRecordId)) return;
    const frame = window.requestAnimationFrame(() => {
      const target = document.getElementById(`notebook-record-${initialRecordId}`);
      target?.scrollIntoView?.({ block: 'center' });
      target?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [initialRecordId, records.data]);

  async function createNotebook() {
    if (!newNotebook.trim()) return;
    setBusy(true);
    setNotice('');
    try {
      const created = await api.createNotebook({ title: newNotebook.trim() });
      setNewNotebook('');
      await notebooks.reload();
      setSelectedId(created.id);
      setNotice('Notebook 已创建。');
    } catch (error) {
      setNotice(mutationMessage(error));
    } finally {
      setBusy(false);
    }
  }

  async function createRecord() {
    if (!selectedId || !recordContent.trim()) return;
    setBusy(true);
    setNotice('');
    try {
      if (!selected) throw new Error('Notebook 已变化，请刷新后重试。');
      await api.createNotebookRecord(selectedId, {
        title: recordTitle.trim(),
        content: recordContent.trim(),
        assets: recordAssets
      }, selected.revision);
      setRecordTitle('');
      setRecordContent('');
      setRecordAssets([]);
      await Promise.all([records.reload(), notebooks.reload()]);
      setNotice('笔记记录已保存，并绑定所选固定版本来源。');
    } catch (error) {
      setNotice(mutationMessage(error));
    } finally {
      setBusy(false);
    }
  }

  async function trashNotebook() {
    if (!selected) return;
    setBusy(true);
    setNotice('');
    try {
      await api.deleteNotebook(selected.id, selected.revision);
      setSelectedId(undefined);
      setConfirmNotebookDelete(false);
      await Promise.all([notebooks.reload(), trashedNotebooks.reload()]);
      setNotice('Notebook 已移入回收站，全部记录仍保留在本机数据库。');
    } catch (error) {
      setNotice(mutationMessage(error));
      await notebooks.reload();
    } finally {
      setBusy(false);
    }
  }

  async function restoreNotebook(item: Notebook) {
    setBusy(true);
    setNotice('');
    try {
      const restored = await api.restoreNotebook(item.id, item.revision);
      await Promise.all([notebooks.reload(), trashedNotebooks.reload()]);
      setSelectedId(restored.id);
      setShowTrash(false);
      setNotice('Notebook 与全部子记录已恢复。');
    } catch (error) {
      setNotice(mutationMessage(error));
      await trashedNotebooks.reload();
    } finally {
      setBusy(false);
    }
  }

  async function trashRecord(record: NotebookRecord) {
    if (!selectedId) return;
    setBusy(true);
    setNotice('');
    try {
      await api.deleteNotebookRecord(selectedId, record.id, record.revision);
      await Promise.all([records.reload(), trashedRecords.reload(), notebooks.reload()]);
      setNotice('记录已移入回收站，内容与来源引用均未物理删除。');
    } catch (error) {
      setNotice(mutationMessage(error));
      await records.reload();
    } finally {
      setBusy(false);
    }
  }

  async function restoreRecord(record: NotebookRecord) {
    if (!selectedId) return;
    setBusy(true);
    setNotice('');
    try {
      await api.restoreNotebookRecord(selectedId, record.id, record.revision);
      await Promise.all([records.reload(), trashedRecords.reload(), notebooks.reload()]);
      setNotice('Notebook 记录已恢复。');
    } catch (error) {
      setNotice(mutationMessage(error));
      await trashedRecords.reload();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div id="v2-learning-panel-notebooks" role="tabpanel" aria-labelledby="v2-learning-tab-notebooks" className="v2-detail-grid">
      {notice && <div className="v2-banner" role="status">{notice}</div>}
      <div className="v2-inline-form">
        <input aria-label="新 Notebook 名称" value={newNotebook} onChange={(event) => setNewNotebook(event.target.value)} placeholder="新 Notebook 名称" />
        <button className="v2-button v2-button--primary" disabled={busy || !newNotebook.trim()} onClick={() => void createNotebook()}><Plus />创建</button>
        <button className="v2-button v2-button--quiet" onClick={() => setShowTrash((value) => !value)} aria-pressed={showTrash}><Trash2 />回收站</button>
      </div>
      <div className="v2-learning-split">
        <nav className="v2-learning-selector" aria-label="Notebook 列表">
          {(notebooks.data ?? []).map((item) => (
            <button key={item.id} className={item.id === selectedId ? 'is-active' : ''} aria-current={item.id === selectedId ? 'true' : undefined} onClick={() => setSelectedId(item.id)}>
              <BookOpen aria-hidden="true" />
              <span><strong>{item.title}</strong><small>{item.recordCount} 条记录 · {formatTime(item.updatedAt)}</small></span>
            </button>
          ))}
          {!notebooks.loading && !(notebooks.data ?? []).length && <p>还没有 Notebook，请先创建一个。</p>}
          {showTrash && <section className="v2-trash-panel" aria-label="Notebook 回收站">{(trashedNotebooks.data ?? []).map((item) => <article key={item.id}><div><strong>{item.title}</strong><small>{item.recordCount} 条保留记录 · {formatTime(item.deletedAt)}</small></div><button className="v2-button v2-button--quiet" onClick={() => void restoreNotebook(item)} disabled={busy}><ArchiveRestore />恢复</button></article>)}{!trashedNotebooks.loading && !(trashedNotebooks.data ?? []).length && <p>回收站为空。</p>}</section>}
        </nav>
        <section className="v2-learning-editor" aria-label={selected ? `${selected.title} 的记录` : 'Notebook 记录'}>
          <header><div><h3>{selected?.title ?? 'Notebook 记录'}</h3><p>{selected?.description || '每条记录独立保存内容、版本与来源引用。'}</p></div>{selected && <div className="v2-inline-actions"><button className="v2-button v2-button--quiet" onClick={() => setShowRecordTrash((value) => !value)} aria-pressed={showRecordTrash}><Trash2 />记录回收站</button><button className="v2-button v2-button--quiet" onClick={() => setConfirmNotebookDelete(true)}><Trash2 />删除 Notebook</button></div>}</header>
          {selected && <WorkspaceBindingSelect
            api={api}
            assetKind="notebook"
            assetId={selected.id}
            initialWorkspaceIds={selected.workspaceIds}
          />}
          {confirmNotebookDelete && <div className="v2-inline-confirm" role="alert"><span>只删除 Notebook 容器的可见状态，所有记录将完整保留。</span><button className="v2-button v2-button--danger" onClick={() => void trashNotebook()}>确认删除</button><button className="v2-button v2-button--quiet" onClick={() => setConfirmNotebookDelete(false)}>取消</button></div>}
          {selected && (
            <div className="v2-learning-form">
              <label className="v2-field"><span>记录标题（可选）</span><input value={recordTitle} onChange={(event) => setRecordTitle(event.target.value)} /></label>
              <label className="v2-field"><span>记录内容</span><textarea aria-label="Notebook 记录内容" rows={4} value={recordContent} onChange={(event) => setRecordContent(event.target.value)} /></label>
              <VersionedAssetSelector assets={availableAssets} value={recordAssets} onChange={setRecordAssets} label="Notebook 记录来源" disabled={busy} />
              <button className="v2-button v2-button--primary" disabled={busy || !recordContent.trim()} onClick={() => void createRecord()}><Plus />保存记录</button>
            </div>
          )}
          {records.error ? <button className="v2-error" onClick={() => void records.reload()}>记录加载失败：{records.error}（重试）</button> : records.loading ? <p>记录独立加载中…</p> : (
            <div className="v2-record-list">
              {(records.data ?? []).map((record) => <article key={record.id} id={`notebook-record-${record.id}`} tabIndex={-1}><strong>{record.title || '未命名记录'}</strong><p>{record.content}</p><small>修订 {record.revision} · {formatTime(record.updatedAt)} · {record.assets.length} 个来源</small><BoundAssetRefs assets={record.assets} label={`${record.title || '未命名记录'} 已绑定来源`} onOpenKnowledge={onOpenKnowledge} /><button className="v2-icon-button v2-icon-button--danger" onClick={() => void trashRecord(record)} disabled={busy} aria-label={`删除记录 ${record.title || '未命名记录'}`}><Trash2 /></button></article>)}
              {selected && !(records.data ?? []).length && <p>这个 Notebook 还没有记录。</p>}
            </div>
          )}
          {showRecordTrash && <section className="v2-trash-panel" aria-label="Notebook 记录回收站">{(trashedRecords.data ?? []).map((record) => <article key={record.id}><div><strong>{record.title || '未命名记录'}</strong><small>{formatTime(record.deletedAt)}</small></div><button className="v2-button v2-button--quiet" onClick={() => void restoreRecord(record)} disabled={busy}><ArchiveRestore />恢复</button></article>)}{!trashedRecords.loading && !(trashedRecords.data ?? []).length && <p>记录回收站为空。</p>}</section>}
        </section>
      </div>
    </div>
  );
}

function QuestionEditor({ api, item, onUpdated, onReload, onOpenKnowledge, onDelete }: {
  api: V2ApiClient;
  item: Question;
  onUpdated: (question: Question) => void;
  onReload: () => Promise<void>;
  onOpenKnowledge?: (asset: AssetRef) => void;
  onDelete: (question: Question) => Promise<void>;
}) {
  const [answer, setAnswer] = useState(item.answer ?? '');
  const [referenceAnswer, setReferenceAnswer] = useState(item.referenceAnswer ?? '');
  const [explanation, setExplanation] = useState(item.explanation ?? '');
  const [reviewAt, setReviewAt] = useState(item.reviewAt?.slice(0, 10) ?? '');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const attempts = useAsyncResource(() => api.listQuestionAttempts(item.id), [api, item.id]);

  useEffect(() => {
    setAnswer(item.answer ?? '');
    setReferenceAnswer(item.referenceAnswer ?? '');
    setExplanation(item.explanation ?? '');
    setReviewAt(item.reviewAt?.slice(0, 10) ?? '');
  }, [item]);

  async function update(input: Parameters<V2ApiClient['updateQuestion']>[1], success: string) {
    setBusy(true);
    setNotice('');
    try {
      onUpdated(await api.updateQuestion(item.id, input, item.revision));
      setNotice(success);
    } catch (error) {
      setNotice(mutationMessage(error));
      if (isStaleRevisionError(error)) await onReload();
    } finally {
      setBusy(false);
    }
  }

  async function submitForLocalGrading() {
    if (!answer.trim()) return;
    setBusy(true);
    setNotice('');
    try {
      let current = item;
      if ((referenceAnswer || '') !== (item.referenceAnswer ?? '') || (explanation || '') !== (item.explanation ?? '')) {
        current = await api.updateQuestion(item.id, { referenceAnswer, explanation }, item.revision);
      }
      const result = await api.submitQuestionAttempt(item.id, answer.trim(), current.revision);
      onUpdated(result.question);
      await attempts.reload();
      setNotice(result.attempt.gradingExplanation);
    } catch (error) {
      setNotice(mutationMessage(error));
      if (isStaleRevisionError(error)) await onReload();
    } finally {
      setBusy(false);
    }
  }

  return (
    <article className="v2-learning-editor" id={`question-${item.id}`} tabIndex={-1} aria-label={`问题：${item.prompt}`}>
      <header>
        <div><h3>{item.prompt}</h3><p>修订 {item.revision} · 作答 {item.attemptCount} 次 · 连续正确 {item.correctStreak} 次 · 间隔 {item.intervalDays} 天</p></div>
        <div className="v2-inline-actions">
          <button className={`v2-button ${item.favorite ? 'is-active' : ''}`} disabled={busy} aria-pressed={item.favorite} onClick={() => void update({ favorite: !item.favorite }, item.favorite ? '已取消收藏。' : '已收藏。')}><Star />{item.favorite ? '取消收藏' : '收藏'}</button>
          <button className={`v2-button ${item.wrong ? 'v2-button--danger' : ''}`} disabled={busy} aria-pressed={item.wrong} onClick={() => void update({ wrong: !item.wrong }, item.wrong ? '已移出错题。' : '已标记为错题。')}><CircleHelp />{item.wrong ? '移出错题' : '标记错题'}</button>
          <button className="v2-button v2-button--danger" disabled={busy} onClick={() => void onDelete(item)}><Trash2 />移入回收站</button>
        </div>
      </header>
      <WorkspaceBindingSelect
        api={api}
        assetKind="question"
        assetId={item.id}
        initialWorkspaceIds={item.workspaceIds}
      />
      <BoundAssetRefs assets={item.assets} label={`${item.prompt} 已绑定来源`} onOpenKnowledge={onOpenKnowledge} />
      {notice && <div className="v2-banner" role="status">{notice}</div>}
      <div className="v2-learning-form">
        <label className="v2-field"><span>我的答案</span><textarea rows={3} value={answer} onChange={(event) => setAnswer(event.target.value)} /></label>
        <label className="v2-field"><span>参考答案</span><textarea rows={3} value={referenceAnswer} onChange={(event) => setReferenceAnswer(event.target.value)} /></label>
        <label className="v2-field"><span>解释</span><textarea rows={3} value={explanation} onChange={(event) => setExplanation(event.target.value)} /></label>
        <div className="v2-inline-actions">
          <button className="v2-button v2-button--primary" disabled={busy} onClick={() => void update({ answer, referenceAnswer, explanation }, '答案、参考答案和解释已保存。')}>保存答案</button>
          <button className="v2-button v2-button--primary" disabled={busy || !answer.trim()} onClick={() => void submitForLocalGrading()}>提交并本地判题</button>
          <label className="v2-field v2-review-field"><span>复习日期</span><input aria-label={`${item.prompt} 复习日期`} type="date" value={reviewAt} onChange={(event) => setReviewAt(event.target.value)} /></label>
          <button className="v2-button" disabled={busy || !reviewAt} onClick={() => void update({ reviewAt: new Date(`${reviewAt}T09:00:00`).toISOString() }, '复习日期已设置。')}><CalendarClock />设置复习</button>
          <button className="v2-button" disabled={busy || !item.reviewAt} onClick={() => void update({ reviewAt: null }, '复习日期已清除。')}>清除复习</button>
        </div>
      </div>
      {attempts.error ? <button className="v2-error" onClick={() => void attempts.reload()}>作答历史加载失败：{attempts.error}（重试）</button> : (attempts.data ?? []).length > 0 && <div className="v2-record-list" aria-label={`${item.prompt} 作答历史`}>{(attempts.data ?? []).map((attempt) => <article key={attempt.id}><strong>{attempt.outcome === 'correct' ? '正确' : attempt.outcome === 'incorrect' ? '需复习' : '未判分'}</strong><p>{attempt.answer}</p><small>{attempt.gradingExplanation} · {formatTime(attempt.createdAt)}</small></article>)}</div>}
    </article>
  );
}

function QuestionsPanel({ api, questions, masteryPaths, availableAssets, onOpenKnowledge, initialQuestionId }: {
  api: V2ApiClient;
  questions: AsyncResource<Question[]>;
  masteryPaths: AsyncResource<MasteryPath[]>;
  availableAssets: AssetRef[];
  onOpenKnowledge: (asset: AssetRef) => void;
  initialQuestionId?: string;
}) {
  const [prompt, setPrompt] = useState('');
  const [referenceAnswer, setReferenceAnswer] = useState('');
  const [masteryPathId, setMasteryPathId] = useState('');
  const [questionAssets, setQuestionAssets] = useState<AssetRef[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [showTrash, setShowTrash] = useState(false);
  const trashedQuestions = useAsyncResource(
    () => showTrash
      ? api.listQuestions(true).then((items) => items.filter((item) => item.deletedAt))
      : Promise.resolve([]),
    [api, showTrash]
  );

  useEffect(() => {
    if (!initialQuestionId || !(questions.data ?? []).some((item) => item.id === initialQuestionId)) return;
    const frame = window.requestAnimationFrame(() => {
      const target = document.getElementById(`question-${initialQuestionId}`);
      target?.scrollIntoView?.({ block: 'center' });
      target?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [initialQuestionId, questions.data]);

  async function createQuestion() {
    if (!prompt.trim()) return;
    setBusy(true);
    setNotice('');
    try {
      await api.createQuestion({
        prompt: prompt.trim(),
        referenceAnswer: referenceAnswer.trim(),
        ...(masteryPathId ? { masteryPathId } : {}),
        assets: questionAssets
      });
      setPrompt('');
      setReferenceAnswer('');
      setQuestionAssets([]);
      await Promise.all([questions.reload(), masteryPaths.reload()]);
      setNotice('问题已加入 Question Bank。');
    } catch (error) {
      setNotice(mutationMessage(error));
    } finally {
      setBusy(false);
    }
  }

  function replace(updated: Question) {
    questions.setData((current) => current?.map((item) => item.id === updated.id ? updated : item));
  }

  async function trashQuestion(item: Question) {
    setBusy(true);
    setNotice('');
    try {
      await api.deleteQuestion(item.id, item.revision);
      await Promise.all([questions.reload(), masteryPaths.reload(), trashedQuestions.reload()]);
      setNotice('问题已移入回收站，答案、解释、作答历史和来源引用仍保留。');
    } catch (error) {
      setNotice(mutationMessage(error));
      await questions.reload();
    } finally {
      setBusy(false);
    }
  }

  async function restoreQuestion(item: Question) {
    setBusy(true);
    setNotice('');
    try {
      await api.restoreQuestion(item.id, item.revision);
      await Promise.all([questions.reload(), masteryPaths.reload(), trashedQuestions.reload()]);
      setNotice('问题及其完整作答历史已恢复。');
    } catch (error) {
      setNotice(mutationMessage(error));
      await trashedQuestions.reload();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div id="v2-learning-panel-questions" role="tabpanel" aria-labelledby="v2-learning-tab-questions" className="v2-detail-grid">
      {notice && <div className="v2-banner" role="status">{notice}</div>}
      <div className="v2-learning-form">
        <div className="v2-inline-form">
          <textarea aria-label="新研究问题" rows={2} value={prompt} onChange={(event) => setPrompt(event.target.value)} placeholder="记录一个待回答的研究问题" />
          <textarea aria-label="新问题参考答案" rows={2} value={referenceAnswer} onChange={(event) => setReferenceAnswer(event.target.value)} placeholder="可选；留空时本地规则明确标为未判分" />
          <select aria-label="新问题所属掌握路径" value={masteryPathId} onChange={(event) => setMasteryPathId(event.target.value)}><option value="">不关联路径</option>{(masteryPaths.data ?? []).map((path) => <option key={path.id} value={path.id}>{path.title}</option>)}</select>
        </div>
        <VersionedAssetSelector assets={availableAssets} value={questionAssets} onChange={setQuestionAssets} label="Question Bank 来源" disabled={busy} />
        <div className="v2-inline-actions"><button className="v2-button v2-button--primary" disabled={busy || !prompt.trim()} onClick={() => void createQuestion()}><Plus />加入问题库</button><button className="v2-button" onClick={() => setShowTrash((value) => !value)} aria-pressed={showTrash}><Trash2 />问题回收站</button></div>
      </div>
      {(questions.data ?? []).map((item) => <QuestionEditor key={item.id} api={api} item={item} onUpdated={replace} onReload={questions.reload} onOpenKnowledge={onOpenKnowledge} onDelete={trashQuestion} />)}
      {!questions.loading && !questions.error && !(questions.data ?? []).length && <p>还没有研究问题。</p>}
      {showTrash && <section className="v2-trash-panel" aria-label="Question Bank 回收站">{(trashedQuestions.data ?? []).map((item) => <article key={item.id}><div><strong>{item.prompt}</strong><small>删除于 {formatTime(item.deletedAt)}</small></div><button className="v2-button" disabled={busy} onClick={() => void restoreQuestion(item)}><ArchiveRestore />恢复</button></article>)}{trashedQuestions.error && <button className="v2-error" onClick={() => void trashedQuestions.reload()}>问题回收站加载失败：{trashedQuestions.error}（重试）</button>}{!trashedQuestions.loading && !trashedQuestions.error && !(trashedQuestions.data ?? []).length && <p>问题回收站为空。</p>}</section>}
    </div>
  );
}

function MasteryEditor({ api, item, onUpdated, onReload, onDelete }: {
  api: V2ApiClient;
  item: MasteryPath;
  onUpdated: (path: MasteryPath) => void;
  onReload: () => Promise<void>;
  onDelete: (path: MasteryPath) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [goalTitle, setGoalTitle] = useState('');
  const [showGoalTrash, setShowGoalTrash] = useState(false);
  const goals = useAsyncResource(() => api.listMasteryGoals(item.id), [api, item.id]);
  const trashedGoals = useAsyncResource(
    () => showGoalTrash
      ? api.listMasteryGoals(item.id, true).then((items) => items.filter((goal) => goal.deletedAt))
      : Promise.resolve([]),
    [api, item.id, showGoalTrash]
  );
  const index = MASTERY_STAGES.findIndex((stage) => stage.id === item.step);
  const next = index >= 0 ? MASTERY_STAGES[index + 1] : undefined;

  async function update(input: Parameters<V2ApiClient['updateMasteryPath']>[1], success: string) {
    setBusy(true);
    setNotice('');
    try {
      onUpdated(await api.updateMasteryPath(item.id, input, item.revision));
      setNotice(success);
    } catch (error) {
      setNotice(mutationMessage(error));
      if (isStaleRevisionError(error)) await onReload();
    } finally {
      setBusy(false);
    }
  }

  async function advance() {
    if (!next) return;
    await update({ step: next.id }, `已推进到“${next.label}”。`);
  }

  return (
    <article className="v2-learning-editor" id={`mastery-path-${item.id}`} tabIndex={-1} aria-label={`掌握路径：${item.title}`}>
      <header><div><h3>{item.title}</h3><p>{MASTERY_STAGES[index]?.label ?? item.step} · 修订 {item.revision} · 下一步：{item.nextAction?.title ?? '—'}</p></div><div className="v2-inline-actions"><strong>{Math.round(item.progress * 100)}%</strong><button className="v2-button v2-button--danger" disabled={busy} onClick={() => void onDelete(item)}><Trash2 />删除路径</button></div></header>
      <ol className="v2-mastery-stages" aria-label={`${item.title} 七阶段`}>
        {MASTERY_STAGES.map((stage, stageIndex) => <li key={stage.id} className={stageIndex < index ? 'is-complete' : stageIndex === index ? 'is-current' : ''} aria-current={stageIndex === index ? 'step' : undefined}>{stage.label}</li>)}
      </ol>
      <progress value={item.progress} max={1} aria-label={`${item.title} 掌握进度`} />
      {notice && <div className="v2-banner" role="status">{notice}</div>}
      <div className="v2-inline-actions">
        <span>{item.unansweredCount} 个真实待答问题 · {item.dueReviewCount} 个到期复习</span>
        <button className="v2-button v2-button--primary" disabled={busy || !next} onClick={() => void advance()}>{next ? `推进到${next.label}` : '路径已完成'}</button>
      </div>
      <div className="v2-learning-form">
        <div className="v2-inline-form"><input aria-label={`${item.title} 新掌握目标`} value={goalTitle} onChange={(event) => setGoalTitle(event.target.value)} placeholder="新增真实掌握目标" /><button className="v2-button" disabled={busy || !goalTitle.trim()} onClick={() => void (async () => {
          setBusy(true); setNotice('');
          try { await api.createMasteryGoal(item.id, goalTitle.trim(), item.revision); setGoalTitle(''); await Promise.all([goals.reload(), onReload()]); setNotice('掌握目标已添加。'); }
          catch (error) { setNotice(mutationMessage(error)); if (isStaleRevisionError(error)) await onReload(); }
          finally { setBusy(false); }
        })()}><Plus />添加目标</button></div>
        <button className="v2-button" onClick={() => setShowGoalTrash((value) => !value)} aria-pressed={showGoalTrash}><Trash2 />目标回收站</button>
        {goals.error ? <button className="v2-error" onClick={() => void goals.reload()}>目标加载失败：{goals.error}（重试）</button> : <div className="v2-record-list">{(goals.data ?? []).map((goal) => <article key={goal.id}><strong>{goal.title}</strong><small>{goal.mastered ? '已掌握' : '未掌握'} · 顺序 {goal.position + 1}</small><div className="v2-inline-actions"><button className="v2-button" disabled={busy} onClick={() => void (async () => { setBusy(true); try { await api.updateMasteryGoal(item.id, goal.id, { mastered: !goal.mastered }, goal.revision); await Promise.all([goals.reload(), onReload()]); } catch (error) { setNotice(mutationMessage(error)); } finally { setBusy(false); } })()}>{goal.mastered ? '标为未掌握' : '标为已掌握'}</button><button className="v2-button v2-button--danger" disabled={busy} onClick={() => void (async () => { setBusy(true); setNotice(''); try { await api.deleteMasteryGoal(item.id, goal.id, goal.revision); await Promise.all([goals.reload(), trashedGoals.reload(), onReload()]); setNotice('掌握目标已移入回收站。'); } catch (error) { setNotice(mutationMessage(error)); } finally { setBusy(false); } })()}><Trash2 />删除目标</button></div></article>)}</div>}
        {showGoalTrash && <section className="v2-trash-panel" aria-label={`${item.title} 目标回收站`}>{(trashedGoals.data ?? []).map((goal) => <article key={goal.id}><div><strong>{goal.title}</strong><small>删除于 {formatTime(goal.deletedAt)}</small></div><button className="v2-button" disabled={busy} onClick={() => void (async () => { setBusy(true); setNotice(''); try { await api.restoreMasteryGoal(item.id, goal.id, goal.revision); await Promise.all([goals.reload(), trashedGoals.reload(), onReload()]); setNotice('掌握目标已恢复。'); } catch (error) { setNotice(mutationMessage(error)); } finally { setBusy(false); } })()}><ArchiveRestore />恢复</button></article>)}{!trashedGoals.loading && !trashedGoals.error && !(trashedGoals.data ?? []).length && <p>目标回收站为空。</p>}</section>}
      </div>
    </article>
  );
}

function MasteryPanel({ api, masteryPaths, initialMasteryPathId }: { api: V2ApiClient; masteryPaths: AsyncResource<MasteryPath[]>; initialMasteryPathId?: string }) {
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [showTrash, setShowTrash] = useState(false);
  const trashedPaths = useAsyncResource(
    () => showTrash
      ? api.listMasteryPaths(true).then((items) => items.filter((item) => item.deletedAt))
      : Promise.resolve([]),
    [api, showTrash]
  );

  useEffect(() => {
    if (!initialMasteryPathId || !(masteryPaths.data ?? []).some((item) => item.id === initialMasteryPathId)) return;
    const frame = window.requestAnimationFrame(() => {
      const target = document.getElementById(`mastery-path-${initialMasteryPathId}`);
      target?.scrollIntoView?.({ block: 'center' });
      target?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [initialMasteryPathId, masteryPaths.data]);

  async function createPath() {
    if (!title.trim()) return;
    setBusy(true);
    setNotice('');
    try {
      await api.createMasteryPath({ title: title.trim(), step: 'diagnosis' });
      setTitle('');
      await masteryPaths.reload();
      setNotice('掌握路径已从“诊断”阶段开始。');
    } catch (error) {
      setNotice(mutationMessage(error));
    } finally {
      setBusy(false);
    }
  }

  function replace(updated: MasteryPath) {
    masteryPaths.setData((current) => current?.map((item) => item.id === updated.id ? updated : item));
  }

  async function trashPath(item: MasteryPath) {
    setBusy(true); setNotice('');
    try {
      await api.deleteMasteryPath(item.id, item.revision);
      await Promise.all([masteryPaths.reload(), trashedPaths.reload()]);
      setNotice('掌握路径及其目标已移入回收站。');
    } catch (error) {
      setNotice(mutationMessage(error));
      await masteryPaths.reload();
    } finally { setBusy(false); }
  }

  async function restorePath(item: MasteryPath) {
    setBusy(true); setNotice('');
    try {
      await api.restoreMasteryPath(item.id, item.revision);
      await Promise.all([masteryPaths.reload(), trashedPaths.reload()]);
      setNotice('掌握路径及其保留目标已恢复。');
    } catch (error) {
      setNotice(mutationMessage(error));
      await trashedPaths.reload();
    } finally { setBusy(false); }
  }

  return (
    <div id="v2-learning-panel-mastery" role="tabpanel" aria-labelledby="v2-learning-tab-mastery" className="v2-detail-grid">
      {notice && <div className="v2-banner" role="status">{notice}</div>}
      <div className="v2-inline-form">
        <input aria-label="新掌握路径名称" value={title} onChange={(event) => setTitle(event.target.value)} placeholder="例如：辐射温度反演" />
        <button className="v2-button v2-button--primary" disabled={busy || !title.trim()} onClick={() => void createPath()}><Plus />创建路径</button>
        <button className="v2-button" onClick={() => setShowTrash((value) => !value)} aria-pressed={showTrash}><Trash2 />路径回收站</button>
      </div>
      {(masteryPaths.data ?? []).map((item) => <MasteryEditor key={item.id} api={api} item={item} onUpdated={replace} onReload={masteryPaths.reload} onDelete={trashPath} />)}
      {!masteryPaths.loading && !masteryPaths.error && !(masteryPaths.data ?? []).length && <p>还没有掌握路径。</p>}
      {showTrash && <section className="v2-trash-panel" aria-label="Mastery Path 回收站">{(trashedPaths.data ?? []).map((item) => <article key={item.id}><div><strong>{item.title}</strong><small>删除于 {formatTime(item.deletedAt)}</small></div><button className="v2-button" disabled={busy} onClick={() => void restorePath(item)}><ArchiveRestore />恢复</button></article>)}{trashedPaths.error && <button className="v2-error" onClick={() => void trashedPaths.reload()}>路径回收站加载失败：{trashedPaths.error}（重试）</button>}{!trashedPaths.loading && !trashedPaths.error && !(trashedPaths.data ?? []).length && <p>路径回收站为空。</p>}</section>}
    </div>
  );
}

export function LearningSpace({
  api = v2Api,
  availableAssets = [],
  assetsLoading = false,
  assetsError,
  initialPanel = 'notebooks',
  initialNotebookId,
  initialRecordId,
  initialQuestionId,
  initialSessionId,
  initialMasteryPathId,
  initialPersonaId,
  initialSkillId
}: LearningSpaceProps) {
  // Every top-level resource owns its request/error state. A failure in one
  // endpoint never clears successful data from the other cards.
  const notebooks = useAsyncResource(() => api.listNotebooks(), [api]);
  const questions = useAsyncResource(() => api.listQuestions(), [api]);
  const masteryPaths = useAsyncResource(() => api.listMasteryPaths(), [api]);
  const qaSessions = useAsyncResource(() => api.listResearchQASessions(), [api]);
  const personas = useAsyncResource(() => api.listPersonas(), [api]);
  const skills = useAsyncResource(() => api.listSkills(), [api]);
  const [active, setActive] = useState(initialPanel);
  const [previewTarget, setPreviewTarget] = useState<KnowledgePreviewTarget>();
  const tabRefs = useRef<Record<string, HTMLButtonElement | null>>({});

  function openKnowledgeAsset(asset: AssetRef) {
    setPreviewTarget(knowledgePreviewTargetFromAsset(asset));
  }

  const tabs = useMemo<ReadonlyArray<readonly [LearningPanel, string]>>(() => [
    ['notebooks', 'Notebook'], ['questions', 'Question Bank'], ['qa', '问答历史'], ['mastery', 'Mastery Path'], ['personas', '工作模式'], ['skills', 'Skills / SOP']
  ], []);

  useEffect(() => {
    setActive(initialPanel);
  }, [initialPanel]);

  useEffect(() => {
    const targetId = active === 'personas' && initialPersonaId
      ? `persona-${initialPersonaId}`
      : active === 'skills' && initialSkillId
        ? `skill-${initialSkillId}`
        : undefined;
    if (!targetId) return;
    const frame = window.requestAnimationFrame(() => {
      const target = document.getElementById(targetId);
      target?.scrollIntoView?.({ block: 'center' });
      target?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [active, initialPersonaId, initialSkillId, personas.data, skills.data]);

  const refreshAll = () => Promise.allSettled([
    notebooks.reload(), questions.reload(), qaSessions.reload(), masteryPaths.reload(), personas.reload(), skills.reload()
  ]);

  function onTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let nextIndex: number | undefined;
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') nextIndex = (index + 1) % tabs.length;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') nextIndex = (index - 1 + tabs.length) % tabs.length;
    if (event.key === 'Home') nextIndex = 0;
    if (event.key === 'End') nextIndex = tabs.length - 1;
    if (nextIndex === undefined) return;
    event.preventDefault();
    const nextId = tabs[nextIndex][0];
    setActive(nextId);
    tabRefs.current[nextId]?.focus();
  }

  return (
    <section className="v2-surface v2-learning" aria-label="学习空间">
      <header className="v2-page-header">
        <div><span className="v2-eyebrow">Persistent Learning Assets</span><h1>学习空间</h1><p>让研究资料、问题与能力路径跨写作和书本持续复用。</p></div>
        <button className="v2-button" onClick={() => void refreshAll()}><RefreshCw />全部刷新</button>
      </header>
      {assetsLoading && <div className="v2-banner" role="status">正在加载可复用的版本化来源…</div>}
      {assetsError && <div className="v2-error" role="alert">版本化来源加载失败：{assetsError}。学习记录仍可使用，但本次不能新增来源绑定。</div>}

      <section className="v2-section">
        <div className="v2-section__heading"><div><h2>材料与记录</h2><p>从研究过程沉淀可检索、可复习的长期资产。</p></div></div>
        <div className="v2-learning-grid">
          <LearningTile title="Notebook" description="保留来源和版本的研究笔记" icon={<NotebookPen />} resource={notebooks} empty="还没有 Notebook" onOpen={() => setActive('notebooks')} preview={(item) => <><strong>{item.title}</strong><span>{item.recordCount} 条记录 · {formatTime(item.updatedAt)}</span></>} />
          <LearningTile title="Question Bank" description="问题、答案、错题与复习日期" icon={<CircleHelp />} resource={questions} empty="还没有研究问题" onOpen={() => setActive('questions')} preview={(item) => <><strong>{item.prompt}</strong><span>{item.wrong ? '错题' : item.favorite ? '已收藏' : '待学习'} · {formatTime(item.updatedAt)}</span></>} />
          <LearningTile title="研究问答历史" description="本地持久会话、消息与来源锚点" icon={<Bot />} resource={qaSessions} empty="还没有研究问答会话" onOpen={() => setActive('qa')} preview={(item) => <><strong>{item.title}</strong><span>{item.messageCount} 条消息 · {formatTime(item.updatedAt)}</span></>} />
        </div>
      </section>

      <section className="v2-section">
        <div className="v2-section__heading"><div><h2>研究成长</h2><p>按“待答问题 → 到期复习 → 未掌握目标”排序。</p></div></div>
        <div className="v2-learning-grid">
          <LearningTile title="Mastery Path" description="诊断、讲解、费曼检查与复习" icon={<BrainCircuit />} resource={masteryPaths} empty="还没有掌握路径" onOpen={() => setActive('mastery')} preview={(item) => <><strong>{item.title}</strong><span>{item.unansweredCount} 待答 · {item.dueReviewCount} 待复习 · {Math.round(item.progress * 100)}%</span></>} />
          <LearningTile title="AI 工作模式" description="为不同科研任务选择行为边界" icon={<Sparkles />} resource={personas} empty="还没有工作模式" onOpen={() => setActive('personas')} preview={(item) => <><strong>{item.name}</strong><span>{item.active ? '当前启用' : item.description || '未启用'}</span></>} />
          <LearningTile title="Skills / SOP" description="可审计的研究流程与工具说明" icon={<Wrench />} resource={skills} empty="还没有 Skills / SOP" onOpen={() => setActive('skills')} preview={(item) => <><strong>{item.name}</strong><span>v{item.version} · {item.enabled ? '启用' : '停用'}</span></>} />
        </div>
      </section>

      <section className="v2-learning-detail">
        <div className="v2-tabs" role="tablist" aria-label="学习空间分类">
          {tabs.map(([id, label], index) => <button key={id} ref={(node) => { tabRefs.current[id] = node; }} id={`v2-learning-tab-${id}`} type="button" role="tab" tabIndex={active === id ? 0 : -1} aria-selected={active === id} aria-controls={`v2-learning-panel-${id}`} className={active === id ? 'is-active' : ''} onClick={() => setActive(id)} onKeyDown={(event) => onTabKeyDown(event, index)}>{label}</button>)}
        </div>
        {active === 'notebooks' && <NotebookPanel api={api} notebooks={notebooks} availableAssets={availableAssets} onOpenKnowledge={openKnowledgeAsset} initialNotebookId={initialNotebookId} initialRecordId={initialRecordId} />}
        {active === 'questions' && <QuestionsPanel api={api} questions={questions} masteryPaths={masteryPaths} availableAssets={availableAssets} onOpenKnowledge={openKnowledgeAsset} initialQuestionId={initialQuestionId} />}
        {active === 'qa' && <ResearchQAPanel api={api} sessions={qaSessions} availableAssets={availableAssets} onOpenKnowledge={openKnowledgeAsset} initialSessionId={initialSessionId} />}
        {active === 'mastery' && <MasteryPanel api={api} masteryPaths={masteryPaths} initialMasteryPathId={initialMasteryPathId} />}
        {active === 'personas' && <PersonasPanel api={api} personas={personas} />}
        {active === 'skills' && <SkillsPanel api={api} skills={skills} />}
      </section>
      <KnowledgeSourcePreviewDialog api={api} target={previewTarget} onClose={() => setPreviewTarget(undefined)} />
    </section>
  );
}
