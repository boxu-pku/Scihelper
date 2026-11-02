"""Locate the built workbench UI in a source checkout or installed wheel."""

from __future__ import annotations

from pathlib import Path


def resolve_frontend_dist(explicit: str | Path | None = None) -> Path:
    """Return a frontend bundle containing ``index.html``.

    Release wheels carry the Vite output next to this module.  A source checkout
    continues to use the ignored top-level ``dist`` directory so generated
    assets never need to be committed merely to make the launcher work.
    """

    if explicit is not None:
        candidate = Path(explicit).expanduser().resolve()
        if (candidate / "index.html").is_file():
            return candidate
        raise FileNotFoundError(f"built frontend not found: {candidate / 'index.html'}")

    module_dir = Path(__file__).resolve().parent
    candidates = (
        module_dir / "_frontend",
        module_dir.parents[1] / "dist",
    )
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate
    searched = ", ".join(str(path / "index.html") for path in candidates)
    raise FileNotFoundError(
        f"built frontend not found (searched {searched}); "
        "run npm run build in a source checkout or install a release wheel"
    )
