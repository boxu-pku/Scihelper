#!/usr/bin/env python3
"""Render the checked-in ResearchApp SVG brand mark into a macOS ICNS file."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
ICON_SIZES = {
    "icon_16x16.png": 16,
    "icon_16x16@2x.png": 32,
    "icon_32x32.png": 32,
    "icon_32x32@2x.png": 64,
    "icon_128x128.png": 128,
    "icon_128x128@2x.png": 256,
    "icon_256x256.png": 256,
    "icon_256x256@2x.png": 512,
    "icon_512x512.png": 512,
    "icon_512x512@2x.png": 1024,
}
ICNS_CHUNKS = (
    (b"icp4", "icon_16x16.png", 16),
    (b"icp5", "icon_16x16@2x.png", 32),
    (b"icp6", "icon_32x32@2x.png", 64),
    (b"ic07", "icon_128x128.png", 128),
    (b"ic08", "icon_128x128@2x.png", 256),
    (b"ic09", "icon_256x256@2x.png", 512),
    (b"ic10", "icon_512x512@2x.png", 1024),
)


def png_dimensions(path: Path) -> tuple[int, int]:
    with path.open("rb") as source:
        header = source.read(24)
    if len(header) != 24 or header[:8] != PNG_SIGNATURE or header[12:16] != b"IHDR":
        raise ValueError(f"not a valid PNG header: {path}")
    return struct.unpack(">II", header[16:24])


def validate_iconset(iconset: Path) -> None:
    actual_names = {path.name for path in iconset.iterdir() if path.is_file()}
    if actual_names != set(ICON_SIZES):
        missing = sorted(set(ICON_SIZES) - actual_names)
        extra = sorted(actual_names - set(ICON_SIZES))
        raise ValueError(f"iconset members mismatch; missing={missing}, extra={extra}")
    for name, size in ICON_SIZES.items():
        dimensions = png_dimensions(iconset / name)
        if dimensions != (size, size):
            raise ValueError(f"{name} is {dimensions}, expected {(size, size)}")


def write_modern_icns(iconset: Path, destination: Path) -> None:
    """Write the documented modern PNG-backed ICNS container.

    ``iconutil`` on some recent macOS builds can extract but not reassemble an
    otherwise valid iconset. PNG-backed ICNS chunks are simple and avoid
    relying on that host regression.
    """

    chunks: list[bytes] = []
    for chunk_type, name, _size in ICNS_CHUNKS:
        payload = (iconset / name).read_bytes()
        chunks.append(chunk_type + struct.pack(">I", len(payload) + 8) + payload)
    body = b"".join(chunks)
    destination.write_bytes(b"icns" + struct.pack(">I", len(body) + 8) + body)


def validate_icns(path: Path) -> None:
    data = path.read_bytes()
    if len(data) < 16 or data[:4] != b"icns":
        raise ValueError("ICNS magic is missing")
    declared_size = struct.unpack(">I", data[4:8])[0]
    if declared_size != len(data):
        raise ValueError("ICNS declared size does not match file size")
    expected = {chunk_type: size for chunk_type, _name, size in ICNS_CHUNKS}
    seen: set[bytes] = set()
    offset = 8
    while offset < len(data):
        chunk_type = data[offset:offset + 4]
        chunk_size = struct.unpack(">I", data[offset + 4:offset + 8])[0]
        if chunk_size < 8 or offset + chunk_size > len(data):
            raise ValueError("ICNS contains a truncated chunk")
        if chunk_type in expected:
            payload = data[offset + 8:offset + chunk_size]
            if payload[:8] != PNG_SIGNATURE:
                raise ValueError(f"ICNS chunk {chunk_type!r} is not PNG-backed")
            width, height = struct.unpack(">II", payload[16:24])
            if (width, height) != (expected[chunk_type], expected[chunk_type]):
                raise ValueError(f"ICNS chunk {chunk_type!r} has incorrect dimensions")
            seen.add(chunk_type)
        offset += chunk_size
    if seen != set(expected):
        raise ValueError("ICNS is missing required modern icon chunks")


def build_icns(project_root: Path, source: Path, output: Path) -> dict[str, object]:
    node = shutil.which("node")
    iconutil = shutil.which("iconutil")
    if node is None:
        raise RuntimeError("Node.js is required to render the SVG icon")
    if iconutil is None:
        raise RuntimeError("iconutil is required; run this build on macOS")
    renderer = project_root / "packaging" / "macos" / "render_iconset.mjs"
    if not source.is_file() or not renderer.is_file():
        raise FileNotFoundError("brand SVG or icon renderer is missing")
    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="researchapp-icon-", dir=output.parent) as temporary:
        temporary_root = Path(temporary)
        iconset = temporary_root / "ResearchApp.iconset"
        subprocess.run(
            [node, str(renderer), str(source), str(iconset)],
            cwd=project_root,
            check=True,
        )
        validate_iconset(iconset)
        temporary_icns = temporary_root / "ResearchApp.icns"
        # Write a deterministic modern ICNS container. iconutil output varies
        # across macOS/Xcode versions (and can omit valid representations),
        # while these PNG-backed chunk types are stable and independently
        # validated below. iconutil remains a required host tool so release QA
        # can extract the generated ICNS as an additional smoke check.
        write_modern_icns(iconset, temporary_icns)
        method = "png-backed-icns"
        if not temporary_icns.is_file() or temporary_icns.stat().st_size < 1024:
            raise RuntimeError("iconutil did not produce a valid ICNS file")
        validate_icns(temporary_icns)
        os.replace(temporary_icns, output)

    return {
        "status": "created",
        "source": str(source),
        "output": str(output),
        "bytes": output.stat().st_size,
        "representations": len(ICON_SIZES),
        "container_method": method,
    }


def main() -> int:
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--source",
        type=Path,
        default=project_root / "public" / "icons" / "v2" / "icon-512.svg",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=project_root / "build" / "macos" / "ResearchApp.icns",
    )
    args = parser.parse_args()
    result = build_icns(
        project_root,
        args.source.expanduser().resolve(),
        args.output.expanduser().resolve(),
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
