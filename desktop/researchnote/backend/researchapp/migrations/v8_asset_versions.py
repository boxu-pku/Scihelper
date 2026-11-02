"""Immutable Entry and BookPage snapshots introduced by schema v8.

This module is versioned migration code. Keep its DDL, fingerprinting and
backfill semantics immutable after revision ``20260731_01`` ships.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import sqlite3
from uuid import UUID, uuid5

from .v7_asset_versions import (
    EXPECTED_SCHEMA_TABLES as EXPECTED_SCHEMA_TABLES_V7,
    REQUIRED_SCHEMA_COLUMNS as REQUIRED_SCHEMA_COLUMNS_V7,
    SCHEMA_V7,
)


SCHEMA_VERSION_V8 = 8
SCHEMA_VERSION = SCHEMA_VERSION_V8
ASSET_VERSION_NAMESPACE = UUID("324debc7-fc20-52ce-9140-12519f269f1c")

SCHEMA_V8_DELTA = """
CREATE TABLE IF NOT EXISTS entry_versions (
    id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
    revision_number INTEGER NOT NULL,
    legacy_id TEXT,
    workspace_id TEXT,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    content_json TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    deleted_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(entry_id, revision_number)
);
CREATE INDEX IF NOT EXISTS entry_versions_entry_idx
    ON entry_versions(entry_id, revision_number DESC);

CREATE TABLE IF NOT EXISTS book_page_versions (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES book_pages(id) ON DELETE CASCADE,
    revision_number INTEGER NOT NULL,
    book_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    title TEXT NOT NULL,
    position INTEGER NOT NULL,
    status TEXT NOT NULL,
    source_drift_count INTEGER NOT NULL DEFAULT 0,
    content TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    deleted_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(page_id, revision_number)
);
CREATE INDEX IF NOT EXISTS book_page_versions_page_idx
    ON book_page_versions(page_id, revision_number DESC);
"""

SCHEMA_V8 = SCHEMA_V7 + "\n" + SCHEMA_V8_DELTA
SCHEMA = SCHEMA_V8

EXPECTED_SCHEMA_TABLES = frozenset({
    *EXPECTED_SCHEMA_TABLES_V7,
    *re.findall(
        r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-z][a-z0-9_]*)",
        SCHEMA_V8_DELTA,
        flags=re.IGNORECASE,
    ),
})

REQUIRED_SCHEMA_COLUMNS: dict[str, frozenset[str]] = {
    **REQUIRED_SCHEMA_COLUMNS_V7,
    "entry_versions": frozenset({
        "id", "entry_id", "revision_number", "legacy_id", "workspace_id",
        "kind", "title", "content_json", "content_hash", "deleted_at", "created_at",
    }),
    "book_page_versions": frozenset({
        "id", "page_id", "revision_number", "book_id", "chapter_id", "title",
        "position", "status", "source_drift_count", "content", "content_hash",
        "deleted_at", "created_at",
    }),
}


class DatabaseMigrationError(RuntimeError):
    """The v8 source-asset history cannot be installed safely."""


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
        raise DatabaseMigrationError("packaged v8 SQLite schema contains an incomplete statement")


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical_entry_content(value: str) -> str:
    try:
        decoded = json.loads(value or "{}")
    except (TypeError, ValueError) as error:
        raise DatabaseMigrationError("entry content_json is not valid JSON") from error
    return json.dumps(
        decoded,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _version_id(kind: str, identifier: str, revision: int) -> str:
    return str(uuid5(ASSET_VERSION_NAMESPACE, f"{kind}:{identifier}:{revision}"))


def _backfill_entry(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    revision = int(row["revision"])
    content = _canonical_entry_content(row["content_json"])
    values = (
        _version_id("entry", row["id"], revision),
        row["id"],
        revision,
        row["legacy_id"],
        row["workspace_id"],
        row["kind"],
        row["title"],
        content,
        _hash_text(content),
        row["deleted_at"],
        row["updated_at"],
    )
    existing = connection.execute(
        "SELECT * FROM entry_versions WHERE entry_id=? AND revision_number=?",
        (row["id"], revision),
    ).fetchone()
    if existing is None:
        connection.execute(
            """INSERT INTO entry_versions(
                   id,entry_id,revision_number,legacy_id,workspace_id,kind,title,
                   content_json,content_hash,deleted_at,created_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            values,
        )
        return
    actual = tuple(existing[column] for column in (
        "id", "entry_id", "revision_number", "legacy_id", "workspace_id", "kind",
        "title", "content_json", "content_hash", "deleted_at", "created_at",
    ))
    if actual != values:
        raise DatabaseMigrationError(
            f"existing entry snapshot conflicts with {row['id']} v{revision}"
        )


def _book_page_content(
    connection: sqlite3.Connection,
    page_id: str,
    *,
    include_deleted: bool,
) -> str:
    deleted = "" if include_deleted else "AND deleted_at IS NULL"
    return "\n\n".join(
        str(block["content"])
        for block in connection.execute(
            f"""SELECT content FROM book_blocks
                WHERE page_id=? {deleted} ORDER BY position,id""",
            (page_id,),
        ).fetchall()
    )


def _next_timestamp(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as error:
        raise DatabaseMigrationError("book page updated_at is not a valid ISO timestamp") from error
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (
        (parsed.astimezone(timezone.utc) + timedelta(milliseconds=1))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _insert_book_page_snapshot(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    revision: int,
    content: str,
    created_at: str,
) -> None:
    values = (
        _version_id("book_page", row["id"], revision),
        row["id"],
        revision,
        row["book_id"],
        row["chapter_id"],
        row["title"],
        int(row["position"]),
        row["status"],
        int(row["source_drift_count"]),
        content,
        _hash_text(content),
        row["deleted_at"],
        created_at,
    )
    existing = connection.execute(
        "SELECT * FROM book_page_versions WHERE page_id=? AND revision_number=?",
        (row["id"], revision),
    ).fetchone()
    if existing is None:
        connection.execute(
            """INSERT INTO book_page_versions(
                   id,page_id,revision_number,book_id,chapter_id,title,position,status,
                   source_drift_count,content,content_hash,deleted_at,created_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            values,
        )
        return
    actual = tuple(existing[column] for column in (
        "id", "page_id", "revision_number", "book_id", "chapter_id", "title",
        "position", "status", "source_drift_count", "content", "content_hash",
        "deleted_at", "created_at",
    ))
    if actual != values:
        raise DatabaseMigrationError(
            f"existing book page snapshot conflicts with {row['id']} v{revision}"
        )


def _backfill_book_page(connection: sqlite3.Connection, row: sqlite3.Row) -> None:
    revision = int(row["revision"])
    legacy_content = _book_page_content(
        connection,
        row["id"],
        include_deleted=True,
    )
    _insert_book_page_snapshot(
        connection,
        row,
        revision=revision,
        content=legacy_content,
        created_at=row["updated_at"],
    )

    deleted_blocks = int(connection.execute(
        "SELECT COUNT(*) FROM book_blocks WHERE page_id=? AND deleted_at IS NOT NULL",
        (row["id"],),
    ).fetchone()[0])
    if not deleted_blocks:
        return

    # v7 included soft-deleted blocks in a page AssetRef. Retain that exact
    # timestamp-addressable snapshot, then advance the mutable page once so
    # every new AssetRef uses only visible blocks.
    next_revision = revision + 1
    next_updated_at = _next_timestamp(str(row["updated_at"]))
    connection.execute(
        "UPDATE book_pages SET revision=?,updated_at=? WHERE id=?",
        (next_revision, next_updated_at, row["id"]),
    )
    active_content = _book_page_content(
        connection,
        row["id"],
        include_deleted=False,
    )
    _insert_book_page_snapshot(
        connection,
        row,
        revision=next_revision,
        content=active_content,
        created_at=next_updated_at,
    )


def apply_schema_upgrade(connection: sqlite3.Connection) -> None:
    """Install v8 and snapshot every current v7 Entry and BookPage revision."""

    if not isinstance(connection, sqlite3.Connection):
        raise DatabaseMigrationError("Alembic did not provide a SQLite DB-API connection")
    original_row_factory = connection.row_factory
    connection.row_factory = sqlite3.Row
    try:
        for statement in _iter_sql_statements(SCHEMA_V8_DELTA):
            connection.execute(statement)
        for row in connection.execute("SELECT * FROM entries ORDER BY id").fetchall():
            _backfill_entry(connection, row)
        for row in connection.execute("SELECT * FROM book_pages ORDER BY id").fetchall():
            _backfill_book_page(connection, row)
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key,value) VALUES('schema_version',?)",
            (str(SCHEMA_VERSION_V8),),
        )
    finally:
        connection.row_factory = original_row_factory
