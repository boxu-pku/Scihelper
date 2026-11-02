from __future__ import annotations

import json
from pathlib import Path
from zipfile import ZipFile

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app
from backend.researchapp.providers import ProviderResult
from backend.researchapp.secrets import SecretStore


class MemoryKeyring:
    def __init__(self):
        self.values = {}

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, password):
        self.values[(service, username)] = password

    def delete_password(self, service, username):
        self.values.pop((service, username), None)


class DeterministicProvider:
    def __init__(self):
        self.calls = []

    def generate(self, **request):
        self.calls.append(request)
        operation = request["operation"]
        return ProviderResult(
            text=f"deterministic:{operation}",
            trace=["provider:deterministic"],
        )


@pytest.fixture
def product_client(tmp_path: Path):
    provider = DeterministicProvider()
    keyring = MemoryKeyring()
    client = TestClient(
        create_app(
            data_dir=tmp_path,
            secret_store=SecretStore(keyring, {}),
            provider_adapter=provider,
            start_worker=False,
        )
    )
    session = client.get("/api/v1/session")
    assert session.status_code == 200
    assert session.json() == {"status": "ready"}
    return client, provider, tmp_path


def drain_jobs(client: TestClient) -> None:
    client.app.state.job_worker.run_until_idle(timeout=5)


def current_etag(client: TestClient, path: str) -> str:
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers.get("etag")
    return response.headers["etag"]


def enable_local_model(client: TestClient) -> None:
    response = client.put(
        "/api/v1/model-profiles/local-test",
        json={
            "name": "Deterministic local",
            "provider": "ollama",
            "base_url": "http://127.0.0.1:11434/v1",
            "model": "test-model",
        },
    )
    assert response.status_code == 200
    assert response.json()["connection_status"] == "configured"
    assert response.json()["ready"] is False


def create_indexed_knowledge(client: TestClient) -> tuple[dict, dict, dict]:
    kb = client.post("/api/v1/knowledge-bases", json={"name": "冲击物理"}).json()
    upload = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/sources",
        headers={"If-Match": f'"{kb["revision"]}"'},
        files={"file": ("evidence.md", "实验结果显著改善，温度保持稳定。".encode(), "text/markdown")},
    )
    assert upload.status_code == 201
    source = upload.json()
    assert source["status"] == "uploaded"
    assert source["jobId"]
    drain_jobs(client)
    parsed = client.get(f"/api/v1/knowledge-bases/{kb['id']}/sources").json()[0]
    assert parsed["status"] == "ready"
    assert client.get(f"/api/v1/jobs/{source['jobId']}").json()["status"] == "completed"
    job = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/index-versions",
        headers={"If-Match": current_etag(client, f"/api/v1/knowledge-bases/{kb['id']}")},
        json={"engine": "bm25"},
    ).json()
    assert job["status"] == "queued"
    drain_jobs(client)
    assert client.get(f"/api/v1/jobs/{job['id']}").json()["status"] == "completed"
    version = client.get(f"/api/v1/knowledge-bases/{kb['id']}/index-versions").json()[0]
    activated = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/index-versions/{version['id']}/activate",
        headers={"If-Match": current_etag(client, f"/api/v1/knowledge-bases/{kb['id']}")},
        json={},
    )
    assert activated.status_code == 200
    assert activated.json()["status"] == "active"
    return kb, source, version


def test_preferred_ai_edit_is_provider_backed_diff_only_and_stale_safe(product_client) -> None:
    client, provider, _ = product_client
    document = client.post(
        "/api/v1/documents", json={"title": "摘要", "content": "结果很好。"}
    ).json()
    request = {
        "documentId": document["id"],
        "baseRevisionId": document["revisionId"],
        "baseHash": document["contentHash"],
        "selection": {"from": 0, "to": 5, "text": "结果很好。"},
        "mode": "polish",
        "knowledgeBaseIds": [],
        "useWeb": False,
        "modelProfileId": "openai",
    }
    unavailable = client.post("/api/v1/ai-edits", json=request)
    assert unavailable.status_code == 202
    assert unavailable.json()["status"] == "queued"
    assert provider.calls == []
    drain_jobs(client)
    failed = client.get(f"/api/v1/jobs/{unavailable.json()['id']}").json()
    assert failed["status"] == "failed"
    assert any(term in failed["error"].lower() for term in ("provider", "profile", "api key"))

    enable_local_model(client)
    request["modelProfileId"] = "local-test"
    queued = client.post("/api/v1/ai-edits", json=request)
    assert queued.status_code == 202
    assert provider.calls == []
    drain_jobs(client)
    completed = client.get(f"/api/v1/jobs/{queued.json()['id']}").json()
    assert completed["status"] == "completed"
    proposal_response = client.get(f"/api/v1/ai-edits/{completed['resultId']}")
    proposal = proposal_response.json()
    assert proposal["status"] == "proposed"
    assert completed["result"]["trace"][-1] == "provider:deterministic"
    assert any(item.startswith("persona:") for item in completed["result"]["trace"])
    assert any(item.startswith("skill:") for item in completed["result"]["trace"])
    assert "BEGIN_RESEARCHAPP_AI_MODE_JSON" in provider.calls[-1]["prompt"]
    assert "BEGIN_RESEARCHAPP_TASK" in provider.calls[-1]["prompt"]
    assert client.get(f"/api/v1/documents/{document['id']}").json()["content"] == "结果很好。"

    accepted = client.post(
        f"/api/v1/documents/{document['id']}/ai-edits/{proposal['id']}/accept",
        headers={"If-Match": document["revisionId"]},
        json={},
    )
    assert accepted.status_code == 200
    assert accepted.json()["content"] == "deterministic:ai_edit:polish"

    stale = client.post("/api/v1/ai-edits", json=request)
    assert stale.status_code == 409
    assert stale.json()["error"] == "stale_revision"


def test_ai_proposal_reject_requires_current_proposal_etag(product_client) -> None:
    client, _provider, _ = product_client
    enable_local_model(client)
    document = client.post(
        "/api/v1/documents", json={"title": "拒绝并发测试", "content": "保留正文。"}
    ).json()
    queued = client.post("/api/v1/ai-edits", json={
        "documentId": document["id"],
        "baseRevisionId": document["revisionId"],
        "baseHash": document["contentHash"],
        "selection": {"from": 0, "to": 5, "text": "保留正文。"},
        "mode": "polish",
        "knowledgeBaseIds": [],
        "useWeb": False,
        "modelProfileId": "local-test",
    }).json()
    drain_jobs(client)
    job = client.get(f"/api/v1/jobs/{queued['id']}").json()
    proposal = client.get(f"/api/v1/ai-edits/{job['resultId']}")
    reject_url = (
        f"/api/v1/documents/{document['id']}/ai-edits/{job['resultId']}/reject"
    )
    assert client.post(reject_url, json={}).json()["error"] == "if_match_required"
    assert client.post(
        reject_url, headers={"If-Match": '"proposal-stale"'}, json={}
    ).json()["error"] == "stale_revision"
    rejected = client.post(
        reject_url, headers={"If-Match": proposal.headers["etag"]}, json={}
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.headers["etag"] != proposal.headers["etag"]
    assert client.get(f"/api/v1/documents/{document['id']}").json()["content"] == "保留正文。"


def test_ai_mode_prompt_and_audit_trace_never_include_provider_secret(product_client) -> None:
    client, provider, data_dir = product_client
    secret = "sk-audit-boundary-must-not-leak"
    profile = client.put("/api/v1/model-profiles/cloud-audit", json={
        "name": "Cloud audit", "provider": "openai",
        "baseUrl": "https://api.openai.com/v1", "model": "test-model",
        "enabled": True,
    })
    assert profile.status_code == 200
    assert client.put(
        "/api/v1/model-profiles/cloud-audit/secret",
        headers={"If-Match": profile.json()["etag"]},
        json={"apiKey": secret},
    ).status_code == 200
    document = client.post(
        "/api/v1/documents", json={"title": "Secret boundary", "content": "bounded text"}
    ).json()
    queued = client.post("/api/v1/ai-edits", json={
        "documentId": document["id"], "baseRevisionId": document["revisionId"],
        "baseHash": document["contentHash"],
        "selection": {"from": 0, "to": 12, "text": "bounded text"},
        "mode": "polish", "knowledgeBaseIds": [], "useWeb": False,
        "modelProfileId": "cloud-audit",
    })
    assert queued.status_code == 202
    drain_jobs(client)
    job = client.get(f"/api/v1/jobs/{queued.json()['id']}")
    assert job.json()["status"] == "completed"
    assert provider.calls[-1]["api_key"] == secret
    assert secret not in provider.calls[-1]["prompt"]
    assert secret not in job.text
    accepted = client.post(
        f"/api/v1/ai-edits/{job.json()['resultId']}/accept",
        headers={"If-Match": document["revisionId"]},
        json={},
    )
    assert accepted.status_code == 200
    assert secret.encode() not in (data_dir / "researchapp.sqlite3").read_bytes()
    assert len(provider.calls) == 1


def test_knowledge_upload_bm25_version_activation_and_citations(product_client) -> None:
    client, provider, _ = product_client
    enable_local_model(client)
    kb, source, first_version = create_indexed_knowledge(client)

    search = client.get("/api/v1/knowledge-search", params={"q": "实验结果"})
    assert search.status_code == 200
    assert search.json()[0]["sourceVersionId"] == source["versionId"]
    assert search.json()[0]["quoteHash"] == source["fingerprint"]

    document = client.post(
        "/api/v1/documents", json={"title": "结果", "content": "实验结果。"}
    ).json()
    queued_proposal = client.post(
        "/api/v1/ai-edits",
        json={
            "documentId": document["id"], "baseRevisionId": document["revisionId"],
            "baseHash": document["contentHash"],
            "selection": {"from": 0, "to": 5, "text": "实验结果。"},
            "mode": "expand", "knowledgeBaseIds": [kb["id"]], "useWeb": False,
            "modelProfileId": "local-test",
        },
    ).json()
    drain_jobs(client)
    proposal_job = client.get(f"/api/v1/jobs/{queued_proposal['id']}").json()
    proposal = client.get(f"/api/v1/ai-edits/{proposal_job['resultId']}").json()
    assert proposal["citations"][0]["anchor"]["sourceVersionId"] == source["versionId"]
    assert provider.calls[-1]["context"][0]["sourceVersionId"] == source["versionId"]

    current_source = client.get(f"/api/v1/knowledge-bases/{kb['id']}/sources").json()[0]
    replacement = client.put(
        f"/api/v1/knowledge-bases/{kb['id']}/sources/{source['id']}",
        headers={"If-Match": f'"{current_source["revision"]}"'},
        files={"file": ("evidence.md", "第二版资料，压力增大。".encode(), "text/markdown")},
    )
    assert replacement.status_code == 202
    assert replacement.json()["status"] == "queued"
    # The old source version remains authoritative while parsing is pending.
    assert client.get(f"/api/v1/knowledge-bases/{kb['id']}/sources").json()[0]["versionId"] == source["versionId"]
    drain_jobs(client)
    assert client.get(f"/api/v1/jobs/{replacement.json()['id']}").json()["status"] == "completed"
    replaced_source = client.get(f"/api/v1/knowledge-bases/{kb['id']}/sources").json()[0]
    assert replaced_source["versionId"] != source["versionId"]
    second_job = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/index-versions",
        headers={"If-Match": current_etag(client, f"/api/v1/knowledge-bases/{kb['id']}")},
        json={"engine": "bm25"},
    ).json()
    assert second_job["status"] == "queued"
    drain_jobs(client)
    assert client.get(f"/api/v1/jobs/{second_job['id']}").json()["status"] == "completed"
    versions = client.get(f"/api/v1/knowledge-bases/{kb['id']}/index-versions").json()
    assert next(item for item in versions if item["id"] == first_version["id"])["status"] == "active"
    second_version = next(item for item in versions if item["id"] != first_version["id"])
    client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/index-versions/{second_version['id']}/activate",
        headers={"If-Match": current_etag(client, f"/api/v1/knowledge-bases/{kb['id']}")},
        json={},
    )
    versions = client.get(f"/api/v1/knowledge-bases/{kb['id']}/index-versions").json()
    assert next(item for item in versions if item["id"] == second_version["id"])["status"] == "active"
    assert next(item for item in versions if item["id"] == first_version["id"])["status"] == "ready"


def test_deleted_knowledge_source_is_immediately_excluded_from_active_search(product_client) -> None:
    client, _, _ = product_client
    kb, source, _ = create_indexed_knowledge(client)
    before = client.get("/api/v1/knowledge-search", params={"q": "实验结果"})
    assert before.status_code == 200
    assert before.json()
    # Keep another live source so deleting the indexed source does not clear
    # the knowledge base's active index as a side effect.
    client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/sources",
        headers={"If-Match": current_etag(client, f"/api/v1/knowledge-bases/{kb['id']}")},
        files={"file": ("other.md", "另一份不相关资料".encode(), "text/markdown")},
    )

    current_source = next(
        item for item in client.get(f"/api/v1/knowledge-bases/{kb['id']}/sources").json()
        if item["id"] == source["id"]
    )
    deleted = client.delete(
        f"/api/v1/knowledge-bases/{kb['id']}/sources/{source['id']}",
        headers={"If-Match": f'"{current_source["revision"]}"'},
    )
    assert deleted.status_code == 200
    after = client.get("/api/v1/knowledge-search", params={"q": "实验结果"})
    assert after.status_code == 200
    assert after.json() == []


def test_knowledge_parse_failure_preserves_cas_and_can_retry(product_client, monkeypatch) -> None:
    from backend.researchapp import product_repository as product_repository_module

    client, _, _ = product_client
    repository = client.app.state.repository
    kb = client.post("/api/v1/knowledge-bases", json={"name": "解析故障"}).json()
    real_parser = product_repository_module.parse_source

    def injected_failure(*_args, **_kwargs):
        raise RuntimeError("injected parser failure")

    monkeypatch.setattr(product_repository_module, "parse_source", injected_failure)
    uploaded = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/sources",
        headers={"If-Match": f'"{kb["revision"]}"'},
        files={"file": ("failure.md", "原始资料仍需保存".encode(), "text/markdown")},
    ).json()
    assert uploaded["status"] == "uploaded"
    assert repository.content_store.verify(uploaded["fingerprint"])
    drain_jobs(client)

    failed = client.get(f"/api/v1/knowledge-bases/{kb['id']}/sources").json()[0]
    assert failed["status"] == "error"
    assert "injected parser failure" in failed["error"]
    assert client.get(f"/api/v1/jobs/{uploaded['jobId']}").json()["status"] == "failed"
    with repository.database.connect() as connection:
        version = connection.execute(
            "SELECT status,error,extracted_text FROM knowledge_source_versions WHERE id=?",
            (failed["versionId"],),
        ).fetchone()
    assert tuple(version) == ("error", "injected parser failure", "")

    monkeypatch.setattr(product_repository_module, "parse_source", real_parser)
    missing_validator = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/sources/{failed['id']}/retry", json={}
    )
    assert missing_validator.status_code == 409
    assert missing_validator.json()["error"] == "if_match_required"
    stale = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/sources/{failed['id']}/retry",
        headers={"If-Match": f'"{failed["revision"] - 1}"'}, json={},
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "stale_revision"
    retried_response = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/sources/{failed['id']}/retry",
        headers={"If-Match": f'"{failed["revision"]}"'}, json={},
    )
    assert retried_response.status_code == 200
    retried = retried_response.json()
    assert retried["status"] == "uploaded"
    assert retried["jobId"] != uploaded["jobId"]
    drain_jobs(client)
    ready = client.get(f"/api/v1/knowledge-bases/{kb['id']}/sources").json()[0]
    assert ready["status"] == "ready"
    assert ready["error"] is None
    assert ready["versionId"] == uploaded["versionId"]
    assert client.get(f"/api/v1/jobs/{retried['jobId']}").json()["status"] == "completed"


def test_failed_source_isolated_from_ready_source_and_active_index(product_client) -> None:
    client, _, _ = product_client
    kb = client.post("/api/v1/knowledge-bases", json={"name": "混合解析状态"}).json()
    valid = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/sources",
        headers={"If-Match": f'"{kb["revision"]}"'},
        files={"file": ("valid.txt", "可检索的稳定证据".encode(), "text/plain")},
    ).json()
    invalid = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/sources",
        headers={"If-Match": current_etag(client, f"/api/v1/knowledge-bases/{kb['id']}")},
        files={"file": ("invalid.txt", b"\xff\xfe\x00", "text/plain")},
    ).json()
    drain_jobs(client)
    by_id = {item["id"]: item for item in client.get(
        f"/api/v1/knowledge-bases/{kb['id']}/sources"
    ).json()}
    assert by_id[valid["id"]]["status"] == "ready"
    assert by_id[invalid["id"]]["status"] == "error"

    index_job = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/index-versions",
        headers={"If-Match": current_etag(client, f"/api/v1/knowledge-bases/{kb['id']}")},
        json={"engine": "bm25"},
    ).json()
    drain_jobs(client)
    assert client.get(f"/api/v1/jobs/{index_job['id']}").json()["status"] == "completed"
    version = client.get(f"/api/v1/knowledge-bases/{kb['id']}/index-versions").json()[0]
    assert version["documentCount"] == 1
    activated = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/index-versions/{version['id']}/activate",
        headers={"If-Match": current_etag(client, f"/api/v1/knowledge-bases/{kb['id']}")},
        json={},
    ).json()
    assert activated["status"] == "active"
    assert client.get("/api/v1/knowledge-search", params={"q": "稳定证据"}).json()

    retry = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/sources/{invalid['id']}/retry",
        headers={"If-Match": f'"{by_id[invalid["id"]]["revision"]}"'}, json={},
    ).json()
    drain_jobs(client)
    assert client.get(f"/api/v1/jobs/{retry['jobId']}").json()["status"] == "failed"
    refreshed_base = client.get(f"/api/v1/knowledge-bases/{kb['id']}").json()
    assert refreshed_base["activeIndexVersionId"] == version["id"]
    assert client.get("/api/v1/knowledge-search", params={"q": "稳定证据"}).json()


def test_learning_space_and_interactive_book_vertical_slice(product_client) -> None:
    client, provider, _ = product_client
    enable_local_model(client)
    notebook = client.post("/api/v1/notebooks", json={"title": "实验笔记"}).json()
    record = client.post(
        f"/api/v1/notebooks/{notebook['id']}/records",
        headers={"If-Match": f'"{notebook["revision"]}"'},
        json={"title": "Shot 01", "content": "冲击速度记录"},
    ).json()
    question = client.post("/api/v1/questions", json={"prompt": "温度如何反演？"}).json()
    path = client.post(
        "/api/v1/mastery-paths",
        json={"title": "辐射温度", "unansweredCount": 2, "dueReviewCount": 1},
    ).json()
    assert client.get("/api/v1/notebooks").json()[0]["recordCount"] == 1
    assert client.get("/api/v1/questions").json()[0]["id"] == question["id"]
    assert client.get("/api/v1/mastery-paths").json()[0]["id"] == path["id"]
    assert client.get("/api/v1/personas").json()
    assert client.get("/api/v1/skills").json()

    asset = {
        "kind": "notebook_record", "id": record["id"], "title": record["title"],
        "version": str(record["revision"]),
        "fingerprint": __import__("hashlib").sha256(record["content"].encode()).hexdigest(),
    }
    created_response = client.post(
        "/api/v1/books",
        json={"title": "冲击实验读本", "audience": "研究生", "goal": "理解实验", "sourceRefs": [asset]},
    )
    created = created_response.json()
    book_id = created["book"]["id"]
    spine_response = client.post(
        f"/api/v1/books/{book_id}/proposal/confirm",
        headers={"If-Match": created_response.headers["etag"]},
        json={"proposalId": created["proposal"]["id"]},
    )
    spine = spine_response.json()
    compile_job = client.post(
        f"/api/v1/books/{book_id}/spine/confirm",
        headers={"If-Match": spine_response.headers["etag"]},
        json={"spineId": spine["id"]},
    ).json()
    assert compile_job["status"] == "queued"
    drain_jobs(client)
    assert client.get(f"/api/v1/jobs/{compile_job['id']}").json()["status"] == "completed"
    book = client.get(f"/api/v1/books/{book_id}").json()
    assert book["status"] == "ready" and book["pageCount"] >= 1
    source_page_id = book["chapters"][1]["pages"][0]["id"]
    source_page = client.get(f"/api/v1/books/{book_id}/pages/{source_page_id}").json()
    assert "冲击速度记录" in source_page["blocks"][0]["content"]
    assert source_page["blocks"][0]["metadata"]["sourceGrounded"] is True
    assert source_page["blocks"][0]["sourceAnchors"][0]["sourceId"] == record["id"]
    intro_page_id = book["chapters"][0]["pages"][0]["id"]
    intro_page = client.get(f"/api/v1/books/{book_id}/pages/{intro_page_id}").json()
    assert [block["type"] for block in intro_page["blocks"]] == [
        "text", "heading", "callout", "formula", "code", "image", "mermaid",
        "quiz", "flashcard", "timeline", "deep_reading", "user_note",
    ]
    page_id = source_page_id
    page_response = client.get(f"/api/v1/books/{book_id}/pages/{page_id}")
    page = page_response.json()
    inserted = client.post(
        f"/api/v1/books/{book_id}/pages/{page_id}/blocks",
        headers={"If-Match": page_response.headers["etag"]},
        json={"type": "user_note", "afterId": page["blocks"][0]["id"], "content": "我的注释"},
    ).json()
    assert [item["type"] for item in inserted["blocks"]] == ["text", "user_note"]
    moved = client.post(
        f"/api/v1/books/{book_id}/pages/{page_id}/blocks/{inserted['blocks'][1]['id']}/move",
        headers={"If-Match": f'"{inserted["blocks"][1]["revision"]}"'},
        json={"direction": "up"},
    ).json()
    assert moved["blocks"][0]["type"] == "user_note"
    regenerated = client.post(
        f"/api/v1/books/{book_id}/pages/{page_id}/blocks/{moved['blocks'][0]['id']}/regenerate",
        headers={"If-Match": f'"{moved["blocks"][0]["revision"]}"'},
        json={},
    )
    assert regenerated.status_code == 200
    assert regenerated.json()["status"] == "queued"
    drain_jobs(client)
    assert client.get(f"/api/v1/jobs/{regenerated.json()['id']}").json()["status"] == "completed"
    refreshed_page = client.get(f"/api/v1/books/{book_id}/pages/{page_id}").json()
    assert refreshed_page["blocks"][0]["metadata"]["generator"] == "local"
    assert refreshed_page["blocks"][0]["metadata"]["generationMode"] == "deterministic"
    progress_before = client.get(f"/api/v1/books/{book_id}/progress")
    progress = client.patch(
        f"/api/v1/books/{book_id}/progress",
        headers={"If-Match": progress_before.headers["etag"]},
        json={"currentPageId": page_id, "visitedPageIds": [page_id], "bookmarkedPageIds": [page_id]},
    ).json()
    assert progress["bookmarkedPageIds"] == [page_id]
    chat = client.post(
        f"/api/v1/books/{book_id}/pages/{page_id}/chat", json={"message": "本页讲什么？"}
    )
    assert chat.status_code == 202
    assert chat.json()["userMessage"]["content"] == "本页讲什么？"
    drain_jobs(client)
    chat_job = client.get(f"/api/v1/jobs/{chat.json()['id']}").json()
    assert chat_job["status"] == "completed"
    assistant = client.get(f"/api/v1/page-chat-messages/{chat_job['resultId']}").json()
    assert assistant["content"] == "deterministic:page_chat"
    assert len(provider.calls[-1]["context"]) >= 1
    assert chat_job["result"]["trace"][-1] == "provider:deterministic"
    assert any(item.startswith("persona:") for item in chat_job["result"]["trace"])


def test_book_block_failure_is_isolated_and_retry_is_durable_and_stale_safe(
    product_client, monkeypatch
) -> None:
    client, provider, _ = product_client
    enable_local_model(client)
    notebook = client.post("/api/v1/notebooks", json={"title": "实验笔记"}).json()
    record = client.post(
        f"/api/v1/notebooks/{notebook['id']}/records",
        headers={"If-Match": f'"{notebook["revision"]}"'},
        json={"title": "故障隔离来源", "content": "仍应保留的可追溯证据"},
    ).json()
    asset = {
        "kind": "notebook_record", "id": record["id"], "title": record["title"],
        "version": str(record["revision"]),
        "fingerprint": __import__("hashlib").sha256(record["content"].encode()).hexdigest(),
    }
    repo = client.app.state.repository
    original_renderer = repo._render_compiled_book_block

    def fail_one_block(**kwargs):
        if not kwargs["is_intro"]:
            raise RuntimeError("injected block render failure")
        return original_renderer(**kwargs)

    monkeypatch.setattr(repo, "_render_compiled_book_block", fail_one_block)
    created_response = client.post(
        "/api/v1/books",
        json={"title": "局部恢复读本", "audience": "研究生", "goal": "验证隔离", "sourceRefs": [asset]},
    )
    created = created_response.json()
    book_id = created["book"]["id"]
    spine_response = client.post(
        f"/api/v1/books/{book_id}/proposal/confirm",
        headers={"If-Match": created_response.headers["etag"]},
        json={"proposalId": created["proposal"]["id"]},
    )
    spine = spine_response.json()
    compile_job = client.post(
        f"/api/v1/books/{book_id}/spine/confirm",
        headers={"If-Match": spine_response.headers["etag"]},
        json={"spineId": spine["id"]},
    ).json()
    drain_jobs(client)
    compiled_job = client.get(f"/api/v1/jobs/{compile_job['id']}").json()
    assert compiled_job["status"] == "completed"
    assert compiled_job["result"]["failedBlockCount"] == 1
    book = client.get(f"/api/v1/books/{book_id}").json()
    assert book["status"] == "partial" and book["pageCount"] == 2
    assert book["chapters"][0]["pages"][0]["status"] == "ready"
    failed_page_id = book["chapters"][1]["pages"][0]["id"]
    failed_page = client.get(f"/api/v1/books/{book_id}/pages/{failed_page_id}").json()
    failed_block = failed_page["blocks"][0]
    assert failed_block["status"] == "error"
    assert failed_block["error"] == "injected block render failure"
    assert failed_block["sourceAnchors"][0]["sourceId"] == record["id"]

    retry_url = f"/api/v1/books/{book_id}/pages/{failed_page_id}/blocks/{failed_block['id']}/regenerate"
    assert client.post(retry_url, json={}).json()["error"] == "if_match_required"
    assert client.post(retry_url, headers={"If-Match": '"0"'}, json={}).json()["error"] == "stale_revision"

    original_generate = provider.generate

    def fail_provider(**_request):
        raise RuntimeError("injected provider failure")

    monkeypatch.setattr(provider, "generate", fail_provider)
    queued = client.post(retry_url, headers={"If-Match": '"1"'}, json={"useAi": True})
    assert queued.status_code == 200 and queued.json()["status"] == "queued"
    assert queued.headers["etag"] == '"2"'
    drain_jobs(client)
    assert client.get(f"/api/v1/jobs/{queued.json()['id']}").json()["status"] == "failed"
    after_failure = client.get(f"/api/v1/books/{book_id}/pages/{failed_page_id}").json()["blocks"][0]
    assert after_failure["status"] == "error" and after_failure["revision"] == 3
    assert after_failure["error"] == "injected provider failure"

    monkeypatch.setattr(provider, "generate", original_generate)
    assert client.post(retry_url, headers={"If-Match": '"1"'}, json={"useAi": True}).json()["error"] == "stale_revision"
    retried = client.post(retry_url, headers={"If-Match": '"3"'}, json={"useAi": True})
    assert retried.json()["status"] == "queued"
    drain_jobs(client)
    recovered = client.get(f"/api/v1/books/{book_id}/pages/{failed_page_id}").json()["blocks"][0]
    assert recovered["status"] == "ready" and recovered["revision"] == 5
    assert recovered["content"] == "deterministic:book_block_regenerate"
    retried_job = client.get(f"/api/v1/jobs/{retried.json()['id']}").json()
    assert retried_job["result"]["trace"][-1] == "provider:deterministic"
    assert any(item.startswith("skill:") for item in retried_job["result"]["trace"])
    assert client.get(f"/api/v1/books/{book_id}").json()["status"] == "ready"


def test_question_patch_is_complete_and_optimistically_concurrent(product_client) -> None:
    client, _, _ = product_client
    created_response = client.post(
        "/api/v1/questions",
        json={"prompt": "温度如何反演？", "assets": []},
    )
    assert created_response.status_code == 201
    assert created_response.headers["etag"] == '"1"'
    question = created_response.json()

    missing_validator = client.patch(
        f"/api/v1/questions/{question['id']}",
        json={"answer": "由辐射亮度反演"},
    )
    assert missing_validator.status_code == 409
    assert missing_validator.json()["error"] == "if_match_required"

    review_at = "2026-08-01T09:30:00.000Z"
    updated_response = client.patch(
        f"/api/v1/questions/{question['id']}",
        headers={"If-Match": created_response.headers["etag"]},
        json={
            "answer": "由辐射亮度反演",
            "referenceAnswer": "先完成响应标定，再拟合普朗克谱。",
            "explanation": "响应函数必须参与前向模型。",
            "favorite": True,
            "wrong": True,
            "reviewAt": review_at,
        },
    )
    assert updated_response.status_code == 200
    assert updated_response.headers["etag"] == '"2"'
    updated = updated_response.json()
    assert updated == {
        **question,
        "answer": "由辐射亮度反演",
        "referenceAnswer": "先完成响应标定，再拟合普朗克谱。",
        "explanation": "响应函数必须参与前向模型。",
        "favorite": True,
        "wrong": True,
        "reviewAt": review_at,
        "revision": 2,
        "updatedAt": updated["updatedAt"],
    }

    stale = client.patch(
        f"/api/v1/questions/{question['id']}",
        headers={"If-Match": '"1"'},
        json={"favorite": False},
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "stale_revision"

    cleared = client.patch(
        f"/api/v1/questions/{question['id']}",
        headers={"If-Match": updated_response.headers["etag"]},
        json={"reviewAt": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["reviewAt"] is None
    assert cleared.json()["answer"] == updated["answer"]
    assert cleared.json()["referenceAnswer"] == updated["referenceAnswer"]
    assert cleared.json()["explanation"] == updated["explanation"]
    assert cleared.json()["favorite"] is True
    assert cleared.json()["wrong"] is True
    assert cleared.json()["revision"] == 3


def test_mastery_path_patch_advances_all_seven_stages_with_etags(product_client) -> None:
    client, _, _ = product_client
    created_response = client.post(
        "/api/v1/mastery-paths",
        json={"title": "辐射温度", "unansweredCount": 2, "dueReviewCount": 1},
    )
    assert created_response.status_code == 201
    assert created_response.headers["etag"] == '"1"'
    current = created_response.json()
    assert current["step"] == "diagnosis"

    stages = [
        "explanation",
        "feynman_check",
        "practice",
        "error_diagnosis",
        "review",
        "completed",
    ]
    etag = created_response.headers["etag"]
    for index, stage in enumerate(stages, start=1):
        response = client.patch(
            f"/api/v1/mastery-paths/{current['id']}",
            headers={"If-Match": etag},
            json={"step": stage},
        )
        assert response.status_code == 200
        current = response.json()
        etag = response.headers["etag"]
        assert current["step"] == stage
        assert current["revision"] == index + 1
    assert current["progress"] == 1
    assert current["unansweredCount"] == 0
    assert current["dueReviewCount"] == 0

    stale = client.patch(
        f"/api/v1/mastery-paths/{current['id']}",
        headers={"If-Match": '"1"'},
        json={"step": "review"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "stale_revision"


def test_book_rejects_an_unverifiable_mutable_asset_ref(product_client) -> None:
    client, _provider, _ = product_client
    notebook = client.post("/api/v1/notebooks", json={"title": "实验笔记"}).json()
    record = client.post(
        f"/api/v1/notebooks/{notebook['id']}/records",
        headers={"If-Match": f'"{notebook["revision"]}"'},
        json={"title": "Shot 02", "content": "原始证据"},
    ).json()
    forged = {
        "kind": "notebook_record",
        "id": record["id"],
        "title": record["title"],
        "version": str(record["revision"]),
        "fingerprint": "0" * 64,
    }

    response = client.post(
        "/api/v1/books",
        json={"title": "不可验证读本", "audience": "研究生", "goal": "验证来源", "sourceRefs": [forged]},
    )

    assert response.status_code == 409
    assert response.json()["error"] == "source_drift"


def test_book_keeps_the_approved_knowledge_version_and_reports_later_drift(product_client) -> None:
    client, _provider, _ = product_client
    kb = client.post("/api/v1/knowledge-bases", json={"name": "版本证据"}).json()
    source = client.post(
        f"/api/v1/knowledge-bases/{kb['id']}/sources",
        headers={"If-Match": f'"{kb["revision"]}"'},
        files={"file": ("evidence.md", "旧版唯一证据：温度为 128 eV。".encode(), "text/markdown")},
    ).json()
    drain_jobs(client)
    asset = next(
        item for item in client.get("/api/v1/assets").json()
        if item["kind"] == "knowledge_source" and item["id"] == source["id"]
    )
    created_response = client.post(
        "/api/v1/books",
        json={"title": "版本化读本", "audience": "研究生", "goal": "保留已批准证据", "sourceRefs": [asset]},
    )
    created = created_response.json()
    book_id = created["book"]["id"]
    spine_response = client.post(
        f"/api/v1/books/{book_id}/proposal/confirm",
        headers={"If-Match": created_response.headers["etag"]},
        json={"proposalId": created["proposal"]["id"]},
    )
    spine = spine_response.json()
    job = client.post(
        f"/api/v1/books/{book_id}/spine/confirm",
        headers={"If-Match": spine_response.headers["etag"]},
        json={"spineId": spine["id"]},
    ).json()
    assert job["status"] == "queued"
    drain_jobs(client)
    assert client.get(f"/api/v1/jobs/{job['id']}").json()["status"] == "completed"
    book = client.get(f"/api/v1/books/{book_id}").json()
    page_id = book["chapters"][1]["pages"][0]["id"]
    before = client.get(f"/api/v1/books/{book_id}/pages/{page_id}").json()
    assert before["sourceDriftCount"] == 0
    assert "旧版唯一证据" in before["blocks"][0]["content"]
    assert before["blocks"][0]["sourceAnchors"][0]["sourceVersionId"] == source["versionId"]

    current_source = client.get(f"/api/v1/knowledge-bases/{kb['id']}/sources").json()[0]
    replaced = client.put(
        f"/api/v1/knowledge-bases/{kb['id']}/sources/{source['id']}",
        headers={"If-Match": f'"{current_source["revision"]}"'},
        files={"file": ("evidence.md", "新版证据：温度为 256 eV。".encode(), "text/markdown")},
    )
    assert replaced.status_code == 202
    drain_jobs(client)
    after = client.get(f"/api/v1/books/{book_id}/pages/{page_id}").json()
    assert after["sourceDriftCount"] == 1
    assert "旧版唯一证据" in after["blocks"][0]["content"]
    assert "新版证据" not in after["blocks"][0]["content"]


def test_assets_global_search_backup_and_browser_v15_aliases(product_client) -> None:
    client, _provider, data_dir = product_client
    search_token = "跨模块检索证据"
    workspace = client.post("/api/v1/workspaces", json={"name": "激光冲击"}).json()
    client.post(
        "/api/v1/entries",
        json={"workspace_id": workspace["id"], "kind": "experiment", "title": "Shot 001", "content": {"result": "有效"}},
    )
    client.post("/api/v1/documents", json={"title": "激光冲击总结", "content": "结果"})
    notebook = client.post("/api/v1/notebooks", json={"title": "检索笔记本"}).json()
    client.post(
        f"/api/v1/notebooks/{notebook['id']}/records",
        headers={"If-Match": f'"{notebook["revision"]}"'},
        json={"title": "学习记录", "content": search_token},
    )
    client.post(
        "/api/v1/questions",
        json={"prompt": f"如何核对{search_token}？", "explanation": "通过固定版本来源核对。"},
    )
    qa_session_response = client.post(
        "/api/v1/research-qa-sessions", json={"title": "检索问答"}
    )
    qa_session = qa_session_response.json()
    client.post(
        f"/api/v1/research-qa-sessions/{qa_session['id']}/messages",
        headers={"If-Match": qa_session_response.headers["etag"]},
        json={"role": "user", "content": search_token, "sourceAnchors": []},
    )
    assert any(item["kind"] == "document" for item in client.get("/api/v1/assets").json())
    search = client.get("/api/v1/search", params={"q": "激光冲击"}).json()
    assert {item["kind"] for item in search} >= {"workspace", "document"}
    entry_search = client.get("/api/v1/search", params={"q": "Shot 001"}).json()
    assert entry_search[0]["href"].startswith("/records#entry-")
    learning_search = client.get("/api/v1/search", params={"q": search_token}).json()
    assert {item["kind"] for item in learning_search} >= {
        "notebook_record", "question", "research_qa",
    }
    assert all(item["href"].startswith("/") for item in learning_search)

    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{"id": "d1", "kind": "research-direction", "title": "方向 B", "events": []}],
    }
    preview = client.post("/api/v1/migrations/browser-v15/preview", json={"snapshot": snapshot})
    assert preview.status_code == 200 and preview.json()["directions"] == 1
    first = client.post("/api/v1/migrations/browser-v15/import", json={"snapshot": snapshot}).json()
    second = client.post("/api/v1/migrations/browser-v15/import", json={"snapshot": snapshot}).json()
    assert first["already_imported"] is False and second["already_imported"] is True
    different_snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{"id": "d2", "kind": "research-direction", "title": "方向 C"}],
    }
    rejected = client.post(
        "/api/v1/migrations/browser-v15/import",
        json={"snapshot": different_snapshot},
    )
    assert rejected.status_code == 409
    assert rejected.json()["error"] == "migration_already_completed"

    backup = client.post("/api/v1/backups", json={})
    assert backup.status_code == 201
    assert "path" not in backup.json()
    assert str(data_dir) not in json.dumps(backup.json(), ensure_ascii=False)
    archive_path = data_dir / "backups" / backup.json()["filename"]
    with ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["secrets_included"] is False
    immediate_second_backup = client.post("/api/v1/backups", json={})
    assert immediate_second_backup.status_code == 201
    assert immediate_second_backup.json()["filename"] != backup.json()["filename"]
    assert (
        data_dir / "backups" / immediate_second_backup.json()["filename"]
    ).is_file()


def test_browser_v15_api_previews_version_and_schema_failures(product_client) -> None:
    client, _provider, _data_dir = product_client
    unsupported = {"version": "14.9", "sections": []}
    malformed = {
        "version": "15.0-direction-binding",
        "sections": [{
            "id": "direction",
            "kind": "direction",
            "subsections": {"not": "a list"},
        }],
    }

    unsupported_preview = client.post(
        "/api/v1/migrations/browser-v15/preview",
        json={"snapshot": unsupported},
    )
    assert unsupported_preview.status_code == 200
    assert unsupported_preview.json()["supported_version"] is False
    unsupported_import = client.post(
        "/api/v1/migrations/browser-v15/import",
        json={"snapshot": unsupported},
    )
    assert unsupported_import.status_code == 422

    malformed_preview = client.post(
        "/api/v1/migrations/browser-v15/preview",
        json={"snapshot": malformed},
    )
    assert malformed_preview.status_code == 200
    assert malformed_preview.json()["supported_version"] is True
    assert malformed_preview.json()["schema_errors"] == [
        "$.sections[0].subsections must be a list"
    ]
    malformed_import = client.post(
        "/api/v1/migrations/browser-v15/import",
        json={"snapshot": malformed},
    )
    assert malformed_import.status_code == 422
