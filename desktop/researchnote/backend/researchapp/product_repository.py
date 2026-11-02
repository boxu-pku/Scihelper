"""Repository mixin for the v2 knowledge, learning and book vertical slice."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from io import BytesIO
import hashlib
import json
import re
import sqlite3
from typing import Any, Iterable
from uuid import UUID, uuid4, uuid5

from .asset_versions import (
    question_source_text as _question_source_text,
    snapshot_notebook_record,
)
from .errors import Conflict, JobCancelled, NotFound, ValidationFailure
from .providers import ProviderBaseUrlError, validate_provider_base_url
from .web_search import TAVILY_BASE_URL, validate_web_search_config


ASSET_REF_KINDS = {
    "entry", "document", "knowledge_source", "notebook_record", "question", "book_page",
}
ASSET_REF_MAX_REFS = 50
SOURCE_ANCHOR_FIELDS = {
    "sourceId", "sourceVersionId", "page", "chunkId",
    "startOffset", "endOffset", "quoteHash",
}
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
KNOWLEDGE_PREVIEW_DEFAULT_LIMIT = 8_000
KNOWLEDGE_PREVIEW_MAX_LIMIT = 12_000
KNOWLEDGE_PREVIEW_MAX_OFFSET = 50_000_000
AI_ASSET_CONTEXT_MAX_REFS = 20
AI_ASSET_CONTEXT_MAX_CHARACTERS = 8_000
SUPPORTED_SOURCE_SUFFIXES = {".pdf", ".md", ".markdown", ".txt"}
MAX_SOURCE_BYTES = 50 * 1024 * 1024
MAX_SOURCE_LOGICAL_PATH_LENGTH = 1024
MAX_SOURCE_LOGICAL_SEGMENT_LENGTH = 255
KNOWLEDGE_CHUNK_NAMESPACE = UUID("9e0ea3fa-113e-4a60-b38d-6dd4f5a7e8d1")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _id() -> str:
    return str(uuid4())


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_source_logical_path(value: str, *, allow_empty: bool = False) -> str:
    """Validate one database-only POSIX-style path without touching the filesystem."""

    if "\x00" in value:
        raise ValidationFailure("source logical path must not contain NUL")
    if any(ord(character) < 32 for character in value):
        raise ValidationFailure("source logical path must not contain control characters")
    candidate = value.strip()
    if not candidate:
        if allow_empty:
            return ""
        raise ValidationFailure("source logical path is required")
    if len(candidate) > MAX_SOURCE_LOGICAL_PATH_LENGTH:
        raise ValidationFailure("source logical path exceeds 1024 characters")
    if candidate.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", candidate):
        raise ValidationFailure("source logical path must be relative")
    if "\\" in candidate:
        raise ValidationFailure("source logical path must use forward slashes")

    normalized: list[str] = []
    for raw_segment in candidate.split("/"):
        segment = raw_segment.strip()
        if not segment:
            raise ValidationFailure("source logical path must not contain empty segments")
        if segment in {".", ".."}:
            raise ValidationFailure("source logical path must not contain dot segments")
        if len(segment) > MAX_SOURCE_LOGICAL_SEGMENT_LENGTH:
            raise ValidationFailure("source logical path segment exceeds 255 characters")
        normalized.append(segment)
    return "/".join(normalized)


def source_logical_path(filename: str, logical_folder: str = "") -> str:
    """Combine a leaf upload name with an optional validated logical folder."""

    normalized_name = normalize_source_logical_path(filename)
    if "/" in normalized_name:
        raise ValidationFailure("uploaded source filename must be a single path segment")
    normalized_folder = normalize_source_logical_path(logical_folder, allow_empty=True)
    return f"{normalized_folder}/{normalized_name}" if normalized_folder else normalized_name


def replacement_source_logical_path(current_path: str, filename: str) -> str:
    """Keep the current logical folder while replacing only the leaf file name."""

    normalized_current = normalize_source_logical_path(current_path)
    normalized_name = source_logical_path(filename)
    parent, separator, _leaf = normalized_current.rpartition("/")
    return f"{parent}/{normalized_name}" if separator else normalized_name


def _knowledge_chunk_id(
    index_version_id: str,
    source_version_id: str,
    position: int,
    page: int | None,
    text_hash: str,
) -> str:
    """Return the same chunk UUID when a crashed build job is replayed."""

    identity = f"{index_version_id}\0{source_version_id}\0{position}\0{page}\0{text_hash}"
    return str(uuid5(KNOWLEDGE_CHUNK_NAMESPACE, identity))


def _decode_json(record: dict[str, Any], *fields: str) -> dict[str, Any]:
    for field in fields:
        raw = record.pop(field, None)
        record[field.removesuffix("_json")] = json.loads(raw) if raw else ([] if field.endswith("s_json") else {})
    return record


def _search_tokens(value: str) -> str:
    """Tokenize latin words and CJK characters for SQLite FTS5 BM25."""
    normalized = value.casefold()
    latin = re.findall(r"[a-z0-9_]+", normalized)
    cjk = re.findall(r"[\u3400-\u9fff]", normalized)
    return " ".join([*latin, *cjk])


def _chunks_with_offsets(
    text: str,
    *,
    size: int = 1200,
    overlap: int = 160,
    paginated: bool | None = None,
) -> list[tuple[int | None, str, int, int]]:
    """Split source text while retaining immutable-version character offsets."""

    result: list[tuple[int | None, str, int, int]] = []
    pages = text.split("\f")
    page_base = 0
    has_pages = len(pages) > 1 if paginated is None else paginated
    for page_index, page_text in enumerate(pages, 1):
        cleaned = page_text.strip()
        if not cleaned:
            page_base += len(page_text) + (1 if page_index < len(pages) else 0)
            continue
        leading_whitespace = len(page_text) - len(page_text.lstrip())
        start = 0
        while start < len(cleaned):
            end = min(len(cleaned), start + size)
            if end < len(cleaned):
                boundary = max(cleaned.rfind("\n", start, end), cleaned.rfind("。", start, end))
                if boundary > start + size // 2:
                    end = boundary + 1
            raw_piece = cleaned[start:end]
            piece = raw_piece.strip()
            if piece:
                piece_leading = len(raw_piece) - len(raw_piece.lstrip())
                source_start = page_base + leading_whitespace + start + piece_leading
                result.append((
                    page_index if has_pages else None,
                    piece,
                    source_start,
                    source_start + len(piece),
                ))
            if end >= len(cleaned):
                break
            start = max(start + 1, end - overlap)
        page_base += len(page_text) + (1 if page_index < len(pages) else 0)
    return result


def _chunks(text: str, *, size: int = 1200, overlap: int = 160) -> list[tuple[int | None, str]]:
    return [(page, piece) for page, piece, _start, _end in _chunks_with_offsets(
        text, size=size, overlap=overlap
    )]


def parse_source(filename: str, media_type: str, data: bytes) -> tuple[str, int | None]:
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix not in SUPPORTED_SOURCE_SUFFIXES:
        raise ValidationFailure("only PDF, Markdown and TXT sources are supported")
    if len(data) > MAX_SOURCE_BYTES:
        raise ValidationFailure("source exceeds the 50 MiB local upload limit")
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as error:
            raise ValidationFailure("PDF parsing requires the pypdf server dependency") from error
        try:
            reader = PdfReader(BytesIO(data))
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
        except Exception as error:
            raise ValidationFailure(f"PDF parsing failed: {error}") from error
        text = "\f".join(pages)
        if not text.strip():
            raise ValidationFailure("PDF contains no extractable text")
        return text, len(pages)
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValidationFailure("text source must be UTF-8 encoded") from error
    if "\x00" in text:
        raise ValidationFailure("text source appears to be binary")
    return text, None


class ProductRepositoryMixin:
    """Methods mixed into the core transactional :class:`Repository`."""

    # ---- Model profiles -------------------------------------------------
    @staticmethod
    def model_profile_etag(record: dict[str, Any]) -> str:
        """Return an opaque validator without exposing credential state."""

        material = _json({
            "id": record.get("id"),
            "name": record.get("name"),
            "provider": record.get("provider"),
            "base_url": record.get("base_url"),
            "model": record.get("model"),
            "embedding_model": record.get("embedding_model"),
            "enabled": bool(record.get("enabled")),
            "updated_at": record.get("updated_at"),
        })
        return f'"profile-{hashlib.sha256(material.encode("utf-8")).hexdigest()}"'

    @staticmethod
    def _next_model_profile_timestamp(previous: str | None = None) -> str:
        current = datetime.now(timezone.utc)
        if previous:
            try:
                parsed = datetime.fromisoformat(previous.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                if current <= parsed:
                    current = parsed + timedelta(microseconds=1)
            except ValueError:
                pass
        return current.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")

    def assert_model_profile_match(
        self,
        current: dict[str, Any],
        expected_etag: str | None,
    ) -> None:
        if not expected_etag:
            raise Conflict("if_match_required", "If-Match is required for model profile updates")
        normalized = expected_etag.strip()
        if normalized.startswith("W/"):
            normalized = normalized[2:].strip()
        if normalized != self.model_profile_etag(current):
            raise Conflict("stale_revision")

    def put_model_profile(
        self,
        identifier: str,
        *,
        name: str,
        provider: str,
        base_url: str = "",
        model: str = "",
        embedding_model: str = "",
        enabled: bool = True,
        expected_etag: str | None = None,
    ) -> dict[str, Any]:
        if not identifier.strip() or not name.strip() or not provider.strip():
            raise ValidationFailure("profile id, name and provider are required")
        provider_name = provider.strip().replace("-", "_")
        if provider_name not in {"openai_compatible", "openai", "ollama", "lm_studio"}:
            raise ValidationFailure("provider is not supported by the OpenAI-compatible adapter")
        if base_url.strip():
            try:
                validate_provider_base_url(provider_name, base_url)
            except ProviderBaseUrlError as error:
                raise ValidationFailure(str(error)) from error
        with self.database.transaction() as connection:
            existing_row = connection.execute(
                "SELECT * FROM model_profiles WHERE id=?", (identifier,)
            ).fetchone()
            existing = dict(existing_row) if existing_row is not None else None
            if existing is not None:
                self.assert_model_profile_match(existing, expected_etag)
            elif expected_etag:
                raise Conflict("stale_revision", "model profile does not exist for the supplied If-Match")
            now = self._next_model_profile_timestamp(
                str(existing.get("updated_at")) if existing is not None else None
            )
            connection.execute(
                """INSERT INTO model_profiles(
                    id,name,provider,base_url,model,embedding_model,enabled,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    name=excluded.name,provider=excluded.provider,base_url=excluded.base_url,
                    model=excluded.model,embedding_model=excluded.embedding_model,
                    enabled=excluded.enabled,updated_at=excluded.updated_at""",
                (identifier, name.strip(), provider_name, base_url.strip(), model.strip(),
                 embedding_model.strip(), int(enabled), now, now),
            )
            self._audit(connection, "upsert", "model_profile", identifier)
        return self.get_model_profile(identifier)

    def touch_model_profile(self, identifier: str, expected_etag: str | None) -> dict[str, Any]:
        """Advance a profile validator after a write-only credential change."""

        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM model_profiles WHERE id=?", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("model profile not found")
            current = dict(row)
            self.assert_model_profile_match(current, expected_etag)
            updated_at = self._next_model_profile_timestamp(str(current.get("updated_at") or ""))
            connection.execute(
                "UPDATE model_profiles SET updated_at=? WHERE id=?",
                (updated_at, identifier),
            )
            self._audit(connection, "credential_change", "model_profile", identifier)
        return self.get_model_profile(identifier)

    # ---- Web search configuration --------------------------------------
    @staticmethod
    def web_search_config_etag(record: dict[str, Any]) -> str:
        material = _json({
            "provider": record.get("provider"),
            "base_url": record.get("base_url"),
            "enabled": bool(record.get("enabled")),
            "revision": int(record.get("revision", 0)),
            "updated_at": record.get("updated_at"),
        })
        return f'"web-{hashlib.sha256(material.encode("utf-8")).hexdigest()}"'

    @staticmethod
    def _default_web_search_config() -> dict[str, Any]:
        return {
            "provider": "tavily",
            "base_url": TAVILY_BASE_URL,
            "enabled": False,
            "revision": 0,
            "updated_at": None,
        }

    @classmethod
    def _decode_web_search_config(cls, value: str | None) -> dict[str, Any]:
        if not value:
            return cls._default_web_search_config()
        try:
            parsed = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return cls._default_web_search_config()
        if not isinstance(parsed, dict):
            return cls._default_web_search_config()
        return {
            "provider": str(parsed.get("provider") or "tavily"),
            "base_url": str(parsed.get("base_url") or TAVILY_BASE_URL),
            "enabled": bool(parsed.get("enabled")),
            "revision": max(0, int(parsed.get("revision") or 0)),
            "updated_at": parsed.get("updated_at"),
        }

    def get_web_search_config(self) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT value FROM schema_meta WHERE key='web_search_config'"
            ).fetchone()
        return self._decode_web_search_config(row["value"] if row is not None else None)

    def assert_web_search_config_match(
        self, current: dict[str, Any], expected_etag: str | None,
    ) -> None:
        if not expected_etag:
            raise Conflict(
                "if_match_required", "If-Match is required for Web search configuration updates"
            )
        normalized = expected_etag.strip()
        if normalized.startswith("W/"):
            normalized = normalized[2:].strip()
        if normalized != self.web_search_config_etag(current):
            raise Conflict("stale_revision")

    def put_web_search_config(
        self,
        *,
        provider: str,
        base_url: str,
        enabled: bool,
        expected_etag: str | None,
    ) -> dict[str, Any]:
        provider_name, normalized_url = validate_web_search_config(provider, base_url)
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT value FROM schema_meta WHERE key='web_search_config'"
            ).fetchone()
            current = self._decode_web_search_config(
                row["value"] if row is not None else None
            )
            self.assert_web_search_config_match(current, expected_etag)
            updated = {
                "provider": provider_name,
                "base_url": normalized_url,
                "enabled": bool(enabled),
                "revision": int(current["revision"]) + 1,
                "updated_at": _now(),
            }
            connection.execute(
                """INSERT INTO schema_meta(key,value) VALUES('web_search_config',?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (_json(updated),),
            )
            self._audit(connection, "upsert", "web_search_config", "web-search")
        return updated

    def touch_web_search_config(
        self, expected_etag: str | None,
    ) -> dict[str, Any]:
        current = self.get_web_search_config()
        return self.put_web_search_config(
            provider=str(current["provider"]),
            base_url=str(current["base_url"]),
            enabled=bool(current["enabled"]),
            expected_etag=expected_etag,
        )

    # ---- Knowledge center ----------------------------------------------
    def create_knowledge_base(self, name: str, description: str = "") -> dict[str, Any]:
        if not name.strip():
            raise ValidationFailure("knowledge base name is required")
        identifier, now = _id(), _now()
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO knowledge_bases(id,name,description,created_at,updated_at) VALUES(?,?,?,?,?)",
                (identifier, name.strip(), description, now, now),
            )
            self._audit(connection, "create", "knowledge_base", identifier)
        return self.get_knowledge_base(identifier)

    def _knowledge_base_record(self, row: sqlite3.Row | dict[str, Any] | None) -> dict[str, Any]:
        if row is None:
            raise NotFound("knowledge base not found")
        record = dict(row)
        with self.database.connect() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM knowledge_sources WHERE knowledge_base_id=? AND deleted_at IS NULL",
                (record["id"],),
            ).fetchone()[0]
        return {
            "id": record["id"], "name": record["name"], "description": record["description"],
            "sourceCount": int(count), "activeIndexVersionId": record["active_index_version_id"],
            "status": record["status"], "revision": record["revision"],
            "createdAt": record["created_at"], "updatedAt": record["updated_at"],
            "deletedAt": record["deleted_at"],
            "workspaceIds": self.workspace_ids_for_asset(
                "knowledge_base",
                str(record["id"]),
            ),
        }

    def get_knowledge_base(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM knowledge_bases WHERE id=?", (identifier,)
            ).fetchone()
        if row is None or (row["deleted_at"] is not None and not include_deleted):
            raise NotFound("knowledge base not found")
        return self._knowledge_base_record(row)

    def list_knowledge_bases(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        where = "" if include_deleted else "WHERE deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""SELECT * FROM knowledge_bases {where}
                    ORDER BY (deleted_at IS NOT NULL),updated_at DESC,id"""
            ).fetchall()
        return [self._knowledge_base_record(row) for row in rows]

    def update_knowledge_base(
        self,
        identifier: str,
        expected_revision: int,
        *,
        name: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM knowledge_bases WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("knowledge base not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            next_name = current["name"] if name is None else name.strip()
            if not next_name:
                raise ValidationFailure("knowledge base name is required")
            connection.execute(
                """UPDATE knowledge_bases SET name=?,description=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (next_name, current["description"] if description is None else description, now, identifier),
            )
            self._audit(connection, "update", "knowledge_base", identifier)
        return self.get_knowledge_base(identifier)

    def delete_knowledge_base(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        """Trash only the container; sources, versions, indexes and CAS stay intact."""

        now = _now()
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM knowledge_bases WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("knowledge base not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE knowledge_bases SET deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, identifier),
            )
            self._audit(connection, "trash", "knowledge_base", identifier)
        return self.get_knowledge_base(identifier, include_deleted=True)

    def restore_knowledge_base(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM knowledge_bases WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("trashed knowledge base not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE knowledge_bases SET deleted_at=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, identifier),
            )
            self._audit(connection, "restore", "knowledge_base", identifier)
        return self.get_knowledge_base(identifier)

    def add_knowledge_source(
        self,
        knowledge_base_id: str,
        *,
        filename: str,
        media_type: str,
        data: bytes,
        expected_revision: int = -1,
    ) -> dict[str, Any]:
        knowledge_base = self.get_knowledge_base(knowledge_base_id)
        if expected_revision != -1 and knowledge_base["revision"] != expected_revision:
            raise Conflict("stale_revision")
        logical_path = normalize_source_logical_path(filename)
        suffix = "." + logical_path.rsplit(".", 1)[-1].lower() if "." in logical_path else ""
        if suffix not in SUPPORTED_SOURCE_SUFFIXES:
            raise ValidationFailure("only PDF, Markdown and TXT sources are supported")
        if len(data) > MAX_SOURCE_BYTES:
            raise ValidationFailure("source exceeds the 50 MiB local upload limit")
        blob_hash = self.content_store.put_bytes(data)
        fingerprint = hashlib.sha256(data).hexdigest()
        identifier, version_id, job_id, now = _id(), _id(), _id(), _now()
        with self.database.transaction() as connection:
            current_base = connection.execute(
                "SELECT revision FROM knowledge_bases WHERE id=? AND deleted_at IS NULL",
                (knowledge_base_id,),
            ).fetchone()
            if current_base is None:
                raise NotFound("knowledge base not found")
            if expected_revision != -1 and current_base["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """INSERT INTO knowledge_sources(
                    id,knowledge_base_id,filename,media_type,size,current_version_id,
                    fingerprint,status,page_count,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,'uploaded',NULL,?,?)""",
                (identifier, knowledge_base_id, logical_path, media_type or "application/octet-stream",
                 len(data), version_id, fingerprint, now, now),
            )
            connection.execute(
                """INSERT INTO knowledge_source_versions(
                    id,source_id,version_number,blob_hash,fingerprint,filename,media_type,size,
                    extracted_text,text_hash,page_count,status,created_at
                ) VALUES(?,?,?,?,?,?,?,?, '',?,NULL,'uploaded',?)""",
                (
                    version_id, identifier, 1, blob_hash, fingerprint, logical_path,
                    media_type or "application/octet-stream", len(data), _hash_text(""), now,
                ),
            )
            connection.execute(
                "INSERT INTO jobs(id,kind,status,payload_json,created_at,updated_at) VALUES(?,?,'queued',?,?,?)",
                (job_id, "knowledge_parse", _json({
                    "knowledge_base_id": knowledge_base_id,
                    "source_id": identifier,
                    "source_version_id": version_id,
                }), now, now),
            )
            connection.execute(
                "UPDATE knowledge_bases SET revision=revision+1,updated_at=? WHERE id=?",
                (now, knowledge_base_id),
            )
            self._audit(connection, "upload", "knowledge_source", identifier,
                        {"knowledge_base_id": knowledge_base_id, "blob_hash": blob_hash,
                         "version_id": version_id, "job_id": job_id})
            self._audit(connection, "create", "job", job_id, {"kind": "knowledge_parse"})
        return self.get_knowledge_source(identifier)

    def execute_knowledge_parse_job(self, job: dict[str, Any]) -> dict[str, Any]:
        payload = job.get("payload") or {}
        knowledge_base_id = str(payload.get("knowledge_base_id") or "")
        source_id = str(payload.get("source_id") or "")
        version_id = str(payload.get("source_version_id") or "")
        activate_on_success = bool(payload.get("activate_on_success"))
        if not knowledge_base_id or not source_id or not version_id:
            raise ValidationFailure("knowledge parse job payload is incomplete")

        try:
            with self.database.transaction() as connection:
                row = connection.execute(
                    """SELECT COALESCE(v.filename,s.filename) AS filename,
                              COALESCE(v.media_type,s.media_type) AS media_type,
                              COALESCE(v.size,s.size) AS size,v.fingerprint,
                              s.current_version_id,s.deleted_at,
                              s.status AS source_status,v.status AS version_status,v.blob_hash
                       FROM knowledge_sources s
                       JOIN knowledge_source_versions v ON v.source_id=s.id AND v.id=?
                       WHERE s.id=? AND s.knowledge_base_id=?""",
                    (version_id, source_id, knowledge_base_id),
                ).fetchone()
                if row is None or row["deleted_at"] is not None:
                    raise NotFound("knowledge source for parse job not found")
                if row["current_version_id"] != version_id and not activate_on_success:
                    return {"source_id": source_id, "source_version_id": version_id,
                            "resultId": version_id, "superseded": True}
                if row["version_status"] == "ready" and (
                    row["current_version_id"] == version_id or not activate_on_success
                ):
                    return {"source_id": source_id, "source_version_id": version_id,
                            "resultId": version_id, "recovered": True}
                self.assert_job_active(job["id"])
                now = _now()
                connection.execute(
                    "UPDATE knowledge_source_versions SET status='parsing',error=NULL WHERE id=?",
                    (version_id,),
                )
                if not activate_on_success:
                    connection.execute(
                        """UPDATE knowledge_sources SET status='parsing',error=NULL,
                           revision=revision+1,updated_at=? WHERE id=?""",
                        (now, source_id),
                    )
                filename, media_type, blob_hash = row["filename"], row["media_type"], row["blob_hash"]

            self.set_job_progress(job["id"], stage="parsing", progress=0.25,
                                  message="Parsing source")
            self.assert_job_active(job["id"])
            if not self.content_store.verify(blob_hash):
                raise ValidationFailure("source blob is missing or failed its SHA-256 integrity check")
            data = self.content_store.get_bytes(blob_hash)
            extracted_text, page_count = parse_source(filename, media_type, data)
            text_hash = _hash_text(extracted_text)
            self.assert_job_active(job["id"])
            self.set_job_progress(job["id"], stage="committing", progress=0.85,
                                  message="Publishing parsed source version")

            with self.database.transaction() as connection:
                job_state = connection.execute(
                    "SELECT status FROM jobs WHERE id=?", (job["id"],)
                ).fetchone()
                if job_state is None or job_state["status"] == "cancelled":
                    raise JobCancelled("job_cancelled")
                current = connection.execute(
                    "SELECT current_version_id,deleted_at FROM knowledge_sources WHERE id=? AND knowledge_base_id=?",
                    (source_id, knowledge_base_id),
                ).fetchone()
                connection.execute(
                    """UPDATE knowledge_source_versions
                       SET extracted_text=?,text_hash=?,page_count=?,status='ready',error=NULL
                       WHERE id=? AND source_id=?""",
                    (extracted_text, text_hash, page_count, version_id, source_id),
                )
                can_publish_replacement = (
                    activate_on_success and current is not None and current["deleted_at"] is None
                )
                if can_publish_replacement:
                    now = _now()
                    connection.execute(
                        """UPDATE knowledge_sources SET filename=?,media_type=?,size=?,
                           current_version_id=?,fingerprint=?,status='ready',page_count=?,error=NULL,
                           revision=revision+1,updated_at=? WHERE id=?""",
                        (
                            filename, media_type, int(row["size"]), version_id,
                            str(row["fingerprint"]), page_count, now, source_id,
                        ),
                    )
                    connection.execute(
                        "UPDATE knowledge_bases SET revision=revision+1,updated_at=? WHERE id=?",
                        (now, knowledge_base_id),
                    )
                    self._audit(connection, "replace", "knowledge_source", source_id, {
                        "version_id": version_id, "job_id": job["id"],
                    })
                elif current is not None and current["deleted_at"] is None and current["current_version_id"] == version_id:
                    now = _now()
                    connection.execute(
                        """UPDATE knowledge_sources SET status='ready',page_count=?,error=NULL,
                           revision=revision+1,updated_at=? WHERE id=?""",
                        (page_count, now, source_id),
                    )
                    connection.execute(
                        """UPDATE knowledge_bases
                           SET status=CASE WHEN status='indexing' THEN status ELSE 'ready' END,
                               updated_at=? WHERE id=?""",
                        (now, knowledge_base_id),
                    )
                    self._audit(connection, "parse", "knowledge_source", source_id,
                                {"version_id": version_id, "status": "ready"})
            return {"source_id": source_id, "source_version_id": version_id,
                    "resultId": version_id, "page_count": page_count,
                    "text_hash": text_hash}
        except Exception as error:
            reason = (str(error).strip() or error.__class__.__name__)[:2000]
            with self.database.transaction() as connection:
                version = connection.execute(
                    "SELECT status FROM knowledge_source_versions WHERE id=? AND source_id=?",
                    (version_id, source_id),
                ).fetchone()
                if version is not None and version["status"] != "ready":
                    connection.execute(
                        "UPDATE knowledge_source_versions SET status='error',error=? WHERE id=?",
                        (reason, version_id),
                    )
                source = connection.execute(
                    """SELECT current_version_id,deleted_at FROM knowledge_sources
                       WHERE id=? AND knowledge_base_id=?""",
                    (source_id, knowledge_base_id),
                ).fetchone()
                if (
                    not activate_on_success and source is not None
                    and source["deleted_at"] is None and source["current_version_id"] == version_id
                ):
                    now = _now()
                    connection.execute(
                        """UPDATE knowledge_sources SET status='error',page_count=NULL,error=?,
                           revision=revision+1,updated_at=? WHERE id=?""",
                        (reason, now, source_id),
                    )
                    usable = connection.execute(
                        """SELECT EXISTS(
                               SELECT 1 FROM knowledge_sources s
                               JOIN knowledge_source_versions v ON v.id=s.current_version_id
                               WHERE s.knowledge_base_id=? AND s.deleted_at IS NULL
                                 AND s.status='ready' AND v.status='ready'
                           ) OR EXISTS(
                               SELECT 1 FROM knowledge_bases
                               WHERE id=? AND active_index_version_id IS NOT NULL
                           )""",
                        (knowledge_base_id, knowledge_base_id),
                    ).fetchone()[0]
                    connection.execute(
                        """UPDATE knowledge_bases
                           SET status=CASE WHEN status='indexing' THEN status ELSE ? END,
                               updated_at=? WHERE id=?""",
                        ("ready" if usable else "error", now, knowledge_base_id),
                    )
                    self._audit(connection, "parse", "knowledge_source", source_id,
                                {"version_id": version_id, "status": "error", "error": reason})
            raise

    def retry_knowledge_source(
        self,
        knowledge_base_id: str,
        source_id: str,
        expected_revision: int,
    ) -> dict[str, Any]:
        job_id, now = _id(), _now()
        with self.database.transaction() as connection:
            source = connection.execute(
                """SELECT current_version_id,status,revision,deleted_at FROM knowledge_sources
                   WHERE id=? AND knowledge_base_id=?""",
                (source_id, knowledge_base_id),
            ).fetchone()
            if source is None or source["deleted_at"] is not None:
                raise NotFound("knowledge source not found for knowledge base")
            if expected_revision != -1 and source["revision"] != expected_revision:
                raise Conflict("stale_revision")
            if source["status"] != "error":
                raise Conflict("source_not_failed", "only failed source parsing can be retried")
            version_id = str(source["current_version_id"])
            active = connection.execute(
                """SELECT id FROM jobs WHERE kind='knowledge_parse'
                   AND status IN ('queued','running')
                   AND json_extract(payload_json,'$.source_id')=?
                   AND json_extract(payload_json,'$.source_version_id')=? LIMIT 1""",
                (source_id, version_id),
            ).fetchone()
            if active is not None:
                raise Conflict("source_parse_in_progress")
            connection.execute(
                "UPDATE knowledge_source_versions SET status='uploaded',error=NULL WHERE id=?",
                (version_id,),
            )
            connection.execute(
                """UPDATE knowledge_sources SET status='uploaded',error=NULL,
                   revision=revision+1,updated_at=? WHERE id=?""",
                (now, source_id),
            )
            connection.execute(
                "INSERT INTO jobs(id,kind,status,payload_json,created_at,updated_at) VALUES(?,?,'queued',?,?,?)",
                (job_id, "knowledge_parse", _json({
                    "knowledge_base_id": knowledge_base_id,
                    "source_id": source_id,
                    "source_version_id": version_id,
                }), now, now),
            )
            self._audit(connection, "retry", "knowledge_source", source_id,
                        {"version_id": version_id, "job_id": job_id})
            self._audit(connection, "create", "job", job_id, {"kind": "knowledge_parse"})
        return self.get_knowledge_source(source_id)

    def replace_knowledge_source(self, knowledge_base_id: str, source_id: str, *, filename: str,
                                 media_type: str, data: bytes,
                                 expected_revision: int = -1) -> dict[str, Any]:
        current = self.get_knowledge_source(source_id)
        if current["knowledgeBaseId"] != knowledge_base_id:
            raise NotFound("knowledge source not found for knowledge base")
        if expected_revision != -1 and current["revision"] != expected_revision:
            raise Conflict("stale_revision")
        if current["status"] in {"uploaded", "parsing"}:
            raise Conflict("source_parse_in_progress")
        logical_path = replacement_source_logical_path(
            str(current.get("logicalPath") or current["filename"]), filename
        )
        suffix = "." + logical_path.rsplit(".", 1)[-1].lower() if "." in logical_path else ""
        if suffix not in SUPPORTED_SOURCE_SUFFIXES:
            raise ValidationFailure("only PDF, Markdown and TXT sources are supported")
        if len(data) > MAX_SOURCE_BYTES:
            raise ValidationFailure("source exceeds the 50 MiB local upload limit")
        blob_hash, fingerprint = self.content_store.put_bytes(data), hashlib.sha256(data).hexdigest()
        now, version_id, job_id = _now(), _id(), _id()
        with self.database.transaction() as connection:
            transactional_source = connection.execute(
                """SELECT s.revision,s.status FROM knowledge_sources s JOIN knowledge_bases b
                   ON b.id=s.knowledge_base_id
                   WHERE s.id=? AND s.knowledge_base_id=? AND s.deleted_at IS NULL
                     AND b.deleted_at IS NULL""",
                (source_id, knowledge_base_id),
            ).fetchone()
            if transactional_source is None:
                raise NotFound("knowledge source not found for knowledge base")
            if expected_revision != -1 and transactional_source["revision"] != expected_revision:
                raise Conflict("stale_revision")
            if transactional_source["status"] in {"uploaded", "parsing"}:
                raise Conflict("source_parse_in_progress")
            live = connection.execute(
                """SELECT id FROM jobs WHERE kind='knowledge_parse'
                   AND status IN ('queued','running')
                   AND json_extract(payload_json,'$.source_id')=? LIMIT 1""",
                (source_id,),
            ).fetchone()
            if live is not None:
                raise Conflict("source_parse_in_progress")
            version_number = int(connection.execute(
                "SELECT COALESCE(MAX(version_number),0)+1 FROM knowledge_source_versions WHERE source_id=?",
                (source_id,),
            ).fetchone()[0])
            connection.execute(
                """INSERT INTO knowledge_source_versions(
                    id,source_id,version_number,blob_hash,fingerprint,filename,media_type,size,
                    extracted_text,text_hash,page_count,status,created_at
                ) VALUES(?,?,?,?,?,?,?,?, '',?,NULL,'uploaded',?)""",
                (
                    version_id, source_id, version_number, blob_hash, fingerprint,
                    logical_path, media_type or "application/octet-stream", len(data),
                    _hash_text(""), now,
                ),
            )
            connection.execute(
                """INSERT INTO jobs(
                    id,kind,status,payload_json,stage,message,created_at,updated_at
                ) VALUES(?,'knowledge_parse','queued',?,'queued','Replacement parse queued',?,?)""",
                (job_id, _json({
                    "knowledge_base_id": knowledge_base_id,
                    "source_id": source_id,
                    "source_version_id": version_id,
                    "activate_on_success": True,
                }), now, now),
            )
            self._audit(connection, "stage_replace", "knowledge_source", source_id,
                        {"version_id": version_id, "version": version_number, "job_id": job_id})
            self._audit(connection, "create", "job", job_id, {"kind": "knowledge_parse"})
        return self.get_job(job_id)

    @staticmethod
    def _source_record(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"], "knowledgeBaseId": record["knowledge_base_id"],
            "filename": record["filename"], "logicalPath": record["filename"],
            "mediaType": record["media_type"],
            "size": record["size"], "versionId": record["current_version_id"],
            "fingerprint": record["fingerprint"], "status": record["status"],
            "pageCount": record["page_count"], "error": record["error"],
            "jobId": record.get("parse_job_id"),
            "revision": record["revision"], "createdAt": record["created_at"],
            "updatedAt": record["updated_at"], "deletedAt": record["deleted_at"],
        }

    def get_knowledge_source(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        source_filter = "" if include_deleted else "AND s.deleted_at IS NULL"
        with self.database.connect() as connection:
            row = connection.execute(
                """SELECT s.*,
                          (SELECT j.id FROM jobs j
                           WHERE j.kind='knowledge_parse'
                             AND json_extract(j.payload_json,'$.source_id')=s.id
                             AND json_extract(j.payload_json,'$.source_version_id')=s.current_version_id
                           ORDER BY j.rowid DESC LIMIT 1) AS parse_job_id
                   FROM knowledge_sources s
                   JOIN knowledge_bases b ON b.id=s.knowledge_base_id
                   WHERE s.id=? AND b.deleted_at IS NULL """ + source_filter,
                (identifier,),
            ).fetchone()
        if row is None:
            raise NotFound("knowledge source not found")
        return self._source_record(row)

    def list_knowledge_sources(
        self, knowledge_base_id: str, *, include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        self.get_knowledge_base(knowledge_base_id)
        source_filter = "" if include_deleted else "AND s.deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT s.*,
                          (SELECT j.id FROM jobs j
                           WHERE j.kind='knowledge_parse'
                             AND json_extract(j.payload_json,'$.source_id')=s.id
                             AND json_extract(j.payload_json,'$.source_version_id')=s.current_version_id
                           ORDER BY j.rowid DESC LIMIT 1) AS parse_job_id
                   FROM knowledge_sources s
                   WHERE s.knowledge_base_id=? """ + source_filter + """
                   ORDER BY (s.deleted_at IS NOT NULL),s.updated_at DESC,s.id""",
                (knowledge_base_id,),
            ).fetchall()
        return [self._source_record(row) for row in rows]

    def preview_knowledge_source_version(
        self,
        source_id: str,
        source_version_id: str,
        *,
        page: int | None = None,
        offset: int = 0,
        limit: int = KNOWLEDGE_PREVIEW_DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """Return a bounded preview of one exact, immutable source version.

        This intentionally queries the requested version directly.  It must
        never substitute ``knowledge_sources.current_version_id`` because
        citations and compiled books need to remain inspectable after a source
        has been replaced or moved to the trash.
        """

        if not source_id or not source_version_id:
            raise ValidationFailure("source id and source version id are required")
        if offset < 0 or offset > KNOWLEDGE_PREVIEW_MAX_OFFSET:
            raise ValidationFailure("preview offset is outside the supported range")
        if limit < 1 or limit > KNOWLEDGE_PREVIEW_MAX_LIMIT:
            raise ValidationFailure(
                f"preview limit must be between 1 and {KNOWLEDGE_PREVIEW_MAX_LIMIT}"
            )
        with self.database.connect() as connection:
            row = connection.execute(
                """SELECT s.id AS source_id,s.knowledge_base_id,s.current_version_id,
                          s.deleted_at,v.id AS source_version_id,v.version_number,
                          v.filename,v.media_type,v.fingerprint,v.extracted_text,
                          v.text_hash,v.page_count,v.status
                   FROM knowledge_source_versions v
                   JOIN knowledge_sources s ON s.id=v.source_id
                   WHERE s.id=? AND v.id=?""",
                (source_id, source_version_id),
            ).fetchone()
        if row is None:
            raise NotFound("requested knowledge source version not found")
        if row["status"] != "ready":
            raise Conflict("source_version_not_ready")

        filename = str(row["filename"] or "")
        media_type = str(row["media_type"] or "application/octet-stream")
        is_pdf = filename.casefold().endswith(".pdf") or media_type.casefold() == "application/pdf"
        extracted_text = str(row["extracted_text"] or "")
        page_count = int(row["page_count"]) if row["page_count"] is not None else None

        if is_pdf:
            if offset != 0:
                raise ValidationFailure("PDF preview uses page rather than offset")
            selected_page = 1 if page is None else page
            if selected_page < 1:
                raise ValidationFailure("PDF preview page must be positive")
            pages = extracted_text.split("\f")
            effective_page_count = page_count if page_count is not None else len(pages)
            if selected_page > effective_page_count or selected_page > len(pages):
                raise ValidationFailure("PDF preview page is outside the source version")
            full_text = pages[selected_page - 1]
            preview_text = full_text[:limit]
            returned_offset = 0
            truncated = len(full_text) > len(preview_text)
        else:
            if page is not None:
                raise ValidationFailure("text preview uses offset and limit rather than page")
            selected_page = None
            preview_text = extracted_text[offset:offset + limit]
            returned_offset = offset
            truncated = offset + len(preview_text) < len(extracted_text)

        return {
            "sourceId": row["source_id"],
            "sourceVersionId": row["source_version_id"],
            "knowledgeBaseId": row["knowledge_base_id"],
            "versionNumber": int(row["version_number"]),
            "filename": filename,
            "mediaType": media_type,
            "fingerprint": row["fingerprint"],
            "textHash": row["text_hash"],
            "page": selected_page,
            "pageCount": page_count,
            "offset": returned_offset,
            "limit": limit,
            "truncated": truncated,
            "text": preview_text,
            "isCurrent": row["current_version_id"] == row["source_version_id"],
            "sourceDeleted": row["deleted_at"] is not None,
        }

    def delete_knowledge_source(
        self, knowledge_base_id: str, source_id: str, expected_revision: int
    ) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            source = connection.execute(
                """SELECT s.* FROM knowledge_sources s JOIN knowledge_bases b
                   ON b.id=s.knowledge_base_id
                   WHERE s.id=? AND s.knowledge_base_id=? AND s.deleted_at IS NULL
                     AND b.deleted_at IS NULL""",
                (source_id, knowledge_base_id),
            ).fetchone()
            if source is None:
                raise NotFound("knowledge source not found for knowledge base")
            if expected_revision != -1 and source["revision"] != expected_revision:
                raise Conflict("stale_revision")
            active_job = connection.execute(
                """SELECT 1 FROM jobs WHERE kind='knowledge_parse'
                   AND status IN ('queued','running')
                   AND json_extract(payload_json,'$.source_id')=? LIMIT 1""",
                (source_id,),
            ).fetchone()
            if active_job is not None:
                raise Conflict("source_parse_in_progress")
            connection.execute(
                """UPDATE knowledge_sources SET deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, source_id),
            )
            connection.execute(
                "UPDATE knowledge_bases SET revision=revision+1,updated_at=? WHERE id=?",
                (now, knowledge_base_id),
            )
            self._audit(connection, "trash", "knowledge_source", source_id)
        return self.get_knowledge_source(source_id, include_deleted=True)

    def restore_knowledge_source(
        self, knowledge_base_id: str, source_id: str, expected_revision: int
    ) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            source = connection.execute(
                """SELECT s.* FROM knowledge_sources s JOIN knowledge_bases b
                   ON b.id=s.knowledge_base_id
                   WHERE s.id=? AND s.knowledge_base_id=? AND s.deleted_at IS NOT NULL
                     AND b.deleted_at IS NULL""",
                (source_id, knowledge_base_id),
            ).fetchone()
            if source is None:
                raise NotFound("trashed knowledge source not found for knowledge base")
            if expected_revision != -1 and source["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE knowledge_sources SET deleted_at=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, source_id),
            )
            connection.execute(
                "UPDATE knowledge_bases SET revision=revision+1,updated_at=? WHERE id=?",
                (now, knowledge_base_id),
            )
            self._audit(connection, "restore", "knowledge_source", source_id)
        return self.get_knowledge_source(source_id)

    def build_knowledge_index(
        self,
        knowledge_base_id: str,
        engine: str = "bm25",
        expected_revision: int = -1,
    ) -> dict[str, Any]:
        knowledge_base = self.get_knowledge_base(knowledge_base_id)
        if expected_revision != -1 and knowledge_base["revision"] != expected_revision:
            raise Conflict("stale_revision")
        normalized_engine = engine.strip().lower()
        if normalized_engine == "llama_index":
            # `/capabilities` exposes the product capability id; keep the
            # persisted engine name explicit about the two fused paths.
            normalized_engine = "hybrid_bm25"
        if normalized_engine not in {"bm25", "hybrid_bm25"}:
            raise ValidationFailure("requested retrieval engine is not enabled")
        with self.database.connect() as connection:
            source_count = connection.execute(
                """SELECT COUNT(*) FROM knowledge_sources s
                   JOIN knowledge_source_versions v ON v.id=s.current_version_id
                   WHERE s.knowledge_base_id=? AND s.deleted_at IS NULL
                     AND s.status='ready' AND v.status='ready'""",
                (knowledge_base_id,),
            ).fetchone()[0]
        if not source_count:
            raise ValidationFailure("knowledge base has no parsed sources")
        version_id, job_id, now = _id(), _id(), _now()
        with self.database.transaction() as connection:
            current_base = connection.execute(
                "SELECT revision FROM knowledge_bases WHERE id=? AND deleted_at IS NULL",
                (knowledge_base_id,),
            ).fetchone()
            if current_base is None:
                raise NotFound("knowledge base not found")
            if expected_revision != -1 and current_base["revision"] != expected_revision:
                raise Conflict("stale_revision")
            version_number = int(connection.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM knowledge_index_versions WHERE knowledge_base_id=?",
                (knowledge_base_id,),
            ).fetchone()[0])
            connection.execute(
                """INSERT INTO knowledge_index_versions(
                    id,knowledge_base_id,engine,version,status,created_at
                ) VALUES(?,?,?,?, 'building',?)""",
                (version_id, knowledge_base_id, normalized_engine, version_number, now),
            )
            connection.execute(
                "INSERT INTO jobs(id,kind,status,payload_json,created_at,updated_at) VALUES(?,?,'queued',?,?,?)",
                (job_id, "knowledge_index", _json({
                    "knowledge_base_id": knowledge_base_id,
                    "engine": normalized_engine,
                    "index_version_id": version_id,
                }), now, now),
            )
            connection.execute(
                """UPDATE knowledge_bases SET status='indexing',revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, knowledge_base_id),
            )
            self._audit(connection, "create", "job", job_id, {"kind": "knowledge_index"})
        return self.get_job(job_id)

    def execute_knowledge_index_job(self, job: dict[str, Any]) -> dict[str, Any]:
        payload = job.get("payload") or {}
        knowledge_base_id = str(payload.get("knowledge_base_id") or "")
        version_id = str(payload.get("index_version_id") or "")
        engine = str(payload.get("engine") or "bm25").strip().lower()
        if not knowledge_base_id or not version_id:
            raise ValidationFailure("knowledge index job payload is incomplete")
        try:
            self.begin_job_execution(job["id"])
            with self.database.connect() as connection:
                version = connection.execute(
                    "SELECT engine,status,document_count,chunk_count FROM knowledge_index_versions WHERE id=? AND knowledge_base_id=?",
                    (version_id, knowledge_base_id),
                ).fetchone()
                if version is None:
                    raise NotFound("knowledge index version not found")
                if version["status"] in {"ready", "active"}:
                    return {"index_version_id": version_id, "resultId": version_id,
                            "document_count": version["document_count"],
                            "chunk_count": version["chunk_count"], "recovered": True}
                source_rows = connection.execute(
                    """SELECT s.id AS source_id,s.current_version_id,v.extracted_text,v.page_count
                       FROM knowledge_sources s JOIN knowledge_source_versions v
                       ON v.id=s.current_version_id
                       WHERE s.knowledge_base_id=? AND s.deleted_at IS NULL
                         AND s.status='ready' AND v.status='ready'""",
                    (knowledge_base_id,),
                ).fetchall()
            if not source_rows:
                raise ValidationFailure("knowledge base has no parsed sources")

            engine = str(version["engine"])
            chunk_rows: list[dict[str, Any]] = []
            for source in source_rows:
                for position, (page, text, start_offset, end_offset) in enumerate(
                    _chunks_with_offsets(
                        source["extracted_text"], paginated=source["page_count"] is not None
                    )
                ):
                    text_hash = _hash_text(text)
                    chunk_rows.append({
                        "chunkId": _knowledge_chunk_id(
                            version_id, source["current_version_id"], position, page, text_hash
                        ),
                        "indexVersionId": version_id,
                        "sourceId": source["source_id"],
                        "sourceVersionId": source["current_version_id"],
                        "position": position,
                        "page": page,
                        "startOffset": start_offset,
                        "endOffset": end_offset,
                        "text": text,
                        "searchText": _search_tokens(text),
                        "quoteHash": text_hash,
                    })
            if not chunk_rows:
                raise ValidationFailure("knowledge base produced no indexable chunks")

            self.set_job_progress(job["id"], stage="indexing", progress=0.3,
                                  message="Building immutable index version")
            self.assert_job_active(job["id"])
            if engine == "hybrid_bm25":
                vector_index = getattr(self, "vector_index", None)
                retrieval_adapter = getattr(self, "retrieval_adapter", None)
                if vector_index is None or retrieval_adapter is None:
                    raise ValidationFailure("LlamaIndex vector adapter is not configured; use BM25")
                capability = retrieval_adapter.capability()
                if capability.get("status") != "ready":
                    raise ValidationFailure(str(capability.get("detail") or "hybrid retrieval is unavailable"))
                # Embedding and immutable artifact publication happen before
                # the SQLite version can become ready. An endpoint or disk
                # failure therefore cannot partially replace the active index.
                vector_index.build(version_id, chunk_rows)

            self.assert_job_active(job["id"])
            self.set_job_progress(job["id"], stage="committing", progress=0.9,
                                  message="Publishing index version")
            with self.database.transaction() as connection:
                job_state = connection.execute(
                    "SELECT status FROM jobs WHERE id=?", (job["id"],)
                ).fetchone()
                if job_state is None or job_state["status"] == "cancelled":
                    raise JobCancelled("job_cancelled")
                for chunk in chunk_rows:
                    connection.execute(
                        """INSERT INTO knowledge_chunks(
                            id,index_version_id,source_id,source_version_id,position,page,text,search_text,text_hash
                        ) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (chunk["chunkId"], version_id, chunk["sourceId"], chunk["sourceVersionId"],
                         chunk["position"], chunk["page"], chunk["text"], chunk["searchText"],
                         chunk["quoteHash"]),
                    )
                    connection.execute(
                        "INSERT INTO knowledge_chunks_fts(chunk_id,index_version_id,search_text) VALUES(?,?,?)",
                        (chunk["chunkId"], version_id, chunk["searchText"]),
                    )
                connection.execute(
                    """UPDATE knowledge_index_versions SET status='ready',document_count=?,chunk_count=?
                       WHERE id=?""", (len(source_rows), len(chunk_rows), version_id),
                )
                connection.execute("UPDATE knowledge_bases SET status='ready',updated_at=? WHERE id=?", (_now(), knowledge_base_id))
            return {"index_version_id": version_id, "resultId": version_id,
                    "document_count": len(source_rows), "chunk_count": len(chunk_rows)}
        except Exception as error:
            with self.database.connect() as connection:
                completed = connection.execute(
                    """SELECT status,document_count,chunk_count FROM knowledge_index_versions
                       WHERE id=? AND knowledge_base_id=?""",
                    (version_id, knowledge_base_id),
                ).fetchone()
            if completed is not None and completed["status"] in {"ready", "active"}:
                # Another recovered worker completed the immutable version
                # while this execution was still resolving its filesystem
                # artifact. Never downgrade or delete that successful result.
                return {
                    "index_version_id": version_id,
                    "resultId": version_id,
                    "document_count": completed["document_count"],
                    "chunk_count": completed["chunk_count"],
                    "recovered": True,
                }
            if engine == "hybrid_bm25":
                vector_index = getattr(self, "vector_index", None)
                if vector_index is not None:
                    try:
                        vector_index.discard(version_id)
                    except Exception:
                        pass
            with self.database.transaction() as connection:
                connection.execute("UPDATE knowledge_index_versions SET status='failed',error=? WHERE id=?", (str(error), version_id))
                active = connection.execute(
                    "SELECT active_index_version_id FROM knowledge_bases WHERE id=?", (knowledge_base_id,)
                ).fetchone()
                connection.execute(
                    "UPDATE knowledge_bases SET status=?,updated_at=? WHERE id=?",
                    ("ready" if active and active[0] else "error", _now(), knowledge_base_id),
                )
            raise

    @staticmethod
    def _index_record(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"], "knowledgeBaseId": record["knowledge_base_id"],
            "engine": record["engine"], "version": record["version"], "status": record["status"],
            "documentCount": record["document_count"], "chunkCount": record["chunk_count"],
            "error": record["error"], "createdAt": record["created_at"],
            "activatedAt": record["activated_at"],
        }

    def list_index_versions(self, knowledge_base_id: str) -> list[dict[str, Any]]:
        self.get_knowledge_base(knowledge_base_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM knowledge_index_versions WHERE knowledge_base_id=? ORDER BY version DESC",
                (knowledge_base_id,),
            ).fetchall()
        return [self._index_record(row) for row in rows]

    def activate_index_version(
        self, knowledge_base_id: str, version_id: str, expected_revision: int = -1
    ) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            knowledge_base = connection.execute(
                "SELECT revision FROM knowledge_bases WHERE id=? AND deleted_at IS NULL",
                (knowledge_base_id,),
            ).fetchone()
            if knowledge_base is None:
                raise NotFound("knowledge base not found")
            if expected_revision != -1 and knowledge_base["revision"] != expected_revision:
                raise Conflict("stale_revision")
            row = connection.execute(
                "SELECT * FROM knowledge_index_versions WHERE id=? AND knowledge_base_id=?",
                (version_id, knowledge_base_id),
            ).fetchone()
            if row is None:
                raise NotFound("index version not found")
            if row["status"] not in {"ready", "active"}:
                raise Conflict("index_not_ready")
            if row["engine"] == "hybrid_bm25":
                vector_index = getattr(self, "vector_index", None)
                if vector_index is None or not vector_index.is_ready(version_id):
                    raise Conflict("vector_index_artifact_unavailable")
            connection.execute(
                "UPDATE knowledge_index_versions SET status='ready',activated_at=NULL WHERE knowledge_base_id=? AND status='active'",
                (knowledge_base_id,),
            )
            connection.execute(
                "UPDATE knowledge_index_versions SET status='active',activated_at=? WHERE id=?", (now, version_id)
            )
            connection.execute(
                """UPDATE knowledge_bases SET active_index_version_id=?,status='ready',
                   revision=revision+1,updated_at=? WHERE id=?""",
                (version_id, now, knowledge_base_id),
            )
            self._audit(connection, "activate", "knowledge_index", version_id)
        return next(item for item in self.list_index_versions(knowledge_base_id) if item["id"] == version_id)

    def search_knowledge(self, query: str, *, knowledge_base_ids: list[str] | None = None,
                         limit: int = 10) -> list[dict[str, Any]]:
        if not query.strip():
            return []
        tokenized = _search_tokens(query)
        if not tokenized:
            return []
        terms = list(dict.fromkeys(tokenized.split()))[:24]
        match = " OR ".join(f'"{term}"' for term in terms)
        bases = knowledge_base_ids or [item["id"] for item in self.list_knowledge_bases()]
        if not bases:
            return []
        placeholders = ",".join("?" for _ in bases)
        with self.database.connect() as connection:
            active_rows = connection.execute(
                f"""SELECT active_index_version_id FROM knowledge_bases
                    WHERE id IN ({placeholders}) AND active_index_version_id IS NOT NULL
                      AND deleted_at IS NULL""",
                tuple(bases),
            ).fetchall()
            active_ids = [row[0] for row in active_rows]
            if not active_ids:
                return []
            index_placeholders = ",".join("?" for _ in active_ids)
            rows = connection.execute(
                f"""SELECT c.*,s.filename,bm25(knowledge_chunks_fts) AS score
                    FROM knowledge_chunks_fts
                    JOIN knowledge_chunks c ON c.id=knowledge_chunks_fts.chunk_id
                    JOIN knowledge_sources s ON s.id=c.source_id
                    WHERE knowledge_chunks_fts MATCH ?
                      AND c.index_version_id IN ({index_placeholders})
                      AND s.deleted_at IS NULL
                    ORDER BY score LIMIT ?""",
                (match, *active_ids, max(1, min(limit, 50))),
            ).fetchall()
        bm25_hits = [
            {
                "id": row["id"], "sourceId": row["source_id"],
                "sourceVersionId": row["source_version_id"], "filename": row["filename"],
                "text": row["text"], "page": row["page"], "chunkId": row["id"],
                "quoteHash": row["text_hash"], "score": float(row["score"]),
            }
            for row in rows
        ]
        retrieval_adapter = getattr(self, "retrieval_adapter", None)
        if retrieval_adapter is None:
            return self._add_knowledge_preview_offsets(bm25_hits)
        try:
            results = retrieval_adapter.search(
                query,
                bm25_hits=bm25_hits,
                knowledge_base_ids=knowledge_base_ids,
                limit=max(1, min(limit, 50)),
            )
        except Exception:
            # An optional adapter is never allowed to make the offline lexical
            # path unavailable, including a faulty third-party implementation.
            results = bm25_hits
        return self._add_knowledge_preview_offsets(results)

    def _add_knowledge_preview_offsets(
        self, hits: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Attach page or text offsets without changing the immutable anchor."""

        chunk_ids = [str(hit.get("chunkId") or "") for hit in hits]
        chunk_ids = list(dict.fromkeys(item for item in chunk_ids if item))
        if not chunk_ids:
            return hits
        placeholders = ",".join("?" for _ in chunk_ids)
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""SELECT c.id,c.position,c.source_version_id,v.extracted_text,v.page_count
                    FROM knowledge_chunks c
                    JOIN knowledge_source_versions v ON v.id=c.source_version_id
                    WHERE c.id IN ({placeholders})""",
                tuple(chunk_ids),
            ).fetchall()
        chunk_rows = {str(row["id"]): row for row in rows}
        offsets_by_version: dict[str, list[tuple[int | None, str, int, int]]] = {}
        enriched: list[dict[str, Any]] = []
        for original in hits:
            hit = dict(original)
            row = chunk_rows.get(str(hit.get("chunkId") or ""))
            if row is None:
                enriched.append(hit)
                continue
            version_id = str(row["source_version_id"])
            chunks = offsets_by_version.get(version_id)
            if chunks is None:
                chunks = _chunks_with_offsets(
                    str(row["extracted_text"] or ""), paginated=row["page_count"] is not None
                )
                offsets_by_version[version_id] = chunks
            position = int(row["position"])
            if 0 <= position < len(chunks):
                page, text, start_offset, end_offset = chunks[position]
                if text == str(hit.get("text") or ""):
                    if page is not None:
                        hit["page"] = page
                    else:
                        hit["startOffset"] = start_offset
                        hit["endOffset"] = end_offset
            enriched.append(hit)
        return enriched

    # ---- Notebook and immutable learning-source versions ---------------
    def create_notebook(self, title: str, description: str = "") -> dict[str, Any]:
        if not title.strip():
            raise ValidationFailure("notebook title is required")
        identifier, now = _id(), _now()
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO notebooks(id,title,description,created_at,updated_at) VALUES(?,?,?,?,?)",
                (identifier, title.strip(), description, now, now),
            )
            self._audit(connection, "create", "notebook", identifier)
        return self.get_notebook(identifier)

    def _notebook_record(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        with self.database.connect() as connection:
            count = connection.execute(
                """SELECT COUNT(*) FROM notebook_records
                   WHERE notebook_id=? AND deleted_at IS NULL""",
                (record["id"],),
            ).fetchone()[0]
        return {
            "id": record["id"], "title": record["title"],
            "description": record["description"], "recordCount": int(count),
            "revision": record["revision"], "createdAt": record["created_at"],
            "updatedAt": record["updated_at"], "deletedAt": record["deleted_at"],
            "workspaceIds": self.workspace_ids_for_asset(
                "notebook",
                str(record["id"]),
            ),
        }

    def get_notebook(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM notebooks WHERE id=?", (identifier,)).fetchone()
        if row is None or (row["deleted_at"] is not None and not include_deleted):
            raise NotFound("notebook not found")
        return self._notebook_record(row)

    def list_notebooks(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        where = "" if include_deleted else "WHERE deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""SELECT * FROM notebooks {where}
                    ORDER BY (deleted_at IS NOT NULL),updated_at DESC,id"""
            ).fetchall()
        return [self._notebook_record(row) for row in rows]

    def update_notebook(
        self,
        identifier: str,
        expected_revision: int,
        *,
        title: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM notebooks WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("notebook not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            next_title = current["title"] if title is None else title.strip()
            if not next_title:
                raise ValidationFailure("notebook title is required")
            connection.execute(
                """UPDATE notebooks SET title=?,description=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (next_title, current["description"] if description is None else description, now, identifier),
            )
            self._audit(connection, "update", "notebook", identifier)
        return self.get_notebook(identifier)

    def delete_notebook(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM notebooks WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("notebook not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE notebooks SET deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, identifier),
            )
            self._audit(connection, "trash", "notebook", identifier)
        return self.get_notebook(identifier, include_deleted=True)

    def restore_notebook(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM notebooks WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("trashed notebook not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE notebooks SET deleted_at=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, identifier),
            )
            self._audit(connection, "restore", "notebook", identifier)
        return self.get_notebook(identifier)

    def create_notebook_record(
        self,
        notebook_id: str,
        *,
        title: str = "",
        content: str,
        assets: list[dict[str, Any]] | None = None,
        expected_revision: int = -1,
    ) -> dict[str, Any]:
        if not content.strip():
            raise ValidationFailure("notebook record content is required")
        identifier, now = _id(), _now()
        with self.database.transaction() as connection:
            notebook = connection.execute(
                "SELECT revision FROM notebooks WHERE id=? AND deleted_at IS NULL", (notebook_id,)
            ).fetchone()
            if notebook is None:
                raise NotFound("notebook not found")
            if expected_revision != -1 and notebook["revision"] != expected_revision:
                raise Conflict("stale_revision")
            canonical_assets = self.canonicalize_asset_refs(assets or [])
            connection.execute(
                """INSERT INTO notebook_records(
                    id,notebook_id,title,content,asset_refs_json,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?)""",
                (
                    identifier, notebook_id, title.strip(), content,
                    _json(canonical_assets), now, now,
                ),
            )
            snapshot_notebook_record(connection, identifier)
            connection.execute("UPDATE notebooks SET revision=revision+1,updated_at=? WHERE id=?", (now, notebook_id))
            self._audit(connection, "create", "notebook_record", identifier)
        return self.get_notebook_record(identifier)

    @staticmethod
    def _notebook_record_entry(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"], "notebookId": record["notebook_id"],
            "title": record["title"], "content": record["content"],
            "assets": json.loads(record["asset_refs_json"]), "revision": record["revision"],
            "createdAt": record["created_at"], "updatedAt": record["updated_at"],
            "deletedAt": record["deleted_at"],
        }

    def get_notebook_record(
        self, identifier: str, *, include_deleted: bool = False
    ) -> dict[str, Any]:
        record_filter = "" if include_deleted else "AND r.deleted_at IS NULL"
        with self.database.connect() as connection:
            row = connection.execute(
                """SELECT r.* FROM notebook_records r JOIN notebooks n ON n.id=r.notebook_id
                   WHERE r.id=? AND n.deleted_at IS NULL """ + record_filter,
                (identifier,),
            ).fetchone()
        if row is None:
            raise NotFound("notebook record not found")
        return self._notebook_record_entry(row)

    def list_notebook_records(
        self, notebook_id: str, *, include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        self.get_notebook(notebook_id)
        where = "" if include_deleted else "AND deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT * FROM notebook_records WHERE notebook_id=? """ + where + """
                   ORDER BY (deleted_at IS NOT NULL),updated_at DESC,id""",
                (notebook_id,),
            ).fetchall()
        return [self._notebook_record_entry(row) for row in rows]

    @staticmethod
    def _notebook_record_version_entry(
        row: sqlite3.Row | dict[str, Any],
    ) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"],
            "recordId": record["record_id"],
            "notebookId": record["notebook_id"],
            "revision": int(record["revision_number"]),
            "title": record["title"],
            "content": record["content"],
            "assets": json.loads(record["asset_refs_json"]),
            "contentHash": record["content_hash"],
            "deletedAt": record["deleted_at"],
            "createdAt": record["created_at"],
        }

    def list_notebook_record_versions(self, record_id: str) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT v.*,r.notebook_id FROM notebook_record_versions v
                   JOIN notebook_records r ON r.id=v.record_id
                   WHERE v.record_id=? ORDER BY v.revision_number DESC,v.id""",
                (record_id,),
            ).fetchall()
            if not rows and connection.execute(
                "SELECT 1 FROM notebook_records WHERE id=?", (record_id,)
            ).fetchone() is None:
                raise NotFound("notebook record not found")
        return [self._notebook_record_version_entry(row) for row in rows]

    def get_notebook_record_version(
        self, record_id: str, version: str | int
    ) -> dict[str, Any]:
        token = str(version).strip()
        with self.database.connect() as connection:
            row = connection.execute(
                """SELECT v.*,r.notebook_id FROM notebook_record_versions v
                   JOIN notebook_records r ON r.id=v.record_id
                   WHERE v.record_id=? AND (v.id=? OR CAST(v.revision_number AS TEXT)=?)""",
                (record_id, token, token),
            ).fetchone()
        if row is None:
            raise NotFound("notebook record version not found")
        return self._notebook_record_version_entry(row)

    def update_notebook_record(
        self,
        notebook_id: str,
        record_id: str,
        expected_revision: int,
        *,
        title: str | None = None,
        content: str | None = None,
        assets: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            current = connection.execute(
                """SELECT r.* FROM notebook_records r JOIN notebooks n ON n.id=r.notebook_id
                   WHERE r.id=? AND r.notebook_id=? AND r.deleted_at IS NULL
                     AND n.deleted_at IS NULL""",
                (record_id, notebook_id),
            ).fetchone()
            if current is None:
                raise NotFound("notebook record not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            canonical_assets = None
            if assets is not None:
                canonical_assets = self.canonicalize_asset_refs(
                    assets,
                    trusted_existing_refs=json.loads(current["asset_refs_json"] or "[]"),
                )
            next_content = current["content"] if content is None else content
            if not next_content.strip():
                raise ValidationFailure("notebook record content is required")
            connection.execute(
                """UPDATE notebook_records SET title=?,content=?,asset_refs_json=?,
                   revision=revision+1,updated_at=? WHERE id=?""",
                (
                    current["title"] if title is None else title.strip(), next_content,
                    current["asset_refs_json"] if canonical_assets is None else _json(canonical_assets),
                    now,
                    record_id,
                ),
            )
            snapshot_notebook_record(connection, record_id)
            connection.execute(
                "UPDATE notebooks SET revision=revision+1,updated_at=? WHERE id=?",
                (now, notebook_id),
            )
            self._audit(connection, "update", "notebook_record", record_id)
        return self.get_notebook_record(record_id)

    def delete_notebook_record(
        self, notebook_id: str, record_id: str, expected_revision: int
    ) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            current = connection.execute(
                """SELECT r.* FROM notebook_records r JOIN notebooks n ON n.id=r.notebook_id
                   WHERE r.id=? AND r.notebook_id=? AND r.deleted_at IS NULL
                     AND n.deleted_at IS NULL""",
                (record_id, notebook_id),
            ).fetchone()
            if current is None:
                raise NotFound("notebook record not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE notebook_records SET deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, record_id),
            )
            snapshot_notebook_record(connection, record_id)
            connection.execute(
                "UPDATE notebooks SET revision=revision+1,updated_at=? WHERE id=?",
                (now, notebook_id),
            )
            self._audit(connection, "trash", "notebook_record", record_id)
        return self.get_notebook_record(record_id, include_deleted=True)

    def restore_notebook_record(
        self, notebook_id: str, record_id: str, expected_revision: int
    ) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            current = connection.execute(
                """SELECT r.* FROM notebook_records r JOIN notebooks n ON n.id=r.notebook_id
                   WHERE r.id=? AND r.notebook_id=? AND r.deleted_at IS NOT NULL
                     AND n.deleted_at IS NULL""",
                (record_id, notebook_id),
            ).fetchone()
            if current is None:
                raise NotFound("trashed notebook record not found")
            if expected_revision != -1 and current["revision"] != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE notebook_records SET deleted_at=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, record_id),
            )
            snapshot_notebook_record(connection, record_id)
            connection.execute(
                "UPDATE notebooks SET revision=revision+1,updated_at=? WHERE id=?",
                (now, notebook_id),
            )
            self._audit(connection, "restore", "notebook_record", record_id)
        return self.get_notebook_record(record_id)

    @staticmethod
    def _question_version_entry(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"],
            "questionId": record["question_id"],
            "revision": int(record["revision_number"]),
            "prompt": record["prompt"],
            "answer": record["answer"] or None,
            "referenceAnswer": record["reference_answer"] or None,
            "explanation": record["explanation"] or None,
            "favorite": bool(record["favorite"]),
            "wrong": bool(record["wrong"]),
            "reviewAt": record["review_at"],
            "masteryPathId": record["mastery_path_id"],
            "intervalDays": int(record["interval_days"]),
            "correctStreak": int(record["correct_streak"]),
            "attemptCount": int(record["attempt_count"]),
            "lastAnsweredAt": record["last_answered_at"],
            "lastOutcome": record["last_outcome"],
            "assets": json.loads(record["asset_refs_json"]),
            "contentHash": record["content_hash"],
            "deletedAt": record["deleted_at"],
            "createdAt": record["created_at"],
        }

    def list_question_versions(self, question_id: str) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT * FROM question_versions WHERE question_id=?
                   ORDER BY revision_number DESC,id""",
                (question_id,),
            ).fetchall()
            if not rows and connection.execute(
                "SELECT 1 FROM questions WHERE id=?", (question_id,)
            ).fetchone() is None:
                raise NotFound("question not found")
        return [self._question_version_entry(row) for row in rows]

    def get_question_version(
        self, question_id: str, version: str | int
    ) -> dict[str, Any]:
        token = str(version).strip()
        with self.database.connect() as connection:
            row = connection.execute(
                """SELECT * FROM question_versions
                   WHERE question_id=? AND (id=? OR CAST(revision_number AS TEXT)=?)""",
                (question_id, token, token),
            ).fetchone()
        if row is None:
            raise NotFound("question version not found")
        return self._question_version_entry(row)

    # ---- Versioned asset resolution ------------------------------------
    @staticmethod
    def _asset_ref_identity(ref: dict[str, Any]) -> tuple[str, str, str, str]:
        return (
            str(ref.get("kind", "")),
            str(ref.get("id", "")),
            str(ref.get("version", "")),
            str(ref.get("fingerprint", "")),
        )

    def canonicalize_asset_refs(
        self,
        refs: list[dict[str, Any]] | None,
        *,
        trusted_existing_refs: list[dict[str, Any]] | None = None,
        max_refs: int = ASSET_REF_MAX_REFS,
    ) -> list[dict[str, Any]]:
        """Resolve client references and retain only server-derived fields.

        ``legacyImport`` is an audit extension created by the migration path.
        It survives a later save only when the same stored reference already
        carried it; a request cannot mint or replace this extension.
        """

        if refs is None:
            return []
        if not isinstance(refs, list):
            raise ValidationFailure("asset references must be a list")
        if len(refs) > max_refs:
            raise ValidationFailure(f"asset references exceed the limit of {max_refs}")

        trusted_legacy: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        for existing in trusted_existing_refs or []:
            if not isinstance(existing, dict):
                continue
            legacy = existing.get("legacyImport")
            if isinstance(legacy, dict):
                trusted_legacy[self._asset_ref_identity(existing)] = legacy

        canonical: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str, str]] = set()
        for raw in refs:
            if not isinstance(raw, dict):
                raise ValidationFailure("asset references must be objects")
            unknown = set(raw) - {
                "kind", "id", "title", "version", "fingerprint", "anchor", "legacyImport",
            }
            if unknown:
                raise ValidationFailure(
                    f"unsupported AssetRef fields: {', '.join(sorted(unknown))}"
                )
            resolved_ref = self._resolve_asset_ref(raw)["assetRef"]
            identity = self._asset_ref_identity(resolved_ref)
            if identity in seen:
                continue
            seen.add(identity)
            legacy = trusted_legacy.get(identity)
            if legacy is not None:
                resolved_ref["legacyImport"] = legacy
            canonical.append(resolved_ref)
        return canonical

    @staticmethod
    def _normalize_source_anchor_shape(raw: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(raw, dict):
            raise ValidationFailure("source anchors must be objects")
        unknown = set(raw) - SOURCE_ANCHOR_FIELDS - {
            "source_id", "source_version_id", "chunk_id",
            "start_offset", "end_offset", "quote_hash",
        }
        if unknown:
            raise ValidationFailure(
                f"unsupported source anchor fields: {', '.join(sorted(unknown))}"
            )

        def value(camel: str, snake: str) -> Any:
            if camel in raw and snake in raw and raw[camel] != raw[snake]:
                raise ValidationFailure(f"conflicting source anchor field: {camel}")
            return raw.get(camel, raw.get(snake))

        source_id = value("sourceId", "source_id")
        source_version_id = value("sourceVersionId", "source_version_id")
        quote_hash = value("quoteHash", "quote_hash")
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValidationFailure("source anchor sourceId is required")
        if not isinstance(source_version_id, str) or not source_version_id.strip():
            raise ValidationFailure("source anchor sourceVersionId is required")
        if not isinstance(quote_hash, str) or not SHA256_PATTERN.fullmatch(quote_hash):
            raise ValidationFailure("source anchor quoteHash must be a lowercase SHA-256")

        normalized: dict[str, Any] = {
            "sourceId": source_id.strip(),
            "sourceVersionId": source_version_id.strip(),
            "quoteHash": quote_hash,
        }
        page = raw.get("page")
        chunk_id = value("chunkId", "chunk_id")
        start_offset = value("startOffset", "start_offset")
        end_offset = value("endOffset", "end_offset")
        if page is not None:
            if isinstance(page, bool) or not isinstance(page, int) or page < 1:
                raise ValidationFailure("source anchor page must be a positive integer")
            normalized["page"] = page
        if chunk_id is not None:
            if not isinstance(chunk_id, str) or not chunk_id.strip():
                raise ValidationFailure("source anchor chunkId must be a non-empty string")
            normalized["chunkId"] = chunk_id.strip()
        if (start_offset is None) != (end_offset is None):
            raise ValidationFailure("source anchor offsets must be supplied together")
        if start_offset is not None and end_offset is not None:
            if (
                isinstance(start_offset, bool)
                or isinstance(end_offset, bool)
                or not isinstance(start_offset, int)
                or not isinstance(end_offset, int)
                or start_offset < 0
                or end_offset <= start_offset
            ):
                raise ValidationFailure("source anchor offsets must describe a non-empty range")
            if page is not None:
                raise ValidationFailure("source anchor page and offsets are mutually exclusive")
            normalized["startOffset"] = start_offset
            normalized["endOffset"] = end_offset
        return normalized

    def _asset_ref_for_source_anchor(
        self, anchor: dict[str, Any]
    ) -> dict[str, Any]:
        """Find the one immutable domain version named by a source anchor."""

        identifier = anchor["sourceId"]
        version = anchor["sourceVersionId"]
        candidates: list[dict[str, Any]] = []
        with self.database.connect() as connection:
            entry_version = connection.execute(
                """SELECT * FROM entry_versions
                   WHERE entry_id=? AND (id=? OR CAST(revision_number AS TEXT)=?)""",
                (identifier, version, version),
            ).fetchone()
            if entry_version is not None:
                candidates.append({
                    "kind": "entry",
                    "id": identifier,
                    "title": entry_version["title"],
                    "version": entry_version["id"],
                    "fingerprint": entry_version["content_hash"],
                })

            document_revision = connection.execute(
                """SELECT r.* FROM document_revisions r
                   WHERE r.document_id=? AND (r.id=? OR CAST(r.revision_number AS TEXT)=?)""",
                (identifier, version, version),
            ).fetchone()
            if document_revision is not None:
                candidates.append({
                    "kind": "document",
                    "id": identifier,
                    "title": document_revision["title"],
                    "version": document_revision["id"],
                    "fingerprint": document_revision["content_hash"],
                })

            source_version = connection.execute(
                """SELECT v.*,s.filename FROM knowledge_source_versions v
                   JOIN knowledge_sources s ON s.id=v.source_id
                   WHERE v.source_id=? AND (v.id=? OR CAST(v.version_number AS TEXT)=?)""",
                (identifier, version, version),
            ).fetchone()
            if source_version is not None:
                candidate_anchor = dict(anchor)
                candidate_anchor["sourceVersionId"] = source_version["id"]
                candidates.append({
                    "kind": "knowledge_source",
                    "id": identifier,
                    "title": source_version["filename"],
                    "version": source_version["id"],
                    "fingerprint": source_version["fingerprint"],
                    "anchor": candidate_anchor,
                })

            notebook_version = connection.execute(
                """SELECT v.* FROM notebook_record_versions v
                   WHERE v.record_id=? AND (v.id=? OR CAST(v.revision_number AS TEXT)=?)""",
                (identifier, version, version),
            ).fetchone()
            if notebook_version is not None:
                candidates.append({
                    "kind": "notebook_record",
                    "id": identifier,
                    "title": notebook_version["title"] or "Notebook record",
                    "version": notebook_version["id"],
                    "fingerprint": notebook_version["content_hash"],
                })

            question_version = connection.execute(
                """SELECT v.* FROM question_versions v
                   WHERE v.question_id=? AND (v.id=? OR CAST(v.revision_number AS TEXT)=?)""",
                (identifier, version, version),
            ).fetchone()
            if question_version is not None:
                candidates.append({
                    "kind": "question",
                    "id": identifier,
                    "title": question_version["prompt"],
                    "version": question_version["id"],
                    "fingerprint": question_version["content_hash"],
                })

            page_version = connection.execute(
                """SELECT * FROM book_page_versions
                   WHERE page_id=? AND (
                       id=? OR CAST(revision_number AS TEXT)=? OR created_at=?
                   )""",
                (identifier, version, version, version),
            ).fetchone()
            if page_version is not None:
                candidates.append({
                    "kind": "book_page",
                    "id": identifier,
                    "title": page_version["title"],
                    "version": page_version["id"],
                    "fingerprint": page_version["content_hash"],
                })

        if not candidates:
            raise NotFound("source anchor version not found")
        if len(candidates) != 1:
            raise ValidationFailure("source anchor is ambiguous across asset domains")
        return candidates[0]

    @staticmethod
    def _anchor_matches_allowed_scope(
        canonical: dict[str, Any], allowed: dict[str, Any]
    ) -> bool:
        if (
            canonical["sourceId"] != allowed["sourceId"]
            or canonical["sourceVersionId"] != allowed["sourceVersionId"]
        ):
            return False
        for field in ("chunkId", "page", "startOffset", "endOffset"):
            if field in allowed and canonical.get(field) != allowed[field]:
                return False
        return True

    def canonicalize_source_anchors(
        self,
        anchors: list[dict[str, Any]] | None,
        *,
        allowed_refs: list[dict[str, Any]] | None = None,
        max_refs: int = ASSET_REF_MAX_REFS,
    ) -> list[dict[str, Any]]:
        """Resolve source anchors to real immutable versions and exact hashes."""

        if anchors is None:
            return []
        if not isinstance(anchors, list):
            raise ValidationFailure("source anchors must be a list")
        if len(anchors) > max_refs:
            raise ValidationFailure(f"source anchors exceed the limit of {max_refs}")

        allowed: list[dict[str, Any]] | None = None
        if allowed_refs is not None:
            allowed = [
                self._resolve_asset_ref(ref)["anchor"]
                for ref in self.canonicalize_asset_refs(allowed_refs)
            ]

        canonical_anchors: list[dict[str, Any]] = []
        seen: set[tuple[tuple[str, Any], ...]] = set()
        for raw in anchors:
            normalized = self._normalize_source_anchor_shape(raw)
            candidate = self._asset_ref_for_source_anchor(normalized)
            resolved = self._resolve_asset_ref(candidate)
            canonical = resolved["anchor"]
            if normalized["quoteHash"] != canonical["quoteHash"]:
                raise Conflict(
                    "source_drift",
                    f"{candidate['kind']}:{candidate['id']} anchor quote hash does not match",
                )
            for field in ("page", "chunkId", "startOffset", "endOffset"):
                if field in normalized and normalized[field] != canonical.get(field):
                    raise Conflict(
                        "source_drift",
                        f"{candidate['kind']}:{candidate['id']} anchor location does not match",
                    )
            if allowed is not None and not any(
                self._anchor_matches_allowed_scope(canonical, item) for item in allowed
            ):
                raise ValidationFailure("source anchor is outside the book's approved sources")
            identity = tuple(sorted(canonical.items()))
            if identity in seen:
                continue
            seen.add(identity)
            canonical_anchors.append(canonical)
        return canonical_anchors

    def _resolve_asset_ref(self, ref: dict[str, Any]) -> dict[str, Any]:
        """Resolve an AssetRef to an immutable snapshot and a trusted anchor.

        Every supported source kind retains immutable historical versions, so a
        book can still compile the revision the user approved while separately
        reporting that the mutable source has drifted.
        """
        required = ("kind", "id", "title", "version", "fingerprint")
        if not isinstance(ref, dict) or not all(isinstance(ref.get(field), str) and ref[field].strip()
                                                for field in required):
            raise ValidationFailure("every book source must be a complete AssetRef")
        kind = ref["kind"].strip()
        identifier = ref["id"].strip()
        expected_version = ref["version"].strip()
        expected_fingerprint = ref["fingerprint"].strip()
        if kind not in ASSET_REF_KINDS:
            raise ValidationFailure(f"unsupported AssetRef kind: {kind}")
        if not SHA256_PATTERN.fullmatch(expected_fingerprint):
            raise ValidationFailure("AssetRef fingerprint must be a lowercase SHA-256")

        def reject_drift(message: str) -> None:
            raise Conflict("source_drift", f"{kind}:{identifier} {message}")

        source_deleted = False
        with self.database.connect() as connection:
            if kind == "entry":
                current = connection.execute(
                    "SELECT * FROM entries WHERE id=?", (identifier,)
                ).fetchone()
                if current is None:
                    raise NotFound("book source entry not found")
                version_row = connection.execute(
                    """SELECT * FROM entry_versions
                       WHERE entry_id=? AND (id=? OR CAST(revision_number AS TEXT)=?)""",
                    (identifier, expected_version, expected_version),
                ).fetchone()
                if version_row is None:
                    reject_drift("approved entry revision is unavailable")
                content = version_row["content_json"]
                version = str(version_row["revision_number"])
                fingerprint = version_row["content_hash"]
                if (
                    fingerprint != expected_fingerprint
                    or _hash_text(content) != fingerprint
                ):
                    reject_drift("fingerprint does not match the approved entry revision")
                title = version_row["title"]
                anchor = {
                    "sourceId": identifier,
                    "sourceVersionId": version_row["id"],
                    "quoteHash": fingerprint,
                }
                current_content = _json(json.loads(current["content_json"] or "{}"))
                source_deleted = current["deleted_at"] is not None
                drifted = bool(
                    source_deleted
                    or int(current["revision"]) != int(version_row["revision_number"])
                    or _hash_text(current_content) != fingerprint
                )

            elif kind == "document":
                document = connection.execute("SELECT * FROM documents WHERE id=?", (identifier,)).fetchone()
                if document is None:
                    raise NotFound("book source document not found")
                revision = connection.execute(
                    """SELECT * FROM document_revisions
                       WHERE document_id=? AND (CAST(revision_number AS TEXT)=? OR id=?)""",
                    (identifier, expected_version, expected_version),
                ).fetchone()
                if revision is None:
                    reject_drift("approved document revision is unavailable")
                fingerprint = revision["content_hash"]
                if fingerprint != expected_fingerprint:
                    reject_drift("fingerprint does not match the approved document revision")
                content = revision["content"]
                version = str(revision["revision_number"])
                title = revision["title"]
                anchor = {
                    "sourceId": identifier,
                    "sourceVersionId": revision["id"],
                    "quoteHash": fingerprint,
                }
                source_deleted = document["deleted_at"] is not None
                drifted = bool(
                    source_deleted
                    or document["current_revision_id"] != revision["id"]
                    or document["content_hash"] != fingerprint
                )

            elif kind == "knowledge_source":
                source = connection.execute("SELECT * FROM knowledge_sources WHERE id=?", (identifier,)).fetchone()
                if source is None:
                    raise NotFound("book knowledge source not found")
                version_row = connection.execute(
                    """SELECT * FROM knowledge_source_versions
                       WHERE source_id=? AND (id=? OR CAST(version_number AS TEXT)=?)""",
                    (identifier, expected_version, expected_version),
                ).fetchone()
                if version_row is None:
                    reject_drift("approved knowledge-source version is unavailable")
                fingerprint = version_row["fingerprint"]
                if fingerprint != expected_fingerprint:
                    reject_drift("fingerprint does not match the approved knowledge-source version")

                content = version_row["extracted_text"]
                anchor = {
                    "sourceId": identifier,
                    "sourceVersionId": version_row["id"],
                    "quoteHash": version_row["text_hash"],
                }
                supplied_anchor = ref.get("anchor")
                if supplied_anchor is not None:
                    supplied_anchor = self._normalize_source_anchor_shape(supplied_anchor)
                    if supplied_anchor.get("sourceId", identifier) != identifier:
                        reject_drift("anchor points to a different source")
                    if supplied_anchor.get("sourceVersionId", version_row["id"]) not in {
                        version_row["id"], str(version_row["version_number"]),
                    }:
                        reject_drift("anchor points to a different source version")
                    chunk_id = supplied_anchor.get("chunkId")
                    page = supplied_anchor.get("page")
                    start_offset = supplied_anchor.get("startOffset")
                    end_offset = supplied_anchor.get("endOffset")
                    if chunk_id:
                        chunk = connection.execute(
                            """SELECT * FROM knowledge_chunks
                               WHERE id=? AND source_id=? AND source_version_id=?""",
                            (chunk_id, identifier, version_row["id"]),
                        ).fetchone()
                        if chunk is None:
                            reject_drift("anchor chunk is unavailable")
                        quote_hash = supplied_anchor.get("quoteHash")
                        if quote_hash and quote_hash != chunk["text_hash"]:
                            reject_drift("anchor quote hash no longer matches its chunk")
                        content = chunk["text"]
                        anchor = {
                            "sourceId": identifier,
                            "sourceVersionId": version_row["id"],
                            "chunkId": chunk["id"],
                            "quoteHash": chunk["text_hash"],
                        }
                        if chunk["page"] is not None:
                            anchor["page"] = int(chunk["page"])
                        else:
                            version_chunks = _chunks_with_offsets(
                                version_row["extracted_text"],
                                paginated=version_row["page_count"] is not None,
                            )
                            position = int(chunk["position"])
                            if 0 <= position < len(version_chunks):
                                resolved_page, resolved_text, start_offset, end_offset = version_chunks[position]
                                if resolved_text == chunk["text"]:
                                    if resolved_page is not None:
                                        anchor["page"] = resolved_page
                                    else:
                                        anchor["startOffset"] = start_offset
                                        anchor["endOffset"] = end_offset
                    elif page is not None:
                        if not isinstance(page, int) or page < 1:
                            raise ValidationFailure("AssetRef anchor page must be a positive integer")
                        pages = content.split("\f")
                        if page > len(pages):
                            reject_drift("anchor page is outside the approved source")
                        content = pages[page - 1].strip()
                        page_hash = _hash_text(content)
                        quote_hash = supplied_anchor.get("quoteHash")
                        if quote_hash and quote_hash != page_hash:
                            reject_drift("anchor quote hash no longer matches its page")
                        anchor = {
                            "sourceId": identifier,
                            "sourceVersionId": version_row["id"],
                            "page": page,
                            "quoteHash": page_hash,
                        }
                    elif start_offset is not None and end_offset is not None:
                        if end_offset > len(content):
                            reject_drift("anchor offsets are outside the approved source")
                        content = content[start_offset:end_offset]
                        range_hash = _hash_text(content)
                        if supplied_anchor["quoteHash"] != range_hash:
                            reject_drift("anchor quote hash no longer matches its text range")
                        anchor = {
                            "sourceId": identifier,
                            "sourceVersionId": version_row["id"],
                            "startOffset": start_offset,
                            "endOffset": end_offset,
                            "quoteHash": range_hash,
                        }
                    elif supplied_anchor["quoteHash"] != version_row["text_hash"]:
                        reject_drift("anchor quote hash no longer matches its source")
                version = version_row["id"]
                title = source["filename"]
                source_deleted = source["deleted_at"] is not None
                drifted = bool(
                    source_deleted
                    or source["current_version_id"] != version_row["id"]
                    or source["fingerprint"] != fingerprint
                )

            elif kind == "notebook_record":
                current = connection.execute(
                    "SELECT * FROM notebook_records WHERE id=?", (identifier,)
                ).fetchone()
                if current is None:
                    raise NotFound("book notebook record not found")
                version_row = connection.execute(
                    """SELECT * FROM notebook_record_versions
                       WHERE record_id=? AND (id=? OR CAST(revision_number AS TEXT)=?)""",
                    (identifier, expected_version, expected_version),
                ).fetchone()
                if version_row is None:
                    reject_drift("approved notebook-record revision is unavailable")
                fingerprint = version_row["content_hash"]
                if fingerprint != expected_fingerprint:
                    reject_drift("fingerprint does not match the approved notebook-record revision")
                content = version_row["content"]
                version = str(version_row["revision_number"])
                title = version_row["title"] or ref["title"]
                anchor = {
                    "sourceId": identifier,
                    "sourceVersionId": version_row["id"],
                    "quoteHash": fingerprint,
                }
                supplied_anchor = ref.get("anchor")
                if supplied_anchor is not None:
                    if not isinstance(supplied_anchor, dict):
                        raise ValidationFailure("AssetRef anchor must be an object")
                    if supplied_anchor.get("sourceId", identifier) != identifier:
                        reject_drift("anchor points to a different notebook record")
                    supplied_version = supplied_anchor.get("sourceVersionId", version_row["id"])
                    if supplied_version not in {version_row["id"], version}:
                        reject_drift("anchor points to a different notebook-record revision")
                    if supplied_anchor.get("quoteHash", fingerprint) != fingerprint:
                        reject_drift("anchor quote hash no longer matches its notebook-record revision")
                source_deleted = current["deleted_at"] is not None
                drifted = bool(
                    source_deleted
                    or int(current["revision"]) != int(version_row["revision_number"])
                    or _hash_text(current["content"]) != fingerprint
                )

            elif kind == "question":
                current = connection.execute(
                    "SELECT * FROM questions WHERE id=?", (identifier,)
                ).fetchone()
                if current is None:
                    raise NotFound("book question source not found")
                version_row = connection.execute(
                    """SELECT * FROM question_versions
                       WHERE question_id=? AND (id=? OR CAST(revision_number AS TEXT)=?)""",
                    (identifier, expected_version, expected_version),
                ).fetchone()
                if version_row is None:
                    reject_drift("approved question revision is unavailable")
                content = _question_source_text(
                    version_row["prompt"], version_row["answer"],
                    version_row["reference_answer"], version_row["explanation"],
                )
                version = str(version_row["revision_number"])
                fingerprint = version_row["content_hash"]
                if fingerprint != expected_fingerprint or _hash_text(content) != fingerprint:
                    reject_drift("fingerprint does not match the approved question revision")
                title = version_row["prompt"]
                anchor = {
                    "sourceId": identifier,
                    "sourceVersionId": version_row["id"],
                    "quoteHash": fingerprint,
                }
                supplied_anchor = ref.get("anchor")
                if supplied_anchor is not None:
                    if not isinstance(supplied_anchor, dict):
                        raise ValidationFailure("AssetRef anchor must be an object")
                    if supplied_anchor.get("sourceId", identifier) != identifier:
                        reject_drift("anchor points to a different question")
                    supplied_version = supplied_anchor.get("sourceVersionId", version_row["id"])
                    if supplied_version not in {version_row["id"], version}:
                        reject_drift("anchor points to a different question revision")
                    if supplied_anchor.get("quoteHash", fingerprint) != fingerprint:
                        reject_drift("anchor quote hash no longer matches its question revision")
                current_content = _question_source_text(
                    current["prompt"], current["answer"],
                    current["reference_answer"], current["explanation"],
                )
                source_deleted = current["deleted_at"] is not None
                drifted = bool(
                    source_deleted
                    or int(current["revision"]) != int(version_row["revision_number"])
                    or _hash_text(current_content) != fingerprint
                )

            else:  # book_page
                current = connection.execute(
                    """SELECT p.*,b.deleted_at AS book_deleted_at
                       FROM book_pages p JOIN books b ON b.id=p.book_id
                       WHERE p.id=?""",
                    (identifier,),
                ).fetchone()
                if current is None:
                    raise NotFound("book page source not found")
                version_row = connection.execute(
                    """SELECT * FROM book_page_versions
                       WHERE page_id=? AND (
                           id=? OR CAST(revision_number AS TEXT)=? OR created_at=?
                       )""",
                    (identifier, expected_version, expected_version, expected_version),
                ).fetchone()
                if version_row is None:
                    reject_drift("approved book-page revision is unavailable")
                content = version_row["content"]
                version = str(version_row["revision_number"])
                fingerprint = version_row["content_hash"]
                if (
                    fingerprint != expected_fingerprint
                    or _hash_text(content) != fingerprint
                ):
                    reject_drift("fingerprint does not match the approved book-page revision")
                title = version_row["title"]
                anchor = {
                    "sourceId": identifier,
                    "sourceVersionId": version_row["id"],
                    "quoteHash": fingerprint,
                }
                current_blocks = connection.execute(
                    """SELECT content FROM book_blocks
                       WHERE page_id=? AND deleted_at IS NULL ORDER BY position,id""",
                    (identifier,),
                ).fetchall()
                current_content = "\n\n".join(block["content"] for block in current_blocks)
                source_deleted = bool(
                    current["deleted_at"] is not None or current["book_deleted_at"] is not None
                )
                drifted = bool(
                    source_deleted
                    or int(current["revision"]) != int(version_row["revision_number"])
                    or _hash_text(current_content) != fingerprint
                )

        supplied_anchor = ref.get("anchor")
        if supplied_anchor is not None:
            supplied_anchor = self._normalize_source_anchor_shape(supplied_anchor)
            if supplied_anchor["sourceId"] != identifier:
                reject_drift("anchor points to a different source")
            if supplied_anchor["sourceVersionId"] not in {
                str(anchor["sourceVersionId"]), str(expected_version), str(version),
            }:
                reject_drift("anchor points to a different source version")
            if supplied_anchor["quoteHash"] != anchor["quoteHash"]:
                reject_drift("anchor quote hash does not match the approved source")
            for field in ("page", "chunkId", "startOffset", "endOffset"):
                if field in supplied_anchor and supplied_anchor[field] != anchor.get(field):
                    reject_drift("anchor location does not match the approved source")

        canonical_ref = {
            "kind": kind,
            "id": identifier,
            "title": title,
            "version": version,
            "fingerprint": fingerprint,
            "anchor": anchor,
        }
        return {
            "assetRef": canonical_ref,
            "title": title,
            "content": content,
            "anchor": anchor,
            "drifted": drifted,
            "sourceDeleted": source_deleted,
        }

    def preview_asset_version(
        self,
        ref: dict[str, Any],
        *,
        offset: int = 0,
        limit: int = KNOWLEDGE_PREVIEW_DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """Return bounded content from the exact immutable AssetRef.

        Resolution remains authoritative in ``_resolve_asset_ref``.  This
        wrapper only limits the returned text and labels its safe renderer; it
        never substitutes the mutable entity's current revision.
        """

        if offset < 0 or offset > KNOWLEDGE_PREVIEW_MAX_OFFSET:
            raise ValidationFailure("preview offset is outside the supported range")
        if limit < 1 or limit > KNOWLEDGE_PREVIEW_MAX_LIMIT:
            raise ValidationFailure(
                f"preview limit must be between 1 and {KNOWLEDGE_PREVIEW_MAX_LIMIT}"
            )
        resolved = self._resolve_asset_ref(ref)
        content = str(resolved["content"])
        if offset > len(content):
            raise ValidationFailure("preview offset is outside the resolved asset")
        preview_content = content[offset:offset + limit]
        kind = resolved["assetRef"]["kind"]
        content_format = (
            "markdown" if kind in {"document", "book_page"}
            else "json" if kind == "entry"
            else "plain_text"
        )
        return {
            "assetRef": resolved["assetRef"],
            "title": resolved["title"],
            "content": preview_content,
            "contentFormat": content_format,
            "offset": offset,
            "limit": limit,
            "truncated": offset + len(preview_content) < len(content),
            "drifted": bool(resolved["drifted"]),
            "sourceDeleted": bool(resolved["sourceDeleted"]),
        }

    def _asset_ref_has_drift(self, ref: dict[str, Any]) -> bool:
        try:
            return bool(self._resolve_asset_ref(ref)["drifted"])
        except (Conflict, NotFound, ValidationFailure):
            return True

    def resolve_document_asset_context(
        self,
        document: dict[str, Any],
        *,
        max_refs: int = AI_ASSET_CONTEXT_MAX_REFS,
        max_characters: int = AI_ASSET_CONTEXT_MAX_CHARACTERS,
    ) -> dict[str, Any]:
        """Resolve a document's existing AssetRefs without mutating any source.

        A stale, malformed or unavailable ref is deliberately isolated to that
        one ref.  AI editing remains usable and its visible job trace explains
        which context was skipped instead of silently substituting live data.
        """

        raw_assets = document.get("assets") or []
        if not isinstance(raw_assets, list):
            return {
                "context": [],
                "citations": [],
                "trace": ["asset_context:skipped:invalid_asset_list"],
            }
        context: list[dict[str, Any]] = []
        citations: list[dict[str, Any]] = []
        trace: list[str] = []
        remaining = max(0, max_characters)
        for index, ref in enumerate(raw_assets):
            if index >= max_refs:
                trace.append(f"asset_context:skipped:ref_limit:{len(raw_assets) - index}")
                break
            kind = str(ref.get("kind") or "unknown") if isinstance(ref, dict) else "unknown"
            identifier = str(ref.get("id") or "unknown") if isinstance(ref, dict) else "unknown"
            try:
                resolved = self._resolve_asset_ref(ref)
            except Conflict as error:
                trace.append(f"asset_context:skipped:{kind}:{identifier}:{error.code}")
                continue
            except NotFound:
                trace.append(f"asset_context:skipped:{kind}:{identifier}:not_found")
                continue
            except ValidationFailure:
                trace.append(f"asset_context:skipped:{kind}:{identifier}:invalid_ref")
                continue
            except Exception:
                # A single optional source must never take down ordinary AI
                # editing; detailed server errors are intentionally not copied
                # into user-visible traces.
                trace.append(f"asset_context:skipped:{kind}:{identifier}:resolution_error")
                continue

            if remaining <= 0:
                trace.append(f"asset_context:skipped:{kind}:{identifier}:character_limit")
                continue
            text = str(resolved.get("content") or "")
            bounded_text = text[:remaining]
            if not bounded_text:
                trace.append(f"asset_context:skipped:{kind}:{identifier}:empty")
                continue
            remaining -= len(bounded_text)
            canonical_ref = resolved["assetRef"]
            anchor = resolved["anchor"]
            title = str(resolved.get("title") or canonical_ref.get("title") or identifier)
            context.append({
                "id": f"asset-{index + 1}",
                "sourceId": anchor["sourceId"],
                "sourceVersionId": anchor["sourceVersionId"],
                "filename": title,
                "text": bounded_text,
                "page": anchor.get("page"),
                "chunkId": anchor.get("chunkId"),
                "quoteHash": anchor["quoteHash"],
                "sourceKind": canonical_ref["kind"],
                "assetRef": canonical_ref,
            })
            citations.append({
                "id": f"asset-{index + 1}-{anchor['sourceId']}",
                "label": title,
                "excerpt": bounded_text[:240],
                "sourceKind": canonical_ref["kind"],
                "anchor": anchor,
            })
            suffix = ":truncated" if len(bounded_text) < len(text) else ""
            trace.append(
                f"asset_context:resolved:{canonical_ref['kind']}:{canonical_ref['id']}"
                f":{canonical_ref['version']}{suffix}"
            )
        return {"context": context, "citations": citations, "trace": trace}

    @staticmethod
    def _page_chat_message_record(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"], "role": record["role"], "content": record["content"],
            "citations": json.loads(record["citations_json"]),
            "jobId": record.get("job_id"), "contentHash": record.get("content_hash", ""),
            "revision": int(record.get("revision", 1)), "createdAt": record["created_at"],
            "updatedAt": record.get("updated_at") or record["created_at"],
            "deletedAt": record.get("deleted_at"),
        }

    def list_page_chat(
        self, book_id: str, page_id: str, *, include_deleted: bool = False,
    ) -> list[dict[str, Any]]:
        self._assert_page(book_id, page_id)
        deleted_filter = "" if include_deleted else "AND deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""SELECT * FROM page_chat_messages WHERE book_id=? AND page_id=?
                   {deleted_filter}
                   ORDER BY rowid""",
                (book_id, page_id),
            ).fetchall()
        return [self._page_chat_message_record(row) for row in rows]

    def get_page_chat_message(self, identifier: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM page_chat_messages WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
        if row is None:
            raise NotFound("page chat message not found")
        return self._page_chat_message_record(row)

    def queue_page_chat(
        self,
        book_id: str,
        page_id: str,
        *,
        message: str,
        profile_id: str,
        source_refs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        self._assert_page(book_id, page_id)
        normalized_message = message.strip()
        if not normalized_message:
            raise ValidationFailure("page chat message is required")
        explicit_refs = source_refs or []
        if len(explicit_refs) > 20:
            raise ValidationFailure("page chat accepts at most 20 explicit sources")
        book = self.get_book(book_id)
        allowed_refs = {
            (
                str(ref.get("kind") or ""), str(ref.get("id") or ""),
                str(ref.get("version") or ""), str(ref.get("fingerprint") or ""),
            )
            for ref in book.get("sourceRefs", [])
            if isinstance(ref, dict)
        }
        # Resolve now to reject forged or drifted refs at the request boundary;
        # the exact refs are resolved again inside the worker. Page Chat may
        # only opt into sources already approved for this book.
        for ref in explicit_refs:
            identity = (
                str(ref.get("kind") or ""), str(ref.get("id") or ""),
                str(ref.get("version") or ""), str(ref.get("fingerprint") or ""),
            )
            if identity not in allowed_refs:
                raise ValidationFailure("page chat source is not approved for this book")
            self._resolve_asset_ref(ref)
        job_id, message_id, now = _id(), _id(), _now()
        message_hash = _hash_text(_json({
            "role": "user", "content": normalized_message, "citations": [],
        }))
        payload = {
            "book_id": book_id,
            "page_id": page_id,
            "message": normalized_message,
            "model_profile_id": profile_id,
            "source_refs": explicit_refs,
        }
        # Imported lazily to avoid a mixin/module import cycle.
        from .repository import validate_job_payload
        validate_job_payload(payload)
        with self.database.transaction() as connection:
            connection.execute(
                """INSERT INTO jobs(
                    id,kind,status,payload_json,stage,message,created_at,updated_at
                ) VALUES(?,'page_chat','queued',?,'queued','Page Chat queued',?,?)""",
                (job_id, _json(payload), now, now),
            )
            connection.execute(
                """INSERT INTO page_chat_messages(
                    id,book_id,page_id,role,content,citations_json,job_id,content_hash,
                    revision,created_at,updated_at
                ) VALUES(?,?,?,'user',?,'[]',?,?,1,?,?)""",
                (message_id, book_id, page_id, normalized_message, job_id,
                 message_hash, now, now),
            )
            self._audit(connection, "create", "job", job_id, {"kind": "page_chat"})
        return {"job": self.get_job(job_id), "message": self.get_page_chat_message(message_id)}

    def prepare_page_chat_job(self, job: dict[str, Any]) -> dict[str, Any]:
        payload = job.get("payload") or {}
        book_id = str(payload.get("book_id") or "")
        page_id = str(payload.get("page_id") or "")
        question = str(payload.get("message") or "")
        profile_id = str(payload.get("model_profile_id") or "")
        if not all((book_id, page_id, question, profile_id)):
            raise ValidationFailure("page chat job payload is incomplete")
        with self.database.connect() as connection:
            assistant = connection.execute(
                """SELECT * FROM page_chat_messages
                   WHERE job_id=? AND role='assistant'""",
                (job["id"],),
            ).fetchone()
        if assistant is not None:
            return {
                "recovered": True,
                "message": self._page_chat_message_record(assistant),
                **payload,
            }
        self.assert_job_active(job["id"])
        context = self.page_context(book_id, page_id)
        remaining = max(0, 12000 - sum(len(item.get("text", "")) for item in context))
        for ref in payload.get("source_refs") or []:
            if remaining <= 0:
                break
            resolved = self._resolve_asset_ref(ref)
            text = str(resolved["content"])[:remaining]
            if text:
                context.append({"text": text, "anchors": [resolved["anchor"]]})
                remaining -= len(text)
        return {"context": context, **payload}

    def finish_page_chat_job(
        self,
        job: dict[str, Any],
        *,
        content: str,
        citations: list[dict[str, Any]],
    ) -> dict[str, Any]:
        payload = job.get("payload") or {}
        self.assert_job_active(job["id"])
        identifier, now = _id(), _now()
        message_hash = _hash_text(_json({
            "role": "assistant", "content": content, "citations": citations,
        }))
        with self.database.transaction() as connection:
            current_job = connection.execute(
                "SELECT status FROM jobs WHERE id=?", (job["id"],)
            ).fetchone()
            if current_job is None:
                raise NotFound("job not found")
            if current_job["status"] == "cancelled":
                raise JobCancelled("job_cancelled")
            existing = connection.execute(
                "SELECT * FROM page_chat_messages WHERE job_id=? AND role='assistant'",
                (job["id"],),
            ).fetchone()
            if existing is None:
                connection.execute(
                    """INSERT INTO page_chat_messages(
                        id,book_id,page_id,role,content,citations_json,job_id,content_hash,
                        revision,created_at,updated_at
                    ) VALUES(?,?,?,'assistant',?,?,?,?,1,?,?)""",
                    (
                        identifier, str(payload.get("book_id") or ""),
                        str(payload.get("page_id") or ""), content,
                        _json(citations), job["id"], message_hash, now, now,
                    ),
                )
            else:
                identifier = str(existing["id"])
        return self.get_page_chat_message(identifier)

    def save_page_chat(self, book_id: str, page_id: str, *, role: str, content: str,
                       citations: list[dict[str, Any]] | None = None,
                       job_id: str | None = None) -> dict[str, Any]:
        self._assert_page(book_id, page_id)
        if role not in {"user", "assistant"}:
            raise ValidationFailure("invalid page chat role")
        identifier, now = _id(), _now()
        normalized_citations = citations or []
        message_hash = _hash_text(_json({
            "role": role, "content": content, "citations": normalized_citations,
        }))
        with self.database.transaction() as connection:
            connection.execute(
                """INSERT INTO page_chat_messages(
                    id,book_id,page_id,role,content,citations_json,job_id,content_hash,
                    revision,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,1,?,?)""",
                (identifier, book_id, page_id, role, content, _json(normalized_citations),
                 job_id, message_hash, now, now),
            )
        return self.get_page_chat_message(identifier)

    def delete_page_chat_message(self, identifier: str, expected_revision: int) -> None:
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM page_chat_messages WHERE id=? AND deleted_at IS NULL",
                (identifier,),
            ).fetchone()
            if current is None:
                raise NotFound("page chat message not found")
            if expected_revision != -1 and int(current["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            now = _now()
            connection.execute(
                """UPDATE page_chat_messages SET deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, identifier),
            )
            self._audit(connection, "delete", "page_chat_message", identifier)

    def restore_page_chat_message(
        self, identifier: str, expected_revision: int,
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM page_chat_messages WHERE id=? AND deleted_at IS NOT NULL",
                (identifier,),
            ).fetchone()
            if current is None:
                raise NotFound("deleted page chat message not found")
            if expected_revision != -1 and int(current["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE page_chat_messages SET deleted_at=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (_now(), identifier),
            )
            self._audit(connection, "restore", "page_chat_message", identifier)
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM page_chat_messages WHERE id=?", (identifier,)
            ).fetchone()
        assert row is not None
        return self._page_chat_message_record(row)

    # ---- Cross-module assets and search --------------------------------
    def list_assets(self) -> list[dict[str, Any]]:
        assets: list[dict[str, Any]] = []
        for entry in self.list_entries():
            serialized = _json(entry.get("content", {}))
            assets.append({"kind": "entry", "id": entry["id"], "title": entry["title"],
                           "version": str(entry["revision"]), "fingerprint": _hash_text(serialized)})
        for document in self.list_documents():
            assets.append({"kind": "document", "id": document["id"], "title": document["title"],
                           "version": str(document["revision"]), "fingerprint": document["content_hash"]})
        for kb in self.list_knowledge_bases():
            for source in self.list_knowledge_sources(kb["id"]):
                assets.append({"kind": "knowledge_source", "id": source["id"], "title": source["filename"],
                               "version": source["versionId"], "fingerprint": source["fingerprint"]})
        for notebook in self.list_notebooks():
            for record in self.list_notebook_records(notebook["id"]):
                assets.append({"kind": "notebook_record", "id": record["id"],
                               "title": record["title"] or notebook["title"],
                               "version": str(record["revision"]), "fingerprint": _hash_text(record["content"])})
        for question in self.list_questions():
            source_text = _question_source_text(
                question["prompt"], question["answer"] or "",
                question["referenceAnswer"] or "", question["explanation"] or "",
            )
            assets.append({"kind": "question", "id": question["id"], "title": question["prompt"],
                           "version": str(question["revision"]), "fingerprint": _hash_text(source_text)})
        with self.database.connect() as connection:
            pages = connection.execute(
                """SELECT p.* FROM book_pages p JOIN books b ON b.id=p.book_id
                   WHERE b.deleted_at IS NULL AND p.status='ready' ORDER BY p.updated_at DESC,p.id"""
            ).fetchall()
            for page in pages:
                blocks = connection.execute(
                    """SELECT content FROM book_blocks
                       WHERE page_id=? AND deleted_at IS NULL ORDER BY position,id""",
                    (page["id"],),
                ).fetchall()
                content = "\n\n".join(block["content"] for block in blocks)
                fingerprint = _hash_text(content)
                assets.append({
                    "kind": "book_page", "id": page["id"], "title": page["title"],
                    "version": str(page["revision"]), "fingerprint": fingerprint,
                })
        return [self._resolve_asset_ref(asset)["assetRef"] for asset in assets]

    def global_search(self, query: str, *, limit: int = 50) -> list[dict[str, Any]]:
        needle = query.strip().casefold()
        if not needle:
            return []
        results: list[dict[str, Any]] = []

        def add(kind: str, identifier: str, title: str, content: str, href: str) -> None:
            haystack = f"{title}\n{content}".casefold()
            if needle in haystack:
                index = haystack.find(needle)
                start = max(0, index - 80)
                results.append({"kind": kind, "id": identifier, "title": title,
                                "preview": content[start:start + 240], "href": href})

        for workspace in self.list_workspaces():
            add(
                "workspace", workspace["id"], workspace["name"], workspace["description"],
                f"/directions#workspace-{workspace['id']}",
            )
        for entry in self.list_entries():
            add(
                "entry", entry["id"], entry["title"], _json(entry.get("content", {})),
                f"/records#entry-{entry['id']}",
            )
        for document in self.list_documents():
            add(
                "document", document["id"], document["title"], document["content"],
                f"/writing/{document['id']}",
            )
        for kb in self.list_knowledge_bases():
            for source in self.list_knowledge_sources(kb["id"]):
                with self.database.connect() as connection:
                    row = connection.execute(
                        "SELECT extracted_text FROM knowledge_source_versions WHERE id=?", (source["versionId"],)
                    ).fetchone()
                add(
                    "knowledge_source", source["id"], source["filename"], row[0] if row else "",
                    f"/knowledge/{kb['id']}?source={source['id']}",
                )
        for notebook in self.list_notebooks():
            for record in self.list_notebook_records(notebook["id"]):
                add(
                    "notebook_record", record["id"], record["title"] or notebook["title"],
                    record["content"],
                    f"/learning?panel=notebooks&notebook={notebook['id']}&record={record['id']}",
                )
        for question in self.list_questions():
            add(
                "question", question["id"], question["prompt"],
                "\n".join(str(question.get(field) or "") for field in (
                    "answer", "referenceAnswer", "explanation",
                )),
                f"/learning?panel=questions&question={question['id']}",
            )
        for session in self.list_research_qa_sessions():
            messages = self.list_research_qa_messages(session["id"])
            add(
                "research_qa", session["id"], session["title"],
                "\n".join(message["content"] for message in messages),
                f"/learning?panel=qa&session={session['id']}",
            )
        for path in self.list_mastery_paths():
            add(
                "mastery_path", path["id"], path["title"],
                str(path.get("nextAction", {}).get("title") or ""),
                f"/learning?panel=mastery&path={path['id']}",
            )
        for persona in self.list_personas():
            add(
                "persona", persona["id"], persona["name"],
                f"{persona.get('description', '')}\n{persona.get('instructions', '')}",
                f"/learning?panel=personas&persona={persona['id']}",
            )
        for skill in self.list_skills():
            add(
                "skill", skill["id"], skill["name"],
                f"{skill.get('description', '')}\n{skill.get('content', '')}",
                f"/learning?panel=skills&skill={skill['id']}",
            )
        for book in self.list_books():
            detail = self.get_book(book["id"])
            for chapter in detail["chapters"]:
                for page in chapter["pages"]:
                    full_page = self.get_book_page(book["id"], page["id"])
                    add(
                        "book_page", page["id"], page["title"],
                        "\n".join(block["content"] for block in full_page["blocks"]),
                        f"/books/{book['id']}?page={page['id']}",
                    )
        return results[:max(1, min(limit, 100))]
