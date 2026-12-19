# ADR-0001: SQLite registry plus filesystem for artefacts

Status: accepted
Date: 2026-12-19 · Change: sdlc/changes/2026-12-19-ocr-studio

## Context
The app needs to store datasets, rows (labels, split, verification, Claude metadata), runs, evals and jobs, plus
large binary artefacts: images, adapters, reports. It is single-user and local, it is started with
`python run.py`, and its tests must run on Linux CI with no services. The brief fixes "local filesystem plus
SQLite".

## Options considered
1. **SQLite (stdlib `sqlite3`) for metadata, files on disk for blobs.** No server and no dependency. Queries
   cover the review queue, filters and % verified. WAL mode handles one writer with many readers. Writes are
   serialised, which is fine at this volume.
2. **JSON/JSONL files only.** Simplest to inspect. But filtering, partial updates (verifying one row) and
   concurrent writers from job threads need hand-written locking and full rewrites, and there are no indexes.
3. **Postgres or another server database.** Strong concurrency, but it adds an install step and a running
   service. That contradicts one-command local-first and is far beyond the volume (thousands of rows).
4. **An ORM (SQLAlchemy/SQLModel) over SQLite.** Nicer models, but it adds a dependency and a migration story
   for 5 tables. NFR-8 asks for no premature abstraction.

## Decision
Option 1. `core/registry.py` wraps stdlib `sqlite3`:
- WAL mode, `busy_timeout`, and one connection per thread
- Hand-written SQL, with Pydantic models at the API edge
- `CREATE TABLE IF NOT EXISTS` at startup

Images, adapters and reports live under `data/`, and the registry stores only relative paths. The server
process is the only writer to SQLite. The training subprocess communicates through files and stdout (ADR-0002).

## Consequences
- Zero setup, and trivially reset by deleting `data/`. Tests use a temporary `data_root`.
- Schema changes need care: there is no migration tool. A breaking change means adding a version table and
  small migration functions.
- Writers serialise. Autolabel commits row by row in short transactions to keep lock times tiny.
- Split immutability for `test` is enforced in the registry functions (no update path touches `split`).

## Revisit when
- More than one user or process needs to write at once, or a remote deployment is wanted.
- Row counts reach the hundreds of thousands, or the schema starts changing often (then adopt a migration tool).
