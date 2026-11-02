"""FastAPI application factory for ResearchApp's local service."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.parser import BytesParser
from email.policy import default as email_policy
import json
import ipaddress
import os
from pathlib import Path
from threading import RLock
from typing import AsyncIterator, Any
from uuid import uuid4

try:
    from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
    from fastapi.responses import StreamingResponse
    from fastapi.middleware.cors import CORSMiddleware
    from starlette.middleware.trustedhost import TrustedHostMiddleware
except ImportError as error:  # pragma: no cover - exercised by CLI doctor instead
    raise RuntimeError("FastAPI is required to run the HTTP service; install researchapp-workbench[server]") from error

from .backup import (
    BackupValidationError,
    RestoreError,
    cancel_staged_restore,
    create_backup,
    initialize_repository_safely,
    list_managed_backups,
    managed_backup_path,
    stage_restore,
    staged_restore_status,
    verify_managed_backup,
)
from .ai_mode import apply_ai_mode, build_ai_mode_context
from .config import Settings, data_root_fingerprint
from .content_store import ContentStore
from .database import Database, SCHEMA_VERSION
from .errors import Conflict, NotFound, ValidationFailure
from .jobs import JobWorker
from .repository import (
    Repository,
    TERMINAL_JOB_STATUSES,
    job_state_etag,
    proposal_state_etag,
)
from .providers import (
    OpenAICompatibleProvider,
    ProviderProbe,
    ProviderProbeResult,
    ProviderResult,
    ProviderUnavailable,
    TextProvider,
)
from .retrieval import (
    build_hybrid_retrieval_adapter,
    hybrid_retrieval_release_enabled,
    llama_index_capability,
)
from .schemas import (
    AIEditRequest,
    AIProposalAccept,
    AIProposalCreate,
    AssetRefInput,
    AssetVersionPreview,
    BackupRestoreSchedule,
    BlockMove,
    BookBlockCreate,
    BookBlockRegenerate,
    BookBlockUpdate,
    BookCreate,
    BookFlashcardReview,
    BookPageNoteWrite,
    BookQuizAnswer,
    BookUpdate,
    DocumentCreate,
    DocumentUpdate,
    EntryCreate,
    EntryUpdate,
    IndexBuild,
    KnowledgeBaseCreate,
    KnowledgeBaseUpdate,
    KnowledgeSourcePreview,
    KnowledgeSourceRecord,
    LegacyWritingMigrationPayload,
    MasteryPathCreate,
    MasteryPathUpdate,
    MasteryGoalCreate,
    MasteryGoalUpdate,
    MigrationPayload,
    ModelProfilePut,
    ModelSecretWrite,
    NotebookCreate,
    NotebookRecordCreate,
    NotebookRecordUpdate,
    NotebookUpdate,
    PageChatRequest,
    ProposalConfirm,
    PersonaCreate,
    PersonaUpdate,
    QuestionCreate,
    QuestionAttemptCreate,
    QuestionUpdate,
    ResearchQAMessageCreate,
    ResearchQAMessageUpdate,
    ResearchQASessionCreate,
    ResearchQASessionUpdate,
    ResearchSkillCreate,
    ResearchSkillUpdate,
    ReadingProgressUpdate,
    SpineConfirm,
    TrashPurgeConfirm,
    WebSearchConfigPut,
    WorkspaceCreate,
    WorkspaceActivityItem,
    WorkspaceAssetBindingRecord,
    WorkspaceAssetBindingUpdate,
    WorkspaceUpdate,
)
from .product_repository import source_logical_path
from .secrets import SecretStore
from .security import (
    SESSION_COOKIE,
    SESSION_HEADER,
    load_additional_browser_origin,
    load_or_create_session_token,
    token_matches,
)
from .trash import TrashPurgeService
from .vector_index import LlamaIndexVectorIndex
from .web_search import (
    HttpWebSearchProvider,
    WEB_SEARCH_PROFILE_ID,
    WebSearchProvider,
    web_result_anchor,
)


ALLOWED_BROWSER_ORIGINS = {
    "http://127.0.0.1:3782",
    "http://localhost:3782",
    "http://127.0.0.1:5173",
    "http://localhost:5173",
}

KNOWLEDGE_SOURCE_MULTIPART_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "logicalFolder": {
                            "type": "string",
                            "maxLength": 1024,
                            "description": (
                                "Optional POSIX-style logical folder. It is metadata only "
                                "and is never resolved as a filesystem path."
                            ),
                        },
                    },
                }
            }
        },
    }
}

KNOWLEDGE_SOURCE_REPLACEMENT_MULTIPART_SCHEMA = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}


def build_repository(settings: Settings) -> Repository:
    repository = Repository(Database(settings.database_path), ContentStore(settings.content_dir))
    initialize_repository_safely(repository, settings.data_dir)
    return repository


def create_app(
    *,
    data_dir: str | Path | None = None,
    repository: Repository | None = None,
    secret_store: SecretStore | None = None,
    provider_adapter: TextProvider | None = None,
    provider_probe_adapter: ProviderProbe | None = None,
    web_search_adapter: WebSearchProvider | None = None,
    job_worker: JobWorker | None = None,
    start_worker: bool = True,
) -> FastAPI:
    settings = Settings.from_environment(data_dir)
    allowed_browser_origins = set(ALLOWED_BROWSER_ORIGINS)
    additional_browser_origin = load_additional_browser_origin()
    if additional_browser_origin:
        allowed_browser_origins.add(additional_browser_origin)
    resolved_secret_store = secret_store or SecretStore()
    repo = repository or build_repository(settings)
    repo.ensure_default_model_profiles()

    def resolve_embedding_profile() -> dict[str, Any] | None:
        """Resolve one enabled profile without ever exposing its secret."""

        for profile in repo.list_model_profiles():
            if not profile["enabled"] or not profile.get("embedding_model"):
                continue
            secret = resolved_secret_store.resolve(
                profile["id"], provider=profile["provider"], base_url=profile["base_url"]
            )
            if profile["provider"] not in {"ollama", "lm_studio"} and not secret:
                continue
            return {**profile, "api_key": secret}
        return None

    if getattr(repo, "vector_index", None) is None:
        repo.vector_index = LlamaIndexVectorIndex(
            repo.database,
            settings.data_dir / "vector-indexes",
            resolve_embedding_profile,
        )
    if getattr(repo, "retrieval_adapter", None) is None:
        repo.retrieval_adapter = build_hybrid_retrieval_adapter(
            repo.vector_index,
            embedding_configured=repo.vector_index.embedding_configured,
        )
    trash_service = TrashPurgeService(
        repo.database,
        repo.content_store,
        data_dir=settings.data_dir,
        vector_root=settings.data_dir / "vector-indexes",
    )
    e2e_book_compile_hold_seconds = 0.0
    if os.environ.get("RESEARCHAPP_E2E_MANAGED") == "1":
        try:
            requested_hold_ms = int(
                os.environ.get("RESEARCHAPP_E2E_BOOK_COMPILE_HOLD_MS", "0")
            )
        except ValueError:
            requested_hold_ms = 0
        e2e_book_compile_hold_seconds = min(max(requested_hold_ms, 0), 5_000) / 1_000
    worker = job_worker or JobWorker(
        repo,
        {
            "knowledge_parse": repo.execute_knowledge_parse_job,
            "knowledge_index": repo.execute_knowledge_index_job,
            "book_compile": repo.execute_book_compile_job,
        },
        claim_hold_seconds=e2e_book_compile_hold_seconds,
        claim_hold_kinds={"book_compile"} if e2e_book_compile_hold_seconds else set(),
    )
    boot_id = uuid4().hex

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            recovered_gc = trash_service.retry_pending_gc()
            app.state.trash_gc_startup = {
                "status": "ready",
                "pending_items": recovered_gc["pendingItems"],
                "failed_items": recovered_gc["failedItems"],
            }
        except Exception as error:
            # Physical cleanup follows the committed database transaction and
            # must never make the authoritative store unavailable. The exact
            # filesystem error remains local and is not exposed by health.
            app.state.trash_gc_startup = {
                "status": "needs_attention",
                "error": type(error).__name__,
            }
        if start_worker:
            repo.recover_interrupted_jobs()
            worker.start()
        try:
            yield
        finally:
            if worker.running:
                worker.stop()

    app = FastAPI(
        title="ResearchApp Local API",
        version="2.0.0a1",
        description="Single-user local research workbench API. Secrets are never returned by this API.",
        lifespan=lifespan,
    )
    app.state.repository = repo
    app.state.settings = settings
    app.state.boot_id = boot_id
    app.state.secret_store = resolved_secret_store
    app.state.provider_adapter = provider_adapter or OpenAICompatibleProvider()
    app.state.provider_probe_adapter = provider_probe_adapter or OpenAICompatibleProvider(
        probe_timeout=2.0
    )
    app.state.provider_probe_cache = {}
    app.state.web_search_adapter = web_search_adapter or HttpWebSearchProvider()
    app.state.web_search_probe_cache = {}
    app.state.model_profile_lock = RLock()
    app.state.web_search_lock = RLock()
    app.state.backup_lock = RLock()
    app.state.session_token = load_or_create_session_token(settings.data_dir)
    app.state.job_worker = worker
    app.state.trash_service = trash_service
    app.state.trash_gc_startup = {"status": "pending"}
    app.add_middleware(
        CORSMiddleware,
        allow_origins=sorted(allowed_browser_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "If-Match", SESSION_HEADER],
        expose_headers=["ETag"],
    )
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "testserver"],
    )

    @app.middleware("http")
    async def protect_local_session(request: Request, call_next):
        client_host = request.client.host if request.client else ""
        try:
            client_is_loopback = ipaddress.ip_address(client_host).is_loopback
        except ValueError:
            client_is_loopback = client_host == "testclient"
        if not client_is_loopback:
            return Response(
                content=json.dumps({"error": "loopback_required", "message": "ResearchApp API is local-only"}),
                status_code=403,
                media_type="application/json",
            )
        origin = request.headers.get("origin")
        if origin and origin not in allowed_browser_origins:
            return Response(
                content=json.dumps({"error": "origin_forbidden", "message": "Browser origin is not allowed"}),
                status_code=403,
                media_type="application/json",
            )
        path = request.url.path
        bootstrap = path in {"/", "/health", "/api/v1/health", "/api/v1/session", "/docs", "/openapi.json"}
        if request.method != "OPTIONS" and path.startswith(("/api/", "/data/")) and not bootstrap:
            supplied = request.headers.get(SESSION_HEADER) or request.cookies.get(SESSION_COOKIE)
            if not token_matches(app.state.session_token, supplied):
                return Response(
                    content=json.dumps({"error": "session_required", "message": "Local session bootstrap is required"}),
                    status_code=401,
                    media_type="application/json",
                    headers={"Cache-Control": "no-store"},
                )
        return await call_next(request)

    @app.exception_handler(NotFound)
    async def not_found_handler(_request: Request, error: NotFound):
        return Response(
            content=json.dumps({"error": "not_found", "message": str(error)}, ensure_ascii=False),
            status_code=404,
            media_type="application/json",
        )

    @app.exception_handler(Conflict)
    async def conflict_handler(_request: Request, error: Conflict):
        return Response(
            content=json.dumps({"error": error.code, "message": str(error)}, ensure_ascii=False),
            status_code=409,
            media_type="application/json",
        )

    @app.exception_handler(ValidationFailure)
    async def validation_handler(_request: Request, error: ValidationFailure):
        return Response(
            content=json.dumps({"error": "validation_error", "message": str(error)}, ensure_ascii=False),
            status_code=422,
            media_type="application/json",
        )

    @app.exception_handler(BackupValidationError)
    async def backup_validation_handler(_request: Request, error: BackupValidationError):
        return Response(
            content=json.dumps(
                {"error": "backup_validation_error", "message": str(error)},
                ensure_ascii=False,
            ),
            status_code=422,
            media_type="application/json",
        )

    @app.exception_handler(RestoreError)
    async def restore_conflict_handler(_request: Request, error: RestoreError):
        return Response(
            content=json.dumps(
                {"error": "restore_conflict", "message": str(error)},
                ensure_ascii=False,
            ),
            status_code=409,
            media_type="application/json",
        )

    @app.exception_handler(ProviderUnavailable)
    async def provider_unavailable_handler(_request: Request, error: ProviderUnavailable):
        return Response(
            content=json.dumps({"error": error.code, "code": error.code, "message": str(error)}, ensure_ascii=False),
            status_code=503,
            media_type="application/json",
        )

    def with_etag(record: dict, response: Response) -> dict:
        response.headers["ETag"] = repo.etag(record)
        return record

    def with_workspace_binding_etag(record: dict, response: Response) -> dict:
        response.headers["ETag"] = str(record["etag"])
        return record

    def backup_etag(archive_sha256: str) -> str:
        return f'"{archive_sha256}"'

    def require_backup_etag(
        if_match: str | None,
        archive_sha256: str,
        *,
        stale_code: str = "stale_backup",
    ) -> None:
        if if_match is None:
            raise Conflict("if_match_required", "If-Match is required for backup changes")
        if if_match.strip() != backup_etag(archive_sha256):
            raise Conflict(stale_code, "The backup or pending restore has changed")

    def present_backup_catalog_item(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "filename": item["filename"],
            "bytes": item["bytes"],
            "modifiedAt": item["modified_at"],
        }

    def present_backup_verification(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "filename": item["filename"],
            "archiveSha256": item["archive_sha256"],
            "format": item["format"],
            "createdAt": item["created_at"],
            "schemaVersion": item["schema_version"],
            "membersVerified": item["members_verified"],
            "counts": item["counts"],
            "secretsIncluded": item["secrets_included"],
        }

    def present_pending_restore(item: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": item["status"],
            "filename": item["filename"],
            "archiveSha256": item["archive_sha256"],
            "requestedAt": item["requested_at"],
            "restartRequired": item["restart_required"],
        }

    def present_document(record: dict[str, Any], *, summary: bool = False) -> dict[str, Any]:
        result = dict(record)
        result.update({
            "revisionId": record["current_revision_id"],
            "contentHash": record["content_hash"],
            "createdAt": record["created_at"],
            "updatedAt": record["updated_at"],
            "excerpt": record["content"].replace("\n", " ")[:180],
        })
        if summary:
            for key in ("content", "assets", "created_at", "updated_at", "current_revision_id", "content_hash"):
                result.pop(key, None)
        return result

    def present_job(record: dict[str, Any]) -> dict[str, Any]:
        result = dict(record)
        result.update({"createdAt": record["created_at"], "updatedAt": record["updated_at"]})
        result["etag"] = job_state_etag(record)
        payload_result = record.get("result") or {}
        result["resultId"] = payload_result.get("resultId") or payload_result.get("index_version_id") or payload_result.get("book_id")
        return result

    def present_proposal(record: dict[str, Any]) -> dict[str, Any]:
        status = {
            "pending": "proposed", "accepted": "accepted",
            "rejected": "rejected", "undone": "undone",
        }.get(record["status"], record["status"])
        citations = record.get("citations", [])
        change_blocks = [
            {
                "id": block["id"],
                "from": block["start"],
                "to": block["end"],
                "originalText": block["original_text"],
                "replacement": block["replacement"],
                "citationIds": block.get("citation_ids", []),
            }
            for block in record.get("change_blocks", [])
        ]
        return {
            **record,
            "documentId": record["document_id"], "baseRevisionId": record["base_revision_id"],
            "baseHash": record["base_hash"], "status": status,
            "selection": {"from": record["selection_start"], "to": record["selection_end"], "text": record["original_text"]},
            "citations": citations, "changeBlocks": change_blocks,
            "createdAt": record["created_at"],
            "etag": proposal_state_etag(record),
        }

    def document_expected_revision(document_id: str, token: str | None) -> int:
        if not token:
            raise Conflict("if_match_required", "If-Match is required for updates")
        raw = token.strip().removeprefix("W/").strip('"')
        current = repo.get_document(document_id)
        if raw == current["current_revision_id"]:
            return int(current["revision"])
        return repo.expected_revision(token)

    def profile_secret_status(profile: dict[str, Any]) -> dict[str, str | bool]:
        return app.state.secret_store.status(
            profile["id"], provider=profile["provider"], base_url=profile["base_url"]
        )

    def profile_configuration_status(
        profile: dict[str, Any], secret_status: dict[str, str | bool]
    ) -> str:
        if not profile["enabled"]:
            return "disabled"
        if not profile.get("base_url") or not profile.get("model"):
            return "not_configured"
        if (
            profile["provider"] not in {"ollama", "lm_studio"}
            and not bool(secret_status.get("configured"))
        ):
            return "needs_key"
        return "configured"

    def cached_profile_probe(profile: dict[str, Any]) -> dict[str, Any] | None:
        cached = app.state.provider_probe_cache.get(profile["id"])
        if not isinstance(cached, dict):
            return None
        if cached.get("etag") != repo.model_profile_etag(profile):
            return None
        result = cached.get("result")
        return result if isinstance(result, dict) else None

    def present_model_profile(profile: dict[str, Any]) -> dict[str, Any]:
        result = dict(profile)
        secret_status = profile_secret_status(profile)
        etag = repo.model_profile_etag(profile)
        probe = cached_profile_probe(profile)
        connection_status = (
            str(probe.get("status"))
            if probe is not None
            else profile_configuration_status(profile, secret_status)
        )
        result.update({
            "secret": secret_status,
            "etag": etag,
            "connection_status": connection_status,
            "ready": bool(probe and probe.get("chat_status") == "ready"),
        })
        if probe is not None:
            result["last_probe"] = probe
        return result

    def sanitized_probe_failure() -> ProviderProbeResult:
        return ProviderProbeResult(
            status="unreachable",
            configured=True,
            reachable=False,
            chat_status="unreachable",
            embedding_status="unreachable",
            checked_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
                "+00:00", "Z"
            ),
            latency_ms=0,
            detail="模型端点诊断失败；未保存第三方异常详情。",
        )

    def present_probe(profile: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
        return {
            "profileId": profile["id"],
            "status": result["status"],
            "configured": bool(result["configured"]),
            "reachable": bool(result["reachable"]),
            "chat": {"status": result["chat_status"]},
            "embedding": {
                "status": result["embedding_status"],
                "configured": bool(profile.get("embedding_model")),
            },
            "checkedAt": result["checked_at"],
            "latencyMs": int(result["latency_ms"]),
            "detail": result["detail"],
            **({"httpStatus": int(result["http_status"])} if result.get("http_status") is not None else {}),
            "etag": repo.model_profile_etag(profile),
        }

    def web_search_secret_status(config: dict[str, Any]) -> dict[str, str | bool]:
        return app.state.secret_store.status(
            WEB_SEARCH_PROFILE_ID,
            provider=str(config["provider"]),
            base_url=str(config["base_url"]),
        )

    def cached_web_search_probe(config: dict[str, Any]) -> dict[str, Any] | None:
        cached = app.state.web_search_probe_cache
        if not isinstance(cached, dict):
            return None
        if cached.get("etag") != repo.web_search_config_etag(config):
            return None
        result = cached.get("result")
        return result if isinstance(result, dict) else None

    def web_search_configuration_status(
        config: dict[str, Any],
        secret_status: dict[str, str | bool],
    ) -> str:
        if not config["enabled"]:
            return "disabled"
        if config["provider"] == "tavily" and not secret_status.get("configured"):
            return "needs_key"
        return "configured"

    def present_web_search_config(config: dict[str, Any]) -> dict[str, Any]:
        etag = repo.web_search_config_etag(config)
        secret_status = web_search_secret_status(config)
        probe = cached_web_search_probe(config)
        status = (
            str(probe.get("status"))
            if probe is not None
            else web_search_configuration_status(config, secret_status)
        )
        return {
            "provider": config["provider"],
            "baseUrl": config["base_url"],
            "enabled": bool(config["enabled"]),
            "revision": int(config["revision"]),
            "updatedAt": config.get("updated_at"),
            "secret": secret_status,
            "status": status,
            "ready": status == "ready",
            "etag": etag,
            **({"lastProbe": probe} if probe is not None else {}),
        }

    def provider_profile(profile_id: str) -> tuple[dict[str, Any], str | None]:
        profile = repo.get_model_profile(profile_id)
        if not profile["enabled"]:
            raise ProviderUnavailable("model profile is disabled", code="provider_not_configured")
        secret = app.state.secret_store.resolve(
            profile_id, provider=profile["provider"], base_url=profile["base_url"]
        )
        provider_name = str(profile["provider"])
        if provider_name not in {"ollama", "lm_studio"} and not secret:
            raise ProviderUnavailable("model profile has no API key", code="provider_key_missing")
        if not profile.get("model") or not profile.get("base_url"):
            raise ProviderUnavailable("model profile needs model and base URL", code="provider_not_configured")
        return profile, secret

    def generate(*, operation: str, prompt: str, profile_id: str,
                 context: list[dict[str, Any]] | None = None) -> ProviderResult:
        profile, secret = provider_profile(profile_id)
        ai_mode = build_ai_mode_context(repo)
        generated = app.state.provider_adapter.generate(
            operation=operation, prompt=apply_ai_mode(prompt, ai_mode),
            profile=profile, api_key=secret, context=context,
        )
        return ProviderResult(
            text=generated.text,
            citations=generated.citations,
            trace=[*ai_mode.trace, *generated.trace],
        )

    def search_web(query: str, *, limit: int = 5) -> list[Any]:
        config = repo.get_web_search_config()
        if not config["enabled"]:
            raise ProviderUnavailable(
                "Web search is disabled", code="web_search_unavailable"
            )
        secret = app.state.secret_store.resolve(
            WEB_SEARCH_PROFILE_ID,
            provider=str(config["provider"]),
            base_url=str(config["base_url"]),
        )
        if config["provider"] == "tavily" and not secret:
            raise ProviderUnavailable(
                "Tavily API key is missing", code="web_search_key_missing"
            )
        results = app.state.web_search_adapter.search(
            query=query,
            config=config,
            api_key=secret,
            limit=limit,
        )
        now = datetime.now(timezone.utc).isoformat(
            timespec="milliseconds"
        ).replace("+00:00", "Z")
        app.state.web_search_probe_cache = {
            "etag": repo.web_search_config_etag(config),
            "result": {
                "status": "ready",
                "reachable": True,
                "checked_at": now,
                "latency_ms": 0,
                "detail": "Web search completed successfully.",
            },
        }
        return results

    def execute_book_block_regenerate_job(job: dict[str, Any]) -> dict[str, Any]:
        try:
            repo.assert_job_active(job["id"])
            prepared = repo.prepare_book_block_regeneration(job)
            block = prepared["block"]
            if prepared.get("recovered"):
                return {"resultId": block["id"], "book_id": prepared["book_id"], "recovered": True}
            if prepared.get("generation_mode") == "ai_enhanced":
                repo.set_job_progress(
                    job["id"], stage="model", progress=0.45,
                    message="Generating an explicitly requested AI enhancement",
                )
                generated = generate(
                    operation="book_block_regenerate",
                    prompt=(
                        f"Regenerate this {block['type']} book block while preserving its factual scope:\n"
                        f"{block['content'] or '(the previous block failed before content was produced)'}"
                    ),
                    profile_id=str(prepared["profile_id"]),
                    context=prepared["context"],
                )
                result_text = generated.text
                generation_trace = generated.trace
            else:
                repo.set_job_progress(
                    job["id"], stage="local_fallback", progress=0.45,
                    message="Rebuilding locally from the approved source snapshot (no AI model used)",
                )
                result_text = repo.deterministic_book_block_regeneration(prepared)
                generation_trace = ["generation:deterministic_local"]
            repo.assert_job_active(job["id"])
        except Exception as error:
            try:
                repo.finish_book_block_regeneration(job, error=str(error))
            except (Conflict, NotFound):
                # A concurrent edit/delete already superseded this retry.
                pass
            raise
        repo.finish_book_block_regeneration(job, content=result_text)
        return {
            "resultId": block["id"], "book_id": prepared["book_id"],
            "trace": generation_trace,
        }

    worker.register("book_block_regenerate", execute_book_block_regenerate_job)

    def execute_ai_edit_job(job: dict[str, Any]) -> dict[str, Any]:
        recovered = repo.get_ai_proposal_for_job(job["id"])
        if recovered is not None:
            return {"resultId": recovered["id"], "proposal_id": recovered["id"], "recovered": True}
        payload = job.get("payload") or {}
        repo.set_job_progress(job["id"], stage="validating", progress=0.1,
                              message="Validating document revision")
        document_id = str(payload.get("document_id") or "")
        base_revision_id = str(payload.get("base_revision_id") or "")
        base_hash = str(payload.get("base_hash") or "")
        selection = payload.get("selection") or {}
        start, end = int(selection.get("start", 0)), int(selection.get("end", 0))
        original_text = str(selection.get("text") or "")
        document = repo.get_document(document_id)
        if document["current_revision_id"] != base_revision_id or document["content_hash"] != base_hash:
            raise Conflict("stale_revision")
        if start < 0 or end < start or end > len(document["content"]):
            raise ValidationFailure("selection is outside the document")
        if document["content"][start:end] != original_text:
            raise Conflict("selection_mismatch")
        web_results: list[Any] = []
        if bool(payload.get("use_web")):
            repo.set_job_progress(
                job["id"], stage="web_search", progress=0.2,
                message="Searching the explicitly configured Web provider",
            )
            web_query = (
                str(payload.get("instruction") or "").strip()
                or original_text.strip()
                or document["title"]
            )
            web_results = search_web(web_query, limit=5)
        knowledge_base_ids = [str(item) for item in payload.get("knowledge_base_ids") or []]
        context_hits = repo.search_knowledge(
            original_text or str(payload.get("instruction") or "") or document["title"],
            knowledge_base_ids=knowledge_base_ids,
            limit=6,
        ) if knowledge_base_ids else []
        asset_context = repo.resolve_document_asset_context(document)
        web_context = [
            {
                "text": f"{result.title}\n{result.content}\nURL: {result.url}",
                "anchors": [web_result_anchor(result)],
            }
            for result in web_results
        ]
        provider_context = [*asset_context["context"], *context_hits, *web_context]
        mode = str(payload.get("mode") or "")
        mode_instruction = {
            "rewrite": "Rewrite", "shorten": "Shorten", "expand": "Expand",
            "continue": "Continue", "polish": "Polish for academic clarity",
            "custom": "Follow the instruction",
        }.get(mode)
        if mode_instruction is None:
            raise ValidationFailure("unsupported AI edit mode")
        instruction = str(payload.get("instruction") or "")
        prompt = (
            f"{mode_instruction} the selected Markdown text.\n"
            f"Instruction: {instruction or 'Preserve scientific meaning.'}\n"
            f"Selected text:\n{original_text}"
        )
        repo.set_job_progress(job["id"], stage="provider", progress=0.35,
                              message="Waiting for configured model provider")
        repo.assert_job_active(job["id"])
        generated = generate(
            operation=f"ai_edit:{mode}", prompt=prompt,
            profile_id=str(payload.get("model_profile_id") or ""), context=provider_context,
        )
        repo.assert_job_active(job["id"])
        repo.set_job_progress(job["id"], stage="persisting", progress=0.9,
                              message="Persisting review proposal")
        citations = [
            {"id": hit["id"], "label": hit["filename"], "excerpt": hit["text"][:240],
             "sourceKind": "knowledge_source",
             "anchor": {"sourceId": hit["sourceId"], "sourceVersionId": hit["sourceVersionId"],
                        "page": hit["page"], "chunkId": hit["chunkId"],
                        **({"startOffset": hit["startOffset"]} if hit.get("startOffset") is not None else {}),
                        **({"endOffset": hit["endOffset"]} if hit.get("endOffset") is not None else {}),
                        "quoteHash": hit["quoteHash"]}}
            for hit in context_hits
        ]
        web_citations = [
            {
                "id": f"web-{index + 1}",
                "label": result.title,
                "excerpt": result.content[:240],
                "externalUrl": result.url,
                "anchor": web_result_anchor(result),
            }
            for index, result in enumerate(web_results)
        ]
        resolved_citations = [
            *asset_context["citations"],
            *citations,
            *web_citations,
            *generated.citations,
        ]
        unique_citations: list[dict[str, Any]] = []
        seen_citations: set[tuple[str, str, str, str]] = set()
        for citation in resolved_citations:
            anchor = citation.get("anchor") if isinstance(citation, dict) else None
            if not isinstance(anchor, dict):
                # Provider-returned citations without a verifiable SourceAnchor
                # remain visible, but the UI will mark them as unpreviewable.
                unique_citations.append(citation)
                continue
            identity = (
                str(citation.get("sourceKind") or "unknown"),
                str(anchor.get("sourceId") or ""),
                str(anchor.get("sourceVersionId") or ""),
                str(anchor.get("chunkId") or anchor.get("page") or anchor.get("quoteHash") or ""),
            )
            if identity in seen_citations:
                continue
            seen_citations.add(identity)
            unique_citations.append(citation)
        proposal = repo.create_ai_proposal(
            document_id, base_revision_id=base_revision_id, base_hash=base_hash,
            mode=mode, selection_start=start, selection_end=end,
            original_text=original_text, replacement=generated.text,
            instruction=instruction, citations=unique_citations,
            job_id=job["id"],
        )
        return {
            "resultId": proposal["id"], "proposal_id": proposal["id"],
            "trace": [
                *asset_context["trace"],
                *(
                    [f"web_search:{repo.get_web_search_config()['provider']}:{len(web_results)}"]
                    if web_results else []
                ),
                *generated.trace,
            ],
        }

    def execute_page_chat_job(job: dict[str, Any]) -> dict[str, Any]:
        prepared = repo.prepare_page_chat_job(job)
        if prepared.get("recovered"):
            message = prepared["message"]
            return {"resultId": message["id"], "message_id": message["id"], "recovered": True}
        context = prepared["context"]
        repo.set_job_progress(job["id"], stage="provider", progress=0.35,
                              message="Waiting for configured model provider")
        result = generate(
            operation="page_chat",
            prompt=(
                "Answer only from the supplied current-page and explicitly selected source context. "
                "If it is insufficient, say so.\nQuestion: " + str(prepared["message"])
            ),
            profile_id=str(prepared["model_profile_id"]), context=context,
        )
        repo.assert_job_active(job["id"])
        repo.set_job_progress(job["id"], stage="persisting", progress=0.9,
                              message="Persisting Page Chat answer")
        citations: list[dict[str, Any]] = []
        source_refs = {
            str(ref.get("id") or ""): ref
            for ref in repo.get_book(str(prepared["book_id"])).get("sourceRefs", [])
            if isinstance(ref, dict)
        }
        for index, item in enumerate(context):
            for anchor_index, anchor in enumerate(item.get("anchors", [])):
                source_ref = source_refs.get(str(anchor.get("sourceId") or ""), {})
                citations.append({
                    "id": f"page-anchor-{index}-{anchor_index}",
                    "label": str(source_ref.get("title") or "当前页或明确来源"),
                    **({"sourceKind": source_ref["kind"]} if source_ref.get("kind") else {}),
                    "excerpt": item["text"][:200],
                    "anchor": anchor,
                })
        message = repo.finish_page_chat_job(
            job, content=result.text, citations=[*citations, *result.citations]
        )
        return {
            "resultId": message["id"], "message_id": message["id"],
            "trace": result.trace,
        }

    worker.register("ai_edit", execute_ai_edit_job)
    worker.register("page_chat", execute_page_chat_job)

    @app.get("/api/v1/health")
    def health() -> dict:
        return {
            "status": "ok",
            "service": "researchapp-v2",
            "version": "2.0.0a1",
            "schema_version": SCHEMA_VERSION,
            "instance": {
                "identity_version": "data-root-sha256-v1",
                "data_root_fingerprint": data_root_fingerprint(settings.data_dir),
                "boot_id": boot_id,
            },
            "worker": {
                "enabled": start_worker,
                "running": worker.running,
                "last_error": worker.last_error,
            },
            "trash_gc": app.state.trash_gc_startup,
        }

    app.add_api_route("/health", health, methods=["GET"], include_in_schema=False)

    @app.get("/api/v1/session", include_in_schema=False)
    def bootstrap_session(response: Response) -> dict[str, str]:
        response.set_cookie(
            SESSION_COOKIE,
            app.state.session_token,
            httponly=True,
            samesite="strict",
            secure=False,
            path="/",
            max_age=31_536_000,
        )
        response.headers["Cache-Control"] = "no-store"
        return {"status": "ready"}

    @app.get("/api/v1/capabilities")
    def capabilities() -> dict:
        vendor = Path(__file__).resolve().parents[1] / "vendor" / "deeptutor_upstream"
        vendor_pinned = (vendor / "UPSTREAM.json").is_file() and (vendor / "LICENSE").is_file()
        vendor_materialized = (vendor / "deeptutor").is_dir() and (vendor / "deeptutor_cli").is_dir()
        profiles = repo.list_model_profiles()
        profile_capabilities = []
        provider_statuses: dict[str, str] = {}
        embedding_structurally_configured = False
        embedding_probe_ready = False
        embedding_probe_failed = False
        for profile in profiles:
            secret_status = profile_secret_status(profile)
            base_status = profile_configuration_status(profile, secret_status)
            probe = cached_profile_probe(profile)
            status = str(probe.get("status")) if probe is not None else base_status
            capability_status = (
                "disabled" if status == "not_configured"
                else "unreachable" if status in {
                    "authentication_failed", "invalid_response", "model_missing"
                }
                else status
            )
            embedding_profile_configured = bool(
                profile.get("embedding_model") and base_status == "configured"
            )
            embedding_structurally_configured = (
                embedding_structurally_configured or embedding_profile_configured
            )
            if embedding_profile_configured and probe is not None:
                embedding_probe_ready = (
                    embedding_probe_ready or probe.get("embedding_status") == "ready"
                )
                embedding_probe_failed = (
                    embedding_probe_failed or probe.get("embedding_status") != "ready"
                )
            provider_statuses[profile["provider"]] = capability_status
            profile_capabilities.append({"id": f"model:{profile['id']}", "name": profile["name"],
                                         "category": "model", "status": capability_status,
                                         "detail": (
                                             str(probe.get("detail")) if probe is not None
                                             else "配置已保存；需在设置页显式执行无副作用连接诊断。"
                                             if base_status == "configured"
                                             else "模型配置尚未满足运行条件。"
                                         )})
        retrieval_adapter = getattr(repo, "retrieval_adapter", None)
        if retrieval_adapter is None:
            llama_index = llama_index_capability(
                embedding_configured=embedding_probe_ready,
                release_enabled=hybrid_retrieval_release_enabled(),
                adapter_available=False,
            )
        else:
            try:
                llama_index = retrieval_adapter.capability()
            except Exception:
                llama_index = {
                    "id": "llama_index",
                    "name": "混合检索（SQLite BM25 + LlamaIndex 向量）",
                    "category": "retrieval",
                    "status": "disabled",
                    "detail": "已注册的检索适配器无法报告能力；当前自动使用本地 BM25",
                    "degraded": True,
                }
        if (
            llama_index.get("status") == "ready"
            and embedding_structurally_configured
            and not embedding_probe_ready
        ):
            llama_index = {
                **llama_index,
                "status": "unreachable" if embedding_probe_failed else "configured",
                "detail": (
                    "Embedding 连接诊断未通过；当前自动使用本地 BM25"
                    if embedding_probe_failed
                    else "Embedding 已配置但尚未执行连接诊断；当前自动使用本地 BM25"
                ),
                "degraded": True,
            }
        web_config = repo.get_web_search_config()
        presented_web = present_web_search_config(web_config)
        raw_web_status = str(presented_web["status"])
        web_capability_status = (
            raw_web_status
            if raw_web_status in {
                "ready", "configured", "needs_key", "unreachable", "not_installed", "disabled"
            }
            else "unreachable"
        )
        web_detail = (
            str(presented_web["lastProbe"]["detail"])
            if isinstance(presented_web.get("lastProbe"), dict)
            else "在设置页启用并显式诊断 Tavily 或本机 SearXNG。"
        )
        capability_items = [
            *profile_capabilities,
            {"id": "bm25", "name": "本地 BM25", "category": "retrieval", "status": "ready", "detail": "SQLite FTS5，可离线工作"},
            llama_index,
            {"id": "page_index", "name": "PageIndex", "category": "retrieval", "status": "not_installed"},
            {"id": "graphrag", "name": "GraphRAG", "category": "retrieval", "status": "not_installed"},
            {"id": "lightrag", "name": "LightRAG", "category": "retrieval", "status": "not_installed"},
            {"id": "lightrag_server", "name": "LightRAG Server", "category": "retrieval", "status": "disabled"},
            {"id": "obsidian", "name": "Obsidian 接口", "category": "retrieval", "status": "disabled"},
            {"id": "pdf", "name": "PDF 解析", "category": "parser", "status": "ready" if __import__("importlib").util.find_spec("pypdf") else "not_installed"},
            {"id": "markdown", "name": "Markdown / TXT", "category": "parser", "status": "ready"},
            {
                "id": "web",
                "name": "Web 搜索",
                "category": "web",
                "status": web_capability_status,
                "detail": web_detail,
            },
        ]
        return {
            "capabilities": capability_items,
            "backend": {"status": "ready", "sqlite": True, "persisted_jobs": True},
            "deeptutor": {
                "status": "materialized" if vendor_materialized else "pinned" if vendor_pinned else "not_installed",
                "commit": "b728354",
                "source_materialized": vendor_materialized,
            },
            "providers": provider_statuses,
            "rag": {
                "bm25": "ready",
                "llama_index": next(item["status"] for item in capability_items if item["id"] == "llama_index"),
                "page_index": "disabled",
                "graphrag": "disabled",
                "lightrag": "disabled",
            },
        }

    app.add_api_route("/capabilities", capabilities, methods=["GET"], include_in_schema=False)

    @app.get("/api/v1/model-profiles")
    def list_model_profiles() -> list[dict]:
        return [present_model_profile(record) for record in repo.list_model_profiles()]

    @app.get("/api/v1/model-profiles/{profile_id}")
    def get_model_profile(profile_id: str, response: Response) -> dict:
        record = present_model_profile(repo.get_model_profile(profile_id))
        response.headers["ETag"] = str(record["etag"])
        return record

    @app.put("/api/v1/model-profiles/{profile_id}")
    def put_model_profile(
        profile_id: str,
        body: ModelProfilePut,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        with app.state.model_profile_lock:
            try:
                previous = repo.get_model_profile(profile_id)
            except NotFound:
                previous = None
            record = repo.put_model_profile(
                profile_id, name=body.name, provider=body.provider, base_url=body.base_url,
                model=body.model, embedding_model=body.embedding_model, enabled=body.enabled,
                expected_etag=if_match,
            )
            if previous is not None:
                previous_scope = SecretStore.credential_scope(previous["provider"], previous["base_url"])
                current_scope = SecretStore.credential_scope(record["provider"], record["base_url"])
                if previous_scope != current_scope:
                    try:
                        app.state.secret_store.set(
                            profile_id,
                            "",
                            provider=previous["provider"],
                            base_url=previous["base_url"],
                        )
                    except RuntimeError as error:
                        raise HTTPException(
                            status_code=503,
                            detail={"error": "keyring_unavailable", "message": str(error)},
                        ) from error
            app.state.provider_probe_cache.pop(profile_id, None)
            presented = present_model_profile(record)
            response.headers["ETag"] = str(presented["etag"])
            return presented

    @app.put("/api/v1/model-profiles/{profile_id}/secret")
    def put_model_profile_secret(
        profile_id: str,
        body: ModelSecretWrite,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        with app.state.model_profile_lock:
            profile = repo.get_model_profile(profile_id)
            repo.assert_model_profile_match(profile, if_match)
            try:
                status = app.state.secret_store.set(
                    profile_id,
                    body.api_key,
                    provider=profile["provider"],
                    base_url=profile["base_url"],
                )
            except RuntimeError as error:
                raise HTTPException(status_code=503, detail={"error": "keyring_unavailable", "message": str(error)}) from error
            touched = repo.touch_model_profile(profile_id, if_match)
            app.state.provider_probe_cache.pop(profile_id, None)
            etag = repo.model_profile_etag(touched)
            response.headers["ETag"] = etag
            return {"id": profile_id, "secret": status, "etag": etag}

    @app.delete("/api/v1/model-profiles/{profile_id}/secret")
    def delete_model_profile_secret(
        profile_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        """Delete only the keyring credential bound to the current profile scope.

        Environment credentials are intentionally read-only. The returned
        status may therefore remain ``environment`` after the keyring entry is
        removed, but neither path ever returns the credential value.
        """

        with app.state.model_profile_lock:
            profile = repo.get_model_profile(profile_id)
            repo.assert_model_profile_match(profile, if_match)
            try:
                app.state.secret_store.set(
                    profile_id,
                    "",
                    provider=profile["provider"],
                    base_url=profile["base_url"],
                )
            except RuntimeError as error:
                raise HTTPException(
                    status_code=503,
                    detail={"error": "keyring_unavailable", "message": str(error)},
                ) from error
            touched = repo.touch_model_profile(profile_id, if_match)
            app.state.provider_probe_cache.pop(profile_id, None)
            etag = repo.model_profile_etag(touched)
            status = profile_secret_status(touched)
            response.headers["ETag"] = etag
            return {"id": profile_id, "secret": status, "etag": etag}

    @app.post("/api/v1/model-profiles/{profile_id}/probe")
    def probe_model_profile(
        profile_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        with app.state.model_profile_lock:
            profile = repo.get_model_profile(profile_id)
            repo.assert_model_profile_match(profile, if_match)
            profile = dict(profile)
            etag = repo.model_profile_etag(profile)
            secret = app.state.secret_store.resolve(
                profile_id, provider=profile["provider"], base_url=profile["base_url"]
            )
        try:
            probe_result = app.state.provider_probe_adapter.probe(
                profile=profile,
                api_key=secret,
            )
        except Exception:
            probe_result = sanitized_probe_failure()
        raw_result = probe_result.as_dict()
        with app.state.model_profile_lock:
            current = repo.get_model_profile(profile_id)
            if repo.model_profile_etag(current) != etag:
                raise Conflict("stale_revision", "model profile changed while the probe was running")
            app.state.provider_probe_cache[profile_id] = {"etag": etag, "result": raw_result}
        response.headers["ETag"] = etag
        return present_probe(current, raw_result)

    @app.get("/api/v1/web-search/config")
    def get_web_search_config(response: Response) -> dict:
        presented = present_web_search_config(repo.get_web_search_config())
        response.headers["ETag"] = str(presented["etag"])
        return presented

    @app.put("/api/v1/web-search/config")
    def put_web_search_config(
        body: WebSearchConfigPut,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        with app.state.web_search_lock:
            previous = repo.get_web_search_config()
            updated = repo.put_web_search_config(
                provider=body.provider,
                base_url=body.base_url,
                enabled=body.enabled,
                expected_etag=if_match,
            )
            previous_scope = SecretStore.credential_scope(
                str(previous["provider"]), str(previous["base_url"])
            )
            current_scope = SecretStore.credential_scope(
                str(updated["provider"]), str(updated["base_url"])
            )
            if previous_scope != current_scope:
                try:
                    app.state.secret_store.set(
                        WEB_SEARCH_PROFILE_ID,
                        "",
                        provider=str(previous["provider"]),
                        base_url=str(previous["base_url"]),
                    )
                except RuntimeError as error:
                    raise HTTPException(
                        status_code=503,
                        detail={"error": "keyring_unavailable", "message": str(error)},
                    ) from error
            app.state.web_search_probe_cache = {}
            presented = present_web_search_config(updated)
            response.headers["ETag"] = str(presented["etag"])
            return presented

    @app.put("/api/v1/web-search/secret")
    def put_web_search_secret(
        body: ModelSecretWrite,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        with app.state.web_search_lock:
            config = repo.get_web_search_config()
            repo.assert_web_search_config_match(config, if_match)
            try:
                app.state.secret_store.set(
                    WEB_SEARCH_PROFILE_ID,
                    body.api_key,
                    provider=str(config["provider"]),
                    base_url=str(config["base_url"]),
                )
            except RuntimeError as error:
                raise HTTPException(
                    status_code=503,
                    detail={"error": "keyring_unavailable", "message": str(error)},
                ) from error
            touched = repo.touch_web_search_config(if_match)
            app.state.web_search_probe_cache = {}
            presented = present_web_search_config(touched)
            response.headers["ETag"] = str(presented["etag"])
            return presented

    @app.delete("/api/v1/web-search/secret")
    def delete_web_search_secret(
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        with app.state.web_search_lock:
            config = repo.get_web_search_config()
            repo.assert_web_search_config_match(config, if_match)
            try:
                app.state.secret_store.set(
                    WEB_SEARCH_PROFILE_ID,
                    "",
                    provider=str(config["provider"]),
                    base_url=str(config["base_url"]),
                )
            except RuntimeError as error:
                raise HTTPException(
                    status_code=503,
                    detail={"error": "keyring_unavailable", "message": str(error)},
                ) from error
            touched = repo.touch_web_search_config(if_match)
            app.state.web_search_probe_cache = {}
            presented = present_web_search_config(touched)
            response.headers["ETag"] = str(presented["etag"])
            return presented

    @app.post("/api/v1/web-search/probe")
    def probe_web_search(
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        with app.state.web_search_lock:
            config = repo.get_web_search_config()
            repo.assert_web_search_config_match(config, if_match)
            if not config["enabled"]:
                raise ValidationFailure("Web search must be enabled before diagnosis")
            etag = repo.web_search_config_etag(config)
            secret = app.state.secret_store.resolve(
                WEB_SEARCH_PROFILE_ID,
                provider=str(config["provider"]),
                base_url=str(config["base_url"]),
            )
        result = app.state.web_search_adapter.probe(config=config, api_key=secret).as_dict()
        with app.state.web_search_lock:
            current = repo.get_web_search_config()
            if repo.web_search_config_etag(current) != etag:
                raise Conflict(
                    "stale_revision", "Web search configuration changed during diagnosis"
                )
            app.state.web_search_probe_cache = {"etag": etag, "result": result}
            presented = present_web_search_config(current)
        response.headers["ETag"] = etag
        return presented

    @app.post("/api/v1/workspaces", status_code=201)
    def create_workspace(body: WorkspaceCreate, response: Response) -> dict:
        return with_etag(repo.create_workspace(body.name, body.description, body.metadata), response)

    @app.get("/api/v1/workspaces")
    def list_workspaces(include_deleted: bool = Query(default=False)) -> list[dict]:
        return repo.list_workspaces(include_deleted=include_deleted)

    @app.get("/api/v1/workspaces/{workspace_id}")
    def get_workspace(workspace_id: str, response: Response) -> dict:
        return with_etag(repo.get_workspace(workspace_id), response)

    @app.patch("/api/v1/workspaces/{workspace_id}")
    def update_workspace(
        workspace_id: str,
        body: WorkspaceUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.update_workspace(
            workspace_id,
            repo.expected_revision(if_match),
            name=body.name,
            description=body.description,
        )
        return with_etag(record, response)

    @app.delete("/api/v1/workspaces/{workspace_id}")
    def delete_workspace(
        workspace_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.delete_workspace(workspace_id, repo.expected_revision(if_match))
        return with_etag(record, response)

    @app.post("/api/v1/workspaces/{workspace_id}/restore")
    def restore_workspace(
        workspace_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.restore_workspace(workspace_id, repo.expected_revision(if_match))
        return with_etag(record, response)

    @app.get(
        "/api/v1/workspaces/{workspace_id}/assets",
        response_model=list[WorkspaceActivityItem],
    )
    def list_workspace_assets(workspace_id: str) -> list[dict]:
        return repo.list_workspace_assets(workspace_id)

    @app.get(
        "/api/v1/workspaces/{workspace_id}/activity",
        response_model=list[WorkspaceActivityItem],
    )
    def list_workspace_activity(
        workspace_id: str,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> list[dict]:
        return repo.list_workspace_activity(workspace_id, limit=limit)

    @app.get(
        "/api/v1/workspace-assets/{asset_kind}/{asset_id}",
        response_model=WorkspaceAssetBindingRecord,
    )
    def get_workspace_asset_binding(
        asset_kind: str,
        asset_id: str,
        response: Response,
    ) -> dict:
        return with_workspace_binding_etag(
            repo.get_workspace_asset_binding(asset_kind, asset_id),
            response,
        )

    @app.put(
        "/api/v1/workspace-assets/{asset_kind}/{asset_id}",
        response_model=WorkspaceAssetBindingRecord,
    )
    def replace_workspace_asset_binding(
        asset_kind: str,
        asset_id: str,
        body: WorkspaceAssetBindingUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_workspace_binding_etag(
            repo.replace_workspace_asset_links(
                asset_kind,
                asset_id,
                body.workspace_ids,
                if_match,
            ),
            response,
        )

    @app.post("/api/v1/entries", status_code=201)
    def create_entry(body: EntryCreate, response: Response) -> dict:
        return with_etag(repo.create_entry(body.kind, body.title, body.content, body.workspace_id), response)

    @app.get("/api/v1/entries")
    def list_entries(
        workspace_id: str | None = Query(default=None),
        include_supporting: bool = Query(default=False),
    ) -> list[dict]:
        return repo.list_entries(workspace_id, include_supporting=include_supporting)

    @app.get("/api/v1/entries/trash")
    def list_deleted_entries() -> list[dict]:
        return repo.list_deleted_entries()

    @app.get("/api/v1/entries/{entry_id}")
    def get_entry(entry_id: str, response: Response) -> dict:
        return with_etag(repo.get_entry(entry_id), response)

    @app.patch("/api/v1/entries/{entry_id}")
    def update_entry(
        entry_id: str,
        body: EntryUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.update_entry(
            entry_id, repo.expected_revision(if_match), body.changes()
        )
        return with_etag(record, response)

    @app.delete("/api/v1/entries/{entry_id}")
    def delete_entry(
        entry_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.delete_entry(entry_id, repo.expected_revision(if_match))
        return with_etag(record, response)

    @app.post("/api/v1/entries/{entry_id}/restore")
    def restore_entry(
        entry_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.restore_entry(entry_id, repo.expected_revision(if_match))
        return with_etag(record, response)

    @app.post("/api/v1/documents", status_code=201)
    def create_document(body: DocumentCreate, response: Response) -> dict:
        record = repo.create_document(
            body.title,
            body.content,
            [asset.to_domain() for asset in body.assets],
        )
        response.headers["ETag"] = repo.etag(record)
        return present_document(record)

    @app.get("/api/v1/documents")
    def list_documents(include_deleted: bool = Query(default=False)) -> list[dict]:
        return [
            present_document(record, summary=True)
            for record in repo.list_documents(include_deleted=include_deleted)
        ]

    @app.get("/api/v1/documents/trash")
    def list_deleted_documents() -> list[dict]:
        return [present_document(record, summary=True) for record in repo.list_deleted_documents()]

    @app.get("/api/v1/documents/{document_id}")
    def get_document(document_id: str, response: Response) -> dict:
        record = repo.get_document(document_id)
        response.headers["ETag"] = repo.etag(record)
        return present_document(record)

    @app.patch("/api/v1/documents/{document_id}")
    def update_document(
        document_id: str,
        body: DocumentUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.update_document(
            document_id,
            document_expected_revision(document_id, if_match),
            title=body.title,
            content=body.content,
            assets=(
                None
                if body.assets is None
                else [asset.to_domain() for asset in body.assets]
            ),
            label=body.label,
        )
        response.headers["ETag"] = repo.etag(record)
        return present_document(record)

    app.add_api_route(
        "/api/v1/documents/{document_id}", update_document, methods=["PUT"], include_in_schema=False
    )

    @app.delete("/api/v1/documents/{document_id}")
    def delete_document(
        document_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.delete_document(document_id, document_expected_revision(document_id, if_match))
        response.headers["ETag"] = repo.etag(record)
        return present_document(record)

    @app.post("/api/v1/documents/{document_id}/restore")
    def restore_document(
        document_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.restore_document(document_id, repo.expected_revision(if_match))
        response.headers["ETag"] = repo.etag(record)
        return present_document(record)

    @app.get("/api/v1/documents/{document_id}/revisions")
    def list_revisions(document_id: str) -> list[dict]:
        return repo.list_revisions(document_id)

    @app.post("/api/v1/documents/{document_id}/revisions/{revision_id}/restore")
    def restore_document_revision(
        document_id: str,
        revision_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.restore_document_revision(
            document_id,
            revision_id,
            document_expected_revision(document_id, if_match),
        )
        response.headers["ETag"] = repo.etag(record)
        return present_document(record)

    @app.post("/api/v1/documents/{document_id}/ai-edits", status_code=201)
    def create_ai_edit(document_id: str, body: AIProposalCreate) -> dict:
        return present_proposal(repo.create_ai_proposal(
            document_id,
            base_revision_id=body.base_revision_id,
            base_hash=body.base_hash,
            mode=body.mode,
            selection_start=body.selection.start,
            selection_end=body.selection.end,
            original_text=body.selection.text,
            replacement=body.replacement,
            instruction=body.instruction,
            citations=body.citations,
        ))

    @app.post("/api/v1/ai-edits", status_code=202)
    def create_preferred_ai_edit(body: AIEditRequest) -> dict:
        job = repo.queue_ai_edit({
            "document_id": body.document_id,
            "base_revision_id": body.base_revision_id,
            "base_hash": body.base_hash,
            "selection": {
                "start": body.selection.start, "end": body.selection.end,
                "text": body.selection.text,
            },
            "mode": body.mode,
            "instruction": body.instruction,
            "knowledge_base_ids": body.knowledge_base_ids,
            "use_web": body.use_web,
            "model_profile_id": body.model_profile_id,
        })
        worker.wake()
        return present_job(job)

    @app.get("/api/v1/ai-edits/{proposal_id}")
    def get_ai_edit(proposal_id: str, response: Response) -> dict:
        result = present_proposal(repo.get_ai_proposal(proposal_id))
        response.headers["ETag"] = result["etag"]
        return result

    @app.post("/api/v1/ai-edits/{proposal_id}/accept")
    def accept_ai_edit(
        proposal_id: str,
        body: AIProposalAccept,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        proposal = repo.get_ai_proposal(proposal_id)
        document = repo.get_document(proposal["document_id"])
        expected = document_expected_revision(document["id"], if_match)
        result = repo.apply_ai_proposal(
            proposal_id, expected, change_ids=body.change_ids,
        )
        response.headers["ETag"] = repo.etag(result["document"])
        return {
            "proposal": present_proposal(result["proposal"]),
            "document": present_document(result["document"]),
            "acceptedChangeIds": result["accepted_change_ids"],
        }

    @app.post("/api/v1/ai-edits/{proposal_id}/reject")
    def reject_ai_edit(
        proposal_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        result = present_proposal(repo.reject_ai_proposal(proposal_id, if_match))
        response.headers["ETag"] = result["etag"]
        return result

    @app.post("/api/v1/ai-edits/{proposal_id}/undo")
    def undo_ai_edit(
        proposal_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        proposal = repo.get_ai_proposal(proposal_id)
        document = repo.get_document(proposal["document_id"])
        result = repo.undo_ai_proposal(
            proposal_id, document_expected_revision(document["id"], if_match),
        )
        response.headers["ETag"] = repo.etag(result["document"])
        return {
            "proposal": present_proposal(result["proposal"]),
            "document": present_document(result["document"]),
        }

    @app.post("/api/v1/documents/{document_id}/ai-edits/{proposal_id}/accept", include_in_schema=False)
    def accept_nested_ai_edit(
        document_id: str,
        proposal_id: str,
        response: Response,
        body: AIProposalAccept | None = None,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        proposal = repo.get_ai_proposal(proposal_id)
        if proposal["document_id"] != document_id:
            raise NotFound("AI proposal not found for document")
        result = accept_ai_edit(proposal_id, body or AIProposalAccept(), response, if_match)
        # Keep the original nested payload while also exposing document fields
        # at top-level for the v2 TypeScript client.
        return {**result["document"], **result}

    @app.post("/api/v1/documents/{document_id}/ai-edits/{proposal_id}/reject", include_in_schema=False)
    def reject_nested_ai_edit(
        document_id: str,
        proposal_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        proposal = repo.get_ai_proposal(proposal_id)
        if proposal["document_id"] != document_id:
            raise NotFound("AI proposal not found for document")
        return reject_ai_edit(proposal_id, response, if_match)

    def parse_multipart_file(content_type: str, payload: bytes) -> tuple[str, str, bytes, str]:
        if "multipart/form-data" not in content_type:
            raise ValidationFailure("knowledge source upload must use multipart/form-data")
        message = BytesParser(policy=email_policy).parsebytes(
            f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + payload
        )
        uploaded_file: tuple[str, str, bytes] | None = None
        logical_folder: str | None = None
        for part in message.iter_parts():
            if part.get_content_disposition() != "form-data":
                continue
            field_name = part.get_param("name", header="content-disposition")
            filename = part.get_filename()
            if filename is not None:
                if field_name != "file":
                    raise ValidationFailure("multipart upload contains an unsupported file field")
                if uploaded_file is not None:
                    raise ValidationFailure("multipart upload must contain exactly one file")
                uploaded_file = (
                    filename,
                    part.get_content_type(),
                    part.get_payload(decode=True) or b"",
                )
                continue
            if field_name == "logicalFolder":
                if logical_folder is not None:
                    raise ValidationFailure("multipart upload contains duplicate logicalFolder fields")
                raw_value = part.get_payload(decode=True) or b""
                if len(raw_value) > 4096:
                    raise ValidationFailure("source logical folder field is too large")
                try:
                    logical_folder = raw_value.decode(part.get_content_charset() or "utf-8")
                except (LookupError, UnicodeDecodeError) as error:
                    raise ValidationFailure("source logical folder must be UTF-8 text") from error
            elif field_name:
                raise ValidationFailure(f"multipart upload contains unsupported field: {field_name}")
        if uploaded_file is None:
            raise ValidationFailure("multipart upload does not contain a file")
        return (*uploaded_file, logical_folder or "")

    @app.post("/api/v1/knowledge-bases", status_code=201)
    def create_knowledge_base(body: KnowledgeBaseCreate, response: Response) -> dict:
        return with_etag(repo.create_knowledge_base(body.name, body.description), response)

    @app.get("/api/v1/knowledge-bases")
    def list_knowledge_bases(include_deleted: bool = Query(default=False)) -> list[dict]:
        return repo.list_knowledge_bases(include_deleted=include_deleted)

    @app.get("/api/v1/knowledge-bases/trash")
    def list_deleted_knowledge_bases() -> list[dict]:
        return [item for item in repo.list_knowledge_bases(include_deleted=True) if item["deletedAt"]]

    @app.get("/api/v1/knowledge-bases/{knowledge_base_id}")
    def get_knowledge_base(knowledge_base_id: str, response: Response) -> dict:
        return with_etag(repo.get_knowledge_base(knowledge_base_id), response)

    @app.patch("/api/v1/knowledge-bases/{knowledge_base_id}")
    def update_knowledge_base(
        knowledge_base_id: str,
        body: KnowledgeBaseUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.update_knowledge_base(
            knowledge_base_id, repo.expected_revision(if_match),
            name=body.name, description=body.description,
        ), response)

    @app.delete("/api/v1/knowledge-bases/{knowledge_base_id}")
    def delete_knowledge_base(
        knowledge_base_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.delete_knowledge_base(knowledge_base_id, repo.expected_revision(if_match)), response
        )

    @app.post("/api/v1/knowledge-bases/{knowledge_base_id}/restore")
    def restore_knowledge_base(
        knowledge_base_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.restore_knowledge_base(knowledge_base_id, repo.expected_revision(if_match)), response
        )

    @app.get(
        "/api/v1/knowledge-bases/{knowledge_base_id}/sources",
        response_model=list[KnowledgeSourceRecord],
    )
    def list_knowledge_sources(
        knowledge_base_id: str, include_deleted: bool = Query(default=False)
    ) -> list[dict]:
        return repo.list_knowledge_sources(knowledge_base_id, include_deleted=include_deleted)

    @app.get(
        "/api/v1/knowledge-bases/{knowledge_base_id}/sources/trash",
        response_model=list[KnowledgeSourceRecord],
    )
    def list_deleted_knowledge_sources(knowledge_base_id: str) -> list[dict]:
        return [
            item for item in repo.list_knowledge_sources(knowledge_base_id, include_deleted=True)
            if item["deletedAt"]
        ]

    @app.post(
        "/api/v1/knowledge-bases/{knowledge_base_id}/sources",
        status_code=201,
        response_model=KnowledgeSourceRecord,
        openapi_extra=KNOWLEDGE_SOURCE_MULTIPART_SCHEMA,
    )
    async def upload_knowledge_source(
        knowledge_base_id: str,
        request: Request,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        filename, media_type, payload, logical_folder = parse_multipart_file(
            request.headers.get("content-type", ""), await request.body()
        )
        source = repo.add_knowledge_source(
            knowledge_base_id,
            filename=source_logical_path(filename, logical_folder),
            media_type=media_type,
            data=payload,
            expected_revision=repo.expected_revision(if_match),
        )
        worker.wake()
        return with_etag(source, response)

    @app.get(
        "/api/v1/knowledge-bases/{knowledge_base_id}/sources/{source_id}",
        response_model=KnowledgeSourceRecord,
    )
    def get_knowledge_source(knowledge_base_id: str, source_id: str, response: Response) -> dict:
        source = repo.get_knowledge_source(source_id)
        if source["knowledgeBaseId"] != knowledge_base_id:
            raise NotFound("knowledge source not found for knowledge base")
        return with_etag(source, response)

    @app.get(
        "/api/v1/knowledge-sources/{source_id}/versions/{source_version_id}/preview",
        response_model=KnowledgeSourcePreview,
    )
    def preview_knowledge_source_version(
        source_id: str,
        source_version_id: str,
        response: Response,
        page: int | None = Query(default=None, ge=1),
        offset: int = Query(default=0, ge=0, le=50_000_000),
        limit: int = Query(default=8_000, ge=1, le=12_000),
    ) -> dict:
        response.headers["Cache-Control"] = "private, no-store"
        return repo.preview_knowledge_source_version(
            source_id, source_version_id, page=page, offset=offset, limit=limit
        )

    @app.put(
        "/api/v1/knowledge-bases/{knowledge_base_id}/sources/{source_id}",
        status_code=202,
        openapi_extra=KNOWLEDGE_SOURCE_REPLACEMENT_MULTIPART_SCHEMA,
    )
    async def replace_knowledge_source(
        knowledge_base_id: str,
        source_id: str,
        request: Request,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        filename, media_type, payload, logical_folder = parse_multipart_file(
            request.headers.get("content-type", ""), await request.body()
        )
        if logical_folder.strip():
            raise ValidationFailure(
                "replacement keeps the existing logical folder; logicalFolder is not accepted"
            )
        job = repo.replace_knowledge_source(
            knowledge_base_id, source_id, filename=filename, media_type=media_type, data=payload,
            expected_revision=repo.expected_revision(if_match),
        )
        worker.wake()
        return present_job(job)

    @app.post(
        "/api/v1/knowledge-bases/{knowledge_base_id}/sources/{source_id}/retry",
        response_model=KnowledgeSourceRecord,
    )
    def retry_knowledge_source(
        knowledge_base_id: str,
        source_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        source = repo.retry_knowledge_source(
            knowledge_base_id, source_id, repo.expected_revision(if_match)
        )
        worker.wake()
        return with_etag(source, response)

    @app.delete(
        "/api/v1/knowledge-bases/{knowledge_base_id}/sources/{source_id}",
        response_model=KnowledgeSourceRecord,
    )
    def delete_knowledge_source(
        knowledge_base_id: str,
        source_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.delete_knowledge_source(
            knowledge_base_id, source_id, repo.expected_revision(if_match)
        ), response)

    @app.post(
        "/api/v1/knowledge-bases/{knowledge_base_id}/sources/{source_id}/restore",
        response_model=KnowledgeSourceRecord,
    )
    def restore_knowledge_source(
        knowledge_base_id: str,
        source_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.restore_knowledge_source(
            knowledge_base_id, source_id, repo.expected_revision(if_match)
        ), response)

    @app.get("/api/v1/knowledge-bases/{knowledge_base_id}/index-versions")
    def list_index_versions(knowledge_base_id: str) -> list[dict]:
        return repo.list_index_versions(knowledge_base_id)

    @app.post("/api/v1/knowledge-bases/{knowledge_base_id}/index-versions", status_code=201)
    def build_index(
        knowledge_base_id: str,
        body: IndexBuild,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        job = repo.build_knowledge_index(
            knowledge_base_id, body.engine, repo.expected_revision(if_match)
        )
        worker.wake()
        response.headers["ETag"] = repo.etag(repo.get_knowledge_base(knowledge_base_id))
        return present_job(job)

    @app.post("/api/v1/knowledge-bases/{knowledge_base_id}/index-versions/{version_id}/activate")
    def activate_index(
        knowledge_base_id: str,
        version_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.activate_index_version(
            knowledge_base_id, version_id, repo.expected_revision(if_match)
        )
        response.headers["ETag"] = repo.etag(repo.get_knowledge_base(knowledge_base_id))
        return record

    @app.get("/api/v1/knowledge-search")
    def knowledge_search(q: str = Query(min_length=1), knowledge_base_id: list[str] | None = Query(default=None),
                         limit: int = Query(default=10, ge=1, le=50)) -> list[dict]:
        return repo.search_knowledge(q, knowledge_base_ids=knowledge_base_id, limit=limit)

    @app.post("/api/v1/notebooks", status_code=201)
    def create_notebook(body: NotebookCreate, response: Response) -> dict:
        return with_etag(repo.create_notebook(body.title, body.description), response)

    @app.get("/api/v1/notebooks")
    def list_notebooks(include_deleted: bool = Query(default=False)) -> list[dict]:
        return repo.list_notebooks(include_deleted=include_deleted)

    @app.get("/api/v1/notebooks/trash")
    def list_deleted_notebooks() -> list[dict]:
        return [item for item in repo.list_notebooks(include_deleted=True) if item["deletedAt"]]

    @app.get("/api/v1/notebooks/{notebook_id}")
    def get_notebook(notebook_id: str, response: Response) -> dict:
        return with_etag(repo.get_notebook(notebook_id), response)

    @app.patch("/api/v1/notebooks/{notebook_id}")
    def update_notebook(
        notebook_id: str,
        body: NotebookUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.update_notebook(
            notebook_id, repo.expected_revision(if_match),
            title=body.title, description=body.description,
        ), response)

    @app.delete("/api/v1/notebooks/{notebook_id}")
    def delete_notebook(
        notebook_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.delete_notebook(
            notebook_id, repo.expected_revision(if_match)
        ), response)

    @app.post("/api/v1/notebooks/{notebook_id}/restore")
    def restore_notebook(
        notebook_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.restore_notebook(
            notebook_id, repo.expected_revision(if_match)
        ), response)

    @app.get("/api/v1/notebooks/{notebook_id}/records")
    def list_notebook_records(
        notebook_id: str, include_deleted: bool = Query(default=False)
    ) -> list[dict]:
        return repo.list_notebook_records(notebook_id, include_deleted=include_deleted)

    @app.get("/api/v1/notebooks/{notebook_id}/records/trash")
    def list_deleted_notebook_records(notebook_id: str) -> list[dict]:
        return [
            item for item in repo.list_notebook_records(notebook_id, include_deleted=True)
            if item["deletedAt"]
        ]

    @app.post("/api/v1/notebooks/{notebook_id}/records", status_code=201)
    def create_notebook_record(
        notebook_id: str,
        body: NotebookRecordCreate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.create_notebook_record(
            notebook_id,
            title=body.title,
            content=body.content,
            assets=[asset.to_domain() for asset in body.assets],
            expected_revision=repo.expected_revision(if_match),
        ), response)

    @app.get("/api/v1/notebooks/{notebook_id}/records/{record_id}")
    def get_notebook_record(notebook_id: str, record_id: str, response: Response) -> dict:
        record = repo.get_notebook_record(record_id)
        if record["notebookId"] != notebook_id:
            raise NotFound("notebook record not found")
        return with_etag(record, response)

    @app.get("/api/v1/notebooks/{notebook_id}/records/{record_id}/versions")
    def list_notebook_record_versions(notebook_id: str, record_id: str) -> list[dict]:
        versions = repo.list_notebook_record_versions(record_id)
        if versions and versions[0]["notebookId"] != notebook_id:
            raise NotFound("notebook record not found")
        return versions

    @app.get("/api/v1/notebooks/{notebook_id}/records/{record_id}/versions/{version}")
    def get_notebook_record_version(
        notebook_id: str, record_id: str, version: str, response: Response
    ) -> dict:
        record = repo.get_notebook_record_version(record_id, version)
        if record["notebookId"] != notebook_id:
            raise NotFound("notebook record version not found")
        response.headers["ETag"] = f'"{record["revision"]}-{record["contentHash"]}"'
        response.headers["Cache-Control"] = "private, immutable"
        return record

    @app.patch("/api/v1/notebooks/{notebook_id}/records/{record_id}")
    def update_notebook_record(
        notebook_id: str,
        record_id: str,
        body: NotebookRecordUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.update_notebook_record(
            notebook_id, record_id, repo.expected_revision(if_match),
            title=body.title,
            content=body.content,
            assets=(
                None
                if body.assets is None
                else [asset.to_domain() for asset in body.assets]
            ),
        ), response)

    @app.delete("/api/v1/notebooks/{notebook_id}/records/{record_id}")
    def delete_notebook_record(
        notebook_id: str,
        record_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.delete_notebook_record(
            notebook_id, record_id, repo.expected_revision(if_match)
        ), response)

    @app.post("/api/v1/notebooks/{notebook_id}/records/{record_id}/restore")
    def restore_notebook_record(
        notebook_id: str,
        record_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.restore_notebook_record(
            notebook_id, record_id, repo.expected_revision(if_match)
        ), response)

    @app.post("/api/v1/questions", status_code=201)
    def create_question(body: QuestionCreate, response: Response) -> dict:
        return with_etag(repo.create_question(
            body.prompt,
            assets=[asset.to_domain() for asset in body.assets],
            answer=body.answer,
            reference_answer=body.reference_answer, explanation=body.explanation,
            review_at=body.review_at, mastery_path_id=body.mastery_path_id,
        ), response)

    @app.get("/api/v1/questions")
    def list_questions(include_deleted: bool = Query(default=False)) -> list[dict]:
        return repo.list_questions(include_deleted=include_deleted)

    @app.get("/api/v1/questions/{question_id}/versions")
    def list_question_versions(question_id: str) -> list[dict]:
        return repo.list_question_versions(question_id)

    @app.get("/api/v1/questions/{question_id}/versions/{version}")
    def get_question_version(
        question_id: str, version: str, response: Response
    ) -> dict:
        record = repo.get_question_version(question_id, version)
        response.headers["ETag"] = f'"{record["revision"]}-{record["contentHash"]}"'
        response.headers["Cache-Control"] = "private, immutable"
        return record

    @app.patch("/api/v1/questions/{question_id}")
    def update_question(
        question_id: str,
        body: QuestionUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.update_question(question_id, repo.expected_revision(if_match), body.changes())
        return with_etag(record, response)

    @app.get("/api/v1/questions/{question_id}/attempts")
    def list_question_attempts(question_id: str) -> list[dict]:
        return repo.list_question_attempts(question_id)

    @app.post("/api/v1/questions/{question_id}/attempts", status_code=201)
    def submit_question_attempt(
        question_id: str,
        body: QuestionAttemptCreate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        result = repo.submit_question_attempt(
            question_id, repo.expected_revision(if_match), body.answer
        )
        response.headers["ETag"] = repo.etag(result["question"])
        return result

    @app.delete("/api/v1/questions/{question_id}", status_code=204)
    def delete_question(
        question_id: str,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        repo.delete_question(question_id, repo.expected_revision(if_match))
        return Response(status_code=204)

    @app.post("/api/v1/questions/{question_id}/restore")
    def restore_question(
        question_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.restore_question(question_id, repo.expected_revision(if_match)), response
        )

    @app.post("/api/v1/mastery-paths", status_code=201)
    def create_mastery_path(body: MasteryPathCreate, response: Response) -> dict:
        return with_etag(repo.create_mastery_path(body.title, step=body.step), response)

    @app.get("/api/v1/mastery-paths")
    def list_mastery_paths(include_deleted: bool = Query(default=False)) -> list[dict]:
        return repo.list_mastery_paths(include_deleted=include_deleted)

    @app.patch("/api/v1/mastery-paths/{path_id}")
    def update_mastery_path(
        path_id: str,
        body: MasteryPathUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.update_mastery_path(path_id, repo.expected_revision(if_match), body.changes())
        return with_etag(record, response)

    @app.delete("/api/v1/mastery-paths/{path_id}", status_code=204)
    def delete_mastery_path(
        path_id: str,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        repo.delete_mastery_path(path_id, repo.expected_revision(if_match))
        return Response(status_code=204)

    @app.post("/api/v1/mastery-paths/{path_id}/restore")
    def restore_mastery_path(
        path_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.restore_mastery_path(path_id, repo.expected_revision(if_match)), response
        )

    @app.get("/api/v1/mastery-paths/{path_id}/goals")
    def list_mastery_goals(
        path_id: str, include_deleted: bool = Query(default=False)
    ) -> list[dict]:
        return repo.list_mastery_goals(path_id, include_deleted=include_deleted)

    @app.post("/api/v1/mastery-paths/{path_id}/goals", status_code=201)
    def create_mastery_goal(
        path_id: str,
        body: MasteryGoalCreate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.create_mastery_goal(path_id, repo.expected_revision(if_match), body.title)
        response.headers["ETag"] = repo.etag(record)
        return record

    @app.patch("/api/v1/mastery-paths/{path_id}/goals/{goal_id}")
    def update_mastery_goal(
        path_id: str,
        goal_id: str,
        body: MasteryGoalUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.update_mastery_goal(
                path_id, goal_id, repo.expected_revision(if_match), body.changes()
            ),
            response,
        )

    @app.delete("/api/v1/mastery-paths/{path_id}/goals/{goal_id}", status_code=204)
    def delete_mastery_goal(
        path_id: str,
        goal_id: str,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        repo.delete_mastery_goal(path_id, goal_id, repo.expected_revision(if_match))
        return Response(status_code=204)

    @app.post("/api/v1/mastery-paths/{path_id}/goals/{goal_id}/restore")
    def restore_mastery_goal(
        path_id: str,
        goal_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.restore_mastery_goal(
                path_id, goal_id, repo.expected_revision(if_match)
            ),
            response,
        )

    @app.post("/api/v1/research-qa-sessions", status_code=201)
    def create_research_qa_session(body: ResearchQASessionCreate, response: Response) -> dict:
        return with_etag(repo.create_research_qa_session(body.title), response)

    @app.get("/api/v1/research-qa-sessions")
    def list_research_qa_sessions(include_deleted: bool = Query(default=False)) -> list[dict]:
        return repo.list_research_qa_sessions(include_deleted=include_deleted)

    @app.patch("/api/v1/research-qa-sessions/{session_id}")
    def update_research_qa_session(
        session_id: str,
        body: ResearchQASessionUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.update_research_qa_session(
                session_id, repo.expected_revision(if_match), title=body.title
            ),
            response,
        )

    @app.delete("/api/v1/research-qa-sessions/{session_id}", status_code=204)
    def delete_research_qa_session(
        session_id: str,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        repo.delete_research_qa_session(session_id, repo.expected_revision(if_match))
        return Response(status_code=204)

    @app.post("/api/v1/research-qa-sessions/{session_id}/restore")
    def restore_research_qa_session(
        session_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.restore_research_qa_session(session_id, repo.expected_revision(if_match)), response
        )

    @app.get("/api/v1/research-qa-sessions/{session_id}/messages")
    def list_research_qa_messages(
        session_id: str, include_deleted: bool = Query(default=False)
    ) -> list[dict]:
        return repo.list_research_qa_messages(session_id, include_deleted=include_deleted)

    @app.post("/api/v1/research-qa-sessions/{session_id}/messages", status_code=201)
    def create_research_qa_message(
        session_id: str,
        body: ResearchQAMessageCreate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        record = repo.create_research_qa_message(
            session_id,
            repo.expected_revision(if_match),
            role=body.role,
            content=body.content,
            source_anchors=[anchor.to_domain() for anchor in body.source_anchors],
        )
        response.headers["ETag"] = repo.etag(repo.get_research_qa_session(session_id))
        return record

    @app.patch("/api/v1/research-qa-sessions/{session_id}/messages/{message_id}")
    def update_research_qa_message(
        session_id: str,
        message_id: str,
        body: ResearchQAMessageUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.update_research_qa_message(
                session_id,
                message_id,
                repo.expected_revision(if_match),
                content=body.content,
                source_anchors=[anchor.to_domain() for anchor in body.source_anchors],
            ),
            response,
        )

    @app.delete(
        "/api/v1/research-qa-sessions/{session_id}/messages/{message_id}",
        status_code=204,
    )
    def delete_research_qa_message(
        session_id: str,
        message_id: str,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        repo.delete_research_qa_message(
            session_id, message_id, repo.expected_revision(if_match)
        )
        return Response(status_code=204)

    @app.post(
        "/api/v1/research-qa-sessions/{session_id}/messages/{message_id}/restore"
    )
    def restore_research_qa_message(
        session_id: str,
        message_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.restore_research_qa_message(
                session_id, message_id, repo.expected_revision(if_match)
            ),
            response,
        )

    @app.get("/api/v1/personas")
    def list_personas(include_deleted: bool = Query(default=False)) -> list[dict]:
        return repo.list_personas(include_deleted=include_deleted)

    @app.post("/api/v1/personas", status_code=201)
    def create_persona(body: PersonaCreate, response: Response) -> dict:
        return with_etag(repo.create_persona(**body.model_dump()), response)

    @app.patch("/api/v1/personas/{persona_id}")
    def update_persona(
        persona_id: str,
        body: PersonaUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.update_persona(persona_id, repo.expected_revision(if_match), body.changes()), response
        )

    @app.delete("/api/v1/personas/{persona_id}", status_code=204)
    def delete_persona(
        persona_id: str,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        repo.delete_persona(persona_id, repo.expected_revision(if_match))
        return Response(status_code=204)

    @app.post("/api/v1/personas/{persona_id}/restore")
    def restore_persona(
        persona_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.restore_persona(persona_id, repo.expected_revision(if_match)), response)

    @app.get("/api/v1/personas/{persona_id}/versions")
    def list_persona_versions(persona_id: str) -> list[dict]:
        return repo.list_persona_versions(persona_id)

    @app.get("/api/v1/skills")
    def list_skills(include_deleted: bool = Query(default=False)) -> list[dict]:
        return repo.list_skills(include_deleted=include_deleted)

    @app.post("/api/v1/skills", status_code=201)
    def create_skill(body: ResearchSkillCreate, response: Response) -> dict:
        return with_etag(repo.create_skill(**body.model_dump()), response)

    @app.patch("/api/v1/skills/{skill_id}")
    def update_skill(
        skill_id: str,
        body: ResearchSkillUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.update_skill(skill_id, repo.expected_revision(if_match), body.changes()), response
        )

    @app.delete("/api/v1/skills/{skill_id}", status_code=204)
    def delete_skill(
        skill_id: str,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        repo.delete_skill(skill_id, repo.expected_revision(if_match))
        return Response(status_code=204)

    @app.post("/api/v1/skills/{skill_id}/restore")
    def restore_skill(
        skill_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.restore_skill(skill_id, repo.expected_revision(if_match)), response)

    @app.get("/api/v1/skills/{skill_id}/versions")
    def list_skill_versions(skill_id: str) -> list[dict]:
        return repo.list_skill_versions(skill_id)

    @app.post("/api/v1/books", status_code=201)
    def create_book(body: BookCreate, response: Response) -> dict:
        result = repo.create_book(
            title=body.title,
            audience=body.audience,
            goal=body.goal,
            source_refs=[ref.to_domain() for ref in body.source_refs],
        )
        response.headers["ETag"] = repo.etag(result["book"])
        return result

    @app.get("/api/v1/books")
    def list_books(include_deleted: bool = Query(default=False)) -> list[dict]:
        return repo.list_books(include_deleted=include_deleted)

    @app.get("/api/v1/books/{book_id}")
    def get_book(book_id: str, response: Response) -> dict:
        return with_etag(repo.get_book(book_id), response)

    @app.patch("/api/v1/books/{book_id}")
    def update_book(
        book_id: str, body: BookUpdate, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.update_book(
            book_id, repo.expected_revision(if_match),
            title=body.title, audience=body.audience, goal=body.goal,
        ), response)

    @app.delete("/api/v1/books/{book_id}", status_code=204)
    def delete_book(
        book_id: str, if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        repo.delete_book(book_id, repo.expected_revision(if_match))
        return Response(status_code=204)

    @app.post("/api/v1/books/{book_id}/restore")
    def restore_book(
        book_id: str, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.restore_book(book_id, repo.expected_revision(if_match)), response)

    @app.post("/api/v1/books/{book_id}/proposal/confirm")
    def confirm_book_proposal(
        book_id: str, body: ProposalConfirm, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        spine = repo.confirm_book_proposal(
            book_id, body.proposal_id, repo.expected_revision(if_match)
        )
        response.headers["ETag"] = repo.etag(repo.get_book(book_id))
        return spine

    @app.post("/api/v1/books/{book_id}/spine/confirm")
    def confirm_book_spine(
        book_id: str, body: SpineConfirm, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        job = repo.confirm_book_spine(
            book_id, body.spine_id, repo.expected_revision(if_match)
        )
        response.headers["ETag"] = repo.etag(repo.get_book(book_id))
        worker.wake()
        return present_job(job)

    @app.get("/api/v1/books/{book_id}/pages/{page_id}")
    def get_book_page(book_id: str, page_id: str, response: Response) -> dict:
        return with_etag(repo.get_book_page(book_id, page_id), response)

    @app.get("/api/v1/books/{book_id}/progress")
    def get_reading_progress(book_id: str, response: Response) -> dict:
        return with_etag(repo.get_reading_progress(book_id), response)

    @app.patch("/api/v1/books/{book_id}/progress")
    def update_reading_progress(
        book_id: str, body: ReadingProgressUpdate, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.update_reading_progress(
            book_id, body.changes(), repo.expected_revision(if_match)
        ), response)

    @app.post("/api/v1/books/{book_id}/pages/{page_id}/blocks", status_code=201)
    def insert_book_block(
        book_id: str, page_id: str, body: BookBlockCreate, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.insert_book_block(
            book_id, page_id, block_type=body.block_type,
            expected_revision=repo.expected_revision(if_match),
            after_id=body.after_id, content=body.content, metadata=body.metadata,
        ), response)

    @app.patch("/api/v1/books/{book_id}/pages/{page_id}/blocks/{block_id}")
    def update_book_block(
        book_id: str, page_id: str, block_id: str, body: BookBlockUpdate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        source_anchors = None
        if body.source_anchors is not None:
            source_anchors = repo.canonicalize_source_anchors(
                [anchor.to_domain() for anchor in body.source_anchors],
                allowed_refs=repo.get_book(book_id)["sourceRefs"],
            )
        page = repo.update_book_block(
            book_id, page_id, block_id, block_type=body.block_type, content=body.content,
            metadata=body.metadata, source_anchors=source_anchors,
            expected_revision=repo.expected_revision(if_match),
        )
        response.headers["ETag"] = repo.etag(
            next(block for block in page["blocks"] if block["id"] == block_id)
        )
        return page

    @app.post("/api/v1/books/{book_id}/pages/{page_id}/blocks/{block_id}/move")
    def move_book_block(
        book_id: str, page_id: str, block_id: str, body: BlockMove,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        page = repo.move_book_block(
            book_id, page_id, block_id, body.direction, repo.expected_revision(if_match)
        )
        response.headers["ETag"] = repo.etag(
            next(block for block in page["blocks"] if block["id"] == block_id)
        )
        return page

    @app.delete("/api/v1/books/{book_id}/pages/{page_id}/blocks/{block_id}")
    def delete_book_block(
        book_id: str, page_id: str, block_id: str, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.delete_book_block(
            book_id, page_id, block_id, repo.expected_revision(if_match)
        ), response)

    @app.get("/api/v1/books/{book_id}/pages/{page_id}/blocks-trash")
    def list_deleted_book_blocks(book_id: str, page_id: str) -> list[dict]:
        return repo.list_deleted_book_blocks(book_id, page_id)

    @app.post("/api/v1/books/{book_id}/pages/{page_id}/blocks/{block_id}/restore")
    def restore_book_block(
        book_id: str, page_id: str, block_id: str, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.restore_book_block(
            book_id, page_id, block_id, repo.expected_revision(if_match)
        ), response)

    def default_profile_id() -> str:
        for profile in repo.list_model_profiles():
            if profile["enabled"]:
                return profile["id"]
        raise ProviderUnavailable("no enabled model profile", code="provider_not_configured")

    @app.post("/api/v1/books/{book_id}/pages/{page_id}/blocks/{block_id}/regenerate")
    def regenerate_book_block(
        book_id: str,
        page_id: str,
        block_id: str,
        body: BookBlockRegenerate,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        profile_id = default_profile_id() if body.use_ai else None
        queued = repo.queue_book_block_regeneration(
            book_id,
            page_id,
            block_id,
            expected_revision=repo.expected_revision(if_match),
            profile_id=profile_id,
            use_ai=body.use_ai,
        )
        response.headers["ETag"] = repo.etag(queued["block"])
        worker.wake()
        return present_job(queued["job"])

    @app.get("/api/v1/books/{book_id}/pages/{page_id}/blocks/{block_id}/quiz-attempts")
    def list_book_quiz_attempts(book_id: str, page_id: str, block_id: str) -> list[dict]:
        return repo.list_book_quiz_attempts(book_id, page_id, block_id)

    @app.post(
        "/api/v1/books/{book_id}/pages/{page_id}/blocks/{block_id}/quiz-attempts",
        status_code=201,
    )
    def answer_book_quiz(
        book_id: str, page_id: str, block_id: str, body: BookQuizAnswer,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.answer_book_quiz(
            book_id, page_id, block_id, answer_index=body.answer_index,
            expected_revision=repo.expected_revision(if_match),
        ), response)

    @app.get("/api/v1/books/{book_id}/pages/{page_id}/blocks/{block_id}/flashcard-progress")
    def list_book_flashcard_progress(book_id: str, page_id: str, block_id: str) -> list[dict]:
        return repo.list_book_flashcard_progress(book_id, page_id, block_id)

    @app.post("/api/v1/books/{book_id}/pages/{page_id}/blocks/{block_id}/flashcard-progress")
    def review_book_flashcard(
        book_id: str, page_id: str, block_id: str, body: BookFlashcardReview,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.review_book_flashcard(
            book_id, page_id, block_id, card_id=body.card_id,
            familiarity=body.familiarity,
            expected_revision=repo.expected_revision(if_match),
        ), response)

    @app.get("/api/v1/books/{book_id}/pages/{page_id}/notes")
    def list_book_page_notes(
        book_id: str, page_id: str, include_deleted: bool = Query(default=False),
    ) -> list[dict]:
        return repo.list_book_page_notes(book_id, page_id, include_deleted=include_deleted)

    @app.post("/api/v1/books/{book_id}/pages/{page_id}/notes", status_code=201)
    def create_book_page_note(
        book_id: str, page_id: str, body: BookPageNoteWrite, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.create_book_page_note(
            book_id, page_id, content=body.content,
            expected_revision=repo.expected_revision(if_match),
        ), response)

    @app.patch("/api/v1/book-page-notes/{note_id}")
    def update_book_page_note(
        note_id: str, body: BookPageNoteWrite, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(repo.update_book_page_note(
            note_id, content=body.content, expected_revision=repo.expected_revision(if_match)
        ), response)

    @app.delete("/api/v1/book-page-notes/{note_id}", status_code=204)
    def delete_book_page_note(
        note_id: str, if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        repo.delete_book_page_note(note_id, repo.expected_revision(if_match))
        return Response(status_code=204)

    @app.post("/api/v1/book-page-notes/{note_id}/restore")
    def restore_book_page_note(
        note_id: str, response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.restore_book_page_note(note_id, repo.expected_revision(if_match)), response
        )

    @app.post("/api/v1/books/{book_id}/pages/{page_id}/chat", status_code=202)
    def page_chat(book_id: str, page_id: str, body: PageChatRequest) -> dict:
        profile_id = default_profile_id()
        queued = repo.queue_page_chat(
            book_id, page_id, message=body.message, profile_id=profile_id,
            source_refs=[ref.to_domain() for ref in body.source_refs],
        )
        worker.wake()
        result = present_job(queued["job"])
        result["userMessage"] = queued["message"]
        return result

    @app.get("/api/v1/books/{book_id}/pages/{page_id}/chat")
    def list_page_chat(
        book_id: str,
        page_id: str,
        include_deleted: bool = Query(default=False),
    ) -> list[dict]:
        return repo.list_page_chat(book_id, page_id, include_deleted=include_deleted)

    @app.get("/api/v1/page-chat-messages/{message_id}")
    def get_page_chat_message(message_id: str, response: Response) -> dict:
        return with_etag(repo.get_page_chat_message(message_id), response)

    @app.delete("/api/v1/page-chat-messages/{message_id}", status_code=204)
    def delete_page_chat_message(
        message_id: str,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> Response:
        repo.delete_page_chat_message(message_id, repo.expected_revision(if_match))
        return Response(status_code=204)

    @app.post("/api/v1/page-chat-messages/{message_id}/restore")
    def restore_page_chat_message(
        message_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        return with_etag(
            repo.restore_page_chat_message(message_id, repo.expected_revision(if_match)), response
        )

    @app.get("/api/v1/assets")
    def list_assets() -> list[dict]:
        return repo.list_assets()

    @app.post(
        "/api/v1/assets/preview",
        response_model=AssetVersionPreview,
        response_model_exclude_none=True,
    )
    def preview_asset_version(
        body: AssetRefInput,
        response: Response,
        offset: int = Query(default=0, ge=0, le=50_000_000),
        limit: int = Query(default=8_000, ge=1, le=12_000),
    ) -> dict:
        response.headers["Cache-Control"] = "private, no-store"
        return repo.preview_asset_version(body.to_domain(), offset=offset, limit=limit)

    @app.get("/api/v1/files/{digest}")
    def get_content_file(
        digest: str,
        media_type: str = Query(default="application/octet-stream"),
    ) -> Response:
        inline_media = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif"}
        if media_type not in inline_media:
            raise ValidationFailure("content file media type is not allowed for inline delivery")
        try:
            payload = repo.content_store.get_bytes(digest)
        except (FileNotFoundError, ValueError) as error:
            raise NotFound("content file not found") from error
        return Response(
            content=payload,
            media_type=media_type,
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "Content-Disposition": "inline",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/api/v1/search")
    def global_search(q: str = Query(min_length=1), limit: int = Query(default=50, ge=1, le=100)) -> list[dict]:
        return repo.global_search(q, limit=limit)

    @app.get("/api/v1/backups")
    def get_backups() -> list[dict[str, Any]]:
        return [
            present_backup_catalog_item(item)
            for item in list_managed_backups(settings.data_dir)
        ]

    @app.post("/api/v1/backups", status_code=201)
    def create_portable_backup(response: Response) -> dict[str, Any]:
        with app.state.backup_lock:
            backups = settings.data_dir / "backups"
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
            destination = backups / f"researchapp-{stamp}.zip"
            archive = create_backup(repo, destination)
            verified = verify_managed_backup(settings.data_dir, archive.name)
            catalog_item = next(
                item
                for item in list_managed_backups(settings.data_dir)
                if item["filename"] == archive.name
            )
        response.headers["ETag"] = backup_etag(verified["archive_sha256"])
        return {
            "status": "created",
            **present_backup_catalog_item(catalog_item),
            **present_backup_verification(verified),
        }

    # Static restore-control routes must be registered before filename routes.
    @app.get("/api/v1/backups/pending-restore")
    def get_pending_restore(response: Response) -> dict[str, Any]:
        pending = staged_restore_status(settings.data_dir)
        if pending is None:
            return {"status": "idle", "restartRequired": False}
        response.headers["ETag"] = backup_etag(pending["archive_sha256"])
        return present_pending_restore(pending)

    @app.delete("/api/v1/backups/pending-restore")
    def delete_pending_restore(
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict[str, Any]:
        with app.state.backup_lock:
            pending = staged_restore_status(settings.data_dir)
            if pending is None:
                raise Conflict("restore_not_staged", "No pending restore exists")
            require_backup_etag(
                if_match,
                pending["archive_sha256"],
                stale_code="stale_pending_restore",
            )
            cancelled = cancel_staged_restore(
                settings.data_dir,
                pending["archive_sha256"],
            )
        return {
            **present_pending_restore(cancelled),
            "cancelledAt": cancelled["cancelled_at"],
        }

    @app.get("/api/v1/backups/{filename}/verify")
    def verify_portable_backup(filename: str, response: Response) -> dict[str, Any]:
        verified = verify_managed_backup(settings.data_dir, filename)
        response.headers["ETag"] = backup_etag(verified["archive_sha256"])
        return present_backup_verification(verified)

    @app.post("/api/v1/backups/{filename}/schedule-restore", status_code=202)
    def schedule_portable_restore(
        filename: str,
        body: BackupRestoreSchedule,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict[str, Any]:
        if body.confirm_filename != filename:
            raise ValidationFailure(
                "confirmFilename must exactly match the selected backup filename"
            )
        with app.state.backup_lock:
            verified = verify_managed_backup(settings.data_dir, filename)
            require_backup_etag(if_match, verified["archive_sha256"])
            archive = managed_backup_path(settings.data_dir, filename)
            staged = stage_restore(archive, settings.data_dir)
            if staged["archive_sha256"] != verified["archive_sha256"]:
                if staged["status"] == "staged":
                    cancel_staged_restore(
                        settings.data_dir,
                        staged["archive_sha256"],
                    )
                raise Conflict(
                    "stale_backup",
                    "The backup changed while the restore was being scheduled",
                )
        response.headers["ETag"] = backup_etag(staged["archive_sha256"])
        return {
            "status": staged["status"],
            "filename": filename,
            "archiveSha256": staged["archive_sha256"],
            "format": staged["format"],
            "restartRequired": True,
            "restartMessage": "重启 ResearchApp 后，将在数据库初始化前恢复该备份。",
        }

    @app.get("/api/v1/trash/summary")
    def get_trash_summary(response: Response) -> dict[str, Any]:
        summary = trash_service.summary()
        response.headers["ETag"] = summary["etag"]
        return {
            **summary,
            "confirmationPhrase": "永久清空回收站",
        }

    @app.post("/api/v1/trash/empty")
    def empty_trash(
        body: TrashPurgeConfirm,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict[str, Any]:
        # Literal validation above is deliberately repeated as an explicit
        # domain assertion in case the wire model changes later.
        if body.confirm_phrase != "永久清空回收站":
            raise ValidationFailure("confirmPhrase must exactly match the visible phrase")
        result = trash_service.purge(expected_etag=if_match or "")
        response.headers["ETag"] = result["remaining"]["etag"]
        return result

    @app.get("/api/v1/jobs/{job_id}")
    def get_job(job_id: str, response: Response) -> dict:
        result = present_job(repo.get_job(job_id))
        response.headers["ETag"] = result["etag"]
        return result

    @app.post("/api/v1/jobs/{job_id}/cancel")
    def cancel_job(
        job_id: str,
        response: Response,
        if_match: str | None = Header(default=None, alias="If-Match"),
    ) -> dict:
        result = present_job(repo.cancel_job(job_id, if_match))
        response.headers["ETag"] = result["etag"]
        return result

    @app.get(
        "/api/v1/jobs/{job_id}/events",
        response_class=StreamingResponse,
        responses={
            200: {
                "description": (
                    "SSE stream of stage, progress, persisted tool/citation evidence, "
                    "and exactly one completed, failed, or cancelled terminal event."
                ),
                "content": {"text/event-stream": {"schema": {"type": "string"}}},
            }
        },
    )
    async def job_events(job_id: str, request: Request) -> StreamingResponse:
        repo.get_job(job_id)

        def terminal_evidence(job: dict[str, Any]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
            """Expose only durable execution evidence already owned by this job.

            Provider and operation traces are written to ``jobs.result_json`` by
            the worker. Citations are read from the persisted result entity; the
            stream never manufactures either kind of event from a stage label.
            """

            result = job.get("result") if isinstance(job.get("result"), dict) else {}
            tools: list[dict[str, str]] = []
            for trace in result.get("trace", []):
                if not isinstance(trace, str) or ":" not in trace:
                    continue
                category, name = trace.split(":", 1)
                if category not in {"provider", "operation", "generation"} or not name:
                    continue
                tools.append({"kind": category, "name": name, "trace": trace})

            citations: list[dict[str, Any]] = []
            if job.get("kind") == "ai_edit":
                proposal = repo.get_ai_proposal_for_job(str(job["id"]))
                if proposal is not None:
                    citations = [
                        citation for citation in proposal.get("citations", [])
                        if isinstance(citation, dict)
                    ]
            elif job.get("kind") == "page_chat":
                result_id = result.get("resultId") or result.get("message_id")
                if isinstance(result_id, str) and result_id:
                    try:
                        message = repo.get_page_chat_message(result_id)
                    except NotFound:
                        message = None
                    if message is not None:
                        citations = [
                            citation for citation in message.get("citations", [])
                            if isinstance(citation, dict)
                        ]
            return tools, citations

        async def events() -> AsyncIterator[str]:
            previous: dict[str, Any] | None = None
            sequence = 0

            def encode(event: str, job: dict[str, Any], **details: Any) -> str:
                nonlocal sequence
                sequence += 1
                payload = {"event": event, **present_job(job), **details}
                serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                return f"id: {sequence}\nevent: {event}\ndata: {serialized}\n\n"

            while True:
                if await request.is_disconnected():
                    break
                job = repo.get_job(job_id)
                if previous is None or job.get("stage") != previous.get("stage"):
                    yield encode("stage", job)
                if previous is None or job.get("progress") != previous.get("progress"):
                    yield encode("progress", job)
                if job["status"] in TERMINAL_JOB_STATUSES:
                    tools, citations = terminal_evidence(job)
                    for tool in tools:
                        yield encode("tool", job, tool=tool)
                    for citation in citations:
                        yield encode("citation", job, citation=citation)
                    yield encode(str(job["status"]), job)
                    break
                previous = job
                await asyncio.sleep(0.5)

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/v1/migrations/keydiary/preview")
    def preview_migration(body: MigrationPayload) -> dict:
        return repo.migration_preview(body.snapshot)

    @app.post("/api/v1/migrations/keydiary/import")
    def import_migration(body: MigrationPayload) -> dict:
        return repo.import_snapshot(body.snapshot)

    app.add_api_route(
        "/api/v1/migration/preview", preview_migration, methods=["POST"], include_in_schema=False
    )
    app.add_api_route(
        "/api/v1/migration/import", import_migration, methods=["POST"], include_in_schema=False
    )
    app.add_api_route(
        "/api/v1/migrations/browser-v15/preview", preview_migration, methods=["POST"], include_in_schema=False
    )
    app.add_api_route(
        "/api/v1/migrations/browser-v15/import", import_migration, methods=["POST"], include_in_schema=False
    )

    @app.post("/api/v1/migrations/research-diary-v1/preview")
    def preview_legacy_writing(body: LegacyWritingMigrationPayload) -> dict:
        return repo.legacy_writing_preview(body.export_data)

    @app.post("/api/v1/migrations/research-diary-v1/import")
    def import_legacy_writing(body: LegacyWritingMigrationPayload) -> dict:
        preview = repo.legacy_writing_preview(body.export_data)
        if not preview.get("supported_version") or preview.get("schema_errors"):
            # Let the repository produce the canonical validation error without
            # creating a meaningless target backup for a blocked payload.
            return repo.import_legacy_writing_export(body.export_data)
        stamp = __import__("datetime").datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        archive = create_backup(
            repo,
            settings.data_dir / "backups" / f"before-legacy-writing-{stamp}.zip",
        )
        result = repo.import_legacy_writing_export(body.export_data)
        return {**result, "pre_import_backup": str(archive)}

    return app


# Deliberately no eager application instance: importing the module must never
# create ~/.researchapp or mutate another data root. The CLI starts the factory.
app = None
