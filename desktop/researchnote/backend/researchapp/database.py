"""SQLAlchemy-managed SQLite connections and Alembic schema lifecycle.

ResearchApp remains a daemon-free local SQLite application. SQLAlchemy 2 owns
connection creation, inspection and lifecycle, while repositories keep their
explicit SQLite SQL and ``BEGIN IMMEDIATE`` transaction boundary. Historical
schema implementations live in immutable versioned Alembic modules.
"""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from alembic import command
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine, URL
from sqlalchemy.pool import NullPool, QueuePool

from .migrations import ALEMBIC_HEAD_REVISION, make_alembic_config
from .migrations.v9_workspace_assets import (
    EXPECTED_SCHEMA_TABLES,
    REQUIRED_SCHEMA_COLUMNS,
    SCHEMA,
    SCHEMA_VERSION,
)


class DatabaseMigrationError(RuntimeError):
    """The local store cannot be safely brought to the packaged Alembic head."""


class _EngineSQLiteConnection:
    """DB-API facade that gives Engine raw connections sqlite3 context semantics."""

    def __init__(self, connection: Any):
        self._connection = connection

    @property
    def driver_connection(self) -> sqlite3.Connection:
        return self._connection.driver_connection

    def __getattr__(self, name: str) -> Any:
        return getattr(self._connection, name)

    def __enter__(self) -> "_EngineSQLiteConnection":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        try:
            if exc_type is None:
                self._connection.commit()
            else:
                self._connection.rollback()
        finally:
            self._connection.close()
        return False


def _configure_sqlite_connection(
    dbapi_connection: sqlite3.Connection,
    _connection_record: object,
) -> None:
    # Disable sqlite3's legacy transaction control. SQLAlchemy's ``begin``
    # event below then emits a real BEGIN before Alembic DDL, making schema,
    # backfill and revision stamping one rollback-safe SQLite transaction.
    # Repository writes already use an explicit BEGIN IMMEDIATE on raw
    # connections and continue to own their transaction boundary.
    dbapi_connection.isolation_level = None
    dbapi_connection.row_factory = sqlite3.Row
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA synchronous=FULL")
    finally:
        cursor.close()


def _begin_sqlite_transaction(connection: Any) -> None:
    connection.exec_driver_sql("BEGIN")


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.engine: Engine = create_engine(
            URL.create("sqlite+pysqlite", database=str(self.path)),
            connect_args={"timeout": 30, "check_same_thread": False},
            poolclass=QueuePool,
            pool_size=16,
            max_overflow=0,
            pool_timeout=10,
            pool_use_lifo=True,
        )
        event.listen(self.engine, "connect", _configure_sqlite_connection)
        event.listen(self.engine, "begin", _begin_sqlite_transaction)

    def _config(self):
        return make_alembic_config(
            database_url=self.engine.url.render_as_string(hide_password=False).replace("%", "%%")
        )

    def _script_directory(self) -> ScriptDirectory:
        scripts = ScriptDirectory.from_config(self._config())
        heads = scripts.get_heads()
        if heads != [ALEMBIC_HEAD_REVISION]:
            raise DatabaseMigrationError(
                f"packaged Alembic head mismatch: expected {ALEMBIC_HEAD_REVISION}, got {heads}"
            )
        return scripts

    def initialize(self) -> None:
        """Upgrade to Alembic head, then fail closed unless inspection is exact."""

        self.path.parent.mkdir(parents=True, exist_ok=True)
        before = self.migration_status()
        schema_version = before.get("schema_version")
        if isinstance(schema_version, int) and schema_version > SCHEMA_VERSION:
            raise DatabaseMigrationError(
                f"database schema {schema_version} is newer than supported schema {SCHEMA_VERSION}"
            )
        if before["status"] == "incompatible":
            raise DatabaseMigrationError(
                "database Alembic revision is not in the packaged migration history"
            )
        if before["status"] == "error":
            raise DatabaseMigrationError(
                f"database cannot be inspected safely: {before.get('error', 'unknown error')}"
            )

        # journal_mode persists in the SQLite file. Reissuing the mode switch
        # from every short-lived connection can wait behind an active writer.
        # Under concurrent sync endpoints those waits consume the AnyIO worker
        # pool and make every database-backed route appear hung while /health
        # still answers. Establish WAL once, before the service starts serving
        # requests, and keep per-connection pragmas limited to connection-local
        # settings in _configure_sqlite_connection.
        try:
            with sqlite3.connect(self.path, timeout=30, isolation_level=None) as connection:
                journal_mode = connection.execute("PRAGMA journal_mode").fetchone()
                if journal_mode is None or str(journal_mode[0]).lower() != "wal":
                    journal_mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()
        except sqlite3.Error as error:
            raise DatabaseMigrationError(f"could not enable SQLite WAL mode: {error}") from error
        if journal_mode is None or str(journal_mode[0]).lower() != "wal":
            actual = journal_mode[0] if journal_mode is not None else None
            raise DatabaseMigrationError(f"SQLite WAL mode was not enabled: {actual}")

        config = self._config()
        try:
            with self.engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
        except Exception as error:
            raise DatabaseMigrationError(f"Alembic upgrade failed: {error}") from error

        after = self.migration_status()
        if after["status"] != "ready":
            raise DatabaseMigrationError(
                "database did not reach the packaged Alembic head: "
                f"current={after.get('current_revisions')}, "
                f"missing_tables={after.get('missing_tables')}, "
                f"missing_columns={after.get('missing_columns')}"
            )

    def migration_status(self) -> dict[str, Any]:
        """Inspect current/head/schema state through SQLAlchemy without writes."""

        try:
            scripts = self._script_directory()
            head_revisions = scripts.get_heads()
            known_revisions = {script.revision for script in scripts.walk_revisions()}
        except Exception as error:
            return {
                "status": "error",
                "dialect": "sqlite",
                "head_revision": ALEMBIC_HEAD_REVISION,
                "head_revisions": [ALEMBIC_HEAD_REVISION],
                "current_revision": None,
                "current_revisions": [],
                "schema_version": None,
                "missing_tables": [],
                "missing_columns": {},
                "error": f"migration scripts unavailable: {error}",
            }

        base: dict[str, Any] = {
            "dialect": "sqlite",
            "head_revision": head_revisions[0],
            "head_revisions": head_revisions,
            "current_revision": None,
            "current_revisions": [],
            "schema_version": None,
            "missing_tables": [],
            "missing_columns": {},
        }
        if not self.path.is_file():
            return {"status": "not_initialized", **base}

        uri = f"{self.path.as_uri()}?mode=ro"

        def read_only_connection() -> sqlite3.Connection:
            connection = sqlite3.connect(uri, uri=True, timeout=5)
            connection.execute("PRAGMA query_only=ON")
            return connection

        inspection_engine = create_engine(
            "sqlite+pysqlite://",
            creator=read_only_connection,
            poolclass=NullPool,
        )
        try:
            with inspection_engine.connect() as connection:
                inspector = inspect(connection)
                tables = set(inspector.get_table_names())
                current_revisions = list(
                    MigrationContext.configure(connection).get_current_heads()
                )
                schema_version: int | None = None
                if "schema_meta" in tables:
                    row = connection.exec_driver_sql(
                        "SELECT value FROM schema_meta WHERE key='schema_version'"
                    ).fetchone()
                    if row is not None:
                        try:
                            schema_version = int(str(row[0]))
                        except (TypeError, ValueError):
                            schema_version = None
                missing_tables = sorted(EXPECTED_SCHEMA_TABLES - tables)
                missing_columns: dict[str, list[str]] = {}
                for table, required in REQUIRED_SCHEMA_COLUMNS.items():
                    if table not in tables:
                        continue
                    actual = {str(column["name"]) for column in inspector.get_columns(table)}
                    missing = sorted(required - actual)
                    if missing:
                        missing_columns[table] = missing
        except Exception as error:
            return {"status": "error", **base, "error": str(error)}
        finally:
            inspection_engine.dispose()

        result = {
            **base,
            "current_revision": current_revisions[0] if len(current_revisions) == 1 else None,
            "current_revisions": current_revisions,
            "schema_version": schema_version,
            "missing_tables": missing_tables,
            "missing_columns": missing_columns,
        }
        if any(revision not in known_revisions for revision in current_revisions):
            status = "incompatible"
        elif current_revisions != head_revisions:
            status = "needs_upgrade"
        elif schema_version != SCHEMA_VERSION or missing_tables or missing_columns:
            status = "invalid_schema"
        else:
            status = "ready"
        return {"status": status, **result}

    def connect(self) -> _EngineSQLiteConnection:
        connection = self.engine.raw_connection()
        if not isinstance(connection.driver_connection, sqlite3.Connection):
            connection.close()
            raise DatabaseMigrationError("SQLAlchemy did not create a SQLite DB-API connection")
        return _EngineSQLiteConnection(connection)

    @contextmanager
    def transaction(self, *, immediate: bool = True) -> Iterator[_EngineSQLiteConnection]:
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def backup_to(self, destination: str | Path) -> Path:
        target = Path(destination).resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        source_connection = self.connect()
        target_connection = sqlite3.connect(target)
        try:
            source_connection.backup(target_connection)
        finally:
            target_connection.close()
            source_connection.close()
        return target
