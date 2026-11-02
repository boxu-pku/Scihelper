from __future__ import annotations

from pathlib import Path
import tomllib
from zipfile import ZipFile

import pytest

from scripts.release_licenses import materialize_release_license_bundle
from scripts.verify_release_wheel import verify_wheel


PROJECT_ROOT = Path(__file__).resolve().parents[2]
REQUIRED_MEMBERS = {
    "backend/researchapp/_frontend/index.html": "<main>ResearchApp</main>",
    "backend/researchapp/_frontend/assets/app.js": "export {};",
    "backend/researchapp/_frontend/assets/app.css": ":root {}",
    "backend/researchapp/_frontend/assets/noto-serif-sc-chinese-simplified-400-normal-a.woff2": "font400",
    "backend/researchapp/_frontend/assets/noto-serif-sc-chinese-simplified-700-normal-b.woff2": "font700",
    "backend/researchapp/_frontend/licenses/Noto-Serif-SC-OFL-1.1.txt": "SIL OPEN FONT LICENSE 1.1",
    "backend/researchapp/migrations/env.py": "pass",
    "backend/researchapp/migrations/v6_baseline.py": "SCHEMA_VERSION_V6 = 6",
    "backend/researchapp/migrations/v7_asset_versions.py": "SCHEMA_VERSION_V7 = 7",
    "backend/researchapp/migrations/v8_asset_versions.py": "SCHEMA_VERSION_V8 = 8",
    "backend/researchapp/migrations/v9_workspace_assets.py": "SCHEMA_VERSION_V9 = 9",
    "backend/researchapp/migrations/versions/20260722_01_legacy_v6_baseline.py": (
        "revision = '20260722_01'"
    ),
    "backend/researchapp/migrations/versions/20260722_02_learning_asset_versions.py": (
        "revision = '20260722_02'"
    ),
    "backend/researchapp/migrations/versions/20260731_01_entry_book_page_versions.py": (
        "revision = '20260731_01'"
    ),
    "backend/researchapp/migrations/versions/20260731_02_workspace_asset_links.py": (
        "revision = '20260731_02'"
    ),
    "researchapp_workbench-2.0.0a1.dist-info/entry_points.txt": "",
    "researchapp_workbench-2.0.0a1.dist-info/METADATA": """Metadata-Version: 2.4
Name: researchapp-workbench
Version: 2.0.0a1
Requires-Dist: SQLAlchemy>=2.0.36,<2.1
Requires-Dist: alembic>=1.14,<2
Requires-Dist: pydantic>=2.7,<3
Requires-Dist: keyring>=25,<26
Requires-Dist: fastapi>=0.115,<1
Requires-Dist: uvicorn[standard]>=0.30,<1
Requires-Dist: httpx>=0.27,<1
Requires-Dist: pypdf>=5,<7
Requires-Dist: llama-index-core==0.14.23
""",
}


def _write_wheel(path: Path, extra: dict[str, str] | None = None) -> None:
    license_bundle = path.parent / "release-licenses"
    materialize_release_license_bundle(PROJECT_ROOT, license_bundle)
    with ZipFile(path, "w") as archive:
        for name, content in {**REQUIRED_MEMBERS, **(extra or {})}.items():
            archive.writestr(name, content)
        for license_file in license_bundle.rglob("*"):
            if license_file.is_file():
                relative = license_file.relative_to(license_bundle).as_posix()
                archive.write(
                    license_file,
                    f"backend/researchapp/_licenses/{relative}",
                )


def test_release_wheel_contains_verified_dependency_license_bundle(
    tmp_path: Path,
) -> None:
    wheel = tmp_path / "researchapp_workbench-2.0.0a1-py3-none-any.whl"
    _write_wheel(wheel)

    result = verify_wheel(wheel)

    assert result["status"] == "verified"
    assert result["licenses"]["dependencies"] >= 500
    assert result["licenses"]["licenseTexts"] >= 250


def test_plain_wheel_install_declares_the_complete_server_runtime() -> None:
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    runtime = project["project"]["dependencies"]
    assert "fastapi>=0.115,<1" in runtime
    assert "uvicorn[standard]>=0.30,<1" in runtime
    assert "httpx>=0.27,<1" in runtime
    assert "pypdf>=5,<7" in runtime
    assert "llama-index-core==0.14.23" in runtime


def test_release_wheel_rejects_corrupt_dependency_license_text(
    tmp_path: Path,
) -> None:
    wheel = tmp_path / "researchapp_workbench-2.0.0a1-py3-none-any.whl"
    license_bundle = tmp_path / "release-licenses"
    materialize_release_license_bundle(PROJECT_ROOT, license_bundle)
    text = next((license_bundle / "texts").glob("*.txt"))
    text.write_text("corrupt\n", encoding="utf-8")
    with ZipFile(wheel, "w") as archive:
        for name, content in REQUIRED_MEMBERS.items():
            archive.writestr(name, content)
        for license_file in license_bundle.rglob("*"):
            if license_file.is_file():
                archive.write(
                    license_file,
                    "backend/researchapp/_licenses/"
                    + license_file.relative_to(license_bundle).as_posix(),
                )

    with pytest.raises(ValueError, match="hash mismatch"):
        verify_wheel(wheel)


def test_release_wheel_rejects_optional_only_server_runtime(
    tmp_path: Path,
) -> None:
    wheel = tmp_path / "researchapp_workbench-2.0.0a1-py3-none-any.whl"
    metadata = REQUIRED_MEMBERS[
        "researchapp_workbench-2.0.0a1.dist-info/METADATA"
    ].replace(
        "Requires-Dist: fastapi>=0.115,<1",
        'Requires-Dist: fastapi>=0.115,<1; extra == "server"',
    )
    _write_wheel(
        wheel,
        {"researchapp_workbench-2.0.0a1.dist-info/METADATA": metadata},
    )

    with pytest.raises(ValueError, match="optional-only fastapi"):
        verify_wheel(wheel)


@pytest.mark.parametrize(
    "member",
    (
        "backend/vendor/deeptutor_upstream/deeptutor/app.py",
        "backend/vendor/deeptutor_upstream/deeptutor_cli/main.py",
        "backend/researchapp/_frontend/.env.production",
        "backend/researchapp/_frontend/user.sqlite3",
        "backend/researchapp/_frontend/provider-secrets.json",
        "backend/researchapp/_frontend/vector-indexes/vector_store.json",
    ),
)
def test_release_wheel_rejects_source_user_state_secrets_and_indexes(
    tmp_path: Path,
    member: str,
) -> None:
    wheel = tmp_path / "researchapp_workbench-2.0.0a1-py3-none-any.whl"
    _write_wheel(wheel, {member: "pass"})

    with pytest.raises(ValueError, match="forbidden files"):
        verify_wheel(wheel)
