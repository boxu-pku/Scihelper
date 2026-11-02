from __future__ import annotations

from pathlib import Path
import sqlite3

from backend.researchapp.database import Database, SCHEMA_VERSION


V3_JOB_SCHEMA = """
CREATE TABLE jobs (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}', result_json TEXT, error TEXT,
    progress REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE ai_proposals (
    id TEXT PRIMARY KEY, document_id TEXT NOT NULL, base_revision_id TEXT NOT NULL,
    base_hash TEXT NOT NULL, mode TEXT NOT NULL, instruction TEXT NOT NULL DEFAULT '',
    selection_start INTEGER NOT NULL, selection_end INTEGER NOT NULL,
    original_text TEXT NOT NULL, replacement TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL, resolved_at TEXT
);
CREATE TABLE knowledge_source_versions (
    id TEXT PRIMARY KEY, source_id TEXT NOT NULL, version_number INTEGER NOT NULL,
    blob_hash TEXT NOT NULL, fingerprint TEXT NOT NULL,
    extracted_text TEXT NOT NULL DEFAULT '', text_hash TEXT NOT NULL,
    page_count INTEGER, status TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL,
    UNIQUE(source_id, version_number)
);
CREATE TABLE page_chat_messages (
    id TEXT PRIMARY KEY, book_id TEXT NOT NULL, page_id TEXT NOT NULL,
    role TEXT NOT NULL, content TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL
);
"""

V4_LEARNING_SCHEMA = """
CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO schema_meta(key,value) VALUES('schema_version','4');
CREATE TABLE mastery_paths (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, step TEXT NOT NULL DEFAULT 'diagnosis',
    progress REAL NOT NULL DEFAULT 0, due_review_count INTEGER NOT NULL DEFAULT 0,
    unanswered_count INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT
);
CREATE TABLE questions (
    id TEXT PRIMARY KEY, prompt TEXT NOT NULL, answer TEXT NOT NULL DEFAULT '',
    reference_answer TEXT NOT NULL DEFAULT '', explanation TEXT NOT NULL DEFAULT '',
    favorite INTEGER NOT NULL DEFAULT 0, wrong INTEGER NOT NULL DEFAULT 0,
    review_at TEXT, asset_refs_json TEXT NOT NULL DEFAULT '[]',
    revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, deleted_at TEXT
);
CREATE TABLE personas (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE research_skills (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '1.0.0', enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
INSERT INTO mastery_paths VALUES(
    'path-old','旧路径','diagnosis',0,4,3,2,
    '2026-01-01T00:00:00.000Z','2026-01-02T00:00:00.000Z',NULL
);
INSERT INTO questions VALUES(
    'question-old','旧问题','','参考答案','解释',1,0,NULL,'[]',5,
    '2026-01-01T00:00:00.000Z','2026-01-02T00:00:00.000Z',NULL
);
INSERT INTO personas VALUES(
    'persona-old','旧工作模式','保留说明',1,
    '2026-01-01T00:00:00.000Z','2026-01-02T00:00:00.000Z'
);
INSERT INTO research_skills VALUES(
    'skill-old','旧 SOP','保留说明','2.1.0',1,
    '2026-01-01T00:00:00.000Z','2026-01-02T00:00:00.000Z'
);
"""

V5_BOOK_SCHEMA = """
CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO schema_meta(key,value) VALUES('schema_version','5');
CREATE TABLE books (
    id TEXT PRIMARY KEY,title TEXT NOT NULL,audience TEXT NOT NULL,goal TEXT NOT NULL,
    status TEXT NOT NULL,source_refs_json TEXT NOT NULL,proposal_id TEXT,spine_id TEXT,
    revision INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,deleted_at TEXT
);
CREATE TABLE book_proposals (
    id TEXT PRIMARY KEY,book_id TEXT NOT NULL,title TEXT NOT NULL,audience TEXT NOT NULL,
    goal TEXT NOT NULL,scope_json TEXT NOT NULL,source_refs_json TEXT NOT NULL,
    created_at TEXT NOT NULL,confirmed_at TEXT
);
CREATE TABLE book_spines (
    id TEXT PRIMARY KEY,book_id TEXT NOT NULL,chapters_json TEXT NOT NULL,
    created_at TEXT NOT NULL,confirmed_at TEXT
);
CREATE TABLE book_chapters (
    id TEXT PRIMARY KEY,book_id TEXT NOT NULL,title TEXT NOT NULL,summary TEXT NOT NULL,
    position INTEGER NOT NULL
);
CREATE TABLE book_pages (
    id TEXT PRIMARY KEY,book_id TEXT NOT NULL,chapter_id TEXT NOT NULL,title TEXT NOT NULL,
    position INTEGER NOT NULL,status TEXT NOT NULL,source_drift_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,updated_at TEXT NOT NULL
);
CREATE TABLE book_blocks (
    id TEXT PRIMARY KEY,page_id TEXT NOT NULL,type TEXT NOT NULL,content TEXT NOT NULL,
    metadata_json TEXT NOT NULL,source_anchors_json TEXT NOT NULL,status TEXT NOT NULL,
    error TEXT,revision INTEGER NOT NULL,position INTEGER NOT NULL,
    created_at TEXT NOT NULL,updated_at TEXT NOT NULL
);
CREATE TABLE reading_progress (
    book_id TEXT PRIMARY KEY,current_page_id TEXT,visited_page_ids_json TEXT NOT NULL,
    bookmarked_page_ids_json TEXT NOT NULL,weak_chapter_ids_json TEXT NOT NULL,
    score REAL,updated_at TEXT NOT NULL
);
CREATE TABLE page_chat_messages (
    id TEXT PRIMARY KEY,book_id TEXT NOT NULL,page_id TEXT NOT NULL,role TEXT NOT NULL,
    content TEXT NOT NULL,citations_json TEXT NOT NULL,job_id TEXT,created_at TEXT NOT NULL
);
INSERT INTO books VALUES(
    'book-old','旧读本','研究生','理解证据','ready','[]','proposal-old','spine-old',3,
    '2026-01-01T00:00:00.000Z','2026-01-02T00:00:00.000Z',NULL
);
INSERT INTO book_proposals VALUES(
    'proposal-old','book-old','旧读本','研究生','理解证据','["固定范围"]','[]',
    '2026-01-01T00:00:00.000Z','2026-01-01T01:00:00.000Z'
);
INSERT INTO book_spines VALUES(
    'spine-old','book-old','[]','2026-01-01T01:00:00.000Z','2026-01-01T02:00:00.000Z'
);
INSERT INTO book_chapters VALUES('chapter-old','book-old','旧章节','保留摘要',0);
INSERT INTO book_pages VALUES(
    'page-old','book-old','chapter-old','旧页',0,'ready',0,
    '2026-01-01T02:00:00.000Z','2026-01-02T00:00:00.000Z'
);
INSERT INTO book_blocks VALUES(
    'block-old','page-old','flash_cards','旧卡片','{"cards":[{"id":"1","front":"问","back":"答"}]}',
    '[]','ready',NULL,4,0,'2026-01-01T02:00:00.000Z','2026-01-02T00:00:00.000Z'
);
INSERT INTO reading_progress VALUES(
    'book-old','page-old','["page-old"]','[]','[]',0.5,'2026-01-02T00:00:00.000Z'
);
INSERT INTO page_chat_messages VALUES(
    'chat-old','book-old','page-old','user','旧提问','[]',NULL,'2026-01-02T00:00:00.000Z'
);
"""


def columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}


def indexes(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in connection.execute(f"PRAGMA index_list({table})")}


def test_v3_schema_upgrades_columns_before_dependent_indexes(tmp_path: Path) -> None:
    path = tmp_path / "v3.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(V3_JOB_SCHEMA)

    Database(path).initialize()

    with sqlite3.connect(path) as connection:
        assert {"stage", "message"} <= columns(connection, "jobs")
        assert "job_id" in columns(connection, "ai_proposals")
        assert {"filename", "media_type", "size"} <= columns(
            connection, "knowledge_source_versions"
        )
        assert "job_id" in columns(connection, "page_chat_messages")
        assert "ai_proposals_job_idx" in indexes(connection, "ai_proposals")
        assert "page_chat_job_role_idx" in indexes(connection, "page_chat_messages")
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == str(SCHEMA_VERSION)


def test_interrupted_upgrade_repairs_missing_indexes_idempotently(tmp_path: Path) -> None:
    path = tmp_path / "interrupted.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(V3_JOB_SCHEMA)
        # Simulate a crash after the ALTER statements committed but before
        # either dependent unique index was created.
        connection.execute("ALTER TABLE jobs ADD COLUMN stage TEXT NOT NULL DEFAULT 'queued'")
        connection.execute("ALTER TABLE jobs ADD COLUMN message TEXT")
        connection.execute("ALTER TABLE ai_proposals ADD COLUMN job_id TEXT")
        connection.execute("ALTER TABLE knowledge_source_versions ADD COLUMN filename TEXT")
        connection.execute("ALTER TABLE knowledge_source_versions ADD COLUMN media_type TEXT")
        connection.execute("ALTER TABLE knowledge_source_versions ADD COLUMN size INTEGER")
        connection.execute("ALTER TABLE page_chat_messages ADD COLUMN job_id TEXT")

    database = Database(path)
    database.initialize()
    database.initialize()

    with sqlite3.connect(path) as connection:
        assert "ai_proposals_job_idx" in indexes(connection, "ai_proposals")
        assert "page_chat_job_role_idx" in indexes(connection, "page_chat_messages")


def test_v4_learning_schema_adds_columns_before_indexes_and_preserves_rows(tmp_path: Path) -> None:
    path = tmp_path / "v4-learning.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(V4_LEARNING_SCHEMA)

    database = Database(path)
    database.initialize()
    database.initialize()

    with sqlite3.connect(path) as connection:
        assert {
            "mastery_path_id", "interval_days", "correct_streak", "attempt_count",
            "last_answered_at", "last_outcome",
        } <= columns(connection, "questions")
        assert {"instructions", "revision", "deleted_at"} <= columns(connection, "personas")
        assert {"content", "revision", "deleted_at"} <= columns(connection, "research_skills")
        assert "questions_mastery_path_idx" in indexes(connection, "questions")
        assert "personas_single_active_idx" in indexes(connection, "personas")
        assert connection.execute(
            "SELECT prompt,reference_answer,revision FROM questions WHERE id='question-old'"
        ).fetchone() == ("旧问题", "参考答案", 5)
        assert connection.execute(
            "SELECT name,description,active FROM personas WHERE id='persona-old'"
        ).fetchone() == ("旧工作模式", "保留说明", 1)
        assert connection.execute(
            "SELECT name,description,version FROM research_skills WHERE id='skill-old'"
        ).fetchone() == ("旧 SOP", "保留说明", "2.1.0")
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == str(SCHEMA_VERSION)


def test_interrupted_v4_learning_upgrade_repairs_remaining_columns_and_indexes(tmp_path: Path) -> None:
    path = tmp_path / "v4-learning-interrupted.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(V4_LEARNING_SCHEMA)
        connection.execute("ALTER TABLE questions ADD COLUMN mastery_path_id TEXT")
        connection.execute("ALTER TABLE questions ADD COLUMN interval_days INTEGER NOT NULL DEFAULT 0")
        connection.execute("ALTER TABLE personas ADD COLUMN instructions TEXT NOT NULL DEFAULT ''")
        connection.execute("ALTER TABLE personas ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
        connection.execute("ALTER TABLE research_skills ADD COLUMN content TEXT NOT NULL DEFAULT ''")

    database = Database(path)
    database.initialize()
    database.initialize()

    with sqlite3.connect(path) as connection:
        assert {
            "mastery_path_id", "interval_days", "correct_streak", "attempt_count",
            "last_answered_at", "last_outcome",
        } <= columns(connection, "questions")
        assert {"instructions", "revision", "deleted_at"} <= columns(connection, "personas")
        assert {"content", "revision", "deleted_at"} <= columns(connection, "research_skills")
        assert "questions_mastery_path_idx" in indexes(connection, "questions")
        assert "personas_single_active_idx" in indexes(connection, "personas")


def test_v5_book_schema_upgrades_all_authoritative_content_without_loss(tmp_path: Path) -> None:
    path = tmp_path / "v5-books.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(V5_BOOK_SCHEMA)

    database = Database(path)
    database.initialize()
    database.initialize()

    with sqlite3.connect(path) as connection:
        assert {"content_hash"} <= columns(connection, "books")
        assert {"content_hash", "revision", "updated_at", "deleted_at"} <= columns(
            connection, "book_proposals"
        )
        assert {"content_hash", "revision", "updated_at", "deleted_at"} <= columns(
            connection, "book_spines"
        )
        assert {"content_hash", "revision", "created_at", "updated_at", "deleted_at"} <= columns(
            connection, "book_chapters"
        )
        assert {"content_hash", "revision", "deleted_at"} <= columns(connection, "book_pages")
        assert {"content_hash", "revision", "deleted_at"} <= columns(connection, "book_blocks")
        assert {"content_hash", "revision", "created_at", "deleted_at"} <= columns(
            connection, "reading_progress"
        )
        assert {"content_hash", "revision", "updated_at", "deleted_at"} <= columns(
            connection, "page_chat_messages"
        )
        assert connection.execute("SELECT type,content,revision FROM book_blocks").fetchone() == (
            "flashcard", "旧卡片", 4,
        )
        for table in (
            "books", "book_proposals", "book_spines", "book_chapters", "book_pages",
            "book_blocks", "reading_progress", "page_chat_messages",
        ):
            assert len(connection.execute(f"SELECT content_hash FROM {table}").fetchone()[0]) == 64
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == str(SCHEMA_VERSION)


def test_interrupted_v5_book_upgrade_repairs_hashes_indexes_and_remaining_columns(tmp_path: Path) -> None:
    path = tmp_path / "v5-books-interrupted.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(V5_BOOK_SCHEMA)
        connection.execute("ALTER TABLE books ADD COLUMN content_hash TEXT NOT NULL DEFAULT ''")
        connection.execute("ALTER TABLE book_blocks ADD COLUMN content_hash TEXT NOT NULL DEFAULT ''")
        connection.execute("ALTER TABLE book_blocks ADD COLUMN deleted_at TEXT")
        connection.execute("ALTER TABLE book_pages ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
        connection.execute("ALTER TABLE page_chat_messages ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")

    database = Database(path)
    database.initialize()
    database.initialize()

    with sqlite3.connect(path) as connection:
        assert "book_blocks_page_active_idx" in indexes(connection, "book_blocks")
        assert connection.execute(
            "SELECT COUNT(*) FROM book_blocks WHERE length(content_hash)=64"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM page_chat_messages WHERE length(content_hash)=64"
        ).fetchone()[0] == 1
        assert connection.execute("SELECT content FROM page_chat_messages").fetchone()[0] == "旧提问"
