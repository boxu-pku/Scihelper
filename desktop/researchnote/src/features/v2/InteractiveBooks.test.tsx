import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type {
  Book,
  BookFlashcardProgress,
  BookPage,
  BookPageNote,
  BookQuizAttempt,
  Job,
  PageChatMessage,
  ReadingProgress
} from '../../lib/v2';
import { createMockV2Api } from './__tests__/mockV2Api';
import { InteractiveBooks, safeBookImageSource } from './InteractiveBooks';

const now = '2026-07-22T00:00:00.000Z';

function makePage(overrides: Partial<BookPage> = {}): BookPage {
  return {
    id: 'page-1',
    bookId: 'book-1',
    chapterId: 'chapter-1',
    title: '局部失败页',
    position: 0,
    status: 'error',
    sourceDriftCount: 0,
    contentHash: 'page-hash',
    revision: 4,
    notes: [],
    blocks: [{
      id: 'block-1',
      type: 'text',
      content: '',
      metadata: {},
      sourceAnchors: [],
      contentHash: 'block-hash',
      revision: 7,
      status: 'error',
      error: '模型暂时不可用'
    }],
    ...overrides
  };
}

const book: Book = {
  id: 'book-1',
  title: '局部恢复读本',
  audience: '科研学习者',
  goal: '验证交互式读本',
  status: 'partial',
  pageCount: 1,
  progress: 0,
  contentHash: 'book-hash',
  revision: 3,
  sourceRefs: [],
  updatedAt: now,
  chapters: [{
    id: 'chapter-1',
    title: '第一章',
    position: 0,
    contentHash: 'chapter-hash',
    revision: 1,
    pages: [{ id: 'page-1', title: '局部失败页', position: 0, status: 'error' }]
  }]
};

const progress: ReadingProgress = {
  bookId: 'book-1',
  currentPageId: 'page-1',
  visitedPageIds: [],
  bookmarkedPageIds: [],
  weakChapterIds: [],
  contentHash: 'progress-hash',
  revision: 1,
  updatedAt: now
};

const queuedJob: Job = {
  id: 'retry-job-1',
  kind: 'book_block_regenerate',
  status: 'completed',
  progress: 1,
  etag: '"job-v1"',
  createdAt: now,
  updatedAt: '2026-07-22T00:00:01.000Z'
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('InteractiveBooks block recovery', () => {
  it('prefers an explicitly deep-linked page over saved reading progress', async () => {
    const secondPage = makePage({
      id: 'page-2', title: '深链接书页', chapterId: 'chapter-1', status: 'ready', blocks: []
    });
    const twoPageBook: Book = {
      ...book,
      pageCount: 2,
      chapters: [{
        ...book.chapters[0],
        pages: [
          ...book.chapters[0].pages,
          { id: 'page-2', title: '深链接书页', position: 1, status: 'ready' }
        ]
      }]
    };
    const getBookPage = vi.fn(async (_bookId: string, pageId: string) => (
      pageId === 'page-2' ? secondPage : makePage()
    ));
    const api = createMockV2Api({
      listBooks: async () => [twoPageBook], getBook: async () => twoPageBook,
      getBookPage, getReadingProgress: async () => progress
    });

    render(<InteractiveBooks api={api} initialBookId="book-1" initialPageId="page-2" />);

    expect(await screen.findByRole('region', { name: '研究方向绑定' })).toBeTruthy();
    expect(await screen.findByRole('heading', { name: '深链接书页' })).toBeTruthy();
    expect(getBookPage).toHaveBeenCalledWith('book-1', 'page-2');
  });

  it('makes horizontally scrollable code blocks keyboard reachable and named', async () => {
    const codePage = makePage({
      status: 'ready',
      blocks: [{
        id: 'code-1', type: 'code', content: 'const result = veryLongResearchExpression();',
        metadata: {}, sourceAnchors: [], contentHash: 'code-hash', revision: 1, status: 'ready'
      }]
    });
    const api = createMockV2Api({
      listBooks: async () => [book],
      getBook: async () => book,
      getBookPage: async () => codePage,
      getReadingProgress: async () => progress
    });

    render(<InteractiveBooks api={api} initialBookId="book-1" />);

    const codeRegion = await screen.findByRole('region', { name: '代码区块，可横向滚动' });
    expect(codeRegion.getAttribute('tabindex')).toBe('0');
    expect(codeRegion.textContent).toContain('veryLongResearchExpression');
  });

  it('shows a persisted block error and retries locally with the block revision', async () => {
    const failedPage = makePage();
    const regenerateBookBlock = vi.fn(async () => queuedJob);
    const getBookPage = vi.fn(async () => failedPage);
    const api = createMockV2Api({
      listBooks: async () => [book],
      getBook: async () => book,
      getBookPage,
      getReadingProgress: async () => progress,
      regenerateBookBlock
    });

    render(<InteractiveBooks api={api} initialBookId="book-1" />);

    expect(await screen.findByText('模型暂时不可用')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '本地重试此区块' }));

    await waitFor(() => expect(regenerateBookBlock).toHaveBeenCalledWith(
      'book-1', 'page-1', 'block-1', 7, false
    ));
    expect(await screen.findByText(/本地确定性任务已提交：retry-job-1/)).toBeTruthy();
    expect(getBookPage).toHaveBeenCalledTimes(2);
  });

  it('uses the unified job subscription for live block regeneration progress', async () => {
    const queued = { ...queuedJob, status: 'queued' as const, progress: 0, stage: 'queued' };
    const running = { ...queued, status: 'running' as const, progress: 0.45, stage: 'local_fallback' };
    let publish: ((job: Job) => void) | undefined;
    const waitForJob = vi.fn((_id: string, onUpdate?: (job: Job) => void) => {
      publish = onUpdate;
      return new Promise<Job>(() => {});
    });
    const api = createMockV2Api({
      listBooks: async () => [book], getBook: async () => book,
      getBookPage: async () => makePage(), getReadingProgress: async () => progress,
      regenerateBookBlock: async () => queued, waitForJob
    });

    render(<InteractiveBooks api={api} initialBookId="book-1" />);
    fireEvent.click(await screen.findByRole('button', { name: '本地重试此区块' }));
    await waitFor(() => expect(waitForJob).toHaveBeenCalledWith('retry-job-1', expect.any(Function)));
    act(() => publish?.(running));

    expect(await screen.findByText('local_fallback')).toBeTruthy();
    expect(screen.getByRole('progressbar', { name: '书本编译进度' }).getAttribute('value')).toBe('0.45');
  });

  it('only permits local or raster data images in compiled books', () => {
    expect(safeBookImageSource('/api/v1/files/content/figure.png')).toBe('/api/v1/files/content/figure.png');
    expect(safeBookImageSource('/brand/researchapp-mark.svg')).toBe('/brand/researchapp-mark.svg');
    expect(safeBookImageSource('data:image/png;base64,AAAA')).toBe('data:image/png;base64,AAAA');
    expect(safeBookImageSource('https://example.com/tracker.png')).toBeUndefined();
    expect(safeBookImageSource('data:image/svg+xml;base64,PHN2Zz4=')).toBeUndefined();
  });
});

describe('InteractiveBooks persisted interactions', () => {
  it('moves complete books to a browsable trash and restores them', async () => {
    const deletedBook: Book = {
      ...book,
      revision: 4,
      deletedAt: '2026-07-22T01:00:00.000Z',
      updatedAt: '2026-07-22T01:00:00.000Z'
    };
    let deleted = false;
    const listBooks = vi.fn(async (includeDeleted = false) => (
      deleted ? (includeDeleted ? [deletedBook] : []) : [book]
    ));
    const deleteBook = vi.fn(async () => { deleted = true; });
    const restoreBook = vi.fn(async () => {
      deleted = false;
      return { ...book, revision: 5 };
    });
    const api = createMockV2Api({ listBooks, deleteBook, restoreBook });

    render(<InteractiveBooks api={api} />);

    fireEvent.click(await screen.findByRole('button', {
      name: `将书本 ${book.title} 移入回收站`
    }));
    fireEvent.click(screen.getByRole('button', { name: '移入书本回收站' }));
    await waitFor(() => expect(deleteBook).toHaveBeenCalledWith(book.id, book.revision));
    expect(await screen.findByRole('region', { name: '书本回收站' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '恢复书本' }));
    await waitFor(() => expect(restoreBook).toHaveBeenCalledWith(book.id, 4));
    expect(await screen.findByText(book.title)).toBeTruthy();
  });

  it('persists a weak chapter and sends only the explicitly selected book source to Page Chat', async () => {
    const source = {
      kind: 'knowledge_source' as const, id: 'source-1', title: '固定知识来源',
      version: 'version-1', fingerprint: 'source-fingerprint'
    };
    const sourcedBook: Book = { ...book, sourceRefs: [source] };
    const readyPage = makePage({ title: '交互页', status: 'ready', blocks: [] });
    const weakProgress = { ...progress, weakChapterIds: ['chapter-1'], revision: 2 };
    const updateReadingProgress = vi.fn(async () => weakProgress);
    const chatWithBookPage = vi.fn(async (): Promise<PageChatMessage> => ({
      id: 'answer-1', role: 'assistant', content: '回答', citations: [],
      contentHash: 'answer-hash', revision: 1, createdAt: now, updatedAt: now
    }));
    const api = createMockV2Api({
      listBooks: async () => [sourcedBook], getBook: async () => sourcedBook,
      getBookPage: async () => readyPage, getReadingProgress: async () => progress,
      updateReadingProgress, chatWithBookPage, listBookPageChat: async () => []
    });

    render(<InteractiveBooks api={api} initialBookId="book-1" />);

    fireEvent.click(await screen.findByRole('button', { name: '标记本章为弱项' }));
    await waitFor(() => expect(updateReadingProgress).toHaveBeenCalledWith(
      'book-1', { weakChapterIds: ['chapter-1'] }, 1
    ));
    expect(await screen.findByText('弱项')).toBeTruthy();

    fireEvent.click(screen.getByRole('checkbox', { name: /固定知识来源/ }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Page Chat 问题' }), {
      target: { value: '只核对选定来源' }
    });
    fireEvent.click(screen.getByRole('button', { name: '发送' }));
    await waitFor(() => expect(chatWithBookPage).toHaveBeenCalledWith(
      'book-1', 'page-1', '只核对选定来源', [source]
    ));
  });

  it('moves persisted Page Chat messages to trash and restores them', async () => {
    const active: PageChatMessage = {
      id: 'chat-active', role: 'assistant', content: '可恢复的回答', citations: [],
      contentHash: 'active-hash', revision: 1, createdAt: now, updatedAt: now
    };
    const deleted: PageChatMessage = {
      ...active, revision: 2, deletedAt: '2026-07-22T00:01:00.000Z',
      updatedAt: '2026-07-22T00:01:00.000Z'
    };
    let isDeleted = false;
    const listBookPageChat = vi.fn(async (
      _bookId: string, _pageId: string, includeDeleted = false
    ) => isDeleted && includeDeleted ? [deleted] : isDeleted ? [] : [active]);
    const deletePageChatMessage = vi.fn(async () => { isDeleted = true; });
    const restorePageChatMessage = vi.fn(async () => {
      isDeleted = false;
      return { ...active, revision: 3 };
    });
    const api = createMockV2Api({
      listBooks: async () => [book],
      getBook: async () => book,
      getBookPage: async () => makePage({ status: 'ready', blocks: [] }),
      getReadingProgress: async () => progress,
      listBookPageChat,
      deletePageChatMessage,
      restorePageChatMessage
    });

    render(<InteractiveBooks api={api} initialBookId="book-1" />);

    expect(await screen.findByText(active.content)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', {
      name: '将此 Page Chat 消息移入回收站'
    }));
    await waitFor(() => expect(deletePageChatMessage).toHaveBeenCalledWith(active.id, 1));
    expect(await screen.findByRole('region', { name: 'Page Chat 回收站' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '恢复消息' }));
    await waitFor(() => expect(restorePageChatMessage).toHaveBeenCalledWith(active.id, 2));
    expect(await screen.findByText(active.content)).toBeTruthy();
  });

  it('keeps a complete page-note trash instead of only the last undo item', async () => {
    const activeNote: BookPageNote = {
      id: 'note-active', bookId: 'book-1', pageId: 'page-1',
      content: '需要长期保留的页内笔记', contentHash: 'note-active-hash',
      revision: 1, createdAt: now, updatedAt: now
    };
    const deletedNote: BookPageNote = {
      ...activeNote,
      revision: 2,
      deletedAt: '2026-07-22T00:02:00.000Z',
      updatedAt: '2026-07-22T00:02:00.000Z'
    };
    const pageWithNote = makePage({
      status: 'ready', blocks: [], notes: [activeNote]
    });
    let deleted = false;
    const deleteBookPageNote = vi.fn(async () => { deleted = true; });
    const listBookPageNotes = vi.fn(async (
      _bookId: string, _pageId: string, includeDeleted = false
    ) => deleted && includeDeleted ? [deletedNote] : deleted ? [] : [activeNote]);
    const restoreBookPageNote = vi.fn(async () => {
      deleted = false;
      return { ...activeNote, revision: 3 };
    });
    const api = createMockV2Api({
      listBooks: async () => [book],
      getBook: async () => book,
      getBookPage: async () => pageWithNote,
      getReadingProgress: async () => progress,
      deleteBookPageNote,
      listBookPageNotes,
      restoreBookPageNote
    });

    render(<InteractiveBooks api={api} initialBookId="book-1" />);

    fireEvent.click(await screen.findByRole('button', { name: '移入回收站' }));
    await waitFor(() => expect(deleteBookPageNote).toHaveBeenCalledWith(activeNote.id, 1));
    fireEvent.click(screen.getByRole('button', { name: '笔记回收站' }));
    expect(await screen.findByRole('region', { name: '页内笔记回收站' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '恢复笔记' }));
    await waitFor(() => expect(restoreBookPageNote).toHaveBeenCalledWith(activeNote.id, 2));
    expect(await screen.findByDisplayValue(activeNote.content)).toBeTruthy();
  });

  it('persists quiz, flashcard and page-note state and opens real citations', async () => {
    const quizAttempt: BookQuizAttempt = {
      id: 'attempt-1', blockId: 'quiz-1', answerIndex: 1, answer: '选项 B',
      correct: true, score: 1, feedback: '来源支持该结论。', contentHash: 'attempt-hash',
      revision: 1, createdAt: now, updatedAt: now
    };
    const flashProgress: BookFlashcardProgress = {
      id: 'flash-progress-1', blockId: 'flash-1', cardId: 'card-1', familiarity: 5,
      intervalDays: 14, dueAt: '2026-08-05T00:00:00.000Z', lastReviewedAt: now,
      contentHash: 'flash-progress-hash', revision: 1, createdAt: now, updatedAt: now
    };
    const savedNote: BookPageNote = {
      id: 'note-1', bookId: 'book-1', pageId: 'page-1', content: '跨刷新保留的理解',
      contentHash: 'note-hash', revision: 1, createdAt: now, updatedAt: now
    };
    const citation: PageChatMessage = {
      id: 'chat-1', role: 'assistant', content: '结论来自当前页。',
      citations: [{
        id: 'citation-1', label: '来源 p.2', excerpt: '可验证摘录',
        anchor: {
          sourceId: 'source-1', sourceVersionId: 'source-version-1', page: 2,
          quoteHash: 'quote-hash'
        }
      }],
      contentHash: 'chat-hash', revision: 1, createdAt: now, updatedAt: now
    };
    let currentPage = makePage({
      title: '交互页',
      status: 'ready',
      blocks: [{
        id: 'quiz-1', type: 'quiz', content: '请选择正确答案',
        metadata: { options: ['选项 A', '选项 B'], correctIndex: 1 }, sourceAnchors: [],
        contentHash: 'quiz-hash', revision: 2, status: 'ready'
      }, {
        id: 'flash-1', type: 'flashcard', content: '复习卡',
        metadata: { cards: [{ id: 'card-1', front: '什么是可追溯引用？', back: '绑定版本和锚点。' }] },
        sourceAnchors: [], contentHash: 'flash-hash', revision: 3, status: 'ready'
      }]
    });
    const answerBookQuiz = vi.fn(async () => quizAttempt);
    const reviewBookFlashcard = vi.fn(async () => flashProgress);
    const createBookPageNote = vi.fn(async () => {
      currentPage = { ...currentPage, revision: 5, notes: [savedNote] };
      return savedNote;
    });
    const getBookPage = vi.fn(async () => currentPage);
    const onOpenCitation = vi.fn();
    const sourcedBook: Book = {
      ...book,
      sourceRefs: [{
        kind: 'knowledge_source', id: 'source-1', title: '固定知识来源', version: '1',
        fingerprint: 'source-fingerprint'
      }]
    };
    const api = createMockV2Api({
      listBooks: async () => [sourcedBook],
      getBook: async () => sourcedBook,
      getBookPage,
      getReadingProgress: async () => progress,
      listBookPageChat: async () => [citation],
      listBookQuizAttempts: async () => [],
      answerBookQuiz,
      listBookFlashcardProgress: async () => [],
      reviewBookFlashcard,
      createBookPageNote
    });

    const firstRender = render(
      <InteractiveBooks api={api} initialBookId="book-1" onOpenCitation={onOpenCitation} />
    );

    fireEvent.click(await screen.findByRole('button', { name: '选项 B' }));
    await waitFor(() => expect(answerBookQuiz).toHaveBeenCalledWith(
      'book-1', 'page-1', 'quiz-1', 1, 2
    ));
    expect(await screen.findByText(/回答正确/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '熟悉' }));
    await waitFor(() => expect(reviewBookFlashcard).toHaveBeenCalledWith(
      'book-1', 'page-1', 'flash-1', 'card-1', 5, 3
    ));
    expect(await screen.findByText(/熟悉度 5\/5/)).toBeTruthy();

    fireEvent.click(await screen.findByRole('button', { name: '来源 p.2' }));
    expect(onOpenCitation).toHaveBeenCalledWith(
      { ...citation.citations[0], sourceKind: 'knowledge_source' },
      sourcedBook.sourceRefs[0]
    );

    fireEvent.change(screen.getByRole('textbox', { name: '新页内笔记' }), {
      target: { value: savedNote.content }
    });
    fireEvent.click(screen.getByRole('button', { name: '保存笔记' }));
    await waitFor(() => expect(createBookPageNote).toHaveBeenCalledWith(
      'book-1', 'page-1', savedNote.content, 4
    ));
    expect(await screen.findByDisplayValue(savedNote.content)).toBeTruthy();

    firstRender.unmount();
    render(<InteractiveBooks api={api} initialBookId="book-1" />);
    expect(await screen.findByDisplayValue(savedNote.content)).toBeTruthy();
  });
});
