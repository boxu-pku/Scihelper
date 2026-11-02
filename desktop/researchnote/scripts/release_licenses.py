#!/usr/bin/env python3
"""Build and verify the release dependency-license inventory.

The checked-in inventory is deliberately compact.  Full upstream license and
notice texts are collected from the exact npm lock installation and Python
release environment, deduplicated by SHA-256, and materialized only under the
ignored build directory before packaging.
"""

from __future__ import annotations

import argparse
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sys
import sysconfig
import tomllib
from typing import Any

try:
    from packaging.markers import default_environment
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    from packaging.version import Version
except ImportError as error:  # pragma: no cover - release environment diagnostic
    raise RuntimeError(
        "the release-license audit requires packaging; install "
        "packaging/macos/requirements.txt"
    ) from error


FORMAT = "researchapp-release-licenses-v1"
INVENTORY_RELATIVE = Path("packaging/licenses/DEPENDENCY_LICENSES.json")
PYTHON_LOCK_RELATIVE = Path("packaging/licenses/python-release.lock.txt")
OVERRIDES_RELATIVE = Path("packaging/licenses/license-overrides.json")
BUNDLE_MANIFEST = "DEPENDENCY_LICENSES.json"
MAX_DEPENDENCIES = 1_000
MAX_LICENSE_TEXTS = 2_000
MAX_LICENSE_TEXT_BYTES = 768 * 1024
MAX_BUNDLE_BYTES = 12 * 1024 * 1024
LEGAL_FILE_NAME = re.compile(
    r"^(?:licen[cs]e|copying|notice|copyright)(?:[._-].*|\..*|$)",
    re.IGNORECASE,
)
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class LicenseAuditError(ValueError):
    """A release cannot prove complete third-party license coverage."""


def _sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _read_legal_text(path: Path) -> bytes:
    try:
        content = path.read_bytes()
    except OSError as error:
        raise LicenseAuditError(f"cannot read license text {path}: {error}") from error
    if len(content) > MAX_LICENSE_TEXT_BYTES:
        raise LicenseAuditError(
            f"license text {path} is {len(content)} bytes; limit is "
            f"{MAX_LICENSE_TEXT_BYTES}"
        )
    if b"\0" in content:
        raise LicenseAuditError(f"license text {path} is binary")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise LicenseAuditError(f"license text {path} is not UTF-8") from error
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").rstrip() + "\n"
    return normalized.encode("utf-8")


def _safe_relative(path: Path, root: Path, *, label: str) -> Path:
    try:
        relative = path.resolve().relative_to(root.resolve())
    except ValueError as error:
        raise LicenseAuditError(f"{label} escapes its audited root: {path}") from error
    if path.is_symlink():
        raise LicenseAuditError(f"{label} must not be a symbolic link: {path}")
    return relative


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise LicenseAuditError(f"cannot read {path}: {error}") from error
    if not isinstance(value, dict):
        raise LicenseAuditError(f"{path} must contain a JSON object")
    return value


def _repository(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):
        url = value.get("url")
        if isinstance(url, str) and url.strip():
            return url.strip()
    return None


def _author(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, dict):
        parts = [
            str(value[key]).strip()
            for key in ("name", "email", "url")
            if value.get(key)
        ]
        return " | ".join(parts) or None
    return None


def _canonical_notice(spdx: str, holder: str) -> bytes:
    if spdx == "MIT":
        body = f"""MIT License

Copyright (c) {holder}

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
    elif spdx == "ISC":
        body = f"""ISC License

Copyright (c) {holder}

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH
REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY
AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY SPECIAL, DIRECT,
INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR
OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.
"""
    else:
        raise LicenseAuditError(f"unsupported canonical license override: {spdx}")
    return body.encode("utf-8")


def _license_expression_from_classifiers(classifiers: Iterable[str]) -> str | None:
    mapping = {
        "License :: OSI Approved :: Apache Software License": "Apache-2.0",
        "License :: OSI Approved :: Academic Free License (AFL)": "AFL",
        "License :: OSI Approved :: BSD License": "BSD",
        "License :: OSI Approved :: GNU General Public License v2 (GPLv2)": (
            "GPL-2.0-only"
        ),
        "License :: OSI Approved :: ISC License (ISCL)": "ISC",
        "License :: OSI Approved :: MIT License": "MIT",
        "License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)": (
            "MPL-2.0"
        ),
        "License :: OSI Approved :: Python Software Foundation License": "PSF-2.0",
    }
    values: list[str] = []
    unknown: list[str] = []
    for classifier in classifiers:
        if not classifier.startswith("License ::"):
            continue
        if classifier in mapping:
            values.append(mapping[classifier])
        else:
            unknown.append(classifier)
    if unknown:
        raise LicenseAuditError(
            "unrecognized Python license classifiers: " + ", ".join(unknown)
        )
    return " OR ".join(sorted(set(values))) or None


def _normalize_legacy_license(value: str, license_texts: Iterable[bytes]) -> str:
    compact = " ".join(value.split()).strip()
    aliases = {
        "Apache 2.0": "Apache-2.0",
        "Apache License 2.0": "Apache-2.0",
        "Apache License, Version 2.0": "Apache-2.0",
        "BSD-3-Clause": "BSD-3-Clause",
        "BSD-2-Clause": "BSD-2-Clause",
        "ISC": "ISC",
        "MIT": "MIT",
        "MIT License": "MIT",
        "MIT-CMU": "MIT-CMU",
        "MPL-2.0": "MPL-2.0",
        "PSF-2.0": "PSF-2.0",
        "PSFL": "PSF-2.0",
    }
    if compact in aliases:
        return aliases[compact]
    if compact == "BSD":
        joined = b"\n".join(license_texts).decode("utf-8", errors="ignore")
        if "BSD 2-Clause" in joined:
            return "BSD-2-Clause"
        if "Neither the name" in joined or "3. Neither" in joined:
            return "BSD-3-Clause"
        raise LicenseAuditError("ambiguous BSD license needs an explicit override")
    if len(compact) > 200 and "Permission is hereby granted" in compact:
        return "MIT"
    if not compact or len(compact) > 200:
        raise LicenseAuditError("unusable Python License metadata")
    return compact


def _add_text(
    texts: dict[str, bytes],
    content: bytes,
    *,
    source: str,
) -> dict[str, Any]:
    digest = _sha256_bytes(content)
    previous = texts.setdefault(digest, content)
    if previous != content:  # pragma: no cover - cryptographic collision guard
        raise LicenseAuditError(f"SHA-256 collision while collecting {source}")
    return {"sha256": digest, "bytes": len(content), "source": source}


def _legal_files_under(package_root: Path) -> list[Path]:
    result: list[Path] = []
    for path in package_root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(package_root)
        if "node_modules" in relative.parts:
            continue
        if LEGAL_FILE_NAME.match(path.name):
            result.append(path)
    return sorted(result, key=lambda item: item.relative_to(package_root).as_posix())


def _npm_inventory(
    root: Path,
    overrides: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, bytes], dict[str, Any]]:
    lock_path = root / "package-lock.json"
    lock = _load_json(lock_path)
    if lock.get("lockfileVersion") != 3 or not isinstance(lock.get("packages"), dict):
        raise LicenseAuditError("package-lock.json must use npm lockfileVersion 3")
    packages = lock["packages"]
    root_record = packages.get("")
    if not isinstance(root_record, dict):
        raise LicenseAuditError("package-lock.json has no root package record")
    root_dependencies = set((root_record.get("dependencies") or {}).keys())
    node_modules = root / "node_modules"
    if not node_modules.is_dir():
        raise LicenseAuditError("node_modules is missing; run npm ci before packaging")

    override_table = overrides.get("npm")
    if not isinstance(override_table, dict):
        raise LicenseAuditError("license-overrides.json must define an npm object")

    texts: dict[str, bytes] = {}
    by_identity: dict[tuple[str, str], dict[str, Any]] = {}
    used_overrides: set[str] = set()
    installed_paths = 0
    for package_path, locked in sorted(packages.items()):
        if not package_path or not isinstance(locked, dict) or locked.get("dev") is True:
            continue
        directory = root / package_path
        if not directory.is_dir():
            # npm records optional packages for every supported platform.  Only
            # the installed platform can enter this release build.
            continue
        _safe_relative(directory, node_modules, label="npm package")
        metadata_path = directory / "package.json"
        package = _load_json(metadata_path)
        name = package.get("name")
        version = package.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            raise LicenseAuditError(f"{package_path}/package.json lacks name/version")
        if version != locked.get("version"):
            raise LicenseAuditError(
                f"{package_path} is {version}, package-lock requires "
                f"{locked.get('version')}"
            )
        key = f"{name}@{version}"
        override = override_table.get(key, {})
        if not isinstance(override, dict):
            raise LicenseAuditError(f"npm override {key} must be an object")
        if override:
            used_overrides.add(key)
        expression = override.get("licenseExpression") or locked.get("license")
        if not expression:
            expression = package.get("license")
        if not isinstance(expression, str) or not expression.strip():
            raise LicenseAuditError(f"npm package {key} has no verified license")
        expression = expression.strip()

        descriptors: list[dict[str, Any]] = []
        source_override = override.get("licenseSource")
        canonical = override.get("canonical")
        if source_override and canonical:
            raise LicenseAuditError(f"npm override {key} selects two license sources")
        if source_override:
            source_path = root / str(source_override)
            _safe_relative(source_path, root, label=f"npm override {key}")
            descriptors.append(
                _add_text(
                    texts,
                    _read_legal_text(source_path),
                    source=str(source_override),
                )
            )
        elif canonical:
            if not isinstance(canonical, dict):
                raise LicenseAuditError(f"npm canonical override {key} must be an object")
            spdx = canonical.get("spdx")
            holder = canonical.get("holder")
            if not isinstance(spdx, str) or not isinstance(holder, str) or not holder:
                raise LicenseAuditError(
                    f"npm canonical override {key} needs spdx and holder"
                )
            if spdx != expression:
                raise LicenseAuditError(
                    f"npm canonical override {key} differs from {expression}"
                )
            descriptors.append(
                _add_text(
                    texts,
                    _canonical_notice(spdx, holder),
                    source=f"manual:{key}:{spdx}",
                )
            )
        else:
            legal_files = _legal_files_under(directory)
            if not legal_files:
                raise LicenseAuditError(
                    f"npm package {key} has no license/NOTICE file; add an exact "
                    "version override"
                )
            for path in legal_files:
                relative = path.relative_to(root).as_posix()
                descriptors.append(
                    _add_text(texts, _read_legal_text(path), source=relative)
                )

        identity = (name, version)
        entry = {
            "name": name,
            "version": version,
            "licenseExpression": expression,
            "direct": name in root_dependencies,
            "integrity": locked.get("integrity"),
            "repository": _repository(package.get("repository")),
            "author": _author(package.get("author")),
            "licenseTexts": descriptors,
        }
        existing = by_identity.get(identity)
        if existing is None:
            by_identity[identity] = entry
        else:
            comparable = {
                key_name: value
                for key_name, value in entry.items()
                if key_name not in {"direct", "licenseTexts"}
            }
            existing_comparable = {
                key_name: value
                for key_name, value in existing.items()
                if key_name not in {"direct", "licenseTexts"}
            }
            if comparable != existing_comparable:
                raise LicenseAuditError(
                    f"conflicting npm metadata for installed {name}@{version}"
                )
            existing["direct"] = bool(existing["direct"] or entry["direct"])
            merged = {
                (item["sha256"], item["source"]): item
                for item in [*existing["licenseTexts"], *entry["licenseTexts"]]
            }
            existing["licenseTexts"] = [
                merged[item] for item in sorted(merged)
            ]
        installed_paths += 1

    unused_overrides = sorted(set(override_table) - used_overrides)
    if unused_overrides:
        raise LicenseAuditError(
            "stale npm license overrides: " + ", ".join(unused_overrides)
        )
    dependencies = [by_identity[key] for key in sorted(by_identity)]
    if not root_dependencies.issubset({item["name"] for item in dependencies}):
        missing = sorted(root_dependencies - {item["name"] for item in dependencies})
        raise LicenseAuditError(
            "root npm dependencies are not installed: " + ", ".join(missing)
        )
    return dependencies, texts, {
        "installedPackagePaths": installed_paths,
        "uniqueDependencies": len(dependencies),
        "rootDependencies": len(root_dependencies),
    }


def _requirements_from_pyproject(
    pyproject: Mapping[str, Any],
) -> tuple[list[Requirement], list[Requirement]]:
    project = pyproject.get("project")
    if not isinstance(project, dict):
        raise LicenseAuditError("pyproject.toml has no project table")
    base_values = project.get("dependencies")
    optional = project.get("optional-dependencies")
    if not isinstance(base_values, list) or not isinstance(optional, dict):
        raise LicenseAuditError("pyproject.toml dependency tables are incomplete")
    server_values = optional.get("server")
    if not isinstance(server_values, list):
        raise LicenseAuditError("pyproject.toml has no server dependency extra")
    return (
        [Requirement(str(value)) for value in base_values],
        [Requirement(str(value)) for value in server_values],
    )


def _requirements_file(path: Path) -> list[Requirement]:
    result: list[Requirement] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        value = line.split("#", 1)[0].strip()
        if not value:
            continue
        if value.startswith(("-", ".")):
            raise LicenseAuditError(
                f"{path}:{line_number} must contain a named requirement"
            )
        result.append(Requirement(value))
    return result


def _installed_distributions() -> dict[str, metadata.Distribution]:
    grouped: dict[str, list[metadata.Distribution]] = defaultdict(list)
    for distribution in metadata.distributions():
        name = distribution.metadata.get("Name")
        if name:
            grouped[canonicalize_name(name)].append(distribution)
    result: dict[str, metadata.Distribution] = {}
    for name, distributions in grouped.items():
        versions = {item.version for item in distributions}
        if len(versions) > 1:
            raise LicenseAuditError(
                f"Python environment contains conflicting {name} versions: "
                + ", ".join(sorted(versions))
            )
        result[name] = distributions[0]
    return result


def _resolve_python_requirements(
    roots: Iterable[Requirement],
    installed: Mapping[str, metadata.Distribution],
) -> dict[str, set[str]]:
    environment = default_environment()
    queue: deque[tuple[str, set[str], str]] = deque()
    for requirement in roots:
        if requirement.marker and not requirement.marker.evaluate(
            {**environment, "extra": ""}
        ):
            continue
        queue.append(
            (
                canonicalize_name(requirement.name),
                set(requirement.extras),
                str(requirement),
            )
        )
    resolved: dict[str, set[str]] = {}
    processed_extras: dict[str, set[str]] = defaultdict(set)
    processed_base: set[str] = set()
    while queue:
        name, extras, via = queue.popleft()
        distribution = installed.get(name)
        if distribution is None:
            raise LicenseAuditError(
                f"Python release dependency {name} is not installed; required by {via}"
            )
        requirement = Requirement(via.rsplit(": ", 1)[-1])
        if requirement.name and Version(distribution.version) not in requirement.specifier:
            raise LicenseAuditError(
                f"Python release dependency {name} {distribution.version} does not "
                f"satisfy {requirement.specifier}"
            )
        first = name not in resolved
        new_extras = extras - processed_extras[name]
        resolved.setdefault(name, set()).update(extras)
        if not first and not new_extras:
            continue
        if first:
            processed_base.add(name)
        processed_extras[name].update(extras)
        active_extras = resolved[name] or {""}
        for requirement_text in distribution.requires or []:
            child = Requirement(requirement_text)
            if child.marker and not any(
                child.marker.evaluate({**environment, "extra": extra})
                for extra in active_extras
            ):
                continue
            queue.append(
                (
                    canonicalize_name(child.name),
                    set(child.extras),
                    f"{name}: {child}",
                )
            )
    return resolved


def _python_legal_files(distribution: metadata.Distribution) -> list[tuple[str, Path]]:
    result: list[tuple[str, Path]] = []
    base = Path(distribution.locate_file("")).resolve()
    for relative_value in distribution.files or []:
        relative = Path(str(relative_value))
        if not LEGAL_FILE_NAME.match(relative.name):
            continue
        path = Path(distribution.locate_file(relative))
        if not path.is_file():
            raise LicenseAuditError(
                f"Python license metadata points to a missing file: {relative}"
            )
        _safe_relative(path, base, label="Python license file")
        result.append((relative.as_posix(), path))
    return sorted(result)


def _python_expression(
    distribution: metadata.Distribution,
    texts: Iterable[bytes],
) -> str:
    expression = distribution.metadata.get("License-Expression")
    if expression and expression.strip():
        return expression.strip()
    legacy = distribution.metadata.get("License")
    if legacy and legacy.strip():
        return _normalize_legacy_license(legacy, texts)
    classifiers = distribution.metadata.get_all("Classifier") or []
    expression = _license_expression_from_classifiers(classifiers)
    if expression:
        if expression == "BSD":
            return _normalize_legacy_license("BSD", texts)
        return expression
    raise LicenseAuditError(
        f"Python package {distribution.metadata.get('Name')} "
        f"{distribution.version} has no identifiable license metadata"
    )


def _project_urls(distribution: metadata.Distribution) -> list[str]:
    values: list[str] = []
    for value in distribution.metadata.get_all("Project-URL") or []:
        if "," in value:
            _label, url = value.split(",", 1)
            if url.strip():
                values.append(url.strip())
    home = distribution.metadata.get("Home-page")
    if home and home.strip():
        values.append(home.strip())
    return sorted(set(values))


def _python_inventory(
    root: Path,
    overrides: Mapping[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, bytes], str, dict[str, Any]]:
    pyproject_path = root / "pyproject.toml"
    pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    base_roots, server_roots = _requirements_from_pyproject(pyproject)
    build_roots = _requirements_file(root / "packaging/macos/requirements.txt")
    installed = _installed_distributions()
    scopes = {
        "wheel-and-macos-runtime": _resolve_python_requirements(
            base_roots, installed
        ),
        "macos-build-tool": _resolve_python_requirements(build_roots, installed),
    }
    if server_roots:
        scopes["optional-server-extra"] = _resolve_python_requirements(
            [*base_roots, *server_roots], installed
        )
    all_names = sorted(set().union(*(set(value) for value in scopes.values())))
    scope_by_name: dict[str, list[str]] = {
        name: sorted(scope for scope, values in scopes.items() if name in values)
        for name in all_names
    }
    extras_by_name: dict[str, set[str]] = defaultdict(set)
    for values in scopes.values():
        for name, extras in values.items():
            extras_by_name[name].update(extras)

    override_table = overrides.get("python")
    if not isinstance(override_table, dict):
        raise LicenseAuditError("license-overrides.json must define a python object")
    used_overrides: set[str] = set()
    texts: dict[str, bytes] = {}
    dependencies: list[dict[str, Any]] = []
    direct_names = {
        canonicalize_name(requirement.name)
        for requirement in [*base_roots, *server_roots, *build_roots]
    }
    for name in all_names:
        distribution = installed[name]
        display_name = distribution.metadata.get("Name") or name
        key = f"{canonicalize_name(display_name)}@{distribution.version}"
        override = override_table.get(key, {})
        if not isinstance(override, dict):
            raise LicenseAuditError(f"Python override {key} must be an object")
        if override:
            used_overrides.add(key)
        source_distribution_name = override.get("licenseSourceDistribution")
        source_distribution = distribution
        if source_distribution_name:
            source_name = canonicalize_name(str(source_distribution_name))
            source_distribution = installed.get(source_name)
            if source_distribution is None:
                raise LicenseAuditError(
                    f"Python override {key} source {source_name} is not installed"
                )
        legal_files = _python_legal_files(source_distribution)
        if not legal_files:
            raise LicenseAuditError(
                f"Python package {key} has no license/NOTICE file; add an exact "
                "version override"
            )
        descriptors: list[dict[str, Any]] = []
        raw_texts: list[bytes] = []
        for relative, path in legal_files:
            content = _read_legal_text(path)
            raw_texts.append(content)
            descriptors.append(
                _add_text(
                    texts,
                    content,
                    source=(
                        f"{source_distribution.metadata.get('Name')}@"
                        f"{source_distribution.version}/{relative}"
                    ),
                )
            )
        expression = override.get("licenseExpression")
        if expression is None:
            expression = _python_expression(distribution, raw_texts)
        if not isinstance(expression, str) or not expression.strip():
            raise LicenseAuditError(f"Python package {key} has no verified license")
        dependencies.append(
            {
                "name": display_name,
                "normalizedName": name,
                "version": distribution.version,
                "licenseExpression": expression.strip(),
                "direct": name in direct_names,
                "scopes": scope_by_name[name],
                "requestedExtras": sorted(extras_by_name[name]),
                "projectUrls": _project_urls(distribution),
                "licenseSourceDistribution": (
                    source_distribution.metadata.get("Name")
                    if source_distribution_name
                    else None
                ),
                "licenseTexts": descriptors,
            }
        )
    unused_overrides = sorted(set(override_table) - used_overrides)
    if unused_overrides:
        raise LicenseAuditError(
            "stale Python license overrides: " + ", ".join(unused_overrides)
        )
    lock = _render_python_lock(dependencies)
    return dependencies, texts, lock, {
        "uniqueDependencies": len(dependencies),
        "directDependencies": sum(bool(item["direct"]) for item in dependencies),
        "scopes": {key: len(value) for key, value in sorted(scopes.items())},
    }


def _render_python_lock(dependencies: Iterable[Mapping[str, Any]]) -> str:
    rows = [
        "# Generated by scripts/release_licenses.py; do not edit.",
        "# Exact versions used for the audited macOS arm64 release environment.",
        "# Install with: pip install -c packaging/licenses/python-release.lock.txt "
        "-e . -r packaging/macos/requirements.txt",
    ]
    rows.extend(
        f"{item['normalizedName']}=={item['version']}"
        for item in sorted(dependencies, key=lambda value: value["normalizedName"])
    )
    return "\n".join(rows) + "\n"


def _manual_components(
    root: Path,
    texts: dict[str, bytes],
    npm_dependencies: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    upstream_path = root / "backend/vendor/deeptutor_upstream/UPSTREAM.json"
    upstream = _load_json(upstream_path)
    deeptutor_license = root / "backend/vendor/deeptutor_upstream/LICENSE"
    noto_license = root / "public/licenses/Noto-Serif-SC-OFL-1.1.txt"
    python_license = (
        Path(sys.base_prefix)
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "LICENSE.txt"
    )
    distributor_license = Path(sys.base_prefix) / "LICENSE.txt"
    if not python_license.is_file():
        raise LicenseAuditError(
            f"CPython runtime license is missing from {sys.base_prefix}"
        )
    if not distributor_license.is_file():
        raise LicenseAuditError(
            f"Python distributor license is missing from {sys.base_prefix}"
        )
    noto_versions = {
        item["version"]
        for item in npm_dependencies
        if item["name"] == "@fontsource/noto-serif-sc"
    }
    if len(noto_versions) != 1:
        raise LicenseAuditError(
            "@fontsource/noto-serif-sc must resolve to one audited version"
        )
    return [
        {
            "id": "deeptutor-upstream-provenance",
            "name": "HKUDS/DeepTutor",
            "version": upstream.get("version") or upstream.get("tag"),
            "commit": upstream.get("commit"),
            "licenseExpression": "Apache-2.0",
            "bundleFiles": [
                {
                    "path": "deeptutor/LICENSE",
                    **_add_text(
                        texts,
                        _read_legal_text(deeptutor_license),
                        source="backend/vendor/deeptutor_upstream/LICENSE",
                    ),
                },
                {
                    "path": "deeptutor/UPSTREAM.json",
                    "sha256": _sha256_file(upstream_path),
                    "bytes": upstream_path.stat().st_size,
                    "source": "backend/vendor/deeptutor_upstream/UPSTREAM.json",
                },
            ],
        },
        {
            "id": "noto-serif-sc-font",
            "name": "Noto Serif SC",
            "version": next(iter(noto_versions)),
            "licenseExpression": "OFL-1.1",
            "bundleFiles": [
                {
                    "path": "noto-serif-sc/OFL-1.1.txt",
                    **_add_text(
                        texts,
                        _read_legal_text(noto_license),
                        source="public/licenses/Noto-Serif-SC-OFL-1.1.txt",
                    ),
                }
            ],
        },
        {
            "id": "cpython-runtime",
            "name": "CPython",
            "version": platform.python_version(),
            "licenseExpression": "PSF-2.0",
            "bundleFiles": [
                {
                    "path": "python/CPython-LICENSE.txt",
                    **_add_text(
                        texts,
                        _read_legal_text(python_license),
                        source=(
                            f"python-base/lib/python{sys.version_info.major}."
                            f"{sys.version_info.minor}/LICENSE.txt"
                        ),
                    ),
                }
            ],
        },
        {
            "id": "python-distributor-runtime",
            "name": "Miniconda Python distribution",
            "version": platform.python_version(),
            "licenseExpression": "LicenseRef-Miniconda-EULA",
            "bundleFiles": [
                {
                    "path": "python/DISTRIBUTOR-LICENSE.txt",
                    **_add_text(
                        texts,
                        _read_legal_text(distributor_license),
                        source="python-base/LICENSE.txt",
                    ),
                }
            ],
        },
    ]


def build_inventory(
    project_root: Path,
) -> tuple[dict[str, Any], dict[str, bytes], str]:
    root = project_root.resolve()
    overrides_path = root / OVERRIDES_RELATIVE
    overrides = _load_json(overrides_path)
    npm_dependencies, npm_texts, npm_stats = _npm_inventory(root, overrides)
    python_dependencies, python_texts, python_lock, python_stats = _python_inventory(
        root, overrides
    )
    texts = {**npm_texts}
    for digest, content in python_texts.items():
        previous = texts.setdefault(digest, content)
        if previous != content:  # pragma: no cover - cryptographic collision guard
            raise LicenseAuditError(f"SHA-256 collision for {digest}")
    manual_components = _manual_components(root, texts, npm_dependencies)
    dependency_count = len(npm_dependencies) + len(python_dependencies)
    if dependency_count > MAX_DEPENDENCIES:
        raise LicenseAuditError(
            f"dependency inventory has {dependency_count} entries; limit is "
            f"{MAX_DEPENDENCIES}"
        )
    if len(texts) > MAX_LICENSE_TEXTS:
        raise LicenseAuditError(
            f"license inventory has {len(texts)} texts; limit is {MAX_LICENSE_TEXTS}"
        )
    bundle_bytes = sum(len(value) for value in texts.values())
    if bundle_bytes > MAX_BUNDLE_BYTES:
        raise LicenseAuditError(
            f"license text bundle is {bundle_bytes} bytes; limit is {MAX_BUNDLE_BYTES}"
        )
    python_lock_bytes = python_lock.encode("utf-8")
    inventory = {
        "format": FORMAT,
        "policy": {
            "npm": (
                "Installed non-dev package-lock v3 records; conservative coverage "
                "of code supplied to the frontend build"
            ),
            "python": (
                "Resolved default wheel/runtime and macOS packaging requirement "
                "closures from the exact release environment"
            ),
            "unknownLicense": "fail",
            "licenseTextStorage": "sha256-deduplicated",
        },
        "inputs": {
            "packageLockSha256": _sha256_file(root / "package-lock.json"),
            "pyprojectSha256": _sha256_file(root / "pyproject.toml"),
            "thirdPartySha256": _sha256_file(root / "THIRD_PARTY.md"),
            "macRequirementsSha256": _sha256_file(
                root / "packaging/macos/requirements.txt"
            ),
            "overridesSha256": _sha256_file(overrides_path),
            "pythonReleaseLockSha256": _sha256_bytes(python_lock_bytes),
            "pythonVersion": f"{sys.version_info.major}.{sys.version_info.minor}",
            "pythonPlatform": sysconfig.get_platform(),
            "machine": platform.machine(),
            "os": sys.platform,
        },
        "statistics": {
            "dependencies": dependency_count,
            "licenseTexts": len(texts),
            "licenseTextBytes": bundle_bytes,
            "npm": npm_stats,
            "python": python_stats,
        },
        "dependencies": {
            "npm": npm_dependencies,
            "python": python_dependencies,
        },
        "manualComponents": manual_components,
    }
    validate_inventory(inventory)
    return inventory, texts, python_lock


def validate_inventory(inventory: Mapping[str, Any]) -> None:
    if inventory.get("format") != FORMAT:
        raise LicenseAuditError(f"license inventory format must be {FORMAT}")
    dependencies = inventory.get("dependencies")
    if not isinstance(dependencies, dict):
        raise LicenseAuditError("license inventory dependencies are missing")
    all_entries: list[Mapping[str, Any]] = []
    text_sizes: dict[str, int] = {}
    for ecosystem in ("npm", "python"):
        entries = dependencies.get(ecosystem)
        if not isinstance(entries, list) or not entries:
            raise LicenseAuditError(
                f"license inventory must contain {ecosystem} dependencies"
            )
        previous: tuple[str, str] | None = None
        for entry in entries:
            if not isinstance(entry, dict):
                raise LicenseAuditError(f"{ecosystem} dependency entry is not an object")
            name = entry.get("normalizedName") or entry.get("name")
            version = entry.get("version")
            expression = entry.get("licenseExpression")
            texts = entry.get("licenseTexts")
            if not all(
                isinstance(value, str) and value.strip()
                for value in (name, version, expression)
            ):
                raise LicenseAuditError(
                    f"{ecosystem} dependency lacks name/version/license: {entry}"
                )
            if not isinstance(texts, list) or not texts:
                raise LicenseAuditError(
                    f"{ecosystem} dependency {name}@{version} has no license text"
                )
            identity = (str(name), str(version))
            if previous is not None and identity <= previous:
                raise LicenseAuditError(
                    f"{ecosystem} dependencies are not uniquely sorted"
                )
            previous = identity
            all_entries.append(entry)
    if len(all_entries) > MAX_DEPENDENCIES:
        raise LicenseAuditError("license dependency limit exceeded")
    manual = inventory.get("manualComponents")
    if not isinstance(manual, list):
        raise LicenseAuditError("manual license components are missing")
    manual_ids = {item.get("id") for item in manual if isinstance(item, dict)}
    required = {
        "cpython-runtime",
        "deeptutor-upstream-provenance",
        "noto-serif-sc-font",
        "python-distributor-runtime",
    }
    if not required.issubset(manual_ids):
        raise LicenseAuditError(
            "manual license components are incomplete: "
            + ", ".join(sorted(required - manual_ids))
        )
    for entry in all_entries:
        for descriptor in entry["licenseTexts"]:
            _validate_text_descriptor(descriptor)
            _record_text_size(text_sizes, descriptor)
    for component in manual:
        if not isinstance(component, dict):
            raise LicenseAuditError("manual component entry is not an object")
        files = component.get("bundleFiles")
        if not isinstance(files, list) or not files:
            raise LicenseAuditError(
                f"manual component {component.get('id')} has no bundle files"
            )
        for descriptor in files:
            if descriptor.get("path", "").endswith((".txt", "LICENSE")):
                _validate_text_descriptor(descriptor)
                _record_text_size(text_sizes, descriptor)
            elif not SHA256_PATTERN.fullmatch(str(descriptor.get("sha256", ""))):
                raise LicenseAuditError("manual component has an invalid SHA-256")
    statistics = inventory.get("statistics")
    if not isinstance(statistics, dict):
        raise LicenseAuditError("license inventory statistics are missing")
    expected_statistics = {
        "dependencies": len(all_entries),
        "licenseTexts": len(text_sizes),
        "licenseTextBytes": sum(text_sizes.values()),
    }
    for key, expected in expected_statistics.items():
        if statistics.get(key) != expected:
            raise LicenseAuditError(
                f"license inventory statistic {key} is "
                f"{statistics.get(key)!r}; expected {expected}"
            )


def _validate_text_descriptor(descriptor: Any) -> None:
    if not isinstance(descriptor, dict):
        raise LicenseAuditError("license text descriptor is not an object")
    if not SHA256_PATTERN.fullmatch(str(descriptor.get("sha256", ""))):
        raise LicenseAuditError("license text descriptor has an invalid SHA-256")
    size = descriptor.get("bytes")
    if not isinstance(size, int) or not 0 < size <= MAX_LICENSE_TEXT_BYTES:
        raise LicenseAuditError("license text descriptor has an invalid byte count")


def _record_text_size(text_sizes: dict[str, int], descriptor: Mapping[str, Any]) -> None:
    digest = str(descriptor["sha256"])
    size = int(descriptor["bytes"])
    previous = text_sizes.setdefault(digest, size)
    if previous != size:
        raise LicenseAuditError(
            f"license text {digest} has conflicting byte counts"
        )


def render_inventory(inventory: Mapping[str, Any]) -> str:
    """Render valid JSON with one dependency per line to preserve line budgets."""

    validate_inventory(inventory)
    lines = ["{"]
    header_keys = ("format", "policy", "inputs", "statistics")
    for key in header_keys:
        lines.append(
            f'  {json.dumps(key)}: '
            + json.dumps(
                inventory[key],
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
            + ","
        )
    lines.extend(['  "dependencies": {', '    "npm": ['])
    npm = inventory["dependencies"]["npm"]
    for index, entry in enumerate(npm):
        comma = "," if index + 1 < len(npm) else ""
        lines.append(
            "      "
            + json.dumps(
                entry, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            + comma
        )
    lines.extend(['    ],', '    "python": ['])
    python_entries = inventory["dependencies"]["python"]
    for index, entry in enumerate(python_entries):
        comma = "," if index + 1 < len(python_entries) else ""
        lines.append(
            "      "
            + json.dumps(
                entry, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            + comma
        )
    lines.extend(["    ]", "  },", '  "manualComponents": ['])
    manual = inventory["manualComponents"]
    for index, entry in enumerate(manual):
        comma = "," if index + 1 < len(manual) else ""
        lines.append(
            "    "
            + json.dumps(
                entry, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            + comma
        )
    lines.extend(["  ]", "}", ""])
    return "\n".join(lines)


def assert_tracked_inventory_current(
    project_root: Path,
) -> tuple[dict[str, Any], dict[str, bytes], str]:
    inventory, texts, python_lock = build_inventory(project_root)
    inventory_path = project_root / INVENTORY_RELATIVE
    lock_path = project_root / PYTHON_LOCK_RELATIVE
    expected_inventory = render_inventory(inventory)
    actual_inventory = (
        inventory_path.read_text(encoding="utf-8")
        if inventory_path.is_file()
        else None
    )
    actual_lock = lock_path.read_text(encoding="utf-8") if lock_path.is_file() else None
    if actual_inventory != expected_inventory:
        raise LicenseAuditError(
            f"{INVENTORY_RELATIVE} is stale; run npm run licenses:update"
        )
    if actual_lock != python_lock:
        raise LicenseAuditError(
            f"{PYTHON_LOCK_RELATIVE} is stale; run npm run licenses:update"
        )
    return inventory, texts, python_lock


def write_tracked_inventory(project_root: Path) -> dict[str, Any]:
    inventory, _texts, python_lock = build_inventory(project_root)
    inventory_path = project_root / INVENTORY_RELATIVE
    lock_path = project_root / PYTHON_LOCK_RELATIVE
    inventory_path.parent.mkdir(parents=True, exist_ok=True)
    inventory_path.write_text(render_inventory(inventory), encoding="utf-8")
    lock_path.write_text(python_lock, encoding="utf-8")
    return inventory


def materialize_release_license_bundle(
    project_root: Path,
    destination: Path,
) -> dict[str, Any]:
    root = project_root.resolve()
    inventory, texts, _python_lock = assert_tracked_inventory_current(root)
    destination = destination.resolve()
    if destination == root or root in destination.parents and destination == root.parent:
        raise LicenseAuditError("license bundle destination is unsafe")
    temporary = destination.with_name(destination.name + ".tmp")
    shutil.rmtree(temporary, ignore_errors=True)
    (temporary / "texts").mkdir(parents=True)
    (temporary / "deeptutor").mkdir()
    (temporary / "noto-serif-sc").mkdir()
    (temporary / "python").mkdir()
    (temporary / BUNDLE_MANIFEST).write_text(
        render_inventory(inventory), encoding="utf-8"
    )
    shutil.copy2(root / "THIRD_PARTY.md", temporary / "THIRD_PARTY.md")
    for digest, content in sorted(texts.items()):
        (temporary / "texts" / f"{digest}.txt").write_bytes(content)
    (temporary / "deeptutor/LICENSE").write_bytes(
        _read_legal_text(root / "backend/vendor/deeptutor_upstream/LICENSE")
    )
    shutil.copy2(
        root / "backend/vendor/deeptutor_upstream/UPSTREAM.json",
        temporary / "deeptutor/UPSTREAM.json",
    )
    (temporary / "noto-serif-sc/OFL-1.1.txt").write_bytes(
        _read_legal_text(root / "public/licenses/Noto-Serif-SC-OFL-1.1.txt")
    )
    (temporary / "python/CPython-LICENSE.txt").write_bytes(
        _read_legal_text(
            Path(sys.base_prefix)
            / "lib"
            / f"python{sys.version_info.major}.{sys.version_info.minor}"
            / "LICENSE.txt"
        )
    )
    (temporary / "python/DISTRIBUTOR-LICENSE.txt").write_bytes(
        _read_legal_text(Path(sys.base_prefix) / "LICENSE.txt")
    )
    verify_materialized_bundle(temporary, expected_inventory=inventory)
    shutil.rmtree(destination, ignore_errors=True)
    temporary.replace(destination)
    return {
        "status": "materialized",
        "dependencies": inventory["statistics"]["dependencies"],
        "licenseTexts": inventory["statistics"]["licenseTexts"],
        "bytes": sum(
            path.stat().st_size for path in destination.rglob("*") if path.is_file()
        ),
        "path": str(destination),
    }


def _expected_bundle_files(inventory: Mapping[str, Any]) -> dict[str, str]:
    expected: dict[str, str] = {
        BUNDLE_MANIFEST: _sha256_bytes(render_inventory(inventory).encode("utf-8")),
    }
    text_hashes: set[str] = set()
    for ecosystem in ("npm", "python"):
        for dependency in inventory["dependencies"][ecosystem]:
            text_hashes.update(
                descriptor["sha256"] for descriptor in dependency["licenseTexts"]
            )
    for component in inventory["manualComponents"]:
        for descriptor in component["bundleFiles"]:
            expected[descriptor["path"]] = descriptor["sha256"]
            if descriptor["path"].endswith((".txt", "LICENSE")):
                text_hashes.add(descriptor["sha256"])
    for digest in text_hashes:
        expected[f"texts/{digest}.txt"] = digest
    return expected


def verify_bundle_files(
    files: Mapping[str, bytes],
    *,
    expected_inventory: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if BUNDLE_MANIFEST not in files:
        raise LicenseAuditError("release license bundle has no dependency inventory")
    try:
        inventory = json.loads(files[BUNDLE_MANIFEST].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise LicenseAuditError("release dependency inventory is unreadable") from error
    if not isinstance(inventory, dict):
        raise LicenseAuditError("release dependency inventory is not an object")
    validate_inventory(inventory)
    if expected_inventory is not None and render_inventory(inventory) != render_inventory(
        expected_inventory
    ):
        raise LicenseAuditError("embedded dependency inventory differs from source")
    if "THIRD_PARTY.md" not in files:
        raise LicenseAuditError("release license bundle has no THIRD_PARTY.md")
    expected = _expected_bundle_files(inventory)
    third_party_hash = inventory.get("inputs", {}).get("thirdPartySha256")
    if not SHA256_PATTERN.fullmatch(str(third_party_hash or "")):
        raise LicenseAuditError("dependency inventory has no THIRD_PARTY.md hash")
    expected["THIRD_PARTY.md"] = str(third_party_hash)
    actual_names = set(files)
    expected_names = set(expected)
    missing = sorted(expected_names - actual_names)
    extra = sorted(actual_names - expected_names)
    if missing:
        raise LicenseAuditError(
            "release license bundle is missing: " + ", ".join(missing[:10])
        )
    if extra:
        raise LicenseAuditError(
            "release license bundle has unlisted files: " + ", ".join(extra[:10])
        )
    total_bytes = 0
    for name, digest in expected.items():
        content = files[name]
        total_bytes += len(content)
        if _sha256_bytes(content) != digest:
            raise LicenseAuditError(f"release license file hash mismatch: {name}")
    if total_bytes > MAX_BUNDLE_BYTES:
        raise LicenseAuditError(
            f"release license bundle is {total_bytes} bytes; limit is "
            f"{MAX_BUNDLE_BYTES}"
        )
    return {
        "status": "verified",
        "dependencies": inventory["statistics"]["dependencies"],
        "licenseTexts": inventory["statistics"]["licenseTexts"],
        "files": len(files),
        "bytes": total_bytes,
    }


def verify_materialized_bundle(
    bundle: Path,
    *,
    expected_inventory: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if not bundle.is_dir():
        raise LicenseAuditError(f"release license bundle is missing: {bundle}")
    files: dict[str, bytes] = {}
    for path in sorted(bundle.rglob("*")):
        if path.is_symlink():
            raise LicenseAuditError(f"release license bundle contains symlink: {path}")
        if not path.is_file():
            continue
        relative = path.relative_to(bundle).as_posix()
        files[relative] = path.read_bytes()
    return verify_bundle_files(files, expected_inventory=expected_inventory)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--project-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    parser.add_argument("--write-inventory", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--bundle", type=Path)
    args = parser.parse_args(argv)
    if args.write_inventory and args.check:
        parser.error("--write-inventory and --check are mutually exclusive")
    root = args.project_root.resolve()
    try:
        if args.write_inventory:
            inventory = write_tracked_inventory(root)
        else:
            inventory, _texts, _lock = assert_tracked_inventory_current(root)
        result: dict[str, Any] = {
            "status": "verified" if not args.write_inventory else "updated",
            "dependencies": inventory["statistics"]["dependencies"],
            "licenseTexts": inventory["statistics"]["licenseTexts"],
            "licenseTextBytes": inventory["statistics"]["licenseTextBytes"],
        }
        if args.bundle:
            bundle = (
                args.bundle
                if args.bundle.is_absolute()
                else (root / args.bundle)
            )
            result["bundle"] = materialize_release_license_bundle(root, bundle)
    except LicenseAuditError as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
