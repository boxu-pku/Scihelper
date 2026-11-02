"""Safe optional hybrid retrieval on top of the local SQLite BM25 path.

SQLite FTS5 remains the authoritative, always-available retrieval path.  The
concrete vector implementation lives in ``vector_index`` and imports
LlamaIndex lazily. It must still pass package and embedding-profile checks
before it is called, so an unavailable dependency or configuration
can never take the local lexical path down.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from importlib.util import find_spec
import os
from threading import Lock
from typing import Any, Protocol, runtime_checkable


ModuleFinder = Callable[[str], object | None]
EmbeddingReadiness = bool | Callable[[], bool]
HYBRID_RETRIEVAL_RELEASE_ENV = "RESEARCHAPP_ENABLE_HYBRID_RETRIEVAL"
LLAMA_CAPABILITY_NAME = "混合检索（SQLite BM25 + LlamaIndex 向量）"


@runtime_checkable
class VectorRetriever(Protocol):
    """Provider-neutral synchronous boundary for the persistent vector index.

    Implementations must return the same citation-bearing hit shape as local
    BM25. The production implementation uses LlamaIndex Core.
    """

    def retrieve(
        self,
        query: str,
        *,
        knowledge_base_ids: list[str] | None,
        limit: int,
    ) -> Sequence[Mapping[str, Any]]: ...


@runtime_checkable
class KnowledgeRetrievalAdapter(Protocol):
    """Optional adapter consumed by ``Repository.search_knowledge``."""

    def search(
        self,
        query: str,
        *,
        bm25_hits: Sequence[Mapping[str, Any]],
        knowledge_base_ids: list[str] | None,
        limit: int,
    ) -> list[dict[str, Any]]: ...

    def capability(self) -> dict[str, Any]: ...


def _module_available(module: str, module_finder: ModuleFinder) -> bool:
    try:
        return module_finder(module) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def hybrid_retrieval_release_enabled(environment: Mapping[str, str] | None = None) -> bool:
    """Return the default-on release gate, with explicit false values disabling it."""

    value = (environment if environment is not None else os.environ).get(HYBRID_RETRIEVAL_RELEASE_ENV)
    if value is None or not value.strip():
        return True
    return value.strip().casefold() not in {"0", "false", "no", "off"}


def llama_index_capability(
    *,
    embedding_configured: bool,
    release_enabled: bool = True,
    adapter_available: bool = False,
    module_finder: ModuleFinder = find_spec,
) -> dict[str, Any]:
    """Return a truthful four-state capability result without importing plugins.

    Installing optional packages alone is not sufficient: hybrid retrieval also
    needs an embedding profile and a registered vector adapter. The default-on
    release gate can be explicitly disabled for diagnosis. ``ready`` means the real call boundary can run,
    not merely that optional wheels happen to be installed.
    """

    # Lexical ranking is the existing SQLite FTS5 BM25 implementation. Do not
    # diagnose or advertise llama-index-retrievers-bm25: it is not executed by
    # this adapter. LlamaIndex Core owns only the persistent vector path.
    required = {"llama-index-core": "llama_index.core"}
    missing = [name for name, module in required.items() if not _module_available(module, module_finder)]
    if missing:
        return {
            "id": "llama_index",
            "name": LLAMA_CAPABILITY_NAME,
            "category": "retrieval",
            "status": "not_installed",
            "detail": f"缺少可选组件：{', '.join(missing)}；当前自动使用本地 BM25",
        }
    if not embedding_configured:
        return {
            "id": "llama_index",
            "name": LLAMA_CAPABILITY_NAME,
            "category": "retrieval",
            "status": "needs_key",
            "detail": "组件已安装，但尚未配置可用的 Embedding 模型；当前自动使用本地 BM25",
        }
    if not release_enabled:
        return {
            "id": "llama_index",
            "name": LLAMA_CAPABILITY_NAME,
            "category": "retrieval",
            "status": "disabled",
            "detail": f"Embedding 已配置，但诊断开关 {HYBRID_RETRIEVAL_RELEASE_ENV} 已显式禁用",
        }
    if not adapter_available:
        return {
            "id": "llama_index",
            "name": LLAMA_CAPABILITY_NAME,
            "category": "retrieval",
            "status": "disabled",
            "detail": "尚未注册经过验收的向量检索适配器；当前使用本地 BM25",
        }
    return {
        "id": "llama_index",
        "name": LLAMA_CAPABILITY_NAME,
        "category": "retrieval",
        "status": "ready",
        "detail": "SQLite FTS5 BM25 与 LlamaIndex 向量结果使用倒数排名融合",
    }


def _embedding_is_ready(value: EmbeddingReadiness) -> bool:
    try:
        return bool(value() if callable(value) else value)
    except Exception:
        # Capability checks must never take the offline BM25 path down.
        return False


def _validate_citation_hit(item: Mapping[str, Any]) -> dict[str, Any]:
    """Require the fields needed to build a version-pinned source citation."""

    result = dict(item)
    required = ("sourceId", "sourceVersionId", "chunkId", "quoteHash", "text")
    missing = [key for key in required if not str(result.get(key) or "").strip()]
    if missing:
        raise ValueError(f"retrieval result lacks citation fields: {', '.join(missing)}")
    return result


class HybridRetrievalAdapter:
    """Fuse injected vector results with BM25 and fail closed to BM25.

    The prerequisite checks are repeated for every call, so changing or
    disabling an embedding profile takes effect without restarting the service.
    Runtime vector failures are recorded for truthful capability diagnostics but
    never escape into ordinary knowledge search.
    """

    def __init__(
        self,
        vector_retriever: VectorRetriever,
        *,
        embedding_configured: EmbeddingReadiness,
        release_enabled: bool,
        module_finder: ModuleFinder = find_spec,
    ) -> None:
        self._vector_retriever = vector_retriever
        self._embedding_configured = embedding_configured
        self._release_enabled = bool(release_enabled)
        self._module_finder = module_finder
        self._state_lock = Lock()
        self._last_error: str | None = None

    def capability(self) -> dict[str, Any]:
        result = llama_index_capability(
            embedding_configured=_embedding_is_ready(self._embedding_configured),
            release_enabled=self._release_enabled,
            adapter_available=True,
            module_finder=self._module_finder,
        )
        with self._state_lock:
            last_error = self._last_error
        if result["status"] == "ready" and last_error:
            return {
                **result,
                "degraded": True,
                "detail": "混合检索前置条件就绪，但上次向量调用失败；该次请求已自动降级为本地 BM25",
            }
        return {**result, "degraded": False}

    def search(
        self,
        query: str,
        *,
        bm25_hits: Sequence[Mapping[str, Any]],
        knowledge_base_ids: list[str] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        fallback = [dict(item) for item in bm25_hits[:limit]]
        if self.capability()["status"] != "ready":
            return fallback
        try:
            # BM25 hits are validated as well: fusion must never strip or create
            # citations that cannot resolve to an immutable source version.
            lexical = [_validate_citation_hit(item) for item in bm25_hits]
            vector = [
                _validate_citation_hit(item)
                for item in self._vector_retriever.retrieve(
                    query,
                    knowledge_base_ids=knowledge_base_ids,
                    limit=limit,
                )
            ]
            fused = reciprocal_rank_fusion([lexical, vector], limit=limit)
        except Exception as error:
            with self._state_lock:
                self._last_error = f"{type(error).__name__}: {error}"
            return fallback
        with self._state_lock:
            self._last_error = None
        return fused


def build_hybrid_retrieval_adapter(
    vector_retriever: VectorRetriever,
    *,
    embedding_configured: EmbeddingReadiness,
    environment: Mapping[str, str] | None = None,
    module_finder: ModuleFinder = find_spec,
) -> HybridRetrievalAdapter:
    """Build the gated adapter; optional packages remain lazily imported."""

    return HybridRetrievalAdapter(
        vector_retriever,
        embedding_configured=embedding_configured,
        release_enabled=hybrid_retrieval_release_enabled(environment),
        module_finder=module_finder,
    )


def _result_identity(item: Mapping[str, Any]) -> str:
    for key in ("chunk_id", "chunkId", "id"):
        value = item.get(key)
        if value is not None and str(value).strip():
            return str(value)
    raise ValueError("retrieval result needs a stable identity: chunk_id, chunkId, or id")


def reciprocal_rank_fusion(
    ranked_lists: Sequence[Sequence[Mapping[str, Any]]],
    *,
    limit: int = 20,
    rank_constant: int = 60,
) -> list[dict[str, Any]]:
    """Fuse ranked result lists without mixing incomparable raw scores.

    Duplicate identities inside one retriever contribute only their highest
    rank. Ties are deterministic by first appearance and then identity.
    """

    if limit < 0:
        raise ValueError("limit must be non-negative")
    if rank_constant < 1:
        raise ValueError("rank_constant must be positive")
    if limit == 0:
        return []

    fused: dict[str, dict[str, Any]] = {}
    first_seen = 0
    for retriever_index, ranked in enumerate(ranked_lists):
        seen_in_retriever: set[str] = set()
        for rank, item in enumerate(ranked, start=1):
            identity = _result_identity(item)
            if identity in seen_in_retriever:
                continue
            seen_in_retriever.add(identity)
            state = fused.get(identity)
            if state is None:
                state = {
                    "item": dict(item),
                    "score": 0.0,
                    "ranks": {},
                    "first_seen": first_seen,
                }
                fused[identity] = state
                first_seen += 1
            state["score"] += 1.0 / (rank_constant + rank)
            state["ranks"][str(retriever_index)] = rank

    ordered = sorted(
        fused.items(),
        key=lambda pair: (-pair[1]["score"], pair[1]["first_seen"], pair[0]),
    )
    results: list[dict[str, Any]] = []
    for _, state in ordered[:limit]:
        result = dict(state["item"])
        result["fusion_score"] = state["score"]
        result["fusion_ranks"] = state["ranks"]
        results.append(result)
    return results
