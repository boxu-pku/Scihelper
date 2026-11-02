from __future__ import annotations

import hashlib
import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app


@pytest.fixture
def provenance_client(tmp_path: Path) -> TestClient:
    client = TestClient(create_app(data_dir=tmp_path, start_worker=False))
    assert client.get("/api/v1/session").status_code == 200
    return client


def create_entry_asset(client: TestClient, title: str) -> dict:
    entry = client.post(
        "/api/v1/entries",
        json={
            "workspace_id": None,
            "kind": "literature",
            "title": title,
            "content": {"evidence": f"{title} evidence"},
        },
    )
    assert entry.status_code == 201
    return next(
        asset
        for asset in client.get("/api/v1/assets").json()
        if asset["kind"] == "entry" and asset["id"] == entry.json()["id"]
    )


def test_asset_preview_api_resolves_all_six_kinds_without_current_version_fallback(
    provenance_client: TestClient,
) -> None:
    client = provenance_client
    entry_asset = create_entry_asset(client, "六类预览来源")

    document = client.post(
        "/api/v1/documents",
        json={"title": "固定文稿", "content": "# 历史结论\n\n保留原文。"},
    ).json()
    notebook = client.post("/api/v1/notebooks", json={"title": "固定笔记本"}).json()
    record = client.post(
        f"/api/v1/notebooks/{notebook['id']}/records",
        headers={"If-Match": f'"{notebook["revision"]}"'},
        json={"title": "固定记录", "content": "笔记历史内容"},
    ).json()
    question = client.post(
        "/api/v1/questions",
        json={
            "prompt": "固定问题",
            "answer": "固定答案",
            "referenceAnswer": "参考答案",
            "explanation": "固定解释",
        },
    ).json()

    knowledge_base = client.post(
        "/api/v1/knowledge-bases", json={"name": "固定知识库"}
    ).json()
    upload = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources",
        headers={"If-Match": f'"{knowledge_base["revision"]}"'},
        files={"file": ("fixed.md", b"# Fixed evidence", "text/markdown")},
    )
    assert upload.status_code == 201
    client.app.state.job_worker.run_until_idle(timeout=5)
    source_id = upload.json()["id"]

    created_book = client.post(
        "/api/v1/books",
        json={
            "title": "固定书本",
            "audience": "研究者",
            "goal": "验证书页版本预览",
            "sourceRefs": [entry_asset],
        },
    )
    proposal = client.post(
        f"/api/v1/books/{created_book.json()['book']['id']}/proposal/confirm",
        headers={"If-Match": created_book.headers["etag"]},
        json={"proposalId": created_book.json()["proposal"]["id"]},
    )
    compile_job = client.post(
        f"/api/v1/books/{created_book.json()['book']['id']}/spine/confirm",
        headers={"If-Match": proposal.headers["etag"]},
        json={"spineId": proposal.json()["id"]},
    )
    assert compile_job.status_code == 200
    client.app.state.job_worker.run_until_idle(timeout=5)
    book = client.get(
        f"/api/v1/books/{created_book.json()['book']['id']}"
    ).json()
    page_id = book["chapters"][0]["pages"][0]["id"]

    assets = client.get("/api/v1/assets").json()
    identifiers = {
        "entry": entry_asset["id"],
        "document": document["id"],
        "knowledge_source": source_id,
        "notebook_record": record["id"],
        "question": question["id"],
        "book_page": page_id,
    }
    expected_formats = {
        "entry": "json",
        "document": "markdown",
        "knowledge_source": "plain_text",
        "notebook_record": "plain_text",
        "question": "plain_text",
        "book_page": "markdown",
    }
    approved: dict[str, dict] = {}
    for kind, identifier in identifiers.items():
        asset = next(
            item for item in assets
            if item["kind"] == kind and item["id"] == identifier
        )
        approved[kind] = asset
        response = client.post(
            "/api/v1/assets/preview?limit=32",
            json=asset,
        )
        assert response.status_code == 200, response.text
        preview = response.json()
        assert preview["assetRef"] == asset
        assert preview["contentFormat"] == expected_formats[kind]
        assert preview["drifted"] is False
        assert preview["sourceDeleted"] is False
        assert preview["limit"] == 32

    entry_response = client.get(f"/api/v1/entries/{entry_asset['id']}")
    updated = client.patch(
        f"/api/v1/entries/{entry_asset['id']}",
        headers={"If-Match": entry_response.headers["etag"]},
        json={"title": "六类预览来源已更新", "content": {"evidence": "new"}},
    )
    deleted = client.delete(
        f"/api/v1/entries/{entry_asset['id']}",
        headers={"If-Match": updated.headers["etag"]},
    )
    assert deleted.status_code == 200
    historical = client.post(
        "/api/v1/assets/preview",
        json=approved["entry"],
    )
    assert historical.status_code == 200
    assert historical.json()["drifted"] is True
    assert historical.json()["sourceDeleted"] is True
    assert json.loads(historical.json()["content"])["evidence"] == "六类预览来源 evidence"

    forged = dict(approved["document"], fingerprint="0" * 64)
    rejected = client.post("/api/v1/assets/preview", json=forged)
    assert rejected.status_code == 409
    assert rejected.json()["error"] == "source_drift"


def test_asset_ref_inputs_are_strict_resolved_and_deduplicated(
    provenance_client: TestClient,
) -> None:
    client = provenance_client
    asset = create_entry_asset(client, "权威来源")

    document = client.post(
        "/api/v1/documents",
        json={"title": "文档", "content": "正文", "assets": [asset, asset]},
    )
    assert document.status_code == 201
    assert document.json()["assets"] == [asset]

    notebook = client.post("/api/v1/notebooks", json={"title": "笔记本"}).json()
    record = client.post(
        f"/api/v1/notebooks/{notebook['id']}/records",
        headers={"If-Match": f'"{notebook["revision"]}"'},
        json={"content": "笔记正文", "assets": [asset, asset]},
    )
    assert record.status_code == 201
    assert record.json()["assets"] == [asset]

    question = client.post(
        "/api/v1/questions",
        json={"prompt": "证据是什么？", "assets": [asset, asset]},
    )
    assert question.status_code == 201
    assert question.json()["assets"] == [asset]

    unknown_field = dict(asset)
    unknown_field["forged"] = True
    assert client.post(
        "/api/v1/documents",
        json={"title": "非法字段", "assets": [unknown_field]},
    ).status_code == 422

    short_hash = dict(asset)
    short_hash["fingerprint"] = "abc"
    assert client.post(
        "/api/v1/documents",
        json={"title": "短哈希", "assets": [short_hash]},
    ).status_code == 422

    forged_hash = dict(asset)
    forged_hash["fingerprint"] = "0" * 64
    forged = client.post(
        "/api/v1/documents",
        json={"title": "伪造哈希", "assets": [forged_hash]},
    )
    assert forged.status_code == 409
    assert forged.json()["error"] == "source_drift"

    forged_version = dict(asset)
    forged_version["version"] = "999"
    stale = client.post(
        "/api/v1/questions",
        json={"prompt": "伪造版本", "assets": [forged_version]},
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "source_drift"

    overflow = client.post(
        "/api/v1/documents",
        json={"title": "引用过多", "assets": [asset] * 51},
    )
    assert overflow.status_code == 422


def test_historical_document_version_remains_resolvable_but_forgery_is_rejected(
    provenance_client: TestClient,
) -> None:
    client = provenance_client
    created = client.post(
        "/api/v1/documents",
        json={"title": "历史来源", "content": "第一版证据"},
    )
    assert created.status_code == 201
    source = created.json()
    updated = client.patch(
        f"/api/v1/documents/{source['id']}",
        headers={"If-Match": created.headers["etag"]},
        json={"content": "第二版证据"},
    )
    assert updated.status_code == 200

    versions = client.app.state.repository.list_revisions(source["id"])
    historical = next(item for item in versions if item["revision_number"] == 1)
    ref = {
        "kind": "document",
        "id": source["id"],
        "title": historical["title"],
        "version": "1",
        "fingerprint": historical["content_hash"],
    }
    target = client.post(
        "/api/v1/documents",
        json={"title": "引用历史版", "assets": [ref, ref]},
    )
    assert target.status_code == 201
    assert len(target.json()["assets"]) == 1
    canonical = target.json()["assets"][0]
    assert canonical["version"] == "1"
    assert canonical["anchor"]["sourceVersionId"] == historical["id"]
    assert canonical["anchor"]["quoteHash"] == historical["content_hash"]

    forged_location = dict(canonical)
    forged_location["anchor"] = dict(canonical["anchor"], page=1)
    rejected_location = client.post(
        "/api/v1/documents",
        json={"title": "伪造页码", "assets": [forged_location]},
    )
    assert rejected_location.status_code == 409
    assert rejected_location.json()["error"] == "source_drift"

    forged_version = dict(ref)
    forged_version["version"] = str(uuid4())
    rejected_version = client.post(
        "/api/v1/documents",
        json={"title": "伪造历史版本", "assets": [forged_version]},
    )
    assert rejected_version.status_code == 409
    assert rejected_version.json()["error"] == "source_drift"


def test_historical_entry_version_survives_update_and_soft_delete(
    provenance_client: TestClient,
) -> None:
    client = provenance_client
    created = client.post(
        "/api/v1/entries",
        json={
            "workspace_id": None,
            "kind": "experiment",
            "title": "不可变记录 v1",
            "content": {"temperature": 128, "unit": "eV"},
        },
    )
    assert created.status_code == 201
    entry_id = created.json()["id"]
    approved = next(
        asset
        for asset in client.get("/api/v1/assets").json()
        if asset["kind"] == "entry" and asset["id"] == entry_id
    )
    assert approved["version"] == "1"
    UUID(approved["anchor"]["sourceVersionId"])

    updated = client.patch(
        f"/api/v1/entries/{entry_id}",
        headers={"If-Match": created.headers["etag"]},
        json={
            "title": "不可变记录 v2",
            "content": {"temperature": 256, "unit": "eV"},
        },
    )
    assert updated.status_code == 200
    deleted = client.delete(
        f"/api/v1/entries/{entry_id}",
        headers={"If-Match": updated.headers["etag"]},
    )
    assert deleted.status_code == 200

    resolved = client.app.state.repository._resolve_asset_ref(approved)
    assert resolved["drifted"] is True
    assert json.loads(resolved["content"]) == {"temperature": 128, "unit": "eV"}
    retained = client.post(
        "/api/v1/documents",
        json={"title": "删除后仍引用旧记录", "assets": [approved]},
    )
    assert retained.status_code == 201
    assert retained.json()["assets"][0]["version"] == "1"
    assert retained.json()["assets"][0]["anchor"] == approved["anchor"]

    with client.app.state.repository.database.connect() as connection:
        versions = connection.execute(
            """SELECT revision_number,title,content_json,deleted_at
               FROM entry_versions WHERE entry_id=? ORDER BY revision_number""",
            (entry_id,),
        ).fetchall()
    assert [int(row["revision_number"]) for row in versions] == [1, 2, 3]
    assert versions[0]["title"] == "不可变记录 v1"
    assert json.loads(versions[0]["content_json"])["temperature"] == 128
    assert versions[1]["title"] == "不可变记录 v2"
    assert versions[2]["deleted_at"] is not None

    forged_version = dict(approved, version=str(uuid4()))
    forged_hash = dict(approved, fingerprint="0" * 64)
    for forged in (forged_version, forged_hash):
        response = client.post(
            "/api/v1/documents",
            json={"title": "拒绝伪造记录来源", "assets": [forged]},
        )
        assert response.status_code == 409
        assert response.json()["error"] == "source_drift"


def test_knowledge_anchor_is_canonical_and_qa_rejects_forged_locations(
    provenance_client: TestClient,
) -> None:
    client = provenance_client
    knowledge_base = client.post(
        "/api/v1/knowledge-bases", json={"name": "来源校验"}
    ).json()
    payload = b"\xef\xbb\xbfcanonical evidence"
    upload = client.post(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources",
        headers={"If-Match": f'"{knowledge_base["revision"]}"'},
        files={"file": ("evidence.txt", payload, "text/plain")},
    )
    assert upload.status_code == 201
    client.app.state.job_worker.run_until_idle(timeout=5)
    source = client.get(
        f"/api/v1/knowledge-bases/{knowledge_base['id']}/sources"
    ).json()[0]
    preview = client.get(
        f"/api/v1/knowledge-sources/{source['id']}/versions/{source['versionId']}/preview"
    )
    assert preview.status_code == 200
    asset = next(
        item
        for item in client.get("/api/v1/assets").json()
        if item["kind"] == "knowledge_source" and item["id"] == source["id"]
    )
    assert asset["fingerprint"] == hashlib.sha256(payload).hexdigest()
    assert asset["anchor"]["quoteHash"] == preview.json()["textHash"]
    assert asset["anchor"]["quoteHash"] != asset["fingerprint"]

    session_response = client.post(
        "/api/v1/research-qa-sessions", json={"title": "可追溯问答"}
    )
    session = session_response.json()
    valid = client.post(
        f"/api/v1/research-qa-sessions/{session['id']}/messages",
        headers={"If-Match": session_response.headers["etag"]},
        json={
            "role": "user",
            "content": "证据内容是什么？",
            "sourceAnchors": [asset["anchor"], asset["anchor"]],
        },
    )
    assert valid.status_code == 201
    assert valid.json()["sourceAnchors"] == [asset["anchor"]]

    forged_cases = [
        dict(asset["anchor"], quoteHash="0" * 64),
        dict(asset["anchor"], sourceVersionId=str(uuid4())),
        dict(asset["anchor"], chunkId=str(uuid4())),
        dict(asset["anchor"], page=2),
    ]
    for index, anchor in enumerate(forged_cases):
        rejected = client.post(
            f"/api/v1/research-qa-sessions/{session['id']}/messages",
            headers={"If-Match": '"2"'},
            json={
                "role": "note",
                "content": f"伪造引用 {index}",
                "sourceAnchors": [anchor],
            },
        )
        assert rejected.status_code in {404, 409}


def test_book_block_rejects_anchor_outside_approved_sources(
    provenance_client: TestClient,
) -> None:
    client = provenance_client
    approved = create_entry_asset(client, "书本批准来源")
    other = create_entry_asset(client, "未批准来源")
    created = client.post(
        "/api/v1/books",
        json={
            "title": "来源边界",
            "audience": "研究者",
            "goal": "核验来源",
            "sourceRefs": [approved],
        },
    )
    assert created.status_code == 201
    proposal = client.post(
        f"/api/v1/books/{created.json()['book']['id']}/proposal/confirm",
        headers={"If-Match": created.headers["etag"]},
        json={"proposalId": created.json()["proposal"]["id"]},
    )
    assert proposal.status_code == 200
    compile_job = client.post(
        f"/api/v1/books/{created.json()['book']['id']}/spine/confirm",
        headers={"If-Match": proposal.headers["etag"]},
        json={"spineId": proposal.json()["id"]},
    )
    assert compile_job.status_code == 200
    client.app.state.job_worker.run_until_idle(timeout=5)
    book = client.get(f"/api/v1/books/{created.json()['book']['id']}").json()
    page_id = book["chapters"][0]["pages"][0]["id"]
    page = client.get(f"/api/v1/books/{book['id']}/pages/{page_id}").json()
    block = page["blocks"][0]
    block_url = f"/api/v1/books/{book['id']}/pages/{page_id}/blocks/{block['id']}"

    unauthorized = client.patch(
        block_url,
        headers={"If-Match": f'"{block["revision"]}"'},
        json={"sourceAnchors": [other["anchor"]]},
    )
    assert unauthorized.status_code == 422

    accepted = client.patch(
        block_url,
        headers={"If-Match": f'"{block["revision"]}"'},
        json={"sourceAnchors": [approved["anchor"]]},
    )
    assert accepted.status_code == 200
    saved = next(item for item in accepted.json()["blocks"] if item["id"] == block["id"])
    assert saved["sourceAnchors"] == [approved["anchor"]]


def test_historical_book_page_version_survives_update_and_book_soft_delete(
    provenance_client: TestClient,
) -> None:
    client = provenance_client
    source = create_entry_asset(client, "书页版本来源")
    created = client.post(
        "/api/v1/books",
        json={
            "title": "不可变书页",
            "audience": "研究者",
            "goal": "核验书页历史",
            "sourceRefs": [source],
        },
    )
    assert created.status_code == 201
    book_id = created.json()["book"]["id"]
    proposal = client.post(
        f"/api/v1/books/{book_id}/proposal/confirm",
        headers={"If-Match": created.headers["etag"]},
        json={"proposalId": created.json()["proposal"]["id"]},
    )
    assert proposal.status_code == 200
    compile_job = client.post(
        f"/api/v1/books/{book_id}/spine/confirm",
        headers={"If-Match": proposal.headers["etag"]},
        json={"spineId": proposal.json()["id"]},
    )
    assert compile_job.status_code == 200
    client.app.state.job_worker.run_until_idle(timeout=5)

    book = client.get(f"/api/v1/books/{book_id}").json()
    page_id = book["chapters"][0]["pages"][0]["id"]
    page = client.get(f"/api/v1/books/{book_id}/pages/{page_id}").json()
    approved = next(
        asset
        for asset in client.get("/api/v1/assets").json()
        if asset["kind"] == "book_page" and asset["id"] == page_id
    )
    assert approved["version"] == str(page["revision"])
    UUID(approved["anchor"]["sourceVersionId"])
    original_content = client.app.state.repository._resolve_asset_ref(approved)["content"]

    block = page["blocks"][0]
    changed = client.patch(
        f"/api/v1/books/{book_id}/pages/{page_id}/blocks/{block['id']}",
        headers={"If-Match": f'"{block["revision"]}"'},
        json={"content": "修改后的页面内容，不得覆盖批准版本。"},
    )
    assert changed.status_code == 200
    resolved_after_update = client.app.state.repository._resolve_asset_ref(approved)
    assert resolved_after_update["drifted"] is True
    assert resolved_after_update["content"] == original_content

    changed_block = next(
        item for item in changed.json()["blocks"] if item["id"] == block["id"]
    )
    queued = client.post(
        f"/api/v1/books/{book_id}/pages/{page_id}/blocks/{block['id']}/regenerate",
        headers={"If-Match": f'"{changed_block["revision"]}"'},
        json={},
    )
    assert queued.status_code == 200
    queued_page = client.get(f"/api/v1/books/{book_id}/pages/{page_id}").json()
    assert queued_page["status"] == "generating"
    job_response = client.get(f"/api/v1/jobs/{queued.json()['id']}")
    cancelled = client.post(
        f"/api/v1/jobs/{queued.json()['id']}/cancel",
        headers={"If-Match": job_response.headers["etag"]},
    )
    assert cancelled.status_code == 200
    cancelled_page = client.get(f"/api/v1/books/{book_id}/pages/{page_id}").json()
    cancelled_block = next(
        item for item in cancelled_page["blocks"] if item["id"] == block["id"]
    )
    assert cancelled_page["status"] != "generating"
    assert cancelled_block["status"] == "error"
    assert cancelled_block["error"] == "generation_cancelled"
    assert cancelled_page["revision"] == queued_page["revision"] + 1

    deleted_block_page = client.delete(
        f"/api/v1/books/{book_id}/pages/{page_id}/blocks/{block['id']}",
        headers={"If-Match": f'"{cancelled_block["revision"]}"'},
    )
    assert deleted_block_page.status_code == 200
    current_page_asset = next(
        asset
        for asset in client.get("/api/v1/assets").json()
        if asset["kind"] == "book_page" and asset["id"] == page_id
    )
    current_page_content = client.app.state.repository._resolve_asset_ref(
        current_page_asset
    )["content"]
    assert "修改后的页面内容" not in current_page_content

    book_response = client.get(f"/api/v1/books/{book_id}")
    deleted = client.delete(
        f"/api/v1/books/{book_id}",
        headers={"If-Match": book_response.headers["etag"]},
    )
    assert deleted.status_code == 204
    resolved_after_delete = client.app.state.repository._resolve_asset_ref(approved)
    assert resolved_after_delete["drifted"] is True
    assert resolved_after_delete["content"] == original_content
    retained = client.post(
        "/api/v1/documents",
        json={"title": "删除书本后仍引用旧页", "assets": [approved]},
    )
    assert retained.status_code == 201
    assert retained.json()["assets"][0]["anchor"] == approved["anchor"]

    with client.app.state.repository.database.connect() as connection:
        versions = connection.execute(
            """SELECT revision_number,content,content_hash
               FROM book_page_versions WHERE page_id=? ORDER BY revision_number""",
            (page_id,),
        ).fetchall()
    assert [int(row["revision_number"]) for row in versions] == [
        page["revision"],
        changed.json()["revision"],
        queued_page["revision"],
        cancelled_page["revision"],
        deleted_block_page.json()["revision"],
    ]
    assert versions[0]["content"] == original_content
    assert versions[1]["content"] != original_content
    assert versions[1]["content"] == versions[2]["content"] == versions[3]["content"]
    assert "修改后的页面内容" not in versions[4]["content"]

    forged_version = dict(approved, version=str(uuid4()))
    forged_hash = dict(approved, fingerprint="f" * 64)
    for forged in (forged_version, forged_hash):
        response = client.post(
            "/api/v1/documents",
            json={"title": "拒绝伪造书页来源", "assets": [forged]},
        )
        assert response.status_code == 409
        assert response.json()["error"] == "source_drift"
