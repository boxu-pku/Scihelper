import { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  BookMarked,
  BookOpen,
  Bookmark,
  BookmarkCheck,
  Bot,
  Check,
  ChevronRight,
  FilePlus2,
  GripVertical,
  LoaderCircle,
  MessageCircle,
  Plus,
  RefreshCw,
  RotateCcw,
  Send,
  Trash2,
  Undo2,
  X
} from 'lucide-react';
import {
  v2Api,
  type AssetRef,
  type Book,
  type BookBlock,
  type BookBlockType,
  type BookFlashcardProgress,
  type BookPage,
  type BookPageNote,
  type BookProposal,
  type BookQuizAttempt,
  type BookSpine,
  type BookSummary,
  type Citation,
  type Job,
  type PageChatMessage,
  type ReadingProgress,
  type SourceAnchor,
  type V2ApiClient
} from '../../lib/v2';
import { formatTime, useAsyncResource } from './useAsyncResource';
import { SafeMarkdown, safeImageSource } from './SafeMarkdown';
import { WorkspaceBindingSelect } from './WorkspaceBindingSelect';
import './v2.css';

export interface InteractiveBooksProps {
  api?: V2ApiClient;
  availableAssets?: AssetRef[];
  initialBookId?: string;
  initialPageId?: string;
  onOpenCitation?: (citation: Citation, asset?: AssetRef) => void;
  onOpenSourceAnchor?: (
    anchor: SourceAnchor,
    label?: string,
    sourceKind?: AssetRef['kind'],
    asset?: AssetRef
  ) => void;
}

const blockTypes: Array<{ value: BookBlockType; label: string }> = [
  ['text', '文本'], ['heading', '章节标题'], ['callout', '提示框'], ['formula', '公式'],
  ['code', '代码'], ['image', '图片'], ['mermaid', 'Mermaid'], ['quiz', '测验'],
  ['flashcard', '闪卡'], ['timeline', '时间线'], ['deep_reading', '深入阅读'], ['user_note', '用户笔记']
].map(([value, label]) => ({ value: value as BookBlockType, label }));

function newBlockPayload(type: BookBlockType): {
  type: BookBlockType; content: string; metadata: Record<string, unknown>;
} {
  switch (type) {
    case 'heading': return { type, content: '新章节', metadata: { level: 2 } };
    case 'callout': return { type, content: '新的研究提示', metadata: { variant: 'info', title: '提示' } };
    case 'formula': return { type, content: 'E=mc^2', metadata: { displayMode: true } };
    case 'code': return { type, content: '', metadata: { language: 'text', caption: '' } };
    case 'image': return { type, content: '/brand/researchapp-mark.svg', metadata: { alt: 'ResearchApp 本机图示', caption: '' } };
    case 'mermaid': return { type, content: 'flowchart LR\n  A["来源"] --> B["结论"]', metadata: { diagramKind: 'flowchart' } };
    case 'quiz': return { type, content: '请选择正确答案', metadata: { options: ['选项 A', '选项 B'], correctIndex: 0, explanation: '' } };
    case 'flashcard': return { type, content: '复习卡', metadata: { cards: [{ id: `card-${Date.now()}`, front: '问题', back: '答案' }] } };
    case 'timeline': return { type, content: '研究时间线', metadata: { events: [{ date: '当前版本', title: '研究节点', description: '' }] } };
    case 'deep_reading': return { type, content: '深入阅读内容', metadata: { recommendedReason: '' } };
    case 'user_note': return { type, content: '记录你的理解', metadata: {} };
    default: return { type, content: '', metadata: {} };
  }
}

const LOCAL_BOOK_IMAGE = /^\/(?:api\/v1\/files|brand|icons)\//;
const RASTER_DATA_IMAGE = /^data:image\/(?:png|jpe?g|gif|webp|avif);base64,/i;

/**
 * Interactive books are compiled from imported or generated sources, so their
 * image policy is deliberately narrower than general Markdown. Remote URLs are
 * rejected here as a second line of defence against implicit network requests.
 */
export function safeBookImageSource(value: string): string | undefined {
  const source = safeImageSource(value);
  return source && (LOCAL_BOOK_IMAGE.test(source) || RASTER_DATA_IMAGE.test(source))
    ? source
    : undefined;
}

interface BookBlockViewProps {
  block: BookBlock;
  quizAttempt?: BookQuizAttempt;
  flashcardProgress: Record<string, BookFlashcardProgress>;
  onAnswerQuiz: (answerIndex: number) => void;
  onReviewFlashcard: (cardId: string, familiarity: number) => void;
}

function BookBlockView({
  block, quizAttempt, flashcardProgress, onAnswerQuiz, onReviewFlashcard
}: BookBlockViewProps) {
  if (block.status === 'generating') return <div className="v2-book-block__state"><LoaderCircle />区块生成中…</div>;
  if (block.status === 'error') return <div className="v2-book-block__state is-error"><AlertTriangle />{block.error || '该区块生成失败'}</div>;
  switch (block.type) {
    case 'heading':
      return <h2>{block.content}</h2>;
    case 'callout':
      return <blockquote className="v2-callout"><SafeMarkdown math={false}>{block.content}</SafeMarkdown></blockquote>;
    case 'formula':
      return <div className="v2-formula"><SafeMarkdown>{`$$${block.content}$$`}</SafeMarkdown></div>;
    case 'code':
      return <pre className="v2-code" role="region" aria-label="代码区块，可横向滚动" tabIndex={0}><code>{block.content}</code></pre>;
    case 'image': {
      const source = safeBookImageSource(block.content);
      return source
        ? <figure><img src={source} alt={String(block.metadata?.alt ?? '书本插图')} loading="lazy" referrerPolicy="no-referrer" /><figcaption>{String(block.metadata?.caption ?? '')}</figcaption></figure>
        : <div className="v2-book-block__state is-error"><AlertTriangle />图片地址不安全或不受支持</div>;
    }
    case 'mermaid':
      return <div className="v2-diagram-source"><SafeMarkdown math={false}>{`\`\`\`mermaid\n${block.content}\n\`\`\``}</SafeMarkdown><small>Mermaid 以 strict 安全级别渲染；链接与 click 指令由后端拒绝。</small></div>;
    case 'quiz': {
      const options = Array.isArray(block.metadata?.options) ? block.metadata.options.map(String) : [];
      return <div className="v2-quiz"><strong>{block.content}</strong>{options.map((option, index) => <button type="button" key={option} disabled={!!quizAttempt} onClick={() => onAnswerQuiz(index)}>{option}</button>)}{quizAttempt && <p role="status" className={quizAttempt.correct ? 'is-correct' : 'is-wrong'}>{quizAttempt.correct ? '回答正确' : '回答不正确'} · {quizAttempt.feedback}</p>}</div>;
    }
    case 'flashcard': {
      const cards = Array.isArray(block.metadata?.cards) ? block.metadata.cards : [];
      return <div className="v2-flash-cards">{cards.length ? cards.map((card, index) => { const value = card as Record<string, unknown>; const cardId = String(value.id ?? `card-${index + 1}`); const saved = flashcardProgress[cardId]; return <article key={cardId}><details><summary>{String(value.front ?? `卡片 ${index + 1}`)}</summary><p>{String(value.back ?? '')}</p></details><div className="v2-flash-review" aria-label="闪卡熟悉度"><button type="button" onClick={() => onReviewFlashcard(cardId, 1)}>不熟</button><button type="button" onClick={() => onReviewFlashcard(cardId, 3)}>一般</button><button type="button" onClick={() => onReviewFlashcard(cardId, 5)}>熟悉</button>{saved && <small>熟悉度 {saved.familiarity}/5 · {saved.intervalDays} 天后复习</small>}</div></article>; }) : <p>{block.content}</p>}</div>;
    }
    case 'timeline': {
      const events = Array.isArray(block.metadata?.events) ? block.metadata.events : [];
      return <ol className="v2-timeline">{events.map((event, index) => { const item = event as Record<string, unknown>; return <li key={`${String(item.date)}-${index}`}><time>{String(item.date ?? '')}</time><strong>{String(item.title ?? '')}</strong><p>{String(item.description ?? '')}</p></li>; })}</ol>;
    }
    case 'deep_reading':
      return <details className="v2-deep-dive"><summary>深入阅读</summary><SafeMarkdown>{block.content}</SafeMarkdown></details>;
    case 'user_note':
      return <div className="v2-user-note"><strong>我的笔记</strong><p>{block.content || '点击编辑，记录你的理解。'}</p></div>;
    default:
      return <div className="markdown-body"><SafeMarkdown>{block.content}</SafeMarkdown></div>;
  }
}

function assetKey(asset: AssetRef): string {
  return JSON.stringify([asset.kind, asset.id, asset.version, asset.fingerprint]);
}

function CreationFlow({ proposal, spine, job }: { proposal?: BookProposal; spine?: BookSpine; job?: Job }) {
  const stage = job ? 3 : spine?.confirmedAt ? 3 : spine ? 2 : proposal ? 1 : 0;
  const steps = ['选择来源', '确认 Proposal', '确认目录', '逐页编译'];
  return <ol className="v2-book-flow">{steps.map((label, index) => <li key={label} className={index < stage ? 'is-complete' : index === stage ? 'is-current' : ''}><span>{index < stage ? <Check /> : index + 1}</span><strong>{label}</strong></li>)}</ol>;
}

export function InteractiveBooks({
  api = v2Api,
  availableAssets = [],
  initialBookId,
  initialPageId,
  onOpenCitation,
  onOpenSourceAnchor
}: InteractiveBooksProps) {
  const books = useAsyncResource(() => api.listBooks(), [api]);
  const [deletedBooks, setDeletedBooks] = useState<BookSummary[]>([]);
  const [showBookTrash, setShowBookTrash] = useState(false);
  const [pendingBookDelete, setPendingBookDelete] = useState('');
  const [selectedBookId, setSelectedBookId] = useState(initialBookId ?? '');
  const [book, setBook] = useState<Book>();
  const [page, setPage] = useState<BookPage>();
  const [progress, setProgress] = useState<ReadingProgress>();
  const [job, setJob] = useState<Job>();
  const [showCreate, setShowCreate] = useState(false);
  const [title, setTitle] = useState('');
  const [audience, setAudience] = useState('科研学习者');
  const [goal, setGoal] = useState('建立可交互、可追溯的专题读本');
  const [sourceKeys, setSourceKeys] = useState<string[]>([]);
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');
  const [insertType, setInsertType] = useState<BookBlockType>('text');
  const [chatInput, setChatInput] = useState('');
  const [chatSourceKeys, setChatSourceKeys] = useState<string[]>([]);
  const [chat, setChat] = useState<PageChatMessage[]>([]);
  const [deletedChat, setDeletedChat] = useState<PageChatMessage[]>([]);
  const [showChatTrash, setShowChatTrash] = useState(false);
  const [chatOpen, setChatOpen] = useState(true);
  const [pendingBlockDelete, setPendingBlockDelete] = useState('');
  const [deletedBlocks, setDeletedBlocks] = useState<BookBlock[]>([]);
  const [showBlockTrash, setShowBlockTrash] = useState(false);
  const [quizAttempts, setQuizAttempts] = useState<Record<string, BookQuizAttempt>>({});
  const [flashcardProgress, setFlashcardProgress] = useState<Record<string, Record<string, BookFlashcardProgress>>>({});
  const [pageNotes, setPageNotes] = useState<BookPageNote[]>([]);
  const [noteDraft, setNoteDraft] = useState('');
  const [lastDeletedNote, setLastDeletedNote] = useState<BookPageNote>();
  const [deletedNotes, setDeletedNotes] = useState<BookPageNote[]>([]);
  const [showNoteTrash, setShowNoteTrash] = useState(false);

  useEffect(() => {
    if (!selectedBookId) {
      setBook(undefined);
      setPage(undefined);
      setProgress(undefined);
      return;
    }
    let current = true;
    setNotice('');
    setBook(undefined);
    setPage(undefined);
    setProgress(undefined);
    setJob(undefined);
    setChat([]);
    setDeletedChat([]);
    setShowChatTrash(false);
    setChatSourceKeys([]);
    setPendingBlockDelete('');
    setDeletedBlocks([]);
    setShowBlockTrash(false);
    setQuizAttempts({});
    setFlashcardProgress({});
    setPageNotes([]);
    setLastDeletedNote(undefined);
    setDeletedNotes([]);
    setShowNoteTrash(false);
    void Promise.all([api.getBook(selectedBookId), api.getReadingProgress(selectedBookId)])
      .then(([loadedBook, loadedProgress]) => {
        if (!current) return;
        setBook(loadedBook);
        setProgress(loadedProgress);
        const requestedPage = loadedBook.chapters
          .flatMap((chapter) => chapter.pages)
          .find((candidate) => candidate.id === initialPageId)?.id;
        const preferredPage = requestedPage
          ?? loadedProgress.currentPageId
          ?? loadedBook.chapters[0]?.pages[0]?.id;
        if (preferredPage) {
          void api.getBookPage(loadedBook.id, preferredPage).then((loadedPage) => {
            if (current) setPage(loadedPage);
          }).catch((error: unknown) => {
            if (current) setNotice(error instanceof Error ? error.message : '书页加载失败');
          });
        }
      })
      .catch((error: unknown) => {
        if (current) setNotice(error instanceof Error ? error.message : '书本加载失败');
      });
    return () => {
      current = false;
    };
  }, [api, initialPageId, selectedBookId]);

  useEffect(() => {
    if (!book || !page) return;
    let current = true;
    setPageNotes(page.notes ?? []);
    const quizzes = page.blocks.filter((block) => block.type === 'quiz');
    const flashcards = page.blocks.filter((block) => block.type === 'flashcard');
    void Promise.all([
      api.listBookPageChat(book.id, page.id),
      ...quizzes.map((block) => api.listBookQuizAttempts(book.id, page.id, block.id)),
      ...flashcards.map((block) => api.listBookFlashcardProgress(book.id, page.id, block.id))
    ]).then((results) => {
      if (!current) return;
      const loadedChat = results[0] as PageChatMessage[];
      setChat((items) => [
        ...loadedChat,
        ...items.filter((item) => item.id.startsWith('local-') && !loadedChat.some((row) => row.id === item.id))
      ]);
      const nextQuizzes: Record<string, BookQuizAttempt> = {};
      quizzes.forEach((block, index) => {
        const attempts = results[1 + index] as BookQuizAttempt[];
        if (attempts[0]) nextQuizzes[block.id] = attempts[0];
      });
      // A user can answer while the initial persistence read is in flight.
      // Keep the locally confirmed response instead of letting that stale read
      // erase it when the promise resolves.
      setQuizAttempts((items) => ({ ...nextQuizzes, ...items }));
      const nextFlashcards: Record<string, Record<string, BookFlashcardProgress>> = {};
      flashcards.forEach((block, index) => {
        const rows = results[1 + quizzes.length + index] as BookFlashcardProgress[];
        nextFlashcards[block.id] = Object.fromEntries(rows.map((row) => [row.cardId, row]));
      });
      setFlashcardProgress((items) => {
        const merged = { ...nextFlashcards };
        Object.entries(items).forEach(([blockId, rows]) => {
          merged[blockId] = { ...(merged[blockId] ?? {}), ...rows };
        });
        return merged;
      });
    }).catch((error: unknown) => {
      if (current) setNotice(error instanceof Error ? error.message : '交互状态加载失败');
    });
    return () => { current = false; };
  }, [api, book?.id, page?.id]);

  useEffect(() => {
    if (!job || !['queued', 'running'].includes(job.status)) return;
    const jobId = job.id;
    let current = true;
    void api.waitForJob(jobId, (next) => {
      if (current) setJob(next);
    }).then(async (next) => {
      if (!current) return;
      setJob(next);
      if (selectedBookId) await hydrateCompiledBook(selectedBookId);
    }).catch(async (error: unknown) => {
      if (!current) return;
      if (selectedBookId) await hydrateCompiledBook(selectedBookId);
      if (current) {
        setNotice(error instanceof Error ? error.message : '任务状态读取失败');
      }
    });
    return () => { current = false; };
  }, [api, job?.id, selectedBookId]);

  const selectedAssets = useMemo(() => {
    const selected = new Set(sourceKeys);
    return availableAssets.filter((asset) => selected.has(assetKey(asset)));
  }, [availableAssets, sourceKeys]);

  async function hydrateCompiledBook(bookId: string) {
    const [refreshed, refreshedProgress] = await Promise.all([
      api.getBook(bookId),
      api.getReadingProgress(bookId)
    ]);
    setBook(refreshed);
    setProgress(refreshedProgress);
    const pageId = refreshedProgress.currentPageId ?? refreshed.chapters[0]?.pages[0]?.id;
    if (pageId) setPage(await api.getBookPage(bookId, pageId));
    await books.reload();
  }

  async function createBook() {
    if (!title.trim() || !audience.trim() || !goal.trim() || !selectedAssets.length) return;
    setBusy('create');
    setNotice('');
    try {
      const result = await api.createBook({ title: title.trim(), audience: audience.trim(), goal: goal.trim(), sourceRefs: selectedAssets });
      setBook({ ...result.book, proposal: result.proposal });
      setSelectedBookId(result.book.id);
      setShowCreate(false);
      setTitle('');
      setSourceKeys([]);
      await books.reload();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '书本 Proposal 生成失败');
    } finally {
      setBusy('');
    }
  }

  async function moveBookToTrash(item: BookSummary) {
    setBusy(`delete-book:${item.id}`);
    try {
      await api.deleteBook(item.id, item.revision);
      if (selectedBookId === item.id) setSelectedBookId('');
      setPendingBookDelete('');
      await books.reload();
      const allBooks = await api.listBooks(true);
      setDeletedBooks(allBooks.filter((candidate) => candidate.deletedAt));
      setShowBookTrash(true);
      setNotice('书本已移入回收站。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '书本删除失败');
    } finally {
      setBusy('');
    }
  }

  async function restoreDeletedBook(item: BookSummary) {
    setBusy(`restore-book:${item.id}`);
    try {
      await api.restoreBook(item.id, item.revision);
      setDeletedBooks((items) => items.filter((candidate) => candidate.id !== item.id));
      await books.reload();
      setNotice('书本已从回收站恢复。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '书本恢复失败');
    } finally {
      setBusy('');
    }
  }

  async function toggleBookTrash() {
    if (!showBookTrash) {
      const allBooks = await api.listBooks(true);
      setDeletedBooks(allBooks.filter((item) => item.deletedAt));
    }
    setShowBookTrash((value) => !value);
  }

  async function confirmProposal() {
    if (!book?.proposal || book.proposal.confirmedAt || book.spine || busy) return;
    setBusy('proposal');
    try {
      await api.confirmBookProposal(book.id, book.proposal.id, book.revision);
      setBook(await api.getBook(book.id));
      await books.reload();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Proposal 确认失败');
    } finally {
      setBusy('');
    }
  }

  async function confirmSpine() {
    // A spine can only exist after proposal approval, including books loaded
    // from older backends that did not echo proposal.confirmedAt.
    if (!book?.spine || book.spine.confirmedAt || busy) return;
    setBusy('spine');
    try {
      const createdJob = await api.confirmBookSpine(book.id, book.spine.id, book.revision);
      setJob(createdJob);
      if (createdJob.status === 'completed') {
        await hydrateCompiledBook(book.id);
      } else if (createdJob.status === 'failed' || createdJob.status === 'cancelled') {
        setNotice(createdJob.error || '书本编译任务未完成。');
        await hydrateCompiledBook(book.id);
      } else {
        setBook(await api.getBook(book.id));
        await books.reload();
      }
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '编译任务启动失败');
    } finally {
      setBusy('');
    }
  }

  async function cancelBookJob() {
    if (!job || !['queued', 'running'].includes(job.status)) return;
    setBusy('cancel-job');
    try {
      if (!job.etag) throw new Error('任务缺少并发校验信息，请刷新后重试');
      const cancelled = await api.cancelJob(job.id, job.etag);
      setJob(cancelled);
      setNotice('书本编译任务已取消；已完成的页面仍然保留。');
      if (book) await hydrateCompiledBook(book.id);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '书本编译任务取消失败');
    } finally {
      setBusy('');
    }
  }

  async function openPage(pageId: string) {
    if (!book || !progress) return;
    setBusy(`page:${pageId}`);
    setChat([]);
    setDeletedChat([]);
    setShowChatTrash(false);
    setQuizAttempts({});
    setFlashcardProgress({});
    setPageNotes([]);
    setDeletedNotes([]);
    setShowNoteTrash(false);
    setPendingBlockDelete('');
    try {
      const loaded = await api.getBookPage(book.id, pageId);
      setPage(loaded);
      const next = await api.updateReadingProgress(book.id, {
        currentPageId: pageId,
        visitedPageIds: Array.from(new Set([...(progress?.visitedPageIds ?? []), pageId]))
      }, progress.revision);
      setProgress(next);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '书页加载失败');
    } finally {
      setBusy('');
    }
  }

  async function toggleBookmark() {
    if (!book || !page || !progress) return;
    const bookmarked = progress.bookmarkedPageIds.includes(page.id);
    try {
      const next = await api.updateReadingProgress(book.id, {
        bookmarkedPageIds: bookmarked
          ? progress.bookmarkedPageIds.filter((id) => id !== page.id)
          : [...progress.bookmarkedPageIds, page.id]
      }, progress.revision);
      setProgress(next);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '书签保存失败');
    }
  }

  async function toggleWeakChapter() {
    if (!book || !page || !progress) return;
    const chapterId = page.chapterId;
    const weak = progress.weakChapterIds.includes(chapterId);
    try {
      const next = await api.updateReadingProgress(book.id, {
        weakChapterIds: weak
          ? progress.weakChapterIds.filter((id) => id !== chapterId)
          : [...progress.weakChapterIds, chapterId]
      }, progress.revision);
      setProgress(next);
      setNotice(weak ? '已取消本章弱项标记。' : '已将本章标记为弱项，便于后续复习。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '弱项标记保存失败');
    }
  }

  async function refreshPage(action: () => Promise<BookPage>, key: string) {
    setBusy(key);
    setNotice('');
    try {
      setPage(await action());
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '区块更新失败');
    } finally {
      setBusy('');
    }
  }

  async function regenerateBlock(block: BookBlock, useAi = false) {
    if (!book || !page) return;
    setBusy(`regenerate:${block.id}`);
    try {
      const nextJob = await api.regenerateBookBlock(
        book.id, page.id, block.id, block.revision, useAi
      );
      setJob(nextJob);
      setNotice(`${useAi ? 'AI 增强' : '本地确定性'}任务已提交：${nextJob.id}`);
      setPage(await api.getBookPage(book.id, page.id));
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '区块重试失败');
    } finally {
      setBusy('');
    }
  }

  async function answerQuiz(block: BookBlock, answerIndex: number) {
    if (!book || !page || busy) return;
    setBusy(`quiz:${block.id}`);
    try {
      const attempt = await api.answerBookQuiz(
        book.id, page.id, block.id, answerIndex, block.revision
      );
      setQuizAttempts((items) => ({ ...items, [block.id]: attempt }));
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '测验答案保存失败');
    } finally {
      setBusy('');
    }
  }

  async function reviewFlashcard(block: BookBlock, cardId: string, familiarity: number) {
    if (!book || !page || busy) return;
    setBusy(`flash:${block.id}:${cardId}`);
    try {
      const existing = flashcardProgress[block.id]?.[cardId];
      const saved = await api.reviewBookFlashcard(
        book.id, page.id, block.id, cardId, familiarity,
        existing?.revision ?? block.revision
      );
      setFlashcardProgress((items) => ({
        ...items,
        [block.id]: { ...(items[block.id] ?? {}), [cardId]: saved }
      }));
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '闪卡复习状态保存失败');
    } finally {
      setBusy('');
    }
  }

  async function moveBlockToTrash(block: BookBlock) {
    if (!book || !page) return;
    await refreshPage(
      () => api.deleteBookBlock(book.id, page.id, block.id, block.revision),
      `delete:${block.id}`
    );
    const trash = await api.listDeletedBookBlocks(book.id, page.id);
    setDeletedBlocks(trash);
    setShowBlockTrash(true);
    setNotice('区块已移入回收站，可随时恢复。');
  }

  async function restoreBlock(block: BookBlock) {
    if (!book || !page) return;
    await refreshPage(
      () => api.restoreBookBlock(book.id, page.id, block.id, block.revision),
      `restore:${block.id}`
    );
    setDeletedBlocks(await api.listDeletedBookBlocks(book.id, page.id));
    setNotice('区块已从回收站恢复。');
  }

  async function toggleBlockTrash() {
    if (!book || !page) return;
    if (!showBlockTrash) setDeletedBlocks(await api.listDeletedBookBlocks(book.id, page.id));
    setShowBlockTrash((value) => !value);
  }

  async function createPageNote() {
    if (!book || !page || !noteDraft.trim()) return;
    setBusy('page-note');
    try {
      const note = await api.createBookPageNote(book.id, page.id, noteDraft.trim(), page.revision);
      const refreshed = await api.getBookPage(book.id, page.id);
      setPage(refreshed);
      setPageNotes([note, ...pageNotes]);
      setNoteDraft('');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '页内笔记保存失败');
    } finally {
      setBusy('');
    }
  }

  async function deletePageNote(note: BookPageNote) {
    try {
      await api.deleteBookPageNote(note.id, note.revision);
      setPageNotes((items) => items.filter((item) => item.id !== note.id));
      const trashed = (await api.listBookPageNotes(note.bookId, note.pageId, true))
        .find((item) => item.id === note.id);
      setLastDeletedNote(trashed);
      if (trashed) {
        setDeletedNotes((items) => [
          trashed,
          ...items.filter((item) => item.id !== trashed.id)
        ]);
      }
      setNotice('页内笔记已移入回收站。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '页内笔记删除失败');
    }
  }

  async function updatePageNote(note: BookPageNote, content: string) {
    if (!content.trim()) return;
    try {
      const updated = await api.updateBookPageNote(note.id, content.trim(), note.revision);
      setPageNotes((items) => items.map((item) => item.id === note.id ? updated : item));
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '页内笔记更新失败');
    }
  }

  async function restoreLastPageNote() {
    if (!lastDeletedNote) return;
    await restorePageNote(lastDeletedNote);
    setLastDeletedNote(undefined);
  }

  async function restorePageNote(note: BookPageNote) {
    try {
      const restored = await api.restoreBookPageNote(note.id, note.revision);
      setPageNotes((items) => [restored, ...items]);
      setDeletedNotes((items) => items.filter((item) => item.id !== note.id));
      if (lastDeletedNote?.id === note.id) setLastDeletedNote(undefined);
      setNotice('页内笔记已恢复。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : '页内笔记恢复失败');
    }
  }

  async function toggleNoteTrash() {
    if (!book || !page) return;
    if (!showNoteTrash) {
      const allNotes = await api.listBookPageNotes(book.id, page.id, true);
      setDeletedNotes(allNotes.filter((item) => item.deletedAt));
    }
    setShowNoteTrash((value) => !value);
  }

  async function sendChat() {
    if (!book || !page || !chatInput.trim()) return;
    const message = chatInput.trim();
    const now = new Date().toISOString();
    const userMessage: PageChatMessage = { id: `local-${Date.now()}`, role: 'user', content: message, citations: [], contentHash: '', revision: 1, createdAt: now, updatedAt: now };
    setChat((items) => [...items, userMessage]);
    setChatInput('');
    setBusy('chat');
    try {
      const selected = new Set(chatSourceKeys);
      const sourceRefs = book.sourceRefs.filter((source) => selected.has(assetKey(source)));
      await api.chatWithBookPage(book.id, page.id, message, sourceRefs);
      setChat(await api.listBookPageChat(book.id, page.id));
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Page Chat 请求失败');
    } finally {
      setBusy('');
    }
  }

  async function moveChatMessageToTrash(message: PageChatMessage) {
    if (!book || !page || message.id.startsWith('local-')) return;
    setBusy(`delete-chat:${message.id}`);
    try {
      await api.deletePageChatMessage(message.id, message.revision);
      setChat((items) => items.filter((item) => item.id !== message.id));
      const allMessages = await api.listBookPageChat(book.id, page.id, true);
      setDeletedChat(allMessages.filter((item) => item.deletedAt));
      setShowChatTrash(true);
      setNotice('Page Chat 消息已移入回收站。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Page Chat 消息删除失败');
    } finally {
      setBusy('');
    }
  }

  async function restoreChatMessage(message: PageChatMessage) {
    if (!book || !page) return;
    setBusy(`restore-chat:${message.id}`);
    try {
      const restored = await api.restorePageChatMessage(message.id, message.revision);
      setDeletedChat((items) => items.filter((item) => item.id !== message.id));
      setChat((items) => [...items, restored].sort(
        (left, right) => left.createdAt.localeCompare(right.createdAt)
      ));
      setNotice('Page Chat 消息已恢复。');
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'Page Chat 消息恢复失败');
    } finally {
      setBusy('');
    }
  }

  async function toggleChatTrash() {
    if (!book || !page) return;
    if (!showChatTrash) {
      const allMessages = await api.listBookPageChat(book.id, page.id, true);
      setDeletedChat(allMessages.filter((item) => item.deletedAt));
    }
    setShowChatTrash((value) => !value);
  }

  const bookmarked = !!(page && progress?.bookmarkedPageIds.includes(page.id));
  const currentChapter = page && book?.chapters.find((chapter) => chapter.id === page.chapterId);
  const currentChapterIsWeak = !!(currentChapter && progress?.weakChapterIds.includes(currentChapter.id));

  if (!selectedBookId || showCreate) {
    return (
      <section className="v2-surface v2-books" aria-label="交互式书本">
        <header className="v2-page-header"><div><span className="v2-eyebrow">Living Research Books</span><h1>交互式书本</h1><p>先确认范围和目录，再按页编译可维护的类型化内容。</p></div>{selectedBookId && <button className="v2-button" onClick={() => setShowCreate(false)}><ArrowLeft />返回书本</button>}</header>
        {notice && <div className="v2-banner">{notice}</div>}
        {!showCreate ? (
          <>
            <div className="v2-book-library-heading"><h2>我的书本</h2><div className="v2-toolbar__actions"><button className="v2-button" onClick={() => void toggleBookTrash()} aria-pressed={showBookTrash}><Trash2 />{showBookTrash ? '关闭书本回收站' : '书本回收站'}</button><button className="v2-button v2-button--primary" onClick={() => setShowCreate(true)}><FilePlus2 />创建交互式书本</button></div></div>
            {books.error && <button className="v2-error" onClick={() => void books.reload()}>{books.error}（重试）</button>}
            {showBookTrash && <section className="v2-book-trash" aria-label="书本回收站"><div className="v2-panel__heading"><div><strong>书本回收站</strong><span>{deletedBooks.length} 本可恢复书本</span></div></div>{deletedBooks.map((item) => <div key={item.id}><span><strong>{item.title}</strong> · {formatTime(item.updatedAt)}</span><button className="v2-button" disabled={!!busy} onClick={() => void restoreDeletedBook(item)}><Undo2 />恢复书本</button></div>)}{!deletedBooks.length && <div className="v2-empty"><Trash2 /><span>回收站为空</span></div>}</section>}
            {pendingBookDelete && <div className="v2-inline-confirm" role="alert"><span>将这本书移入回收站？书页、进度和来源关系会一并保留。</span><button className="v2-button v2-button--danger" onClick={() => { const target = (books.data ?? []).find((item) => item.id === pendingBookDelete); if (target) void moveBookToTrash(target); }}>移入书本回收站</button><button className="v2-button v2-button--quiet" onClick={() => setPendingBookDelete('')}>取消</button></div>}
            <div className="v2-book-grid">{(books.data ?? []).map((item) => <article key={item.id} className="v2-book-card-shell"><button className="v2-book-card" onClick={() => setSelectedBookId(item.id)}><BookMarked /><span className={`v2-status is-${item.status}`}>{item.status}</span><strong>{item.title}</strong><span>{item.pageCount} 页 · 阅读 {Math.round(item.progress * 100)}%</span><progress max={1} value={item.progress} /><small>{formatTime(item.updatedAt)}</small></button><button type="button" className="v2-icon-button" onClick={() => setPendingBookDelete(item.id)} aria-label={`将书本 ${item.title} 移入回收站`}><Trash2 /></button></article>)}{!books.loading && !books.data?.length && <button className="v2-empty v2-empty--button" onClick={() => setShowCreate(true)}><BookOpen /><strong>创建第一本研究读本</strong></button>}</div>
          </>
        ) : (
          <div className="v2-book-create">
            <CreationFlow />
            <div className="v2-book-create__form"><div><h2>选择来源并定义意图</h2><p>后端只会基于明确选择的版本化来源生成 Proposal。</p></div><label className="v2-field"><span>书名</span><input value={title} onChange={(event) => setTitle(event.target.value)} /></label><label className="v2-field"><span>读者</span><input value={audience} onChange={(event) => setAudience(event.target.value)} /></label><label className="v2-field"><span>目标</span><textarea rows={3} value={goal} onChange={(event) => setGoal(event.target.value)} /></label><fieldset className="v2-source-picker"><legend>来源（至少一项）</legend>{availableAssets.map((asset) => { const key = assetKey(asset); return <label key={key}><input type="checkbox" checked={sourceKeys.includes(key)} onChange={(event) => setSourceKeys((keys) => event.target.checked ? Array.from(new Set([...keys, key])) : keys.filter((item) => item !== key))} /><span><strong>{asset.title}</strong><small>{asset.kind} · v{asset.version} · {asset.fingerprint.slice(0, 8)}</small></span></label>; })}{!availableAssets.length && <div className="v2-banner v2-banner--warning"><AlertTriangle />没有可选来源。集成时请从知识库、Notebook、问题库、写作和研究记录传入 AssetRef。</div>}</fieldset><p className="v2-source-summary" role="status">已选择 {selectedAssets.length} 个版本化来源</p><button className="v2-button v2-button--primary" disabled={busy === 'create' || !title.trim() || !audience.trim() || !goal.trim() || !selectedAssets.length} onClick={() => void createBook()}><ChevronRight />生成 Proposal</button></div>
          </div>
        )}
      </section>
    );
  }

  return (
    <section className="v2-surface v2-books v2-book-reader" aria-label="交互式书本阅读器">
      <header className="v2-toolbar"><div className="v2-toolbar__title"><button className="v2-icon-button" onClick={() => setSelectedBookId('')} aria-label="返回书本库"><ArrowLeft /></button><div><strong>{book?.title ?? '加载书本…'}</strong><span>{book?.status ?? 'loading'}{page ? ` · ${page.title}` : ''}</span></div></div><div className="v2-toolbar__actions"><button className="v2-button v2-button--quiet" onClick={() => setShowCreate(true)}><Plus />新建书本</button>{book && <button className="v2-icon-button" onClick={() => setPendingBookDelete(book.id)} aria-label="将当前书本移入回收站"><Trash2 /></button>}{page && <button className="v2-icon-button" onClick={() => void toggleWeakChapter()} aria-label={currentChapterIsWeak ? '取消本章弱项' : '标记本章为弱项'} aria-pressed={currentChapterIsWeak}><AlertTriangle /></button>}{page && <button className="v2-icon-button" onClick={() => void toggleBookmark()} aria-label={bookmarked ? '取消书签' : '添加书签'}>{bookmarked ? <BookmarkCheck /> : <Bookmark />}</button>}<button className="v2-icon-button" onClick={() => setChatOpen((open) => !open)} aria-label={chatOpen ? '关闭 Page Chat' : '打开 Page Chat'}><MessageCircle /></button></div></header>
      {book && <WorkspaceBindingSelect
        api={api}
        assetKind="book"
        assetId={book.id}
        initialWorkspaceIds={book.workspaceIds}
      />}
      {notice && <div className="v2-banner" role="status">{notice}</div>}
      {book && pendingBookDelete === book.id && <div className="v2-inline-confirm" role="alert"><span>将当前书本移入回收站？书页、进度和来源关系会一并保留。</span><button className="v2-button v2-button--danger" onClick={() => void moveBookToTrash(book)}>移入书本回收站</button><button className="v2-button v2-button--quiet" onClick={() => setPendingBookDelete('')}>取消</button></div>}
      {book && (job || ['proposal_ready', 'spine_ready', 'compiling', 'draft'].includes(book.status)) && (
        <section className="v2-book-approval">
          <CreationFlow proposal={book.proposal} spine={book.spine} job={job} />
          {book.proposal && !book.proposal.confirmedAt && !book.spine && <div className="v2-approval-card"><div><span className="v2-eyebrow">Proposal</span><h2>{book.proposal.title}</h2><p><strong>读者：</strong>{book.proposal.audience}</p><p><strong>目标：</strong>{book.proposal.goal}</p><ul>{book.proposal.scope.map((item) => <li key={item}>{item}</li>)}</ul><div className="v2-approved-sources"><strong>确认使用以下版本化来源</strong>{book.proposal.sourceRefs.map((source) => <span key={assetKey(source)}>{source.title} · {source.kind} · v{source.version}</span>)}</div></div><button className="v2-button v2-button--primary" disabled={busy === 'proposal'} onClick={() => void confirmProposal()}><Check />确认范围并生成目录</button></div>}
          {book.spine && !book.spine.confirmedAt && <div className="v2-approval-card"><div><span className="v2-eyebrow">Spine</span><h2>确认目录</h2>{book.spine.chapters.map((chapter, index) => <div className="v2-spine-chapter" key={chapter.id}><strong>{index + 1}. {chapter.title}</strong><span>{chapter.pageTitles.join(' · ')}</span></div>)}</div><button className="v2-button v2-button--primary" disabled={busy === 'spine'} onClick={() => void confirmSpine()}><Check />确认目录并开始编译</button></div>}
          {job && <div className={`v2-job is-${job.status}`}>{job.status === 'failed' ? <AlertTriangle /> : job.status === 'completed' ? <Check /> : <LoaderCircle />}<div><strong>{job.stage || '逐页编译'}</strong><span>{job.error || job.message || job.status}</span><progress value={job.progress} max={1} aria-label="书本编译进度" /></div><strong>{Math.round(job.progress * 100)}%</strong>{['queued', 'running'].includes(job.status) && <button type="button" className="v2-button v2-button--quiet" disabled={busy === 'cancel-job'} onClick={() => void cancelBookJob()}><X />取消任务</button>}</div>}
        </section>
      )}

      <div className={`v2-book-reader__grid ${chatOpen ? '' : 'is-chat-closed'}`}>
        <aside className="v2-panel v2-book-toc"><div className="v2-panel__heading"><strong>目录</strong><span>{book?.pageCount ?? 0} 页 · 弱项 {progress?.weakChapterIds.length ?? 0}</span></div>{book?.chapters.map((chapter, index) => { const weak = progress?.weakChapterIds.includes(chapter.id); return <section key={chapter.id}><h3>{index + 1}. {chapter.title}{weak ? <span className="v2-weak-badge">弱项</span> : null}</h3>{chapter.pages.map((item) => <button key={item.id} className={page?.id === item.id ? 'is-active' : ''} onClick={() => void openPage(item.id)} disabled={busy === `page:${item.id}`}><span>{item.title}</span><span className={`v2-dot is-${item.status}`} /></button>)}</section>; })}</aside>
        <main className="v2-book-page">
          {!page ? (
            <div className="v2-empty"><LoaderCircle /><strong>选择或等待书页生成</strong></div>
          ) : (
            <>
              <header>
                <span className="v2-eyebrow">Chapter Page</span>
                <h1>{page.title}</h1>
                <button className="v2-button v2-button--quiet" type="button" onClick={() => void toggleBlockTrash()}>
                  <Trash2 />区块回收站{deletedBlocks.length ? `（${deletedBlocks.length}）` : ''}
                </button>
                {page.sourceDriftCount > 0 && <div className="v2-banner v2-banner--warning"><AlertTriangle />{page.sourceDriftCount} 个来源已发生版本漂移，请核对后再引用。</div>}
              </header>
              {showBlockTrash && <section className="v2-book-trash" aria-label="区块回收站">
                <strong>可恢复区块</strong>
                {!deletedBlocks.length && <span>回收站为空</span>}
                {deletedBlocks.map((block) => <div key={block.id}><span>{blockTypes.find((item) => item.value === block.type)?.label ?? block.type} · {block.content.slice(0, 48) || '空区块'}</span><button className="v2-button" type="button" onClick={() => void restoreBlock(block)}><Undo2 />恢复</button></div>)}
              </section>}
              <div className="v2-book-blocks">
                {page.blocks.map((block, index) => <article className={`v2-book-block is-${block.type}`} key={block.id}>
                  <div className="v2-book-block__tools">
                    <GripVertical aria-hidden="true" />
                    <select value={block.type} aria-label={`“${page.title}”区块类型`} disabled={!!busy} onChange={(event) => {
                      if (!book) return;
                      const payload = newBlockPayload(event.target.value as BookBlockType);
                      void refreshPage(() => api.updateBookBlock(book.id, page.id, block.id, payload, block.revision), `type:${block.id}`);
                    }}>{blockTypes.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}</select>
                    <button type="button" onClick={() => { if (book) void refreshPage(() => api.moveBookBlock(book.id, page.id, block.id, 'up', block.revision), `up:${block.id}`); }} disabled={!!busy || index === 0} aria-label="上移区块"><ArrowUp /></button>
                    <button type="button" onClick={() => { if (book) void refreshPage(() => api.moveBookBlock(book.id, page.id, block.id, 'down', block.revision), `down:${block.id}`); }} disabled={!!busy || index === page.blocks.length - 1} aria-label="下移区块"><ArrowDown /></button>
                    <button type="button" onClick={() => void regenerateBlock(block)} disabled={!!busy} aria-label={block.status === 'error' ? '本地重试失败区块' : '本地重新生成区块'}><RotateCcw /></button>
                    <button type="button" onClick={() => void regenerateBlock(block, true)} disabled={!!busy} aria-label="使用已配置模型 AI 增强区块"><Bot /></button>
                    <button type="button" onClick={() => setPendingBlockDelete(block.id)} disabled={!!busy} aria-label="移入区块回收站"><Trash2 /></button>
                  </div>
                  {pendingBlockDelete === block.id && <div className="v2-inline-confirm" role="alert"><span>将这个区块移入回收站？之后可以恢复。</span><button className="v2-button v2-button--danger" onClick={() => { setPendingBlockDelete(''); void moveBlockToTrash(block); }}>移入回收站</button><button className="v2-button v2-button--quiet" onClick={() => setPendingBlockDelete('')}>取消</button></div>}
                  <BookBlockView
                    block={block}
                    quizAttempt={quizAttempts[block.id]}
                    flashcardProgress={flashcardProgress[block.id] ?? {}}
                    onAnswerQuiz={(answerIndex) => void answerQuiz(block, answerIndex)}
                    onReviewFlashcard={(cardId, familiarity) => void reviewFlashcard(block, cardId, familiarity)}
                  />
                  {block.status === 'error' && <button className="v2-button" disabled={!!busy} onClick={() => void regenerateBlock(block)}><RotateCcw />本地重试此区块</button>}
                  {block.sourceAnchors.length > 0 && <footer aria-label="来源锚点">{block.sourceAnchors.map((anchor) => {
                    const label = anchor.page ? `p.${anchor.page}` : anchor.chunkId || anchor.sourceVersionId;
                    const sourceAsset = book?.sourceRefs.find((source) => source.id === anchor.sourceId);
                    const sourceKind = sourceAsset?.kind;
                    return onOpenSourceAnchor
                      ? <button type="button" key={`${anchor.sourceVersionId}:${anchor.chunkId ?? anchor.page}`} onClick={() => onOpenSourceAnchor(anchor, '区块来源', sourceKind, sourceAsset)}>{label}</button>
                      : <span key={`${anchor.sourceVersionId}:${anchor.chunkId ?? anchor.page}`}>{label}</span>;
                  })}</footer>}
                </article>)}
              </div>
              <div className="v2-insert-block">
                <select aria-label="新建区块类型" value={insertType} onChange={(event) => setInsertType(event.target.value as BookBlockType)}>{blockTypes.map((type) => <option key={type.value} value={type.value}>{type.label}</option>)}</select>
                <button className="v2-button" disabled={!!busy} onClick={() => {
                  if (!book) return;
                  void refreshPage(() => api.insertBookBlock(book.id, page.id, { ...newBlockPayload(insertType), afterId: page.blocks.at(-1)?.id }, page.revision), 'insert');
                }}><Plus />插入区块</button>
              </div>
              <section className="v2-page-notes" aria-label="页内笔记">
                <div className="v2-panel__heading"><div><strong>我的页内笔记</strong><span>独立保存，刷新后仍在</span></div><button type="button" className="v2-button" onClick={() => void toggleNoteTrash()} aria-pressed={showNoteTrash}><Trash2 />{showNoteTrash ? '关闭笔记回收站' : '笔记回收站'}</button></div>
                {showNoteTrash && <section className="v2-book-trash" aria-label="页内笔记回收站">{deletedNotes.map((note) => <div key={note.id}><span>{note.content}</span><button type="button" className="v2-button" disabled={!!busy} onClick={() => void restorePageNote(note)}><Undo2 />恢复笔记</button></div>)}{!deletedNotes.length && <div className="v2-empty"><Trash2 /><span>回收站为空</span></div>}</section>}
                <div className="v2-page-note-compose"><textarea rows={3} value={noteDraft} onChange={(event) => setNoteDraft(event.target.value)} placeholder="记录当前页的理解…" aria-label="新页内笔记" /><button className="v2-button v2-button--primary" disabled={!noteDraft.trim() || busy === 'page-note'} onClick={() => void createPageNote()}><Plus />保存笔记</button></div>
                {lastDeletedNote && <div className="v2-banner"><span>上一条笔记已移入回收站。</span><button type="button" className="v2-button" onClick={() => void restoreLastPageNote()}><Undo2 />撤销删除</button></div>}
                {pageNotes.map((note) => <form key={note.id} className="v2-page-note" onSubmit={(event) => { event.preventDefault(); const form = new FormData(event.currentTarget); void updatePageNote(note, String(form.get('content') ?? '')); }}><textarea name="content" aria-label="页内笔记内容" defaultValue={note.content} rows={3} /><div><small>{formatTime(note.updatedAt)} · r{note.revision}</small><button type="submit" className="v2-button">保存修改</button><button type="button" className="v2-button v2-button--danger" onClick={() => void deletePageNote(note)}>移入回收站</button></div></form>)}
              </section>
            </>
          )}
        </main>
        {chatOpen && <aside className="v2-panel v2-page-chat"><div className="v2-panel__heading"><div><strong>Page Chat</strong><span>仅当前页与勾选的书本来源</span></div><div className="v2-toolbar__actions"><button className="v2-icon-button" onClick={() => void toggleChatTrash()} aria-label={showChatTrash ? '关闭 Page Chat 回收站' : '打开 Page Chat 回收站'} aria-pressed={showChatTrash}><Trash2 /></button><button className="v2-icon-button" onClick={() => setChatOpen(false)} aria-label="关闭 Page Chat"><X /></button></div></div>{showChatTrash && <section className="v2-trash-panel" aria-label="Page Chat 回收站"><div className="v2-panel__heading"><div><strong>消息回收站</strong><span>{deletedChat.length} 条可恢复消息</span></div></div>{deletedChat.map((message) => <article key={message.id}><div><strong>{message.role === 'user' ? '你' : '研究助手'}</strong><p>{message.content}</p></div><button type="button" className="v2-button" disabled={!!busy} onClick={() => void restoreChatMessage(message)}><Undo2 />恢复消息</button></article>)}{!deletedChat.length && <div className="v2-empty"><Trash2 /><span>回收站为空</span></div>}</section>}{book?.sourceRefs.length ? <fieldset className="v2-page-chat-sources"><legend>额外来源（可选）</legend>{book.sourceRefs.map((source) => { const key = assetKey(source); return <label key={key}><input type="checkbox" checked={chatSourceKeys.includes(key)} onChange={(event) => setChatSourceKeys((keys) => event.target.checked ? Array.from(new Set([...keys, key])) : keys.filter((item) => item !== key))} /><span>{source.title}</span><small>v{source.version}</small></label>; })}</fieldset> : null}<div className="v2-chat-log" aria-live="polite">{chat.map((message) => <article key={message.id} className={`is-${message.role}`}><div className="v2-chat-message-heading"><strong>{message.role === 'user' ? '你' : '研究助手'}</strong>{!message.id.startsWith('local-') && <button type="button" className="v2-icon-button" disabled={!!busy} onClick={() => void moveChatMessageToTrash(message)} aria-label="将此 Page Chat 消息移入回收站"><Trash2 /></button>}</div><p>{message.content}</p>{message.citations.map((citation) => onOpenCitation
          ? <button type="button" key={citation.id} title={citation.excerpt} onClick={() => {
            const sourceAsset = book?.sourceRefs.find(
              (source) => source.id === citation.anchor.sourceId
            );
            const sourceKind = citation.sourceKind ?? sourceAsset?.kind;
            onOpenCitation(sourceKind ? { ...citation, sourceKind } : citation, sourceAsset);
          }}>{citation.label}</button>
          : <span className="v2-citation-label" key={citation.id} title={citation.excerpt}>{citation.label}</span>)}</article>)}{!chat.length && <div className="v2-empty"><Bot /><span>围绕当前页提问；回答会保留来源锚点。</span></div>}</div><div className="v2-chat-input"><textarea aria-label="Page Chat 问题" rows={3} value={chatInput} onChange={(event) => setChatInput(event.target.value)} placeholder="询问当前页…" onKeyDown={(event) => { if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) void sendChat(); }} /><button className="v2-icon-button" disabled={busy === 'chat' || !chatInput.trim() || !page} onClick={() => void sendChat()} aria-label="发送"><Send /></button></div></aside>}
      </div>
    </section>
  );
}
