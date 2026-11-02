"""Local-first ResearchApp v2 service.

The HTTP dependency is imported lazily so repository, migration and backup
commands remain usable in a minimal Python installation.
"""

from pathlib import Path
from typing import Any

__version__ = "2.0.0a1"


def create_app(*, data_dir: str | Path | None = None, repository: Any = None):
    from .app import create_app as factory

    return factory(data_dir=data_dir, repository=repository)


__all__ = ["create_app"]
