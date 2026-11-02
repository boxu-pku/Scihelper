import type {
  AIEditProposal,
  AIEditRequest,
  AssetRef,
  AssetVersionPreview,
  Book,
  BookBlock,
  BookBlockType,
  BookFlashcardProgress,
  BookPage,
  BookPageNote,
  BookProposal,
  BookQuizAttempt,
  BookSpine,
  BookSummary,
  Capability,
  CapabilityStatus,
  Citation,
  DocumentRevision,
  DocumentSummary,
  IndexVersion,
  Job,
  KnowledgeBase,
  KnowledgeSource,
  KnowledgeSourcePreview,
  MasteryPath,
  MasteryGoal,
  ModelProfile,
  ProviderConnectionStatus,
  ModelProfileInput,
  ModelProfileSecretStatus,
  ProviderProbeResult,
  Notebook,
  NotebookRecord,
  PageChatMessage,
  Persona,
  PersonaVersion,
  Question,
  QuestionAttempt,
  ReadingProgress,
  ResearchSkill,
  ResearchSkillVersion,
  ResearchQAMessage,
  ResearchQASession,
  SourceAnchor,
  WebSearchConfig,
  WorkspaceActivityItem,
  WorkspaceAssetBinding,
  WorkspaceAssetKind,
  WorkspaceSummary,
  WritingDocument
} from './types';
import { researchAppFetch } from '../researchAppFetch';
import { createResearchAppOpenApiClient } from '../openapi/client';

export class V2ApiError extends Error {
  readonly status: number;
  readonly code?: string;
  readonly detail?: unknown;

  constructor(message: string, status: number, code?: string, detail?: unknown) {
    super(message);
    this.name = 'V2ApiError';
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export function isStaleRevisionError(error: unknown): boolean {
  return error instanceof V2ApiError &&
    (error.code === 'stale_revision' || (error.status === 409 && error.code === undefined));
}

export interface SaveDocumentInput {
  title: string;
  content: string;
  assets?: AssetRef[];
  label?: string;
}

export interface CreateBookInput {
  title: string;
  audience: string;
  goal: string;
  sourceRefs: AssetRef[];
}

export interface V2ApiClient {
  listWorkspaces(includeDeleted?: boolean): Promise<WorkspaceSummary[]>;
  getWorkspaceAssetBinding(
    assetKind: WorkspaceAssetKind,
    assetId: string
  ): Promise<WorkspaceAssetBinding>;
  updateWorkspaceAssetBinding(
    assetKind: WorkspaceAssetKind,
    assetId: string,
    workspaceIds: string[],
    etag: string
  ): Promise<WorkspaceAssetBinding>;
  listWorkspaceActivity(
    workspaceId: string,
    limit?: number
  ): Promise<WorkspaceActivityItem[]>;
  previewAssetVersion(
    asset: AssetRef,
    options?: { offset?: number; limit?: number }
  ): Promise<AssetVersionPreview>;
  listDocuments(includeDeleted?: boolean): Promise<DocumentSummary[]>;
  getDocument(id: string): Promise<WritingDocument>;
  listDocumentRevisions(id: string): Promise<DocumentRevision[]>;
  restoreDocumentRevision(id: string, revisionId: string, currentRevisionId: string): Promise<WritingDocument>;
  createDocument(input: Pick<SaveDocumentInput, 'title' | 'content' | 'assets'>): Promise<WritingDocument>;
  saveDocument(id: string, input: SaveDocumentInput, revisionId: string): Promise<WritingDocument>;
  deleteDocument(id: string, revision: number): Promise<WritingDocument>;
  restoreDocument(id: string, revision: number): Promise<WritingDocument>;
  createAIEdit(input: AIEditRequest): Promise<AIEditProposal>;
  getAIEdit(proposalId: string): Promise<AIEditProposal>;
  acceptAIEdit(
    documentId: string,
    proposalId: string,
    revisionId: string,
    changeIds?: string[]
  ): Promise<WritingDocument>;
  undoAIEdit(documentId: string, proposalId: string, revisionId: string): Promise<WritingDocument>;
  rejectAIEdit(documentId: string, proposalId: string, etag: string): Promise<void>;
  listModelProfiles(): Promise<ModelProfile[]>;
  updateModelProfile(id: string, input: ModelProfileInput, etag: string): Promise<ModelProfile>;
  writeModelProfileSecret(id: string, secret: string, etag: string): Promise<ModelProfileSecretStatus>;
  deleteModelProfileSecret(id: string, etag: string): Promise<ModelProfileSecretStatus>;
  probeModelProfile(id: string, etag: string): Promise<ProviderProbeResult>;
  getWebSearchConfig(): Promise<WebSearchConfig>;
  updateWebSearchConfig(
    input: Pick<WebSearchConfig, 'provider' | 'baseUrl' | 'enabled'>,
    etag: string
  ): Promise<WebSearchConfig>;
  writeWebSearchSecret(secret: string, etag: string): Promise<WebSearchConfig>;
  deleteWebSearchSecret(etag: string): Promise<WebSearchConfig>;
  probeWebSearch(etag: string): Promise<WebSearchConfig>;

  getCapabilities(signal?: AbortSignal): Promise<Capability[]>;
  listKnowledgeBases(includeDeleted?: boolean): Promise<KnowledgeBase[]>;
  createKnowledgeBase(input: { name: string; description?: string }): Promise<KnowledgeBase>;
  updateKnowledgeBase(id: string, input: { name?: string; description?: string }, revision: number): Promise<KnowledgeBase>;
  deleteKnowledgeBase(id: string, revision: number): Promise<KnowledgeBase>;
  restoreKnowledgeBase(id: string, revision: number): Promise<KnowledgeBase>;
  listKnowledgeSources(knowledgeBaseId: string, includeDeleted?: boolean): Promise<KnowledgeSource[]>;
  previewKnowledgeSourceVersion(
    sourceId: string,
    sourceVersionId: string,
    options?: { page?: number; offset?: number; limit?: number }
  ): Promise<KnowledgeSourcePreview>;
  uploadKnowledgeSource(
    knowledgeBaseId: string,
    file: File,
    parentRevision: number,
    logicalFolder?: string
  ): Promise<KnowledgeSource>;
  replaceKnowledgeSource(
    knowledgeBaseId: string,
    sourceId: string,
    file: File,
    revision: number
  ): Promise<KnowledgeSource>;
  retryKnowledgeSource(knowledgeBaseId: string, sourceId: string, revision: number): Promise<KnowledgeSource>;
  deleteKnowledgeSource(knowledgeBaseId: string, sourceId: string, revision: number): Promise<KnowledgeSource>;
  restoreKnowledgeSource(knowledgeBaseId: string, sourceId: string, revision: number): Promise<KnowledgeSource>;
  listIndexVersions(knowledgeBaseId: string): Promise<IndexVersion[]>;
  buildKnowledgeIndex(knowledgeBaseId: string, engine: string, parentRevision: number): Promise<Job>;
  activateIndexVersion(knowledgeBaseId: string, versionId: string, parentRevision: number): Promise<IndexVersion>;

  listNotebooks(includeDeleted?: boolean): Promise<Notebook[]>;
  createNotebook(input: { title: string; description?: string }): Promise<Notebook>;
  updateNotebook(id: string, input: { title?: string; description?: string }, revision: number): Promise<Notebook>;
  deleteNotebook(id: string, revision: number): Promise<Notebook>;
  restoreNotebook(id: string, revision: number): Promise<Notebook>;
  listNotebookRecords(notebookId: string, includeDeleted?: boolean): Promise<NotebookRecord[]>;
  createNotebookRecord(
    notebookId: string,
    input: { title?: string; content: string; assets?: AssetRef[] },
    parentRevision: number
  ): Promise<NotebookRecord>;
  updateNotebookRecord(
    notebookId: string,
    recordId: string,
    input: { title?: string; content?: string; assets?: AssetRef[] },
    revision: number
  ): Promise<NotebookRecord>;
  deleteNotebookRecord(notebookId: string, recordId: string, revision: number): Promise<NotebookRecord>;
  restoreNotebookRecord(notebookId: string, recordId: string, revision: number): Promise<NotebookRecord>;
  listQuestions(includeDeleted?: boolean): Promise<Question[]>;
  createQuestion(input: {
    prompt: string;
    referenceAnswer?: string;
    explanation?: string;
    masteryPathId?: string;
    assets?: AssetRef[];
  }): Promise<Question>;
  updateQuestion(
    id: string,
    input: {
      answer?: string | null;
      referenceAnswer?: string | null;
      explanation?: string | null;
      favorite?: boolean;
      wrong?: boolean;
      reviewAt?: string | null;
      masteryPathId?: string | null;
    },
    revision: number
  ): Promise<Question>;
  listQuestionAttempts(id: string): Promise<QuestionAttempt[]>;
  submitQuestionAttempt(id: string, answer: string, revision: number): Promise<{
    question: Question;
    attempt: QuestionAttempt;
  }>;
  deleteQuestion(id: string, revision: number): Promise<void>;
  restoreQuestion(id: string, revision: number): Promise<Question>;
  listMasteryPaths(includeDeleted?: boolean): Promise<MasteryPath[]>;
  createMasteryPath(input: {
    title: string;
    step?: MasteryPath['step'];
    progress?: number;
  }): Promise<MasteryPath>;
  updateMasteryPath(
    id: string,
    input: Partial<Pick<MasteryPath, 'title' | 'step'>>,
    revision: number
  ): Promise<MasteryPath>;
  deleteMasteryPath(id: string, revision: number): Promise<void>;
  restoreMasteryPath(id: string, revision: number): Promise<MasteryPath>;
  listMasteryGoals(pathId: string, includeDeleted?: boolean): Promise<MasteryGoal[]>;
  createMasteryGoal(pathId: string, title: string, revision: number): Promise<MasteryGoal>;
  updateMasteryGoal(pathId: string, goalId: string, input: { title?: string; mastered?: boolean }, revision: number): Promise<MasteryGoal>;
  deleteMasteryGoal(pathId: string, goalId: string, revision: number): Promise<void>;
  restoreMasteryGoal(pathId: string, goalId: string, revision: number): Promise<MasteryGoal>;

  listResearchQASessions(includeDeleted?: boolean): Promise<ResearchQASession[]>;
  createResearchQASession(input: { title: string }): Promise<ResearchQASession>;
  updateResearchQASession(id: string, input: { title: string }, revision: number): Promise<ResearchQASession>;
  deleteResearchQASession(id: string, revision: number): Promise<void>;
  restoreResearchQASession(id: string, revision: number): Promise<ResearchQASession>;
  listResearchQAMessages(sessionId: string, includeDeleted?: boolean): Promise<ResearchQAMessage[]>;
  createResearchQAMessage(
    sessionId: string,
    input: { role: 'user' | 'note'; content: string; sourceAnchors?: SourceAnchor[] },
    sessionRevision: number
  ): Promise<ResearchQAMessage>;
  updateResearchQAMessage(
    sessionId: string,
    messageId: string,
    input: { content: string; sourceAnchors?: SourceAnchor[] },
    revision: number
  ): Promise<ResearchQAMessage>;
  deleteResearchQAMessage(sessionId: string, messageId: string, revision: number): Promise<void>;
  restoreResearchQAMessage(sessionId: string, messageId: string, revision: number): Promise<ResearchQAMessage>;

  listPersonas(includeDeleted?: boolean): Promise<Persona[]>;
  createPersona(input: { name: string; description?: string; instructions?: string }): Promise<Persona>;
  updatePersona(id: string, input: { name?: string; description?: string; instructions?: string; active?: boolean }, revision: number): Promise<Persona>;
  deletePersona(id: string, revision: number): Promise<void>;
  restorePersona(id: string, revision: number): Promise<Persona>;
  listPersonaVersions(id: string): Promise<PersonaVersion[]>;
  listSkills(includeDeleted?: boolean): Promise<ResearchSkill[]>;
  createSkill(input: { name: string; description?: string; content?: string; version?: string; enabled?: boolean }): Promise<ResearchSkill>;
  updateSkill(id: string, input: { name?: string; description?: string; content?: string; version?: string; enabled?: boolean }, revision: number): Promise<ResearchSkill>;
  deleteSkill(id: string, revision: number): Promise<void>;
  restoreSkill(id: string, revision: number): Promise<ResearchSkill>;
  listSkillVersions(id: string): Promise<ResearchSkillVersion[]>;

  listBooks(includeDeleted?: boolean): Promise<BookSummary[]>;
  getBook(id: string): Promise<Book>;
  createBook(input: CreateBookInput): Promise<{ book: Book; proposal: BookProposal }>;
  updateBook(bookId: string, input: { title?: string; audience?: string; goal?: string }, revision: number): Promise<Book>;
  deleteBook(bookId: string, revision: number): Promise<void>;
  restoreBook(bookId: string, revision: number): Promise<Book>;
  confirmBookProposal(bookId: string, proposalId: string, revision: number): Promise<BookSpine>;
  confirmBookSpine(bookId: string, spineId: string, revision: number): Promise<Job>;
  getJob(id: string): Promise<Job>;
  waitForJob(id: string, onUpdate?: (job: Job) => void): Promise<Job>;
  cancelJob(id: string, etag: string): Promise<Job>;
  getBookPage(bookId: string, pageId: string): Promise<BookPage>;
  getReadingProgress(bookId: string): Promise<ReadingProgress>;
  updateReadingProgress(bookId: string, input: Partial<ReadingProgress>, revision: number): Promise<ReadingProgress>;
  insertBookBlock(bookId: string, pageId: string, input: { type: BookBlockType; afterId?: string; content?: string; metadata?: Record<string, unknown> }, pageRevision: number): Promise<BookPage>;
  updateBookBlock(bookId: string, pageId: string, blockId: string, input: Partial<BookBlock>, revision: number): Promise<BookPage>;
  moveBookBlock(bookId: string, pageId: string, blockId: string, direction: 'up' | 'down', revision: number): Promise<BookPage>;
  regenerateBookBlock(bookId: string, pageId: string, blockId: string, revision: number, useAi?: boolean): Promise<Job>;
  deleteBookBlock(bookId: string, pageId: string, blockId: string, revision: number): Promise<BookPage>;
  listDeletedBookBlocks(bookId: string, pageId: string): Promise<BookBlock[]>;
  restoreBookBlock(bookId: string, pageId: string, blockId: string, revision: number): Promise<BookPage>;
  listBookQuizAttempts(bookId: string, pageId: string, blockId: string): Promise<BookQuizAttempt[]>;
  answerBookQuiz(bookId: string, pageId: string, blockId: string, answerIndex: number, revision: number): Promise<BookQuizAttempt>;
  listBookFlashcardProgress(bookId: string, pageId: string, blockId: string): Promise<BookFlashcardProgress[]>;
  reviewBookFlashcard(bookId: string, pageId: string, blockId: string, cardId: string, familiarity: number, revision: number): Promise<BookFlashcardProgress>;
  listBookPageNotes(bookId: string, pageId: string, includeDeleted?: boolean): Promise<BookPageNote[]>;
  createBookPageNote(bookId: string, pageId: string, content: string, pageRevision: number): Promise<BookPageNote>;
  updateBookPageNote(noteId: string, content: string, revision: number): Promise<BookPageNote>;
  deleteBookPageNote(noteId: string, revision: number): Promise<void>;
  restoreBookPageNote(noteId: string, revision: number): Promise<BookPageNote>;
  chatWithBookPage(
    bookId: string, pageId: string, message: string, sourceRefs?: AssetRef[]
  ): Promise<PageChatMessage>;
  listBookPageChat(
    bookId: string, pageId: string, includeDeleted?: boolean
  ): Promise<PageChatMessage[]>;
  deletePageChatMessage(messageId: string, revision: number): Promise<void>;
  restorePageChatMessage(messageId: string, revision: number): Promise<PageChatMessage>;
}

type JsonRecord = Record<string, unknown>;

type ProblemBody = {
  message?: string;
  detail?: unknown;
  code?: string;
  error?: string;
};

const CAPABILITY_NAMES: Record<string, string> = {
  backend: '本机后端',
  deeptutor: 'DeepTutor',
  openai_compatible: 'OpenAI-compatible',
  ollama: 'Ollama',
  lm_studio: 'LM Studio',
  bm25: 'BM25',
  llama_index: 'LlamaIndex',
  page_index: 'PageIndex',
  graphrag: 'GraphRAG',
  lightrag: 'LightRAG',
  lightrag_server: 'LightRAG Server',
  obsidian: 'Obsidian',
  pdf: 'PDF',
  markdown: 'Markdown',
  txt: 'TXT'
};

function isRecord(value: unknown): value is JsonRecord {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function recordOf(value: unknown, context: string): JsonRecord {
  if (!isRecord(value)) throw new V2ApiError(`${context}响应格式无效`, 502, 'invalid_response', value);
  return value;
}

function optionalString(record: JsonRecord, ...keys: string[]): string | undefined {
  for (const key of keys) {
    if (typeof record[key] === 'string') return record[key] as string;
  }
  return undefined;
}

function stringValue(record: JsonRecord, ...keys: string[]): string {
  return optionalString(record, ...keys) ?? '';
}

function optionalNumber(record: JsonRecord, ...keys: string[]): number | undefined {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === 'number' && Number.isFinite(value)) return value;
    if (typeof value === 'string' && value.trim() && Number.isFinite(Number(value))) return Number(value);
  }
  return undefined;
}

function numberValue(record: JsonRecord, fallback: number, ...keys: string[]): number {
  return optionalNumber(record, ...keys) ?? fallback;
}

function optionalBoolean(record: JsonRecord, ...keys: string[]): boolean | undefined {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === 'boolean') return value;
    if (value === 1 || value === '1' || value === 'true') return true;
    if (value === 0 || value === '0' || value === 'false') return false;
  }
  return undefined;
}

function arrayValue(record: JsonRecord, ...keys: string[]): unknown[] {
  for (const key of keys) {
    if (Array.isArray(record[key])) return record[key] as unknown[];
  }
  return [];
}

function stringArrayValue(record: JsonRecord, ...keys: string[]): string[] {
  return arrayValue(record, ...keys).filter(
    (item): item is string => typeof item === 'string'
  );
}

function normalizeEtag(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return trimmed;
  if (trimmed === '*' || trimmed.startsWith('W/"') || (trimmed.startsWith('"') && trimmed.endsWith('"'))) {
    return trimmed;
  }
  return `"${trimmed.replace(/^"|"$/g, '')}"`;
}

function computedDocumentEtag(revision: number, contentHash: string): string {
  return normalizeEtag(contentHash ? `${revision}-${contentHash}` : String(revision));
}

function normalizeSourceAnchor(value: unknown): SourceAnchor {
  const raw = isRecord(value) ? value : {};
  return {
    sourceId: stringValue(raw, 'sourceId', 'source_id'),
    sourceVersionId: stringValue(raw, 'sourceVersionId', 'source_version_id', 'versionId', 'version_id'),
    ...(optionalNumber(raw, 'page') !== undefined ? { page: optionalNumber(raw, 'page') } : {}),
    ...(optionalString(raw, 'chunkId', 'chunk_id') ? { chunkId: stringValue(raw, 'chunkId', 'chunk_id') } : {}),
    ...(optionalNumber(raw, 'startOffset', 'start_offset') !== undefined
      ? { startOffset: optionalNumber(raw, 'startOffset', 'start_offset') }
      : {}),
    ...(optionalNumber(raw, 'endOffset', 'end_offset') !== undefined
      ? { endOffset: optionalNumber(raw, 'endOffset', 'end_offset') }
      : {}),
    quoteHash: stringValue(raw, 'quoteHash', 'quote_hash')
  };
}

function normalizeAssetRef(value: unknown): AssetRef {
  const raw = recordOf(value, '资源引用');
  return {
    kind: stringValue(raw, 'kind') as AssetRef['kind'],
    id: stringValue(raw, 'id'),
    title: stringValue(raw, 'title'),
    version: stringValue(raw, 'version'),
    fingerprint: stringValue(raw, 'fingerprint'),
    ...(isRecord(raw.anchor) ? { anchor: normalizeSourceAnchor(raw.anchor) } : {})
  };
}

function normalizeCitation(value: unknown, index: number): Citation {
  const raw = recordOf(value, '引用');
  const anchorRaw = isRecord(raw.anchor) ? raw.anchor : raw;
  const anchor = normalizeSourceAnchor(anchorRaw);
  return {
    id: optionalString(raw, 'id') || anchor.sourceId || `citation-${index + 1}`,
    label:
      optionalString(raw, 'label', 'title', 'filename', 'file_name') ||
      anchor.sourceId ||
      `引用 ${index + 1}`,
    ...(optionalString(raw, 'excerpt', 'quote', 'text')
      ? { excerpt: stringValue(raw, 'excerpt', 'quote', 'text') }
      : {}),
    ...(optionalString(raw, 'sourceKind', 'source_kind', 'kind')
      ? { sourceKind: stringValue(raw, 'sourceKind', 'source_kind', 'kind') as Citation['sourceKind'] }
      : {}),
    ...(optionalString(raw, 'externalUrl', 'external_url', 'url')
      ? { externalUrl: stringValue(raw, 'externalUrl', 'external_url', 'url') }
      : {}),
    anchor
  };
}

function normalizeKnowledgeSourcePreview(value: unknown): KnowledgeSourcePreview {
  const raw = recordOf(value, '知识来源预览');
  return {
    sourceId: stringValue(raw, 'sourceId', 'source_id'),
    sourceVersionId: stringValue(raw, 'sourceVersionId', 'source_version_id'),
    knowledgeBaseId: stringValue(raw, 'knowledgeBaseId', 'knowledge_base_id'),
    versionNumber: numberValue(raw, 0, 'versionNumber', 'version_number'),
    filename: stringValue(raw, 'filename'),
    mediaType: stringValue(raw, 'mediaType', 'media_type'),
    fingerprint: stringValue(raw, 'fingerprint'),
    textHash: stringValue(raw, 'textHash', 'text_hash'),
    ...(optionalNumber(raw, 'page') !== undefined ? { page: optionalNumber(raw, 'page') } : {}),
    ...(optionalNumber(raw, 'pageCount', 'page_count') !== undefined
      ? { pageCount: optionalNumber(raw, 'pageCount', 'page_count') }
      : {}),
    offset: numberValue(raw, 0, 'offset'),
    limit: numberValue(raw, 0, 'limit'),
    truncated: optionalBoolean(raw, 'truncated') ?? false,
    text: stringValue(raw, 'text'),
    isCurrent: optionalBoolean(raw, 'isCurrent', 'is_current') ?? false,
    sourceDeleted: optionalBoolean(raw, 'sourceDeleted', 'source_deleted') ?? false
  };
}

function normalizeAssetVersionPreview(value: unknown): AssetVersionPreview {
  const raw = recordOf(value, '固定版本来源预览');
  return {
    assetRef: normalizeAssetRef(raw.assetRef ?? raw.asset_ref),
    title: stringValue(raw, 'title'),
    content: stringValue(raw, 'content'),
    contentFormat: stringValue(
      raw, 'contentFormat', 'content_format'
    ) as AssetVersionPreview['contentFormat'],
    offset: numberValue(raw, 0, 'offset'),
    limit: numberValue(raw, 0, 'limit'),
    truncated: optionalBoolean(raw, 'truncated') ?? false,
    drifted: optionalBoolean(raw, 'drifted') ?? false,
    sourceDeleted: optionalBoolean(raw, 'sourceDeleted', 'source_deleted') ?? false
  };
}

function normalizeDocument(value: unknown, responseEtag?: string | null): WritingDocument {
  const raw = recordOf(value, '文档');
  const revision = numberValue(raw, 1, 'revision', 'revision_number');
  const contentHash = stringValue(raw, 'contentHash', 'content_hash');
  const etag = normalizeEtag(
    responseEtag || optionalString(raw, 'etag') || computedDocumentEtag(revision, contentHash)
  );
  return {
    id: stringValue(raw, 'id'),
    title: stringValue(raw, 'title'),
    content: stringValue(raw, 'content'),
    excerpt: optionalString(raw, 'excerpt'),
    revisionId: stringValue(raw, 'revisionId', 'current_revision_id', 'currentRevisionId'),
    revision,
    contentHash,
    etag,
    assets: arrayValue(raw, 'assets', 'asset_refs').map(normalizeAssetRef),
    createdAt: stringValue(raw, 'createdAt', 'created_at'),
    updatedAt: stringValue(raw, 'updatedAt', 'updated_at'),
    ...(optionalString(raw, 'deletedAt', 'deleted_at')
      ? { deletedAt: stringValue(raw, 'deletedAt', 'deleted_at') }
      : {}),
    workspaceIds: stringArrayValue(raw, 'workspaceIds', 'workspace_ids')
  };
}

function asDocumentSummary(document: WritingDocument): DocumentSummary {
  const excerpt = document.excerpt ?? document.content.replace(/\s+/g, ' ').trim().slice(0, 180);
  return {
    id: document.id,
    title: document.title,
    ...(excerpt ? { excerpt } : {}),
    revisionId: document.revisionId,
    revision: document.revision,
    contentHash: document.contentHash,
    etag: document.etag,
    updatedAt: document.updatedAt,
    workspaceIds: document.workspaceIds ?? [],
    ...(document.deletedAt ? { deletedAt: document.deletedAt } : {})
  };
}

function normalizeWorkspace(value: unknown): WorkspaceSummary {
  const raw = recordOf(value, '研究方向');
  const rawCounts = isRecord(raw.assetCounts)
    ? raw.assetCounts
    : isRecord(raw.asset_counts)
      ? raw.asset_counts
      : {};
  const count = (key: string) => numberValue(rawCounts, 0, key);
  return {
    id: stringValue(raw, 'id'),
    name: stringValue(raw, 'name', 'title'),
    ...(optionalString(raw, 'description')
      ? { description: stringValue(raw, 'description') }
      : {}),
    revision: numberValue(raw, 1, 'revision'),
    assetCounts: {
      entry: count('entry'),
      document: count('document'),
      knowledge_base: count('knowledge_base'),
      notebook: count('notebook'),
      question: count('question'),
      book: count('book')
    },
    activityCount: numberValue(raw, 0, 'activityCount', 'activity_count'),
    createdAt: stringValue(raw, 'createdAt', 'created_at'),
    updatedAt: stringValue(raw, 'updatedAt', 'updated_at'),
    ...(optionalString(raw, 'deletedAt', 'deleted_at')
      ? { deletedAt: stringValue(raw, 'deletedAt', 'deleted_at') }
      : {})
  };
}

function normalizeWorkspaceAssetBinding(value: unknown): WorkspaceAssetBinding {
  const raw = recordOf(value, '研究方向绑定');
  return {
    assetKind: stringValue(raw, 'assetKind', 'asset_kind') as WorkspaceAssetKind,
    assetId: stringValue(raw, 'assetId', 'asset_id'),
    workspaceIds: stringArrayValue(raw, 'workspaceIds', 'workspace_ids'),
    etag: stringValue(raw, 'etag')
  };
}

function normalizeWorkspaceActivityItem(value: unknown): WorkspaceActivityItem {
  const raw = recordOf(value, '方向聚合活动');
  return {
    workspaceId: stringValue(raw, 'workspaceId', 'workspace_id'),
    kind: stringValue(raw, 'kind') as WorkspaceActivityItem['kind'],
    ...(optionalString(raw, 'entryKind', 'entry_kind')
      ? { entryKind: stringValue(raw, 'entryKind', 'entry_kind') }
      : {}),
    id: stringValue(raw, 'id'),
    title: stringValue(raw, 'title'),
    revision: numberValue(raw, 1, 'revision'),
    updatedAt: stringValue(raw, 'updatedAt', 'updated_at'),
    href: stringValue(raw, 'href')
  };
}

function normalizeRevision(value: unknown): DocumentRevision {
  const raw = recordOf(value, '文档修订');
  return {
    id: stringValue(raw, 'id'),
    documentId: stringValue(raw, 'documentId', 'document_id'),
    revision: numberValue(raw, 1, 'revision', 'revisionNumber', 'revision_number'),
    title: stringValue(raw, 'title'),
    content: stringValue(raw, 'content'),
    contentHash: stringValue(raw, 'contentHash', 'content_hash'),
    ...(optionalString(raw, 'label') ? { label: stringValue(raw, 'label') } : {}),
    createdAt: stringValue(raw, 'createdAt', 'created_at')
  };
}

function normalizeProposal(value: unknown): AIEditProposal {
  const envelope = recordOf(value, 'AI 提案');
  const raw = isRecord(envelope.proposal) ? envelope.proposal : envelope;
  const selectionRecord = isRecord(raw.selection) ? raw.selection : raw;
  const wireStatus = stringValue(raw, 'status');
  const status: AIEditProposal['status'] =
    wireStatus === 'pending' ? 'proposed' :
      wireStatus === 'accepted' || wireStatus === 'rejected'
        || wireStatus === 'stale' || wireStatus === 'undone'
        ? wireStatus
        : 'proposed';
  const selection = {
    from: numberValue(selectionRecord, 0, 'from', 'start', 'selection_start'),
    to: numberValue(selectionRecord, 0, 'to', 'end', 'selection_end'),
    text: stringValue(selectionRecord, 'text', 'originalText', 'original_text')
  };
  const replacement = stringValue(raw, 'replacement');
  const rawBlocks = arrayValue(raw, 'changeBlocks', 'change_blocks');
  const changeBlocks = (rawBlocks.length ? rawBlocks : [{
    id: 'whole-proposal',
    from: selection.from,
    to: selection.to,
    originalText: selection.text,
    replacement,
    citationIds: []
  }]).map((value, index) => {
    const block = recordOf(value, 'AI 变更块');
    return {
      id: optionalString(block, 'id') || `change-${index + 1}`,
      from: numberValue(block, selection.from, 'from', 'start'),
      to: numberValue(block, selection.to, 'to', 'end'),
      originalText: stringValue(block, 'originalText', 'original_text'),
      replacement: stringValue(block, 'replacement'),
      citationIds: arrayValue(block, 'citationIds', 'citation_ids').filter(
        (item): item is string => typeof item === 'string'
      )
    };
  });
  return {
    id: stringValue(raw, 'id'),
    documentId: stringValue(raw, 'documentId', 'document_id'),
    status,
    mode: stringValue(raw, 'mode') as AIEditProposal['mode'],
    baseRevisionId: stringValue(raw, 'baseRevisionId', 'base_revision_id'),
    baseHash: stringValue(raw, 'baseHash', 'base_hash'),
    selection,
    replacement,
    changeBlocks,
    citations: arrayValue(raw, 'citations').map(normalizeCitation),
    ...(arrayValue(raw, 'trace').length
      ? { trace: arrayValue(raw, 'trace').filter((item): item is string => typeof item === 'string') }
      : {}),
    createdAt: stringValue(raw, 'createdAt', 'created_at'),
    ...(optionalString(raw, 'etag') ? { etag: stringValue(raw, 'etag') } : {}),
    ...(optionalBoolean(raw, 'demo') !== undefined ? { demo: optionalBoolean(raw, 'demo') } : {})
  };
}

function normalizeJob(value: unknown): Job {
  const raw = recordOf(value, '任务');
  const payload = isRecord(raw.payload) ? raw.payload : undefined;
  const result = isRecord(raw.result) ? raw.result : undefined;
  const stage = optionalString(raw, 'stage') ?? (payload ? optionalString(payload, 'stage') : undefined);
  const message = optionalString(raw, 'message') ?? (result ? optionalString(result, 'message') : undefined);
  const resultId = optionalString(raw, 'resultId', 'result_id') ?? (result ? optionalString(result, 'id') : undefined);
  return {
    id: stringValue(raw, 'id'),
    kind: stringValue(raw, 'kind'),
    status: stringValue(raw, 'status') as Job['status'],
    progress: numberValue(raw, 0, 'progress'),
    ...(stage ? { stage } : {}),
    ...(message ? { message } : {}),
    ...(optionalString(raw, 'error') ? { error: stringValue(raw, 'error') } : {}),
    ...(resultId ? { resultId } : {}),
    ...(payload ? { payload } : {}),
    ...(result ? { result } : {}),
    createdAt: stringValue(raw, 'createdAt', 'created_at'),
    updatedAt: stringValue(raw, 'updatedAt', 'updated_at'),
    ...(optionalString(raw, 'etag') ? { etag: stringValue(raw, 'etag') } : {})
  };
}

function normalizePageChatMessage(value: unknown): PageChatMessage {
  const raw = recordOf(value, 'Page Chat');
  return {
    id: stringValue(raw, 'id'),
    role: stringValue(raw, 'role') as PageChatMessage['role'],
    content: stringValue(raw, 'content'),
    citations: arrayValue(raw, 'citations').map(normalizeCitation),
    contentHash: stringValue(raw, 'contentHash', 'content_hash'),
    revision: numberValue(raw, 1, 'revision'),
    createdAt: stringValue(raw, 'createdAt', 'created_at'),
    updatedAt: stringValue(raw, 'updatedAt', 'updated_at'),
    deletedAt: optionalString(raw, 'deletedAt', 'deleted_at')
  };
}

function normalizeProviderConnectionStatus(value: unknown): ProviderConnectionStatus {
  if (
    value === 'ready' || value === 'configured' || value === 'disabled' ||
    value === 'not_configured' || value === 'needs_key' || value === 'unreachable' ||
    value === 'authentication_failed' || value === 'model_missing' ||
    value === 'invalid_response' || value === 'redirect_refused' ||
    value === 'http_error' || value === 'unverified' || value === 'not_installed'
  ) return value;
  return 'not_configured';
}

function normalizeProviderProbe(value: unknown, fallbackProfileId = '', fallbackEtag = ''): ProviderProbeResult {
  const raw = recordOf(value, '模型连接诊断');
  const chat = isRecord(raw.chat) ? raw.chat : undefined;
  const embedding = isRecord(raw.embedding) ? raw.embedding : undefined;
  return {
    profileId: optionalString(raw, 'profileId', 'profile_id') ?? fallbackProfileId,
    status: normalizeProviderConnectionStatus(raw.status),
    configured: optionalBoolean(raw, 'configured') ?? false,
    reachable: optionalBoolean(raw, 'reachable') ?? false,
    chatStatus: normalizeProviderConnectionStatus(
      chat?.status ?? raw.chat_status ?? raw.chatStatus
    ),
    embeddingStatus: normalizeProviderConnectionStatus(
      embedding?.status ?? raw.embedding_status ?? raw.embeddingStatus
    ),
    embeddingConfigured: optionalBoolean(embedding ?? {}, 'configured') ??
      normalizeProviderConnectionStatus(raw.embedding_status ?? raw.embeddingStatus) !== 'not_configured',
    checkedAt: optionalString(raw, 'checkedAt', 'checked_at') ?? new Date(0).toISOString(),
    latencyMs: numberValue(raw, 0, 'latencyMs', 'latency_ms'),
    detail: optionalString(raw, 'detail') ?? '',
    ...(Number.isFinite(Number(raw.httpStatus ?? raw.http_status))
      ? { httpStatus: Number(raw.httpStatus ?? raw.http_status) }
      : {}),
    etag: optionalString(raw, 'etag') ?? fallbackEtag
  };
}

function normalizeModelProfile(value: unknown): ModelProfile {
  const raw = recordOf(value, '模型配置');
  const secret = isRecord(raw.secret) ? raw.secret : undefined;
  const enabled = optionalBoolean(raw, 'enabled') ?? false;
  const secretConfigured = secret ? optionalBoolean(secret, 'configured') ?? false : undefined;
  const provider = stringValue(raw, 'provider');
  const ready = optionalBoolean(raw, 'ready') ?? false;
  const etag = optionalString(raw, 'etag') ?? '';
  const connectionStatus = normalizeProviderConnectionStatus(
    raw.connectionStatus ?? raw.connection_status ?? (ready ? 'ready' : 'not_configured')
  );
  const lastProbe = isRecord(raw.lastProbe)
    ? raw.lastProbe
    : isRecord(raw.last_probe)
      ? raw.last_probe
      : undefined;
  return {
    id: stringValue(raw, 'id'),
    name: stringValue(raw, 'name'),
    provider,
    model: stringValue(raw, 'model'),
    ready,
    etag,
    connectionStatus,
    baseUrl: stringValue(raw, 'baseUrl', 'base_url'),
    embeddingModel: stringValue(raw, 'embeddingModel', 'embedding_model'),
    enabled,
    ...(secretConfigured !== undefined ? { secretConfigured } : {}),
    ...(secret && optionalString(secret, 'source') ? { secretSource: stringValue(secret, 'source') } : {}),
    ...(optionalString(raw, 'createdAt', 'created_at')
      ? { createdAt: stringValue(raw, 'createdAt', 'created_at') }
      : {}),
    ...(optionalString(raw, 'updatedAt', 'updated_at')
      ? { updatedAt: stringValue(raw, 'updatedAt', 'updated_at') }
      : {}),
    ...(lastProbe ? { lastProbe: normalizeProviderProbe(lastProbe, stringValue(raw, 'id'), etag) } : {})
  };
}

function normalizeModelProfileSecretStatus(value: unknown): ModelProfileSecretStatus {
  const raw = recordOf(value, '模型密钥状态');
  const secret = isRecord(raw.secret) ? raw.secret : raw;
  return {
    configured: optionalBoolean(secret, 'configured') ?? false,
    source: optionalString(secret, 'source') ?? 'none',
    ...(optionalString(raw, 'etag') ? { etag: stringValue(raw, 'etag') } : {})
  };
}

function normalizeWebSearchConfig(value: unknown): WebSearchConfig {
  const raw = recordOf(value, 'Web 搜索配置');
  const secret = isRecord(raw.secret) ? raw.secret : {};
  const lastProbe = isRecord(raw.lastProbe)
    ? raw.lastProbe
    : isRecord(raw.last_probe)
      ? raw.last_probe
      : undefined;
  const normalizeWebProbe = (probe: JsonRecord) => ({
    status: normalizeProviderConnectionStatus(probe.status),
    reachable: optionalBoolean(probe, 'reachable') ?? false,
    checkedAt: optionalString(probe, 'checkedAt', 'checked_at') ?? new Date(0).toISOString(),
    latencyMs: numberValue(probe, 0, 'latencyMs', 'latency_ms'),
    detail: optionalString(probe, 'detail') ?? '',
    ...(Number.isFinite(Number(probe.httpStatus ?? probe.http_status))
      ? { httpStatus: Number(probe.httpStatus ?? probe.http_status) }
      : {})
  });
  return {
    provider: stringValue(raw, 'provider') as WebSearchConfig['provider'],
    baseUrl: stringValue(raw, 'baseUrl', 'base_url'),
    enabled: optionalBoolean(raw, 'enabled') ?? false,
    revision: numberValue(raw, 0, 'revision'),
    ...(optionalString(raw, 'updatedAt', 'updated_at')
      ? { updatedAt: stringValue(raw, 'updatedAt', 'updated_at') }
      : {}),
    secretConfigured: optionalBoolean(secret, 'configured') ?? false,
    secretSource: optionalString(secret, 'source') ?? 'none',
    status: normalizeProviderConnectionStatus(raw.status),
    ready: optionalBoolean(raw, 'ready') ?? false,
    etag: optionalString(raw, 'etag') ?? '',
    ...(lastProbe ? { lastProbe: normalizeWebProbe(lastProbe) } : {})
  };
}

function normalizeCapabilityStatus(value: unknown): CapabilityStatus {
  if (value === 'ready' || value === 'available' || value === 'vendored') return 'ready';
  if (value === 'configured') return 'configured';
  if (value === 'needs_key') return 'needs_key';
  if (
    value === 'unreachable' || value === 'authentication_failed' ||
    value === 'model_missing' || value === 'invalid_response'
  ) return 'unreachable';
  if (value === 'not_installed' || value === 'missing') return 'not_installed';
  return 'disabled';
}

function capabilityName(id: string): string {
  return CAPABILITY_NAMES[id] ?? id.replaceAll('_', ' ');
}

function normalizeFlatCapability(value: unknown): Capability {
  const raw = recordOf(value, '能力');
  const id = stringValue(raw, 'id');
  return {
    id,
    name: optionalString(raw, 'name', 'label') ?? capabilityName(id),
    category: (optionalString(raw, 'category') ?? 'runtime') as Capability['category'],
    status: normalizeCapabilityStatus(raw.status),
    ...(optionalString(raw, 'detail') ? { detail: stringValue(raw, 'detail') } : {})
  };
}

function normalizeCapabilities(value: unknown): Capability[] {
  if (Array.isArray(value)) return value.map(normalizeFlatCapability);
  const raw = recordOf(value, '能力列表');
  if (Array.isArray(raw.capabilities)) return raw.capabilities.map(normalizeFlatCapability);

  const result: Capability[] = [];
  if (isRecord(raw.backend)) {
    const backend = raw.backend;
    const details = [
      optionalBoolean(backend, 'sqlite') ? 'SQLite' : '',
      optionalBoolean(backend, 'persisted_jobs') ? '持久任务' : ''
    ].filter(Boolean);
    result.push({
      id: 'backend',
      name: capabilityName('backend'),
      category: 'runtime',
      status: normalizeCapabilityStatus(backend.status),
      ...(details.length ? { detail: details.join(' · ') } : {})
    });
  }
  if (isRecord(raw.deeptutor)) {
    const deeptutor = raw.deeptutor;
    const commit = optionalString(deeptutor, 'commit');
    result.push({
      id: 'deeptutor',
      name: capabilityName('deeptutor'),
      category: 'runtime',
      status: normalizeCapabilityStatus(deeptutor.status),
      ...(commit ? { detail: `upstream ${commit}` } : {})
    });
  }

  const groups: Array<[string, Capability['category']]> = [
    ['providers', 'model'],
    ['models', 'model'],
    ['embeddings', 'embedding'],
    ['rag', 'retrieval'],
    ['retrieval', 'retrieval'],
    ['parsers', 'parser'],
    ['web', 'web']
  ];
  for (const [group, category] of groups) {
    const groupValue = raw[group];
    if (!isRecord(groupValue)) continue;
    for (const [id, item] of Object.entries(groupValue)) {
      const itemRecord = isRecord(item) ? item : undefined;
      const status = itemRecord ? itemRecord.status : item;
      result.push({
        id,
        name: itemRecord ? optionalString(itemRecord, 'name', 'label') ?? capabilityName(id) : capabilityName(id),
        category,
        status: normalizeCapabilityStatus(status),
        ...(itemRecord && optionalString(itemRecord, 'detail')
          ? { detail: stringValue(itemRecord, 'detail') }
          : {})
      });
    }
  }
  return result;
}

function sourceAnchorToWire(anchor: SourceAnchor): JsonRecord {
  return {
    source_id: anchor.sourceId,
    source_version_id: anchor.sourceVersionId,
    ...(anchor.page !== undefined ? { page: anchor.page } : {}),
    ...(anchor.chunkId !== undefined ? { chunk_id: anchor.chunkId } : {}),
    ...(anchor.startOffset !== undefined ? { start_offset: anchor.startOffset } : {}),
    ...(anchor.endOffset !== undefined ? { end_offset: anchor.endOffset } : {}),
    quote_hash: anchor.quoteHash
  };
}

function citationToWire(citation: Citation): JsonRecord {
  return {
    id: citation.id,
    label: citation.label,
    ...(citation.excerpt !== undefined ? { excerpt: citation.excerpt } : {}),
    ...(citation.sourceKind !== undefined ? { sourceKind: citation.sourceKind } : {}),
    anchor: sourceAnchorToWire(citation.anchor)
  };
}

function assetRefToWire(asset: AssetRef): JsonRecord {
  return {
    kind: asset.kind,
    id: asset.id,
    title: asset.title,
    version: asset.version,
    fingerprint: asset.fingerprint,
    ...(asset.anchor ? { anchor: sourceAnchorToWire(asset.anchor) } : {})
  };
}

function aiEditToWire(input: AIEditRequest): JsonRecord {
  return {
    document_id: input.documentId,
    base_revision_id: input.baseRevisionId,
    base_hash: input.baseHash,
    selection: { start: input.selection.from, end: input.selection.to, text: input.selection.text },
    mode: input.mode,
    ...(input.instruction !== undefined ? { instruction: input.instruction } : {}),
    knowledge_base_ids: input.knowledgeBaseIds,
    use_web: input.useWeb,
    model_profile_id: input.modelProfileId,
    ...(Object.prototype.hasOwnProperty.call(input, 'replacement') ? { replacement: input.replacement } : {}),
    ...(input.citations ? { citations: input.citations.map(citationToWire) } : {})
  };
}

function currentBackendAIEditToWire(input: AIEditRequest): JsonRecord {
  return {
    base_revision_id: input.baseRevisionId,
    base_hash: input.baseHash,
    selection: { start: input.selection.from, end: input.selection.to, text: input.selection.text },
    mode: input.mode,
    replacement: input.replacement,
    ...(input.instruction !== undefined ? { instruction: input.instruction } : {}),
    ...(input.citations ? { citations: input.citations.map(citationToWire) } : {})
  };
}

function toQuery(params: Record<string, string | undefined>): string {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined) search.set(key, value);
  });
  const suffix = search.toString();
  return suffix ? `?${suffix}` : '';
}

function errorDetails(problem: ProblemBody): { code?: string; message?: string } {
  const detail = isRecord(problem.detail) ? problem.detail : undefined;
  return {
    code: problem.code ?? problem.error ?? (detail ? optionalString(detail, 'code', 'error') : undefined),
    message:
      problem.message ??
      (typeof problem.detail === 'string' ? problem.detail : undefined) ??
      (detail ? optionalString(detail, 'message') : undefined)
  };
}

function responseError(response: Response, value: unknown): V2ApiError {
  const problem: ProblemBody = isRecord(value) ? value : {
    message: typeof value === 'string' ? value : ''
  };
  const details = errorDetails(problem);
  return new V2ApiError(
    details.message || `请求失败（${response.status}）`,
    response.status,
    details.code,
    problem.detail
  );
}

export function createV2ApiClient(options: {
  baseUrl?: string;
  fetcher?: typeof fetch;
  jobPollIntervalMs?: number;
  jobTimeoutMs?: number;
  /** Custom fetchers stay polling-only unless their streaming behavior is explicitly enabled. */
  jobEvents?: boolean;
} = {}): V2ApiClient {
  const baseUrl = (options.baseUrl ?? '/api/v1').replace(/\/$/, '');
  const fetcher = options.fetcher ?? researchAppFetch;
  const generatedClient = createResearchAppOpenApiClient({ apiBaseUrl: baseUrl, fetcher });
  const validatorsByDocument = new Map<string, string>();
  const validatorsByRevision = new Map<string, string>();
  const jobPollIntervalMs = Math.max(0, options.jobPollIntervalMs ?? 150);
  const jobTimeoutMs = Math.max(1000, options.jobTimeoutMs ?? 120_000);
  const jobEventsEnabled = options.jobEvents ?? options.fetcher === undefined;

  async function requestRaw(path: string, init: RequestInit = {}): Promise<{ value: unknown; response: Response }> {
    const headers = new Headers(init.headers);
    if (init.body && !(init.body instanceof FormData) && !headers.has('content-type')) {
      headers.set('content-type', 'application/json');
    }
    headers.set('accept', 'application/json');
    const response = await fetcher(`${baseUrl}${path}`, { ...init, headers });
    const responseText = response.status === 204 ? '' : await response.text();
    let value: unknown;
    if (responseText) {
      try {
        value = JSON.parse(responseText) as unknown;
      } catch {
        value = responseText;
      }
    }
    if (!response.ok) {
      throw responseError(response, value);
    }
    return { value, response };
  }

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const { value } = await requestRaw(path, init);
    return value as T;
  }

  const jsonBody = (value: unknown): Pick<RequestInit, 'body'> => ({ body: JSON.stringify(value) });

  function rememberDocument(value: unknown, responseEtag?: string | null): WritingDocument {
    const document = normalizeDocument(value, responseEtag);
    const validator = document.etag || computedDocumentEtag(document.revision, document.contentHash);
    document.etag = validator;
    validatorsByDocument.set(document.id, validator);
    if (document.revisionId) validatorsByRevision.set(document.revisionId, validator);
    return document;
  }

  function validatorFor(documentId: string, revisionIdOrEtag: string): string {
    return validatorsByRevision.get(revisionIdOrEtag) ??
      validatorsByDocument.get(documentId) ??
      normalizeEtag(revisionIdOrEtag);
  }

  function settleJob(job: Job): Job | undefined {
    if (job.status === 'completed') return job;
    if (job.status === 'cancelled') {
      throw new V2ApiError('任务已取消', 409, 'job_cancelled', job);
    }
    if (job.status === 'failed') {
      const code = job.error === 'stale_revision' || job.error === 'selection_mismatch'
        ? job.error
        : 'job_failed';
      const status = code === 'stale_revision' || code === 'selection_mismatch' ? 409 : 500;
      throw new V2ApiError(job.error || '后台任务失败', status, code, job);
    }
    return undefined;
  }

  function timeoutError(job?: Job): V2ApiError {
    return new V2ApiError(
      '等待后台任务超时；任务仍会继续运行，可稍后查看。',
      408,
      'job_wait_timeout',
      job
    );
  }

  async function waitForJobEvents(
    id: string,
    deadline: number,
    onUpdate?: (job: Job) => void
  ): Promise<{ terminal?: Job; last?: Job }> {
    const remaining = deadline - Date.now();
    if (remaining <= 0) throw timeoutError();
    const controller = new AbortController();
    const timer = globalThis.setTimeout(() => controller.abort(), remaining);
    let last: Job | undefined;
    try {
      const headers = new Headers({ accept: 'text/event-stream' });
      const response = await fetcher(jobEventsUrl(id, baseUrl), {
        method: 'GET', headers, cache: 'no-store', signal: controller.signal
      });
      if (!response.ok || !response.headers.get('content-type')?.toLowerCase().includes('text/event-stream')) {
        return { last };
      }
      const reader = response.body?.getReader();
      if (!reader) return { last };
      const decoder = new TextDecoder();
      let buffer = '';

      const consumeFrame = (frame: string): Job | undefined => {
        const data = frame
          .split('\n')
          .filter((line) => line.startsWith('data:'))
          .map((line) => line.slice(5).trimStart())
          .join('\n');
        if (!data) return undefined;
        let decoded: unknown;
        try {
          decoded = JSON.parse(data) as unknown;
        } catch {
          return undefined;
        }
        const raw = isRecord(decoded) && isRecord(decoded.job) ? decoded.job : decoded;
        let job: Job;
        try {
          job = normalizeJob(raw);
        } catch {
          return undefined;
        }
        if (!job.id || job.id !== id) return undefined;
        last = job;
        onUpdate?.(job);
        return settleJob(job);
      };

      while (true) {
        const { value, done } = await reader.read();
        buffer = `${buffer}${decoder.decode(value, { stream: !done })}`.replace(/\r\n/g, '\n');
        let boundary = buffer.indexOf('\n\n');
        while (boundary !== -1) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const terminal = consumeFrame(frame);
          if (terminal) {
            await reader.cancel().catch(() => undefined);
            return { terminal, last };
          }
          boundary = buffer.indexOf('\n\n');
        }
        if (done) {
          const terminal = consumeFrame(buffer);
          return { ...(terminal ? { terminal } : {}), last };
        }
      }
    } catch (error) {
      if (error instanceof V2ApiError) throw error;
      if (Date.now() >= deadline || controller.signal.aborted) throw timeoutError(last);
      return { last };
    } finally {
      globalThis.clearTimeout(timer);
    }
  }

  async function waitForJob(id: string, onUpdate?: (job: Job) => void): Promise<Job> {
    const deadline = Date.now() + jobTimeoutMs;
    let last: Job | undefined;
    if (jobEventsEnabled) {
      const streamed = await waitForJobEvents(id, deadline, onUpdate);
      last = streamed.last;
      if (streamed.terminal) return streamed.terminal;
    }
    while (true) {
      const job = normalizeJob(await request(`/jobs/${encodeURIComponent(id)}`));
      last = job;
      onUpdate?.(job);
      const terminal = settleJob(job);
      if (terminal) return terminal;
      if (Date.now() >= deadline) {
        throw timeoutError(last);
      }
      await new Promise<void>((resolve) => globalThis.setTimeout(resolve, jobPollIntervalMs));
    }
  }

  return {
    listWorkspaces: async (includeDeleted = false) => (
      await request<unknown[]>(
        `/workspaces${includeDeleted ? '?include_deleted=true' : ''}`
      )
    ).map(normalizeWorkspace),
    getWorkspaceAssetBinding: async (assetKind, assetId) => {
      const { value, response } = await requestRaw(
        `/workspace-assets/${encodeURIComponent(assetKind)}/${encodeURIComponent(assetId)}`
      );
      const binding = normalizeWorkspaceAssetBinding(value);
      binding.etag = response.headers.get('etag') || binding.etag;
      return binding;
    },
    updateWorkspaceAssetBinding: async (assetKind, assetId, workspaceIds, etag) => {
      const { value, response } = await requestRaw(
        `/workspace-assets/${encodeURIComponent(assetKind)}/${encodeURIComponent(assetId)}`,
        {
          method: 'PUT',
          headers: { 'If-Match': etag },
          ...jsonBody({ workspaceIds })
        }
      );
      const binding = normalizeWorkspaceAssetBinding(value);
      binding.etag = response.headers.get('etag') || binding.etag;
      return binding;
    },
    listWorkspaceActivity: async (workspaceId, limit = 100) => (
      await request<unknown[]>(
        `/workspaces/${encodeURIComponent(workspaceId)}/activity?limit=${Math.max(
          1,
          Math.min(500, Math.trunc(limit))
        )}`
      )
    ).map(normalizeWorkspaceActivityItem),
    previewAssetVersion: async (asset, options = {}) => {
      const query = new URLSearchParams();
      if (options.offset !== undefined) query.set('offset', String(options.offset));
      if (options.limit !== undefined) query.set('limit', String(options.limit));
      const suffix = query.size ? `?${query.toString()}` : '';
      return normalizeAssetVersionPreview(await request(
        `/assets/preview${suffix}`,
        { method: 'POST', ...jsonBody(assetRefToWire(asset)) }
      ));
    },
    listDocuments: async (includeDeleted = false) => {
      const records = await request<unknown[]>(
        `/documents${includeDeleted ? '?include_deleted=true' : ''}`
      );
      return records.map((record) => asDocumentSummary(rememberDocument(record)));
    },
    getDocument: async (id) => {
      const { value, response } = await requestRaw(`/documents/${encodeURIComponent(id)}`);
      return rememberDocument(value, response.headers.get('etag'));
    },
    listDocumentRevisions: async (id) => {
      const records = await request<unknown[]>(`/documents/${encodeURIComponent(id)}/revisions`);
      return records.map(normalizeRevision);
    },
    restoreDocumentRevision: async (id, revisionId, currentRevisionId) => {
      const { value, response } = await requestRaw(
        `/documents/${encodeURIComponent(id)}/revisions/${encodeURIComponent(revisionId)}/restore`,
        {
          method: 'POST',
          headers: { 'If-Match': validatorFor(id, currentRevisionId) },
          ...jsonBody({})
        }
      );
      return rememberDocument(value, response.headers.get('etag'));
    },
    createDocument: async (input) => {
      const body: JsonRecord = { title: input.title, content: input.content };
      if (input.assets) body.assets = input.assets.map(assetRefToWire);
      const { value, response } = await requestRaw('/documents', { method: 'POST', ...jsonBody(body) });
      return rememberDocument(value, response.headers.get('etag'));
    },
    saveDocument: async (id, input, revisionId) => {
      const body: JsonRecord = { title: input.title, content: input.content };
      if (input.assets) body.assets = input.assets.map(assetRefToWire);
      if (input.label) body.label = input.label;
      const { value, response } = await requestRaw(`/documents/${encodeURIComponent(id)}`, {
        method: 'PATCH',
        headers: { 'If-Match': validatorFor(id, revisionId) },
        ...jsonBody(body)
      });
      return rememberDocument(value, response.headers.get('etag'));
    },
    deleteDocument: async (id, revision) => {
      const { value, response } = await requestRaw(`/documents/${encodeURIComponent(id)}`, {
        method: 'DELETE', headers: { 'If-Match': `"${revision}"` }
      });
      return rememberDocument(value, response.headers.get('etag'));
    },
    restoreDocument: async (id, revision) => {
      const { value, response } = await requestRaw(`/documents/${encodeURIComponent(id)}/restore`, {
        method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({})
      });
      return rememberDocument(value, response.headers.get('etag'));
    },
    createAIEdit: async (input) => {
      try {
        const { value } = await requestRaw('/ai-edits', { method: 'POST', ...jsonBody(aiEditToWire(input)) });
        const raw = recordOf(value, 'AI 提案任务');
        if (typeof raw.kind === 'string' && typeof raw.status === 'string') {
          const job = await waitForJob(stringValue(raw, 'id'));
          if (!job.resultId) throw new V2ApiError('AI 提案任务没有返回结果', 502, 'missing_job_result', job);
          const proposal = normalizeProposal(await request(`/ai-edits/${encodeURIComponent(job.resultId)}`));
          const trace = job.result && Array.isArray(job.result.trace)
            ? job.result.trace.filter((item): item is string => typeof item === 'string')
            : [];
          return trace.length ? { ...proposal, trace } : proposal;
        }
        return normalizeProposal(raw);
      } catch (error) {
        const routeMissing = error instanceof V2ApiError && (error.status === 404 || error.status === 405);
        if (!routeMissing) throw error;
        const hasExplicitReplacement =
          Object.prototype.hasOwnProperty.call(input, 'replacement') && typeof input.replacement === 'string';
        if (!hasExplicitReplacement) {
          throw new V2ApiError(
            '本机后端尚未启用模型生成式 AI 提案；请完成模型能力配置后重试。',
            error.status,
            'ai_edit_unavailable',
            error.detail
          );
        }
        const { value } = await requestRaw(`/documents/${encodeURIComponent(input.documentId)}/ai-edits`, {
          method: 'POST',
          ...jsonBody(currentBackendAIEditToWire(input))
        });
        return normalizeProposal(value);
      }
    },
    getAIEdit: async (proposalId) => normalizeProposal(await request(`/ai-edits/${encodeURIComponent(proposalId)}`)),
    acceptAIEdit: async (documentId, proposalId, revisionId, changeIds) => {
      const { value, response } = await requestRaw(
        `/documents/${encodeURIComponent(documentId)}/ai-edits/${encodeURIComponent(proposalId)}/accept`,
        {
          method: 'POST',
          headers: { 'If-Match': validatorFor(documentId, revisionId) },
          ...jsonBody(changeIds === undefined ? {} : { change_ids: changeIds })
        }
      );
      const envelope = recordOf(value, '接受 AI 提案');
      return rememberDocument(isRecord(envelope.document) ? envelope.document : envelope, response.headers.get('etag'));
    },
    undoAIEdit: async (documentId, proposalId, revisionId) => {
      const { value, response } = await requestRaw(
        `/ai-edits/${encodeURIComponent(proposalId)}/undo`,
        {
          method: 'POST',
          headers: { 'If-Match': validatorFor(documentId, revisionId) },
          ...jsonBody({})
        }
      );
      const envelope = recordOf(value, '撤销 AI 提案');
      return rememberDocument(
        isRecord(envelope.document) ? envelope.document : envelope,
        response.headers.get('etag')
      );
    },
    rejectAIEdit: async (documentId, proposalId, etag) => {
      await request(`/documents/${encodeURIComponent(documentId)}/ai-edits/${encodeURIComponent(proposalId)}/reject`, {
        method: 'POST',
        headers: { 'If-Match': etag },
        ...jsonBody({})
      });
    },
    listModelProfiles: async () => (await request<unknown[]>('/model-profiles')).map(normalizeModelProfile),
    updateModelProfile: async (id, input, etag) => normalizeModelProfile(await request(
      `/model-profiles/${encodeURIComponent(id)}`,
      {
        method: 'PUT',
        headers: { 'If-Match': etag },
        ...jsonBody({
          name: input.name,
          provider: input.provider,
          base_url: input.baseUrl,
          model: input.model,
          embedding_model: input.embeddingModel,
          enabled: input.enabled
        })
      }
    )),
    writeModelProfileSecret: async (id, secret, etag) => normalizeModelProfileSecretStatus(await request(
      `/model-profiles/${encodeURIComponent(id)}/secret`,
      { method: 'PUT', headers: { 'If-Match': etag }, ...jsonBody({ api_key: secret }) }
    )),
    deleteModelProfileSecret: async (id, etag) => normalizeModelProfileSecretStatus(await request(
      `/model-profiles/${encodeURIComponent(id)}/secret`,
      { method: 'DELETE', headers: { 'If-Match': etag } }
    )),
    probeModelProfile: async (id, etag) => normalizeProviderProbe(await request(
      `/model-profiles/${encodeURIComponent(id)}/probe`,
      { method: 'POST', headers: { 'If-Match': etag }, ...jsonBody({}) }
    ), id, etag),
    getWebSearchConfig: async () => normalizeWebSearchConfig(
      await request('/web-search/config')
    ),
    updateWebSearchConfig: async (input, etag) => normalizeWebSearchConfig(await request(
      '/web-search/config',
      {
        method: 'PUT',
        headers: { 'If-Match': etag },
        ...jsonBody({
          provider: input.provider,
          base_url: input.baseUrl,
          enabled: input.enabled
        })
      }
    )),
    writeWebSearchSecret: async (secret, etag) => normalizeWebSearchConfig(await request(
      '/web-search/secret',
      { method: 'PUT', headers: { 'If-Match': etag }, ...jsonBody({ api_key: secret }) }
    )),
    deleteWebSearchSecret: async (etag) => normalizeWebSearchConfig(await request(
      '/web-search/secret',
      { method: 'DELETE', headers: { 'If-Match': etag } }
    )),
    probeWebSearch: async (etag) => normalizeWebSearchConfig(await request(
      '/web-search/probe',
      { method: 'POST', headers: { 'If-Match': etag }, ...jsonBody({}) }
    )),

    getCapabilities: async (signal) => {
      const result = await generatedClient.GET('/api/v1/capabilities', {
        headers: { accept: 'application/json' },
        signal
      });
      if (!result.response.ok) throw responseError(result.response, result.error);
      return normalizeCapabilities(result.data);
    },
    listKnowledgeBases: (includeDeleted = false) => request(
      `/knowledge-bases${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    createKnowledgeBase: (input) => request('/knowledge-bases', { method: 'POST', ...jsonBody(input) }),
    updateKnowledgeBase: (id, input, revision) => request(`/knowledge-bases/${encodeURIComponent(id)}`, {
      method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody(input)
    }),
    deleteKnowledgeBase: (id, revision) => request(`/knowledge-bases/${encodeURIComponent(id)}`, {
      method: 'DELETE', headers: { 'If-Match': `"${revision}"` }
    }),
    restoreKnowledgeBase: (id, revision) => request(`/knowledge-bases/${encodeURIComponent(id)}/restore`, {
      method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({})
    }),
    listKnowledgeSources: (knowledgeBaseId, includeDeleted = false) =>
      request(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/sources${includeDeleted ? '?include_deleted=true' : ''}`),
    previewKnowledgeSourceVersion: async (sourceId, sourceVersionId, options = {}) => {
      const query = new URLSearchParams();
      if (options.page !== undefined) query.set('page', String(options.page));
      if (options.offset !== undefined) query.set('offset', String(options.offset));
      if (options.limit !== undefined) query.set('limit', String(options.limit));
      const suffix = query.size ? `?${query.toString()}` : '';
      return normalizeKnowledgeSourcePreview(await request(
        `/knowledge-sources/${encodeURIComponent(sourceId)}/versions/${encodeURIComponent(sourceVersionId)}/preview${suffix}`
      ));
    },
    uploadKnowledgeSource: (knowledgeBaseId, file, parentRevision, logicalFolder) => {
      const body = new FormData();
      body.set('file', file);
      if (logicalFolder) body.set('logicalFolder', logicalFolder);
      return request(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/sources`, {
        method: 'POST', headers: { 'If-Match': `"${parentRevision}"` }, body
      });
    },
    replaceKnowledgeSource: async (knowledgeBaseId, sourceId, file, revision) => {
      const body = new FormData();
      body.set('file', file);
      const job = normalizeJob(await request(
        `/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/sources/${encodeURIComponent(sourceId)}`,
        { method: 'PUT', headers: { 'If-Match': `"${revision}"` }, body }
      ));
      await waitForJob(job.id);
      const sources = await request<KnowledgeSource[]>(
        `/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/sources`
      );
      const source = sources.find((item) => item.id === sourceId);
      if (!source) throw new V2ApiError('替换完成后未找到知识资料', 502, 'missing_job_result', job);
      return source;
    },
    retryKnowledgeSource: (knowledgeBaseId, sourceId, revision) => request(
      `/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/sources/${encodeURIComponent(sourceId)}/retry`,
      {
        method: 'POST',
        headers: { 'If-Match': `"${revision}"` },
        ...jsonBody({})
      }
    ),
    deleteKnowledgeSource: (knowledgeBaseId, sourceId, revision) =>
      request(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/sources/${encodeURIComponent(sourceId)}`, {
        method: 'DELETE', headers: { 'If-Match': `"${revision}"` }
      }),
    restoreKnowledgeSource: (knowledgeBaseId, sourceId, revision) =>
      request(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/sources/${encodeURIComponent(sourceId)}/restore`, {
        method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({})
      }),
    listIndexVersions: (knowledgeBaseId) =>
      request(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/index-versions`),
    buildKnowledgeIndex: async (knowledgeBaseId, engine, parentRevision) =>
      normalizeJob(await request(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/index-versions`, {
        method: 'POST',
        headers: { 'If-Match': `"${parentRevision}"` },
        ...jsonBody({ engine })
      })),
    activateIndexVersion: (knowledgeBaseId, versionId, parentRevision) =>
      request(`/knowledge-bases/${encodeURIComponent(knowledgeBaseId)}/index-versions/${encodeURIComponent(versionId)}/activate`, {
        method: 'POST',
        headers: { 'If-Match': `"${parentRevision}"` },
        ...jsonBody({})
      }),

    listNotebooks: (includeDeleted = false) => request(
      `/notebooks${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    createNotebook: (input) => request('/notebooks', { method: 'POST', ...jsonBody(input) }),
    updateNotebook: (id, input, revision) => request(`/notebooks/${encodeURIComponent(id)}`, {
      method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody(input)
    }),
    deleteNotebook: (id, revision) => request(`/notebooks/${encodeURIComponent(id)}`, {
      method: 'DELETE', headers: { 'If-Match': `"${revision}"` }
    }),
    restoreNotebook: (id, revision) => request(`/notebooks/${encodeURIComponent(id)}/restore`, {
      method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({})
    }),
    listNotebookRecords: (notebookId, includeDeleted = false) =>
      request(`/notebooks/${encodeURIComponent(notebookId)}/records${includeDeleted ? '?include_deleted=true' : ''}`),
    createNotebookRecord: (notebookId, input, parentRevision) => {
      const body: JsonRecord = { title: input.title ?? '', content: input.content };
      if (input.assets) body.assets = input.assets.map(assetRefToWire);
      return request(`/notebooks/${encodeURIComponent(notebookId)}/records`, {
        method: 'POST',
        headers: { 'If-Match': `"${parentRevision}"` },
        ...jsonBody(body)
      });
    },
    updateNotebookRecord: (notebookId, recordId, input, revision) => {
      const body: JsonRecord = {};
      if (input.title !== undefined) body.title = input.title;
      if (input.content !== undefined) body.content = input.content;
      if (input.assets !== undefined) body.assets = input.assets.map(assetRefToWire);
      return request(`/notebooks/${encodeURIComponent(notebookId)}/records/${encodeURIComponent(recordId)}`, {
        method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody(body)
      });
    },
    deleteNotebookRecord: (notebookId, recordId, revision) => request(
      `/notebooks/${encodeURIComponent(notebookId)}/records/${encodeURIComponent(recordId)}`,
      { method: 'DELETE', headers: { 'If-Match': `"${revision}"` } }
    ),
    restoreNotebookRecord: (notebookId, recordId, revision) => request(
      `/notebooks/${encodeURIComponent(notebookId)}/records/${encodeURIComponent(recordId)}/restore`,
      { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({}) }
    ),
    listQuestions: (includeDeleted = false) => request(
      `/questions${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    createQuestion: (input) => {
      const body: JsonRecord = {
        prompt: input.prompt,
        referenceAnswer: input.referenceAnswer,
        explanation: input.explanation,
        masteryPathId: input.masteryPathId
      };
      if (input.assets) body.assets = input.assets.map(assetRefToWire);
      return request('/questions', { method: 'POST', ...jsonBody(body) });
    },
    updateQuestion: (id, input, revision) => request(`/questions/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'If-Match': `"${revision}"` },
      ...jsonBody(input)
    }),
    listQuestionAttempts: (id) => request(`/questions/${encodeURIComponent(id)}/attempts`),
    submitQuestionAttempt: (id, answer, revision) => request(
      `/questions/${encodeURIComponent(id)}/attempts`,
      {
        method: 'POST',
        headers: { 'If-Match': `"${revision}"` },
        ...jsonBody({ answer })
      }
    ),
    deleteQuestion: (id, revision) => request(`/questions/${encodeURIComponent(id)}`, {
      method: 'DELETE', headers: { 'If-Match': `"${revision}"` }
    }),
    restoreQuestion: (id, revision) => request(`/questions/${encodeURIComponent(id)}/restore`, {
      method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({})
    }),
    listMasteryPaths: (includeDeleted = false) => request(
      `/mastery-paths${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    createMasteryPath: (input) => request('/mastery-paths', { method: 'POST', ...jsonBody(input) }),
    updateMasteryPath: (id, input, revision) => request(`/mastery-paths/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'If-Match': `"${revision}"` },
      ...jsonBody(input)
    }),
    deleteMasteryPath: (id, revision) => request(`/mastery-paths/${encodeURIComponent(id)}`, {
      method: 'DELETE', headers: { 'If-Match': `"${revision}"` }
    }),
    restoreMasteryPath: (id, revision) => request(`/mastery-paths/${encodeURIComponent(id)}/restore`, {
      method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({})
    }),
    listMasteryGoals: (pathId, includeDeleted = false) => request(
      `/mastery-paths/${encodeURIComponent(pathId)}/goals${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    createMasteryGoal: (pathId, title, revision) => request(
      `/mastery-paths/${encodeURIComponent(pathId)}/goals`,
      { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({ title }) }
    ),
    updateMasteryGoal: (pathId, goalId, input, revision) => request(
      `/mastery-paths/${encodeURIComponent(pathId)}/goals/${encodeURIComponent(goalId)}`,
      { method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody(input) }
    ),
    deleteMasteryGoal: (pathId, goalId, revision) => request(
      `/mastery-paths/${encodeURIComponent(pathId)}/goals/${encodeURIComponent(goalId)}`,
      { method: 'DELETE', headers: { 'If-Match': `"${revision}"` } }
    ),
    restoreMasteryGoal: (pathId, goalId, revision) => request(
      `/mastery-paths/${encodeURIComponent(pathId)}/goals/${encodeURIComponent(goalId)}/restore`,
      { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({}) }
    ),

    listResearchQASessions: (includeDeleted = false) => request(
      `/research-qa-sessions${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    createResearchQASession: (input) => request('/research-qa-sessions', {
      method: 'POST', ...jsonBody(input)
    }),
    updateResearchQASession: (id, input, revision) => request(
      `/research-qa-sessions/${encodeURIComponent(id)}`,
      { method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody(input) }
    ),
    deleteResearchQASession: (id, revision) => request(
      `/research-qa-sessions/${encodeURIComponent(id)}`,
      { method: 'DELETE', headers: { 'If-Match': `"${revision}"` } }
    ),
    restoreResearchQASession: (id, revision) => request(
      `/research-qa-sessions/${encodeURIComponent(id)}/restore`,
      { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({}) }
    ),
    listResearchQAMessages: (sessionId, includeDeleted = false) => request(
      `/research-qa-sessions/${encodeURIComponent(sessionId)}/messages${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    createResearchQAMessage: (sessionId, input, sessionRevision) => request(
      `/research-qa-sessions/${encodeURIComponent(sessionId)}/messages`,
      {
        method: 'POST',
        headers: { 'If-Match': `"${sessionRevision}"` },
        ...jsonBody({
          role: input.role,
          content: input.content,
          sourceAnchors: (input.sourceAnchors ?? []).map(sourceAnchorToWire)
        })
      }
    ),
    updateResearchQAMessage: (sessionId, messageId, input, revision) => request(
      `/research-qa-sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}`,
      {
        method: 'PATCH', headers: { 'If-Match': `"${revision}"` },
        ...jsonBody({ content: input.content, sourceAnchors: (input.sourceAnchors ?? []).map(sourceAnchorToWire) })
      }
    ),
    deleteResearchQAMessage: (sessionId, messageId, revision) => request(
      `/research-qa-sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}`,
      { method: 'DELETE', headers: { 'If-Match': `"${revision}"` } }
    ),
    restoreResearchQAMessage: (sessionId, messageId, revision) => request(
      `/research-qa-sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/restore`,
      { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({}) }
    ),

    listPersonas: (includeDeleted = false) => request(
      `/personas${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    createPersona: (input) => request('/personas', { method: 'POST', ...jsonBody(input) }),
    updatePersona: (id, input, revision) => request(`/personas/${encodeURIComponent(id)}`, {
      method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody(input)
    }),
    deletePersona: (id, revision) => request(`/personas/${encodeURIComponent(id)}`, {
      method: 'DELETE', headers: { 'If-Match': `"${revision}"` }
    }),
    restorePersona: (id, revision) => request(`/personas/${encodeURIComponent(id)}/restore`, {
      method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({})
    }),
    listPersonaVersions: (id) => request(`/personas/${encodeURIComponent(id)}/versions`),
    listSkills: (includeDeleted = false) => request(
      `/skills${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    createSkill: (input) => request('/skills', { method: 'POST', ...jsonBody(input) }),
    updateSkill: (id, input, revision) => request(`/skills/${encodeURIComponent(id)}`, {
      method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody(input)
    }),
    deleteSkill: (id, revision) => request(`/skills/${encodeURIComponent(id)}`, {
      method: 'DELETE', headers: { 'If-Match': `"${revision}"` }
    }),
    restoreSkill: (id, revision) => request(`/skills/${encodeURIComponent(id)}/restore`, {
      method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({})
    }),
    listSkillVersions: (id) => request(`/skills/${encodeURIComponent(id)}/versions`),

    listBooks: (includeDeleted = false) => request(
      `/books${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    getBook: (id) => request(`/books/${encodeURIComponent(id)}`),
    createBook: (input) => request('/books', { method: 'POST', ...jsonBody(input) }),
    updateBook: (bookId, input, revision) => request(`/books/${encodeURIComponent(bookId)}`, {
      method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody(input)
    }),
    deleteBook: (bookId, revision) => request(`/books/${encodeURIComponent(bookId)}`, {
      method: 'DELETE', headers: { 'If-Match': `"${revision}"` }
    }),
    restoreBook: (bookId, revision) => request(`/books/${encodeURIComponent(bookId)}/restore`, {
      method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({})
    }),
    confirmBookProposal: (bookId, proposalId, revision) =>
      request(`/books/${encodeURIComponent(bookId)}/proposal/confirm`, {
        method: 'POST',
        headers: { 'If-Match': `"${revision}"` },
        ...jsonBody({ proposalId })
      }),
    confirmBookSpine: async (bookId, spineId, revision) =>
      normalizeJob(await request(`/books/${encodeURIComponent(bookId)}/spine/confirm`, {
        method: 'POST',
        headers: { 'If-Match': `"${revision}"` },
        ...jsonBody({ spineId })
      })),
    getJob: async (id) => normalizeJob(await request(`/jobs/${encodeURIComponent(id)}`)),
    waitForJob,
    cancelJob: async (id, etag) => normalizeJob(await request(`/jobs/${encodeURIComponent(id)}/cancel`, {
      method: 'POST', headers: { 'If-Match': etag }, ...jsonBody({})
    })),
    getBookPage: (bookId, pageId) =>
      request(`/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}`),
    getReadingProgress: (bookId) => request(`/books/${encodeURIComponent(bookId)}/progress`),
    updateReadingProgress: (bookId, input, revision) =>
      request(`/books/${encodeURIComponent(bookId)}/progress`, {
        method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody(input)
      }),
    insertBookBlock: (bookId, pageId, input, pageRevision) =>
      request(`/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks`, {
        method: 'POST',
        headers: { 'If-Match': `"${pageRevision}"` },
        ...jsonBody(input)
      }),
    updateBookBlock: (bookId, pageId, blockId, input, revision) =>
      request(
        `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks/${encodeURIComponent(blockId)}`,
        { method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody(input) }
      ),
    moveBookBlock: (bookId, pageId, blockId, direction, revision) =>
      request(
        `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks/${encodeURIComponent(blockId)}/move`,
        { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({ direction }) }
      ),
    regenerateBookBlock: async (bookId, pageId, blockId, revision, useAi = false) =>
      normalizeJob(await request(
        `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks/${encodeURIComponent(blockId)}/regenerate`,
        { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({ useAi }) }
      )),
    deleteBookBlock: (bookId, pageId, blockId, revision) =>
      request(
        `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks/${encodeURIComponent(blockId)}`,
        { method: 'DELETE', headers: { 'If-Match': `"${revision}"` } }
      ),
    listDeletedBookBlocks: (bookId, pageId) => request(
      `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks-trash`
    ),
    restoreBookBlock: (bookId, pageId, blockId, revision) => request(
      `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks/${encodeURIComponent(blockId)}/restore`,
      { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({}) }
    ),
    listBookQuizAttempts: (bookId, pageId, blockId) => request(
      `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks/${encodeURIComponent(blockId)}/quiz-attempts`
    ),
    answerBookQuiz: (bookId, pageId, blockId, answerIndex, revision) => request(
      `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks/${encodeURIComponent(blockId)}/quiz-attempts`,
      { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({ answerIndex }) }
    ),
    listBookFlashcardProgress: (bookId, pageId, blockId) => request(
      `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks/${encodeURIComponent(blockId)}/flashcard-progress`
    ),
    reviewBookFlashcard: (bookId, pageId, blockId, cardId, familiarity, revision) => request(
      `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/blocks/${encodeURIComponent(blockId)}/flashcard-progress`,
      { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({ cardId, familiarity }) }
    ),
    listBookPageNotes: (bookId, pageId, includeDeleted = false) => request(
      `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/notes${includeDeleted ? '?include_deleted=true' : ''}`
    ),
    createBookPageNote: (bookId, pageId, content, pageRevision) => request(
      `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/notes`,
      { method: 'POST', headers: { 'If-Match': `"${pageRevision}"` }, ...jsonBody({ content }) }
    ),
    updateBookPageNote: (noteId, content, revision) => request(
      `/book-page-notes/${encodeURIComponent(noteId)}`,
      { method: 'PATCH', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({ content }) }
    ),
    deleteBookPageNote: (noteId, revision) => request(
      `/book-page-notes/${encodeURIComponent(noteId)}`,
      { method: 'DELETE', headers: { 'If-Match': `"${revision}"` } }
    ),
    restoreBookPageNote: (noteId, revision) => request(
      `/book-page-notes/${encodeURIComponent(noteId)}/restore`,
      { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({}) }
    ),
    chatWithBookPage: async (bookId, pageId, message, sourceRefs = []) => {
      const queued = recordOf(await request(
        `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/chat`, {
        method: 'POST',
        ...jsonBody({ message, sourceRefs })
        }
      ), 'Page Chat 任务');
      if (!(typeof queued.kind === 'string' && typeof queued.status === 'string')) {
        return normalizePageChatMessage(queued);
      }
      const job = await waitForJob(stringValue(queued, 'id'));
      if (!job.resultId) throw new V2ApiError('Page Chat 任务没有返回结果', 502, 'missing_job_result', job);
      return normalizePageChatMessage(await request(
        `/page-chat-messages/${encodeURIComponent(job.resultId)}`
      ));
    },
    listBookPageChat: async (bookId, pageId, includeDeleted = false) => (
      await request<unknown[]>(
        `/books/${encodeURIComponent(bookId)}/pages/${encodeURIComponent(pageId)}/chat${toQuery({
          include_deleted: includeDeleted ? 'true' : undefined
        })}`
      )
    ).map(normalizePageChatMessage),
    deletePageChatMessage: (messageId, revision) => request(
      `/page-chat-messages/${encodeURIComponent(messageId)}`,
      { method: 'DELETE', headers: { 'If-Match': `"${revision}"` } }
    ),
    restorePageChatMessage: (messageId, revision) => request(
      `/page-chat-messages/${encodeURIComponent(messageId)}/restore`,
      { method: 'POST', headers: { 'If-Match': `"${revision}"` }, ...jsonBody({}) }
    )
  };
}

export const v2Api = createV2ApiClient();

export function jobEventsUrl(jobId: string, baseUrl = '/api/v1'): string {
  return `${baseUrl.replace(/\/$/, '')}/jobs/${encodeURIComponent(jobId)}/events${toQuery({})}`;
}
