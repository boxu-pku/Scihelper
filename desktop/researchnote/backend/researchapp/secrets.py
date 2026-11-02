"""Write-only provider credential boundary.

Credentials are stored in the operating-system keyring. Environment variables
are a read-only fallback for headless development; their values are never
returned by this module or the API.
"""

from __future__ import annotations

import hashlib
import os
from typing import Protocol
from urllib.parse import urlsplit


SERVICE_NAME = "ResearchApp"


class SecretBackend(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...
    def set_password(self, service: str, username: str, password: str) -> None: ...
    def delete_password(self, service: str, username: str) -> None: ...


class SecretStore:
    def __init__(self, backend: SecretBackend | None = None, environment: dict[str, str] | None = None):
        if backend is None:
            try:
                import keyring
            except ImportError:
                keyring = None
            backend = keyring
        self.backend = backend
        self.environment = environment if environment is not None else os.environ

    @staticmethod
    def normalized_origin(base_url: str) -> str:
        """Normalize only the credential-bearing URL origin, excluding its path."""
        parsed = urlsplit(base_url.strip())
        scheme = parsed.scheme.lower()
        hostname = (parsed.hostname or "").lower()
        if not scheme or not hostname:
            return ""
        try:
            port = parsed.port
        except ValueError:
            return ""
        default_port = (scheme == "https" and port == 443) or (scheme == "http" and port == 80)
        host = f"[{hostname}]" if ":" in hostname else hostname
        return f"{scheme}://{host}{'' if port is None or default_port else f':{port}'}"

    @classmethod
    def credential_scope(cls, provider: str, base_url: str) -> str:
        normalized_provider = provider.strip().lower().replace("-", "_")
        return f"{normalized_provider}|{cls.normalized_origin(base_url)}"

    @classmethod
    def username(cls, profile_id: str, provider: str | None = None, base_url: str | None = None) -> str:
        if provider is None and base_url is None:
            # Kept only for direct backwards-compatible SecretStore callers.
            # The application always supplies a credential scope.
            return f"model-profile:{profile_id}"
        scope = cls.credential_scope(provider or "", base_url or "")
        scope_hash = hashlib.sha256(scope.encode("utf-8")).hexdigest()
        return f"model-profile:{profile_id}:scope:{scope_hash}"

    @staticmethod
    def environment_name(profile_id: str) -> str:
        normalized = "".join(char if char.isalnum() else "_" for char in profile_id.upper())
        return f"RESEARCHAPP_{normalized}_API_KEY"

    @classmethod
    def environment_scope_name(cls, profile_id: str) -> str:
        return f"{cls.environment_name(profile_id)}_SCOPE"

    def _environment_value(
        self,
        profile_id: str,
        provider: str | None,
        base_url: str | None,
    ) -> str | None:
        environment_name = self.environment_name(profile_id)
        value = self.environment.get(environment_name)
        if not value:
            return None
        if provider is None and base_url is None:
            return value
        declared_scope = self.environment.get(self.environment_scope_name(profile_id), "")
        expected_scope = self.credential_scope(provider or "", base_url or "")
        return value if declared_scope == expected_scope else None

    def status(
        self,
        profile_id: str,
        *,
        provider: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, str | bool]:
        if self._environment_value(profile_id, provider, base_url):
            return {"configured": True, "source": "environment"}
        if self.backend is None:
            return {"configured": False, "source": "unavailable"}
        try:
            configured = bool(self.backend.get_password(
                SERVICE_NAME, self.username(profile_id, provider, base_url)
            ))
        except Exception:
            return {"configured": False, "source": "unavailable"}
        return {"configured": configured, "source": "keyring" if configured else "none"}

    def set(
        self,
        profile_id: str,
        secret: str,
        *,
        provider: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, str | bool]:
        if self.backend is None:
            raise RuntimeError("system keyring is unavailable")
        username = self.username(profile_id, provider, base_url)
        if not secret:
            try:
                self.backend.delete_password(SERVICE_NAME, username)
            except Exception as error:
                # Most keyring backends raise when the credential does not exist.
                if "not found" not in str(error).lower():
                    raise RuntimeError("system keyring rejected the credential deletion") from error
            return {"configured": False, "source": "none"}
        try:
            self.backend.set_password(SERVICE_NAME, username, secret)
        except Exception as error:
            raise RuntimeError("system keyring rejected the credential") from error
        return {"configured": True, "source": "keyring"}

    def resolve(
        self,
        profile_id: str,
        *,
        provider: str | None = None,
        base_url: str | None = None,
    ) -> str | None:
        """Internal-only lookup for provider adapters; never expose its return value."""
        environment_value = self._environment_value(profile_id, provider, base_url)
        if environment_value:
            return environment_value
        if self.backend is None:
            return None
        try:
            return self.backend.get_password(
                SERVICE_NAME, self.username(profile_id, provider, base_url)
            )
        except Exception:
            return None
