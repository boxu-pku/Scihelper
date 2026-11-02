from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

import backend.researchapp.backup as backup_module
from backend.researchapp.backup import (
    RAW_SNAPSHOT_FORMAT,
    BackupValidationError,
    RestoreError,
    cancel_staged_restore,
    consume_staged_restore,
    create_backup,
    create_raw_snapshot,
    initialize_repository_safely,
    list_managed_backups,
    managed_backup_path,
    restore_backup,
    stage_restore,
    staged_restore_status,
    verify_backup,
    verify_raw_snapshot,
)
from backend.researchapp.content_store import ContentStore
from backend.researchapp.database import Database, SCHEMA_VERSION
from backend.researchapp.embedded_images import NEUTRAL_IMAGE_PLACEHOLDER
from backend.researchapp.errors import Conflict, ValidationFailure
from backend.researchapp.repository import Repository
from backend.tests.test_database_upgrade import V5_BOOK_SCHEMA


def legacy_snapshot() -> dict:
    return {
        "version": "15.0-direction-binding",
        "sections": [
            {
                "id": "section-direction-1",
                "kind": "direction",
                "title": "激光冲击",
                "subsections": [
                    {"id": "sub-1", "type": "text", "title": "研究目标", "content": "目标内容"}
                ],
            },
            {
                "id": "section-schedule",
                "kind": "schedule",
                "events": [
                    {"id": "event-1", "text": "准备实验", "directionId": "section-direction-1"},
                    {"id": "event-2", "text": "孤立任务", "directionId": "removed-direction"},
                ],
            },
            {
                "id": "section-literature",
                "kind": "literature-diary",
                "entries": [
                    {"id": "lit-1", "title": "论文", "note": '<img src="data:image/png;base64,iVBORw0KGgo=">'}
                ],
            },
        ],
    }


def test_migration_preview_import_and_idempotency(repository) -> None:
    snapshot = legacy_snapshot()
    preview = repository.migration_preview(snapshot)
    expected_preview = {
        "source_version": "15.0-direction-binding",
        "sections": 3,
        "directions": 1,
        "entries": 4,
        "subsections": 1,
        "entries_by_kind": {
            "literature": 1,
            "note": 1,
            "schedule": 2,
        },
        "entries_by_role": {"record": 4},
        "orphan_bindings": 1,
        "orphan_direction_ids": ["removed-direction"],
        "duplicate_legacy_ids": [],
        "invalid_nodes": 0,
        "base64_assets": 1,
        "warnings": ["orphan direction bindings will become unclassified"],
    }
    for key, value in expected_preview.items():
        assert preview[key] == value

    first = repository.import_snapshot(snapshot)
    second = repository.import_snapshot(snapshot)
    assert first["workspaces_created"] == 1
    assert first["entries_created"] == 4
    expected_counts = {
        "workspaces": 1,
        "entries": 4,
        "entries_by_kind": {
            "literature": 1,
            "note": 1,
            "schedule": 2,
        },
        "entries_by_role": {"record": 4},
    }
    assert first["reconciliation"]["status"] == "matched"
    assert first["reconciliation"]["expected"] == expected_counts
    assert first["reconciliation"]["actual"] == expected_counts
    assert first["reconciliation"]["orphan_direction_ids"] == ["removed-direction"]
    assert first["reconciliation"]["expected_digest"] == first["reconciliation"]["actual_digest"]
    assert len(first["reconciliation"]["expected_digest"]) == 64
    assert first["assets_extracted"] == 1
    assert second["already_imported"] is True
    assert repository.counts()["migration_runs"] == 1
    entries = repository.list_entries()
    assert len(entries) == 4
    assert next(item for item in entries if item["legacy_id"] == "event-2")["workspace_id"] is None
    migrated_literature = next(item for item in entries if item["legacy_id"] == "lit-1")
    assert "data:image" not in migrated_literature["content"]["note"]
    assert first["assets"][0]["url"] in migrated_literature["content"]["note"]
    assert repository.content_store.get_bytes(first["assets"][0]["digest"]) == b"\x89PNG\r\n\x1a\n"
    assert repository.content_store.has(first["snapshot_hash"])


def test_migration_imports_nested_libraries_trash_and_original_times(repository) -> None:
    snapshot = {
        "dataVersion": "15.0-direction-binding",
        "paperLibrary": [{"id": "library-paper", "title": "馆藏文献"}],
        "failureLibrary": [{
            "id": "failure",
            "title": "失败复盘",
            "sourceSectionId": "direction-a",
            "sourceSubsectionId": "experiment-section",
            "experimentId": "experiment-1",
            "savedAt": "2026-06-02T03:04:05Z",
        }],
        "recycleBin": [{
            "type": "schedule-entry",
            "deletedAt": "2026-07-01T02:03:04Z",
            "payload": {"id": "deleted-event", "text": "已删除", "directionId": "direction-a"},
        }],
        "sections": [{
            "id": "direction-a",
            "kind": "direction",
            "title": "方向 A",
            "createdAt": "2025-01-02T03:04:05Z",
            "subsections": [
                {
                    "id": "experiment-section",
                    "type": "experiment",
                    "title": "实验",
                    "experiments": [{
                        "id": "experiment-1",
                        "title": "Shot 1",
                        "references": ["paper-1", "missing-paper"],
                        "updatedAt": 1_700_000_001_000,
                    }],
                },
                {
                    "id": "literature-section",
                    "type": "literature",
                    "title": "文献",
                    "categories": [{"papers": [{"id": "paper-1", "title": "论文 A"}]}],
                },
            ],
        }],
    }

    preview = repository.migration_preview(snapshot)
    assert preview["entries"] == 7
    result = repository.import_snapshot(snapshot)
    assert result["reconciliation"]["status"] == "matched"
    assert result["entries_created"] == preview["entries"]
    assert len(repository.list_entries()) == 4
    assert len(repository.list_entries(include_supporting=True)) == 6
    assert {
        item["content"]["_migration"]["recordRole"]
        for item in repository.list_entries(include_supporting=True)
    } == {"record", "structure"}
    deleted = repository.list_deleted_entries()
    assert len(deleted) == 1
    assert deleted[0]["legacy_id"] == "deleted-event"
    assert deleted[0]["workspace_id"] is not None
    assert deleted[0]["deleted_at"] == "2026-07-01T02:03:04.000Z"
    experiment = next(item for item in repository.list_entries() if item["legacy_id"] == "experiment-1")
    assert experiment["updated_at"] == "2023-11-14T22:13:21.000Z"
    assert experiment["content"]["references"] == ["paper-1", "missing-paper"]
    paper = next(item for item in repository.list_entries() if item["legacy_id"] == "paper-1")
    assert experiment["content"]["_migration"]["resolvedReferences"] == [paper["id"]]
    assert experiment["content"]["_migration"]["danglingReferenceIds"] == ["missing-paper"]
    failure = next(item for item in repository.list_entries() if item["legacy_id"] == "failure")
    assert failure["workspace_id"] is not None
    assert failure["created_at"] == "2026-06-02T03:04:05.000Z"
    assert failure["content"]["experimentId"] == "experiment-1"
    assert failure["content"]["sourceSubsectionId"] == "experiment-section"
    assert failure["content"]["_migration"]["resolvedRelations"] == {
        "experimentId": experiment["id"],
        "sourceSubsectionId": next(
            item["id"]
            for item in repository.list_entries(include_supporting=True)
            if item["legacy_id"] == "experiment-section"
        ),
    }
    assert result["relationship_resolution"] == {
        "references_resolved": 1,
        "relations_resolved": 4,
        "dangling_legacy_ids": ["missing-paper"],
        "ambiguous_legacy_ids": [],
        "type_mismatch_legacy_ids": [],
    }
    workspace = repository.list_workspaces()[0]
    assert workspace["created_at"] == "2025-01-02T03:04:05.000Z"


def test_migration_neutralizes_whole_bad_data_url_and_keeps_raw_snapshot(repository) -> None:
    valid = "data:image/png;base64,iVBORw0KGgo="
    malformed = valid + "!bad-suffix"
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{
            "id": "direction-images",
            "kind": "direction",
            "subsections": [{
                "id": "image-note",
                "type": "text",
                "content": f'<img src="{valid}"><img src="{valid}"><img src="{malformed}">',
            }],
        }],
    }

    preview = repository.migration_preview(snapshot)
    assert preview["extractable_image_occurrences"] == 2
    assert preview["unique_image_blobs"] == 1
    assert preview["embedded_image_issues"] == {"invalid_base64": 1}

    result = repository.import_snapshot(snapshot)
    assert result["asset_occurrences"] == 2
    assert result["extractable_image_occurrences"] == 2
    assert result["unique_assets_extracted"] == 1
    assert result["unique_image_blobs"] == 1
    assert result["neutralized_image_occurrences"] == 1
    assert result["assets_extracted"] == 1
    migrated = next(
        item for item in repository.list_entries() if item["legacy_id"] == "image-note"
    )
    content = migrated["content"]["content"]
    assert content.count(result["assets"][0]["url"]) == 2
    assert NEUTRAL_IMAGE_PLACEHOLDER in content
    assert "data:image" not in content
    assert "!bad-suffix" not in content

    raw_snapshot = repository.content_store.get_bytes(result["snapshot_hash"]).decode("utf-8")
    assert malformed in raw_snapshot


def test_migration_neutralizes_malformed_image_data_url_without_partial_rewrite(
    repository,
) -> None:
    malformed = "data:image;base64,AAAA!unsafe-suffix"
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{
            "id": "direction-malformed-image",
            "kind": "direction",
            "subsections": [{
                "id": "malformed-image-note",
                "type": "text",
                "content": f'<img src="{malformed}">',
            }],
        }],
    }

    preview = repository.migration_preview(snapshot)
    assert preview["extractable_image_occurrences"] == 0
    assert preview["embedded_image_issues"] == {"invalid_data_url": 1}

    result = repository.import_snapshot(snapshot)
    migrated = next(
        item
        for item in repository.list_entries()
        if item["legacy_id"] == "malformed-image-note"
    )
    assert migrated["content"]["content"] == (
        f'<img src="{NEUTRAL_IMAGE_PLACEHOLDER}">'
    )
    assert "unsafe-suffix" not in migrated["content"]["content"]
    assert result["assets_extracted"] == 0
    raw_snapshot = repository.content_store.get_bytes(result["snapshot_hash"]).decode()
    assert malformed in raw_snapshot


def test_duplicate_direction_import_uses_source_path_plan_keys(repository) -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [
            {
                "id": "same-direction",
                "kind": "direction",
                "title": "方向一",
                "subsections": [{"id": "note-one", "type": "text"}],
            },
            {
                "id": "same-direction",
                "kind": "direction",
                "title": "方向二",
                "subsections": [{"id": "note-two", "type": "text"}],
            },
            {
                "id": "schedule",
                "kind": "schedule",
                "events": [{
                    "id": "external-note",
                    "directionId": "same-direction",
                    "text": "不能猜测绑定",
                }],
            },
        ],
    }

    preview = repository.migration_preview(snapshot)
    assert preview["ambiguous_direction_ids"] == ["same-direction"]
    repository.import_snapshot(snapshot)
    workspaces = {
        item["metadata"]["sourcePath"]: item["id"]
        for item in repository.list_workspaces()
    }
    entries = {item["legacy_id"]: item for item in repository.list_entries()}
    assert entries["note-one"]["workspace_id"] == workspaces["sections[0]"]
    assert entries["note-two"]["workspace_id"] == workspaces["sections[1]"]
    assert entries["external-note"]["workspace_id"] is None


def test_recycled_experiment_and_paper_relationships_resolve_semantically(repository) -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{
            "id": "direction-relations",
            "kind": "direction",
            "subsections": [
                {"id": "experiment-subsection", "type": "experiment", "experiments": []},
                {"id": "literature-subsection", "type": "literature", "categories": []},
            ],
        }],
        "recycleBin": [
            {
                "id": "trash-experiment",
                "type": "experiment",
                "sourceSectionId": "direction-relations",
                "sourceSubsectionId": "experiment-subsection",
                "references": ["deleted-paper"],
                "payload": {"id": "deleted-experiment", "title": "已删除实验"},
            },
            {
                "id": "trash-paper",
                "type": "paper",
                "sourceSectionId": "direction-relations",
                "sourceSubsectionId": "literature-subsection",
                "payload": {"id": "deleted-paper", "title": "已删除论文"},
            },
            {
                "id": "trash-failure",
                "type": "failure-record",
                "sourceSectionId": "direction-relations",
                "sourceSubsectionId": "experiment-subsection",
                "experimentId": "deleted-experiment",
                "payload": {"id": "deleted-failure", "title": "已删除复盘"},
            },
        ],
    }

    result = repository.import_snapshot(snapshot)
    deleted = {item["legacy_id"]: item for item in repository.list_deleted_entries()}
    experiment = deleted["deleted-experiment"]
    paper = deleted["deleted-paper"]
    failure = deleted["deleted-failure"]
    supporting = {
        item["legacy_id"]: item
        for item in repository.list_entries(include_supporting=True)
    }
    assert experiment["content"]["references"] == ["deleted-paper"]
    assert experiment["content"]["sourceSubsectionId"] == "experiment-subsection"
    assert experiment["content"]["_migration"]["resolvedReferences"] == [paper["id"]]
    assert experiment["content"]["_migration"]["resolvedRelations"] == {
        "sourceSubsectionId": supporting["experiment-subsection"]["id"]
    }
    assert paper["content"]["_migration"]["resolvedRelations"] == {
        "sourceSubsectionId": supporting["literature-subsection"]["id"]
    }
    assert failure["content"]["experimentId"] == "deleted-experiment"
    assert failure["content"]["sourceSubsectionId"] == "experiment-subsection"
    assert failure["content"]["_migration"]["resolvedRelations"] == {
        "experimentId": experiment["id"],
        "sourceSubsectionId": supporting["experiment-subsection"]["id"],
    }
    assert result["relationship_resolution"]["references_resolved"] == 1
    assert result["relationship_resolution"]["relations_resolved"] == 4
    assert result["relationship_resolution"]["type_mismatch_legacy_ids"] == []


def test_deleted_subsection_and_exact_parent_path_disambiguate_relations(repository) -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "failureLibrary": [{
            "id": "failure-duplicate-experiment",
            "sourceSectionId": "direction-relations",
            "sourceSubsectionId": "subsection-b",
            "experimentId": "duplicate-experiment",
        }],
        "sections": [{
            "id": "direction-relations",
            "kind": "direction",
            "subsections": [
                {
                    "id": "subsection-a",
                    "type": "experiment",
                    "experiments": [{"id": "duplicate-experiment", "title": "A"}],
                },
                {
                    "id": "subsection-b",
                    "type": "experiment",
                    "experiments": [{"id": "duplicate-experiment", "title": "B"}],
                },
            ],
            "recycleBin": [{
                "id": "deleted-subsection",
                "type": "subsection",
                "payload": {
                    "id": "deleted-subsection",
                    "type": "experiment",
                    "title": "已删除实验小节",
                },
            }],
        }],
        "recycleBin": [{
            "id": "deleted-failure-wrapper",
            "type": "failure-record",
            "sourceSectionId": "direction-relations",
            "sourceSubsectionId": "deleted-subsection",
            "payload": {"id": "deleted-failure", "title": "已删除失败记录"},
        }],
    }

    preview = repository.migration_preview(snapshot)
    assert preview["relationship_resolution"] == {
        "dangling_legacy_ids": [],
        "ambiguous_legacy_ids": [],
        "type_mismatch_legacy_ids": [],
    }
    result = repository.import_snapshot(snapshot)
    active = {item["legacy_id"]: item for item in repository.list_entries()}
    supporting = {
        item["legacy_id"]: item
        for item in repository.list_entries(include_supporting=True)
    }
    deleted = {item["legacy_id"]: item for item in repository.list_deleted_entries()}

    failure = active["failure-duplicate-experiment"]
    selected_experiment = next(
        item
        for item in repository.list_entries()
        if item["legacy_id"] == "duplicate-experiment" and item["title"] == "B"
    )
    assert failure["content"]["experimentId"] == "duplicate-experiment"
    assert failure["content"]["_migration"]["resolvedRelations"] == {
        "experimentId": selected_experiment["id"],
        "sourceSubsectionId": supporting["subsection-b"]["id"],
    }

    deleted_failure = deleted["deleted-failure"]
    deleted_subsection = deleted["deleted-subsection"]
    assert deleted_subsection["content"]["_migration"]["legacyKind"] == "subsection:experiment"
    assert deleted_failure["content"]["sourceSubsectionId"] == "deleted-subsection"
    assert deleted_failure["content"]["_migration"]["resolvedRelations"] == {
        "sourceSubsectionId": deleted_subsection["id"],
    }
    # The two nested experiments also receive auditable parent-subsection
    # links, in addition to the failure-record relations asserted above.
    assert result["relationship_resolution"]["relations_resolved"] == 5


def test_ambiguous_relationships_are_reported_and_never_guessed(repository) -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "paperLibrary": [
            {"id": "duplicate-paper", "title": "版本一"},
            {"id": "duplicate-paper", "title": "版本二"},
        ],
        "sections": [{
            "id": "direction-ambiguous",
            "kind": "direction",
            "subsections": [{
                "id": "experiment-subsection",
                "type": "experiment",
                "experiments": [{
                    "id": "experiment-owner",
                    "references": ["duplicate-paper"],
                }],
            }],
        }],
    }

    preview = repository.migration_preview(snapshot)
    assert preview["relationship_resolution"]["ambiguous_legacy_ids"] == [
        "duplicate-paper"
    ]
    result = repository.import_snapshot(snapshot)
    experiment = next(
        item
        for item in repository.list_entries()
        if item["legacy_id"] == "experiment-owner"
    )
    migration = experiment["content"]["_migration"]
    assert experiment["content"]["references"] == ["duplicate-paper"]
    assert migration["resolvedReferences"] == []
    assert migration["ambiguousReferenceIds"] == ["duplicate-paper"]
    assert result["relationship_resolution"]["ambiguous_legacy_ids"] == [
        "duplicate-paper"
    ]


def test_relationship_resolution_reports_type_mismatch_without_rewriting_raw_ids(repository) -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "failureLibrary": [{
            "id": "failure-wrong-types",
            "experimentId": "paper-target",
            "sourceSubsectionId": "experiment-target",
        }],
        "sections": [{
            "id": "direction-types",
            "kind": "direction",
            "subsections": [
                {
                    "id": "experiment-subsection",
                    "type": "experiment",
                    "experiments": [{
                        "id": "experiment-target",
                        "references": ["experiment-target"],
                    }],
                },
                {
                    "id": "literature-subsection",
                    "type": "literature",
                    "categories": [{"papers": [{"id": "paper-target"}]}],
                },
            ],
        }],
    }

    preview = repository.migration_preview(snapshot)
    assert preview["relationship_resolution"]["type_mismatch_legacy_ids"] == [
        "experiment-target",
        "paper-target",
    ]
    result = repository.import_snapshot(snapshot)
    assert result["relationship_resolution"]["type_mismatch_legacy_ids"] == [
        "experiment-target",
        "paper-target",
    ]
    entries = {item["legacy_id"]: item for item in repository.list_entries()}
    experiment = entries["experiment-target"]
    failure = entries["failure-wrong-types"]
    assert experiment["content"]["references"] == ["experiment-target"]
    assert experiment["content"]["_migration"]["typeMismatchReferenceIds"] == [
        "experiment-target"
    ]
    assert failure["content"]["experimentId"] == "paper-target"
    assert failure["content"]["sourceSubsectionId"] == "experiment-target"
    assert failure["content"]["_migration"]["typeMismatchRelationIds"] == [
        "experiment-target",
        "paper-target",
    ]
    assert "resolvedRelations" not in failure["content"]["_migration"]


def test_import_rejects_unsupported_or_malformed_snapshot_collections(repository) -> None:
    unsupported = {"version": "14.9", "sections": []}
    malformed = {
        "version": "15.0-direction-binding",
        "sections": [{"id": "direction", "kind": "direction", "subsections": {}}],
        "paperLibrary": {},
    }

    assert repository.migration_preview(unsupported)["supported_version"] is False
    assert repository.migration_preview(malformed)["schema_errors"] == [
        "$.paperLibrary must be a list",
        "$.sections[0].subsections must be a list",
    ]
    with pytest.raises(ValidationFailure, match="unsupported snapshot version"):
        repository.import_snapshot(unsupported)
    with pytest.raises(ValidationFailure, match="snapshot schema errors"):
        repository.import_snapshot(malformed)
    assert repository.counts()["migration_runs"] == 0


def test_data_root_allows_only_one_distinct_browser_v15_cutover(repository) -> None:
    first = {
        "version": "15.0-direction-binding",
        "sections": [{"id": "direction-one", "kind": "direction"}],
    }
    second = {
        "version": "15.0-direction-binding",
        "sections": [{"id": "direction-two", "kind": "direction"}],
    }

    repository.import_snapshot(first)
    assert repository.import_snapshot(first)["already_imported"] is True
    with pytest.raises(Conflict) as raised:
        repository.import_snapshot(second)
    assert raised.value.code == "migration_already_completed"
    assert repository.counts()["migration_runs"] == 1
    assert [
        item["metadata"]["legacyOriginalId"]
        for item in repository.list_workspaces()
    ] == ["direction-one"]


def test_migration_reconciliation_detects_field_mutation_and_rolls_back_database(
    repository,
) -> None:
    before_blobs = {
        path.relative_to(repository.content_store.root)
        for path in repository.content_store.root.rglob("*")
        if path.is_file()
    }
    with repository.database.connect() as connection:
        connection.execute(
            """CREATE TRIGGER corrupt_migration_entry
               AFTER INSERT ON entries
               BEGIN
                   UPDATE entries SET kind='tampered' WHERE id=NEW.id;
               END"""
        )

    with pytest.raises(RuntimeError, match="migration reconciliation failed"):
        repository.import_snapshot(legacy_snapshot())

    counts = repository.counts()
    assert counts["workspaces"] == 0
    assert counts["entries"] == 0
    assert counts["migration_runs"] == 0
    after_blobs = {
        path.relative_to(repository.content_store.root)
        for path in repository.content_store.root.rglob("*")
        if path.is_file()
    }
    assert after_blobs > before_blobs


def test_migration_reconciliation_runs_after_migration_and_audit_inserts(
    repository,
) -> None:
    with repository.database.connect() as connection:
        connection.execute(
            """CREATE TRIGGER corrupt_after_migration_run
               AFTER INSERT ON migration_runs
               BEGIN
                   UPDATE entries SET kind='tampered-after-check';
               END"""
        )

    with pytest.raises(RuntimeError, match="migration reconciliation failed"):
        repository.import_snapshot(legacy_snapshot())

    counts = repository.counts()
    assert counts["workspaces"] == 0
    assert counts["entries"] == 0
    assert counts["migration_runs"] == 0


def test_concurrent_identical_migration_keeps_committed_snapshot(repository) -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{"id": "direction-concurrent", "kind": "direction", "title": "并发方向"}],
    }
    second_repository = Repository(
        Database(repository.database.path),
        ContentStore(repository.content_store.root),
    )
    second_repository.initialize()
    barrier = threading.Barrier(2)
    original_put = ContentStore.put_bytes

    def synchronized_put(store: ContentStore, data: bytes) -> str:
        barrier.wait(timeout=5)
        return original_put(store, data)

    repository.content_store.put_bytes = synchronized_put.__get__(
        repository.content_store, ContentStore
    )
    second_repository.content_store.put_bytes = synchronized_put.__get__(
        second_repository.content_store, ContentStore
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(
            lambda repo: repo.import_snapshot(snapshot),
            (repository, second_repository),
        ))

    assert sorted(result["already_imported"] for result in results) == [False, True]
    assert repository.counts()["migration_runs"] == 1
    assert len(repository.list_workspaces()) == 1
    assert repository.content_store.has(results[0]["snapshot_hash"])


def test_backup_has_manifest_checksums_and_no_secrets(repository, tmp_path: Path) -> None:
    repository.ensure_default_model_profiles()
    repository.create_workspace("备份测试")
    # Rebuildable/runtime artifacts sit beside the authoritative data and must
    # never be swept into a portable archive.
    (tmp_path / "vector-indexes").mkdir()
    (tmp_path / "vector-indexes" / "must-not-back-up.txt").write_text(
        "VECTOR-CACHE-SECRET", encoding="utf-8"
    )
    (tmp_path / ".runtime-cache").mkdir()
    (tmp_path / ".runtime-cache" / "must-not-back-up.txt").write_text(
        "RUNTIME-CACHE-SECRET", encoding="utf-8"
    )
    destination = create_backup(repository, tmp_path / "portable.zip")

    with ZipFile(destination) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read("manifest.json"))
        assert "database/researchapp.sqlite3" in names
        assert manifest["format"] == "researchapp-backup-v3"
        assert manifest["schema_version"] == SCHEMA_VERSION
        assert manifest["secrets_included"] is False
        assert "database/researchapp.sqlite3" in manifest["checksums"]
        assert manifest["records"]["format"] == "researchapp-sqlite-jsonl-v1"
        assert manifest["records"]["table_count"] == len(
            backup_module.PORTABLE_RECORD_TABLES
        )
        assert set(manifest["records"]["tables"]) == set(
            backup_module.PORTABLE_RECORD_TABLES
        )
        assert "records/knowledge_chunks.jsonl" not in names
        assert "records/knowledge_index_versions.jsonl" not in names
        for archive_name, expected_digest in manifest["checksums"].items():
            assert hashlib.sha256(archive.read(archive_name)).hexdigest() == expected_digest
        raw = b"".join(
            archive.read(name)
            for name in names
            if name.endswith((".json", ".jsonl", ".sqlite3"))
        )
        assert b"api_key" not in raw.lower()
        assert b"VECTOR-CACHE-SECRET" not in raw
        assert b"RUNTIME-CACHE-SECRET" not in raw

    verified = verify_backup(destination)
    assert verified["format"] == "researchapp-backup-v3"


def test_provider_query_secret_is_rejected_before_database_and_backup(
    repository,
    tmp_path: Path,
) -> None:
    query_secret = "query-secret-must-never-enter-authoritative-data"
    with pytest.raises(ValidationFailure):
        repository.put_model_profile(
            "unsafe-query-profile",
            name="Unsafe query profile",
            provider="openai",
            base_url=f"https://api.example.test/v1?api_key={query_secret}",
            model="chat-model",
        )

    with repository.database.connect() as connection:
        assert connection.execute(
            "SELECT 1 FROM model_profiles WHERE id=?",
            ("unsafe-query-profile",),
        ).fetchone() is None

    destination = create_backup(repository, tmp_path / "query-secret-check.zip")
    with ZipFile(destination) as archive:
        portable_payload = b"".join(
            archive.read(name)
            for name in archive.namelist()
            if name.endswith((".json", ".jsonl", ".sqlite3"))
        )
    assert query_secret.encode() not in portable_payload


def test_backup_jsonl_rows_are_canonical_and_sorted_by_primary_key(
    repository,
    tmp_path: Path,
) -> None:
    identifiers = [
        repository.create_workspace(name)["id"]
        for name in ("第三", "第一", "第二")
    ]
    destination = create_backup(repository, tmp_path / "records.zip")

    with ZipFile(destination) as archive:
        lines = archive.read("records/workspaces.jsonl").decode("utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert [row["id"] for row in rows] == sorted(identifiers)
    assert lines == [
        json.dumps(
            row,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        for row in rows
    ]


def test_backup_is_built_next_to_target_and_replaced_atomically(
    repository,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "portable.zip"
    replaced: list[tuple[Path, Path]] = []
    original_replace = os.replace

    def record_replace(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
        source_path = Path(source)
        target_path = Path(target)
        assert source_path.parent == destination.parent
        assert source_path.name.startswith(f".{destination.name}.")
        replaced.append((source_path, target_path))
        original_replace(source, target)

    monkeypatch.setattr(backup_module.os, "replace", record_replace)
    assert create_backup(repository, destination) == destination.resolve()
    assert replaced and replaced[0][1] == destination.resolve()
    assert not list(tmp_path.glob(f".{destination.name}.*.tmp"))


def test_backup_failure_preserves_existing_destination(
    repository,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "portable.zip"
    original = b"existing-backup-must-survive"
    destination.write_bytes(original)

    def fail_replace(_source: str | os.PathLike[str], _target: str | os.PathLike[str]) -> None:
        raise OSError("injected replace failure")

    monkeypatch.setattr(backup_module.os, "replace", fail_replace)
    with pytest.raises(OSError, match="injected replace failure"):
        create_backup(repository, destination)

    assert destination.read_bytes() == original
    assert not list(tmp_path.glob(f".{destination.name}.*.tmp"))


def _create_v5_data_root(root: Path) -> tuple[Path, str]:
    root.mkdir(parents=True)
    database_path = root / "researchapp.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(V5_BOOK_SCHEMA)
    content_store = ContentStore(root / "content")
    content_store.initialize()
    digest = content_store.put_text("v5 immutable attachment")
    return database_path, digest


def test_raw_v5_snapshot_create_verify_restore_and_upgrade_to_v7(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "v5-source"
    database_path, digest = _create_v5_data_root(source)
    snapshot = create_raw_snapshot(
        database_path,
        source / "content",
        tmp_path / "v5-raw.zip",
    )

    verified = verify_raw_snapshot(snapshot)
    assert verified["format"] == RAW_SNAPSHOT_FORMAT
    assert verified["manifest"]["schema_version"] == 5
    assert "records" not in verified["manifest"]
    with ZipFile(snapshot) as archive:
        assert not any(name.startswith("records/") for name in archive.namelist())

    strip_calls = 0
    original_strip = backup_module._strip_rebuildable_indexes

    def reject_raw_strip(path: Path) -> None:
        nonlocal strip_calls
        strip_calls += 1
        original_strip(path)

    monkeypatch.setattr(backup_module, "_strip_rebuildable_indexes", reject_raw_strip)
    target = tmp_path / "v5-restored"
    restored = restore_backup(snapshot, target)
    assert restored["format"] == RAW_SNAPSHOT_FORMAT
    assert restored["search_indexes_restored"] is True
    assert strip_calls == 0
    with sqlite3.connect(target / "researchapp.sqlite3") as connection:
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == "5"
        assert connection.execute(
            "SELECT title FROM books WHERE id='book-old'"
        ).fetchone()[0] == "旧读本"
    assert ContentStore(target / "content").has(digest)

    repository = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    first = initialize_repository_safely(repository, target)
    second = initialize_repository_safely(repository, target)
    assert first["pre_upgrade_snapshot"] is not None
    assert second["pre_upgrade_snapshot"] is None
    assert len(list((target / "backups").glob("pre-upgrade-schema-5-*.zip"))) == 1
    assert repository.database.migration_status()["status"] == "ready"
    assert repository.get_book("book-old")["title"] == "旧读本"
    assert ContentStore(target / "content").has(digest)


def test_staged_restore_is_copied_below_backups_and_consumed_on_startup(
    repository,
    tmp_path: Path,
) -> None:
    archived_workspace = repository.create_workspace("归档中的方向")
    external_archive = create_backup(repository, tmp_path / "external.zip")

    target = tmp_path / "staged-target"
    current = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    current.initialize()
    old_workspace = current.create_workspace("恢复前方向")
    session = target / ".http-session-token"
    session.write_text("preserve-session", encoding="utf-8")

    staged = stage_restore(external_archive, target)
    staged_archive = Path(staged["archive"])
    assert staged["status"] == "staged"
    assert staged["restart_required"] is True
    assert staged_archive.parent == (target / "backups").resolve()
    marker_path = target / "runtime" / "pending-restore.json"
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    assert marker["archive"] == staged_archive.name
    assert "/" not in marker["archive"]
    assert marker["archive_sha256"] == hashlib.sha256(
        staged_archive.read_bytes()
    ).hexdigest()

    consumed = consume_staged_restore(target)
    assert consumed is not None
    assert consumed["status"] == "consumed"
    assert not marker_path.exists()
    assert (target / "runtime" / "last-restore.json").is_file()
    assert session.read_text(encoding="utf-8") == "preserve-session"
    restored = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    restored_names = {item["name"] for item in restored.list_workspaces()}
    assert archived_workspace["name"] in restored_names
    assert old_workspace["name"] not in restored_names


def test_staged_restore_hash_failure_keeps_original_data(
    repository,
    tmp_path: Path,
) -> None:
    repository.create_workspace("归档数据")
    archive = create_backup(repository, tmp_path / "portable.zip")
    target = tmp_path / "hash-failure-target"
    current = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    current.initialize()
    old_workspace = current.create_workspace("必须保留")
    database_hash = hashlib.sha256((target / "researchapp.sqlite3").read_bytes()).hexdigest()

    staged = stage_restore(archive, target)
    with Path(staged["archive"]).open("ab") as output:
        output.write(b"tampered-after-stage")

    with pytest.raises(RestoreError, match="previous ResearchApp data was preserved"):
        consume_staged_restore(target)

    assert hashlib.sha256((target / "researchapp.sqlite3").read_bytes()).hexdigest() == database_hash
    unchanged = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    assert old_workspace["name"] in {item["name"] for item in unchanged.list_workspaces()}
    assert not (target / "runtime" / "pending-restore.json").exists()
    assert len(list((target / "runtime").glob("failed-restore-*.json"))) == 1


def test_managed_backup_catalog_and_staged_restore_cancellation(
    repository,
    tmp_path: Path,
) -> None:
    target = tmp_path / "catalog-target"
    current = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    current.initialize()
    archive = create_backup(current, target / "backups" / "portable.zip")
    (target / "backups" / "ignore.txt").write_text("not a backup", encoding="utf-8")

    catalog = list_managed_backups(target)
    assert [item["filename"] for item in catalog] == ["portable.zip"]
    assert catalog[0]["bytes"] == archive.stat().st_size
    assert managed_backup_path(target, "portable.zip") == archive.resolve()
    with pytest.raises(BackupValidationError):
        managed_backup_path(target, "../portable.zip")

    staged = stage_restore(archive, target)
    pending = staged_restore_status(target)
    assert pending == {
        "status": "pending",
        "filename": "portable.zip",
        "archive_sha256": staged["archive_sha256"],
        "requested_at": pending["requested_at"],
        "restart_required": True,
    }
    with pytest.raises(RestoreError, match="validator is stale"):
        cancel_staged_restore(target, "0" * 64)
    cancelled = cancel_staged_restore(target, staged["archive_sha256"])
    assert cancelled["status"] == "cancelled"
    assert staged_restore_status(target) is None
    assert archive.is_file()
    assert len(list((target / "runtime").glob("cancelled-restore-*.json"))) == 1


def test_staged_restore_install_failure_rolls_back_and_records_failure(
    repository,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository.create_workspace("归档数据")
    archive = create_backup(repository, tmp_path / "portable.zip")
    target = tmp_path / "install-failure-target"
    current = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    current.initialize()
    old_workspace = current.create_workspace("原始数据")
    old_blob = current.content_store.put_text("must survive")
    stage_restore(archive, target)

    original_move = backup_module._atomic_move

    def fail_content_install(source: Path, destination: Path) -> None:
        if (
            source.name == "content"
            and source.parent.name == "payload"
            and destination == target / "content"
        ):
            raise OSError("injected staged content failure")
        original_move(source, destination)

    monkeypatch.setattr(backup_module, "_atomic_move", fail_content_install)
    with pytest.raises(RestoreError, match="previous ResearchApp data was preserved"):
        consume_staged_restore(target)

    unchanged = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    assert old_workspace["name"] in {item["name"] for item in unchanged.list_workspaces()}
    assert unchanged.content_store.has(old_blob)
    assert len(list((target / "runtime").glob("failed-restore-*.json"))) == 1


def test_staged_restore_rejects_archive_escape_in_pending_marker(
    repository,
    tmp_path: Path,
) -> None:
    target = tmp_path / "escape-target"
    current = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    current.initialize()
    workspace = current.create_workspace("不得改写")
    archive = create_backup(repository, tmp_path / "outside.zip")
    runtime = target / "runtime"
    runtime.mkdir()
    (target / "backups").mkdir()
    (runtime / "pending-restore.json").write_text(
        json.dumps({
            "format": "researchapp-staged-restore-v1",
            "archive": "../outside.zip",
            "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            "requested_at": "2026-07-31T00:00:00Z",
        }),
        encoding="utf-8",
    )

    with pytest.raises(RestoreError, match="previous ResearchApp data was preserved"):
        consume_staged_restore(target)
    unchanged = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    assert workspace["name"] in {item["name"] for item in unchanged.list_workspaces()}
    assert len(list(runtime.glob("failed-restore-*.json"))) == 1


def _rewrite_archive(
    source: Path,
    destination: Path,
    transform,
) -> Path:
    with ZipFile(source) as original, ZipFile(destination, "w", ZIP_DEFLATED) as rewritten:
        for info in original.infolist():
            name, data = transform(info.filename, original.read(info.filename))
            rewritten.writestr(name, data)
    return destination


def _rewrite_checked_archive(
    source: Path,
    destination: Path,
    *,
    replacements: dict[str, bytes] | None = None,
    mutate_manifest=None,
    omit_prefixes: tuple[str, ...] = (),
) -> Path:
    replacements = replacements or {}
    with ZipFile(source) as original:
        manifest = json.loads(original.read("manifest.json"))
        members = {
            info.filename: replacements.get(info.filename, original.read(info.filename))
            for info in original.infolist()
            if info.filename != "manifest.json"
            and not info.filename.startswith(omit_prefixes)
        }
    manifest["checksums"] = {
        name: hashlib.sha256(data).hexdigest()
        for name, data in members.items()
    }
    if mutate_manifest is not None:
        mutate_manifest(manifest)
    with ZipFile(destination, "w", ZIP_DEFLATED) as rewritten:
        rewritten.writestr("manifest.json", json.dumps(manifest))
        for name, data in members.items():
            rewritten.writestr(name, data)
    return destination


def test_verify_backup_rejects_invalid_jsonl_even_with_updated_checksum(
    repository,
    tmp_path: Path,
) -> None:
    repository.create_workspace("JSONL 语法")
    original = create_backup(repository, tmp_path / "original.zip")
    invalid = _rewrite_checked_archive(
        original,
        tmp_path / "invalid-jsonl.zip",
        replacements={"records/workspaces.jsonl": b'{"id":\n'},
    )

    with pytest.raises(BackupValidationError, match="JSONL 'workspaces' is invalid"):
        verify_backup(invalid)


def test_verify_backup_rejects_jsonl_line_count_mismatch(
    repository,
    tmp_path: Path,
) -> None:
    repository.create_workspace("第一条")
    repository.create_workspace("第二条")
    original = create_backup(repository, tmp_path / "original.zip")
    with ZipFile(original) as archive:
        lines = archive.read("records/workspaces.jsonl").splitlines(keepends=True)
    mismatch = _rewrite_checked_archive(
        original,
        tmp_path / "line-count-mismatch.zip",
        replacements={"records/workspaces.jsonl": b"".join(lines[:-1])},
    )

    with pytest.raises(BackupValidationError, match="row count does not match SQLite"):
        verify_backup(mismatch)


def test_verify_backup_rejects_jsonl_manifest_table_count_mismatch(
    repository,
    tmp_path: Path,
) -> None:
    original = create_backup(repository, tmp_path / "original.zip")

    def change_count(manifest: dict) -> None:
        manifest["records"]["tables"]["documents"]["row_count"] += 1

    mismatch = _rewrite_checked_archive(
        original,
        tmp_path / "table-count-mismatch.zip",
        mutate_manifest=change_count,
    )
    with pytest.raises(BackupValidationError, match="row count does not match SQLite"):
        verify_backup(mismatch)


def test_verify_backup_rejects_jsonl_content_that_differs_from_sqlite(
    repository,
    tmp_path: Path,
) -> None:
    repository.create_workspace("不能被替换")
    original = create_backup(repository, tmp_path / "original.zip")
    with ZipFile(original) as archive:
        rows = [
            json.loads(line)
            for line in archive.read("records/workspaces.jsonl").decode("utf-8").splitlines()
        ]
    rows[0]["name"] = "篡改后的审计副本"
    replacement = (
        "\n".join(
            json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            for row in rows
        )
        + "\n"
    ).encode("utf-8")
    mismatch = _rewrite_checked_archive(
        original,
        tmp_path / "content-mismatch.zip",
        replacements={"records/workspaces.jsonl": replacement},
    )

    with pytest.raises(BackupValidationError, match="row does not match SQLite"):
        verify_backup(mismatch)


def test_verify_and_restore_remain_compatible_with_v2_archive(
    repository,
    tmp_path: Path,
) -> None:
    workspace = repository.create_workspace("旧版 v2 备份")
    current = create_backup(repository, tmp_path / "current-v3.zip")

    def downgrade_manifest(manifest: dict) -> None:
        manifest["format"] = "researchapp-backup-v2"
        manifest.pop("records", None)

    legacy = _rewrite_checked_archive(
        current,
        tmp_path / "legacy-v2.zip",
        mutate_manifest=downgrade_manifest,
        omit_prefixes=("records/",),
    )
    verified = verify_backup(legacy)
    assert verified["format"] == "researchapp-backup-v2"

    target = tmp_path / "legacy-restore-target"
    result = restore_backup(legacy, target)
    assert result["format"] == "researchapp-backup-v2"
    restored = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    assert workspace["id"] in {item["id"] for item in restored.list_workspaces()}


def test_verify_and_restore_remain_compatible_with_v6_v3_records(
    repository,
    tmp_path: Path,
) -> None:
    workspace = repository.create_workspace("v6 JSONL 备份")
    current = create_backup(repository, tmp_path / "current-v8.zip")
    with ZipFile(current) as archive:
        database_path = tmp_path / "v6.sqlite3"
        database_path.write_bytes(archive.read("database/researchapp.sqlite3"))
    with sqlite3.connect(database_path) as connection:
        connection.execute("DROP TABLE entry_versions")
        connection.execute("DROP TABLE book_page_versions")
        connection.execute("DROP TABLE notebook_record_versions")
        connection.execute("DROP TABLE question_versions")
        connection.execute(
            "UPDATE schema_meta SET value='6' WHERE key='schema_version'"
        )
        connection.execute(
            "UPDATE alembic_version SET version_num='20260722_01'"
        )
    # sqlite3.Connection's context manager commits but does not close; close it
    # so WAL content is checkpointed before the database bytes enter the ZIP.
    connection.close()

    def downgrade_manifest(manifest: dict) -> None:
        manifest["schema_version"] = 6
        for table_name in (
            "workspace_asset_links",
            "entry_versions",
            "book_page_versions",
            "notebook_record_versions",
            "question_versions",
        ):
            manifest["records"]["tables"].pop(table_name)
        manifest["records"]["table_count"] = len(
            backup_module.PORTABLE_RECORD_TABLES_V6
        )

    legacy = _rewrite_checked_archive(
        current,
        tmp_path / "legacy-v6-v3.zip",
        replacements={
            "database/researchapp.sqlite3": database_path.read_bytes(),
            "records/schema_meta.jsonl": (
                b'{"key":"schema_version","value":"6"}\n'
            ),
        },
        mutate_manifest=downgrade_manifest,
        omit_prefixes=(
            "records/workspace_asset_links.jsonl",
            "records/entry_versions.jsonl",
            "records/book_page_versions.jsonl",
            "records/notebook_record_versions.jsonl",
            "records/question_versions.jsonl",
        ),
    )
    verified = verify_backup(legacy)
    assert verified["manifest"]["schema_version"] == 6

    target = tmp_path / "legacy-v6-v3-restore-target"
    restore_backup(legacy, target)
    restored = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    restored.initialize()
    assert restored.database.migration_status()["status"] == "ready"
    assert workspace["id"] in {item["id"] for item in restored.list_workspaces()}


def test_verify_and_restore_remain_compatible_with_v7_v3_records(
    repository,
    tmp_path: Path,
) -> None:
    workspace = repository.create_workspace("v7 JSONL 备份")
    current = create_backup(repository, tmp_path / "current-v8-for-v7.zip")
    with ZipFile(current) as archive:
        database_path = tmp_path / "v7.sqlite3"
        database_path.write_bytes(archive.read("database/researchapp.sqlite3"))
    with sqlite3.connect(database_path) as connection:
        connection.execute("DROP TABLE entry_versions")
        connection.execute("DROP TABLE book_page_versions")
        connection.execute(
            "UPDATE schema_meta SET value='7' WHERE key='schema_version'"
        )
        connection.execute(
            "UPDATE alembic_version SET version_num='20260722_02'"
        )
    connection.close()

    def downgrade_manifest(manifest: dict) -> None:
        manifest["schema_version"] = 7
        for table_name in (
            "workspace_asset_links",
            "entry_versions",
            "book_page_versions",
        ):
            manifest["records"]["tables"].pop(table_name)
        manifest["records"]["table_count"] = len(
            backup_module.PORTABLE_RECORD_TABLES_V7
        )

    legacy = _rewrite_checked_archive(
        current,
        tmp_path / "legacy-v7-v3.zip",
        replacements={
            "database/researchapp.sqlite3": database_path.read_bytes(),
            "records/schema_meta.jsonl": (
                b'{"key":"schema_version","value":"7"}\n'
            ),
        },
        mutate_manifest=downgrade_manifest,
        omit_prefixes=(
            "records/workspace_asset_links.jsonl",
            "records/entry_versions.jsonl",
            "records/book_page_versions.jsonl",
        ),
    )
    verified = verify_backup(legacy)
    assert verified["manifest"]["schema_version"] == 7

    target = tmp_path / "legacy-v7-v3-restore-target"
    restore_backup(legacy, target)
    restored = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    restored.initialize()
    assert restored.database.migration_status()["status"] == "ready"
    assert workspace["id"] in {item["id"] for item in restored.list_workspaces()}


def test_verify_backup_rejects_tampered_member(repository, tmp_path: Path) -> None:
    original = create_backup(repository, tmp_path / "original.zip")

    def tamper(name: str, data: bytes) -> tuple[str, bytes]:
        if name == "database/researchapp.sqlite3":
            return name, data + b"tampered"
        return name, data

    tampered = _rewrite_archive(original, tmp_path / "tampered.zip", tamper)
    with pytest.raises(BackupValidationError, match="SHA-256 mismatch"):
        verify_backup(tampered)


def test_verify_backup_rejects_zip_slip_member(repository, tmp_path: Path) -> None:
    original = create_backup(repository, tmp_path / "original.zip")
    malicious = tmp_path / "zip-slip.zip"
    with ZipFile(original) as source, ZipFile(malicious, "w", ZIP_DEFLATED) as rewritten:
        for info in source.infolist():
            rewritten.writestr(info.filename, source.read(info.filename))
        rewritten.writestr("../escaped.txt", b"must-not-be-written")

    with pytest.raises(BackupValidationError, match="unsafe backup member path"):
        verify_backup(malicious)
    assert not (tmp_path / "escaped.txt").exists()


def test_verify_backup_runs_sqlite_integrity_check(repository, tmp_path: Path) -> None:
    original = create_backup(repository, tmp_path / "original.zip")
    corrupt = tmp_path / "corrupt-database.zip"
    with ZipFile(original) as source:
        manifest = json.loads(source.read("manifest.json"))
        members = {
            info.filename: source.read(info.filename)
            for info in source.infolist()
            if info.filename != "manifest.json"
        }
    members["database/researchapp.sqlite3"] = b"not a sqlite database"
    manifest["checksums"]["database/researchapp.sqlite3"] = hashlib.sha256(
        members["database/researchapp.sqlite3"]
    ).hexdigest()
    with ZipFile(corrupt, "w", ZIP_DEFLATED) as rewritten:
        rewritten.writestr("manifest.json", json.dumps(manifest))
        for name, data in members.items():
            rewritten.writestr(name, data)

    with pytest.raises(BackupValidationError, match="SQLite"):
        verify_backup(corrupt)


def test_verify_backup_rejects_arbitrary_integral_sqlite(repository, tmp_path: Path) -> None:
    fake_database = tmp_path / "arbitrary.sqlite3"
    with sqlite3.connect(fake_database) as connection:
        connection.execute("CREATE TABLE unrelated(id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO unrelated(value) VALUES('not ResearchApp')")
    database_bytes = fake_database.read_bytes()
    manifest = {
        "format": "researchapp-backup-v2",
        "schema_version": SCHEMA_VERSION,
        "secrets_included": False,
        "checksums": {
            "database/researchapp.sqlite3": hashlib.sha256(database_bytes).hexdigest(),
        },
    }
    archive = tmp_path / "arbitrary-sqlite.zip"
    with ZipFile(archive, "w", ZIP_DEFLATED) as output:
        output.writestr("manifest.json", json.dumps(manifest))
        output.writestr("database/researchapp.sqlite3", database_bytes)

    with pytest.raises(BackupValidationError, match="not a complete ResearchApp database"):
        verify_backup(archive)


def test_verify_backup_rejects_future_researchapp_schema(repository, tmp_path: Path) -> None:
    archive = create_backup(repository, tmp_path / "original.zip")
    future = tmp_path / "future-schema.zip"
    with ZipFile(archive) as source:
        manifest = json.loads(source.read("manifest.json"))
        members = {
            info.filename: source.read(info.filename)
            for info in source.infolist()
            if info.filename != "manifest.json"
        }
    database_path = tmp_path / "future.sqlite3"
    database_path.write_bytes(members["database/researchapp.sqlite3"])
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "UPDATE schema_meta SET value=? WHERE key='schema_version'",
            (str(SCHEMA_VERSION + 1),),
        )
    members["database/researchapp.sqlite3"] = database_path.read_bytes()
    manifest["schema_version"] = SCHEMA_VERSION + 1
    manifest["checksums"]["database/researchapp.sqlite3"] = hashlib.sha256(
        members["database/researchapp.sqlite3"]
    ).hexdigest()
    with ZipFile(future, "w", ZIP_DEFLATED) as output:
        output.writestr("manifest.json", json.dumps(manifest))
        for name, data in members.items():
            output.writestr(name, data)

    with pytest.raises(BackupValidationError, match="schema_version must be compatible"):
        verify_backup(future)


def test_verify_backup_rejects_unknown_sqlite_triggers(repository, tmp_path: Path) -> None:
    with repository.database.connect() as connection:
        connection.execute(
            """CREATE TRIGGER unexpected_entry_trigger
               AFTER INSERT ON entries
               BEGIN
                   UPDATE entries SET title=title WHERE id=NEW.id;
               END"""
        )
    archive = create_backup(repository, tmp_path / "with-trigger.zip")

    with pytest.raises(BackupValidationError, match="unsupported triggers"):
        verify_backup(archive)


def test_restore_backup_switches_data_and_preserves_nonportable_state(
    repository,
    tmp_path: Path,
) -> None:
    restored_workspace = repository.create_workspace("归档中的研究方向")
    restored_blob = repository.content_store.put_text("restored attachment")
    knowledge_base = repository.create_knowledge_base("需要重建索引")
    repository.add_knowledge_source(
        knowledge_base["id"],
        filename="notes.txt",
        media_type="text/plain",
        data=b"searchable source text",
    )
    parse_job = repository.claim_next_job({"knowledge_parse"})
    assert parse_job is not None
    parse_result = repository.execute_knowledge_parse_job(parse_job)
    repository.update_job(parse_job["id"], "completed", progress=1, result=parse_result)
    repository.build_knowledge_index(knowledge_base["id"])
    with repository.database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM knowledge_index_versions").fetchone()[0] == 1
    archive = create_backup(repository, tmp_path / "portable.zip")

    target = tmp_path / "restore-target"
    old_repository = Repository(Database(target / "researchapp.sqlite3"), ContentStore(target / "content"))
    old_repository.initialize()
    old_workspace = old_repository.create_workspace("恢复前的数据")
    old_blob = old_repository.content_store.put_text("old attachment")
    session_token = target / ".http-session-token"
    session_token.write_text("keep-current-session", encoding="utf-8")
    stale_vector = target / "vector-indexes" / "old-version" / "vector_store.json"
    stale_vector.parent.mkdir(parents=True)
    stale_vector.write_text("stale derived evidence", encoding="utf-8")

    result = restore_backup(archive, target)
    assert result["search_indexes_restored"] is False
    assert result["vector_indexes_restored"] is False
    assert result["secrets_restored"] is False
    assert session_token.read_text(encoding="utf-8") == "keep-current-session"
    rollback_dir = Path(result["rollback_dir"])
    assert rollback_dir.is_dir()
    assert not (target / "vector-indexes").exists()
    assert (
        rollback_dir / "vector-indexes" / "old-version" / "vector_store.json"
    ).read_text(encoding="utf-8") == "stale derived evidence"

    restored_repository = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    names = {item["name"] for item in restored_repository.list_workspaces()}
    assert restored_workspace["name"] in names
    assert old_workspace["name"] not in names
    assert restored_repository.content_store.has(restored_blob)
    assert not restored_repository.content_store.has(old_blob)
    with sqlite3.connect(target / "researchapp.sqlite3") as connection:
        assert connection.execute("SELECT COUNT(*) FROM knowledge_index_versions").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()[0] == 0
        base = connection.execute(
            "SELECT active_index_version_id,status FROM knowledge_bases WHERE id=?",
            (knowledge_base["id"],),
        ).fetchone()
    assert base == (None, "needs_index")


def test_restore_failure_automatically_rolls_back_existing_data(
    repository,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository.create_workspace("归档数据")
    archive = create_backup(repository, tmp_path / "portable.zip")

    target = tmp_path / "restore-target"
    old_repository = Repository(Database(target / "researchapp.sqlite3"), ContentStore(target / "content"))
    old_repository.initialize()
    old_workspace = old_repository.create_workspace("必须自动恢复的数据")
    old_blob = old_repository.content_store.put_text("must survive failed restore")
    session_token = target / ".http-session-token"
    session_token.write_text("unchanged-session", encoding="utf-8")
    old_vector = target / "vector-indexes" / "old-version" / "vector_store.json"
    old_vector.parent.mkdir(parents=True)
    old_vector.write_text("restore me on failure", encoding="utf-8")
    original_move = backup_module._atomic_move

    def fail_new_content(source: Path, destination: Path) -> None:
        if source.name == "content" and source.parent.name == "payload" and destination == target / "content":
            raise OSError("injected content install failure")
        original_move(source, destination)

    monkeypatch.setattr(backup_module, "_atomic_move", fail_new_content)
    with pytest.raises(OSError, match="injected content install failure"):
        restore_backup(archive, target)

    recovered = Repository(Database(target / "researchapp.sqlite3"), ContentStore(target / "content"))
    assert {item["name"] for item in recovered.list_workspaces()} >= {old_workspace["name"]}
    assert recovered.content_store.has(old_blob)
    assert session_token.read_text(encoding="utf-8") == "unchanged-session"
    assert old_vector.read_text(encoding="utf-8") == "restore me on failure"
    assert not list(target.glob("restore-rollback-*"))


def test_restore_refuses_busy_sqlite_target_without_mutation(
    repository,
    tmp_path: Path,
) -> None:
    repository.create_workspace("归档数据")
    archive = create_backup(repository, tmp_path / "portable.zip")

    target = tmp_path / "busy-target"
    old_repository = Repository(Database(target / "researchapp.sqlite3"), ContentStore(target / "content"))
    old_repository.initialize()
    old_workspace = old_repository.create_workspace("正在使用的数据")
    old_blob = old_repository.content_store.put_text("active database attachment")

    busy_connection = sqlite3.connect(target / "researchapp.sqlite3", isolation_level=None)
    busy_connection.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(RestoreError, match="appears to be in use"):
            restore_backup(archive, target)
    finally:
        busy_connection.execute("ROLLBACK")
        busy_connection.close()

    unchanged = Repository(Database(target / "researchapp.sqlite3"), ContentStore(target / "content"))
    assert {item["name"] for item in unchanged.list_workspaces()} >= {old_workspace["name"]}
    assert unchanged.content_store.has(old_blob)
    assert not list(target.glob("restore-rollback-*"))
