"""Restart-safe SQLite job worker for local background operations."""

from __future__ import annotations

from collections.abc import Callable
import sqlite3
import threading
import time
from typing import Any

from .errors import JobCancelled
from .repository import Repository


JobHandler = Callable[[dict[str, Any]], dict[str, Any] | None]


class JobWorker:
    """Single-process worker backed by atomic SQLite job claims.

    Multiple workers are safe: ``Repository.claim_next_job`` serializes the
    claim transaction and changes the selected row from queued to running only
    once. Handlers own domain transactions; one failed job is persisted as
    failed and never stops later jobs from running.
    """

    def __init__(
        self,
        repository: Repository,
        handlers: dict[str, JobHandler] | None = None,
        *,
        poll_interval: float = 0.1,
        name: str = "researchapp-job-worker",
        claim_hold_seconds: float = 0,
        claim_hold_kinds: set[str] | None = None,
    ):
        self.repository = repository
        self.handlers = dict(handlers or {})
        self.poll_interval = max(0.01, poll_interval)
        self.name = name
        self.claim_hold_seconds = max(0.0, float(claim_hold_seconds))
        self.claim_hold_kinds = frozenset(claim_hold_kinds or ())
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_error: str | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def register(self, kind: str, handler: JobHandler) -> None:
        if self.running:
            raise RuntimeError("cannot mutate job handlers while worker is running")
        self.handlers[kind] = handler

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name=self.name, daemon=True)
        self._thread.start()

    def stop(self, *, timeout: float = 8.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
            if thread.is_alive():
                raise RuntimeError("background job worker did not stop cleanly")
        self._thread = None

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.run_once()
            except sqlite3.OperationalError as error:
                self._last_error = (
                    str(getattr(error, "sqlite_errorname", "") or "SQLITE_OPERATIONAL_ERROR")
                )
                self._wake.wait(self.poll_interval)
                self._wake.clear()
                continue
            except Exception as error:
                self._last_error = type(error).__name__
                return
            if not worked:
                self._wake.wait(self.poll_interval)
                self._wake.clear()

    def run_once(self) -> bool:
        """Claim and execute at most one job; useful for deterministic tests."""
        if not self.handlers:
            return False
        job = self.repository.claim_next_job(set(self.handlers))
        if job is None:
            return False
        if (
            self.claim_hold_seconds
            and job["kind"] in self.claim_hold_kinds
            and self._stop.wait(self.claim_hold_seconds)
        ):
            # A claimed job intentionally remains running when shutdown wins.
            # The next service lifespan requeues it before starting its worker.
            return True
        handler = self.handlers[job["kind"]]
        try:
            result = handler(job) or {}
        except JobCancelled:
            # The cancellation endpoint is the sole writer of the cancelled
            # terminal state. A provider may return after cancellation, but
            # the worker must never overwrite it with completed/failed.
            pass
        except Exception as error:  # a failed job must not kill the worker
            self.repository.finish_job(job["id"], error=str(error))
        else:
            self.repository.finish_job(job["id"], result=result)
        return True

    def run_until_idle(self, *, timeout: float = 10.0) -> None:
        """Drain inline when stopped, or wait for the live worker to become idle."""
        deadline = time.monotonic() + timeout
        if not self.running:
            while time.monotonic() < deadline and self.run_once():
                pass
        else:
            self.wake()
        while time.monotonic() < deadline:
            if self.repository.pending_job_count(set(self.handlers)) == 0:
                return
            time.sleep(0.01)
        raise TimeoutError("background jobs did not become idle before timeout")
