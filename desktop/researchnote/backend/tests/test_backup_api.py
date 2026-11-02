from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app
from backend.researchapp.secrets import SecretStore


class MemoryKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        self.values.pop((service, username), None)


@pytest.fixture
def backup_client(tmp_path: Path):
    app = create_app(
        data_dir=tmp_path,
        secret_store=SecretStore(MemoryKeyring(), {}),
        start_worker=False,
    )
    with TestClient(app) as client:
        session = client.get("/api/v1/session")
        assert session.status_code == 200
        yield client, tmp_path


def _assert_no_absolute_data_path(payload: object, data_dir: Path) -> None:
    serialized = json.dumps(payload, ensure_ascii=False)
    assert str(data_dir.resolve()) not in serialized


def test_backup_catalog_create_and_verify_expose_only_safe_metadata(
    backup_client,
) -> None:
    client, data_dir = backup_client

    empty = client.get("/api/v1/backups")
    assert empty.status_code == 200
    assert empty.json() == []

    created = client.post("/api/v1/backups", json={})
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "created"
    assert body["filename"].startswith("researchapp-")
    assert body["filename"].endswith(".zip")
    assert body["bytes"] > 0
    assert body["format"] == "researchapp-backup-v3"
    assert body["secretsIncluded"] is False
    assert "path" not in body
    _assert_no_absolute_data_path(body, data_dir)

    digest = body["archiveSha256"]
    expected_etag = f'"{digest}"'
    assert re.fullmatch(r'"[0-9a-f]{64}"', created.headers["etag"])
    assert created.headers["etag"] == expected_etag
    archive = data_dir / "backups" / body["filename"]
    assert archive.is_file()

    catalog = client.get("/api/v1/backups")
    assert catalog.status_code == 200
    assert catalog.json() == [{
        "filename": body["filename"],
        "bytes": archive.stat().st_size,
        "modifiedAt": catalog.json()[0]["modifiedAt"],
    }]
    _assert_no_absolute_data_path(catalog.json(), data_dir)

    verified = client.get(f"/api/v1/backups/{body['filename']}/verify")
    assert verified.status_code == 200
    assert verified.headers["etag"] == expected_etag
    assert verified.json()["archiveSha256"] == digest
    assert verified.json()["membersVerified"] > 0
    assert "path" not in verified.json()
    _assert_no_absolute_data_path(verified.json(), data_dir)

    missing = client.get("/api/v1/backups/missing.zip/verify")
    assert missing.status_code == 422
    assert missing.json()["error"] == "backup_validation_error"

    archive.write_bytes(b"not a zip archive")
    corrupt = client.get(f"/api/v1/backups/{body['filename']}/verify")
    assert corrupt.status_code == 422
    assert corrupt.json()["error"] == "backup_validation_error"
    _assert_no_absolute_data_path(corrupt.json(), data_dir)


def test_restore_schedule_requires_confirmation_etag_and_supports_cancellation(
    backup_client,
) -> None:
    client, data_dir = backup_client
    idle = client.get("/api/v1/backups/pending-restore")
    assert idle.status_code == 200
    assert idle.json() == {"status": "idle", "restartRequired": False}
    assert "etag" not in idle.headers

    created = client.post("/api/v1/backups", json={})
    filename = created.json()["filename"]
    archive_etag = created.headers["etag"]

    wrong_confirmation = client.post(
        f"/api/v1/backups/{filename}/schedule-restore",
        headers={"If-Match": archive_etag},
        json={"confirmFilename": f"copy-{filename}"},
    )
    assert wrong_confirmation.status_code == 422
    assert wrong_confirmation.json()["error"] == "validation_error"

    missing_etag = client.post(
        f"/api/v1/backups/{filename}/schedule-restore",
        json={"confirmFilename": filename},
    )
    assert missing_etag.status_code == 409
    assert missing_etag.json()["error"] == "if_match_required"

    stale_etag = client.post(
        f"/api/v1/backups/{filename}/schedule-restore",
        headers={"If-Match": f'"{"0" * 64}"'},
        json={"confirmFilename": filename},
    )
    assert stale_etag.status_code == 409
    assert stale_etag.json()["error"] == "stale_backup"

    scheduled = client.post(
        f"/api/v1/backups/{filename}/schedule-restore",
        headers={"If-Match": archive_etag},
        json={"confirmFilename": filename},
    )
    assert scheduled.status_code == 202
    assert scheduled.headers["etag"] == archive_etag
    assert scheduled.json() == {
        "status": "staged",
        "filename": filename,
        "archiveSha256": created.json()["archiveSha256"],
        "format": "researchapp-backup-v3",
        "restartRequired": True,
        "restartMessage": "重启 ResearchApp 后，将在数据库初始化前恢复该备份。",
    }
    _assert_no_absolute_data_path(scheduled.json(), data_dir)

    pending = client.get("/api/v1/backups/pending-restore")
    assert pending.status_code == 200
    assert pending.headers["etag"] == archive_etag
    assert pending.json()["status"] == "pending"
    assert pending.json()["filename"] == filename
    assert pending.json()["restartRequired"] is True
    _assert_no_absolute_data_path(pending.json(), data_dir)

    another = client.post("/api/v1/backups", json={})
    conflict = client.post(
        f"/api/v1/backups/{another.json()['filename']}/schedule-restore",
        headers={"If-Match": another.headers["etag"]},
        json={"confirmFilename": another.json()["filename"]},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"] == "restore_conflict"

    missing_cancel_etag = client.delete("/api/v1/backups/pending-restore")
    assert missing_cancel_etag.status_code == 409
    assert missing_cancel_etag.json()["error"] == "if_match_required"

    stale_cancel = client.delete(
        "/api/v1/backups/pending-restore",
        headers={"If-Match": f'"{"f" * 64}"'},
    )
    assert stale_cancel.status_code == 409
    assert stale_cancel.json()["error"] == "stale_pending_restore"

    cancelled = client.delete(
        "/api/v1/backups/pending-restore",
        headers={"If-Match": archive_etag},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["filename"] == filename
    assert cancelled.json()["restartRequired"] is True
    _assert_no_absolute_data_path(cancelled.json(), data_dir)

    after = client.get("/api/v1/backups/pending-restore")
    assert after.status_code == 200
    assert after.json() == {"status": "idle", "restartRequired": False}

    repeated_cancel = client.delete(
        "/api/v1/backups/pending-restore",
        headers={"If-Match": archive_etag},
    )
    assert repeated_cancel.status_code == 409
    assert repeated_cancel.json()["error"] == "restore_not_staged"
