"""Immutable pre-Alembic-to-v6 schema normalizer for revision 20260722_01.

Keep this module immutable when adding a later schema. Add a new Alembic
revision and a new versioned schema module instead; old installations and
clean restores must always replay the same v6 baseline semantics.
"""

from __future__ import annotations

from contextlib import nullcontext
import hashlib
import json
import re
import sqlite3
from typing import Iterator


SCHEMA_VERSION_V6 = 6
SCHEMA_VERSION = SCHEMA_VERSION_V6

SCHEMA_V6 = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    legacy_id TEXT UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS entries (
    id TEXT PRIMARY KEY,
    legacy_id TEXT,
    workspace_id TEXT REFERENCES workspaces(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    content_json TEXT NOT NULL DEFAULT '{}',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS entries_workspace_idx ON entries(workspace_id, updated_at);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    current_revision_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS document_revisions (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    revision_number INTEGER NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    label TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(document_id, revision_number)
);

CREATE TABLE IF NOT EXISTS ai_proposals (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    base_revision_id TEXT NOT NULL,
    base_hash TEXT NOT NULL,
    mode TEXT NOT NULL,
    instruction TEXT NOT NULL DEFAULT '',
    selection_start INTEGER NOT NULL,
    selection_end INTEGER NOT NULL,
    original_text TEXT NOT NULL,
    replacement TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]',
    job_id TEXT UNIQUE REFERENCES jobs(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS proposals_document_idx ON ai_proposals(document_id, created_at);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT,
    error TEXT,
    progress REAL NOT NULL DEFAULT 0,
    stage TEXT NOT NULL DEFAULT 'queued',
    message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_profiles (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    provider TEXT NOT NULL,
    base_url TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    embedding_model TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS migration_runs (
    id TEXT PRIMARY KEY,
    source_version TEXT NOT NULL,
    payload_hash TEXT NOT NULL UNIQUE,
    snapshot_hash TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS knowledge_bases (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    active_index_version_id TEXT,
    status TEXT NOT NULL DEFAULT 'empty',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS knowledge_sources (
    id TEXT PRIMARY KEY,
    knowledge_base_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    media_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    current_version_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    status TEXT NOT NULL,
    page_count INTEGER,
    error TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS knowledge_sources_kb_idx
    ON knowledge_sources(knowledge_base_id, updated_at);

CREATE TABLE IF NOT EXISTS knowledge_source_versions (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES knowledge_sources(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    blob_hash TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    filename TEXT,
    media_type TEXT,
    size INTEGER,
    extracted_text TEXT NOT NULL DEFAULT '',
    text_hash TEXT NOT NULL,
    page_count INTEGER,
    status TEXT NOT NULL,
    error TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(source_id, version_number)
);

CREATE TABLE IF NOT EXISTS knowledge_index_versions (
    id TEXT PRIMARY KEY,
    knowledge_base_id TEXT NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    engine TEXT NOT NULL,
    version INTEGER NOT NULL,
    status TEXT NOT NULL,
    document_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL,
    activated_at TEXT,
    UNIQUE(knowledge_base_id, version)
);

CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id TEXT PRIMARY KEY,
    index_version_id TEXT NOT NULL REFERENCES knowledge_index_versions(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES knowledge_sources(id) ON DELETE CASCADE,
    source_version_id TEXT NOT NULL REFERENCES knowledge_source_versions(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    page INTEGER,
    text TEXT NOT NULL,
    search_text TEXT NOT NULL,
    text_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS knowledge_chunks_index_idx
    ON knowledge_chunks(index_version_id, position);

CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(
    chunk_id UNINDEXED,
    index_version_id UNINDEXED,
    search_text,
    tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS notebooks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS notebook_records (
    id TEXT PRIMARY KEY,
    notebook_id TEXT NOT NULL REFERENCES notebooks(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    asset_refs_json TEXT NOT NULL DEFAULT '[]',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS questions (
    id TEXT PRIMARY KEY,
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL DEFAULT '',
    reference_answer TEXT NOT NULL DEFAULT '',
    explanation TEXT NOT NULL DEFAULT '',
    favorite INTEGER NOT NULL DEFAULT 0,
    wrong INTEGER NOT NULL DEFAULT 0,
    review_at TEXT,
    mastery_path_id TEXT REFERENCES mastery_paths(id) ON DELETE SET NULL,
    interval_days INTEGER NOT NULL DEFAULT 0,
    correct_streak INTEGER NOT NULL DEFAULT 0,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_answered_at TEXT,
    last_outcome TEXT,
    asset_refs_json TEXT NOT NULL DEFAULT '[]',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS mastery_paths (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    step TEXT NOT NULL DEFAULT 'diagnosis',
    progress REAL NOT NULL DEFAULT 0,
    due_review_count INTEGER NOT NULL DEFAULT 0,
    unanswered_count INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS question_attempts (
    id TEXT PRIMARY KEY,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    answer TEXT NOT NULL,
    outcome TEXT NOT NULL,
    score REAL,
    grading_method TEXT NOT NULL,
    grading_explanation TEXT NOT NULL,
    matched_tokens INTEGER NOT NULL DEFAULT 0,
    reference_tokens INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS question_attempts_question_idx
    ON question_attempts(question_id, created_at DESC, id);

CREATE TABLE IF NOT EXISTS mastery_goals (
    id TEXT PRIMARY KEY,
    mastery_path_id TEXT NOT NULL REFERENCES mastery_paths(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    position INTEGER NOT NULL,
    mastered INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS mastery_goals_path_idx
    ON mastery_goals(mastery_path_id, position, id);

CREATE TABLE IF NOT EXISTS research_qa_sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS research_qa_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES research_qa_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    source_anchors_json TEXT NOT NULL DEFAULT '[]',
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS research_qa_messages_session_idx
    ON research_qa_messages(session_id, created_at, id);

CREATE TABLE IF NOT EXISTS personas (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    instructions TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS persona_versions (
    id TEXT PRIMARY KEY,
    persona_id TEXT NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    revision_number INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    instructions TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(persona_id, revision_number)
);

CREATE TABLE IF NOT EXISTS research_skills (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '1.0.0',
    enabled INTEGER NOT NULL DEFAULT 1,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS research_skill_versions (
    id TEXT PRIMARY KEY,
    skill_id TEXT NOT NULL REFERENCES research_skills(id) ON DELETE CASCADE,
    revision_number INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    content TEXT NOT NULL,
    version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(skill_id, revision_number)
);

CREATE TABLE IF NOT EXISTS books (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    audience TEXT NOT NULL DEFAULT '',
    goal TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    source_refs_json TEXT NOT NULL DEFAULT '[]',
    content_hash TEXT NOT NULL,
    proposal_id TEXT,
    spine_id TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS book_proposals (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    audience TEXT NOT NULL,
    goal TEXT NOT NULL,
    scope_json TEXT NOT NULL DEFAULT '[]',
    source_refs_json TEXT NOT NULL DEFAULT '[]',
    revision INTEGER NOT NULL DEFAULT 1,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    confirmed_at TEXT,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS book_spines (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chapters_json TEXT NOT NULL DEFAULT '[]',
    revision INTEGER NOT NULL DEFAULT 1,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    confirmed_at TEXT,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS book_chapters (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS book_pages (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    chapter_id TEXT NOT NULL REFERENCES book_chapters(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    position INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    source_drift_count INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS book_blocks (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES book_pages(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    source_anchors_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'ready',
    error TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    position INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE TABLE IF NOT EXISTS reading_progress (
    book_id TEXT PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
    current_page_id TEXT,
    visited_page_ids_json TEXT NOT NULL DEFAULT '[]',
    bookmarked_page_ids_json TEXT NOT NULL DEFAULT '[]',
    weak_chapter_ids_json TEXT NOT NULL DEFAULT '[]',
    score REAL,
    content_hash TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS book_quiz_attempts (
    id TEXT PRIMARY KEY,
    block_id TEXT NOT NULL REFERENCES book_blocks(id) ON DELETE CASCADE,
    answer_index INTEGER NOT NULL,
    answer TEXT NOT NULL,
    correct INTEGER NOT NULL,
    score REAL NOT NULL,
    feedback TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS book_quiz_attempts_block_idx
    ON book_quiz_attempts(block_id, created_at DESC) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS book_flashcard_progress (
    id TEXT PRIMARY KEY,
    block_id TEXT NOT NULL REFERENCES book_blocks(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL,
    familiarity INTEGER NOT NULL DEFAULT 0,
    interval_days INTEGER NOT NULL DEFAULT 0,
    due_at TEXT NOT NULL,
    last_reviewed_at TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS book_flashcard_progress_active_idx
    ON book_flashcard_progress(block_id, card_id) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS book_flashcard_due_idx
    ON book_flashcard_progress(due_at) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS book_page_notes (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    page_id TEXT NOT NULL REFERENCES book_pages(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS book_page_notes_page_idx
    ON book_page_notes(page_id, updated_at DESC) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS page_chat_messages (
    id TEXT PRIMARY KEY,
    book_id TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    page_id TEXT NOT NULL REFERENCES book_pages(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]',
    job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
    content_hash TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT
);
"""

# Compatibility exports used by the current v6 runtime and existing tests.
# A future runtime must import its own versioned schema instead.
SCHEMA = SCHEMA_V6


EXPECTED_SCHEMA_TABLES = frozenset(
    re.findall(
        r"CREATE(?:\s+VIRTUAL)?\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-z][a-z0-9_]*)",
        SCHEMA,
        flags=re.IGNORECASE,
    )
)

# Columns introduced across the pre-Alembic v1-v6 period. Checking these with
# SQLAlchemy Inspector makes a stamped-but-partial schema fail closed instead
# of silently starting against corrupt local state.
REQUIRED_SCHEMA_COLUMNS: dict[str, frozenset[str]] = {
    "documents": frozenset({"assets_json", "content_hash", "revision"}),
    "jobs": frozenset({"stage", "message"}),
    "ai_proposals": frozenset({"job_id"}),
    "knowledge_source_versions": frozenset({"filename", "media_type", "size"}),
    "questions": frozenset({
        "mastery_path_id", "interval_days", "correct_streak", "attempt_count",
        "last_answered_at", "last_outcome",
    }),
    "personas": frozenset({"instructions", "revision", "deleted_at"}),
    "research_skills": frozenset({"content", "revision", "deleted_at"}),
    "books": frozenset({"content_hash", "revision", "deleted_at"}),
    "book_proposals": frozenset({"content_hash", "revision", "updated_at", "deleted_at"}),
    "book_spines": frozenset({"content_hash", "revision", "updated_at", "deleted_at"}),
    "book_chapters": frozenset({
        "content_hash", "revision", "created_at", "updated_at", "deleted_at",
    }),
    "book_pages": frozenset({"content_hash", "revision", "deleted_at"}),
    "book_blocks": frozenset({"content_hash", "revision", "deleted_at"}),
    "reading_progress": frozenset({
        "content_hash", "revision", "created_at", "updated_at", "deleted_at",
    }),
    "page_chat_messages": frozenset({
        "job_id", "content_hash", "revision", "updated_at", "deleted_at",
    }),
    "book_quiz_attempts": frozenset({"content_hash", "revision", "deleted_at"}),
    "book_flashcard_progress": frozenset({"content_hash", "revision", "deleted_at"}),
    "book_page_notes": frozenset({"content_hash", "revision", "deleted_at"}),
}


class DatabaseMigrationError(RuntimeError):
    """The local store cannot be safely brought to the packaged Alembic head."""


def _iter_sql_statements(script: str) -> Iterator[str]:
    """Split SQLite DDL without ``executescript``'s implicit commit."""

    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            buffer = ""
            if statement:
                yield statement
    if buffer.strip():
        raise DatabaseMigrationError("packaged SQLite schema contains an incomplete statement")


class _V6Baseline:
    @staticmethod
    def _apply_current_schema(supplied_connection: sqlite3.Connection) -> None:
        with nullcontext(supplied_connection) as connection:
            for statement in _iter_sql_statements(SCHEMA):
                connection.execute(statement)
            # Version 1 installations did not persist document AssetRefs. Keep
            # migrations deliberately small and idempotent so opening an older
            # local database never requires a separate migration daemon.
            document_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(documents)").fetchall()
            }
            if "assets_json" not in document_columns:
                connection.execute(
                    "ALTER TABLE documents ADD COLUMN assets_json TEXT NOT NULL DEFAULT '[]'"
                )
            book_block_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(book_blocks)").fetchall()
            }
            if "revision" not in book_block_columns:
                connection.execute(
                    "ALTER TABLE book_blocks ADD COLUMN revision INTEGER NOT NULL DEFAULT 1"
                )
            job_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(jobs)").fetchall()
            }
            if "stage" not in job_columns:
                connection.execute(
                    "ALTER TABLE jobs ADD COLUMN stage TEXT NOT NULL DEFAULT 'queued'"
                )
            if "message" not in job_columns:
                connection.execute("ALTER TABLE jobs ADD COLUMN message TEXT")
            proposal_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(ai_proposals)").fetchall()
            }
            if "job_id" not in proposal_columns:
                connection.execute(
                    "ALTER TABLE ai_proposals ADD COLUMN job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL"
                )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS ai_proposals_job_idx ON ai_proposals(job_id)"
            )
            source_version_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(knowledge_source_versions)"
                ).fetchall()
            }
            for column, declaration in (
                ("filename", "TEXT"),
                ("media_type", "TEXT"),
                ("size", "INTEGER"),
            ):
                if column not in source_version_columns:
                    connection.execute(
                        f"ALTER TABLE knowledge_source_versions ADD COLUMN {column} {declaration}"
                    )
            chat_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(page_chat_messages)").fetchall()
            }
            if "job_id" not in chat_columns:
                connection.execute(
                    "ALTER TABLE page_chat_messages ADD COLUMN job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL"
                )
            connection.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS page_chat_job_role_idx
                   ON page_chat_messages(job_id, role) WHERE job_id IS NOT NULL"""
            )
            question_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(questions)").fetchall()
            }
            for column, declaration in (
                ("mastery_path_id", "TEXT REFERENCES mastery_paths(id) ON DELETE SET NULL"),
                ("interval_days", "INTEGER NOT NULL DEFAULT 0"),
                ("correct_streak", "INTEGER NOT NULL DEFAULT 0"),
                ("attempt_count", "INTEGER NOT NULL DEFAULT 0"),
                ("last_answered_at", "TEXT"),
                ("last_outcome", "TEXT"),
            ):
                if column not in question_columns:
                    connection.execute(f"ALTER TABLE questions ADD COLUMN {column} {declaration}")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS questions_mastery_path_idx "
                "ON questions(mastery_path_id, review_at, updated_at)"
            )

            persona_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(personas)").fetchall()
            }
            for column, declaration in (
                ("instructions", "TEXT NOT NULL DEFAULT ''"),
                ("revision", "INTEGER NOT NULL DEFAULT 1"),
                ("deleted_at", "TEXT"),
            ):
                if column not in persona_columns:
                    connection.execute(f"ALTER TABLE personas ADD COLUMN {column} {declaration}")
            # Older builds did not enforce a single active mode.  Keep the most
            # recently updated one active before installing the invariant.
            connection.execute(
                """UPDATE personas SET active=0
                   WHERE active=1 AND deleted_at IS NULL AND id<>(
                       SELECT id FROM personas
                       WHERE active=1 AND deleted_at IS NULL
                       ORDER BY updated_at DESC,id LIMIT 1
                   )"""
            )
            connection.execute(
                """CREATE UNIQUE INDEX IF NOT EXISTS personas_single_active_idx
                   ON personas(active) WHERE active=1 AND deleted_at IS NULL"""
            )

            skill_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(research_skills)").fetchall()
            }
            for column, declaration in (
                ("content", "TEXT NOT NULL DEFAULT ''"),
                ("revision", "INTEGER NOT NULL DEFAULT 1"),
                ("deleted_at", "TEXT"),
            ):
                if column not in skill_columns:
                    connection.execute(f"ALTER TABLE research_skills ADD COLUMN {column} {declaration}")

            # v6 turns interactive books into a revisioned, recoverable source
            # of truth.  Columns are installed before dependent indexes and
            # every backfill is repeatable after an interrupted upgrade.
            book_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(books)").fetchall()
            }
            if "content_hash" not in book_columns:
                connection.execute(
                    "ALTER TABLE books ADD COLUMN content_hash TEXT NOT NULL DEFAULT ''"
                )
            proposal_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(book_proposals)").fetchall()
            }
            for column, declaration in (
                ("revision", "INTEGER NOT NULL DEFAULT 1"),
                ("content_hash", "TEXT NOT NULL DEFAULT ''"),
                ("updated_at", "TEXT"),
                ("deleted_at", "TEXT"),
            ):
                if column not in proposal_columns:
                    connection.execute(f"ALTER TABLE book_proposals ADD COLUMN {column} {declaration}")

            spine_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(book_spines)").fetchall()
            }
            for column, declaration in (
                ("revision", "INTEGER NOT NULL DEFAULT 1"),
                ("content_hash", "TEXT NOT NULL DEFAULT ''"),
                ("updated_at", "TEXT"),
                ("deleted_at", "TEXT"),
            ):
                if column not in spine_columns:
                    connection.execute(f"ALTER TABLE book_spines ADD COLUMN {column} {declaration}")

            chapter_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(book_chapters)").fetchall()
            }
            for column, declaration in (
                ("content_hash", "TEXT NOT NULL DEFAULT ''"),
                ("revision", "INTEGER NOT NULL DEFAULT 1"),
                ("created_at", "TEXT"),
                ("updated_at", "TEXT"),
                ("deleted_at", "TEXT"),
            ):
                if column not in chapter_columns:
                    connection.execute(f"ALTER TABLE book_chapters ADD COLUMN {column} {declaration}")

            page_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(book_pages)").fetchall()
            }
            for column, declaration in (
                ("revision", "INTEGER NOT NULL DEFAULT 1"),
                ("content_hash", "TEXT NOT NULL DEFAULT ''"),
                ("deleted_at", "TEXT"),
            ):
                if column not in page_columns:
                    connection.execute(f"ALTER TABLE book_pages ADD COLUMN {column} {declaration}")

            book_block_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(book_blocks)").fetchall()
            }
            for column, declaration in (
                ("content_hash", "TEXT NOT NULL DEFAULT ''"),
                ("deleted_at", "TEXT"),
            ):
                if column not in book_block_columns:
                    connection.execute(f"ALTER TABLE book_blocks ADD COLUMN {column} {declaration}")

            progress_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(reading_progress)").fetchall()
            }
            for column, declaration in (
                ("revision", "INTEGER NOT NULL DEFAULT 1"),
                ("content_hash", "TEXT NOT NULL DEFAULT ''"),
                ("created_at", "TEXT"),
                ("deleted_at", "TEXT"),
            ):
                if column not in progress_columns:
                    connection.execute(f"ALTER TABLE reading_progress ADD COLUMN {column} {declaration}")
            connection.execute(
                "UPDATE reading_progress SET created_at=updated_at WHERE created_at IS NULL OR created_at=''"
            )

            chat_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(page_chat_messages)").fetchall()
            }
            for column, declaration in (
                ("content_hash", "TEXT NOT NULL DEFAULT ''"),
                ("revision", "INTEGER NOT NULL DEFAULT 1"),
                ("updated_at", "TEXT"),
                ("deleted_at", "TEXT"),
            ):
                if column not in chat_columns:
                    connection.execute(f"ALTER TABLE page_chat_messages ADD COLUMN {column} {declaration}")

            block_aliases = {
                "section": "heading", "flash_cards": "flashcard", "deep_dive": "deep_reading",
            }
            for old_type, new_type in block_aliases.items():
                connection.execute(
                    "UPDATE book_blocks SET type=? WHERE type=?", (new_type, old_type)
                )

            def digest_json(value: object) -> str:
                payload = json.dumps(
                    value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
                return hashlib.sha256(payload).hexdigest()

            connection.execute(
                "UPDATE book_proposals SET updated_at=created_at WHERE updated_at IS NULL OR updated_at=''"
            )
            connection.execute(
                "UPDATE book_spines SET updated_at=created_at WHERE updated_at IS NULL OR updated_at=''"
            )
            connection.execute(
                """UPDATE book_chapters SET
                   created_at=COALESCE(NULLIF(created_at,''),(
                       SELECT b.created_at FROM books b WHERE b.id=book_chapters.book_id
                   )),
                   updated_at=COALESCE(NULLIF(updated_at,''),(
                       SELECT b.updated_at FROM books b WHERE b.id=book_chapters.book_id
                   ))
                   WHERE created_at IS NULL OR created_at='' OR updated_at IS NULL OR updated_at=''"""
            )
            connection.execute(
                "UPDATE page_chat_messages SET updated_at=created_at WHERE updated_at IS NULL OR updated_at=''"
            )

            for row in connection.execute(
                """SELECT id,title,audience,goal,source_refs_json FROM books
                   WHERE content_hash='' OR content_hash IS NULL"""
            ).fetchall():
                connection.execute(
                    "UPDATE books SET content_hash=? WHERE id=?",
                    (digest_json({
                        "title": row["title"], "audience": row["audience"], "goal": row["goal"],
                        "sourceRefs": json.loads(row["source_refs_json"]),
                    }), row["id"]),
                )

            for row in connection.execute(
                """SELECT id,title,audience,goal,scope_json,source_refs_json
                   FROM book_proposals WHERE content_hash='' OR content_hash IS NULL"""
            ).fetchall():
                proposal_payload = {
                    "title": row["title"], "audience": row["audience"], "goal": row["goal"],
                    "scope": json.loads(row["scope_json"]),
                    "sourceRefs": json.loads(row["source_refs_json"]),
                }
                connection.execute(
                    "UPDATE book_proposals SET content_hash=? WHERE id=?",
                    (digest_json(proposal_payload), row["id"]),
                )
            for row in connection.execute(
                "SELECT id,chapters_json FROM book_spines WHERE content_hash='' OR content_hash IS NULL"
            ).fetchall():
                connection.execute(
                    "UPDATE book_spines SET content_hash=? WHERE id=?",
                    (digest_json(json.loads(row["chapters_json"])), row["id"]),
                )
            for row in connection.execute(
                """SELECT id,title,summary,position FROM book_chapters
                   WHERE content_hash='' OR content_hash IS NULL"""
            ).fetchall():
                connection.execute(
                    "UPDATE book_chapters SET content_hash=? WHERE id=?",
                    (digest_json({
                        "title": row["title"], "summary": row["summary"],
                        "position": row["position"],
                    }), row["id"]),
                )
            for row in connection.execute(
                """SELECT id,type,content,metadata_json,source_anchors_json FROM book_blocks
                   WHERE content_hash='' OR content_hash IS NULL"""
            ).fetchall():
                block_payload = {
                    "type": row["type"], "content": row["content"],
                    "metadata": json.loads(row["metadata_json"]),
                    "sourceAnchors": json.loads(row["source_anchors_json"]),
                }
                connection.execute(
                    "UPDATE book_blocks SET content_hash=? WHERE id=?",
                    (digest_json(block_payload), row["id"]),
                )
            for row in connection.execute(
                """SELECT p.id,p.title,p.position,p.source_drift_count,
                          COALESCE(json_group_array(b.content_hash),'[]') AS block_hashes
                   FROM book_pages p
                   LEFT JOIN book_blocks b ON b.page_id=p.id AND b.deleted_at IS NULL
                   WHERE p.content_hash='' OR p.content_hash IS NULL
                   GROUP BY p.id"""
            ).fetchall():
                connection.execute(
                    "UPDATE book_pages SET content_hash=? WHERE id=?",
                    (digest_json({
                        "title": row["title"], "position": row["position"],
                        "sourceDriftCount": row["source_drift_count"],
                        "blockHashes": json.loads(row["block_hashes"]),
                    }), row["id"]),
                )
            for row in connection.execute(
                """SELECT * FROM reading_progress
                   WHERE content_hash='' OR content_hash IS NULL"""
            ).fetchall():
                connection.execute(
                    "UPDATE reading_progress SET content_hash=? WHERE book_id=?",
                    (digest_json({
                        "currentPageId": row["current_page_id"],
                        "visitedPageIds": json.loads(row["visited_page_ids_json"]),
                        "bookmarkedPageIds": json.loads(row["bookmarked_page_ids_json"]),
                        "weakChapterIds": json.loads(row["weak_chapter_ids_json"]),
                        "score": row["score"],
                    }), row["book_id"]),
                )
            for row in connection.execute(
                """SELECT id,role,content,citations_json FROM page_chat_messages
                   WHERE content_hash='' OR content_hash IS NULL"""
            ).fetchall():
                connection.execute(
                    "UPDATE page_chat_messages SET content_hash=? WHERE id=?",
                    (digest_json({
                        "role": row["role"], "content": row["content"],
                        "citations": json.loads(row["citations_json"]),
                    }), row["id"]),
                )
            connection.execute(
                """CREATE INDEX IF NOT EXISTS book_blocks_page_active_idx
                   ON book_blocks(page_id, position) WHERE deleted_at IS NULL"""
            )
            connection.execute(
                "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )

def apply_schema_upgrade(connection: sqlite3.Connection) -> None:
    """Alembic revision hook for clean and pre-Alembic v1-v6 stores."""

    if not isinstance(connection, sqlite3.Connection):
        raise DatabaseMigrationError("Alembic did not provide a SQLite DB-API connection")
    original_row_factory = connection.row_factory
    connection.row_factory = sqlite3.Row
    try:
        _V6Baseline._apply_current_schema(connection)
    finally:
        connection.row_factory = original_row_factory
