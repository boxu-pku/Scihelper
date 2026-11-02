from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import pytest

from scripts.release_licenses import (
    INVENTORY_RELATIVE,
    LicenseAuditError,
    MAX_BUNDLE_BYTES,
    PYTHON_LOCK_RELATIVE,
    assert_tracked_inventory_current,
    materialize_release_license_bundle,
    validate_inventory,
    verify_materialized_bundle,
)


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_tracked_release_inventory_matches_locked_environments() -> None:
    inventory, texts, python_lock = assert_tracked_inventory_current(PROJECT_ROOT)

    assert inventory["statistics"]["dependencies"] == (
        len(inventory["dependencies"]["npm"])
        + len(inventory["dependencies"]["python"])
    )
    assert inventory["statistics"]["licenseTexts"] == len(texts)
    assert inventory["statistics"]["licenseTextBytes"] == sum(
        len(content) for content in texts.values()
    )
    assert inventory["statistics"]["licenseTextBytes"] < MAX_BUNDLE_BYTES
    assert inventory["inputs"]["packageLockSha256"]
    assert inventory["inputs"]["pythonReleaseLockSha256"]
    assert inventory["inputs"]["thirdPartySha256"]
    assert python_lock == (PROJECT_ROOT / PYTHON_LOCK_RELATIVE).read_text(
        encoding="utf-8"
    )


def test_release_inventory_has_exact_pins_and_required_manual_notices() -> None:
    inventory = json.loads(
        (PROJECT_ROOT / INVENTORY_RELATIVE).read_text(encoding="utf-8")
    )
    pinned = {
        line.split("==", 1)[0]: line.split("==", 1)[1]
        for line in (PROJECT_ROOT / PYTHON_LOCK_RELATIVE)
        .read_text(encoding="utf-8")
        .splitlines()
        if line and not line.startswith("#")
    }
    python_dependencies = {
        item["normalizedName"]: item["version"]
        for item in inventory["dependencies"]["python"]
    }
    assert pinned == python_dependencies
    assert {item["id"] for item in inventory["manualComponents"]} == {
        "cpython-runtime",
        "deeptutor-upstream-provenance",
        "noto-serif-sc-font",
        "python-distributor-runtime",
    }


def test_materialized_release_bundle_is_hash_complete_and_bounded(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "release-licenses"

    result = materialize_release_license_bundle(PROJECT_ROOT, destination)
    verification = verify_materialized_bundle(destination)

    assert result["dependencies"] == verification["dependencies"]
    assert result["licenseTexts"] == verification["licenseTexts"]
    assert verification["bytes"] < MAX_BUNDLE_BYTES
    assert (destination / "deeptutor/LICENSE").is_file()
    assert (destination / "noto-serif-sc/OFL-1.1.txt").is_file()
    assert (destination / "python/CPython-LICENSE.txt").is_file()
    assert (destination / "python/DISTRIBUTOR-LICENSE.txt").is_file()
    assert not list(destination.rglob("package.json"))
    assert not list(destination.rglob("*.py"))


def test_release_bundle_rejects_missing_and_unlisted_notice_files(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "release-licenses"
    materialize_release_license_bundle(PROJECT_ROOT, destination)
    notice = next((destination / "texts").glob("*.txt"))
    notice.unlink()
    with pytest.raises(LicenseAuditError, match="missing"):
        verify_materialized_bundle(destination)

    materialize_release_license_bundle(PROJECT_ROOT, destination)
    (destination / "unreviewed.txt").write_text("unreviewed\n", encoding="utf-8")
    with pytest.raises(LicenseAuditError, match="unlisted"):
        verify_materialized_bundle(destination)


def test_inventory_validation_fails_closed_for_unknown_license() -> None:
    inventory = json.loads(
        (PROJECT_ROOT / INVENTORY_RELATIVE).read_text(encoding="utf-8")
    )
    invalid = deepcopy(inventory)
    invalid["dependencies"]["npm"][0]["licenseExpression"] = ""

    with pytest.raises(LicenseAuditError, match="lacks name/version/license"):
        validate_inventory(invalid)
