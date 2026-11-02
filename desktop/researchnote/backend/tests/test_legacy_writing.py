from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3

import pytest

from backend.researchapp.errors import Conflict, ValidationFailure
from backend.researchapp.legacy_writing import (
    LEGACY_WRITING_FORMAT,
    load_legacy_writing_source,
    plan_legacy_writing_export,
)


NOW = "2026-07-22T00:00:00.000Z"


def writing_export() -> dict:
    return {
        "format": LEGACY_WRITING_FORMAT,
        "exportedAt": "2026-07-22T00:00:00.000Z",
        "entries": [
            {
                "id": "entry-unbound",
                "date": "2026-07-09",
                "title": "未绑定科研日记",
                "content": "# 原文\n\n保持 Markdown。",
                "tags": ["原版"],
                "projectIds": [],
                "taskIds": [],
                "attachmentIds": ["attachment-1", "missing-attachment"],
                "createdAt": "2026-07-09T01:00:00Z",
                "updatedAt": "2026-07-09T02:00:00Z",
            },
            {
                "id": "entry-bound",
                "date": "2026-07-10",
                "title": "已绑定文稿",
                "content": "正文",
                "tags": [],
                "projectIds": ["project-1"],
                "taskIds": [],
                "attachmentIds": [],
                "createdAt": "2026-07-10T01:00:00Z",
                "updatedAt": "2026-07-10T02:00:00Z",
            },
        ],
        "projects": [{
            "id": "project-1", "name": "旧项目", "description": "说明",
            "createdAt": "2026-07-01T01:00:00Z", "updatedAt": "2026-07-01T02:00:00Z",
        }],
        "tasks": [],
        "attachments": [{
            "id": "attachment-1", "filename": "evidence.txt", "filePath": "/old/evidence.txt",
            "fileType": "text/plain", "size": 4, "sourceStatus": "reference_only",
        }],
        "settings": {},
    }


def test_planner_only_accepts_the_original_export_shape_and_reports_writing_counts() -> None:
    payload = writing_export()
    before = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    plan = plan_legacy_writing_export(payload, now=NOW)

    assert json.dumps(payload, ensure_ascii=False, sort_keys=True) == before
    assert plan.preview() == {
        "source_version": "research-diary-local-v1",
        "supported_version": True,
        "schema_errors": [],
        "writing_documents": 2,
        "source_entries": 2,
        "projects": 1,
        "attachments": 1,
        "referenced_attachments": 2,
        "missing_attachment_ids": ["missing-attachment"],
        "missing_project_ids": [],
        "attachment_statuses": {"reference_only": 1},
        "duplicate_legacy_ids": [],
        "warnings": [
            "some writing attachment ids have no metadata and will remain unresolved",
            "JSON attachment metadata is preserved, but file bytes require the read-only SQLite import path",
        ],
    }

    unrelated = plan_legacy_writing_export({"entries": []}, now=NOW)
    assert unrelated.supported_version is False
    assert unrelated.schema_errors


def test_import_creates_independent_documents_source_refs_and_stable_idempotent_mapping(repository) -> None:
    payload = writing_export()
    first = repository.import_legacy_writing_export(payload)
    second = repository.import_legacy_writing_export(payload)

    assert first["documents_created"] == 2
    assert first["source_entries_created"] == 2
    assert first["workspaces_created"] == 1
    assert first["reconciliation"]["status"] == "matched"
    assert second["already_imported"] is True
    assert second["document_mappings"] == first["document_mappings"]

    entries = {item["legacy_id"].split(":", 1)[1]: item for item in repository.list_entries()}
    assert entries["entry-unbound"]["workspace_id"] is None
    assert entries["entry-bound"]["workspace_id"] is not None

    documents = repository.list_documents()
    assert len(documents) == 2
    unbound_mapping = next(item for item in first["document_mappings"] if item["legacy_entry_id"] == "entry-unbound")
    document = repository.get_document(unbound_mapping["document_id"])
    assert document["content"] == "# 原文\n\n保持 Markdown。"
    source = document["assets"][0]
    assert source["kind"] == "entry"
    assert source["id"] == unbound_mapping["source_entry_id"]
    assert source["legacyImport"]["workspaceIds"] == []
    assert source["legacyImport"]["missingAttachmentIds"] == ["missing-attachment"]
    assert source["legacyImport"]["originalContentHash"] == hashlib.sha256(document["content"].encode()).hexdigest()
    assert repository.content_store.verify(source["legacyImport"]["originalContentBlob"])
    saved = repository.update_document(
        document["id"],
        document["revision"],
        assets=document["assets"],
        label="迁移资产兼容性复核",
    )
    assert saved["assets"] == document["assets"]
    assert repository.counts()["migration_runs"] == 1


def test_import_rejects_a_different_cutover_and_rolls_back_sql_failure(repository) -> None:
    payload = writing_export()
    changed = writing_export()
    changed["entries"][0]["content"] = "另一份快照"
    repository.import_legacy_writing_export(payload)
    with pytest.raises(Conflict, match="different original writing export"):
        repository.import_legacy_writing_export(changed)

    # A fresh data root must roll every SQL entity back when document creation fails.
    from backend.researchapp.content_store import ContentStore
    from backend.researchapp.database import Database
    from backend.researchapp.repository import Repository

    target = repository.database.path.parent / "rollback"
    rollback_repository = Repository(Database(target / "researchapp.sqlite3"), ContentStore(target / "content"))
    rollback_repository.initialize()
    with rollback_repository.database.connect() as connection:
        connection.execute("""CREATE TRIGGER reject_legacy_document BEFORE INSERT ON documents
                              BEGIN SELECT RAISE(ABORT, 'injected writing failure'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="injected writing failure"):
        rollback_repository.import_legacy_writing_export(payload)
    counts = rollback_repository.counts()
    assert counts["workspaces"] == 0
    assert counts["entries"] == 0
    assert counts["documents"] == 0
    assert counts["document_revisions"] == 0
    assert counts["migration_runs"] == 0


def _create_old_sqlite(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA wal_autocheckpoint=0;
        CREATE TABLE entries (
            id TEXT PRIMARY KEY,date TEXT,title TEXT,content TEXT,tags TEXT,
            project_ids TEXT,task_ids TEXT,attachment_ids TEXT,created_at TEXT,updated_at TEXT
        );
        CREATE TABLE projects (
            id TEXT PRIMARY KEY,name TEXT,description TEXT,status TEXT,tags TEXT,created_at TEXT,updated_at TEXT
        );
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY,title TEXT,description TEXT,status TEXT,priority TEXT,due_date TEXT,
            project_id TEXT,related_entry_ids TEXT,created_at TEXT,updated_at TEXT
        );
        CREATE TABLE attachments (
            id TEXT PRIMARY KEY,filename TEXT,file_path TEXT,file_type TEXT,size INTEGER,
            linked_entry_ids TEXT,linked_project_ids TEXT,created_at TEXT,updated_at TEXT
        );
    """)
    connection.execute(
        "INSERT INTO entries VALUES(?,?,?,?,?,?,?,?,?,?)",
        ("entry-wal", "2026-07-09", "WAL 文稿", "刚提交的正文", "[]", "[]", "[]", "[]", NOW, NOW),
    )
    connection.commit()
    return connection


def test_sqlite_loader_uses_encoded_read_only_uri_and_sees_uncheckpointed_wal(tmp_path: Path) -> None:
    source_dir = tmp_path / "old source # question ?"
    source_dir.mkdir()
    source = source_dir / "database.sqlite"
    writer = _create_old_sqlite(source)
    try:
        database_before = source.read_bytes()
        wal = Path(f"{source}-wal")
        assert wal.exists()
        wal_before = wal.read_bytes()
        payload = load_legacy_writing_source(source)
        assert payload["entries"][0]["id"] == "entry-wal"
        assert payload["entries"][0]["content"] == "刚提交的正文"
        assert source.read_bytes() == database_before
        assert wal.read_bytes() == wal_before
    finally:
        writer.close()


def test_sqlite_attachment_files_are_ingested_only_from_the_old_attachment_root(
    tmp_path: Path, repository
) -> None:
    source_dir = tmp_path / "old"
    source_dir.mkdir()
    source = source_dir / "database.sqlite"
    writer = _create_old_sqlite(source)
    attachment_root = source_dir / "attachments" / "text"
    attachment_root.mkdir(parents=True)
    inside = attachment_root / "inside_evidence.txt"
    inside.write_bytes(b"evidence")
    outside = tmp_path / "outside-secret.txt"
    outside.write_bytes(b"do-not-import")
    missing = attachment_root / "missing.txt"
    for identifier, file_path in (
        ("inside", inside), ("outside", outside), ("missing", missing),
    ):
        writer.execute(
            "INSERT INTO attachments VALUES(?,?,?,?,?,?,?,?,?)",
            (identifier, f"{identifier}.txt", str(file_path), "text/plain", 8, '["entry-wal"]', "[]", NOW, NOW),
        )
    writer.execute(
        "UPDATE entries SET attachment_ids=? WHERE id='entry-wal'",
        (json.dumps(["inside", "outside", "missing"]),),
    )
    writer.commit()
    try:
        payload = load_legacy_writing_source(source)
    finally:
        writer.close()
    statuses = {item["id"]: item["sourceStatus"] for item in payload["attachments"]}
    assert statuses == {
        "inside": "embedded",
        "outside": "outside_source_root",
        "missing": "missing_file",
    }
    assert "dataBase64" in next(item for item in payload["attachments"] if item["id"] == "inside")
    assert "dataBase64" not in next(item for item in payload["attachments"] if item["id"] == "outside")

    result = repository.import_legacy_writing_export(payload)
    assert result["attachments_ingested"] == 1
    document = repository.get_document(result["document_mappings"][0]["document_id"])
    attachment_refs = {
        item["id"]: item for item in document["assets"][0]["legacyImport"]["attachments"]
    }
    assert attachment_refs["inside"]["sourceStatus"] == "imported"
    assert repository.content_store.verify(attachment_refs["inside"]["contentHash"])
    assert attachment_refs["outside"]["sourceStatus"] == "outside_source_root"
    assert attachment_refs["missing"]["sourceStatus"] == "missing_file"
    assert "dataBase64" not in json.dumps(document, ensure_ascii=False)


def test_invalid_export_and_bad_embedded_attachment_fail_before_sql(repository) -> None:
    with pytest.raises(ValidationFailure):
        repository.import_legacy_writing_export({"format": LEGACY_WRITING_FORMAT})
    payload = writing_export()
    payload["attachments"][0].update({"sourceStatus": "embedded", "dataBase64": "not base64"})
    with pytest.raises(ValidationFailure, match="invalid Base64"):
        repository.import_legacy_writing_export(payload)
    assert repository.counts()["documents"] == 0


def test_v15_only_explicit_markdown_subsections_become_documents(repository) -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{
            "id": "direction-1",
            "kind": "direction",
            "title": "方向",
            "subsections": [
                {
                    "id": "old-markdown",
                    "type": "text",
                    "title": "明确旧文稿",
                    "content": "<!--keyandiary-markdown-v1-->\n# 旧稿\n\n正文",
                    "createdAt": "2026-07-01T01:00:00Z",
                    "updatedAt": "2026-07-02T01:00:00Z",
                },
                {
                    "id": "html-note",
                    "type": "text",
                    "title": "Tiptap 记录",
                    "content": "<p>仍作为普通研究记录</p>",
                },
            ],
        }],
    }
    preview = repository.migration_preview(snapshot)
    assert preview["writing_documents"] == 1
    assert preview["writing_detection"] == "explicit_keyandiary_markdown_prefix_only"
    assert preview["html_records_kept_for_send_to_writing"] == 1

    result = repository.import_snapshot(snapshot)
    assert result["documents_created"] == 1
    assert result["document_revisions_created"] == 1
    document = repository.get_document(result["document_mappings"][0]["document_id"])
    assert document["content"] == "# 旧稿\n\n正文"
    assert document["assets"][0]["kind"] == "entry"
    assert document["assets"][0]["legacyImport"]["workspaceId"] is not None
    assert repository.content_store.verify(
        document["assets"][0]["legacyImport"]["originalContentBlob"]
    )
    assert len(repository.list_entries()) == 2
    assert repository.import_snapshot(snapshot)["already_imported"] is True
