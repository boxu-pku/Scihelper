"""`researchapp` command for local initialization, service and backups."""

from __future__ import annotations

import argparse
import alembic
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import sys
import sqlalchemy

from .backup import (
    BACKUP_FORMAT,
    RAW_SNAPSHOT_FORMAT,
    BackupValidationError,
    RestoreError,
    create_backup,
    create_raw_snapshot,
    initialize_repository_safely,
    stage_restore,
    verify_raw_snapshot,
)
from .config import Settings, data_root_fingerprint
from .content_store import ContentStore
from .database import Database
from .errors import ResearchAppError
from .frontend import resolve_frontend_dist
from .legacy_writing import load_legacy_writing_source
from .providers import OpenAICompatibleProvider, ProviderProbe, ProviderProbeResult
from .repository import Repository
from .retrieval import llama_index_capability
from .secrets import SecretStore


def repository_for(settings: Settings) -> Repository:
    repository = Repository(Database(settings.database_path), ContentStore(settings.content_dir))
    initialize_repository_safely(repository, settings.data_dir)
    return repository


def command_init(settings: Settings) -> int:
    repository_for(settings)
    print(json.dumps({
        "status": "initialized",
        "data_dir": str(settings.data_dir),
        "data_root_fingerprint": data_root_fingerprint(settings.data_dir),
    }, ensure_ascii=False))
    return 0


def _doctor_provider_checks(
    settings: Settings,
    database: Database,
    *,
    secret_store: SecretStore,
    provider_probe: ProviderProbe,
) -> tuple[dict[str, object], bool, bool]:
    """Read and probe configured profiles without initializing or mutating SQLite."""

    repository = Repository(database, ContentStore(settings.content_dir))
    profiles = repository.list_model_profiles()
    results: list[dict[str, object]] = []
    embedding_configured = False
    embedding_ready = False
    for profile in profiles:
        secret_status = secret_store.status(
            profile["id"], provider=profile["provider"], base_url=profile["base_url"]
        )
        secret = secret_store.resolve(
            profile["id"], provider=profile["provider"], base_url=profile["base_url"]
        )
        local = profile["provider"] in {"ollama", "lm_studio"}
        structurally_configured = bool(
            profile["enabled"]
            and profile.get("base_url")
            and profile.get("model")
            and (local or secret_status.get("configured"))
        )
        embedding_configured = embedding_configured or bool(
            structurally_configured and profile.get("embedding_model")
        )
        try:
            probe = provider_probe.probe(profile=profile, api_key=secret)
        except Exception:
            probe = ProviderProbeResult(
                status="unreachable",
                configured=structurally_configured,
                reachable=False,
                chat_status="unreachable",
                embedding_status=(
                    "unreachable" if profile.get("embedding_model") else "not_configured"
                ),
                checked_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
                    "+00:00", "Z"
                ),
                latency_ms=0,
                detail="模型端点诊断失败；未保存第三方异常详情。",
            )
        probe_data = probe.as_dict()
        embedding_ready = embedding_ready or bool(
            profile.get("embedding_model") and probe.embedding_status == "ready"
        )
        results.append({
            "id": profile["id"],
            "name": profile["name"],
            "provider": profile["provider"],
            "enabled": bool(profile["enabled"]),
            "secret": {
                "configured": bool(secret_status.get("configured")),
                "source": str(secret_status.get("source") or "none"),
            },
            "status": probe_data["status"],
            "configured": probe_data["configured"],
            "reachable": probe_data["reachable"],
            "chat_status": probe_data["chat_status"],
            "embedding_status": probe_data["embedding_status"],
            "checked_at": probe_data["checked_at"],
            "latency_ms": probe_data["latency_ms"],
            "detail": probe_data["detail"],
            **({"http_status": probe_data["http_status"]} if "http_status" in probe_data else {}),
        })
    ready_count = sum(item["status"] == "ready" for item in results)
    failed_count = sum(
        bool(item["enabled"]) and item["status"] not in {"ready", "disabled"}
        for item in results
    )
    return ({
        "status": "degraded" if failed_count else "ready",
        "profiles": results,
        "ready_count": ready_count,
        "failed_count": failed_count,
    }, embedding_configured, embedding_ready)


def command_doctor(
    settings: Settings,
    *,
    secret_store: SecretStore | None = None,
    provider_probe: ProviderProbe | None = None,
) -> int:
    source_vendor_root = Path(__file__).resolve().parents[1] / "vendor" / "deeptutor_upstream"
    packaged_ledger_root = Path(__file__).resolve().parent / "_licenses" / "deeptutor"
    provenance_ready = any(
        (root / "UPSTREAM.json").is_file() and (root / "LICENSE").is_file()
        for root in (source_vendor_root, packaged_ledger_root)
    )
    source_materialized = (
        (source_vendor_root / "deeptutor").is_dir()
        and (source_vendor_root / "deeptutor_cli").is_dir()
    )
    database = Database(settings.database_path)
    database_check = {
        **database.migration_status(),
        "sqlalchemy_version": sqlalchemy.__version__,
        "alembic_runtime_version": alembic.__version__,
    }
    provider_checks: dict[str, object] = {
        "status": "unavailable",
        "profiles": [],
        "ready_count": 0,
        "failed_count": 0,
    }
    embedding_configured = False
    embedding_ready = False
    if database_check["status"] == "ready":
        try:
            provider_checks, embedding_configured, embedding_ready = _doctor_provider_checks(
                settings,
                database,
                secret_store=secret_store or SecretStore(),
                provider_probe=provider_probe or OpenAICompatibleProvider(probe_timeout=2.0),
            )
        except Exception:
            provider_checks = {
                "status": "unavailable",
                "profiles": [],
                "ready_count": 0,
                "failed_count": 0,
                "detail": "模型配置无法只读诊断；未保存内部异常详情。",
            }
    llama_index = llama_index_capability(
        embedding_configured=embedding_ready,
        adapter_available=True,
    )
    if (
        embedding_configured
        and not embedding_ready
        and llama_index.get("status") == "needs_key"
    ):
        llama_index = {
            **llama_index,
            "status": "unreachable",
            "detail": "Embedding 已配置但连接诊断未通过；当前自动使用本地 BM25",
        }
    checks = {
        "python": {"status": "ready", "version": sys.version.split()[0]},
        "data_dir": {
            "status": "ready" if settings.data_dir.exists() else "not_initialized",
            "path": str(settings.data_dir),
            "fingerprint": data_root_fingerprint(settings.data_dir),
        },
        "fastapi": {"status": "ready" if importlib.util.find_spec("fastapi") else "not_installed"},
        "uvicorn": {"status": "ready" if importlib.util.find_spec("uvicorn") else "not_installed"},
        "database": database_check,
        "providers": provider_checks,
        "llama_index": llama_index,
        "deeptutor": {
            "status": "materialized" if source_materialized else "pinned" if provenance_ready else "missing",
            "commit": "b728354",
            "source_materialized": source_materialized,
        },
    }
    required_ready = (
        checks["data_dir"]["status"] == "ready"
        and checks["fastapi"]["status"] == "ready"
        and checks["uvicorn"]["status"] == "ready"
        and checks["database"]["status"] == "ready"
        and checks["deeptutor"]["status"] in {"pinned", "materialized"}
    )
    print(json.dumps({"status": "ready" if required_ready else "error", "checks": checks}, ensure_ascii=False, indent=2))
    return 0 if required_ready else 1


def command_backup(settings: Settings, destination: str | None) -> int:
    repository = Repository(
        Database(settings.database_path),
        ContentStore(settings.content_dir),
    )
    if destination:
        target = Path(destination).expanduser()
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        target = settings.data_dir / "backups" / f"researchapp-backup-{stamp}.zip"
    database_status = repository.database.migration_status()
    if database_status["status"] == "not_initialized":
        repository.initialize()
        archive = create_backup(repository, target)
        backup_format = BACKUP_FORMAT
    elif database_status["status"] == "ready":
        archive = create_backup(repository, target)
        backup_format = BACKUP_FORMAT
    else:
        archive = create_raw_snapshot(
            settings.database_path,
            settings.content_dir,
            target,
        )
        verify_raw_snapshot(archive)
        backup_format = RAW_SNAPSHOT_FORMAT
    print(json.dumps({
        "status": "created",
        "archive": str(archive),
        "format": backup_format,
        "database_status": database_status["status"],
        "requires_upgrade": backup_format == RAW_SNAPSHOT_FORMAT,
        "data_dir": str(settings.data_dir),
        "data_root_fingerprint": data_root_fingerprint(settings.data_dir),
    }, ensure_ascii=False))
    return 0


def command_restore(settings: Settings, archive: str, confirmed: bool) -> int:
    if not confirmed:
        print(
            "restore refused: pass --yes after reviewing the archive and explicit --data-dir target",
            file=sys.stderr,
        )
        return 2
    try:
        result = stage_restore(archive, settings.data_dir)
    except (BackupValidationError, RestoreError, OSError) as error:
        print(f"restore staging failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps({
        **result,
        "data_root_fingerprint": data_root_fingerprint(settings.data_dir),
    }, ensure_ascii=False))
    return 0


def command_import_legacy_writing(
    settings: Settings, source: str, confirmed: bool
) -> int:
    source_path = Path(source).expanduser().resolve()
    if source_path == settings.database_path.resolve():
        print("legacy writing import refused: source and v2 database are the same file", file=sys.stderr)
        return 2
    try:
        payload = load_legacy_writing_source(source_path)
        repository = repository_for(settings)
        preview = repository.legacy_writing_preview(payload)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"legacy writing source is invalid: {error}", file=sys.stderr)
        return 2
    if not confirmed:
        print(json.dumps({
            "status": "preview",
            "source": str(source_path),
            "target_data_dir": str(settings.data_dir),
            "preview": preview,
            "next": "rerun with --yes to create a target backup and import",
        }, ensure_ascii=False, indent=2))
        return 0
    if not preview.get("supported_version") or preview.get("schema_errors"):
        print(json.dumps({"status": "blocked", "preview": preview}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = create_backup(
        repository,
        settings.data_dir / "backups" / f"before-legacy-writing-{stamp}.zip",
    )
    try:
        result = repository.import_legacy_writing_export(payload)
    except (ResearchAppError, OSError, RuntimeError) as error:
        print(json.dumps({
            "status": "failed",
            "error": str(error),
            "pre_import_backup": str(backup),
        }, ensure_ascii=False, indent=2), file=sys.stderr)
        return 2
    print(json.dumps({
        **result,
        "status": "imported" if not result.get("already_imported") else "already_imported",
        "source": str(source_path),
        "pre_import_backup": str(backup),
        "data_root_fingerprint": data_root_fingerprint(settings.data_dir),
    }, ensure_ascii=False, indent=2))
    return 0


def command_start(
    settings: Settings,
    host: str,
    web_port: int,
    api_port: int,
    dist_dir: str | None,
) -> int:
    try:
        import uvicorn
    except ImportError:
        print("uvicorn is not installed; install researchapp-workbench[server]", file=sys.stderr)
        return 2
    from .supervisor import serve_workbench

    repository_for(settings)
    try:
        frontend = resolve_frontend_dist(dist_dir)
        return serve_workbench(
            data_dir=settings.data_dir,
            dist_dir=frontend,
            host=host,
            web_port=web_port,
            api_port=api_port,
        )
    except (FileNotFoundError, OSError, RuntimeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="researchapp", description="ResearchApp local workbench service")
    parser.add_argument("--data-dir", help="authoritative local data directory")
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("init", help="initialize SQLite and content store")
    subcommands.add_parser("doctor", help="check runtime capabilities without exposing secrets")
    start = subcommands.add_parser("start", help="start the local FastAPI service")
    start.add_argument("--host", default="127.0.0.1")
    start.add_argument("--web-port", type=int, default=3782)
    start.add_argument("--api-port", type=int, default=8001)
    start.add_argument("--dist-dir", help="built Vite dist directory")
    backup = subcommands.add_parser(
        "backup",
        help="create a checksummed backup without upgrading an old schema",
    )
    backup.add_argument("destination", nargs="?")
    restore = subcommands.add_parser(
        "restore",
        help="verify and stage a backup for atomic restore on the next startup",
    )
    restore.add_argument("archive")
    restore.add_argument(
        "--yes",
        action="store_true",
        help="confirm staging for the explicit data directory",
    )
    writing = subcommands.add_parser(
        "import-legacy-writing",
        help="preview or import the original read-only Markdown SQLite/JSON store",
    )
    writing.add_argument("source", help="old database.sqlite or research-diary-export.json")
    writing.add_argument(
        "--yes", action="store_true",
        help="create a pre-import backup and perform the transaction",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings.from_environment(args.data_dir)
    if args.command == "init":
        return command_init(settings)
    if args.command == "doctor":
        return command_doctor(settings)
    if args.command == "start":
        return command_start(settings, args.host, args.web_port, args.api_port, args.dist_dir)
    if args.command == "backup":
        return command_backup(settings, args.destination)
    if args.command == "restore":
        if args.data_dir is None:
            print("restore refused: provide an explicit --data-dir target", file=sys.stderr)
            return 2
        return command_restore(settings, args.archive, args.yes)
    if args.command == "import-legacy-writing":
        if args.data_dir is None:
            print("legacy writing import refused: provide an explicit --data-dir target", file=sys.stderr)
            return 2
        return command_import_legacy_writing(settings, args.source, args.yes)
    raise AssertionError("unreachable")


if __name__ == "__main__":
    raise SystemExit(main())
