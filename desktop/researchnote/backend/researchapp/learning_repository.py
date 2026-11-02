"""Persistent learning-space repository operations.

This mixin sits before ``ProductRepositoryMixin`` in ``Repository``'s MRO so
the v5 learning model can replace the early vertical-slice implementation
without coupling it to knowledge indexing or book compilation.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import sqlite3
from typing import Any
from uuid import UUID, uuid4, uuid5

from .asset_versions import snapshot_question
from .errors import Conflict, NotFound, ValidationFailure
from .learning import grade_answer, normalize_utc_iso, schedule_review


MASTERY_STEPS = (
    "diagnosis", "explanation", "feynman_check", "practice",
    "error_diagnosis", "review", "completed",
)
LEARNING_DEFAULT_NAMESPACE = UUID("3a3f04d3-d5cb-5efe-b237-90137978d317")


def _id() -> str:
    return str(uuid4())


def _default_id(kind: str, slug: str) -> str:
    return str(uuid5(LEARNING_DEFAULT_NAMESPACE, f"{kind}:{slug}"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _assert_revision(row: sqlite3.Row, expected_revision: int) -> None:
    if expected_revision != -1 and int(row["revision"]) != expected_revision:
        raise Conflict("stale_revision")


def _normalize_source_anchors(anchors: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for raw in anchors or []:
        if not isinstance(raw, dict):
            raise ValidationFailure("source anchors must be objects")
        source_id = raw.get("sourceId", raw.get("source_id"))
        version_id = raw.get("sourceVersionId", raw.get("source_version_id"))
        quote_hash = str(raw.get("quoteHash", raw.get("quote_hash", ""))).lower()
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValidationFailure("source anchor sourceId is required")
        if not isinstance(version_id, str) or not version_id.strip():
            raise ValidationFailure("source anchor sourceVersionId is required")
        if not re.fullmatch(r"[0-9a-f]{64}", quote_hash):
            raise ValidationFailure("source anchor quoteHash must be SHA-256")
        value: dict[str, Any] = {
            "sourceId": source_id.strip(),
            "sourceVersionId": version_id.strip(),
            "quoteHash": quote_hash,
        }
        for camel, snake in (
            ("page", "page"),
            ("chunkId", "chunk_id"),
            ("startOffset", "start_offset"),
            ("endOffset", "end_offset"),
        ):
            candidate = raw.get(camel, raw.get(snake))
            if candidate is not None:
                value[camel] = candidate
        if "page" in value and (not isinstance(value["page"], int) or value["page"] < 1):
            raise ValidationFailure("source anchor page must be a positive integer")
        for field in ("startOffset", "endOffset"):
            if field in value and (not isinstance(value[field], int) or value[field] < 0):
                raise ValidationFailure(f"source anchor {field} must be a non-negative integer")
        if value.get("endOffset") is not None and value.get("startOffset") is not None:
            if value["endOffset"] < value["startOffset"]:
                raise ValidationFailure("source anchor offsets are reversed")
        if "chunkId" in value and (not isinstance(value["chunkId"], str) or not value["chunkId"].strip()):
            raise ValidationFailure("source anchor chunkId must be a non-empty string")
        normalized.append(value)
    return normalized


class LearningRepositoryMixin:
    database: Any

    # ---- Defaults and immutable configuration history -----------------
    def ensure_learning_defaults(self) -> None:
        now = _now()
        personas = (
            (
                _default_id("persona", "rigorous"),
                "严谨审稿人",
                "优先检查证据、边界与可复现性",
                "区分事实、推断与未知；发现证据不足时明确指出。",
                1,
            ),
            (
                _default_id("persona", "writing"),
                "学术写作助手",
                "保持原意并改进结构与表达",
                "所有正文修改必须先形成可审阅 Proposal，不直接覆盖原文。",
                0,
            ),
        )
        skills = (
            (
                _default_id("skill", "literature"),
                "文献阅读 SOP",
                "记录问题、证据、方法与局限",
                "问题 → 证据锚点 → 方法 → 局限 → 后续验证",
                "1.0.0",
                1,
            ),
            (
                _default_id("skill", "experiment"),
                "实验复盘 SOP",
                "从条件、观察、异常到下一步",
                "实验条件 → 观察 → 异常 → 假设 → 下一步",
                "1.0.0",
                1,
            ),
        )
        legacy_persona_ids = {
            "persona-rigorous": personas[0][0],
            "persona-writing": personas[1][0],
        }
        legacy_skill_ids = {
            "skill-literature": skills[0][0],
            "skill-experiment": skills[1][0],
        }
        with self.database.transaction() as connection:
            for legacy_id, identifier in legacy_persona_ids.items():
                exists = connection.execute("SELECT 1 FROM personas WHERE id=?", (identifier,)).fetchone()
                if exists is None:
                    connection.execute("UPDATE personas SET id=? WHERE id=?", (identifier, legacy_id))
            for legacy_id, identifier in legacy_skill_ids.items():
                exists = connection.execute("SELECT 1 FROM research_skills WHERE id=?", (identifier,)).fetchone()
                if exists is None:
                    connection.execute("UPDATE research_skills SET id=? WHERE id=?", (identifier, legacy_id))
            connection.executemany(
                """INSERT OR IGNORE INTO personas(
                       id,name,description,instructions,active,revision,created_at,updated_at
                   ) VALUES(?,?,?,?,?,1,?,?)""",
                [(*row, now, now) for row in personas],
            )
            if connection.execute(
                "SELECT 1 FROM personas WHERE active=1 AND deleted_at IS NULL"
            ).fetchone() is None:
                connection.execute(
                    "UPDATE personas SET active=1,updated_at=? WHERE id=? AND deleted_at IS NULL",
                    (now, personas[0][0]),
                )
            connection.executemany(
                """INSERT OR IGNORE INTO research_skills(
                       id,name,description,content,version,enabled,revision,created_at,updated_at
                   ) VALUES(?,?,?,?,?,?,1,?,?)""",
                [(*row, now, now) for row in skills],
            )
            for row in connection.execute("SELECT * FROM personas").fetchall():
                if connection.execute(
                    "SELECT 1 FROM persona_versions WHERE persona_id=? LIMIT 1", (row["id"],)
                ).fetchone() is None:
                    connection.execute(
                        """INSERT INTO persona_versions(
                               id,persona_id,revision_number,name,description,instructions,created_at
                           ) VALUES(?,?,?,?,?,?,?)""",
                        (
                            _id(), row["id"], row["revision"], row["name"], row["description"],
                            row["instructions"], row["created_at"],
                        ),
                    )
            for row in connection.execute("SELECT * FROM research_skills").fetchall():
                if connection.execute(
                    "SELECT 1 FROM research_skill_versions WHERE skill_id=? LIMIT 1", (row["id"],)
                ).fetchone() is None:
                    connection.execute(
                        """INSERT INTO research_skill_versions(
                               id,skill_id,revision_number,name,description,content,version,created_at
                           ) VALUES(?,?,?,?,?,?,?,?)""",
                        (
                            _id(), row["id"], row["revision"], row["name"], row["description"],
                            row["content"], row["version"], row["created_at"],
                        ),
                    )

    # ---- Research Q&A history -----------------------------------------
    @staticmethod
    def _qa_session_record(row: sqlite3.Row, message_count: int) -> dict[str, Any]:
        return {
            "id": row["id"], "title": row["title"], "messageCount": int(message_count),
            "revision": row["revision"], "createdAt": row["created_at"],
            "updatedAt": row["updated_at"], "deletedAt": row["deleted_at"],
        }

    def get_research_qa_session(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM research_qa_sessions WHERE id=?", (identifier,)
            ).fetchone()
            if row is None or (row["deleted_at"] is not None and not include_deleted):
                raise NotFound("research Q&A session not found")
            count = connection.execute(
                "SELECT COUNT(*) FROM research_qa_messages WHERE session_id=? AND deleted_at IS NULL",
                (identifier,),
            ).fetchone()[0]
        return self._qa_session_record(row, count)

    def list_research_qa_sessions(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        where = "" if include_deleted else "WHERE deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""SELECT s.*,
                            (SELECT COUNT(*) FROM research_qa_messages m
                             WHERE m.session_id=s.id AND m.deleted_at IS NULL) AS message_count
                     FROM research_qa_sessions s {where}
                     ORDER BY (s.deleted_at IS NOT NULL),s.updated_at DESC,s.id"""
            ).fetchall()
        return [self._qa_session_record(row, row["message_count"]) for row in rows]

    def create_research_qa_session(self, title: str) -> dict[str, Any]:
        if not title.strip():
            raise ValidationFailure("research Q&A session title is required")
        identifier, now = _id(), _now()
        with self.database.transaction() as connection:
            connection.execute(
                "INSERT INTO research_qa_sessions(id,title,created_at,updated_at) VALUES(?,?,?,?)",
                (identifier, title.strip(), now, now),
            )
            self._audit(connection, "create", "research_qa_session", identifier)
        return self.get_research_qa_session(identifier)

    def update_research_qa_session(
        self, identifier: str, expected_revision: int, *, title: str
    ) -> dict[str, Any]:
        if not title.strip():
            raise ValidationFailure("research Q&A session title is required")
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM research_qa_sessions WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("research Q&A session not found")
            _assert_revision(row, expected_revision)
            connection.execute(
                "UPDATE research_qa_sessions SET title=?,revision=revision+1,updated_at=? WHERE id=?",
                (title.strip(), _now(), identifier),
            )
            self._audit(connection, "update", "research_qa_session", identifier)
        return self.get_research_qa_session(identifier)

    def delete_research_qa_session(self, identifier: str, expected_revision: int) -> None:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM research_qa_sessions WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("research Q&A session not found")
            _assert_revision(row, expected_revision)
            now = _now()
            connection.execute(
                """UPDATE research_qa_sessions
                   SET deleted_at=?,revision=revision+1,updated_at=? WHERE id=?""",
                (now, now, identifier),
            )
            self._audit(connection, "soft_delete", "research_qa_session", identifier)

    def restore_research_qa_session(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM research_qa_sessions WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("deleted research Q&A session not found")
            _assert_revision(row, expected_revision)
            connection.execute(
                """UPDATE research_qa_sessions
                   SET deleted_at=NULL,revision=revision+1,updated_at=? WHERE id=?""",
                (_now(), identifier),
            )
            self._audit(connection, "restore", "research_qa_session", identifier)
        return self.get_research_qa_session(identifier)

    @staticmethod
    def _qa_message_record(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"], "sessionId": row["session_id"], "role": row["role"],
            "content": row["content"], "sourceAnchors": json.loads(row["source_anchors_json"]),
            "revision": row["revision"], "createdAt": row["created_at"],
            "updatedAt": row["updated_at"], "deletedAt": row["deleted_at"],
        }

    def list_research_qa_messages(
        self, session_id: str, *, include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        self.get_research_qa_session(session_id, include_deleted=include_deleted)
        where = "" if include_deleted else "AND deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT * FROM research_qa_messages
                   WHERE session_id=? """ + where + " ORDER BY (deleted_at IS NOT NULL),created_at,id",
                (session_id,),
            ).fetchall()
        return [self._qa_message_record(row) for row in rows]

    def create_research_qa_message(
        self,
        session_id: str,
        expected_session_revision: int,
        *,
        role: str,
        content: str,
        source_anchors: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        # Public local entry deliberately excludes "assistant".  Assistant
        # messages may only be written by a future durable provider job.
        if role not in {"user", "note"}:
            raise ValidationFailure("local research Q&A message role must be user or note")
        if not content.strip():
            raise ValidationFailure("research Q&A message content is required")
        identifier, now = _id(), _now()
        with self.database.transaction() as connection:
            session = connection.execute(
                "SELECT * FROM research_qa_sessions WHERE id=? AND deleted_at IS NULL", (session_id,)
            ).fetchone()
            if session is None:
                raise NotFound("research Q&A session not found")
            _assert_revision(session, expected_session_revision)
            anchors = self.canonicalize_source_anchors(source_anchors or [])
            connection.execute(
                """INSERT INTO research_qa_messages(
                       id,session_id,role,content,source_anchors_json,created_at,updated_at
                   ) VALUES(?,?,?,?,?,?,?)""",
                (identifier, session_id, role, content.strip(), _json(anchors), now, now),
            )
            connection.execute(
                "UPDATE research_qa_sessions SET revision=revision+1,updated_at=? WHERE id=?",
                (now, session_id),
            )
            self._audit(connection, "create", "research_qa_message", identifier)
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM research_qa_messages WHERE id=?", (identifier,)
            ).fetchone()
        assert row is not None
        return self._qa_message_record(row)

    def update_research_qa_message(
        self,
        session_id: str,
        message_id: str,
        expected_revision: int,
        *,
        content: str,
        source_anchors: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if not content.strip():
            raise ValidationFailure("research Q&A message content is required")
        with self.database.transaction() as connection:
            row = connection.execute(
                """SELECT * FROM research_qa_messages
                   WHERE id=? AND session_id=? AND deleted_at IS NULL""",
                (message_id, session_id),
            ).fetchone()
            if row is None:
                raise NotFound("research Q&A message not found")
            _assert_revision(row, expected_revision)
            anchors = self.canonicalize_source_anchors(source_anchors or [])
            now = _now()
            connection.execute(
                """UPDATE research_qa_messages SET content=?,source_anchors_json=?,
                       revision=revision+1,updated_at=? WHERE id=?""",
                (content.strip(), _json(anchors), now, message_id),
            )
            connection.execute(
                "UPDATE research_qa_sessions SET revision=revision+1,updated_at=? WHERE id=?",
                (now, session_id),
            )
            self._audit(connection, "update", "research_qa_message", message_id)
        with self.database.connect() as connection:
            updated = connection.execute(
                "SELECT * FROM research_qa_messages WHERE id=?", (message_id,)
            ).fetchone()
        assert updated is not None
        return self._qa_message_record(updated)

    def delete_research_qa_message(
        self, session_id: str, message_id: str, expected_revision: int
    ) -> None:
        with self.database.transaction() as connection:
            row = connection.execute(
                """SELECT * FROM research_qa_messages
                   WHERE id=? AND session_id=? AND deleted_at IS NULL""",
                (message_id, session_id),
            ).fetchone()
            if row is None:
                raise NotFound("research Q&A message not found")
            _assert_revision(row, expected_revision)
            now = _now()
            connection.execute(
                """UPDATE research_qa_messages SET deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, message_id),
            )
            connection.execute(
                "UPDATE research_qa_sessions SET revision=revision+1,updated_at=? WHERE id=?",
                (now, session_id),
            )
            self._audit(connection, "soft_delete", "research_qa_message", message_id)

    def restore_research_qa_message(
        self, session_id: str, message_id: str, expected_revision: int
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            session = connection.execute(
                "SELECT 1 FROM research_qa_sessions WHERE id=? AND deleted_at IS NULL", (session_id,)
            ).fetchone()
            if session is None:
                raise NotFound("research Q&A session not found")
            row = connection.execute(
                """SELECT * FROM research_qa_messages
                   WHERE id=? AND session_id=? AND deleted_at IS NOT NULL""",
                (message_id, session_id),
            ).fetchone()
            if row is None:
                raise NotFound("deleted research Q&A message not found")
            _assert_revision(row, expected_revision)
            now = _now()
            connection.execute(
                """UPDATE research_qa_messages SET deleted_at=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, message_id),
            )
            connection.execute(
                "UPDATE research_qa_sessions SET revision=revision+1,updated_at=? WHERE id=?",
                (now, session_id),
            )
            self._audit(connection, "restore", "research_qa_message", message_id)
        with self.database.connect() as connection:
            restored = connection.execute(
                "SELECT * FROM research_qa_messages WHERE id=?", (message_id,)
            ).fetchone()
        assert restored is not None
        return self._qa_message_record(restored)

    # ---- Question bank and spaced review -------------------------------
    def _touch_mastery_paths(self, connection: sqlite3.Connection, *identifiers: str | None) -> None:
        now = _now()
        for identifier in {value for value in identifiers if value}:
            connection.execute(
                """UPDATE mastery_paths SET revision=revision+1,updated_at=?
                   WHERE id=? AND deleted_at IS NULL""",
                (now, identifier),
            )

    def create_question(
        self,
        prompt: str,
        *,
        assets: list[dict[str, Any]] | None = None,
        answer: str = "",
        reference_answer: str = "",
        explanation: str = "",
        review_at: str | None = None,
        mastery_path_id: str | None = None,
    ) -> dict[str, Any]:
        if not prompt.strip():
            raise ValidationFailure("question prompt is required")
        normalized_review = normalize_utc_iso(review_at) if review_at else None
        identifier, now = _id(), _now()
        with self.database.transaction() as connection:
            if mastery_path_id and connection.execute(
                "SELECT 1 FROM mastery_paths WHERE id=? AND deleted_at IS NULL", (mastery_path_id,)
            ).fetchone() is None:
                raise NotFound("mastery path not found")
            canonical_assets = self.canonicalize_asset_refs(assets or [])
            connection.execute(
                """INSERT INTO questions(
                       id,prompt,answer,reference_answer,explanation,review_at,mastery_path_id,
                       asset_refs_json,created_at,updated_at
                   ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    identifier, prompt.strip(), answer, reference_answer, explanation,
                    normalized_review, mastery_path_id, _json(canonical_assets), now, now,
                ),
            )
            snapshot_question(connection, identifier)
            self._touch_mastery_paths(connection, mastery_path_id)
            self._audit(connection, "create", "question", identifier)
        return self.get_question(identifier)

    def _question_record(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        record = dict(row)
        return {
            "id": record["id"], "prompt": record["prompt"], "answer": record["answer"] or None,
            "referenceAnswer": record["reference_answer"] or None,
            "explanation": record["explanation"] or None, "favorite": bool(record["favorite"]),
            "wrong": bool(record["wrong"]), "reviewAt": record["review_at"],
            "masteryPathId": record["mastery_path_id"],
            "intervalDays": int(record["interval_days"]),
            "correctStreak": int(record["correct_streak"]),
            "attemptCount": int(record["attempt_count"]),
            "lastAnsweredAt": record["last_answered_at"], "lastOutcome": record["last_outcome"],
            "assets": json.loads(record["asset_refs_json"]), "revision": record["revision"],
            "createdAt": record["created_at"], "updatedAt": record["updated_at"],
            "deletedAt": record["deleted_at"],
            "workspaceIds": self.workspace_ids_for_asset(
                "question",
                str(record["id"]),
            ),
        }

    def get_question(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM questions WHERE id=?", (identifier,)).fetchone()
        if row is None or (row["deleted_at"] is not None and not include_deleted):
            raise NotFound("question not found")
        return self._question_record(row)

    def list_questions(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        where = "" if include_deleted else "WHERE deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""SELECT * FROM questions {where}
                    ORDER BY (deleted_at IS NOT NULL),
                             (attempt_count=0) DESC,
                             (review_at IS NOT NULL AND review_at<=?) DESC,
                             review_at,updated_at DESC,id""",
                (_now(),),
            ).fetchall()
        return [self._question_record(row) for row in rows]

    def update_question(
        self, identifier: str, expected_revision: int, changes: dict[str, Any]
    ) -> dict[str, Any]:
        allowed = {
            "answer", "reference_answer", "explanation", "favorite", "wrong", "review_at",
            "mastery_path_id",
        }
        if not changes:
            raise ValidationFailure("at least one question field is required")
        if any(field not in allowed for field in changes):
            raise ValidationFailure("unsupported question field")
        with self.database.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM questions WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if current is None:
                raise NotFound("question not found")
            _assert_revision(current, expected_revision)

            def text_value(field: str) -> str:
                value = current[field] if field not in changes else changes[field]
                return "" if value is None else str(value)

            mastery_path_id = (
                current["mastery_path_id"]
                if "mastery_path_id" not in changes
                else changes["mastery_path_id"]
            )
            if mastery_path_id and connection.execute(
                "SELECT 1 FROM mastery_paths WHERE id=? AND deleted_at IS NULL", (mastery_path_id,)
            ).fetchone() is None:
                raise NotFound("mastery path not found")
            review_at = current["review_at"] if "review_at" not in changes else changes["review_at"]
            if review_at:
                review_at = normalize_utc_iso(str(review_at))
            now = _now()
            connection.execute(
                """UPDATE questions
                   SET answer=?,reference_answer=?,explanation=?,favorite=?,wrong=?,review_at=?,
                       mastery_path_id=?,revision=revision+1,updated_at=? WHERE id=?""",
                (
                    text_value("answer"), text_value("reference_answer"), text_value("explanation"),
                    int(bool(changes.get("favorite", current["favorite"]))),
                    int(bool(changes.get("wrong", current["wrong"]))), review_at, mastery_path_id,
                    now, identifier,
                ),
            )
            snapshot_question(connection, identifier)
            self._touch_mastery_paths(connection, current["mastery_path_id"], mastery_path_id)
            self._audit(connection, "update", "question", identifier, {"fields": sorted(changes)})
        return self.get_question(identifier)

    @staticmethod
    def _question_attempt_record(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"], "questionId": row["question_id"], "answer": row["answer"],
            "outcome": row["outcome"], "score": row["score"],
            "gradingMethod": row["grading_method"],
            "gradingExplanation": row["grading_explanation"],
            "matchedTokens": row["matched_tokens"], "referenceTokens": row["reference_tokens"],
            "createdAt": row["created_at"],
        }

    def list_question_attempts(self, question_id: str) -> list[dict[str, Any]]:
        self.get_question(question_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM question_attempts WHERE question_id=? ORDER BY created_at DESC,id DESC",
                (question_id,),
            ).fetchall()
        return [self._question_attempt_record(row) for row in rows]

    def submit_question_attempt(
        self, question_id: str, expected_revision: int, answer: str
    ) -> dict[str, Any]:
        if not answer.strip():
            raise ValidationFailure("question answer is required")
        attempt_id, now = _id(), _now()
        with self.database.transaction() as connection:
            question = connection.execute(
                "SELECT * FROM questions WHERE id=? AND deleted_at IS NULL", (question_id,)
            ).fetchone()
            if question is None:
                raise NotFound("question not found")
            _assert_revision(question, expected_revision)
            grade = grade_answer(answer, question["reference_answer"])
            interval_days = int(question["interval_days"])
            streak = int(question["correct_streak"])
            review_at = question["review_at"]
            wrong = int(question["wrong"])
            if grade.outcome in {"correct", "incorrect"}:
                schedule = schedule_review(
                    previous_interval_days=interval_days,
                    previous_correct_streak=streak,
                    correct=grade.outcome == "correct",
                    now=datetime.now(timezone.utc),
                )
                interval_days, streak, review_at = (
                    schedule.interval_days, schedule.correct_streak, schedule.review_at,
                )
                wrong = int(grade.outcome == "incorrect")
            connection.execute(
                """INSERT INTO question_attempts(
                       id,question_id,answer,outcome,score,grading_method,grading_explanation,
                       matched_tokens,reference_tokens,created_at
                   ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    attempt_id, question_id, answer.strip(), grade.outcome, grade.score, grade.method,
                    grade.explanation, grade.matched_tokens, grade.reference_tokens, now,
                ),
            )
            connection.execute(
                """UPDATE questions SET answer=?,wrong=?,review_at=?,interval_days=?,correct_streak=?,
                       attempt_count=attempt_count+1,last_answered_at=?,last_outcome=?,
                       revision=revision+1,updated_at=? WHERE id=?""",
                (
                    answer.strip(), wrong, review_at, interval_days, streak, now, grade.outcome,
                    now, question_id,
                ),
            )
            snapshot_question(connection, question_id)
            self._touch_mastery_paths(connection, question["mastery_path_id"])
            self._audit(
                connection, "attempt", "question", question_id,
                {"attempt_id": attempt_id, "grading_method": grade.method, "outcome": grade.outcome},
            )
        with self.database.connect() as connection:
            attempt = connection.execute(
                "SELECT * FROM question_attempts WHERE id=?", (attempt_id,)
            ).fetchone()
        assert attempt is not None
        return {"question": self.get_question(question_id), "attempt": self._question_attempt_record(attempt)}

    def delete_question(self, identifier: str, expected_revision: int) -> None:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM questions WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("question not found")
            _assert_revision(row, expected_revision)
            now = _now()
            connection.execute(
                "UPDATE questions SET deleted_at=?,revision=revision+1,updated_at=? WHERE id=?",
                (now, now, identifier),
            )
            snapshot_question(connection, identifier)
            self._touch_mastery_paths(connection, row["mastery_path_id"])
            self._audit(connection, "soft_delete", "question", identifier)

    def restore_question(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM questions WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("deleted question not found")
            _assert_revision(row, expected_revision)
            now = _now()
            connection.execute(
                "UPDATE questions SET deleted_at=NULL,revision=revision+1,updated_at=? WHERE id=?",
                (now, identifier),
            )
            snapshot_question(connection, identifier)
            self._touch_mastery_paths(connection, row["mastery_path_id"])
            self._audit(connection, "restore", "question", identifier)
        return self.get_question(identifier)

    # ---- Mastery paths and real priorities -----------------------------
    def create_mastery_path(self, title: str, *, step: str = "diagnosis", **_legacy: Any) -> dict[str, Any]:
        if not title.strip() or step not in MASTERY_STEPS:
            raise ValidationFailure("invalid mastery path")
        path_id, goal_id, now = _id(), _id(), _now()
        with self.database.transaction() as connection:
            connection.execute(
                """INSERT INTO mastery_paths(id,title,step,progress,created_at,updated_at)
                   VALUES(?,?,?,0,?,?)""",
                (path_id, title.strip(), step, now, now),
            )
            connection.execute(
                """INSERT INTO mastery_goals(
                       id,mastery_path_id,title,position,created_at,updated_at
                   ) VALUES(?,?,?,0,?,?)""",
                (goal_id, path_id, title.strip(), now, now),
            )
            self._audit(connection, "create", "mastery_path", path_id)
        return self.get_mastery_path(path_id)

    def _mastery_record(self, row: sqlite3.Row, connection: sqlite3.Connection) -> dict[str, Any]:
        path_id = row["id"]
        unanswered = connection.execute(
            """SELECT id,prompt FROM questions
               WHERE mastery_path_id=? AND deleted_at IS NULL AND attempt_count=0
               ORDER BY created_at,id""",
            (path_id,),
        ).fetchall()
        now = _now()
        due = connection.execute(
            """SELECT id,prompt,review_at FROM questions
               WHERE mastery_path_id=? AND deleted_at IS NULL AND attempt_count>0
                 AND review_at IS NOT NULL AND review_at<=?
               ORDER BY review_at,id""",
            (path_id, now),
        ).fetchall()
        goals = connection.execute(
            """SELECT * FROM mastery_goals
               WHERE mastery_path_id=? AND deleted_at IS NULL ORDER BY position,id""",
            (path_id,),
        ).fetchall()
        mastered = sum(1 for goal in goals if goal["mastered"])
        if unanswered:
            next_action = {
                "kind": "unanswered_question", "id": unanswered[0]["id"],
                "title": unanswered[0]["prompt"],
            }
        elif due:
            next_action = {
                "kind": "due_review", "id": due[0]["id"], "title": due[0]["prompt"],
                "dueAt": due[0]["review_at"],
            }
        else:
            next_goal = next((goal for goal in goals if not goal["mastered"]), None)
            next_action = (
                {"kind": "unmastered_goal", "id": next_goal["id"], "title": next_goal["title"]}
                if next_goal is not None
                else {"kind": "completed", "title": "全部目标已掌握"}
            )
        # Path progress represents the explicit seven-stage workflow. Goal
        # mastery is reported separately so neither metric fabricates the
        # other, and ``completed`` is always the terminal 100% state.
        progress = MASTERY_STEPS.index(row["step"]) / (len(MASTERY_STEPS) - 1)
        return {
            "id": path_id, "title": row["title"], "step": row["step"], "progress": progress,
            "dueReviewCount": len(due), "unansweredCount": len(unanswered),
            "goalCount": len(goals), "masteredGoalCount": mastered, "nextAction": next_action,
            "revision": row["revision"], "createdAt": row["created_at"],
            "updatedAt": row["updated_at"], "deletedAt": row["deleted_at"],
        }

    def get_mastery_path(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM mastery_paths WHERE id=?", (identifier,)
            ).fetchone()
            if row is None or (row["deleted_at"] is not None and not include_deleted):
                raise NotFound("mastery path not found")
            return self._mastery_record(row, connection)

    def list_mastery_paths(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        where = "" if include_deleted else "WHERE deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""SELECT * FROM mastery_paths {where}
                    ORDER BY (deleted_at IS NOT NULL),updated_at DESC,id"""
            ).fetchall()
            records = [self._mastery_record(row, connection) for row in rows]
        rank = {"unanswered_question": 0, "due_review": 1, "unmastered_goal": 2, "completed": 3}
        return sorted(
            records,
            key=lambda item: (
                rank[item["nextAction"]["kind"]],
                item["nextAction"].get("dueAt", ""),
                item["updatedAt"],
                item["id"],
            ),
        )

    def update_mastery_path(
        self, identifier: str, expected_revision: int, changes: dict[str, Any]
    ) -> dict[str, Any]:
        allowed = {"title", "step"}
        if not changes:
            raise ValidationFailure("at least one mastery path field is required")
        if any(field not in allowed for field in changes):
            raise ValidationFailure("mastery counts and progress are derived from questions and goals")
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM mastery_paths WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("mastery path not found")
            _assert_revision(row, expected_revision)
            title = str(changes.get("title", row["title"])).strip()
            step = changes.get("step", row["step"])
            if not title or step not in MASTERY_STEPS:
                raise ValidationFailure("invalid mastery path")
            connection.execute(
                """UPDATE mastery_paths SET title=?,step=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (title, step, _now(), identifier),
            )
            self._audit(connection, "update", "mastery_path", identifier, {"fields": sorted(changes)})
        return self.get_mastery_path(identifier)

    def delete_mastery_path(self, identifier: str, expected_revision: int) -> None:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM mastery_paths WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("mastery path not found")
            _assert_revision(row, expected_revision)
            now = _now()
            connection.execute(
                """UPDATE mastery_paths SET deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, identifier),
            )
            self._audit(connection, "soft_delete", "mastery_path", identifier)

    def restore_mastery_path(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM mastery_paths WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("deleted mastery path not found")
            _assert_revision(row, expected_revision)
            connection.execute(
                """UPDATE mastery_paths SET deleted_at=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (_now(), identifier),
            )
            self._audit(connection, "restore", "mastery_path", identifier)
        return self.get_mastery_path(identifier)

    @staticmethod
    def _mastery_goal_record(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"], "masteryPathId": row["mastery_path_id"], "title": row["title"],
            "position": row["position"], "mastered": bool(row["mastered"]),
            "revision": row["revision"], "createdAt": row["created_at"],
            "updatedAt": row["updated_at"], "deletedAt": row["deleted_at"],
        }

    def list_mastery_goals(
        self, path_id: str, *, include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        self.get_mastery_path(path_id, include_deleted=include_deleted)
        where = "" if include_deleted else "AND deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM mastery_goals WHERE mastery_path_id=? " + where
                + " ORDER BY (deleted_at IS NOT NULL),position,id",
                (path_id,),
            ).fetchall()
        return [self._mastery_goal_record(row) for row in rows]

    def create_mastery_goal(
        self, path_id: str, expected_path_revision: int, title: str
    ) -> dict[str, Any]:
        if not title.strip():
            raise ValidationFailure("mastery goal title is required")
        identifier, now = _id(), _now()
        with self.database.transaction() as connection:
            path = connection.execute(
                "SELECT * FROM mastery_paths WHERE id=? AND deleted_at IS NULL", (path_id,)
            ).fetchone()
            if path is None:
                raise NotFound("mastery path not found")
            _assert_revision(path, expected_path_revision)
            position = connection.execute(
                "SELECT COALESCE(MAX(position),-1)+1 FROM mastery_goals WHERE mastery_path_id=?",
                (path_id,),
            ).fetchone()[0]
            connection.execute(
                """INSERT INTO mastery_goals(
                       id,mastery_path_id,title,position,created_at,updated_at
                   ) VALUES(?,?,?,?,?,?)""",
                (identifier, path_id, title.strip(), position, now, now),
            )
            connection.execute(
                "UPDATE mastery_paths SET revision=revision+1,updated_at=? WHERE id=?", (now, path_id)
            )
            self._audit(connection, "create", "mastery_goal", identifier)
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM mastery_goals WHERE id=?", (identifier,)).fetchone()
        assert row is not None
        return self._mastery_goal_record(row)

    def update_mastery_goal(
        self, path_id: str, goal_id: str, expected_revision: int, changes: dict[str, Any]
    ) -> dict[str, Any]:
        if not changes or any(field not in {"title", "mastered"} for field in changes):
            raise ValidationFailure("invalid mastery goal update")
        with self.database.transaction() as connection:
            row = connection.execute(
                """SELECT * FROM mastery_goals
                   WHERE id=? AND mastery_path_id=? AND deleted_at IS NULL""",
                (goal_id, path_id),
            ).fetchone()
            if row is None:
                raise NotFound("mastery goal not found")
            _assert_revision(row, expected_revision)
            title = str(changes.get("title", row["title"])).strip()
            if not title:
                raise ValidationFailure("mastery goal title is required")
            mastered = int(bool(changes.get("mastered", row["mastered"])))
            now = _now()
            connection.execute(
                """UPDATE mastery_goals
                   SET title=?,mastered=?,revision=revision+1,updated_at=? WHERE id=?""",
                (title, mastered, now, goal_id),
            )
            connection.execute(
                "UPDATE mastery_paths SET revision=revision+1,updated_at=? WHERE id=?", (now, path_id)
            )
            self._audit(connection, "update", "mastery_goal", goal_id, {"fields": sorted(changes)})
        with self.database.connect() as connection:
            updated = connection.execute("SELECT * FROM mastery_goals WHERE id=?", (goal_id,)).fetchone()
        assert updated is not None
        return self._mastery_goal_record(updated)

    def delete_mastery_goal(self, path_id: str, goal_id: str, expected_revision: int) -> None:
        with self.database.transaction() as connection:
            row = connection.execute(
                """SELECT * FROM mastery_goals
                   WHERE id=? AND mastery_path_id=? AND deleted_at IS NULL""",
                (goal_id, path_id),
            ).fetchone()
            if row is None:
                raise NotFound("mastery goal not found")
            _assert_revision(row, expected_revision)
            now = _now()
            connection.execute(
                """UPDATE mastery_goals
                   SET deleted_at=?,revision=revision+1,updated_at=? WHERE id=?""",
                (now, now, goal_id),
            )
            connection.execute(
                "UPDATE mastery_paths SET revision=revision+1,updated_at=? WHERE id=?", (now, path_id)
            )
            self._audit(connection, "soft_delete", "mastery_goal", goal_id)

    def restore_mastery_goal(
        self, path_id: str, goal_id: str, expected_revision: int
    ) -> dict[str, Any]:
        with self.database.transaction() as connection:
            path = connection.execute(
                "SELECT 1 FROM mastery_paths WHERE id=? AND deleted_at IS NULL", (path_id,)
            ).fetchone()
            if path is None:
                raise NotFound("mastery path not found")
            row = connection.execute(
                """SELECT * FROM mastery_goals
                   WHERE id=? AND mastery_path_id=? AND deleted_at IS NOT NULL""",
                (goal_id, path_id),
            ).fetchone()
            if row is None:
                raise NotFound("deleted mastery goal not found")
            _assert_revision(row, expected_revision)
            now = _now()
            connection.execute(
                """UPDATE mastery_goals SET deleted_at=NULL,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, goal_id),
            )
            connection.execute(
                "UPDATE mastery_paths SET revision=revision+1,updated_at=? WHERE id=?", (now, path_id)
            )
            self._audit(connection, "restore", "mastery_goal", goal_id)
        with self.database.connect() as connection:
            restored = connection.execute("SELECT * FROM mastery_goals WHERE id=?", (goal_id,)).fetchone()
        assert restored is not None
        return self._mastery_goal_record(restored)

    # ---- Persona CRUD and immutable versions --------------------------
    @staticmethod
    def _persona_record(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"], "name": row["name"], "description": row["description"],
            "instructions": row["instructions"], "active": bool(row["active"]),
            "revision": row["revision"], "createdAt": row["created_at"],
            "updatedAt": row["updated_at"], "deletedAt": row["deleted_at"],
        }

    def get_persona(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM personas WHERE id=?", (identifier,)).fetchone()
        if row is None or (row["deleted_at"] is not None and not include_deleted):
            raise NotFound("persona not found")
        return self._persona_record(row)

    def list_personas(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        where = "" if include_deleted else "WHERE deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                f"SELECT * FROM personas {where} ORDER BY (deleted_at IS NOT NULL),active DESC,name,id"
            ).fetchall()
        return [self._persona_record(row) for row in rows]

    def create_persona(self, *, name: str, description: str = "", instructions: str = "") -> dict[str, Any]:
        if not name.strip():
            raise ValidationFailure("persona name is required")
        identifier, version_id, now = _id(), _id(), _now()
        with self.database.transaction() as connection:
            connection.execute(
                """INSERT INTO personas(
                       id,name,description,instructions,created_at,updated_at
                   ) VALUES(?,?,?,?,?,?)""",
                (identifier, name.strip(), description, instructions, now, now),
            )
            connection.execute(
                """INSERT INTO persona_versions(
                       id,persona_id,revision_number,name,description,instructions,created_at
                   ) VALUES(?,?,1,?,?,?,?)""",
                (version_id, identifier, name.strip(), description, instructions, now),
            )
            self._audit(connection, "create", "persona", identifier)
        return self.get_persona(identifier)

    def update_persona(
        self, identifier: str, expected_revision: int, changes: dict[str, Any]
    ) -> dict[str, Any]:
        if not changes or any(field not in {"name", "description", "instructions", "active"} for field in changes):
            raise ValidationFailure("invalid persona update")
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM personas WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("persona not found")
            _assert_revision(row, expected_revision)
            name = str(changes.get("name", row["name"])).strip()
            if not name:
                raise ValidationFailure("persona name is required")
            description = str(changes.get("description", row["description"]))
            instructions = str(changes.get("instructions", row["instructions"]))
            active = int(bool(changes.get("active", row["active"])))
            now = _now()
            if active:
                connection.execute(
                    """UPDATE personas SET active=0,revision=revision+1,updated_at=?
                       WHERE active=1 AND deleted_at IS NULL AND id<>?""",
                    (now, identifier),
                )
            new_revision = int(row["revision"]) + 1
            connection.execute(
                """UPDATE personas SET name=?,description=?,instructions=?,active=?,
                       revision=?,updated_at=? WHERE id=?""",
                (name, description, instructions, active, new_revision, now, identifier),
            )
            if any(field in changes for field in {"name", "description", "instructions"}):
                connection.execute(
                    """INSERT INTO persona_versions(
                           id,persona_id,revision_number,name,description,instructions,created_at
                       ) VALUES(?,?,?,?,?,?,?)""",
                    (_id(), identifier, new_revision, name, description, instructions, now),
                )
            self._audit(connection, "update", "persona", identifier, {"fields": sorted(changes)})
        return self.get_persona(identifier)

    def delete_persona(self, identifier: str, expected_revision: int) -> None:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM personas WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("persona not found")
            _assert_revision(row, expected_revision)
            now = _now()
            connection.execute(
                """UPDATE personas SET active=0,deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, identifier),
            )
            self._audit(connection, "soft_delete", "persona", identifier)

    def restore_persona(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM personas WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("deleted persona not found")
            _assert_revision(row, expected_revision)
            connection.execute(
                """UPDATE personas SET deleted_at=NULL,active=0,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (_now(), identifier),
            )
            self._audit(connection, "restore", "persona", identifier)
        return self.get_persona(identifier)

    def list_persona_versions(self, identifier: str) -> list[dict[str, Any]]:
        self.get_persona(identifier, include_deleted=True)
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM persona_versions WHERE persona_id=? ORDER BY revision_number DESC,id",
                (identifier,),
            ).fetchall()
        return [
            {
                "id": row["id"], "personaId": row["persona_id"],
                "revision": row["revision_number"], "name": row["name"],
                "description": row["description"], "instructions": row["instructions"],
                "createdAt": row["created_at"],
            }
            for row in rows
        ]

    # ---- Skill/SOP CRUD and immutable versions ------------------------
    @staticmethod
    def _skill_record(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"], "name": row["name"], "description": row["description"],
            "content": row["content"], "version": row["version"],
            "enabled": bool(row["enabled"]), "revision": row["revision"],
            "createdAt": row["created_at"], "updatedAt": row["updated_at"],
            "deletedAt": row["deleted_at"],
        }

    def get_skill(self, identifier: str, *, include_deleted: bool = False) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM research_skills WHERE id=?", (identifier,)).fetchone()
        if row is None or (row["deleted_at"] is not None and not include_deleted):
            raise NotFound("research skill not found")
        return self._skill_record(row)

    def list_skills(self, *, include_deleted: bool = False) -> list[dict[str, Any]]:
        where = "" if include_deleted else "WHERE deleted_at IS NULL"
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""SELECT * FROM research_skills {where}
                    ORDER BY (deleted_at IS NOT NULL),enabled DESC,name,id"""
            ).fetchall()
        return [self._skill_record(row) for row in rows]

    def create_skill(
        self, *, name: str, description: str = "", content: str = "",
        version: str = "1.0.0", enabled: bool = True,
    ) -> dict[str, Any]:
        if not name.strip() or not version.strip():
            raise ValidationFailure("skill name and version are required")
        identifier, version_id, now = _id(), _id(), _now()
        with self.database.transaction() as connection:
            connection.execute(
                """INSERT INTO research_skills(
                       id,name,description,content,version,enabled,created_at,updated_at
                   ) VALUES(?,?,?,?,?,?,?,?)""",
                (identifier, name.strip(), description, content, version.strip(), int(enabled), now, now),
            )
            connection.execute(
                """INSERT INTO research_skill_versions(
                       id,skill_id,revision_number,name,description,content,version,created_at
                   ) VALUES(?,?,1,?,?,?,?,?)""",
                (version_id, identifier, name.strip(), description, content, version.strip(), now),
            )
            self._audit(connection, "create", "research_skill", identifier)
        return self.get_skill(identifier)

    def update_skill(
        self, identifier: str, expected_revision: int, changes: dict[str, Any]
    ) -> dict[str, Any]:
        allowed = {"name", "description", "content", "version", "enabled"}
        if not changes or any(field not in allowed for field in changes):
            raise ValidationFailure("invalid research skill update")
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM research_skills WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("research skill not found")
            _assert_revision(row, expected_revision)
            name = str(changes.get("name", row["name"])).strip()
            version = str(changes.get("version", row["version"])).strip()
            if not name or not version:
                raise ValidationFailure("skill name and version are required")
            description = str(changes.get("description", row["description"]))
            content = str(changes.get("content", row["content"]))
            enabled = int(bool(changes.get("enabled", row["enabled"])))
            new_revision, now = int(row["revision"]) + 1, _now()
            connection.execute(
                """UPDATE research_skills SET name=?,description=?,content=?,version=?,enabled=?,
                       revision=?,updated_at=? WHERE id=?""",
                (name, description, content, version, enabled, new_revision, now, identifier),
            )
            if any(field in changes for field in {"name", "description", "content", "version"}):
                connection.execute(
                    """INSERT INTO research_skill_versions(
                           id,skill_id,revision_number,name,description,content,version,created_at
                       ) VALUES(?,?,?,?,?,?,?,?)""",
                    (_id(), identifier, new_revision, name, description, content, version, now),
                )
            self._audit(connection, "update", "research_skill", identifier, {"fields": sorted(changes)})
        return self.get_skill(identifier)

    def delete_skill(self, identifier: str, expected_revision: int) -> None:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM research_skills WHERE id=? AND deleted_at IS NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("research skill not found")
            _assert_revision(row, expected_revision)
            now = _now()
            connection.execute(
                """UPDATE research_skills SET enabled=0,deleted_at=?,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (now, now, identifier),
            )
            self._audit(connection, "soft_delete", "research_skill", identifier)

    def restore_skill(self, identifier: str, expected_revision: int) -> dict[str, Any]:
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM research_skills WHERE id=? AND deleted_at IS NOT NULL", (identifier,)
            ).fetchone()
            if row is None:
                raise NotFound("deleted research skill not found")
            _assert_revision(row, expected_revision)
            connection.execute(
                """UPDATE research_skills SET deleted_at=NULL,enabled=0,revision=revision+1,updated_at=?
                   WHERE id=?""",
                (_now(), identifier),
            )
            self._audit(connection, "restore", "research_skill", identifier)
        return self.get_skill(identifier)

    def list_skill_versions(self, identifier: str) -> list[dict[str, Any]]:
        self.get_skill(identifier, include_deleted=True)
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT * FROM research_skill_versions
                   WHERE skill_id=? ORDER BY revision_number DESC,id""",
                (identifier,),
            ).fetchall()
        return [
            {
                "id": row["id"], "skillId": row["skill_id"],
                "revision": row["revision_number"], "name": row["name"],
                "description": row["description"], "content": row["content"],
                "version": row["version"], "createdAt": row["created_at"],
            }
            for row in rows
        ]
