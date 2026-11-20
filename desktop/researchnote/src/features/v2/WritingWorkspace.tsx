import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent } from 'react';
import CodeMirror, { EditorView } from '@uiw/react-codemirror';
import { markdown } from '@codemirror/lang-markdown';
import { diffWordsWithSpace } from 'diff';
import {
  ArchiveRestore,
  Bot,
  Check,
  ChevronLeft,
  Download,
  FilePlus2,
  Focus,
  History,
  ListTree,
  Minimize2,
  PanelLeftClose,
  PanelRightClose,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  Send,
  Sparkles,
  Trash2,
  X
} from 'lucide-react';
import {
  isStaleRevisionError,
  readWritingDraft,
  removeWritingDraft,
  sha256,
  v2Api,
  writeWritingDraft,
  type AssetRef,
  type AIEditMode,
  type AIEditProposal,
  type KnowledgeBase,
  type ModelProfile,
  type TextSelection,
  type V2ApiClient,
  type WritingDocument,
  type WritingDraft
} from '../../lib/v2';
import { formatTime, useAsyncResource } from './useAsyncResource';
import { SafeMarkdown } from './SafeMarkdown';
import {
  KnowledgeSourcePreviewDialog,
  previewTargetFromAnchor,
  previewTargetFromCitation,
  type KnowledgePreviewTarget
} from './KnowledgeSourcePreviewDialog';
import { SendToLearningDialog } from './SendToLearningDialog';
import {
  BoundAssetRefs,
  VersionedAssetSelector,
  assetRefKey,
  knowledgePreviewTargetFromAsset
} from './VersionedAssetRefs';
import { WorkspaceBindingSelect } from './WorkspaceBindingSelect';
import './v2.css';

export interface MarkdownEditorAdapterProps {
  value: string;
  onChange: (value: string) => void;
  onSelectionChange: (selection: TextSelection) => void;
  ariaLabel?: string;
}

const markdownExtension = markdown();

export function safeExternalCitationUrl(value?: string): string | undefined {
  if (!value) return undefined;
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : undefined;
  } catch {
    return undefined;
  }
}

/** Replacement seam for a future custom CodeMirror bundle. */
export function DefaultMarkdownEditor({ value, onChange, onSelectionChange, ariaLabel }: MarkdownEditorAdapterProps) {
  const editorExtensions = useMemo(() => [
    markdownExtension,
    EditorView.contentAttributes.of({ 'aria-label': ariaLabel ?? 'Markdown 编辑器' })
  ], [ariaLabel]);

  return (
    <CodeMirror
      value={value}
      height="100%"
      minHeight="460px"
      extensions={editorExtensions}
      onCreateEditor={(view) => {
        view.scrollDOM.tabIndex = 0;
        view.scrollDOM.setAttribute('aria-label', 'Markdown 编辑器滚动区域');
      }}
      onChange={(next, update) => {
        onChange(next);
        const range = update.state.selection.main;
        onSelectionChange({ from: range.from, to: range.to, text: next.slice(range.from, range.to) });
      }}
      onUpdate={(update) => {
        if (!update.selectionSet) return;
        const range = update.state.selection.main;
        onSelectionChange({ from: range.from, to: range.to, text: update.state.doc.sliceString(range.from, range.to) });
      }}
      basicSetup={{
        lineNumbers: true,
        foldGutter: true,
        highlightActiveLine: true,
        highlightActiveLineGutter: true
      }}
    />
  );
}

type EditorComponent = (props: MarkdownEditorAdapterProps) => React.ReactNode;

export interface WritingWorkspaceProps {
  api?: V2ApiClient;
  Editor?: EditorComponent;
  /** Explicitly enables a deterministic local proposal for UI demonstrations. */
  demoMode?: boolean;
  initialDocumentId?: string;
  availableAssets?: AssetRef[];
  assetsLoading?: boolean;
  assetsError?: string;
}

type SaveState = 'saved' | 'draft' | 'saving' | 'conflict' | 'error';
type MobilePane = 'editor' | 'preview' | 'ai';

const MOBILE_TABS: ReadonlyArray<{ id: MobilePane; label: string }> = [
  { id: 'editor', label: '编辑' },
  { id: 'preview', label: '预览' },
  { id: 'ai', label: 'AI' }
];

const modes: Array<{ value: AIEditMode; label: string }> = [
  { value: 'rewrite', label: '改写' },
  { value: 'shorten', label: '缩写' },
  { value: 'expand', label: '扩写' },
  { value: 'continue', label: '续写' },
  { value: 'polish', label: '学术润色' },
  { value: 'custom', label: '自定义' }
];

function makeDemoReplacement(text: string, mode: AIEditMode): string {
  if (mode === 'shorten') return text.split(/(?<=[。！？.!?])/).slice(0, 1).join('').trim() || text;
  if (mode === 'expand') return `${text}\n\n> [离线演示] 可在此补充研究背景、证据边界与下一步验证。`;
  if (mode === 'continue') return `${text}\n\n[离线演示续写：请连接模型后生成真实内容。]`;
  return `[离线演示提案]\n${text.trim()}`;
}

function applyProposalLocally(
  content: string,
  proposal: AIEditProposal,
  acceptedChangeIds: string[]
): string {
  const accepted = new Set(acceptedChangeIds);
  const blocks = proposal.changeBlocks;
  let cursor = 0;
  const parts: string[] = [];
  for (const block of blocks) {
    const from = block.from - proposal.selection.from;
    const to = block.to - proposal.selection.from;
    parts.push(proposal.selection.text.slice(cursor, from));
    parts.push(accepted.has(block.id) ? block.replacement : block.originalText);
    cursor = to;
  }
  parts.push(proposal.selection.text.slice(cursor));
  return `${content.slice(0, proposal.selection.from)}${parts.join('')}${content.slice(proposal.selection.to)}`;
}

function selectionMatches(content: string, selection: TextSelection): boolean {
  return Number.isInteger(selection.from)
    && Number.isInteger(selection.to)
    && selection.from >= 0
    && selection.to >= selection.from
    && selection.to <= content.length
    && content.slice(selection.from, selection.to) === selection.text;
}

function DiffView({ original, replacement, label = 'AI 修改差异' }: {
  original: string;
  replacement: string;
  label?: string;
}) {
  const parts = useMemo(
    () => diffWordsWithSpace(original, replacement),
    [original, replacement]
  );
  return (
    <div className="v2-diff" aria-label={label}>
      {parts.map((part, index) => (
        <span
          // Diff output is ordered and does not carry stable IDs.
          key={`${index}-${part.value.slice(0, 8)}`}
          className={part.added ? 'is-added' : part.removed ? 'is-removed' : undefined}
        >
          {part.value}
        </span>
      ))}
    </div>
  );
}

export function WritingWorkspace({
  api = v2Api,
  Editor = DefaultMarkdownEditor,
  demoMode = false,
  initialDocumentId,
  availableAssets = [],
  assetsLoading = false,
  assetsError
}: WritingWorkspaceProps) {
  const documents = useAsyncResource(() => api.listDocuments(), [api]);
  const trashedDocuments = useAsyncResource(
    () => api.listDocuments(true).then((items) => items.filter((item) => item.deletedAt)), [api]
  );
  const models = useAsyncResource(() => api.listModelProfiles(), [api]);
  const knowledgeBases = useAsyncResource(() => api.listKnowledgeBases(), [api]);
  const capabilities = useAsyncResource(() => api.getCapabilities(), [api]);
  const [selectedId, setSelectedId] = useState(initialDocumentId ?? '');
  const [document, setDocument] = useState<WritingDocument>();
  const revisions = useAsyncResource(
    () => selectedId ? api.listDocumentRevisions(selectedId) : Promise.resolve([]),
    [api, selectedId, document?.revision]
  );
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [selection, setSelection] = useState<TextSelection>({ from: 0, to: 0, text: '' });
  const [recoveryDraft, setRecoveryDraft] = useState<WritingDraft>();
  const [saveState, setSaveState] = useState<SaveState>('saved');
  const [notice, setNotice] = useState('');
  const [proposal, setProposal] = useState<AIEditProposal>();
  const [proposalBaseContent, setProposalBaseContent] = useState('');
  const [selectedChangeIds, setSelectedChangeIds] = useState<string[]>([]);
  const [lastAccepted, setLastAccepted] = useState<{
    proposalId: string;
    revisionId: string;
    assetCount: number;
  }>();
  const [mode, setMode] = useState<AIEditMode>('polish');
  const [instruction, setInstruction] = useState('');
  const [modelId, setModelId] = useState('');
  const [selectedKnowledgeIds, setSelectedKnowledgeIds] = useState<string[]>([]);
  const [boundAssetsDraft, setBoundAssetsDraft] = useState<AssetRef[]>([]);
  const [useWeb, setUseWeb] = useState(false);
  const [previewTarget, setPreviewTarget] = useState<KnowledgePreviewTarget>();
  const [sendToLearningOpen, setSendToLearningOpen] = useState(false);
  const [aiBusy, setAiBusy] = useState(false);
  const initialWideWorkspace = typeof window === 'undefined'
    || typeof window.matchMedia !== 'function'
    || window.matchMedia('(min-width: 769px)').matches;
  const initialWideContext = typeof window === 'undefined'
    || typeof window.matchMedia !== 'function'
    || window.matchMedia('(min-width: 1101px)').matches;
  const [libraryOpen, setLibraryOpen] = useState(initialWideWorkspace);
  const [aiOpen, setAiOpen] = useState(initialWideContext);
  const [mobilePane, setMobilePane] = useState<MobilePane>('editor');
  const [search, setSearch] = useState('');
  const [showTrash, setShowTrash] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [splitPercent, setSplitPercent] = useState(50);
  const [focusMode, setFocusMode] = useState(false);
  const [versionLabel, setVersionLabel] = useState('');
  const [mergeRequired, setMergeRequired] = useState(false);
  const [conflictServerDocument, setConflictServerDocument] = useState<WritingDocument>();
  const hydratedIdRef = useRef('');
  const contentRef = useRef(content);
  const titleRef = useRef(title);
  const documentRef = useRef(document);
  const saveInFlightRef = useRef(false);
  const saveQueuedRef = useRef(false);
  const mergeRequiredRef = useRef(false);
  const editorPaneRef = useRef<HTMLDivElement>(null);
  const previewRef = useRef<HTMLElement>(null);
  const mobileTabRefs = useRef<Record<MobilePane, HTMLButtonElement | null>>({
    editor: null,
    preview: null,
    ai: null
  });

  contentRef.current = content;
  titleRef.current = title;
  documentRef.current = document;
  mergeRequiredRef.current = mergeRequired;

  const outline = useMemo(() => content.split('\n').flatMap((line, lineIndex) => {
    const match = /^(#{1,6})\s+(.+?)\s*$/.exec(line);
    return match ? [{ level: match[1].length, title: match[2], line: lineIndex + 1 }] : [];
  }), [content]);
  const documentAssetSignature = useMemo(
    () => (document?.assets ?? []).map(assetRefKey).join('\n'),
    [document?.assets]
  );
  const boundAssetSignature = useMemo(
    () => boundAssetsDraft.map(assetRefKey).join('\n'),
    [boundAssetsDraft]
  );
  const boundAssetsDirty = documentAssetSignature !== boundAssetSignature;
  const selectableAssets = useMemo(() => {
    const byKey = new Map<string, AssetRef>();
    for (const asset of boundAssetsDraft) byKey.set(assetRefKey(asset), asset);
    for (const asset of availableAssets) {
      if (asset.kind === 'document' && asset.id === document?.id) continue;
      byKey.set(assetRefKey(asset), asset);
    }
    return [...byKey.values()];
  }, [availableAssets, boundAssetsDraft, document?.id]);

  useEffect(() => {
    setBoundAssetsDraft(document?.assets ?? []);
  }, [document?.id, documentAssetSignature]);

  // 打开/切换文档后回到开头：@uiw/react-codemirror 在受控 value 被整体替换时，
  // forceUpdate() 的 dispatch 不带 selection，CodeMirror 会把光标落到文档末尾并自动
  // 滚动到底；上面的双向滚动同步又把预览一起带下去，表现为"点开后闪一下停在末尾"。
  // 这里在文档切换后的下一帧把光标与两侧滚动位置一并复位到开头。
  useEffect(() => {
    if (!document?.id) return;
    const schedule = typeof window.requestAnimationFrame === 'function'
      ? window.requestAnimationFrame.bind(window)
      : (cb: FrameRequestCallback) => window.setTimeout(cb, 0);
    const cancel = typeof window.cancelAnimationFrame === 'function'
      ? window.cancelAnimationFrame.bind(window)
      : (id: number) => window.clearTimeout(id);
    const frame = schedule(() => {
      const editorScroller = editorPaneRef.current?.querySelector<HTMLElement>('.cm-scroller');
      if (editorScroller) {
        const view = EditorView.findFromDOM(editorScroller);
        if (view) {
          view.dispatch({ selection: { anchor: 0 }, scrollIntoView: false });
        }
        editorScroller.scrollTop = 0;
      }
      if (previewRef.current) previewRef.current.scrollTop = 0;
    });
    return () => cancel(frame);
  }, [document?.id]);

  useEffect(() => {
    const editorScroller = editorPaneRef.current?.querySelector<HTMLElement>('.cm-scroller');
    const previewScroller = previewRef.current;
    if (!editorScroller || !previewScroller) return;
    let locked = false;
    let frame = 0;
    const synchronize = (source: HTMLElement, target: HTMLElement) => {
      if (locked) return;
      locked = true;
      const sourceRange = Math.max(1, source.scrollHeight - source.clientHeight);
      const targetRange = Math.max(0, target.scrollHeight - target.clientHeight);
      target.scrollTop = (source.scrollTop / sourceRange) * targetRange;
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(() => { locked = false; });
    };
    const editorToPreview = () => synchronize(editorScroller, previewScroller);
    const previewToEditor = () => synchronize(previewScroller, editorScroller);
    editorScroller.addEventListener('scroll', editorToPreview, { passive: true });
    previewScroller.addEventListener('scroll', previewToEditor, { passive: true });
    return () => {
      editorScroller.removeEventListener('scroll', editorToPreview);
      previewScroller.removeEventListener('scroll', previewToEditor);
      window.cancelAnimationFrame(frame);
    };
  }, [document?.id, mobilePane]);

  useEffect(() => {
    if (!focusMode) return;
    const exitFocus = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setFocusMode(false);
    };
    window.addEventListener('keydown', exitFocus);
    return () => window.removeEventListener('keydown', exitFocus);
  }, [focusMode]);

  useEffect(() => {
    if (!selectedId && documents.data?.length) setSelectedId(documents.data[0].id);
  }, [documents.data, selectedId]);

  useEffect(() => {
    if (!modelId) {
      const ready = models.data?.find((item) => item.ready);
      if (ready) setModelId(ready.id);
    }
  }, [modelId, models.data]);

  const webCapability = capabilities.data?.find(
    (item) => item.category === 'web' || item.id === 'web_search'
  );
  const webReady = webCapability?.status === 'ready';
  const webUnavailableReason = capabilities.loading
    ? '正在检测 Web 搜索能力…'
    : capabilities.error
      ? `能力检测失败：${capabilities.error}`
      : webCapability?.detail || (webCapability
        ? `当前状态：${webCapability.status}`
        : '本机后端未声明 Web 搜索能力');

  useEffect(() => {
    if (!webReady && useWeb) setUseWeb(false);
  }, [useWeb, webReady]);

  useEffect(() => {
    if (!selectedId) {
      setDocument(undefined);
      return;
    }
    let current = true;
    setNotice('');
    setProposal(undefined);
    setSelectedChangeIds([]);
    setLastAccepted(undefined);
    setSendToLearningOpen(false);
    setRecoveryDraft(undefined);
    // The FastAPI/SQLite document is authoritative. Load it independently so
    // an unavailable or blocked IndexedDB draft store can never leave a real
    // document stuck behind the empty-state screen.
    void api.getDocument(selectedId)
      .then((loaded) => {
        if (!current) return;
        hydratedIdRef.current = selectedId;
        setDocument(loaded);
        setTitle(loaded.title);
        setContent(loaded.content);
        setSaveState('saved');
        setMergeRequired(false);
        setConflictServerDocument(undefined);
        void readWritingDraft(selectedId).then((draft) => {
          if (!current) return;
          if (draft && (draft.content !== loaded.content || draft.title !== loaded.title)) {
            setRecoveryDraft(draft);
            if (draft.baseRevisionId !== loaded.revisionId) {
              setNotice('发现基于较旧修订的崩溃恢复草稿；恢复后请人工核对差异再保存。');
            }
          }
        });
      })
      .catch((error: unknown) => {
        if (current) setNotice(error instanceof Error ? error.message : '文档加载失败');
      });
    return () => {
      current = false;
    };
  }, [api, selectedId]);

  useEffect(() => {
    if (!proposal || proposal.status !== 'proposed') return;
    if (content !== proposalBaseContent || document?.revisionId !== proposal.baseRevisionId) {
      setProposal((current) => current?.id === proposal.id ? { ...current, status: 'stale' } : current);
      setNotice('正文或基础修订已变化；当前 AI 提案已失效，只能查看或拒绝。');
    }
  }, [content, document?.revisionId, proposal, proposalBaseContent]);

  useEffect(() => {
    if (!proposal) {
      setSelectedChangeIds([]);
      return;
    }
    setSelectedChangeIds(proposal.changeBlocks.map((block) => block.id));
  }, [proposal?.id]);

  const saveLatest = useCallback(async () => {
    if (mergeRequiredRef.current) {
      setNotice('当前内容处于人工合并状态；请先载入服务器版本，或明确保存人工合并结果。');
      return;
    }
    const active = documentRef.current;
    if (!active || saveInFlightRef.current) {
      saveQueuedRef.current = true;
      return;
    }
    const snapshot = { title: titleRef.current, content: contentRef.current };
    if (snapshot.title === active.title && snapshot.content === active.content) {
      setSaveState('saved');
      return;
    }
    saveInFlightRef.current = true;
    saveQueuedRef.current = false;
    setSaveState('saving');
    try {
      const saved = await api.saveDocument(active.id, snapshot, active.revisionId);
      setDocument(saved);
      documentRef.current = saved;
      const changedDuringSave = titleRef.current !== snapshot.title || contentRef.current !== snapshot.content;
      if (changedDuringSave) {
        await writeWritingDraft({
          documentId: saved.id,
          title: titleRef.current,
          content: contentRef.current,
          baseRevisionId: saved.revisionId,
          savedAt: new Date().toISOString()
        });
      } else {
        await removeWritingDraft(saved.id);
      }
      setSaveState(changedDuringSave ? 'draft' : 'saved');
      if (changedDuringSave) saveQueuedRef.current = true;
    } catch (error) {
      if (isStaleRevisionError(error)) {
        setSaveState('conflict');
        setNotice('服务器版本已变化。当前本地草稿已保留，请重新载入并人工合并。');
      } else {
        setSaveState('error');
        setNotice(error instanceof Error ? error.message : '自动保存失败');
      }
    } finally {
      saveInFlightRef.current = false;
      if (saveQueuedRef.current && documentRef.current) {
        saveQueuedRef.current = false;
        window.setTimeout(() => void saveLatest(), 0);
      }
    }
  }, [api]);

  async function saveBoundAssets() {
    const active = documentRef.current;
    if (!active || saveInFlightRef.current || !boundAssetsDirty) return;
    const snapshot = {
      title: titleRef.current,
      content: contentRef.current,
      assets: boundAssetsDraft,
      label: '更新写作来源'
    };
    saveInFlightRef.current = true;
    saveQueuedRef.current = false;
    setSaveState('saving');
    setNotice('');
    try {
      const saved = await api.saveDocument(active.id, snapshot, active.revisionId);
      setDocument(saved);
      documentRef.current = saved;
      setBoundAssetsDraft(saved.assets);
      const changedDuringSave =
        titleRef.current !== snapshot.title || contentRef.current !== snapshot.content;
      if (changedDuringSave) {
        await writeWritingDraft({
          documentId: saved.id,
          title: titleRef.current,
          content: contentRef.current,
          baseRevisionId: saved.revisionId,
          savedAt: new Date().toISOString()
        });
        saveQueuedRef.current = true;
      } else {
        await removeWritingDraft(saved.id);
      }
      setSaveState(changedDuringSave ? 'draft' : 'saved');
      setNotice(`已固定 ${saved.assets.length} 个写作来源；后续 AI 提案将使用这些版本。`);
      await revisions.reload();
    } catch (error) {
      if (isStaleRevisionError(error)) {
        setSaveState('conflict');
        setNotice('服务器版本已变化。来源选择尚未保存，本地正文草稿仍保留，请重新载入并人工合并。');
      } else {
        setSaveState('error');
        setNotice(error instanceof Error ? error.message : '写作来源保存失败');
      }
    } finally {
      saveInFlightRef.current = false;
      if (saveQueuedRef.current && documentRef.current) {
        saveQueuedRef.current = false;
        window.setTimeout(() => void saveLatest(), 0);
      }
    }
  }

  useEffect(() => {
    if (!document || hydratedIdRef.current !== document.id) return;
    if (title === document.title && content === document.content) return;
    setSaveState((current) => (current === 'conflict' ? current : 'draft'));
    const draftTimer = window.setTimeout(() => {
      void writeWritingDraft({
        documentId: document.id,
        title,
        content,
        baseRevisionId: document.revisionId,
        savedAt: new Date().toISOString()
      });
    }, 300);
    const saveTimer = mergeRequired ? undefined : window.setTimeout(() => void saveLatest(), 1500);
    return () => {
      window.clearTimeout(draftTimer);
      if (saveTimer !== undefined) window.clearTimeout(saveTimer);
    };
  }, [content, document, mergeRequired, saveLatest, title]);

  async function preserveConcurrentDraft(saved: WritingDocument, message: string) {
    const draft: WritingDraft = {
      documentId: saved.id,
      title: titleRef.current,
      content: contentRef.current,
      baseRevisionId: saved.revisionId,
      savedAt: new Date().toISOString()
    };
    await writeWritingDraft(draft);
    setRecoveryDraft(draft);
    setDocument(saved);
    documentRef.current = saved;
    setConflictServerDocument(saved);
    setMergeRequired(true);
    mergeRequiredRef.current = true;
    setSaveState('conflict');
    setNotice(message);
  }

  async function commitManualMerge() {
    const active = documentRef.current;
    if (!active || !mergeRequiredRef.current || saveInFlightRef.current) return;
    const snapshot = { title: titleRef.current, content: contentRef.current };
    saveInFlightRef.current = true;
    setSaveState('saving');
    try {
      const saved = await api.saveDocument(active.id, snapshot, active.revisionId);
      const changedDuringSave = titleRef.current !== snapshot.title || contentRef.current !== snapshot.content;
      setDocument(saved);
      documentRef.current = saved;
      if (changedDuringSave) {
        await preserveConcurrentDraft(saved, '人工合并保存期间又有新编辑；新内容仍保留在恢复草稿中，请再次核对。');
        return;
      }
      await removeWritingDraft(saved.id);
      setRecoveryDraft(undefined);
      setConflictServerDocument(undefined);
      setMergeRequired(false);
      mergeRequiredRef.current = false;
      setProposal(undefined);
      setSaveState('saved');
      setNotice('人工合并结果已作为新修订保存。');
      await revisions.reload();
    } catch (error) {
      setSaveState('conflict');
      setNotice(error instanceof Error ? error.message : '人工合并保存失败；恢复草稿仍保留。');
    } finally {
      saveInFlightRef.current = false;
    }
  }

  function loadConflictServerVersion() {
    const server = conflictServerDocument;
    if (!server) return;
    setTitle(server.title);
    setContent(server.content);
    setDocument(server);
    documentRef.current = server;
    setConflictServerDocument(undefined);
    setMergeRequired(false);
    mergeRequiredRef.current = false;
    setProposal(undefined);
    setSaveState('saved');
    setNotice('已载入服务器版本；并发编辑仍保留为恢复草稿，可按需恢复后人工核对。');
  }

  function closeLibraryAfterCompactSelection() {
    if (
      typeof window !== 'undefined'
      && typeof window.matchMedia === 'function'
      && window.matchMedia('(max-width: 768px)').matches
    ) {
      setLibraryOpen(false);
    }
  }

  async function createDocument() {
    setNotice('');
    try {
      const created = await api.createDocument({ title: '未命名文稿', content: '# 未命名文稿\n' });
      documents.setData((items) => [created, ...(items ?? [])]);
      setSelectedId(created.id);
      closeLibraryAfterCompactSelection();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '新建文稿失败');
    }
  }

  async function trashDocument() {
    const active = documentRef.current;
    if (!active) return;
    setNotice('');
    try {
      await api.deleteDocument(active.id, active.revision);
      setConfirmDelete(false);
      setSelectedId('');
      setDocument(undefined);
      await Promise.all([documents.reload(), trashedDocuments.reload()]);
      setNotice('文稿已移入回收站；服务器修订、本地恢复草稿和历史版本均未物理删除。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '文稿移入回收站失败');
      await documents.reload();
    }
  }

  async function restoreDocument(id: string, revision: number) {
    setNotice('');
    try {
      const restored = await api.restoreDocument(id, revision);
      await Promise.all([documents.reload(), trashedDocuments.reload()]);
      setSelectedId(restored.id);
      setShowTrash(false);
      setNotice('文稿及其完整修订历史已恢复。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '文稿恢复失败');
      await trashedDocuments.reload();
    }
  }

  function toggleFocusMode() {
    setFocusMode((current) => {
      const next = !current;
      if (next) {
        setLibraryOpen(false);
        setAiOpen(false);
      }
      return next;
    });
  }

  function jumpToOutline(index: number) {
    const heading = previewRef.current?.querySelectorAll<HTMLElement>('h1, h2, h3, h4, h5, h6')[index];
    heading?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  async function createNamedVersion() {
    const active = documentRef.current;
    const label = versionLabel.trim();
    if (!active || !label || saveInFlightRef.current) return;
    const snapshot = { title: titleRef.current, content: contentRef.current };
    saveInFlightRef.current = true;
    setSaveState('saving');
    setNotice('');
    try {
      const saved = await api.saveDocument(active.id, {
        title: snapshot.title,
        content: snapshot.content,
        label
      }, active.revisionId);
      setVersionLabel('');
      await revisions.reload();
      if (titleRef.current !== snapshot.title || contentRef.current !== snapshot.content) {
        await preserveConcurrentDraft(saved, `不可变版本“${label}”已创建，但请求期间还有新编辑；新内容已保留，需人工核对后再保存。`);
        return;
      }
      setDocument(saved);
      documentRef.current = saved;
      setSaveState('saved');
      await removeWritingDraft(saved.id);
      setNotice(`已创建不可变版本“${label}”。`);
    } catch (error) {
      if (isStaleRevisionError(error)) {
        setSaveState('conflict');
        setNotice('服务器版本已变化，命名版本未创建；本地草稿仍保留。');
      } else {
        setSaveState('error');
        setNotice(error instanceof Error ? error.message : '命名版本创建失败');
      }
    } finally {
      saveInFlightRef.current = false;
    }
  }

  async function restoreRevisionSnapshot(revisionId: string) {
    const active = documentRef.current;
    if (!active || saveInFlightRef.current) return;
    if (titleRef.current !== active.title || contentRef.current !== active.content) {
      setNotice('请先保存当前草稿，再从修订历史恢复；未保存内容不会被静默覆盖。');
      return;
    }
    const capturedTitle = titleRef.current;
    const capturedContent = contentRef.current;
    const capturedRevisionId = active.revisionId;
    saveInFlightRef.current = true;
    setSaveState('saving');
    setNotice('');
    try {
      const restored = await api.restoreDocumentRevision(
        active.id, revisionId, capturedRevisionId
      );
      const changedDuringRestore = titleRef.current !== capturedTitle
        || contentRef.current !== capturedContent
        || documentRef.current?.revisionId !== capturedRevisionId;
      if (changedDuringRestore) {
        await preserveConcurrentDraft(
          restored,
          '历史修订已作为服务器新版本恢复，但请求期间仍有编辑；新编辑已保留，需人工合并。'
        );
        return;
      }
      setDocument(restored);
      documentRef.current = restored;
      setTitle(restored.title);
      setContent(restored.content);
      setProposal(undefined);
      setLastAccepted(undefined);
      setSaveState('saved');
      await removeWritingDraft(restored.id);
      await revisions.reload();
      setNotice(`已将历史修订恢复为新的不可变修订 v${restored.revision}。`);
    } catch (error) {
      if (isStaleRevisionError(error)) setSaveState('conflict');
      else setSaveState('error');
      setNotice(error instanceof Error ? error.message : '恢复历史修订失败');
    } finally {
      saveInFlightRef.current = false;
    }
  }

  async function exportMarkdown() {
    if (!document || saveInFlightRef.current) {
      setNotice('文稿正在保存，请稍后再导出。');
      return;
    }
    try {
      await saveLatest();
      const active = documentRef.current;
      if (!active || active.id !== document.id || saveInFlightRef.current || mergeRequiredRef.current) return;
      const snapshot = { title: titleRef.current, content: contentRef.current };
      if (active.title !== snapshot.title || active.content !== snapshot.content) {
        setNotice('文稿在保存期间又发生变化；请等待自动保存完成后再导出。');
        return;
      }
      saveInFlightRef.current = true;
      const versioned = await api.saveDocument(active.id, {
        title: snapshot.title,
        content: snapshot.content,
        label: `导出 ${new Date().toLocaleString('zh-CN')}`
      }, active.revisionId);
      const changedDuringExport = titleRef.current !== snapshot.title || contentRef.current !== snapshot.content;
      if (changedDuringExport) {
        await preserveConcurrentDraft(versioned, '导出请求期间还有新编辑；下载内容与不可变导出修订一致，新编辑已保留为恢复草稿。');
      } else {
        setDocument(versioned);
        documentRef.current = versioned;
        setSaveState('saved');
        await removeWritingDraft(versioned.id);
      }
      await revisions.reload();
      const safeTitle = (snapshot.title.trim() || 'research-note').replace(/[\\/:*?"<>|]+/g, '-');
      const blob = new Blob([snapshot.content], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const anchor = window.document.createElement('a');
      anchor.href = url;
      anchor.download = `${safeTitle}.md`;
      anchor.click();
      URL.revokeObjectURL(url);
      setNotice(changedDuringExport
        ? '已导出请求开始时的不可变快照；期间的新编辑未被覆盖，仍在恢复草稿中。'
        : '已创建不可变导出修订，并导出 Markdown。');
    } catch (error) {
      if (isStaleRevisionError(error)) setSaveState('conflict');
      setNotice(error instanceof Error ? error.message : 'Markdown 导出失败');
    } finally {
      saveInFlightRef.current = false;
    }
  }

  async function requestProposal() {
    if (!document || aiBusy) return;
    if (proposal) {
      setNotice('请先接受或拒绝当前提案，再生成新的提案。');
      return;
    }
    if (mode !== 'continue' && !selection.text.trim()) {
      setNotice('请先在编辑器中选中要修改的文字。');
      return;
    }
    if (!demoMode && !modelId) {
      setNotice('没有可用的模型配置。请先在设置中配置云模型、Ollama 或 LM Studio。');
      return;
    }
    setAiBusy(true);
    setNotice('');
    try {
      if (saveInFlightRef.current) {
        setNotice('文稿正在保存，请等待保存完成后再生成提案。');
        return;
      }
      if (titleRef.current !== documentRef.current?.title || contentRef.current !== documentRef.current?.content) {
        await saveLatest();
      }
      const activeDocument = documentRef.current;
      const capturedContent = contentRef.current;
      if (!activeDocument || activeDocument.content !== capturedContent || saveInFlightRef.current) {
        setNotice('文稿在保存期间又发生变化。请等待自动保存完成后重试。');
        return;
      }
      const cursor = Math.min(Math.max(selection.to, 0), capturedContent.length);
      const effectiveSelection = mode === 'continue'
        ? { from: cursor, to: cursor, text: '' }
        : selection;
      if (!selectionMatches(capturedContent, effectiveSelection)) {
        setNotice('选区已随正文变化而失效，请重新选择文字。');
        return;
      }
      const capturedHash = await sha256(capturedContent);
      const demoReplacement = makeDemoReplacement(effectiveSelection.text, mode);
      const next = demoMode
        ? {
            id: `demo-${Date.now()}`,
            documentId: activeDocument.id,
            status: 'proposed' as const,
            mode,
            baseRevisionId: activeDocument.revisionId,
            baseHash: capturedHash,
            selection: effectiveSelection,
            replacement: demoReplacement,
            changeBlocks: [{
              id: 'demo-change-1',
              from: effectiveSelection.from,
              to: effectiveSelection.to,
              originalText: effectiveSelection.text,
              replacement: demoReplacement,
              citationIds: []
            }],
            citations: [],
            trace: ['离线演示：未调用模型或知识库'],
            createdAt: new Date().toISOString(),
            demo: true
          }
        : await api.createAIEdit({
            documentId: activeDocument.id,
            baseRevisionId: activeDocument.revisionId,
            baseHash: capturedHash,
            selection: effectiveSelection,
            mode,
            instruction: instruction.trim() || undefined,
            knowledgeBaseIds: selectedKnowledgeIds,
            useWeb,
            modelProfileId: modelId
          });
      const responseMatchesRequest = next.documentId === activeDocument.id
        && next.baseRevisionId === activeDocument.revisionId
        && next.baseHash === capturedHash
        && next.selection.from === effectiveSelection.from
        && next.selection.to === effectiveSelection.to
        && next.selection.text === effectiveSelection.text;
      // Initialize the review decision in the same render as the proposal.
      // Waiting for a follow-up effect briefly exposes a disabled accept
      // control and can drop a legitimate first click.
      setSelectedChangeIds(next.changeBlocks.map((block) => block.id));
      if (!responseMatchesRequest || contentRef.current !== capturedContent || documentRef.current?.revisionId !== activeDocument.revisionId) {
        setProposal({ ...next, status: 'stale' });
        setNotice(responseMatchesRequest
          ? '提案生成期间正文或版本已经变化；该提案只能查看，不能应用。'
          : '服务器返回的提案与请求基础不一致；为避免覆盖正文，已将其标记为过期。');
      } else {
        setProposal(next);
      }
      setProposalBaseContent(capturedContent);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'AI 提案生成失败');
    } finally {
      setAiBusy(false);
    }
  }

  async function acceptProposal() {
    if (!document || !proposal) return;
    if (!selectedChangeIds.length) {
      setNotice('至少选择一个变更块；若全部不采用，请使用“全部拒绝”。');
      return;
    }
    const currentHash = await sha256(content);
    if (content !== proposalBaseContent
      || proposal.status !== 'proposed'
      || document.revisionId !== proposal.baseRevisionId
      || currentHash !== proposal.baseHash
      || !selectionMatches(content, proposal.selection)) {
      setProposal({ ...proposal, status: 'stale' });
      setNotice('正文或基础修订已变化，不能覆盖应用此提案。请重新生成或人工合并。');
      return;
    }
    if (proposal.demo) {
      setContent(applyProposalLocally(content, proposal, selectedChangeIds));
      setProposal(undefined);
      setNotice('已应用离线演示提案；这不是模型生成结果。');
      return;
    }
    const capturedTitle = titleRef.current;
    const capturedContent = contentRef.current;
    const capturedRevisionId = document.revisionId;
    const capturedProposalId = proposal.id;
    const capturedChangeIds = [...selectedChangeIds];
    setAiBusy(true);
    try {
      const saved = await api.acceptAIEdit(
        document.id, capturedProposalId, capturedRevisionId, capturedChangeIds
      );
      const changedDuringAccept = titleRef.current !== capturedTitle
        || contentRef.current !== capturedContent
        || documentRef.current?.revisionId !== capturedRevisionId;
      if (changedDuringAccept) {
        setProposal((current) => current?.id === capturedProposalId ? { ...current, status: 'accepted' } : current);
        setLastAccepted({
          proposalId: capturedProposalId,
          revisionId: saved.revisionId,
          assetCount: saved.assets.length
        });
        await preserveConcurrentDraft(saved, 'AI 提案已在服务器接受，但请求期间正文又被编辑；新编辑没有被覆盖，现已进入人工合并状态。');
        return;
      }
      setDocument(saved);
      documentRef.current = saved;
      setTitle(saved.title);
      setContent(saved.content);
      setProposal(undefined);
      setLastAccepted({
        proposalId: capturedProposalId,
        revisionId: saved.revisionId,
        assetCount: saved.assets.length
      });
      setSaveState('saved');
      await removeWritingDraft(saved.id);
      await revisions.reload();
      setNotice(
        `已接受 ${capturedChangeIds.length}/${proposal.changeBlocks.length} 个变更；`
        + `正文与 ${saved.assets.length} 个版本化来源已保存为新修订。`
      );
    } catch (error) {
      if (isStaleRevisionError(error)) {
        setProposal({ ...proposal, status: 'stale' });
        setNotice('服务器拒绝了过期提案（409 stale_revision）。');
      } else {
        setNotice(error instanceof Error ? error.message : '接受提案失败');
      }
    } finally {
      setAiBusy(false);
    }
  }

  async function rejectProposal() {
    if (!document || !proposal) return;
    setAiBusy(true);
    try {
      if (!proposal.demo) {
        if (!proposal.etag) throw new Error('AI 提案缺少并发校验信息，请重新生成');
        await api.rejectAIEdit(document.id, proposal.id, proposal.etag);
      }
      setProposal(undefined);
      setSelectedChangeIds([]);
      setNotice('已拒绝该 AI 提案，正文未发生变化。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '拒绝提案失败');
    } finally {
      setAiBusy(false);
    }
  }

  async function undoAcceptedProposal() {
    const active = documentRef.current;
    const accepted = lastAccepted;
    if (!active || !accepted || aiBusy) return;
    if (active.revisionId !== accepted.revisionId
      || titleRef.current !== active.title
      || contentRef.current !== active.content) {
      setNotice('AI 接受修订已不再是当前未改动版本，不能自动撤销；可从修订历史恢复。');
      return;
    }
    const capturedTitle = titleRef.current;
    const capturedContent = contentRef.current;
    const capturedRevisionId = active.revisionId;
    setAiBusy(true);
    setNotice('');
    try {
      const restored = await api.undoAIEdit(
        active.id, accepted.proposalId, capturedRevisionId
      );
      const changedDuringUndo = titleRef.current !== capturedTitle
        || contentRef.current !== capturedContent
        || documentRef.current?.revisionId !== capturedRevisionId;
      if (changedDuringUndo) {
        await preserveConcurrentDraft(
          restored,
          'AI 修改已在服务器撤销，但请求期间仍有编辑；新编辑已保留，需人工合并。'
        );
        return;
      }
      setDocument(restored);
      documentRef.current = restored;
      setTitle(restored.title);
      setContent(restored.content);
      setLastAccepted(undefined);
      setProposal(undefined);
      setSaveState('saved');
      await removeWritingDraft(restored.id);
      await revisions.reload();
      setNotice(`已撤销本次 AI 修改，并创建新的不可变修订 v${restored.revision}。`);
    } catch (error) {
      if (isStaleRevisionError(error)) {
        setLastAccepted(undefined);
        setNotice('AI 接受修订已不是当前版本，服务器拒绝自动撤销。可从修订历史恢复。');
      } else {
        setNotice(error instanceof Error ? error.message : '撤销 AI 修改失败');
      }
    } finally {
      setAiBusy(false);
    }
  }

  const filteredDocuments = (documents.data ?? []).filter((item) =>
    `${item.title} ${item.excerpt ?? ''}`.toLowerCase().includes(search.toLowerCase())
  );
  const wordCount = content.trim() ? content.trim().split(/\s+/).length : 0;
  const readyModels = (models.data ?? []).filter((item: ModelProfile) => item.ready);

  function activateMobilePane(id: MobilePane) {
    setMobilePane(id);
    if (id === 'ai') setAiOpen(true);
  }

  function onMobileTabKeyDown(event: ReactKeyboardEvent<HTMLButtonElement>, index: number) {
    let nextIndex: number | undefined;
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') nextIndex = (index + 1) % MOBILE_TABS.length;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') nextIndex = (index - 1 + MOBILE_TABS.length) % MOBILE_TABS.length;
    if (event.key === 'Home') nextIndex = 0;
    if (event.key === 'End') nextIndex = MOBILE_TABS.length - 1;
    if (nextIndex === undefined) return;
    event.preventDefault();
    const nextId = MOBILE_TABS[nextIndex].id;
    activateMobilePane(nextId);
    mobileTabRefs.current[nextId]?.focus();
  }

  return (
    <section className={`v2-surface v2-writing ${focusMode ? 'is-focus-mode' : ''}`} aria-label="AI 写作工作台">
      <header className="v2-toolbar">
        <div className="v2-toolbar__title">
          {!libraryOpen && <button className="v2-icon-button" onClick={() => setLibraryOpen(true)} aria-label="打开文稿库"><ChevronLeft /></button>}
          <div>
            <strong>AI 写作工作台</strong>
            <span>{document ? `${wordCount} 词 · ${content.length} 字符` : '选择或新建文稿'}</span>
          </div>
        </div>
        <div className="v2-toolbar__actions">
          <span className={`v2-save-state is-${saveState}`} role="status" aria-label="保存状态"><Save />{saveState === 'saved' ? '已保存' : saveState === 'saving' ? '保存中' : saveState === 'draft' ? '本地草稿' : saveState === 'conflict' ? '版本冲突' : '保存失败'}</span>
          {document && <button className="v2-button v2-button--quiet" onClick={() => void saveLatest()}><RefreshCw />立即保存</button>}
          {document && <button
            className="v2-button v2-button--quiet"
            disabled={saveState !== 'saved' || mergeRequired || document.title !== title || document.content !== content}
            onClick={() => setSendToLearningOpen(true)}
          ><Send />发送到学习空间</button>}
          {document && <button className="v2-icon-button" onClick={toggleFocusMode} aria-label={focusMode ? '退出专注模式' : '进入专注模式'}>{focusMode ? <Minimize2 /> : <Focus />}</button>}
          <button
            className="v2-icon-button"
            onClick={() => setAiOpen((open) => !open)}
            aria-label={aiOpen ? '收起 AI 面板' : '打开 AI 面板'}
            aria-controls="v2-writing-ai"
            aria-expanded={aiOpen}
          ><PanelRightClose /></button>
        </div>
      </header>

      {notice && <div className="v2-banner" role="status">{notice}</div>}
      {mergeRequired && conflictServerDocument && (
        <div className="v2-recovery" role="alert">
          <div>
            <strong>需要人工合并</strong>
            <span>服务器已保存 v{conflictServerDocument.revision}；当前编辑与恢复草稿均未被覆盖。</span>
          </div>
          <button className="v2-button v2-button--primary" onClick={() => void commitManualMerge()}>保存人工合并结果</button>
          <button className="v2-button" onClick={loadConflictServerVersion}>载入服务器版本</button>
        </div>
      )}
      {demoMode && <div className="v2-banner v2-banner--warning"><Bot />离线演示模式：提案是确定性占位结果，不会调用或冒充 AI。</div>}

      {document && (
        <div className="v2-mobile-tabs" role="tablist" aria-label="写作视图">
          {MOBILE_TABS.map(({ id, label }, index) => (
            <button
              key={id}
              ref={(node) => { mobileTabRefs.current[id] = node; }}
              id={`v2-writing-tab-${id}`}
              type="button"
              role="tab"
              tabIndex={mobilePane === id ? 0 : -1}
              aria-selected={mobilePane === id}
              aria-controls={`v2-writing-${id}`}
              className={mobilePane === id ? 'is-active' : ''}
              onClick={() => activateMobilePane(id)}
              onKeyDown={(event) => onMobileTabKeyDown(event, index)}
            >
              {label}
            </button>
          ))}
        </div>
      )}

      <div className={`v2-writing__grid mobile-pane-${mobilePane} ${libraryOpen ? '' : 'is-library-closed'} ${aiOpen ? '' : 'is-ai-closed'}`}>
        {libraryOpen && (
          <aside className="v2-panel v2-library">
            <div className="v2-panel__heading"><strong>文稿库</strong><span className="v2-inline-actions"><button className="v2-icon-button" onClick={() => setShowTrash((value) => !value)} aria-label={showTrash ? '关闭文稿回收站' : '打开文稿回收站'} aria-pressed={showTrash}><Trash2 /></button><button className="v2-icon-button" onClick={() => setLibraryOpen(false)} aria-label="收起文稿库"><PanelLeftClose /></button></span></div>
            <label className="v2-search"><Search aria-hidden="true" /><input aria-label="搜索文稿" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="搜索文稿" /></label>
            <button className="v2-button v2-button--primary v2-button--full" onClick={() => void createDocument()}><FilePlus2 />新建 Markdown 文稿</button>
            <div className="v2-list" aria-busy={documents.loading}>
              {documents.error && <button className="v2-error" onClick={() => void documents.reload()}>加载失败：{documents.error}（重试）</button>}
              {filteredDocuments.map((item) => (
                <button key={item.id} className={`v2-list-item ${item.id === selectedId ? 'is-active' : ''}`} onClick={() => { setSelectedId(item.id); closeLibraryAfterCompactSelection(); }}>
                  <strong>{item.title}</strong><span>{item.excerpt || '暂无摘要'}</span><small>{formatTime(item.updatedAt)}</small>
                </button>
              ))}
            </div>
            {document && <WorkspaceBindingSelect
              api={api}
              assetKind="document"
              assetId={document.id}
              initialWorkspaceIds={document.workspaceIds}
            />}
            {document && (confirmDelete ? <div className="v2-inline-confirm" role="alert"><span>移入回收站？未同步的本地草稿会保留用于恢复。</span><button className="v2-button v2-button--danger" onClick={() => void trashDocument()}>确认删除</button><button className="v2-button v2-button--quiet" onClick={() => setConfirmDelete(false)}>取消</button></div> : <button className="v2-button v2-button--quiet v2-button--full" onClick={() => setConfirmDelete(true)}><Trash2 />删除当前文稿</button>)}
            {showTrash && <section className="v2-trash-panel" aria-label="文稿回收站"><strong>回收站</strong>{(trashedDocuments.data ?? []).map((item) => <article key={item.id}><div><strong>{item.title}</strong><small>{formatTime(item.deletedAt)}</small></div><button className="v2-button v2-button--quiet" onClick={() => void restoreDocument(item.id, item.revision)}><ArchiveRestore />恢复</button></article>)}{!trashedDocuments.loading && !(trashedDocuments.data ?? []).length && <p>回收站为空。</p>}</section>}
          </aside>
        )}

        <main className="v2-writing__main">
          {!document ? (
            <div className="v2-empty"><Sparkles /><strong>从一篇独立文稿开始</strong><p>日记内容通过“发送到写作”复制为 Markdown，不会破坏原始 HTML。</p></div>
          ) : (
            <>
              {recoveryDraft && (
                <div className="v2-recovery">
                  <div>
                    <strong>{recoveryDraft.baseRevisionId === document.revisionId ? '发现未同步的本地草稿' : '发现基于旧修订的恢复草稿'}</strong>
                    <span>{recoveryDraft.baseRevisionId === document.revisionId ? formatTime(recoveryDraft.savedAt) : `${formatTime(recoveryDraft.savedAt)} · 恢复后需人工核对`}</span>
                  </div>
                  <button className="v2-button" onClick={() => { setTitle(recoveryDraft.title); setContent(recoveryDraft.content); setRecoveryDraft(undefined); }}><RotateCcw />恢复</button>
                  <button className="v2-button v2-button--quiet" onClick={() => { void removeWritingDraft(document.id); setRecoveryDraft(undefined); }}><X />忽略</button>
                </div>
              )}
              <input className="v2-title-input" value={title} onChange={(event) => setTitle(event.target.value)} aria-label="文稿标题" />
              <div className="v2-writing-subtoolbar" aria-label="文稿工具">
                <details>
                  <summary><ListTree />大纲 <span>{outline.length}</span></summary>
                  <div className="v2-writing-popover">
                    {outline.length ? outline.map((heading, index) => (
                      <button key={`${heading.line}-${heading.title}`} style={{ paddingInlineStart: `${10 + (heading.level - 1) * 12}px` }} onClick={() => jumpToOutline(index)}>
                        <span>{heading.title}</span><small>L{heading.line}</small>
                      </button>
                    )) : <p>添加 Markdown 标题后会在这里生成大纲。</p>}
                  </div>
                </details>
                <details>
                  <summary><History />修订 <span>{revisions.data?.length ?? 0}</span></summary>
                  <div className="v2-writing-popover v2-version-popover">
                    <label>版本名称<input value={versionLabel} onChange={(event) => setVersionLabel(event.target.value)} placeholder="例如：提交前版本" /></label>
                    <button className="v2-button v2-button--primary" disabled={!versionLabel.trim() || saveState === 'saving'} onClick={() => void createNamedVersion()}>创建不可变版本</button>
                    <ol>{(revisions.data ?? []).slice(0, 12).map((revision) => <li key={revision.id}><strong>v{revision.revision}</strong><span>{revision.label || formatTime(revision.createdAt)}</span><button type="button" className="v2-button v2-button--quiet" disabled={revision.id === document.revisionId || saveState === 'saving'} aria-label={`恢复 v${revision.revision}`} onClick={() => void restoreRevisionSnapshot(revision.id)}>{revision.id === document.revisionId ? '当前' : '恢复'}</button></li>)}</ol>
                  </div>
                </details>
                <label className="v2-split-control">分栏比例<input type="range" min="30" max="70" value={splitPercent} onChange={(event) => setSplitPercent(Number(event.target.value))} aria-label="调整编辑与预览分栏比例" /></label>
                <button className="v2-button v2-button--quiet" disabled={saveState === 'saving'} onClick={() => void exportMarkdown()}><Download />导出 Markdown</button>
              </div>
              <div className="v2-editor-split" style={{ gridTemplateColumns: `minmax(0, ${splitPercent}fr) minmax(0, ${100 - splitPercent}fr)` }}>
                <div ref={editorPaneRef} id="v2-writing-editor" className="v2-editor-pane" role="tabpanel" aria-labelledby="v2-writing-tab-editor" aria-label="Markdown 编辑"><Editor key={document?.id} value={content} onChange={setContent} onSelectionChange={setSelection} ariaLabel="Markdown 源码" /></div>
                <article ref={previewRef} id="v2-writing-preview" className="v2-preview markdown-body" role="tabpanel" aria-labelledby="v2-writing-tab-preview" aria-label="Markdown 安全预览" tabIndex={0}><SafeMarkdown>{content}</SafeMarkdown></article>
              </div>
            </>
          )}
        </main>

        {aiOpen && (
          <aside id="v2-writing-ai" className="v2-panel v2-ai-panel" role="tabpanel" aria-labelledby="v2-writing-tab-ai" aria-label="AI 提案面板">
            <div className="v2-panel__heading"><strong>AI 提案</strong><Sparkles /></div>
            <label className="v2-field"><span>操作</span><select value={mode} onChange={(event) => setMode(event.target.value as AIEditMode)}>{modes.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}</select></label>
            <label className="v2-field"><span>模型</span><select value={modelId} onChange={(event) => setModelId(event.target.value)} disabled={demoMode}><option value="">选择已配置模型</option>{readyModels.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
            <label className="v2-field"><span>指令</span><textarea rows={3} value={instruction} onChange={(event) => setInstruction(event.target.value)} placeholder="可选：说明语气、边界或目标" /></label>
            <fieldset className="v2-check-list"><legend>知识库</legend>{knowledgeBases.loading && <span>加载中…</span>}{(knowledgeBases.data ?? []).map((kb: KnowledgeBase) => <label key={kb.id}><input type="checkbox" checked={selectedKnowledgeIds.includes(kb.id)} onChange={(event) => setSelectedKnowledgeIds((ids) => event.target.checked ? [...ids, kb.id] : ids.filter((id) => id !== kb.id))} />{kb.name}</label>)}</fieldset>
            <details className="v2-writing-sources">
              <summary>研究资料 <span>{boundAssetsDraft.length}</span></summary>
              <div>
                {assetsLoading && <small className="v2-muted-copy" role="status">正在读取研究记录与跨模块来源…</small>}
                {assetsError && <small className="v2-error" role="alert">来源目录读取失败：{assetsError}。现有绑定仍会保留。</small>}
                <VersionedAssetSelector
                  assets={selectableAssets}
                  value={boundAssetsDraft}
                  onChange={setBoundAssetsDraft}
                  label="文稿固定来源"
                  disabled={assetsLoading || saveState === 'saving'}
                />
                {boundAssetsDraft.length > 0 && (
                  <BoundAssetRefs
                    assets={boundAssetsDraft}
                    label="当前拟保存的写作来源"
                    onOpenKnowledge={(asset) => {
                      const target = knowledgePreviewTargetFromAsset(asset);
                      if (target) setPreviewTarget(target);
                    }}
                  />
                )}
                <small className="v2-muted-copy">
                  科研记录、知识资料和学习资产需先固定到文稿修订，AI 才会读取这些版本。
                </small>
                <button
                  type="button"
                  className="v2-button v2-button--primary v2-button--full"
                  disabled={!document || !boundAssetsDirty || saveState === 'saving'}
                  onClick={() => void saveBoundAssets()}
                ><Save />{boundAssetsDirty ? '保存来源版本' : '来源已保存'}</button>
              </div>
            </details>
            <label className="v2-toggle"><input type="checkbox" checked={useWeb} onChange={(event) => setUseWeb(event.target.checked)} disabled={demoMode || !webReady} />使用 Web 搜索</label>
            {!webReady && <small className="v2-muted">Web 搜索不可用：{demoMode ? '离线演示模式不调用外部服务' : webUnavailableReason}</small>}
            {boundAssetsDirty && <small className="v2-muted" role="status">研究资料选择尚未写入权威修订，保存后方可生成提案。</small>}
            <div className="v2-selection"><span>{mode === 'continue' ? '从光标位置续写' : selection.text ? `已选择 ${selection.text.length} 字符` : '尚未选择文字'}</span>{selection.text && <blockquote>{selection.text.slice(0, 180)}</blockquote>}</div>
            <button className="v2-button v2-button--primary v2-button--full" disabled={!document || aiBusy || !!proposal || boundAssetsDirty} onClick={() => void requestProposal()}><Sparkles />{aiBusy ? '生成中…' : demoMode ? '生成离线演示提案' : '生成提案'}</button>
            {lastAccepted && document?.revisionId === lastAccepted.revisionId && (
              <div className="v2-proposal is-accepted" role="status">
                <div className="v2-proposal__heading"><strong>AI 修改已保存</strong><span>可安全撤销</span></div>
                <p>正文与 {lastAccepted.assetCount} 个版本化来源已写入当前不可变修订。</p>
                <button
                  type="button"
                  className="v2-button v2-button--quiet v2-button--full"
                  disabled={aiBusy || title !== document.title || content !== document.content}
                  onClick={() => void undoAcceptedProposal()}
                ><RotateCcw />撤销本次 AI 修改</button>
              </div>
            )}
            {proposal && (
              <div className={`v2-proposal ${proposal.status === 'stale' ? 'is-stale' : ''}`}>
                <div className="v2-proposal__heading"><strong>{proposal.demo ? '离线演示差异' : proposal.status === 'accepted' ? '已接受，待人工合并' : '待审阅差异'}</strong><span>{proposal.status === 'stale' ? '已过期' : proposal.status === 'accepted' ? '服务器已保存' : modes.find((item) => item.value === proposal.mode)?.label}</span></div>
                <div className="v2-change-blocks" aria-label="逐块审批">
                  {proposal.changeBlocks.map((block, index) => {
                    const selected = selectedChangeIds.includes(block.id);
                    return (
                      <section key={block.id} className={`v2-change-block ${selected ? 'is-selected' : 'is-rejected'}`}>
                        <div className="v2-change-block__heading">
                          <label>
                            <input
                              type="checkbox"
                              aria-label={`接受变更 ${index + 1}`}
                              checked={selected}
                              disabled={proposal.status !== 'proposed' || aiBusy}
                              onChange={(event) => setSelectedChangeIds((ids) => event.target.checked
                                ? [...ids, block.id]
                                : ids.filter((id) => id !== block.id))}
                            />
                            <span>变更 {index + 1}</span>
                          </label>
                          <small>{selected ? '接受' : '拒绝'}</small>
                        </div>
                        <DiffView
                          original={block.originalText}
                          replacement={block.replacement}
                          label={`变更 ${index + 1} 差异`}
                        />
                      </section>
                    );
                  })}
                </div>
                {!!proposal.citations.length && <><p className="v2-muted">本机已验证的版本引用会在接受后合并到文稿来源；Web 结果保留检索时的内容哈希和外部 URL。</p><div className="v2-citations">{proposal.citations.map((citation) => {
                  const externalUrl = safeExternalCitationUrl(citation.externalUrl);
                  return externalUrl
                    ? <a key={citation.id} href={externalUrl} target="_blank" rel="noopener noreferrer" title={citation.excerpt} aria-label={`打开外部来源 ${citation.label}`}>{citation.label}</a>
                    : <button type="button" key={citation.id} title={citation.excerpt} onClick={() => setPreviewTarget(previewTargetFromCitation(citation))} aria-label={`查看来源 ${citation.label}`}>{citation.label}</button>;
                })}</div></>}
                {!!proposal.trace?.length && <details><summary>生成轨迹</summary><ol>{proposal.trace.map((line) => <li key={line}>{line}</li>)}</ol></details>}
                {proposal.status !== 'accepted' && <div className="v2-inline-actions"><button className="v2-button v2-button--primary" aria-label="应用所选变更" disabled={proposal.status !== 'proposed' || aiBusy || !selectedChangeIds.length} onClick={() => void acceptProposal()}><Check />应用所选（{selectedChangeIds.length}/{proposal.changeBlocks.length}）</button><button className="v2-button" disabled={aiBusy} onClick={() => void rejectProposal()}><X />全部拒绝</button></div>}
              </div>
            )}
          </aside>
        )}
      </div>
      <KnowledgeSourcePreviewDialog api={api} target={previewTarget} onClose={() => setPreviewTarget(undefined)} />
      {document && <SendToLearningDialog
        open={sendToLearningOpen}
        document={document}
        api={api}
        onClose={() => setSendToLearningOpen(false)}
        onOpenKnowledge={(asset) => {
          if (!asset.anchor) return;
          setSendToLearningOpen(false);
          setPreviewTarget(previewTargetFromAnchor(asset.anchor, asset.kind, asset.title));
        }}
        onCompleted={() => setNotice('已将当前文稿及固定版本来源发送到学习空间。')}
      />}
    </section>
  );
}
