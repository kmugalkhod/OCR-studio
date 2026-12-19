"""CORD-v2 sample import (FR-16): local parquet (pyarrow), flattened to the default CORD schema.

Official splits are kept (train / validation / test files). When the local folder is missing, the parquet
files are downloaded from Hugging Face first. Importing again returns the existing `cord` dataset.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core import data, registry
from app.core.config import Settings
from app.core.schema import DEFAULT_CORD_SCHEMA

CORD_SOURCE = "cord"
CORD_NAME = "CORD-v2 sample"
FILE_SPLITS = {"train": "train", "validation": "val", "valid": "val", "val": "val", "test": "test"}
_lock = threading.Lock()


class SampleError(RuntimeError):
    """The sample cannot be loaded (files missing and download failed). Maps to HTTP 502."""


@dataclass
class SampleResult:
    """The CORD dataset id, whether this call created it, and the import report."""

    dataset_id: str
    created: bool
    report: dict[str, Any]


def _scalar(value: Any) -> Any:
    """A CORD leaf: lists (repeated boxes) collapse to their first non-null scalar; objects become null."""
    if isinstance(value, list):
        return next((_scalar(v) for v in value if _scalar(v) is not None), None)
    if isinstance(value, dict):
        return None
    return value


def _first_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return next((v for v in value if isinstance(v, dict)), {})
    return {}


def flatten_cord(gt_parse: Any) -> dict[str, Any]:
    """Flatten CORD `gt_parse` to `{menu: [{name, count, price}], subtotal, tax, total}`.

    A dict-valued `menu` is treated as a one-item list; missing values become null.
    """
    gt = gt_parse if isinstance(gt_parse, dict) else {}
    menu = gt.get("menu")
    items = [menu] if isinstance(menu, dict) else menu if isinstance(menu, list) else []
    sub_total = _first_dict(gt.get("sub_total"))
    total = _first_dict(gt.get("total"))
    return {
        "menu": [
            {
                "name": _scalar(item.get("nm")),
                "count": _scalar(item.get("cnt")),
                "price": _scalar(item.get("price")),
            }
            for item in items
            if isinstance(item, dict)
        ],
        "subtotal": _scalar(sub_total.get("subtotal_price")),
        "tax": _scalar(sub_total.get("tax_price")),
        "total": _scalar(total.get("total_price")),
    }


def split_quota(limit: int | None) -> dict[str, int | None]:
    """Rows to take per split: everything, or `limit` shared 80/10/10 (at least one test and val row)."""
    if limit is None:
        return {"train": None, "val": None, "test": None}
    test = min(limit, max(1, data.round_half_up(limit * 0.1)))
    val = min(limit - test, max(1, data.round_half_up(limit * 0.1)))
    return {"train": limit - test - val, "val": val, "test": test}


def parquet_files(folder: Path) -> dict[str, list[Path]]:
    """Parquet files per split, from names like `train-00000-of-00004-….parquet`."""
    out: dict[str, list[Path]] = {"train": [], "val": [], "test": []}
    for path in sorted(folder.glob("*.parquet")):
        split = FILE_SPLITS.get(path.name.split("-")[0].lower())
        if split:
            out[split].append(path)
    return out


def ensure_local(settings: Settings) -> Path:
    """Return the local CORD folder, downloading the parquet files from Hugging Face when it is missing."""
    folder = Path(settings.paths.cord_local)
    if folder.is_dir() and any(folder.glob("*.parquet")):
        return folder
    try:
        from huggingface_hub import snapshot_download

        with tempfile.TemporaryDirectory(prefix="cord-") as tmp:
            snapshot_download(
                repo_id=settings.paths.cord_hf_repo,
                repo_type="dataset",
                local_dir=tmp,
                allow_patterns=["data/*.parquet"],
            )
            files = sorted(Path(tmp).rglob("*.parquet"))
            if not files:
                raise SampleError("The Hugging Face download contained no parquet files")
            folder.mkdir(parents=True, exist_ok=True)
            for f in files:
                shutil.copy2(f, folder / f.name)
    except SampleError:
        raise
    except Exception as exc:  # noqa: BLE001 - network, auth and hub errors all mean "not available"
        raise SampleError(
            f"CORD-v2 is not at {folder} and the download from {settings.paths.cord_hf_repo} failed: {exc}"
        ) from exc
    return folder


def _image_suffix(image: dict[str, Any], blob: bytes) -> str:
    name = str(image.get("path") or "")
    suffix = Path(name).suffix.lower()
    if suffix in data.IMAGE_SUFFIXES:
        return suffix
    return ".jpg" if blob[:2] == b"\xff\xd8" else ".png"


def existing_cord(settings: Settings) -> str | None:
    """Id of the existing CORD dataset, if any."""
    row = (
        registry.connect(settings)
        .execute("SELECT id FROM datasets WHERE source = ? ORDER BY created_at LIMIT 1", (CORD_SOURCE,))
        .fetchone()
    )
    return row["id"] if row else None


def import_cord(settings: Settings, limit: int | None = None) -> SampleResult:
    """Import the CORD sample (or return the existing one). `limit` caps the total number of rows."""
    import pyarrow.parquet as pq

    with _lock:
        found = existing_cord(settings)
        if found:
            conn = registry.connect(settings)
            report = data.read_report(settings, found) or data.build_report(conn, found)
            return SampleResult(dataset_id=found, created=False, report=report)

        files = parquet_files(ensure_local(settings))
        if not any(files.values()):
            raise SampleError(f"No CORD parquet files found in {settings.paths.cord_local}")
        quota = split_quota(limit)
        staged = Path(settings.paths.datasets) / f".staging-{uuid.uuid4().hex}"
        images_dir = staged / "images"
        images_dir.mkdir(parents=True)
        rows: list[data.PendingRow] = []
        try:
            for split, paths in files.items():
                want = quota[split]
                taken = 0
                for path in paths:
                    if want is not None and taken >= want:
                        break
                    for batch in pq.ParquetFile(path).iter_batches(
                        batch_size=32, columns=["image", "ground_truth"]
                    ):
                        for record in batch.to_pylist():
                            if want is not None and taken >= want:
                                break
                            taken += 1
                            rows.append(_row(record, split, taken, images_dir))
                        if want is not None and taken >= want:
                            break
            result = data.save_dataset(
                settings,
                name=CORD_NAME,
                source=CORD_SOURCE,
                template=dict(DEFAULT_CORD_SCHEMA),
                staged_dir=staged,
                rows=rows,
            )
        finally:
            shutil.rmtree(staged, ignore_errors=True)
        return SampleResult(dataset_id=result.dataset_id, created=True, report=result.report)


def _row(record: dict[str, Any], split: str, index: int, images_dir: Path) -> data.PendingRow:
    image = record.get("image") or {}
    blob = image.get("bytes") if isinstance(image, dict) else image
    name = f"{split}_{index:04d}"
    try:
        gt = json.loads(record.get("ground_truth") or "{}")
        fields = flatten_cord(gt.get("gt_parse"))
        error = None
    except (ValueError, AttributeError) as exc:
        fields, error = None, f"ground_truth is not valid JSON: {exc}"
    if not blob:
        return data.PendingRow(
            image=f"{name}.png", fields=fields, split=split, image_exists=False, has_label=True
        )
    filename = f"{name}{_image_suffix(image if isinstance(image, dict) else {}, blob)}"
    (images_dir / filename).write_bytes(blob)
    return data.PendingRow(image=filename, fields=fields, split=split, has_label=True, error=error)
