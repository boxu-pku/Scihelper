from __future__ import annotations

from pathlib import Path

import pytest

from backend.researchapp.content_store import ContentStore
from backend.researchapp.database import Database
from backend.researchapp.repository import Repository


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    value = Repository(Database(tmp_path / "researchapp.sqlite3"), ContentStore(tmp_path / "content"))
    value.initialize()
    return value

