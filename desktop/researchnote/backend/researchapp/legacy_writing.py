"""Read-only planning for the original Research Diary Markdown store.

The first ResearchApp implementation stored one Markdown writing entry per
calendar date in a Node ``node:sqlite`` database.  Its JSON export contains the
same entries plus projects, tasks and attachment metadata.  This module keeps
that source immutable: SQLite is opened with ``mode=ro`` and all import writes
are performed later by :class:`Repository` against the v2 data root.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import base64
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any


LEGACY_WRITING_VERSION = "research-diary-local-v1"
LEGACY_WRITING_FORMAT = "researchapp-research-diary-v1"
MAX_LEGACY_ATTACHMENT_BYTES = 100 * 1024 * 1024


def _utc_iso(value: Any, fallback: str) -> str:
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        except ValueError:
            pass
    return fallback


def _json_array(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return []
        return decoded if isinstance(decoded, list) else []
    return []


@dataclass(frozen=True)
class LegacyWritingProjectPlan:
    legacy_id: str
    name: str
    description: str
    source_path: str
    created_at: str
    updated_at: str
    raw: dict[str, Any]


@dataclass(frozen=True)
class LegacyWritingEntryPlan:
    legacy_id: str
    title: str
    markdown: str
    date: str
    project_ids: tuple[str, ...]
    task_ids: tuple[str, ...]
    attachment_ids: tuple[str, ...]
    attachments: tuple[dict[str, Any], ...]
    tags: tuple[str, ...]
    source_path: str
    created_at: str
    updated_at: str
    raw: dict[str, Any]


@dataclass(frozen=True)
class LegacyWritingPlan:
    source_version: str
    supported_version: bool
    schema_errors: tuple[str, ...]
    projects: tuple[LegacyWritingProjectPlan, ...]
    entries: tuple[LegacyWritingEntryPlan, ...]
    attachment_count: int
    referenced_attachment_count: int
    missing_attachment_ids: tuple[str, ...]
    missing_project_ids: tuple[str, ...]
    attachment_statuses: dict[str, int]
    duplicate_ids: tuple[str, ...]

    def preview(self) -> dict[str, Any]:
        warnings: list[str] = []
        if self.duplicate_ids:
            warnings.append("duplicate legacy ids make the writing export unsafe to import")
        if self.missing_attachment_ids:
            warnings.append("some writing attachment ids have no metadata and will remain unresolved")
        if self.missing_project_ids:
            warnings.append("some writing project ids have no project record and will remain unclassified")
        if self.attachment_statuses.get("reference_only"):
            warnings.append("JSON attachment metadata is preserved, but file bytes require the read-only SQLite import path")
        unavailable = sum(
            count for status, count in self.attachment_statuses.items()
            if status not in {"embedded", "reference_only"}
        )
        if unavailable:
            warnings.append("some attachment files are missing, outside the old attachment root, or too large")
        if not self.supported_version:
            warnings.append("payload is not an original Research Diary writing export")
        if self.schema_errors:
            warnings.append("writing export schema contains errors and cannot be imported")
        return {
            "source_version": self.source_version,
            "supported_version": self.supported_version,
            "schema_errors": list(self.schema_errors),
            "writing_documents": len(self.entries),
            "source_entries": len(self.entries),
            "projects": len(self.projects),
            "attachments": self.attachment_count,
            "referenced_attachments": self.referenced_attachment_count,
            "missing_attachment_ids": list(self.missing_attachment_ids),
            "missing_project_ids": list(self.missing_project_ids),
            "attachment_statuses": self.attachment_statuses,
            "duplicate_legacy_ids": list(self.duplicate_ids),
            "warnings": warnings,
        }


def plan_legacy_writing_export(payload: dict[str, Any], *, now: str) -> LegacyWritingPlan:
    """Validate and inventory one original local-app JSON export.

    Shape recognition is intentionally strict.  A random object with an
    ``entries`` property must never be mistaken for the old writing module.
    """

    snapshot = deepcopy(payload) if isinstance(payload, dict) else {}
    declared_format = str(snapshot.get("format") or "").strip()
    collections = ("entries", "projects", "tasks", "attachments")
    has_export_shape = (
        isinstance(snapshot.get("exportedAt"), str)
        and all(isinstance(snapshot.get(name), list) for name in collections)
    )
    supported = declared_format == LEGACY_WRITING_FORMAT or (not declared_format and has_export_shape)
    source_version = LEGACY_WRITING_VERSION if supported else declared_format or "unknown"
    errors: list[str] = []
    if not supported:
        errors.append(f"$.format must be {LEGACY_WRITING_FORMAT!r}, or the exact original export shape must be present")
    if not isinstance(snapshot.get("exportedAt"), str) or not str(snapshot.get("exportedAt") or "").strip():
        errors.append("$.exportedAt must be a non-empty timestamp string")
    for name in collections:
        if not isinstance(snapshot.get(name), list):
            errors.append(f"$.{name} must be a list")

    projects_raw = snapshot.get("projects") if isinstance(snapshot.get("projects"), list) else []
    entries_raw = snapshot.get("entries") if isinstance(snapshot.get("entries"), list) else []
    attachments_raw = snapshot.get("attachments") if isinstance(snapshot.get("attachments"), list) else []
    invalid_paths: list[str] = []
    all_ids: list[str] = []

    attachment_by_id: dict[str, dict[str, Any]] = {}
    attachment_statuses: Counter[str] = Counter()
    for index, item in enumerate(attachments_raw):
        path = f"attachments[{index}]"
        if not isinstance(item, dict):
            invalid_paths.append(path)
            continue
        identifier = str(item.get("id") or "").strip()
        if not identifier:
            errors.append(f"$.{path}.id must be a non-empty string")
            continue
        all_ids.append(f"attachment:{identifier}")
        attachment_by_id.setdefault(identifier, deepcopy(item))
        attachment_statuses[str(item.get("sourceStatus") or "reference_only")] += 1

    projects: list[LegacyWritingProjectPlan] = []
    for index, item in enumerate(projects_raw):
        path = f"projects[{index}]"
        if not isinstance(item, dict):
            invalid_paths.append(path)
            continue
        identifier = str(item.get("id") or "").strip()
        name = str(item.get("name") or "").strip()
        if not identifier:
            errors.append(f"$.{path}.id must be a non-empty string")
            continue
        if not name:
            errors.append(f"$.{path}.name must be a non-empty string")
            continue
        all_ids.append(f"project:{identifier}")
        created_at = _utc_iso(item.get("createdAt"), now)
        projects.append(LegacyWritingProjectPlan(
            legacy_id=identifier,
            name=name[:240],
            description=str(item.get("description") or ""),
            source_path=path,
            created_at=created_at,
            updated_at=_utc_iso(item.get("updatedAt"), created_at),
            raw=deepcopy(item),
        ))

    entries: list[LegacyWritingEntryPlan] = []
    referenced_attachment_ids: set[str] = set()
    referenced_project_ids: set[str] = set()
    for index, item in enumerate(entries_raw):
        path = f"entries[{index}]"
        if not isinstance(item, dict):
            invalid_paths.append(path)
            continue
        identifier = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        content = item.get("content")
        date = str(item.get("date") or "").strip()
        if not identifier:
            errors.append(f"$.{path}.id must be a non-empty string")
            continue
        if not isinstance(content, str):
            errors.append(f"$.{path}.content must be a Markdown string")
            continue
        if not date:
            errors.append(f"$.{path}.date must be a non-empty string")
            continue
        all_ids.append(f"entry:{identifier}")
        attachment_ids = tuple(str(value).strip() for value in _json_array(item.get("attachmentIds")) if str(value).strip())
        referenced_attachment_ids.update(attachment_ids)
        project_ids = tuple(str(value).strip() for value in _json_array(item.get("projectIds")) if str(value).strip())
        referenced_project_ids.update(project_ids)
        created_at = _utc_iso(item.get("createdAt"), now)
        entries.append(LegacyWritingEntryPlan(
            legacy_id=identifier,
            title=(title or f"{date} 科研日记")[:500],
            markdown=content,
            date=date,
            project_ids=project_ids,
            task_ids=tuple(str(value).strip() for value in _json_array(item.get("taskIds")) if str(value).strip()),
            attachment_ids=attachment_ids,
            attachments=tuple(deepcopy(attachment_by_id[value]) for value in attachment_ids if value in attachment_by_id),
            tags=tuple(str(value) for value in _json_array(item.get("tags"))),
            source_path=path,
            created_at=created_at,
            updated_at=_utc_iso(item.get("updatedAt"), created_at),
            raw=deepcopy(item),
        ))

    errors.extend(f"$.{path} must be an object" for path in invalid_paths)
    duplicates = tuple(sorted(identifier for identifier, count in Counter(all_ids).items() if count > 1))
    if duplicates:
        errors.append("duplicate ids are not allowed: " + ", ".join(duplicates))
    return LegacyWritingPlan(
        source_version=source_version,
        supported_version=supported,
        schema_errors=tuple(errors),
        projects=tuple(projects),
        entries=tuple(entries),
        attachment_count=len(attachment_by_id),
        referenced_attachment_count=len(referenced_attachment_ids),
        missing_attachment_ids=tuple(sorted(referenced_attachment_ids - attachment_by_id.keys())),
        missing_project_ids=tuple(sorted(referenced_project_ids - {item.legacy_id for item in projects})),
        attachment_statuses=dict(sorted(attachment_statuses.items())),
        duplicate_ids=duplicates,
    )


def load_legacy_writing_source(source: str | Path) -> dict[str, Any]:
    """Load an original JSON export or SQLite database without mutating it."""

    path = Path(source).expanduser().resolve(strict=True)
    if path.suffix.lower() == ".json":
        decoded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(decoded, dict):
            raise ValueError("legacy writing JSON root must be an object")
        return decoded
    return _load_legacy_writing_sqlite(path)


def _load_legacy_writing_sqlite(path: Path) -> dict[str, Any]:
    # ``Path.as_uri`` percent-encodes spaces, ``#`` and ``?``.  Do not use
    # ``immutable=1`` here: it can ignore a live ``-wal`` file and silently
    # miss the newest autosave.  The SQLite backup API gives us one consistent
    # in-memory view while the source handle itself remains mode=ro.
    source = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    connection = sqlite3.connect(":memory:")
    source.backup(connection)
    source.close()
    connection.row_factory = sqlite3.Row
    try:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        required = {"entries", "projects", "tasks", "attachments"}
        missing = sorted(required - tables)
        if missing:
            raise ValueError("legacy writing SQLite is missing tables: " + ", ".join(missing))

        def rows(table: str) -> list[dict[str, Any]]:
            return [dict(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]

        entries = rows("entries")
        projects = rows("projects")
        tasks = rows("tasks")
        attachments = rows("attachments")
    finally:
        connection.close()

    def rename(record: dict[str, Any], mapping: dict[str, str], json_fields: tuple[str, ...] = ()) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in record.items():
            target = mapping.get(key, key)
            result[target] = _json_array(value) if key in json_fields else value
        return result

    normalized_attachments = [rename(item, {
        "file_path": "filePath", "file_type": "fileType", "linked_entry_ids": "linkedEntryIds",
        "linked_project_ids": "linkedProjectIds", "created_at": "createdAt", "updated_at": "updatedAt",
    }, ("linked_entry_ids", "linked_project_ids")) for item in attachments]
    attachment_root = (path.parent / "attachments").resolve()
    for item in normalized_attachments:
        raw_path = item.get("filePath")
        if not isinstance(raw_path, str) or not raw_path.strip():
            item["sourceStatus"] = "missing_path"
            continue
        candidate = Path(raw_path).expanduser()
        if not candidate.is_absolute():
            candidate = path.parent / candidate
        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(attachment_root)
        except ValueError:
            item["sourceStatus"] = "outside_source_root"
            continue
        if not resolved.is_file():
            item["sourceStatus"] = "missing_file"
            continue
        with resolved.open("rb") as stream:
            data = stream.read(MAX_LEGACY_ATTACHMENT_BYTES + 1)
        if len(data) > MAX_LEGACY_ATTACHMENT_BYTES:
            item["sourceStatus"] = "too_large"
            continue
        item["sourceStatus"] = "embedded"
        item["dataBase64"] = base64.b64encode(data).decode("ascii")
        item["sha256"] = hashlib.sha256(data).hexdigest()
        item["size"] = len(data)

    return {
        "format": LEGACY_WRITING_FORMAT,
        "exportedAt": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "source": {"kind": "sqlite", "filename": path.name},
        "entries": [rename(item, {
            "project_ids": "projectIds", "task_ids": "taskIds", "attachment_ids": "attachmentIds",
            "created_at": "createdAt", "updated_at": "updatedAt",
        }, ("project_ids", "task_ids", "attachment_ids", "tags")) for item in entries],
        "projects": [rename(item, {"created_at": "createdAt", "updated_at": "updatedAt"}, ("tags",)) for item in projects],
        "tasks": [rename(item, {
            "due_date": "dueDate", "project_id": "projectId", "related_entry_ids": "relatedEntryIds",
            "created_at": "createdAt", "updated_at": "updatedAt",
        }, ("related_entry_ids",)) for item in tasks],
        "attachments": normalized_attachments,
        "settings": {},
    }
