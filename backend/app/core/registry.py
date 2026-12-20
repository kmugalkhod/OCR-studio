"""SQLite registry: WAL mode, one connection per thread, tables and folders created on first connect.

The split of a row is written once, at insert. No helper here updates `rows.split`, and a trigger aborts any
UPDATE that tries to change it (ADR-0001).
"""

from __future__ import annotations

import hashlib
import sqlite3
import threading
from pathlib import Path

from app.core.config import Settings, get_settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    schema_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    hash TEXT,
    source TEXT
);
CREATE TABLE IF NOT EXISTS rows (
    id TEXT PRIMARY KEY,
    dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    image_path TEXT NOT NULL,
    split TEXT NOT NULL CHECK (split IN ('train', 'val', 'test')),
    fields_json TEXT,
    status TEXT NOT NULL CHECK (status IN ('labeled', 'unlabeled', 'invalid')),
    error TEXT,
    source TEXT CHECK (source IN ('human', 'claude', 'import')),
    verified INTEGER NOT NULL DEFAULT 0,
    low_confidence_json TEXT,
    claude_fields_json TEXT,
    model TEXT,
    tokens INTEGER,
    cost REAL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    dataset_id TEXT NOT NULL REFERENCES datasets(id),
    base_model TEXT NOT NULL,
    status TEXT NOT NULL,
    config_json TEXT,
    metrics_json TEXT,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS evals (
    id TEXT PRIMARY KEY,
    dataset_id TEXT NOT NULL REFERENCES datasets(id),
    model_ids TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    metrics_path TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    ref_id TEXT,
    status TEXT NOT NULL,
    progress_json TEXT,
    created_at TEXT NOT NULL,
    last_seq INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_rows_dataset_split ON rows(dataset_id, split);
CREATE INDEX IF NOT EXISTS idx_rows_dataset_verified ON rows(dataset_id, verified);
CREATE INDEX IF NOT EXISTS idx_rows_dataset_status ON rows(dataset_id, status);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE TRIGGER IF NOT EXISTS rows_split_is_immutable
BEFORE UPDATE OF split ON rows
WHEN OLD.split IS NOT NEW.split
BEGIN
    SELECT RAISE(ABORT, 'rows.split is written once at insert and cannot change');
END;
"""

TABLES = ("datasets", "rows", "runs", "evals", "jobs")

# Columns added after the first release: (table, column, definition). Added on connect when missing.
MIGRATIONS = (("jobs", "last_seq", "INTEGER NOT NULL DEFAULT 0"),)

_local = threading.local()
_init_lock = threading.Lock()
_initialised: set[Path] = set()


def _ensure_layout(settings: Settings) -> None:
    p = settings.paths
    for folder in (p.data_root, p.datasets, p.runs, p.reports, p.registry.parent):
        Path(folder).mkdir(parents=True, exist_ok=True)


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns that older registries lack (SQLite has no ADD COLUMN IF NOT EXISTS)."""
    for table, column, definition in MIGRATIONS:
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _open(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=30, isolation_level=None, check_same_thread=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def connect(settings: Settings | None = None) -> sqlite3.Connection:
    """Return this thread's connection to the registry, creating folders, tables and indexes on first use.

    Connections run in autocommit mode; wrap multi-statement writes in `with conn:` style transactions
    (`BEGIN`/`COMMIT`) and keep them short.
    """
    settings = settings or get_settings()
    db_path = Path(settings.paths.registry).resolve()
    conns: dict[Path, sqlite3.Connection] = getattr(_local, "conns", None) or {}
    _local.conns = conns
    conn = conns.get(db_path)
    if conn is not None:
        return conn
    with _init_lock:
        if db_path not in _initialised or not db_path.exists():
            _ensure_layout(settings)
            conn = _open(db_path)
            conn.executescript(SCHEMA)
            _migrate(conn)
            _initialised.add(db_path)
    if conn is None:
        conn = _open(db_path)
    conns[db_path] = conn
    return conn


def close_thread_connections() -> None:
    """Close every connection opened by the calling thread."""
    conns: dict[Path, sqlite3.Connection] = getattr(_local, "conns", None) or {}
    for conn in conns.values():
        conn.close()
    conns.clear()


def dataset_hash(dataset_id: str, conn: sqlite3.Connection | None = None) -> str:
    """sha256 over the dataset's sorted row ids and their labels (NFR-2)."""
    conn = conn or connect()
    rows = conn.execute(
        "SELECT id, fields_json FROM rows WHERE dataset_id = ? ORDER BY id", (dataset_id,)
    ).fetchall()
    digest = hashlib.sha256()
    for row in rows:
        digest.update(row["id"].encode("utf-8"))
        digest.update(b"\x1f")
        digest.update((row["fields_json"] or "").encode("utf-8"))
        digest.update(b"\x1e")
    return digest.hexdigest()
