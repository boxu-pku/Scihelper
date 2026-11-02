from __future__ import annotations

import json
from pathlib import Path
import re
import sqlite3

from backend.researchapp.backup import RAW_SNAPSHOT_FORMAT, verify_raw_snapshot
from backend.researchapp.cli import build_parser, command_doctor, main
from backend.researchapp.config import Settings
from backend.researchapp.content_store import ContentStore
from backend.researchapp.database import Database
from backend.researchapp.frontend import resolve_frontend_dist
from backend.researchapp.migrations import ALEMBIC_HEAD_REVISION
from backend.researchapp.providers import ProviderProbeResult
from backend.researchapp.repository import Repository
from backend.researchapp.secrets import SecretStore
from backend.tests.test_database_upgrade import V5_BOOK_SCHEMA


class MemoryKeyring:
    def __init__(self):
        self.values = {}

    def get_password(self, service, username):
        return self.values.get((service, username))

    def set_password(self, service, username, password):
        self.values[(service, username)] = password

    def delete_password(self, service, username):
        self.values.pop((service, username), None)


class ReadyProbe:
    def probe(self, *, profile, api_key):
        assert api_key
        return ProviderProbeResult(
            status="ready",
            configured=True,
            reachable=True,
            chat_status="ready",
            embedding_status="ready",
            checked_at="2026-07-22T12:00:00.000Z",
            latency_ms=5,
            detail="只读模型目录诊断通过。",
            http_status=200,
        )


def test_cli_init_doctor_and_backup(tmp_path: Path, capsys) -> None:
    data_dir = tmp_path / "data"
    assert main(["--data-dir", str(data_dir), "init"]) == 0
    initialized = json.loads(capsys.readouterr().out)
    assert initialized["status"] == "initialized"
    assert re.fullmatch(r"[0-9a-f]{64}", initialized["data_root_fingerprint"])
    assert (data_dir / "researchapp.sqlite3").exists()

    assert main(["--data-dir", str(data_dir), "doctor"]) == 0
    doctor = json.loads(capsys.readouterr().out)
    assert doctor["checks"]["data_dir"]["fingerprint"] == initialized["data_root_fingerprint"]
    assert doctor["checks"]["deeptutor"]["commit"] == "b728354"
    assert doctor["checks"]["llama_index"]["status"] in {"not_installed", "needs_key"}
    assert doctor["checks"]["database"]["status"] == "ready"
    assert doctor["checks"]["database"]["current_revision"] == ALEMBIC_HEAD_REVISION
    assert doctor["checks"]["database"]["head_revision"] == ALEMBIC_HEAD_REVISION
    assert doctor["checks"]["database"]["sqlalchemy_version"].startswith("2.")
    assert doctor["checks"]["database"]["alembic_runtime_version"]

    archive = tmp_path / "backup.zip"
    assert main(["--data-dir", str(data_dir), "backup", str(archive)]) == 0
    backup_result = json.loads(capsys.readouterr().out)
    assert backup_result["status"] == "created"
    assert backup_result["data_root_fingerprint"] == initialized["data_root_fingerprint"]
    assert archive.exists()


def test_cli_doctor_probes_current_profiles_and_embedding_without_leaking_secret(
    tmp_path: Path, capsys
) -> None:
    settings = Settings.from_environment(tmp_path / "provider-doctor")
    repository = Repository(Database(settings.database_path), ContentStore(settings.content_dir))
    repository.initialize()
    profile = repository.put_model_profile(
        "cloud-doctor",
        name="Cloud doctor",
        provider="openai_compatible",
        base_url="https://models.example.test/v1",
        model="chat-model",
        embedding_model="embed-model",
        enabled=True,
    )
    secret = "doctor-secret-must-never-leak"
    store = SecretStore(MemoryKeyring(), {})
    store.set(
        profile["id"], secret,
        provider=profile["provider"], base_url=profile["base_url"],
    )

    assert command_doctor(
        settings,
        secret_store=store,
        provider_probe=ReadyProbe(),
    ) == 0
    raw = capsys.readouterr().out
    assert secret not in raw
    report = json.loads(raw)
    provider_checks = report["checks"]["providers"]
    assert provider_checks["status"] == "ready"
    assert provider_checks["ready_count"] == 1
    assert provider_checks["profiles"][0]["status"] == "ready"
    assert provider_checks["profiles"][0]["embedding_status"] == "ready"
    assert provider_checks["profiles"][0]["secret"] == {
        "configured": True,
        "source": "keyring",
    }
    assert report["checks"]["llama_index"]["status"] in {"ready", "not_installed"}


def test_doctor_reports_legacy_schema_without_upgrading_it(tmp_path: Path, capsys) -> None:
    data_dir = tmp_path / "legacy"
    data_dir.mkdir()
    database_path = data_dir / "researchapp.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE schema_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        connection.execute("INSERT INTO schema_meta VALUES('schema_version','5')")

    assert main(["--data-dir", str(data_dir), "doctor"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "error"
    assert report["checks"]["database"]["status"] == "needs_upgrade"
    assert report["checks"]["database"]["schema_version"] == 5
    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='alembic_version'"
        ).fetchone()[0] == 0


def test_start_defaults_to_separate_ui_and_api_ports() -> None:
    args = build_parser().parse_args(["start"])
    assert args.web_port == 3782
    assert args.api_port == 8001


def test_frontend_dist_explicit_path_must_contain_index(tmp_path: Path) -> None:
    bundle = tmp_path / "frontend"
    bundle.mkdir()
    try:
        resolve_frontend_dist(bundle)
    except FileNotFoundError as error:
        assert str(bundle / "index.html") in str(error)
    else:
        raise AssertionError("missing frontend index must be rejected")

    (bundle / "index.html").write_text("<main>release</main>", encoding="utf-8")
    assert resolve_frontend_dist(bundle) == bundle.resolve()


def test_cli_backup_uses_unique_utc_timestamp_name_by_default(tmp_path: Path, capsys) -> None:
    data_dir = tmp_path / "data"
    assert main(["--data-dir", str(data_dir), "init"]) == 0
    capsys.readouterr()

    archives: list[Path] = []
    for _ in range(2):
        assert main(["--data-dir", str(data_dir), "backup"]) == 0
        result = json.loads(capsys.readouterr().out)
        archives.append(Path(result["archive"]))

    assert archives[0] != archives[1]
    for archive in archives:
        assert archive.parent == (data_dir / "backups").resolve()
        assert re.fullmatch(
            r"researchapp-backup-\d{8}T\d{6}\.\d{6}Z\.zip",
            archive.name,
        )
        assert archive.is_file()


def test_cli_restore_requires_explicit_target_and_yes(tmp_path: Path, capsys) -> None:
    source = tmp_path / "source"
    archive = tmp_path / "portable.zip"
    assert main(["--data-dir", str(source), "init"]) == 0
    capsys.readouterr()
    source_repository = Repository(
        Database(source / "researchapp.sqlite3"),
        ContentStore(source / "content"),
    )
    source_workspace = source_repository.create_workspace("待恢复方向")
    assert main(["--data-dir", str(source), "backup", str(archive)]) == 0
    capsys.readouterr()

    target = tmp_path / "target"
    target.mkdir()
    marker = target / ".http-session-token"
    marker.write_text("existing-session", encoding="utf-8")

    assert main(["--data-dir", str(target), "restore", str(archive)]) == 2
    assert "--yes" in capsys.readouterr().err
    assert marker.read_text(encoding="utf-8") == "existing-session"

    assert main(["restore", str(archive), "--yes"]) == 2
    assert "explicit --data-dir" in capsys.readouterr().err

    assert main(["--data-dir", str(target), "restore", str(archive), "--yes"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "staged"
    assert result["restart_required"] is True
    assert Path(result["archive"]).parent == (target / "backups").resolve()
    assert (target / "runtime" / "pending-restore.json").is_file()
    assert marker.read_text(encoding="utf-8") == "existing-session"

    assert main(["--data-dir", str(target), "init"]) == 0
    capsys.readouterr()
    assert not (target / "runtime" / "pending-restore.json").exists()
    assert (target / "runtime" / "last-restore.json").is_file()
    restored = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    assert source_workspace["name"] in {
        item["name"] for item in restored.list_workspaces()
    }
    assert marker.read_text(encoding="utf-8") == "existing-session"


def test_cli_backup_of_old_schema_is_raw_and_does_not_upgrade(
    tmp_path: Path,
    capsys,
) -> None:
    data_dir = tmp_path / "old-schema"
    data_dir.mkdir()
    database_path = data_dir / "researchapp.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(V5_BOOK_SCHEMA)
        connection.execute(
            "CREATE TABLE legacy_marker(id TEXT PRIMARY KEY,value TEXT NOT NULL)"
        )
        connection.execute("INSERT INTO legacy_marker VALUES('only','preserve me')")

    archive = tmp_path / "old-schema.zip"
    assert main(["--data-dir", str(data_dir), "backup", str(archive)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["format"] == RAW_SNAPSHOT_FORMAT
    assert result["requires_upgrade"] is True
    assert result["database_status"] == "needs_upgrade"
    assert verify_raw_snapshot(archive)["manifest"]["schema_version"] == 5
    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0] == "5"
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='alembic_version'"
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT value FROM legacy_marker WHERE id='only'"
        ).fetchone()[0] == "preserve me"


def test_cli_init_snapshots_old_schema_once_before_upgrade(
    tmp_path: Path,
    capsys,
) -> None:
    data_dir = tmp_path / "upgrade"
    data_dir.mkdir()
    database_path = data_dir / "researchapp.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(V5_BOOK_SCHEMA)
        connection.execute(
            "CREATE TABLE legacy_marker(id TEXT PRIMARY KEY,value TEXT NOT NULL)"
        )
        connection.execute("INSERT INTO legacy_marker VALUES('only','preserve me')")

    assert main(["--data-dir", str(data_dir), "init"]) == 0
    capsys.readouterr()
    snapshots = list((data_dir / "backups").glob("pre-upgrade-schema-5-*.zip"))
    assert len(snapshots) == 1
    verify_raw_snapshot(snapshots[0])
    assert Database(database_path).migration_status()["status"] == "ready"
    with sqlite3.connect(database_path) as connection:
        assert connection.execute(
            "SELECT value FROM legacy_marker WHERE id='only'"
        ).fetchone()[0] == "preserve me"

    assert main(["--data-dir", str(data_dir), "init"]) == 0
    capsys.readouterr()
    assert list((data_dir / "backups").glob("pre-upgrade-schema-5-*.zip")) == snapshots


def test_cli_restore_accepts_raw_v5_snapshot_and_upgrades_on_next_init(
    tmp_path: Path,
    capsys,
) -> None:
    source = tmp_path / "raw-source"
    source.mkdir()
    with sqlite3.connect(source / "researchapp.sqlite3") as connection:
        connection.executescript(V5_BOOK_SCHEMA)
    raw_archive = tmp_path / "raw-v5.zip"
    assert main(["--data-dir", str(source), "backup", str(raw_archive)]) == 0
    raw_result = json.loads(capsys.readouterr().out)
    assert raw_result["format"] == RAW_SNAPSHOT_FORMAT

    target = tmp_path / "raw-target"
    assert main(["--data-dir", str(target), "init"]) == 0
    capsys.readouterr()
    assert main([
        "--data-dir",
        str(target),
        "restore",
        str(raw_archive),
        "--yes",
    ]) == 0
    staged = json.loads(capsys.readouterr().out)
    assert staged["format"] == RAW_SNAPSHOT_FORMAT
    assert staged["status"] == "staged"

    assert main(["--data-dir", str(target), "init"]) == 0
    capsys.readouterr()
    restored = Repository(
        Database(target / "researchapp.sqlite3"),
        ContentStore(target / "content"),
    )
    assert restored.database.migration_status()["status"] == "ready"
    assert restored.get_book("book-old")["title"] == "旧读本"
    assert len(list((target / "backups").glob("pre-upgrade-schema-5-*.zip"))) == 1


def test_cli_original_writing_import_is_preview_first_and_backs_up_target(tmp_path: Path, capsys) -> None:
    source = tmp_path / "old-writing.json"
    source.write_text(json.dumps({
        "format": "researchapp-research-diary-v1",
        "exportedAt": "2026-07-22T00:00:00Z",
        "entries": [{
            "id": "entry-1", "date": "2026-07-09", "title": "旧稿", "content": "# 正文",
            "tags": [], "projectIds": [], "taskIds": [], "attachmentIds": [],
            "createdAt": "2026-07-09T00:00:00Z", "updatedAt": "2026-07-09T00:00:00Z",
        }],
        "projects": [], "tasks": [], "attachments": [], "settings": {},
    }), encoding="utf-8")
    target = tmp_path / "v2"

    assert main(["--data-dir", str(target), "import-legacy-writing", str(source)]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["status"] == "preview"
    assert preview["preview"]["writing_documents"] == 1
    from backend.researchapp.content_store import ContentStore
    from backend.researchapp.database import Database
    from backend.researchapp.repository import Repository
    repository = Repository(Database(target / "researchapp.sqlite3"), ContentStore(target / "content"))
    repository.initialize()
    assert repository.counts()["documents"] == 0

    assert main(["--data-dir", str(target), "import-legacy-writing", str(source), "--yes"]) == 0
    imported = json.loads(capsys.readouterr().out)
    assert imported["status"] == "imported"
    assert imported["documents_created"] == 1
    assert Path(imported["pre_import_backup"]).is_file()
    assert repository.counts()["documents"] == 1

    assert main(["import-legacy-writing", str(source), "--yes"]) == 2
    assert "explicit --data-dir" in capsys.readouterr().err
