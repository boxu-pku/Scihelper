"""Pure, auditable planning for browser-v15 snapshots.

The planner never writes a database or mutates the supplied snapshot.  It
turns every known user-content surface into a deterministic workspace/entry
plan so preview, import and reconciliation share exactly the same inventory.
"""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

from .embedded_images import (
    MAX_EMBEDDED_IMAGE_OCCURRENCES,
    MAX_EMBEDDED_RASTER_BYTES,
    MAX_TOTAL_DECODED_IMAGE_BYTES,
    transform_embedded_images,
)


SUPPORTED_LEGACY_VERSION = "15.0-direction-binding"
MARKDOWN_DOCUMENT_PREFIX = "<!--keyandiary-markdown-v1-->\n"
EMBEDDED_IMAGE_WARNING_MESSAGES = {
    "svg": "SVG embedded images will be replaced with neutral placeholders",
    "unsupported_media_type": "unsupported embedded image media types will be replaced with neutral placeholders",
    "non_base64": "non-base64 embedded images will be replaced with neutral placeholders",
    "invalid_base64": "invalid base64 embedded images will be replaced with neutral placeholders",
    "invalid_data_url": "invalid embedded image URLs will be replaced with neutral placeholders",
    "empty_payload": "empty embedded images will be replaced with neutral placeholders",
    "too_large": "embedded images larger than 50 MiB will be replaced with neutral placeholders",
    "mime_mismatch": "embedded images whose bytes do not match their declared MIME type will be replaced with neutral placeholders",
    "too_many_images": "embedded images beyond the per-snapshot occurrence limit will be replaced with neutral placeholders",
    "total_decoded_limit": "embedded images beyond the per-snapshot decoded-byte limit will be replaced with neutral placeholders",
}


def _utc_iso(value: Any, fallback: str) -> str:
    if isinstance(value, (int, float)) and value > 0:
        seconds = value / 1000 if value > 10_000_000_000 else value
        try:
            return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        except (OverflowError, OSError, ValueError):
            return fallback
    if isinstance(value, str) and value.strip():
        candidate = value.strip()
        try:
            parsed = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        except ValueError:
            return fallback
    return fallback


def _title(value: dict[str, Any], fallback: str) -> str:
    for key in ("title", "text", "name", "label", "code", "doi"):
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()[:500]
    return fallback


def _indexed_objects(value: Any) -> Iterable[tuple[int, dict[str, Any]]]:
    if isinstance(value, list):
        yield from (
            (index, item) for index, item in enumerate(value) if isinstance(item, dict)
        )


def _snapshot_schema_errors(payload: dict[str, Any]) -> tuple[str, ...]:
    """Report collection-shape errors without making preview unavailable."""

    errors: list[str] = []
    if (
        "version" in payload
        and "dataVersion" in payload
        and str(payload.get("version")) != str(payload.get("dataVersion"))
    ):
        errors.append("$.version and $.dataVersion must agree")

    def require_list(container: dict[str, Any], key: str, path: str, *, required: bool = False) -> list[Any]:
        if key not in container:
            if required:
                errors.append(f"{path}.{key} must be a list")
            return []
        value = container.get(key)
        if not isinstance(value, list):
            errors.append(f"{path}.{key} must be a list")
            return []
        return value

    def validate_reference_owner(item: dict[str, Any], path: str) -> None:
        require_list(item, "references", path, required=False)

    def validate_mindmap_nodes(nodes: list[Any], path: str) -> None:
        for node_index, node in enumerate(nodes):
            if not isinstance(node, dict):
                continue
            children = require_list(
                node, "children", f"{path}[{node_index}]", required=False
            )
            validate_mindmap_nodes(children, f"{path}[{node_index}].children")

    def validate_subsection(subsection: dict[str, Any], subsection_path: str) -> None:
        validate_reference_owner(subsection, subsection_path)
        for key in (
            "flowSteps",
            "tableHeaders",
            "tableRows",
            "nodes",
            "experiments",
            "categories",
        ):
            require_list(subsection, key, subsection_path, required=False)
        nodes = subsection.get("nodes")
        if isinstance(nodes, list):
            validate_mindmap_nodes(nodes, f"{subsection_path}.nodes")
        table_rows = subsection.get("tableRows")
        if isinstance(table_rows, list):
            for row_index, row in enumerate(table_rows):
                if not isinstance(row, list):
                    errors.append(
                        f"{subsection_path}.tableRows[{row_index}] must be a list"
                    )
        draft_state = subsection.get("draftState")
        if isinstance(draft_state, dict):
            for key in (
                "strokes",
                "stickyNotes",
                "undoStack",
                "redoStack",
                "selectedStrokeIds",
            ):
                require_list(
                    draft_state,
                    key,
                    f"{subsection_path}.draftState",
                    required=False,
                )
            strokes = draft_state.get("strokes")
            if isinstance(strokes, list):
                for stroke_index, stroke in enumerate(strokes):
                    if isinstance(stroke, dict):
                        require_list(
                            stroke,
                            "points",
                            f"{subsection_path}.draftState.strokes[{stroke_index}]",
                            required=False,
                        )
        experiments = subsection.get("experiments")
        if isinstance(experiments, list):
            for experiment_index, experiment in enumerate(experiments):
                if isinstance(experiment, dict):
                    validate_reference_owner(
                        experiment,
                        f"{subsection_path}.experiments[{experiment_index}]",
                    )
        categories = subsection.get("categories")
        if isinstance(categories, list):
            for category_index, category in enumerate(categories):
                if not isinstance(category, dict):
                    continue
                category_path = f"{subsection_path}.categories[{category_index}]"
                papers = require_list(category, "papers", category_path, required=False)
                for paper_index, paper in enumerate(papers):
                    if isinstance(paper, dict):
                        validate_reference_owner(
                            paper,
                            f"{category_path}.papers[{paper_index}]",
                        )

    def validate_recycle_item(item: dict[str, Any], item_path: str) -> None:
        validate_reference_owner(item, item_path)
        nested = item.get("payload")
        if not isinstance(nested, dict):
            return
        recycle_type = str(item.get("type") or "")
        if recycle_type == "section":
            validate_section(nested, f"{item_path}.payload")
        elif recycle_type == "subsection":
            validate_subsection(nested, f"{item_path}.payload")
        else:
            validate_reference_owner(nested, f"{item_path}.payload")

    def validate_section(section: dict[str, Any], section_path: str) -> None:
        for key in ("events", "entries", "recycleBin"):
            items = require_list(section, key, section_path, required=False)
            for item_index, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                item_path = f"{section_path}.{key}[{item_index}]"
                if key == "recycleBin":
                    validate_recycle_item(item, item_path)
                else:
                    validate_reference_owner(item, item_path)
        subsections = require_list(section, "subsections", section_path, required=False)
        for subsection_index, subsection in enumerate(subsections):
            if not isinstance(subsection, dict):
                continue
            validate_subsection(
                subsection,
                f"{section_path}.subsections[{subsection_index}]",
            )

    sections = require_list(payload, "sections", "$", required=True)
    top_level_collections = {
        key: require_list(payload, key, "$", required=False)
        for key in ("paperLibrary", "failureLibrary", "recycleBin", "recentEdits")
    }
    for section_index, section in enumerate(sections):
        if isinstance(section, dict):
            validate_section(section, f"$.sections[{section_index}]")
    for collection in ("paperLibrary", "failureLibrary", "recycleBin"):
        items = top_level_collections[collection]
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            item_path = f"$.{collection}[{index}]"
            if collection == "recycleBin":
                validate_recycle_item(item, item_path)
            else:
                validate_reference_owner(item, item_path)
                nested = item.get("payload")
                if isinstance(nested, dict):
                    validate_reference_owner(nested, f"{item_path}.payload")
    for index, item in enumerate(top_level_collections["recentEdits"]):
        if isinstance(item, dict):
            validate_reference_owner(item, f"$.recentEdits[{index}]")
    return tuple(errors)


@dataclass(frozen=True)
class LegacyWorkspacePlan:
    legacy_id: str
    plan_key: str
    name: str
    description: str
    metadata: dict[str, Any]
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class LegacyEntryPlan:
    legacy_id: str
    workspace_legacy_id: str | None
    workspace_plan_key: str | None
    kind: str
    record_role: str
    title: str
    content: dict[str, Any]
    created_at: str
    updated_at: str
    deleted_at: str | None
    source_path: str


@dataclass(frozen=True)
class LegacyDocumentPlan:
    """A v15 item that the old model itself identifies as Markdown writing."""

    legacy_id: str
    title: str
    markdown: str
    original_source: str
    source_entry_path: str
    workspace_plan_key: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class LegacyMigrationPlan:
    source_version: str
    supported_version: bool
    schema_errors: tuple[str, ...]
    section_count: int
    workspaces: tuple[LegacyWorkspacePlan, ...]
    entries: tuple[LegacyEntryPlan, ...]
    documents: tuple[LegacyDocumentPlan, ...]
    entries_by_kind: dict[str, int]
    entries_by_role: dict[str, int]
    orphan_bindings: tuple[str, ...]
    duplicate_legacy_ids: tuple[str, ...]
    invalid_nodes: int
    base64_assets: int
    unique_base64_assets: int
    decoded_image_bytes: int
    embedded_images_total: int
    unsupported_embedded_images: int
    embedded_image_issues: dict[str, int]
    ambiguous_direction_bindings: tuple[str, ...]
    dangling_relationship_ids: tuple[str, ...]
    ambiguous_relationship_ids: tuple[str, ...]
    type_mismatch_relationship_ids: tuple[str, ...]

    def preview(self, *, section_count: int | None = None) -> dict[str, Any]:
        warnings: list[str] = []
        if self.orphan_bindings:
            warnings.append("orphan direction bindings will become unclassified")
        if self.duplicate_legacy_ids:
            warnings.append("duplicate legacy ids are preserved with distinct source paths")
        if self.ambiguous_direction_bindings:
            warnings.append("ambiguous direction bindings will remain unclassified")
        if self.invalid_nodes:
            warnings.append("non-object legacy nodes were skipped")
        if not self.supported_version:
            warnings.append("snapshot version is not supported for import")
        if self.schema_errors:
            warnings.append("snapshot collection schema contains errors and cannot be imported")
        for issue, count in self.embedded_image_issues.items():
            message = EMBEDDED_IMAGE_WARNING_MESSAGES.get(
                issue, "unsupported embedded images will be replaced with neutral placeholders"
            )
            warnings.append(f"{count} {message}")
        return {
            "source_version": self.source_version,
            "supported_version": self.supported_version,
            "schema_errors": list(self.schema_errors),
            "sections": self.section_count if section_count is None else section_count,
            "directions": len(self.workspaces),
            "entries": len(self.entries),
            "writing_documents": len(self.documents),
            "writing_detection": "explicit_keyandiary_markdown_prefix_only",
            "html_records_kept_for_send_to_writing": sum(
                1
                for entry in self.entries
                if entry.kind in {"note", "draft", "experiment", "literature"}
                and entry.source_path not in {document.source_entry_path for document in self.documents}
            ),
            "subsections": sum(
                1
                for entry in self.entries
                if str(entry.content.get("_migration", {}).get("legacyKind", "")).startswith("subsection:")
            ),
            "entries_by_kind": self.entries_by_kind,
            "entries_by_role": self.entries_by_role,
            "orphan_bindings": len(self.orphan_bindings),
            "orphan_direction_ids": list(self.orphan_bindings),
            "ambiguous_direction_ids": list(self.ambiguous_direction_bindings),
            "duplicate_legacy_ids": list(self.duplicate_legacy_ids),
            "invalid_nodes": self.invalid_nodes,
            "base64_assets": self.base64_assets,
            "extractable_image_occurrences": self.base64_assets,
            "unique_image_blobs": self.unique_base64_assets,
            "decoded_image_bytes": self.decoded_image_bytes,
            "embedded_images_total": self.embedded_images_total,
            "unsupported_embedded_images": self.unsupported_embedded_images,
            "embedded_image_issues": self.embedded_image_issues,
            "relationship_resolution": {
                "dangling_legacy_ids": list(self.dangling_relationship_ids),
                "ambiguous_legacy_ids": list(self.ambiguous_relationship_ids),
                "type_mismatch_legacy_ids": list(self.type_mismatch_relationship_ids),
            },
            "warnings": warnings,
        }


def _annotate_relationships(
    entries: list[LegacyEntryPlan],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """Attach deterministic, semantically checked legacy relationship plans."""

    by_legacy_id: dict[str, list[LegacyEntryPlan]] = {}
    by_source_path: dict[str, LegacyEntryPlan] = {}
    for candidate in entries:
        by_legacy_id.setdefault(candidate.legacy_id, []).append(candidate)
        by_source_path[candidate.source_path] = candidate

    dangling: set[str] = set()
    ambiguous: set[str] = set()
    type_mismatch: set[str] = set()

    def legacy_kind(candidate: LegacyEntryPlan) -> str:
        migration = candidate.content.get("_migration")
        return str(migration.get("legacyKind") or "") if isinstance(migration, dict) else ""

    def migration_metadata(candidate: LegacyEntryPlan) -> dict[str, Any]:
        migration = candidate.content.get("_migration")
        return migration if isinstance(migration, dict) else {}

    def is_reference_target(candidate: LegacyEntryPlan) -> bool:
        return candidate.kind == "literature" and candidate.record_role == "record"

    def is_experiment_target(candidate: LegacyEntryPlan) -> bool:
        return candidate.kind == "experiment" and candidate.record_role == "record"

    def is_subsection_target(candidate: LegacyEntryPlan) -> bool:
        return legacy_kind(candidate).startswith("subsection:")

    def resolve(
        owner: LegacyEntryPlan,
        raw_target: str,
        predicate,
        *,
        exact_source_path: str | None = None,
        parent_source_path: str | None = None,
    ) -> dict[str, str]:
        legacy_target = raw_target.strip()
        candidates = by_legacy_id.get(legacy_target, [])
        if exact_source_path:
            exact = by_source_path.get(exact_source_path)
            if exact is not None and exact.legacy_id == legacy_target:
                if predicate(exact):
                    return {
                        "legacyId": legacy_target,
                        "status": "resolved",
                        "targetSourcePath": exact.source_path,
                    }
                type_mismatch.add(legacy_target)
                return {"legacyId": legacy_target, "status": "type_mismatch"}
        if not candidates:
            dangling.add(legacy_target)
            return {"legacyId": legacy_target, "status": "dangling"}
        semantic = [candidate for candidate in candidates if predicate(candidate)]
        if not semantic:
            type_mismatch.add(legacy_target)
            return {"legacyId": legacy_target, "status": "type_mismatch"}
        if parent_source_path:
            parent_scoped = [
                candidate
                for candidate in semantic
                if migration_metadata(candidate).get("parentSourcePath")
                == parent_source_path
            ]
            if parent_scoped:
                semantic = parent_scoped
        if owner.workspace_plan_key:
            scoped = [
                candidate
                for candidate in semantic
                if candidate.workspace_plan_key == owner.workspace_plan_key
            ]
            if scoped:
                semantic = scoped
        if len(semantic) == 1:
            return {
                "legacyId": legacy_target,
                "status": "resolved",
                "targetSourcePath": semantic[0].source_path,
            }
        ambiguous.add(legacy_target)
        return {"legacyId": legacy_target, "status": "ambiguous"}

    for entry in entries:
        content = entry.content
        migration = content.setdefault("_migration", {})
        if not isinstance(migration, dict):
            migration = {}
            content["_migration"] = migration
        relationship_plan: dict[str, Any] = {}
        issues: list[dict[str, str]] = []

        recycle_metadata = migration.get("recycleMetadata")

        def path_hint(*keys: str) -> str | None:
            for source in (content, migration, recycle_metadata):
                if not isinstance(source, dict):
                    continue
                for key in keys:
                    value = source.get(key)
                    if isinstance(value, str) and value.strip():
                        return value.strip()
            return None

        references = content.get("references")
        if isinstance(references, list):
            reference_plans: list[dict[str, str]] = []
            for reference in references:
                if not isinstance(reference, str) or not reference.strip():
                    continue
                outcome = resolve(entry, reference, is_reference_target)
                reference_plans.append(outcome)
                if outcome["status"] != "resolved":
                    issues.append({"field": "references", **outcome})
            if reference_plans:
                relationship_plan["references"] = reference_plans

        def raw_relation(field: str) -> str | None:
            raw_target = content.get(field)
            if not isinstance(raw_target, str) or not raw_target.strip():
                raw_target = migration.get(field)
            if (
                (not isinstance(raw_target, str) or not raw_target.strip())
                and isinstance(recycle_metadata, dict)
            ):
                raw_target = recycle_metadata.get(field)
            if not isinstance(raw_target, str) or not raw_target.strip():
                return None
            return raw_target

        # Resolve the structural parent first. Its exact source path can then
        # disambiguate duplicate experiment IDs within one research direction.
        resolved_subsection_path = path_hint(
            "sourceSubsectionPath", "subsectionSourcePath"
        )
        for field in ("sourceSubsectionId", "subId"):
            raw_target = raw_relation(field)
            if raw_target is None:
                continue
            outcome = resolve(
                entry,
                raw_target,
                is_subsection_target,
                exact_source_path=resolved_subsection_path,
            )
            relationship_plan[field] = outcome
            if outcome["status"] == "resolved":
                resolved_subsection_path = outcome["targetSourcePath"]
            if outcome["status"] != "resolved":
                issues.append({"field": field, **outcome})

        for field, hint_keys in (
            ("experimentId", ("experimentSourcePath", "targetExperimentSourcePath")),
            ("expId", ("expSourcePath", "experimentSourcePath", "targetExperimentSourcePath")),
        ):
            raw_target = raw_relation(field)
            if raw_target is None:
                continue
            outcome = resolve(
                entry,
                raw_target,
                is_experiment_target,
                exact_source_path=path_hint(*hint_keys),
                parent_source_path=resolved_subsection_path,
            )
            relationship_plan[field] = outcome
            if outcome["status"] != "resolved":
                issues.append({"field": field, **outcome})
        if relationship_plan:
            migration["relationshipPlan"] = relationship_plan
        if issues:
            migration["relationshipIssues"] = issues

    return tuple(sorted(dangling)), tuple(sorted(ambiguous)), tuple(sorted(type_mismatch))


def plan_legacy_snapshot(payload: dict[str, Any], *, now: str) -> LegacyMigrationPlan:
    snapshot = deepcopy(payload) if isinstance(payload, dict) else {}
    schema_errors = _snapshot_schema_errors(snapshot)
    source_version = str(snapshot.get("dataVersion") or snapshot.get("version") or "unknown")
    supported_version = source_version == SUPPORTED_LEGACY_VERSION
    sections = snapshot.get("sections") if isinstance(snapshot.get("sections"), list) else []
    invalid_nodes = sum(1 for item in sections if not isinstance(item, dict))
    indexed_sections = [
        (index, item) for index, item in enumerate(sections) if isinstance(item, dict)
    ]
    directions = [
        (index, item)
        for index, item in indexed_sections
        if item.get("kind") in {"direction", "research-direction"}
    ]
    direction_bindings = {
        index: str(item.get("id") or f"legacy-direction:{index}")
        for index, item in directions
    }
    direction_plan_keys = {
        index: f"workspace:sections[{index}]"
        for index, _item in directions
    }
    direction_occurrences: dict[str, list[tuple[int, str]]] = {}
    for index, legacy_id in direction_bindings.items():
        direction_occurrences.setdefault(legacy_id, []).append(
            (index, direction_plan_keys[index])
        )
    workspace_legacy_by_plan_key = {
        plan_key: direction_bindings[index]
        for index, plan_key in direction_plan_keys.items()
    }
    section_ids = {
        str(item.get("id")) for _, item in indexed_sections if item.get("id")
    }
    workspaces: list[LegacyWorkspacePlan] = []
    entries: list[LegacyEntryPlan] = []
    documents: list[LegacyDocumentPlan] = []
    original_ids: list[str] = []
    orphan_bindings: set[str] = set()
    ambiguous_bindings: set[str] = set()

    for index, direction in directions:
        legacy_id = direction_bindings[index]
        plan_key = direction_plan_keys[index]
        if direction.get("id"):
            original_ids.append(legacy_id)
        created_at = _utc_iso(direction.get("createdAt") or direction.get("updatedAt"), now)
        updated_at = _utc_iso(direction.get("updatedAt"), created_at)
        workspaces.append(LegacyWorkspacePlan(
            legacy_id=legacy_id,
            plan_key=plan_key,
            name=_title(direction, "未命名研究方向"),
            description=str(direction.get("description") or ""),
            metadata={
                "source": "keyDiaryModel",
                "kind": "direction",
                "sourcePath": f"sections[{index}]",
                "workspacePlanKey": plan_key,
            },
            created_at=created_at,
            updated_at=updated_at,
        ))

    def add_entry(
        item: dict[str, Any],
        *,
        kind: str,
        path: str,
        fallback_title: str,
        record_role: str = "record",
        legacy_kind: str | None = None,
        default_workspace_plan_key: str | None = None,
        deleted: bool = False,
        migration_metadata: dict[str, Any] | None = None,
    ) -> None:
        raw_id = str(item.get("id") or "").strip()
        if raw_id:
            original_ids.append(raw_id)
        legacy_id = raw_id or f"legacy-path:{path}"
        explicit_direction = str(item.get("directionId") or "").strip() or None
        source_section = str(
            item.get("sourceSectionId") or item.get("sectionId") or ""
        ).strip() or None
        default_workspace_legacy_id = workspace_legacy_by_plan_key.get(
            default_workspace_plan_key or ""
        )
        workspace_legacy_id: str | None = None
        workspace_plan_key: str | None = None
        if explicit_direction:
            requested_workspace = explicit_direction
            candidates = direction_occurrences.get(explicit_direction, [])
            if (
                default_workspace_plan_key
                and explicit_direction == default_workspace_legacy_id
            ):
                workspace_legacy_id = explicit_direction
                workspace_plan_key = default_workspace_plan_key
            elif len(candidates) == 1:
                workspace_legacy_id = explicit_direction
                workspace_plan_key = candidates[0][1]
            elif len(candidates) > 1:
                ambiguous_bindings.add(explicit_direction)
            else:
                orphan_bindings.add(explicit_direction)
        elif source_section:
            requested_workspace = source_section
            # A record nested under a direction already has an exact structural
            # coordinate.  That coordinate wins even when two directions share
            # the same legacy ID.
            if (
                default_workspace_plan_key
                and source_section == default_workspace_legacy_id
            ):
                workspace_legacy_id = source_section
                workspace_plan_key = default_workspace_plan_key
            else:
                candidates = direction_occurrences.get(source_section, [])
                if len(candidates) == 1:
                    workspace_legacy_id = source_section
                    workspace_plan_key = candidates[0][1]
                elif len(candidates) > 1:
                    ambiguous_bindings.add(source_section)
                elif source_section not in section_ids:
                    # A removed research direction can survive only as a
                    # historical sourceSectionId. Existing fixed sections are
                    # coordinates, not orphaned direction bindings.
                    orphan_bindings.add(source_section)
        else:
            requested_workspace = default_workspace_legacy_id
            workspace_legacy_id = default_workspace_legacy_id
            workspace_plan_key = default_workspace_plan_key
        created_at = _utc_iso(
            item.get("createdAt")
            or item.get("savedAt")
            or item.get("date")
            or item.get("deletedAt"),
            now,
        )
        updated_at = _utc_iso(
            item.get("updatedAt") or item.get("savedAt") or item.get("createdAt"),
            created_at,
        )
        deleted_at = _utc_iso(item.get("deletedAt"), updated_at) if deleted else None
        content = deepcopy(item)
        content["_migration"] = {
            "source": "keyDiaryModel",
            "sourcePath": path,
            "legacyWorkspaceId": requested_workspace,
            "workspacePlanKey": workspace_plan_key,
            "wasInRecycleBin": deleted,
            **deepcopy(migration_metadata or {}),
            "recordRole": record_role,
            "legacyKind": legacy_kind or kind,
        }
        entries.append(LegacyEntryPlan(
            legacy_id=legacy_id,
            workspace_legacy_id=workspace_legacy_id,
            workspace_plan_key=workspace_plan_key,
            kind=kind,
            record_role=record_role,
            title=_title(item, fallback_title),
            content=content,
            created_at=created_at,
            updated_at=updated_at,
            deleted_at=deleted_at,
            source_path=path,
        ))

    def normalize_subsection(subsection_type: str) -> tuple[str, str]:
        normalized = {
            "text": "note",
            "flow": "flow",
            "table": "table",
            "mindmap": "mindmap",
            "draft": "draft",
            "experiment": "experiment",
            "literature": "literature",
            "progress": "progress",
        }.get(subsection_type, subsection_type or "subsection")
        role = "structure" if subsection_type in {"experiment", "literature", "progress"} else "record"
        return normalized, role

    def normalize_recycle(
        recycle_kind: str, content: dict[str, Any]
    ) -> tuple[str, str]:
        leaf_kinds = {
            "schedule-entry": "schedule",
            "experiment-diary-entry": "experiment",
            "literature-diary-entry": "literature",
            "progress-entry": "progress",
            "experiment": "experiment",
            "paper": "literature",
            "paper-library-item": "literature",
            "failure-record": "failure",
        }
        if recycle_kind == "section":
            return "section", "structure"
        if recycle_kind == "subsection":
            normalized, _ = normalize_subsection(str(content.get("type") or "subsection"))
            return normalized, "structure"
        return leaf_kinds.get(recycle_kind, recycle_kind or "item"), "record"

    def add_recycle(
        wrapper: dict[str, Any],
        *,
        path: str,
        default_workspace_plan_key: str | None = None,
    ) -> None:
        payload_value = wrapper.get("payload")
        content = deepcopy(payload_value) if isinstance(payload_value, dict) else deepcopy(wrapper)
        for key in (
            "id",
            "title",
            "createdAt",
            "updatedAt",
            "directionId",
            "sourceSectionId",
            "sectionId",
            "sourceSubsectionId",
            "sourceSubsectionPath",
            "subsectionSourcePath",
            "subId",
            "experimentId",
            "experimentSourcePath",
            "targetExperimentSourcePath",
            "expId",
            "expSourcePath",
            "references",
        ):
            if key not in content and key in wrapper:
                content[key] = wrapper[key]
        if "deletedAt" not in content:
            content["deletedAt"] = wrapper.get("deletedAt") or wrapper.get("createdAt")
        recycle_kind = str(wrapper.get("type") or content.get("type") or "item")
        recycle_metadata = {
            key: deepcopy(value) for key, value in wrapper.items() if key != "payload"
        }
        normalized_kind, record_role = normalize_recycle(recycle_kind, content)
        legacy_kind = (
            f"subsection:{str(content.get('type') or 'unknown')}"
            if recycle_kind == "subsection"
            else f"trash:{recycle_kind}"
        )
        add_entry(
            content,
            kind=normalized_kind,
            record_role=record_role,
            legacy_kind=legacy_kind,
            path=path,
            fallback_title=f"已删除 {recycle_kind}",
            default_workspace_plan_key=default_workspace_plan_key,
            deleted=True,
            migration_metadata={
                "recycleMetadata": recycle_metadata,
                "legacyTrashType": recycle_kind,
            },
        )

    for section_index, section in indexed_sections:
        section_path = f"sections[{section_index}]"
        section_kind = str(section.get("kind") or section.get("type") or "section")
        section_id = str(section.get("id") or "")
        default_workspace_plan_key = direction_plan_keys.get(section_index)
        for collection in ("events", "entries"):
            raw_items = section.get(collection)
            if isinstance(raw_items, list):
                invalid_nodes += sum(1 for item in raw_items if not isinstance(item, dict))
            for item_index, item in _indexed_objects(raw_items):
                entry_kind = {
                    "schedule": "schedule",
                    "experiment-diary": "experiment",
                    "literature-diary": "literature",
                    "progress-hub": "progress",
                }.get(section_kind, section_kind)
                add_entry(
                    item,
                    kind=entry_kind,
                    legacy_kind=section_kind,
                    path=f"{section_path}.{collection}[{item_index}]",
                    fallback_title=f"{section.get('title') or section_kind}记录",
                    default_workspace_plan_key=default_workspace_plan_key,
                    migration_metadata={
                        "sourceSectionId": section_id or None,
                        "sourceCollection": collection,
                    },
                )
        diary_note = section.get("diaryNote")
        if isinstance(diary_note, str) and diary_note.strip():
            add_entry(
                {"id": f"{section_id or section_index}:diary-note", "title": f"{section.get('title') or section_kind}说明", "content": diary_note, "updatedAt": section.get("updatedAt")},
                kind="note",
                legacy_kind=f"section_note:{section_kind}",
                path=f"{section_path}.diaryNote",
                fallback_title="栏目说明",
                default_workspace_plan_key=default_workspace_plan_key,
                migration_metadata={"sourceSectionId": section_id or None},
            )
        subsections = section.get("subsections")
        if isinstance(subsections, list):
            invalid_nodes += sum(1 for item in subsections if not isinstance(item, dict))
        for subsection_index, subsection in _indexed_objects(subsections):
            subsection_path = f"{section_path}.subsections[{subsection_index}]"
            subsection_type = str(subsection.get("type") or "unknown")
            subsection_kind, subsection_role = normalize_subsection(subsection_type)
            add_entry(
                subsection,
                kind=subsection_kind,
                record_role=subsection_role,
                legacy_kind=f"subsection:{subsection_type}",
                path=subsection_path,
                fallback_title="未命名小节",
                default_workspace_plan_key=default_workspace_plan_key,
                migration_metadata={
                    "sourceSectionId": section_id or None,
                    "parentSourcePath": section_path,
                },
            )
            content = subsection.get("content")
            if (
                subsection_type == "text"
                and isinstance(content, str)
                and content.startswith(MARKDOWN_DOCUMENT_PREFIX)
            ):
                created_at = _utc_iso(
                    subsection.get("createdAt") or subsection.get("updatedAt"), now
                )
                documents.append(LegacyDocumentPlan(
                    legacy_id=str(subsection.get("id") or f"legacy-path:{subsection_path}"),
                    title=_title(subsection, "未命名 Markdown 文稿"),
                    markdown=content[len(MARKDOWN_DOCUMENT_PREFIX):],
                    original_source=content,
                    source_entry_path=subsection_path,
                    workspace_plan_key=default_workspace_plan_key,
                    created_at=created_at,
                    updated_at=_utc_iso(subsection.get("updatedAt"), created_at),
                ))
            experiments = subsection.get("experiments")
            if isinstance(experiments, list):
                invalid_nodes += sum(1 for item in experiments if not isinstance(item, dict))
            for experiment_index, experiment in _indexed_objects(experiments):
                add_entry(
                    experiment,
                    kind="experiment",
                    legacy_kind="experiment",
                    path=f"{subsection_path}.experiments[{experiment_index}]",
                    fallback_title="未命名实验",
                    default_workspace_plan_key=default_workspace_plan_key,
                    migration_metadata={
                        "sourceSectionId": section_id or None,
                        "sourceSubsectionId": subsection.get("id"),
                        "sourceSubsectionPath": subsection_path,
                        "parentSourcePath": subsection_path,
                    },
                )
            categories = subsection.get("categories")
            if isinstance(categories, list):
                invalid_nodes += sum(1 for item in categories if not isinstance(item, dict))
            for category_index, category in _indexed_objects(categories):
                papers = category.get("papers")
                if isinstance(papers, list):
                    invalid_nodes += sum(1 for item in papers if not isinstance(item, dict))
                for paper_index, paper in _indexed_objects(papers):
                    add_entry(
                        paper,
                        kind="literature",
                        legacy_kind="paper",
                        path=f"{subsection_path}.categories[{category_index}].papers[{paper_index}]",
                        fallback_title="未命名文献",
                        default_workspace_plan_key=default_workspace_plan_key,
                        migration_metadata={
                            "sourceSectionId": section_id or None,
                            "sourceSubsectionId": subsection.get("id"),
                            "sourceSubsectionPath": subsection_path,
                            "sourceCategoryId": category.get("id"),
                            "parentSourcePath": f"{subsection_path}.categories[{category_index}]",
                        },
                    )
        section_trash = section.get("recycleBin")
        if isinstance(section_trash, list):
            invalid_nodes += sum(1 for item in section_trash if not isinstance(item, dict))
        for trash_index, trash in _indexed_objects(section_trash):
            add_recycle(
                trash,
                path=f"{section_path}.recycleBin[{trash_index}]",
                default_workspace_plan_key=default_workspace_plan_key,
            )

    for collection, kind, record_role, legacy_kind, fallback in (
        ("paperLibrary", "literature", "record", "paper_library_item", "未命名馆藏文献"),
        ("failureLibrary", "failure", "record", "failure_record", "未命名失败记录"),
        ("recentEdits", "activity", "activity", "activity:recent_edit", "历史操作"),
    ):
        raw_items = snapshot.get(collection)
        if isinstance(raw_items, list):
            invalid_nodes += sum(1 for item in raw_items if not isinstance(item, dict))
        for item_index, item in _indexed_objects(raw_items):
            add_entry(
                item,
                kind=kind,
                record_role=record_role,
                legacy_kind=legacy_kind,
                path=f"{collection}[{item_index}]",
                fallback_title=fallback,
            )
    global_trash = snapshot.get("recycleBin")
    if isinstance(global_trash, list):
        invalid_nodes += sum(1 for item in global_trash if not isinstance(item, dict))
    for trash_index, trash in _indexed_objects(global_trash):
        add_recycle(trash, path=f"recycleBin[{trash_index}]")

    relationship_dangling, relationship_ambiguous, relationship_type_mismatch = (
        _annotate_relationships(entries)
    )
    image_inventory = transform_embedded_images(
        snapshot,
        max_image_bytes=MAX_EMBEDDED_RASTER_BYTES,
        max_occurrences=MAX_EMBEDDED_IMAGE_OCCURRENCES,
        max_total_decoded_bytes=MAX_TOTAL_DECODED_IMAGE_BYTES,
    ).stats
    counts = Counter(entry.kind for entry in entries)
    role_counts = Counter(entry.record_role for entry in entries)
    duplicates = tuple(sorted(identifier for identifier, count in Counter(original_ids).items() if count > 1))
    return LegacyMigrationPlan(
        source_version=source_version,
        supported_version=supported_version,
        schema_errors=schema_errors,
        section_count=len(sections),
        workspaces=tuple(workspaces),
        entries=tuple(entries),
        documents=tuple(documents),
        entries_by_kind=dict(sorted(counts.items())),
        entries_by_role=dict(sorted(role_counts.items())),
        orphan_bindings=tuple(sorted(orphan_bindings)),
        duplicate_legacy_ids=duplicates,
        invalid_nodes=invalid_nodes,
        base64_assets=image_inventory.extractable_occurrences,
        unique_base64_assets=image_inventory.unique_blobs,
        decoded_image_bytes=image_inventory.decoded_bytes,
        embedded_images_total=image_inventory.occurrences,
        unsupported_embedded_images=image_inventory.unsupported_occurrences,
        embedded_image_issues=image_inventory.issues,
        ambiguous_direction_bindings=tuple(sorted(ambiguous_bindings)),
        dangling_relationship_ids=relationship_dangling,
        ambiguous_relationship_ids=relationship_ambiguous,
        type_mismatch_relationship_ids=relationship_type_mismatch,
    )
