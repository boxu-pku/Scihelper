"""Persistent LlamaIndex vector artifacts for versioned knowledge indexes.

The SQLite FTS5 index remains authoritative and independently usable.  This
module adds an optional, immutable vector artifact per knowledge-index version.
It deliberately keeps embedding calls and the LlamaIndex storage backend behind
small protocols so tests can exercise crash/failure semantics without claiming
that a fake embedding is a production retrieval implementation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from typing import Any, Protocol

from .database import Database
from .providers import (
    ProviderBaseUrlError,
    ProviderUnavailable,
    is_local_provider,
    normalize_provider_name,
    validate_provider_base_url,
)


INDEX_ID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
VECTOR_ARTIFACT_FORMAT = "researchapp-llama-index-vector-v1"


class EmbeddingClient(Protocol):
    def embed(
        self,
        texts: Sequence[str],
        *,
        profile: Mapping[str, Any],
        api_key: str | None,
    ) -> list[list[float]]: ...


class PersistentVectorBackend(Protocol):
    """Storage/query boundary implemented by LlamaIndex in production."""

    def persist(
        self,
        path: Path,
        *,
        node_ids: Sequence[str],
        texts: Sequence[str],
        embeddings: Sequence[Sequence[float]],
    ) -> None: ...

    def query(
        self,
        path: Path,
        *,
        query_embedding: Sequence[float],
        limit: int,
    ) -> list[tuple[str, float]]: ...


EmbeddingProfileResolver = Callable[[], Mapping[str, Any] | None]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _canonical_hash(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def _fsync_directory(path: Path) -> None:
    """Durably publish a directory entry where the platform supports it."""

    if os.name == "nt":
        return
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        # Some network/file-system implementations do not allow directory
        # fsync. The artifact remains atomically renamed, just less durable.
        pass
    finally:
        os.close(descriptor)


def _fsync_file(path: Path) -> None:
    try:
        with path.open("rb") as stream:
            os.fsync(stream.fileno())
    except OSError:
        # Integrity is still checked before publication; this is only a
        # durability downgrade on file systems that reject explicit fsync.
        pass


def discard_vector_artifact(
    root: str | Path,
    index_version_id: str,
) -> tuple[int, int]:
    """Remove one validated index-version directory and report files/bytes.

    Trash collection calls this only after the corresponding database version
    has been committed as deleted. Symbolic links and non-regular filesystem
    objects fail closed, so recursive cleanup cannot leave the configured
    vector root.
    """

    if not INDEX_ID_PATTERN.fullmatch(index_version_id):
        raise ValueError("index version id is not a canonical UUID")
    supplied_root = Path(root).expanduser()
    if supplied_root.is_symlink():
        raise OSError("vector index root must not be a symbolic link")
    canonical_root = supplied_root.resolve()
    directory = canonical_root / index_version_id
    if directory.is_symlink():
        raise OSError("vector index directory must not be a symbolic link")
    resolved_directory = directory.resolve(strict=False)
    if (
        resolved_directory.parent != canonical_root
        or resolved_directory.name != index_version_id
    ):
        raise OSError("vector index directory escapes the configured root")
    if not directory.exists():
        return 0, 0
    if not directory.is_dir():
        raise OSError("vector index artifact is not a directory")

    files = 0
    byte_count = 0
    pending = [directory]
    while pending:
        current = pending.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                metadata = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(metadata.st_mode):
                    raise OSError("vector index artifact contains a symbolic link")
                if stat.S_ISDIR(metadata.st_mode):
                    pending.append(Path(entry.path))
                elif stat.S_ISREG(metadata.st_mode):
                    files += 1
                    byte_count += int(metadata.st_size)
                else:
                    raise OSError("vector index artifact contains an unsupported file type")

    shutil.rmtree(directory)
    _fsync_directory(canonical_root)
    return files, byte_count


def _validated_embeddings(values: Sequence[Sequence[float]], expected: int) -> list[list[float]]:
    if len(values) != expected:
        raise ProviderUnavailable("embedding provider returned an unexpected vector count", code="embedding_invalid_response")
    result: list[list[float]] = []
    dimension: int | None = None
    for value in values:
        if not isinstance(value, (list, tuple)) or any(
            isinstance(component, bool) or not isinstance(component, (int, float))
            for component in value
        ):
            raise ProviderUnavailable("embedding provider returned a non-numeric vector", code="embedding_invalid_response")
        vector = [float(component) for component in value]
        if not vector or any(not math.isfinite(component) for component in vector):
            raise ProviderUnavailable("embedding provider returned an invalid vector", code="embedding_invalid_response")
        if dimension is None:
            dimension = len(vector)
        elif len(vector) != dimension:
            raise ProviderUnavailable("embedding provider returned inconsistent dimensions", code="embedding_invalid_response")
        result.append(vector)
    return result


class OpenAICompatibleEmbeddingClient:
    """Batch client for OpenAI, Ollama and LM Studio compatible embeddings."""

    def __init__(
        self,
        *,
        timeout: float = 60.0,
        batch_size: int = 64,
        transport: Any | None = None,
    ):
        self.timeout = max(0.2, min(float(timeout), 60.0))
        self.batch_size = max(1, min(batch_size, 256))
        self.transport = transport

    def embed(
        self,
        texts: Sequence[str],
        *,
        profile: Mapping[str, Any],
        api_key: str | None,
    ) -> list[list[float]]:
        try:
            import httpx
        except ImportError as error:  # pragma: no cover - installation diagnostic
            raise ProviderUnavailable("httpx is required for embedding calls", code="provider_not_installed") from error

        base_url = str(profile.get("base_url") or "").strip()
        model = str(profile.get("embedding_model") or "").strip()
        provider = normalize_provider_name(profile.get("provider"))
        if not base_url or not model:
            raise ProviderUnavailable("embedding profile needs base_url and embedding_model", code="embedding_not_configured")
        try:
            base_url = validate_provider_base_url(provider, base_url)
        except ProviderBaseUrlError as error:
            raise ProviderUnavailable(
                "embedding profile has an invalid base URL",
                code="embedding_invalid_configuration",
            ) from error
        local = is_local_provider(provider)
        if not local and not api_key:
            raise ProviderUnavailable("embedding profile requires an API key", code="provider_key_missing")
        if not texts:
            return []

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        vectors: list[list[float]] = []
        try:
            with httpx.Client(
                timeout=self.timeout,
                follow_redirects=False,
                transport=self.transport,
                trust_env=not local,
            ) as client:
                for start in range(0, len(texts), self.batch_size):
                    batch = list(texts[start:start + self.batch_size])
                    response = client.post(
                        f"{base_url}/embeddings",
                        headers=headers,
                        json={"model": model, "input": batch},
                    )
                    if 300 <= response.status_code < 400:
                        raise ProviderUnavailable(
                            "embedding provider redirect refused",
                            code="embedding_redirect_refused",
                        )
                    response.raise_for_status()
                    payload = response.json()
                    data = payload["data"]
                    if not isinstance(data, list):
                        raise TypeError("data is not a list")
                    if len(data) != len(batch):
                        raise ValueError("embedding count does not match input count")
                    indexes: list[int] = []
                    for item in data:
                        if not isinstance(item, dict) or type(item.get("index")) is not int:
                            raise TypeError("embedding index is missing or invalid")
                        if not isinstance(item.get("embedding"), list):
                            raise TypeError("embedding vector is missing or invalid")
                        indexes.append(item["index"])
                    if sorted(indexes) != list(range(len(batch))):
                        raise ValueError("embedding indexes are duplicate or out of range")
                    ordered = sorted(data, key=lambda item: item["index"])
                    batch_vectors = [item["embedding"] for item in ordered]
                    vectors.extend(_validated_embeddings(batch_vectors, len(batch)))
        except ProviderUnavailable:
            raise
        except Exception as error:
            # Third-party exceptions may contain request objects; do not
            # risk reflecting Authorization headers into jobs or logs.
            raise ProviderUnavailable(
                f"embedding provider request failed: {type(error).__name__}",
                code="embedding_provider_unavailable",
            ) from error
        return _validated_embeddings(vectors, len(texts))


class LlamaIndexSimpleVectorBackend:
    """Real LlamaIndex Core ``SimpleVectorStore`` persistence and query."""

    @staticmethod
    def _imports():
        try:
            from llama_index.core.schema import TextNode
            from llama_index.core.vector_stores.simple import SimpleVectorStore
            from llama_index.core.vector_stores.types import VectorStoreQuery
        except ImportError as error:
            raise RuntimeError("LlamaIndex Core is not installed; install researchapp-workbench[retrieval]") from error
        return TextNode, SimpleVectorStore, VectorStoreQuery

    def persist(
        self,
        path: Path,
        *,
        node_ids: Sequence[str],
        texts: Sequence[str],
        embeddings: Sequence[Sequence[float]],
    ) -> None:
        TextNode, SimpleVectorStore, _ = self._imports()
        nodes = [
            TextNode(id_=identifier, text=text, embedding=list(vector))
            for identifier, text, vector in zip(node_ids, texts, embeddings, strict=True)
        ]
        store = SimpleVectorStore()
        store.add(nodes)
        store.persist(persist_path=str(path))

    def query(
        self,
        path: Path,
        *,
        query_embedding: Sequence[float],
        limit: int,
    ) -> list[tuple[str, float]]:
        _, SimpleVectorStore, VectorStoreQuery = self._imports()
        store = SimpleVectorStore.from_persist_path(str(path))
        response = store.query(VectorStoreQuery(
            query_embedding=list(query_embedding),
            similarity_top_k=limit,
        ))
        identifiers = list(response.ids or [])
        similarities = list(response.similarities or [])
        if len(identifiers) != len(similarities):
            raise RuntimeError("LlamaIndex returned inconsistent vector query results")
        return [(str(identifier), float(score)) for identifier, score in zip(identifiers, similarities, strict=True)]


class LlamaIndexVectorIndex:
    """Build and query immutable per-version LlamaIndex artifacts."""

    def __init__(
        self,
        database: Database,
        root: str | Path,
        profile_resolver: EmbeddingProfileResolver,
        *,
        embedding_client: EmbeddingClient | None = None,
        backend: PersistentVectorBackend | None = None,
    ):
        self.database = database
        self.root = Path(root).expanduser().resolve()
        self.profile_resolver = profile_resolver
        self.embedding_client = embedding_client or OpenAICompatibleEmbeddingClient()
        self.backend = backend or LlamaIndexSimpleVectorBackend()

    def embedding_configured(self) -> bool:
        try:
            self._profile()
        except Exception:
            return False
        return True

    @staticmethod
    def _profile_snapshot(profile: Mapping[str, Any]) -> dict[str, str]:
        base_url = str(profile.get("base_url") or "").rstrip("/")
        return {
            "profileId": str(profile.get("id") or ""),
            "provider": str(profile.get("provider") or ""),
            # Keep the endpoint in the compatibility signature without
            # persisting a URL that could contain an accidental query token.
            "endpointHash": hashlib.sha256(base_url.encode()).hexdigest(),
            "embeddingModel": str(profile.get("embedding_model") or ""),
        }

    def _profile(self) -> Mapping[str, Any]:
        profile = self.profile_resolver()
        if profile is None:
            raise ProviderUnavailable("no enabled embedding profile is configured", code="embedding_not_configured")
        snapshot = self._profile_snapshot(profile)
        if not all(snapshot.values()) or not str(profile.get("base_url") or "").strip():
            raise ProviderUnavailable("embedding profile is incomplete", code="embedding_not_configured")
        try:
            validate_provider_base_url(
                profile.get("provider"),
                profile.get("base_url"),
            )
        except ProviderBaseUrlError as error:
            raise ProviderUnavailable(
                "embedding profile has an invalid base URL",
                code="embedding_invalid_configuration",
            ) from error
        return profile

    def _directory(self, index_version_id: str) -> Path:
        if not INDEX_ID_PATTERN.fullmatch(index_version_id):
            raise ValueError("index version id is not a canonical UUID")
        return self.root / index_version_id

    @staticmethod
    def _read_manifest(directory: Path) -> dict[str, Any]:
        manifest_path = directory / "manifest.json"
        artifact_path = directory / "vector_store.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as error:
            raise RuntimeError("vector index manifest is missing or invalid") from error
        if manifest.get("format") != VECTOR_ARTIFACT_FORMAT:
            raise RuntimeError("vector index artifact format is unsupported")
        if manifest.get("indexVersionId") != directory.name:
            raise RuntimeError("vector index manifest is bound to a different version")
        if type(manifest.get("dimension")) is not int or manifest["dimension"] < 1:
            raise RuntimeError("vector index manifest has an invalid dimension")
        if type(manifest.get("chunkCount")) is not int or manifest["chunkCount"] < 1:
            raise RuntimeError("vector index manifest has an invalid chunk count")
        for field in ("profileHash", "corpusHash", "artifactSha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", str(manifest.get(field) or "")):
                raise RuntimeError(f"vector index manifest has an invalid {field}")
        if not artifact_path.is_file() or _sha256_file(artifact_path) != manifest.get("artifactSha256"):
            raise RuntimeError("vector index artifact failed its integrity check")
        return manifest

    @staticmethod
    def _corpus_hash(chunks: Sequence[Mapping[str, Any]]) -> str:
        return _canonical_hash([
            {
                "chunkId": str(chunk["chunkId"]),
                "quoteHash": str(chunk["quoteHash"]),
                "sourceVersionId": str(chunk["sourceVersionId"]),
            }
            for chunk in chunks
        ])

    def build(self, index_version_id: str, chunks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        if not chunks:
            raise ValueError("a vector index needs at least one chunk")
        directory = self._directory(index_version_id)
        profile = self._profile()
        snapshot = self._profile_snapshot(profile)
        profile_hash = _canonical_hash(snapshot)
        corpus_hash = self._corpus_hash(chunks)
        if directory.exists():
            manifest = self._read_manifest(directory)
            if manifest.get("profileHash") != profile_hash or manifest.get("corpusHash") != corpus_hash:
                raise RuntimeError("immutable vector index artifact does not match the requested build")
            return dict(manifest)

        embeddings = _validated_embeddings(
            self.embedding_client.embed(
                [str(chunk["text"]) for chunk in chunks],
                profile=profile,
                api_key=str(profile.get("api_key")) if profile.get("api_key") else None,
            ),
            len(chunks),
        )
        dimension = len(embeddings[0])
        self.root.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=f".{index_version_id}-", dir=self.root))
        try:
            artifact_path = stage / "vector_store.json"
            self.backend.persist(
                artifact_path,
                node_ids=[str(chunk["chunkId"]) for chunk in chunks],
                texts=[str(chunk["text"]) for chunk in chunks],
                embeddings=embeddings,
            )
            if not artifact_path.is_file():
                raise RuntimeError("vector backend did not persist its artifact")
            _fsync_file(artifact_path)
            manifest = {
                "format": VECTOR_ARTIFACT_FORMAT,
                "indexVersionId": index_version_id,
                "profile": snapshot,
                "profileHash": profile_hash,
                "corpusHash": corpus_hash,
                "dimension": dimension,
                "chunkCount": len(chunks),
                "artifactSha256": _sha256_file(artifact_path),
            }
            manifest_path = stage / "manifest.json"
            with manifest_path.open("w", encoding="utf-8") as stream:
                json.dump(manifest, stream, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            _fsync_directory(stage)
            try:
                os.replace(stage, directory)
            except OSError:
                if not directory.exists():
                    raise
                existing = self._read_manifest(directory)
                if existing.get("profileHash") != profile_hash or existing.get("corpusHash") != corpus_hash:
                    raise RuntimeError("concurrent vector build published a different immutable artifact")
                return dict(existing)
            _fsync_directory(self.root)
            return manifest
        finally:
            if stage.exists():
                shutil.rmtree(stage)

    def discard(self, index_version_id: str) -> None:
        discard_vector_artifact(self.root, index_version_id)

    def is_ready(self, index_version_id: str) -> bool:
        try:
            self._read_manifest(self._directory(index_version_id))
        except Exception:
            return False
        return True

    def retrieve(
        self,
        query: str,
        *,
        knowledge_base_ids: list[str] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        profile = self._profile()
        snapshot = self._profile_snapshot(profile)
        profile_hash = _canonical_hash(snapshot)
        with self.database.connect() as connection:
            parameters: list[Any] = []
            where = "WHERE b.active_index_version_id=v.id AND v.engine='hybrid_bm25'"
            if knowledge_base_ids is not None:
                if not knowledge_base_ids:
                    return []
                where += f" AND b.id IN ({','.join('?' for _ in knowledge_base_ids)})"
                parameters.extend(knowledge_base_ids)
            versions = connection.execute(
                f"""SELECT v.id FROM knowledge_index_versions v
                    JOIN knowledge_bases b ON b.id=v.knowledge_base_id
                    {where} AND b.deleted_at IS NULL""",
                tuple(parameters),
            ).fetchall()
        if not versions:
            return []

        compatible: list[tuple[str, Path, int]] = []
        incompatible = 0
        for row in versions:
            directory = self._directory(str(row["id"]))
            manifest = self._read_manifest(directory)
            if manifest.get("profileHash") == profile_hash:
                compatible.append((str(row["id"]), directory / "vector_store.json", manifest["dimension"]))
            else:
                incompatible += 1
        if not compatible:
            detail = "active vector indexes were built with a different embedding profile" if incompatible else "no vector artifact is available"
            raise RuntimeError(detail)

        query_vector = _validated_embeddings(
            self.embedding_client.embed(
                [query],
                profile=profile,
                api_key=str(profile.get("api_key")) if profile.get("api_key") else None,
            ),
            1,
        )[0]
        if any(len(query_vector) != dimension for _, _, dimension in compatible):
            raise RuntimeError("embedding endpoint dimension no longer matches the active vector index")
        candidates: list[tuple[str, str, float]] = []
        per_index_limit = max(1, min(limit, 50))
        for version_id, path, _dimension in compatible:
            for chunk_id, score in self.backend.query(
                path,
                query_embedding=query_vector,
                limit=per_index_limit,
            ):
                if math.isfinite(score):
                    candidates.append((version_id, chunk_id, score))
        candidates.sort(key=lambda item: (-item[2], item[1]))

        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        with self.database.connect() as connection:
            for version_id, chunk_id, score in candidates:
                if chunk_id in seen:
                    continue
                row = connection.execute(
                    """SELECT c.*,s.filename FROM knowledge_chunks c
                       JOIN knowledge_sources s ON s.id=c.source_id
                       WHERE c.id=? AND c.index_version_id=? AND s.deleted_at IS NULL""",
                    (chunk_id, version_id),
                ).fetchone()
                if row is None:
                    continue
                seen.add(chunk_id)
                results.append({
                    "id": row["id"], "sourceId": row["source_id"],
                    "sourceVersionId": row["source_version_id"], "filename": row["filename"],
                    "text": row["text"], "page": row["page"], "chunkId": row["id"],
                    "quoteHash": row["text_hash"], "score": score,
                    "indexVersionId": version_id,
                })
                if len(results) >= limit:
                    break
        return results
