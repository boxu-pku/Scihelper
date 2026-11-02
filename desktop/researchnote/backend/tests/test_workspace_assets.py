from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app
from backend.researchapp.backup import (
    PORTABLE_RECORD_TABLES,
    PORTABLE_RECORD_TABLES_V8,
)
from backend.researchapp.database import Database, SCHEMA_VERSION
from backend.researchapp.migrations import ALEMBIC_HEAD_REVISION
from backend.researchapp.migrations.v6_baseline import apply_schema_upgrade as apply_v6
from backend.researchapp.migrations.v7_asset_versions import apply_schema_upgrade as apply_v7
from backend.researchapp.migrations.v8_asset_versions import apply_schema_upgrade as apply_v8


def _client(data_dir: Path) -> TestClient:
    client = TestClient(create_app(data_dir=data_dir, start_worker=False))
    assert client.get("/api/v1/session").status_code == 200
    return client


def _bind(
    client: TestClient,
    kind: str,
    identifier: str,
    workspace_ids: list[str],
) -> dict:
    current = client.get(f"/api/v1/workspace-assets/{kind}/{identifier}")
    assert current.status_code == 200
    updated = client.put(
        f"/api/v1/workspace-assets/{kind}/{identifier}",
        headers={"If-Match": current.headers["etag"]},
        json={"workspaceIds": workspace_ids},
    )
    assert updated.status_code == 200
    assert updated.headers["etag"] == updated.json()["etag"]
    return updated.json()


def test_workspace_axis_aggregates_all_reusable_asset_kinds_and_detaches_on_delete(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path)
    workspace_a = client.post("/api/v1/workspaces", json={"name": "方向 A"}).json()
    workspace_b = client.post("/api/v1/workspaces", json={"name": "方向 B"}).json()
    entry = client.post(
        "/api/v1/entries",
        json={
            "workspace_id": workspace_a["id"],
            "kind": "experiment",
            "title": "实验记录",
            "content": {"result": "ready"},
        },
    ).json()
    document_response = client.post(
        "/api/v1/documents",
        json={"title": "方向论文", "content": "# 结果"},
    )
    document = document_response.json()
    knowledge_base_response = client.post(
        "/api/v1/knowledge-bases",
        json={"name": "方向资料"},
    )
    knowledge_base = knowledge_base_response.json()
    notebook_response = client.post(
        "/api/v1/notebooks",
        json={"title": "方向笔记"},
    )
    notebook = notebook_response.json()
    question_response = client.post(
        "/api/v1/questions",
        json={"prompt": "本方向的关键问题是什么？"},
    )
    question = question_response.json()
    source_ref = next(
        item
        for item in client.get("/api/v1/assets").json()
        if item["kind"] == "entry" and item["id"] == entry["id"]
    )
    book_response = client.post(
        "/api/v1/books",
        json={
            "title": "方向读本",
            "audience": "研究成员",
            "goal": "复现实验",
            "sourceRefs": [source_ref],
        },
    )
    book = book_response.json()["book"]

    assets = {
        "document": document["id"],
        "knowledge_base": knowledge_base["id"],
        "notebook": notebook["id"],
        "question": question["id"],
        "book": book["id"],
    }
    for kind, identifier in assets.items():
        binding = _bind(
            client,
            kind,
            identifier,
            [workspace_a["id"], workspace_b["id"]],
        )
        assert binding["workspaceIds"] == sorted([workspace_a["id"], workspace_b["id"]])

    supporting = client.post(
        "/api/v1/entries",
        json={
            "workspace_id": workspace_a["id"],
            "kind": "experiment",
            "title": "迁移结构容器",
            "content": {"_migration": {"recordRole": "structure"}},
        },
    )
    assert supporting.status_code == 201
    assert all(
        item["id"] != supporting.json()["id"]
        for item in client.get(
            f"/api/v1/workspaces/{workspace_a['id']}/activity"
        ).json()
    )

    missing_etag = client.put(
        f"/api/v1/workspace-assets/document/{document['id']}",
        json={"workspaceIds": []},
    )
    assert missing_etag.status_code == 409
    assert missing_etag.json()["error"] == "if_match_required"
    stale = client.put(
        f"/api/v1/workspace-assets/document/{document['id']}",
        headers={"If-Match": '"workspace-links-stale"'},
        json={"workspaceIds": []},
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "stale_revision"

    activity = client.get(
        f"/api/v1/workspaces/{workspace_a['id']}/activity"
    ).json()
    assert {item["kind"] for item in activity} == {
        "entry", "document", "knowledge_base", "notebook", "question", "book",
    }
    assert {item["id"] for item in activity} == {entry["id"], *assets.values()}
    reusable = client.get(
        f"/api/v1/workspaces/{workspace_a['id']}/assets"
    ).json()
    assert {item["kind"] for item in reusable} == set(assets)
    workspace = client.get(f"/api/v1/workspaces/{workspace_a['id']}").json()
    assert workspace["activityCount"] == 6
    assert workspace["assetCounts"] == {
        "entry": 1,
        "book": 1,
        "document": 1,
        "knowledge_base": 1,
        "notebook": 1,
        "question": 1,
    }

    asset_records = {
        "document": document,
        "knowledge_base": knowledge_base,
        "notebook": notebook,
        "question": question,
        "book": book,
    }
    asset_etags = {
        "document": document_response.headers["etag"],
        "knowledge_base": knowledge_base_response.headers["etag"],
        "notebook": notebook_response.headers["etag"],
        "question": question_response.headers["etag"],
        "book": book_response.headers["etag"],
    }
    for kind, identifier in assets.items():
        base_path = {
            "document": "/api/v1/documents",
            "knowledge_base": "/api/v1/knowledge-bases",
            "notebook": "/api/v1/notebooks",
            "question": "/api/v1/questions",
            "book": "/api/v1/books",
        }[kind]
        deleted_asset = client.delete(
            f"{base_path}/{identifier}",
            headers={"If-Match": asset_etags[kind]},
        )
        assert deleted_asset.status_code in {200, 204}
        deleted_etag = deleted_asset.headers.get("etag") or (
            f'"{int(asset_records[kind]["revision"]) + 1}"'
        )

        workspace_while_trashed = client.get(
            f"/api/v1/workspaces/{workspace_a['id']}"
        ).json()
        assert workspace_while_trashed["activityCount"] == 5
        assert workspace_while_trashed["assetCounts"][kind] == 0
        assert all(
            item["id"] != identifier
            for item in client.get(
                f"/api/v1/workspaces/{workspace_a['id']}/activity"
            ).json()
        )

        restored_asset = client.post(
            f"{base_path}/{identifier}/restore",
            headers={"If-Match": deleted_etag},
            json={},
        )
        assert restored_asset.status_code == 200
        workspace_after_restore = client.get(
            f"/api/v1/workspaces/{workspace_a['id']}"
        ).json()
        assert workspace_after_restore["activityCount"] == 6
        assert workspace_after_restore["assetCounts"][kind] == 1
        assert any(
            item["id"] == identifier
            for item in client.get(
                f"/api/v1/workspaces/{workspace_a['id']}/activity"
            ).json()
        )

    for path, expected in (
        (f"/api/v1/documents/{document['id']}", "document"),
        (f"/api/v1/knowledge-bases/{knowledge_base['id']}", "knowledge_base"),
        (f"/api/v1/notebooks/{notebook['id']}", "notebook"),
        (f"/api/v1/questions", "question"),
        (f"/api/v1/books/{book['id']}", "book"),
    ):
        payload = client.get(path).json()
        record = (
            next(item for item in payload if item["id"] == assets[expected])
            if isinstance(payload, list)
            else payload
        )
        assert record["workspaceIds"] == sorted([workspace_a["id"], workspace_b["id"]])

    deleted = client.delete(
        f"/api/v1/workspaces/{workspace_a['id']}",
        headers={"If-Match": '"1"'},
    )
    assert deleted.status_code == 200
    assert client.get(f"/api/v1/entries/{entry['id']}").json()["workspace_id"] is None
    for kind, identifier in assets.items():
        assert client.get(
            f"/api/v1/workspace-assets/{kind}/{identifier}"
        ).json()["workspaceIds"] == [workspace_b["id"]]

    restored = client.post(
        f"/api/v1/workspaces/{workspace_a['id']}/restore",
        headers={"If-Match": deleted.headers["etag"]},
    )
    assert restored.status_code == 200
    assert restored.json()["activityCount"] == 0
    assert client.get(
        f"/api/v1/workspaces/{workspace_a['id']}/activity"
    ).json() == []


def test_schema_v9_backfills_only_explicit_legacy_writing_workspace_metadata(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v8-writing.sqlite3"
    timestamp = "2026-07-31T00:00:00.000Z"
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        apply_v6(connection)
        apply_v7(connection)
        apply_v8(connection)
        connection.execute("CREATE TABLE alembic_version(version_num VARCHAR(32) NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES('20260731_01')")
        connection.execute(
            """INSERT INTO workspaces(
                   id,name,description,metadata_json,created_at,updated_at
               ) VALUES('workspace-live','方向','', '{}',?,?)""",
            (timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO documents(
                   id,title,content,content_hash,current_revision_id,assets_json,
                   created_at,updated_at
               ) VALUES('document-explicit','旧写作','正文',?,'revision-explicit',?,?,?)""",
            (
                "a" * 64,
                json.dumps([{
                    "kind": "entry",
                    "id": "legacy-source",
                    "legacyImport": {"workspaceIds": ["workspace-live", "missing"]},
                }]),
                timestamp,
                timestamp,
            ),
        )
        connection.execute(
            """INSERT INTO document_revisions(
                   id,document_id,revision_number,title,content,content_hash,label,created_at
               ) VALUES('revision-explicit','document-explicit',1,'旧写作','正文',?,'导入',?)""",
            ("a" * 64, timestamp),
        )
        connection.execute(
            """INSERT INTO documents(
                   id,title,content,content_hash,current_revision_id,assets_json,
                   created_at,updated_at
               ) VALUES('document-unbound','普通写作','正文',?,'revision-unbound','[]',?,?)""",
            ("b" * 64, timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO document_revisions(
                   id,document_id,revision_number,title,content,content_hash,label,created_at
               ) VALUES('revision-unbound','document-unbound',1,'普通写作','正文',?,'创建',?)""",
            ("b" * 64, timestamp),
        )

    database = Database(path)
    database.initialize()

    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == str(SCHEMA_VERSION)
        assert connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()[0] == ALEMBIC_HEAD_REVISION
        assert connection.execute(
            """SELECT workspace_id,asset_kind,asset_id
               FROM workspace_asset_links ORDER BY asset_id"""
        ).fetchall() == [
            ("workspace-live", "document", "document-explicit"),
        ]

    assert "workspace_asset_links" in PORTABLE_RECORD_TABLES
    assert "workspace_asset_links" not in PORTABLE_RECORD_TABLES_V8
