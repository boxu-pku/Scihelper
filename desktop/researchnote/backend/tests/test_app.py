from __future__ import annotations

import json
from pathlib import Path

import pytest

fastapi = pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app
from backend.researchapp.config import data_root_fingerprint
from backend.researchapp.providers import ProviderProbeResult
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


class ReadyProviderProbe:
    def __init__(self):
        self.calls = []

    def probe(self, *, profile, api_key):
        self.calls.append({"profile_id": profile["id"], "has_key": bool(api_key)})
        return ProviderProbeResult(
            status="ready",
            configured=True,
            reachable=True,
            chat_status="ready",
            embedding_status="ready" if profile.get("embedding_model") else "not_configured",
            checked_at="2026-07-22T12:00:00.000Z",
            latency_ms=7,
            detail="模型端点可达，且对话模型已在只读目录中确认。",
            http_status=200,
        )


def local_client(tmp_path, **options) -> TestClient:
    client = TestClient(
        create_app(data_dir=tmp_path, secret_store=SecretStore(MemoryKeyring(), {}), **options)
    )
    response = client.get("/api/v1/session")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert "token" not in response.text
    return client


def model_profile(client: TestClient, profile_id: str) -> dict:
    return next(
        item for item in client.get("/api/v1/model-profiles").json()
        if item["id"] == profile_id
    )


def test_api_vertical_slice_and_conflicts(tmp_path) -> None:
    client = local_client(tmp_path)
    assert client.get("/health").json()["status"] == "ok"
    health = client.get("/api/v1/health").json()
    assert health["instance"]["identity_version"] == "data-root-sha256-v1"
    assert health["instance"]["data_root_fingerprint"] == data_root_fingerprint(tmp_path)
    assert len(health["instance"]["boot_id"]) == 32
    assert set(health["instance"]["boot_id"]) <= set("0123456789abcdef")
    assert health["worker"] == {
        "enabled": True,
        "running": False,
        "last_error": None,
    }
    assert str(tmp_path) not in json.dumps(health)
    capability_payload = client.get("/api/v1/capabilities").json()
    assert capability_payload["deeptutor"]["commit"] == "b728354"
    assert capability_payload["deeptutor"]["status"] == "pinned"
    capability_status = {
        item["id"]: item["status"] for item in capability_payload["capabilities"]
    }
    assert capability_status["bm25"] == "ready"
    assert capability_status["llama_index"] in {"not_installed", "needs_key"}
    assert capability_status["page_index"] == "not_installed"
    assert capability_status["lightrag_server"] == "disabled"

    created_workspace = client.post("/api/v1/workspaces", json={"name": "方向 A"})
    assert created_workspace.status_code == 201
    workspace = created_workspace.json()
    assert created_workspace.headers["etag"] == '"1"'
    updated = client.patch(
        f"/api/v1/workspaces/{workspace['id']}",
        headers={"If-Match": created_workspace.headers["etag"]},
        json={"description": "说明"},
    )
    assert updated.status_code == 200
    stale = client.patch(
        f"/api/v1/workspaces/{workspace['id']}",
        headers={"If-Match": '"1"'},
        json={"description": "过期"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "stale_revision"

    deleted_workspace = client.delete(
        f"/api/v1/workspaces/{workspace['id']}", headers={"If-Match": '"2"'}
    )
    assert deleted_workspace.status_code == 200
    assert deleted_workspace.json()["deleted_at"] is not None
    assert client.get("/api/v1/workspaces").json() == []
    trashed_workspaces = client.get("/api/v1/workspaces?include_deleted=true").json()
    assert [item["id"] for item in trashed_workspaces] == [workspace["id"]]
    restored_workspace = client.post(
        f"/api/v1/workspaces/{workspace['id']}/restore",
        headers={"If-Match": deleted_workspace.headers["etag"]},
    )
    assert restored_workspace.status_code == 200
    assert restored_workspace.json()["revision"] == 4
    assert restored_workspace.json()["deleted_at"] is None

    created_document = client.post(
        "/api/v1/documents", json={"title": "草稿", "content": "结果很好。"}
    )
    document = created_document.json()
    proposal_response = client.post(
        f"/api/v1/documents/{document['id']}/ai-edits",
        json={
            "base_revision_id": document["current_revision_id"],
            "base_hash": document["content_hash"],
            "selection": {"start": 0, "end": 5, "text": "结果很好。"},
            "mode": "polish",
            "replacement": "结果得到显著改善。",
        },
    )
    assert proposal_response.status_code == 201
    proposal = proposal_response.json()
    assert client.get(f"/api/v1/documents/{document['id']}").json()["content"] == "结果很好。"
    accepted = client.post(
        f"/api/v1/documents/{document['id']}/ai-edits/{proposal['id']}/accept",
        headers={"If-Match": created_document.headers["etag"]},
    )
    assert accepted.status_code == 200
    assert accepted.json()["document"]["content"] == "结果得到显著改善。"


def test_entry_http_lifecycle_uses_etags_and_soft_delete(tmp_path) -> None:
    client = local_client(tmp_path)
    workspace_response = client.post("/api/v1/workspaces", json={"name": "记录方向"})
    workspace = workspace_response.json()
    created = client.post(
        "/api/v1/entries",
        json={
            "workspace_id": workspace["id"],
            "kind": "experiment",
            "title": "Shot 003",
            "content": {"result": "待处理"},
        },
    )
    assert created.status_code == 201 and created.headers["etag"] == '"1"'
    entry = created.json()

    missing_etag = client.patch(
        f"/api/v1/entries/{entry['id']}", json={"title": "不应写入"}
    )
    assert missing_etag.status_code == 409
    assert missing_etag.json()["error"] == "if_match_required"
    updated = client.patch(
        f"/api/v1/entries/{entry['id']}",
        headers={"If-Match": created.headers["etag"]},
        json={"workspace_id": None, "title": "Shot 003 已分析", "content": {"result": "有效"}},
    )
    assert updated.status_code == 200 and updated.headers["etag"] == '"2"'
    assert updated.json()["workspace_id"] is None

    stale_delete = client.delete(
        f"/api/v1/entries/{entry['id']}", headers={"If-Match": '"1"'}
    )
    assert stale_delete.status_code == 409
    deleted = client.delete(
        f"/api/v1/entries/{entry['id']}", headers={"If-Match": updated.headers["etag"]}
    )
    assert deleted.status_code == 200 and deleted.headers["etag"] == '"3"'
    assert deleted.json()["deleted_at"] is not None
    assert client.get(f"/api/v1/entries/{entry['id']}").status_code == 404
    trash = client.get("/api/v1/entries/trash")
    assert trash.status_code == 200 and trash.json()[0]["id"] == entry["id"]

    stale_restore = client.post(
        f"/api/v1/entries/{entry['id']}/restore", headers={"If-Match": '"2"'}
    )
    assert stale_restore.status_code == 409
    restored = client.post(
        f"/api/v1/entries/{entry['id']}/restore",
        headers={"If-Match": deleted.headers["etag"]},
    )
    assert restored.status_code == 200 and restored.headers["etag"] == '"4"'
    assert restored.json()["deleted_at"] is None
    assert client.get("/api/v1/entries/trash").json() == []


def test_entry_list_hides_migration_support_records_by_default(tmp_path) -> None:
    client = local_client(tmp_path)
    visible = client.post(
        "/api/v1/entries",
        json={"kind": "note", "title": "可见记录", "content": {"body": "正文"}},
    ).json()
    supporting = client.post(
        "/api/v1/entries",
        json={
            "kind": "section",
            "title": "迁移结构容器",
            "content": {"_migration": {"recordRole": "structure"}},
        },
    ).json()

    assert {item["id"] for item in client.get("/api/v1/entries").json()} == {visible["id"]}
    assert {
        item["id"]
        for item in client.get("/api/v1/entries", params={"include_supporting": True}).json()
    } == {visible["id"], supporting["id"]}


def test_content_file_response_disables_mime_sniffing(tmp_path) -> None:
    client = local_client(tmp_path)
    digest = client.app.state.repository.content_store.put_bytes(b"\x89PNG\r\n\x1a\n")

    response = client.get(
        f"/api/v1/files/{digest}",
        params={"media_type": "image/png"},
    )

    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_model_profile_secret_endpoint_never_returns_secret(tmp_path) -> None:
    client = local_client(tmp_path)
    profiles = client.get("/api/v1/model-profiles").json()
    assert {item["id"] for item in profiles} == {"openai", "ollama", "lm-studio"}
    openai = next(item for item in profiles if item["id"] == "openai")
    response = client.put(
        "/api/v1/model-profiles/openai/secret",
        headers={"If-Match": openai["etag"]},
        json={"api_key": "sk-never-return"},
    )
    assert response.status_code == 200
    assert "sk-never-return" not in response.text
    assert response.headers["etag"] != openai["etag"]
    assert client.get("/api/v1/model-profiles").json()[0]["secret"]["configured"] is True

    deleted = client.delete(
        "/api/v1/model-profiles/openai/secret",
        headers={"If-Match": response.headers["etag"]},
    )
    assert deleted.status_code == 200
    assert deleted.headers["etag"] != response.headers["etag"]
    assert deleted.json()["secret"] == {"configured": False, "source": "none"}
    assert "sk-never-return" not in deleted.text
    assert client.get("/api/v1/model-profiles").json()[0]["secret"]["configured"] is False


def test_model_profile_secret_delete_requires_current_etag(tmp_path) -> None:
    client = local_client(tmp_path)
    profile = model_profile(client, "openai")

    missing = client.delete("/api/v1/model-profiles/openai/secret")
    assert missing.status_code == 409
    assert missing.json()["error"] == "if_match_required"

    stale = client.delete(
        "/api/v1/model-profiles/openai/secret",
        headers={"If-Match": '"profile-stale"'},
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "stale_revision"

    current = client.delete(
        "/api/v1/model-profiles/openai/secret",
        headers={"If-Match": profile["etag"]},
    )
    assert current.status_code == 200


def test_local_embedding_profile_enables_default_hybrid_capability(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("RESEARCHAPP_ENABLE_HYBRID_RETRIEVAL", raising=False)
    probe = ReadyProviderProbe()
    client = local_client(tmp_path, provider_probe_adapter=probe)
    configured = client.put(
        "/api/v1/model-profiles/local-embedding",
        json={
            "name": "Local embedding",
            "provider": "ollama",
            "baseUrl": "http://127.0.0.1:11434/v1",
            "model": "chat-model",
            "embeddingModel": "embedding-model",
            "enabled": True,
        },
    )
    assert configured.status_code == 200
    assert configured.json()["connection_status"] == "configured"
    assert configured.json()["ready"] is False
    capabilities = client.get("/api/v1/capabilities").json()["capabilities"]
    llama = next(item for item in capabilities if item["id"] == "llama_index")
    assert llama["status"] == "configured"
    diagnosed = client.post(
        "/api/v1/model-profiles/local-embedding/probe",
        headers={"If-Match": configured.json()["etag"]},
    )
    assert diagnosed.status_code == 200
    assert diagnosed.json()["embedding"]["status"] == "ready"
    assert model_profile(client, "local-embedding")["ready"] is True
    capabilities = client.get("/api/v1/capabilities").json()["capabilities"]
    assert next(item for item in capabilities if item["id"] == "llama_index")["status"] == "ready"

    monkeypatch.setenv("RESEARCHAPP_ENABLE_HYBRID_RETRIEVAL", "off")
    explicitly_disabled = local_client(
        tmp_path / "disabled", provider_probe_adapter=ReadyProviderProbe()
    )
    disabled_profile = explicitly_disabled.put(
        "/api/v1/model-profiles/local-embedding",
        json={
            "name": "Local embedding",
            "provider": "ollama",
            "baseUrl": "http://127.0.0.1:11434/v1",
            "model": "chat-model",
            "embeddingModel": "embedding-model",
            "enabled": True,
        },
    )
    explicitly_disabled.post(
        "/api/v1/model-profiles/local-embedding/probe",
        headers={"If-Match": disabled_profile.json()["etag"]},
    )
    disabled_items = explicitly_disabled.get("/api/v1/capabilities").json()["capabilities"]
    disabled_llama = next(item for item in disabled_items if item["id"] == "llama_index")
    assert disabled_llama["status"] == "disabled"


def test_model_profile_probe_is_explicit_sanitized_and_concurrency_protected(tmp_path) -> None:
    probe = ReadyProviderProbe()
    client = local_client(tmp_path, provider_probe_adapter=probe)
    current = model_profile(client, "ollama")
    body = {
        "name": "Ollama",
        "provider": "ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen3",
        "embedding_model": "nomic-embed-text",
        "enabled": True,
    }

    assert client.put("/api/v1/model-profiles/ollama", json=body).json()["error"] == "if_match_required"
    configured = client.put(
        "/api/v1/model-profiles/ollama",
        headers={"If-Match": current["etag"]},
        json=body,
    )
    assert configured.status_code == 200
    configured_etag = configured.json()["etag"]
    assert configured.headers["etag"] == configured_etag
    assert configured.json()["connection_status"] == "configured"
    assert configured.json()["ready"] is False

    missing_match = client.post("/api/v1/model-profiles/ollama/probe")
    assert missing_match.status_code == 409
    assert missing_match.json()["error"] == "if_match_required"
    stale = client.post(
        "/api/v1/model-profiles/ollama/probe",
        headers={"If-Match": current["etag"]},
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "stale_revision"

    diagnosed = client.post(
        "/api/v1/model-profiles/ollama/probe",
        headers={"If-Match": configured_etag},
    )
    assert diagnosed.status_code == 200
    assert diagnosed.headers["etag"] == configured_etag
    payload = diagnosed.json()
    assert payload["status"] == "ready"
    assert payload["chat"]["status"] == "ready"
    assert payload["embedding"]["status"] == "ready"
    assert payload["latencyMs"] == 7
    assert "api_key" not in json.dumps(payload).lower()
    assert probe.calls == [{"profile_id": "ollama", "has_key": False}]

    refreshed = model_profile(client, "ollama")
    assert refreshed["ready"] is True
    assert refreshed["connection_status"] == "ready"
    assert refreshed["last_probe"]["chat_status"] == "ready"


def test_job_sse_returns_terminal_event(tmp_path) -> None:
    client = local_client(tmp_path)
    event_response = client.get("/openapi.json").json()["paths"][
        "/api/v1/jobs/{job_id}/events"
    ]["get"]["responses"]["200"]
    assert list(event_response["content"]) == ["text/event-stream"]
    # Jobs are created only by typed domain endpoints; arbitrary kind/payload
    # injection and public status mutation are intentionally not routes.
    assert client.post("/api/v1/jobs", json={"kind": "index", "payload": {}}).status_code in {404, 405}
    job = client.app.state.repository.create_job("sse-test", {})
    job_response = client.get(f"/api/v1/jobs/{job['id']}")
    assert client.post(f"/api/v1/jobs/{job['id']}/cancel").json()["error"] == "if_match_required"
    cancelled = client.post(
        f"/api/v1/jobs/{job['id']}/cancel",
        headers={"If-Match": job_response.headers["etag"]},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert client.patch(
        f"/api/v1/jobs/{job['id']}", json={"status": "completed"}
    ).status_code in {404, 405}
    stream = client.get(f"/api/v1/jobs/{job['id']}/events")
    assert stream.status_code == 200
    assert "event: stage" in stream.text
    assert "event: progress" in stream.text
    assert "event: cancelled" in stream.text
    assert "event: tool" not in stream.text
    assert "event: citation" not in stream.text
    assert '"status":"cancelled"' in stream.text


def test_job_sse_emits_only_persisted_tool_and_citation_evidence(tmp_path) -> None:
    client = local_client(tmp_path)
    repo = client.app.state.repository
    document = repo.create_document("SSE evidence", "draft")
    job = repo.create_job("ai_edit", {})
    repo.begin_job_execution(job["id"])
    citation = {
        "id": "citation-1",
        "label": "fixed source",
        "sourceKind": "knowledge_source",
        "anchor": {
            "sourceId": "source-1",
            "sourceVersionId": "source-version-1",
            "chunkId": "chunk-1",
            "quoteHash": "a" * 64,
        },
    }
    proposal = repo.create_ai_proposal(
        document["id"],
        base_revision_id=document["current_revision_id"],
        base_hash=document["content_hash"],
        mode="polish",
        selection_start=0,
        selection_end=5,
        original_text="draft",
        replacement="revised draft",
        citations=[citation],
        job_id=job["id"],
    )
    repo.finish_job(job["id"], result={
        "resultId": proposal["id"],
        "trace": ["provider:test", "operation:ai_edit:polish", "persona:ignored"],
    })

    stream = client.get(f"/api/v1/jobs/{job['id']}/events")
    assert stream.status_code == 200
    assert stream.text.count("event: tool") == 2
    assert '"tool":{"kind":"provider","name":"test","trace":"provider:test"}' in stream.text
    assert "persona:ignored" in stream.text  # retained in the authoritative job payload
    assert '"tool":{"kind":"persona"' not in stream.text
    assert stream.text.count("event: citation") == 1
    assert '"id":"citation-1"' in stream.text
    assert "event: completed" in stream.text


def test_health_boot_identity_changes_per_factory_and_reports_worker_lifecycle(
    tmp_path,
) -> None:
    first_app = create_app(
        data_dir=tmp_path / "first",
        secret_store=SecretStore(MemoryKeyring(), {}),
        start_worker=False,
    )
    second_app = create_app(
        data_dir=tmp_path / "second",
        secret_store=SecretStore(MemoryKeyring(), {}),
        start_worker=True,
    )
    first_health = TestClient(first_app).get("/api/v1/health").json()
    before_lifespan = TestClient(second_app).get("/api/v1/health").json()

    assert first_health["instance"]["boot_id"] != before_lifespan["instance"]["boot_id"]
    assert first_health["worker"] == {
        "enabled": False,
        "running": False,
        "last_error": None,
    }
    assert before_lifespan["worker"]["enabled"] is True
    assert before_lifespan["worker"]["running"] is False

    with TestClient(second_app) as running_client:
        during_lifespan = running_client.get("/api/v1/health").json()
        assert during_lifespan["instance"]["boot_id"] == before_lifespan["instance"]["boot_id"]
        assert during_lifespan["worker"] == {
            "enabled": True,
            "running": True,
            "last_error": None,
        }
    assert second_app.state.job_worker.running is False


def test_local_api_rejects_untrusted_hosts_origins_and_missing_sessions(tmp_path) -> None:
    app = create_app(data_dir=tmp_path, secret_store=SecretStore(MemoryKeyring(), {}))
    anonymous = TestClient(app)
    assert anonymous.get("/api/v1/workspaces").status_code == 401
    assert anonymous.post("/api/v1/workspaces", json={"name": "must-not-exist"}).status_code == 401
    assert anonymous.get("/api/v1/session", headers={"Host": "evil.example"}).status_code == 400

    client = local_client(tmp_path)
    forbidden = client.post(
        "/api/v1/workspaces",
        headers={"Origin": "http://evil.example"},
        json={"name": "also-must-not-exist"},
    )
    assert forbidden.status_code == 403
    assert client.get("/api/v1/workspaces").json() == []


def test_managed_runtime_can_add_one_exact_loopback_browser_origin(tmp_path, monkeypatch) -> None:
    origin = "http://127.0.0.1:43127"
    monkeypatch.setenv("RESEARCHAPP_ADDITIONAL_BROWSER_ORIGIN", origin)
    client = TestClient(create_app(data_dir=tmp_path, secret_store=SecretStore(MemoryKeyring(), {})))

    session = client.get("/api/v1/session", headers={"Origin": origin})
    assert session.status_code == 200
    created = client.post(
        "/api/v1/workspaces",
        headers={"Origin": origin},
        json={"name": "managed E2E origin"},
    )
    assert created.status_code == 201
    assert created.headers["access-control-allow-origin"] == origin

    rejected = client.post(
        "/api/v1/workspaces",
        headers={"Origin": "http://127.0.0.1:43128"},
        json={"name": "wrong port"},
    )
    assert rejected.status_code == 403


def test_provider_urls_cannot_redirect_local_or_cloud_credentials(tmp_path) -> None:
    client = local_client(tmp_path)
    openai = model_profile(client, "openai")
    ollama = model_profile(client, "ollama")
    cloud = client.put(
        "/api/v1/model-profiles/openai",
        headers={"If-Match": openai["etag"]},
        json={"name": "Cloud", "provider": "openai-compatible", "base_url": "http://evil.example/v1", "model": "x"},
    )
    assert cloud.status_code == 422
    local = client.put(
        "/api/v1/model-profiles/ollama",
        headers={"If-Match": ollama["etag"]},
        json={"name": "Local", "provider": "ollama", "base_url": "http://evil.example/v1", "model": "x"},
    )
    assert local.status_code == 422

    for unsafe_url in (
        "https://api.example.test/v1?api_key=query-secret-must-not-persist",
        "https://api.example.test/v1#credential-fragment",
        "https://user:password@api.example.test/v1",
        "https://@api.example.test/v1",
    ):
        rejected = client.put(
            "/api/v1/model-profiles/openai",
            headers={"If-Match": openai["etag"]},
            json={
                "name": "Cloud",
                "provider": "openai-compatible",
                "base_url": unsafe_url,
                "model": "x",
            },
        )
        assert rejected.status_code == 422
        assert "query-secret-must-not-persist" not in rejected.text

    assert model_profile(client, "openai")["base_url"] == openai["base_url"]


def test_provider_secret_is_bound_to_provider_and_normalized_origin(tmp_path) -> None:
    keyring = MemoryKeyring()
    secret_store = SecretStore(keyring, {})
    client = TestClient(create_app(data_dir=tmp_path, secret_store=secret_store))
    assert client.get("/api/v1/session").status_code == 200
    profile_id = "scoped-cloud"
    secret = "sk-origin-bound-never-return"

    created = client.put(
        f"/api/v1/model-profiles/{profile_id}",
        json={
            "name": "Scoped cloud",
            "provider": "openai",
            "base_url": "https://api.example.test/v1",
            "model": "model-a",
        },
    )
    keyed = client.put(
        f"/api/v1/model-profiles/{profile_id}/secret",
        headers={"If-Match": created.json()["etag"]},
        json={"api_key": secret},
    )
    assert created.status_code == 200 and keyed.status_code == 200
    assert secret not in created.text + keyed.text

    # Host casing, an explicit default port, and path/model edits preserve the
    # same credential-bearing origin.
    same_origin = client.put(
        f"/api/v1/model-profiles/{profile_id}",
        headers={"If-Match": keyed.json()["etag"]},
        json={
            "name": "Scoped cloud",
            "provider": "openai",
            "base_url": "https://API.EXAMPLE.TEST:443/v2/chat",
            "model": "model-b",
        },
    )
    assert same_origin.status_code == 200
    assert same_origin.json()["secret"] == {"configured": True, "source": "keyring"}
    assert secret_store.resolve(
        profile_id, provider="openai", base_url="https://api.example.test/another-path"
    ) == secret

    changed_origin = client.put(
        f"/api/v1/model-profiles/{profile_id}",
        headers={"If-Match": same_origin.json()["etag"]},
        json={
            "name": "Scoped cloud",
            "provider": "openai",
            "base_url": "https://other.example.test/v1",
            "model": "model-b",
        },
    )
    assert changed_origin.status_code == 200
    assert changed_origin.json()["secret"] == {"configured": False, "source": "none"}
    assert changed_origin.json()["ready"] is False
    assert secret_store.resolve(
        profile_id, provider="openai", base_url="https://other.example.test/v1"
    ) is None
    assert secret not in changed_origin.text

    rekeyed = client.put(
        f"/api/v1/model-profiles/{profile_id}/secret",
        headers={"If-Match": changed_origin.json()["etag"]},
        json={"api_key": secret},
    )
    changed_provider = client.put(
        f"/api/v1/model-profiles/{profile_id}",
        headers={"If-Match": rekeyed.json()["etag"]},
        json={
            "name": "Scoped cloud",
            "provider": "openai-compatible",
            "base_url": "https://other.example.test/v1",
            "model": "model-b",
        },
    )
    assert rekeyed.status_code == 200 and changed_provider.status_code == 200
    assert changed_provider.json()["secret"] == {"configured": False, "source": "none"}
    assert secret_store.resolve(
        profile_id, provider="openai_compatible", base_url="https://other.example.test/v1"
    ) is None
    assert secret not in rekeyed.text + changed_provider.text
    assert secret not in keyring.values.values()


def test_original_writing_migration_api_previews_backs_up_and_imports(tmp_path) -> None:
    client = local_client(tmp_path)
    export = {
        "format": "researchapp-research-diary-v1",
        "exportedAt": "2026-07-22T00:00:00Z",
        "entries": [{
            "id": "entry_2026_07_09",
            "date": "2026-07-09",
            "title": "2026-07-09 科研日记",
            "content": "# 原版 Markdown",
            "tags": [], "projectIds": [], "taskIds": [], "attachmentIds": [],
            "createdAt": "2026-07-09T00:00:00Z", "updatedAt": "2026-07-09T01:00:00Z",
        }],
        "projects": [{
            "id": "cBN", "name": "cBN", "description": "不可臆测绑定",
            "createdAt": "2026-07-01T00:00:00Z", "updatedAt": "2026-07-01T00:00:00Z",
        }],
        "tasks": [],
        "attachments": [],
        "settings": {},
    }
    preview = client.post(
        "/api/v1/migrations/research-diary-v1/preview", json={"export": export}
    )
    assert preview.status_code == 200
    assert preview.json()["writing_documents"] == 1

    imported = client.post(
        "/api/v1/migrations/research-diary-v1/import", json={"export": export}
    )
    assert imported.status_code == 200
    result = imported.json()
    assert result["documents_created"] == 1
    assert Path(result["pre_import_backup"]).is_file()
    document = client.get(
        f"/api/v1/documents/{result['document_mappings'][0]['document_id']}"
    ).json()
    assert document["content"] == "# 原版 Markdown"
    source_entry = client.get(
        f"/api/v1/entries/{result['document_mappings'][0]['source_entry_id']}"
    ).json()
    assert source_entry["workspace_id"] is None

    repeated = client.post(
        "/api/v1/migrations/research-diary-v1/import", json={"export": export}
    )
    assert repeated.status_code == 200
    assert repeated.json()["already_imported"] is True
