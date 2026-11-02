"""Pydantic request schemas used to generate a stable OpenAPI contract."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, RootModel, model_validator

from .book_repository import normalize_typed_block


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    description: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = None


WorkspaceAssetKind = Literal[
    "document",
    "knowledge_base",
    "notebook",
    "question",
    "book",
]


class WorkspaceAssetBindingUpdate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    workspace_ids: list[str] = Field(
        default_factory=list,
        max_length=100,
        validation_alias=AliasChoices("workspaceIds", "workspace_ids"),
    )


class WorkspaceAssetBindingRecord(BaseModel):
    assetKind: WorkspaceAssetKind
    assetId: str
    workspaceIds: list[str]
    etag: str


class WorkspaceActivityItem(BaseModel):
    workspaceId: str
    kind: Literal[
        "entry",
        "document",
        "knowledge_base",
        "notebook",
        "question",
        "book",
    ]
    entryKind: str | None = None
    id: str
    title: str
    revision: int = Field(ge=0)
    updatedAt: str
    href: str


class EntryCreate(BaseModel):
    workspace_id: str | None = None
    kind: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=500)
    content: dict[str, Any] = Field(default_factory=dict)


class EntryUpdate(BaseModel):
    workspace_id: str | None = None
    kind: str | None = Field(default=None, min_length=1, max_length=80)
    title: str | None = Field(default=None, min_length=1, max_length=500)
    content: dict[str, Any] | None = None

    def changes(self) -> dict[str, Any]:
        """Keep omitted workspace_id distinct from an explicit null/unbind."""
        return self.model_dump(exclude_unset=True)


AssetKindInput = Literal[
    "entry",
    "document",
    "knowledge_source",
    "notebook_record",
    "question",
    "book_page",
]


class SourceAnchorInput(BaseModel):
    """Strict wire representation; repository resolution establishes authority."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    source_id: str = Field(
        min_length=1,
        max_length=500,
        validation_alias=AliasChoices("sourceId", "source_id"),
    )
    source_version_id: str = Field(
        min_length=1,
        max_length=500,
        validation_alias=AliasChoices("sourceVersionId", "source_version_id"),
    )
    page: int | None = Field(default=None, ge=1)
    chunk_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=500,
        validation_alias=AliasChoices("chunkId", "chunk_id"),
    )
    start_offset: int | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("startOffset", "start_offset"),
    )
    end_offset: int | None = Field(
        default=None,
        ge=0,
        validation_alias=AliasChoices("endOffset", "end_offset"),
    )
    quote_hash: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        validation_alias=AliasChoices("quoteHash", "quote_hash"),
    )

    @model_validator(mode="after")
    def validate_location(self) -> "SourceAnchorInput":
        has_start = self.start_offset is not None
        has_end = self.end_offset is not None
        if has_start != has_end:
            raise ValueError("startOffset and endOffset must be supplied together")
        if self.start_offset is not None and self.end_offset is not None:
            if self.end_offset <= self.start_offset:
                raise ValueError("endOffset must be greater than startOffset")
        if self.page is not None and has_start:
            raise ValueError("page and text offsets are mutually exclusive")
        return self

    def to_domain(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "sourceId": self.source_id.strip(),
            "sourceVersionId": self.source_version_id.strip(),
            "quoteHash": self.quote_hash,
        }
        if self.page is not None:
            value["page"] = self.page
        if self.chunk_id is not None:
            value["chunkId"] = self.chunk_id.strip()
        if self.start_offset is not None:
            value["startOffset"] = self.start_offset
            value["endOffset"] = self.end_offset
        return value


class AssetRefInput(BaseModel):
    """Strict AssetRef plus one read-only legacy-import compatibility extension."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    kind: AssetKindInput
    id: str = Field(min_length=1, max_length=500)
    title: str = Field(min_length=1, max_length=2000)
    version: str = Field(min_length=1, max_length=500)
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    anchor: SourceAnchorInput | None = None
    # Old cutovers stored an audit-only extension beside the AssetRef. It is
    # accepted so those records can round-trip, but repository
    # canonicalization never trusts a client-supplied value.
    legacy_import: dict[str, Any] | None = Field(
        default=None,
        validation_alias=AliasChoices("legacyImport", "legacy_import"),
    )

    @model_validator(mode="after")
    def validate_anchor_owner(self) -> "AssetRefInput":
        if self.anchor is not None and self.anchor.source_id.strip() != self.id.strip():
            raise ValueError("AssetRef anchor must belong to the same source id")
        return self

    def to_domain(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "kind": self.kind,
            "id": self.id.strip(),
            "title": self.title.strip(),
            "version": self.version.strip(),
            "fingerprint": self.fingerprint,
        }
        if self.anchor is not None:
            value["anchor"] = self.anchor.to_domain()
        if self.legacy_import is not None:
            value["legacyImport"] = self.legacy_import
        return value


class SourceAnchorRecord(BaseModel):
    """Canonical source anchor returned after repository verification."""

    sourceId: str
    sourceVersionId: str
    page: int | None = Field(default=None, ge=1)
    chunkId: str | None = None
    startOffset: int | None = Field(default=None, ge=0)
    endOffset: int | None = Field(default=None, ge=0)
    quoteHash: str = Field(pattern=r"^[0-9a-f]{64}$")


class AssetRefRecord(BaseModel):
    """Canonical immutable AssetRef returned by the local authority."""

    kind: AssetKindInput
    id: str
    title: str
    version: str
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    anchor: SourceAnchorRecord


class AssetVersionPreview(BaseModel):
    """Bounded content from one exact immutable AssetRef."""

    assetRef: AssetRefRecord
    title: str
    content: str
    contentFormat: Literal["markdown", "plain_text", "json"]
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=12_000)
    truncated: bool
    drifted: bool
    sourceDeleted: bool


class DocumentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    content: str = ""
    assets: list[AssetRefInput] = Field(default_factory=list, max_length=50)


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    content: str | None = None
    assets: list[AssetRefInput] | None = Field(default=None, max_length=50)
    label: str | None = Field(default=None, max_length=240)


class Selection(BaseModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    text: str


class AIProposalCreate(BaseModel):
    base_revision_id: str
    base_hash: str
    selection: Selection
    mode: Literal["rewrite", "shorten", "expand", "continue", "polish", "custom"]
    replacement: str
    instruction: str = ""
    citations: list[dict[str, Any]] = Field(default_factory=list)


class AIProposalAccept(BaseModel):
    """Atomic review decision over server-derived proposal change blocks."""

    model_config = ConfigDict(populate_by_name=True)
    change_ids: list[str] | None = Field(
        default=None,
        validation_alias=AliasChoices("changeIds", "change_ids"),
    )


class JobCreate(BaseModel):
    kind: str = Field(min_length=1, max_length=120)
    payload: dict[str, Any] = Field(default_factory=dict)


class JobUpdate(BaseModel):
    status: Literal["queued", "running", "waiting_user", "completed", "failed", "cancelled"]
    progress: float | None = Field(default=None, ge=0, le=1)
    result: dict[str, Any] | None = None
    error: str | None = None


class MigrationPayload(BaseModel):
    snapshot: dict[str, Any]


class BackupRestoreSchedule(BaseModel):
    """Require an exact visible filename before staging a destructive restore."""

    model_config = ConfigDict(populate_by_name=True)
    confirm_filename: str = Field(
        min_length=1,
        max_length=255,
        validation_alias=AliasChoices("confirmFilename", "confirm_filename"),
    )


class TrashPurgeConfirm(BaseModel):
    """Require an exact visible phrase before irreversible physical deletion."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")
    confirm_phrase: Literal["永久清空回收站"] = Field(
        validation_alias=AliasChoices("confirmPhrase", "confirm_phrase"),
    )


class LegacyWritingMigrationPayload(BaseModel):
    export_data: dict[str, Any] = Field(
        validation_alias=AliasChoices("export", "exportData", "source")
    )


class ModelSecretWrite(BaseModel):
    api_key: str = Field(
        default="", max_length=8192,
        validation_alias=AliasChoices("api_key", "apiKey", "secret"),
    )


class ModelProfilePut(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    provider: str = Field(min_length=1, max_length=80)
    base_url: str = Field(default="", validation_alias=AliasChoices("base_url", "baseUrl"))
    model: str = ""
    embedding_model: str = Field(default="", validation_alias=AliasChoices("embedding_model", "embeddingModel"))
    enabled: bool = True


class WebSearchConfigPut(BaseModel):
    provider: Literal["tavily", "searxng"]
    base_url: str = Field(validation_alias=AliasChoices("base_url", "baseUrl"))
    enabled: bool = False


class PreferredSelection(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    start: int = Field(ge=0, validation_alias=AliasChoices("from", "start"))
    end: int = Field(ge=0, validation_alias=AliasChoices("to", "end"))
    text: str


class AIEditRequest(BaseModel):
    document_id: str = Field(validation_alias=AliasChoices("documentId", "document_id"))
    base_revision_id: str = Field(validation_alias=AliasChoices("baseRevisionId", "base_revision_id"))
    base_hash: str = Field(validation_alias=AliasChoices("baseHash", "base_hash"))
    selection: PreferredSelection
    mode: Literal["rewrite", "shorten", "expand", "continue", "polish", "custom"]
    instruction: str = ""
    knowledge_base_ids: list[str] = Field(
        default_factory=list, validation_alias=AliasChoices("knowledgeBaseIds", "knowledge_base_ids")
    )
    use_web: bool = Field(default=False, validation_alias=AliasChoices("useWeb", "use_web"))
    model_profile_id: str = Field(validation_alias=AliasChoices("modelProfileId", "model_profile_id"))


class KnowledgeBaseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    description: str = ""


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = None


class KnowledgeSourceRecord(BaseModel):
    """Current state of a source whose path is logical and never a filesystem target."""

    id: str
    knowledgeBaseId: str
    filename: str
    logicalPath: str
    mediaType: str
    size: int = Field(ge=0)
    versionId: str
    fingerprint: str
    status: Literal["uploaded", "parsing", "ready", "error"]
    pageCount: int | None = Field(default=None, ge=1)
    error: str | None = None
    jobId: str | None = None
    revision: int = Field(ge=0)
    createdAt: str | None = None
    updatedAt: str
    deletedAt: str | None = None


class KnowledgeSourcePreview(BaseModel):
    """Bounded text from one exact immutable knowledge-source version."""

    sourceId: str
    sourceVersionId: str
    knowledgeBaseId: str
    versionNumber: int = Field(ge=1)
    filename: str
    mediaType: str
    fingerprint: str
    textHash: str
    page: int | None = Field(default=None, ge=1)
    pageCount: int | None = Field(default=None, ge=1)
    offset: int = Field(ge=0)
    limit: int = Field(ge=1, le=12_000)
    truncated: bool
    text: str
    isCurrent: bool
    sourceDeleted: bool


class IndexBuild(BaseModel):
    engine: str = "bm25"


class NotebookCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    description: str = ""


class NotebookUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = None


class NotebookRecordCreate(BaseModel):
    title: str = ""
    content: str = Field(min_length=1)
    assets: list[AssetRefInput] = Field(default_factory=list, max_length=50)


class NotebookRecordUpdate(BaseModel):
    title: str | None = None
    content: str | None = Field(default=None, min_length=1)
    assets: list[AssetRefInput] | None = Field(default=None, max_length=50)


class QuestionCreate(BaseModel):
    prompt: str = Field(min_length=1)
    answer: str = ""
    reference_answer: str = Field(default="", validation_alias=AliasChoices("referenceAnswer", "reference_answer"))
    explanation: str = ""
    review_at: str | None = Field(default=None, validation_alias=AliasChoices("reviewAt", "review_at"))
    mastery_path_id: str | None = Field(
        default=None, validation_alias=AliasChoices("masteryPathId", "mastery_path_id")
    )
    assets: list[AssetRefInput] = Field(default_factory=list, max_length=50)


class QuestionUpdate(BaseModel):
    answer: str | None = None
    reference_answer: str | None = Field(
        default=None,
        validation_alias=AliasChoices("referenceAnswer", "reference_answer"),
    )
    explanation: str | None = None
    favorite: bool | None = None
    wrong: bool | None = None
    review_at: str | None = Field(
        default=None,
        validation_alias=AliasChoices("reviewAt", "review_at"),
    )
    mastery_path_id: str | None = Field(
        default=None, validation_alias=AliasChoices("masteryPathId", "mastery_path_id")
    )

    def changes(self) -> dict[str, Any]:
        """Preserve the difference between an omitted field and an explicit null.

        In particular, ``reviewAt: null`` clears a scheduled review while an
        omitted ``reviewAt`` leaves it unchanged.
        """
        return self.model_dump(exclude_unset=True)

    @model_validator(mode="after")
    def flags_must_not_be_null(self) -> "QuestionUpdate":
        for field in ("favorite", "wrong"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class MasteryPathCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    step: Literal["diagnosis", "explanation", "feynman_check", "practice", "error_diagnosis", "review", "completed"] = "diagnosis"


class MasteryPathUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    step: Literal["diagnosis", "explanation", "feynman_check", "practice", "error_diagnosis", "review", "completed"] | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)

    @model_validator(mode="after")
    def values_must_not_be_null(self) -> "MasteryPathUpdate":
        for field in ("title", "step"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class QuestionAttemptCreate(BaseModel):
    answer: str = Field(min_length=1, max_length=12000)


class MasteryGoalCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)


class MasteryGoalUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    mastered: bool | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)

    @model_validator(mode="after")
    def values_must_not_be_null(self) -> "MasteryGoalUpdate":
        for field in ("title", "mastered"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class ResearchQASessionCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)


class ResearchQASessionUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=500)


class ResearchQAMessageCreate(BaseModel):
    role: Literal["user", "note"]
    content: str = Field(min_length=1, max_length=12000)
    source_anchors: list[SourceAnchorInput] = Field(
        default_factory=list,
        max_length=50,
        validation_alias=AliasChoices("sourceAnchors", "source_anchors"),
    )


class ResearchQAMessageUpdate(BaseModel):
    content: str = Field(min_length=1, max_length=12000)
    source_anchors: list[SourceAnchorInput] = Field(
        default_factory=list,
        max_length=50,
        validation_alias=AliasChoices("sourceAnchors", "source_anchors"),
    )


class PersonaCreate(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    description: str = Field(default="", max_length=4000)
    instructions: str = Field(default="", max_length=32000)


class PersonaUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=4000)
    instructions: str | None = Field(default=None, max_length=32000)
    active: bool | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)

    @model_validator(mode="after")
    def values_must_not_be_null(self) -> "PersonaUpdate":
        for field in ("name", "description", "instructions", "active"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class ResearchSkillCreate(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    description: str = Field(default="", max_length=4000)
    content: str = Field(default="", max_length=64000)
    version: str = Field(default="1.0.0", min_length=1, max_length=80)
    enabled: bool = True


class ResearchSkillUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=4000)
    content: str | None = Field(default=None, max_length=64000)
    version: str | None = Field(default=None, min_length=1, max_length=80)
    enabled: bool | None = None

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)

    @model_validator(mode="after")
    def values_must_not_be_null(self) -> "ResearchSkillUpdate":
        for field in ("name", "description", "content", "version", "enabled"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class BookCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    audience: str = Field(min_length=1, max_length=500)
    goal: str = Field(min_length=1)
    source_refs: list[AssetRefInput] = Field(
        min_length=1,
        max_length=50,
        validation_alias=AliasChoices("sourceRefs", "source_refs"),
    )


class BookUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    audience: str | None = Field(default=None, min_length=1, max_length=500)
    goal: str | None = Field(default=None, min_length=1, max_length=12000)


class ProposalConfirm(BaseModel):
    proposal_id: str = Field(validation_alias=AliasChoices("proposalId", "proposal_id"))


class SpineConfirm(BaseModel):
    spine_id: str = Field(validation_alias=AliasChoices("spineId", "spine_id"))


class _StrictMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HeadingMetadata(_StrictMetadata):
    level: int = Field(default=2, ge=1, le=6)


class CalloutMetadata(_StrictMetadata):
    variant: Literal["info", "warning", "success", "danger"] = "info"
    title: str = Field(default="提示", max_length=200)


class FormulaMetadata(_StrictMetadata):
    displayMode: bool = True


class CodeMetadata(_StrictMetadata):
    language: str = Field(default="text", pattern=r"^[a-zA-Z0-9_+.#-]{1,40}$")
    caption: str = Field(default="", max_length=500)


class ImageMetadata(_StrictMetadata):
    alt: str = Field(min_length=1, max_length=500)
    caption: str = Field(default="", max_length=2000)


class MermaidMetadata(_StrictMetadata):
    diagramKind: str = Field(default="flowchart", max_length=40)


class QuizMetadata(_StrictMetadata):
    options: list[str] = Field(min_length=2, max_length=8)
    correctIndex: int = Field(ge=0)
    explanation: str = Field(default="", max_length=4000)


class FlashcardItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=120)
    front: str = Field(min_length=1, max_length=2000)
    back: str = Field(min_length=1, max_length=6000)


class FlashcardMetadata(_StrictMetadata):
    cards: list[FlashcardItem] = Field(min_length=1, max_length=30)


class TimelineEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=4000)


class TimelineMetadata(_StrictMetadata):
    events: list[TimelineEvent] = Field(min_length=1, max_length=50)


class DeepReadingMetadata(_StrictMetadata):
    recommendedReason: str = Field(default="", max_length=1000)


class _TypedBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(default="", max_length=64000)
    after_id: str | None = Field(
        default=None, validation_alias=AliasChoices("afterId", "after_id")
    )


class TextBlock(_TypedBlock):
    type: Literal["text"]
    metadata: _StrictMetadata = Field(default_factory=_StrictMetadata)


class HeadingBlock(_TypedBlock):
    type: Literal["heading"]
    content: str = Field(min_length=1, max_length=500)
    metadata: HeadingMetadata = Field(default_factory=HeadingMetadata)


class CalloutBlock(_TypedBlock):
    type: Literal["callout"]
    metadata: CalloutMetadata = Field(default_factory=CalloutMetadata)


class FormulaBlock(_TypedBlock):
    type: Literal["formula"]
    content: str = Field(min_length=1, max_length=8000)
    metadata: FormulaMetadata = Field(default_factory=FormulaMetadata)


class CodeBlock(_TypedBlock):
    type: Literal["code"]
    metadata: CodeMetadata = Field(default_factory=CodeMetadata)


class ImageBlock(_TypedBlock):
    type: Literal["image"]
    content: str = Field(min_length=1, max_length=64000)
    metadata: ImageMetadata


class MermaidBlock(_TypedBlock):
    type: Literal["mermaid"]
    content: str = Field(min_length=1, max_length=20000)
    metadata: MermaidMetadata = Field(default_factory=MermaidMetadata)


class QuizBlock(_TypedBlock):
    type: Literal["quiz"]
    content: str = Field(min_length=1, max_length=4000)
    metadata: QuizMetadata


class FlashcardBlock(_TypedBlock):
    type: Literal["flashcard"]
    metadata: FlashcardMetadata


class TimelineBlock(_TypedBlock):
    type: Literal["timeline"]
    metadata: TimelineMetadata


class DeepReadingBlock(_TypedBlock):
    type: Literal["deep_reading"]
    metadata: DeepReadingMetadata = Field(default_factory=DeepReadingMetadata)


class UserNoteBlock(_TypedBlock):
    type: Literal["user_note"]
    metadata: _StrictMetadata = Field(default_factory=_StrictMetadata)


BookBlockPayload = Annotated[
    Union[
        TextBlock, HeadingBlock, CalloutBlock, FormulaBlock, CodeBlock, ImageBlock,
        MermaidBlock, QuizBlock, FlashcardBlock, TimelineBlock, DeepReadingBlock,
        UserNoteBlock,
    ],
    Field(discriminator="type"),
]


class BookBlockCreate(RootModel[BookBlockPayload]):
    @property
    def block_type(self) -> str:
        return self.root.type

    @property
    def after_id(self) -> str | None:
        return self.root.after_id

    @property
    def content(self) -> str:
        return self.root.content

    @property
    def metadata(self) -> dict[str, Any]:
        return self.root.metadata.model_dump()

    @model_validator(mode="after")
    def validate_typed_payload(self) -> "BookBlockCreate":
        normalize_typed_block(self.block_type, self.content, self.metadata)
        return self


class BookBlockUpdate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    block_type: str | None = Field(default=None, alias="type")
    content: str | None = None
    metadata: dict[str, Any] | None = None
    source_anchors: list[SourceAnchorInput] | None = Field(
        default=None,
        max_length=50,
        validation_alias=AliasChoices("sourceAnchors", "source_anchors"),
    )


class BookBlockRegenerate(BaseModel):
    use_ai: bool = Field(default=False, validation_alias=AliasChoices("useAi", "use_ai"))


class BlockMove(BaseModel):
    direction: Literal["up", "down"]


class ReadingProgressUpdate(BaseModel):
    current_page_id: str | None = Field(default=None, validation_alias=AliasChoices("currentPageId", "current_page_id"))
    visited_page_ids: list[str] | None = Field(default=None, validation_alias=AliasChoices("visitedPageIds", "visited_page_ids"))
    bookmarked_page_ids: list[str] | None = Field(default=None, validation_alias=AliasChoices("bookmarkedPageIds", "bookmarked_page_ids"))
    weak_chapter_ids: list[str] | None = Field(default=None, validation_alias=AliasChoices("weakChapterIds", "weak_chapter_ids"))
    score: float | None = Field(default=None, ge=0, le=1)

    def changes(self) -> dict[str, Any]:
        mapping = {
            "current_page_id": "currentPageId", "visited_page_ids": "visitedPageIds",
            "bookmarked_page_ids": "bookmarkedPageIds", "weak_chapter_ids": "weakChapterIds",
            "score": "score",
        }
        return {mapping[key]: value for key, value in self.model_dump(exclude_unset=True).items()}


class PageChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=12000)
    source_refs: list[AssetRefInput] = Field(
        default_factory=list,
        max_length=20,
        validation_alias=AliasChoices("sourceRefs", "source_refs"),
    )


class BookQuizAnswer(BaseModel):
    answer_index: int = Field(ge=0, validation_alias=AliasChoices("answerIndex", "answer_index"))


class BookFlashcardReview(BaseModel):
    card_id: str = Field(min_length=1, max_length=120, validation_alias=AliasChoices("cardId", "card_id"))
    familiarity: int = Field(ge=0, le=5)


class BookPageNoteWrite(BaseModel):
    content: str = Field(min_length=1, max_length=64000)
