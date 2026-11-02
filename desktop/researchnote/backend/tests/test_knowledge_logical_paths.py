from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app
from backend.researchapp.errors import ValidationFailure
from backend.researchapp.product_repository import (
    normalize_source_logical_path,
    replacement_source_logical_path,
    source_logical_path,
)


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    test_client = TestClient(create_app(data_dir=tmp_path, start_worker=False))
    assert test_client.get("/api/v1/session").status_code == 200
    return test_client


def _drain_jobs(client: TestClient) -> None:
    client.app.state.job_worker.run_until_idle(timeout=5)


@pytest.mark.parametrize(
    "value",
    [
        "/absolute/source.md",
        "\\\\server\\share\\source.md",
        "C:/Users/source.md",
        "C:\\Users\\source.md",
        ".",
        "..",
        "folder/./source.md",
        "folder/../source.md",
        "folder//source.md",
        "folder/",
        "folder/\x00source.md",
        "folder/\nsource.md",
    ],
)
def test_logical_source_path_rejects_unsafe_or_ambiguous_values(value: str) -> None:
    with pytest.raises(ValidationFailure):
        normalize_source_logical_path(value)


def test_logical_source_path_is_metadata_only_and_replacement_keeps_parent() -> None:
    assert source_logical_path("evidence.md", "实验/2026") == "实验/2026/evidence.md"
    assert normalize_source_logical_path("ordinary.txt") == "ordinary.txt"
    assert replacement_source_logical_path(
        "实验/2026/evidence.md", "second-edition.md"
    ) == "实验/2026/second-edition.md"
    with pytest.raises(ValidationFailure):
        source_logical_path("../evidence.md", "实验")
    with pytest.raises(ValidationFailure):
        replacement_source_logical_path("实验/evidence.md", "moved/new.md")


def test_upload_exposes_logical_path_and_replacement_preserves_folder(
    client: TestClient,
) -> None:
    knowledge_base = client.post(
        "/api/v1/knowledge-bases", json={"name": "路径化知识库"}
    ).json()
    upload = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources",
        headers={"If-Match": f'"{knowledge_base["revision"]}"'},
        data={"logicalFolder": "实验/2026"},
        files={"file": ("evidence.md", "第一版证据".encode(), "text/markdown")},
    )
    assert upload.status_code == 201
    first = upload.json()
    assert first["filename"] == "实验/2026/evidence.md"
    assert first["logicalPath"] == "实验/2026/evidence.md"
    assert not (client.app.state.settings.data_dir / "实验").exists()
    _drain_jobs(client)

    current = client.get(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources"
    ).json()[0]
    replacement = client.put(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources/{first['id']}",
        headers={"If-Match": f'"{current["revision"]}"'},
        files={"file": ("second-edition.md", "第二版证据".encode(), "text/markdown")},
    )
    assert replacement.status_code == 202
    _drain_jobs(client)

    replaced = client.get(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources"
    ).json()[0]
    assert replaced["logicalPath"] == "实验/2026/second-edition.md"
    assert replaced["filename"] == replaced["logicalPath"]
    assert replaced["versionId"] != first["versionId"]

    historical = client.get(
        f"/api/v1/knowledge-sources/{first['id']}/versions/{first['versionId']}/preview"
    )
    assert historical.status_code == 200
    assert historical.json()["filename"] == "实验/2026/evidence.md"
    with client.app.state.repository.database.connect() as connection:
        version_paths = [
            row[0]
            for row in connection.execute(
                "SELECT filename FROM knowledge_source_versions "
                "WHERE source_id=? ORDER BY version_number",
                (first["id"],),
            ).fetchall()
        ]
    assert version_paths == [
        "实验/2026/evidence.md",
        "实验/2026/second-edition.md",
    ]


@pytest.mark.parametrize(
    "logical_folder",
    ["/absolute", ".", "..", "experiment//2026", "experiment/", "C:/Users", "a\\b"],
)
def test_upload_rejects_unsafe_logical_folder(
    client: TestClient, logical_folder: str
) -> None:
    knowledge_base = client.post(
        "/api/v1/knowledge-bases", json={"name": f"拒绝 {logical_folder}"}
    ).json()
    response = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources",
        headers={"If-Match": f'"{knowledge_base["revision"]}"'},
        data={"logicalFolder": logical_folder},
        files={"file": ("safe.md", b"safe", "text/markdown")},
    )
    assert response.status_code == 422
    assert client.get(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources"
    ).json() == []


def test_replacement_rejects_folder_override_and_openapi_describes_contract(
    client: TestClient,
) -> None:
    knowledge_base = client.post(
        "/api/v1/knowledge-bases", json={"name": "不可移动替换"}
    ).json()
    source = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources",
        headers={"If-Match": f'"{knowledge_base["revision"]}"'},
        data={"logicalFolder": "retained"},
        files={"file": ("source.md", b"first", "text/markdown")},
    ).json()
    _drain_jobs(client)
    current = client.get(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources"
    ).json()[0]
    rejected = client.put(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources/{source['id']}",
        headers={"If-Match": f'"{current["revision"]}"'},
        data={"logicalFolder": "attempted-move"},
        files={"file": ("new.md", b"second", "text/markdown")},
    )
    assert rejected.status_code == 422
    assert client.get(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources"
    ).json()[0]["logicalPath"] == "retained/source.md"

    schema = client.get("/openapi.json").json()
    source_path = "/api/v1/knowledge-bases/{knowledge_base_id}/sources"
    upload_schema = schema["paths"][source_path]["post"]["requestBody"]["content"][
        "multipart/form-data"
    ]["schema"]
    assert set(upload_schema["properties"]) == {"file", "logicalFolder"}
    assert upload_schema["required"] == ["file"]
    assert "KnowledgeSourceRecord" in schema["components"]["schemas"]
    assert "logicalPath" in schema["components"]["schemas"]["KnowledgeSourceRecord"][
        "properties"
    ]
