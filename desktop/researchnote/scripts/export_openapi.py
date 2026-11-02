"""Export the FastAPI contract without touching the user's runtime data."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.researchapp.app import create_app


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export the ResearchApp OpenAPI contract from an isolated data root."
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Destination JSON path (defaults to openapi/researchapp-v2.json).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    project_root = Path(__file__).resolve().parents[1]
    destination = (args.output or project_root / "openapi" / "researchapp-v2.json").resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="researchapp-openapi-") as data_dir:
        schema = create_app(data_dir=data_dir).openapi()
    destination.write_text(
        json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(destination)


if __name__ == "__main__":
    main()
