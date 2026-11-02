from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    instance = TestClient(create_app(data_dir=tmp_path, start_worker=False))
    assert instance.get("/api/v1/session").status_code == 200
    return instance


def etag(response) -> str:
    assert response.headers.get("etag")
    return response.headers["etag"]


def test_document_trash_restore_is_revision_protected_and_non_destructive(client: TestClient) -> None:
    created = client.post("/api/v1/documents", json={"title": "论文", "content": "# 原稿"})
    identifier = created.json()["id"]
    assert created.status_code == 201
    assert client.get(f"/api/v1/documents/{identifier}").headers["etag"] == etag(created)

    missing = client.delete(f"/api/v1/documents/{identifier}")
    assert missing.status_code == 409 and missing.json()["error"] == "if_match_required"
    deleted = client.delete(
        f"/api/v1/documents/{identifier}", headers={"If-Match": etag(created)}
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"]
    assert client.get(f"/api/v1/documents/{identifier}").status_code == 404
    assert client.get("/api/v1/documents").json() == []
    assert [item["id"] for item in client.get("/api/v1/documents/trash").json()] == [identifier]

    stale = client.post(
        f"/api/v1/documents/{identifier}/restore", headers={"If-Match": etag(created)}, json={}
    )
    assert stale.status_code == 409 and stale.json()["error"] == "stale_revision"
    restored = client.post(
        f"/api/v1/documents/{identifier}/restore", headers={"If-Match": etag(deleted)}, json={}
    )
    assert restored.status_code == 200
    assert restored.json()["content"] == "# 原稿"
    assert restored.json()["revision"] == 3
    assert len(client.get(f"/api/v1/documents/{identifier}/revisions").json()) == 1


def test_knowledge_trash_preserves_children_versions_and_cas(client: TestClient) -> None:
    created = client.post("/api/v1/knowledge-bases", json={"name": "证据库"})
    knowledge_base = created.json()
    upload_path = f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources"
    payload = b"versioned evidence"
    assert client.post(
        upload_path, files={"file": ("evidence.txt", payload, "text/plain")}
    ).status_code == 409
    uploaded = client.post(
        upload_path,
        headers={"If-Match": etag(created)},
        files={"file": ("evidence.txt", payload, "text/plain")},
    )
    assert uploaded.status_code == 201
    client.app.state.job_worker.run_until_idle(timeout=5)
    source = client.get(upload_path).json()[0]
    source_get = client.get(f"{upload_path}/{source['id']}")
    assert source_get.status_code == 200 and source_get.headers.get("etag")
    assert client.app.state.repository.content_store.verify(source["fingerprint"])

    live_base = client.get(f"/api/v1/knowledge-bases/{knowledge_base['id']}")
    deleted_base = client.delete(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}",
        headers={"If-Match": etag(live_base)},
    )
    assert deleted_base.status_code == 200
    assert client.get("/api/v1/knowledge-bases").json() == []
    assert client.get(f"{upload_path}/{source['id']}").status_code == 404
    with client.app.state.repository.database.connect() as connection:
        stored_source = connection.execute(
            "SELECT deleted_at FROM knowledge_sources WHERE id=?", (source["id"],)
        ).fetchone()
        version_count = connection.execute(
            "SELECT COUNT(*) FROM knowledge_source_versions WHERE source_id=?", (source["id"],)
        ).fetchone()[0]
    assert stored_source["deleted_at"] is None
    assert version_count == 1

    restored_base = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/restore",
        headers={"If-Match": etag(deleted_base)},
        json={},
    )
    assert restored_base.status_code == 200
    assert client.get(upload_path).json()[0]["fingerprint"] == source["fingerprint"]

    source_get = client.get(f"{upload_path}/{source['id']}")
    deleted_source = client.delete(
        f"{upload_path}/{source['id']}", headers={"If-Match": etag(source_get)}
    )
    assert deleted_source.status_code == 200
    assert client.get(upload_path).json() == []
    assert client.get(f"{upload_path}/trash").json()[0]["id"] == source["id"]
    restored_source = client.post(
        f"{upload_path}/{source['id']}/restore",
        headers={"If-Match": etag(deleted_source)},
        json={},
    )
    assert restored_source.status_code == 200
    assert restored_source.json()["fingerprint"] == source["fingerprint"]


def test_notebook_and_record_trash_restore_keep_children_and_require_parent_etag(
    client: TestClient,
) -> None:
    created = client.post("/api/v1/notebooks", json={"title": "实验笔记"})
    notebook = created.json()
    records_path = f"/api/v1/notebooks/{notebook['id']}/records"
    body = {"title": "Shot 01", "content": "原始记录", "assets": []}
    missing = client.post(records_path, json=body)
    assert missing.status_code == 409 and missing.json()["error"] == "if_match_required"
    record_response = client.post(records_path, headers={"If-Match": etag(created)}, json=body)
    assert record_response.status_code == 201
    record = record_response.json()

    deleted_record = client.delete(
        f"{records_path}/{record['id']}", headers={"If-Match": etag(record_response)}
    )
    assert deleted_record.status_code == 200
    assert client.get(records_path).json() == []
    assert client.get(f"{records_path}/trash").json()[0]["content"] == "原始记录"
    restored_record = client.post(
        f"{records_path}/{record['id']}/restore",
        headers={"If-Match": etag(deleted_record)},
        json={},
    )
    assert restored_record.status_code == 200

    live_notebook = client.get(f"/api/v1/notebooks/{notebook['id']}")
    deleted_notebook = client.delete(
        f"/api/v1/notebooks/{notebook['id']}", headers={"If-Match": etag(live_notebook)}
    )
    assert deleted_notebook.status_code == 200
    assert client.get("/api/v1/notebooks").json() == []
    assert client.get(records_path).status_code == 404
    restored_notebook = client.post(
        f"/api/v1/notebooks/{notebook['id']}/restore",
        headers={"If-Match": etag(deleted_notebook)},
        json={},
    )
    assert restored_notebook.status_code == 200
    assert client.get(records_path).json()[0]["content"] == "原始记录"
