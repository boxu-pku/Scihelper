from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app
from backend.researchapp.backup import create_backup, restore_backup, verify_backup
from backend.researchapp.content_store import ContentStore
from backend.researchapp.database import Database, SCHEMA_VERSION
from backend.researchapp.repository import Repository


@pytest.fixture
def version_client(tmp_path: Path) -> TestClient:
    client = TestClient(create_app(data_dir=tmp_path, start_worker=False))
    assert client.get("/api/v1/session").status_code == 200
    return client


def test_every_learning_asset_mutation_appends_an_immutable_version(
    version_client: TestClient,
) -> None:
    client = version_client
    notebook = client.post("/api/v1/notebooks", json={"title": "版本笔记"}).json()
    record_response = client.post(
        f"/api/v1/notebooks/{notebook['id']}/records",
        headers={"If-Match": f'"{notebook["revision"]}"'},
        json={"title": "v1 标题", "content": "v1 内容"},
    )
    record = record_response.json()
    updated_record = client.patch(
        f"/api/v1/notebooks/{notebook['id']}/records/{record['id']}",
        headers={"If-Match": record_response.headers["etag"]},
        json={"title": "v2 标题", "content": "v2 内容"},
    )
    assert updated_record.status_code == 200
    deleted_record = client.delete(
        f"/api/v1/notebooks/{notebook['id']}/records/{record['id']}",
        headers={"If-Match": updated_record.headers["etag"]},
    )
    restored_record = client.post(
        f"/api/v1/notebooks/{notebook['id']}/records/{record['id']}/restore",
        headers={"If-Match": deleted_record.headers["etag"]},
        json={},
    )
    assert restored_record.status_code == 200

    record_versions = client.get(
        f"/api/v1/notebooks/{notebook['id']}/records/{record['id']}/versions"
    ).json()
    assert [item["revision"] for item in record_versions] == [4, 3, 2, 1]
    assert [item["content"] for item in reversed(record_versions)] == [
        "v1 内容", "v2 内容", "v2 内容", "v2 内容",
    ]
    assert record_versions[1]["deletedAt"] is not None
    first_record_version = client.get(
        f"/api/v1/notebooks/{notebook['id']}/records/{record['id']}/versions/1"
    )
    assert first_record_version.status_code == 200
    assert first_record_version.json()["content"] == "v1 内容"
    assert first_record_version.headers["cache-control"] == "private, immutable"
    UUID(first_record_version.json()["id"])

    question_response = client.post(
        "/api/v1/questions",
        json={"prompt": "固定问题", "answer": "v1 答案", "referenceAnswer": "参考"},
    )
    question = question_response.json()
    updated_question = client.patch(
        f"/api/v1/questions/{question['id']}",
        headers={"If-Match": question_response.headers["etag"]},
        json={"answer": "v2 答案"},
    )
    attempted_question = client.post(
        f"/api/v1/questions/{question['id']}/attempts",
        headers={"If-Match": updated_question.headers["etag"]},
        json={"answer": "参考"},
    )
    assert attempted_question.status_code == 201
    deleted_question = client.delete(
        f"/api/v1/questions/{question['id']}",
        headers={"If-Match": attempted_question.headers["etag"]},
    )
    assert deleted_question.status_code == 204
    question_versions_while_deleted = client.get(
        f"/api/v1/questions/{question['id']}/versions"
    ).json()
    assert [item["revision"] for item in question_versions_while_deleted] == [4, 3, 2, 1]
    assert question_versions_while_deleted[0]["deletedAt"] is not None
    restored_question = client.post(
        f"/api/v1/questions/{question['id']}/restore",
        headers={"If-Match": '"4"'},
        json={},
    )
    assert restored_question.status_code == 200
    question_versions = client.get(
        f"/api/v1/questions/{question['id']}/versions"
    ).json()
    assert [item["revision"] for item in question_versions] == [5, 4, 3, 2, 1]
    original_question = client.get(
        f"/api/v1/questions/{question['id']}/versions/{question_versions[-1]['id']}"
    )
    assert original_question.status_code == 200
    assert original_question.json()["answer"] == "v1 答案"
    assert original_question.json()["contentHash"] == hashlib.sha256(
        "# 问题\n\n固定问题\n\n## 用户答案\n\nv1 答案\n\n## 参考答案\n\n参考".encode()
    ).hexdigest()


def test_book_compiles_approved_notebook_and_question_versions_after_source_drift(
    version_client: TestClient,
) -> None:
    client = version_client
    notebook = client.post("/api/v1/notebooks", json={"title": "来源笔记"}).json()
    record_response = client.post(
        f"/api/v1/notebooks/{notebook['id']}/records",
        headers={"If-Match": f'"{notebook["revision"]}"'},
        json={"title": "固定实验", "content": "批准时的实验温度为 128 eV。"},
    )
    record = record_response.json()
    question_response = client.post(
        "/api/v1/questions",
        json={
            "prompt": "批准时的问题",
            "answer": "批准时的答案",
            "referenceAnswer": "批准时的参考答案",
        },
    )
    question = question_response.json()
    assets = client.get("/api/v1/assets").json()
    selected = [
        item for item in assets
        if (item["kind"], item["id"]) in {
            ("notebook_record", record["id"]),
            ("question", question["id"]),
        }
    ]
    assert len(selected) == 2

    created_response = client.post(
        "/api/v1/books",
        json={
            "title": "历史来源读本",
            "audience": "研究生",
            "goal": "验证不可变来源",
            "sourceRefs": selected,
        },
    )
    assert created_response.status_code == 201
    created = created_response.json()
    book_id = created["book"]["id"]
    assert all(UUID(ref["anchor"]["sourceVersionId"]) for ref in created["book"]["sourceRefs"])
    spine_response = client.post(
        f"/api/v1/books/{book_id}/proposal/confirm",
        headers={"If-Match": created_response.headers["etag"]},
        json={"proposalId": created["proposal"]["id"]},
    )
    assert spine_response.status_code == 200

    changed_record = client.patch(
        f"/api/v1/notebooks/{notebook['id']}/records/{record['id']}",
        headers={"If-Match": record_response.headers["etag"]},
        json={"content": "后来改成 256 eV，不得替换批准版本。"},
    )
    assert changed_record.status_code == 200
    assert client.delete(
        f"/api/v1/notebooks/{notebook['id']}/records/{record['id']}",
        headers={"If-Match": changed_record.headers["etag"]},
    ).status_code == 200
    changed_question = client.patch(
        f"/api/v1/questions/{question['id']}",
        headers={"If-Match": question_response.headers["etag"]},
        json={"answer": "后来修改的答案，不得替换批准版本"},
    )
    assert changed_question.status_code == 200
    assert client.delete(
        f"/api/v1/questions/{question['id']}",
        headers={"If-Match": changed_question.headers["etag"]},
    ).status_code == 204

    compile_response = client.post(
        f"/api/v1/books/{book_id}/spine/confirm",
        headers={"If-Match": spine_response.headers["etag"]},
        json={"spineId": spine_response.json()["id"]},
    )
    assert compile_response.status_code == 200
    client.app.state.job_worker.run_until_idle(timeout=5)
    job = client.get(f"/api/v1/jobs/{compile_response.json()['id']}").json()
    assert job["status"] == "completed"

    book = client.get(f"/api/v1/books/{book_id}").json()
    pages = [
        client.get(f"/api/v1/books/{book_id}/pages/{page['id']}").json()
        for chapter in book["chapters"]
        for page in chapter["pages"]
    ]
    rendered = "\n".join(
        block["content"] for page in pages for block in page["blocks"]
    )
    assert "批准时的实验温度为 128 eV" in rendered
    assert "批准时的答案" in rendered
    assert "后来改成 256 eV" not in rendered
    assert "后来修改的答案" not in rendered
    assert any(page["sourceDriftCount"] > 0 for page in pages)
    source_anchors = [
        anchor
        for page in pages
        for block in page["blocks"]
        for anchor in block["sourceAnchors"]
    ]
    assert source_anchors
    assert all(UUID(anchor["sourceVersionId"]) for anchor in source_anchors)


def test_learning_asset_versions_are_authoritative_backup_records_and_restore(
    version_client: TestClient,
    tmp_path: Path,
) -> None:
    client = version_client
    notebook = client.post("/api/v1/notebooks", json={"title": "备份笔记"}).json()
    record = client.post(
        f"/api/v1/notebooks/{notebook['id']}/records",
        headers={"If-Match": f'"{notebook["revision"]}"'},
        json={"title": "历史记录", "content": "不可变备份内容"},
    ).json()
    question = client.post(
        "/api/v1/questions",
        json={"prompt": "备份问题", "answer": "备份答案"},
    ).json()
    archive = create_backup(
        client.app.state.repository,
        tmp_path / "learning-versions.zip",
    )

    verified = verify_backup(archive)
    assert verified["manifest"]["schema_version"] == SCHEMA_VERSION
    with ZipFile(archive) as bundle:
        assert "records/notebook_record_versions.jsonl" in bundle.namelist()
        assert "records/question_versions.jsonl" in bundle.namelist()
        assert bundle.read("records/notebook_record_versions.jsonl").strip()
        assert bundle.read("records/question_versions.jsonl").strip()

    restored_root = tmp_path / "restored-learning-versions"
    restore_backup(archive, restored_root)
    restored = Repository(
        Database(restored_root / "researchapp.sqlite3"),
        ContentStore(restored_root / "content"),
    )
    restored.initialize()
    assert restored.get_notebook_record_version(record["id"], 1)["content"] == (
        "不可变备份内容"
    )
    assert restored.get_question_version(question["id"], 1)["answer"] == "备份答案"
