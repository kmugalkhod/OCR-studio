"""Training inputs for a run folder (FR-43, FR-44, ADR-0006).

Builds data/train.jsonl and data/val.jsonl in the chat format with the shared prompt template from the
valid, labelled train and val rows (unverified Claude labels are allowed), and writes config.json. Test
rows are never read: the query selects only train and val, and every row is asserted again before writing.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from app.core import registry
from app.core.config import Settings
from app.core.prompting import PROMPT_VERSION, build_training_example, template_hash

TRAINING_SPLITS = ("train", "val")


class TestRowLeakError(AssertionError):
    """A test-split row reached the training-data builder. This must never happen."""

    __test__ = False  # not a pytest test class


def training_rows(conn: sqlite3.Connection, dataset_id: str) -> list[sqlite3.Row]:
    """Valid labelled rows of the train and val splits, in a stable order. Never selects test rows."""
    return conn.execute(
        "SELECT id, image_path, split, fields_json FROM rows"
        " WHERE dataset_id = ? AND split IN ('train', 'val') AND status = 'labeled'"
        " AND fields_json IS NOT NULL"
        " ORDER BY split, id",
        (dataset_id,),
    ).fetchall()


def write_training_files(
    settings: Settings,
    dataset_id: str,
    schema: dict[str, Any],
    rows: Iterable[Mapping[str, Any]],
    run_dir: Path,
) -> dict[str, int]:
    """Render rows into data/train.jsonl and data/val.jsonl. Raises TestRowLeakError on any test row."""
    data_dir = run_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    images = Path(settings.paths.datasets) / dataset_id
    lines: dict[str, list[str]] = {split: [] for split in TRAINING_SPLITS}
    for row in rows:
        split = row["split"]
        if split not in TRAINING_SPLITS:
            raise TestRowLeakError(f"Row {row['id']} is in the {split!r} split; it must never be trained on")
        image = Path(row["image_path"])
        image = image if image.is_absolute() else images / image
        example = build_training_example(schema, image, json.loads(row["fields_json"]))
        lines[split].append(json.dumps(example, ensure_ascii=False))
    for split, records in lines.items():
        (data_dir / f"{split}.jsonl").write_text("".join(f"{r}\n" for r in records), encoding="utf-8")
    return {split: len(records) for split, records in lines.items()}


def prepare_run_dir(settings: Settings, run_id: str, run_dir: Path) -> dict[str, Any]:
    """Write the run's training data and config.json from its registry row; returns the config."""
    conn = registry.connect(settings)
    run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        raise KeyError(f"Run {run_id} not found")
    dataset = conn.execute("SELECT schema_json FROM datasets WHERE id = ?", (run["dataset_id"],)).fetchone()
    if dataset is None:
        raise KeyError(f"Dataset {run['dataset_id']} not found")
    schema = json.loads(dataset["schema_json"])
    rows = training_rows(conn, run["dataset_id"])
    counts = write_training_files(settings, run["dataset_id"], schema, rows, run_dir)
    if not counts["train"]:
        raise ValueError("The train split has no valid labelled rows")
    stored = json.loads(run["config_json"] or "{}")
    entry = settings.model_by_id(run["base_model"])
    config = {
        **stored,
        "run_id": run_id,
        "dataset_id": run["dataset_id"],
        "base_model": run["base_model"],
        "hf_repo": entry.hf_repo if entry else None,
        "seed": settings.seed,
        "dataset_hash": registry.dataset_hash(run["dataset_id"], conn),
        "prompt_version": PROMPT_VERSION,
        "template_hash": template_hash(),
        "schema": schema,
        "rows": counts,
        "backend": settings.training.backend,
        "mock": {
            "steps": settings.mock.steps,
            "step_delay_ms": settings.mock.step_delay_ms,
            **stored.get("mock", {}),
        },
    }
    (run_dir / "config.json").write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    return config
