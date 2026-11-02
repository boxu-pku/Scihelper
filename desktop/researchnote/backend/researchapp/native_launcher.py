"""Double-click launcher used by the self-contained macOS application bundle.

The native bundle keeps the existing browser workbench architecture: both
servers bind to loopback, the API runs in-process, and the default browser is
opened only after health checks pass.  The production bundle always stores its
authoritative data below ``~/.researchapp``.
"""

from __future__ import annotations

import argparse
from contextlib import AbstractContextManager
import http.client
import json
import logging
import os
from pathlib import Path
import platform
import signal
import socket
import subprocess
import sys
from threading import Thread
import time
from typing import Any
import webbrowser

from backend.researchapp.app import create_app
from backend.researchapp.backup import initialize_repository_safely
from backend.researchapp.config import data_root_fingerprint
from backend.researchapp.content_store import ContentStore
from backend.researchapp.database import Database
from backend.researchapp.frontend import resolve_frontend_dist
from backend.researchapp.repository import Repository
from backend.researchapp.supervisor import SpaHandler


APP_NAME = "ResearchApp"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_WEB_PORT = 3782
DEFAULT_API_PORT = 8001
STARTUP_TIMEOUT_SECONDS = 30.0


class NativeLaunchError(RuntimeError):
    """The native workbench could not start safely."""


class AlreadyRunningError(NativeLaunchError):
    """Another launcher owns the same authoritative data root."""


class NativeInstanceLock(AbstractContextManager["NativeInstanceLock"]):
    """Advisory single-instance lock scoped to the authoritative data root."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "runtime" / "native-launcher.lock"
        self._file: Any | None = None

    def acquire(self) -> "NativeInstanceLock":
        try:
            import fcntl
        except ImportError as error:  # pragma: no cover - macOS always provides fcntl
            raise NativeLaunchError("single-instance locking is unavailable") from error

        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        os.chmod(self.path, 0o600)
        lock_file = os.fdopen(descriptor, "r+", encoding="utf-8")
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            lock_file.close()
            raise AlreadyRunningError(
                "ResearchApp is already running for ~/.researchapp"
            ) from error
        lock_file.seek(0)
        lock_file.truncate()
        json.dump(
            {
                "pid": os.getpid(),
                "started_at": time.time(),
                "web_url": f"http://{DEFAULT_HOST}:{DEFAULT_WEB_PORT}",
            },
            lock_file,
            separators=(",", ":"),
        )
        lock_file.flush()
        os.fsync(lock_file.fileno())
        self._file = lock_file
        return self

    def __enter__(self) -> "NativeInstanceLock":
        return self.acquire()

    def __exit__(self, *_exc: object) -> None:
        if self._file is None:
            return
        try:
            import fcntl

            fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
        finally:
            self._file.close()
            self._file = None


def _configure_file_logging(data_dir: Path) -> Path:
    log_dir = data_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "native-launcher.log"
    if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
        previous = log_dir / "native-launcher.previous.log"
        os.replace(log_path, previous)
    logging.basicConfig(
        filename=log_path,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        force=True,
    )
    return log_path


def _notify_user(message: str, *, critical: bool = True) -> None:
    """Show a small native diagnostic because a windowed bundle has no terminal."""

    if platform.system() != "Darwin" or os.environ.get("RESEARCHAPP_DISABLE_NATIVE_ALERTS"):
        return
    style = "as critical" if critical else "as informational"
    script = (
        "on run argv\n"
        f'display alert (item 1 of argv) message (item 2 of argv) {style} '
        'buttons {"好"} default button "好"\n'
        "end run"
    )
    try:
        subprocess.run(
            ["/usr/bin/osascript", "-e", script, "--", APP_NAME, message],
            check=False,
            timeout=20,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        logging.exception("could not display native alert")


def _health(host: str, api_port: int, *, timeout: float = 0.8) -> dict[str, Any] | None:
    connection = http.client.HTTPConnection(host, api_port, timeout=timeout)
    try:
        connection.request("GET", "/api/v1/health", headers={"Accept": "application/json"})
        response = connection.getresponse()
        payload = json.loads(response.read())
        if (
            response.status == 200
            and isinstance(payload, dict)
            and payload.get("status") == "ok"
            and payload.get("service") == "researchapp-v2"
        ):
            return payload
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    finally:
        connection.close()
    return None


def _port_is_available(host: str, port: int) -> bool:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def port_diagnostics(
    *,
    host: str = DEFAULT_HOST,
    web_port: int = DEFAULT_WEB_PORT,
    api_port: int = DEFAULT_API_PORT,
) -> dict[str, Any]:
    web_available = _port_is_available(host, web_port)
    api_available = _port_is_available(host, api_port)
    health = None if api_available else _health(host, api_port)
    return {
        "host": host,
        "web_port": {"port": web_port, "available": web_available},
        "api_port": {
            "port": api_port,
            "available": api_available,
            "researchapp": health is not None,
        },
        "ready": web_available and api_available,
    }


def native_doctor(
    *,
    frontend_dir: Path | None = None,
    check_ports: bool = True,
) -> dict[str, Any]:
    try:
        frontend = (frontend_dir or resolve_frontend_dist()).resolve()
        frontend_ready = (frontend / "index.html").is_file() and any(
            path.suffix == ".js" for path in (frontend / "assets").glob("*")
        )
        frontend_error = None
    except (FileNotFoundError, OSError) as error:
        frontend = None
        frontend_ready = False
        frontend_error = str(error)
    ports = port_diagnostics() if check_ports else {"ready": True, "skipped": True}
    frozen = bool(getattr(sys, "frozen", False))
    architecture = platform.machine()
    ready = frontend_ready and architecture == "arm64" and bool(ports["ready"])
    return {
        "status": "ready" if ready else "needs_attention",
        "frozen": frozen,
        "self_contained": frozen and frontend_ready,
        "architecture": architecture,
        "frontend": {
            "status": "ready" if frontend_ready else "missing",
            "path": str(frontend) if frontend else None,
            "error": frontend_error,
        },
        "ports": ports,
        "runtime": {
            "host": DEFAULT_HOST,
            "web_port": DEFAULT_WEB_PORT,
            "api_port": DEFAULT_API_PORT,
            "data_dir": str(Path.home() / ".researchapp"),
        },
    }


def _wait_for_native_api(
    thread: Thread,
    *,
    host: str,
    port: int,
    data_dir: Path,
    timeout: float = STARTUP_TIMEOUT_SECONDS,
) -> None:
    deadline = time.monotonic() + timeout
    expected_fingerprint = data_root_fingerprint(data_dir)
    while time.monotonic() < deadline:
        if not thread.is_alive():
            raise NativeLaunchError("ResearchApp API exited during startup")
        health = _health(host, port)
        if health is not None:
            fingerprint = health.get("instance", {}).get("data_root_fingerprint")
            if fingerprint != expected_fingerprint:
                raise NativeLaunchError(
                    f"API port {port} belongs to another ResearchApp data root"
                )
            return
        time.sleep(0.1)
    raise NativeLaunchError(f"ResearchApp API was not ready after {timeout:.0f} seconds")


def run_native_workbench(
    *,
    data_dir: Path | None = None,
    frontend_dir: Path | None = None,
    open_browser: bool = True,
    host: str = DEFAULT_HOST,
    web_port: int = DEFAULT_WEB_PORT,
    api_port: int = DEFAULT_API_PORT,
) -> int:
    """Run the API and SPA until the app process is terminated."""

    if host != DEFAULT_HOST:
        raise NativeLaunchError("the native launcher only binds to 127.0.0.1")
    if web_port == api_port:
        raise NativeLaunchError("UI and API ports must be different")
    root = (data_dir or (Path.home() / ".researchapp")).expanduser().resolve()
    frontend = (frontend_dir or resolve_frontend_dist()).resolve()
    if not (frontend / "index.html").is_file():
        raise NativeLaunchError("the bundled frontend is incomplete")
    log_path = _configure_file_logging(root)
    logging.info("native launcher starting; data_root=%s", data_root_fingerprint(root))
    url = f"http://{host}:{web_port}"

    try:
        instance_lock = NativeInstanceLock(root).acquire()
    except AlreadyRunningError:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            health = _health(host, api_port)
            if health is not None:
                if open_browser:
                    webbrowser.open(url, new=1, autoraise=True)
                logging.info("existing ResearchApp instance opened in browser")
                _notify_user("ResearchApp 已在运行，已在默认浏览器中打开。", critical=False)
                return 0
            time.sleep(0.2)
        raise NativeLaunchError(
            f"ResearchApp 已在启动或无响应。请查看日志：{log_path}"
        )

    try:
        repository = Repository(
            Database(root / "researchapp.sqlite3"),
            ContentStore(root / "content"),
        )
        safety = initialize_repository_safely(repository, root)
        if safety["staged_restore"] is not None:
            logging.info(
                "staged restore consumed; archive_sha256=%s",
                safety["staged_restore"]["archive_sha256"],
            )
        if safety["pre_upgrade_snapshot"] is not None:
            logging.info(
                "pre-upgrade snapshot verified; archive=%s",
                Path(safety["pre_upgrade_snapshot"]).name,
            )

        diagnostics = port_diagnostics(host=host, web_port=web_port, api_port=api_port)
        if not diagnostics["ready"]:
            occupied = [
                str(item["port"])
                for item in (diagnostics["web_port"], diagnostics["api_port"])
                if not item["available"]
            ]
            raise NativeLaunchError(
                "无法启动：本机端口 " + ", ".join(occupied) +
                f" 已被占用。请关闭占用程序后重试。日志：{log_path}"
            )

        from functools import partial
        from http.server import ThreadingHTTPServer
        import uvicorn

        handler = partial(SpaHandler, directory=str(frontend), api_host=host, api_port=api_port)
        web_server = ThreadingHTTPServer((host, web_port), handler)
        try:
            api_server = uvicorn.Server(
                uvicorn.Config(
                    create_app(data_dir=root),
                    host=host,
                    port=api_port,
                    log_level="info",
                    log_config=None,
                    access_log=False,
                )
            )
        except Exception:
            web_server.server_close()
            raise
        api_thread = Thread(target=api_server.run, name="researchapp-native-api", daemon=True)
        api_thread.start()
        try:
            _wait_for_native_api(
                api_thread,
                host=host,
                port=api_port,
                data_dir=root,
            )
        except Exception:
            web_server.server_close()
            api_server.should_exit = True
            api_thread.join(timeout=5)
            raise

        if open_browser:
            webbrowser.open(url, new=1, autoraise=True)
        logging.info("ResearchApp ready at %s", url)

        previous_term = signal.getsignal(signal.SIGTERM)

        def request_stop(_signum: int, _frame: object) -> None:
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, request_stop)
        try:
            web_server.serve_forever(poll_interval=0.25)
        except KeyboardInterrupt:
            logging.info("native launcher stopping")
        finally:
            signal.signal(signal.SIGTERM, previous_term)
            web_server.server_close()
            api_server.should_exit = True
            api_thread.join(timeout=10)
        return 0
    finally:
        instance_lock.__exit__(None, None, None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=APP_NAME)
    parser.add_argument(
        "--doctor-json",
        type=Path,
        help="write a non-mutating native runtime report and exit",
    )
    parser.add_argument(
        "--no-open-browser",
        action="store_true",
        help="development/testing only: do not open the default browser",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="development/testing only; double-click launches always use ~/.researchapp",
    )
    parser.add_argument(
        "--web-port",
        type=int,
        default=DEFAULT_WEB_PORT,
        help="development/testing only; double-click launches use 3782",
    )
    parser.add_argument(
        "--api-port",
        type=int,
        default=DEFAULT_API_PORT,
        help="development/testing only; double-click launches use 8001",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.doctor_json is not None:
        report = native_doctor(check_ports=False)
        args.doctor_json.parent.mkdir(parents=True, exist_ok=True)
        args.doctor_json.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return 0 if report["self_contained"] else 2

    data_dir = (
        args.data_dir.expanduser().resolve()
        if args.data_dir is not None
        else (Path.home() / ".researchapp").resolve()
    )
    try:
        return run_native_workbench(
            data_dir=data_dir,
            open_browser=not args.no_open_browser,
            web_port=args.web_port,
            api_port=args.api_port,
        )
    except Exception as error:  # the windowed bundle must surface its failures
        try:
            log_path = _configure_file_logging(data_dir)
            logging.exception("native launcher failed")
        except OSError:
            log_path = data_dir / "logs" / "native-launcher.log"
        _notify_user(f"启动失败：{error}\n\n诊断日志：{log_path}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
