"""Immutable learning-asset snapshots introduced by schema v7.

This module is versioned migration code.  Keep its DDL, fingerprinting and
backfill semantics immutable after revision ``20260722_02`` ships.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from uuid import UUID, uuid5

from .v6_baseline import (
    EXPECTED_SCHEMA_TABLES as EXPECTED_SCHEMA_TABLES_V6,
    REQUIRED_SCHEMA_COLUMNS as REQUIRED_SCHEMA_COLUMNS_V6,
    SCHEMA_V6,
)


SCHEMA_VERSION_V7 = 7
SCHEMA_VERSION = SCHEMA_VERSION_V7
ASSET_VERSION_NAMESPACE = UUID("324debc7-fc20-52ce-9140-12519f269f1c")

SCHEMA_V7_DELTA = """
CREATE TABLE IF NOT EXISTS notebook_record_versions (
    id TEXT PRIMARY KEY,
    record_id TEXT NOT NULL REFERENCES notebook_records(id) ON DELETE CASCADE,
    revision_number INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    asset_refs_json TEXT NOT NULL DEFAULT '[]',
    content_hash TEXT NOT NULL,
    deleted_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(record_id, revision_number)
);
CREATE INDEX IF NOT EXISTS notebook_record_versions_record_idx
    ON notebook_record_versions(record_id, revision_number DESC);

CREATE TABLE IF NOT EXISTS question_versions (
    id TEXT PRIMARY KEY,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    revision_number INTEGER NOT NULL,
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL DEFAULT '',
    reference_answer TEXT NOT NULL DEFAULT '',
    explanation TEXT NOT NULL DEFAULT '',
    favorite INTEGER NOT NULL DEFAULT 0,
    wrong INTEGER NOT NULL DEFAULT 0,
    review_at TEXT,
    mastery_path_id TEXT,
    interval_days INTEGER NOT NULL DEFAULT 0,
    correct_streak INTEGER NOT NULL DEFAULT 0,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_answered_at TEXT,
    last_outcome TEXT,
    asset_refs_json TEXT NOT NULL DEFAULT '[]',
    content_hash TEXT NOT NULL,
    deleted_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(question_id, revision_number)
);
CREATE INDEX IF NOT EXISTS question_versions_question_idx
    ON question_versions(question_id, revision_number DESC);
"""

SCHEMA_V7 = SCHEMA_V6 + "\n" + SCHEMA_V7_DELTA
SCHEMA = SCHEMA_V7

EXPECTED_SCHEMA_TABLES = frozenset({
    *EXPECTED_SCHEMA_TABLES_V6,
    *re.findall(
        r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-z][a-z0-9_]*)",
        SCHEMA_V7_DELTA,
        flags=re.IGNORECASE,
    ),
})

REQUIRED_SCHEMA_COLUMNS: dict[str, frozenset[str]] = {
    **REQUIRED_SCHEMA_COLUMNS_V6,
    "notebook_record_versions": frozenset({
        "id", "record_id", "revision_number", "title", "content",
        "asset_refs_json", "content_hash", "deleted_at", "created_at",
    }),
    "question_versions": frozenset({
        "id", "question_id", "revision_number", "prompt", "answer",
        "reference_answer", "explanation", "favorite", "wrong", "review_at",
        "mastery_path_id", "interval_days", "correct_streak", "attempt_count",
        "last_answered_at", "last_outcome", "asset_refs_json", "content_hash",
        "deleted_at", "created_at",
    }),
}


class DatabaseMigrationError(RuntimeError):
    """The v7 learning-asset history cannot be installed safely."""


def _iter_sql_statements(script: str):
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            buffer = ""
            if statement:
                yield statement
    if buffer.strip():
        raise DatabaseMigrationError("packaged v7 SQLite schema contains an incomplete statement")


def _question_source_text(
    prompt: str,
    answer: str,
    reference_answer: str,
    explanation: str,
) -> str:
    sections = [f"# 问题\n\n{prompt.strip()}"]
    if answer.strip():
        sections.append(f"## 用户答案\n\n{answer.strip()}")
    if reference_answer.strip():
        sections.append(f"## 参考答案\n\n{reference_answer.strip()}")
    if explanation.strip():
        sections.append(f"## 解释\n\n{explanation.strip()}")
    return "\n\n".join(sections)


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _version_id(kind: str, identifier: str, revision: int) -> str:
    return str(uuid5(ASSET_VERSION_NAMESPACE, f"{kind}:{identifier}:{revision}"))


def _backfill_notebook_record(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    revision = int(row["revision"])
    values = (
        _version_id("notebook_record", row["id"], revision),
        row["id"],
        revision,
        row["title"],
        row["content"],
        row["asset_refs_json"],
        _hash_text(row["content"]),
        row["deleted_at"],
        row["updated_at"],
    )
    existing = connection.execute(
        "SELECT * FROM notebook_record_versions WHERE record_id=? AND revision_number=?",
        (row["id"], revision),
    ).fetchone()
    if existing is None:
        connection.execute(
            """INSERT INTO notebook_record_versions(
                   id,record_id,revision_number,title,content,asset_refs_json,
                   content_hash,deleted_at,created_at
               ) VALUES(?,?,?,?,?,?,?,?,?)""",
            values,
        )
        return
    actual = tuple(existing[column] for column in (
        "id", "record_id", "revision_number", "title", "content", "asset_refs_json",
        "content_hash", "deleted_at", "created_at",
    ))
    if actual != values:
        raise DatabaseMigrationError(
            f"existing notebook record snapshot conflicts with {row['id']} v{revision}"
        )


def _backfill_question(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    revision = int(row["revision"])
    source_text = _question_source_text(
        row["prompt"], row["answer"], row["reference_answer"], row["explanation"]
    )
    values = (
        _version_id("question", row["id"], revision),
        row["id"],
        revision,
        row["prompt"],
        row["answer"],
        row["reference_answer"],
        row["explanation"],
        int(row["favorite"]),
        int(row["wrong"]),
        row["review_at"],
        row["mastery_path_id"],
        int(row["interval_days"]),
        int(row["correct_streak"]),
        int(row["attempt_count"]),
        row["last_answered_at"],
        row["last_outcome"],
        row["asset_refs_json"],
        _hash_text(source_text),
        row["deleted_at"],
        row["updated_at"],
    )
    existing = connection.execute(
        "SELECT * FROM question_versions WHERE question_id=? AND revision_number=?",
        (row["id"], revision),
    ).fetchone()
    if existing is None:
        connection.execute(
            """INSERT INTO question_versions(
                   id,question_id,revision_number,prompt,answer,reference_answer,
                   explanation,favorite,wrong,review_at,mastery_path_id,interval_days,
                   correct_streak,attempt_count,last_answered_at,last_outcome,
                   asset_refs_json,content_hash,deleted_at,created_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            values,
        )
        return
    actual = tuple(existing[column] for column in (
        "id", "question_id", "revision_number", "prompt", "answer", "reference_answer",
        "explanation", "favorite", "wrong", "review_at", "mastery_path_id",
        "interval_days", "correct_streak", "attempt_count", "last_answered_at",
        "last_outcome", "asset_refs_json", "content_hash", "deleted_at", "created_at",
    ))
    if actual != values:
        raise DatabaseMigrationError(
            f"existing question snapshot conflicts with {row['id']} v{revision}"
        )


def apply_schema_upgrade(connection: sqlite3.Connection) -> None:
    """Install v7 and snapshot every current v6 learning-asset revision."""

    if not isinstance(connection, sqlite3.Connection):
        raise DatabaseMigrationError("Alembic did not provide a SQLite DB-API connection")
    original_row_factory = connection.row_factory
    connection.row_factory = sqlite3.Row
    try:
        for statement in _iter_sql_statements(SCHEMA_V7_DELTA):
            connection.execute(statement)
        for row in connection.execute("SELECT * FROM notebook_records ORDER BY id").fetchall():
            _backfill_notebook_record(connection, row)
        for row in connection.execute("SELECT * FROM questions ORDER BY id").fetchall():
            _backfill_question(connection, row)
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key,value) VALUES('schema_version',?)",
            (str(SCHEMA_VERSION_V7),),
        )
    finally:
        connection.row_factory = original_row_factory
