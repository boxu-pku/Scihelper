"""Production launcher for the API process and built SPA.

The API intentionally remains on port 8001 while the user-facing workbench is
served from port 3782. Both bind to loopback by default. This module contains
no daemonization: Ctrl-C deterministically stops both processes.
"""

from __future__ import annotations

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
import time
from urllib.parse import unquote, urlsplit

from .backup import initialize_repository_safely
from .config import data_root_fingerprint
from .content_store import ContentStore
from .database import Database
from .repository import Repository


class SpaHandler(SimpleHTTPRequestHandler):
    """Serve Vite assets and fall back navigation routes to index.html."""

    def __init__(self, *args, api_host: str = "127.0.0.1", api_port: int = 8001, **kwargs):
        self.api_host = api_host
        self.api_port = api_port
        super().__init__(*args, **kwargs)

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        super().end_headers()

    def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler contract
        if urlsplit(self.path).path.startswith(("/api/", "/data/")):
            return self._proxy_to_api()
        requested = unquote(urlsplit(self.path).path).lstrip("/")
        candidate = Path(self.directory, requested).resolve()
        root = Path(self.directory).resolve()
        try:
            within_root = candidate.is_relative_to(root)
        except AttributeError:  # pragma: no cover - Python 3.11+ has is_relative_to
            within_root = str(candidate).startswith(str(root))
        if within_root and candidate.is_file():
            return super().do_GET()
        if not requested or (not Path(requested).suffix and not requested.startswith("assets/")):
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        return self._proxy_to_api()

    def do_PUT(self) -> None:  # noqa: N802
        return self._proxy_to_api()

    def do_PATCH(self) -> None:  # noqa: N802
        return self._proxy_to_api()

    def do_DELETE(self) -> None:  # noqa: N802
        return self._proxy_to_api()

    def do_OPTIONS(self) -> None:  # noqa: N802
        return self._proxy_to_api()

    def _proxy_to_api(self) -> None:
        path = urlsplit(self.path).path
        if not path.startswith(("/api/", "/data/")):
            self.send_error(404, "API route not found")
            return
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length) if length else None
        excluded_request_headers = {"host", "connection", "proxy-connection", "transfer-encoding"}
        headers = {
            key: value for key, value in self.headers.items()
            if key.lower() not in excluded_request_headers
        }
        headers["Host"] = f"{self.api_host}:{self.api_port}"
        connection = http.client.HTTPConnection(self.api_host, self.api_port, timeout=65)
        response_started = False
        try:
            connection.request(self.command, self.path, body=body, headers=headers)
            upstream = connection.getresponse()
            self.send_response(upstream.status, upstream.reason)
            excluded_response_headers = {
                "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
                "te", "trailers", "transfer-encoding", "upgrade",
            }
            for key, value in upstream.getheaders():
                if key.lower() not in excluded_response_headers:
                    self.send_header(key, value)
            self.end_headers()
            response_started = True
            if self.command == "HEAD":
                return
            content_type = upstream.getheader("Content-Type", "").lower()
            if content_type.startswith("text/event-stream"):
                while line := upstream.readline():
                    self.wfile.write(line)
                    self.wfile.flush()
            else:
                self.wfile.write(upstream.read())
        except OSError as error:
            if response_started:
                return
            payload = json.dumps({"error": "api_unavailable", "message": str(error)}).encode("utf-8")
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        finally:
            connection.close()

    def log_message(self, format: str, *args) -> None:
        if os.environ.get("RESEARCHAPP_SUPPRESS_ACCESS_LOG") == "1":
            return
        print(f"[researchapp-web] {format % args}")


def _wait_for_api(process: subprocess.Popen, host: str, port: int, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    last_error = "API did not answer"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"ResearchApp API exited during startup with code {process.returncode}")
        connection = http.client.HTTPConnection(host, port, timeout=0.8)
        try:
            connection.request("GET", "/api/v1/health", headers={"Accept": "application/json"})
            response = connection.getresponse()
            payload = response.read()
            health = json.loads(payload)
            if response.status == 200 and health.get("status") == "ok" and health.get("service") == "researchapp-v2":
                return
            last_error = f"health returned {response.status}"
        except (OSError, ValueError, json.JSONDecodeError) as error:
            last_error = str(error)
        finally:
            connection.close()
        time.sleep(0.1)
    raise RuntimeError(f"ResearchApp API was not ready after {timeout:.0f}s: {last_error}")


def _stop_process(process: subprocess.Popen, *, timeout: float = 8.0) -> None:
    """Stop a child without letting a second terminal interrupt leak a traceback."""

    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=timeout)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=2)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            # The OS will reap the child when the launcher exits. At this point
            # the important contract is to avoid a noisy traceback or a live
            # server after Ctrl-C.
            pass


def serve_workbench(
    *,
    data_dir: Path,
    dist_dir: Path,
    host: str = "127.0.0.1",
    web_port: int = 3782,
    api_port: int = 8001,
) -> int:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("ResearchApp only binds to a loopback host (127.0.0.1, localhost, or ::1)")
    if web_port == api_port:
        raise ValueError("web and API ports must be different")
    index = dist_dir / "index.html"
    if not index.is_file():
        raise FileNotFoundError(f"built frontend not found: {index}; run npm run build first")

    repository = Repository(
        Database(data_dir / "researchapp.sqlite3"),
        ContentStore(data_dir / "content"),
    )
    initialize_repository_safely(repository, data_dir)

    environment = os.environ.copy()
    environment["RESEARCHAPP_DATA_DIR"] = str(data_dir)
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "backend.researchapp.app:create_app",
        "--factory",
        "--host",
        host,
        "--port",
        str(api_port),
    ]
    if os.environ.get("RESEARCHAPP_SUPPRESS_ACCESS_LOG") == "1":
        command.extend(["--log-level", "warning", "--no-access-log"])
    api_process = subprocess.Popen(command, env=environment)
    try:
        _wait_for_api(api_process, host, api_port)
    except Exception:
        _stop_process(api_process)
        raise
    handler = partial(SpaHandler, directory=str(dist_dir), api_host=host, api_port=api_port)
    try:
        web_server = ThreadingHTTPServer((host, web_port), handler)
    except Exception:
        _stop_process(api_process)
        raise

    def stop_web_if_api_exits() -> None:
        api_process.wait()
        web_server.shutdown()

    monitor = Thread(target=stop_web_if_api_exits, name="researchapp-api-monitor", daemon=True)
    monitor.start()
    print(f"ResearchApp UI:  http://{host}:{web_port}")
    print(f"ResearchApp API: http://{host}:{api_port}/api/v1")
    print(f"ResearchApp data: {data_dir.resolve()}")
    print(f"Data root fingerprint: {data_root_fingerprint(data_dir)}")
    interrupted = False
    try:
        web_server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        interrupted = True
    finally:
        web_server.server_close()
        _stop_process(api_process)
        try:
            monitor.join(timeout=2)
        except KeyboardInterrupt:
            interrupted = True
    return 0 if interrupted else api_process.returncode or 0
