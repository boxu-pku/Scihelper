"""Research-direction links for reusable v2 assets introduced by schema v9.

This module is versioned migration code. Keep its DDL and legacy-writing
backfill semantics immutable after revision ``20260731_02`` ships.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from .v8_asset_versions import (
    EXPECTED_SCHEMA_TABLES as EXPECTED_SCHEMA_TABLES_V8,
    REQUIRED_SCHEMA_COLUMNS as REQUIRED_SCHEMA_COLUMNS_V8,
    SCHEMA_V8,
)


SCHEMA_VERSION_V9 = 9
SCHEMA_VERSION = SCHEMA_VERSION_V9

SCHEMA_V9_DELTA = """
CREATE TABLE IF NOT EXISTS workspace_asset_links (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    asset_kind TEXT NOT NULL CHECK(
        asset_kind IN ('document','knowledge_base','notebook','question','book')
    ),
    asset_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id, asset_kind, asset_id)
);
CREATE INDEX IF NOT EXISTS workspace_asset_links_asset_idx
    ON workspace_asset_links(asset_kind, asset_id, workspace_id);
"""

SCHEMA_V9 = SCHEMA_V8 + "\n" + SCHEMA_V9_DELTA
SCHEMA = SCHEMA_V9

EXPECTED_SCHEMA_TABLES = frozenset({
    *EXPECTED_SCHEMA_TABLES_V8,
    *re.findall(
        r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+([a-z][a-z0-9_]*)",
        SCHEMA_V9_DELTA,
        flags=re.IGNORECASE,
    ),
})

REQUIRED_SCHEMA_COLUMNS: dict[str, frozenset[str]] = {
    **REQUIRED_SCHEMA_COLUMNS_V8,
    "workspace_asset_links": frozenset({
        "workspace_id", "asset_kind", "asset_id", "created_at",
    }),
}


class DatabaseMigrationError(RuntimeError):
    """The workspace asset relation cannot be installed safely."""


def _iter_sql_statements(script: str):
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            buffer = ""
            if statement:
                yield statement
    if buffer.strip():
        raise DatabaseMigrationError("packaged v9 SQLite schema contains an incomplete statement")


def _legacy_workspace_ids(asset: Any) -> set[str]:
    if not isinstance(asset, dict):
        return set()
    legacy = asset.get("legacyImport")
    if not isinstance(legacy, dict):
        return set()
    result: set[str] = set()
    workspace_id = legacy.get("workspaceId")
    if isinstance(workspace_id, str) and workspace_id:
        result.add(workspace_id)
    workspace_ids = legacy.get("workspaceIds")
    if isinstance(workspace_ids, list):
        result.update(
            value for value in workspace_ids
            if isinstance(value, str) and value
        )
    return result


def _backfill_legacy_writing_links(connection: sqlite3.Connection) -> None:
    active_workspaces = {
        str(row[0])
        for row in connection.execute(
            "SELECT id FROM workspaces WHERE deleted_at IS NULL"
        ).fetchall()
    }
    for document_id, assets_json, created_at in connection.execute(
        "SELECT id,assets_json,created_at FROM documents ORDER BY id"
    ).fetchall():
        try:
            assets = json.loads(assets_json or "[]")
        except (TypeError, ValueError) as error:
            raise DatabaseMigrationError(
                f"document {document_id} has invalid assets_json"
            ) from error
        workspace_ids: set[str] = set()
        if isinstance(assets, list):
            for asset in assets:
                workspace_ids.update(_legacy_workspace_ids(asset))
        for workspace_id in sorted(workspace_ids & active_workspaces):
            connection.execute(
                """INSERT OR IGNORE INTO workspace_asset_links(
                       workspace_id,asset_kind,asset_id,created_at
                   ) VALUES(?,'document',?,?)""",
                (workspace_id, document_id, created_at),
            )


def apply_schema_upgrade(connection: sqlite3.Connection) -> None:
    """Install v9 and retain explicit direction metadata from imported writing."""

    if not isinstance(connection, sqlite3.Connection):
        raise DatabaseMigrationError("Alembic did not provide a SQLite DB-API connection")
    try:
        for statement in _iter_sql_statements(SCHEMA_V9_DELTA):
            connection.execute(statement)
        _backfill_legacy_writing_links(connection)
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key,value) VALUES('schema_version',?)",
            (str(SCHEMA_VERSION_V9),),
        )
    except sqlite3.Error as error:
        raise DatabaseMigrationError(f"schema v9 upgrade failed: {error}") from error

