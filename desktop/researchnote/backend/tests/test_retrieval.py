from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.util import find_spec
import json
import math
from pathlib import Path
import sqlite3
from threading import Thread
from typing import Any

import httpx
import pytest

from backend.researchapp.providers import ProviderUnavailable
from backend.researchapp.retrieval import (
    HYBRID_RETRIEVAL_RELEASE_ENV,
    build_hybrid_retrieval_adapter,
    hybrid_retrieval_release_enabled,
    llama_index_capability,
    reciprocal_rank_fusion,
)
from backend.researchapp.vector_index import (
    LlamaIndexSimpleVectorBackend,
    LlamaIndexVectorIndex,
    OpenAICompatibleEmbeddingClient,
)


def module_installed(name: str) -> bool:
    try:
        return find_spec(name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def finder_with(*available: str):
    modules = set(available)
    return lambda name: object() if name in modules else None


ALL_LLAMA_INDEX_MODULES = finder_with(
    "llama_index.core",
)


class FakeVectorRetriever:
    def __init__(self, hits: list[dict[str, Any]] | None = None, *, error: Exception | None = None):
        self.hits = hits or []
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def retrieve(
        self,
        query: str,
        *,
        knowledge_base_ids: list[str] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        self.calls.append({
            "query": query,
            "knowledge_base_ids": knowledge_base_ids,
            "limit": limit,
        })
        if self.error is not None:
            raise self.error
        return [dict(item) for item in self.hits]


class DeterministicEmbeddingDouble:
    """Deterministic test double; never used by the production app factory."""

    def __init__(self, *, error: Exception | None = None):
        self.error = error
        self.calls: list[list[str]] = []

    def embed(self, texts, *, profile, api_key):
        self.calls.append(list(texts))
        if self.error:
            raise self.error
        return [
            [1.0, 0.0] if "second" in text or text == "alpha" else [0.0, 1.0]
            for text in texts
        ]


class PersistentVectorDouble:
    """JSON/cosine test double for persistence orchestration, not production."""

    def persist(self, path: Path, *, node_ids, texts, embeddings) -> None:
        path.write_text(json.dumps({
            "ids": list(node_ids),
            "embeddings": [list(vector) for vector in embeddings],
        }), encoding="utf-8")

    def query(self, path: Path, *, query_embedding, limit: int):
        payload = json.loads(path.read_text(encoding="utf-8"))
        query_norm = math.sqrt(sum(value * value for value in query_embedding))
        results = []
        for identifier, vector in zip(payload["ids"], payload["embeddings"], strict=True):
            norm = math.sqrt(sum(value * value for value in vector))
            score = sum(left * right for left, right in zip(query_embedding, vector, strict=True)) / (query_norm * norm)
            results.append((identifier, score))
        return sorted(results, key=lambda item: (-item[1], item[0]))[:limit]


def configured_profile(model: str = "test-embedding") -> dict[str, Any]:
    return {
        "id": "local-embedding",
        "provider": "ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "embedding_model": model,
        "api_key": "test-only-secret",
    }


def build_indexed_repository(repository):
    knowledge_base = repository.create_knowledge_base("hybrid fixture")
    for filename, text in (
        ("alpha.md", "alpha first evidence"),
        ("beta.md", "alpha second evidence"),
    ):
        repository.add_knowledge_source(
            knowledge_base["id"],
            filename=filename,
            media_type="text/markdown",
            data=text.encode(),
        )
    while parse_job := repository.claim_next_job({"knowledge_parse"}):
        parse_result = repository.execute_knowledge_parse_job(parse_job)
        repository.update_job(parse_job["id"], "completed", progress=1, result=parse_result)
    job = repository.build_knowledge_index(knowledge_base["id"])
    result = repository.execute_knowledge_index_job(job)
    repository.activate_index_version(knowledge_base["id"], result["index_version_id"])
    return knowledge_base


def test_llama_index_capability_requires_vector_core_only() -> None:
    capability = llama_index_capability(
        embedding_configured=True,
        module_finder=finder_with(),
    )
    assert capability["status"] == "not_installed"
    assert "llama-index-core" in capability["detail"]
    assert "BM25" in capability["name"]


def test_llama_index_capability_distinguishes_config_and_release_gate() -> None:
    finder = finder_with("llama_index.core")
    assert llama_index_capability(embedding_configured=False, module_finder=finder)["status"] == "needs_key"
    assert llama_index_capability(embedding_configured=True, module_finder=finder)["status"] == "disabled"
    assert "适配器" in llama_index_capability(
        embedding_configured=True,
        module_finder=finder,
    )["detail"]
    assert llama_index_capability(
        embedding_configured=True,
        release_enabled=True,
        module_finder=finder,
    )["status"] == "disabled"
    assert llama_index_capability(
        embedding_configured=True,
        release_enabled=True,
        adapter_available=True,
        module_finder=finder,
    )["status"] == "ready"


@pytest.mark.parametrize("value", ["0", "false", "FALSE", "no", "off"])
def test_hybrid_release_gate_is_default_on_and_can_be_explicitly_disabled(value: str) -> None:
    assert hybrid_retrieval_release_enabled({}) is True
    assert hybrid_retrieval_release_enabled({HYBRID_RETRIEVAL_RELEASE_ENV: ""}) is True
    assert hybrid_retrieval_release_enabled({HYBRID_RETRIEVAL_RELEASE_ENV: "enabled"}) is True
    assert hybrid_retrieval_release_enabled({HYBRID_RETRIEVAL_RELEASE_ENV: "1"}) is True
    assert hybrid_retrieval_release_enabled({HYBRID_RETRIEVAL_RELEASE_ENV: value}) is False


def test_explicit_diagnostic_disable_reports_disabled() -> None:
    finder = finder_with("llama_index.core")
    capability = llama_index_capability(
        embedding_configured=True,
        release_enabled=False,
        adapter_available=True,
        module_finder=finder,
    )
    assert capability["status"] == "disabled"
    assert HYBRID_RETRIEVAL_RELEASE_ENV in capability["detail"]


def test_reciprocal_rank_fusion_combines_overlap_and_is_deterministic() -> None:
    bm25 = [
        {"chunkId": "alpha", "text": "A", "score": 99},
        {"chunkId": "beta", "text": "B", "score": 10},
    ]
    vector = [
        {"chunkId": "beta", "text": "B vector", "score": 0.91},
        {"chunkId": "gamma", "text": "C", "score": 0.9},
    ]
    results = reciprocal_rank_fusion([bm25, vector], limit=3)
    assert [result["chunkId"] for result in results] == ["beta", "alpha", "gamma"]
    assert results[0]["text"] == "B"
    assert results[0]["fusion_ranks"] == {"0": 2, "1": 1}
    assert results[0]["fusion_score"] == pytest.approx(1 / 62 + 1 / 61)


def test_reciprocal_rank_fusion_rejects_unstable_inputs() -> None:
    with pytest.raises(ValueError, match="identity"):
        reciprocal_rank_fusion([[{"text": "missing id"}]])
    with pytest.raises(ValueError, match="limit"):
        reciprocal_rank_fusion([], limit=-1)
    with pytest.raises(ValueError, match="positive"):
        reciprocal_rank_fusion([], rank_constant=0)


def test_repository_hybrid_boundary_fuses_results_and_preserves_citation_anchors(repository) -> None:
    knowledge_base = build_indexed_repository(repository)
    baseline = repository.search_knowledge(
        "alpha",
        knowledge_base_ids=[knowledge_base["id"]],
        limit=5,
    )
    assert len(baseline) == 2
    promoted = dict(baseline[1])
    fake = FakeVectorRetriever([promoted])
    repository.retrieval_adapter = build_hybrid_retrieval_adapter(
        fake,
        embedding_configured=True,
        environment={HYBRID_RETRIEVAL_RELEASE_ENV: "1"},
        module_finder=ALL_LLAMA_INDEX_MODULES,
    )

    hybrid = repository.search_knowledge(
        "alpha",
        knowledge_base_ids=[knowledge_base["id"]],
        limit=5,
    )

    assert fake.calls == [{
        "query": "alpha",
        "knowledge_base_ids": [knowledge_base["id"]],
        "limit": 5,
    }]
    assert hybrid[0]["chunkId"] == promoted["chunkId"]
    assert hybrid[0]["fusion_ranks"] == {"0": 2, "1": 1}
    assert {
        key: hybrid[0][key]
        for key in ("sourceId", "sourceVersionId", "page", "chunkId", "quoteHash")
    } == {
        key: promoted[key]
        for key in ("sourceId", "sourceVersionId", "page", "chunkId", "quoteHash")
    }
    assert repository.retrieval_adapter.capability()["status"] == "ready"
    assert repository.retrieval_adapter.capability()["degraded"] is False


def test_vector_failure_and_invalid_citation_results_fall_back_to_bm25(repository) -> None:
    knowledge_base = build_indexed_repository(repository)
    baseline = repository.search_knowledge(
        "alpha", knowledge_base_ids=[knowledge_base["id"]], limit=5
    )
    for fake in (
        FakeVectorRetriever(error=RuntimeError("vector store unavailable")),
        FakeVectorRetriever([{"chunkId": "orphan", "text": "missing source anchor"}]),
    ):
        repository.retrieval_adapter = build_hybrid_retrieval_adapter(
            fake,
            embedding_configured=True,
            environment={HYBRID_RETRIEVAL_RELEASE_ENV: "true"},
            module_finder=ALL_LLAMA_INDEX_MODULES,
        )
        assert repository.search_knowledge(
            "alpha", knowledge_base_ids=[knowledge_base["id"]], limit=5
        ) == baseline
        capability = repository.retrieval_adapter.capability()
        assert capability["status"] == "ready"
        assert capability["degraded"] is True
        assert "降级" in capability["detail"]


def test_adapter_requires_embedding_and_honors_explicit_diagnostic_disable(repository) -> None:
    knowledge_base = build_indexed_repository(repository)
    baseline = repository.search_knowledge(
        "alpha", knowledge_base_ids=[knowledge_base["id"]], limit=5
    )
    embedding_ready = False
    fake = FakeVectorRetriever([dict(baseline[0])])
    repository.retrieval_adapter = build_hybrid_retrieval_adapter(
        fake,
        embedding_configured=lambda: embedding_ready,
        environment={HYBRID_RETRIEVAL_RELEASE_ENV: "1"},
        module_finder=ALL_LLAMA_INDEX_MODULES,
    )
    assert repository.search_knowledge("alpha", limit=5) == baseline
    assert fake.calls == []
    assert repository.retrieval_adapter.capability()["status"] == "needs_key"

    embedding_ready = True
    repository.retrieval_adapter = build_hybrid_retrieval_adapter(
        fake,
        embedding_configured=lambda: embedding_ready,
        environment={HYBRID_RETRIEVAL_RELEASE_ENV: "off"},
        module_finder=ALL_LLAMA_INDEX_MODULES,
    )
    assert repository.search_knowledge("alpha", limit=5) == baseline
    assert fake.calls == []
    assert repository.retrieval_adapter.capability()["status"] == "disabled"

    repository.retrieval_adapter = build_hybrid_retrieval_adapter(
        fake,
        embedding_configured=lambda: embedding_ready,
        environment={},
        module_finder=ALL_LLAMA_INDEX_MODULES,
    )
    hybrid = repository.search_knowledge("alpha", limit=5)
    assert fake.calls
    assert hybrid[0]["fusion_ranks"] == {"0": 1, "1": 1}
    assert repository.retrieval_adapter.capability()["status"] == "ready"


def test_persistent_vector_version_build_activation_and_hybrid_search(repository, tmp_path: Path) -> None:
    embedding = DeterministicEmbeddingDouble()
    backend = PersistentVectorDouble()
    vector_index = LlamaIndexVectorIndex(
        repository.database,
        tmp_path / "vector-indexes",
        configured_profile,
        embedding_client=embedding,
        backend=backend,
    )
    repository.vector_index = vector_index
    repository.retrieval_adapter = build_hybrid_retrieval_adapter(
        vector_index,
        embedding_configured=vector_index.embedding_configured,
        environment={HYBRID_RETRIEVAL_RELEASE_ENV: "1"},
        module_finder=ALL_LLAMA_INDEX_MODULES,
    )
    knowledge_base = repository.create_knowledge_base("persistent hybrid")
    for filename, text in (
        ("first.md", "alpha first evidence"),
        ("second.md", "alpha second evidence"),
    ):
        repository.add_knowledge_source(
            knowledge_base["id"], filename=filename, media_type="text/markdown", data=text.encode()
        )
    while parse_job := repository.claim_next_job({"knowledge_parse"}):
        repository.execute_knowledge_parse_job(parse_job)
    job = repository.build_knowledge_index(knowledge_base["id"], "llama_index")
    result = repository.execute_knowledge_index_job(job)
    version_id = result["index_version_id"]

    artifact = tmp_path / "vector-indexes" / version_id
    manifest = json.loads((artifact / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["format"] == "researchapp-llama-index-vector-v1"
    assert manifest["chunkCount"] == 2
    assert manifest["profile"]["embeddingModel"] == "test-embedding"
    assert "api_key" not in json.dumps(manifest)
    assert "test-only-secret" not in json.dumps(manifest)
    assert vector_index.is_ready(version_id)

    repository.activate_index_version(knowledge_base["id"], version_id)
    hits = repository.search_knowledge("alpha", knowledge_base_ids=[knowledge_base["id"]], limit=5)
    promoted = next(hit for hit in hits if hit["filename"] == "second.md")
    assert promoted["fusion_ranks"] == {"0": 2, "1": 1}
    assert all(hit["sourceVersionId"] and hit["chunkId"] and hit["quoteHash"] for hit in hits)
    assert embedding.calls[-1] == ["alpha"]


def test_failed_vector_build_keeps_active_bm25_and_removes_new_artifact(repository, tmp_path: Path) -> None:
    knowledge_base = build_indexed_repository(repository)
    active_before = repository.get_knowledge_base(knowledge_base["id"])["activeIndexVersionId"]
    vector_index = LlamaIndexVectorIndex(
        repository.database,
        tmp_path / "vector-indexes",
        configured_profile,
        embedding_client=DeterministicEmbeddingDouble(error=RuntimeError("endpoint offline")),
        backend=PersistentVectorDouble(),
    )
    repository.vector_index = vector_index
    repository.retrieval_adapter = build_hybrid_retrieval_adapter(
        vector_index,
        embedding_configured=True,
        environment={HYBRID_RETRIEVAL_RELEASE_ENV: "1"},
        module_finder=ALL_LLAMA_INDEX_MODULES,
    )
    job = repository.build_knowledge_index(knowledge_base["id"], "hybrid_bm25")
    version_id = job["payload"]["index_version_id"]
    with pytest.raises(RuntimeError, match="endpoint offline"):
        repository.execute_knowledge_index_job(job)

    assert repository.get_knowledge_base(knowledge_base["id"])["activeIndexVersionId"] == active_before
    failed = next(item for item in repository.list_index_versions(knowledge_base["id"]) if item["id"] == version_id)
    assert failed["status"] == "failed"
    assert not (tmp_path / "vector-indexes" / version_id).exists()
    assert repository.search_knowledge("alpha", knowledge_base_ids=[knowledge_base["id"]])


def test_profile_drift_and_corrupt_artifacts_fail_closed_to_bm25(repository, tmp_path: Path) -> None:
    profile = configured_profile()
    vector_index = LlamaIndexVectorIndex(
        repository.database,
        tmp_path / "vector-indexes",
        lambda: profile,
        embedding_client=DeterministicEmbeddingDouble(),
        backend=PersistentVectorDouble(),
    )
    repository.vector_index = vector_index
    repository.retrieval_adapter = build_hybrid_retrieval_adapter(
        vector_index,
        embedding_configured=True,
        environment={HYBRID_RETRIEVAL_RELEASE_ENV: "1"},
        module_finder=ALL_LLAMA_INDEX_MODULES,
    )
    knowledge_base = repository.create_knowledge_base("drift")
    repository.add_knowledge_source(
        knowledge_base["id"], filename="source.md", media_type="text/markdown", data=b"alpha evidence"
    )
    parse_job = repository.claim_next_job({"knowledge_parse"})
    assert parse_job
    repository.execute_knowledge_parse_job(parse_job)
    job = repository.build_knowledge_index(knowledge_base["id"], "hybrid_bm25")
    result = repository.execute_knowledge_index_job(job)
    version_id = result["index_version_id"]
    repository.activate_index_version(knowledge_base["id"], version_id)

    with repository.database.connect() as connection:
        row = connection.execute(
            "SELECT c.*,s.filename FROM knowledge_chunks c JOIN knowledge_sources s ON s.id=c.source_id WHERE c.index_version_id=?",
            (version_id,),
        ).fetchone()
    expected_bm25 = [{
        "id": row["id"], "sourceId": row["source_id"], "sourceVersionId": row["source_version_id"],
        "filename": row["filename"], "text": row["text"], "page": row["page"],
        "chunkId": row["id"], "quoteHash": row["text_hash"],
    }]
    profile["embedding_model"] = "changed-model"
    actual = repository.search_knowledge("alpha", knowledge_base_ids=[knowledge_base["id"]])
    assert [{key: hit[key] for key in expected_bm25[0]} for hit in actual] == expected_bm25
    assert repository.retrieval_adapter.capability()["degraded"] is True

    profile["embedding_model"] = "test-embedding"
    (tmp_path / "vector-indexes" / version_id / "vector_store.json").write_text("corrupt", encoding="utf-8")
    assert repository.search_knowledge("alpha", knowledge_base_ids=[knowledge_base["id"]])
    assert repository.retrieval_adapter.capability()["degraded"] is True


def test_hybrid_activation_refuses_missing_vector_artifact(repository, tmp_path: Path) -> None:
    vector_index = LlamaIndexVectorIndex(
        repository.database,
        tmp_path / "vector-indexes",
        configured_profile,
        embedding_client=DeterministicEmbeddingDouble(),
        backend=PersistentVectorDouble(),
    )
    repository.vector_index = vector_index
    repository.retrieval_adapter = build_hybrid_retrieval_adapter(
        vector_index,
        embedding_configured=True,
        environment={HYBRID_RETRIEVAL_RELEASE_ENV: "1"},
        module_finder=ALL_LLAMA_INDEX_MODULES,
    )
    knowledge_base = repository.create_knowledge_base("activation integrity")
    repository.add_knowledge_source(
        knowledge_base["id"], filename="source.md", media_type="text/markdown", data=b"alpha evidence"
    )
    parse_job = repository.claim_next_job({"knowledge_parse"})
    assert parse_job
    repository.execute_knowledge_parse_job(parse_job)
    job = repository.build_knowledge_index(knowledge_base["id"], "hybrid_bm25")
    result = repository.execute_knowledge_index_job(job)
    vector_index.discard(result["index_version_id"])
    with pytest.raises(Exception, match="vector_index_artifact_unavailable"):
        repository.activate_index_version(knowledge_base["id"], result["index_version_id"])


def test_openai_compatible_embedding_client_batches_and_orders() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"data": [
            {"index": 1, "embedding": [0.0, 1.0]},
            {"index": 0, "embedding": [1.0, 0.0]},
        ]})

    client = OpenAICompatibleEmbeddingClient(
        batch_size=2,
        transport=httpx.MockTransport(handler),
    )
    vectors = client.embed(
        ["one", "two"],
        profile={
            "provider": "openai_compatible", "base_url": "https://api.example.test/v1",
            "embedding_model": "embedding-model",
        },
        api_key="write-only-secret",
    )
    assert vectors == [[1.0, 0.0], [0.0, 1.0]]
    assert calls[0].url == "https://api.example.test/v1/embeddings"
    assert calls[0].headers["Authorization"] == "Bearer write-only-secret"
    assert json.loads(calls[0].content) == {
        "model": "embedding-model",
        "input": ["one", "two"],
    }


@pytest.mark.parametrize("data", [
    [{"index": 0, "embedding": [1.0, 0.0]}],
    [{"index": 0, "embedding": [1.0, 0.0]}, {"index": 0, "embedding": [0.0, 1.0]}],
    [{"index": 0, "embedding": [1.0]}, {"index": 1, "embedding": [0.0, 1.0]}],
    [{"embedding": [1.0, 0.0]}, {"index": 1, "embedding": [0.0, 1.0]}],
])
def test_embedding_response_rejects_bad_count_indexes_and_dimensions(data) -> None:
    with pytest.raises(Exception):
        OpenAICompatibleEmbeddingClient(
            transport=httpx.MockTransport(
                lambda _request: httpx.Response(200, json={"data": data})
            )
        ).embed(
            ["one", "two"],
            profile={
                "provider": "ollama", "base_url": "http://127.0.0.1:11434/v1",
                "embedding_model": "embedding-model",
            },
            api_key=None,
        )


def test_embedding_rejects_unsafe_legacy_url_and_degrades_configuration(
    repository,
    tmp_path: Path,
) -> None:
    calls: list[httpx.Request] = []
    unsafe_profile = {
        **configured_profile(),
        "base_url": "http://127.0.0.1:11434/v1?api_key=legacy-query-secret",
    }

    client = OpenAICompatibleEmbeddingClient(
        transport=httpx.MockTransport(
            lambda request: calls.append(request) or httpx.Response(500)
        )
    )
    with pytest.raises(ProviderUnavailable) as raised:
        client.embed(["alpha"], profile=unsafe_profile, api_key=None)
    assert raised.value.code == "embedding_invalid_configuration"
    assert calls == []

    vector_index = LlamaIndexVectorIndex(
        repository.database,
        tmp_path / "unsafe-vector-index",
        lambda: unsafe_profile,
        embedding_client=client,
        backend=PersistentVectorDouble(),
    )
    assert vector_index.embedding_configured() is False


def test_embedding_refuses_3xx_without_following_location() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/redirected"):
            return httpx.Response(200, json={
                "data": [{"index": 0, "embedding": [1.0, 0.0]}],
            })
        return httpx.Response(302, headers={"location": "/redirected"})

    client = OpenAICompatibleEmbeddingClient(
        timeout=600,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(ProviderUnavailable) as raised:
        client.embed(
            ["alpha"],
            profile={
                "provider": "openai_compatible",
                "base_url": "https://api.example.test/v1",
                "embedding_model": "embedding-model",
            },
            api_key="write-only-secret",
        )

    assert raised.value.code == "embedding_redirect_refused"
    assert client.timeout == 60.0
    assert len(requests) == 1


def test_database_commit_failure_discards_published_vector_artifact(repository, tmp_path: Path, monkeypatch) -> None:
    vector_index = LlamaIndexVectorIndex(
        repository.database,
        tmp_path / "vector-indexes",
        configured_profile,
        embedding_client=DeterministicEmbeddingDouble(),
        backend=PersistentVectorDouble(),
    )
    repository.vector_index = vector_index
    repository.retrieval_adapter = build_hybrid_retrieval_adapter(
        vector_index,
        embedding_configured=True,
        environment={HYBRID_RETRIEVAL_RELEASE_ENV: "1"},
        module_finder=ALL_LLAMA_INDEX_MODULES,
    )
    knowledge_base = repository.create_knowledge_base("commit failure")
    repository.add_knowledge_source(
        knowledge_base["id"], filename="source.md", media_type="text/markdown", data=b"alpha evidence"
    )
    parse_job = repository.claim_next_job({"knowledge_parse"})
    assert parse_job
    repository.execute_knowledge_parse_job(parse_job)
    job = repository.build_knowledge_index(knowledge_base["id"], "hybrid_bm25")
    version_id = job["payload"]["index_version_id"]
    original_transaction = repository.database.transaction
    calls = 0

    @contextmanager
    def fail_once(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise sqlite3.OperationalError("injected commit boundary failure")
        with original_transaction(*args, **kwargs) as connection:
            yield connection

    monkeypatch.setattr(repository.database, "transaction", fail_once)
    with pytest.raises(sqlite3.OperationalError, match="injected commit"):
        repository.execute_knowledge_index_job(job)
    assert not (tmp_path / "vector-indexes" / version_id).exists()
    failed = next(item for item in repository.list_index_versions(knowledge_base["id"]) if item["id"] == version_id)
    assert failed["status"] == "failed"


def test_crash_after_vector_publish_replays_with_identical_chunk_ids(repository, tmp_path: Path, monkeypatch) -> None:
    embedding = DeterministicEmbeddingDouble()
    vector_index = LlamaIndexVectorIndex(
        repository.database,
        tmp_path / "vector-indexes",
        configured_profile,
        embedding_client=embedding,
        backend=PersistentVectorDouble(),
    )
    repository.vector_index = vector_index
    repository.retrieval_adapter = build_hybrid_retrieval_adapter(
        vector_index,
        embedding_configured=True,
        environment={HYBRID_RETRIEVAL_RELEASE_ENV: "1"},
        module_finder=ALL_LLAMA_INDEX_MODULES,
    )
    knowledge_base = repository.create_knowledge_base("crash recovery")
    repository.add_knowledge_source(
        knowledge_base["id"], filename="source.md", media_type="text/markdown", data=b"alpha evidence"
    )
    parse_job = repository.claim_next_job({"knowledge_parse"})
    assert parse_job
    repository.execute_knowledge_parse_job(parse_job)
    job = repository.build_knowledge_index(knowledge_base["id"], "hybrid_bm25")
    version_id = job["payload"]["index_version_id"]
    original_transaction = repository.database.transaction

    @contextmanager
    def crash_before_sqlite_commit(*args, **kwargs):
        raise SystemExit("simulated process crash")
        yield  # pragma: no cover - makes this a context manager generator

    monkeypatch.setattr(repository.database, "transaction", crash_before_sqlite_commit)
    with pytest.raises(SystemExit, match="simulated process crash"):
        repository.execute_knowledge_index_job(job)
    artifact = tmp_path / "vector-indexes" / version_id
    assert artifact.is_dir()
    manifest_before = (artifact / "manifest.json").read_bytes()
    assert len(embedding.calls) == 1
    with repository.database.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM knowledge_chunks WHERE index_version_id=?", (version_id,)
        ).fetchone()[0] == 0

    monkeypatch.setattr(repository.database, "transaction", original_transaction)
    recovered = repository.execute_knowledge_index_job(job)
    assert recovered["chunk_count"] == 1
    assert (artifact / "manifest.json").read_bytes() == manifest_before
    # Existing immutable artifact is reused; replay does not call the endpoint.
    assert len(embedding.calls) == 1
    with repository.database.connect() as connection:
        chunk_ids = [row[0] for row in connection.execute(
            "SELECT id FROM knowledge_chunks WHERE index_version_id=?", (version_id,)
        ).fetchall()]
    persisted = json.loads((artifact / "vector_store.json").read_text(encoding="utf-8"))
    assert chunk_ids == persisted["ids"]


@pytest.mark.skipif(not module_installed("llama_index.core"), reason="retrieval extra is not installed")
def test_real_llama_index_backend_persists_and_queries(tmp_path: Path) -> None:
    backend = LlamaIndexSimpleVectorBackend()
    artifact = tmp_path / "llama-vector.json"
    backend.persist(
        artifact,
        node_ids=["alpha", "beta"],
        texts=["alpha evidence", "beta evidence"],
        embeddings=[[1.0, 0.0], [0.0, 1.0]],
    )
    assert artifact.is_file() and artifact.stat().st_size > 0
    results = backend.query(artifact, query_embedding=[0.9, 0.1], limit=2)
    assert [identifier for identifier, _ in results] == ["alpha", "beta"]
    assert results[0][1] > results[1][1]


@pytest.mark.skipif(not module_installed("llama_index.core"), reason="retrieval extra is not installed")
def test_loopback_embedding_http_and_real_llama_index_round_trip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[dict[str, Any]] = []

    class EmbeddingHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - stdlib handler contract
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length))
            requests.append({
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "payload": payload,
            })
            vectors = [[1.0, 0.0], [0.0, 1.0]]
            data = [
                {"index": index, "embedding": vector}
                for index, vector in reversed(list(enumerate(vectors)))
            ]
            encoded = json.dumps({"data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), EmbeddingHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        host, port = server.server_address
        client = OpenAICompatibleEmbeddingClient(timeout=2)
        embeddings = client.embed(
            ["alpha evidence", "beta evidence"],
            profile={
                "provider": "ollama",
                "base_url": f"http://{host}:{port}/v1",
                "embedding_model": "loopback-test-model",
            },
            api_key=None,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    assert embeddings == [[1.0, 0.0], [0.0, 1.0]]
    assert requests == [{
        "path": "/v1/embeddings",
        "authorization": None,
        "payload": {
            "model": "loopback-test-model",
            "input": ["alpha evidence", "beta evidence"],
        },
    }]

    artifact = tmp_path / "loopback-vector.json"
    backend = LlamaIndexSimpleVectorBackend()
    backend.persist(
        artifact,
        node_ids=["alpha", "beta"],
        texts=["alpha evidence", "beta evidence"],
        embeddings=embeddings,
    )
    results = backend.query(artifact, query_embedding=[0.95, 0.05], limit=2)
    assert [identifier for identifier, _score in results] == ["alpha", "beta"]


@pytest.mark.skipif(module_installed("llama_index.core"), reason="retrieval extra is installed")
def test_real_llama_index_backend_reports_missing_optional_runtime(tmp_path: Path) -> None:
    backend = LlamaIndexSimpleVectorBackend()
    with pytest.raises(RuntimeError, match=r"install researchapp-workbench\[retrieval\]"):
        backend.persist(
            tmp_path / "index.json",
            node_ids=["chunk"],
            texts=["evidence"],
            embeddings=[[1.0, 0.0]],
        )
