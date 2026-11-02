from __future__ import annotations

from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.request import urlopen

import pytest

from backend.researchapp import supervisor
from backend.researchapp.supervisor import SpaHandler, _stop_process, serve_workbench


class EchoApiHandler(SpaHandler):
    def do_GET(self):
        payload = b'{"status":"proxied"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class InterruptingProcess:
    def __init__(self) -> None:
        self.returncode = None
        self.terminated = False
        self.killed = False
        self.waits = 0

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        self.waits += 1
        if self.waits == 1:
            raise KeyboardInterrupt
        self.returncode = -9
        return self.returncode


def test_stop_process_absorbs_cleanup_interrupt_and_reaps_child() -> None:
    process = InterruptingProcess()
    _stop_process(process)  # type: ignore[arg-type]
    assert process.terminated is True
    assert process.killed is True
    assert process.returncode == -9


def test_spa_handler_serves_assets_and_navigation_fallback(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<main>ResearchApp</main>", encoding="utf-8")
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "app.js").write_text("window.ready = true", encoding="utf-8")

    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SpaHandler, directory=str(tmp_path)))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        with urlopen(f"http://127.0.0.1:{port}/writing/document-1") as response:
            assert response.read() == b"<main>ResearchApp</main>"
            assert response.headers["X-Content-Type-Options"] == "nosniff"
        with urlopen(f"http://127.0.0.1:{port}/assets/app.js") as response:
            assert response.read() == b"window.ready = true"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_spa_handler_proxies_same_origin_api_requests(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<main>ResearchApp</main>", encoding="utf-8")
    api_server = ThreadingHTTPServer(("127.0.0.1", 0), EchoApiHandler)
    api_thread = Thread(target=api_server.serve_forever, daemon=True)
    api_thread.start()
    handler = partial(
        SpaHandler,
        directory=str(tmp_path),
        api_host="127.0.0.1",
        api_port=api_server.server_address[1],
    )
    web_server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    web_thread = Thread(target=web_server.serve_forever, daemon=True)
    web_thread.start()
    try:
        with urlopen(f"http://127.0.0.1:{web_server.server_address[1]}/api/v1/health") as response:
            assert response.read() == b'{"status":"proxied"}'
            assert response.headers["Content-Type"] == "application/json"
    finally:
        web_server.shutdown()
        api_server.shutdown()
        web_server.server_close()
        api_server.server_close()
        web_thread.join(timeout=2)
        api_thread.join(timeout=2)


def test_supervisor_prepares_recovery_before_spawning_api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "index.html").write_text("<main>ResearchApp</main>", encoding="utf-8")
    data_dir = tmp_path / "data"
    observed: list[Path] = []

    def stop_after_preparation(_repository, root: Path):
        observed.append(root)
        raise RuntimeError("recovery preflight reached")

    monkeypatch.setattr(
        supervisor,
        "initialize_repository_safely",
        stop_after_preparation,
    )
    with pytest.raises(RuntimeError, match="recovery preflight reached"):
        serve_workbench(data_dir=data_dir, dist_dir=frontend)
    assert observed == [data_dir]
