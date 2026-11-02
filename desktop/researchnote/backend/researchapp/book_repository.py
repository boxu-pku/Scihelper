"""Deep, typed interactive-book domain repository.

Source resolution, durable jobs and audit helpers remain shared with the rest
of ResearchApp; all book-domain behavior is defined in this mixin alone.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
import sqlite3
from typing import Any
from uuid import UUID, uuid4, uuid5

from .asset_versions import snapshot_book_page
from .errors import Conflict, JobCancelled, NotFound, ValidationFailure


BOOK_BLOCK_TYPES = (
    "text", "heading", "callout", "formula", "code", "image", "mermaid",
    "quiz", "flashcard", "timeline", "deep_reading", "user_note",
)
BOOK_BLOCK_TYPE_ALIASES = {
    "section": "heading",
    "flash_cards": "flashcard",
    "deep_dive": "deep_reading",
}
BOOK_SOURCE_EXCERPT_LIMIT = 12_000
BOOK_INTRO_SOURCE_PREVIEW_LIMIT = 1_200
BOOK_COMPILER_VERSION = "researchapp-book-compiler-v2"
BOOK_COMPILE_NAMESPACE = UUID("f422435f-6647-58c6-880a-86062b8118ca")
_LANGUAGE = re.compile(r"[a-z0-9_+.#-]{1,40}\Z", re.IGNORECASE)
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_MERMAID_UNSAFE = re.compile(
    r"(?:javascript\s*:|<\s*(?:script|iframe|object|embed)|\bclick\s+\S+\s+(?:href|call)|"
    r"\b(?:href|link)\s+\S+\s+[\"']?(?:data|file|javascript):)",
    re.IGNORECASE,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _id() -> str:
    return str(uuid4())


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _excerpt(value: str, limit: int = BOOK_SOURCE_EXCERPT_LIMIT) -> tuple[str, bool]:
    normalized = value.strip()
    if len(normalized) <= limit:
        return normalized, False
    return normalized[:limit].rstrip() + "\n\n……（来源摘录已按页面长度限制截断）", True


def canonical_block_type(value: str) -> str:
    normalized = BOOK_BLOCK_TYPE_ALIASES.get(str(value), str(value))
    if normalized not in BOOK_BLOCK_TYPES:
        raise ValidationFailure("unsupported book block type")
    return normalized


def _clean_text(value: Any, *, field: str, limit: int, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise ValidationFailure(f"{field} must be text")
    if len(value) > limit:
        raise ValidationFailure(f"{field} exceeds {limit} characters")
    if not allow_empty and not value.strip():
        raise ValidationFailure(f"{field} is required")
    if "\x00" in value:
        raise ValidationFailure(f"{field} contains a null byte")
    return value


def _metadata_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValidationFailure("book block metadata must be an object")
    return dict(value)


_COMMON_METADATA = {
    "sourceGrounded", "assetRefs", "excerptTruncated", "compileFailure",
    "generator", "generationMode", "sourceFingerprint",
    "compileFingerprint", "compileSlot", "compilerVersion",
}


def _strict_keys(metadata: dict[str, Any], allowed: set[str]) -> None:
    unknown = sorted(set(metadata) - allowed - _COMMON_METADATA)
    if unknown:
        raise ValidationFailure(f"unsupported metadata for typed block: {', '.join(unknown)}")


def normalize_typed_block(
    block_type: str,
    content: Any,
    metadata: Any = None,
) -> tuple[str, str, dict[str, Any]]:
    """Validate and canonicalize one of the twelve launch block schemas."""

    kind = canonical_block_type(block_type)
    body = _clean_text(content, field="book block content", limit=64_000)
    meta = _metadata_dict(metadata)

    if kind in {"text", "deep_reading", "user_note"}:
        allowed = {"recommendedReason"} if kind == "deep_reading" else set()
        _strict_keys(meta, allowed)
        if "recommendedReason" in meta:
            meta["recommendedReason"] = _clean_text(
                meta["recommendedReason"], field="recommendedReason", limit=1000
            )
    elif kind == "heading":
        _strict_keys(meta, {"level"})
        level = meta.get("level", 2)
        if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= 6:
            raise ValidationFailure("heading level must be an integer from 1 to 6")
        meta["level"] = level
        _clean_text(body, field="heading content", limit=500, allow_empty=False)
    elif kind == "callout":
        _strict_keys(meta, {"variant", "title"})
        variant = meta.get("variant", "info")
        if variant not in {"info", "warning", "success", "danger"}:
            raise ValidationFailure("callout variant is invalid")
        meta["variant"] = variant
        meta["title"] = _clean_text(meta.get("title", "提示"), field="callout title", limit=200)
    elif kind == "formula":
        _strict_keys(meta, {"displayMode"})
        if not isinstance(meta.get("displayMode", True), bool):
            raise ValidationFailure("formula displayMode must be boolean")
        meta["displayMode"] = bool(meta.get("displayMode", True))
        _clean_text(body, field="formula", limit=8000, allow_empty=False)
        if re.search(r"\\(?:htmlClass|href|url|includegraphics)\b", body, re.IGNORECASE):
            raise ValidationFailure("formula contains an unsafe command")
    elif kind == "code":
        _strict_keys(meta, {"language", "caption"})
        language = str(meta.get("language", "text"))
        if not _LANGUAGE.fullmatch(language):
            raise ValidationFailure("code language is invalid")
        meta["language"] = language.lower()
        meta["caption"] = _clean_text(meta.get("caption", ""), field="code caption", limit=500)
    elif kind == "image":
        _strict_keys(meta, {"alt", "caption"})
        source = body.strip()
        safe_relative = source.startswith(("/api/v1/files/", "/brand/", "/icons/"))
        safe_raster_data = bool(re.fullmatch(
            r"data:image/(?:png|jpe?g|gif|webp|avif);base64,[a-z0-9+/=\s]+", source,
            re.IGNORECASE,
        ))
        if not (safe_relative or safe_raster_data):
            raise ValidationFailure("image source must be an approved local or raster data URL")
        meta["alt"] = _clean_text(meta.get("alt", ""), field="image alt", limit=500, allow_empty=False)
        meta["caption"] = _clean_text(meta.get("caption", ""), field="image caption", limit=2000)
    elif kind == "mermaid":
        _strict_keys(meta, {"diagramKind"})
        _clean_text(body, field="mermaid source", limit=20_000, allow_empty=False)
        if _MERMAID_UNSAFE.search(body):
            raise ValidationFailure("mermaid source contains an unsafe directive")
        first = body.lstrip().split(None, 1)[0].lower() if body.strip() else ""
        if first not in {"flowchart", "graph", "sequencediagram", "timeline", "mindmap", "classdiagram", "statediagram-v2"}:
            raise ValidationFailure("mermaid diagram kind is not allowed")
        meta["diagramKind"] = first
    elif kind == "quiz":
        _strict_keys(meta, {"options", "correctIndex", "explanation"})
        options = meta.get("options")
        if not isinstance(options, list) or not 2 <= len(options) <= 8:
            raise ValidationFailure("quiz options must contain 2 to 8 choices")
        normalized_options = [
            _clean_text(item, field="quiz option", limit=1000, allow_empty=False) for item in options
        ]
        if len(set(normalized_options)) != len(normalized_options):
            raise ValidationFailure("quiz options must be unique")
        correct_index = meta.get("correctIndex")
        if isinstance(correct_index, bool) or not isinstance(correct_index, int) or not 0 <= correct_index < len(options):
            raise ValidationFailure("quiz correctIndex is out of range")
        meta.update(
            options=normalized_options,
            correctIndex=correct_index,
            explanation=_clean_text(meta.get("explanation", ""), field="quiz explanation", limit=4000),
        )
        _clean_text(body, field="quiz question", limit=4000, allow_empty=False)
    elif kind == "flashcard":
        _strict_keys(meta, {"cards"})
        cards = meta.get("cards")
        if not isinstance(cards, list) or not 1 <= len(cards) <= 30:
            raise ValidationFailure("flashcard cards must contain 1 to 30 items")
        normalized_cards: list[dict[str, str]] = []
        seen_ids: set[str] = set()
        for index, item in enumerate(cards):
            if not isinstance(item, dict) or set(item) - {"id", "front", "back"}:
                raise ValidationFailure("each flashcard must contain only id, front and back")
            card_id = _clean_text(item.get("id", f"card-{index + 1}"), field="flashcard id", limit=120, allow_empty=False)
            if card_id in seen_ids:
                raise ValidationFailure("flashcard ids must be unique")
            seen_ids.add(card_id)
            normalized_cards.append({
                "id": card_id,
                "front": _clean_text(item.get("front"), field="flashcard front", limit=2000, allow_empty=False),
                "back": _clean_text(item.get("back"), field="flashcard back", limit=6000, allow_empty=False),
            })
        meta["cards"] = normalized_cards
    elif kind == "timeline":
        _strict_keys(meta, {"events"})
        events = meta.get("events")
        if not isinstance(events, list) or not 1 <= len(events) <= 50:
            raise ValidationFailure("timeline events must contain 1 to 50 items")
        normalized_events: list[dict[str, str]] = []
        for item in events:
            if not isinstance(item, dict) or set(item) - {"date", "title", "description"}:
                raise ValidationFailure("timeline event schema is invalid")
            normalized_events.append({
                "date": _clean_text(item.get("date"), field="timeline date", limit=200, allow_empty=False),
                "title": _clean_text(item.get("title"), field="timeline title", limit=500, allow_empty=False),
                "description": _clean_text(item.get("description", ""), field="timeline description", limit=4000),
            })
        meta["events"] = normalized_events

    for boolean_key in ("sourceGrounded", "excerptTruncated", "compileFailure"):
        if boolean_key in meta and not isinstance(meta[boolean_key], bool):
            raise ValidationFailure(f"{boolean_key} must be boolean")
    if "assetRefs" in meta and not isinstance(meta["assetRefs"], list):
        raise ValidationFailure("assetRefs must be a list")
    if "sourceFingerprint" in meta:
        fingerprint = str(meta["sourceFingerprint"])
        if not _SHA256.fullmatch(fingerprint):
            raise ValidationFailure("sourceFingerprint must be SHA-256")
        meta["sourceFingerprint"] = fingerprint
    if "generator" in meta and meta["generator"] not in {"local", "model"}:
        raise ValidationFailure("block generator must be local or model")
    if "generationMode" in meta and meta["generationMode"] not in {"deterministic", "ai_enhanced"}:
        raise ValidationFailure("block generationMode is invalid")
    if "compileFingerprint" in meta:
        compile_fingerprint = str(meta["compileFingerprint"])
        if not _SHA256.fullmatch(compile_fingerprint):
            raise ValidationFailure("compileFingerprint must be SHA-256")
        meta["compileFingerprint"] = compile_fingerprint
    if "compileSlot" in meta:
        compile_slot = meta["compileSlot"]
        if isinstance(compile_slot, bool) or not isinstance(compile_slot, int) or compile_slot < 0:
            raise ValidationFailure("compileSlot must be a non-negative integer")
    if "compilerVersion" in meta:
        meta["compilerVersion"] = _clean_text(
            meta["compilerVersion"], field="compilerVersion", limit=120, allow_empty=False
        )
    return kind, body, meta


def block_content_hash(
    block_type: str,
    content: str,
    metadata: dict[str, Any],
    source_anchors: list[dict[str, Any]],
) -> str:
    return _hash(_json({
        "type": block_type,
        "content": content,
        "metadata": metadata,
        "sourceAnchors": source_anchors,
    }))


def book_content_hash(
    title: str, audience: str, goal: str, source_refs: list[dict[str, Any]],
) -> str:
    return _hash(_json({
        "title": title, "audience": audience, "goal": goal, "sourceRefs": source_refs,
    }))


def reading_progress_content_hash(value: dict[str, Any]) -> str:
    return _hash(_json({
        "currentPageId": value.get("currentPageId"),
        "visitedPageIds": value.get("visitedPageIds", []),
        "bookmarkedPageIds": value.get("bookmarkedPageIds", []),
        "weakChapterIds": value.get("weakChapterIds", []),
        "score": value.get("score"),
    }))


def _compile_id(kind: str, *parts: object) -> str:
    payload = _json({"kind": kind, "parts": [str(part) for part in parts]})
    return str(uuid5(BOOK_COMPILE_NAMESPACE, payload))


def _book_page_compile_fingerprint(
    *,
    book_id: str,
    spine_id: str,
    chapter_spec: dict[str, Any],
    chapter_position: int,
    page_title: str,
    page_position: int,
    goal: str,
    page_sources: list[dict[str, Any]],
) -> str:
    return _hash(_json({
        "compilerVersion": BOOK_COMPILER_VERSION,
        "bookId": book_id,
        "spineId": spine_id,
        "chapter": {
            "id": chapter_spec["id"],
            "title": chapter_spec["title"],
            "summary": chapter_spec.get("summary", ""),
            "position": chapter_position,
        },
        "page": {"title": page_title, "position": page_position},
        "goal": goal,
        "sources": [{
            "assetRef": source["assetRef"],
            "anchor": source["anchor"],
        } for source in page_sources],
    }))


def _compile_metadata(
    metadata: dict[str, Any], *, fingerprint: str, slot: int,
) -> dict[str, Any]:
    return {
        **metadata,
        "compileFingerprint": fingerprint,
        "compileSlot": slot,
        "compilerVersion": BOOK_COMPILER_VERSION,
    }


def _refresh_page_hash(connection: sqlite3.Connection, page_id: str) -> str:
    page = connection.execute(
        "SELECT title,position,source_drift_count FROM book_pages WHERE id=?", (page_id,)
    ).fetchone()
    if page is None:
        raise NotFound("book page not found")
    block_hashes = [row[0] for row in connection.execute(
        """SELECT content_hash FROM book_blocks
           WHERE page_id=? AND deleted_at IS NULL ORDER BY position,id""", (page_id,)
    ).fetchall()]
    digest = _hash(_json({
        "title": page["title"], "position": int(page["position"]),
        "sourceDriftCount": int(page["source_drift_count"]), "blockHashes": block_hashes,
    }))
    connection.execute("UPDATE book_pages SET content_hash=? WHERE id=?", (digest, page_id))
    return digest


def _safe_mermaid_label(value: str) -> str:
    return re.sub(r"[\"<>\[\]{}]", "", value).replace("\n", " ")[:80] or "来源"


def _typed_intro_specs(
    *, page_title: str, goal: str, sources: list[dict[str, Any]], text_content: str,
    truncated: bool,
) -> list[tuple[str, str, dict[str, Any]]]:
    first = sources[0]
    first_excerpt, _ = _excerpt(first["content"], 360)
    title = str(first["title"])
    version = str(first["assetRef"]["version"])
    fingerprint = str(first["assetRef"]["fingerprint"])
    common = {
        "sourceGrounded": True,
        "assetRefs": [source["assetRef"] for source in sources],
        "generator": "local",
        "generationMode": "deterministic",
        "sourceFingerprint": fingerprint,
    }
    return [
        ("text", text_content, {**common, "excerptTruncated": truncated}),
        ("heading", page_title, {**common, "level": 2}),
        ("callout", f"本读本只使用已确认的固定来源版本；首个来源为 {title}（v{version}）。", {
            **common, "variant": "info", "title": "可追溯阅读提示",
        }),
        ("formula", rf"\text{{来源指纹}}\;=\;\mathtt{{{fingerprint[:12]}}}", {
            **common, "displayMode": True,
        }),
        ("code", first_excerpt or "（来源没有文本内容）", {
            **common, "language": "text", "caption": f"{title} 的固定版本摘录",
        }),
        ("image", "/brand/researchapp-mark.svg", {
            **common, "alt": f"{title} 的来源关系示意图", "caption": f"来源 {title} · v{version}",
        }),
        ("mermaid", (
            f'flowchart LR\n  A["{_safe_mermaid_label(title)}"] --> '
            f'B["{_safe_mermaid_label(goal)}"] --> C["复习与笔记"]'
        ), {**common, "diagramKind": "flowchart"}),
        ("quiz", f"本读本首个已确认来源是什么？", {
            **common,
            "options": [title, "未绑定的网络搜索", "未确认的临时草稿"],
            "correctIndex": 0,
            "explanation": f"Proposal 固定绑定 {title} 的版本 {version}。",
        }),
        ("flashcard", "来源复习卡", {
            **common,
            "cards": [{
                "id": f"source-{fingerprint[:12]}",
                "front": f"{title} 使用哪个固定版本？",
                "back": f"版本 {version}，指纹 {fingerprint[:12]}…",
            }],
        }),
        ("timeline", "来源版本时间线", {
            **common,
            "events": [{
                "date": version,
                "title": f"确认来源：{title}",
                "description": first_excerpt[:500] or "该版本没有文本内容。",
            }],
        }),
        ("deep_reading", first_excerpt or "该版本没有可供深入阅读的文本内容。", {
            **common, "recommendedReason": f"围绕“{goal}”核对来源版本与结论。",
        }),
        ("user_note", f"围绕 {title} 记录你的理解；正式页内笔记保存在独立笔记实体中。", common),
    ]


class BookRepositoryMixin:
    """Overrides the first-slice book methods with the P1 authoritative model."""

    @staticmethod
    def _proposal_record(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"], "bookId": record["book_id"], "title": record["title"],
            "audience": record["audience"], "goal": record["goal"],
            "scope": json.loads(record["scope_json"]),
            "sourceRefs": json.loads(record["source_refs_json"]),
            "revision": int(record.get("revision", 1)),
            "contentHash": record.get("content_hash") or "",
            "createdAt": record["created_at"], "confirmedAt": record["confirmed_at"],
        }

    @staticmethod
    def _spine_record(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"], "bookId": record["book_id"],
            "chapters": json.loads(record["chapters_json"]),
            "revision": int(record.get("revision", 1)),
            "contentHash": record.get("content_hash") or "",
            "createdAt": record["created_at"], "confirmedAt": record["confirmed_at"],
        }

    @staticmethod
    def _block_record(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        kind = canonical_block_type(record["type"])
        metadata = json.loads(record["metadata_json"])
        anchors = json.loads(record["source_anchors_json"])
        content_hash = record.get("content_hash") or block_content_hash(
            kind, record["content"], metadata, anchors
        )
        return {
            "id": record["id"], "type": kind, "content": record["content"],
            "metadata": metadata, "sourceAnchors": anchors,
            "contentHash": content_hash,
            "status": record["status"], "error": record["error"],
            "revision": int(record["revision"]), "position": int(record["position"]),
            "createdAt": record["created_at"], "updatedAt": record["updated_at"],
            "deletedAt": record.get("deleted_at"),
        }

    def create_book(
        self, *, title: str, audience: str, goal: str,
        source_refs: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not title.strip() or not audience.strip() or not goal.strip():
            raise ValidationFailure("book title, audience and goal are required")
        if not source_refs:
            raise ValidationFailure("book requires at least one versioned source")
        resolved = [self._resolve_asset_ref(ref) for ref in source_refs]
        refs = [item["assetRef"] for item in resolved]
        book_id, proposal_id, now = _id(), _id(), _now()
        scope = [f"围绕“{goal.strip()}”组织内容", *[f"纳入来源：{ref['title']}" for ref in refs[:8]]]
        proposal_hash = _hash(_json({
            "title": title.strip(), "audience": audience.strip(), "goal": goal.strip(),
            "scope": scope, "sourceRefs": refs,
        }))
        book_hash = book_content_hash(title.strip(), audience.strip(), goal.strip(), refs)
        progress_hash = reading_progress_content_hash({})
        with self.database.transaction() as connection:
            connection.execute(
                """INSERT INTO books(
                    id,title,audience,goal,status,source_refs_json,content_hash,proposal_id,created_at,updated_at
                ) VALUES(?,?,?,?, 'proposal_ready',?,?,?,?,?)""",
                (book_id, title.strip(), audience.strip(), goal.strip(), _json(refs),
                 book_hash, proposal_id, now, now),
            )
            connection.execute(
                """INSERT INTO book_proposals(
                    id,book_id,title,audience,goal,scope_json,source_refs_json,revision,
                    content_hash,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (proposal_id, book_id, title.strip(), audience.strip(), goal.strip(),
                 _json(scope), _json(refs), 1, proposal_hash, now, now),
            )
            connection.execute(
                """INSERT INTO reading_progress(
                    book_id,visited_page_ids_json,bookmarked_page_ids_json,weak_chapter_ids_json,
                    content_hash,revision,created_at,updated_at
                ) VALUES(?,'[]','[]','[]',?,1,?,?)""",
                (book_id, progress_hash, now, now),
            )
            self._audit(connection, "create", "book", book_id, {"proposal_id": proposal_id})
        book = self.get_book(book_id)
        return {"book": book, "proposal": book["proposal"]}

    def get_book(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self.database.connect() as connection:
            where = "id=?" if include_deleted else "id=? AND deleted_at IS NULL"
            row = connection.execute(f"SELECT * FROM books WHERE {where}", (identifier,)).fetchone()
            if row is None:
                raise NotFound("book not found")
            proposal_row = connection.execute(
                "SELECT * FROM book_proposals WHERE book_id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            spine_row = connection.execute(
                "SELECT * FROM book_spines WHERE book_id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            chapter_rows = connection.execute(
                """SELECT * FROM book_chapters
                   WHERE book_id=? AND deleted_at IS NULL ORDER BY position,id""", (identifier,)
            ).fetchall()
            progress_row = connection.execute(
                "SELECT * FROM reading_progress WHERE book_id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            chapters: list[dict[str, Any]] = []
            page_count = 0
            for chapter in chapter_rows:
                pages = [{
                    "id": page["id"], "title": page["title"], "position": int(page["position"]),
                    "status": page["status"], "revision": int(page["revision"]),
                } for page in connection.execute(
                    """SELECT * FROM book_pages
                       WHERE chapter_id=? AND deleted_at IS NULL ORDER BY position,id""",
                    (chapter["id"],),
                ).fetchall()]
                page_count += len(pages)
                chapters.append({
                    "id": chapter["id"], "title": chapter["title"],
                    "summary": chapter["summary"], "position": int(chapter["position"]),
                    "contentHash": chapter["content_hash"], "revision": int(chapter["revision"]),
                    "pages": pages,
                })
        visited = json.loads(progress_row["visited_page_ids_json"]) if progress_row else []
        progress = min(1.0, len(set(visited)) / page_count) if page_count else 0.0
        return {
            "id": row["id"], "title": row["title"], "audience": row["audience"],
            "goal": row["goal"], "status": row["status"],
            "contentHash": row["content_hash"],
            "sourceRefs": json.loads(row["source_refs_json"]),
            "proposal": self._proposal_record(proposal_row) if proposal_row else None,
            "spine": self._spine_record(spine_row) if spine_row else None,
            "chapters": chapters, "pageCount": page_count, "progress": progress,
            "revision": int(row["revision"]), "createdAt": row["created_at"],
            "updatedAt": row["updated_at"], "deletedAt": row["deleted_at"],
            "workspaceIds": self.workspace_ids_for_asset("book", identifier),
        }

    def list_books(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            where = "" if include_deleted else "WHERE deleted_at IS NULL"
            identifiers = [row[0] for row in connection.execute(
                f"SELECT id FROM books {where} ORDER BY updated_at DESC,id"
            ).fetchall()]
        return [{key: book.get(key) for key in (
            "id", "title", "status", "pageCount", "progress", "revision", "updatedAt",
            "deletedAt", "workspaceIds",
        )} for book in (self.get_book(identifier, include_deleted=include_deleted) for identifier in identifiers)]

    def update_book(
        self, identifier: str, expected_revision: int, *, title: str | None = None,
        audience: str | None = None, goal: str | None = None,
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM books WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("book not found")
            if expected_revision != -1 and int(current["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            next_title = current["title"] if title is None else title.strip()
            next_audience = current["audience"] if audience is None else audience.strip()
            next_goal = current["goal"] if goal is None else goal.strip()
            if not next_title or not next_audience or not next_goal:
                raise ValidationFailure("book title, audience and goal are required")
            connection.execute(
                """UPDATE books SET title=?,audience=?,goal=?,content_hash=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (next_title, next_audience, next_goal,
                 book_content_hash(next_title, next_audience, next_goal,
                                   json.loads(current["source_refs_json"])),
                 _now(), identifier),
            )
            self._audit(connection, "update", "book", identifier)
        return self.get_book(identifier)

    def delete_book(self, identifier: str, expected_revision: int) -> None:
        with self.database.transaction() as connection:
            current = connection.execute("SELECT * FROM books WHERE id=?", (identifier,)).fetchone()
            if current is None or current["deleted_at"] is not None:
                raise NotFound("book not found")
            if expected_revision != -1 and int(current["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                "UPDATE books SET deleted_at=?,revision=revision+1,updated_at=? WHERE id=?",
                (_now(), _now(), identifier),
            )
            self._audit(connection, "delete", "book", identifier)

    def restore_book(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        with self.database.transaction() as connection:
            current = connection.execute("SELECT * FROM books WHERE id=?", (identifier,)).fetchone()
            if current is None or current["deleted_at"] is None:
                raise NotFound("deleted book not found")
            if expected_revision != -1 and int(current["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                "UPDATE books SET deleted_at=NULL,revision=revision+1,updated_at=? WHERE id=?",
                (_now(), identifier),
            )
            self._audit(connection, "restore", "book", identifier)
        return self.get_book(identifier)

    def confirm_book_proposal(
        self, book_id: str, proposal_id: str, expected_revision: int,
    ) -> dict[str, Any]:
        book = self.get_book(book_id)
        if expected_revision != -1 and book["revision"] != expected_revision:
            raise Conflict("stale_revision")
        if not book.get("proposal") or book["proposal"]["id"] != proposal_id:
            raise NotFound("book proposal not found")
        if book["status"] != "proposal_ready" or book.get("spine"):
            raise Conflict("proposal_already_confirmed")
        now, spine_id = _now(), _id()
        resolved = [self._resolve_asset_ref(ref) for ref in book["sourceRefs"]]
        refs = [source["assetRef"] for source in resolved]
        chapters = [{
            "id": _id(), "title": "研究范围与导读", "summary": book["goal"],
            "pageTitles": ["研究目标与阅读路线"], "sourceRefIndex": None,
        }]
        for source_index, ref in enumerate(refs):
            chapters.append({
                "id": _id(), "title": str(ref["title"]),
                "summary": f"基于版本 {ref['version']} 的可追溯内容",
                "pageTitles": [f"{ref['title']}：核心内容"], "sourceRefIndex": source_index,
            })
        spine_hash = _hash(_json(chapters))
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT revision FROM books WHERE id=? AND deleted_at IS NULL", (book_id,)
            ).fetchone()
            if current is None:
                raise NotFound("book not found")
            if expected_revision != -1 and int(current["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """UPDATE book_proposals SET confirmed_at=?,updated_at=?,revision=revision+1
                   WHERE id=?""", (now, now, proposal_id)
            )
            connection.execute(
                """INSERT INTO book_spines(
                    id,book_id,chapters_json,revision,content_hash,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?)""",
                (spine_id, book_id, _json(chapters), 1, spine_hash, now, now),
            )
            connection.execute(
                """UPDATE books SET spine_id=?,status='spine_ready',revision=revision+1,updated_at=?
                   WHERE id=?""",
                (spine_id, now, book_id),
            )
            self._audit(connection, "confirm", "book_proposal", proposal_id, {"spine_id": spine_id})
        return self.get_book(book_id)["spine"]

    def confirm_book_spine(
        self, book_id: str, spine_id: str, expected_revision: int,
    ) -> dict[str, Any]:
        book = self.get_book(book_id)
        if expected_revision != -1 and book["revision"] != expected_revision:
            raise Conflict("stale_revision")
        spine = book.get("spine")
        if not spine or spine["id"] != spine_id:
            raise NotFound("book spine not found")
        if spine.get("confirmedAt"):
            raise Conflict("spine_already_confirmed")
        job_id, now = _id(), _now()
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT revision FROM books WHERE id=? AND deleted_at IS NULL", (book_id,)
            ).fetchone()
            if current is None:
                raise NotFound("book not found")
            if expected_revision != -1 and int(current["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            connection.execute(
                """INSERT INTO jobs(id,kind,status,payload_json,stage,message,created_at,updated_at)
                   VALUES(?,'book_compile','queued',?,'queued','Book compilation queued',?,?)""",
                (job_id, _json({"book_id": book_id, "spine_id": spine_id}), now, now),
            )
            connection.execute(
                """UPDATE books SET status='compiling',revision=revision+1,updated_at=? WHERE id=?""",
                (now, book_id),
            )
            connection.execute(
                """UPDATE book_spines SET confirmed_at=?,updated_at=?,revision=revision+1
                   WHERE id=?""", (now, now, spine_id)
            )
            self._audit(connection, "create", "job", job_id, {"kind": "book_compile"})
            self._audit(connection, "confirm", "book_spine", spine_id, {"job_id": job_id})
        return self.get_job(job_id)

    @staticmethod
    def _render_compiled_book_block(
        *, page_title: str, goal: str, page_sources: list[dict[str, Any]], is_intro: bool,
    ) -> tuple[str, bool]:
        if is_intro:
            parts = [f"# {page_title}", f"**研究目标：** {goal}", "## 已确认来源摘录"]
            truncated = False
            for source in page_sources:
                preview, source_truncated = _excerpt(
                    source["content"], BOOK_INTRO_SOURCE_PREVIEW_LIMIT
                )
                truncated = truncated or source_truncated
                parts.extend([f"### {source['title']}", preview or "（该版本没有可显示的文本内容）"])
            return "\n\n".join(parts), truncated
        source = page_sources[0]
        excerpt, truncated = _excerpt(source["content"])
        drift_notice = (
            "\n\n> 提示：该来源当前已有新版本或已进入回收站；本页仍使用用户确认的固定版本。"
            if source["drifted"] else ""
        )
        return (
            f"# {page_title}\n\n> 来源：{source['title']} · 固定版本 "
            f"{source['assetRef']['version']}{drift_notice}\n\n## 来源摘录\n\n"
            f"{excerpt or '（该版本没有可显示的文本内容）'}"
        ), truncated

    def _book_compile_plan(
        self,
        *,
        book: dict[str, Any],
        spine: dict[str, Any],
        resolved_sources: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        plans: list[dict[str, Any]] = []
        for chapter_position, chapter_spec in enumerate(spine["chapters"]):
            chapter_id = str(chapter_spec["id"])
            chapter_hash = _hash(_json({
                "title": chapter_spec["title"],
                "summary": chapter_spec.get("summary", ""),
                "position": chapter_position,
            }))
            for page_position, page_title in enumerate(chapter_spec["pageTitles"]):
                source_index = chapter_spec.get("sourceRefIndex")
                if source_index is None:
                    page_sources = resolved_sources
                elif isinstance(source_index, int) and 0 <= source_index < len(resolved_sources):
                    page_sources = [resolved_sources[source_index]]
                else:
                    raise ValidationFailure("book spine refers to an unknown source")
                stable_page_id = _compile_id(
                    "book-page", book["id"], spine["id"], chapter_id, page_position
                )
                with self.database.connect() as connection:
                    existing = connection.execute(
                        """SELECT id FROM book_pages
                           WHERE id=? AND book_id=? AND deleted_at IS NULL""",
                        (stable_page_id, book["id"]),
                    ).fetchone()
                    if existing is None:
                        # A partially compiled pre-v2 book may already own this
                        # chapter slot under a random UUID. Keep that identifier
                        # so page notes, AssetRefs and immutable page versions
                        # remain valid.
                        existing = connection.execute(
                            """SELECT id FROM book_pages
                               WHERE book_id=? AND chapter_id=? AND position=?
                                 AND deleted_at IS NULL
                               ORDER BY created_at,id LIMIT 1""",
                            (book["id"], chapter_id, page_position),
                        ).fetchone()
                page_id = str(existing["id"]) if existing is not None else stable_page_id
                fingerprint = _book_page_compile_fingerprint(
                    book_id=book["id"],
                    spine_id=spine["id"],
                    chapter_spec=chapter_spec,
                    chapter_position=chapter_position,
                    page_title=str(page_title),
                    page_position=page_position,
                    goal=book["goal"],
                    page_sources=page_sources,
                )
                plans.append({
                    "book_id": book["id"],
                    "spine_id": spine["id"],
                    "chapter_id": chapter_id,
                    "chapter_title": str(chapter_spec["title"]),
                    "chapter_summary": str(chapter_spec.get("summary", "")),
                    "chapter_position": chapter_position,
                    "chapter_hash": chapter_hash,
                    "page_id": page_id,
                    "page_title": str(page_title),
                    "page_position": page_position,
                    "page_sources": page_sources,
                    "anchors": [source["anchor"] for source in page_sources],
                    "drift_count": sum(1 for source in page_sources if source["drifted"]),
                    "is_intro": source_index is None,
                    "fingerprint": fingerprint,
                    "expected_block_count": len(BOOK_BLOCK_TYPES) if source_index is None else 1,
                })
        if not plans:
            raise ValidationFailure("book spine has no pages to compile")
        return plans

    @staticmethod
    def _book_compile_page_matches(
        connection: sqlite3.Connection, plan: dict[str, Any],
    ) -> bool:
        page = connection.execute(
            """SELECT status FROM book_pages
               WHERE id=? AND book_id=? AND deleted_at IS NULL""",
            (plan["page_id"], plan["book_id"]),
        ).fetchone()
        if page is None or page["status"] != "ready":
            return False
        for slot in range(int(plan["expected_block_count"])):
            row = connection.execute(
                """SELECT status,metadata_json FROM book_blocks
                   WHERE id=? AND page_id=? AND deleted_at IS NULL""",
                (_compile_id("book-block", plan["page_id"], slot), plan["page_id"]),
            ).fetchone()
            if row is None or row["status"] != "ready":
                return False
            try:
                metadata = json.loads(row["metadata_json"])
            except (TypeError, json.JSONDecodeError):
                return False
            if (
                metadata.get("compileFingerprint") != plan["fingerprint"]
                or metadata.get("compileSlot") != slot
                or metadata.get("compilerVersion") != BOOK_COMPILER_VERSION
            ):
                return False
        return True

    def _ensure_book_compile_chapter(
        self, job_id: str, plan: dict[str, Any],
    ) -> None:
        now = _now()
        with self.database.transaction() as connection:
            job_state = connection.execute(
                "SELECT status FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
            if job_state is None or job_state["status"] == "cancelled":
                raise JobCancelled("job_cancelled")
            if job_state["status"] != "running":
                raise Conflict("job_not_running")
            current = connection.execute(
                "SELECT * FROM book_chapters WHERE id=?", (plan["chapter_id"],)
            ).fetchone()
            if current is None:
                connection.execute(
                    """INSERT INTO book_chapters(
                        id,book_id,title,summary,position,content_hash,revision,created_at,updated_at
                    ) VALUES(?,?,?,?,?,?,1,?,?)""",
                    (
                        plan["chapter_id"], plan["book_id"], plan["chapter_title"],
                        plan["chapter_summary"], plan["chapter_position"],
                        plan["chapter_hash"], now, now,
                    ),
                )
                return
            expected = (
                plan["book_id"], plan["chapter_title"], plan["chapter_summary"],
                int(plan["chapter_position"]), plan["chapter_hash"],
            )
            actual = (
                current["book_id"], current["title"], current["summary"],
                int(current["position"]), current["content_hash"],
            )
            if current["deleted_at"] is not None or actual != expected:
                raise Conflict("book_compile_chapter_conflict")

    @staticmethod
    def _book_compile_failure_metadata(
        plan: dict[str, Any], *, slot: int,
    ) -> dict[str, Any]:
        first_source = plan["page_sources"][0]
        return _compile_metadata({
            "sourceGrounded": True,
            "assetRefs": [source["assetRef"] for source in plan["page_sources"]],
            "compileFailure": True,
            "generator": "local",
            "generationMode": "deterministic",
            "sourceFingerprint": first_source["assetRef"]["fingerprint"],
        }, fingerprint=plan["fingerprint"], slot=slot)

    def _build_book_compile_specs(
        self, plan: dict[str, Any], *, goal: str,
    ) -> tuple[list[dict[str, Any]], str | None]:
        try:
            text, truncated = self._render_compiled_book_block(
                page_title=plan["page_title"],
                goal=goal,
                page_sources=plan["page_sources"],
                is_intro=plan["is_intro"],
            )
            provenance = {
                "sourceGrounded": True,
                "assetRefs": [source["assetRef"] for source in plan["page_sources"]],
                "excerptTruncated": truncated,
                "generator": "local",
                "generationMode": "deterministic",
                "sourceFingerprint": plan["page_sources"][0]["assetRef"]["fingerprint"],
            }
            raw_specs = (
                _typed_intro_specs(
                    page_title=plan["page_title"],
                    goal=goal,
                    sources=plan["page_sources"],
                    text_content=text,
                    truncated=truncated,
                )
                if plan["is_intro"]
                else [("text", text, provenance)]
            )
        except Exception as error:
            return [], str(error)[:2000] or error.__class__.__name__

        specs: list[dict[str, Any]] = []
        for slot, (raw_type, raw_content, raw_metadata) in enumerate(raw_specs):
            metadata = _compile_metadata(
                raw_metadata, fingerprint=plan["fingerprint"], slot=slot
            )
            error: str | None = None
            try:
                kind, content, metadata = normalize_typed_block(
                    raw_type, raw_content, metadata
                )
            except Exception as validation_error:
                error = (
                    str(validation_error)[:2000]
                    or validation_error.__class__.__name__
                )
                kind, content = "text", ""
                metadata = self._book_compile_failure_metadata(plan, slot=slot)
            specs.append({
                "id": _compile_id("book-block", plan["page_id"], slot),
                "slot": slot,
                "type": kind,
                "content": content,
                "metadata": metadata,
                "status": "error" if error else "ready",
                "error": error,
                "content_hash": block_content_hash(
                    kind, content, metadata, plan["anchors"]
                ),
            })
        return specs, None

    def _persist_book_compile_page(
        self,
        *,
        job_id: str,
        plan: dict[str, Any],
        specs: list[dict[str, Any]],
        build_error: str | None,
    ) -> dict[str, Any]:
        now = _now()
        with self.database.transaction() as connection:
            job_state = connection.execute(
                "SELECT status FROM jobs WHERE id=?", (job_id,)
            ).fetchone()
            if job_state is None or job_state["status"] == "cancelled":
                raise JobCancelled("job_cancelled")
            if job_state["status"] != "running":
                raise Conflict("job_not_running")

            current = connection.execute(
                """SELECT * FROM book_pages
                   WHERE id=? AND book_id=? AND deleted_at IS NULL""",
                (plan["page_id"], plan["book_id"]),
            ).fetchone()
            if current is not None and current["status"] == "ready":
                if self._book_compile_page_matches(connection, plan):
                    return {"outcome": "skipped", "status": "ready", "failed_blocks": 0}
                # A ready page without the current compiler markers belongs to
                # the user or an older compiler. A recovery run must not
                # replace manual edits, moves, inserted blocks or deletions.
                return {"outcome": "protected", "status": "ready", "failed_blocks": 0}

            page_was_new = current is None
            changed = page_was_new
            if page_was_new:
                connection.execute(
                    """INSERT INTO book_pages(
                        id,book_id,chapter_id,title,position,status,source_drift_count,
                        content_hash,revision,created_at,updated_at
                    ) VALUES(?,?,?,?,?,'generating',?,'',1,?,?)""",
                    (
                        plan["page_id"], plan["book_id"], plan["chapter_id"],
                        plan["page_title"], plan["page_position"],
                        plan["drift_count"], now, now,
                    ),
                )

            active_count = int(connection.execute(
                """SELECT COUNT(*) FROM book_blocks
                   WHERE page_id=? AND deleted_at IS NULL""",
                (plan["page_id"],),
            ).fetchone()[0])
            if build_error is not None:
                if active_count == 0:
                    slot = 0
                    block_id = _compile_id("book-block", plan["page_id"], slot)
                else:
                    slot = int(plan["expected_block_count"])
                    block_id = _compile_id("book-page-error", plan["page_id"])
                metadata = self._book_compile_failure_metadata(plan, slot=slot)
                specs = [{
                    "id": block_id,
                    "slot": slot,
                    "type": "text",
                    "content": "",
                    "metadata": metadata,
                    "status": "error",
                    "error": build_error,
                    "content_hash": block_content_hash(
                        "text", "", metadata, plan["anchors"]
                    ),
                }]
            else:
                marker_id = _compile_id("book-page-error", plan["page_id"])
                marker = connection.execute(
                    """SELECT metadata_json FROM book_blocks
                       WHERE id=? AND page_id=? AND deleted_at IS NULL""",
                    (marker_id, plan["page_id"]),
                ).fetchone()
                if marker is not None:
                    try:
                        marker_metadata = json.loads(marker["metadata_json"])
                    except (TypeError, json.JSONDecodeError):
                        marker_metadata = {}
                    if marker_metadata.get("compileFingerprint") == plan["fingerprint"]:
                        connection.execute(
                            """UPDATE book_blocks
                               SET deleted_at=?,revision=revision+1,updated_at=?
                               WHERE id=?""",
                            (now, now, marker_id),
                        )
                        changed = True

            for spec in specs:
                block = connection.execute(
                    "SELECT * FROM book_blocks WHERE id=? AND page_id=?",
                    (spec["id"], plan["page_id"]),
                ).fetchone()
                if block is not None and (
                    block["deleted_at"] is not None or block["status"] == "ready"
                ):
                    continue
                if block is None:
                    connection.execute(
                        """INSERT INTO book_blocks(
                            id,page_id,type,content,content_hash,metadata_json,
                            source_anchors_json,status,error,revision,position,
                            created_at,updated_at
                        ) VALUES(?,?,?,?,?,?,?,?,?,1,?,?,?)""",
                        (
                            spec["id"], plan["page_id"], spec["type"],
                            spec["content"], spec["content_hash"],
                            _json(spec["metadata"]), _json(plan["anchors"]),
                            spec["status"], spec["error"], spec["slot"], now, now,
                        ),
                    )
                else:
                    connection.execute(
                        """UPDATE book_blocks
                           SET type=?,content=?,content_hash=?,metadata_json=?,
                               source_anchors_json=?,status=?,error=?,
                               revision=revision+1,updated_at=?
                           WHERE id=?""",
                        (
                            spec["type"], spec["content"], spec["content_hash"],
                            _json(spec["metadata"]), _json(plan["anchors"]),
                            spec["status"], spec["error"], now, spec["id"],
                        ),
                    )
                changed = True

            statuses = [
                str(row["status"])
                for row in connection.execute(
                    """SELECT status FROM book_blocks
                       WHERE page_id=? AND deleted_at IS NULL
                       ORDER BY position,id""",
                    (plan["page_id"],),
                ).fetchall()
            ]
            if not statuses:
                page_status = "error"
            elif all(status == "ready" for status in statuses):
                page_status = "ready"
            elif all(status == "error" for status in statuses):
                page_status = "error"
            else:
                page_status = "partial"
            if current is not None and (
                current["status"] != page_status
                or int(current["source_drift_count"]) != int(plan["drift_count"])
                or current["title"] != plan["page_title"]
                or int(current["position"]) != int(plan["page_position"])
            ):
                changed = True
            if page_was_new:
                connection.execute(
                    """UPDATE book_pages
                       SET title=?,position=?,status=?,source_drift_count=?,updated_at=?
                       WHERE id=?""",
                    (
                        plan["page_title"], plan["page_position"], page_status,
                        plan["drift_count"], now, plan["page_id"],
                    ),
                )
            elif changed:
                connection.execute(
                    """UPDATE book_pages
                       SET title=?,position=?,status=?,source_drift_count=?,
                           revision=revision+1,updated_at=?
                       WHERE id=?""",
                    (
                        plan["page_title"], plan["page_position"], page_status,
                        plan["drift_count"], now, plan["page_id"],
                    ),
                )
            if changed:
                _refresh_page_hash(connection, plan["page_id"])
                snapshot_book_page(connection, plan["page_id"])
                self._audit(connection, "compile_page", "book_page", plan["page_id"], {
                    "job_id": job_id,
                    "compile_fingerprint": plan["fingerprint"],
                    "status": page_status,
                })
            failed_blocks = statuses.count("error")
            return {
                "outcome": "compiled",
                "status": page_status,
                "failed_blocks": failed_blocks,
            }

    def execute_book_compile_job(self, job: dict[str, Any]) -> dict[str, Any]:
        payload = job.get("payload") or {}
        book_id, spine_id = str(payload.get("book_id") or ""), str(payload.get("spine_id") or "")
        if not book_id or not spine_id:
            raise ValidationFailure("book compile job payload is incomplete")
        try:
            self.begin_job_execution(job["id"])
            book = self.get_book(book_id)
            spine = book.get("spine")
            if not spine or spine["id"] != spine_id or not spine.get("confirmedAt"):
                raise Conflict("book_spine_not_confirmed")
            resolved_sources = [self._resolve_asset_ref(ref) for ref in book["sourceRefs"]]
            plans = self._book_compile_plan(
                book=book, spine=spine, resolved_sources=resolved_sources
            )
            self.assert_job_active(job["id"])
            current_progress = max(
                0.1, min(0.95, float(self.get_job(job["id"]).get("progress") or 0))
            )
            self.set_job_progress(
                job["id"], stage="compiling", progress=current_progress,
                message=f"Compiling {len(plans)} pages with durable checkpoints",
            )
            ensured_chapters: set[str] = set()
            outcomes: list[dict[str, Any]] = []
            for completed, plan in enumerate(plans, start=1):
                self.assert_job_active(job["id"])
                if plan["chapter_id"] not in ensured_chapters:
                    self._ensure_book_compile_chapter(job["id"], plan)
                    ensured_chapters.add(plan["chapter_id"])
                with self.database.connect() as connection:
                    current_page = connection.execute(
                        """SELECT status FROM book_pages
                           WHERE id=? AND book_id=? AND deleted_at IS NULL""",
                        (plan["page_id"], book_id),
                    ).fetchone()
                    if self._book_compile_page_matches(connection, plan):
                        outcome: dict[str, Any] | None = {
                            "outcome": "skipped",
                            "status": "ready",
                            "failed_blocks": 0,
                        }
                    elif current_page is not None and current_page["status"] == "ready":
                        outcome = {
                            "outcome": "protected",
                            "status": "ready",
                            "failed_blocks": 0,
                        }
                    else:
                        outcome = None
                if outcome is None:
                    try:
                        specs, build_error = self._build_book_compile_specs(
                            plan, goal=book["goal"]
                        )
                        outcome = self._persist_book_compile_page(
                            job_id=job["id"],
                            plan=plan,
                            specs=specs,
                            build_error=build_error,
                        )
                    except JobCancelled:
                        raise
                    except Exception as page_error:
                        # Page generation and persistence are isolated. A
                        # second short transaction records a durable error
                        # marker so a bad page does not roll back pages already
                        # committed.
                        outcome = self._persist_book_compile_page(
                            job_id=job["id"],
                            plan=plan,
                            specs=[],
                            build_error=(
                                str(page_error)[:2000]
                                or page_error.__class__.__name__
                            ),
                        )
                outcomes.append(outcome)
                current_progress = max(
                    current_progress, 0.1 + 0.85 * completed / len(plans)
                )
                self.set_job_progress(
                    job["id"],
                    stage="compiling",
                    progress=min(current_progress, 0.95),
                    message=f"Committed page {completed}/{len(plans)}",
                )

            self.assert_job_active(job["id"])
            with self.database.transaction() as connection:
                job_state = connection.execute(
                    "SELECT status FROM jobs WHERE id=?", (job["id"],)
                ).fetchone()
                if job_state is None or job_state["status"] == "cancelled":
                    raise JobCancelled("job_cancelled")
                failed_blocks = int(connection.execute(
                    """SELECT COUNT(*) FROM book_blocks b
                       JOIN book_pages p ON p.id=b.page_id
                       WHERE p.book_id=? AND p.deleted_at IS NULL
                         AND b.deleted_at IS NULL AND b.status!='ready'""",
                    (book_id,),
                ).fetchone()[0])
                failed_pages = int(connection.execute(
                    """SELECT COUNT(*) FROM book_pages
                       WHERE book_id=? AND deleted_at IS NULL AND status!='ready'""",
                    (book_id,),
                ).fetchone()[0])
                final_status = "partial" if failed_blocks or failed_pages else "ready"
                current_book = connection.execute(
                    "SELECT status FROM books WHERE id=?", (book_id,)
                ).fetchone()
                if current_book is None:
                    raise NotFound("book not found")
                if current_book["status"] != final_status:
                    connection.execute(
                        """UPDATE books
                           SET status=?,revision=revision+1,updated_at=?
                           WHERE id=?""",
                        (final_status, _now(), book_id),
                    )
                self._audit(connection, "compile", "book", book_id, {
                    "job_id": job["id"],
                    "failed_blocks": failed_blocks,
                    "failed_pages": failed_pages,
                    "compiled_pages": sum(
                        outcome["outcome"] == "compiled" for outcome in outcomes
                    ),
                    "skipped_pages": sum(
                        outcome["outcome"] == "skipped" for outcome in outcomes
                    ),
                    "protected_pages": sum(
                        outcome["outcome"] == "protected" for outcome in outcomes
                    ),
                    "block_types": list(BOOK_BLOCK_TYPES),
                    "generator": "local",
                })
            return {
                "book_id": book_id,
                "resultId": book_id,
                "failedBlockCount": failed_blocks,
                "failedPageCount": failed_pages,
                "compiledPageCount": sum(
                    outcome["outcome"] == "compiled" for outcome in outcomes
                ),
                "skippedPageCount": sum(
                    outcome["outcome"] == "skipped" for outcome in outcomes
                ),
                "protectedPageCount": sum(
                    outcome["outcome"] == "protected" for outcome in outcomes
                ),
                "recovered": any(
                    outcome["outcome"] in {"skipped", "protected"}
                    for outcome in outcomes
                ),
            }
        except JobCancelled:
            raise
        except Exception:
            with self.database.transaction() as connection:
                committed_pages = int(connection.execute(
                    """SELECT COUNT(*) FROM book_pages
                       WHERE book_id=? AND deleted_at IS NULL""",
                    (book_id,),
                ).fetchone()[0])
                connection.execute(
                    """UPDATE books
                       SET status=?,revision=revision+1,updated_at=?
                       WHERE id=?""",
                    ("partial" if committed_pages else "error", _now(), book_id),
                )
            raise

    def get_book_page(
        self, book_id: str, page_id: str, *, include_deleted_blocks: bool = False,
    ) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                """SELECT p.* FROM book_pages p JOIN books b ON b.id=p.book_id
                   WHERE p.id=? AND p.book_id=? AND p.deleted_at IS NULL
                     AND b.deleted_at IS NULL""",
                (page_id, book_id),
            ).fetchone()
            if row is None:
                raise NotFound("book page not found")
            block_where = "page_id=?" if include_deleted_blocks else "page_id=? AND deleted_at IS NULL"
            blocks = connection.execute(
                f"SELECT * FROM book_blocks WHERE {block_where} ORDER BY position,id", (page_id,)
            ).fetchall()
        block_records = [self._block_record(block) for block in blocks]
        referenced: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        for block in block_records:
            if block["deletedAt"] is not None:
                continue
            for ref in block["metadata"].get("assetRefs", []):
                if isinstance(ref, dict):
                    key = tuple(str(ref.get(field, "")) for field in ("kind", "id", "version", "fingerprint"))
                    referenced[key] = ref
        dynamic_drift = sum(1 for ref in referenced.values() if self._asset_ref_has_drift(ref))
        notes = self.list_book_page_notes(book_id, page_id)
        return {
            "id": row["id"], "bookId": row["book_id"], "chapterId": row["chapter_id"],
            "title": row["title"], "position": int(row["position"]), "status": row["status"],
            "sourceDriftCount": max(int(row["source_drift_count"]), dynamic_drift),
            "contentHash": row["content_hash"], "revision": int(row["revision"]),
            "blocks": block_records, "notes": notes,
            "createdAt": row["created_at"], "updatedAt": row["updated_at"],
        }

    def _assert_page(self, book_id: str, page_id: str) -> None:
        self.get_book_page(book_id, page_id)

    @staticmethod
    def _refresh_book_page_status(connection: sqlite3.Connection, page_id: str) -> None:
        statuses = [row[0] for row in connection.execute(
            "SELECT status FROM book_blocks WHERE page_id=? AND deleted_at IS NULL", (page_id,)
        ).fetchall()]
        if not statuses or all(status == "ready" for status in statuses):
            status = "ready"
        elif all(status == "error" for status in statuses):
            status = "error"
        elif "generating" in statuses:
            status = "generating"
        else:
            status = "partial"
        connection.execute(
            "UPDATE book_pages SET status=?,revision=revision+1,updated_at=? WHERE id=?",
            (status, _now(), page_id),
        )
        _refresh_page_hash(connection, page_id)
        snapshot_book_page(connection, page_id)

    @staticmethod
    def _refresh_book_status(connection: sqlite3.Connection, book_id: str) -> None:
        non_ready = connection.execute(
            """SELECT COUNT(*) FROM book_blocks b JOIN book_pages p ON p.id=b.page_id
               WHERE p.book_id=? AND p.deleted_at IS NULL AND b.deleted_at IS NULL AND b.status!='ready'""",
            (book_id,),
        ).fetchone()[0]
        connection.execute(
            "UPDATE books SET status=?,revision=revision+1,updated_at=? WHERE id=?",
            ("partial" if non_ready else "ready", _now(), book_id),
        )

    @staticmethod
    def _check_revision(current: sqlite3.Row, expected_revision: int) -> None:
        if expected_revision != -1 and int(current["revision"]) != expected_revision:
            raise Conflict("stale_revision")

    def insert_book_block(
        self, book_id: str, page_id: str, *, block_type: str, expected_revision: int,
        after_id: str | None = None, content: str = "", metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.get_book(book_id)
        kind, content, metadata = normalize_typed_block(block_type, content, metadata)
        now, identifier = _now(), _id()
        with self.database.transaction() as connection:
            page = connection.execute(
                "SELECT * FROM book_pages WHERE id=? AND book_id=? AND deleted_at IS NULL",
                (page_id, book_id),
            ).fetchone()
            if page is None:
                raise NotFound("book page not found")
            self._check_revision(page, expected_revision)
            if after_id:
                after = connection.execute(
                    """SELECT position FROM book_blocks
                       WHERE id=? AND page_id=? AND deleted_at IS NULL""",
                    (after_id, page_id),
                ).fetchone()
                if after is None:
                    raise NotFound("reference book block not found")
                position = int(after["position"]) + 1
            else:
                position = int(connection.execute(
                    """SELECT COALESCE(MAX(position),-1)+1 FROM book_blocks
                       WHERE page_id=? AND deleted_at IS NULL""", (page_id,)
                ).fetchone()[0])
            connection.execute(
                """UPDATE book_blocks SET position=position+1
                   WHERE page_id=? AND deleted_at IS NULL AND position>=?""", (page_id, position)
            )
            digest = block_content_hash(kind, content, metadata, [])
            connection.execute(
                """INSERT INTO book_blocks(
                    id,page_id,type,content,content_hash,metadata_json,source_anchors_json,
                    status,revision,position,created_at,updated_at
                ) VALUES(?,?,?,?,? ,?,'[]','ready',1,?,?,?)""",
                (identifier, page_id, kind, content, digest, _json(metadata), position, now, now),
            )
            self._refresh_book_page_status(connection, page_id)
            self._refresh_book_status(connection, book_id)
            self._audit(connection, "insert", "book_block", identifier)
        return self.get_book_page(book_id, page_id)

    def update_book_block(
        self, book_id: str, page_id: str, block_id: str, *, expected_revision: int,
        block_type: str | None = None, content: str | None = None,
        metadata: dict[str, Any] | None = None,
        source_anchors: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        self.get_book(book_id)
        with self.database.transaction() as connection:
            current = connection.execute(
                """SELECT b.* FROM book_blocks b JOIN book_pages p ON p.id=b.page_id
                   WHERE b.id=? AND b.page_id=? AND b.deleted_at IS NULL
                     AND p.book_id=? AND p.deleted_at IS NULL""",
                (block_id, page_id, book_id),
            ).fetchone()
            if current is None:
                raise NotFound("book block not found")
            self._check_revision(current, expected_revision)
            next_type = canonical_block_type(block_type or current["type"])
            next_content = current["content"] if content is None else content
            next_metadata = json.loads(current["metadata_json"]) if metadata is None else metadata
            kind, body, typed_metadata = normalize_typed_block(next_type, next_content, next_metadata)
            anchors = json.loads(current["source_anchors_json"]) if source_anchors is None else source_anchors
            if not isinstance(anchors, list):
                raise ValidationFailure("sourceAnchors must be a list")
            digest = block_content_hash(kind, body, typed_metadata, anchors)
            connection.execute(
                """UPDATE book_blocks SET type=?,content=?,content_hash=?,metadata_json=?,
                   source_anchors_json=?,status='ready',error=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (kind, body, digest, _json(typed_metadata), _json(anchors), _now(), block_id),
            )
            self._refresh_book_page_status(connection, page_id)
            self._refresh_book_status(connection, book_id)
            self._audit(connection, "update", "book_block", block_id)
        return self.get_book_page(book_id, page_id)

    def move_book_block(
        self, book_id: str, page_id: str, block_id: str, direction: str,
        expected_revision: int,
    ) -> dict[str, Any]:
        self.get_book(book_id)
        if direction not in {"up", "down"}:
            raise ValidationFailure("block move direction must be up or down")
        with self.database.transaction() as connection:
            current = connection.execute(
                """SELECT b.* FROM book_blocks b JOIN book_pages p ON p.id=b.page_id
                   WHERE b.id=? AND b.page_id=? AND b.deleted_at IS NULL
                     AND p.book_id=? AND p.deleted_at IS NULL""",
                (block_id, page_id, book_id),
            ).fetchone()
            if current is None:
                raise NotFound("book block not found")
            self._check_revision(current, expected_revision)
            operator, ordering = ("<", "DESC") if direction == "up" else (">", "ASC")
            neighbor = connection.execute(
                f"""SELECT id,position FROM book_blocks
                    WHERE page_id=? AND deleted_at IS NULL AND position{operator}?
                    ORDER BY position {ordering} LIMIT 1""",
                (page_id, current["position"]),
            ).fetchone()
            if neighbor:
                connection.execute("UPDATE book_blocks SET position=-1 WHERE id=?", (block_id,))
                connection.execute(
                    "UPDATE book_blocks SET position=? WHERE id=?", (current["position"], neighbor["id"])
                )
                connection.execute(
                    """UPDATE book_blocks SET position=?,revision=revision+1,updated_at=? WHERE id=?""",
                    (neighbor["position"], _now(), block_id),
                )
                self._refresh_book_page_status(connection, page_id)
                self._refresh_book_status(connection, book_id)
                self._audit(connection, "move", "book_block", block_id, {"direction": direction})
        return self.get_book_page(book_id, page_id)

    def delete_book_block(
        self, book_id: str, page_id: str, block_id: str, expected_revision: int,
    ) -> dict[str, Any]:
        self.get_book(book_id)
        with self.database.transaction() as connection:
            current = connection.execute(
                """SELECT b.* FROM book_blocks b JOIN book_pages p ON p.id=b.page_id
                   WHERE b.id=? AND b.page_id=? AND b.deleted_at IS NULL
                     AND p.book_id=? AND p.deleted_at IS NULL""",
                (block_id, page_id, book_id),
            ).fetchone()
            if current is None:
                raise NotFound("book block not found")
            self._check_revision(current, expected_revision)
            now = _now()
            connection.execute(
                "UPDATE book_blocks SET deleted_at=?,revision=revision+1,updated_at=? WHERE id=?",
                (now, now, block_id),
            )
            connection.execute(
                """UPDATE book_blocks SET position=position-1
                   WHERE page_id=? AND deleted_at IS NULL AND position>?""",
                (page_id, current["position"]),
            )
            self._refresh_book_page_status(connection, page_id)
            self._refresh_book_status(connection, book_id)
            self._audit(connection, "delete", "book_block", block_id)
        return self.get_book_page(book_id, page_id)

    def list_deleted_book_blocks(self, book_id: str, page_id: str) -> list[dict[str, Any]]:
        self._assert_page(book_id, page_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT * FROM book_blocks WHERE page_id=? AND deleted_at IS NOT NULL
                   ORDER BY deleted_at DESC,id""", (page_id,)
            ).fetchall()
        return [self._block_record(row) for row in rows]

    def restore_book_block(
        self, book_id: str, page_id: str, block_id: str, expected_revision: int,
    ) -> dict[str, Any]:
        self.get_book(book_id)
        with self.database.transaction() as connection:
            page = connection.execute(
                "SELECT * FROM book_pages WHERE id=? AND book_id=? AND deleted_at IS NULL",
                (page_id, book_id),
            ).fetchone()
            current = connection.execute(
                "SELECT * FROM book_blocks WHERE id=? AND page_id=? AND deleted_at IS NOT NULL",
                (block_id, page_id),
            ).fetchone()
            if page is None or current is None:
                raise NotFound("deleted book block not found")
            self._check_revision(current, expected_revision)
            position = int(connection.execute(
                "SELECT COALESCE(MAX(position),-1)+1 FROM book_blocks WHERE page_id=? AND deleted_at IS NULL",
                (page_id,),
            ).fetchone()[0])
            connection.execute(
                """UPDATE book_blocks SET deleted_at=NULL,position=?,revision=revision+1,updated_at=?
                   WHERE id=?""", (position, _now(), block_id)
            )
            self._refresh_book_page_status(connection, page_id)
            self._refresh_book_status(connection, book_id)
            self._audit(connection, "restore", "book_block", block_id)
        return self.get_book_page(book_id, page_id)

    def queue_book_block_regeneration(
        self, book_id: str, page_id: str, block_id: str, *, expected_revision: int,
        profile_id: str | None, use_ai: bool = False,
    ) -> dict[str, Any]:
        self.get_book(book_id)
        now, job_id = _now(), _id()
        if use_ai and not profile_id:
            raise ValidationFailure("AI-enhanced regeneration requires a model profile")
        with self.database.transaction() as connection:
            current = connection.execute(
                """SELECT b.* FROM book_blocks b JOIN book_pages p ON p.id=b.page_id
                   WHERE b.id=? AND b.page_id=? AND b.deleted_at IS NULL
                     AND p.book_id=? AND p.deleted_at IS NULL""",
                (block_id, page_id, book_id),
            ).fetchone()
            if current is None:
                raise NotFound("book block not found")
            self._check_revision(current, expected_revision)
            if current["status"] == "generating":
                raise Conflict("block_retry_already_running")
            next_revision = int(current["revision"]) + 1
            connection.execute(
                """UPDATE book_blocks SET status='generating',error=NULL,revision=?,updated_at=?
                   WHERE id=?""", (next_revision, now, block_id)
            )
            payload = {
                "book_id": book_id, "page_id": page_id, "block_id": block_id,
                "block_revision": next_revision, "profile_id": profile_id,
                "generation_mode": "ai_enhanced" if use_ai else "deterministic",
            }
            from .repository import validate_job_payload
            validate_job_payload(payload)
            connection.execute(
                """INSERT INTO jobs(
                    id,kind,status,payload_json,stage,message,created_at,updated_at
                ) VALUES(?,'book_block_regenerate','queued',?,'queued',?,?,?)""",
                (job_id, _json(payload),
                 "AI-enhanced block regeneration queued" if use_ai else "Local block regeneration queued",
                 now, now),
            )
            self._refresh_book_page_status(connection, page_id)
            self._refresh_book_status(connection, book_id)
            self._audit(connection, "retry", "book_block", block_id, {
                "job_id": job_id, "generation_mode": payload["generation_mode"],
            })
        page = self.get_book_page(book_id, page_id)
        block = next(item for item in page["blocks"] if item["id"] == block_id)
        return {"job": self.get_job(job_id), "block": block}

    def prepare_book_block_regeneration(self, job: dict[str, Any]) -> dict[str, Any]:
        payload = job.get("payload") or {}
        book_id, page_id, block_id = (
            str(payload.get("book_id") or ""), str(payload.get("page_id") or ""),
            str(payload.get("block_id") or ""),
        )
        expected_revision = int(payload.get("block_revision") or 0)
        if not all((book_id, page_id, block_id, expected_revision)):
            raise ValidationFailure("book block retry job payload is incomplete")
        page = self.get_book_page(book_id, page_id)
        block = next((item for item in page["blocks"] if item["id"] == block_id), None)
        if block is None:
            raise NotFound("book block not found")
        if block["revision"] == expected_revision + 1 and block["status"] == "ready":
            return {"block": block, "context": [], "recovered": True, **payload}
        if block["revision"] == expected_revision + 1 and block["status"] == "error":
            raise ValidationFailure(block["error"] or "book block regeneration failed")
        if block["revision"] != expected_revision or block["status"] != "generating":
            raise Conflict("stale_revision")
        context: list[dict[str, Any]] = []
        for ref in block["metadata"].get("assetRefs", []):
            resolved = self._resolve_asset_ref(ref)
            context.append({"text": resolved["content"], "anchors": [resolved["anchor"]]})
        if not context:
            context = self.page_context(book_id, page_id)
        return {"block": block, "context": context, **payload}

    def deterministic_book_block_regeneration(self, prepared: dict[str, Any]) -> str:
        block, context = prepared["block"], prepared.get("context") or []
        source = "\n\n".join(str(item.get("text", "")) for item in context).strip()
        excerpt, _ = _excerpt(source, 4000)
        if block["type"] == "heading":
            return block["content"] or "重新生成的章节"
        if block["type"] == "formula":
            return block["content"] or r"\text{本地确定性重建}"
        if block["type"] == "mermaid":
            return block["content"] or 'flowchart LR\n  A["来源"] --> B["结论"]'
        if block["type"] == "image":
            return block["content"] or "/brand/researchapp-mark.svg"
        return excerpt or block["content"] or "（来源没有可显示的文本内容）"

    def finish_book_block_regeneration(
        self, job: dict[str, Any], *, content: str | None = None, error: str | None = None,
    ) -> dict[str, Any]:
        payload = job.get("payload") or {}
        book_id, page_id, block_id = (
            str(payload.get("book_id") or ""), str(payload.get("page_id") or ""),
            str(payload.get("block_id") or ""),
        )
        expected_revision = int(payload.get("block_revision") or 0)
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM book_blocks WHERE id=? AND page_id=? AND deleted_at IS NULL",
                (block_id, page_id),
            ).fetchone()
            if current is None:
                raise NotFound("book block not found")
            if int(current["revision"]) != expected_revision or current["status"] != "generating":
                raise Conflict("stale_revision")
            if error is not None:
                body, metadata, digest = current["content"], json.loads(current["metadata_json"]), current["content_hash"]
                status, next_error = "error", str(error)[:2000] or "区块生成失败"
            else:
                metadata = json.loads(current["metadata_json"])
                metadata["generator"] = "model" if payload.get("generation_mode") == "ai_enhanced" else "local"
                metadata["generationMode"] = payload.get("generation_mode", "deterministic")
                kind, body, metadata = normalize_typed_block(
                    current["type"], current["content"] if content is None else content, metadata
                )
                anchors = json.loads(current["source_anchors_json"])
                digest = block_content_hash(kind, body, metadata, anchors)
                status, next_error = "ready", None
            connection.execute(
                """UPDATE book_blocks SET content=?,content_hash=?,metadata_json=?,status=?,error=?,
                   revision=revision+1,updated_at=? WHERE id=?""",
                (body, digest, _json(metadata), status, next_error, _now(), block_id),
            )
            self._refresh_book_page_status(connection, page_id)
            self._refresh_book_status(connection, book_id)
            self._audit(connection, "regenerate" if error is None else "regenerate_failed",
                        "book_block", block_id, {"job_id": job["id"]})
        return self.get_book_page(book_id, page_id)

    def get_reading_progress(self, book_id: str, *, include_deleted: bool = False) -> dict[str, Any]:
        self.get_book(book_id)
        with self.database.connect() as connection:
            where = "book_id=?" if include_deleted else "book_id=? AND deleted_at IS NULL"
            row = connection.execute(f"SELECT * FROM reading_progress WHERE {where}", (book_id,)).fetchone()
        if row is None:
            raise NotFound("reading progress not found")
        return {
            "bookId": book_id, "currentPageId": row["current_page_id"],
            "visitedPageIds": json.loads(row["visited_page_ids_json"]),
            "bookmarkedPageIds": json.loads(row["bookmarked_page_ids_json"]),
            "weakChapterIds": json.loads(row["weak_chapter_ids_json"]), "score": row["score"],
            "contentHash": row["content_hash"], "revision": int(row["revision"]),
            "updatedAt": row["updated_at"],
        }

    def update_reading_progress(
        self, book_id: str, changes: dict[str, Any], expected_revision: int,
    ) -> dict[str, Any]:
        current = self.get_reading_progress(book_id)
        if expected_revision != -1 and current["revision"] != expected_revision:
            raise Conflict("stale_revision")
        allowed = {"currentPageId", "visitedPageIds", "bookmarkedPageIds", "weakChapterIds", "score"}
        if any(key not in allowed for key in changes):
            raise ValidationFailure("unsupported reading progress field")
        merged = {**current, **changes}
        with self.database.connect() as connection:
            page_ids = {row[0] for row in connection.execute(
                "SELECT id FROM book_pages WHERE book_id=? AND deleted_at IS NULL", (book_id,)
            ).fetchall()}
            chapter_ids = {row[0] for row in connection.execute(
                "SELECT id FROM book_chapters WHERE book_id=?", (book_id,)
            ).fetchall()}
        selected_pages = set(merged["visitedPageIds"]) | set(merged["bookmarkedPageIds"])
        if merged.get("currentPageId"):
            selected_pages.add(merged["currentPageId"])
        if not selected_pages <= page_ids or not set(merged["weakChapterIds"]) <= chapter_ids:
            raise ValidationFailure("reading progress refers to an unknown book page or chapter")
        score = merged.get("score")
        if score is not None and (isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1):
            raise ValidationFailure("reading score must be between 0 and 1")
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT revision FROM reading_progress WHERE book_id=? AND deleted_at IS NULL", (book_id,)
            ).fetchone()
            if row is None:
                raise NotFound("reading progress not found")
            if expected_revision != -1 and int(row["revision"]) != expected_revision:
                raise Conflict("stale_revision")
            next_progress_hash = reading_progress_content_hash(merged)
            connection.execute(
                """UPDATE reading_progress SET current_page_id=?,visited_page_ids_json=?,
                   bookmarked_page_ids_json=?,weak_chapter_ids_json=?,score=?,content_hash=?,
                   revision=revision+1,updated_at=? WHERE book_id=?""",
                (merged.get("currentPageId"), _json(list(dict.fromkeys(merged["visitedPageIds"]))),
                 _json(list(dict.fromkeys(merged["bookmarkedPageIds"]))),
                 _json(list(dict.fromkeys(merged["weakChapterIds"]))), score,
                 next_progress_hash, _now(), book_id),
            )
        return self.get_reading_progress(book_id)

    def page_context(self, book_id: str, page_id: str, *, max_characters: int = 12_000) -> list[dict[str, Any]]:
        page = self.get_book_page(book_id, page_id)
        context, remaining = [], max_characters
        for block in page["blocks"]:
            text = block["content"][:remaining]
            if text:
                context.append({"text": text, "anchors": block["sourceAnchors"]})
                remaining -= len(text)
            if remaining <= 0:
                break
        return context

    @staticmethod
    def _quiz_attempt_record(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"], "blockId": record["block_id"],
            "answerIndex": int(record["answer_index"]), "answer": record["answer"],
            "correct": bool(record["correct"]), "score": float(record["score"]),
            "feedback": record["feedback"], "contentHash": record["content_hash"],
            "revision": int(record["revision"]), "createdAt": record["created_at"],
            "updatedAt": record["updated_at"], "deletedAt": record["deleted_at"],
        }

    def answer_book_quiz(
        self, book_id: str, page_id: str, block_id: str, *, answer_index: int,
        expected_revision: int,
    ) -> dict[str, Any]:
        self.get_book(book_id)
        with self.database.transaction() as connection:
            block = connection.execute(
                """SELECT b.* FROM book_blocks b JOIN book_pages p ON p.id=b.page_id
                   WHERE b.id=? AND b.page_id=? AND b.deleted_at IS NULL
                     AND p.book_id=? AND p.deleted_at IS NULL""",
                (block_id, page_id, book_id),
            ).fetchone()
            if block is None:
                raise NotFound("quiz block not found")
            self._check_revision(block, expected_revision)
            if canonical_block_type(block["type"]) != "quiz":
                raise ValidationFailure("book block is not a quiz")
            metadata = json.loads(block["metadata_json"])
            options, correct_index = metadata["options"], int(metadata["correctIndex"])
            if isinstance(answer_index, bool) or not 0 <= answer_index < len(options):
                raise ValidationFailure("quiz answerIndex is out of range")
            correct = answer_index == correct_index
            feedback = metadata.get("explanation") or ("回答正确" if correct else "请回看来源区块")
            identifier, now = _id(), _now()
            digest = _hash(_json({
                "blockHash": block["content_hash"], "answerIndex": answer_index,
                "answer": options[answer_index], "correct": correct,
            }))
            connection.execute(
                """INSERT INTO book_quiz_attempts(
                    id,block_id,answer_index,answer,correct,score,feedback,content_hash,
                    revision,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,1,?,?)""",
                (identifier, block_id, answer_index, options[answer_index], int(correct),
                 1.0 if correct else 0.0, feedback, digest, now, now),
            )
            self._audit(connection, "answer", "book_quiz", identifier, {"correct": correct})
        return self.get_book_quiz_attempt(identifier)

    def get_book_quiz_attempt(self, identifier: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM book_quiz_attempts WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
        if row is None:
            raise NotFound("quiz attempt not found")
        return self._quiz_attempt_record(row)

    def list_book_quiz_attempts(self, book_id: str, page_id: str, block_id: str) -> list[dict[str, Any]]:
        page = self.get_book_page(book_id, page_id)
        if not any(block["id"] == block_id and block["type"] == "quiz" for block in page["blocks"]):
            raise NotFound("quiz block not found")
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT * FROM book_quiz_attempts
                   WHERE block_id=? AND deleted_at IS NULL ORDER BY created_at DESC,id""",
                (block_id,),
            ).fetchall()
        return [self._quiz_attempt_record(row) for row in rows]

    @staticmethod
    def _flashcard_progress_record(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"], "blockId": record["block_id"], "cardId": record["card_id"],
            "familiarity": int(record["familiarity"]), "intervalDays": int(record["interval_days"]),
            "dueAt": record["due_at"], "lastReviewedAt": record["last_reviewed_at"],
            "contentHash": record["content_hash"], "revision": int(record["revision"]),
            "createdAt": record["created_at"], "updatedAt": record["updated_at"],
            "deletedAt": record["deleted_at"],
        }

    def review_book_flashcard(
        self, book_id: str, page_id: str, block_id: str, *, card_id: str,
        familiarity: int, expected_revision: int,
    ) -> dict[str, Any]:
        self.get_book(book_id)
        if isinstance(familiarity, bool) or not isinstance(familiarity, int) or not 0 <= familiarity <= 5:
            raise ValidationFailure("flashcard familiarity must be an integer from 0 to 5")
        with self.database.transaction() as connection:
            block = connection.execute(
                """SELECT b.* FROM book_blocks b JOIN book_pages p ON p.id=b.page_id
                   WHERE b.id=? AND b.page_id=? AND b.deleted_at IS NULL
                     AND p.book_id=? AND p.deleted_at IS NULL""",
                (block_id, page_id, book_id),
            ).fetchone()
            if block is None or canonical_block_type(block["type"]) != "flashcard":
                raise NotFound("flashcard block not found")
            cards = json.loads(block["metadata_json"])["cards"]
            if not any(card["id"] == card_id for card in cards):
                raise NotFound("flashcard not found")
            current = connection.execute(
                """SELECT * FROM book_flashcard_progress
                   WHERE block_id=? AND card_id=? AND deleted_at IS NULL""",
                (block_id, card_id),
            ).fetchone()
            validator = current if current is not None else block
            self._check_revision(validator, expected_revision)
            previous_interval = int(current["interval_days"]) if current else 0
            if familiarity < 3:
                interval = 1
            elif previous_interval == 0:
                interval = {3: 2, 4: 4, 5: 7}[familiarity]
            else:
                interval = max(1, round(previous_interval * {3: 1.4, 4: 2.0, 5: 2.6}[familiarity]))
            now_dt = datetime.now(timezone.utc)
            now = now_dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
            due = (now_dt + timedelta(days=interval)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            digest = _hash(_json({
                "blockHash": block["content_hash"], "cardId": card_id,
                "familiarity": familiarity, "intervalDays": interval, "dueAt": due,
            }))
            if current is None:
                identifier = _id()
                connection.execute(
                    """INSERT INTO book_flashcard_progress(
                        id,block_id,card_id,familiarity,interval_days,due_at,last_reviewed_at,
                        content_hash,revision,created_at,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,1,?,?)""",
                    (identifier, block_id, card_id, familiarity, interval, due, now, digest, now, now),
                )
            else:
                identifier = current["id"]
                connection.execute(
                    """UPDATE book_flashcard_progress SET familiarity=?,interval_days=?,due_at=?,
                       last_reviewed_at=?,content_hash=?,revision=revision+1,updated_at=? WHERE id=?""",
                    (familiarity, interval, due, now, digest, now, identifier),
                )
            self._audit(connection, "review", "book_flashcard", identifier, {"interval_days": interval})
        return self.get_book_flashcard_progress(identifier)

    def get_book_flashcard_progress(self, identifier: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM book_flashcard_progress WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
        if row is None:
            raise NotFound("flashcard progress not found")
        return self._flashcard_progress_record(row)

    def list_book_flashcard_progress(self, book_id: str, page_id: str, block_id: str) -> list[dict[str, Any]]:
        page = self.get_book_page(book_id, page_id)
        if not any(block["id"] == block_id and block["type"] == "flashcard" for block in page["blocks"]):
            raise NotFound("flashcard block not found")
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT * FROM book_flashcard_progress
                   WHERE block_id=? AND deleted_at IS NULL ORDER BY card_id""", (block_id,)
            ).fetchall()
        return [self._flashcard_progress_record(row) for row in rows]

    @staticmethod
    def _page_note_record(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"], "bookId": record["book_id"], "pageId": record["page_id"],
            "content": record["content"], "contentHash": record["content_hash"],
            "revision": int(record["revision"]), "createdAt": record["created_at"],
            "updatedAt": record["updated_at"], "deletedAt": record["deleted_at"],
        }

    def list_book_page_notes(
        self, book_id: str, page_id: str, *, include_deleted: bool = False,
    ) -> list[dict[str, Any]]:
        self.get_book(book_id)
        with self.database.connect() as connection:
            page = connection.execute(
                "SELECT id FROM book_pages WHERE id=? AND book_id=? AND deleted_at IS NULL",
                (page_id, book_id),
            ).fetchone()
            if page is None:
                raise NotFound("book page not found")
            deleted = "" if include_deleted else "AND deleted_at IS NULL"
            rows = connection.execute(
                f"""SELECT * FROM book_page_notes WHERE book_id=? AND page_id=? {deleted}
                    ORDER BY updated_at DESC,id""", (book_id, page_id)
            ).fetchall()
        return [self._page_note_record(row) for row in rows]

    def create_book_page_note(
        self, book_id: str, page_id: str, *, content: str, expected_revision: int,
    ) -> dict[str, Any]:
        self.get_book(book_id)
        body = _clean_text(content, field="page note", limit=64_000, allow_empty=False)
        identifier, now = _id(), _now()
        with self.database.transaction() as connection:
            page = connection.execute(
                "SELECT * FROM book_pages WHERE id=? AND book_id=? AND deleted_at IS NULL",
                (page_id, book_id),
            ).fetchone()
            if page is None:
                raise NotFound("book page not found")
            self._check_revision(page, expected_revision)
            connection.execute(
                """INSERT INTO book_page_notes(
                    id,book_id,page_id,content,content_hash,revision,created_at,updated_at
                ) VALUES(?,?,?,?,?,1,?,?)""",
                (identifier, book_id, page_id, body, _hash(body), now, now),
            )
            connection.execute(
                "UPDATE book_pages SET revision=revision+1,updated_at=? WHERE id=?", (now, page_id)
            )
            snapshot_book_page(connection, page_id)
            self._audit(connection, "create", "book_page_note", identifier)
        return self.get_book_page_note(identifier)

    def get_book_page_note(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self.database.connect() as connection:
            where = "id=?" if include_deleted else "id=? AND deleted_at IS NULL"
            row = connection.execute(f"SELECT * FROM book_page_notes WHERE {where}", (identifier,)).fetchone()
        if row is None:
            raise NotFound("book page note not found")
        return self._page_note_record(row)

    def update_book_page_note(
        self, identifier: str, *, content: str, expected_revision: int,
    ) -> dict[str, Any]:
        body = _clean_text(content, field="page note", limit=64_000, allow_empty=False)
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM book_page_notes WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("book page note not found")
            self._check_revision(current, expected_revision)
            connection.execute(
                """UPDATE book_page_notes SET content=?,content_hash=?,revision=revision+1,updated_at=?
                   WHERE id=?""", (body, _hash(body), _now(), identifier)
            )
            self._audit(connection, "update", "book_page_note", identifier)
        return self.get_book_page_note(identifier)

    def delete_book_page_note(self, identifier: str, expected_revision: int) -> None:
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM book_page_notes WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("book page note not found")
            self._check_revision(current, expected_revision)
            now = _now()
            connection.execute(
                """UPDATE book_page_notes SET deleted_at=?,revision=revision+1,updated_at=? WHERE id=?""",
                (now, now, identifier),
            )
            self._audit(connection, "delete", "book_page_note", identifier)

    def restore_book_page_note(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM book_page_notes WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("deleted book page note not found")
            self._check_revision(current, expected_revision)
            connection.execute(
                """UPDATE book_page_notes SET deleted_at=NULL,revision=revision+1,updated_at=? WHERE id=?""",
                (_now(), identifier),
            )
            self._audit(connection, "restore", "book_page_note", identifier)
        return self.get_book_page_note(identifier)
