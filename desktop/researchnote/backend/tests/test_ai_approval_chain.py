from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app


def _client(tmp_path: Path) -> TestClient:
    client = TestClient(create_app(data_dir=tmp_path, start_worker=False))
    assert client.get("/api/v1/session").status_code == 200
    return client


def _drain(client: TestClient) -> None:
    client.app.state.job_worker.run_until_idle(timeout=5)


def _proposal(
    client: TestClient,
    document: dict,
    *,
    replacement: str,
    citations: list[dict] | None = None,
) -> dict:
    response = client.post(
        f"/api/v1/documents/{document['id']}/ai-edits",
        json={
            "base_revision_id": document["revisionId"],
            "base_hash": document["contentHash"],
            "selection": {
                "start": 0,
                "end": len(document["content"]),
                "text": document["content"],
            },
            "mode": "polish",
            "replacement": replacement,
            "citations": citations or [],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_partial_accept_is_server_reconstructed_stale_safe_and_revisioned(tmp_path: Path) -> None:
    client = _client(tmp_path)
    created = client.post(
        "/api/v1/documents",
        json={"title": "分段审批", "content": "第一段旧内容。\n\n第二段旧内容。"},
    )
    document = created.json()
    proposal = _proposal(
        client,
        document,
        replacement="第一段新内容。\n\n第二段新内容。",
    )

    assert len(proposal["changeBlocks"]) == 2
    assert [block["originalText"] for block in proposal["changeBlocks"]] == [
        "第一段旧内容。\n",
        "第二段旧内容。",
    ]

    forged = client.post(
        f"/api/v1/ai-edits/{proposal['id']}/accept",
        headers={"If-Match": created.headers["etag"]},
        json={"changeIds": ["client-forged-change"]},
    )
    assert forged.status_code == 422
    assert client.get(f"/api/v1/documents/{document['id']}").json()["content"] == document["content"]

    selected = proposal["changeBlocks"][1]["id"]
    accepted = client.post(
        f"/api/v1/ai-edits/{proposal['id']}/accept",
        headers={"If-Match": created.headers["etag"]},
        json={"changeIds": [selected]},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["acceptedChangeIds"] == [selected]
    assert accepted.json()["document"]["content"] == "第一段旧内容。\n\n第二段新内容。"
    assert accepted.json()["document"]["revision"] == 2

    revisions = client.get(f"/api/v1/documents/{document['id']}/revisions").json()
    assert [item["revision_number"] for item in revisions] == [2, 1]


def test_accept_persists_exact_historical_citation_asset_and_rejects_forgery(tmp_path: Path) -> None:
    client = _client(tmp_path)
    knowledge_base = client.post("/api/v1/knowledge-bases", json={"name": "证据库"}).json()
    upload = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources",
        headers={"If-Match": f'"{knowledge_base["revision"]}"'},
        files={"file": ("evidence.md", "第一版可追溯证据。".encode(), "text/markdown")},
    )
    assert upload.status_code == 201
    source_v1 = upload.json()
    _drain(client)

    created = client.post(
        "/api/v1/documents", json={"title": "引用审批", "content": "原结论。"}
    )
    document = created.json()
    citation = {
        "id": "citation-v1",
        "label": "客户端不可覆盖的标题",
        "sourceKind": "knowledge_source",
        "anchor": {
            "sourceId": source_v1["id"],
            "sourceVersionId": source_v1["versionId"],
            "quoteHash": source_v1["fingerprint"],
        },
    }
    proposal = _proposal(
        client,
        document,
        replacement="有证据支持的结论。",
        citations=[citation, {**citation, "id": "citation-v1-duplicate"}],
    )

    current_source = client.get(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources"
    ).json()[0]
    replacement = client.put(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources/{source_v1['id']}",
        headers={"If-Match": f'"{current_source["revision"]}"'},
        files={"file": ("evidence-v2.md", "第二版不同证据。".encode(), "text/markdown")},
    )
    assert replacement.status_code == 202
    _drain(client)

    accepted = client.post(
        f"/api/v1/ai-edits/{proposal['id']}/accept",
        headers={"If-Match": created.headers["etag"]},
        json={},
    )
    assert accepted.status_code == 200, accepted.text
    assets = accepted.json()["document"]["assets"]
    assert len(assets) == 1
    assert assets[0]["kind"] == "knowledge_source"
    assert assets[0]["id"] == source_v1["id"]
    assert assets[0]["version"] == source_v1["versionId"]
    assert assets[0]["fingerprint"] == source_v1["fingerprint"]
    assert assets[0]["title"] == "evidence.md"

    forged_document_response = client.post(
        "/api/v1/documents", json={"title": "伪造引用", "content": "正文。"}
    )
    forged_document = forged_document_response.json()
    forged_proposal = _proposal(
        client,
        forged_document,
        replacement="不得落库。",
        citations=[{
            **citation,
            "id": "forged",
            "anchor": {**citation["anchor"], "sourceVersionId": "missing-version"},
        }],
    )
    rejected = client.post(
        f"/api/v1/ai-edits/{forged_proposal['id']}/accept",
        headers={"If-Match": forged_document_response.headers["etag"]},
        json={},
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"] == "source_drift"
    unchanged = client.get(f"/api/v1/documents/{forged_document['id']}").json()
    assert unchanged["content"] == "正文。"
    assert unchanged["assets"] == []


def test_ai_undo_refuses_even_a_current_etag_after_a_later_manual_revision(tmp_path: Path) -> None:
    client = _client(tmp_path)
    created = client.post(
        "/api/v1/documents", json={"title": "撤销边界", "content": "基础正文。"}
    )
    document = created.json()
    proposal = _proposal(client, document, replacement="AI 正文。")
    accepted = client.post(
        f"/api/v1/ai-edits/{proposal['id']}/accept",
        headers={"If-Match": created.headers["etag"]},
        json={},
    )
    assert accepted.status_code == 200
    manual = client.patch(
        f"/api/v1/documents/{document['id']}",
        headers={"If-Match": accepted.headers["etag"]},
        json={"content": "接受后人工编辑。", "label": "人工保存"},
    )
    assert manual.status_code == 200

    refused = client.post(
        f"/api/v1/ai-edits/{proposal['id']}/undo",
        headers={"If-Match": manual.headers["etag"]},
        json={},
    )
    assert refused.status_code == 409
    assert refused.json()["error"] == "stale_revision"
    assert client.get(f"/api/v1/documents/{document['id']}").json()["content"] == "接受后人工编辑。"


def test_ai_accept_undo_and_history_restore_require_current_if_match(tmp_path: Path) -> None:
    client = _client(tmp_path)
    entry = client.post(
        "/api/v1/entries",
        json={"kind": "experiment", "title": "Shot 21", "content": {"result": "verified"}},
    ).json()
    entry_asset = next(
        item for item in client.get("/api/v1/assets").json()
        if item["kind"] == "entry" and item["id"] == entry["id"]
    )
    created = client.post(
        "/api/v1/documents", json={"title": "可撤销", "content": "原始正文。"}
    )
    document = created.json()
    proposal = _proposal(
        client,
        document,
        replacement="AI 修改正文。",
        citations=[{
            "id": "entry-citation",
            "label": "伪造标题",
            "sourceKind": "entry",
            "anchor": {
                "sourceId": entry_asset["id"],
                "sourceVersionId": entry_asset["version"],
                "quoteHash": entry_asset["fingerprint"],
            },
        }],
    )
    accepted = client.post(
        f"/api/v1/ai-edits/{proposal['id']}/accept",
        headers={"If-Match": created.headers["etag"]},
        json={},
    )
    accepted_document = accepted.json()["document"]
    assert accepted_document["assets"] == [entry_asset]

    stale_undo = client.post(
        f"/api/v1/ai-edits/{proposal['id']}/undo",
        headers={"If-Match": created.headers["etag"]},
        json={},
    )
    assert stale_undo.status_code == 409
    assert stale_undo.json()["error"] == "stale_revision"

    undone = client.post(
        f"/api/v1/ai-edits/{proposal['id']}/undo",
        headers={"If-Match": accepted.headers["etag"]},
        json={},
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["proposal"]["status"] == "undone"
    assert undone.json()["document"]["content"] == "原始正文。"
    assert undone.json()["document"]["assets"] == []
    assert undone.json()["document"]["revision"] == 3

    revision_one = client.get(
        f"/api/v1/documents/{document['id']}/revisions"
    ).json()[-1]
    edited = client.patch(
        f"/api/v1/documents/{document['id']}",
        headers={"If-Match": undone.headers["etag"]},
        json={"content": "人工第四稿。", "label": "人工保存"},
    )
    assert edited.status_code == 200

    stale_restore = client.post(
        f"/api/v1/documents/{document['id']}/revisions/{revision_one['id']}/restore",
        headers={"If-Match": undone.headers["etag"]},
        json={},
    )
    assert stale_restore.status_code == 409
    assert stale_restore.json()["error"] == "stale_revision"

    restored = client.post(
        f"/api/v1/documents/{document['id']}/revisions/{revision_one['id']}/restore",
        headers={"If-Match": edited.headers["etag"]},
        json={},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["content"] == "原始正文。"
    assert restored.json()["revision"] == 5
    history = client.get(f"/api/v1/documents/{document['id']}/revisions").json()
    assert len(history) == 5
    assert history[-1]["content"] == "原始正文。"


def test_ai_approval_routes_are_in_the_openapi_contract(tmp_path: Path) -> None:
    paths = _client(tmp_path).get("/openapi.json").json()["paths"]
    assert "/api/v1/ai-edits/{proposal_id}/accept" in paths
    assert "/api/v1/ai-edits/{proposal_id}/undo" in paths
    assert "/api/v1/documents/{document_id}/revisions/{revision_id}/restore" in paths
    accept_schema = paths["/api/v1/ai-edits/{proposal_id}/accept"]["post"]["requestBody"]
    assert accept_schema["required"] is True
