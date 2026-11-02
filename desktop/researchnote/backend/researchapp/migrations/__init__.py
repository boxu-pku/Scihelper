"""Alembic runtime configuration for ResearchApp's embedded SQLite store."""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config


ALEMBIC_HEAD_REVISION = "20260731_02"


def script_location() -> Path:
    """Return the migration tree shipped with source, wheels and native apps."""

    return Path(__file__).resolve().parent


def make_alembic_config(*, database_url: str, connection: object | None = None) -> Config:
    """Build an in-process Alembic config without a cwd-dependent ini file."""

    config = Config()
    config.set_main_option("script_location", str(script_location()))
    config.set_main_option("sqlalchemy.url", database_url)
    # Native release bundles carry sourceless migration bytecode so the app
    # does not expose arbitrary Python source. Source and wheel installs keep
    # normal .py revisions; Alembic prefers those when both forms exist.
    config.set_main_option("sourceless", "true")
    if connection is not None:
        config.attributes["connection"] = connection
    return config


__all__ = ["ALEMBIC_HEAD_REVISION", "make_alembic_config", "script_location"]
