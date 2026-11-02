"""Loopback-only HTTP session protection for the local workbench."""

from __future__ import annotations

import hmac
import ipaddress
import os
from pathlib import Path
import secrets
from typing import Mapping
from urllib.parse import urlsplit


SESSION_COOKIE = "researchapp_session"
SESSION_HEADER = "X-ResearchApp-Session"
ADDITIONAL_BROWSER_ORIGIN_ENV = "RESEARCHAPP_ADDITIONAL_BROWSER_ORIGIN"


def load_additional_browser_origin(environ: Mapping[str, str] | None = None) -> str | None:
    """Load one exact, loopback-only HTTP browser origin for managed runtimes.

    The production launcher does not set this variable. It exists for managed
    local runtimes such as the isolated Playwright runner, whose UI port is
    intentionally allocated at runtime. Invalid values fail startup instead of
    weakening the browser-origin check.
    """

    source = os.environ if environ is None else environ
    raw = source.get(ADDITIONAL_BROWSER_ORIGIN_ENV)
    if raw is None or raw == "":
        return None
    if raw != raw.strip():
        raise RuntimeError(f"{ADDITIONAL_BROWSER_ORIGIN_ENV} must not contain surrounding whitespace")
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError as error:
        raise RuntimeError(f"{ADDITIONAL_BROWSER_ORIGIN_ENV} is not a valid origin") from error
    if (
        parsed.scheme != "http"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path != ""
        or parsed.query
        or parsed.fragment
        or port is None
        or not 1024 <= port <= 65_535
    ):
        raise RuntimeError(
            f"{ADDITIONAL_BROWSER_ORIGIN_ENV} must be one exact loopback HTTP origin with an explicit non-privileged port"
        )
    hostname = parsed.hostname.lower()
    try:
        is_loopback = ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        is_loopback = hostname == "localhost"
    if not is_loopback:
        raise RuntimeError(f"{ADDITIONAL_BROWSER_ORIGIN_ENV} must use a loopback host")
    rendered_host = f"[{hostname}]" if ":" in hostname else hostname
    normalized = f"http://{rendered_host}:{port}"
    if raw != normalized:
        raise RuntimeError(f"{ADDITIONAL_BROWSER_ORIGIN_ENV} must use canonical origin form {normalized!r}")
    return normalized


def load_or_create_session_token(data_dir: Path) -> str:
    """Return a stable random token without putting it in SQLite or backups."""

    data_dir.mkdir(parents=True, exist_ok=True)
    token_path = data_dir / ".http-session-token"
    if token_path.is_symlink():
        raise RuntimeError("ResearchApp session token path must not be a symbolic link")
    try:
        value = token_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        value = secrets.token_urlsafe(32)
        try:
            descriptor = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            value = token_path.read_text(encoding="utf-8").strip()
        else:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(value)
    if len(value) < 32:
        raise RuntimeError("ResearchApp session token is invalid")
    try:
        token_path.chmod(0o600)
    except OSError:
        pass
    return value


def token_matches(expected: str, supplied: str | None) -> bool:
    return bool(supplied) and hmac.compare_digest(expected, supplied)
