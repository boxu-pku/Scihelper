from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import sqlite3
import threading

from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.pool import QueuePool

from backend.researchapp import database as database_module
from backend.researchapp.content_store import ContentStore
from backend.researchapp.database import (
    Database,
    DatabaseMigrationError,
    SCHEMA,
    SCHEMA_VERSION,
)
from backend.researchapp.migrations import (
    ALEMBIC_HEAD_REVISION,
    make_alembic_config,
)
from backend.researchapp.migrations.v6_baseline import (
    apply_schema_upgrade as apply_v6_schema_upgrade,
)
from backend.researchapp.migrations.v7_asset_versions import (
    apply_schema_upgrade as apply_v7_schema_upgrade,
)
from backend.researchapp.migrations.v8_asset_versions import (
    apply_schema_upgrade as apply_v8_schema_upgrade,
)
from backend.researchapp.migrations.v9_workspace_assets import (
    apply_schema_upgrade as apply_v9_schema_upgrade,
)
from backend.researchapp.repository import Repository


def test_clean_database_uses_sqlalchemy_engine_and_reaches_alembic_head(
    tmp_path: Path,
) -> None:
    path = tmp_path / "clean.sqlite3"
    database = Database(path)

    assert isinstance(database.engine, Engine)
    assert isinstance(database.engine.pool, QueuePool)
    assert database.engine.pool.size() == 16
    assert database.engine.pool._max_overflow == 0
    assert database.migration_status()["status"] == "not_initialized"

    database.initialize()
    database.initialize()

    status = database.migration_status()
    assert status == {
        "status": "ready",
        "dialect": "sqlite",
        "head_revision": ALEMBIC_HEAD_REVISION,
        "head_revisions": [ALEMBIC_HEAD_REVISION],
        "current_revision": ALEMBIC_HEAD_REVISION,
        "current_revisions": [ALEMBIC_HEAD_REVISION],
        "schema_version": SCHEMA_VERSION,
        "missing_tables": [],
        "missing_columns": {},
    }
    scripts = ScriptDirectory.from_config(
        make_alembic_config(
            database_url=database.engine.url.render_as_string(hide_password=False)
        )
    )
    assert scripts.get_current_head() == ALEMBIC_HEAD_REVISION
    assert scripts.get_revision(ALEMBIC_HEAD_REVISION).module.apply_schema_upgrade is (
        apply_v9_schema_upgrade
    )
    with database.engine.connect() as connection:
        assert MigrationContext.configure(connection).get_current_revision() == ALEMBIC_HEAD_REVISION
        assert inspect(connection).has_table("book_page_notes")
        assert inspect(connection).has_table("notebook_record_versions")
        assert inspect(connection).has_table("question_versions")
        assert inspect(connection).has_table("entry_versions")
        assert inspect(connection).has_table("book_page_versions")
    with database.connect() as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert connection.execute("PRAGMA synchronous").fetchone()[0] == 2


def test_runtime_connection_setup_does_not_repeat_persistent_wal_switch(
    tmp_path: Path,
) -> None:
    connection = sqlite3.connect(":memory:")
    configured_statements: list[str] = []
    connection.set_trace_callback(configured_statements.append)
    try:
        database_module._configure_sqlite_connection(connection, object())
    finally:
        connection.close()

    assert configured_statements == [
        "PRAGMA foreign_keys=ON",
        "PRAGMA synchronous=FULL",
    ]

    database = Database(tmp_path / "runtime-connections.sqlite3")
    database.initialize()
    with database.connect() as connection:
        connection.execute("SELECT 1").fetchone()

    with sqlite3.connect(database.path) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_runtime_pool_bounds_physical_connections_under_concurrent_reads(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "bounded-pool.sqlite3")
    physical_connections = 0
    counter_lock = threading.Lock()

    def count_connection(*_args: object) -> None:
        nonlocal physical_connections
        with counter_lock:
            physical_connections += 1

    event.listen(database.engine, "connect", count_connection)
    database.initialize()

    def read_repeatedly() -> None:
        for _ in range(100):
            with database.connect() as connection:
                assert connection.execute(
                    "SELECT value FROM schema_meta WHERE key='schema_version'"
                ).fetchone()[0] == str(SCHEMA_VERSION)

    with ThreadPoolExecutor(max_workers=12) as executor:
        futures = [executor.submit(read_repeatedly) for _ in range(12)]
        for future in futures:
            future.result(timeout=15)

    assert physical_connections <= 16
    assert database.engine.pool.checkedout() == 0


def test_v6_revision_is_independent_of_future_current_schema_alias(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(database_module, "SCHEMA", "CREATE TABLE future_only(id TEXT);")
    path = tmp_path / "immutable-baseline.sqlite3"
    with sqlite3.connect(path) as connection:
        apply_v6_schema_upgrade(connection)

    with sqlite3.connect(path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert "documents" in tables
    assert "book_page_notes" in tables
    assert "future_only" not in tables


def test_v6_store_upgrades_to_v7_and_backfills_current_learning_asset_versions(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v6-learning-assets.sqlite3"
    timestamp = "2026-07-20T00:00:00.000Z"
    with sqlite3.connect(path) as connection:
        apply_v6_schema_upgrade(connection)
        connection.execute("CREATE TABLE alembic_version(version_num VARCHAR(32) NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES('20260722_01')")
        connection.execute(
            """INSERT INTO notebooks(id,title,created_at,updated_at)
               VALUES('notebook-v6','旧笔记本',?,?)""",
            (timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO notebook_records(
                   id,notebook_id,title,content,asset_refs_json,revision,created_at,updated_at
               ) VALUES('record-v6','notebook-v6','旧记录','批准时内容','[]',3,?,?)""",
            (timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO questions(
                   id,prompt,answer,reference_answer,explanation,asset_refs_json,
                   revision,created_at,updated_at
               ) VALUES('question-v6','旧问题','旧答案','参考','解释','[]',4,?,?)""",
            (timestamp, timestamp),
        )

    database = Database(path)
    assert database.migration_status()["status"] == "needs_upgrade"
    database.initialize()

    assert database.migration_status()["status"] == "ready"
    with sqlite3.connect(path) as connection:
        notebook_version = connection.execute(
            """SELECT revision_number,content,content_hash
               FROM notebook_record_versions WHERE record_id='record-v6'"""
        ).fetchone()
        question_version = connection.execute(
            """SELECT revision_number,prompt,answer,content_hash
               FROM question_versions WHERE question_id='question-v6'"""
        ).fetchone()
        assert notebook_version[:2] == (3, "批准时内容")
        assert len(notebook_version[2]) == 64
        assert question_version[:3] == (4, "旧问题", "旧答案")
        assert len(question_version[3]) == 64
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == str(SCHEMA_VERSION)
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            ALEMBIC_HEAD_REVISION
        )


def test_v7_store_upgrades_to_v8_and_backfills_entry_and_book_page_versions(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v7-source-assets.sqlite3"
    timestamp = "2026-07-30T00:00:00.000Z"
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        apply_v6_schema_upgrade(connection)
        apply_v7_schema_upgrade(connection)
        connection.execute("CREATE TABLE alembic_version(version_num VARCHAR(32) NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES('20260722_02')")
        connection.execute(
            """INSERT INTO entries(
                   id,workspace_id,kind,title,content_json,revision,
                   created_at,updated_at,deleted_at
               ) VALUES('entry-v7',NULL,'experiment','旧记录','{"z":1,"a":2}',3,?,?,NULL)""",
            (timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO books(
                   id,title,audience,goal,status,source_refs_json,content_hash,
                   revision,created_at,updated_at
               ) VALUES('book-v7','旧书','研究者','核验','ready','[]',?,1,?,?)""",
            ("a" * 64, timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO book_chapters(
                   id,book_id,title,summary,position,content_hash,revision,
                   created_at,updated_at
               ) VALUES('chapter-v7','book-v7','旧章','',0,?,1,?,?)""",
            ("b" * 64, timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO book_pages(
                   id,book_id,chapter_id,title,position,status,source_drift_count,
                   content_hash,revision,created_at,updated_at
               ) VALUES('page-v7','book-v7','chapter-v7','旧页',0,'ready',0,?,4,?,?)""",
            ("c" * 64, timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO book_blocks(
                   id,page_id,type,content,content_hash,metadata_json,
                   source_anchors_json,status,revision,position,created_at,updated_at
               ) VALUES('block-v7','page-v7','text','批准时页面','', '{}','[]',
                        'ready',1,0,?,?)""",
            (timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO book_blocks(
                   id,page_id,type,content,content_hash,metadata_json,
                   source_anchors_json,status,revision,position,created_at,updated_at,
                   deleted_at
               ) VALUES('block-v7-deleted','page-v7','text','旧版已删除内容','', '{}','[]',
                        'ready',2,1,?,?,?)""",
            (timestamp, timestamp, timestamp),
        )

    database = Database(path)
    assert database.migration_status()["status"] == "needs_upgrade"
    database.initialize()

    with sqlite3.connect(path) as connection:
        entry_version = connection.execute(
            """SELECT revision_number,content_json,content_hash,created_at
               FROM entry_versions WHERE entry_id='entry-v7'"""
        ).fetchone()
        page_versions = connection.execute(
            """SELECT revision_number,title,content,content_hash,created_at
               FROM book_page_versions
               WHERE page_id='page-v7' ORDER BY revision_number"""
        ).fetchall()
        assert entry_version[:2] == (3, '{"a":2,"z":1}')
        assert len(entry_version[2]) == 64
        assert entry_version[3] == timestamp
        assert [row[:3] for row in page_versions] == [
            (4, "旧页", "批准时页面\n\n旧版已删除内容"),
            (5, "旧页", "批准时页面"),
        ]
        assert all(len(row[3]) == 64 for row in page_versions)
        assert page_versions[0][4] == timestamp
        current_page = connection.execute(
            "SELECT revision,updated_at FROM book_pages WHERE id='page-v7'"
        ).fetchone()
        assert current_page[0] == 5
        assert current_page[1] == page_versions[1][4]
        assert current_page[1] != timestamp
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == str(SCHEMA_VERSION)
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            ALEMBIC_HEAD_REVISION
        )

    repository = Repository(database, ContentStore(tmp_path / "content"))
    repository.initialize()
    legacy_content = "批准时页面\n\n旧版已删除内容"
    legacy_ref = {
        "kind": "book_page",
        "id": "page-v7",
        "title": "旧页",
        "version": timestamp,
        "fingerprint": hashlib.sha256(legacy_content.encode()).hexdigest(),
    }
    resolved_legacy = repository._resolve_asset_ref(legacy_ref)
    assert resolved_legacy["content"] == legacy_content
    assert resolved_legacy["assetRef"]["version"] == "4"
    current_asset = next(
        item
        for item in repository.list_assets()
        if item["kind"] == "book_page" and item["id"] == "page-v7"
    )
    assert current_asset["version"] == "5"
    assert repository._resolve_asset_ref(current_asset)["content"] == "批准时页面"


def test_failed_v8_backfill_rolls_back_schema_version_and_alembic_stamp(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v8-failure.sqlite3"
    timestamp = "2026-07-30T00:00:00.000Z"
    with sqlite3.connect(path) as connection:
        connection.row_factory = sqlite3.Row
        apply_v6_schema_upgrade(connection)
        apply_v7_schema_upgrade(connection)
        connection.execute("CREATE TABLE alembic_version(version_num VARCHAR(32) NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES('20260722_02')")
        connection.execute(
            """INSERT INTO entries(
                   id,kind,title,content_json,created_at,updated_at
               ) VALUES('entry-v7','experiment','回滚记录','{}',?,?)""",
            (timestamp, timestamp),
        )
        connection.executescript(
            """
            CREATE TABLE entry_versions (
                id TEXT PRIMARY KEY,
                entry_id TEXT NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
                revision_number INTEGER NOT NULL,
                legacy_id TEXT,
                workspace_id TEXT,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                content_json TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                deleted_at TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(entry_id, revision_number)
            );
            CREATE TRIGGER reject_v8_snapshot
            BEFORE INSERT ON entry_versions
            BEGIN
                SELECT RAISE(ABORT, 'injected v8 backfill failure');
            END;
            """
        )

    with pytest.raises(DatabaseMigrationError, match="injected v8 backfill failure"):
        Database(path).initialize()

    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            "20260722_02"
        )
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == "7"
        assert connection.execute("SELECT COUNT(*) FROM entry_versions").fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='book_page_versions'"
        ).fetchone()[0] == 0


def test_failed_v7_backfill_rolls_back_schema_version_and_alembic_stamp(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v7-failure.sqlite3"
    timestamp = "2026-07-20T00:00:00.000Z"
    with sqlite3.connect(path) as connection:
        apply_v6_schema_upgrade(connection)
        connection.execute("CREATE TABLE alembic_version(version_num VARCHAR(32) NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES('20260722_01')")
        connection.execute(
            "INSERT INTO notebooks(id,title,created_at,updated_at) VALUES('n','N',?,?)",
            (timestamp, timestamp),
        )
        connection.execute(
            """INSERT INTO notebook_records(
                   id,notebook_id,title,content,created_at,updated_at
               ) VALUES('r','n','R','must roll back',?,?)""",
            (timestamp, timestamp),
        )
        connection.executescript(
            """
            CREATE TABLE notebook_record_versions (
                id TEXT PRIMARY KEY,
                record_id TEXT NOT NULL REFERENCES notebook_records(id) ON DELETE CASCADE,
                revision_number INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                asset_refs_json TEXT NOT NULL DEFAULT '[]',
                content_hash TEXT NOT NULL,
                deleted_at TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(record_id, revision_number)
            );
            CREATE TRIGGER reject_v7_snapshot
            BEFORE INSERT ON notebook_record_versions
            BEGIN
                SELECT RAISE(ABORT, 'injected v7 backfill failure');
            END;
            """
        )

    with pytest.raises(DatabaseMigrationError, match="injected v7 backfill failure"):
        Database(path).initialize()

    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            "20260722_01"
        )
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == "6"
        assert connection.execute("SELECT COUNT(*) FROM notebook_record_versions").fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='question_versions'"
        ).fetchone()[0] == 0


def test_pre_alembic_v6_store_is_normalized_and_baselined_without_data_loss(
    tmp_path: Path,
) -> None:
    path = tmp_path / "legacy-v6.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(SCHEMA)
        connection.execute(
            "INSERT INTO schema_meta(key,value) VALUES('schema_version',?)",
            (str(SCHEMA_VERSION),),
        )
        connection.execute(
            """INSERT INTO documents(
                   id,title,content,content_hash,revision,current_revision_id,
                   created_at,updated_at,deleted_at
               ) VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                "document-old", "旧文档", "# 原文", "sha", 1, "revision-old",
                "2026-01-01T00:00:00.000Z", "2026-01-01T00:00:00.000Z", None,
            ),
        )
        assert "alembic_version" not in {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }

    database = Database(path)
    database.initialize()

    assert database.migration_status()["status"] == "ready"
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT title,content FROM documents WHERE id='document-old'"
        ).fetchone() == ("旧文档", "# 原文")
        assert connection.execute(
            "SELECT assets_json FROM documents WHERE id='document-old'"
        ).fetchone()[0] == "[]"
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            ALEMBIC_HEAD_REVISION
        )


def test_interrupted_unstamped_baseline_is_safe_to_resume(tmp_path: Path) -> None:
    path = tmp_path / "interrupted.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE schema_meta (key TEXT PRIMARY KEY,value TEXT NOT NULL);
            INSERT INTO schema_meta VALUES('schema_version','5');
            CREATE TABLE books (
                id TEXT PRIMARY KEY,title TEXT NOT NULL,audience TEXT NOT NULL DEFAULT '',
                goal TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'draft',
                source_refs_json TEXT NOT NULL DEFAULT '[]',proposal_id TEXT,spine_id TEXT,
                revision INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,deleted_at TEXT
            );
            ALTER TABLE books ADD COLUMN content_hash TEXT NOT NULL DEFAULT '';
            CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL);
            """
        )
        connection.execute(
            "INSERT INTO books VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "book-old", "保留读本", "", "", "draft", "[]", None, None, 1,
                "2026-01-01T00:00:00.000Z", "2026-01-01T00:00:00.000Z", None, "",
            ),
        )

    database = Database(path)
    assert database.migration_status()["status"] == "needs_upgrade"
    database.initialize()
    database.initialize()

    assert database.migration_status()["status"] == "ready"
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT title FROM books").fetchone()[0] == "保留读本"
        assert len(connection.execute("SELECT content_hash FROM books").fetchone()[0]) == 64
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            ALEMBIC_HEAD_REVISION
        )


def test_future_schema_and_unknown_revision_are_refused_without_rewriting(
    tmp_path: Path,
) -> None:
    future_schema = tmp_path / "future-schema.sqlite3"
    with sqlite3.connect(future_schema) as connection:
        connection.execute("CREATE TABLE schema_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        connection.execute("INSERT INTO schema_meta VALUES('schema_version','999')")

    with pytest.raises(DatabaseMigrationError, match="newer than supported"):
        Database(future_schema).initialize()
    with sqlite3.connect(future_schema) as connection:
        assert connection.execute("SELECT value FROM schema_meta").fetchone()[0] == "999"
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='alembic_version'"
        ).fetchone()[0] == 0

    unknown_revision = tmp_path / "unknown-revision.sqlite3"
    with sqlite3.connect(unknown_revision) as connection:
        connection.execute("CREATE TABLE schema_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        connection.execute("INSERT INTO schema_meta VALUES('schema_version','6')")
        connection.execute("CREATE TABLE alembic_version(version_num VARCHAR(32) NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES('future_unknown')")

    database = Database(unknown_revision)
    assert database.migration_status()["status"] == "incompatible"
    with pytest.raises(DatabaseMigrationError, match="not in the packaged migration history"):
        database.initialize()
    with sqlite3.connect(unknown_revision) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone()[0] == (
            "future_unknown"
        )


def test_stamped_partial_schema_fails_closed_instead_of_silently_repairing(
    tmp_path: Path,
) -> None:
    path = tmp_path / "partial.sqlite3"
    database = Database(path)
    database.initialize()
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TABLE book_page_notes")

    status = database.migration_status()
    assert status["status"] == "invalid_schema"
    assert status["missing_tables"] == ["book_page_notes"]
    with pytest.raises(DatabaseMigrationError, match="did not reach"):
        database.initialize()
