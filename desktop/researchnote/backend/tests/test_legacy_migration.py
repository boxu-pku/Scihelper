from __future__ import annotations

import base64
from copy import deepcopy

import pytest

import backend.researchapp.legacy_migration as legacy_migration
from backend.researchapp.embedded_images import (
    NEUTRAL_IMAGE_PLACEHOLDER,
    transform_embedded_images,
)
from backend.researchapp.legacy_migration import plan_legacy_snapshot


NOW = "2026-07-21T00:00:00.000Z"
RASTER_BYTES = {
    "png": b"\x89PNG\r\n\x1a\n",
    "jpg": b"\xff\xd8\xff",
    "jpeg": b"\xff\xd8\xff",
    "gif": b"GIF89a",
    "webp": b"RIFF\x04\x00\x00\x00WEBP",
    "avif": b"\x00\x00\x00\x10ftypavif\x00\x00\x00\x00",
}


def image_data_url(subtype: str, payload: bytes | None = None) -> str:
    encoded = base64.b64encode(payload or RASTER_BYTES[subtype]).decode("ascii")
    return f"data:image/{subtype};base64,{encoded}"


def realistic_snapshot() -> dict:
    return {
        "version": "15.0-direction-binding",
        "paperLibrary": [{"id": "global-paper", "title": "馆藏文献", "createdAt": 1_700_000_000_000}],
        "failureLibrary": [{"id": "failure-1", "title": "失败复盘"}],
        "recycleBin": [{"id": "trash-wrapper", "type": "schedule-entry", "deletedAt": 1_710_000_000_000,
                        "payload": {"id": "deleted-event", "text": "已删除日程", "directionId": "direction-a"}}],
        "sections": [
            {"id": "direction-a", "kind": "direction", "title": "方向 A", "createdAt": 1_690_000_000_000,
             "subsections": [
                 {"id": "sub-experiment", "type": "experiment", "title": "实验小节",
                  "experiments": [{"id": "experiment-1", "title": "烧蚀实验", "updatedAt": 1_700_000_001_000}]},
                 {"id": "sub-literature", "type": "literature", "title": "文献小节",
                  "categories": [{"id": "cat-1", "papers": [{"id": "paper-1", "title": "论文 A"}]}]},
             ]},
            {"id": "schedule", "kind": "schedule", "title": "日程", "diaryNote": "<p>说明</p>",
             "events": [
                 {"id": "event-1", "text": "准备样品", "directionId": "direction-a"},
                 {"id": "event-2", "text": "孤立任务", "directionId": "missing-direction"},
             ],
             "recycleBin": [{"id": "trash-sub", "type": "subsection", "payload": {"id": "deleted-sub", "title": "已删除小节"}}]},
            {"id": "progress", "kind": "progress-hub", "entries": [{"id": "progress-1", "title": "里程碑", "directionId": "direction-a"}]},
        ],
    }


def test_planner_inventories_all_known_content_without_mutating_snapshot() -> None:
    snapshot = realistic_snapshot()
    before = deepcopy(snapshot)
    plan = plan_legacy_snapshot(snapshot, now=NOW)

    assert snapshot == before
    assert len(plan.workspaces) == 1
    assert len(plan.entries) == 12
    assert plan.entries_by_kind == {
        "experiment": 2,
        "failure": 1,
        "literature": 3,
        "note": 1,
        "progress": 1,
        "schedule": 3,
        "subsection": 1,
    }
    assert plan.entries_by_role == {"record": 9, "structure": 3}
    assert plan.orphan_bindings == ("missing-direction",)
    deleted = next(item for item in plan.entries if item.legacy_id == "deleted-event")
    assert deleted.deleted_at is not None
    assert deleted.workspace_legacy_id == "direction-a"
    assert deleted.content["_migration"]["wasInRecycleBin"] is True
    assert deleted.content["_migration"]["recycleMetadata"]["type"] == "schedule-entry"
    assert deleted.content["_migration"]["recycleMetadata"]["deletedAt"] == 1_710_000_000_000
    assert deleted.kind == "schedule"
    assert deleted.record_role == "record"
    assert deleted.content["_migration"]["legacyKind"] == "trash:schedule-entry"
    assert deleted.content["_migration"]["legacyTrashType"] == "schedule-entry"
    experiment = next(item for item in plan.entries if item.legacy_id == "experiment-1")
    assert experiment.workspace_legacy_id == "direction-a"
    assert experiment.updated_at == "2023-11-14T22:13:21.000Z"
    assert experiment.content["_migration"]["sourceSubsectionId"] == "sub-experiment"
    assert experiment.kind == "experiment"
    assert experiment.record_role == "record"
    assert experiment.content["_migration"]["legacyKind"] == "experiment"

    experiment_container = next(item for item in plan.entries if item.legacy_id == "sub-experiment")
    assert experiment_container.kind == "experiment"
    assert experiment_container.record_role == "structure"
    assert experiment_container.content["_migration"]["legacyKind"] == "subsection:experiment"


def test_planner_preserves_recent_activity_as_derived_entries() -> None:
    snapshot = realistic_snapshot()
    snapshot["recentEdits"] = [{
        "id": "edit-1",
        "type": "灵感",
        "title": "新假设",
        "date": "2026-07-20",
        "updatedAt": 1_753_000_000_000,
    }]
    plan = plan_legacy_snapshot(snapshot, now=NOW)
    activity = next(entry for entry in plan.entries if entry.legacy_id == "edit-1")
    assert activity.kind == "activity"
    assert activity.record_role == "activity"
    assert activity.content["_migration"]["recordRole"] == "activity"
    assert activity.content["_migration"]["legacyKind"] == "activity:recent_edit"
    assert activity.title == "新假设"


def test_preview_reports_duplicates_invalid_nodes_and_exact_source_paths() -> None:
    snapshot = realistic_snapshot()
    snapshot["sections"].insert(1, "invalid")
    snapshot["paperLibrary"].insert(0, "invalid paper")
    snapshot["paperLibrary"].append({"id": "event-1", "title": "重复 ID"})
    snapshot["sections"][0]["subsections"][0]["experiments"].insert(0, "invalid experiment")
    plan = plan_legacy_snapshot(snapshot, now=NOW)
    preview = plan.preview(section_count=len(snapshot["sections"]))

    assert preview["duplicate_legacy_ids"] == ["event-1"]
    assert preview["invalid_nodes"] == 3
    assert preview["orphan_direction_ids"] == ["missing-direction"]
    assert preview["entries_by_role"] == {"record": 10, "structure": 3}
    assert any(entry.source_path == "paperLibrary[2]" for entry in plan.entries)
    assert any(entry.source_path == "sections[0].subsections[0].experiments[1]" for entry in plan.entries)
    assert any(entry.source_path == "sections[2].events[0]" for entry in plan.entries)
    assert len(preview["warnings"]) == 3


def test_direction_without_legacy_id_still_binds_its_nested_records() -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{
            "kind": "direction",
            "title": "无旧 ID 的方向",
            "subsections": [{"id": "sub-1", "type": "text", "title": "说明"}],
        }],
    }
    plan = plan_legacy_snapshot(snapshot, now=NOW)
    assert plan.workspaces[0].legacy_id == "legacy-direction:0"
    assert plan.entries[0].workspace_legacy_id == "legacy-direction:0"


def test_duplicate_directions_bind_nested_records_by_plan_key_but_not_external_ids() -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [
            {
                "id": "duplicate-direction",
                "kind": "direction",
                "title": "方向一",
                "subsections": [{
                    "id": "nested-one",
                    "type": "text",
                    "directionId": "duplicate-direction",
                }],
            },
            {
                "id": "duplicate-direction",
                "kind": "direction",
                "title": "方向二",
                "subsections": [{"id": "nested-two", "type": "text"}],
            },
            {
                "id": "schedule",
                "kind": "schedule",
                "events": [{
                    "id": "external",
                    "directionId": "duplicate-direction",
                    "text": "外部显式绑定",
                }],
            },
        ],
    }

    plan = plan_legacy_snapshot(snapshot, now=NOW)
    by_id = {entry.legacy_id: entry for entry in plan.entries}
    assert by_id["nested-one"].workspace_plan_key == "workspace:sections[0]"
    assert by_id["nested-two"].workspace_plan_key == "workspace:sections[1]"
    assert by_id["external"].workspace_plan_key is None
    assert by_id["external"].workspace_legacy_id is None
    assert plan.ambiguous_direction_bindings == ("duplicate-direction",)
    assert plan.preview()["ambiguous_direction_ids"] == ["duplicate-direction"]


def test_preview_reports_unsupported_version_and_collection_schema_errors() -> None:
    plan = plan_legacy_snapshot(
        {
            "version": "14.9",
            "sections": {},
            "paperLibrary": {},
            "failureLibrary": [],
        },
        now=NOW,
    )

    preview = plan.preview()
    assert preview["supported_version"] is False
    assert preview["sections"] == 0
    assert "$.sections must be a list" in preview["schema_errors"]
    assert "$.paperLibrary must be a list" in preview["schema_errors"]


def test_fixed_section_coordinates_are_not_reported_as_orphan_directions() -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{
            "id": "section-schedule",
            "kind": "schedule",
            "events": [],
            "recycleBin": [{
                "id": "deleted-event",
                "type": "schedule-entry",
                "sourceSectionId": "section-schedule",
                "sourceIndex": 2,
                "payload": {"id": "deleted-event", "text": "已删除日程"},
            }],
        }],
    }
    plan = plan_legacy_snapshot(snapshot, now=NOW)
    assert plan.orphan_bindings == ()
    assert plan.entries[0].workspace_legacy_id is None
    assert plan.entries[0].kind == "schedule"
    assert plan.entries[0].record_role == "record"
    assert plan.entries[0].content["_migration"]["legacyKind"] == "trash:schedule-entry"
    assert plan.entries[0].content["_migration"]["legacyTrashType"] == "schedule-entry"
    assert plan.entries[0].content["_migration"]["recycleMetadata"]["sourceIndex"] == 2


def test_normalizes_legacy_leaf_and_subsection_roles() -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "paperLibrary": [{"id": "library-paper", "title": "馆藏"}],
        "failureLibrary": [{"id": "failure", "title": "失败"}],
        "recentEdits": [{"id": "activity", "title": "刚刚编辑"}],
        "sections": [
            {"id": "schedule", "kind": "schedule", "diaryNote": "说明", "events": [{"id": "schedule-event", "text": "安排"}]},
            {"id": "experiment-diary", "kind": "experiment-diary", "entries": [{"id": "experiment-diary-entry", "title": "实验日记"}]},
            {"id": "literature-diary", "kind": "literature-diary", "entries": [{"id": "literature-diary-entry", "title": "文献日记"}]},
            {"id": "progress", "kind": "progress-hub", "entries": [{"id": "progress-entry", "title": "进度"}]},
            {"id": "direction", "kind": "direction", "title": "方向", "subsections": [
                {"id": "text", "type": "text", "title": "文本"},
                {"id": "flow", "type": "flow", "title": "流程"},
                {"id": "table", "type": "table", "title": "表格"},
                {"id": "mindmap", "type": "mindmap", "title": "导图"},
                {"id": "draft", "type": "draft", "title": "草稿"},
                {"id": "experiment-container", "type": "experiment", "title": "实验容器", "experiments": [{"id": "nested-experiment", "title": "实验"}]},
                {"id": "literature-container", "type": "literature", "title": "文献容器", "categories": [{"papers": [{"id": "nested-paper", "title": "论文"}]}]},
                {"id": "progress-container", "type": "progress", "title": "进度容器"},
            ]},
        ],
    }
    plan = plan_legacy_snapshot(snapshot, now=NOW)
    by_id = {entry.legacy_id: entry for entry in plan.entries}

    expected = {
        "schedule-event": ("schedule", "record", "schedule"),
        "schedule:diary-note": ("note", "record", "section_note:schedule"),
        "experiment-diary-entry": ("experiment", "record", "experiment-diary"),
        "literature-diary-entry": ("literature", "record", "literature-diary"),
        "progress-entry": ("progress", "record", "progress-hub"),
        "text": ("note", "record", "subsection:text"),
        "flow": ("flow", "record", "subsection:flow"),
        "table": ("table", "record", "subsection:table"),
        "mindmap": ("mindmap", "record", "subsection:mindmap"),
        "draft": ("draft", "record", "subsection:draft"),
        "experiment-container": ("experiment", "structure", "subsection:experiment"),
        "nested-experiment": ("experiment", "record", "experiment"),
        "literature-container": ("literature", "structure", "subsection:literature"),
        "nested-paper": ("literature", "record", "paper"),
        "progress-container": ("progress", "structure", "subsection:progress"),
        "library-paper": ("literature", "record", "paper_library_item"),
        "failure": ("failure", "record", "failure_record"),
        "activity": ("activity", "activity", "activity:recent_edit"),
    }
    for identifier, (kind, role, legacy_kind) in expected.items():
        entry = by_id[identifier]
        assert (entry.kind, entry.record_role) == (kind, role)
        assert entry.content["_migration"]["recordRole"] == role
        assert entry.content["_migration"]["legacyKind"] == legacy_kind


@pytest.mark.parametrize(
    ("trash_type", "payload", "expected_kind", "expected_role", "expected_legacy_kind"),
    [
        ("schedule-entry", {"text": "安排"}, "schedule", "record", "trash:schedule-entry"),
        ("experiment-diary-entry", {"title": "实验日记"}, "experiment", "record", "trash:experiment-diary-entry"),
        ("literature-diary-entry", {"title": "文献日记"}, "literature", "record", "trash:literature-diary-entry"),
        ("progress-entry", {"title": "进度"}, "progress", "record", "trash:progress-entry"),
        ("experiment", {"title": "实验"}, "experiment", "record", "trash:experiment"),
        ("paper", {"title": "论文"}, "literature", "record", "trash:paper"),
        ("paper-library-item", {"title": "馆藏"}, "literature", "record", "trash:paper-library-item"),
        ("failure-record", {"title": "失败"}, "failure", "record", "trash:failure-record"),
        ("section", {"kind": "direction", "title": "方向"}, "section", "structure", "trash:section"),
        ("subsection", {"type": "experiment", "title": "实验容器"}, "experiment", "structure", "subsection:experiment"),
        ("subsection", {"type": "text", "title": "文本小节"}, "note", "structure", "subsection:text"),
    ],
)
def test_recycle_entries_use_restorable_kind_and_preserve_legacy_type(
    trash_type: str,
    payload: dict,
    expected_kind: str,
    expected_role: str,
    expected_legacy_kind: str,
) -> None:
    identifier = f"deleted-{trash_type}"
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [],
        "recycleBin": [{
            "id": identifier,
            "type": trash_type,
            "deletedAt": 1_710_000_000_000,
            "payload": {"id": identifier, **payload},
        }],
    }
    entry = plan_legacy_snapshot(snapshot, now=NOW).entries[0]

    assert entry.kind == expected_kind
    assert entry.record_role == expected_role
    assert entry.deleted_at is not None
    assert entry.content["_migration"]["recordRole"] == expected_role
    assert entry.content["_migration"]["legacyKind"] == expected_legacy_kind
    assert entry.content["_migration"]["legacyTrashType"] == trash_type


def test_embedded_image_preview_counts_only_extractable_safe_rasters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(legacy_migration, "MAX_EMBEDDED_RASTER_BYTES", 12)
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{
            "id": "direction",
            "kind": "direction",
            "title": "方向",
            "subsections": [
                {"id": "valid", "type": "text", "content": f'<img src="{image_data_url("png")}">'},
                {"id": "svg", "type": "mindmap", "nodes": [{"image": {"src": "data:image/svg+xml;base64,PHN2Zz4="}}]},
                {"id": "plain", "type": "text", "content": "data:image/png,raw-pixels"},
                {"id": "broken", "type": "text", "content": "data:image/webp;base64,AAAAA"},
                {"id": "empty", "type": "text", "content": "data:image/gif;base64,"},
                {"id": "large", "type": "text", "content": image_data_url("avif")},
                {"id": "bmp", "type": "text", "content": "data:image/bmp;base64,AAE="},
            ],
        }],
    }

    plan = plan_legacy_snapshot(snapshot, now=NOW)
    preview = plan.preview(section_count=1)

    assert plan.base64_assets == 1
    assert plan.embedded_images_total == 7
    assert plan.unsupported_embedded_images == 6
    assert plan.embedded_image_issues == {
        "empty_payload": 1,
        "invalid_base64": 1,
        "non_base64": 1,
        "svg": 1,
        "too_large": 1,
        "unsupported_media_type": 1,
    }
    assert preview["base64_assets"] == 1
    assert preview["embedded_images_total"] == 7
    assert preview["unsupported_embedded_images"] == 6
    warning_text = " ".join(preview["warnings"])
    for marker in ("SVG", "non-base64", "invalid base64", "empty", "50 MiB", "media types"):
        assert marker in warning_text


@pytest.mark.parametrize("subtype", ["png", "jpg", "jpeg", "gif", "webp", "avif"])
def test_safe_raster_inventory_matches_repository_media_allowlist(subtype: str) -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{
            "id": "direction",
            "kind": "direction",
            "subsections": [{
                "id": subtype,
                "type": "text",
                "content": image_data_url(subtype),
            }],
        }],
    }
    plan = plan_legacy_snapshot(snapshot, now=NOW)
    assert plan.base64_assets == 1
    assert plan.embedded_images_total == 1
    assert plan.unsupported_embedded_images == 0
    assert plan.embedded_image_issues == {}


def test_embedded_image_inventory_rejects_bad_suffix_and_mime_mismatch_atomically() -> None:
    snapshot = {
        "version": "15.0-direction-binding",
        "sections": [{
            "id": "direction",
            "kind": "direction",
            "subsections": [
                {
                    "id": "bad-suffix",
                    "type": "text",
                    "content": image_data_url("png") + "!not-base64",
                },
                {
                    "id": "wrong-mime",
                    "type": "text",
                    "content": image_data_url("png", RASTER_BYTES["jpeg"]),
                },
            ],
        }],
    }

    plan = plan_legacy_snapshot(snapshot, now=NOW)
    assert plan.embedded_images_total == 2
    assert plan.base64_assets == 0
    assert plan.embedded_image_issues == {
        "invalid_base64": 1,
        "mime_mismatch": 1,
    }


def test_malformed_image_data_url_without_slash_is_neutralizable() -> None:
    plan = plan_legacy_snapshot(
        {
            "version": "15.0-direction-binding",
            "sections": [{
                "id": "direction",
                "kind": "direction",
                "subsections": [{
                    "id": "bad-image",
                    "type": "text",
                    "content": "data:image;base64,AAAA",
                }],
            }],
        },
        now=NOW,
    )

    assert plan.embedded_images_total == 1
    assert plan.base64_assets == 0
    assert plan.embedded_image_issues == {"invalid_data_url": 1}


def test_embedded_image_limits_apply_before_decode_and_neutralize_atomically() -> None:
    valid = image_data_url("png")
    transformed = transform_embedded_images(
        [valid, valid, valid],
        neutralize_invalid=True,
        max_image_bytes=64,
        max_occurrences=2,
        max_total_decoded_bytes=len(RASTER_BYTES["png"]) + 1,
    )

    assert transformed.value == [
        valid,
        NEUTRAL_IMAGE_PLACEHOLDER,
        NEUTRAL_IMAGE_PLACEHOLDER,
    ]
    assert transformed.stats.occurrences == 3
    assert transformed.stats.extractable_occurrences == 1
    assert transformed.stats.decoded_bytes == len(RASTER_BYTES["png"])
    assert transformed.stats.issues == {
        "too_many_images": 1,
        "total_decoded_limit": 1,
    }


def test_schema_validation_reaches_nested_recycle_and_paper_collections() -> None:
    plan = plan_legacy_snapshot(
        {
            "version": "15.0-direction-binding",
            "sections": [{
                "id": "direction",
                "kind": "direction",
                "subsections": [{
                    "id": "literature",
                    "type": "literature",
                    "categories": [{"papers": [{"id": "paper", "references": {}}]}],
                }],
                "recycleBin": [{
                    "id": "deleted-subsection",
                    "type": "subsection",
                    "payload": {
                        "id": "deleted-subsection",
                        "type": "experiment",
                        "experiments": {},
                    },
                }],
            }],
        },
        now=NOW,
    )

    assert plan.schema_errors == (
        "$.sections[0].recycleBin[0].payload.experiments must be a list",
        "$.sections[0].subsections[0].categories[0].papers[0].references must be a list",
    )


def test_embedded_image_preview_distinguishes_occurrences_from_unique_blobs() -> None:
    data_url = image_data_url("png")
    plan = plan_legacy_snapshot(
        {
            "version": "15.0-direction-binding",
            "sections": [{
                "id": "direction",
                "kind": "direction",
                "subsections": [{
                    "id": "images",
                    "type": "text",
                    "content": f'<img src="{data_url}"><img src="{data_url}">',
                }],
            }],
        },
        now=NOW,
    )

    assert plan.base64_assets == 2
    assert plan.unique_base64_assets == 1
    assert plan.preview()["extractable_image_occurrences"] == 2
    assert plan.preview()["unique_image_blobs"] == 1
