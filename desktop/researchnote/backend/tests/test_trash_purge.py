from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

import backend.researchapp.trash as trash_module
from backend.researchapp.content_store import ContentStore
from backend.researchapp.database import Database
from backend.researchapp.errors import Conflict
from backend.researchapp.trash import GC_RECEIPT_FORMAT, TrashPurgeService


NOW = "2026-07-31T00:00:00.000Z"
DELETED = "2026-07-31T01:00:00.000Z"


@pytest.fixture
def trash_service(
    tmp_path: Path,
) -> tuple[TrashPurgeService, Database, ContentStore, Path]:
    database = Database(tmp_path / "researchapp.sqlite3")
    database.initialize()
    content_store = ContentStore(tmp_path / "content")
    content_store.initialize()
    service = TrashPurgeService(
        database,
        content_store,
        data_dir=tmp_path,
        vector_root=tmp_path / "vector-indexes",
    )
    return service, database, content_store, tmp_path


def _knowledge_base(
    connection,
    identifier: str,
    *,
    deleted_at: str | None,
    active_index_version_id: str | None = None,
) -> None:
    connection.execute(
        """INSERT INTO knowledge_bases(
               id,name,description,active_index_version_id,status,revision,
               created_at,updated_at,deleted_at
           ) VALUES(?,?,?,?,'ready',1,?,?,?)""",
        (
            identifier,
            f"base-{identifier}",
            "",
            active_index_version_id,
            NOW,
            NOW,
            deleted_at,
        ),
    )


def _knowledge_source(
    connection,
    *,
    source_id: str,
    base_id: str,
    version_id: str,
    blob_hash: str,
) -> None:
    connection.execute(
        """INSERT INTO knowledge_sources(
               id,knowledge_base_id,filename,media_type,size,current_version_id,
               fingerprint,status,page_count,revision,created_at,updated_at,deleted_at
           ) VALUES(?,?,'source.txt','text/plain',10,?,?,'ready',1,1,?,?,NULL)""",
        (source_id, base_id, version_id, blob_hash, NOW, NOW),
    )
    connection.execute(
        """INSERT INTO knowledge_source_versions(
               id,source_id,version_number,blob_hash,fingerprint,filename,
               media_type,size,extracted_text,text_hash,page_count,status,error,created_at
           ) VALUES(?,?,1,?,?,'source.txt','text/plain',10,'evidence',?,1,'ready',NULL,?)""",
        (version_id, source_id, blob_hash, blob_hash, "e" * 64, NOW),
    )


def _knowledge_index(
    connection,
    *,
    base_id: str,
    index_id: str,
    version: int,
    source_id: str,
    source_version_id: str,
    chunk_id: str,
    search_text: str,
) -> None:
    connection.execute(
        """INSERT INTO knowledge_index_versions(
               id,knowledge_base_id,engine,version,status,document_count,
               chunk_count,error,created_at,activated_at
           ) VALUES(?,?,'hybrid_bm25',?,'ready',1,1,NULL,?,?)""",
        (index_id, base_id, version, NOW, NOW),
    )
    connection.execute(
        """INSERT INTO knowledge_chunks(
               id,index_version_id,source_id,source_version_id,position,page,
               text,search_text,text_hash
           ) VALUES(?,?,?,?,0,1,?,?,?)""",
        (
            chunk_id,
            index_id,
            source_id,
            source_version_id,
            search_text,
            search_text,
            "c" * 64,
        ),
    )
    connection.execute(
        """INSERT INTO knowledge_chunks_fts(chunk_id,index_version_id,search_text)
           VALUES(?,?,?)""",
        (chunk_id, index_id, search_text),
    )


def test_summary_and_purge_preserve_active_rows_and_historical_snapshots(
    trash_service,
) -> None:
    service, database, _content_store, _data_dir = trash_service
    live_notebook = str(uuid4())
    live_record = str(uuid4())
    live_version = str(uuid4())
    deleted_notebook = str(uuid4())
    nested_record = str(uuid4())
    nested_version = str(uuid4())
    deleted_workspace = str(uuid4())
    live_entry = str(uuid4())
    live_entry_version = str(uuid4())
    with database.transaction() as connection:
        connection.execute(
            """INSERT INTO notebooks(
                   id,title,description,revision,created_at,updated_at,deleted_at
               ) VALUES(?,?,'',1,?,?,NULL),(?,?,'',2,?,?,?)""",
            (
                live_notebook,
                "live notebook",
                NOW,
                NOW,
                deleted_notebook,
                "trashed notebook",
                NOW,
                NOW,
                DELETED,
            ),
        )
        connection.execute(
            """INSERT INTO notebook_records(
                   id,notebook_id,title,content,asset_refs_json,revision,
                   created_at,updated_at,deleted_at
               ) VALUES(?,?,?,'active body','[]',2,?,?,NULL),
                       (?,?,?,'nested body','[]',1,?,?,NULL)""",
            (
                live_record,
                live_notebook,
                "live record",
                NOW,
                NOW,
                nested_record,
                deleted_notebook,
                "nested record",
                NOW,
                NOW,
            ),
        )
        connection.execute(
            """INSERT INTO notebook_record_versions(
                   id,record_id,revision_number,title,content,asset_refs_json,
                   content_hash,deleted_at,created_at
               ) VALUES(?,?,1,?,'active historical body','[]',?,?,?),
                       (?,?,1,?,'nested body','[]',?,NULL,?)""",
            (
                live_version,
                live_record,
                "live historical revision",
                "a" * 64,
                DELETED,
                NOW,
                nested_version,
                nested_record,
                "nested revision",
                "b" * 64,
                NOW,
            ),
        )
        connection.execute(
            """INSERT INTO workspaces(
                   id,name,description,metadata_json,revision,created_at,updated_at,deleted_at
               ) VALUES(?,?,'','{}',2,?,?,?)""",
            (deleted_workspace, "trashed workspace", NOW, NOW, DELETED),
        )
        connection.execute(
            """INSERT INTO entries(
                   id,workspace_id,kind,title,content_json,revision,
                   created_at,updated_at,deleted_at
               ) VALUES(?,?,'experiment',?,'{"value":"preserve"}',1,?,?,NULL)""",
            (live_entry, deleted_workspace, "live entry", NOW, NOW),
        )
        connection.execute(
            """INSERT INTO entry_versions(
                   id,entry_id,revision_number,workspace_id,kind,title,content_json,
                   content_hash,deleted_at,created_at
               ) VALUES(?,?,1,?,'experiment',?,'{"value":"preserve"}',?,?,?)""",
            (
                live_entry_version,
                live_entry,
                deleted_workspace,
                "live entry",
                "c" * 64,
                DELETED,
                NOW,
            ),
        )

    first = service.summary()
    second = service.summary()
    assert first == second
    assert first["canPurge"] is True
    assert first["directCounts"] == {"notebooks": 1, "workspaces": 1}
    assert first["dependencyCounts"] == {
        "notebook_record_versions": 1,
        "notebook_records": 1,
    }
    assert first["detachedReferences"] == {"entries.workspace_id": 1}

    result = service.purge(expected_etag=first["etag"])
    assert result["status"] == "completed"
    assert result["database"]["entityRows"] == 4
    with database.connect() as connection:
        assert connection.execute(
            "SELECT title FROM notebooks WHERE id=?", (live_notebook,)
        ).fetchone()["title"] == "live notebook"
        assert connection.execute(
            "SELECT content FROM notebook_records WHERE id=?", (live_record,)
        ).fetchone()["content"] == "active body"
        historical = connection.execute(
            "SELECT deleted_at,content FROM notebook_record_versions WHERE id=?",
            (live_version,),
        ).fetchone()
        assert historical["deleted_at"] == DELETED
        assert historical["content"] == "active historical body"
        entry = connection.execute(
            "SELECT workspace_id,title,content_json,revision FROM entries WHERE id=?",
            (live_entry,),
        ).fetchone()
        assert dict(entry) == {
            "workspace_id": None,
            "title": "live entry",
            "content_json": '{"value":"preserve"}',
            "revision": 2,
        }
        entry_versions = connection.execute(
            """SELECT revision_number,workspace_id,deleted_at
               FROM entry_versions WHERE entry_id=? ORDER BY revision_number""",
            (live_entry,),
        ).fetchall()
        assert [tuple(row) for row in entry_versions] == [
            (1, deleted_workspace, DELETED),
            (2, None, None),
        ]
        assert connection.execute(
            "SELECT COUNT(*) FROM notebooks WHERE id=?", (deleted_notebook,)
        ).fetchone()[0] == 0
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_knowledge_purge_cleans_fts_vector_and_jobs_but_preserves_shared_cas(
    trash_service,
) -> None:
    service, database, content_store, data_dir = trash_service
    deleted_base, live_base = str(uuid4()), str(uuid4())
    deleted_index, live_index = str(uuid4()), str(uuid4())
    deleted_shared_source, deleted_unique_source, live_source = (
        str(uuid4()),
        str(uuid4()),
        str(uuid4()),
    )
    deleted_shared_version, deleted_unique_version, live_version = (
        str(uuid4()),
        str(uuid4()),
        str(uuid4()),
    )
    shared_blob = content_store.put_bytes(b"shared source bytes")
    unique_blob = content_store.put_bytes(b"unique deleted source bytes")
    deleted_job, live_job = str(uuid4()), str(uuid4())
    with database.transaction() as connection:
        _knowledge_base(
            connection,
            deleted_base,
            deleted_at=DELETED,
            active_index_version_id=deleted_index,
        )
        _knowledge_base(
            connection,
            live_base,
            deleted_at=None,
            active_index_version_id=live_index,
        )
        _knowledge_source(
            connection,
            source_id=deleted_shared_source,
            base_id=deleted_base,
            version_id=deleted_shared_version,
            blob_hash=shared_blob,
        )
        _knowledge_source(
            connection,
            source_id=deleted_unique_source,
            base_id=deleted_base,
            version_id=deleted_unique_version,
            blob_hash=unique_blob,
        )
        _knowledge_source(
            connection,
            source_id=live_source,
            base_id=live_base,
            version_id=live_version,
            blob_hash=shared_blob,
        )
        _knowledge_index(
            connection,
            base_id=deleted_base,
            index_id=deleted_index,
            version=1,
            source_id=deleted_shared_source,
            source_version_id=deleted_shared_version,
            chunk_id=str(uuid4()),
            search_text="deleted searchable body",
        )
        _knowledge_index(
            connection,
            base_id=live_base,
            index_id=live_index,
            version=1,
            source_id=live_source,
            source_version_id=live_version,
            chunk_id=str(uuid4()),
            search_text="active searchable body",
        )
        connection.execute(
            """INSERT INTO jobs(
                   id,kind,status,payload_json,result_json,created_at,updated_at
               ) VALUES(?,'knowledge_index','completed',?,NULL,?,?),
                       (?,'knowledge_index','completed',?,NULL,?,?)""",
            (
                deleted_job,
                json.dumps({
                    "knowledge_base_id": deleted_base,
                    "user_body": "正文必须清理",
                }),
                NOW,
                NOW,
                live_job,
                json.dumps({
                    "knowledge_base_id": live_base,
                    "user_body": "活动任务历史",
                }),
                NOW,
                NOW,
            ),
        )

    deleted_vector = data_dir / "vector-indexes" / deleted_index
    live_vector = data_dir / "vector-indexes" / live_index
    deleted_vector.mkdir(parents=True)
    live_vector.mkdir(parents=True)
    (deleted_vector / "vector_store.json").write_bytes(b"deleted vector")
    (live_vector / "vector_store.json").write_bytes(b"active vector")
    backup = data_dir / "backups" / "researchapp-sentinel.zip"
    backup.parent.mkdir()
    backup.write_bytes(b"immutable backup")

    preview = service.summary()
    assert preview["files"]["casBlobs"] == 2
    assert preview["files"]["vectorDirectories"] == 1
    assert preview["ftsRows"] == 1
    assert preview["jobs"]["related"] == 1
    result = service.purge(expected_etag=preview["etag"])

    assert result["status"] == "completed"
    assert result["database"]["ftsRows"] == 1
    assert result["database"]["jobs"] == 1
    assert result["files"]["deletedCasBlobs"] == 1
    assert result["files"]["deletedVectorDirectories"] == 1
    assert result["files"]["preservedItems"] == 1
    assert content_store.has(shared_blob)
    assert not content_store.has(unique_blob)
    assert not deleted_vector.exists()
    assert (live_vector / "vector_store.json").read_bytes() == b"active vector"
    assert backup.read_bytes() == b"immutable backup"
    with database.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM knowledge_bases WHERE id=?", (deleted_base,)
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM knowledge_bases WHERE id=?", (live_base,)
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT search_text FROM knowledge_chunks_fts"
        ).fetchall()[0][0] == "active searchable body"
        assert connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE id=?", (deleted_job,)
        ).fetchone()[0] == 0
        assert json.loads(connection.execute(
            "SELECT payload_json FROM jobs WHERE id=?", (live_job,)
        ).fetchone()[0])["user_body"] == "活动任务历史"
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


@pytest.mark.parametrize("status", ["queued", "running", "waiting_user"])
def test_active_related_jobs_block_purge_without_mutation(
    trash_service,
    status: str,
) -> None:
    service, database, _content_store, _data_dir = trash_service
    document_id, revision_id, job_id = str(uuid4()), str(uuid4()), str(uuid4())
    with database.transaction() as connection:
        connection.execute(
            """INSERT INTO documents(
                   id,title,content,content_hash,revision,current_revision_id,
                   created_at,updated_at,deleted_at,assets_json
               ) VALUES(?,?,'private body',?,2,?,?,?,?, '[]')""",
            (
                document_id,
                "trashed document",
                "d" * 64,
                revision_id,
                NOW,
                NOW,
                DELETED,
            ),
        )
        connection.execute(
            """INSERT INTO document_revisions(
                   id,document_id,revision_number,title,content,content_hash,label,created_at
               ) VALUES(?,?,1,?,'private body',?,'created',?)""",
            (revision_id, document_id, "trashed document", "d" * 64, NOW),
        )
        connection.execute(
            """INSERT INTO jobs(
                   id,kind,status,payload_json,created_at,updated_at
               ) VALUES(?,'ai_edit',?,?,?,?)""",
            (
                job_id,
                status,
                json.dumps({
                    "document_id": document_id,
                    "selection": {"text": "private body"},
                }),
                NOW,
                NOW,
            ),
        )

    preview = service.summary()
    assert preview["canPurge"] is False
    assert preview["jobs"]["active"] == [{
        "id": job_id,
        "kind": "ai_edit",
        "status": status,
    }]
    with pytest.raises(Conflict) as captured:
        service.purge(expected_etag=preview["etag"])
    assert captured.value.code == "trash_jobs_active"
    with database.connect() as connection:
        assert connection.execute(
            "SELECT content FROM documents WHERE id=?", (document_id,)
        ).fetchone()[0] == "private body"
        assert connection.execute(
            "SELECT status FROM jobs WHERE id=?", (job_id,)
        ).fetchone()[0] == status
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_file_failures_write_durable_receipt_and_retry_without_touching_backups(
    trash_service,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, database, content_store, data_dir = trash_service
    deleted_base = str(uuid4())
    source_id, version_id, index_id = str(uuid4()), str(uuid4()), str(uuid4())
    blob = content_store.put_bytes(b"delete after retry")
    with database.transaction() as connection:
        _knowledge_base(
            connection,
            deleted_base,
            deleted_at=DELETED,
            active_index_version_id=index_id,
        )
        _knowledge_source(
            connection,
            source_id=source_id,
            base_id=deleted_base,
            version_id=version_id,
            blob_hash=blob,
        )
        _knowledge_index(
            connection,
            base_id=deleted_base,
            index_id=index_id,
            version=1,
            source_id=source_id,
            source_version_id=version_id,
            chunk_id=str(uuid4()),
            search_text="gc failure body",
        )
    vector_directory = data_dir / "vector-indexes" / index_id
    vector_directory.mkdir(parents=True)
    (vector_directory / "vector_store.json").write_bytes(b"delete after retry")
    backup = data_dir / "backups" / "preserved.zip"
    backup.parent.mkdir()
    backup.write_bytes(b"backup remains byte-identical")

    real_blob_delete = content_store.delete_blob
    real_vector_delete = trash_module.discard_vector_artifact

    def fail_blob(_digest: str) -> tuple[int, int]:
        raise PermissionError("injected CAS failure")

    def fail_vector(_root: str | Path, _identifier: str) -> tuple[int, int]:
        raise PermissionError("injected vector failure")

    monkeypatch.setattr(content_store, "delete_blob", fail_blob)
    monkeypatch.setattr(trash_module, "discard_vector_artifact", fail_vector)
    preview = service.summary()
    result = service.purge(expected_etag=preview["etag"])

    assert result["status"] == "pending_gc"
    assert result["files"]["pendingItems"] == 2
    assert content_store.has(blob)
    assert vector_directory.is_dir()
    assert backup.read_bytes() == b"backup remains byte-identical"
    receipt = json.loads(service.receipt_path.read_text(encoding="utf-8"))
    assert receipt["format"] == GC_RECEIPT_FORMAT
    assert {item["attempts"] for item in receipt["items"]} == {1}
    assert "gc failure body" not in service.receipt_path.read_text(encoding="utf-8")
    with database.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM knowledge_bases WHERE id=?", (deleted_base,)
        ).fetchone()[0] == 0

    monkeypatch.setattr(content_store, "delete_blob", real_blob_delete)
    monkeypatch.setattr(trash_module, "discard_vector_artifact", real_vector_delete)
    retried = service.retry_pending_gc()
    assert retried["pendingItems"] == 0
    assert retried["deletedCasBlobs"] == 1
    assert retried["deletedVectorDirectories"] == 1
    assert not service.receipt_path.exists()
    assert not content_store.has(blob)
    assert not vector_directory.exists()
    assert backup.read_bytes() == b"backup remains byte-identical"
    assert service.retry_pending_gc()["pendingItems"] == 0


def test_gc_path_validation_never_follows_backup_symlinks(tmp_path: Path) -> None:
    content_store = ContentStore(tmp_path / "content")
    content_store.initialize()
    digest = content_store.digest(b"backup sentinel")
    backup_cas_root = tmp_path / "backups" / "cas"
    backup_blob = backup_cas_root / digest[:2] / digest[2:]
    backup_blob.parent.mkdir(parents=True)
    backup_blob.write_bytes(b"backup sentinel")
    content_store.blob_root.rmdir()
    try:
        content_store.blob_root.symlink_to(backup_cas_root, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symbolic links are unavailable: {error}")

    with pytest.raises(OSError, match="symbolic link"):
        content_store.delete_blob(digest)
    assert backup_blob.read_bytes() == b"backup sentinel"

    index_id = str(uuid4())
    backup_vector = tmp_path / "backups" / "vectors" / index_id
    backup_vector.mkdir(parents=True)
    vector_sentinel = backup_vector / "vector_store.json"
    vector_sentinel.write_bytes(b"backup vector")
    vector_root = tmp_path / "vector-indexes"
    vector_root.symlink_to(backup_vector.parent, target_is_directory=True)
    with pytest.raises(OSError, match="root must not be a symbolic link"):
        trash_module.discard_vector_artifact(vector_root, index_id)
    assert vector_sentinel.read_bytes() == b"backup vector"
