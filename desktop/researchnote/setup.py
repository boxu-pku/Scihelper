"""Build release wheels with the ignored Vite bundle embedded.

The generated ``dist`` tree remains outside Git.  During a release-wheel build
it is copied only into setuptools' temporary build directory, where the normal
wheel command collects it as package data.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from setuptools import setup
from setuptools.command.build_py import build_py


ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.release_licenses import INVENTORY_RELATIVE, verify_materialized_bundle


class BuildPyWithFrontend(build_py):
    def run(self) -> None:
        source = self._frontend_source()
        # setuptools reuses ``build/lib`` between invocations.  Clear only this
        # generated package subtree so files excluded in a newer release cannot
        # leak into the wheel from an older build configuration.
        shutil.rmtree(Path(self.build_lib) / "backend", ignore_errors=True)
        super().run()
        target = Path(self.build_lib) / "backend" / "researchapp" / "_frontend"
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(source, target)
        license_source_value = os.environ.get("RESEARCHAPP_LICENSE_BUNDLE")
        license_source = (
            Path(license_source_value).expanduser().resolve()
            if license_source_value
            else ROOT / "build" / "release-licenses"
        )
        expected_inventory = json.loads(
            (ROOT / INVENTORY_RELATIVE).read_text(encoding="utf-8")
        )
        verify_materialized_bundle(
            license_source,
            expected_inventory=expected_inventory,
        )
        license_target = Path(self.build_lib) / "backend" / "researchapp" / "_licenses"
        shutil.rmtree(license_target, ignore_errors=True)
        shutil.copytree(license_source, license_target)

    def _frontend_source(self) -> Path:
        source_override = os.environ.get("RESEARCHAPP_FRONTEND_DIST")
        source = Path(source_override).expanduser().resolve() if source_override else ROOT / "dist"
        skip_build = os.environ.get("RESEARCHAPP_SKIP_FRONTEND_BUILD") == "1"
        if not source_override and not skip_build:
            try:
                subprocess.run(["npm", "run", "build"], cwd=ROOT, check=True)
            except FileNotFoundError as error:
                raise RuntimeError("npm is required to build a ResearchApp release wheel") from error
        if not (source / "index.html").is_file():
            raise RuntimeError(
                f"frontend bundle not found at {source}; run npm ci && npm run build, "
                "or set RESEARCHAPP_FRONTEND_DIST"
            )
        return source


setup(cmdclass={"build_py": BuildPyWithFrontend})
