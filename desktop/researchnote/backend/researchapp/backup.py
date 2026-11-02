"""Portable, checksummed ResearchApp backup archives."""

from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
import stat
import tempfile
from typing import Any
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from .database import SCHEMA_VERSION
from .repository import Repository


BACKUP_FORMAT = "researchapp-backup-v3"
LEGACY_BACKUP_FORMAT = "researchapp-backup-v2"
RAW_SNAPSHOT_FORMAT = "researchapp-raw-snapshot-v1"
SUPPORTED_BACKUP_FORMATS = {
    LEGACY_BACKUP_FORMAT,
    BACKUP_FORMAT,
    RAW_SNAPSHOT_FORMAT,
}
STAGED_RESTORE_FORMAT = "researchapp-staged-restore-v1"
PENDING_RESTORE_MEMBER = "pending-restore.json"
LAST_RESTORE_MEMBER = "last-restore.json"
DATABASE_MEMBER = "database/researchapp.sqlite3"
CONTENT_MEMBER_PATTERN = re.compile(r"content/sha256/[0-9a-f]{2}/[0-9a-f]{62}\Z")
RECORD_MEMBER_PATTERN = re.compile(r"records/[a-z][a-z0-9_]*\.jsonl\Z")
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
MANIFEST_SIZE_LIMIT = 1024 * 1024
MIN_COMPATIBLE_SCHEMA_VERSION = 1
RECORDS_FORMAT = "researchapp-sqlite-jsonl-v1"
# These tables contain the portable source of truth. Search index rows are
# intentionally absent: they are rebuilt from source versions after restore.
PORTABLE_RECORD_TABLES = (
    "ai_proposals",
    "audit_log",
    "book_blocks",
    "book_chapters",
    "book_flashcard_progress",
    "book_page_notes",
    "book_page_versions",
    "book_pages",
    "book_proposals",
    "book_quiz_attempts",
    "book_spines",
    "books",
    "document_revisions",
    "documents",
    "entries",
    "entry_versions",
    "jobs",
    "knowledge_bases",
    "knowledge_source_versions",
    "knowledge_sources",
    "mastery_goals",
    "mastery_paths",
    "migration_runs",
    "model_profiles",
    "notebook_records",
    "notebook_record_versions",
    "notebooks",
    "page_chat_messages",
    "persona_versions",
    "personas",
    "question_attempts",
    "question_versions",
    "questions",
    "reading_progress",
    "research_qa_messages",
    "research_qa_sessions",
    "research_skill_versions",
    "research_skills",
    "schema_meta",
    "workspace_asset_links",
    "workspaces",
)
PORTABLE_RECORD_TABLES_V8 = tuple(
    table for table in PORTABLE_RECORD_TABLES
    if table != "workspace_asset_links"
)
PORTABLE_RECORD_TABLES_V7 = tuple(
    table for table in PORTABLE_RECORD_TABLES_V8
    if table not in {"book_page_versions", "entry_versions"}
)
PORTABLE_RECORD_TABLES_V6 = tuple(
    table for table in PORTABLE_RECORD_TABLES_V7
    if table not in {"notebook_record_versions", "question_versions"}
)
REQUIRED_AUTHORITATIVE_TABLES = {
    "schema_meta",
    "workspace_asset_links",
    "workspaces",
    "entries",
    "entry_versions",
    "documents",
    "document_revisions",
    "ai_proposals",
    "model_profiles",
    "migration_runs",
    "knowledge_bases",
    "knowledge_sources",
    "knowledge_source_versions",
    "notebooks",
    "notebook_records",
    "notebook_record_versions",
    "questions",
    "question_versions",
    "question_attempts",
    "mastery_paths",
    "mastery_goals",
    "personas",
    "persona_versions",
    "research_skills",
    "research_skill_versions",
    "research_qa_sessions",
    "research_qa_messages",
    "books",
    "book_proposals",
    "book_spines",
    "book_chapters",
    "book_pages",
    "book_page_versions",
    "book_blocks",
    "book_flashcard_progress",
    "book_page_notes",
    "book_quiz_attempts",
    "reading_progress",
    "page_chat_messages",
}
REQUIRED_AUTHORITATIVE_COLUMNS = {
    "schema_meta": {"key", "value"},
    "workspace_asset_links": {
        "workspace_id", "asset_kind", "asset_id", "created_at",
    },
    "workspaces": {"id", "name", "revision", "deleted_at"},
    "entries": {"id", "workspace_id", "kind", "title", "content_json", "revision"},
    "entry_versions": {
        "id", "entry_id", "revision_number", "workspace_id", "kind", "title",
        "content_json", "content_hash", "deleted_at", "created_at",
    },
    "documents": {"id", "title", "content", "content_hash", "revision", "current_revision_id"},
    "knowledge_bases": {"id", "name", "active_index_version_id", "revision"},
    "knowledge_sources": {
        "id",
        "knowledge_base_id",
        "current_version_id",
        "fingerprint",
        "revision",
    },
    "knowledge_source_versions": {
        "id",
        "source_id",
        "version_number",
        "blob_hash",
        "fingerprint",
        "extracted_text",
    },
    "notebook_records": {"id", "notebook_id", "content", "asset_refs_json", "revision"},
    "notebook_record_versions": {
        "id", "record_id", "revision_number", "title", "content",
        "asset_refs_json", "content_hash", "deleted_at", "created_at",
    },
    "questions": {"id", "prompt", "answer", "asset_refs_json", "revision"},
    "question_versions": {
        "id", "question_id", "revision_number", "prompt", "answer",
        "reference_answer", "explanation", "asset_refs_json", "content_hash",
        "deleted_at", "created_at",
    },
    "question_attempts": {
        "id", "question_id", "answer", "outcome", "grading_method", "grading_explanation",
    },
    "mastery_goals": {"id", "mastery_path_id", "title", "mastered", "revision"},
    "research_qa_sessions": {"id", "title", "revision", "deleted_at"},
    "research_qa_messages": {
        "id", "session_id", "role", "content", "source_anchors_json", "revision",
    },
    "persona_versions": {"id", "persona_id", "revision_number", "instructions"},
    "research_skill_versions": {
        "id", "skill_id", "revision_number", "content", "version",
    },
    "books": {"id", "title", "source_refs_json", "content_hash", "revision", "deleted_at"},
    "book_proposals": {"id", "book_id", "content_hash", "revision", "deleted_at"},
    "book_spines": {"id", "book_id", "content_hash", "revision", "deleted_at"},
    "book_chapters": {"id", "book_id", "content_hash", "revision", "deleted_at"},
    "book_pages": {"id", "book_id", "content_hash", "revision", "deleted_at"},
    "book_page_versions": {
        "id", "page_id", "revision_number", "book_id", "chapter_id", "title",
        "position", "status", "source_drift_count", "content", "content_hash",
        "deleted_at", "created_at",
    },
    "book_blocks": {
        "id", "page_id", "type", "content", "content_hash", "source_anchors_json",
        "revision", "deleted_at",
    },
    "reading_progress": {"book_id", "content_hash", "revision", "deleted_at"},
    "book_quiz_attempts": {
        "id", "block_id", "answer", "content_hash", "revision", "deleted_at",
    },
    "book_flashcard_progress": {
        "id", "block_id", "card_id", "due_at", "content_hash", "revision", "deleted_at",
    },
    "book_page_notes": {
        "id", "book_id", "page_id", "content_hash", "revision", "deleted_at",
    },
    "page_chat_messages": {
        "id", "book_id", "page_id", "content_hash", "revision", "deleted_at",
    },
}
RAW_IDENTITY_TABLES = REQUIRED_AUTHORITATIVE_TABLES | {
    "ai_proposals",
    "audit_log",
    "jobs",
    "knowledge_chunks",
    "knowledge_chunks_fts",
    "knowledge_index_versions",
    "migration_runs",
    "model_profiles",
}


def _portable_record_tables(schema_version: int) -> tuple[str, ...]:
    if schema_version >= 9:
        return PORTABLE_RECORD_TABLES
    if schema_version >= 8:
        return PORTABLE_RECORD_TABLES_V8
    if schema_version >= 7:
        return PORTABLE_RECORD_TABLES_V7
    return PORTABLE_RECORD_TABLES_V6


class BackupValidationError(ValueError):
    """The archive is corrupt or outside the portable backup contract."""


class RestoreError(RuntimeError):
    """A restore could not be completed safely."""


def _fsync_directory(directory: Path) -> None:
    """Persist a rename in ``directory`` after the archive itself is synced."""

    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    descriptor = os.open(directory, flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _raw_database_identity(database_path: Path) -> dict[str, Any]:
    """Describe an old ResearchApp database without requiring the current schema."""

    _sqlite_integrity_check(database_path)
    try:
        connection = sqlite3.connect(
            f"{database_path.as_uri()}?mode=ro",
            uri=True,
        )
        try:
            connection.execute("PRAGMA query_only=ON")
            tables = sorted(
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
                if not str(row[0]).startswith("sqlite_")
            )
            triggers = sorted(
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'"
                )
            )
            if triggers:
                raise BackupValidationError(
                    "raw ResearchApp snapshot contains unsupported triggers: "
                    + ", ".join(triggers)
                )
            if len(set(tables) & RAW_IDENTITY_TABLES) < 2:
                raise BackupValidationError(
                    "raw snapshot is not recognizably a ResearchApp database"
                )

            schema_meta_value: str | None = None
            if "schema_meta" in tables:
                columns = {
                    str(row[1])
                    for row in connection.execute('PRAGMA table_info("schema_meta")')
                }
                if not {"key", "value"} <= columns:
                    raise BackupValidationError(
                        "raw ResearchApp schema_meta table is structurally invalid"
                    )
                row = connection.execute(
                    "SELECT value FROM schema_meta WHERE key='schema_version'"
                ).fetchone()
                if row is not None:
                    schema_meta_value = str(row[0])

            alembic_revisions: list[str] = []
            if "alembic_version" in tables:
                columns = {
                    str(row[1])
                    for row in connection.execute('PRAGMA table_info("alembic_version")')
                }
                if "version_num" not in columns:
                    raise BackupValidationError(
                        "raw ResearchApp alembic_version table is structurally invalid"
                    )
                alembic_revisions = sorted(
                    str(row[0])
                    for row in connection.execute(
                        "SELECT version_num FROM alembic_version"
                    )
                )
        finally:
            connection.close()
    except BackupValidationError:
        raise
    except sqlite3.DatabaseError as error:
        raise BackupValidationError(
            f"raw ResearchApp schema cannot be inspected: {error}"
        ) from error

    schema_version: int | None
    try:
        schema_version = (
            int(schema_meta_value)
            if schema_meta_value is not None
            else None
        )
    except ValueError:
        schema_version = None
    table_digest = hashlib.sha256(
        ("\n".join(tables) + "\n").encode("utf-8")
    ).hexdigest()
    return {
        "schema_version": schema_version,
        "schema_meta_value": schema_meta_value,
        "alembic_revisions": alembic_revisions,
        "tables_sha256": table_digest,
        "table_count": len(tables),
    }


def _copy_sqlite_snapshot(source: Path, destination: Path) -> Path:
    """Use SQLite's online backup API so committed WAL data is included."""

    if source.is_symlink():
        raise BackupValidationError("refusing to snapshot a symbolic-link SQLite database")
    if not source.is_file():
        raise BackupValidationError(f"ResearchApp database does not exist: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_connection: sqlite3.Connection | None = None
    target_connection: sqlite3.Connection | None = None
    try:
        source_connection = sqlite3.connect(
            f"{source.as_uri()}?mode=ro",
            uri=True,
            timeout=30,
        )
        source_connection.execute("PRAGMA query_only=ON")
        target_connection = sqlite3.connect(destination)
        source_connection.backup(target_connection)
        target_connection.commit()
    except sqlite3.DatabaseError as error:
        raise BackupValidationError(
            f"ResearchApp SQLite snapshot failed: {error}"
        ) from error
    finally:
        if target_connection is not None:
            target_connection.close()
        if source_connection is not None:
            source_connection.close()
    with destination.open("rb") as snapshot:
        os.fsync(snapshot.fileno())
    return destination


def _quote_identifier(identifier: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", identifier):
        raise BackupValidationError(f"unsafe SQLite identifier: {identifier!r}")
    return f'"{identifier}"'


def _record_primary_key(connection: sqlite3.Connection, table_name: str) -> list[str]:
    table = _quote_identifier(table_name)
    columns = connection.execute(f"PRAGMA table_info({table})").fetchall()
    primary_key = [
        str(row[1])
        for row in sorted(columns, key=lambda row: int(row[5]) if row[5] else 0)
        if int(row[5]) > 0
    ]
    if not primary_key:
        raise BackupValidationError(
            f"portable record table {table_name!r} does not have a primary key"
        )
    return primary_key


def _portable_json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"$researchapp_base64": base64.b64encode(value).decode("ascii")}
    return value


def _record_object(row: sqlite3.Row) -> dict[str, Any]:
    return {key: _portable_json_value(row[key]) for key in row.keys()}


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as error:
        raise BackupValidationError(
            f"SQLite record cannot be represented as strict JSON: {error}"
        ) from error


def _write_jsonl_records(
    database_path: Path,
    records_root: Path,
) -> tuple[list[tuple[Path, str]], dict[str, Any]]:
    """Export a deterministic, human-auditable mirror of the staged SQLite DB."""

    records_root.mkdir(parents=True, exist_ok=True)
    files: list[tuple[Path, str]] = []
    table_manifest: dict[str, Any] = {}
    connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        existing_tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        missing = sorted(set(PORTABLE_RECORD_TABLES) - existing_tables)
        if missing:
            raise BackupValidationError(
                "cannot export portable records; missing tables: " + ", ".join(missing)
            )

        for table_name in PORTABLE_RECORD_TABLES:
            primary_key = _record_primary_key(connection, table_name)
            table = _quote_identifier(table_name)
            order_by = ", ".join(_quote_identifier(column) for column in primary_key)
            member_name = f"records/{table_name}.jsonl"
            destination = records_root / f"{table_name}.jsonl"
            row_count = 0
            with destination.open("x", encoding="utf-8", newline="\n") as output:
                for row in connection.execute(f"SELECT * FROM {table} ORDER BY {order_by}"):
                    output.write(_canonical_json(_record_object(row)))
                    output.write("\n")
                    row_count += 1
                output.flush()
                os.fsync(output.fileno())
            files.append((destination, member_name))
            table_manifest[table_name] = {
                "member": member_name,
                "primary_key": primary_key,
                "row_count": row_count,
            }
    finally:
        connection.close()

    return files, {
        "format": RECORDS_FORMAT,
        "encoding": "utf-8",
        "table_count": len(table_manifest),
        "tables": table_manifest,
    }


def _sqlite_integrity_check(database_path: Path) -> None:
    try:
        connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
        try:
            connection.execute("PRAGMA query_only=ON")
            results = [str(row[0]) for row in connection.execute("PRAGMA integrity_check")]
        finally:
            connection.close()
    except sqlite3.DatabaseError as error:
        raise BackupValidationError(f"backup SQLite database cannot be opened: {error}") from error
    if results != ["ok"]:
        detail = "; ".join(results[:5]) or "no integrity result"
        raise BackupValidationError(f"backup SQLite integrity_check failed: {detail}")


def _validate_researchapp_database(
    database_path: Path,
    manifest: dict[str, Any],
) -> None:
    """Reject structurally valid SQLite files that are not compatible ResearchApp data."""

    if manifest["format"] == RAW_SNAPSHOT_FORMAT:
        actual = _raw_database_identity(database_path)
        expected = manifest["raw_database"]
        if actual != expected:
            raise BackupValidationError(
                "raw snapshot manifest does not match the archived ResearchApp database"
            )
        return

    manifest_schema_version = int(manifest["schema_version"])
    try:
        connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
        try:
            connection.execute("PRAGMA query_only=ON")
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            triggers = sorted(
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='trigger'"
                )
            )
            if triggers:
                raise BackupValidationError(
                    "backup ResearchApp database contains unsupported triggers: "
                    + ", ".join(triggers)
                )
            required_tables = set(REQUIRED_AUTHORITATIVE_TABLES)
            if manifest_schema_version < 9:
                required_tables.discard("workspace_asset_links")
            if manifest_schema_version < 8:
                required_tables.difference_update(
                    {"entry_versions", "book_page_versions"}
                )
            if manifest_schema_version < 7:
                required_tables.difference_update(
                    {"notebook_record_versions", "question_versions"}
                )
            missing_tables = sorted(required_tables - tables)
            if missing_tables:
                raise BackupValidationError(
                    "backup is not a complete ResearchApp database; missing tables: "
                    + ", ".join(missing_tables)
                )
            for table_name, required_columns in REQUIRED_AUTHORITATIVE_COLUMNS.items():
                if table_name not in required_tables:
                    continue
                columns = {
                    str(row[1])
                    for row in connection.execute(f'PRAGMA table_info("{table_name}")')
                }
                missing_columns = sorted(required_columns - columns)
                if missing_columns:
                    raise BackupValidationError(
                        f"backup ResearchApp table {table_name!r} is missing columns: "
                        + ", ".join(missing_columns)
                    )
            row = connection.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()
        finally:
            connection.close()
    except BackupValidationError:
        raise
    except sqlite3.DatabaseError as error:
        raise BackupValidationError(
            f"backup ResearchApp schema cannot be inspected: {error}"
        ) from error

    if row is None:
        raise BackupValidationError("backup ResearchApp schema_version is missing")
    try:
        database_schema_version = int(str(row[0]))
    except (TypeError, ValueError) as error:
        raise BackupValidationError("backup ResearchApp schema_version is invalid") from error
    if database_schema_version != manifest_schema_version:
        raise BackupValidationError(
            "manifest schema_version does not match the archived ResearchApp database"
        )
    if not MIN_COMPATIBLE_SCHEMA_VERSION <= database_schema_version <= SCHEMA_VERSION:
        raise BackupValidationError(
            f"ResearchApp schema version {database_schema_version} is not compatible with "
            f"versions {MIN_COMPATIBLE_SCHEMA_VERSION}..{SCHEMA_VERSION}"
        )


def _strip_rebuildable_indexes(database_path: Path) -> None:
    """Remove search indexes from a staged database before it can be restored."""

    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA trusted_schema=OFF")
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
            )
        }
        connection.execute("BEGIN IMMEDIATE")
        if "knowledge_chunks_fts" in tables:
            connection.execute("DELETE FROM knowledge_chunks_fts")
        if "knowledge_chunks" in tables:
            connection.execute("DELETE FROM knowledge_chunks")
        if "knowledge_index_versions" in tables:
            connection.execute("DELETE FROM knowledge_index_versions")
        if "knowledge_bases" in tables:
            if "knowledge_sources" in tables:
                connection.execute(
                    """UPDATE knowledge_bases
                       SET active_index_version_id=NULL,
                           status=CASE
                               WHEN EXISTS(
                                   SELECT 1 FROM knowledge_sources AS source
                                   WHERE source.knowledge_base_id=knowledge_bases.id
                                     AND source.deleted_at IS NULL
                               ) THEN 'needs_index'
                               ELSE 'empty'
                           END"""
                )
            else:
                connection.execute(
                    "UPDATE knowledge_bases SET active_index_version_id=NULL,status='empty'"
                )
        connection.commit()
        # Deleted index pages must not remain recoverable in SQLite free pages.
        connection.execute("VACUUM")
    except sqlite3.DatabaseError as error:
        connection.rollback()
        raise BackupValidationError(
            f"backup SQLite index cleanup failed: {error}"
        ) from error
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    _sqlite_integrity_check(database_path)


def _validate_member(info: ZipInfo) -> None:
    name = info.filename
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (
        not name
        or normalized != name
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in name.split("/"))
        or any(part in {".", ".."} for part in path.parts)
    ):
        raise BackupValidationError(f"unsafe backup member path: {name!r}")
    if info.is_dir():
        raise BackupValidationError(f"directory members are not allowed: {name!r}")
    file_type = (info.external_attr >> 16) & 0o170000
    if file_type == stat.S_IFLNK:
        raise BackupValidationError(f"symbolic links are not allowed: {name!r}")
    if (
        name not in {"manifest.json", DATABASE_MEMBER}
        and not CONTENT_MEMBER_PATTERN.fullmatch(name)
        and not RECORD_MEMBER_PATTERN.fullmatch(name)
    ):
        raise BackupValidationError(f"backup member is outside the whitelist: {name!r}")


def _read_manifest(archive: ZipFile, info: ZipInfo) -> dict[str, Any]:
    if info.file_size > MANIFEST_SIZE_LIMIT:
        raise BackupValidationError("backup manifest exceeds the 1 MiB limit")
    try:
        value = json.loads(archive.read(info).decode("utf-8"))
    except (BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise BackupValidationError(f"backup manifest is unreadable: {error}") from error
    if not isinstance(value, dict):
        raise BackupValidationError("backup manifest must be a JSON object")
    backup_format = value.get("format")
    if not isinstance(backup_format, str) or backup_format not in SUPPORTED_BACKUP_FORMATS:
        raise BackupValidationError("unsupported backup format")
    if value.get("secrets_included") is not False:
        raise BackupValidationError("backup must explicitly exclude provider secrets")
    schema_version = value.get("schema_version")
    if backup_format == RAW_SNAPSHOT_FORMAT:
        if (
            schema_version is not None
            and (
                isinstance(schema_version, bool)
                or not isinstance(schema_version, int)
                or schema_version < 0
            )
        ):
            raise BackupValidationError(
                "raw snapshot schema_version must be a non-negative integer or null"
            )
        raw_database = value.get("raw_database")
        if not isinstance(raw_database, dict):
            raise BackupValidationError("raw snapshot database identity is missing")
        schema_meta_value = raw_database.get("schema_meta_value")
        alembic_revisions = raw_database.get("alembic_revisions")
        table_count = raw_database.get("table_count")
        if (
            raw_database.get("schema_version") != schema_version
            or (
                schema_meta_value is not None
                and (
                    not isinstance(schema_meta_value, str)
                    or len(schema_meta_value) > 128
                )
            )
            or not isinstance(alembic_revisions, list)
            or any(
                not isinstance(revision, str) or len(revision) > 128
                for revision in alembic_revisions
            )
            or not isinstance(raw_database.get("tables_sha256"), str)
            or not SHA256_PATTERN.fullmatch(raw_database["tables_sha256"])
            or isinstance(table_count, bool)
            or not isinstance(table_count, int)
            or table_count < 1
        ):
            raise BackupValidationError("raw snapshot database identity is invalid")
    elif (
        isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or not MIN_COMPATIBLE_SCHEMA_VERSION <= schema_version <= SCHEMA_VERSION
    ):
        raise BackupValidationError(
            f"backup manifest schema_version must be compatible with "
            f"{MIN_COMPATIBLE_SCHEMA_VERSION}..{SCHEMA_VERSION}"
        )
    checksums = value.get("checksums")
    if not isinstance(checksums, dict):
        raise BackupValidationError("backup manifest checksums must be an object")
    if any(
        not isinstance(name, str)
        or not isinstance(digest, str)
        or not SHA256_PATTERN.fullmatch(digest)
        for name, digest in checksums.items()
    ):
        raise BackupValidationError("backup manifest contains an invalid SHA-256 entry")
    return value


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number {value!r} is not allowed")


def _validate_record_manifest(
    manifest: dict[str, Any],
    payload_names: set[str],
) -> dict[str, Any] | None:
    record_members = {name for name in payload_names if RECORD_MEMBER_PATTERN.fullmatch(name)}
    if manifest["format"] in {LEGACY_BACKUP_FORMAT, RAW_SNAPSHOT_FORMAT}:
        if manifest.get("records") is not None or record_members:
            raise BackupValidationError(
                "this backup format must not claim JSONL record mirrors"
            )
        return None

    records = manifest.get("records")
    if not isinstance(records, dict):
        raise BackupValidationError("v3 backup manifest is missing records metadata")
    if records.get("format") != RECORDS_FORMAT or records.get("encoding") != "utf-8":
        raise BackupValidationError("backup records format or encoding is unsupported")
    tables = records.get("tables")
    if not isinstance(tables, dict):
        raise BackupValidationError("backup records tables must be an object")
    expected_tables = _portable_record_tables(int(manifest["schema_version"]))
    if set(tables) != set(expected_tables):
        raise BackupValidationError(
            "backup records table set does not match the portable schema"
        )
    table_count = records.get("table_count")
    if (
        isinstance(table_count, bool)
        or not isinstance(table_count, int)
        or table_count != len(expected_tables)
    ):
        raise BackupValidationError("backup records table_count is invalid")

    declared_members: set[str] = set()
    for table_name in expected_tables:
        metadata = tables[table_name]
        if not isinstance(metadata, dict):
            raise BackupValidationError(
                f"backup records metadata for {table_name!r} must be an object"
            )
        expected_member = f"records/{table_name}.jsonl"
        if metadata.get("member") != expected_member:
            raise BackupValidationError(
                f"backup records member for {table_name!r} is invalid"
            )
        primary_key = metadata.get("primary_key")
        if (
            not isinstance(primary_key, list)
            or not primary_key
            or any(
                not isinstance(column, str)
                or not re.fullmatch(r"[a-z][a-z0-9_]*", column)
                for column in primary_key
            )
        ):
            raise BackupValidationError(
                f"backup records primary key for {table_name!r} is invalid"
            )
        row_count = metadata.get("row_count")
        if isinstance(row_count, bool) or not isinstance(row_count, int) or row_count < 0:
            raise BackupValidationError(
                f"backup records row_count for {table_name!r} is invalid"
            )
        declared_members.add(expected_member)
    if declared_members != record_members:
        raise BackupValidationError(
            "backup records metadata does not match JSONL archive members"
        )
    return records


def _validate_jsonl_records(
    database_path: Path,
    payload_root: Path,
    records: dict[str, Any],
    table_names: tuple[str, ...],
) -> None:
    """Cross-check every JSONL row against the authoritative SQLite snapshot."""

    connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        for table_name in table_names:
            metadata = records["tables"][table_name]
            primary_key = _record_primary_key(connection, table_name)
            if metadata["primary_key"] != primary_key:
                raise BackupValidationError(
                    f"JSONL primary key metadata does not match SQLite table {table_name!r}"
                )
            table = _quote_identifier(table_name)
            database_count = int(
                connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            )
            if metadata["row_count"] != database_count:
                raise BackupValidationError(
                    f"JSONL row count does not match SQLite table {table_name!r}"
                )

            order_by = ", ".join(_quote_identifier(column) for column in primary_key)
            expected_rows = iter(
                connection.execute(f"SELECT * FROM {table} ORDER BY {order_by}")
            )
            record_path = payload_root.joinpath(
                *PurePosixPath(metadata["member"]).parts
            )
            line_count = 0
            try:
                with record_path.open("r", encoding="utf-8", newline="") as source:
                    for line_count, line in enumerate(source, start=1):
                        if not line.strip():
                            raise BackupValidationError(
                                f"JSONL {table_name!r} contains a blank line at {line_count}"
                            )
                        try:
                            record = json.loads(line, parse_constant=_reject_json_constant)
                        except (json.JSONDecodeError, ValueError) as error:
                            raise BackupValidationError(
                                f"JSONL {table_name!r} is invalid at line {line_count}: {error}"
                            ) from error
                        if not isinstance(record, dict):
                            raise BackupValidationError(
                                f"JSONL {table_name!r} line {line_count} must be an object"
                            )
                        expected = next(expected_rows, None)
                        if expected is None:
                            raise BackupValidationError(
                                f"JSONL row count does not match SQLite table {table_name!r}"
                            )
                        if _canonical_json(record) != _canonical_json(_record_object(expected)):
                            raise BackupValidationError(
                                f"JSONL row does not match SQLite table {table_name!r} "
                                f"at line {line_count}"
                            )
            except UnicodeDecodeError as error:
                raise BackupValidationError(
                    f"JSONL {table_name!r} is not valid UTF-8: {error}"
                ) from error
            if next(expected_rows, None) is not None or line_count != database_count:
                raise BackupValidationError(
                    f"JSONL row count does not match SQLite table {table_name!r}"
                )
    finally:
        connection.close()


def _payload_destination(root: Path, member_name: str) -> Path:
    if member_name == DATABASE_MEMBER:
        return root / "researchapp.sqlite3"
    return root.joinpath(*PurePosixPath(member_name).parts)


def _extract_and_verify(archive_path: Path, payload_root: Path) -> dict[str, Any]:
    try:
        with ZipFile(archive_path) as archive:
            infos = archive.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(set(names)):
                raise BackupValidationError("duplicate ZIP members are not allowed")
            for info in infos:
                _validate_member(info)
            by_name = {info.filename: info for info in infos}
            if "manifest.json" not in by_name or DATABASE_MEMBER not in by_name:
                raise BackupValidationError("backup is missing manifest.json or the SQLite database")
            manifest = _read_manifest(archive, by_name["manifest.json"])
            checksums = manifest["checksums"]
            payload_names = set(names) - {"manifest.json"}
            if set(checksums) != payload_names:
                raise BackupValidationError("manifest checksum entries do not match archive members")
            records = _validate_record_manifest(manifest, payload_names)

            payload_root.mkdir(parents=True, exist_ok=True)
            for member_name in sorted(payload_names):
                expected_digest = checksums[member_name]
                if CONTENT_MEMBER_PATTERN.fullmatch(member_name):
                    path_digest = member_name.removeprefix("content/sha256/").replace("/", "")
                    if expected_digest != path_digest:
                        raise BackupValidationError(
                            f"content-addressed member has a mismatched path: {member_name!r}"
                        )
                destination = _payload_destination(payload_root, member_name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                try:
                    with archive.open(by_name[member_name]) as source, destination.open("xb") as output:
                        while block := source.read(1024 * 1024):
                            digest.update(block)
                            output.write(block)
                        output.flush()
                        os.fsync(output.fileno())
                except BadZipFile as error:
                    raise BackupValidationError(
                        f"backup member is corrupt: {member_name!r}"
                    ) from error
                if digest.hexdigest() != expected_digest:
                    raise BackupValidationError(
                        f"SHA-256 mismatch for backup member: {member_name!r}"
                    )
    except BadZipFile as error:
        raise BackupValidationError(f"backup is not a valid ZIP archive: {error}") from error

    database_path = payload_root / "researchapp.sqlite3"
    _sqlite_integrity_check(database_path)
    _validate_researchapp_database(database_path, manifest)
    if records is not None:
        _validate_jsonl_records(
            database_path,
            payload_root,
            records,
            _portable_record_tables(int(manifest["schema_version"])),
        )
    return manifest


def _content_archive_files(content_dir: Path) -> list[tuple[Path, str]]:
    blob_root = content_dir / "sha256"
    files: list[tuple[Path, str]] = []
    if not blob_root.exists():
        return files
    if blob_root.is_symlink():
        raise BackupValidationError("content-addressed blob root must not be a symbolic link")
    for path in sorted(blob_root.rglob("*")):
        relative_path = path.relative_to(blob_root)
        archive_name = f"content/sha256/{relative_path}"
        if path.is_symlink():
            raise BackupValidationError(
                f"content-addressed blob must not be a symbolic link: {relative_path}"
            )
        if not path.is_file():
            continue
        if not CONTENT_MEMBER_PATTERN.fullmatch(archive_name):
            raise BackupValidationError(
                f"content-addressed blob has an invalid path: {relative_path}"
            )
        expected_digest = archive_name.removeprefix("content/sha256/").replace("/", "")
        if _sha256_path(path) != expected_digest:
            raise BackupValidationError(
                f"content-addressed blob failed integrity verification: {expected_digest}"
            )
        files.append((path, archive_name))
    return files


def _write_backup_archive(
    destination: Path,
    files: list[tuple[Path, str]],
    manifest: dict[str, Any],
) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_archive: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=destination.parent,
            delete=False,
        ) as archive_file:
            temporary_archive = Path(archive_file.name)

        with ZipFile(temporary_archive, "w", ZIP_DEFLATED) as archive:
            archive.writestr(
                "manifest.json",
                json.dumps(manifest, ensure_ascii=False, indent=2),
            )
            for path, archive_name in files:
                archive.write(path, archive_name)

        with temporary_archive.open("rb") as archive_file:
            os.fsync(archive_file.fileno())
        os.replace(temporary_archive, destination)
        temporary_archive = None
        _fsync_directory(destination.parent)
    finally:
        if temporary_archive is not None:
            temporary_archive.unlink(missing_ok=True)
    return destination


def create_raw_snapshot(
    database_path: str | Path,
    content_dir: str | Path,
    destination: str | Path,
) -> Path:
    """Create an exact, checksummed snapshot without upgrading an old schema."""

    source_database = Path(database_path).expanduser().resolve()
    source_content = Path(content_dir).expanduser().resolve()
    target = Path(destination).expanduser().resolve()
    with tempfile.TemporaryDirectory(prefix="researchapp-raw-snapshot-") as directory:
        temporary = Path(directory)
        database_copy = _copy_sqlite_snapshot(
            source_database,
            temporary / "researchapp.sqlite3",
        )
        raw_identity = _raw_database_identity(database_copy)
        files: list[tuple[Path, str]] = [
            (database_copy, DATABASE_MEMBER),
            *_content_archive_files(source_content),
        ]
        checksums = {
            archive_name: _sha256_path(path)
            for path, archive_name in files
        }
        manifest = {
            "format": RAW_SNAPSHOT_FORMAT,
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "schema_version": raw_identity["schema_version"],
            "raw_database": raw_identity,
            "checksums": checksums,
            "secrets_included": False,
            "excluded": [
                "provider_secrets",
                "http_session",
                "vector_indexes",
                "runtime_caches",
            ],
        }
        _write_backup_archive(target, files, manifest)
    return target


def create_backup(repository: Repository, destination: str | Path) -> Path:
    target = Path(destination).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary_archive: Path | None = None
    try:
        # The final archive must be built on the target filesystem.  Once its
        # bytes are durable, os.replace gives explicit destinations atomic
        # replacement semantics without exposing a partially written ZIP.
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
            delete=False,
        ) as archive_file:
            temporary_archive = Path(archive_file.name)

        with tempfile.TemporaryDirectory(prefix="researchapp-backup-") as directory:
            temporary = Path(directory)
            database_copy = repository.database.backup_to(temporary / "researchapp.sqlite3")
            _strip_rebuildable_indexes(database_copy)
            files: list[tuple[Path, str]] = [(database_copy, "database/researchapp.sqlite3")]
            record_files, records_manifest = _write_jsonl_records(
                database_copy,
                temporary / "records",
            )
            files.extend(record_files)
            if repository.content_store.blob_root.exists():
                for path in sorted(repository.content_store.blob_root.rglob("*")):
                    relative_path = path.relative_to(repository.content_store.blob_root)
                    archive_name = f"content/sha256/{relative_path}"
                    if (
                        path.is_file()
                        and not path.is_symlink()
                        and CONTENT_MEMBER_PATTERN.fullmatch(archive_name)
                    ):
                        files.append(
                            (
                                path,
                                archive_name,
                            )
                        )
            checksums = {
                archive_name: _sha256_path(path)
                for path, archive_name in files
            }
            manifest = {
                "format": BACKUP_FORMAT,
                "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                "schema_version": SCHEMA_VERSION,
                "counts": repository.counts(),
                "records": records_manifest,
                "checksums": checksums,
                "secrets_included": False,
                "excluded": [
                    "provider_secrets",
                    "http_session",
                    "search_indexes",
                    "vector_indexes",
                    "vector_caches",
                    "runtime_caches",
                ],
            }
            with ZipFile(temporary_archive, "w", ZIP_DEFLATED) as archive:
                archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
                for path, archive_name in files:
                    archive.write(path, archive_name)

        with temporary_archive.open("rb") as archive_file:
            os.fsync(archive_file.fileno())
        os.replace(temporary_archive, target)
        temporary_archive = None
        _fsync_directory(target.parent)
    finally:
        if temporary_archive is not None:
            temporary_archive.unlink(missing_ok=True)
    return target


def verify_backup(archive: str | Path) -> dict[str, Any]:
    """Fully verify a portable archive without changing a ResearchApp data root."""

    archive_path = Path(archive).expanduser().resolve()
    if not archive_path.is_file():
        raise BackupValidationError(f"backup archive does not exist: {archive_path}")
    with tempfile.TemporaryDirectory(prefix="researchapp-verify-") as directory:
        manifest = _extract_and_verify(archive_path, Path(directory) / "payload")
    return {
        "archive": str(archive_path),
        "format": manifest["format"],
        "created_at": manifest.get("created_at"),
        "members_verified": len(manifest["checksums"]),
        "manifest": manifest,
    }


def verify_raw_snapshot(archive: str | Path) -> dict[str, Any]:
    """Verify that an archive is an exact pre-upgrade ResearchApp snapshot."""

    result = verify_backup(archive)
    if result["format"] != RAW_SNAPSHOT_FORMAT:
        raise BackupValidationError("archive is not a raw ResearchApp snapshot")
    return result


def _atomic_move(source: Path, destination: Path) -> None:
    os.replace(source, destination)


def _path_exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _database_appears_busy(database_path: Path) -> bool:
    """Probe SQLite's own lock protocol without writing application data."""

    connection: sqlite3.Connection | None = None
    began = False
    try:
        connection = sqlite3.connect(
            f"{database_path.as_uri()}?mode=rw",
            uri=True,
            timeout=0,
            isolation_level=None,
        )
        connection.execute("PRAGMA busy_timeout=0")
        connection.execute("BEGIN EXCLUSIVE")
        began = True
        connection.execute("ROLLBACK")
        began = False
        return False
    except sqlite3.OperationalError as error:
        code = getattr(error, "sqlite_errorcode", None)
        return code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED} or any(
            marker in str(error).casefold() for marker in ("locked", "busy")
        )
    except sqlite3.DatabaseError:
        # A corrupt old database may still be safely replaced by a verified
        # backup; the OS-level lock probe below remains applicable.
        return False
    finally:
        if connection is not None:
            if began:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.DatabaseError:
                    pass
            connection.close()


@contextmanager
def _exclusive_restore_lock(target: Path):
    """Hold non-destructive file locks on an existing SQLite data root."""

    database_path = target / "researchapp.sqlite3"
    if not _path_exists(database_path):
        yield
        return
    if database_path.is_symlink():
        raise RestoreError("refusing to replace a symbolic-link SQLite database")
    if _database_appears_busy(database_path):
        raise RestoreError("restore target SQLite database appears to be in use")

    try:
        import fcntl
    except ImportError:  # pragma: no cover - ResearchApp currently targets macOS/Linux
        yield
        return

    descriptors: list[int] = []
    try:
        for candidate in (
            database_path,
            target / "researchapp.sqlite3-wal",
            target / "researchapp.sqlite3-shm",
        ):
            if not _path_exists(candidate):
                continue
            if candidate.is_symlink():
                raise RestoreError(
                    f"refusing to lock symbolic-link SQLite state: {candidate.name}"
                )
            descriptor = os.open(candidate, os.O_RDWR)
            try:
                fcntl.lockf(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                os.close(descriptor)
                if error.errno in {errno.EACCES, errno.EAGAIN}:
                    raise RestoreError(
                        "restore target SQLite database appears to be in use"
                    ) from error
                raise
            descriptors.append(descriptor)
        yield
    finally:
        for descriptor in reversed(descriptors):
            try:
                fcntl.lockf(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)


def _rollback_restore(
    *,
    staging_root: Path,
    installed: list[Path],
    moved_existing: list[tuple[Path, Path]],
) -> list[str]:
    failures: list[str] = []
    failed_install_root = staging_root / "failed-install"
    failed_install_root.mkdir(parents=True, exist_ok=True)
    for installed_path in reversed(installed):
        if not _path_exists(installed_path):
            continue
        quarantine = failed_install_root / installed_path.name
        try:
            _atomic_move(installed_path, quarantine)
        except OSError as error:
            failures.append(f"could not quarantine {installed_path.name}: {error}")
    for rollback_path, original_path in reversed(moved_existing):
        if not _path_exists(rollback_path):
            continue
        try:
            _atomic_move(rollback_path, original_path)
        except OSError as error:
            failures.append(f"could not restore {original_path.name}: {error}")
    return failures


def restore_backup(archive: str | Path, data_dir: str | Path) -> dict[str, Any]:
    """Verify and restore into an explicit, stopped ResearchApp data root.

    Only the authoritative SQLite database and content-addressed blobs are
    switched. Provider keys and the HTTP session token are never read from the
    archive, and rebuildable knowledge indexes are removed before installation.
    """

    requested_target = Path(data_dir).expanduser()
    if requested_target.is_symlink():
        raise RestoreError("restore data_dir must not be a symbolic link")
    target = requested_target.resolve()
    if target == Path(target.anchor) or target == Path.home().resolve():
        raise RestoreError("refusing to restore into a broad system or home directory")
    if target.exists() and not target.is_dir():
        raise RestoreError("restore data_dir exists but is not a directory")
    target.parent.mkdir(parents=True, exist_ok=True)

    archive_path = Path(archive).expanduser().resolve()
    if not archive_path.is_file():
        raise BackupValidationError(f"backup archive does not exist: {archive_path}")

    with tempfile.TemporaryDirectory(
        prefix=f".{target.name}.restore-",
        dir=target.parent,
    ) as directory:
        staging_root = Path(directory)
        payload_root = staging_root / "payload"
        manifest = _extract_and_verify(archive_path, payload_root)
        staged_database = payload_root / "researchapp.sqlite3"
        if manifest["format"] != RAW_SNAPSHOT_FORMAT:
            _strip_rebuildable_indexes(staged_database)
        staged_content = payload_root / "content"
        (staged_content / "sha256").mkdir(parents=True, exist_ok=True)

        target.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        rollback_root = target / f"restore-rollback-{stamp}"
        with _exclusive_restore_lock(target):
            rollback_root.mkdir(mode=0o700)

            managed_names = (
                "researchapp.sqlite3",
                "researchapp.sqlite3-wal",
                "researchapp.sqlite3-shm",
                "content",
                # Vector artifacts are derived from the active index rows that
                # were deliberately stripped from the portable database. Move
                # an existing tree into the same recoverable rollback bundle;
                # leaving it in place would retain stale source-derived data
                # and waste disk even though no restored DB row can query it.
                "vector-indexes",
            )
            moved_existing: list[tuple[Path, Path]] = []
            installed: list[Path] = []
            try:
                for name in managed_names:
                    original = target / name
                    if _path_exists(original):
                        rollback_path = rollback_root / name
                        _atomic_move(original, rollback_path)
                        moved_existing.append((rollback_path, original))

                installed_database = target / "researchapp.sqlite3"
                _atomic_move(staged_database, installed_database)
                installed.append(installed_database)
                installed_content = target / "content"
                _atomic_move(staged_content, installed_content)
                installed.append(installed_content)
                _fsync_directory(target)
                _fsync_directory(rollback_root)
            except BaseException as error:
                rollback_failures = _rollback_restore(
                    staging_root=staging_root,
                    installed=installed,
                    moved_existing=moved_existing,
                )
                try:
                    _fsync_directory(target)
                except OSError as sync_error:
                    rollback_failures.append(f"could not sync restored data directory: {sync_error}")
                if rollback_failures:
                    raise RestoreError(
                        "restore failed and automatic rollback was incomplete: "
                        + "; ".join(rollback_failures)
                    ) from error
                try:
                    rollback_root.rmdir()
                except OSError:
                    pass
                raise

    return {
        "status": "restored",
        "archive": str(archive_path),
        "data_dir": str(target),
        "rollback_dir": str(rollback_root),
        "format": manifest["format"],
        "search_indexes_restored": manifest["format"] == RAW_SNAPSHOT_FORMAT,
        "vector_indexes_restored": False,
        "secrets_restored": False,
    }


def _validated_data_root(data_dir: str | Path) -> Path:
    requested = Path(data_dir).expanduser()
    if requested.is_symlink():
        raise RestoreError("ResearchApp data_dir must not be a symbolic link")
    target = requested.resolve()
    if target == Path(target.anchor) or target == Path.home().resolve():
        raise RestoreError("refusing to use a broad system or home directory as data_dir")
    if target.exists() and not target.is_dir():
        raise RestoreError("ResearchApp data_dir exists but is not a directory")
    return target


def _managed_subdirectory(data_root: Path, name: str) -> Path:
    path = data_root / name
    if path.is_symlink():
        raise RestoreError(f"ResearchApp {name} directory must not be a symbolic link")
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def _atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
        )
        temporary = Path(temporary_name)
        os.chmod(temporary, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            json.dump(value, output, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        temporary = None
        os.chmod(path, 0o600)
        _fsync_directory(path.parent)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _stable_verify_archive(archive: Path) -> tuple[str, dict[str, Any]]:
    before = _sha256_path(archive)
    verified = verify_backup(archive)
    after = _sha256_path(archive)
    if before != after:
        raise BackupValidationError("backup archive changed while it was being verified")
    return after, verified


def _copy_archive_into_backups(
    source: Path,
    backups: Path,
    expected_digest: str,
) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    destination = backups / f"staged-restore-{stamp}-{expected_digest[:12]}.zip"
    temporary: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=backups,
        )
        temporary = Path(temporary_name)
        digest = hashlib.sha256()
        with source.open("rb") as input_stream, os.fdopen(descriptor, "wb") as output:
            while block := input_stream.read(1024 * 1024):
                digest.update(block)
                output.write(block)
            output.flush()
            os.fsync(output.fileno())
        if digest.hexdigest() != expected_digest:
            raise BackupValidationError("backup archive changed while it was being staged")
        os.replace(temporary, destination)
        temporary = None
        _fsync_directory(backups)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return destination


def _read_pending_restore(marker: Path) -> dict[str, Any]:
    if marker.is_symlink():
        raise RestoreError("pending restore marker must not be a symbolic link")
    try:
        if marker.stat().st_size > 64 * 1024:
            raise RestoreError("pending restore marker exceeds 64 KiB")
        value = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RestoreError(f"pending restore marker is unreadable: {error}") from error
    if not isinstance(value, dict) or set(value) != {
        "format",
        "archive",
        "archive_sha256",
        "requested_at",
    }:
        raise RestoreError("pending restore marker has an invalid structure")
    archive_name = value.get("archive")
    digest = value.get("archive_sha256")
    requested_at = value.get("requested_at")
    if (
        value.get("format") != STAGED_RESTORE_FORMAT
        or not isinstance(archive_name, str)
        or not archive_name
        or Path(archive_name).name != archive_name
        or "/" in archive_name
        or "\\" in archive_name
        or not archive_name.endswith(".zip")
        or not isinstance(digest, str)
        or not SHA256_PATTERN.fullmatch(digest)
        or not isinstance(requested_at, str)
        or len(requested_at) > 128
    ):
        raise RestoreError("pending restore marker has invalid values")
    return value


def _pending_archive(data_root: Path, marker: dict[str, Any]) -> Path:
    backups = _managed_subdirectory(data_root, "backups")
    archive = backups / marker["archive"]
    if archive.parent != backups or archive.is_symlink() or not archive.is_file():
        raise RestoreError(
            "pending restore archive must be a regular file directly inside data_dir/backups"
        )
    return archive


def stage_restore(archive: str | Path, data_dir: str | Path) -> dict[str, Any]:
    """Verify an archive, place it under ``data_dir/backups`` and queue restart restore."""

    data_root = _validated_data_root(data_dir)
    data_root.mkdir(parents=True, exist_ok=True)
    backups = _managed_subdirectory(data_root, "backups")
    runtime = _managed_subdirectory(data_root, "runtime")
    source = Path(archive).expanduser()
    if source.is_symlink():
        raise BackupValidationError("restore archive must not be a symbolic link")
    source = source.resolve()
    if not source.is_file():
        raise BackupValidationError(f"backup archive does not exist: {source}")

    digest, verified = _stable_verify_archive(source)
    pending = runtime / PENDING_RESTORE_MEMBER
    if pending.exists() or pending.is_symlink():
        existing = _read_pending_restore(pending)
        existing_archive = _pending_archive(data_root, existing)
        existing_digest, existing_verification = _stable_verify_archive(existing_archive)
        if existing["archive_sha256"] == digest == existing_digest:
            return {
                "status": "already_staged",
                "archive": str(existing_archive),
                "archive_sha256": digest,
                "format": existing_verification["format"],
                "restart_required": True,
            }
        raise RestoreError("another restore is already staged for this data root")

    if source.parent == backups:
        staged_archive = source
    else:
        staged_archive = _copy_archive_into_backups(source, backups, digest)
        try:
            copied_digest, copied_verification = _stable_verify_archive(staged_archive)
            if copied_digest != digest or copied_verification["format"] != verified["format"]:
                raise BackupValidationError("staged backup does not match the verified source")
        except Exception:
            staged_archive.unlink(missing_ok=True)
            raise

    marker = {
        "format": STAGED_RESTORE_FORMAT,
        "archive": staged_archive.name,
        "archive_sha256": digest,
        "requested_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    _atomic_write_json(pending, marker)
    return {
        "status": "staged",
        "archive": str(staged_archive),
        "archive_sha256": digest,
        "format": verified["format"],
        "restart_required": True,
    }


def _record_failed_staged_restore(
    runtime: Path,
    pending: Path,
    marker: dict[str, Any] | None,
    error: BaseException,
) -> Path | None:
    if not _path_exists(pending):
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    failed = runtime / f"failed-restore-{stamp}.json"
    try:
        os.replace(pending, failed)
        _fsync_directory(runtime)
        receipt = {
            **(marker or {}),
            "status": "failed",
            "failed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "error_type": type(error).__name__,
            "error": str(error)[:1000],
        }
        _atomic_write_json(failed, receipt)
    except OSError:
        return failed if failed.exists() else None
    return failed


def consume_staged_restore(data_dir: str | Path) -> dict[str, Any] | None:
    """Consume one verified restore before any database connection is initialized."""

    data_root = _validated_data_root(data_dir)
    runtime_path = data_root / "runtime"
    if not runtime_path.exists():
        return None
    if runtime_path.is_symlink() or not runtime_path.is_dir():
        raise RestoreError("ResearchApp runtime directory is unsafe")
    runtime = runtime_path.resolve()
    pending = runtime / PENDING_RESTORE_MEMBER
    if not _path_exists(pending):
        return None

    marker: dict[str, Any] | None = None
    try:
        marker = _read_pending_restore(pending)
        archive = _pending_archive(data_root, marker)
        digest, verified = _stable_verify_archive(archive)
        if digest != marker["archive_sha256"]:
            raise BackupValidationError("staged restore archive SHA-256 does not match its marker")
        result = restore_backup(archive, data_root)
    except (BackupValidationError, RestoreError, OSError, ValueError) as error:
        failed = _record_failed_staged_restore(runtime, pending, marker, error)
        suffix = f"; failure receipt: {failed}" if failed is not None else ""
        if "automatic rollback was incomplete" in str(error):
            message = (
                "staged restore failed and automatic rollback was incomplete; "
                "do not start ResearchApp until the failure receipt is reviewed"
            )
        else:
            message = "staged restore failed; the previous ResearchApp data was preserved"
        raise RestoreError(
            message + suffix
        ) from error

    receipt = {
        **marker,
        **result,
        "status": "consumed",
        "completed_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "verified_format": verified["format"],
    }
    last_restore = runtime / LAST_RESTORE_MEMBER
    os.replace(pending, last_restore)
    _fsync_directory(runtime)
    _atomic_write_json(last_restore, receipt)
    return receipt


def ensure_preupgrade_snapshot(
    repository: Repository,
    backups_dir: str | Path,
) -> Path | None:
    """Persist and verify one raw snapshot before an old schema can be upgraded."""

    status = repository.database.migration_status()
    if status["status"] in {"ready", "not_initialized"}:
        return None
    database_path = repository.database.path
    if not database_path.is_file():
        return None
    backups = Path(backups_dir).expanduser()
    if backups.is_symlink():
        raise RestoreError("ResearchApp backups directory must not be a symbolic link")
    backups.mkdir(parents=True, exist_ok=True)
    backups = backups.resolve()
    schema_label = status.get("schema_version")
    if not isinstance(schema_label, int):
        schema_label = "unknown"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    destination = backups / f"pre-upgrade-schema-{schema_label}-{stamp}.zip"
    try:
        create_raw_snapshot(
            database_path,
            repository.content_store.root,
            destination,
        )
        verify_raw_snapshot(destination)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return destination


def initialize_repository_safely(
    repository: Repository,
    data_dir: str | Path,
) -> dict[str, Any]:
    """Consume staged recovery and snapshot old SQLite before initialization."""

    data_root = _validated_data_root(data_dir)
    expected_database = data_root / "researchapp.sqlite3"
    expected_content = data_root / "content"
    if (
        repository.database.path != expected_database
        or repository.content_store.root != expected_content
    ):
        raise RestoreError("repository paths do not match the requested ResearchApp data root")
    staged_restore = consume_staged_restore(data_root)
    preupgrade = ensure_preupgrade_snapshot(repository, data_root / "backups")
    repository.initialize()
    return {
        "staged_restore": staged_restore,
        "pre_upgrade_snapshot": str(preupgrade) if preupgrade is not None else None,
    }


def managed_backup_path(data_dir: str | Path, filename: str) -> Path:
    """Resolve one regular ZIP directly below the authoritative backup folder."""

    if (
        not filename
        or Path(filename).name != filename
        or "/" in filename
        or "\\" in filename
        or not filename.endswith(".zip")
    ):
        raise BackupValidationError("backup filename is invalid")
    data_root = _validated_data_root(data_dir)
    backups = data_root / "backups"
    if backups.is_symlink():
        raise RestoreError("ResearchApp backups directory must not be a symbolic link")
    if not backups.is_dir():
        raise BackupValidationError("ResearchApp backups directory does not exist")
    archive = backups / filename
    if archive.is_symlink() or not archive.is_file():
        raise BackupValidationError("backup archive is not a regular managed file")
    return archive.resolve()


def list_managed_backups(data_dir: str | Path) -> list[dict[str, Any]]:
    """List local backup metadata without opening or extracting every archive."""

    data_root = _validated_data_root(data_dir)
    backups = data_root / "backups"
    if not backups.exists():
        return []
    if backups.is_symlink() or not backups.is_dir():
        raise RestoreError("ResearchApp backups directory is unsafe")
    result: list[dict[str, Any]] = []
    for archive in backups.iterdir():
        if (
            archive.is_symlink()
            or not archive.is_file()
            or not archive.name.endswith(".zip")
        ):
            continue
        metadata = archive.stat()
        result.append({
            "filename": archive.name,
            "bytes": metadata.st_size,
            "modified_at": datetime.fromtimestamp(
                metadata.st_mtime,
                timezone.utc,
            ).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        })
    return sorted(
        result,
        key=lambda item: (str(item["modified_at"]), str(item["filename"])),
        reverse=True,
    )


def verify_managed_backup(data_dir: str | Path, filename: str) -> dict[str, Any]:
    """Fully verify one catalog archive and return a stable scheduling validator."""

    archive = managed_backup_path(data_dir, filename)
    digest, verified = _stable_verify_archive(archive)
    manifest = verified["manifest"]
    return {
        "filename": archive.name,
        "archive_sha256": digest,
        "format": verified["format"],
        "created_at": verified["created_at"],
        "schema_version": manifest.get("schema_version"),
        "members_verified": verified["members_verified"],
        "counts": manifest.get("counts"),
        "secrets_included": False,
    }


def staged_restore_status(data_dir: str | Path) -> dict[str, Any] | None:
    """Read the queued restore marker without consuming it."""

    data_root = _validated_data_root(data_dir)
    runtime = data_root / "runtime"
    if not runtime.exists():
        return None
    if runtime.is_symlink() or not runtime.is_dir():
        raise RestoreError("ResearchApp runtime directory is unsafe")
    pending = runtime / PENDING_RESTORE_MEMBER
    if not _path_exists(pending):
        return None
    marker = _read_pending_restore(pending)
    archive = _pending_archive(data_root, marker)
    return {
        "status": "pending",
        "filename": archive.name,
        "archive_sha256": marker["archive_sha256"],
        "requested_at": marker["requested_at"],
        "restart_required": True,
    }


def cancel_staged_restore(
    data_dir: str | Path,
    expected_archive_sha256: str,
) -> dict[str, Any]:
    """Cancel one still-current marker while retaining its verified archive."""

    status = staged_restore_status(data_dir)
    if status is None:
        raise RestoreError("no staged restore exists")
    if expected_archive_sha256 != status["archive_sha256"]:
        raise RestoreError("staged restore validator is stale")
    data_root = _validated_data_root(data_dir)
    runtime = (data_root / "runtime").resolve()
    pending = runtime / PENDING_RESTORE_MEMBER
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    cancelled = runtime / f"cancelled-restore-{stamp}.json"
    os.replace(pending, cancelled)
    _fsync_directory(runtime)
    receipt = {
        **status,
        "status": "cancelled",
        "cancelled_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    _atomic_write_json(cancelled, receipt)
    return receipt
