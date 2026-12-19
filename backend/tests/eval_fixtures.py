"""Shared helpers for eval tests: a small labelled dataset with distinct images."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from app.core import data, registry
from app.core.config import Settings
from app.core.schema import DEFAULT_CORD_SCHEMA


def fields(i: int) -> dict:
    return {
        "menu": [
            {"name": f"Item {i}", "count": "1", "price": f"{i},000"},
            {"name": f"Side {i}", "count": "2", "price": f"{i + 1},500"},
        ],
        "subtotal": f"{2 * i + 1},500",
        "tax": f"{i}00",
        "total": f"{2 * i + 2},000",
    }


def make_dataset(
    settings: Settings, tmp: Path, n_test: int = 6, n_train: int = 2, name: str = "receipts"
) -> str:
    """Create a dataset with labelled train and test rows; returns its id."""
    staged = tmp / f"staging-{name}"
    (staged / "images").mkdir(parents=True)
    rows = []
    for split, n in (("test", n_test), ("train", n_train)):
        for i in range(n):
            image = f"{split}{i}.png"
            buf = io.BytesIO()
            seed = (i + 1) * (7 if split == "test" else 13)
            Image.new("RGB", (8, 8), (seed % 256, (seed * 3) % 256, (seed * 5) % 256)).save(buf, "PNG")
            (staged / "images" / image).write_bytes(buf.getvalue())
            rows.append(data.PendingRow(image=image, fields=fields(i), split=split, has_label=True))
    result = data.save_dataset(
        settings, name=name, source="import", template=dict(DEFAULT_CORD_SCHEMA), staged_dir=staged, rows=rows
    )
    return result.dataset_id


def add_finished_run(settings: Settings, dataset_id: str, run_id: str = "run1") -> str:
    registry.connect(settings).execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, created_at)"
        " VALUES (?, ?, 'qwen2-vl-2b-4bit', 'done', '2026-12-19')",
        (run_id, dataset_id),
    )
    return f"run:{run_id}"
