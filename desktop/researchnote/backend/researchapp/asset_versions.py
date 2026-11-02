"""Immutable snapshots for learning assets used across ResearchApp modules.

Notebook records and questions are mutable working entities, while books and
AI jobs need to keep reading the exact revision a user approved.  These
helpers append one deterministic UUID snapshot for every entity revision and
fail closed if an existing immutable row does not match the current revision.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any
from uuid import UUID, uuid5


ASSET_VERSION_NAMESPACE = UUID("324debc7-fc20-52ce-9140-12519f269f1c")


def content_sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def canonical_entry_content(value: str) -> str:
    """Return the exact JSON representation used by Entry AssetRef fingerprints."""

    return json.dumps(
        json.loads(value or "{}"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def book_page_source_text(connection: sqlite3.Connection, page_id: str) -> str:
    """Serialize a BookPage using the v7 AssetRef content contract."""

    return "\n\n".join(
        str(block["content"])
        for block in connection.execute(
            """SELECT content FROM book_blocks
               WHERE page_id=? AND deleted_at IS NULL ORDER BY position,id""",
            (page_id,),
        ).fetchall()
    )


def question_source_text(
    prompt: str,
    answer: str = "",
    reference_answer: str = "",
    explanation: str = "",
) -> str:
    """Serialize the user-visible question fields used by ``AssetRef``."""

    sections = [f"# 问题\n\n{prompt.strip()}"]
    if answer.strip():
        sections.append(f"## 用户答案\n\n{answer.strip()}")
    if reference_answer.strip():
        sections.append(f"## 参考答案\n\n{reference_answer.strip()}")
    if explanation.strip():
        sections.append(f"## 解释\n\n{explanation.strip()}")
    return "\n\n".join(sections)


def _version_id(kind: str, identifier: str, revision: int) -> str:
    return str(uuid5(ASSET_VERSION_NAMESPACE, f"{kind}:{identifier}:{revision}"))


def _insert_verified_snapshot(
    connection: sqlite3.Connection,
    *,
    table: str,
    parent_column: str,
    parent_id: str,
    revision: int,
    columns: tuple[str, ...],
    values: tuple[Any, ...],
    snapshot_id: str,
) -> str:
    existing = connection.execute(
        f"SELECT * FROM {table} WHERE {parent_column}=? AND revision_number=?",
        (parent_id, revision),
    ).fetchone()
    if existing is not None:
        actual = tuple(existing[column] for column in columns)
        if actual != values or str(existing["id"]) != snapshot_id:
            raise RuntimeError(
                f"immutable {table} revision collision for {parent_id} v{revision}"
            )
        return snapshot_id

    placeholders = ",".join("?" for _ in range(len(columns) + 1))
    connection.execute(
        f"INSERT INTO {table}(id,{','.join(columns)}) VALUES({placeholders})",
        (snapshot_id, *values),
    )
    return snapshot_id


def snapshot_entry(connection: sqlite3.Connection, entry_id: str) -> str:
    """Append the current Entry revision inside the caller transaction."""

    row = connection.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone()
    if row is None:
        raise RuntimeError(f"cannot snapshot missing entry {entry_id}")
    revision = int(row["revision"])
    snapshot_id = _version_id("entry", entry_id, revision)
    content = canonical_entry_content(str(row["content_json"]))
    columns = (
        "entry_id",
        "revision_number",
        "legacy_id",
        "workspace_id",
        "kind",
        "title",
        "content_json",
        "content_hash",
        "deleted_at",
        "created_at",
    )
    values = (
        entry_id,
        revision,
        row["legacy_id"],
        row["workspace_id"],
        str(row["kind"]),
        str(row["title"]),
        content,
        content_sha256(content),
        row["deleted_at"],
        str(row["updated_at"]),
    )
    return _insert_verified_snapshot(
        connection,
        table="entry_versions",
        parent_column="entry_id",
        parent_id=entry_id,
        revision=revision,
        columns=columns,
        values=values,
        snapshot_id=snapshot_id,
    )


def snapshot_book_page(connection: sqlite3.Connection, page_id: str) -> str:
    """Append the current BookPage revision inside the caller transaction."""

    row = connection.execute("SELECT * FROM book_pages WHERE id=?", (page_id,)).fetchone()
    if row is None:
        raise RuntimeError(f"cannot snapshot missing book page {page_id}")
    revision = int(row["revision"])
    snapshot_id = _version_id("book_page", page_id, revision)
    content = book_page_source_text(connection, page_id)
    columns = (
        "page_id",
        "revision_number",
        "book_id",
        "chapter_id",
        "title",
        "position",
        "status",
        "source_drift_count",
        "content",
        "content_hash",
        "deleted_at",
        "created_at",
    )
    values = (
        page_id,
        revision,
        str(row["book_id"]),
        str(row["chapter_id"]),
        str(row["title"]),
        int(row["position"]),
        str(row["status"]),
        int(row["source_drift_count"]),
        content,
        content_sha256(content),
        row["deleted_at"],
        str(row["updated_at"]),
    )
    return _insert_verified_snapshot(
        connection,
        table="book_page_versions",
        parent_column="page_id",
        parent_id=page_id,
        revision=revision,
        columns=columns,
        values=values,
        snapshot_id=snapshot_id,
    )


def snapshot_notebook_record(connection: sqlite3.Connection, record_id: str) -> str:
    """Append the current notebook-record revision inside the caller transaction."""

    row = connection.execute(
        "SELECT * FROM notebook_records WHERE id=?", (record_id,)
    ).fetchone()
    if row is None:
        raise RuntimeError(f"cannot snapshot missing notebook record {record_id}")
    revision = int(row["revision"])
    snapshot_id = _version_id("notebook_record", record_id, revision)
    columns = (
        "record_id",
        "revision_number",
        "title",
        "content",
        "asset_refs_json",
        "content_hash",
        "deleted_at",
        "created_at",
    )
    values = (
        record_id,
        revision,
        str(row["title"]),
        str(row["content"]),
        str(row["asset_refs_json"]),
        content_sha256(str(row["content"])),
        row["deleted_at"],
        str(row["updated_at"]),
    )
    return _insert_verified_snapshot(
        connection,
        table="notebook_record_versions",
        parent_column="record_id",
        parent_id=record_id,
        revision=revision,
        columns=columns,
        values=values,
        snapshot_id=snapshot_id,
    )


def snapshot_question(connection: sqlite3.Connection, question_id: str) -> str:
    """Append the current question revision inside the caller transaction."""

    row = connection.execute("SELECT * FROM questions WHERE id=?", (question_id,)).fetchone()
    if row is None:
        raise RuntimeError(f"cannot snapshot missing question {question_id}")
    revision = int(row["revision"])
    snapshot_id = _version_id("question", question_id, revision)
    source_text = question_source_text(
        str(row["prompt"]),
        str(row["answer"]),
        str(row["reference_answer"]),
        str(row["explanation"]),
    )
    columns = (
        "question_id",
        "revision_number",
        "prompt",
        "answer",
        "reference_answer",
        "explanation",
        "favorite",
        "wrong",
        "review_at",
        "mastery_path_id",
        "interval_days",
        "correct_streak",
        "attempt_count",
        "last_answered_at",
        "last_outcome",
        "asset_refs_json",
        "content_hash",
        "deleted_at",
        "created_at",
    )
    values = (
        question_id,
        revision,
        str(row["prompt"]),
        str(row["answer"]),
        str(row["reference_answer"]),
        str(row["explanation"]),
        int(row["favorite"]),
        int(row["wrong"]),
        row["review_at"],
        row["mastery_path_id"],
        int(row["interval_days"]),
        int(row["correct_streak"]),
        int(row["attempt_count"]),
        row["last_answered_at"],
        row["last_outcome"],
        str(row["asset_refs_json"]),
        content_sha256(source_text),
        row["deleted_at"],
        str(row["updated_at"]),
    )
    return _insert_verified_snapshot(
        connection,
        table="question_versions",
        parent_column="question_id",
        parent_id=question_id,
        revision=revision,
        columns=columns,
        values=values,
        snapshot_id=snapshot_id,
    )
