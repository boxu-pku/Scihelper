import { useEffect, useMemo, useRef, useState } from 'react';
import { CircleHelp, NotebookPen, Send, X } from 'lucide-react';
import { v2Api, type AssetRef, type V2ApiClient, type WritingDocument } from '../../lib/v2';
import { BoundAssetRefs, assetRefKey } from './VersionedAssetRefs';

export type LearningExportTarget = 'notebook' | 'question';

export function documentLearningAssets(document: WritingDocument): AssetRef[] {
  const documentRef: AssetRef = {
    kind: 'document',
    id: document.id,
    title: document.title,
    version: String(document.revision),
    fingerprint: document.contentHash
  };
  const unique = new Map<string, AssetRef>();
  for (const asset of [documentRef, ...document.assets]) unique.set(assetRefKey(asset), asset);
  return [...unique.values()];
}

export interface SendToLearningDialogProps {
  open: boolean;
  document: WritingDocument;
  onClose: () => void;
  api?: V2ApiClient;
  onCompleted?: (target: LearningExportTarget, createdId: string) => void;
  onOpenKnowledge?: (asset: AssetRef) => void;
}

export function SendToLearningDialog({
  open,
  document,
  onClose,
  api = v2Api,
  onCompleted,
  onOpenKnowledge
}: SendToLearningDialogProps) {
  const dialogRef = useRef<HTMLElement>(null);
  const [target, setTarget] = useState<LearningExportTarget>('notebook');
  const [notebooks, setNotebooks] = useState<Awaited<ReturnType<V2ApiClient['listNotebooks']>>>([]);
  const [notebookId, setNotebookId] = useState('');
  const [recordTitle, setRecordTitle] = useState(document.title);
  const [questionPrompt, setQuestionPrompt] = useState('');
  const [referenceAnswer, setReferenceAnswer] = useState('');
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const assets = useMemo(() => documentLearningAssets(document), [document]);

  useEffect(() => {
    if (!open) return;
    setTarget('notebook');
    setRecordTitle(document.title);
    setQuestionPrompt('');
    setReferenceAnswer('');
    setNotice('');
    setLoading(true);
    let active = true;
    void api.listNotebooks().then((items) => {
      if (!active) return;
      setNotebooks(items);
      setNotebookId((current) => items.some((item) => item.id === current) ? current : items[0]?.id ?? '');
    }).catch((error) => {
      if (active) setNotice(error instanceof Error ? error.message : 'Notebook 列表加载失败');
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [api, document.id, document.title, open]);

  useEffect(() => {
    if (!open) return;
    dialogRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !busy) onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [busy, onClose, open]);

  if (!open) return null;

  async function send() {
    setBusy(true);
    setNotice('');
    try {
      if (target === 'notebook') {
        const notebook = notebooks.find((item) => item.id === notebookId);
        if (!notebook) throw new Error('请选择一个可用 Notebook。');
        const created = await api.createNotebookRecord(notebook.id, {
          title: recordTitle.trim() || document.title,
          content: document.content,
          assets
        }, notebook.revision);
        setNotice(`已发送到 Notebook“${notebook.title}”，并保存 ${assets.length} 个固定版本来源。`);
        onCompleted?.('notebook', created.id);
      } else {
        if (!questionPrompt.trim()) throw new Error('请输入要加入 Question Bank 的研究问题。');
        const created = await api.createQuestion({
          prompt: questionPrompt.trim(),
          ...(referenceAnswer.trim() ? { referenceAnswer: referenceAnswer.trim() } : {}),
          assets
        });
        setNotice(`已加入 Question Bank，并保存 ${assets.length} 个固定版本来源。`);
        onCompleted?.('question', created.id);
      }
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '发送失败');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="v2-source-preview-backdrop" role="presentation" onMouseDown={() => { if (!busy) onClose(); }}>
      <section ref={dialogRef} className="v2-send-learning-dialog" role="dialog" aria-modal="true" aria-labelledby="v2-send-learning-title" tabIndex={-1} onMouseDown={(event) => event.stopPropagation()}>
        <header>
          <div><span className="v2-eyebrow">Versioned Learning Export</span><h2 id="v2-send-learning-title">发送到学习空间</h2></div>
          <button type="button" className="v2-icon-button" onClick={onClose} disabled={busy} aria-label="关闭发送到学习空间"><X /></button>
        </header>
        <fieldset className="v2-send-learning-targets">
          <legend>目标</legend>
          <label><input type="radio" name="learning-export-target" value="notebook" checked={target === 'notebook'} onChange={() => setTarget('notebook')} /><NotebookPen />Notebook</label>
          <label><input type="radio" name="learning-export-target" value="question" checked={target === 'question'} onChange={() => setTarget('question')} /><CircleHelp />Question Bank</label>
        </fieldset>

        {target === 'notebook' ? (
          <div className="v2-learning-form">
            <label className="v2-field"><span>目标 Notebook</span><select aria-label="目标 Notebook" value={notebookId} disabled={loading || busy} onChange={(event) => setNotebookId(event.target.value)}><option value="">{loading ? '加载中…' : '请选择 Notebook'}</option>{notebooks.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}</select></label>
            <label className="v2-field"><span>记录标题</span><input value={recordTitle} onChange={(event) => setRecordTitle(event.target.value)} /></label>
            <p>正文会复制为独立 Notebook 记录，原写作文档不会改变。</p>
          </div>
        ) : (
          <div className="v2-learning-form">
            <label className="v2-field"><span>研究问题</span><textarea aria-label="发送到 Question Bank 的研究问题" rows={3} value={questionPrompt} onChange={(event) => setQuestionPrompt(event.target.value)} /></label>
            <label className="v2-field"><span>参考答案（可选）</span><textarea aria-label="发送问题的参考答案" rows={3} value={referenceAnswer} onChange={(event) => setReferenceAnswer(event.target.value)} /></label>
          </div>
        )}

        <div><strong>将一并持久化的固定版本来源</strong><BoundAssetRefs assets={assets} onOpenKnowledge={onOpenKnowledge} /></div>
        {notice && <div className="v2-banner" role="status">{notice}</div>}
        <footer>
          <button type="button" className="v2-button v2-button--quiet" onClick={onClose} disabled={busy}>取消</button>
          <button type="button" className="v2-button v2-button--primary" onClick={() => void send()} disabled={busy || (target === 'notebook' ? !notebookId : !questionPrompt.trim())}><Send />确认发送</button>
        </footer>
      </section>
    </div>
  );
}
