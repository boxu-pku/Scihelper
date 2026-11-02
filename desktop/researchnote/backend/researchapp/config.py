"""Runtime paths with a single explicit data-root boundary."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path


DATA_ROOT_IDENTITY_NAMESPACE = b"researchapp-data-root-v1\0"


def data_root_fingerprint(data_dir: str | Path) -> str:
    """Return a stable opaque identity for an authoritative data root.

    The absolute path itself must never be exposed by the health endpoint.  A
    namespaced SHA-256 digest is sufficient for a local launcher to distinguish
    two ResearchApp instances without disclosing either path.
    """

    canonical_root = str(Path(data_dir).expanduser().resolve())
    return hashlib.sha256(
        DATA_ROOT_IDENTITY_NAMESPACE + canonical_root.encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_path: Path
    content_dir: Path

    @classmethod
    def from_environment(cls, data_dir: str | Path | None = None) -> "Settings":
        requested = data_dir or os.environ.get("RESEARCHAPP_DATA_DIR") or (Path.home() / ".researchapp")
        root = Path(requested).expanduser().resolve()
        return cls(root, root / "researchapp.sqlite3", root / "content")
