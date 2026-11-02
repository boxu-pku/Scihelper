from __future__ import annotations

import json

import pytest

from backend.researchapp.ai_mode import (
    AI_MODE_ENVELOPE_MAX_CHARS,
    apply_ai_mode,
    build_ai_mode_context,
)
from backend.researchapp.errors import ValidationFailure


class ModeRepositoryDouble:
    def __init__(self, personas, skills):
        self.personas = personas
        self.skills = skills

    def list_personas(self, *, include_deleted=False):
        return [item for item in self.personas if include_deleted or not item.get("deletedAt")]

    def list_skills(self, *, include_deleted=False):
        return [item for item in self.skills if include_deleted or not item.get("deletedAt")]


def _payload(envelope: str) -> dict:
    encoded = envelope.split("BEGIN_RESEARCHAPP_AI_MODE_JSON\n", 1)[1].rsplit(
        "\nEND_RESEARCHAPP_AI_MODE_JSON", 1
    )[0]
    return json.loads(encoded)


def test_active_persona_and_every_enabled_live_skill_are_bounded_and_traced() -> None:
    repository = ModeRepositoryDouble(
        personas=[
            {"id": "active", "revision": 4, "name": "Active", "description": "D" * 9000,
             "instructions": "ACTIVE-INSTRUCTIONS-" + "P" * 20_000, "active": True},
            {"id": "inactive", "revision": 3, "name": "Inactive", "description": "",
             "instructions": "MUST-NOT-APPEAR-INACTIVE", "active": False},
            {"id": "deleted", "revision": 2, "name": "Deleted", "description": "",
             "instructions": "MUST-NOT-APPEAR-DELETED", "active": True,
             "deletedAt": "2026-01-01T00:00:00Z"},
        ],
        skills=[
            {"id": "enabled-a", "revision": 7, "version": "2.1.0", "name": "A",
             "description": "", "content": "ENABLED-A-" + "A" * 30_000, "enabled": True},
            {"id": "enabled-b", "revision": 2, "version": "1.0.1", "name": "B",
             "description": "", "content": "ENABLED-B", "enabled": True},
            {"id": "disabled", "revision": 5, "version": "9", "name": "Disabled",
             "description": "", "content": "MUST-NOT-APPEAR-DISABLED", "enabled": False},
            {"id": "deleted-skill", "revision": 8, "version": "3", "name": "Deleted",
             "description": "", "content": "MUST-NOT-APPEAR-DELETED-SKILL", "enabled": True,
             "deletedAt": "2026-01-01T00:00:00Z"},
        ],
    )

    context = build_ai_mode_context(repository)
    payload = _payload(context.envelope)

    assert len(context.envelope) <= AI_MODE_ENVELOPE_MAX_CHARS
    assert payload["persona"]["id"] == "active"
    assert [skill["id"] for skill in payload["skills"]] == ["enabled-a", "enabled-b"]
    assert "inactive" not in context.envelope
    assert "deleted-skill" not in context.envelope
    assert context.trace == [
        "persona:active@revision:4",
        "skill:enabled-a@revision:7@version:2.1.0",
        "skill:enabled-b@revision:2@version:1.0.1",
    ]
    wrapped = apply_ai_mode("DO-THE-TASK", context)
    assert wrapped.index("BEGIN_RESEARCHAPP_AI_MODE_JSON") < wrapped.index("BEGIN_RESEARCHAPP_TASK")
    assert wrapped.endswith("DO-THE-TASK\nEND_RESEARCHAPP_TASK")


def test_provider_call_fails_closed_if_all_selected_metadata_cannot_fit() -> None:
    skills = [
        {"id": f"skill-{index:04d}-" + "x" * 80, "revision": 1, "version": "1",
         "name": "", "description": "", "content": "", "enabled": True}
        for index in range(100)
    ]
    with pytest.raises(ValidationFailure, match="bounded AI instruction envelope"):
        build_ai_mode_context(ModeRepositoryDouble([], skills), max_chars=512)
