# Third-party software

This file is the curated release guide. The exhaustive, machine-verifiable
inventory is `packaging/licenses/DEPENDENCY_LICENSES.json`. It records the
exact installed versions, license expressions, upstream notice hashes,
`package-lock.json` integrity values, Python release scopes and the hashes of
all license texts.

The release audit reads npm lockfile v3 and the exact Python environment
selected by `pyproject.toml` plus `packaging/macos/requirements.txt`. An
unknown license, missing notice, unreviewed fallback or stale version causes
the build to fail. The few packages whose published archive omits a notice
have exact-version decisions in
`packaging/licenses/license-overrides.json`; an upgrade invalidates those
decisions.

Full license texts are not copied into Git. Before packaging,
`scripts/release_licenses.py` reads them from the installed distributions,
normalizes text encoding, deduplicates identical notices by SHA-256, and
creates `build/release-licenses/`. The wheel and macOS application carry that
directory as `backend/researchapp/_licenses/`, including:

- `DEPENDENCY_LICENSES.json`
- `THIRD_PARTY.md`
- `texts/<sha256>.txt`
- `deeptutor/LICENSE` and `deeptutor/UPSTREAM.json`
- `noto-serif-sc/OFL-1.1.txt`

The npm section conservatively covers every installed non-development package
record in the locked production tree. This includes build inputs that may be
removed by Vite as well as code retained in the compiled frontend. The Python
section separates the default wheel/runtime closure and macOS packaging
tools. Native packaging verifies the complete bundle before
signing; wheel verification checks every embedded file against the tracked
inventory.

## Noto Serif SC

ResearchApp self-hosts the Simplified Chinese subsets of Noto Serif SC weights
400 and 700 through `@fontsource/noto-serif-sc` 5.2.8. The font software is
Copyright Google Inc. and is distributed under the SIL Open Font License 1.1.
The full license is distributed with source and packaged
applications at `public/licenses/Noto-Serif-SC-OFL-1.1.txt`.

## Selected Python runtime notes

- SQLAlchemy 2 (`>=2.0.36,<2.1`), MIT License: owns SQLite connection
  creation, lifecycle and schema inspection.
- Alembic (`>=1.14,<2`), MIT License: owns revision discovery, current/head
  tracking and upgrades.
- Mako, MIT License: installed transitively by Alembic for its standard
  migration runtime; ResearchApp does not use it to render user content.

The release wheel declares the complete local service runtime, including
FastAPI, Uvicorn, HTTPX, pypdf and the pinned LlamaIndex Core version. A plain
wheel installation can therefore run `researchapp start`; the historical
`server` and `retrieval` extras remain empty compatibility aliases. Native
builds freeze these libraries into the application bundle and carry the
ResearchApp migration tree as sourceless bytecode.

The native application also embeds the Python interpreter. The generated
bundle includes the CPython license and the distributor terms from the exact
Python release environment. The current audited environment is Miniconda
Python 3.13 on Apple Silicon, so its redistribution terms are recorded as
`LicenseRef-Miniconda-EULA`.

PyInstaller is used only for the native application. Its bootloader and
runtime support are covered by GPL version 2 or later with the upstream
special exception that permits distribution of non-free programs. The
complete PyInstaller notice and notices from its collected Python dependency
closure are included in the generated bundle.

## DeepTutor

- Project: [HKUDS/DeepTutor](https://github.com/HKUDS/DeepTutor)
- Upstream version: `v1.5.2`
- Pinned commit: `b728354863540466f5410bec3530eb55a9fe0edc`
- License: Apache License 2.0
- Source distribution: manifest-locked, on-demand materialization into the
  Git-ignored `backend/vendor/deeptutor_upstream/deeptutor/` and
  `backend/vendor/deeptutor_upstream/deeptutor_cli/` paths.
- Materialization: `./scripts/materialize-deeptutor.sh` verifies the full commit
  and the pinned Git tree IDs before extraction.
- Local modifications: none; ResearchApp integrations live outside the
  materialized source tree.
- Verification: a byte-for-byte comparison against the pinned checkout passed
  on 2026-07-21 before the source trees were removed from version tracking;
  LICENSE SHA-256 is
  `cd2f54e1e5066644023203dcbd956776a9f4ef6eb8b6225afe1ffa2d380fede4`.

The upstream license text is preserved at
`backend/vendor/deeptutor_upstream/LICENSE`. DeepTutor names and marks belong
to their respective owners; ResearchApp does not reuse its visual identity.

### Patch ledger

| Patch | Vendored file | Reason | Upstream reference | Validation |
|---|---|---|---|---|
| None | — | ResearchApp currently integrates through `backend/researchapp/` adapters | — | Commit and tree IDs pinned |

Any future materialized-source change must add a row here and an entry to
`backend/vendor/deeptutor_upstream/UPSTREAM.json` before release. Materialized
source is an audit/development input, not part of the ResearchApp runtime or
release package unless a reviewed adapter explicitly requires it.
