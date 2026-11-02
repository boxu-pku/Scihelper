from __future__ import annotations

import json

import httpx
import pytest

from backend.researchapp.providers import OpenAICompatibleProvider, ProviderUnavailable


def profile(**changes):
    value = {
        "id": "probe-profile",
        "name": "Probe profile",
        "provider": "openai_compatible",
        "base_url": "https://models.example.test/v1",
        "model": "chat-model",
        "embedding_model": "embed-model",
        "enabled": True,
    }
    value.update(changes)
    return value


def test_probe_uses_read_only_model_catalogue_and_never_returns_secret() -> None:
    secret = "probe-secret-must-never-leak"
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "GET"
        assert request.url == "https://models.example.test/v1/models"
        assert request.headers["authorization"] == f"Bearer {secret}"
        return httpx.Response(200, json={
            "data": [{"id": "chat-model"}, {"id": "embed-model"}],
        })

    provider = OpenAICompatibleProvider(
        probe_timeout=0.5,
        probe_transport=httpx.MockTransport(handler),
    )
    result = provider.probe(profile=profile(), api_key=secret)

    assert result.status == "ready"
    assert result.reachable is True
    assert result.chat_status == "ready"
    assert result.embedding_status == "ready"
    assert len(requests) == 1
    assert secret not in json.dumps(result.as_dict())
    assert "models.example.test" not in json.dumps(result.as_dict())


def test_probe_sanitizes_network_exceptions_and_refuses_redirects() -> None:
    secret = "exception-secret-must-never-leak"

    def unavailable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"could not connect with {secret}", request=request)

    failed = OpenAICompatibleProvider(
        probe_transport=httpx.MockTransport(unavailable)
    ).probe(profile=profile(), api_key=secret)
    assert failed.status == "unreachable"
    assert failed.reachable is False
    assert secret not in json.dumps(failed.as_dict())

    redirected = OpenAICompatibleProvider(
        probe_transport=httpx.MockTransport(
            lambda _request: httpx.Response(307, headers={"location": "https://other.test/models"})
        )
    ).probe(profile=profile(), api_key=secret)
    assert redirected.status == "unreachable"
    assert redirected.chat_status == "redirect_refused"
    assert redirected.http_status == 307
    assert secret not in json.dumps(redirected.as_dict())


def test_probe_reports_configuration_authentication_and_model_availability() -> None:
    disabled = OpenAICompatibleProvider().probe(
        profile=profile(enabled=False), api_key=None
    )
    assert disabled.status == "disabled"
    assert disabled.latency_ms >= 0

    keyless = OpenAICompatibleProvider().probe(profile=profile(), api_key=None)
    assert keyless.status == "needs_key"

    authentication_failed = OpenAICompatibleProvider(
        probe_transport=httpx.MockTransport(lambda _request: httpx.Response(401))
    ).probe(profile=profile(), api_key="wrong-key")
    assert authentication_failed.status == "authentication_failed"
    assert authentication_failed.reachable is True

    missing = OpenAICompatibleProvider(
        probe_transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json={"models": [{"name": "another-model"}]})
        )
    ).probe(profile=profile(), api_key="key")
    assert missing.status == "model_missing"
    assert missing.chat_status == "model_missing"
    assert missing.embedding_status == "model_missing"


def test_generation_failure_does_not_reflect_exception_or_authorization() -> None:
    secret = "generation-secret-must-never-leak"

    def fail(_request: httpx.Request) -> httpx.Response:
        raise RuntimeError(f"third-party exception retained Bearer {secret}")

    with pytest.raises(ProviderUnavailable) as raised:
        OpenAICompatibleProvider(
            transport=httpx.MockTransport(fail)
        ).generate(
            operation="test",
            prompt="bounded prompt",
            profile=profile(),
            api_key=secret,
        )
    assert secret not in str(raised.value)
    assert "Bearer" not in str(raised.value)
    assert str(raised.value) == "model provider request failed: RuntimeError"


@pytest.mark.parametrize("unsafe_url", [
    "https://models.example.test/v1?api_key=query-secret-must-not-leak",
    "https://models.example.test/v1#credential-fragment",
    "https://user:password@models.example.test/v1",
    "https://@models.example.test/v1",
])
def test_legacy_unsafe_provider_urls_never_reach_network(unsafe_url: str) -> None:
    calls: list[httpx.Request] = []

    def network_must_not_run(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise AssertionError("unsafe provider URL reached the network")

    transport = httpx.MockTransport(network_must_not_run)
    provider = OpenAICompatibleProvider(
        transport=transport,
        probe_transport=transport,
    )
    unsafe_profile = profile(base_url=unsafe_url)

    diagnosed = provider.probe(profile=unsafe_profile, api_key="secret")
    assert diagnosed.status == "invalid_configuration"
    assert diagnosed.configured is False
    assert diagnosed.reachable is False
    assert "query-secret-must-not-leak" not in json.dumps(diagnosed.as_dict())

    with pytest.raises(ProviderUnavailable) as raised:
        provider.generate(
            operation="test",
            prompt="bounded prompt",
            profile=unsafe_profile,
            api_key="secret",
        )
    assert raised.value.code == "provider_invalid_configuration"
    assert calls == []


def test_generation_uses_bounded_non_redirecting_local_client_without_env_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_options: list[dict] = []
    requests: list[httpx.Request] = []
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "local result"}}],
        })

    def recording_client(*args, **kwargs):
        client_options.append(dict(kwargs))
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", recording_client)
    provider = OpenAICompatibleProvider(
        timeout=600,
        transport=httpx.MockTransport(handler),
    )
    result = provider.generate(
        operation="test",
        prompt="bounded prompt",
        profile=profile(
            provider="ollama",
            base_url="http://127.0.0.1:11434/v1",
        ),
        api_key=None,
    )

    assert result.text == "local result"
    assert len(requests) == 1
    assert provider.timeout == 60.0
    assert len(client_options) == 1
    assert client_options[0]["timeout"] == 60.0
    assert client_options[0]["follow_redirects"] is False
    assert client_options[0]["trust_env"] is False
    assert isinstance(client_options[0]["transport"], httpx.MockTransport)


def test_generation_refuses_3xx_without_following_location() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/redirected"):
            return httpx.Response(200, json={
                "choices": [{"message": {"content": "must not be reached"}}],
            })
        return httpx.Response(307, headers={"location": "/redirected"})

    provider = OpenAICompatibleProvider(transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderUnavailable) as raised:
        provider.generate(
            operation="test",
            prompt="bounded prompt",
            profile=profile(),
            api_key="secret",
        )

    assert raised.value.code == "provider_redirect_refused"
    assert len(requests) == 1
