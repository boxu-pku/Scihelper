"""Explicit, bounded Web-search adapters for AI writing context."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import ipaddress
import json
from time import monotonic
from typing import Any, Protocol
from urllib.parse import urlsplit

from .errors import ValidationFailure
from .providers import ProviderUnavailable


WEB_SEARCH_PROFILE_ID = "web-search"
TAVILY_BASE_URL = "https://api.tavily.com"
SUPPORTED_WEB_SEARCH_PROVIDERS = {"tavily", "searxng"}


@dataclass(frozen=True)
class WebSearchResult:
    title: str
    url: str
    content: str


@dataclass(frozen=True)
class WebSearchProbeResult:
    status: str
    reachable: bool
    checked_at: str
    latency_ms: int
    detail: str
    http_status: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reachable": self.reachable,
            "checked_at": self.checked_at,
            "latency_ms": self.latency_ms,
            "detail": self.detail,
            **({"http_status": self.http_status} if self.http_status is not None else {}),
        }


class WebSearchProvider(Protocol):
    def search(
        self,
        *,
        query: str,
        config: dict[str, Any],
        api_key: str | None,
        limit: int = 5,
    ) -> list[WebSearchResult]: ...

    def probe(
        self,
        *,
        config: dict[str, Any],
        api_key: str | None,
    ) -> WebSearchProbeResult: ...


def validate_web_search_config(provider: str, base_url: str) -> tuple[str, str]:
    provider_name = provider.strip().lower().replace("-", "_")
    if provider_name not in SUPPORTED_WEB_SEARCH_PROVIDERS:
        raise ValidationFailure("unsupported Web search provider")
    normalized_url = base_url.strip().rstrip("/")
    parsed = urlsplit(normalized_url)
    try:
        hostname = parsed.hostname
        parsed.port
    except ValueError as error:
        raise ValidationFailure("Web search base URL is invalid") from error
    if (
        not normalized_url
        or not hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValidationFailure("Web search base URL is invalid")
    if provider_name == "tavily":
        if normalized_url != TAVILY_BASE_URL:
            raise ValidationFailure("Tavily must use its fixed HTTPS API origin")
        return provider_name, normalized_url
    if parsed.scheme not in {"http", "https"}:
        raise ValidationFailure("SearXNG must use HTTP or HTTPS")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None
    loopback = hostname.lower() == "localhost" or bool(address and address.is_loopback)
    if not loopback:
        raise ValidationFailure("SearXNG is limited to a loopback endpoint in this release")
    return provider_name, normalized_url


def web_result_anchor(result: WebSearchResult) -> dict[str, str]:
    content_digest = hashlib.sha256(result.content.encode("utf-8")).hexdigest()
    return {
        "sourceId": result.url,
        "sourceVersionId": f"web-{content_digest}",
        "chunkId": "search-result",
        "quoteHash": content_digest,
    }


class HttpWebSearchProvider:
    """Tavily cloud search and loopback SearXNG without automatic redirects."""

    def __init__(self, *, timeout_seconds: float = 8.0):
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _sanitize_result(item: Any) -> WebSearchResult | None:
        if not isinstance(item, dict):
            return None
        title = str(item.get("title") or "").strip()[:500]
        url = str(item.get("url") or "").strip()
        content = str(item.get("content") or item.get("snippet") or "").strip()[:4000]
        parsed = urlsplit(url)
        if (
            not title
            or not content
            or parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            return None
        return WebSearchResult(title=title, url=url, content=content)

    def search(
        self,
        *,
        query: str,
        config: dict[str, Any],
        api_key: str | None,
        limit: int = 5,
    ) -> list[WebSearchResult]:
        try:
            import httpx
        except ImportError as error:  # pragma: no cover - covered by package diagnostics
            raise ProviderUnavailable(
                "Web search requires the server HTTP dependency",
                code="web_search_not_installed",
            ) from error
        provider, base_url = validate_web_search_config(
            str(config.get("provider") or ""),
            str(config.get("base_url") or config.get("baseUrl") or ""),
        )
        normalized_query = query.strip()[:2000]
        if not normalized_query:
            raise ValidationFailure("Web search query is required")
        bounded_limit = max(1, min(int(limit), 6))
        headers = {"Accept": "application/json", "User-Agent": "ResearchApp/2"}
        try:
            with httpx.Client(
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                if provider == "tavily":
                    if not api_key:
                        raise ProviderUnavailable(
                            "Tavily API key is missing", code="web_search_key_missing"
                        )
                    headers["Authorization"] = f"Bearer {api_key}"
                    response = client.post(
                        f"{base_url}/search",
                        headers={**headers, "Content-Type": "application/json"},
                        json={
                            "query": normalized_query,
                            "search_depth": "basic",
                            "max_results": bounded_limit,
                            "include_answer": False,
                            "include_raw_content": False,
                        },
                    )
                else:
                    response = client.get(
                        f"{base_url}/search",
                        headers=headers,
                        params={
                            "q": normalized_query,
                            "format": "json",
                            "safesearch": "1",
                            "pageno": "1",
                        },
                    )
        except ProviderUnavailable:
            raise
        except Exception as error:
            raise ProviderUnavailable(
                "Web search endpoint is unreachable", code="web_search_unreachable"
            ) from error
        if 300 <= response.status_code < 400:
            raise ProviderUnavailable(
                "Web search redirect was refused", code="web_search_redirect_refused"
            )
        if response.status_code in {401, 403}:
            raise ProviderUnavailable(
                "Web search credential was rejected", code="web_search_authentication_failed"
            )
        if response.status_code >= 400:
            raise ProviderUnavailable(
                f"Web search endpoint returned HTTP {response.status_code}",
                code="web_search_http_error",
            )
        try:
            payload = response.json()
        except (json.JSONDecodeError, ValueError) as error:
            raise ProviderUnavailable(
                "Web search endpoint returned invalid JSON",
                code="web_search_invalid_response",
            ) from error
        raw_results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(raw_results, list):
            raise ProviderUnavailable(
                "Web search response does not contain results",
                code="web_search_invalid_response",
            )
        results = [
            result
            for item in raw_results[:bounded_limit]
            if (result := self._sanitize_result(item)) is not None
        ]
        if not results:
            raise ProviderUnavailable(
                "Web search returned no usable results", code="web_search_empty"
            )
        return results

    def probe(
        self,
        *,
        config: dict[str, Any],
        api_key: str | None,
    ) -> WebSearchProbeResult:
        from datetime import datetime, timezone

        started = monotonic()
        checked_at = datetime.now(timezone.utc).isoformat(
            timespec="milliseconds"
        ).replace("+00:00", "Z")
        try:
            self.search(
                query="ResearchApp scientific writing",
                config=config,
                api_key=api_key,
                limit=1,
            )
        except ProviderUnavailable as error:
            status = {
                "web_search_key_missing": "needs_key",
                "web_search_authentication_failed": "authentication_failed",
                "web_search_redirect_refused": "redirect_refused",
                "web_search_invalid_response": "invalid_response",
                "web_search_http_error": "http_error",
                "web_search_not_installed": "not_installed",
            }.get(error.code, "unreachable")
            return WebSearchProbeResult(
                status=status,
                reachable=False,
                checked_at=checked_at,
                latency_ms=round((monotonic() - started) * 1000),
                detail=str(error),
            )
        return WebSearchProbeResult(
            status="ready",
            reachable=True,
            checked_at=checked_at,
            latency_ms=round((monotonic() - started) * 1000),
            detail="Web search endpoint is ready.",
        )
