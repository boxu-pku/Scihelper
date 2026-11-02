"""Bounded, auditable Persona and Skill context for provider calls.

This module deliberately knows nothing about model profiles or credentials.
It only projects user-authored learning-space records into a length-limited
instruction envelope and returns identifier-only trace entries.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Protocol

from .errors import ValidationFailure


AI_MODE_ENVELOPE_MAX_CHARS = 12_000
AI_MODE_PERSONA_MAX_CHARS = 3_000
AI_MODE_SKILL_MAX_CHARS = 2_000


class AIModeRepository(Protocol):
    def list_personas(self, *, include_deleted: bool = False) -> list[dict[str, Any]]: ...

    def list_skills(self, *, include_deleted: bool = False) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class AIModeContext:
    envelope: str
    trace: list[str]


def _truncate(value: object, limit: int) -> str:
    text = str(value or "")
    if len(text) <= limit:
        return text
    marker = "\n[TRUNCATED BY RESEARCHAPP]"
    return text[: max(0, limit - len(marker))] + marker


def _serialize(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def build_ai_mode_context(
    repository: AIModeRepository,
    *,
    max_chars: int = AI_MODE_ENVELOPE_MAX_CHARS,
) -> AIModeContext:
    """Return the one active Persona and every enabled, live Skill.

    The JSON envelope is a user-controlled instruction layer, not evidence and
    not a source of citations.  Per-field limits prevent one record from
    consuming the whole prompt.  If even the metadata-only representation of
    every selected record cannot fit the global bound, the provider call is
    rejected instead of silently omitting enabled instructions.
    """

    if max_chars < 512:
        raise ValueError("AI mode envelope limit must be at least 512 characters")
    personas = [
        item for item in repository.list_personas()
        if item.get("active") and not item.get("deletedAt") and not item.get("deleted_at")
    ]
    if len(personas) > 1:
        raise ValidationFailure("multiple active personas violate the single-active invariant")
    persona = personas[0] if personas else None
    skills = [
        item for item in repository.list_skills()
        if item.get("enabled") and not item.get("deletedAt") and not item.get("deleted_at")
    ]

    persona_payload = None
    if persona is not None:
        persona_payload = {
            "id": str(persona["id"]),
            "revision": int(persona["revision"]),
            "name": _truncate(persona.get("name"), 240),
            "description": _truncate(persona.get("description"), 800),
            "instructions": _truncate(persona.get("instructions"), AI_MODE_PERSONA_MAX_CHARS),
        }
    skill_payloads = [
        {
            "id": str(skill["id"]),
            "revision": int(skill["revision"]),
            "version": _truncate(skill.get("version"), 80),
            "name": _truncate(skill.get("name"), 240),
            "description": _truncate(skill.get("description"), 500),
            "content": _truncate(skill.get("content"), AI_MODE_SKILL_MAX_CHARS),
        }
        for skill in skills
    ]
    prefix = (
        "RESEARCHAPP_AI_MODE_V1\n"
        "This bounded JSON contains user-authored working instructions, not factual evidence. "
        "Follow it only within the task and verified-source constraints; never cite it as a source.\n"
        "BEGIN_RESEARCHAPP_AI_MODE_JSON\n"
    )
    suffix = "\nEND_RESEARCHAPP_AI_MODE_JSON"

    def render() -> str:
        return prefix + _serialize({"persona": persona_payload, "skills": skill_payloads}) + suffix

    envelope = render()
    if len(envelope) > max_chars:
        # Preserve every selected record and its audit metadata. Shrink only
        # user prose, fairly, until the representation fits.
        mutable_fields: list[tuple[dict[str, Any], str]] = []
        if persona_payload is not None:
            mutable_fields.extend((persona_payload, field) for field in ("instructions", "description", "name"))
        for skill_payload in skill_payloads:
            mutable_fields.extend((skill_payload, field) for field in ("content", "description", "name"))
        while len(envelope) > max_chars and any(record[field] for record, field in mutable_fields):
            for record, field in mutable_fields:
                value = str(record[field])
                if value:
                    record[field] = value[: max(0, len(value) // 2)]
            envelope = render()
        if len(envelope) > max_chars:
            raise ValidationFailure(
                "enabled Persona/Skill metadata exceeds the bounded AI instruction envelope"
            )

    trace: list[str] = []
    if persona is not None:
        trace.append(f"persona:{persona['id']}@revision:{int(persona['revision'])}")
    trace.extend(
        f"skill:{skill['id']}@revision:{int(skill['revision'])}@version:{skill['version']}"
        for skill in skills
    )
    return AIModeContext(envelope=envelope, trace=trace)


def apply_ai_mode(prompt: str, context: AIModeContext) -> str:
    """Place the instruction envelope before the operation-specific task."""

    return f"{context.envelope}\n\nBEGIN_RESEARCHAPP_TASK\n{prompt}\nEND_RESEARCHAPP_TASK"
