#!/usr/bin/env python3
"""Create and verify signed ResearchApp update manifests.

This tool deliberately does not install updates. Any future updater must call
``verify_manifest`` with a separately pinned public key before it may expose an
artifact for installation; unsigned manifests are always rejected.
"""

from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from urllib.parse import urlparse


MANIFEST_FORMAT = "researchapp-update-v1"
SIGNATURE_ALGORITHM = "Ed25519"


class UpdateManifestError(ValueError):
    """An update manifest or signing request is unsafe or invalid."""


def _cryptography():
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PrivateKey,
            Ed25519PublicKey,
        )
    except ImportError as error:
        raise UpdateManifestError(
            "Ed25519 support requires packaging/macos/requirements.txt"
        ) from error
    return serialization, Ed25519PrivateKey, Ed25519PublicKey


def canonical_payload(manifest: dict[str, Any]) -> bytes:
    payload = {key: value for key, value in manifest.items() if key != "signature"}
    try:
        return json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as error:
        raise UpdateManifestError(f"manifest is not strict JSON: {error}") from error


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _atomic_json_write(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(value, output, ensure_ascii=False, indent=2, allow_nan=False)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _public_key_id(public_key: Any) -> str:
    serialization, _private_type, _public_type = _cryptography()
    raw = public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return hashlib.sha256(raw).hexdigest()[:16]


def _require_external_private_key(path: Path) -> None:
    checkout = Path(__file__).resolve().parents[1]
    try:
        path.resolve().relative_to(checkout)
    except ValueError:
        return
    raise UpdateManifestError(
        "private update keys must be stored outside the ResearchApp checkout"
    )


def generate_keypair(private_path: Path, public_path: Path) -> dict[str, str]:
    _require_external_private_key(private_path)
    if private_path.exists() or public_path.exists():
        raise UpdateManifestError("refusing to overwrite an existing update signing key")
    serialization, Ed25519PrivateKey, _public_type = _cryptography()
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key()
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    private_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    private_path.write_bytes(private_pem)
    os.chmod(private_path, 0o600)
    public_path.write_bytes(public_pem)
    os.chmod(public_path, 0o644)
    return {
        "private_key": str(private_path),
        "public_key": str(public_path),
        "key_id": _public_key_id(public_key),
    }


def create_signed_manifest(
    *,
    artifact: Path,
    download_url: str,
    version: str,
    private_key_path: Path,
    output: Path,
    channel: str = "stable",
    published_at: str | None = None,
) -> dict[str, Any]:
    parsed_url = urlparse(download_url)
    if parsed_url.scheme != "https" or not parsed_url.netloc:
        raise UpdateManifestError("release update URLs must use HTTPS")
    if not artifact.is_file():
        raise UpdateManifestError(f"update artifact does not exist: {artifact}")
    serialization, Ed25519PrivateKey, _public_type = _cryptography()
    _require_external_private_key(private_key_path)
    try:
        private_key = serialization.load_pem_private_key(
            private_key_path.read_bytes(), password=None
        )
    except (OSError, ValueError, TypeError) as error:
        raise UpdateManifestError(f"could not load Ed25519 private key: {error}") from error
    if not isinstance(private_key, Ed25519PrivateKey):
        raise UpdateManifestError("update private key is not Ed25519")
    public_key = private_key.public_key()
    manifest: dict[str, Any] = {
        "format": MANIFEST_FORMAT,
        "channel": channel,
        "version": version,
        "published_at": published_at
        or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "artifacts": [
            {
                "platform": "macos-arm64",
                "filename": artifact.name,
                "url": download_url,
                "bytes": artifact.stat().st_size,
                "sha256": sha256_file(artifact),
            }
        ],
    }
    signature = private_key.sign(canonical_payload(manifest))
    manifest["signature"] = {
        "algorithm": SIGNATURE_ALGORITHM,
        "key_id": _public_key_id(public_key),
        "value": base64.b64encode(signature).decode("ascii"),
    }
    _atomic_json_write(output, manifest)
    return manifest


def _strict_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise UpdateManifestError(f"duplicate JSON key: {key!r}")
        value[key] = item
    return value


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=_strict_object,
            parse_constant=lambda item: (_ for _ in ()).throw(
                UpdateManifestError(f"non-finite JSON number: {item}")
            ),
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise UpdateManifestError(f"update manifest is unreadable: {error}") from error
    if not isinstance(value, dict):
        raise UpdateManifestError("update manifest must be a JSON object")
    return value


def verify_manifest(
    manifest_path: Path,
    public_key_path: Path,
    *,
    artifact: Path | None = None,
) -> dict[str, Any]:
    manifest = load_manifest(manifest_path)
    if manifest.get("format") != MANIFEST_FORMAT:
        raise UpdateManifestError("unsupported update manifest format")
    signature = manifest.get("signature")
    if not isinstance(signature, dict):
        raise UpdateManifestError("unsigned update manifests are not installable")
    if signature.get("algorithm") != SIGNATURE_ALGORITHM:
        raise UpdateManifestError("update signature algorithm must be Ed25519")
    try:
        signature_bytes = base64.b64decode(signature["value"], validate=True)
    except (KeyError, TypeError, ValueError) as error:
        raise UpdateManifestError("update signature is not valid Base64") from error

    serialization, _private_type, Ed25519PublicKey = _cryptography()
    try:
        public_key = serialization.load_pem_public_key(public_key_path.read_bytes())
    except (OSError, ValueError, TypeError) as error:
        raise UpdateManifestError(f"could not load pinned Ed25519 public key: {error}") from error
    if not isinstance(public_key, Ed25519PublicKey):
        raise UpdateManifestError("pinned update public key is not Ed25519")
    expected_key_id = _public_key_id(public_key)
    if signature.get("key_id") != expected_key_id:
        raise UpdateManifestError("update manifest key ID does not match the pinned key")
    try:
        public_key.verify(signature_bytes, canonical_payload(manifest))
    except Exception as error:
        raise UpdateManifestError("update manifest signature verification failed") from error

    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or len(artifacts) != 1 or not isinstance(artifacts[0], dict):
        raise UpdateManifestError("macOS update manifest must contain exactly one artifact")
    expected_artifact = artifacts[0]
    url = expected_artifact.get("url")
    if (
        not isinstance(url, str)
        or urlparse(url).scheme != "https"
        or not urlparse(url).netloc
    ):
        raise UpdateManifestError("signed update artifact URL must use HTTPS")
    digest = expected_artifact.get("sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise UpdateManifestError("signed update artifact SHA-256 is invalid")
    if artifact is not None:
        if artifact.name != expected_artifact.get("filename"):
            raise UpdateManifestError("artifact filename does not match signed manifest")
        if artifact.stat().st_size != expected_artifact.get("bytes"):
            raise UpdateManifestError("artifact size does not match signed manifest")
        if sha256_file(artifact) != digest:
            raise UpdateManifestError("artifact SHA-256 does not match signed manifest")
    return {
        "status": "verified",
        "version": manifest.get("version"),
        "key_id": expected_key_id,
        "artifact_verified": artifact is not None,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    subcommands = parser.add_subparsers(dest="command", required=True)
    keygen = subcommands.add_parser("keygen")
    keygen.add_argument("--private-key", type=Path, required=True)
    keygen.add_argument("--public-key", type=Path, required=True)
    create = subcommands.add_parser("create")
    create.add_argument("artifact", type=Path)
    create.add_argument("--url", required=True)
    create.add_argument("--version", required=True)
    create.add_argument("--channel", default="stable")
    create.add_argument("--private-key", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    verify = subcommands.add_parser("verify")
    verify.add_argument("manifest", type=Path)
    verify.add_argument("--public-key", type=Path, required=True)
    verify.add_argument("--artifact", type=Path)
    args = parser.parse_args()

    if args.command == "keygen":
        result = generate_keypair(
            args.private_key.expanduser().resolve(),
            args.public_key.expanduser().resolve(),
        )
    elif args.command == "create":
        manifest = create_signed_manifest(
            artifact=args.artifact.expanduser().resolve(),
            download_url=args.url,
            version=args.version,
            channel=args.channel,
            private_key_path=args.private_key.expanduser().resolve(),
            output=args.output.expanduser().resolve(),
        )
        result = {
            "status": "created",
            "manifest": str(args.output.expanduser().resolve()),
            "key_id": manifest["signature"]["key_id"],
        }
    else:
        result = verify_manifest(
            args.manifest.expanduser().resolve(),
            args.public_key.expanduser().resolve(),
            artifact=args.artifact.expanduser().resolve() if args.artifact else None,
        )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
