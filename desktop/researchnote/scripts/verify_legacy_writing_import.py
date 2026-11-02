#!/usr/bin/env python3
"""Read-only, content-level acceptance check for the original writing import.

The report intentionally contains hashes, counts and boolean checks only; it
never prints the user's Markdown body.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

from backend.researchapp.content_store import ContentStore
from backend.researchapp.legacy_writing import (
    LEGACY_WRITING_VERSION,
    load_legacy_writing_source,
    plan_legacy_writing_export,
)
from backend.researchapp.repository import canonical_json


def digest_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def readonly_connection(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def verify(source: Path, data_dir: Path) -> dict[str, object]:
    payload = load_legacy_writing_source(source)
    plan = plan_legacy_writing_export(payload, now="1970-01-01T00:00:00.000Z")
    if not plan.supported_version or plan.schema_errors:
        raise RuntimeError("source is not a supported original writing store")

    database = data_dir / "researchapp.sqlite3"
    store = ContentStore(data_dir / "content")
    checks: dict[str, bool] = {}
    imported_digests: list[str] = []
    with readonly_connection(database) as connection:
        migration = connection.execute(
            """SELECT payload_hash,snapshot_hash,result_json FROM migration_runs
               WHERE source_version=? ORDER BY created_at,id LIMIT 1""",
            (LEGACY_WRITING_VERSION,),
        ).fetchone()
        if migration is None:
            raise RuntimeError("completed original-writing migration not found")
        result = json.loads(migration["result_json"])
        mappings = {
            item["legacy_entry_id"]: item
            for item in result.get("document_mappings", [])
        }
        checks["mapping_count"] = len(mappings) == len(plan.entries)
        checks["payload_hash"] = migration["payload_hash"] == digest_text(canonical_json(payload))
        checks["snapshot_blob"] = (
            migration["snapshot_hash"] == result.get("snapshot_hash")
            and store.verify(migration["snapshot_hash"])
        )

        workspace_by_legacy = {
            row["legacy_id"].removeprefix(f"{LEGACY_WRITING_VERSION}:"): row["id"]
            for row in connection.execute(
                "SELECT id,legacy_id FROM workspaces WHERE legacy_id LIKE ? AND deleted_at IS NULL",
                (f"{LEGACY_WRITING_VERSION}:%",),
            )
        }
        checks["workspace_count"] = len(workspace_by_legacy) == len(plan.projects)

        for entry in plan.entries:
            mapping = mappings.get(entry.legacy_id)
            if mapping is None:
                checks[f"entry:{entry.legacy_id}:mapping"] = False
                continue
            source_row = connection.execute(
                "SELECT * FROM entries WHERE id=?", (mapping["source_entry_id"],)
            ).fetchone()
            document = connection.execute(
                "SELECT * FROM documents WHERE id=?", (mapping["document_id"],)
            ).fetchone()
            revision = connection.execute(
                "SELECT * FROM document_revisions WHERE id=?", (mapping["revision_id"],)
            ).fetchone()
            if source_row is None or document is None or revision is None:
                checks[f"entry:{entry.legacy_id}:rows"] = False
                continue

            source_content = json.loads(source_row["content_json"])
            assets = json.loads(document["assets_json"])
            source_digest = digest_text(source_row["content_json"])
            markdown_digest = digest_text(entry.markdown)
            original_blob = source_content.get("_migration", {}).get("originalContentBlob")
            expected_workspace = next(
                (workspace_by_legacy[item] for item in entry.project_ids if item in workspace_by_legacy),
                None,
            )
            checks[f"entry:{entry.legacy_id}:source"] = (
                source_row["legacy_id"] == f"{LEGACY_WRITING_VERSION}:{entry.legacy_id}"
                and source_row["workspace_id"] == expected_workspace
                and source_row["kind"] == "writing_source"
                and source_row["title"] == entry.title
                and source_content.get("markdown") == entry.markdown
                and source_row["created_at"] == entry.created_at
                and source_row["updated_at"] == entry.updated_at
                and source_row["deleted_at"] is None
            )
            checks[f"entry:{entry.legacy_id}:document"] = (
                document["title"] == entry.title
                and document["content"] == entry.markdown
                and document["content_hash"] == markdown_digest
                and document["revision"] == 1
                and document["current_revision_id"] == revision["id"]
                and document["created_at"] == entry.created_at
                and document["updated_at"] == entry.updated_at
                and document["deleted_at"] is None
            )
            checks[f"entry:{entry.legacy_id}:revision"] = (
                revision["document_id"] == document["id"]
                and revision["revision_number"] == 1
                and revision["title"] == entry.title
                and revision["content"] == entry.markdown
                and revision["content_hash"] == markdown_digest
                and revision["label"] == "导入原版 Markdown 写作"
            )
            checks[f"entry:{entry.legacy_id}:asset_ref"] = (
                len(assets) == 1
                and assets[0].get("kind") == "entry"
                and assets[0].get("id") == source_row["id"]
                and assets[0].get("version") == "1"
                and assets[0].get("fingerprint") == source_digest
                and assets[0].get("anchor", {}).get("quoteHash") == source_digest
            )
            checks[f"entry:{entry.legacy_id}:original_blob"] = (
                original_blob == markdown_digest and store.verify(markdown_digest)
            )
            imported_digests.append(markdown_digest)

        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        checks["sqlite_integrity"] = integrity == "ok"

    failed = sorted(key for key, passed in checks.items() if not passed)
    return {
        "status": "matched" if not failed else "failed",
        "source_version": LEGACY_WRITING_VERSION,
        "source_entries": len(plan.entries),
        "imported_content_sha256": sorted(set(imported_digests)),
        "checks": len(checks),
        "failed_checks": failed,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    report = verify(args.source, args.data_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["status"] == "matched" else 1


if __name__ == "__main__":
    sys.exit(main())
