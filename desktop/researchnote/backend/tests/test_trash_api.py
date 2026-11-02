from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app


def _client(data_dir: Path) -> TestClient:
    client = TestClient(create_app(data_dir=data_dir, start_worker=False))
    assert client.get("/api/v1/session").status_code == 200
    return client


def test_global_trash_requires_exact_confirmation_and_current_strong_etag(
    tmp_path: Path,
) -> None:
    client = _client(tmp_path)
    workspace = client.post(
        "/api/v1/workspaces",
        json={"name": "待永久删除方向"},
    )
    assert workspace.status_code == 201
    deleted = client.delete(
        f"/api/v1/workspaces/{workspace.json()['id']}",
        headers={"If-Match": workspace.headers["etag"]},
    )
    assert deleted.status_code == 200

    preview = client.get("/api/v1/trash/summary")
    assert preview.status_code == 200
    etag = preview.headers["etag"]
    assert etag.startswith('"trash-') and etag.endswith('"')
    assert not etag.startswith("W/")
    assert preview.json()["confirmationPhrase"] == "永久清空回收站"
    assert preview.json()["directCounts"]["workspaces"] == 1
    assert preview.json()["canPurge"] is True

    missing_etag = client.post(
        "/api/v1/trash/empty",
        json={"confirmPhrase": "永久清空回收站"},
    )
    assert missing_etag.status_code == 409
    assert missing_etag.json()["error"] == "if_match_required"

    wrong_phrase = client.post(
        "/api/v1/trash/empty",
        headers={"If-Match": etag},
        json={"confirmPhrase": "清空"},
    )
    assert wrong_phrase.status_code == 422

    second_workspace = client.post(
        "/api/v1/workspaces",
        json={"name": "并发新增回收项"},
    )
    second_deleted = client.delete(
        f"/api/v1/workspaces/{second_workspace.json()['id']}",
        headers={"If-Match": second_workspace.headers["etag"]},
    )
    assert second_deleted.status_code == 200
    stale = client.post(
        "/api/v1/trash/empty",
        headers={"If-Match": etag},
        json={"confirmPhrase": "永久清空回收站"},
    )
    assert stale.status_code == 409
    assert stale.json()["error"] == "stale_trash"

    current = client.get("/api/v1/trash/summary")
    purged = client.post(
        "/api/v1/trash/empty",
        headers={"If-Match": current.headers["etag"]},
        json={"confirmPhrase": current.json()["confirmationPhrase"]},
    )
    assert purged.status_code == 200
    assert purged.json()["status"] == "completed"
    assert purged.json()["database"]["tables"]["workspaces"] == 2
    assert purged.json()["remaining"]["trashRows"] == 0
    assert purged.headers["etag"] == purged.json()["remaining"]["etag"]
    assert client.get("/api/v1/workspaces?include_deleted=true").json() == []


def test_startup_retries_pending_gc_without_exposing_paths(tmp_path: Path) -> None:
    with TestClient(create_app(data_dir=tmp_path, start_worker=False)) as client:
        health = client.get("/api/v1/health").json()
        assert health["trash_gc"] == {
            "status": "ready",
            "pending_items": 0,
            "failed_items": 0,
        }
        assert str(tmp_path) not in str(health["trash_gc"])
