export type ISODateTime = string;

export type WorkspaceAssetKind =
  | 'document'
  | 'knowledge_base'
  | 'notebook'
  | 'question'
  | 'book';

export interface WorkspaceSummary {
  id: string;
  name: string;
  description?: string;
  revision: number;
  assetCounts: Record<'entry' | WorkspaceAssetKind, number>;
  activityCount: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}

export interface WorkspaceAssetBinding {
  assetKind: WorkspaceAssetKind;
  assetId: string;
  workspaceIds: string[];
  etag: string;
}

export interface WorkspaceActivityItem {
  workspaceId: string;
  kind: 'entry' | WorkspaceAssetKind;
  entryKind?: string;
  id: string;
  title: string;
  revision: number;
  updatedAt: ISODateTime;
  href: string;
}

export type AssetKind =
  | 'entry'
  | 'document'
  | 'knowledge_source'
  | 'notebook_record'
  | 'question'
  | 'book_page';

export interface SourceAnchor {
  sourceId: string;
  sourceVersionId: string;
  page?: number;
  chunkId?: string;
  startOffset?: number;
  endOffset?: number;
  quoteHash: string;
}

export interface AssetRef {
  kind: AssetKind;
  id: string;
  title: string;
  version: string;
  fingerprint: string;
  anchor?: SourceAnchor;
}

export interface AssetVersionPreview {
  assetRef: AssetRef;
  title: string;
  content: string;
  contentFormat: 'markdown' | 'plain_text' | 'json';
  offset: number;
  limit: number;
  truncated: boolean;
  drifted: boolean;
  sourceDeleted: boolean;
}

export type JobStatus =
  | 'queued'
  | 'running'
  | 'waiting_user'
  | 'completed'
  | 'failed'
  | 'cancelled';

export interface Job {
  id: string;
  kind: string;
  status: JobStatus;
  progress: number;
  stage?: string;
  message?: string;
  error?: string;
  resultId?: string;
  payload?: Record<string, unknown>;
  result?: Record<string, unknown>;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
  etag?: string;
}

export interface Citation {
  id: string;
  label: string;
  excerpt?: string;
  /** Only verified when supplied by the local backend or an owning AssetRef. */
  sourceKind?: AssetKind;
  /** Explicit user-clickable external source; it is never fetched by the renderer. */
  externalUrl?: string;
  anchor: SourceAnchor;
}

export interface DocumentSummary {
  id: string;
  title: string;
  excerpt?: string;
  revisionId: string;
  revision: number;
  contentHash: string;
  /** Opaque validator returned by the local API and used with If-Match. */
  etag?: string;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
  workspaceIds?: string[];
}

export interface WritingDocument extends DocumentSummary {
  content: string;
  assets: AssetRef[];
  createdAt: ISODateTime;
}

export interface DocumentRevision {
  id: string;
  documentId: string;
  revision: number;
  title: string;
  content: string;
  contentHash: string;
  label?: string;
  createdAt: ISODateTime;
}

export type AIEditMode =
  | 'rewrite'
  | 'shorten'
  | 'expand'
  | 'continue'
  | 'polish'
  | 'custom';

export interface TextSelection {
  from: number;
  to: number;
  text: string;
}

export interface AIEditChangeBlock {
  /** Opaque, server-derived decision key. Clients never submit replacement text. */
  id: string;
  from: number;
  to: number;
  originalText: string;
  replacement: string;
  citationIds: string[];
}

export interface AIEditRequest {
  documentId: string;
  baseRevisionId: string;
  baseHash: string;
  selection: TextSelection;
  mode: AIEditMode;
  instruction?: string;
  knowledgeBaseIds: string[];
  useWeb: boolean;
  modelProfileId: string;
  /**
   * Explicit replacement used by the current persistence-only backend.
   * Model-backed callers normally omit it and let POST /ai-edits generate the
   * proposal. It is never synthesized from the selected text.
   */
  replacement?: string;
  citations?: Citation[];
}

export interface AIEditProposal {
  id: string;
  documentId: string;
  status: 'proposed' | 'accepted' | 'rejected' | 'stale' | 'undone';
  mode: AIEditMode;
  baseRevisionId: string;
  baseHash: string;
  selection: TextSelection;
  replacement: string;
  changeBlocks: AIEditChangeBlock[];
  citations: Citation[];
  trace?: string[];
  createdAt: ISODateTime;
  etag?: string;
  demo?: boolean;
}

export interface ModelProfile {
  id: string;
  name: string;
  provider: string;
  model: string;
  ready: boolean;
  etag: string;
  connectionStatus: ProviderConnectionStatus;
  baseUrl?: string;
  embeddingModel?: string;
  enabled?: boolean;
  secretConfigured?: boolean;
  secretSource?: string;
  createdAt?: ISODateTime;
  updatedAt?: ISODateTime;
  lastProbe?: ProviderProbeResult;
}

export interface ModelProfileInput {
  name: string;
  provider: string;
  baseUrl: string;
  model: string;
  embeddingModel: string;
  enabled: boolean;
}

export interface ModelProfileSecretStatus {
  configured: boolean;
  source: string;
  etag?: string;
}

export type ProviderConnectionStatus =
  | 'ready'
  | 'configured'
  | 'disabled'
  | 'not_configured'
  | 'needs_key'
  | 'unreachable'
  | 'authentication_failed'
  | 'model_missing'
  | 'invalid_response'
  | 'redirect_refused'
  | 'http_error'
  | 'unverified'
  | 'not_installed';

export interface ProviderProbeResult {
  profileId: string;
  status: ProviderConnectionStatus;
  configured: boolean;
  reachable: boolean;
  chatStatus: ProviderConnectionStatus;
  embeddingStatus: ProviderConnectionStatus;
  embeddingConfigured: boolean;
  checkedAt: ISODateTime;
  latencyMs: number;
  detail: string;
  httpStatus?: number;
  etag: string;
}

export interface WebSearchProbeResult {
  status: ProviderConnectionStatus;
  reachable: boolean;
  checkedAt: ISODateTime;
  latencyMs: number;
  detail: string;
  httpStatus?: number;
}

export interface WebSearchConfig {
  provider: 'tavily' | 'searxng';
  baseUrl: string;
  enabled: boolean;
  revision: number;
  updatedAt?: ISODateTime;
  secretConfigured: boolean;
  secretSource: string;
  status: ProviderConnectionStatus;
  ready: boolean;
  etag: string;
  lastProbe?: WebSearchProbeResult;
}

export type CapabilityStatus =
  | 'ready'
  | 'configured'
  | 'needs_key'
  | 'unreachable'
  | 'not_installed'
  | 'disabled';

export interface Capability {
  id: string;
  name: string;
  category: 'runtime' | 'model' | 'embedding' | 'retrieval' | 'parser' | 'web';
  status: CapabilityStatus;
  detail?: string;
}

export interface KnowledgeBase {
  id: string;
  name: string;
  description?: string;
  sourceCount: number;
  activeIndexVersionId?: string;
  status: 'empty' | 'ready' | 'indexing' | 'error';
  revision: number;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
  workspaceIds?: string[];
}

export interface KnowledgeSource {
  id: string;
  knowledgeBaseId: string;
  /** Safe POSIX-style metadata path; it is never resolved against the local filesystem. */
  logicalPath?: string;
  /** Backward-compatible path field returned by older and current servers. */
  filename: string;
  mediaType: string;
  size: number;
  versionId: string;
  fingerprint: string;
  status: 'uploaded' | 'parsing' | 'ready' | 'error';
  pageCount?: number;
  error?: string;
  jobId?: string;
  revision: number;
  createdAt?: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}

export interface KnowledgeSourcePreview {
  sourceId: string;
  sourceVersionId: string;
  knowledgeBaseId: string;
  versionNumber: number;
  filename: string;
  mediaType: string;
  fingerprint: string;
  textHash: string;
  page?: number;
  pageCount?: number;
  offset: number;
  limit: number;
  truncated: boolean;
  text: string;
  isCurrent: boolean;
  sourceDeleted: boolean;
}

export interface IndexVersion {
  id: string;
  knowledgeBaseId: string;
  engine: string;
  version: number;
  status: 'building' | 'ready' | 'active' | 'failed' | 'archived';
  documentCount: number;
  chunkCount: number;
  error?: string;
  createdAt: ISODateTime;
}

export interface Notebook {
  id: string;
  title: string;
  description?: string;
  recordCount: number;
  revision: number;
  createdAt?: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
  workspaceIds?: string[];
}

export interface NotebookRecord {
  id: string;
  notebookId: string;
  title: string;
  content: string;
  assets: AssetRef[];
  revision: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}

export interface Question {
  id: string;
  prompt: string;
  answer?: string;
  referenceAnswer?: string;
  explanation?: string;
  favorite: boolean;
  wrong: boolean;
  reviewAt?: ISODateTime;
  masteryPathId?: string;
  intervalDays: number;
  correctStreak: number;
  attemptCount: number;
  lastAnsweredAt?: ISODateTime;
  lastOutcome?: 'correct' | 'incorrect' | 'ungraded';
  assets: AssetRef[];
  revision: number;
  createdAt?: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
  workspaceIds?: string[];
}

export interface QuestionAttempt {
  id: string;
  questionId: string;
  answer: string;
  outcome: 'correct' | 'incorrect' | 'ungraded';
  score?: number;
  gradingMethod: 'local_token_overlap_v1' | 'local_no_reference';
  gradingExplanation: string;
  matchedTokens: number;
  referenceTokens: number;
  createdAt: ISODateTime;
}

export type MasteryStep =
  | 'diagnosis'
  | 'explanation'
  | 'feynman_check'
  | 'practice'
  | 'error_diagnosis'
  | 'review'
  | 'completed';

export interface MasteryPath {
  id: string;
  title: string;
  step: MasteryStep;
  progress: number;
  dueReviewCount: number;
  unansweredCount: number;
  goalCount: number;
  masteredGoalCount: number;
  nextAction?: {
    kind: 'unanswered_question' | 'due_review' | 'unmastered_goal' | 'completed';
    id?: string;
    title: string;
    dueAt?: ISODateTime;
  };
  revision: number;
  createdAt?: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}

export interface MasteryGoal {
  id: string;
  masteryPathId: string;
  title: string;
  position: number;
  mastered: boolean;
  revision: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}

export interface ResearchQASession {
  id: string;
  title: string;
  messageCount: number;
  revision: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}

export interface ResearchQAMessage {
  id: string;
  sessionId: string;
  role: 'user' | 'note' | 'assistant';
  content: string;
  sourceAnchors: SourceAnchor[];
  revision: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}

export interface Persona {
  id: string;
  name: string;
  description?: string;
  instructions: string;
  active: boolean;
  revision: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}

export interface PersonaVersion {
  id: string;
  personaId: string;
  revision: number;
  name: string;
  description: string;
  instructions: string;
  createdAt: ISODateTime;
}

export interface ResearchSkill {
  id: string;
  name: string;
  description?: string;
  content: string;
  version: string;
  enabled: boolean;
  revision: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}

export interface ResearchSkillVersion {
  id: string;
  skillId: string;
  revision: number;
  name: string;
  description: string;
  content: string;
  version: string;
  createdAt: ISODateTime;
}

export type BookStatus =
  | 'draft'
  | 'proposal_ready'
  | 'spine_ready'
  | 'compiling'
  | 'ready'
  | 'partial'
  | 'error'
  | 'archived';

export interface BookSummary {
  id: string;
  title: string;
  status: BookStatus;
  pageCount: number;
  progress: number;
  revision: number;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
  workspaceIds?: string[];
}

export interface BookProposal {
  id: string;
  bookId: string;
  title: string;
  audience: string;
  goal: string;
  scope: string[];
  sourceRefs: AssetRef[];
  revision: number;
  contentHash: string;
  confirmedAt?: ISODateTime;
}

export interface BookSpineChapter {
  id: string;
  title: string;
  summary?: string;
  pageTitles: string[];
}

export interface BookSpine {
  id: string;
  bookId: string;
  chapters: BookSpineChapter[];
  revision: number;
  contentHash: string;
  confirmedAt?: ISODateTime;
}

export type BookBlockType =
  | 'text'
  | 'heading'
  | 'callout'
  | 'formula'
  | 'code'
  | 'image'
  | 'mermaid'
  | 'quiz'
  | 'flashcard'
  | 'timeline'
  | 'deep_reading'
  | 'user_note';

export interface BookBlock {
  id: string;
  type: BookBlockType;
  content: string;
  metadata?: Record<string, unknown>;
  sourceAnchors: SourceAnchor[];
  contentHash: string;
  revision: number;
  position?: number;
  deletedAt?: ISODateTime;
  status?: 'ready' | 'generating' | 'error';
  error?: string;
}

export interface BookPage {
  id: string;
  bookId: string;
  chapterId: string;
  title: string;
  position: number;
  blocks: BookBlock[];
  status: 'pending' | 'generating' | 'ready' | 'partial' | 'error';
  sourceDriftCount: number;
  contentHash: string;
  revision: number;
  notes: BookPageNote[];
}

export interface BookChapter {
  id: string;
  title: string;
  position: number;
  contentHash: string;
  revision: number;
  pages: Array<Pick<BookPage, 'id' | 'title' | 'position' | 'status'>>;
}

export interface Book extends BookSummary {
  audience: string;
  goal: string;
  contentHash: string;
  sourceRefs: AssetRef[];
  proposal?: BookProposal;
  spine?: BookSpine;
  chapters: BookChapter[];
}

export interface ReadingProgress {
  bookId: string;
  currentPageId?: string;
  visitedPageIds: string[];
  bookmarkedPageIds: string[];
  weakChapterIds: string[];
  score?: number;
  contentHash: string;
  revision: number;
  updatedAt: ISODateTime;
}

export interface BookQuizAttempt {
  id: string;
  blockId: string;
  answerIndex: number;
  answer: string;
  correct: boolean;
  score: number;
  feedback: string;
  contentHash: string;
  revision: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
}

export interface BookFlashcardProgress {
  id: string;
  blockId: string;
  cardId: string;
  familiarity: number;
  intervalDays: number;
  dueAt: ISODateTime;
  lastReviewedAt: ISODateTime;
  contentHash: string;
  revision: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
}

export interface BookPageNote {
  id: string;
  bookId: string;
  pageId: string;
  content: string;
  contentHash: string;
  revision: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}

export interface PageChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  citations: Citation[];
  contentHash: string;
  revision: number;
  createdAt: ISODateTime;
  updatedAt: ISODateTime;
  deletedAt?: ISODateTime;
}
