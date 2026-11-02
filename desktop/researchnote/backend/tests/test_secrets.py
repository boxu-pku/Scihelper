from __future__ import annotations

from backend.researchapp.secrets import SERVICE_NAME, SecretStore


class MemoryKeyring:
    def __init__(self):
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


def test_keyring_secret_is_write_only() -> None:
    backend = MemoryKeyring()
    store = SecretStore(backend, {})
    response = store.set("openai", "sk-private")

    assert response == {"configured": True, "source": "keyring"}
    assert "sk-private" not in str(response)
    assert store.status("openai") == {"configured": True, "source": "keyring"}
    assert backend.values[(SERVICE_NAME, "model-profile:openai")] == "sk-private"
    assert store.resolve("openai") == "sk-private"


def test_environment_is_read_only_fallback() -> None:
    backend = MemoryKeyring()
    store = SecretStore(backend, {"RESEARCHAPP_OPENAI_API_KEY": "from-environment"})

    assert store.status("openai") == {"configured": True, "source": "environment"}
    assert store.resolve("openai") == "from-environment"
    assert not backend.values


def test_scoped_environment_secret_requires_matching_provider_and_origin() -> None:
    backend = MemoryKeyring()
    scope = SecretStore.credential_scope("openai", "https://api.example.test/v1")
    store = SecretStore(backend, {
        "RESEARCHAPP_OPENAI_API_KEY": "from-environment",
        "RESEARCHAPP_OPENAI_API_KEY_SCOPE": scope,
    })

    assert store.resolve(
        "openai", provider="openai", base_url="https://API.EXAMPLE.TEST:443/v2"
    ) == "from-environment"
    assert store.status(
        "openai", provider="openai", base_url="https://other.example.test/v1"
    ) == {"configured": False, "source": "none"}
    assert store.resolve(
        "openai", provider="openai_compatible", base_url="https://api.example.test/v1"
    ) is None
