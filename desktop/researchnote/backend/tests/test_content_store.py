from __future__ import annotations

import os
from pathlib import Path
import stat

import pytest

import backend.researchapp.content_store as content_store_module
from backend.researchapp.content_store import ContentStore


def test_content_store_is_deduplicated_and_addressed_by_sha256(tmp_path: Path) -> None:
    store = ContentStore(tmp_path)
    store.initialize()
    first = store.put_text("科研数据")
    second = store.put_text("科研数据")

    assert first == second
    assert len(first) == 64
    assert store.get_bytes(first).decode() == "科研数据"
    assert len(list(store.blob_root.rglob(first[2:]))) == 1


def test_content_store_rejects_path_traversal_digest(tmp_path: Path) -> None:
    store = ContentStore(tmp_path)
    with pytest.raises(ValueError):
        store.path_for("../unsafe")


def test_existing_blob_is_verified_before_deduplicated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ContentStore(tmp_path)
    store.initialize()
    payload = b"existing research asset"
    digest = store.put_bytes(payload)
    destination = store.path_for(digest)
    digest_file = store.digest_file
    verified_paths: list[Path] = []

    def tracked_digest_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
        verified_paths.append(path)
        return digest_file(path, chunk_size)

    monkeypatch.setattr(store, "digest_file", tracked_digest_file)

    assert store.put_bytes(payload) == digest
    assert verified_paths == [destination]


def test_existing_corrupt_blob_is_rejected(tmp_path: Path) -> None:
    store = ContentStore(tmp_path)
    store.initialize()
    payload = b"authoritative research asset"
    digest = store.put_bytes(payload)
    destination = store.path_for(digest)
    destination.write_bytes(b"corrupt")

    with pytest.raises(OSError, match="failed integrity check"):
        store.put_bytes(payload)

    assert destination.read_bytes() == b"corrupt"


def test_new_blob_can_be_verified_after_write(tmp_path: Path) -> None:
    store = ContentStore(tmp_path)
    store.initialize()

    digest = store.put_bytes(b"durable research asset")

    assert store.verify(digest) is True
    assert store.digest_file(store.path_for(digest)) == digest


@pytest.mark.skipif(os.name == "nt", reason="directory fsync is a POSIX durability step")
def test_put_bytes_fsyncs_file_and_parent_and_removes_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ContentStore(tmp_path)
    store.initialize()
    fsync_targets: list[str] = []
    temporary_paths: list[Path] = []
    real_fsync = content_store_module.os.fsync
    real_mkstemp = content_store_module.tempfile.mkstemp

    def tracked_fsync(file_descriptor: int) -> None:
        mode = os.fstat(file_descriptor).st_mode
        fsync_targets.append("directory" if stat.S_ISDIR(mode) else "file")
        real_fsync(file_descriptor)

    def tracked_mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
        file_descriptor, name = real_mkstemp(*args, **kwargs)
        temporary_paths.append(Path(name))
        return file_descriptor, name

    monkeypatch.setattr(content_store_module.os, "fsync", tracked_fsync)
    monkeypatch.setattr(content_store_module.tempfile, "mkstemp", tracked_mkstemp)

    digest = store.put_bytes(b"fsync research asset")

    assert fsync_targets == ["file", "directory"]
    assert temporary_paths
    assert all(not path.exists() for path in temporary_paths)
    assert not list(store.path_for(digest).parent.glob(".researchapp-blob-*"))


def test_temporary_file_is_removed_when_atomic_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ContentStore(tmp_path)
    store.initialize()
    temporary_paths: list[Path] = []
    real_mkstemp = content_store_module.tempfile.mkstemp

    def tracked_mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
        file_descriptor, name = real_mkstemp(*args, **kwargs)
        temporary_paths.append(Path(name))
        return file_descriptor, name

    def fail_replace(_source: str, _destination: Path) -> None:
        raise OSError("injected replace failure")

    monkeypatch.setattr(content_store_module.tempfile, "mkstemp", tracked_mkstemp)
    monkeypatch.setattr(content_store_module.os, "replace", fail_replace)

    with pytest.raises(OSError, match="injected replace failure"):
        store.put_bytes(b"replace failure research asset")

    assert temporary_paths
    assert all(not path.exists() for path in temporary_paths)
