from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from backend.researchapp.app import create_app
from backend.researchapp.providers import ProviderResult


class RecordingProvider:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def generate(self, **request):
        self.calls.append(request)
        return ProviderResult(text="bounded result", trace=["provider:recording"])


def _client(tmp_path: Path, provider: RecordingProvider | None = None) -> TestClient:
    client = TestClient(
        create_app(data_dir=tmp_path, provider_adapter=provider, start_worker=False)
    )
    assert client.get("/api/v1/session").status_code == 200
    return client


def _drain(client: TestClient) -> None:
    client.app.state.job_worker.run_until_idle(timeout=5)


def _pdf_bytes(*page_texts: str) -> bytes:
    writer = PdfWriter()
    for text in page_texts:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    payload = BytesIO()
    writer.write(payload)
    return payload.getvalue()


def _create_base(client: TestClient) -> dict:
    response = client.post("/api/v1/knowledge-bases", json={"name": "固定版本预览"})
    assert response.status_code == 201
    return response.json()


def test_exact_pdf_page_preview_is_bounded_and_never_falls_back(tmp_path: Path) -> None:
    client = _client(tmp_path)
    knowledge_base = _create_base(client)
    upload = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources",
        headers={"If-Match": f'"{knowledge_base["revision"]}"'},
        files={"file": ("evidence.pdf", _pdf_bytes("First page evidence", "Second page result"), "application/pdf")},
    )
    assert upload.status_code == 201
    source = upload.json()

    pending = client.get(
        f"/api/v1/knowledge-sources/{source['id']}/versions/{source['versionId']}/preview"
    )
    assert pending.status_code == 409
    assert pending.json()["error"] == "source_version_not_ready"

    _drain(client)
    preview = client.get(
        f"/api/v1/knowledge-sources/{source['id']}/versions/{source['versionId']}/preview",
        params={"page": 2, "limit": 6},
    )
    assert preview.status_code == 200
    assert preview.headers["cache-control"] == "private, no-store"
    assert preview.json() == {
        **{key: preview.json()[key] for key in (
            "sourceId", "sourceVersionId", "knowledgeBaseId", "versionNumber",
            "filename", "mediaType", "fingerprint", "textHash",
        )},
        "page": 2,
        "pageCount": 2,
        "offset": 0,
        "limit": 6,
        "truncated": True,
        "text": "Second",
        "isCurrent": True,
        "sourceDeleted": False,
    }
    assert preview.json()["sourceId"] == source["id"]
    assert preview.json()["sourceVersionId"] == source["versionId"]

    missing = client.get(
        f"/api/v1/knowledge-sources/{source['id']}/versions/not-the-current-version/preview",
        params={"page": 1},
    )
    assert missing.status_code == 404
    assert missing.json()["error"] == "not_found"
    assert client.get(
        f"/api/v1/knowledge-sources/{source['id']}/versions/{source['versionId']}/preview",
        params={"page": 3},
    ).status_code == 422
    assert client.get(
        f"/api/v1/knowledge-sources/{source['id']}/versions/{source['versionId']}/preview",
        params={"page": 1, "offset": 1},
    ).status_code == 422


def test_historical_text_preview_survives_atomic_source_replacement(tmp_path: Path) -> None:
    client = _client(tmp_path)
    knowledge_base = _create_base(client)
    upload = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources",
        headers={"If-Match": f'"{knowledge_base["revision"]}"'},
        files={"file": ("evidence.md", b"0123456789-old-version", "text/markdown")},
    )
    source = upload.json()
    _drain(client)
    current = client.get(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources/{source['id']}"
    ).json()
    replace = client.put(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources/{source['id']}",
        headers={"If-Match": f'"{current["revision"]}"'},
        files={"file": ("evidence.md", b"new-version-only", "text/markdown")},
    )
    assert replace.status_code == 202
    _drain(client)

    historical = client.get(
        f"/api/v1/knowledge-sources/{source['id']}/versions/{source['versionId']}/preview",
        params={"offset": 10, "limit": 3},
    )
    assert historical.status_code == 200
    assert historical.json()["text"] == "-ol"
    assert historical.json()["truncated"] is True
    assert historical.json()["isCurrent"] is False
    assert "new-version" not in historical.json()["text"]


def test_ai_edit_uses_existing_document_asset_ref_history_after_source_drift(
    tmp_path: Path,
) -> None:
    provider = RecordingProvider()
    client = _client(tmp_path, provider)
    profile = client.put(
        "/api/v1/model-profiles/local-context",
        json={
            "name": "Local context",
            "provider": "ollama",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "test",
        },
    )
    assert profile.status_code == 200
    entry = client.post(
        "/api/v1/entries",
        json={"kind": "experiment", "title": "Shot 17", "content": {"result": "verified"}},
    ).json()
    entry_asset = next(
        item for item in client.get("/api/v1/assets").json()
        if item["kind"] == "entry" and item["id"] == entry["id"]
    )
    document = client.post(
        "/api/v1/documents",
        json={"title": "发送到写作", "content": "研究结论。", "assets": [entry_asset]},
    ).json()
    request = {
        "documentId": document["id"],
        "baseRevisionId": document["revisionId"],
        "baseHash": document["contentHash"],
        "selection": {"from": 0, "to": 5, "text": "研究结论。"},
        "mode": "polish",
        "knowledgeBaseIds": [],
        "useWeb": False,
        "modelProfileId": "local-context",
    }
    first = client.post("/api/v1/ai-edits", json=request).json()
    _drain(client)
    first_job = client.get(f"/api/v1/jobs/{first['id']}").json()
    proposal = client.get(f"/api/v1/ai-edits/{first_job['resultId']}").json()
    assert provider.calls[-1]["context"][0]["sourceKind"] == "entry"
    assert provider.calls[-1]["context"][0]["sourceVersionId"] == (
        entry_asset["anchor"]["sourceVersionId"]
    )
    assert proposal["citations"][0]["sourceKind"] == "entry"
    assert proposal["citations"][0]["anchor"]["sourceId"] == entry["id"]
    assert any(item.startswith("asset_context:resolved:entry:") for item in first_job["result"]["trace"])

    client.app.state.repository.update_entry(entry["id"], entry["revision"], {"content": {"result": "changed"}})
    second = client.post("/api/v1/ai-edits", json=request).json()
    _drain(client)
    second_job = client.get(f"/api/v1/jobs/{second['id']}").json()
    assert second_job["status"] == "completed"
    assert provider.calls[-1]["context"][0]["sourceVersionId"] == (
        entry_asset["anchor"]["sourceVersionId"]
    )
    assert '"result":"verified"' in provider.calls[-1]["context"][0]["text"]
    assert '"result":"changed"' not in provider.calls[-1]["context"][0]["text"]
    assert any(
        item.startswith("asset_context:resolved:entry:")
        for item in second_job["result"]["trace"]
    )
    second_proposal = client.get(f"/api/v1/ai-edits/{second_job['resultId']}").json()
    assert second_proposal["citations"][0]["anchor"] == entry_asset["anchor"]


def test_text_search_citation_carries_offset_for_the_same_fixed_version(tmp_path: Path) -> None:
    provider = RecordingProvider()
    client = _client(tmp_path, provider)
    client.put(
        "/api/v1/model-profiles/local-offset",
        json={
            "name": "Local offset", "provider": "ollama",
            "base_url": "http://127.0.0.1:11434/v1", "model": "test",
        },
    )
    knowledge_base = _create_base(client)
    source_text = ("background " * 150) + "uniqueevidence final result"
    source = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources",
        headers={"If-Match": f'"{knowledge_base["revision"]}"'},
        files={"file": ("long.md", source_text.encode(), "text/markdown")},
    ).json()
    _drain(client)
    base_response = client.get(f"/api/v1/knowledge-bases/{knowledge_base['id']}")
    build = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/index-versions",
        headers={"If-Match": base_response.headers["etag"]},
        json={"engine": "bm25"},
    ).json()
    _drain(client)
    version = client.get(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/index-versions"
    ).json()[0]
    base_response = client.get(f"/api/v1/knowledge-bases/{knowledge_base['id']}")
    assert client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/index-versions/{version['id']}/activate",
        headers={"If-Match": base_response.headers["etag"]}, json={},
    ).status_code == 200
    assert client.get(f"/api/v1/jobs/{build['id']}").json()["status"] == "completed"

    hit = client.get(
        "/api/v1/knowledge-search", params={"q": "uniqueevidence"}
    ).json()[0]
    assert hit["sourceVersionId"] == source["versionId"]
    assert hit["startOffset"] > 0
    assert hit["endOffset"] > hit["startOffset"]

    document = client.post(
        "/api/v1/documents", json={"title": "Offset", "content": "uniqueevidence"}
    ).json()
    job = client.post("/api/v1/ai-edits", json={
        "documentId": document["id"], "baseRevisionId": document["revisionId"],
        "baseHash": document["contentHash"],
        "selection": {"from": 0, "to": 14, "text": "uniqueevidence"},
        "mode": "expand", "knowledgeBaseIds": [knowledge_base["id"]], "useWeb": False,
        "modelProfileId": "local-offset",
    }).json()
    _drain(client)
    completed = client.get(f"/api/v1/jobs/{job['id']}").json()
    proposal = client.get(f"/api/v1/ai-edits/{completed['resultId']}").json()
    anchor = proposal["citations"][0]["anchor"]
    assert anchor["sourceVersionId"] == source["versionId"]
    assert anchor["startOffset"] == hit["startOffset"]
    preview = client.get(
        f"/api/v1/knowledge-sources/{anchor['sourceId']}/versions/{anchor['sourceVersionId']}/preview",
        params={"offset": anchor["startOffset"], "limit": 1200},
    ).json()
    assert "uniqueevidence" in preview["text"]


def test_preview_route_is_part_of_openapi_contract(tmp_path: Path) -> None:
    client = _client(tmp_path)
    operation = client.get("/openapi.json").json()["paths"][
        "/api/v1/knowledge-sources/{source_id}/versions/{source_version_id}/preview"
    ]["get"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/KnowledgeSourcePreview"
    )
