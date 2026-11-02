"""OpenAI-compatible text generation boundary.

The HTTP layer depends on :class:`TextProvider`, which makes provider calls
fully injectable in tests and prevents the application from reporting a fake
AI success.  The production adapter supports OpenAI-compatible cloud APIs as
well as Ollama and LM Studio's compatible endpoints.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, Protocol
from urllib.parse import urlsplit


LOCAL_PROVIDER_NAMES = frozenset({"ollama", "lm_studio"})
CLOUD_PROVIDER_NAMES = frozenset({"openai", "openai_compatible", "anthropic"})
SUPPORTED_PROVIDER_NAMES = LOCAL_PROVIDER_NAMES | CLOUD_PROVIDER_NAMES


class ProviderBaseUrlError(ValueError):
    """A provider endpoint is outside the credential-safe URL policy."""


def normalize_provider_name(provider: object) -> str:
    return str(provider or "").strip().replace("-", "_")


def is_local_provider(provider: object) -> bool:
    return normalize_provider_name(provider) in LOCAL_PROVIDER_NAMES


def validate_provider_base_url(provider: object, base_url: object) -> str:
    """Validate one credential-bearing provider endpoint without resolving it."""

    provider_name = normalize_provider_name(provider)
    if provider_name not in SUPPORTED_PROVIDER_NAMES:
        raise ProviderBaseUrlError("model provider is not supported")
    candidate = str(base_url or "").strip()
    if not candidate:
        raise ProviderBaseUrlError("provider base URL is required")
    if "?" in candidate or "#" in candidate:
        raise ProviderBaseUrlError(
            "provider base URL must not contain a query or fragment"
        )
    parsed = urlsplit(candidate)
    try:
        hostname = parsed.hostname
        parsed.port
    except ValueError as error:
        raise ProviderBaseUrlError("provider base URL is invalid") from error
    if (
        parsed.username is not None
        or parsed.password is not None
        or not hostname
    ):
        raise ProviderBaseUrlError(
            "provider base URL must not contain user information"
        )
    if provider_name in LOCAL_PROVIDER_NAMES:
        if (
            parsed.scheme not in {"http", "https"}
            or hostname not in {"127.0.0.1", "localhost", "::1"}
        ):
            raise ProviderBaseUrlError(
                "local model providers must use a loopback HTTP(S) URL"
            )
    elif parsed.scheme != "https":
        raise ProviderBaseUrlError("cloud model providers must use HTTPS")
    return candidate.rstrip("/")


class ProviderUnavailable(RuntimeError):
    """A configured provider cannot currently perform the requested work."""

    def __init__(self, message: str, *, code: str = "provider_unavailable"):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ProviderResult:
    text: str
    citations: list[dict[str, Any]] = field(default_factory=list)
    trace: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ProviderProbeResult:
    """Sanitized result of one explicit, read-only provider connectivity check.

    Probe results deliberately contain neither endpoint URLs nor exception
    strings.  Third-party HTTP exceptions may retain request headers, so only
    closed status codes and generic messages are allowed across this boundary.
    """

    status: str
    configured: bool
    reachable: bool
    chat_status: str
    embedding_status: str
    checked_at: str
    latency_ms: int
    detail: str
    http_status: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "configured": self.configured,
            "reachable": self.reachable,
            "chat_status": self.chat_status,
            "embedding_status": self.embedding_status,
            "checked_at": self.checked_at,
            "latency_ms": self.latency_ms,
            "detail": self.detail,
            **({"http_status": self.http_status} if self.http_status is not None else {}),
        }


class TextProvider(Protocol):
    def generate(
        self,
        *,
        operation: str,
        prompt: str,
        profile: dict[str, Any],
        api_key: str | None,
        context: list[dict[str, Any]] | None = None,
    ) -> ProviderResult: ...


class ProviderProbe(Protocol):
    def probe(
        self,
        *,
        profile: dict[str, Any],
        api_key: str | None,
    ) -> ProviderProbeResult: ...


class OpenAICompatibleProvider:
    """Minimal synchronous Chat Completions client.

    Keeping this adapter small gives cloud providers and local runtimes one
    auditable request shape. Network, authentication and malformed-response
    failures are surfaced as explicit 503 capability errors by the API.
    """

    def __init__(
        self,
        *,
        timeout: float = 60.0,
        probe_timeout: float = 2.0,
        transport: Any | None = None,
        probe_transport: Any | None = None,
    ):
        self.timeout = max(0.2, min(float(timeout), 60.0))
        self.probe_timeout = max(0.2, min(float(probe_timeout), 10.0))
        self.transport = transport
        self.probe_transport = probe_transport

    @staticmethod
    def _checked_at() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def probe(
        self,
        *,
        profile: dict[str, Any],
        api_key: str | None,
    ) -> ProviderProbeResult:
        """GET the OpenAI-compatible model catalogue with a short timeout.

        ``GET /models`` is intentionally used instead of a chat or embedding
        generation request: it checks routing, authentication and configured
        model availability without creating user content or incurring a model
        inference side effect. Redirects are never followed, which prevents an
        Authorization header from being forwarded to a different origin.
        """

        started = perf_counter()
        provider = str(profile.get("provider") or "").strip()
        base_url = str(profile.get("base_url") or "").strip().rstrip("/")
        model = str(profile.get("model") or "").strip()
        embedding_model = str(profile.get("embedding_model") or "").strip()
        checked_at = self._checked_at()

        def result(
            status: str,
            *,
            configured: bool,
            reachable: bool,
            chat_status: str,
            embedding_status: str,
            detail: str,
            http_status: int | None = None,
        ) -> ProviderProbeResult:
            return ProviderProbeResult(
                status=status,
                configured=configured,
                reachable=reachable,
                chat_status=chat_status,
                embedding_status=embedding_status,
                checked_at=checked_at,
                latency_ms=max(0, round((perf_counter() - started) * 1000)),
                detail=detail,
                http_status=http_status,
            )

        if not bool(profile.get("enabled")):
            return result(
                "disabled", configured=False, reachable=False,
                chat_status="disabled", embedding_status="disabled",
                detail="模型配置未启用；未发起网络请求。",
            )
        if not base_url or not model:
            return result(
                "not_configured", configured=False, reachable=False,
                chat_status="not_configured",
                embedding_status="not_configured" if not embedding_model else "unverified",
                detail="需要同时配置服务地址和对话模型；未发起网络请求。",
            )
        try:
            base_url = validate_provider_base_url(provider, base_url)
        except ProviderBaseUrlError:
            return result(
                "invalid_configuration", configured=False, reachable=False,
                chat_status="invalid_configuration",
                embedding_status=(
                    "invalid_configuration" if embedding_model else "not_configured"
                ),
                detail="模型服务地址不符合安全策略；未发起网络请求。",
            )
        local = is_local_provider(provider)
        if not local and not api_key:
            return result(
                "needs_key", configured=False, reachable=False,
                chat_status="needs_key",
                embedding_status="needs_key" if embedding_model else "not_configured",
                detail="云端模型配置缺少钥匙串或环境密钥；未发起网络请求。",
            )

        try:
            import httpx
        except ImportError:  # pragma: no cover - exercised by CLI installation diagnosis
            return result(
                "not_installed", configured=True, reachable=False,
                chat_status="not_installed",
                embedding_status="not_installed" if embedding_model else "not_configured",
                detail="缺少 httpx，无法执行模型连接诊断。",
            )

        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            with httpx.Client(
                timeout=self.probe_timeout,
                follow_redirects=False,
                transport=self.probe_transport,
                trust_env=not local,
            ) as client:
                response = client.get(f"{base_url}/models", headers=headers)
        except Exception:
            return result(
                "unreachable", configured=True, reachable=False,
                chat_status="unreachable",
                embedding_status="unreachable" if embedding_model else "not_configured",
                detail="模型端点在诊断超时内不可达。",
            )

        if response.status_code in {401, 403}:
            return result(
                "authentication_failed", configured=True, reachable=True,
                chat_status="authentication_failed",
                embedding_status="authentication_failed" if embedding_model else "not_configured",
                detail="模型端点拒绝了当前凭据。",
                http_status=response.status_code,
            )
        if response.is_redirect:
            return result(
                "unreachable", configured=True, reachable=True,
                chat_status="redirect_refused",
                embedding_status="redirect_refused" if embedding_model else "not_configured",
                detail="模型端点返回重定向；为保护凭据已拒绝跟随。",
                http_status=response.status_code,
            )
        if not response.is_success:
            return result(
                "unreachable", configured=True, reachable=True,
                chat_status="http_error",
                embedding_status="http_error" if embedding_model else "not_configured",
                detail="模型端点返回非成功状态。",
                http_status=response.status_code,
            )
        try:
            body = response.json()
            rows = body.get("data") if isinstance(body, dict) else None
            if rows is None and isinstance(body, dict):
                rows = body.get("models")
            if not isinstance(rows, list):
                raise TypeError("model catalogue is not a list")
            model_ids = {
                str(item.get("id") or item.get("name") or item.get("model") or "").strip()
                for item in rows
                if isinstance(item, dict)
            }
            model_ids.discard("")
        except Exception:
            return result(
                "invalid_response", configured=True, reachable=True,
                chat_status="invalid_response",
                embedding_status="invalid_response" if embedding_model else "not_configured",
                detail="模型端点返回的模型目录格式不兼容。",
                http_status=response.status_code,
            )

        chat_status = "ready" if model in model_ids else "model_missing"
        embedding_status = (
            "not_configured" if not embedding_model
            else "ready" if embedding_model in model_ids
            else "model_missing"
        )
        return result(
            "ready" if chat_status == "ready" else "model_missing",
            configured=True,
            reachable=True,
            chat_status=chat_status,
            embedding_status=embedding_status,
            detail=(
                "模型端点可达，且对话模型已在只读目录中确认。"
                if chat_status == "ready"
                else "模型端点可达，但未在只读目录中找到已配置的对话模型。"
            ),
            http_status=response.status_code,
        )

    def generate(
        self,
        *,
        operation: str,
        prompt: str,
        profile: dict[str, Any],
        api_key: str | None,
        context: list[dict[str, Any]] | None = None,
    ) -> ProviderResult:
        try:
            import httpx
        except ImportError as error:  # pragma: no cover - installation diagnostic
            raise ProviderUnavailable("httpx is required for model provider calls", code="provider_not_installed") from error

        base_url = str(profile.get("base_url") or "").strip()
        model = str(profile.get("model") or "").strip()
        provider = normalize_provider_name(profile.get("provider"))
        if not base_url or not model:
            raise ProviderUnavailable("model profile needs both base_url and model", code="provider_not_configured")
        try:
            base_url = validate_provider_base_url(provider, base_url)
        except ProviderBaseUrlError as error:
            raise ProviderUnavailable(
                "model profile has an invalid base URL",
                code="provider_invalid_configuration",
            ) from error
        local = is_local_provider(provider)
        if not local and not api_key:
            raise ProviderUnavailable("model profile requires an API key", code="provider_key_missing")

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        system = (
            "You are ResearchApp's bounded scientific writing assistant. "
            "Return only the requested replacement or answer. Never claim a source that is not supplied."
        )
        if context:
            context_text = "\n\n".join(
                f"SOURCE {index + 1}: {item.get('text', '')}" for index, item in enumerate(context)
            )
            prompt = f"{prompt}\n\nVERIFIED CONTEXT:\n{context_text}"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        }
        try:
            with httpx.Client(
                timeout=self.timeout,
                follow_redirects=False,
                transport=self.transport,
                trust_env=not local,
            ) as client:
                response = client.post(
                    f"{base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
            if 300 <= response.status_code < 400:
                raise ProviderUnavailable(
                    "model provider redirect refused",
                    code="provider_redirect_refused",
                )
            response.raise_for_status()
            body = response.json()
            text = body["choices"][0]["message"]["content"]
        except ProviderUnavailable:
            raise
        except Exception as error:
            # Third-party exceptions can retain request objects and headers.
            # Never reflect their string form into durable jobs, API responses,
            # logs or support bundles where an Authorization value could leak.
            raise ProviderUnavailable(
                f"model provider request failed: {type(error).__name__}"
            ) from error
        if not isinstance(text, str) or not text.strip():
            raise ProviderUnavailable("model provider returned an empty response", code="provider_invalid_response")
        return ProviderResult(text=text.strip(), trace=[f"provider:{provider}", f"operation:{operation}"])
