"""Reproducible 10k-record local-search release benchmark."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import quantiles
from tempfile import TemporaryDirectory
from time import perf_counter

from backend.researchapp.content_store import ContentStore
from backend.researchapp.database import Database
from backend.researchapp.repository import Repository


def run_benchmark(record_count: int = 10_000, samples: int = 12) -> dict:
    with TemporaryDirectory(prefix="researchapp-search-benchmark-") as directory:
        root = Path(directory)
        repository = Repository(Database(root / "researchapp.sqlite3"), ContentStore(root / "content"))
        repository.initialize()
        timestamp = "2026-07-21T00:00:00.000Z"
        rows = [
            (
                f"benchmark-entry-{index}", None, None, "experiment", f"实验记录 {index}",
                json.dumps({"text": f"普通实验内容 {'稀有检索标记' if index == record_count - 1 else ''}"}, ensure_ascii=False),
                1, timestamp, timestamp, None,
            )
            for index in range(record_count)
        ]
        with repository.database.transaction() as connection:
            connection.executemany(
                """INSERT INTO entries(
                    id,legacy_id,workspace_id,kind,title,content_json,revision,created_at,updated_at,deleted_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                rows,
            )
        durations: list[float] = []
        result_count = 0
        for _ in range(samples + 2):
            started = perf_counter()
            results = repository.global_search("稀有检索标记")
            duration = (perf_counter() - started) * 1000
            durations.append(duration)
            result_count = len(results)
        measured = durations[2:]
        return {
            "records": record_count,
            "samples": len(measured),
            "p50_ms": round(quantiles(measured, n=100, method="inclusive")[49], 2),
            "p95_ms": round(quantiles(measured, n=100, method="inclusive")[94], 2),
            "max_ms": round(max(measured), 2),
            "results": result_count,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark ResearchApp local search with 10k records")
    parser.add_argument("--records", type=int, default=10_000)
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--limit-ms", type=float, default=300.0)
    arguments = parser.parse_args()
    if arguments.records < 1 or arguments.samples < 2 or arguments.limit_ms <= 0:
        parser.error("records, samples and limit-ms must be positive; samples must be at least 2")
    result = run_benchmark(arguments.records, arguments.samples)
    result["limit_ms"] = arguments.limit_ms
    result["status"] = "passed" if result["results"] > 0 and result["p95_ms"] < arguments.limit_ms else "failed"
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
