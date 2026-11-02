"""Transactional trash purge with reachability-checked physical garbage collection."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
from threading import RLock
from typing import Any, Iterator, Mapping, Sequence

from .asset_versions import snapshot_entry
from .content_store import ContentStore
from .database import Database
from .errors import Conflict
from .vector_index import INDEX_ID_PATTERN, discard_vector_artifact


ACTIVE_JOB_STATUSES = frozenset({"queued", "running", "waiting_user"})
HISTORICAL_STATE_TABLES = frozenset({
    # These immutable rows record that a parent was deleted at one historical
    # revision. They are not independently recoverable trash items.
    "book_page_versions",
    "entry_versions",
    "notebook_record_versions",
    "question_versions",
})
GC_RECEIPT_FORMAT = "researchapp-trash-pending-gc-v1"
SQL_IDENTIFIER_PATTERN = re.compile(r"[a-z][a-z0-9_]*\Z")
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
FILE_URL_PATTERN = re.compile(r"/api/v1/files/([0-9a-f]{64})(?:[/?#]|$)")
CAS_JSON_KEYS = frozenset({
    "blobhash",
    "blobdigest",
    "contentsha256",
    "digest",
    "filehash",
    "originalcontentblob",
    "snapshotblob",
    "snapshothash",
    "sourcesnapshothash",
})
CHUNK_SIZE = 400


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _chunks(values: Sequence[str] | set[str]) -> Iterator[list[str]]:
    ordered = sorted(values)
    for offset in range(0, len(ordered), CHUNK_SIZE):
        yield ordered[offset:offset + CHUNK_SIZE]


def _normalize_etag(value: str) -> str:
    normalized = value.strip()
    if normalized.startswith("W/"):
        normalized = normalized[2:].strip()
    return normalized


def _validate_identifier(value: str) -> str:
    if not SQL_IDENTIFIER_PATTERN.fullmatch(value):
        raise RuntimeError(f"unsafe SQLite identifier: {value!r}")
    return value


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _json_cas_references(value: Any, *, key: str | None = None) -> set[str]:
    references: set[str] = set()
    if isinstance(value, Mapping):
        for child_key, child in value.items():
            references.update(_json_cas_references(child, key=str(child_key)))
    elif isinstance(value, list):
        for child in value:
            references.update(_json_cas_references(child))
    elif isinstance(value, str):
        references.update(FILE_URL_PATTERN.findall(value))
        normalized_key = re.sub(r"[^a-z0-9]", "", (key or "").lower())
        if normalized_key in CAS_JSON_KEYS and SHA256_PATTERN.fullmatch(value.lower()):
            references.add(value.lower())
    return references


def _text_cas_references(value: str) -> set[str]:
    references = set(FILE_URL_PATTERN.findall(value))
    stripped = value.lstrip()
    if stripped.startswith(("{", "[")):
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError):
            return references
        references.update(_json_cas_references(decoded))
    return references


def _json_contains_identity(value: Any, identities: set[str]) -> bool:
    if isinstance(value, Mapping):
        return any(_json_contains_identity(child, identities) for child in value.values())
    if isinstance(value, list):
        return any(_json_contains_identity(child, identities) for child in value)
    return isinstance(value, str) and value in identities


@dataclass(frozen=True)
class _ForeignKey:
    child_table: str
    child_column: str
    parent_table: str
    parent_column: str
    on_delete: str


@dataclass
class _PurgePlan:
    direct_ids: dict[str, set[str]]
    all_ids: dict[str, set[str]]
    primary_keys: dict[str, str]
    delete_order: list[str]
    fts_rowids: set[str]
    related_jobs: dict[str, dict[str, str]]
    candidate_blobs: set[str]
    index_version_ids: set[str]
    detached_references: dict[str, int]
    detached_rows: dict[str, set[str]]
    etag: str

    @property
    def active_jobs(self) -> list[dict[str, str]]:
        return [
            record
            for record in self.related_jobs.values()
            if record["status"] in ACTIVE_JOB_STATUSES
        ]


class TrashPurgeService:
    """Preview and permanently remove the current SQLite recycle-bin state."""

    def __init__(
        self,
        database: Database,
        content_store: ContentStore,
        *,
        data_dir: str | Path | None = None,
        vector_root: str | Path | None = None,
    ):
        self.database = database
        self.content_store = content_store
        self.data_dir = Path(data_dir or content_store.root.parent).expanduser().resolve()
        requested_vector_root = Path(
            vector_root or self.data_dir / "vector-indexes"
        ).expanduser()
        self.vector_root = Path(os.path.abspath(requested_vector_root))
        self.runtime_dir = self.data_dir / "runtime"
        self.receipt_path = self.runtime_dir / "trash-pending-gc.json"
        self._lock = RLock()
        self._validate_storage_roots()

    def _validate_storage_roots(self) -> None:
        backup_root = self.data_dir / "backups"
        for label, candidate in (
            ("content store", self.content_store.root),
            ("vector index", self.vector_root),
            ("runtime receipt", self.runtime_dir),
        ):
            if Path(candidate).is_symlink():
                raise ValueError(f"{label} must not be a symbolic link")
            resolved = Path(candidate).expanduser().resolve()
            try:
                relative = resolved.relative_to(self.data_dir)
            except ValueError as error:
                raise ValueError(f"{label} must remain inside the ResearchApp data root") from error
            if not relative.parts:
                raise ValueError(f"{label} must not equal the ResearchApp data root")
            try:
                resolved.relative_to(backup_root)
            except ValueError:
                pass
            else:
                raise ValueError(f"{label} must not overlap the backup directory")
        if self.runtime_dir.exists() and self.runtime_dir.is_symlink():
            raise ValueError("runtime directory must not be a symbolic link")

    @staticmethod
    def _table_metadata(
        connection: sqlite3.Connection,
    ) -> tuple[dict[str, list[str]], dict[str, str]]:
        columns: dict[str, list[str]] = {}
        primary_keys: dict[str, str] = {}
        rows = connection.execute(
            """SELECT name FROM sqlite_schema
               WHERE type='table' AND name NOT LIKE 'sqlite_%'
                 AND name NOT LIKE 'knowledge_chunks_fts_%'
               ORDER BY name"""
        ).fetchall()
        for row in rows:
            table = str(row["name"])
            if table == "knowledge_chunks_fts":
                continue
            _validate_identifier(table)
            metadata = connection.execute(f"PRAGMA table_info({table})").fetchall()
            columns[table] = [str(item["name"]) for item in metadata]
            keys = sorted(
                ((int(item["pk"]), str(item["name"])) for item in metadata if int(item["pk"])),
                key=lambda item: item[0],
            )
            if len(keys) == 1:
                primary_keys[table] = keys[0][1]
        return columns, primary_keys

    @staticmethod
    def _foreign_keys(
        connection: sqlite3.Connection,
        tables: Sequence[str],
    ) -> list[_ForeignKey]:
        result: list[_ForeignKey] = []
        for child in tables:
            for row in connection.execute(f"PRAGMA foreign_key_list({child})").fetchall():
                parent = str(row["table"])
                child_column = str(row["from"])
                parent_column = str(row["to"])
                if not all(SQL_IDENTIFIER_PATTERN.fullmatch(value) for value in (
                    child, parent, child_column, parent_column,
                )):
                    raise RuntimeError("SQLite schema contains an unsafe foreign-key identifier")
                result.append(_ForeignKey(
                    child_table=child,
                    child_column=child_column,
                    parent_table=parent,
                    parent_column=parent_column,
                    on_delete=str(row["on_delete"]).upper(),
                ))
        return result

    @staticmethod
    def _matching_child_ids(
        connection: sqlite3.Connection,
        *,
        child_table: str,
        child_key: str,
        child_column: str,
        parent_ids: set[str],
    ) -> set[str]:
        result: set[str] = set()
        for batch in _chunks(parent_ids):
            placeholders = ",".join("?" for _ in batch)
            result.update(
                str(row[0])
                for row in connection.execute(
                    f"""SELECT {child_key} FROM {child_table}
                        WHERE {child_column} IN ({placeholders})""",
                    tuple(batch),
                ).fetchall()
            )
        return result

    @staticmethod
    def _fetch_rows(
        connection: sqlite3.Connection,
        table: str,
        primary_key: str,
        identifiers: set[str],
    ) -> Iterator[sqlite3.Row]:
        for batch in _chunks(identifiers):
            placeholders = ",".join("?" for _ in batch)
            yield from connection.execute(
                f"""SELECT * FROM {table} WHERE {primary_key} IN ({placeholders})
                    ORDER BY {primary_key}""",
                tuple(batch),
            ).fetchall()

    @staticmethod
    def _delete_order(
        candidate_tables: set[str],
        foreign_keys: Sequence[_ForeignKey],
    ) -> list[str]:
        children: dict[str, set[str]] = {}
        for foreign_key in foreign_keys:
            if foreign_key.on_delete == "CASCADE":
                children.setdefault(foreign_key.parent_table, set()).add(
                    foreign_key.child_table
                )
        order: list[str] = []
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(table: str) -> None:
            if table in visited:
                return
            if table in visiting:
                raise RuntimeError("cyclic cascading foreign keys prevent safe trash purge")
            visiting.add(table)
            for child in sorted(children.get(table, set())):
                if child in candidate_tables:
                    visit(child)
            visiting.remove(table)
            visited.add(table)
            order.append(table)

        for table in sorted(candidate_tables):
            visit(table)
        return order

    @staticmethod
    def _row_cas_references(table: str, record: Mapping[str, Any]) -> set[str]:
        references: set[str] = set()
        for column, value in record.items():
            if not isinstance(value, str):
                continue
            normalized_column = re.sub(r"[^a-z0-9]", "", column.lower())
            if (
                normalized_column in CAS_JSON_KEYS
                and SHA256_PATTERN.fullmatch(value.lower())
            ):
                references.add(value.lower())
            references.update(_text_cas_references(value))
        if table == "knowledge_source_versions":
            value = str(record.get("blob_hash") or "").lower()
            if SHA256_PATTERN.fullmatch(value):
                references.add(value)
        if table == "migration_runs":
            value = str(record.get("snapshot_hash") or "").lower()
            if SHA256_PATTERN.fullmatch(value):
                references.add(value)
        return references

    def _build_plan(self, connection: sqlite3.Connection) -> _PurgePlan:
        columns, primary_keys = self._table_metadata(connection)
        foreign_keys = self._foreign_keys(connection, sorted(columns))
        direct_ids: dict[str, set[str]] = {}
        for table, table_columns in columns.items():
            if (
                "deleted_at" not in table_columns
                or table in HISTORICAL_STATE_TABLES
                or table not in primary_keys
            ):
                continue
            primary_key = primary_keys[table]
            identifiers = {
                str(row[0])
                for row in connection.execute(
                    f"""SELECT {primary_key} FROM {table}
                        WHERE deleted_at IS NOT NULL ORDER BY {primary_key}"""
                ).fetchall()
            }
            if identifiers:
                direct_ids[table] = identifiers

        all_ids = {table: set(values) for table, values in direct_ids.items()}
        changed = True
        while changed:
            changed = False
            for foreign_key in foreign_keys:
                if foreign_key.on_delete != "CASCADE":
                    continue
                parent_ids = all_ids.get(foreign_key.parent_table)
                child_key = primary_keys.get(foreign_key.child_table)
                parent_key = primary_keys.get(foreign_key.parent_table)
                if (
                    not parent_ids
                    or child_key is None
                    or parent_key != foreign_key.parent_column
                ):
                    continue
                matched = self._matching_child_ids(
                    connection,
                    child_table=foreign_key.child_table,
                    child_key=child_key,
                    child_column=foreign_key.child_column,
                    parent_ids=parent_ids,
                )
                existing = all_ids.setdefault(foreign_key.child_table, set())
                before = len(existing)
                existing.update(matched)
                changed = changed or len(existing) != before
        all_ids = {table: values for table, values in all_ids.items() if values}

        detached_references: dict[str, int] = {}
        detached_rows: dict[str, set[str]] = {}
        for foreign_key in foreign_keys:
            if foreign_key.on_delete != "SET NULL":
                continue
            parent_ids = all_ids.get(foreign_key.parent_table)
            child_key = primary_keys.get(foreign_key.child_table)
            parent_key = primary_keys.get(foreign_key.parent_table)
            if (
                not parent_ids
                or child_key is None
                or parent_key != foreign_key.parent_column
            ):
                continue
            matched = self._matching_child_ids(
                connection,
                child_table=foreign_key.child_table,
                child_key=child_key,
                child_column=foreign_key.child_column,
                parent_ids=parent_ids,
            )
            matched.difference_update(all_ids.get(foreign_key.child_table, set()))
            if matched:
                key = f"{foreign_key.child_table}.{foreign_key.child_column}"
                detached_references[key] = len(matched)
                detached_rows.setdefault(foreign_key.child_table, set()).update(matched)

        state = hashlib.sha256()
        candidate_blobs: set[str] = set()
        index_version_ids = set(all_ids.get("knowledge_index_versions", set()))
        related_job_ids: set[str] = set()
        entity_ids = {
            identifier
            for identifiers in all_ids.values()
            for identifier in identifiers
        }
        for table in sorted(all_ids):
            primary_key = primary_keys[table]
            for row in self._fetch_rows(connection, table, primary_key, all_ids[table]):
                record = dict(row)
                state.update(table.encode())
                state.update(b"\0")
                state.update(_canonical_json(record).encode())
                state.update(b"\0")
                candidate_blobs.update(self._row_cas_references(table, record))
                if table in {"ai_proposals", "page_chat_messages"} and record.get("job_id"):
                    related_job_ids.add(str(record["job_id"]))

        for table in sorted(detached_rows):
            primary_key = primary_keys[table]
            for row in self._fetch_rows(
                connection, table, primary_key, detached_rows[table]
            ):
                state.update(b"detach\0")
                state.update(table.encode())
                state.update(b"\0")
                state.update(_canonical_json(dict(row)).encode())
                state.update(b"\0")

        fts_rowids: set[str] = set()
        chunk_ids = all_ids.get("knowledge_chunks", set())
        for field, identifiers in (
            ("chunk_id", chunk_ids),
            ("index_version_id", index_version_ids),
        ):
            for batch in _chunks(identifiers):
                placeholders = ",".join("?" for _ in batch)
                fts_rowids.update(
                    str(row[0])
                    for row in connection.execute(
                        f"""SELECT rowid FROM knowledge_chunks_fts
                            WHERE {field} IN ({placeholders})""",
                        tuple(batch),
                    ).fetchall()
                )
        for batch in _chunks(fts_rowids):
            placeholders = ",".join("?" for _ in batch)
            for row in connection.execute(
                f"""SELECT rowid,chunk_id,index_version_id,search_text
                    FROM knowledge_chunks_fts WHERE rowid IN ({placeholders})
                    ORDER BY rowid""",
                tuple(batch),
            ).fetchall():
                state.update(b"knowledge_chunks_fts\0")
                state.update(_canonical_json(dict(row)).encode())
                state.update(b"\0")

        related_jobs: dict[str, dict[str, str]] = {}
        for row in connection.execute("SELECT * FROM jobs ORDER BY id").fetchall():
            record = dict(row)
            related = str(record["id"]) in related_job_ids
            for field in ("payload_json", "result_json"):
                raw = record.get(field)
                if related or not isinstance(raw, str):
                    continue
                try:
                    decoded = json.loads(raw)
                except (TypeError, ValueError):
                    related = any(identifier in raw for identifier in entity_ids)
                else:
                    related = _json_contains_identity(decoded, entity_ids)
            if not related:
                continue
            identifier = str(record["id"])
            related_jobs[identifier] = {
                "id": identifier,
                "kind": str(record["kind"]),
                "status": str(record["status"]),
            }
            state.update(b"jobs\0")
            state.update(_canonical_json(record).encode())
            state.update(b"\0")
            candidate_blobs.update(self._row_cas_references("jobs", record))

        state.update(_canonical_json({
            "direct": {table: sorted(values) for table, values in sorted(direct_ids.items())},
            "all": {table: sorted(values) for table, values in sorted(all_ids.items())},
            "detached": detached_references,
        }).encode())
        return _PurgePlan(
            direct_ids=direct_ids,
            all_ids=all_ids,
            primary_keys=primary_keys,
            delete_order=self._delete_order(set(all_ids), foreign_keys),
            fts_rowids=fts_rowids,
            related_jobs=related_jobs,
            candidate_blobs=candidate_blobs,
            index_version_ids=index_version_ids,
            detached_references=detached_references,
            detached_rows=detached_rows,
            etag=f'"trash-{state.hexdigest()}"',
        )

    def _blob_summary(self, digests: set[str]) -> tuple[int, int, int]:
        files = 0
        bytes_total = 0
        unsafe = 0
        for digest in sorted(digests):
            try:
                path = self.content_store.path_for(digest)
                metadata = path.lstat()
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                unsafe += 1
                continue
            if stat.S_ISREG(metadata.st_mode) and not path.is_symlink():
                files += 1
                bytes_total += int(metadata.st_size)
            else:
                unsafe += 1
        return files, bytes_total, unsafe

    def _vector_summary(self, identifiers: set[str]) -> tuple[int, int, int, int]:
        directories = 0
        files = 0
        bytes_total = 0
        unsafe = 0
        for identifier in sorted(identifiers):
            directory = self.vector_root / identifier
            if not directory.exists() and not directory.is_symlink():
                continue
            if directory.is_symlink() or not directory.is_dir():
                unsafe += 1
                continue
            directories += 1
            pending = [directory]
            try:
                while pending:
                    current = pending.pop()
                    with os.scandir(current) as entries:
                        for entry in entries:
                            metadata = entry.stat(follow_symlinks=False)
                            if stat.S_ISLNK(metadata.st_mode):
                                raise OSError("symbolic link")
                            if stat.S_ISDIR(metadata.st_mode):
                                pending.append(Path(entry.path))
                            elif stat.S_ISREG(metadata.st_mode):
                                files += 1
                                bytes_total += int(metadata.st_size)
                            else:
                                raise OSError("unsupported file type")
            except OSError:
                unsafe += 1
        return directories, files, bytes_total, unsafe

    def _load_receipt(self) -> list[dict[str, Any]]:
        if not self.receipt_path.exists():
            return []
        if self.receipt_path.is_symlink():
            raise RuntimeError("trash GC receipt must not be a symbolic link")
        try:
            decoded = json.loads(self.receipt_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise RuntimeError("trash GC receipt is unreadable") from error
        if not isinstance(decoded, dict) or decoded.get("format") != GC_RECEIPT_FORMAT:
            raise RuntimeError("trash GC receipt format is invalid")
        items = decoded.get("items")
        if not isinstance(items, list):
            raise RuntimeError("trash GC receipt items are invalid")
        validated: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for raw in items:
            if not isinstance(raw, dict):
                raise RuntimeError("trash GC receipt item is invalid")
            kind = str(raw.get("kind") or "")
            key = str(raw.get("key") or "")
            valid_key = (
                SHA256_PATTERN.fullmatch(key)
                if kind == "cas_blob"
                else INDEX_ID_PATTERN.fullmatch(key)
                if kind == "vector_index"
                else None
            )
            identity = (kind, key)
            if not valid_key or identity in seen:
                raise RuntimeError("trash GC receipt contains an invalid target")
            seen.add(identity)
            validated.append({
                "kind": kind,
                "key": key,
                "bytes": max(0, int(raw.get("bytes") or 0)),
                "attempts": max(0, int(raw.get("attempts") or 0)),
                "createdAt": str(raw.get("createdAt") or _utc_now()),
                "updatedAt": str(raw.get("updatedAt") or _utc_now()),
                "lastError": str(raw.get("lastError") or "")[:500],
            })
        return validated

    def _write_receipt(self, items: list[dict[str, Any]]) -> None:
        if not items:
            try:
                self.receipt_path.unlink()
            except FileNotFoundError:
                return
            _fsync_directory(self.runtime_dir)
            return
        if self.runtime_dir.exists() and self.runtime_dir.is_symlink():
            raise RuntimeError("runtime directory must not be a symbolic link")
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        payload = _canonical_json({
            "format": GC_RECEIPT_FORMAT,
            "updatedAt": _utc_now(),
            "items": sorted(items, key=lambda item: (item["kind"], item["key"])),
        }).encode("utf-8")
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".trash-pending-gc-", dir=self.runtime_dir
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.receipt_path)
            _fsync_directory(self.runtime_dir)
        finally:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    def _stage_gc(self, plan: _PurgePlan) -> None:
        now = _utc_now()
        existing = {
            (item["kind"], item["key"]): item
            for item in self._load_receipt()
        }
        for digest in sorted(plan.candidate_blobs):
            path = self.content_store.path_for(digest)
            if not path.exists() and not path.is_symlink():
                continue
            try:
                size = int(path.lstat().st_size)
            except OSError:
                size = 0
            existing.setdefault(("cas_blob", digest), {
                "kind": "cas_blob",
                "key": digest,
                "bytes": size,
                "attempts": 0,
                "createdAt": now,
                "updatedAt": now,
                "lastError": "",
            })
        for identifier in sorted(plan.index_version_ids):
            directory = self.vector_root / identifier
            if not directory.exists() and not directory.is_symlink():
                continue
            existing.setdefault(("vector_index", identifier), {
                "kind": "vector_index",
                "key": identifier,
                "bytes": 0,
                "attempts": 0,
                "createdAt": now,
                "updatedAt": now,
                "lastError": "",
            })
        self._write_receipt(list(existing.values()))

    @staticmethod
    def _delete_identifiers(
        connection: sqlite3.Connection,
        table: str,
        primary_key: str,
        identifiers: set[str],
    ) -> int:
        deleted = 0
        for batch in _chunks(identifiers):
            placeholders = ",".join("?" for _ in batch)
            deleted += int(connection.execute(
                f"DELETE FROM {table} WHERE {primary_key} IN ({placeholders})",
                tuple(batch),
            ).rowcount)
        return deleted

    def _pending_summary(self) -> dict[str, Any]:
        items = self._load_receipt()
        counts = Counter(str(item["kind"]) for item in items)
        return {
            "items": len(items),
            "casBlobs": counts["cas_blob"],
            "vectorIndexes": counts["vector_index"],
            "bytes": sum(int(item["bytes"]) for item in items),
            "maxAttempts": max((int(item["attempts"]) for item in items), default=0),
        }

    def _present_summary(self, plan: _PurgePlan) -> dict[str, Any]:
        direct_counts = {
            table: len(values) for table, values in sorted(plan.direct_ids.items())
        }
        entity_counts = {
            table: len(values) for table, values in sorted(plan.all_ids.items())
        }
        dependency_counts = {
            table: len(values - plan.direct_ids.get(table, set()))
            for table, values in sorted(plan.all_ids.items())
            if values - plan.direct_ids.get(table, set())
        }
        status_counts = Counter(
            record["status"] for record in plan.related_jobs.values()
        )
        blob_files, blob_bytes, unsafe_blobs = self._blob_summary(plan.candidate_blobs)
        vector_dirs, vector_files, vector_bytes, unsafe_vectors = self._vector_summary(
            plan.index_version_ids
        )
        active_jobs = sorted(
            plan.active_jobs, key=lambda item: (item["status"], item["kind"], item["id"])
        )
        return {
            "etag": plan.etag,
            "canPurge": not active_jobs,
            "directCounts": direct_counts,
            "dependencyCounts": dependency_counts,
            "entityCounts": entity_counts,
            "totalEntityRows": sum(entity_counts.values()),
            "ftsRows": len(plan.fts_rowids),
            "detachedReferences": dict(sorted(plan.detached_references.items())),
            "jobs": {
                "related": len(plan.related_jobs),
                "statusCounts": dict(sorted(status_counts.items())),
                "active": active_jobs,
            },
            "files": {
                "casBlobs": blob_files,
                "casBytes": blob_bytes,
                "vectorDirectories": vector_dirs,
                "vectorFiles": vector_files,
                "vectorBytes": vector_bytes,
                "unsafePaths": unsafe_blobs + unsafe_vectors,
            },
            "pendingGc": self._pending_summary(),
        }

    def summary(self) -> dict[str, Any]:
        with self._lock:
            with self.database.transaction(immediate=False) as connection:
                plan = self._build_plan(connection)
            return self._present_summary(plan)

    def purge(self, *, expected_etag: str) -> dict[str, Any]:
        """Permanently remove the exact previewed trash state."""

        with self._lock:
            with self.database.transaction() as connection:
                plan = self._build_plan(connection)
                if not expected_etag:
                    raise Conflict("if_match_required", "If-Match is required to empty trash")
                if _normalize_etag(expected_etag) != plan.etag:
                    raise Conflict("stale_trash", "The recycle-bin state has changed")
                if plan.active_jobs:
                    raise Conflict(
                        "trash_jobs_active",
                        f"{len(plan.active_jobs)} related jobs must finish or be cancelled",
                    )

                fts_deleted = self._delete_identifiers(
                    connection,
                    "knowledge_chunks_fts",
                    "rowid",
                    plan.fts_rowids,
                )
                if fts_deleted != len(plan.fts_rowids):
                    raise RuntimeError("FTS trash reconciliation failed")

                # A normally deleted workspace has already detached its entries.
                # Older/imported stores may still reach this SET NULL path during
                # physical purge; make that domain mutation revisioned before the
                # parent row disappears.
                detached_entry_ids = plan.detached_rows.get("entries", set())
                for batch in _chunks(detached_entry_ids):
                    placeholders = ",".join("?" for _ in batch)
                    updated = connection.execute(
                        f"""UPDATE entries SET workspace_id=NULL,
                               revision=revision+1,updated_at=?
                            WHERE id IN ({placeholders}) AND workspace_id IS NOT NULL""",
                        (_utc_now(), *batch),
                    ).rowcount
                    if updated != len(batch):
                        raise RuntimeError("entry detachment reconciliation failed")
                    for entry_id in batch:
                        snapshot_entry(connection, entry_id)

                deleted_by_table: dict[str, int] = {}
                for table in plan.delete_order:
                    deleted = self._delete_identifiers(
                        connection,
                        table,
                        plan.primary_keys[table],
                        plan.all_ids[table],
                    )
                    expected = len(plan.all_ids[table])
                    if deleted != expected:
                        raise RuntimeError(
                            f"trash reconciliation failed for {table}: {deleted} != {expected}"
                        )
                    deleted_by_table[table] = deleted

                orphan_workspace_links = 0
                for asset_kind, table in (
                    ("document", "documents"),
                    ("knowledge_base", "knowledge_bases"),
                    ("notebook", "notebooks"),
                    ("question", "questions"),
                    ("book", "books"),
                ):
                    orphan_workspace_links += int(connection.execute(
                        f"""DELETE FROM workspace_asset_links
                            WHERE asset_kind=?
                              AND NOT EXISTS(
                                SELECT 1 FROM {table}
                                WHERE {table}.id=workspace_asset_links.asset_id
                              )""",
                        (asset_kind,),
                    ).rowcount)

                jobs_deleted = self._delete_identifiers(
                    connection,
                    "jobs",
                    "id",
                    set(plan.related_jobs),
                )
                if jobs_deleted != len(plan.related_jobs):
                    raise RuntimeError("related job trash reconciliation failed")

                connection.execute(
                    """INSERT INTO audit_log(
                           action,entity_type,entity_id,details_json,created_at
                       ) VALUES('purge','trash','all',?,?)""",
                    (
                        _canonical_json({
                            "summary_etag": plan.etag,
                            "entity_counts": deleted_by_table,
                            "fts_rows": fts_deleted,
                            "jobs": jobs_deleted,
                            "workspace_asset_links": orphan_workspace_links,
                        }),
                        _utc_now(),
                    ),
                )
                # Persist intent before committing SQLite. A crash before
                # commit is harmless: retry checks reachability and preserves
                # every blob/index still referenced by the rolled-back store.
                self._stage_gc(plan)

            gc_result = self.retry_pending_gc()
            remaining = self.summary()
            return {
                "status": "pending_gc" if gc_result["pendingItems"] else "completed",
                "summaryEtag": plan.etag,
                "database": {
                    "tables": dict(sorted(deleted_by_table.items())),
                    "entityRows": sum(deleted_by_table.values()),
                    "ftsRows": fts_deleted,
                    "jobs": jobs_deleted,
                },
                "files": gc_result,
                "remaining": {
                    "trashRows": remaining["totalEntityRows"],
                    "relatedJobs": remaining["jobs"]["related"],
                    "pendingGcItems": remaining["pendingGc"]["items"],
                    "etag": remaining["etag"],
                },
            }

    def _reachable_cas(
        self,
        connection: sqlite3.Connection,
        candidates: set[str],
    ) -> set[str]:
        if not candidates:
            return set()
        columns, _primary_keys = self._table_metadata(connection)
        reachable: set[str] = set()
        for table in sorted(columns):
            selected = [
                column for column in columns[table]
                if column.endswith("_json")
                or column in {
                    "assets_json", "blob_hash", "content", "content_json",
                    "details_json", "metadata_json", "payload_json", "result_json",
                    "snapshot_hash",
                }
            ]
            if not selected:
                continue
            for row in connection.execute(
                f"SELECT {','.join(selected)} FROM {table}"
            ).fetchall():
                record = dict(row)
                reachable.update(
                    self._row_cas_references(table, record).intersection(candidates)
                )
                if reachable == candidates:
                    return reachable
        return reachable

    def retry_pending_gc(self) -> dict[str, Any]:
        """Retry durable file cleanup after rechecking current DB reachability."""

        with self._lock:
            items = self._load_receipt()
            if not items:
                return {
                    "deletedFiles": 0,
                    "deletedBytes": 0,
                    "deletedCasBlobs": 0,
                    "deletedVectorDirectories": 0,
                    "missingItems": 0,
                    "preservedItems": 0,
                    "failedItems": 0,
                    "pendingItems": 0,
                }
            cas_candidates = {
                str(item["key"]) for item in items if item["kind"] == "cas_blob"
            }
            vector_candidates = {
                str(item["key"]) for item in items if item["kind"] == "vector_index"
            }
            with self.database.transaction(immediate=False) as connection:
                reachable_cas = self._reachable_cas(connection, cas_candidates)
                reachable_vectors: set[str] = set()
                for batch in _chunks(vector_candidates):
                    placeholders = ",".join("?" for _ in batch)
                    reachable_vectors.update(
                        str(row[0])
                        for row in connection.execute(
                            f"""SELECT id FROM knowledge_index_versions
                                WHERE id IN ({placeholders})""",
                            tuple(batch),
                        ).fetchall()
                    )

            deleted_files = 0
            deleted_bytes = 0
            deleted_blobs = 0
            deleted_vector_directories = 0
            missing = 0
            preserved = 0
            remaining: list[dict[str, Any]] = []
            for item in items:
                kind = str(item["kind"])
                key = str(item["key"])
                if (
                    (kind == "cas_blob" and key in reachable_cas)
                    or (kind == "vector_index" and key in reachable_vectors)
                ):
                    preserved += 1
                    continue
                try:
                    if kind == "cas_blob":
                        target = self.content_store.path_for(key)
                        existed = target.exists() or target.is_symlink()
                        files, byte_count = self.content_store.delete_blob(key)
                        deleted_blobs += int(files > 0)
                    else:
                        directory = self.vector_root / key
                        existed = directory.exists() or directory.is_symlink()
                        files, byte_count = discard_vector_artifact(
                            self.vector_root, key
                        )
                        deleted_vector_directories += int(existed)
                    deleted_files += files
                    deleted_bytes += byte_count
                    missing += int(not existed)
                except Exception as error:  # noqa: BLE001 - durable post-commit boundary
                    failed = dict(item)
                    failed["attempts"] = int(item["attempts"]) + 1
                    failed["updatedAt"] = _utc_now()
                    failed["lastError"] = f"{type(error).__name__}: {error}"[:500]
                    remaining.append(failed)
            self._write_receipt(remaining)
            return {
                "deletedFiles": deleted_files,
                "deletedBytes": deleted_bytes,
                "deletedCasBlobs": deleted_blobs,
                "deletedVectorDirectories": deleted_vector_directories,
                "missingItems": missing,
                "preservedItems": preserved,
                "failedItems": len(remaining),
                "pendingItems": len(remaining),
            }


__all__ = ["TrashPurgeService"]
