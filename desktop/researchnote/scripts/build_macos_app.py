#!/usr/bin/env python3
"""Build and verify the self-contained ResearchApp macOS arm64 app and DMG."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import platform
import plistlib
import py_compile
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
from typing import Any

PROJECT_ROOT_PATH = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT_PATH) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT_PATH))

from backend.researchapp.config import data_root_fingerprint
from scripts.build_macos_icons import build_icns, validate_icns
from scripts.release_licenses import (
    LicenseAuditError,
    assert_tracked_inventory_current,
    materialize_release_license_bundle,
    verify_materialized_bundle,
)


APP_NAME = "ResearchApp"
BUNDLE_ID = "cn.researchapp.workbench"
DEFAULT_VERSION = "2.0.0"
MINIMUM_MACOS = "13.0"
LOOPBACK_HOST = "127.0.0.1"
NATIVE_SMOKE_TIMEOUT_SECONDS = 60.0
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


class MacOSBuildError(RuntimeError):
    """The native release cannot satisfy its build or verification contract."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def project_version_contract(project_root: Path, marketing_version: str) -> dict[str, str]:
    """Keep Python, npm and macOS version fields semantically aligned."""

    pyproject = tomllib.loads((project_root / "pyproject.toml").read_text(encoding="utf-8"))
    python_version = str(pyproject["project"]["version"])
    npm_version = str(json.loads(
        (project_root / "package.json").read_text(encoding="utf-8")
    )["version"])
    npm_match = re.fullmatch(
        r"([0-9]+\.[0-9]+\.[0-9]+)(?:-(alpha|beta|rc)\.([0-9]+))?",
        npm_version,
    )
    python_match = re.fullmatch(
        r"([0-9]+\.[0-9]+\.[0-9]+)(?:(a|b|rc)([0-9]+))?",
        python_version,
    )
    if npm_match is None or python_match is None:
        raise MacOSBuildError("project version fields do not use the supported semantic forms")
    npm_stage = {"alpha": "a", "beta": "b", "rc": "rc"}.get(npm_match.group(2), "")
    normalized_npm = (
        npm_match.group(1)
        + (f"{npm_stage}{npm_match.group(3)}" if npm_match.group(2) else "")
    )
    if normalized_npm != python_version:
        raise MacOSBuildError(
            f"package.json version {npm_version} does not match pyproject version {python_version}"
        )
    if python_match.group(1) != marketing_version:
        raise MacOSBuildError(
            f"macOS marketing version {marketing_version} does not match product {python_version}"
        )
    return {
        "product_version": python_version,
        "npm_version": npm_version,
        "marketing_version": marketing_version,
        "release_channel": "prerelease" if python_match.group(2) else "stable",
    }


def release_source_metadata(project_root: Path) -> dict[str, Any]:
    git = shutil.which("git")
    if git is None:
        revision, status = "unavailable", ""
    else:
        revision_result = _run(
            [git, "rev-parse", "HEAD"], cwd=project_root, check=False
        )
        status_result = _run(
            [git, "status", "--porcelain=v1", "--untracked-files=all"],
            cwd=project_root,
            check=False,
        )
        revision = revision_result.stdout.strip() or "unavailable"
        status = status_result.stdout
    lock_files = [
        project_root / "package-lock.json",
        project_root / "packaging" / "licenses" / "python-release.lock.txt",
    ]
    return {
        "git_revision": revision,
        "worktree_clean": not status.strip(),
        "worktree_change_count": len([line for line in status.splitlines() if line.strip()]),
        "lock_sha256": {
            path.relative_to(project_root).as_posix(): _sha256_file(path)
            for path in lock_files
            if path.is_file()
        },
    }


def forbidden_app_member(relative: str) -> bool:
    """Return whether a bundle-relative path contains mutable or secret state."""

    normalized = relative.casefold().replace("\\", "/")
    parts = tuple(part for part in normalized.split("/") if part)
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
        or "provider-secrets" in normalized
    )


def expected_info_plist(version: str, build_number: str) -> dict[str, Any]:
    if (
        not re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,2}", version)
        or not build_number.isdigit()
        or int(build_number) < 1
    ):
        raise MacOSBuildError(
            "Info.plist version must be numeric dotted form and build number positive"
        )
    return {
        "CFBundleDevelopmentRegion": "zh_CN",
        "CFBundleDisplayName": APP_NAME,
        "CFBundleExecutable": APP_NAME,
        "CFBundleIconFile": "ResearchApp.icns",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": APP_NAME,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version,
        "CFBundleVersion": build_number,
        "LSApplicationCategoryType": "public.app-category.education",
        "LSMinimumSystemVersion": MINIMUM_MACOS,
        "LSMultipleInstancesProhibited": True,
        "NSHighResolutionCapable": True,
        "NSHumanReadableCopyright": "Copyright © 2026 ResearchApp",
        "NSSupportsAutomaticGraphicsSwitching": True,
    }


def write_and_validate_info_plist(
    app_path: Path,
    *,
    version: str,
    build_number: str,
) -> dict[str, Any]:
    expected = expected_info_plist(version, build_number)
    info_path = app_path / "Contents" / "Info.plist"
    info_path.parent.mkdir(parents=True, exist_ok=True)
    info_path.write_bytes(plistlib.dumps(expected, fmt=plistlib.FMT_BINARY, sort_keys=True))
    actual = plistlib.loads(info_path.read_bytes())
    mismatches = {
        key: {"expected": value, "actual": actual.get(key)}
        for key, value in expected.items()
        if actual.get(key) != value
    }
    if mismatches:
        raise MacOSBuildError(f"Info.plist validation failed: {mismatches}")
    return actual


def _run(
    command: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 600,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if check and result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise MacOSBuildError(f"command failed ({result.returncode}): {' '.join(command)}\n{detail}")
    return result


def detect_capabilities(*, notary_profile: str | None = None) -> dict[str, Any]:
    tools = {
        name: shutil.which(name)
        for name in ("codesign", "spctl", "security", "hdiutil", "iconutil", "xcrun")
    }
    pyinstaller = importlib.util.find_spec("PyInstaller") is not None
    cryptography = importlib.util.find_spec("cryptography") is not None
    notarytool = False
    stapler = False
    if tools["xcrun"]:
        notarytool = _run(
            [tools["xcrun"], "--find", "notarytool"], check=False
        ).returncode == 0
        stapler = _run(
            [tools["xcrun"], "--find", "stapler"], check=False
        ).returncode == 0
    if not notarytool or not stapler:
        notary_status = "not_installed"
    elif not notary_profile:
        notary_status = "needs_credentials"
    else:
        notary_status = "profile_provided_unverified"
    return {
        "platform": platform.system(),
        "architecture": platform.machine(),
        "pyinstaller": "ready" if pyinstaller else "not_installed",
        "cryptography": "ready" if cryptography else "not_installed",
        "tools": {name: "ready" if path else "not_installed" for name, path in tools.items()},
        "notarization": {
            "status": notary_status,
            "notarytool": notarytool,
            "stapler": stapler,
            "profile_provided": bool(notary_profile),
        },
    }


def validate_signing_request(mode: str, identity: str | None) -> None:
    if mode == "dev-adhoc":
        if identity:
            raise MacOSBuildError("dev ad-hoc signing must not specify an identity")
        return
    if mode != "developer-id":
        raise MacOSBuildError("sign mode must be dev-adhoc or developer-id")
    if not identity or not identity.startswith("Developer ID Application:"):
        raise MacOSBuildError(
            "formal releases require a Developer ID Application identity"
        )


def _require_developer_identity(identity: str) -> None:
    security = shutil.which("security")
    if security is None:
        raise MacOSBuildError("security tool is unavailable")
    result = _run([security, "find-identity", "-v", "-p", "codesigning"])
    if identity not in result.stdout:
        raise MacOSBuildError(f"Developer ID identity is not available in the keychain: {identity}")


def pyinstaller_command(
    *,
    project_root: Path,
    output_dir: Path,
    work_dir: Path,
    frontend: Path,
    icon: Path,
    sign_mode: str,
    identity: str | None,
    migrations: Path | None = None,
    license_bundle: Path | None = None,
) -> list[str]:
    license_bundle = (
        license_bundle
        if license_bundle is not None
        else project_root / "build" / "release-licenses"
    )
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--target-architecture",
        "arm64",
        "--name",
        APP_NAME,
        "--osx-bundle-identifier",
        BUNDLE_ID,
        "--icon",
        str(icon),
        "--distpath",
        str(output_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(work_dir / "spec"),
        "--paths",
        str(project_root),
        "--add-data",
        f"{frontend}:backend/researchapp/_frontend",
        "--add-data",
        f"{license_bundle}:backend/researchapp/_licenses",
        "--collect-submodules",
        "uvicorn",
        "--collect-submodules",
        "keyring.backends",
        "--collect-submodules",
        "alembic",
        "--hidden-import",
        "pypdf",
        "--hidden-import",
        "sqlalchemy.dialects.sqlite.pysqlite",
    ]
    if migrations is not None:
        command.extend(
            ["--add-data", f"{migrations}:backend/researchapp/migrations"]
        )
    if sign_mode == "developer-id" and identity:
        command.extend(
            [
                "--codesign-identity",
                identity,
                "--osx-entitlements-file",
                str(project_root / "packaging/macos/entitlements.plist"),
            ]
        )
    command.append(str(project_root / "backend/researchapp/native_launcher.py"))
    return command


def compile_alembic_bundle(source: Path, destination: Path) -> Path:
    """Create a sourceless migration tree for the frozen native bundle."""

    source = source.resolve()
    destination = destination.resolve()
    revision_sources = sorted((source / "versions").glob("*.py"))
    revision_sources = [path for path in revision_sources if path.name != "__init__.py"]
    if not (source / "env.py").is_file() or not revision_sources:
        raise MacOSBuildError("Alembic migration sources are incomplete")
    shutil.rmtree(destination, ignore_errors=True)
    (destination / "versions").mkdir(parents=True)
    for path in [source / "env.py", *revision_sources]:
        relative = path.relative_to(source).with_suffix(".pyc")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            py_compile.compile(
                str(path),
                cfile=str(target),
                dfile=f"researchapp-migrations/{path.relative_to(source).as_posix()}",
                doraise=True,
                optimize=1,
            )
        except py_compile.PyCompileError as error:
            raise MacOSBuildError(f"could not compile Alembic migration {path.name}") from error
    return destination


MACHO_MAGICS = {
    b"\xfe\xed\xfa\xce",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"\xbe\xba\xfe\xca",
    b"\xca\xfe\xba\xbf",
    b"\xbf\xba\xfe\xca",
}


def _verify_macho_dependencies(app_path: Path, project_root: Path) -> dict[str, Any]:
    otool = shutil.which("otool")
    lipo = shutil.which("lipo")
    if otool is None or lipo is None:
        raise MacOSBuildError("otool and lipo are required for self-contained bundle verification")
    forbidden = (
        str(project_root),
        "/.venv/",
        "/miniconda",
        "/Library/Frameworks/Python.framework",
        "/opt/homebrew/",
        "/usr/local/",
    )
    inspected: list[str] = []
    dependencies: set[str] = set()
    unsafe: list[str] = []
    wrong_architecture: list[str] = []
    for candidate in sorted(app_path.rglob("*")):
        if not candidate.is_file() or candidate.is_symlink():
            continue
        try:
            with candidate.open("rb") as handle:
                magic = handle.read(4)
        except OSError:
            continue
        if magic not in MACHO_MAGICS:
            continue
        relative = candidate.relative_to(app_path).as_posix()
        inspected.append(relative)
        architectures = _run([lipo, "-archs", str(candidate)]).stdout.strip().split()
        if architectures != ["arm64"]:
            wrong_architecture.append(f"{relative}: {architectures}")
        result = _run([otool, "-L", str(candidate)])
        for line in result.stdout.splitlines()[1:]:
            dependency = line.strip().split(" ", 1)[0]
            if not dependency:
                continue
            dependencies.add(dependency)
            if any(marker in dependency for marker in forbidden):
                unsafe.append(f"{relative}: {dependency}")
    if wrong_architecture:
        raise MacOSBuildError(
            f"bundle contains non-arm64 Mach-O files: {wrong_architecture[:8]}"
        )
    if unsafe:
        raise MacOSBuildError(f"bundle contains external build dependencies: {unsafe[:8]}")
    if not inspected:
        raise MacOSBuildError("bundle contains no inspectable Mach-O executable")
    return {
        "status": "verified",
        "macho_file_count": len(inspected),
        "architectures": ["arm64"],
        "dependencies": sorted(dependencies),
    }


def verify_app_bundle(
    app_path: Path,
    *,
    project_root: Path,
    version: str,
    build_number: str,
) -> dict[str, Any]:
    executable = app_path / "Contents" / "MacOS" / APP_NAME
    icon = app_path / "Contents" / "Resources" / "ResearchApp.icns"
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise MacOSBuildError("app bundle executable is missing")
    if not icon.is_file():
        raise MacOSBuildError("app bundle icon is missing")
    validate_icns(icon)
    actual_plist = plistlib.loads((app_path / "Contents" / "Info.plist").read_bytes())
    expected_plist = expected_info_plist(version, build_number)
    if any(actual_plist.get(key) != value for key, value in expected_plist.items()):
        raise MacOSBuildError("app bundle Info.plist does not match the release contract")
    license_bundle = (
        app_path
        / "Contents"
        / "Resources"
        / "backend"
        / "researchapp"
        / "_licenses"
    )
    try:
        inventory, _texts, _lock = assert_tracked_inventory_current(project_root)
        license_verification = verify_materialized_bundle(
            license_bundle,
            expected_inventory=inventory,
        )
    except LicenseAuditError as error:
        raise MacOSBuildError(f"app license bundle is invalid: {error}") from error

    forbidden: list[str] = []
    for path in app_path.rglob("*"):
        relative = path.relative_to(app_path).as_posix().casefold()
        if path.is_symlink():
            try:
                path.resolve().relative_to(app_path.resolve())
            except ValueError:
                forbidden.append(relative + " -> external symlink")
        if (
            relative.endswith(".py")
            or forbidden_app_member(relative)
            or "/deeptutor/deeptutor" in relative
            or "/deeptutor_cli/" in relative
        ):
            forbidden.append(relative)
    if forbidden:
        raise MacOSBuildError(f"app contains forbidden runtime/source data: {forbidden[:5]}")

    lipo = shutil.which("lipo")
    if lipo is None:
        raise MacOSBuildError("lipo is required for architecture verification")
    architectures = _run([lipo, "-archs", str(executable)]).stdout.strip().split()
    if architectures != ["arm64"]:
        raise MacOSBuildError(f"app executable must be arm64-only, got {architectures}")
    macho_dependencies = _verify_macho_dependencies(app_path, project_root)
    return {
        "status": "verified",
        "app": str(app_path),
        "architecture": architectures[0],
        "info_plist": expected_plist,
        "external_python": {
            "status": macho_dependencies["status"],
            "dependencies": macho_dependencies["dependencies"],
        },
        "macho_dependencies": macho_dependencies,
        "licenses": license_verification,
    }


def sign_and_verify(
    path: Path,
    *,
    mode: str,
    identity: str | None,
    assess_type: str,
) -> dict[str, Any]:
    codesign = shutil.which("codesign")
    spctl = shutil.which("spctl")
    if codesign is None or spctl is None:
        raise MacOSBuildError("codesign and spctl are required")
    if mode == "dev-adhoc":
        sign_command = [codesign, "--force", "--deep", "--sign", "-", str(path)]
    else:
        assert identity is not None
        sign_command = [
            codesign,
            "--force",
            "--deep",
            "--options",
            "runtime",
            "--timestamp",
            "--sign",
            identity,
            str(path),
        ]
    _run(sign_command)
    verify = _run(
        [codesign, "--verify", "--deep", "--strict", "--verbose=4", str(path)]
    )
    display = _run([codesign, "--display", "--verbose=4", str(path)], check=False)
    assessment = _run(
        [spctl, "--assess", "--type", assess_type, "--verbose=4", str(path)],
        check=False,
    )
    if mode == "developer-id" and identity not in (display.stderr + display.stdout):
        raise MacOSBuildError("signed artifact does not report the requested Developer ID")
    return {
        "status": "verified",
        "mode": mode,
        "codesign": (verify.stderr or verify.stdout).strip() or "valid",
        "gatekeeper": {
            "status": "accepted" if assessment.returncode == 0 else "not_accepted",
            "detail": (assessment.stderr or assessment.stdout).strip(),
        },
    }


def run_bundle_doctor(app_path: Path) -> dict[str, Any]:
    executable = app_path / "Contents" / "MacOS" / APP_NAME
    with tempfile.TemporaryDirectory(prefix="researchapp-native-doctor-") as temporary:
        temporary_root = Path(temporary)
        report_path = temporary_root / "doctor.json"
        environment = os.environ.copy()
        for variable in (
            "PYTHONHOME",
            "PYTHONPATH",
            "RESEARCHAPP_DATA_DIR",
            "RESEARCHAPP_FRONTEND_DIST",
        ):
            environment.pop(variable, None)
        result = subprocess.run(
            [str(executable), "--doctor-json", str(report_path)],
            cwd=temporary_root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if result.returncode or not report_path.is_file():
            detail = (result.stderr or result.stdout).strip()
            raise MacOSBuildError(f"frozen bundle doctor failed: {detail}")
        report = json.loads(report_path.read_text(encoding="utf-8"))
    if not report.get("self_contained") or report.get("architecture") != "arm64":
        raise MacOSBuildError(f"frozen bundle doctor rejected the app: {report}")
    return report


def native_runtime_smoke_command(
    app_path: Path,
    *,
    data_dir: Path,
    web_port: int,
    api_port: int,
) -> list[str]:
    """Build the explicit, browser-free command used for frozen runtime QA."""

    if (
        web_port == api_port
        or not (1 <= web_port <= 65_535)
        or not (1 <= api_port <= 65_535)
    ):
        raise MacOSBuildError("native runtime smoke needs two distinct valid ports")
    return [
        str(app_path / "Contents" / "MacOS" / APP_NAME),
        "--data-dir",
        str(data_dir.resolve()),
        "--web-port",
        str(web_port),
        "--api-port",
        str(api_port),
        "--no-open-browser",
    ]


def validate_native_runtime_health(
    payload: object,
    *,
    expected_data_root_fingerprint: str,
) -> dict[str, Any]:
    """Validate and normalize the public health contract exercised by the app."""

    if not isinstance(payload, dict):
        raise MacOSBuildError("native runtime health is not a JSON object")
    if payload.get("status") != "ok" or payload.get("service") != "researchapp-v2":
        raise MacOSBuildError("native runtime health reports the wrong service or status")
    instance = payload.get("instance")
    if not isinstance(instance, dict):
        raise MacOSBuildError("native runtime health has no instance identity")
    boot_id = instance.get("boot_id")
    if not isinstance(boot_id, str) or re.fullmatch(r"[0-9a-f]{32}", boot_id) is None:
        raise MacOSBuildError("native runtime health has no valid boot_id")
    fingerprint = instance.get("data_root_fingerprint")
    if (
        not isinstance(fingerprint, str)
        or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None
        or fingerprint != expected_data_root_fingerprint
    ):
        raise MacOSBuildError("native runtime health belongs to another data root")
    worker = payload.get("worker")
    if (
        not isinstance(worker, dict)
        or worker.get("enabled") is not True
        or worker.get("running") is not True
    ):
        raise MacOSBuildError("native runtime background worker is not running")
    return {
        "status": payload["status"],
        "service": payload["service"],
        "boot_id": boot_id,
        "data_root_fingerprint": fingerprint,
        "worker": {
            "enabled": True,
            "running": True,
            "last_error": worker.get("last_error"),
        },
    }


def validate_native_workbench_response(
    *,
    status: int,
    content_type: str,
    body: bytes,
) -> dict[str, Any]:
    """Reject an API response or incomplete SPA in place of the workbench."""

    if status != 200:
        raise MacOSBuildError(f"native workbench returned HTTP {status}")
    if "text/html" not in content_type.casefold():
        raise MacOSBuildError("native workbench did not return HTML")
    text = body.decode("utf-8", errors="replace")
    if "ResearchApp" not in text or '<div id="root"></div>' not in text:
        raise MacOSBuildError("native workbench HTML is incomplete")
    return {
        "status": "verified",
        "http_status": status,
        "content_type": content_type,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }


def _allocate_loopback_ports(count: int = 2) -> tuple[int, ...]:
    reservations: list[socket.socket] = []
    try:
        for _index in range(count):
            reservation = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            reservation.bind((LOOPBACK_HOST, 0))
            reservations.append(reservation)
        ports = tuple(int(item.getsockname()[1]) for item in reservations)
    finally:
        for reservation in reservations:
            reservation.close()
    if len(set(ports)) != count:
        raise MacOSBuildError("could not reserve distinct loopback ports")
    return ports


def _read_http(
    *,
    port: int,
    path: str,
    timeout: float = 1.0,
) -> tuple[int, str, bytes]:
    connection = http.client.HTTPConnection(LOOPBACK_HOST, port, timeout=timeout)
    try:
        connection.request("GET", path, headers={"Accept": "*/*"})
        response = connection.getresponse()
        return (
            response.status,
            response.getheader("Content-Type", ""),
            response.read(),
        )
    finally:
        connection.close()


def _smoke_log_tail(path: Path, *, limit: int = 4_000) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return content[-limit:].strip()


def run_bundle_runtime_smoke(app_path: Path) -> dict[str, Any]:
    """Start the signed frozen app against an isolated root and stop it cleanly."""

    app_path = app_path.resolve()
    executable = app_path / "Contents" / "MacOS" / APP_NAME
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise MacOSBuildError("native runtime smoke executable is missing")
    web_port, api_port = _allocate_loopback_ports()
    started_at = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="researchapp-native-runtime-") as temporary:
        temporary_root = Path(temporary)
        sandbox_home = temporary_root / "home"
        data_dir = temporary_root / "data"
        sandbox_home.mkdir(mode=0o700)
        data_dir.mkdir(mode=0o700)
        browser_marker = temporary_root / "browser-opened"
        browser_probe = temporary_root / "browser-probe"
        browser_probe.write_text(
            "#!/bin/sh\n"
            f"/usr/bin/touch {str(browser_marker)!r}\n",
            encoding="utf-8",
        )
        browser_probe.chmod(0o700)
        stdout_path = temporary_root / "stdout.log"
        stderr_path = temporary_root / "stderr.log"
        expected_fingerprint = data_root_fingerprint(data_dir)
        command = native_runtime_smoke_command(
            app_path,
            data_dir=data_dir,
            web_port=web_port,
            api_port=api_port,
        )
        environment = os.environ.copy()
        for variable in (
            "PYTHONHOME",
            "PYTHONPATH",
            "RESEARCHAPP_DATA_DIR",
            "RESEARCHAPP_FRONTEND_DIST",
        ):
            environment.pop(variable, None)
        environment.update(
            {
                "HOME": str(sandbox_home),
                "BROWSER": str(browser_probe),
                "RESEARCHAPP_DISABLE_NATIVE_ALERTS": "1",
            }
        )
        process: subprocess.Popen[str] | None = None
        smoke_error: Exception | None = None
        health_result: dict[str, Any] | None = None
        workbench_result: dict[str, Any] | None = None
        shutdown: dict[str, Any] = {"status": "not_started", "returncode": None}
        with stdout_path.open("w", encoding="utf-8") as stdout_handle, stderr_path.open(
            "w", encoding="utf-8"
        ) as stderr_handle:
            try:
                process = subprocess.Popen(
                    command,
                    cwd=temporary_root,
                    env=environment,
                    stdout=stdout_handle,
                    stderr=stderr_handle,
                    text=True,
                    start_new_session=True,
                )
                deadline = time.monotonic() + NATIVE_SMOKE_TIMEOUT_SECONDS
                last_health_error: Exception | None = None
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise MacOSBuildError(
                            f"native app exited during startup with {process.returncode}"
                        )
                    try:
                        status, _content_type, body = _read_http(
                            port=api_port,
                            path="/api/v1/health",
                        )
                        if status != 200:
                            raise MacOSBuildError(
                                f"native runtime health returned HTTP {status}"
                            )
                        health_result = validate_native_runtime_health(
                            json.loads(body),
                            expected_data_root_fingerprint=expected_fingerprint,
                        )
                        break
                    except (
                        MacOSBuildError,
                        http.client.HTTPException,
                        OSError,
                        ValueError,
                    ) as error:
                        last_health_error = error
                        time.sleep(0.1)
                if health_result is None:
                    detail = f": {last_health_error}" if last_health_error else ""
                    raise MacOSBuildError(
                        f"native runtime health was not ready after "
                        f"{NATIVE_SMOKE_TIMEOUT_SECONDS:.0f} seconds{detail}"
                    )

                last_workbench_error: Exception | None = None
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise MacOSBuildError(
                            f"native app exited before workbench verification "
                            f"with {process.returncode}"
                        )
                    try:
                        status, content_type, body = _read_http(
                            port=web_port,
                            path="/",
                        )
                        workbench_result = validate_native_workbench_response(
                            status=status,
                            content_type=content_type,
                            body=body,
                        )
                        break
                    except (
                        MacOSBuildError,
                        http.client.HTTPException,
                        OSError,
                        ValueError,
                    ) as error:
                        last_workbench_error = error
                        time.sleep(0.1)
                if workbench_result is None:
                    detail = f": {last_workbench_error}" if last_workbench_error else ""
                    raise MacOSBuildError(
                        f"native workbench was not ready after "
                        f"{NATIVE_SMOKE_TIMEOUT_SECONDS:.0f} seconds{detail}"
                    )
                if browser_marker.exists():
                    raise MacOSBuildError("native runtime smoke opened a browser")
                if (sandbox_home / ".researchapp").exists():
                    raise MacOSBuildError(
                        "native runtime smoke wrote to the default home data root"
                    )
                if not (data_dir / "researchapp.sqlite3").is_file():
                    raise MacOSBuildError(
                        "native runtime smoke did not initialize its explicit data root"
                    )
            except Exception as error:
                smoke_error = error
            finally:
                if process is not None and process.poll() is None:
                    process.terminate()
                    try:
                        returncode = process.wait(timeout=20)
                        shutdown = {
                            "status": "clean" if returncode == 0 else "failed",
                            "signal": "SIGTERM",
                            "returncode": returncode,
                        }
                    except subprocess.TimeoutExpired:
                        process.kill()
                        returncode = process.wait(timeout=5)
                        shutdown = {
                            "status": "forced",
                            "signal": "SIGKILL",
                            "returncode": returncode,
                        }
                elif process is not None:
                    shutdown = {
                        "status": "unexpected_exit",
                        "returncode": process.returncode,
                    }

        if smoke_error is not None or shutdown["status"] != "clean":
            logs = "\n".join(
                part
                for part in (
                    _smoke_log_tail(stdout_path),
                    _smoke_log_tail(stderr_path),
                    _smoke_log_tail(data_dir / "logs" / "native-launcher.log"),
                )
                if part
            )
            reason = str(smoke_error) if smoke_error is not None else str(shutdown)
            suffix = f"\n{logs}" if logs else ""
            raise MacOSBuildError(f"frozen native runtime smoke failed: {reason}{suffix}")
        assert health_result is not None
        assert workbench_result is not None
        return {
            "status": "verified",
            "host": LOOPBACK_HOST,
            "ports": {"web": web_port, "api": api_port},
            "browser_opened": False,
            "data_isolation": {
                "temporary": True,
                "default_home_root_created": False,
                "database_created": True,
                "data_root_fingerprint": expected_fingerprint,
            },
            "health": health_result,
            "workbench": workbench_result,
            "shutdown": shutdown,
            "duration_ms": round((time.monotonic() - started_at) * 1_000, 2),
        }


def create_dmg(app_path: Path, destination: Path) -> dict[str, Any]:
    hdiutil = shutil.which("hdiutil")
    if hdiutil is None:
        raise MacOSBuildError("hdiutil is required to build a DMG")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="researchapp-dmg-") as temporary:
        staging = Path(temporary) / "ResearchApp"
        staging.mkdir()
        shutil.copytree(app_path, staging / app_path.name, symlinks=True)
        os.symlink("/Applications", staging / "Applications")
        _run(
            [
                hdiutil,
                "create",
                "-volname",
                APP_NAME,
                "-srcfolder",
                str(staging),
                "-ov",
                "-format",
                "UDZO",
                str(destination),
            ],
            timeout=900,
        )
    verification = verify_dmg(destination)
    return {
        "status": "verified",
        "dmg": str(destination),
        "bytes": destination.stat().st_size,
        "sha256": _sha256_file(destination),
        "hdiutil": verification["hdiutil"],
    }


def verify_dmg(destination: Path) -> dict[str, Any]:
    hdiutil = shutil.which("hdiutil")
    if hdiutil is None:
        raise MacOSBuildError("hdiutil is required to verify a DMG")
    verification = _run([hdiutil, "verify", str(destination)], timeout=300)
    return {
        "status": "verified",
        "dmg": str(destination),
        "bytes": destination.stat().st_size,
        "sha256": _sha256_file(destination),
        "hdiutil": (verification.stdout or verification.stderr).strip(),
    }


def notarize_and_staple(dmg: Path, profile: str) -> dict[str, Any]:
    xcrun = shutil.which("xcrun")
    if xcrun is None:
        raise MacOSBuildError("xcrun is required for notarization")
    submission = _run(
        [
            xcrun,
            "notarytool",
            "submit",
            str(dmg),
            "--keychain-profile",
            profile,
            "--wait",
            "--output-format",
            "json",
        ],
        timeout=3600,
    )
    try:
        payload = json.loads(submission.stdout)
    except json.JSONDecodeError as error:
        raise MacOSBuildError("notarytool returned unreadable output") from error
    if str(payload.get("status", "")).casefold() != "accepted":
        raise MacOSBuildError(f"notarization was not accepted: {payload}")
    _run([xcrun, "stapler", "staple", str(dmg)], timeout=300)
    _run([xcrun, "stapler", "validate", str(dmg)], timeout=300)
    return {"status": "accepted", "submission": payload, "stapled": True}


def build(args: argparse.Namespace) -> dict[str, Any]:
    project_root = Path(__file__).resolve().parents[1]
    validate_signing_request(args.sign_mode, args.identity)
    version_contract = project_version_contract(project_root, args.version)
    source_metadata = release_source_metadata(project_root)
    if args.require_release_ready and not source_metadata["worktree_clean"]:
        raise MacOSBuildError(
            "formal release builds require a clean, fully tracked Git worktree"
        )
    capabilities = detect_capabilities(notary_profile=args.notary_profile)
    if capabilities["platform"] != "Darwin" or capabilities["architecture"] != "arm64":
        raise MacOSBuildError("the arm64 app must be built on Apple Silicon macOS")
    if capabilities["pyinstaller"] != "ready":
        raise MacOSBuildError(
            "PyInstaller is missing; install packaging/macos/requirements.txt"
        )
    if args.sign_mode == "developer-id":
        assert args.identity is not None
        _require_developer_identity(args.identity)

    output_dir = args.output_dir.expanduser().resolve()
    work_dir = project_root / "build" / "macos" / "pyinstaller"
    frontend = project_root / "dist"
    if not args.skip_frontend_build:
        npm = shutil.which("npm")
        if npm is None:
            raise MacOSBuildError("npm is required to build the frontend")
        _run([npm, "run", "build"], cwd=project_root, timeout=900)
    if not (frontend / "index.html").is_file():
        raise MacOSBuildError("built frontend is missing; run npm run build")

    icon = project_root / "build" / "macos" / "ResearchApp.icns"
    icon_result = build_icns(
        project_root,
        project_root / "public" / "icons" / "v2" / "icon-512.svg",
        icon,
    )
    migration_bundle = compile_alembic_bundle(
        project_root / "backend" / "researchapp" / "migrations",
        work_dir / "embedded-migrations",
    )
    try:
        license_bundle_result = materialize_release_license_bundle(
            project_root,
            project_root / "build" / "release-licenses",
        )
    except LicenseAuditError as error:
        raise MacOSBuildError(f"release license audit failed: {error}") from error
    license_bundle = Path(str(license_bundle_result["path"]))
    output_dir.mkdir(parents=True, exist_ok=True)
    command = pyinstaller_command(
        project_root=project_root,
        output_dir=output_dir,
        work_dir=work_dir,
        frontend=frontend,
        icon=icon,
        sign_mode=args.sign_mode,
        identity=args.identity,
        migrations=migration_bundle,
        license_bundle=license_bundle,
    )
    pyinstaller_environment = os.environ.copy()
    pyinstaller_environment["PYINSTALLER_CONFIG_DIR"] = str(work_dir / "config")
    _run(
        command,
        cwd=project_root,
        env=pyinstaller_environment,
        timeout=1800,
    )
    app_path = output_dir / f"{APP_NAME}.app"
    resources = app_path / "Contents" / "Resources"
    resources.mkdir(parents=True, exist_ok=True)
    shutil.copy2(icon, resources / "ResearchApp.icns")
    write_and_validate_info_plist(
        app_path,
        version=args.version,
        build_number=args.build_number,
    )
    bundle_verification = verify_app_bundle(
        app_path,
        project_root=project_root,
        version=args.version,
        build_number=args.build_number,
    )
    signing = sign_and_verify(
        app_path,
        mode=args.sign_mode,
        identity=args.identity,
        assess_type="execute",
    )
    doctor = run_bundle_doctor(app_path)
    runtime_smoke = run_bundle_runtime_smoke(app_path)

    dmg_path = output_dir / f"ResearchApp-{args.version}-macos-arm64.dmg"
    dmg = create_dmg(app_path, dmg_path)
    dmg_signing = sign_and_verify(
        dmg_path,
        mode=args.sign_mode,
        identity=args.identity,
        assess_type="install",
    )
    if args.notarize:
        if args.sign_mode != "developer-id":
            raise MacOSBuildError("ad-hoc development builds cannot be notarized")
        if not args.notary_profile:
            raise MacOSBuildError("notarization needs --notary-profile credentials")
        notarization = notarize_and_staple(dmg_path, args.notary_profile)
        # Reassess only after the ticket is stapled.
        final_gatekeeper = _run(
            [
                shutil.which("spctl") or "spctl",
                "--assess",
                "--type",
                "install",
                "--verbose=4",
                str(dmg_path),
            ],
            check=False,
        )
        if final_gatekeeper.returncode:
            raise MacOSBuildError(
                "notarized DMG still failed Gatekeeper assessment: "
                + (final_gatekeeper.stderr or final_gatekeeper.stdout).strip()
            )
    else:
        notarization = capabilities["notarization"]
    final_dmg_verification = verify_dmg(dmg_path)

    release_ready = (
        args.sign_mode == "developer-id"
        and notarization.get("status") == "accepted"
        and dmg_signing["status"] == "verified"
        and source_metadata["worktree_clean"]
    )
    report = {
        "status": "built",
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "version": args.version,
        "version_contract": version_contract,
        "build_number": args.build_number,
        "app": str(app_path),
        "dmg": str(dmg_path),
        "release_ready": release_ready,
        "development_build": args.sign_mode == "dev-adhoc",
        "source": source_metadata,
        "capabilities": capabilities,
        "icon": icon_result,
        "bundle": bundle_verification,
        "signing": signing,
        "doctor": doctor,
        "runtime_smoke": runtime_smoke,
        "dmg_creation": dmg,
        "dmg_verification": final_dmg_verification,
        "dmg_signing": dmg_signing,
        "notarization": notarization,
        "update_installation_policy": "signed_manifest_required_no_auto_installer",
    }
    report_path = output_dir / "build-report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if args.require_release_ready and not release_ready:
        raise MacOSBuildError(
            f"formal release gate is not ready; inspect {report_path}"
        )
    return report


def main() -> int:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default=DEFAULT_VERSION)
    parser.add_argument("--build-number", default="1")
    parser.add_argument(
        "--sign-mode",
        choices=("dev-adhoc", "developer-id"),
        help="ad-hoc is explicitly development-only; formal releases require Developer ID",
    )
    parser.add_argument("--identity", help="Developer ID Application identity")
    parser.add_argument("--notary-profile", help="notarytool keychain profile")
    parser.add_argument("--notarize", action="store_true")
    parser.add_argument("--require-release-ready", action="store_true")
    parser.add_argument("--skip-frontend-build", action="store_true")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=project_root / "release" / "macos",
    )
    parser.add_argument("--capabilities", action="store_true")
    parser.add_argument("--check-versions", action="store_true")
    args = parser.parse_args()
    if args.capabilities:
        print(json.dumps(detect_capabilities(notary_profile=args.notary_profile), ensure_ascii=False))
        return 0
    if args.check_versions:
        print(json.dumps(
            project_version_contract(project_root, args.version),
            ensure_ascii=False,
        ))
        return 0
    if args.sign_mode is None:
        parser.error("--sign-mode is required for a build")
    try:
        result = build(args)
    except (MacOSBuildError, OSError, subprocess.TimeoutExpired) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
