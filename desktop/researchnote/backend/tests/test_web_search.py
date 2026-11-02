from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app
from backend.researchapp.providers import ProviderResult
from backend.researchapp.secrets import SecretStore
from backend.researchapp.web_search import (
    WebSearchProbeResult,
    WebSearchResult,
    validate_web_search_config,
)


class MemoryKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


class RecordingTextProvider:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def generate(self, **request) -> ProviderResult:
        self.calls.append(request)
        return ProviderResult(text="带外部证据的改写", trace=["provider:test"])


class RecordingWebSearch:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def search(self, **request) -> list[WebSearchResult]:
        self.calls.append(request)
        return [WebSearchResult(
            title="可核对的外部资料",
            url="https://example.org/research/evidence",
            content="外部资料显示该结论需要限定实验条件。",
        )]

    def probe(self, **request) -> WebSearchProbeResult:
        self.calls.append({"probe": True, **request})
        return WebSearchProbeResult(
            status="ready",
            reachable=True,
            checked_at="2026-07-30T12:00:00.000Z",
            latency_ms=4,
            detail="Web search endpoint is ready.",
        )


def test_web_search_configuration_probe_and_ai_citation(tmp_path: Path) -> None:
    text_provider = RecordingTextProvider()
    web_provider = RecordingWebSearch()
    client = TestClient(create_app(
        data_dir=tmp_path,
        secret_store=SecretStore(MemoryKeyring(), {}),
        provider_adapter=text_provider,
        web_search_adapter=web_provider,
        start_worker=False,
    ))
    assert client.get("/api/v1/session").status_code == 200

    default = client.get("/api/v1/web-search/config")
    assert default.status_code == 200
    assert default.json()["status"] == "disabled"
    assert default.json()["secret"]["configured"] is False
    assert client.put(
        "/api/v1/web-search/config",
        json={"provider": "tavily", "baseUrl": "https://api.tavily.com", "enabled": True},
    ).json()["error"] == "if_match_required"

    configured = client.put(
        "/api/v1/web-search/config",
        headers={"If-Match": default.headers["etag"]},
        json={"provider": "tavily", "baseUrl": "https://api.tavily.com", "enabled": True},
    )
    assert configured.status_code == 200
    assert configured.json()["status"] == "needs_key"
    secret = "tvly-test-secret-never-return"
    keyed = client.put(
        "/api/v1/web-search/secret",
        headers={"If-Match": configured.headers["etag"]},
        json={"apiKey": secret},
    )
    assert keyed.status_code == 200
    assert keyed.json()["status"] == "configured"
    assert secret not in keyed.text

    probed = client.post(
        "/api/v1/web-search/probe",
        headers={"If-Match": keyed.headers["etag"]},
        json={},
    )
    assert probed.status_code == 200
    assert probed.json()["ready"] is True
    web_capability = next(
        item for item in client.get("/api/v1/capabilities").json()["capabilities"]
        if item["id"] == "web"
    )
    assert web_capability["status"] == "ready"

    local_profile = client.put("/api/v1/model-profiles/local-web-test", json={
        "name": "Local test",
        "provider": "ollama",
        "baseUrl": "http://127.0.0.1:11434/v1",
        "model": "test-model",
        "enabled": True,
    })
    assert local_profile.status_code == 200
    document = client.post(
        "/api/v1/documents",
        json={"title": "外部检索测试", "content": "需要补充限定条件。"},
    ).json()
    queued = client.post("/api/v1/ai-edits", json={
        "documentId": document["id"],
        "baseRevisionId": document["revisionId"],
        "baseHash": document["contentHash"],
        "selection": {"from": 0, "to": 9, "text": "需要补充限定条件。"},
        "mode": "expand",
        "instruction": "核对外部证据",
        "knowledgeBaseIds": [],
        "useWeb": True,
        "modelProfileId": "local-web-test",
    })
    assert queued.status_code == 202
    client.app.state.job_worker.run_until_idle(timeout=5)
    job = client.get(f"/api/v1/jobs/{queued.json()['id']}").json()
    assert job["status"] == "completed"
    proposal = client.get(f"/api/v1/ai-edits/{job['resultId']}").json()
    web_citation = next(item for item in proposal["citations"] if item.get("externalUrl"))
    assert web_citation["externalUrl"] == "https://example.org/research/evidence"
    assert len(web_citation["anchor"]["quoteHash"]) == 64
    assert text_provider.calls[-1]["context"][-1]["anchors"][0] == web_citation["anchor"]
    assert web_provider.calls[-1]["query"] == "核对外部证据"
    assert web_provider.calls[-1]["api_key"] == secret
    assert secret not in client.get(f"/api/v1/jobs/{queued.json()['id']}").text
    assert secret.encode() not in (tmp_path / "researchapp.sqlite3").read_bytes()


@pytest.mark.parametrize(
    ("provider", "base_url"),
    [
        ("tavily", "https://example.org"),
        ("searxng", "https://search.example.org"),
        ("searxng", "http://192.168.1.2:8080"),
        ("searxng", "file:///tmp/search"),
    ],
)
def test_web_search_rejects_unapproved_endpoints(provider: str, base_url: str) -> None:
    with pytest.raises(Exception, match="Tavily|SearXNG|base URL"):
        validate_web_search_config(provider, base_url)


def test_web_search_accepts_fixed_tavily_and_loopback_searxng() -> None:
    assert validate_web_search_config(
        "tavily", "https://api.tavily.com/"
    ) == ("tavily", "https://api.tavily.com")
    assert validate_web_search_config(
        "searxng", "http://127.0.0.1:8080/"
    ) == ("searxng", "http://127.0.0.1:8080")
