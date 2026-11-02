#!/usr/bin/env python3
"""Fail a release build when its wheel cannot run without the source tree."""

from __future__ import annotations

import argparse
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
from pathlib import PurePosixPath
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import URLError
from urllib.request import (
    HTTPCookieProcessor,
    Request,
    build_opener,
    urlopen,
)
from zipfile import BadZipFile, ZipFile

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.release_licenses import (
    INVENTORY_RELATIVE,
    LicenseAuditError,
    verify_bundle_files,
)
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


LICENSE_PREFIX = "backend/researchapp/_licenses/"
REQUIRED_DEFAULT_RUNTIME = {
    "alembic",
    "fastapi",
    "httpx",
    "keyring",
    "llama-index-core",
    "pydantic",
    "pypdf",
    "sqlalchemy",
    "uvicorn",
}
FORBIDDEN_RUNTIME_SEGMENTS = {
    "backups",
    "data",
    "indexes",
    "runtime",
    "vector-indexes",
}
FORBIDDEN_SECRET_FILENAMES = {
    ".http-session-token",
    "provider-secrets.json",
}


def forbidden_wheel_member(name: str) -> bool:
    """Reject user state, secrets and rebuildable indexes in any wheel path."""

    normalized = name.casefold().replace("\\", "/")
    parts = PurePosixPath(normalized).parts
    filename = parts[-1] if parts else ""
    return (
        filename in FORBIDDEN_SECRET_FILENAMES
        or filename == ".env"
        or filename.startswith(".env.")
        or filename.endswith((
            ".db",
            ".keyring",
            ".sqlite",
            ".sqlite3",
            ".sqlite-wal",
            ".sqlite-shm",
            ".sqlite3-wal",
            ".sqlite3-shm",
        ))
        or any(part in FORBIDDEN_RUNTIME_SEGMENTS for part in parts)
    )


def newest_wheel(path: Path) -> Path:
    if path.is_file():
        return path
    wheels = sorted(path.glob("researchapp_workbench-*.whl"), key=lambda item: item.stat().st_mtime_ns)
    if not wheels:
        raise ValueError(f"no ResearchApp wheel found in {path}")
    return wheels[-1]


def verify_wheel(path: Path) -> dict[str, object]:
    wheel = newest_wheel(path.resolve())
    try:
        with ZipFile(wheel) as archive:
            names = set(archive.namelist())
            bad_member = archive.testzip()
    except (BadZipFile, OSError) as error:
        raise ValueError(f"invalid wheel: {error}") from error
    if bad_member:
        raise ValueError(f"wheel member failed CRC verification: {bad_member}")

    required_suffixes = (
        "backend/researchapp/_frontend/index.html",
        "backend/researchapp/_frontend/licenses/Noto-Serif-SC-OFL-1.1.txt",
        "backend/researchapp/_licenses/DEPENDENCY_LICENSES.json",
        "backend/researchapp/_licenses/deeptutor/LICENSE",
        "backend/researchapp/_licenses/deeptutor/UPSTREAM.json",
        "backend/researchapp/_licenses/noto-serif-sc/OFL-1.1.txt",
        "backend/researchapp/_licenses/THIRD_PARTY.md",
        "backend/researchapp/migrations/env.py",
        "backend/researchapp/migrations/v6_baseline.py",
        "backend/researchapp/migrations/v7_asset_versions.py",
        "backend/researchapp/migrations/v8_asset_versions.py",
        "backend/researchapp/migrations/v9_workspace_assets.py",
        "backend/researchapp/migrations/versions/20260722_01_legacy_v6_baseline.py",
        "backend/researchapp/migrations/versions/20260722_02_learning_asset_versions.py",
        "backend/researchapp/migrations/versions/20260731_01_entry_book_page_versions.py",
        "backend/researchapp/migrations/versions/20260731_02_workspace_asset_links.py",
        ".dist-info/entry_points.txt",
        ".dist-info/METADATA",
    )
    missing = [suffix for suffix in required_suffixes if not any(name.endswith(suffix) for name in names)]
    if not any(name.startswith("backend/researchapp/_frontend/assets/") and name.endswith(".js") for name in names):
        missing.append("frontend JavaScript asset")
    if not any(name.startswith("backend/researchapp/_frontend/assets/") and name.endswith(".css") for name in names):
        missing.append("frontend CSS asset")
    for weight in ("400", "700"):
        if not any(
            name.startswith("backend/researchapp/_frontend/assets/noto-serif-sc-chinese-simplified-")
            and f"-{weight}-normal-" in name
            and name.endswith(".woff2")
            for name in names
        ):
            missing.append(f"Noto Serif SC Simplified Chinese {weight} WOFF2")
    if missing:
        raise ValueError(f"release wheel is incomplete: {', '.join(missing)}")
    with ZipFile(wheel) as archive:
        metadata_name = next(
            (
                name
                for name in names
                if name.endswith(".dist-info/METADATA")
            ),
            None,
        )
        if metadata_name is None:
            raise ValueError("release wheel has no METADATA")
        metadata_text = archive.read(metadata_name).decode("utf-8")
        license_files = {
            name.removeprefix(LICENSE_PREFIX): archive.read(name)
            for name in names
            if name.startswith(LICENSE_PREFIX) and not name.endswith("/")
        }
    declared_requirements: dict[str, list[Requirement]] = {}
    for line in metadata_text.splitlines():
        if not line.startswith("Requires-Dist:"):
            continue
        requirement = Requirement(line.split(":", 1)[1].strip())
        declared_requirements.setdefault(
            canonicalize_name(requirement.name), []
        ).append(requirement)
    missing_runtime = sorted(REQUIRED_DEFAULT_RUNTIME - set(declared_requirements))
    optional_runtime = sorted(
        name
        for name in REQUIRED_DEFAULT_RUNTIME
        if name in declared_requirements
        and not any(
            requirement.marker is None
            for requirement in declared_requirements[name]
        )
    )
    if missing_runtime or optional_runtime:
        details = []
        if missing_runtime:
            details.append("missing " + ", ".join(missing_runtime))
        if optional_runtime:
            details.append("optional-only " + ", ".join(optional_runtime))
        raise ValueError(
            "release wheel does not declare its default runtime: "
            + "; ".join(details)
        )
    try:
        expected_inventory = json.loads(
            (PROJECT_ROOT / INVENTORY_RELATIVE).read_text(encoding="utf-8")
        )
        license_verification = verify_bundle_files(
            license_files,
            expected_inventory=expected_inventory,
        )
    except (OSError, json.JSONDecodeError, LicenseAuditError) as error:
        raise ValueError(f"release wheel license bundle is invalid: {error}") from error

    allowed_deeptutor_ledger = {
        "backend/researchapp/_licenses/deeptutor/LICENSE",
        "backend/researchapp/_licenses/deeptutor/UPSTREAM.json",
    }
    forbidden = [
        name for name in names
        if name.startswith("backend/tests/")
        or (
            ("/deeptutor/" in name or "/deeptutor_cli/" in name)
            and name not in allowed_deeptutor_ledger
        )
        or forbidden_wheel_member(name)
    ]
    if forbidden:
        raise ValueError(f"release wheel contains forbidden files: {forbidden[:5]}")
    return {
        "status": "verified",
        "wheel": str(wheel),
        "bytes": wheel.stat().st_size,
        "members": len(names),
        "frontendMembers": sum(name.startswith("backend/researchapp/_frontend/") for name in names),
        "declaredRuntimeDependencies": len(declared_requirements),
        "licenses": license_verification,
    }


def smoke_installed_wheel(path: Path) -> str:
    """Install the wheel away from the checkout and resolve its bundled UI."""

    wheel = newest_wheel(path.resolve())
    with TemporaryDirectory(prefix="researchapp-wheel-smoke-") as temporary:
        target = Path(temporary) / "site"
        install = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-deps",
                "--target",
                str(target),
                str(wheel),
            ],
            cwd=temporary,
            capture_output=True,
            text=True,
            check=False,
        )
        if install.returncode:
            raise ValueError(f"wheel install smoke failed: {(install.stderr or install.stdout).strip()}")
        environment = os.environ.copy()
        environment.pop("RESEARCHAPP_FRONTEND_DIST", None)
        environment["PYTHONPATH"] = str(target)
        environment["RESEARCHAPP_WHEEL_SMOKE_ROOT"] = str(target)
        probe = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import os; from pathlib import Path; import backend.researchapp as package; "
                    "from backend.researchapp.frontend import resolve_frontend_dist; "
                    "root=Path(os.environ['RESEARCHAPP_WHEEL_SMOKE_ROOT']).resolve(); "
                    "module=Path(package.__file__).resolve(); frontend=resolve_frontend_dist().resolve(); "
                    "assert module.is_relative_to(root); "
                    "assert frontend == module.parent / '_frontend'; "
                    "assert (frontend / 'index.html').is_file(); print(frontend)"
                ),
            ],
            cwd=temporary,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode:
            raise ValueError(f"installed wheel frontend smoke failed: {(probe.stderr or probe.stdout).strip()}")
        migration_probe = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import os; from pathlib import Path; "
                    "from backend.researchapp.cli import main; "
                    "from backend.researchapp.database import Database; "
                    "root=Path(os.environ['RESEARCHAPP_WHEEL_SMOKE_ROOT']).resolve(); "
                    "data=root / 'isolated-data'; "
                    "assert main(['--data-dir',str(data),'init']) == 0; "
                    "assert main(['--data-dir',str(data),'doctor']) == 0; "
                    "status=Database(data / 'researchapp.sqlite3').migration_status(); "
                    "assert status['status'] == 'ready'; "
                    "assert status['current_revision'] == status['head_revision']; "
                    "print('wheel-migration-smoke-passed')"
                ),
            ],
            cwd=temporary,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        if migration_probe.returncode:
            raise ValueError(
                "installed wheel init/doctor migration smoke failed: "
                + (migration_probe.stderr or migration_probe.stdout).strip()
            )
        return "passed"


def _unused_loopback_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
    finally:
        probe.close()


def smoke_isolated_start(path: Path) -> dict[str, object]:
    """Install normal dependencies and exercise startup plus backup recovery."""

    wheel = newest_wheel(path.resolve())
    with TemporaryDirectory(prefix="researchapp-wheel-runtime-") as temporary:
        root = Path(temporary)
        environment_dir = root / "venv"
        create = subprocess.run(
            [sys.executable, "-m", "venv", str(environment_dir)],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if create.returncode:
            raise ValueError(
                "isolated wheel virtualenv failed: "
                + (create.stderr or create.stdout).strip()
            )
        python = environment_dir / "bin" / "python"
        executable = environment_dir / "bin" / "researchapp"
        constraint = PROJECT_ROOT / "packaging/licenses/python-release.lock.txt"
        install = subprocess.run(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "--no-cache-dir",
                "--constraint",
                str(constraint),
                str(wheel),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        if install.returncode:
            raise ValueError(
                "isolated wheel dependency install failed: "
                + (install.stderr or install.stdout).strip()
            )
        if not executable.is_file():
            raise ValueError("isolated wheel install has no researchapp command")
        data_dir = root / "data"
        web_port = _unused_loopback_port()
        api_port = _unused_loopback_port()
        while api_port == web_port:
            api_port = _unused_loopback_port()
        environment = os.environ.copy()
        for variable in (
            "PYTHONHOME",
            "PYTHONPATH",
            "RESEARCHAPP_DATA_DIR",
            "RESEARCHAPP_FRONTEND_DIST",
        ):
            environment.pop(variable, None)
        command = [
            str(executable),
            "--data-dir",
            str(data_dir),
            "start",
            "--host",
            "127.0.0.1",
            "--web-port",
            str(web_port),
            "--api-port",
            str(api_port),
        ]
        process: subprocess.Popen[str] | None = None

        def start_process() -> subprocess.Popen[str]:
            return subprocess.Popen(
                command,
                cwd=root,
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

        def stop_process(active: subprocess.Popen[str] | None) -> None:
            if active is None or active.poll() is not None:
                return
            active.send_signal(signal.SIGINT)
            try:
                active.wait(timeout=10)
            except subprocess.TimeoutExpired:
                active.terminate()
                try:
                    active.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    active.kill()
                    active.wait(timeout=3)

        def wait_for_health(active: subprocess.Popen[str]) -> dict[str, object]:
            deadline = time.monotonic() + 30
            last_error = "service did not answer"
            while time.monotonic() < deadline:
                if active.poll() is not None:
                    stdout, stderr = active.communicate(timeout=1)
                    raise ValueError(
                        "isolated wheel service exited during startup: "
                        + (stderr or stdout).strip()
                    )
                try:
                    with urlopen(
                        f"http://127.0.0.1:{web_port}/api/v1/health",
                        timeout=1,
                    ) as response:
                        payload = response.read()
                    candidate = json.loads(payload)
                    worker = candidate.get("worker", {})
                    instance = candidate.get("instance", {})
                    if (
                        response.status == 200
                        and candidate.get("status") == "ok"
                        and candidate.get("service") == "researchapp-v2"
                        and isinstance(instance, dict)
                        and isinstance(instance.get("boot_id"), str)
                        and bool(instance["boot_id"])
                        and isinstance(worker, dict)
                        and worker.get("running") is True
                    ):
                        return candidate
                    last_error = f"health returned {response.status}"
                except (OSError, URLError, ValueError, json.JSONDecodeError) as error:
                    last_error = str(error)
                time.sleep(0.1)
            raise ValueError(
                f"isolated wheel service health failed after 30s: {last_error}"
            )

        cookies = CookieJar()
        opener = build_opener(HTTPCookieProcessor(cookies))
        base_url = f"http://127.0.0.1:{web_port}"

        def request_json(
            method: str,
            route: str,
            *,
            body: dict[str, object] | None = None,
            headers: dict[str, str] | None = None,
        ) -> tuple[dict[str, object] | list[object], dict[str, str]]:
            payload = None if body is None else json.dumps(body).encode("utf-8")
            request_headers = dict(headers or {})
            if body is not None:
                request_headers["Content-Type"] = "application/json"
            request = Request(
                base_url + route,
                data=payload,
                headers=request_headers,
                method=method,
            )
            with opener.open(request, timeout=10) as response:
                value = json.loads(response.read())
                return value, dict(response.headers.items())

        process = start_process()
        initial_health: dict[str, object] | None = None
        restored_health: dict[str, object] | None = None
        try:
            initial_health = wait_for_health(process)
            with urlopen(
                f"http://127.0.0.1:{web_port}/workbench",
                timeout=2,
            ) as response:
                frontend = response.read()
            if response.status != 200 or b'id="root"' not in frontend:
                raise ValueError("isolated wheel frontend probe failed")
            request_json("GET", "/api/v1/session")
            preserved, _ = request_json(
                "POST",
                "/api/v1/documents",
                body={
                    "title": "wheel-backup-preserved",
                    "content": "portable backup recovery sentinel",
                },
            )
            if not isinstance(preserved, dict) or not preserved.get("id"):
                raise ValueError("isolated wheel failed to create backup sentinel")
            backup, backup_headers = request_json("POST", "/api/v1/backups")
            if not isinstance(backup, dict) or backup.get("status") != "created":
                raise ValueError("isolated wheel failed to create portable backup")
            filename = backup.get("filename")
            backup_etag = next(
                (
                    value
                    for key, value in backup_headers.items()
                    if key.casefold() == "etag"
                ),
                None,
            )
            if not isinstance(filename, str) or not filename or not backup_etag:
                raise ValueError("portable backup response omitted filename or ETag")
            transient, _ = request_json(
                "POST",
                "/api/v1/documents",
                body={
                    "title": "wheel-backup-transient",
                    "content": "must disappear after recovery",
                },
            )
            if not isinstance(transient, dict) or not transient.get("id"):
                raise ValueError("isolated wheel failed to create transient sentinel")
            scheduled, _ = request_json(
                "POST",
                f"/api/v1/backups/{filename}/schedule-restore",
                body={"confirmFilename": filename},
                headers={"If-Match": backup_etag},
            )
            if (
                not isinstance(scheduled, dict)
                or scheduled.get("status") != "staged"
                or scheduled.get("restartRequired") is not True
            ):
                raise ValueError("isolated wheel failed to stage portable restore")

            stop_process(process)
            process = start_process()
            restored_health = wait_for_health(process)
            if (
                restored_health["instance"]["boot_id"]
                == initial_health["instance"]["boot_id"]
            ):
                raise ValueError("isolated wheel restart did not change boot identity")
            documents, _ = request_json("GET", "/api/v1/documents")
            if not isinstance(documents, list):
                raise ValueError("isolated wheel document listing is invalid")
            titles = {
                item.get("title")
                for item in documents
                if isinstance(item, dict)
            }
            if (
                "wheel-backup-preserved" not in titles
                or "wheel-backup-transient" in titles
            ):
                raise ValueError("portable restore did not recover the expected snapshot")
            pending, _ = request_json("GET", "/api/v1/backups/pending-restore")
            if not isinstance(pending, dict) or pending.get("status") != "idle":
                raise ValueError("portable restore receipt remained pending after restart")
        finally:
            stop_process(process)
        if initial_health is None or restored_health is None:
            raise ValueError("isolated wheel runtime smoke did not complete")
        return {
            "status": "passed",
            "health": {
                "service": restored_health["service"],
                "version": restored_health["version"],
                "schema_version": restored_health["schema_version"],
            },
            "frontend": "passed",
            "portableBackupRestore": "passed",
            "installedWithDependencies": True,
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", nargs="?", default="release")
    args = parser.parse_args()
    try:
        result = verify_wheel(Path(args.path))
        result["installSmoke"] = smoke_installed_wheel(Path(result["wheel"]))
        result["isolatedRuntimeSmoke"] = smoke_isolated_start(
            Path(result["wheel"])
        )
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
