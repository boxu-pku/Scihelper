"""Transactional repository for the ResearchApp v2 foundation."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import base64
import binascii
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterable
from urllib.parse import quote
from uuid import UUID, uuid4, uuid5

from .asset_versions import snapshot_entry
from .content_store import ContentStore
from .book_repository import BookRepositoryMixin
from .database import Database
from .embedded_images import EmbeddedImageTransform, EmbeddedRaster, transform_embedded_images
from .errors import Conflict, JobCancelled, NotFound, ValidationFailure
from .legacy_migration import SUPPORTED_LEGACY_VERSION, plan_legacy_snapshot
from .legacy_writing import (
    LEGACY_WRITING_VERSION,
    MAX_LEGACY_ATTACHMENT_BYTES,
    plan_legacy_writing_export,
)
from .learning_repository import LearningRepositoryMixin
from .product_repository import ProductRepositoryMixin
from .retrieval import KnowledgeRetrievalAdapter


TERMINAL_JOB_STATUSES = {"completed", "failed", "cancelled"}
ALLOWED_JOB_STATUSES = {"queued", "running", "waiting_user", *TERMINAL_JOB_STATUSES}
AI_EDIT_MODES = {"rewrite", "shorten", "expand", "continue", "polish", "custom"}
AI_CITATION_ASSET_KINDS = {
    "entry", "document", "knowledge_source", "notebook_record", "question", "book_page",
}
WORKSPACE_ASSET_KINDS = {
    "document", "knowledge_base", "notebook", "question", "book",
}
WORKSPACE_ASSET_TABLES = {
    "document": ("documents", "title", "updated_at", "/writing/{id}"),
    "knowledge_base": ("knowledge_bases", "name", "updated_at", "/knowledge/{id}"),
    "notebook": (
        "notebooks", "title", "updated_at",
        "/learning?panel=notebooks&notebook={id}",
    ),
    "question": (
        "questions", "prompt", "updated_at",
        "/learning?panel=questions&question={id}",
    ),
    "book": ("books", "title", "updated_at", "/books/{id}"),
}
LEGACY_WRITING_NAMESPACE = UUID("e247e17f-9228-5a30-b44d-8ca9d54773e2")
def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_id() -> str:
    return str(uuid4())


def content_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def proposal_state_etag(record: dict[str, Any]) -> str:
    material = canonical_json({
        "id": record.get("id"),
        "status": record.get("status"),
        "resolved_at": record.get("resolved_at"),
        "job_id": record.get("job_id"),
    })
    return f'"proposal-{hashlib.sha256(material.encode("utf-8")).hexdigest()}"'


def job_state_etag(record: dict[str, Any]) -> str:
    material = canonical_json({
        "id": record.get("id"),
        "status": record.get("status"),
        "progress": record.get("progress"),
        "stage": record.get("stage"),
        "updated_at": record.get("updated_at"),
    })
    return f'"job-{hashlib.sha256(material.encode("utf-8")).hexdigest()}"'


def assert_state_etag(
    expected_etag: str | None,
    current_etag: str,
    *,
    entity: str,
) -> None:
    if not expected_etag:
        raise Conflict("if_match_required", f"If-Match is required for {entity} updates")
    normalized = expected_etag.strip()
    if normalized.startswith("W/"):
        normalized = normalized[2:].strip()
    if normalized != current_etag:
        raise Conflict("stale_revision")


def proposal_change_blocks(proposal: dict[str, Any]) -> list[dict[str, Any]]:
    """Derive stable server-owned edit blocks from an immutable proposal.

    The database keeps the original selection and replacement as the canonical
    proposal.  Blocks are a deterministic review projection, so a client only
    needs to return block IDs and can never submit replacement text of its own.
    Line-aware matching naturally separates Markdown paragraphs at blank lines
    while still representing a one-line edit as a single block.
    """

    original = str(proposal.get("original_text") or "")
    replacement = str(proposal.get("replacement") or "")
    original_lines = original.splitlines(keepends=True)
    replacement_lines = replacement.splitlines(keepends=True)
    original_offsets = [0]
    replacement_offsets = [0]
    for line in original_lines:
        original_offsets.append(original_offsets[-1] + len(line))
    for line in replacement_lines:
        replacement_offsets.append(replacement_offsets[-1] + len(line))

    citations = proposal.get("citations") or []
    citation_ids = [
        str(citation["id"])
        for citation in citations
        if isinstance(citation, dict) and isinstance(citation.get("id"), str)
        and citation["id"].strip()
    ]
    blocks: list[dict[str, Any]] = []
    matcher = SequenceMatcher(a=original_lines, b=replacement_lines, autojunk=False)
    selection_start = int(proposal.get("selection_start") or 0)
    for tag, left_start, left_end, right_start, right_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        relative_start = original_offsets[left_start]
        relative_end = original_offsets[left_end]
        original_text = original[relative_start:relative_end]
        replacement_text = replacement[
            replacement_offsets[right_start]:replacement_offsets[right_end]
        ]
        digest = content_hash(canonical_json({
            "proposal": str(proposal.get("id") or ""),
            "index": len(blocks),
            "from": relative_start,
            "to": relative_end,
            "original": original_text,
            "replacement": replacement_text,
        }))[:12]
        blocks.append({
            "id": f"change-{len(blocks) + 1}-{digest}",
            "start": selection_start + relative_start,
            "end": selection_start + relative_end,
            "original_text": original_text,
            "replacement": replacement_text,
            "citation_ids": citation_ids,
        })

    # Preserve compatibility for a provider that returns the selected text
    # unchanged.  It remains an explicit, reviewable no-op and never accepts
    # client-authored content.
    if not blocks:
        digest = content_hash(canonical_json({
            "proposal": str(proposal.get("id") or ""),
            "from": 0,
            "to": len(original),
            "original": original,
            "replacement": replacement,
        }))[:12]
        blocks.append({
            "id": f"change-1-{digest}",
            "start": selection_start,
            "end": selection_start + len(original),
            "original_text": original,
            "replacement": replacement,
            "citation_ids": citation_ids,
        })
    return blocks


_FORBIDDEN_JOB_PAYLOAD_KEYS = {"apikey", "secret", "token", "password"}


def validate_job_payload(value: Any, *, path: str = "payload") -> None:
    """Reject credentials recursively before durable job payloads reach SQLite."""

    if isinstance(value, dict):
        for key, nested in value.items():
            normalized = "".join(character for character in str(key).lower() if character.isalnum())
            if normalized in _FORBIDDEN_JOB_PAYLOAD_KEYS:
                raise ValidationFailure(f"job {path} must not contain credential field {key!r}")
            validate_job_payload(nested, path=f"{path}.{key}")
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            validate_job_payload(nested, path=f"{path}[{index}]")


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _decode(record: dict[str, Any] | None, fields: Iterable[str]) -> dict[str, Any] | None:
    if record is None:
        return None
    for field in fields:
        if field in record:
            encoded = record.pop(field)
            record[field.removesuffix("_json")] = json.loads(encoded) if encoded is not None else None
    return record


def _is_imported_entry_content(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    migration = value.get("_migration")
    return (
        isinstance(migration, dict)
        and migration.get("source") in {"keyDiaryModel", "researchDiaryLocalV1"}
    )


class Repository(BookRepositoryMixin, LearningRepositoryMixin, ProductRepositoryMixin):
    def __init__(
        self,
        database: Database,
        content_store: ContentStore,
        retrieval_adapter: KnowledgeRetrievalAdapter | None = None,
    ):
        self.database = database
        self.content_store = content_store
        self.retrieval_adapter = retrieval_adapter

    def initialize(self) -> None:
        self.database.initialize()
        self.content_store.initialize()
        self.ensure_learning_defaults()

    def recover_interrupted_jobs(self) -> int:
        """Requeue interrupted work only from the service startup lifecycle.

        Read-only utilities such as backup and doctor also initialize a
        repository. Keeping recovery explicit prevents those processes from
        stealing a job that the live service is still executing.
        """

        with self.database.transaction() as connection:
            changed = connection.execute(
                """UPDATE jobs SET status='queued',stage='recovered',message='recovered_after_restart',
                          error='recovered_after_restart',updated_at=?
                   WHERE status='running'""",
                (utc_now(),),
            ).rowcount
        return int(changed)

    def _extract_embedded_rasters(
        self,
        value: Any,
        manifest: dict[str, dict[str, Any]],
    ) -> EmbeddedImageTransform:
        """Conservatively rewrite Data URLs while the raw snapshot stays intact."""

        def extract(raster: EmbeddedRaster) -> str:
            digest = self.content_store.put_bytes(raster.data)
            if digest != raster.digest:
                raise RuntimeError("content store returned an unexpected embedded image digest")
            manifest.setdefault(digest, {
                "digest": digest,
                "media_type": raster.media_type,
                "size": raster.size,
                "url": f"/api/v1/files/{digest}?media_type={quote(raster.media_type, safe='')}",
            })
            return str(manifest[digest]["url"])

        return transform_embedded_images(
            value,
            on_extract=extract,
            neutralize_invalid=True,
        )

    @staticmethod
    def etag(record: dict[str, Any]) -> str:
        if "content_hash" in record:
            return f'"{record["revision"]}-{record["content_hash"]}"'
        return f'"{record["revision"]}"'

    @staticmethod
    def expected_revision(if_match: str | None) -> int:
        if not if_match:
            raise Conflict("if_match_required", "If-Match is required for updates")
        token = if_match.strip().removeprefix("W/").strip('"')
        if token == "*":
            return -1
        try:
            return int(token.split("-", 1)[0])
        except ValueError as error:
            raise Conflict("invalid_etag", "If-Match is not a valid ResearchApp ETag") from error

    @staticmethod
    def workspace_asset_link_etag(
        asset_kind: str,
        asset_id: str,
        workspace_ids: Iterable[str],
    ) -> str:
        material = canonical_json({
            "assetKind": asset_kind,
            "assetId": asset_id,
            "workspaceIds": sorted(set(workspace_ids)),
        })
        return f'"workspace-links-{content_hash(material)}"'

    @staticmethod
    def _workspace_asset_table(asset_kind: str) -> tuple[str, str, str, str]:
        table = WORKSPACE_ASSET_TABLES.get(asset_kind)
        if table is None:
            raise ValidationFailure(
                "workspace asset kind must be document, knowledge_base, notebook, question or book"
            )
        return table

    @classmethod
    def _assert_workspace_asset_exists(
        cls,
        connection: sqlite3.Connection,
        asset_kind: str,
        asset_id: str,
        *,
        include_deleted: bool = False,
    ) -> None:
        table, _title, _updated, _href = cls._workspace_asset_table(asset_kind)
        deleted_clause = "" if include_deleted else " AND deleted_at IS NULL"
        row = connection.execute(
            f"SELECT id FROM {table} WHERE id=?{deleted_clause}",
            (asset_id,),
        ).fetchone()
        if row is None:
            raise NotFound("workspace asset not found")

    def workspace_ids_for_asset(
        self,
        asset_kind: str,
        asset_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> list[str]:
        self._workspace_asset_table(asset_kind)

        def read(current: sqlite3.Connection) -> list[str]:
            return [
                str(row["workspace_id"])
                for row in current.execute(
                    """SELECT workspace_id FROM workspace_asset_links
                       WHERE asset_kind=? AND asset_id=?
                       ORDER BY workspace_id""",
                    (asset_kind, asset_id),
                ).fetchall()
            ]

        if connection is not None:
            return read(connection)
        with self.database.connect() as current:
            return read(current)

    def get_workspace_asset_binding(
        self,
        asset_kind: str,
        asset_id: str,
        *,
        include_deleted: bool = False,
    ) -> dict[str, Any]:
        with self.database.connect() as connection:
            self._assert_workspace_asset_exists(
                connection,
                asset_kind,
                asset_id,
                include_deleted=include_deleted,
            )
            workspace_ids = self.workspace_ids_for_asset(
                asset_kind,
                asset_id,
                connection=connection,
            )
        return {
            "assetKind": asset_kind,
            "assetId": asset_id,
            "workspaceIds": workspace_ids,
            "etag": self.workspace_asset_link_etag(
                asset_kind,
                asset_id,
                workspace_ids,
            ),
        }

    def replace_workspace_asset_links(
        self,
        asset_kind: str,
        asset_id: str,
        workspace_ids: Iterable[str],
        expected_etag: str | None,
    ) -> dict[str, Any]:
        normalized = sorted({
            str(identifier).strip()
            for identifier in workspace_ids
            if str(identifier).strip()
        })
        if len(normalized) > 100:
            raise ValidationFailure("one asset can be linked to at most 100 research directions")
        if not expected_etag:
            raise Conflict(
                "if_match_required",
                "If-Match is required for workspace asset link changes",
            )
        with self.database.transaction() as connection:
            self._assert_workspace_asset_exists(connection, asset_kind, asset_id)
            current = self.workspace_ids_for_asset(
                asset_kind,
                asset_id,
                connection=connection,
            )
            current_etag = self.workspace_asset_link_etag(asset_kind, asset_id, current)
            token = expected_etag.strip()
            if token.startswith("W/"):
                token = token[2:].strip()
            if token != "*" and token != current_etag:
                raise Conflict("stale_revision")
            if normalized:
                placeholders = ",".join("?" for _ in normalized)
                active = {
                    str(row["id"])
                    for row in connection.execute(
                        f"""SELECT id FROM workspaces
                            WHERE id IN ({placeholders}) AND deleted_at IS NULL""",
                        tuple(normalized),
                    ).fetchall()
                }
                missing = sorted(set(normalized) - active)
                if missing:
                    raise NotFound("one or more research directions were not found")
            connection.execute(
                "DELETE FROM workspace_asset_links WHERE asset_kind=? AND asset_id=?",
                (asset_kind, asset_id),
            )
            now = utc_now()
            connection.executemany(
                """INSERT INTO workspace_asset_links(
                       workspace_id,asset_kind,asset_id,created_at
                   ) VALUES(?,?,?,?)""",
                [
                    (workspace_id, asset_kind, asset_id, now)
                    for workspace_id in normalized
                ],
            )
            self._audit(
                connection,
                "bind_workspaces",
                asset_kind,
                asset_id,
                {
                    "workspace_ids": normalized,
                    "detached_workspace_ids": sorted(set(current) - set(normalized)),
                },
            )
        return self.get_workspace_asset_binding(asset_kind, asset_id)

    def _workspace_asset_item(
        self,
        asset_kind: str,
        row: sqlite3.Row,
        *,
        workspace_id: str,
    ) -> dict[str, Any]:
        _table, title_column, updated_column, href_template = self._workspace_asset_table(
            asset_kind
        )
        title = str(row[title_column] or "").strip() or "未命名资产"
        if asset_kind == "question" and len(title) > 160:
            title = f"{title[:157]}…"
        return {
            "workspaceId": workspace_id,
            "kind": asset_kind,
            "id": str(row["id"]),
            "title": title,
            "revision": int(row["revision"]),
            "updatedAt": str(row[updated_column]),
            "href": href_template.format(id=quote(str(row["id"]), safe="")),
        }

    def list_workspace_assets(self, workspace_id: str) -> list[dict[str, Any]]:
        self.get_workspace(workspace_id)
        items: list[dict[str, Any]] = []
        with self.database.connect() as connection:
            for asset_kind, (
                table,
                _title_column,
                _updated_column,
                _href_template,
            ) in WORKSPACE_ASSET_TABLES.items():
                rows = connection.execute(
                    f"""SELECT asset.* FROM {table} asset
                        JOIN workspace_asset_links link
                          ON link.asset_kind=? AND link.asset_id=asset.id
                        WHERE link.workspace_id=? AND asset.deleted_at IS NULL""",
                    (asset_kind, workspace_id),
                ).fetchall()
                items.extend(
                    self._workspace_asset_item(
                        asset_kind,
                        row,
                        workspace_id=workspace_id,
                    )
                    for row in rows
                )
        return sorted(
            items,
            key=lambda item: (str(item["updatedAt"]), str(item["kind"]), str(item["id"])),
            reverse=True,
        )

    def list_workspace_activity(
        self,
        workspace_id: str,
        *,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        self.get_workspace(workspace_id)
        assets = self.list_workspace_assets(workspace_id)
        with self.database.connect() as connection:
            entry_rows = connection.execute(
                """SELECT id,title,kind,revision,updated_at FROM entries
                   WHERE workspace_id=? AND deleted_at IS NULL
                     AND COALESCE(
                       json_extract(content_json,'$._migration.recordRole'),
                       'record'
                     )='record'""",
                (workspace_id,),
            ).fetchall()
        entries = [{
            "workspaceId": workspace_id,
            "kind": "entry",
            "entryKind": str(row["kind"]),
            "id": str(row["id"]),
            "title": str(row["title"]),
            "revision": int(row["revision"]),
            "updatedAt": str(row["updated_at"]),
            "href": f"/records#entry-{quote(str(row['id']), safe='')}",
        } for row in entry_rows]
        return sorted(
            [*entries, *assets],
            key=lambda item: (str(item["updatedAt"]), str(item["kind"]), str(item["id"])),
            reverse=True,
        )[:limit]

    def _workspace_asset_counts(
        self,
        connection: sqlite3.Connection,
        workspace_id: str,
    ) -> dict[str, int]:
        counts = {kind: 0 for kind in ("entry", *sorted(WORKSPACE_ASSET_KINDS))}
        counts["entry"] = int(connection.execute(
            """SELECT COUNT(*) FROM entries
               WHERE workspace_id=? AND deleted_at IS NULL
                 AND COALESCE(
                   json_extract(content_json,'$._migration.recordRole'),
                   'record'
                 )='record'""",
            (workspace_id,),
        ).fetchone()[0])
        for asset_kind, (
            table,
            _title_column,
            _updated_column,
            _href_template,
        ) in WORKSPACE_ASSET_TABLES.items():
            counts[asset_kind] = int(connection.execute(
                f"""SELECT COUNT(*) FROM {table} asset
                    JOIN workspace_asset_links link
                      ON link.asset_kind=? AND link.asset_id=asset.id
                    WHERE link.workspace_id=? AND asset.deleted_at IS NULL""",
                (asset_kind, workspace_id),
            ).fetchone()[0])
        return counts

    def _audit(
        self,
        connection: sqlite3.Connection,
        action: str,
        entity_type: str,
        entity_id: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        connection.execute(
            "INSERT INTO audit_log(action, entity_type, entity_id, details_json, created_at) VALUES(?,?,?,?,?)",
            (action, entity_type, entity_id, canonical_json(details or {}), utc_now()),
        )

    def create_workspace(self, name: str, description: str = "", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        if not name.strip():
            raise ValidationFailure("workspace name is required")
        identifier, now = new_id(), utc_now()
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO workspaces(id,name,description,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                (identifier, name.strip(), description, canonical_json(metadata or {}), now, now),
            )
            self._audit(connection, "create", "workspace", identifier)
        return self.get_workspace(identifier)

    def get_workspace(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        deleted_clause = "" if include_deleted else " AND deleted_at IS NULL"
        with self.database.connect() as connection:
            record = _decode(
                _row(connection.execute(
                    f"SELECT * FROM workspaces WHERE id=?{deleted_clause}",
                    (identifier,),
                ).fetchone()),
                ("metadata_json",),
            )
            if record is not None:
                counts = self._workspace_asset_counts(connection, identifier)
                record["assetCounts"] = counts
                record["activityCount"] = sum(counts.values())
        if record is None:
            raise NotFound("workspace not found")
        return record

    def list_workspaces(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        deleted_clause = "" if include_deleted else " WHERE deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                f"SELECT * FROM workspaces{deleted_clause} ORDER BY updated_at DESC, id"
            ).fetchall()
            records = [_decode(_row(row), ("metadata_json",)) for row in rows]
            for record in records:
                if record is None:
                    continue
                counts = self._workspace_asset_counts(connection, str(record["id"]))
                record["assetCounts"] = counts
                record["activityCount"] = sum(counts.values())
        return records  # type: ignore[return-value]

    def update_workspace(
        self, identifier: str, expected_revision: int, *, name: str | None = None, description: str | None = None
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            current = _row(connection.execute("SELECT * FROM workspaces WHERE id=? AND deleted_at IS NULL", (identifier,)).fetchone())
            if current is None:
                raise NotFound("workspace not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            next_name = current["name"] if name is None else name.strip()
            if not next_name:
                raise ValidationFailure("workspace name is required")
            connection.execute(
                "UPDATE workspaces SET name=?, description=?, revision=revision+1, updated_at=? WHERE id=?",
                (next_name, current["description"] if description is None else description, utc_now(), identifier),
            )
            self._audit(connection, "update", "workspace", identifier)
        return self.get_workspace(identifier)

    def create_entry(
        self,
        kind: str,
        title: str,
        content: dict[str, Any],
        workspace_id: str | None = None,
        *,
        legacy_id: str | None = None,
    ) -> dict[str, Any]:
        if workspace_id:
            self.get_workspace(workspace_id)
        if not kind.strip() or not title.strip():
            raise ValidationFailure("entry kind and title are required")
        identifier, now = new_id(), utc_now()
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO entries(id,legacy_id,workspace_id,kind,title,content_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (identifier, legacy_id, workspace_id, kind.strip(), title.strip(), canonical_json(content), now, now),
            )
            snapshot_entry(connection, identifier)
            self._audit(connection, "create", "entry", identifier, {"kind": kind})
        return self.get_entry(identifier)

    def get_entry(self, identifier: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            record = _decode(
                _row(connection.execute("SELECT * FROM entries WHERE id=? AND deleted_at IS NULL", (identifier,)).fetchone()),
                ("content_json",),
            )
        if record is None:
            raise NotFound("entry not found")
        return record

    def list_entries(
        self,
        workspace_id: str | None = None,
        *,
        include_supporting: bool = False,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM entries WHERE deleted_at IS NULL"
        parameters: tuple[Any, ...] = ()
        if not include_supporting:
            query += " AND COALESCE(json_extract(content_json,'$._migration.recordRole'),'record')='record'"
        if workspace_id:
            query += " AND workspace_id=?"
            parameters = (workspace_id,)
        query += " ORDER BY updated_at DESC, id"
        with self.database.connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [_decode(_row(row), ("content_json",)) for row in rows]  # type: ignore[list-item]

    def list_deleted_entries(self) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT * FROM entries WHERE deleted_at IS NOT NULL
                   ORDER BY deleted_at DESC,updated_at DESC,id"""
            ).fetchall()
        return [_decode(_row(row), ("content_json",)) for row in rows]  # type: ignore[list-item]

    def update_entry(
        self,
        identifier: str,
        expected_revision: int,
        changes: dict[str, Any],
    ) -> dict[str, Any]:
        allowed = {"workspace_id", "kind", "title", "content"}
        if any(field not in allowed for field in changes):
            raise ValidationFailure("unsupported entry field")
        with self.database.transaction() as connection:
            current = _row(connection.execute(
                "SELECT * FROM entries WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone())
            if current is None:
                raise NotFound("entry not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")

            workspace_id = current["workspace_id"]
            if "workspace_id" in changes:
                workspace_id = changes["workspace_id"]
                if workspace_id is not None:
                    workspace = connection.execute(
                        "SELECT id FROM workspaces WHERE id=? AND deleted_at IS NULL", (workspace_id,)
                    ).fetchone()
                    if workspace is None:
                        raise NotFound("workspace not found")
            kind = (
                current["kind"]
                if "kind" not in changes or changes["kind"] is None
                else str(changes["kind"]).strip()
            )
            title = (
                current["title"]
                if "title" not in changes or changes["title"] is None
                else str(changes["title"]).strip()
            )
            if not kind or not title:
                raise ValidationFailure("entry kind and title are required")
            content_json = current["content_json"]
            if "content" in changes:
                if not isinstance(changes["content"], dict):
                    raise ValidationFailure("entry content must be an object")
                current_content = json.loads(content_json or "{}")
                if _is_imported_entry_content(current_content):
                    raise ValidationFailure(
                        "imported entry content is read-only; create a new record or send it to writing"
                    )
                content_json = canonical_json(changes["content"])
            now = utc_now()
            connection.execute(
                """UPDATE entries SET workspace_id=?,kind=?,title=?,content_json=?,
                   revision=revision+1,updated_at=? WHERE id=?""",
                (workspace_id, kind, title, content_json, now, identifier),
            )
            snapshot_entry(connection, identifier)
            self._audit(connection, "update", "entry", identifier)
        return self.get_entry(identifier)

    def delete_entry(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        now = utc_now()
        with self.database.transaction() as connection:
            current = _row(connection.execute(
                "SELECT * FROM entries WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone())
            if current is None:
                raise NotFound("entry not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE entries SET deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, identifier),
            )
            snapshot_entry(connection, identifier)
            self._audit(connection, "trash", "entry", identifier)
            deleted = _decode(_row(connection.execute(
                "SELECT * FROM entries WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone()), ("content_json",))
        assert deleted is not None
        return deleted

    def restore_entry(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        with self.database.transaction() as connection:
            current = _row(connection.execute(
                "SELECT * FROM entries WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone())
            if current is None:
                raise NotFound("deleted entry not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            workspace_id = current["workspace_id"]
            if workspace_id is not None:
                active_workspace = connection.execute(
                    "SELECT id FROM workspaces WHERE id=? AND deleted_at IS NULL", (workspace_id,)
                ).fetchone()
                if active_workspace is None:
                    workspace_id = None
            now = utc_now()
            connection.execute(
                """UPDATE entries SET workspace_id=?,deleted_at=NULL,
                   revision=revision+1,updated_at=? WHERE id=?""",
                (workspace_id, now, identifier),
            )
            snapshot_entry(connection, identifier)
            self._audit(connection, "restore", "entry", identifier)
        return self.get_entry(identifier)

    def delete_workspace(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        """Soft-delete a direction and detach entries plus reusable asset links."""
        now = utc_now()
        with self.database.transaction() as connection:
            current = _row(connection.execute(
                "SELECT * FROM workspaces WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone())
            if current is None:
                raise NotFound("workspace not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE workspaces SET deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, identifier),
            )
            detached_entry_ids = [
                str(row["id"])
                for row in connection.execute(
                    "SELECT id FROM entries WHERE workspace_id=? ORDER BY id",
                    (identifier,),
                ).fetchall()
            ]
            detached = connection.execute(
                """UPDATE entries SET workspace_id=NULL,revision=revision+1,updated_at=?
                   WHERE workspace_id=?""",
                (now, identifier),
            ).rowcount
            detached_assets = connection.execute(
                "DELETE FROM workspace_asset_links WHERE workspace_id=?",
                (identifier,),
            ).rowcount
            for entry_id in detached_entry_ids:
                snapshot_entry(connection, entry_id)
            self._audit(
                connection, "trash", "workspace", identifier,
                {
                    "detached_entry_count": max(0, detached),
                    "detached_asset_link_count": max(0, detached_assets),
                },
            )
            deleted = _decode(_row(connection.execute(
                "SELECT * FROM workspaces WHERE id=?", (identifier,)
            ).fetchone()), ("metadata_json",))
        assert deleted is not None
        return deleted

    def restore_workspace(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        """Restore a research direction without silently rebinding detached history."""

        now = utc_now()
        with self.database.transaction() as connection:
            current = _row(connection.execute(
                "SELECT * FROM workspaces WHERE id=? AND deleted_at IS NOT NULL",
                (identifier,),
            ).fetchone())
            if current is None:
                raise NotFound("trashed workspace not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE workspaces SET deleted_at=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, identifier),
            )
            self._audit(
                connection,
                "restore",
                "workspace",
                identifier,
                {"historical_entries_remain_unclassified": True},
            )
        return self.get_workspace(identifier)

    def create_document(
        self, title: str, content: str = "", assets: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        if not title.strip():
            raise ValidationFailure("document title is required")
        identifier, revision_id, now = new_id(), new_id(), utc_now()
        digest = content_hash(content)
        with self.database.transaction() as connection:
            canonical_assets = self.canonicalize_asset_refs(assets or [])
            connection.execute(
                """INSERT INTO documents(
                    id,title,content,content_hash,current_revision_id,assets_json,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    identifier, title.strip(), content, digest, revision_id,
                    canonical_json(canonical_assets), now, now,
                ),
            )
            connection.execute(
                "INSERT INTO document_revisions(id,document_id,revision_number,title,content,content_hash,label,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (revision_id, identifier, 1, title.strip(), content, digest, "创建文档", now),
            )
            self._audit(connection, "create", "document", identifier)
        return self.get_document(identifier)

    def get_document(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self.database.connect() as connection:
            record = _row(connection.execute(
                "SELECT * FROM documents WHERE id=?", (identifier,)
            ).fetchone())
        if record is None or (record["deleted_at"] is not None and not include_deleted):
            raise NotFound("document not found")
        record["assets"] = json.loads(record.pop("assets_json", "[]"))
        record["workspaceIds"] = self.workspace_ids_for_asset("document", identifier)
        return record

    def list_documents(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        where = "" if include_deleted else "WHERE deleted_at IS NULL"
        with self.database.connect() as connection:
            records = [dict(row) for row in connection.execute(
                f"""SELECT * FROM documents {where}
                    ORDER BY (deleted_at IS NOT NULL),updated_at DESC,id"""
            ).fetchall()]
        for record in records:
            record["assets"] = json.loads(record.pop("assets_json", "[]"))
            record["workspaceIds"] = self.workspace_ids_for_asset(
                "document",
                str(record["id"]),
            )
        return records

    def list_deleted_documents(self) -> list[dict[str, Any]]:
        return [record for record in self.list_documents(include_deleted=True)
                if record["deleted_at"] is not None]

    def list_revisions(self, document_id: str) -> list[dict[str, Any]]:
        self.get_document(document_id)
        with self.database.connect() as connection:
            return [dict(row) for row in connection.execute(
                "SELECT * FROM document_revisions WHERE document_id=? ORDER BY revision_number DESC", (document_id,)
            ).fetchall()]

    def _write_document_revision(
        self,
        connection: sqlite3.Connection,
        current: dict[str, Any],
        *,
        title: str,
        content: str,
        label: str | None,
    ) -> str:
        revision_number = int(current["revision"]) + 1
        revision_id, now, digest = new_id(), utc_now(), content_hash(content)
        connection.execute(
            "INSERT INTO document_revisions(id,document_id,revision_number,title,content,content_hash,label,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (revision_id, current["id"], revision_number, title, content, digest, label, now),
        )
        connection.execute(
            "UPDATE documents SET title=?,content=?,content_hash=?,revision=?,current_revision_id=?,updated_at=? WHERE id=?",
            (title, content, digest, revision_number, revision_id, now, current["id"]),
        )
        return revision_id

    def update_document(
        self,
        identifier: str,
        expected_revision: int,
        *,
        title: str | None = None,
        content: str | None = None,
        assets: list[dict[str, Any]] | None = None,
        label: str | None = None,
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            current = _row(connection.execute("SELECT * FROM documents WHERE id=? AND deleted_at IS NULL", (identifier,)).fetchone())
            if current is None:
                raise NotFound("document not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            canonical_assets = None
            if assets is not None:
                trusted_assets = json.loads(current["assets_json"] or "[]")
                canonical_assets = self.canonicalize_asset_refs(
                    assets, trusted_existing_refs=trusted_assets
                )
            next_title = current["title"] if title is None else title.strip()
            if not next_title:
                raise ValidationFailure("document title is required")
            self._write_document_revision(
                connection,
                current,
                title=next_title,
                content=current["content"] if content is None else content,
                label=label or "自动保存",
            )
            if canonical_assets is not None:
                connection.execute(
                    "UPDATE documents SET assets_json=? WHERE id=?",
                    (canonical_json(canonical_assets), identifier),
                )
            self._audit(connection, "update", "document", identifier)
        return self.get_document(identifier)

    def delete_document(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        now = utc_now()
        with self.database.transaction() as connection:
            current = _row(connection.execute(
                "SELECT * FROM documents WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone())
            if current is None:
                raise NotFound("document not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE documents SET deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, identifier),
            )
            self._audit(connection, "trash", "document", identifier)
        return self.get_document(identifier, include_deleted=True)

    def restore_document(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        now = utc_now()
        with self.database.transaction() as connection:
            current = _row(connection.execute(
                "SELECT * FROM documents WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone())
            if current is None:
                raise NotFound("trashed document not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE documents SET deleted_at=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, identifier),
            )
            self._audit(connection, "restore", "document", identifier)
        return self.get_document(identifier)

    def restore_document_revision(
        self,
        document_id: str,
        revision_id: str,
        expected_revision: int,
    ) -> dict[str, Any]:
        """Restore a historical snapshot by creating another immutable revision."""

        with self.database.transaction() as connection:
            current = _row(connection.execute(
                "SELECT * FROM documents WHERE id=? AND deleted_at IS NULL", (document_id,)
            ).fetchone())
            if current is None:
                raise NotFound("document not found")
            if expected_revision != -1 and int(current["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            historical = _row(connection.execute(
                "SELECT * FROM document_revisions WHERE id=? AND document_id=?",
                (revision_id, document_id),
            ).fetchone())
            if historical is None:
                raise NotFound("document revision not found")
            restored_revision_id = self._write_document_revision(
                connection,
                current,
                title=historical["title"],
                content=historical["content"],
                label=f"恢复修订 {historical['revision_number']}",
            )
            self._audit(connection, "restore_revision", "document", document_id, {
                "source_revision_id": revision_id,
                "restored_revision_id": restored_revision_id,
            })
        return self.get_document(document_id)

    def create_ai_proposal(
        self,
        document_id: str,
        *,
        base_revision_id: str,
        base_hash: str,
        mode: str,
        selection_start: int,
        selection_end: int,
        original_text: str,
        replacement: str,
        instruction: str = "",
        citations: list[dict[str, Any]] | None = None,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        if mode not in AI_EDIT_MODES:
            raise ValidationFailure("unsupported AI edit mode")
        document = self.get_document(document_id)
        if document["current_revision_id"] != base_revision_id or document["content_hash"] != base_hash:
            raise Conflict("stale_revision")
        if selection_start < 0 or selection_end < selection_start or selection_end > len(document["content"]):
            raise ValidationFailure("selection is outside the document")
        if document["content"][selection_start:selection_end] != original_text:
            raise Conflict("selection_mismatch")
        identifier, now = new_id(), utc_now()
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT current_revision_id,content_hash,content FROM documents WHERE id=? AND deleted_at IS NULL",
                (document_id,),
            ).fetchone()
            if current is None:
                raise NotFound("document not found")
            if current["current_revision_id"] != base_revision_id or current["content_hash"] != base_hash:
                raise Conflict("stale_revision")
            if current["content"][selection_start:selection_end] != original_text:
                raise Conflict("selection_mismatch")
            if job_id is not None:
                job_state = connection.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
                if job_state is None:
                    raise NotFound("job not found")
                if job_state["status"] == "cancelled":
                    raise JobCancelled("job_cancelled")
                if job_state["status"] != "running":
                    raise Conflict("job_not_running")
            connection.execute(
                """INSERT INTO ai_proposals(
                    id,document_id,base_revision_id,base_hash,mode,instruction,
                    selection_start,selection_end,original_text,replacement,citations_json,job_id,created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    identifier, document_id, base_revision_id, base_hash, mode, instruction,
                    selection_start, selection_end, original_text, replacement,
                    canonical_json(citations or []), job_id, now,
                ),
            )
            self._audit(connection, "create", "ai_proposal", identifier, {"document_id": document_id})
        return self.get_ai_proposal(identifier)

    def get_ai_proposal_for_job(self, job_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            record = _decode(
                _row(connection.execute(
                    "SELECT * FROM ai_proposals WHERE job_id=?", (job_id,)
                ).fetchone()),
                ("citations_json",),
            )
        if record is not None:
            record["change_blocks"] = proposal_change_blocks(record)
        return record

    def queue_ai_edit(self, request: dict[str, Any]) -> dict[str, Any]:
        """Validate an immutable edit basis and enqueue provider work."""

        document_id = str(request.get("document_id") or "")
        base_revision_id = str(request.get("base_revision_id") or "")
        base_hash = str(request.get("base_hash") or "")
        selection = request.get("selection") or {}
        start, end = int(selection.get("start", 0)), int(selection.get("end", 0))
        original_text = str(selection.get("text") or "")
        mode = str(request.get("mode") or "")
        if mode not in AI_EDIT_MODES:
            raise ValidationFailure("unsupported AI edit mode")
        document = self.get_document(document_id)
        if document["current_revision_id"] != base_revision_id or document["content_hash"] != base_hash:
            raise Conflict("stale_revision")
        if start < 0 or end < start or end > len(document["content"]):
            raise ValidationFailure("selection is outside the document")
        if document["content"][start:end] != original_text:
            raise Conflict("selection_mismatch")
        payload = {
            "document_id": document_id,
            "base_revision_id": base_revision_id,
            "base_hash": base_hash,
            "selection": {"start": start, "end": end, "text": original_text},
            "mode": mode,
            "instruction": str(request.get("instruction") or "")[:12000],
            "knowledge_base_ids": [str(item) for item in request.get("knowledge_base_ids") or []],
            "use_web": bool(request.get("use_web")),
            "model_profile_id": str(request.get("model_profile_id") or ""),
        }
        validate_job_payload(payload)
        identifier, now = new_id(), utc_now()
        with self.database.transaction() as connection:
            connection.execute(
                """INSERT INTO jobs(
                    id,kind,status,payload_json,stage,message,created_at,updated_at
                ) VALUES(?,'ai_edit','queued',?,'queued','AI edit queued',?,?)""",
                (identifier, canonical_json(payload), now, now),
            )
            self._audit(connection, "create", "job", identifier, {"kind": "ai_edit"})
        return self.get_job(identifier)

    def get_ai_proposal(self, identifier: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            record = _decode(_row(connection.execute("SELECT * FROM ai_proposals WHERE id=?", (identifier,)).fetchone()), ("citations_json",))
        if record is None:
            raise NotFound("AI proposal not found")
        record["change_blocks"] = proposal_change_blocks(record)
        return record

    def _verified_asset_ref_from_citation(
        self,
        connection: sqlite3.Connection,
        citation: Any,
    ) -> dict[str, Any] | None:
        """Resolve only a complete citation claim to one authoritative AssetRef.

        Provider prose citations that do not carry a supported source kind and
        immutable SourceAnchor remain display-only.  A citation that *does*
        claim a local version is verified exactly and fails closed on drift;
        there is deliberately no fallback to the source's current version.
        """

        if not isinstance(citation, dict):
            return None
        kind = citation.get("sourceKind") or citation.get("source_kind")
        anchor = citation.get("anchor")
        if kind not in AI_CITATION_ASSET_KINDS or not isinstance(anchor, dict):
            return None
        source_id = anchor.get("sourceId") or anchor.get("source_id")
        source_version_id = anchor.get("sourceVersionId") or anchor.get("source_version_id")
        quote_hash = anchor.get("quoteHash") or anchor.get("quote_hash")
        if not all(isinstance(value, str) and value.strip()
                   for value in (source_id, source_version_id, quote_hash)):
            return None
        source_id = source_id.strip()
        source_version_id = source_version_id.strip()
        quote_hash = quote_hash.strip().lower()
        trusted_anchor = {
            "sourceId": source_id,
            "sourceVersionId": source_version_id,
            "quoteHash": quote_hash,
        }
        for source_key, target_key in (
            ("page", "page"), ("chunkId", "chunkId"), ("chunk_id", "chunkId"),
            ("startOffset", "startOffset"), ("start_offset", "startOffset"),
            ("endOffset", "endOffset"), ("end_offset", "endOffset"),
        ):
            if source_key in anchor and target_key not in trusted_anchor:
                trusted_anchor[target_key] = anchor[source_key]

        if kind == "knowledge_source":
            version = connection.execute(
                "SELECT * FROM knowledge_source_versions WHERE id=? AND source_id=?",
                (source_version_id, source_id),
            ).fetchone()
            source = connection.execute(
                "SELECT * FROM knowledge_sources WHERE id=?", (source_id,)
            ).fetchone()
            if version is None or source is None:
                raise Conflict("source_drift", "cited knowledge-source version is unavailable")
            if not trusted_anchor.get("chunkId") and trusted_anchor.get("page") is None:
                accepted_hashes = {
                    str(version["fingerprint"]).lower(), str(version["text_hash"]).lower(),
                }
                if quote_hash not in accepted_hashes:
                    raise Conflict("source_drift", "citation hash does not bind the cited source version")
            candidate = {
                "kind": kind,
                "id": source_id,
                "title": version["filename"],
                "version": version["id"],
                "fingerprint": version["fingerprint"],
                "anchor": trusted_anchor,
            }
        else:
            candidate = {
                "kind": kind,
                "id": source_id,
                "title": str(citation.get("label") or source_id),
                "version": source_version_id,
                "fingerprint": quote_hash,
                "anchor": trusted_anchor,
            }
        try:
            verified_ref = self._resolve_asset_ref(candidate)["assetRef"]
            if kind == "knowledge_source":
                # The source row carries the latest filename, whereas the
                # version row is the immutable title of the cited snapshot.
                verified_ref = {**verified_ref, "title": version["filename"]}
            return verified_ref
        except Conflict:
            raise
        except (NotFound, ValidationFailure) as error:
            raise Conflict("source_drift", "cited source version cannot be verified") from error

    @staticmethod
    def _asset_ref_identity(ref: Any) -> tuple[str, str, str, str] | None:
        if not isinstance(ref, dict):
            return None
        values = tuple(str(ref.get(field) or "") for field in (
            "kind", "id", "version", "fingerprint",
        ))
        return values if all(values) else None

    def apply_ai_proposal(
        self,
        identifier: str,
        expected_revision: int = -1,
        *,
        change_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            proposal = _row(connection.execute("SELECT * FROM ai_proposals WHERE id=?", (identifier,)).fetchone())
            if proposal is None:
                raise NotFound("AI proposal not found")
            if proposal["status"] != "pending":
                raise Conflict("proposal_already_resolved")
            current = _row(connection.execute("SELECT * FROM documents WHERE id=? AND deleted_at IS NULL", (proposal["document_id"],)).fetchone())
            if current is None:
                raise NotFound("document not found")
            if expected_revision != -1 and int(current["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            if current["current_revision_id"] != proposal["base_revision_id"] or current["content_hash"] != proposal["base_hash"]:
                raise Conflict("stale_revision")
            start, end = int(proposal["selection_start"]), int(proposal["selection_end"])
            if current["content"][start:end] != proposal["original_text"]:
                raise Conflict("selection_mismatch")

            proposal["citations"] = json.loads(proposal["citations_json"] or "[]")
            blocks = proposal_change_blocks(proposal)
            available_ids = [str(block["id"]) for block in blocks]
            if change_ids is None:
                accepted_change_ids = available_ids
            else:
                requested = {str(item) for item in change_ids}
                if not requested or requested.difference(available_ids):
                    raise ValidationFailure("changeIds must select one or more proposal-owned change blocks")
                accepted_change_ids = [item for item in available_ids if item in requested]

            original_selection = str(proposal["original_text"])
            transformed: list[str] = []
            cursor = 0
            accepted_set = set(accepted_change_ids)
            for block in blocks:
                relative_start = int(block["start"]) - start
                relative_end = int(block["end"]) - start
                transformed.append(original_selection[cursor:relative_start])
                transformed.append(
                    str(block["replacement"])
                    if block["id"] in accepted_set
                    else str(block["original_text"])
                )
                cursor = relative_end
            transformed.append(original_selection[cursor:])
            next_selection = "".join(transformed)
            next_content = current["content"][:start] + next_selection + current["content"][end:]

            previous_assets = json.loads(current.get("assets_json") or "[]")
            next_assets = list(previous_assets)
            for citation in proposal["citations"]:
                verified_ref = self._verified_asset_ref_from_citation(connection, citation)
                if verified_ref is None:
                    continue
                identity = self._asset_ref_identity(verified_ref)
                matching_index = next(
                    (index for index, ref in enumerate(next_assets)
                     if self._asset_ref_identity(ref) == identity),
                    None,
                )
                if matching_index is None:
                    next_assets.append(verified_ref)
                else:
                    # Replace an untrusted duplicate with the canonical server
                    # snapshot while preserving the user's asset order.
                    next_assets[matching_index] = verified_ref

            accepted_revision_id = self._write_document_revision(
                connection,
                current,
                title=current["title"],
                content=next_content,
                label=f"AI {proposal['mode']}",
            )
            connection.execute(
                "UPDATE documents SET assets_json=? WHERE id=?",
                (canonical_json(next_assets), current["id"]),
            )
            now = utc_now()
            connection.execute("UPDATE ai_proposals SET status='accepted',resolved_at=? WHERE id=?", (now, identifier))
            self._audit(connection, "accept", "ai_proposal", identifier, {
                "document_id": current["id"],
                "base_revision_id": proposal["base_revision_id"],
                "accepted_revision_id": accepted_revision_id,
                "accepted_change_ids": accepted_change_ids,
                "previous_assets": previous_assets,
            })
        return {
            "proposal": self.get_ai_proposal(identifier),
            "document": self.get_document(current["id"]),
            "accepted_change_ids": accepted_change_ids,
        }

    def undo_ai_proposal(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        """Undo one accepted proposal only while its revision is still current."""

        with self.database.transaction() as connection:
            proposal = _row(connection.execute(
                "SELECT * FROM ai_proposals WHERE id=?", (identifier,)
            ).fetchone())
            if proposal is None:
                raise NotFound("AI proposal not found")
            if proposal["status"] != "accepted":
                raise Conflict("proposal_not_undoable")
            current = _row(connection.execute(
                "SELECT * FROM documents WHERE id=? AND deleted_at IS NULL",
                (proposal["document_id"],),
            ).fetchone())
            if current is None:
                raise NotFound("document not found")
            if expected_revision != -1 and int(current["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            audit_row = connection.execute(
                """SELECT details_json FROM audit_log
                   WHERE action='accept' AND entity_type='ai_proposal' AND entity_id=?
                   ORDER BY id DESC LIMIT 1""",
                (identifier,),
            ).fetchone()
            if audit_row is None:
                raise Conflict("proposal_not_undoable")
            acceptance = json.loads(audit_row["details_json"] or "{}")
            accepted_revision_id = str(acceptance.get("accepted_revision_id") or "")
            if not accepted_revision_id or current["current_revision_id"] != accepted_revision_id:
                raise Conflict("stale_revision", "the accepted AI revision is no longer current")
            base_revision = _row(connection.execute(
                "SELECT * FROM document_revisions WHERE id=? AND document_id=?",
                (proposal["base_revision_id"], proposal["document_id"]),
            ).fetchone())
            if base_revision is None:
                raise Conflict("proposal_not_undoable", "the proposal base revision is unavailable")
            previous_assets = acceptance.get("previous_assets")
            if not isinstance(previous_assets, list):
                raise Conflict("proposal_not_undoable", "the pre-accept asset snapshot is unavailable")
            undo_revision_id = self._write_document_revision(
                connection,
                current,
                title=base_revision["title"],
                content=base_revision["content"],
                label=f"撤销 AI {proposal['mode']}",
            )
            connection.execute(
                "UPDATE documents SET assets_json=? WHERE id=?",
                (canonical_json(previous_assets), current["id"]),
            )
            connection.execute(
                "UPDATE ai_proposals SET status='undone',resolved_at=? WHERE id=?",
                (utc_now(), identifier),
            )
            self._audit(connection, "undo", "ai_proposal", identifier, {
                "document_id": current["id"],
                "accepted_revision_id": accepted_revision_id,
                "undo_revision_id": undo_revision_id,
            })
        return {
            "proposal": self.get_ai_proposal(identifier),
            "document": self.get_document(current["id"]),
        }

    def reject_ai_proposal(
        self, identifier: str, expected_etag: str | None,
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            proposal = _row(connection.execute("SELECT * FROM ai_proposals WHERE id=?", (identifier,)).fetchone())
            if proposal is None:
                raise NotFound("AI proposal not found")
            assert_state_etag(
                expected_etag,
                proposal_state_etag(proposal),
                entity="AI proposal",
            )
            if proposal["status"] != "pending":
                raise Conflict("proposal_already_resolved")
            connection.execute("UPDATE ai_proposals SET status='rejected',resolved_at=? WHERE id=?", (utc_now(), identifier))
            self._audit(connection, "reject", "ai_proposal", identifier)
        return self.get_ai_proposal(identifier)

    def create_job(self, kind: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not kind.strip():
            raise ValidationFailure("job kind is required")
        safe_payload = payload or {}
        validate_job_payload(safe_payload)
        identifier, now = new_id(), utc_now()
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO jobs(id,kind,status,payload_json,created_at,updated_at) VALUES(?,?,'queued',?,?,?)",
                (identifier, kind.strip(), canonical_json(safe_payload), now, now),
            )
            self._audit(connection, "create", "job", identifier, {"kind": kind})
        return self.get_job(identifier)

    def ensure_default_model_profiles(self) -> list[dict[str, Any]]:
        defaults = (
            ("openai", "OpenAI-compatible", "openai_compatible", "https://api.openai.com/v1", "gpt-4.1", "text-embedding-3-small", 0),
            ("ollama", "Ollama", "ollama", "http://127.0.0.1:11434/v1", "", "", 0),
            ("lm-studio", "LM Studio", "lm_studio", "http://127.0.0.1:1234/v1", "", "", 0),
        )
        now = utc_now()
        with self.database.transaction() as connection:
            connection.executemany(
                """INSERT OR IGNORE INTO model_profiles(
                    id,name,provider,base_url,model,embedding_model,enabled,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?)""",
                [(*item, now, now) for item in defaults],
            )
        return self.list_model_profiles()

    def list_model_profiles(self) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            records = [dict(row) for row in connection.execute(
                "SELECT * FROM model_profiles ORDER BY CASE provider WHEN 'openai_compatible' THEN 0 WHEN 'ollama' THEN 1 ELSE 2 END, name"
            ).fetchall()]
        for record in records:
            record["enabled"] = bool(record["enabled"])
        return records

    def get_model_profile(self, identifier: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            record = _row(connection.execute("SELECT * FROM model_profiles WHERE id=?", (identifier,)).fetchone())
        if record is None:
            raise NotFound("model profile not found")
        record["enabled"] = bool(record["enabled"])
        return record

    def get_job(self, identifier: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            record = _decode(_row(connection.execute("SELECT * FROM jobs WHERE id=?", (identifier,)).fetchone()), ("payload_json", "result_json"))
        if record is None:
            raise NotFound("job not found")
        return record

    def claim_next_job(self, kinds: set[str] | None = None) -> dict[str, Any] | None:
        """Atomically move the oldest eligible queued job to running."""
        with self.database.transaction() as connection:
            query = "SELECT id FROM jobs WHERE status='queued'"
            parameters: tuple[Any, ...] = ()
            if kinds is not None:
                if not kinds:
                    return None
                ordered_kinds = sorted(kinds)
                query += f" AND kind IN ({','.join('?' for _ in ordered_kinds)})"
                parameters = tuple(ordered_kinds)
            # UTC timestamps are intentionally stored at millisecond precision,
            # so several jobs created in one event-loop tick can tie. SQLite's
            # rowid is the local durable enqueue sequence; UUID order is random
            # and must never decide which job runs first.
            query += " ORDER BY rowid LIMIT 1"
            row = connection.execute(query, parameters).fetchone()
            if row is None:
                return None
            now = utc_now()
            changed = connection.execute(
                """UPDATE jobs SET status='running',stage='running',message=NULL,error=NULL,updated_at=?
                   WHERE id=? AND status='queued'""",
                (now, row["id"]),
            ).rowcount
            if changed != 1:  # defensive; BEGIN IMMEDIATE already serializes claims
                return None
            self._audit(connection, "claim", "job", row["id"])
        return self.get_job(row["id"])

    def pending_job_count(self, kinds: set[str] | None = None) -> int:
        query = "SELECT COUNT(*) FROM jobs WHERE status IN ('queued','running')"
        parameters: tuple[Any, ...] = ()
        if kinds is not None:
            if not kinds:
                return 0
            ordered_kinds = sorted(kinds)
            query += f" AND kind IN ({','.join('?' for _ in ordered_kinds)})"
            parameters = tuple(ordered_kinds)
        with self.database.connect() as connection:
            return int(connection.execute(query, parameters).fetchone()[0])

    def update_job(
        self,
        identifier: str,
        status: str,
        *,
        progress: float | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        if status not in ALLOWED_JOB_STATUSES:
            raise ValidationFailure("unsupported job status")
        if progress is not None and not 0 <= progress <= 1:
            raise ValidationFailure("job progress must be between zero and one")
        with self.database.transaction() as connection:
            current = _row(connection.execute("SELECT * FROM jobs WHERE id=?", (identifier,)).fetchone())
            if current is None:
                raise NotFound("job not found")
            if current["status"] == "cancelled" and status != "cancelled":
                return self.get_job(identifier)
            connection.execute(
                "UPDATE jobs SET status=?,progress=?,result_json=?,error=?,updated_at=? WHERE id=?",
                (
                    status,
                    current["progress"] if progress is None else progress,
                    current["result_json"] if result is None else canonical_json(result),
                    error,
                    utc_now(),
                    identifier,
                ),
            )
            self._audit(connection, "update", "job", identifier, {"status": status})
        return self.get_job(identifier)

    def set_job_progress(
        self,
        identifier: str,
        *,
        stage: str,
        progress: float | None = None,
        message: str | None = None,
    ) -> dict[str, Any]:
        if not stage.strip():
            raise ValidationFailure("job stage is required")
        if progress is not None and not 0 <= progress <= 1:
            raise ValidationFailure("job progress must be between zero and one")
        with self.database.connect() as connection:
            current = connection.execute(
                "SELECT status,progress FROM jobs WHERE id=?", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("job not found")
            if current["status"] == "cancelled":
                raise JobCancelled("job_cancelled")
            if current["status"] != "running":
                raise Conflict("job_not_running")
            changed = connection.execute(
                """UPDATE jobs SET stage=?,progress=?,message=?,updated_at=? WHERE id=?
                   AND status='running'""",
                (
                    stage.strip()[:120],
                    current["progress"] if progress is None else progress,
                    message[:500] if message else None,
                    utc_now(),
                    identifier,
                ),
            ).rowcount
            if changed != 1:
                latest = connection.execute(
                    "SELECT status FROM jobs WHERE id=?", (identifier,)
                ).fetchone()
                if latest is not None and latest["status"] == "cancelled":
                    raise JobCancelled("job_cancelled")
                raise Conflict("job_not_running")
        return self.get_job(identifier)

    def begin_job_execution(self, identifier: str) -> None:
        """Accept a worker-claimed job, or claim this exact queued job for tests/replay."""

        with self.database.connect() as connection:
            row = connection.execute("SELECT status FROM jobs WHERE id=?", (identifier,)).fetchone()
            if row is None:
                raise NotFound("job not found")
            if row["status"] == "queued":
                changed = connection.execute(
                    """UPDATE jobs SET status='running',stage='running',message=NULL,error=NULL,
                       updated_at=? WHERE id=? AND status='queued'""",
                    (utc_now(), identifier),
                ).rowcount
                if changed == 1:
                    return
                row = connection.execute(
                    "SELECT status FROM jobs WHERE id=?", (identifier,)
                ).fetchone()
            if row is not None and row["status"] == "running":
                return
            if row is not None and row["status"] == "cancelled":
                raise JobCancelled("job_cancelled")
            raise Conflict("job_not_running")

    def assert_job_active(self, identifier: str) -> None:
        with self.database.connect() as connection:
            row = connection.execute("SELECT status FROM jobs WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise NotFound("job not found")
        if row["status"] == "cancelled":
            raise JobCancelled("job_cancelled")
        if row["status"] != "running":
            raise Conflict("job_not_running")

    def finish_job(
        self,
        identifier: str,
        *,
        result: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        status = "failed" if error is not None else "completed"
        with self.database.transaction() as connection:
            current = connection.execute("SELECT status FROM jobs WHERE id=?", (identifier,)).fetchone()
            if current is None:
                raise NotFound("job not found")
            if current["status"] == "cancelled":
                return self.get_job(identifier)
            if current["status"] != "running":
                raise Conflict("job_not_running")
            changed = connection.execute(
                """UPDATE jobs SET status=?,progress=?,stage=?,message=?,result_json=?,error=?,updated_at=?
                   WHERE id=? AND status='running'""",
                (
                    status,
                    1 if status == "completed" else 0,
                    status,
                    None,
                    canonical_json(result or {}) if status == "completed" else None,
                    error[:2000] if error else None,
                    utc_now(),
                    identifier,
                ),
            ).rowcount
            if changed:
                self._audit(connection, status, "job", identifier)
        return self.get_job(identifier)

    def cancel_job(
        self, identifier: str, expected_etag: str | None,
    ) -> dict[str, Any]:
        """Persist cancellation and roll back any transient domain marker."""

        with self.database.transaction() as connection:
            current = connection.execute("SELECT * FROM jobs WHERE id=?", (identifier,)).fetchone()
            if current is None:
                raise NotFound("job not found")
            assert_state_etag(
                expected_etag,
                job_state_etag(dict(current)),
                entity="job",
            )
            if current["status"] not in {"queued", "running"}:
                raise Conflict("job_not_cancellable")
            payload = json.loads(current["payload_json"] or "{}")
            now = utc_now()
            connection.execute(
                """UPDATE jobs SET status='cancelled',stage='cancelled',message='cancelled_by_user',
                   error=NULL,updated_at=? WHERE id=? AND status IN ('queued','running')""",
                (now, identifier),
            )
            self._cleanup_cancelled_job(connection, str(current["kind"]), payload, now)
            self._audit(connection, "cancel", "job", identifier, {"kind": current["kind"]})
        return self.get_job(identifier)

    def _cleanup_cancelled_job(
        self,
        connection: sqlite3.Connection,
        kind: str,
        payload: dict[str, Any],
        now: str,
    ) -> None:
        if kind == "knowledge_parse":
            source_id = str(payload.get("source_id") or "")
            version_id = str(payload.get("source_version_id") or "")
            if not source_id or not version_id:
                return
            connection.execute(
                """UPDATE knowledge_source_versions SET status='error',error='parse_cancelled'
                   WHERE id=? AND source_id=? AND status NOT IN ('ready')""",
                (version_id, source_id),
            )
            source = connection.execute(
                "SELECT current_version_id FROM knowledge_sources WHERE id=?", (source_id,)
            ).fetchone()
            if source is not None and source["current_version_id"] == version_id:
                connection.execute(
                    """UPDATE knowledge_sources SET status='error',error='parse_cancelled',
                       revision=revision+1,updated_at=? WHERE id=?""",
                    (now, source_id),
                )
        elif kind == "knowledge_index":
            version_id = str(payload.get("index_version_id") or "")
            knowledge_base_id = str(payload.get("knowledge_base_id") or "")
            if version_id:
                connection.execute(
                    "UPDATE knowledge_index_versions SET status='failed',error='index_cancelled' WHERE id=? AND status='building'",
                    (version_id,),
                )
            if knowledge_base_id:
                active = connection.execute(
                    "SELECT active_index_version_id FROM knowledge_bases WHERE id=?", (knowledge_base_id,)
                ).fetchone()
                connection.execute(
                    "UPDATE knowledge_bases SET status=?,updated_at=? WHERE id=?",
                    ("ready" if active and active[0] else "error", now, knowledge_base_id),
                )
        elif kind == "book_compile":
            book_id = str(payload.get("book_id") or "")
            if book_id:
                connection.execute(
                    "UPDATE books SET status='spine_ready',updated_at=? WHERE id=? AND status='compiling'",
                    (now, book_id),
                )
        elif kind == "book_block_regenerate":
            book_id = str(payload.get("book_id") or "")
            page_id = str(payload.get("page_id") or "")
            block_id = str(payload.get("block_id") or "")
            revision = int(payload.get("block_revision") or 0)
            if block_id and revision:
                changed = connection.execute(
                    """UPDATE book_blocks SET status='error',error='generation_cancelled',
                       revision=revision+1,updated_at=?
                       WHERE id=? AND revision=? AND status='generating'""",
                    (now, block_id, revision),
                ).rowcount
                if changed and book_id and page_id:
                    self._refresh_book_page_status(connection, page_id)
                    self._refresh_book_status(connection, book_id)

    @staticmethod
    def migration_preview(payload: dict[str, Any]) -> dict[str, Any]:
        plan = plan_legacy_snapshot(payload, now=utc_now())
        return plan.preview()

    def import_snapshot(self, payload: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        plan = plan_legacy_snapshot(payload, now=now)
        preview = plan.preview()
        if not plan.supported_version:
            raise ValidationFailure(
                f"unsupported snapshot version {plan.source_version!r}; expected {SUPPORTED_LEGACY_VERSION!r}"
            )
        if plan.schema_errors:
            raise ValidationFailure(
                "snapshot schema errors: " + "; ".join(plan.schema_errors)
            )
        encoded = canonical_json(payload).encode("utf-8")
        payload_hash = hashlib.sha256(encoded).hexdigest()
        with self.database.connect() as connection:
            previous = connection.execute(
                """SELECT payload_hash,result_json FROM migration_runs
                   WHERE source_version=? ORDER BY created_at,id LIMIT 1""",
                (SUPPORTED_LEGACY_VERSION,),
            ).fetchone()
        if previous:
            if previous["payload_hash"] != payload_hash:
                raise Conflict(
                    "migration_already_completed",
                    "a different browser-v15 snapshot has already completed migration for this data root",
                )
            result = json.loads(previous["result_json"])
            return {**result, "already_imported": True}

        asset_manifest: dict[str, dict[str, Any]] = {}
        snapshot_hash = self.content_store.put_bytes(encoded)
        image_transform = self._extract_embedded_rasters(payload, asset_manifest)
        rewritten_payload = image_transform.value
        rewritten_plan = plan_legacy_snapshot(rewritten_payload, now=now)
        original_documents_by_path = {
            document.source_entry_path: document for document in plan.documents
        }
        original_document_blobs = {
            path: self.content_store.put_bytes(document.original_source.encode("utf-8"))
            for path, document in original_documents_by_path.items()
        }
        original_inventory = (
            tuple((item.legacy_id, item.plan_key) for item in plan.workspaces),
            tuple((item.legacy_id, item.source_path) for item in plan.entries),
            tuple((item.legacy_id, item.source_entry_path) for item in plan.documents),
        )
        rewritten_inventory = (
            tuple((item.legacy_id, item.plan_key) for item in rewritten_plan.workspaces),
            tuple((item.legacy_id, item.source_path) for item in rewritten_plan.entries),
            tuple((item.legacy_id, item.source_entry_path) for item in rewritten_plan.documents),
        )
        if rewritten_inventory != original_inventory:
            raise ValidationFailure("embedded asset rewriting changed the migration inventory")

        mapping: dict[str, str] = {}
        migration_id = new_id()
        try:
            with self.database.transaction() as connection:
                concurrent_previous = connection.execute(
                    """SELECT payload_hash,result_json FROM migration_runs
                       WHERE source_version=? ORDER BY created_at,id LIMIT 1""",
                    (SUPPORTED_LEGACY_VERSION,),
                ).fetchone()
                if concurrent_previous:
                    if concurrent_previous["payload_hash"] != payload_hash:
                        raise Conflict(
                            "migration_already_completed",
                            "a different browser-v15 snapshot has already completed migration for this data root",
                        )
                    concurrent_result = json.loads(concurrent_previous["result_json"])
                    return {**concurrent_result, "already_imported": True}
                workspace_count_before = int(connection.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0])
                entry_count_before = int(connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0])
                document_count_before = int(connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0])
                document_revision_count_before = int(connection.execute("SELECT COUNT(*) FROM document_revisions").fetchone()[0])
                used_workspace_legacy_ids: set[str] = set()
                expected_workspace_rows: list[dict[str, Any]] = []
                for workspace in rewritten_plan.workspaces:
                    workspace_id = new_id()
                    original_legacy_id = workspace.legacy_id
                    database_legacy_id = original_legacy_id
                    if database_legacy_id in used_workspace_legacy_ids:
                        source_path = str(workspace.metadata.get("sourcePath") or workspace_id)
                        database_legacy_id = f"{original_legacy_id}@{source_path}"
                    used_workspace_legacy_ids.add(database_legacy_id)
                    mapping[workspace.plan_key] = workspace_id
                    metadata = {
                        **workspace.metadata,
                        "legacyOriginalId": original_legacy_id,
                        "workspacePlanKey": workspace.plan_key,
                    }
                    expected_workspace_rows.append({
                        "id": workspace_id,
                        "legacy_id": database_legacy_id,
                        "name": workspace.name,
                        "description": workspace.description,
                        "metadata_json": canonical_json(metadata),
                        "revision": 1,
                        "created_at": workspace.created_at,
                        "updated_at": workspace.updated_at,
                        "deleted_at": None,
                    })
                    connection.execute(
                        "INSERT INTO workspaces(id,legacy_id,name,description,metadata_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (
                            workspace_id,
                            database_legacy_id,
                            workspace.name,
                            workspace.description,
                            canonical_json(metadata),
                            workspace.created_at,
                            workspace.updated_at,
                        ),
                    )
                planned_entry_ids = [new_id() for _ in rewritten_plan.entries]
                entry_targets_by_path = {
                    entry.source_path: entry_id
                    for entry, entry_id in zip(
                        rewritten_plan.entries, planned_entry_ids, strict=True
                    )
                }
                dangling_relation_ids: set[str] = set()
                ambiguous_relation_ids: set[str] = set()
                type_mismatch_relation_ids: set[str] = set()
                resolved_reference_count = 0
                resolved_relation_count = 0

                def resolve_entry_relationships(entry_content: dict[str, Any]) -> dict[str, Any]:
                    nonlocal resolved_reference_count, resolved_relation_count
                    content = json.loads(canonical_json(entry_content))
                    migration = content.setdefault("_migration", {})
                    if not isinstance(migration, dict):
                        migration = {}
                        content["_migration"] = migration

                    relationship_plan = migration.get("relationshipPlan")
                    if not isinstance(relationship_plan, dict):
                        relationship_plan = {}

                    reference_plans = relationship_plan.get("references")
                    if isinstance(reference_plans, list):
                        resolved_references: list[str] = []
                        entry_dangling: set[str] = set()
                        entry_ambiguous: set[str] = set()
                        entry_type_mismatch: set[str] = set()
                        for outcome in reference_plans:
                            if not isinstance(outcome, dict):
                                continue
                            legacy_target = str(outcome.get("legacyId") or "").strip()
                            status = str(outcome.get("status") or "dangling")
                            target_path = outcome.get("targetSourcePath")
                            target_id = (
                                entry_targets_by_path.get(target_path)
                                if isinstance(target_path, str)
                                else None
                            )
                            if status == "resolved" and target_id:
                                resolved_references.append(target_id)
                                resolved_reference_count += 1
                            elif status == "ambiguous":
                                entry_ambiguous.add(legacy_target)
                                ambiguous_relation_ids.add(legacy_target)
                            elif status == "type_mismatch":
                                entry_type_mismatch.add(legacy_target)
                                type_mismatch_relation_ids.add(legacy_target)
                            else:
                                entry_dangling.add(legacy_target)
                                dangling_relation_ids.add(legacy_target)
                        migration["resolvedReferences"] = resolved_references
                        if entry_dangling:
                            migration["danglingReferenceIds"] = sorted(entry_dangling)
                        if entry_ambiguous:
                            migration["ambiguousReferenceIds"] = sorted(entry_ambiguous)
                        if entry_type_mismatch:
                            migration["typeMismatchReferenceIds"] = sorted(entry_type_mismatch)

                    resolved_relations: dict[str, str] = {}
                    entry_dangling_relations: set[str] = set()
                    entry_ambiguous_relations: set[str] = set()
                    entry_type_mismatch_relations: set[str] = set()
                    for field in ("experimentId", "expId", "sourceSubsectionId", "subId"):
                        outcome = relationship_plan.get(field)
                        if not isinstance(outcome, dict):
                            continue
                        legacy_target = str(outcome.get("legacyId") or "").strip()
                        status = str(outcome.get("status") or "dangling")
                        target_path = outcome.get("targetSourcePath")
                        target_id = (
                            entry_targets_by_path.get(target_path)
                            if isinstance(target_path, str)
                            else None
                        )
                        if status == "resolved" and target_id:
                            resolved_relations[field] = target_id
                            resolved_relation_count += 1
                        elif status == "ambiguous":
                            entry_ambiguous_relations.add(legacy_target)
                            ambiguous_relation_ids.add(legacy_target)
                        elif status == "type_mismatch":
                            entry_type_mismatch_relations.add(legacy_target)
                            type_mismatch_relation_ids.add(legacy_target)
                        else:
                            entry_dangling_relations.add(legacy_target)
                            dangling_relation_ids.add(legacy_target)
                    if resolved_relations:
                        migration["resolvedRelations"] = resolved_relations
                    if entry_dangling_relations:
                        migration["danglingRelationIds"] = sorted(entry_dangling_relations)
                    if entry_ambiguous_relations:
                        migration["ambiguousRelationIds"] = sorted(entry_ambiguous_relations)
                    if entry_type_mismatch_relations:
                        migration["typeMismatchRelationIds"] = sorted(entry_type_mismatch_relations)
                    return content

                expected_entry_rows: list[dict[str, Any]] = []
                resolved_entry_content_by_path: dict[str, dict[str, Any]] = {}
                entry_version_ids_by_path: dict[str, str] = {}
                for entry, entry_id in zip(rewritten_plan.entries, planned_entry_ids, strict=True):
                    workspace_id = mapping.get(entry.workspace_plan_key or "")
                    resolved_content = resolve_entry_relationships(entry.content)
                    resolved_entry_content_by_path[entry.source_path] = resolved_content
                    expected_entry_rows.append({
                        "id": entry_id,
                        "legacy_id": entry.legacy_id,
                        "workspace_id": workspace_id,
                        "kind": entry.kind,
                        "title": entry.title,
                        "content_json": canonical_json(resolved_content),
                        "revision": 1,
                        "created_at": entry.created_at,
                        "updated_at": entry.updated_at,
                        "deleted_at": entry.deleted_at,
                    })
                    connection.execute(
                        """INSERT INTO entries(
                               id,legacy_id,workspace_id,kind,title,content_json,
                               created_at,updated_at,deleted_at
                           ) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (
                            entry_id,
                            entry.legacy_id,
                            workspace_id,
                            entry.kind,
                            entry.title,
                            canonical_json(resolved_content),
                            entry.created_at,
                            entry.updated_at,
                            entry.deleted_at,
                        ),
                    )
                    entry_version_ids_by_path[entry.source_path] = snapshot_entry(
                        connection,
                        entry_id,
                    )

                expected_document_rows: list[dict[str, Any]] = []
                expected_revision_rows: list[dict[str, Any]] = []
                document_mappings: list[dict[str, str]] = []
                for document in rewritten_plan.documents:
                    source_entry_id = entry_targets_by_path.get(document.source_entry_path)
                    source_content = resolved_entry_content_by_path.get(document.source_entry_path)
                    original_document = original_documents_by_path.get(document.source_entry_path)
                    if source_entry_id is None or source_content is None or original_document is None:
                        raise RuntimeError("v15 writing source mapping is incomplete; transaction rolled back")
                    document_id = str(uuid5(
                        LEGACY_WRITING_NAMESPACE,
                        f"browser-v15-document:{payload_hash}:{document.source_entry_path}",
                    ))
                    revision_id = str(uuid5(
                        LEGACY_WRITING_NAMESPACE,
                        f"browser-v15-document-revision-1:{payload_hash}:{document.source_entry_path}",
                    ))
                    source_fingerprint = content_hash(canonical_json(source_content))
                    source_asset = {
                        "kind": "entry",
                        "id": source_entry_id,
                        "title": document.title,
                        "version": "1",
                        "fingerprint": source_fingerprint,
                        "anchor": {
                            "sourceId": source_entry_id,
                            "sourceVersionId": entry_version_ids_by_path[
                                document.source_entry_path
                            ],
                            "quoteHash": source_fingerprint,
                        },
                        "legacyImport": {
                            "source": "keyDiaryModel",
                            "sourcePath": document.source_entry_path,
                            "legacyEntryId": document.legacy_id,
                            "sourceSnapshotHash": snapshot_hash,
                            "originalFormat": "keyandiary-markdown-v1",
                            "originalContentHash": content_hash(original_document.original_source),
                            "originalContentBlob": original_document_blobs[document.source_entry_path],
                            "workspaceId": mapping.get(document.workspace_plan_key or ""),
                            "createdAt": document.created_at,
                            "updatedAt": document.updated_at,
                        },
                    }
                    digest = content_hash(document.markdown)
                    expected_document = {
                        "id": document_id,
                        "title": document.title,
                        "content": document.markdown,
                        "content_hash": digest,
                        "revision": 1,
                        "current_revision_id": revision_id,
                        "created_at": document.created_at,
                        "updated_at": document.updated_at,
                        "deleted_at": None,
                        "assets_json": canonical_json([source_asset]),
                    }
                    expected_revision = {
                        "id": revision_id,
                        "document_id": document_id,
                        "revision_number": 1,
                        "title": document.title,
                        "content": document.markdown,
                        "content_hash": digest,
                        "label": "导入 v15 明确 Markdown 文稿",
                        "created_at": document.updated_at,
                    }
                    expected_document_rows.append(expected_document)
                    expected_revision_rows.append(expected_revision)
                    connection.execute(
                        """INSERT INTO documents(
                               id,title,content,content_hash,revision,current_revision_id,
                               created_at,updated_at,deleted_at,assets_json
                           ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        tuple(expected_document.values()),
                    )
                    connection.execute(
                        """INSERT INTO document_revisions(
                               id,document_id,revision_number,title,content,content_hash,label,created_at
                           ) VALUES(?,?,?,?,?,?,?,?)""",
                        tuple(expected_revision.values()),
                    )
                    document_mappings.append({
                        "legacy_id": document.legacy_id,
                        "source_entry_id": source_entry_id,
                        "document_id": document_id,
                        "revision_id": revision_id,
                    })

                expected_counts = {
                    "workspaces": len(rewritten_plan.workspaces),
                    "entries": len(rewritten_plan.entries),
                    "entries_by_kind": rewritten_plan.entries_by_kind,
                    "entries_by_role": rewritten_plan.entries_by_role,
                }
                if rewritten_plan.documents:
                    expected_counts.update({
                        "documents": len(rewritten_plan.documents),
                        "document_revisions": len(rewritten_plan.documents),
                    })
                expected_digest = hashlib.sha256(canonical_json({
                    "workspaces": expected_workspace_rows,
                    "entries": expected_entry_rows,
                    "documents": expected_document_rows,
                    "document_revisions": expected_revision_rows,
                }).encode("utf-8")).hexdigest()
                result = {
                    "migration_id": migration_id,
                    "source_version": preview["source_version"],
                    "snapshot_hash": snapshot_hash,
                    "workspaces_created": len(expected_workspace_rows),
                    "entries_created": len(expected_entry_rows),
                    "documents_created": len(expected_document_rows),
                    "document_revisions_created": len(expected_revision_rows),
                    "document_mappings": document_mappings,
                    "assets_extracted": len(asset_manifest),
                    "asset_occurrences": image_transform.stats.extractable_occurrences,
                    "extractable_image_occurrences": image_transform.stats.extractable_occurrences,
                    "unique_assets_extracted": len(asset_manifest),
                    "unique_image_blobs": len(asset_manifest),
                    "neutralized_image_occurrences": image_transform.stats.unsupported_occurrences,
                    "assets": list(asset_manifest.values()),
                    "relationship_resolution": {
                        "references_resolved": resolved_reference_count,
                        "relations_resolved": resolved_relation_count,
                        "dangling_legacy_ids": sorted(dangling_relation_ids),
                        "ambiguous_legacy_ids": sorted(ambiguous_relation_ids),
                        "type_mismatch_legacy_ids": sorted(type_mismatch_relation_ids),
                    },
                    "already_imported": False,
                    "preview": preview,
                    "reconciliation": {
                        "status": "matched",
                        "expected": expected_counts,
                        "actual": expected_counts,
                        "expected_digest": expected_digest,
                        "actual_digest": expected_digest,
                        "orphan_direction_ids": list(rewritten_plan.orphan_bindings),
                        "dangling_relation_ids": sorted(dangling_relation_ids),
                        "ambiguous_relation_ids": sorted(ambiguous_relation_ids),
                        "type_mismatch_relation_ids": sorted(type_mismatch_relation_ids),
                    },
                }
                blob_digests = {snapshot_hash, *asset_manifest, *original_document_blobs.values()}
                if any(not self.content_store.verify(digest) for digest in blob_digests):
                    raise RuntimeError("migration content integrity failed; transaction rolled back")
                result_json = canonical_json(result)
                connection.execute(
                    "INSERT INTO migration_runs(id,source_version,payload_hash,snapshot_hash,result_json,created_at) VALUES(?,?,?,?,?,?)",
                    (migration_id, preview["source_version"], payload_hash, snapshot_hash, result_json, now),
                )
                self._audit(connection, "import", "migration", migration_id, result)

                # This is deliberately the final database operation in the
                # transaction. It catches mutations caused by triggers on the
                # migration/audit inserts as well as the original entity writes.
                workspace_columns = tuple(expected_workspace_rows[0]) if expected_workspace_rows else ()
                entry_columns = tuple(expected_entry_rows[0]) if expected_entry_rows else ()
                document_columns = tuple(expected_document_rows[0]) if expected_document_rows else ()
                revision_columns = tuple(expected_revision_rows[0]) if expected_revision_rows else ()
                actual_workspace_rows = [
                    dict(connection.execute(
                        f"SELECT {','.join(workspace_columns)} FROM workspaces WHERE id=?",
                        (expected["id"],),
                    ).fetchone() or {})
                    for expected in expected_workspace_rows
                ]
                actual_entry_rows = [
                    dict(connection.execute(
                        f"SELECT {','.join(entry_columns)} FROM entries WHERE id=?",
                        (expected["id"],),
                    ).fetchone() or {})
                    for expected in expected_entry_rows
                ]
                actual_document_rows = [
                    dict(connection.execute(
                        f"SELECT {','.join(document_columns)} FROM documents WHERE id=?",
                        (expected["id"],),
                    ).fetchone() or {})
                    for expected in expected_document_rows
                ]
                actual_revision_rows = [
                    dict(connection.execute(
                        f"SELECT {','.join(revision_columns)} FROM document_revisions WHERE id=?",
                        (expected["id"],),
                    ).fetchone() or {})
                    for expected in expected_revision_rows
                ]
                actual_kind_counts = Counter(
                    row.get("kind") for row in actual_entry_rows if row.get("kind") is not None
                )
                actual_role_counts: Counter[str] = Counter()
                for row in actual_entry_rows:
                    content = json.loads(str(row.get("content_json") or "{}"))
                    migration = content.get("_migration") if isinstance(content, dict) else None
                    role = migration.get("recordRole") if isinstance(migration, dict) else None
                    actual_role_counts[str(role or "record")] += 1
                actual_counts = {
                    "workspaces": int(connection.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0]) - workspace_count_before,
                    "entries": int(connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0]) - entry_count_before,
                    "entries_by_kind": dict(sorted(actual_kind_counts.items())),
                    "entries_by_role": dict(sorted(actual_role_counts.items())),
                }
                if rewritten_plan.documents:
                    actual_counts.update({
                        "documents": int(connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]) - document_count_before,
                        "document_revisions": int(connection.execute("SELECT COUNT(*) FROM document_revisions").fetchone()[0]) - document_revision_count_before,
                    })
                actual_digest = hashlib.sha256(canonical_json({
                    "workspaces": actual_workspace_rows,
                    "entries": actual_entry_rows,
                    "documents": actual_document_rows,
                    "document_revisions": actual_revision_rows,
                }).encode("utf-8")).hexdigest()
                actual_migration_row = dict(connection.execute(
                    """SELECT id,source_version,payload_hash,snapshot_hash,result_json,created_at
                       FROM migration_runs WHERE id=?""",
                    (migration_id,),
                ).fetchone() or {})
                expected_migration_row = {
                    "id": migration_id,
                    "source_version": preview["source_version"],
                    "payload_hash": payload_hash,
                    "snapshot_hash": snapshot_hash,
                    "result_json": result_json,
                    "created_at": now,
                }
                if (
                    actual_counts != expected_counts
                    or actual_workspace_rows != expected_workspace_rows
                    or actual_entry_rows != expected_entry_rows
                    or actual_document_rows != expected_document_rows
                    or actual_revision_rows != expected_revision_rows
                    or actual_digest != expected_digest
                    or actual_migration_row != expected_migration_row
                ):
                    raise RuntimeError("migration reconciliation failed; transaction rolled back")
        except Exception:
            # Content-addressed blobs are immutable and may be shared by a
            # concurrent successful import or another domain object. Removing
            # them here can corrupt committed data. A failed import can leave
            # only unreachable blobs, which a future reference-aware GC may
            # reclaim safely.
            raise
        return result

    @staticmethod
    def legacy_writing_preview(payload: dict[str, Any]) -> dict[str, Any]:
        return plan_legacy_writing_export(payload, now=utc_now()).preview()

    def import_legacy_writing_export(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Import the original Markdown diary exactly once and transactionally.

        The source export remains immutable and is retained as one CAS blob.
        Every Markdown entry also gets a separate CAS verification copy, a v2
        source entry and an independent writing document.  UUIDv5 mappings make
        a retry after a rolled-back transaction deterministic.
        """

        now = utc_now()
        plan = plan_legacy_writing_export(payload, now=now)
        preview = plan.preview()
        if not plan.supported_version or plan.schema_errors:
            raise ValidationFailure(
                "legacy writing export schema errors: " + "; ".join(plan.schema_errors)
            )
        encoded = canonical_json(payload).encode("utf-8")
        payload_hash = hashlib.sha256(encoded).hexdigest()
        snapshot_hash = self.content_store.put_bytes(encoded)
        original_blobs = {
            entry.legacy_id: self.content_store.put_bytes(entry.markdown.encode("utf-8"))
            for entry in plan.entries
        }
        migrated_attachments: dict[str, dict[str, Any]] = {}
        attachment_blobs: set[str] = set()
        for entry in plan.entries:
            for attachment in entry.attachments:
                attachment_id = str(attachment.get("id") or "").strip()
                if not attachment_id or attachment_id in migrated_attachments:
                    continue
                normalized = {
                    key: value for key, value in attachment.items() if key != "dataBase64"
                }
                encoded_attachment = attachment.get("dataBase64")
                if attachment.get("sourceStatus") == "embedded":
                    if not isinstance(encoded_attachment, str):
                        raise ValidationFailure(f"embedded attachment {attachment_id} has no Base64 payload")
                    try:
                        data = base64.b64decode(encoded_attachment, validate=True)
                    except (binascii.Error, ValueError) as error:
                        raise ValidationFailure(f"attachment {attachment_id} has invalid Base64") from error
                    if len(data) > MAX_LEGACY_ATTACHMENT_BYTES:
                        raise ValidationFailure(f"attachment {attachment_id} exceeds 100 MiB")
                    digest = hashlib.sha256(data).hexdigest()
                    declared_digest = str(attachment.get("sha256") or "").lower()
                    if declared_digest and digest != declared_digest:
                        raise ValidationFailure(f"attachment {attachment_id} checksum mismatch")
                    digest = self.content_store.put_bytes(data)
                    attachment_blobs.add(digest)
                    normalized.update({
                        "sourceStatus": "imported",
                        "contentHash": digest,
                        "url": f"/api/v1/files/{digest}",
                        "size": len(data),
                    })
                migrated_attachments[attachment_id] = normalized

        def stable_id(kind: str, legacy_id: str) -> str:
            return str(uuid5(LEGACY_WRITING_NAMESPACE, f"{kind}:{legacy_id}"))

        with self.database.connect() as connection:
            previous = connection.execute(
                """SELECT payload_hash,result_json FROM migration_runs
                   WHERE source_version=? ORDER BY created_at,id LIMIT 1""",
                (LEGACY_WRITING_VERSION,),
            ).fetchone()
        if previous:
            if previous["payload_hash"] != payload_hash:
                raise Conflict(
                    "legacy_writing_already_imported",
                    "a different original writing export has already completed migration for this data root",
                )
            return {**json.loads(previous["result_json"]), "already_imported": True}

        migration_id = new_id()
        with self.database.transaction() as connection:
            concurrent_previous = connection.execute(
                """SELECT payload_hash,result_json FROM migration_runs
                   WHERE source_version=? ORDER BY created_at,id LIMIT 1""",
                (LEGACY_WRITING_VERSION,),
            ).fetchone()
            if concurrent_previous:
                if concurrent_previous["payload_hash"] != payload_hash:
                    raise Conflict(
                        "legacy_writing_already_imported",
                        "a different original writing export has already completed migration for this data root",
                    )
                return {**json.loads(concurrent_previous["result_json"]), "already_imported": True}

            before = {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                for table in ("workspaces", "entries", "documents", "document_revisions")
            }
            project_mapping = {
                project.legacy_id: stable_id("workspace", project.legacy_id)
                for project in plan.projects
            }
            for project in plan.projects:
                workspace_id = project_mapping[project.legacy_id]
                if connection.execute(
                    "SELECT 1 FROM workspaces WHERE id=? OR legacy_id=?",
                    (workspace_id, f"{LEGACY_WRITING_VERSION}:{project.legacy_id}"),
                ).fetchone():
                    raise Conflict(
                        "legacy_writing_id_conflict",
                        f"workspace mapping already exists without a completed import: {project.legacy_id}",
                    )
                metadata = {
                    "source": "researchDiaryLocalV1",
                    "sourcePath": project.source_path,
                    "legacyOriginalId": project.legacy_id,
                    "original": project.raw,
                }
                connection.execute(
                    """INSERT INTO workspaces(
                           id,legacy_id,name,description,metadata_json,created_at,updated_at
                       ) VALUES(?,?,?,?,?,?,?)""",
                    (
                        workspace_id,
                        f"{LEGACY_WRITING_VERSION}:{project.legacy_id}",
                        project.name,
                        project.description,
                        canonical_json(metadata),
                        project.created_at,
                        project.updated_at,
                    ),
                )

            document_mappings: list[dict[str, str]] = []
            expected_entry_rows: list[dict[str, Any]] = []
            expected_document_rows: list[dict[str, Any]] = []
            expected_revision_rows: list[dict[str, Any]] = []
            for entry in plan.entries:
                entry_id = stable_id("entry", entry.legacy_id)
                document_id = stable_id("document", entry.legacy_id)
                revision_id = stable_id("document-revision-1", entry.legacy_id)
                if connection.execute(
                    "SELECT 1 FROM entries WHERE id=? OR legacy_id=?",
                    (entry_id, f"{LEGACY_WRITING_VERSION}:{entry.legacy_id}"),
                ).fetchone() or connection.execute(
                    "SELECT 1 FROM documents WHERE id=?", (document_id,)
                ).fetchone():
                    raise Conflict(
                        "legacy_writing_id_conflict",
                        f"writing mapping already exists without a completed import: {entry.legacy_id}",
                    )

                mapped_project_ids = [
                    project_mapping[legacy_id]
                    for legacy_id in entry.project_ids
                    if legacy_id in project_mapping
                ]
                entry_attachments = [
                    migrated_attachments[identifier]
                    for identifier in entry.attachment_ids
                    if identifier in migrated_attachments
                ]
                source_content = {
                    "date": entry.date,
                    "markdown": entry.markdown,
                    "tags": list(entry.tags),
                    "legacyProjectIds": list(entry.project_ids),
                    "legacyTaskIds": list(entry.task_ids),
                    "legacyAttachmentIds": list(entry.attachment_ids),
                    "attachments": entry_attachments,
                    "_migration": {
                        "source": "researchDiaryLocalV1",
                        "sourceVersion": LEGACY_WRITING_VERSION,
                        "sourcePath": entry.source_path,
                        "recordRole": "record",
                        "legacyKind": "markdown-writing-entry",
                        "legacyOriginalId": entry.legacy_id,
                        "workspaceIds": mapped_project_ids,
                        "sourceSnapshotHash": snapshot_hash,
                        "originalFormat": "markdown",
                        "originalContentHash": content_hash(entry.markdown),
                        "originalContentBlob": original_blobs[entry.legacy_id],
                    },
                }
                source_json = canonical_json(source_content)
                source_fingerprint = content_hash(source_json)
                workspace_id = mapped_project_ids[0] if mapped_project_ids else None
                expected_entry = {
                    "id": entry_id,
                    "legacy_id": f"{LEGACY_WRITING_VERSION}:{entry.legacy_id}",
                    "workspace_id": workspace_id,
                    "kind": "writing_source",
                    "title": entry.title,
                    "content_json": source_json,
                    "revision": 1,
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                    "deleted_at": None,
                }
                expected_entry_rows.append(expected_entry)
                connection.execute(
                    """INSERT INTO entries(
                           id,legacy_id,workspace_id,kind,title,content_json,created_at,updated_at
                       ) VALUES(?,?,?,?,?,?,?,?)""",
                    (
                        entry_id,
                        expected_entry["legacy_id"],
                        workspace_id,
                        "writing_source",
                        entry.title,
                        source_json,
                        entry.created_at,
                        entry.updated_at,
                    ),
                )
                entry_version_id = snapshot_entry(connection, entry_id)
                source_asset = {
                    "kind": "entry",
                    "id": entry_id,
                    "title": entry.title,
                    "version": "1",
                    "fingerprint": source_fingerprint,
                    "anchor": {
                        "sourceId": entry_id,
                        "sourceVersionId": entry_version_id,
                        "quoteHash": source_fingerprint,
                    },
                    "legacyImport": {
                        "source": "researchDiaryLocalV1",
                        "sourcePath": entry.source_path,
                        "legacyEntryId": entry.legacy_id,
                        "sourceSnapshotHash": snapshot_hash,
                        "originalFormat": "markdown",
                        "originalContentHash": content_hash(entry.markdown),
                        "originalContentBlob": original_blobs[entry.legacy_id],
                        "date": entry.date,
                        "createdAt": entry.created_at,
                        "updatedAt": entry.updated_at,
                        "workspaceIds": mapped_project_ids,
                        "attachments": entry_attachments,
                        "missingAttachmentIds": [
                            identifier
                            for identifier in entry.attachment_ids
                            if identifier not in migrated_attachments
                        ],
                    },
                }
                assets_json = canonical_json([source_asset])
                digest = content_hash(entry.markdown)
                expected_document = {
                    "id": document_id,
                    "title": entry.title,
                    "content": entry.markdown,
                    "content_hash": digest,
                    "revision": 1,
                    "current_revision_id": revision_id,
                    "created_at": entry.created_at,
                    "updated_at": entry.updated_at,
                    "deleted_at": None,
                    "assets_json": assets_json,
                }
                expected_revision = {
                    "id": revision_id,
                    "document_id": document_id,
                    "revision_number": 1,
                    "title": entry.title,
                    "content": entry.markdown,
                    "content_hash": digest,
                    "label": "导入原版 Markdown 写作",
                    "created_at": entry.updated_at,
                }
                expected_document_rows.append(expected_document)
                expected_revision_rows.append(expected_revision)
                connection.execute(
                    """INSERT INTO documents(
                           id,title,content,content_hash,revision,current_revision_id,
                           created_at,updated_at,deleted_at,assets_json
                       ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    tuple(expected_document.values()),
                )
                connection.execute(
                    """INSERT INTO document_revisions(
                           id,document_id,revision_number,title,content,content_hash,label,created_at
                       ) VALUES(?,?,?,?,?,?,?,?)""",
                    tuple(expected_revision.values()),
                )
                document_mappings.append({
                    "legacy_entry_id": entry.legacy_id,
                    "source_entry_id": entry_id,
                    "document_id": document_id,
                    "revision_id": revision_id,
                })

            expected_counts = {
                "workspaces": len(plan.projects),
                "entries": len(plan.entries),
                "documents": len(plan.entries),
                "document_revisions": len(plan.entries),
            }
            actual_counts = {
                table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) - before[table]
                for table in expected_counts
            }
            if actual_counts != expected_counts:
                raise RuntimeError("legacy writing reconciliation failed; transaction rolled back")
            required_blobs = {snapshot_hash, *original_blobs.values(), *attachment_blobs}
            if any(not self.content_store.verify(digest) for digest in required_blobs):
                raise RuntimeError("legacy writing content integrity failed; transaction rolled back")
            expected_digest = content_hash(canonical_json({
                "entries": expected_entry_rows,
                "documents": expected_document_rows,
                "revisions": expected_revision_rows,
            }))
            result = {
                "migration_id": migration_id,
                "source_version": LEGACY_WRITING_VERSION,
                "snapshot_hash": snapshot_hash,
                "workspaces_created": len(plan.projects),
                "source_entries_created": len(plan.entries),
                "documents_created": len(plan.entries),
                "document_revisions_created": len(plan.entries),
                "document_mappings": document_mappings,
                "original_content_blobs": len(set(original_blobs.values())),
                "attachments_ingested": len(attachment_blobs),
                "attachment_statuses": preview["attachment_statuses"],
                "already_imported": False,
                "preview": preview,
                "reconciliation": {
                    "status": "matched",
                    "expected": expected_counts,
                    "actual": actual_counts,
                    "digest": expected_digest,
                },
            }
            result_json = canonical_json(result)
            connection.execute(
                """INSERT INTO migration_runs(
                       id,source_version,payload_hash,snapshot_hash,result_json,created_at
                   ) VALUES(?,?,?,?,?,?)""",
                (migration_id, LEGACY_WRITING_VERSION, payload_hash, snapshot_hash, result_json, now),
            )
            self._audit(connection, "import", "legacy_writing", migration_id, {
                "source_version": LEGACY_WRITING_VERSION,
                "documents_created": len(plan.entries),
                "snapshot_hash": snapshot_hash,
            })
        return result

    def counts(self) -> dict[str, int]:
        tables = (
            "workspaces", "entries", "documents", "document_revisions", "ai_proposals",
            "jobs", "model_profiles", "migration_runs", "knowledge_bases",
            "knowledge_sources", "knowledge_source_versions", "knowledge_index_versions",
            "notebooks", "notebook_records", "notebook_record_versions",
            "questions", "question_versions", "mastery_paths", "books",
            "book_chapters", "book_pages", "book_blocks",
        )
        with self.database.connect() as connection:
            return {table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) for table in tables}
