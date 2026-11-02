from __future__ import annotations

import json
from pathlib import Path
import plistlib
import socket

from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest

from backend.researchapp import native_launcher
from backend.researchapp.migrations import ALEMBIC_HEAD_REVISION
from backend.researchapp.native_launcher import (
    AlreadyRunningError,
    NativeInstanceLock,
    native_doctor,
    port_diagnostics,
    run_native_workbench,
)
from scripts.build_macos_app import (
    MacOSBuildError,
    compile_alembic_bundle,
    expected_info_plist,
    forbidden_app_member,
    native_runtime_smoke_command,
    project_version_contract,
    pyinstaller_command,
    validate_native_runtime_health,
    validate_native_workbench_response,
    validate_signing_request,
    write_and_validate_info_plist,
)
from scripts.build_macos_icons import ICNS_CHUNKS, validate_icns, write_modern_icns
from scripts.build_macos_update_manifest import (
    UpdateManifestError,
    canonical_payload,
    create_signed_manifest,
    generate_keypair,
    verify_manifest,
)


def test_native_instance_lock_is_exclusive_and_recoverable(tmp_path: Path) -> None:
    first = NativeInstanceLock(tmp_path).acquire()
    with pytest.raises(AlreadyRunningError, match="already running"):
        NativeInstanceLock(tmp_path).acquire()
    first.__exit__(None, None, None)

    with NativeInstanceLock(tmp_path) as acquired:
        payload = json.loads(acquired.path.read_text(encoding="utf-8"))
        assert payload["pid"] > 0
        assert payload["web_url"] == "http://127.0.0.1:3782"
        assert acquired.path.stat().st_mode & 0o777 == 0o600


def test_native_doctor_checks_embedded_frontend_without_writing_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frontend = tmp_path / "frontend"
    (frontend / "assets").mkdir(parents=True)
    (frontend / "index.html").write_text("<main>ResearchApp</main>", encoding="utf-8")
    (frontend / "assets" / "app.js").write_text("export {};", encoding="utf-8")
    monkeypatch.setattr(native_launcher.platform, "machine", lambda: "arm64")

    report = native_doctor(frontend_dir=frontend, check_ports=False)
    assert report["status"] == "ready"
    assert report["frontend"]["status"] == "ready"
    assert report["runtime"]["host"] == "127.0.0.1"
    assert not (tmp_path / ".researchapp").exists()


def test_port_diagnostics_reports_an_occupied_loopback_port() -> None:
    occupied = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    occupied.bind(("127.0.0.1", 0))
    occupied.listen()
    occupied_port = int(occupied.getsockname()[1])
    free_probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    free_probe.bind(("127.0.0.1", 0))
    free_port = int(free_probe.getsockname()[1])
    free_probe.close()
    try:
        report = port_diagnostics(web_port=occupied_port, api_port=free_port)
    finally:
        occupied.close()
    assert report["ready"] is False
    assert report["web_port"] == {"port": occupied_port, "available": False}
    assert report["api_port"]["available"] is True


def test_native_launcher_prepares_recovery_before_creating_api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text("<main>ResearchApp</main>", encoding="utf-8")
    data_dir = tmp_path / "native-data"
    observed: list[Path] = []

    def stop_after_preparation(_repository, root: Path):
        observed.append(root)
        raise RuntimeError("recovery preflight reached")

    monkeypatch.setattr(
        native_launcher,
        "initialize_repository_safely",
        stop_after_preparation,
    )
    with pytest.raises(RuntimeError, match="recovery preflight reached"):
        run_native_workbench(
            data_dir=data_dir,
            frontend_dir=frontend,
            open_browser=False,
        )
    assert observed == [data_dir.resolve()]


def test_info_plist_generation_and_signing_policy(tmp_path: Path) -> None:
    app = tmp_path / "ResearchApp.app"
    actual = write_and_validate_info_plist(app, version="2.0.0", build_number="42")
    assert actual == expected_info_plist("2.0.0", "42")
    assert plistlib.loads((app / "Contents" / "Info.plist").read_bytes())[
        "LSMultipleInstancesProhibited"
    ] is True

    validate_signing_request("dev-adhoc", None)
    validate_signing_request(
        "developer-id", "Developer ID Application: ResearchApp Test (ABCDE12345)"
    )
    with pytest.raises(MacOSBuildError, match="formal releases require"):
        validate_signing_request("developer-id", None)
    with pytest.raises(MacOSBuildError, match="must not specify"):
        validate_signing_request("dev-adhoc", "Developer ID Application: Wrong")
    with pytest.raises(MacOSBuildError, match="numeric dotted"):
        expected_info_plist("2.0.0a1", "1")


def test_product_and_macos_versions_have_one_explicit_contract() -> None:
    project_root = Path(__file__).resolve().parents[2]
    assert project_version_contract(project_root, "2.0.0") == {
        "product_version": "2.0.0a1",
        "npm_version": "2.0.0-alpha.1",
        "marketing_version": "2.0.0",
        "release_channel": "prerelease",
    }
    with pytest.raises(MacOSBuildError, match="does not match product"):
        project_version_contract(project_root, "2.0.1")


def test_pyinstaller_command_embeds_frontend_and_never_user_data(tmp_path: Path) -> None:
    root = tmp_path / "checkout"
    command = pyinstaller_command(
        project_root=root,
        output_dir=root / "release" / "macos",
        work_dir=root / "build" / "macos",
        frontend=root / "dist",
        icon=root / "build" / "ResearchApp.icns",
        sign_mode="dev-adhoc",
        identity=None,
        migrations=root / "build" / "alembic",
    )
    joined = "\n".join(command)
    assert "dist:backend/researchapp/_frontend" in joined
    assert "build/alembic:backend/researchapp/migrations" in joined
    assert "build/release-licenses:backend/researchapp/_licenses" in joined
    assert "THIRD_PARTY.md:backend/researchapp/_licenses" not in joined
    assert "--target-architecture\narm64" in joined
    assert "data/user" not in joined
    assert "--codesign-identity" not in command


def test_native_runtime_smoke_command_is_isolated_and_browser_free(
    tmp_path: Path,
) -> None:
    app = tmp_path / "ResearchApp.app"
    data_dir = tmp_path / "isolated-data"

    command = native_runtime_smoke_command(
        app,
        data_dir=data_dir,
        web_port=37_821,
        api_port=38_011,
    )

    assert command == [
        str(app / "Contents" / "MacOS" / "ResearchApp"),
        "--data-dir",
        str(data_dir.resolve()),
        "--web-port",
        "37821",
        "--api-port",
        "38011",
        "--no-open-browser",
    ]
    assert ".researchapp" not in "\n".join(command)
    with pytest.raises(MacOSBuildError, match="distinct valid ports"):
        native_runtime_smoke_command(
            app,
            data_dir=data_dir,
            web_port=37_821,
            api_port=37_821,
        )


def test_native_runtime_smoke_validates_health_worker_and_workbench() -> None:
    fingerprint = "a" * 64
    health = {
        "status": "ok",
        "service": "researchapp-v2",
        "instance": {
            "boot_id": "0123456789abcdef0123456789abcdef",
            "data_root_fingerprint": fingerprint,
        },
        "worker": {"enabled": True, "running": True, "last_error": None},
    }

    assert validate_native_runtime_health(
        health,
        expected_data_root_fingerprint=fingerprint,
    ) == {
        "status": "ok",
        "service": "researchapp-v2",
        "boot_id": "0123456789abcdef0123456789abcdef",
        "data_root_fingerprint": fingerprint,
        "worker": {"enabled": True, "running": True, "last_error": None},
    }
    html = (
        b"<!doctype html><title>ResearchApp</title>"
        b'<body><div id="root"></div></body>'
    )
    workbench = validate_native_workbench_response(
        status=200,
        content_type="text/html; charset=utf-8",
        body=html,
    )
    assert workbench["status"] == "verified"
    assert workbench["bytes"] == len(html)
    assert len(workbench["sha256"]) == 64

    stopped_worker = json.loads(json.dumps(health))
    stopped_worker["worker"]["running"] = False
    with pytest.raises(MacOSBuildError, match="worker is not running"):
        validate_native_runtime_health(
            stopped_worker,
            expected_data_root_fingerprint=fingerprint,
        )
    with pytest.raises(MacOSBuildError, match="another data root"):
        validate_native_runtime_health(
            health,
            expected_data_root_fingerprint="b" * 64,
        )
    with pytest.raises(MacOSBuildError, match="did not return HTML"):
        validate_native_workbench_response(
            status=200,
            content_type="application/json",
            body=b"{}",
        )


@pytest.mark.parametrize(
    "relative",
    (
        "Contents/Resources/backend/researchapp/_frontend/.env.production",
        "Contents/Resources/backend/researchapp/user.sqlite3",
        "Contents/Resources/backend/researchapp/provider-secrets.json",
        "Contents/Resources/backend/researchapp/vector-indexes/vector_store.json",
        "Contents/Resources/backend/researchapp/runtime/native-launcher.lock",
    ),
)
def test_native_bundle_guard_rejects_secrets_user_state_and_indexes(
    relative: str,
) -> None:
    assert forbidden_app_member(relative)


def test_native_alembic_bundle_is_sourceless_and_complete(tmp_path: Path) -> None:
    source = tmp_path / "migrations"
    versions = source / "versions"
    versions.mkdir(parents=True)
    (source / "env.py").write_text("VALUE = 1\n", encoding="utf-8")
    (versions / "0001_revision.py").write_text(
        "revision = '0001'\n", encoding="utf-8"
    )
    (versions / "__init__.py").write_text("", encoding="utf-8")

    bundle = compile_alembic_bundle(source, tmp_path / "bundle")

    assert (bundle / "env.pyc").is_file()
    assert (bundle / "versions" / "0001_revision.pyc").is_file()
    assert not list(bundle.rglob("*.py"))


def test_actual_native_alembic_bundle_exposes_packaged_head(tmp_path: Path) -> None:
    project_root = Path(__file__).resolve().parents[2]
    bundle = compile_alembic_bundle(
        project_root / "backend" / "researchapp" / "migrations",
        tmp_path / "bundle",
    )
    config = Config()
    config.set_main_option("script_location", str(bundle))
    config.set_main_option("sourceless", "true")

    assert ScriptDirectory.from_config(config).get_current_head() == ALEMBIC_HEAD_REVISION
    assert not list(bundle.rglob("*.py"))


def test_png_backed_icns_contains_all_required_modern_chunks(tmp_path: Path) -> None:
    iconset = tmp_path / "ResearchApp.iconset"
    iconset.mkdir()
    for _chunk_type, name, size in ICNS_CHUNKS:
        header = (
            b"\x89PNG\r\n\x1a\n"
            + b"\x00\x00\x00\x0dIHDR"
            + size.to_bytes(4, "big")
            + size.to_bytes(4, "big")
        )
        (iconset / name).write_bytes(header)
    destination = tmp_path / "ResearchApp.icns"
    write_modern_icns(iconset, destination)
    validate_icns(destination)


def test_signed_update_manifest_verifies_signature_and_artifact(tmp_path: Path) -> None:
    private_key = tmp_path / "update-private.pem"
    public_key = tmp_path / "update-public.pem"
    artifact = tmp_path / "ResearchApp-2.0.0-macos-arm64.dmg"
    artifact.write_bytes(b"signed release artifact")
    generate_keypair(private_key, public_key)
    manifest_path = tmp_path / "update.json"
    manifest = create_signed_manifest(
        artifact=artifact,
        download_url="https://downloads.example.org/ResearchApp-2.0.0-macos-arm64.dmg",
        version="2.0.0",
        private_key_path=private_key,
        output=manifest_path,
        published_at="2026-07-22T00:00:00Z",
    )
    assert len(canonical_payload(manifest)) > 0
    assert verify_manifest(manifest_path, public_key, artifact=artifact) == {
        "status": "verified",
        "version": "2.0.0",
        "key_id": manifest["signature"]["key_id"],
        "artifact_verified": True,
    }

    tampered_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tampered_manifest["version"] = "9.9.9"
    manifest_path.write_text(json.dumps(tampered_manifest), encoding="utf-8")
    with pytest.raises(UpdateManifestError, match="signature verification failed"):
        verify_manifest(manifest_path, public_key)

    create_signed_manifest(
        artifact=artifact,
        download_url="https://downloads.example.org/ResearchApp-2.0.0-macos-arm64.dmg",
        version="2.0.0",
        private_key_path=private_key,
        output=manifest_path,
        published_at="2026-07-22T00:00:00Z",
    )

    artifact.write_bytes(b"tampered")
    with pytest.raises(UpdateManifestError, match="size does not match"):
        verify_manifest(manifest_path, public_key, artifact=artifact)


def test_unsigned_update_manifest_is_never_installable(tmp_path: Path) -> None:
    manifest = tmp_path / "unsigned.json"
    manifest.write_text(
        json.dumps({"format": "researchapp-update-v1", "artifacts": []}),
        encoding="utf-8",
    )
    public_key = tmp_path / "unused.pem"
    with pytest.raises(UpdateManifestError, match="unsigned"):
        verify_manifest(manifest, public_key)
