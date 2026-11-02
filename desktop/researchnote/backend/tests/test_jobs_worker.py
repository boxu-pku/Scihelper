from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import threading
import time

import pytest

import backend.researchapp.repository as repository_module
from backend.researchapp.content_store import ContentStore
from backend.researchapp.database import Database
from backend.researchapp.errors import ValidationFailure
from backend.researchapp.jobs import JobWorker
from backend.researchapp.repository import Repository, job_state_etag


fastapi = pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient

from backend.researchapp.app import create_app
from backend.researchapp.secrets import SecretStore


class EmptyKeyring:
    def get_password(self, *_args):
        return None

    def set_password(self, *_args):
        return None

    def delete_password(self, *_args):
        return None


def test_concurrent_sqlite_claims_never_duplicate_a_job(repository: Repository) -> None:
    jobs = [repository.create_job("claim-test", {"index": index}) for index in range(24)]
    claimed: list[str] = []
    lock = threading.Lock()

    def claim_all() -> None:
        while True:
            job = repository.claim_next_job({"claim-test"})
            if job is None:
                return
            with lock:
                claimed.append(job["id"])

    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(claim_all) for _ in range(6)]
        for future in futures:
            future.result(timeout=10)

    assert len(claimed) == len(jobs)
    assert len(set(claimed)) == len(jobs)
    assert all(repository.get_job(identifier)["status"] == "running" for identifier in claimed)


def test_worker_isolates_handler_failure_and_continues(repository: Repository) -> None:
    failed = repository.create_job("isolation-test", {"fail": True})
    succeeded = repository.create_job("isolation-test", {"fail": False})
    handled: list[str] = []

    def handler(job):
        handled.append(job["id"])
        if job["payload"]["fail"]:
            raise RuntimeError("intentional handler failure")
        return {"resultId": job["id"]}

    worker = JobWorker(repository, {"isolation-test": handler})
    worker.run_until_idle()

    assert handled == [failed["id"], succeeded["id"]]
    assert repository.get_job(failed["id"])["status"] == "failed"
    assert "intentional handler failure" in repository.get_job(failed["id"])["error"]
    assert repository.get_job(succeeded["id"])["status"] == "completed"


def test_job_claim_order_uses_durable_enqueue_sequence_when_timestamps_tie(
    repository: Repository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(repository_module, "utc_now", lambda: "2026-07-22T00:00:00.000Z")
    queued = [repository.create_job("fifo-test", {"position": index}) for index in range(12)]

    claimed = [repository.claim_next_job({"fifo-test"}) for _ in queued]

    assert [job["id"] for job in claimed if job is not None] == [job["id"] for job in queued]


def test_worker_restart_requeues_interrupted_running_job(tmp_path: Path) -> None:
    database_path = tmp_path / "researchapp.sqlite3"
    content_path = tmp_path / "content"
    first = Repository(Database(database_path), ContentStore(content_path))
    first.initialize()
    job = first.create_job("restart-test", {})
    claimed = first.claim_next_job({"restart-test"})
    assert claimed and claimed["status"] == "running"

    restarted = Repository(Database(database_path), ContentStore(content_path))
    restarted.initialize()
    assert restarted.get_job(job["id"])["status"] == "running"
    restarted.recover_interrupted_jobs()
    recovered = restarted.get_job(job["id"])
    assert recovered["status"] == "queued"
    assert recovered["error"] == "recovered_after_restart"


def test_live_worker_starts_wakes_and_stops_cleanly(repository: Repository) -> None:
    completed = threading.Event()

    def handler(job):
        completed.set()
        return {"resultId": job["id"]}

    worker = JobWorker(repository, {"lifecycle-test": handler}, poll_interval=1)
    worker.start()
    assert worker.running
    job = repository.create_job("lifecycle-test", {})
    worker.wake()
    assert completed.wait(2)
    worker.run_until_idle(timeout=2)
    assert repository.get_job(job["id"])["status"] == "completed"
    worker.stop(timeout=2)
    assert not worker.running


def test_live_worker_retries_after_transient_sqlite_operational_error(
    repository: Repository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    completed = threading.Event()
    original_claim = repository.claim_next_job
    attempts = 0

    def transient_claim(kinds):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise sqlite3.OperationalError("database is temporarily locked")
        return original_claim(kinds)

    monkeypatch.setattr(repository, "claim_next_job", transient_claim)
    job = repository.create_job("transient-sqlite-test", {})
    worker = JobWorker(
        repository,
        {"transient-sqlite-test": lambda claimed: completed.set() or {"resultId": claimed["id"]}},
        poll_interval=0.01,
    )
    worker.start()
    worker.wake()
    assert completed.wait(2)
    worker.run_until_idle(timeout=2)

    assert worker.running
    assert worker.last_error == "SQLITE_OPERATIONAL_ERROR"
    assert repository.get_job(job["id"])["status"] == "completed"
    worker.stop(timeout=2)
    app = create_app(
        data_dir=repository.database.path.parent,
        repository=repository,
        job_worker=worker,
        secret_store=SecretStore(EmptyKeyring(), {}),
        start_worker=False,
    )
    health = TestClient(app).get("/api/v1/health").json()
    assert health["worker"] == {
        "enabled": False,
        "running": False,
        "last_error": "SQLITE_OPERATIONAL_ERROR",
    }


def test_claim_hold_leaves_running_job_for_next_service_recovery(
    repository: Repository,
) -> None:
    handled: list[str] = []
    job = repository.create_job("held-restart-test", {})
    worker = JobWorker(
        repository,
        {"held-restart-test": lambda claimed: handled.append(claimed["id"]) or {}},
        poll_interval=0.01,
        claim_hold_seconds=5,
        claim_hold_kinds={"held-restart-test"},
    )
    worker.start()
    worker.wake()
    deadline = time.monotonic() + 2
    while (
        time.monotonic() < deadline
        and repository.get_job(job["id"])["status"] != "running"
    ):
        time.sleep(0.01)
    assert repository.get_job(job["id"])["status"] == "running"

    worker.stop(timeout=2)
    assert handled == []
    assert repository.get_job(job["id"])["status"] == "running"
    assert repository.recover_interrupted_jobs() == 1

    recovered = JobWorker(
        repository,
        {"held-restart-test": lambda claimed: handled.append(claimed["id"]) or {}},
    )
    recovered.run_until_idle(timeout=2)
    assert handled == [job["id"]]
    assert repository.get_job(job["id"])["status"] == "completed"


def test_live_worker_records_an_unexpected_loop_failure(
    repository: Repository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_claim(_kinds):
        raise RuntimeError("unexpected claim failure")

    monkeypatch.setattr(repository, "claim_next_job", fail_claim)
    worker = JobWorker(
        repository,
        {"unexpected-loop-test": lambda _job: {}},
        poll_interval=0.01,
    )
    worker.start()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and worker.running:
        time.sleep(0.01)
    assert worker.running is False
    assert worker.last_error == "RuntimeError"


def test_running_cancellation_wins_over_late_handler_completion(repository: Repository) -> None:
    provider_started = threading.Event()
    provider_release = threading.Event()
    domain_commits: list[str] = []

    def handler(job):
        provider_started.set()
        assert provider_release.wait(2)
        repository.assert_job_active(job["id"])
        domain_commits.append(job["id"])
        return {"resultId": job["id"]}

    job = repository.create_job("cancel-race", {"entity_id": "safe-id"})
    worker = JobWorker(repository, {"cancel-race": handler})
    thread = threading.Thread(target=worker.run_once)
    thread.start()
    assert provider_started.wait(2)

    running = repository.get_job(job["id"])
    cancelled = repository.cancel_job(job["id"], job_state_etag(running))
    assert cancelled["status"] == "cancelled"
    provider_release.set()
    thread.join(timeout=2)

    assert not thread.is_alive()
    assert domain_commits == []
    assert repository.get_job(job["id"])["status"] == "cancelled"


def test_job_payload_recursively_rejects_credentials(repository: Repository) -> None:
    with pytest.raises(ValidationFailure, match="credential field"):
        repository.create_job("unsafe", {"nested": [{"api_key": "must-not-persist"}]})


def test_api_enqueues_index_and_lifespan_worker_finishes_it(tmp_path: Path) -> None:
    app = create_app(
        data_dir=tmp_path,
        secret_store=SecretStore(EmptyKeyring(), {}),
        start_worker=True,
    )
    with TestClient(app) as client:
        assert client.get("/api/v1/session").status_code == 200
        kb = client.post("/api/v1/knowledge-bases", json={"name": "后台索引"}).json()
        upload = client.post(
            f"/api/v1/knowledge-bases/{kb['id']}/sources",
            headers={"If-Match": f'"{kb["revision"]}"'},
            files={"file": ("source.txt", "后台任务测试".encode(), "text/plain")},
        )
        assert upload.status_code == 201
        app.state.job_worker.run_until_idle(timeout=5)
        assert client.get(f"/api/v1/jobs/{upload.json()['jobId']}").json()["status"] == "completed"
        queued = client.post(
            f"/api/v1/knowledge-bases/{kb['id']}/index-versions",
            headers={
                "If-Match": client.get(
                    f"/api/v1/knowledge-bases/{kb['id']}"
                ).headers["etag"]
            },
            json={"engine": "bm25"},
        )
        assert queued.status_code == 201
        assert queued.json()["status"] == "queued"
        app.state.job_worker.run_until_idle(timeout=5)
        assert client.get(f"/api/v1/jobs/{queued.json()['id']}").json()["status"] == "completed"
    assert not app.state.job_worker.running


def test_restart_recovers_an_interrupted_knowledge_parse_job(tmp_path: Path) -> None:
    database_path = tmp_path / "researchapp.sqlite3"
    content_path = tmp_path / "content"
    first = Repository(Database(database_path), ContentStore(content_path))
    first.initialize()
    knowledge_base = first.create_knowledge_base("可恢复解析")
    source = first.add_knowledge_source(
        knowledge_base["id"], filename="notes.md", media_type="text/markdown",
        data="重启后仍应完成解析".encode(),
    )
    claimed = first.claim_next_job({"knowledge_parse"})
    assert claimed and claimed["id"] == source["jobId"] and claimed["status"] == "running"
    # Simulate a process crash after the domain transaction committed but
    # before JobWorker persisted the terminal job state.
    first.execute_knowledge_parse_job(claimed)
    assert first.get_knowledge_source(source["id"])["status"] == "ready"
    assert first.get_job(source["jobId"])["status"] == "running"

    restarted = Repository(Database(database_path), ContentStore(content_path))
    restarted.initialize()
    assert restarted.recover_interrupted_jobs() == 1
    worker = JobWorker(restarted, {"knowledge_parse": restarted.execute_knowledge_parse_job})
    worker.run_until_idle()

    parsed = restarted.get_knowledge_source(source["id"])
    assert parsed["status"] == "ready"
    assert restarted.get_job(source["jobId"])["status"] == "completed"


def test_api_lifespan_recovers_jobs_but_repository_initialization_does_not(tmp_path: Path) -> None:
    repository = Repository(
        Database(tmp_path / "researchapp.sqlite3"),
        ContentStore(tmp_path / "content"),
    )
    repository.initialize()
    job = repository.create_job("unsupported-recovered-kind", {})
    repository.update_job(job["id"], "running", progress=0.25)
    repository.initialize()
    assert repository.get_job(job["id"])["status"] == "running"

    app = create_app(
        data_dir=tmp_path,
        repository=repository,
        secret_store=SecretStore(EmptyKeyring(), {}),
        start_worker=True,
    )
    with TestClient(app):
        recovered = repository.get_job(job["id"])
        assert recovered["status"] == "queued"
        assert recovered["error"] == "recovered_after_restart"
