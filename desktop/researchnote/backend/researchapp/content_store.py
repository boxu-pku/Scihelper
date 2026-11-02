"""Small content-addressed blob store with atomic, deduplicated writes."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import tempfile


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class ContentStore:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.blob_root = self.root / "sha256"

    def initialize(self) -> None:
        self.blob_root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    @staticmethod
    def digest_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
        hasher = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(chunk_size):
                hasher.update(chunk)
        return hasher.hexdigest()

    def path_for(self, digest: str) -> Path:
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError("invalid SHA-256 digest")
        return self.blob_root / digest[:2] / digest[2:]

    def put_bytes(self, data: bytes) -> str:
        digest = self.digest(data)
        destination = self.path_for(digest)
        if destination.exists():
            if self.digest_file(destination) != digest:
                raise OSError(f"content-addressed blob failed integrity check: {digest}")
            return digest
        destination.parent.mkdir(parents=True, exist_ok=True)
        file_descriptor, temporary_name = tempfile.mkstemp(
            prefix=".researchapp-blob-", dir=destination.parent
        )
        try:
            with os.fdopen(file_descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, destination)
            if os.name != "nt":
                directory_fd = os.open(destination.parent, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        finally:
            try:
                os.unlink(temporary_name)
            except FileNotFoundError:
                pass
        return digest

    def verify(self, digest: str) -> bool:
        path = self.path_for(digest)
        return path.is_file() and self.digest_file(path) == digest

    def put_text(self, value: str, encoding: str = "utf-8") -> str:
        return self.put_bytes(value.encode(encoding))

    def get_bytes(self, digest: str) -> bytes:
        return self.path_for(digest).read_bytes()

    def has(self, digest: str) -> bool:
        return self.path_for(digest).is_file()

    def delete_blob(self, digest: str) -> tuple[int, int]:
        """Delete one canonical blob without following links outside the store.

        The caller must establish that the digest is no longer referenced.
        Returning file and byte counts keeps physical cleanup reporting exact
        while a missing file remains an idempotent success.
        """

        destination = self.path_for(digest)
        if self.blob_root.is_symlink():
            raise OSError("content-addressed blob root must not be a symbolic link")
        canonical_root = self.blob_root.resolve()
        if canonical_root.parent != self.root.resolve() or canonical_root.name != "sha256":
            raise OSError("content-addressed blob root escapes the configured store")
        lexical_parent = self.blob_root / digest[:2]
        if lexical_parent.is_symlink() or destination.is_symlink():
            raise OSError("content-addressed blob path contains a symbolic link")
        resolved_parent = lexical_parent.resolve()
        resolved_destination = destination.resolve(strict=False)
        if (
            resolved_parent.parent != canonical_root
            or resolved_destination.parent != resolved_parent
            or resolved_destination.name != digest[2:]
        ):
            raise OSError("content-addressed blob path escapes the configured store")
        try:
            metadata = destination.lstat()
        except FileNotFoundError:
            return 0, 0
        if not stat.S_ISREG(metadata.st_mode):
            raise OSError("content-addressed blob is not a regular file")
        size = int(metadata.st_size)
        destination.unlink()
        _fsync_directory(resolved_parent)
        try:
            resolved_parent.rmdir()
        except OSError:
            pass
        else:
            _fsync_directory(canonical_root)
        return 1, size
