"""Dataset import: safe zip extraction, PDF pages to PNG, seeded splits, validation report (FR-10..15, FR-56).

Every import goes through `save_dataset`, which validates labels, assigns the split of each row once
(ADR-0001: the split never changes after insert), writes the rows, the report and the dataset hash.
"""

from __future__ import annotations

import json
import math
import random
import re
import shutil
import sqlite3
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from app.core import registry
from app.core.config import Settings
from app.core.schema import DEFAULT_CORD_SCHEMA, CompiledSchema, compile_schema, infer_template

SPLITS = ("train", "val", "test")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}
SUPPORTED_SUFFIXES = IMAGE_SUFFIXES | {".pdf"}
SPLIT_ALIASES = {
    "train": "train",
    "val": "val",
    "valid": "val",
    "validation": "val",
    "dev": "val",
    "test": "test",
}
MISSING_IMAGE = "image not found in images/"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class DatasetImportError(ValueError):
    """The upload cannot be imported; the message says what was expected. Maps to HTTP 400 (or 413)."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class PendingRow:
    """A row before it is saved: image path relative to the staged images/ folder (None when missing)."""

    image: str
    fields: Any = None
    split: str | None = None
    line: int | None = None
    image_exists: bool = True
    error: str | None = None
    has_label: bool = False


@dataclass
class ImportResult:
    """What an import returns: the dataset id and the validation report."""

    dataset_id: str
    report: dict[str, Any] = field(default_factory=dict)


def valid_id(value: str) -> bool:
    """True for ids that are safe to use in paths and queries (letters, digits, '_' and '-')."""
    return bool(_ID_RE.match(value or ""))


def now_iso() -> str:
    """Current UTC time as ISO 8601."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def dataset_dir(settings: Settings, dataset_id: str) -> Path:
    """Folder holding a dataset's images and report."""
    return Path(settings.paths.datasets) / dataset_id


# --------------------------------------------------------------------------------------------- splits


def normalise_split(value: Any) -> str | None:
    """Map split names such as 'validation' to train/val/test; None when absent or unknown."""
    if not isinstance(value, str):
        return None
    return SPLIT_ALIASES.get(value.strip().lower())


def images_only_test_size(n: int) -> int:
    """FR-56: clamp(round(10% of N), 50, 100), or all N when N < 50."""
    if n < 50:
        return n
    return max(50, min(100, round_half_up(n * 0.1)))


def round_half_up(x: float) -> int:
    """Round .5 up (Python's round() rounds half to even)."""
    return int(math.floor(x + 0.5))


def assign_splits(keys: list[str], seed: int, images_only: bool = False) -> dict[str, str]:
    """Deterministically assign train/val/test to keys: 80/10/10, or the FR-56 pick for images-only data."""
    ordered = sorted(keys)
    random.Random(seed).shuffle(ordered)
    n = len(ordered)
    if images_only:
        n_test = images_only_test_size(n)
        rest = n - n_test
        n_val = round_half_up(rest * 0.1)
    else:
        n_test = round_half_up(n * 0.1)
        n_val = round_half_up(n * 0.1)
    out: dict[str, str] = {}
    for i, key in enumerate(ordered):
        out[key] = "test" if i < n_test else "val" if i < n_test + n_val else "train"
    return out


# --------------------------------------------------------------------------------------------- save


def save_dataset(
    settings: Settings,
    *,
    name: str,
    source: str,
    template: dict[str, Any],
    staged_dir: Path,
    rows: list[PendingRow],
    images_only: bool = False,
    conn: sqlite3.Connection | None = None,
    extra_invalid: list[dict[str, Any]] | None = None,
) -> ImportResult:
    """Validate rows, assign missing splits, insert everything and move `staged_dir` to the dataset folder.

    `staged_dir` must contain `images/` with every existing row image. Invalid rows are saved with status
    `invalid` and listed in the report; they never block the save.
    """
    conn = conn or registry.connect(settings)
    compiled = compile_schema(template)
    dataset_id = uuid.uuid4().hex[:12]

    missing = [r for r in rows if r.split is None]
    assigned = assign_splits([r.image for r in missing], settings.seed, images_only=images_only)
    for r in missing:
        r.split = assigned[r.image]

    invalid: list[dict[str, Any]] = list(extra_invalid or [])
    records = []
    for r in rows:
        status, error = _row_status(r, compiled)
        if status == "invalid":
            invalid.append({"row": r.line, "image": r.image, "reason": error})
        records.append(
            (
                uuid.uuid4().hex,
                dataset_id,
                f"images/{r.image}",
                r.split,
                json.dumps(r.fields, ensure_ascii=False) if r.has_label else None,
                status,
                error,
                "import" if r.has_label else None,
                1 if status == "labeled" else 0,
            )
        )

    final_dir = dataset_dir(settings, dataset_id)
    final_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(staged_dir), str(final_dir))
    try:
        conn.execute("BEGIN")
        conn.execute(
            "INSERT INTO datasets (id, name, schema_json, created_at, hash, source)"
            " VALUES (?, ?, ?, ?, NULL, ?)",
            (dataset_id, name, json.dumps(template, ensure_ascii=False), now_iso(), source),
        )
        conn.executemany(
            "INSERT INTO rows (id, dataset_id, image_path, split, fields_json, status, error, source,"
            " verified)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            records,
        )
        conn.execute(
            "UPDATE datasets SET hash = ? WHERE id = ?", (registry.dataset_hash(dataset_id, conn), dataset_id)
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        shutil.rmtree(final_dir, ignore_errors=True)
        raise

    report = build_report(conn, dataset_id, invalid)
    write_report(settings, dataset_id, report)
    return ImportResult(dataset_id=dataset_id, report=report)


def _row_status(row: PendingRow, compiled: CompiledSchema) -> tuple[str, str | None]:
    if row.error:
        return "invalid", row.error
    if not row.image_exists:
        return "invalid", MISSING_IMAGE
    if not row.has_label:
        return "unlabeled", None
    errors = compiled.validate(row.fields)
    return ("invalid", "; ".join(errors)) if errors else ("labeled", None)


def split_counts(conn: sqlite3.Connection, dataset_id: str) -> dict[str, dict[str, int]]:
    """Per-split counts: total, labeled, unlabeled, invalid, verified."""
    counts = {s: {"total": 0, "labeled": 0, "unlabeled": 0, "invalid": 0, "verified": 0} for s in SPLITS}
    for r in conn.execute(
        "SELECT split, status, COUNT(*) AS n, SUM(verified) AS v FROM rows WHERE dataset_id = ?"
        " GROUP BY split, status",
        (dataset_id,),
    ):
        c = counts[r["split"]]
        c["total"] += r["n"]
        c[r["status"]] += r["n"]
        c["verified"] += r["v"] or 0
    return counts


def build_report(
    conn: sqlite3.Connection, dataset_id: str, invalid: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Validation report: total, per-split counts and the invalid rows (row number, image, reason)."""
    counts = split_counts(conn, dataset_id)
    if invalid is None:
        invalid = [
            {"row": None, "image": PurePosixPath(r["image_path"]).name, "reason": r["error"]}
            for r in conn.execute(
                "SELECT image_path, error FROM rows WHERE dataset_id = ? AND status = 'invalid'"
                " ORDER BY image_path",
                (dataset_id,),
            )
        ]
    invalid = sorted(invalid, key=lambda e: (e.get("row") is None, e.get("row") or 0, e.get("image") or ""))
    return {
        "total": sum(c["total"] for c in counts.values()),
        "splits": {s: c["total"] for s, c in counts.items()},
        "labeled": sum(c["labeled"] for c in counts.values()),
        "unlabeled": sum(c["unlabeled"] for c in counts.values()),
        "invalid_count": len(invalid),
        "invalid": invalid,
    }


def write_report(settings: Settings, dataset_id: str, report: dict[str, Any]) -> None:
    """Store report.json next to the dataset's images."""
    path = dataset_dir(settings, dataset_id) / "report.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def read_report(settings: Settings, dataset_id: str) -> dict[str, Any] | None:
    """Load report.json, or None when it is missing or unreadable."""
    path = dataset_dir(settings, dataset_id) / "report.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------------------------- zip import


def _safe_member_path(name: str) -> PurePosixPath | None:
    """Sanitised relative path for a zip member; raises on zip-slip / absolute paths; None to skip."""
    raw = name.replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise DatasetImportError(f"Unsafe path in zip: '{name}' is absolute")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise DatasetImportError(f"Unsafe path in zip: '{name}' leaves the archive folder")
    if not parts or parts[0] == "__MACOSX" or any(p.startswith(".") for p in parts):
        return None
    return PurePosixPath(*parts)


def _locate_root(paths: list[PurePosixPath]) -> PurePosixPath | None:
    """Folder that contains images/: the zip root or a single wrapping folder."""
    if any(len(p.parts) > 1 and p.parts[0] == "images" for p in paths):
        return PurePosixPath()
    tops = {p.parts[0] for p in paths if len(p.parts) > 1}
    for top in sorted(tops):
        if any(len(p.parts) > 2 and p.parts[0] == top and p.parts[1] == "images" for p in paths):
            return PurePosixPath(top)
    return None


def import_zip(
    settings: Settings,
    zip_path: Path,
    name: str,
    template: dict[str, Any] | None = None,
    conn: sqlite3.Connection | None = None,
) -> ImportResult:
    """Import a dataset zip (`images/` plus optional `labels.jsonl`)."""
    # Raises DatasetImportError (400/413) on bad input and SchemaError on a bad template.
    limits = settings.limits
    if zip_path.stat().st_size > limits.max_upload_mb * 1024 * 1024:
        raise DatasetImportError(f"Upload is larger than {limits.max_upload_mb} MB", status_code=413)
    if template is not None:
        compile_schema(template)  # raises SchemaError before any work
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise DatasetImportError("The upload is not a valid zip file") from exc

    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > limits.max_zip_members:
            raise DatasetImportError(f"The zip has more than {limits.max_zip_members} files")
        if sum(i.file_size for i in infos) > limits.max_uncompressed_mb * 1024 * 1024:
            raise DatasetImportError(
                f"The zip expands to more than {limits.max_uncompressed_mb} MB", status_code=413
            )
        members: list[tuple[PurePosixPath, zipfile.ZipInfo]] = []
        for info in infos:
            path = _safe_member_path(info.filename)
            if path is not None:
                members.append((path, info))

        root = _locate_root([p for p, _ in members])
        if root is None:
            raise DatasetImportError(
                "Expected an images/ folder at the top of the zip"
                " (images/*.png|jpg|pdf, optional labels.jsonl)"
            )
        image_prefix = root / "images"
        sources = [
            (p.relative_to(image_prefix), info)
            for p, info in members
            if p.is_relative_to(image_prefix) and p.suffix.lower() in SUPPORTED_SUFFIXES
        ]
        if not sources:
            raise DatasetImportError("The images/ folder has no supported files (expected PNG, JPG or PDF)")
        labels_info = next((info for p, info in members if p == root / "labels.jsonl"), None)

        staged = Path(settings.paths.datasets) / f".staging-{uuid.uuid4().hex}"
        images_dir = staged / "images"
        images_dir.mkdir(parents=True)
        try:
            available, pdf_pages = _extract_images(zf, sources, images_dir, settings)
            labels_text = zf.read(labels_info).decode("utf-8-sig") if labels_info else None
            rows, bad_lines, label_values = _rows_from_labels(labels_text, available, pdf_pages)
            if template is None:
                template = infer_template(label_values) if label_values else dict(DEFAULT_CORD_SCHEMA)
            return save_dataset(
                settings,
                name=name,
                source="upload",
                template=template,
                staged_dir=staged,
                rows=rows,
                images_only=labels_text is None,
                conn=conn,
                extra_invalid=bad_lines,
            )
        finally:
            shutil.rmtree(staged, ignore_errors=True)


def _extract_images(
    zf: zipfile.ZipFile,
    sources: list[tuple[PurePosixPath, zipfile.ZipInfo]],
    images_dir: Path,
    settings: Settings,
) -> tuple[set[str], dict[str, list[str]]]:
    """Copy PNG/JPG files and render PDF pages; returns available image names and PDF -> page names."""
    available: set[str] = set()
    pdf_pages: dict[str, list[str]] = {}
    pages_left = settings.limits.max_pdf_pages_per_import
    for rel, info in sorted(sources, key=lambda s: str(s[0])):
        target = images_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if rel.suffix.lower() == ".pdf":
            pages = render_pdf(zf.read(info), target.parent, rel.stem, settings, pages_left)
            pages_left -= len(pages)
            names = [str(rel.parent / p) if str(rel.parent) != "." else p for p in pages]
            pdf_pages[str(rel)] = names
            available.update(names)
        else:
            with zf.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            available.add(str(rel))
    return available, pdf_pages


def page_dpi(width_pt: float, height_pt: float, settings: Settings) -> int:
    """Render dpi for a page: `limits.pdf_dpi`, lowered so the bitmap stays under `max_pdf_page_pixels`."""
    dpi = settings.limits.pdf_dpi
    pixels = (width_pt * dpi / 72) * (height_pt * dpi / 72)
    cap = settings.limits.max_pdf_page_pixels
    if pixels > cap > 0:
        dpi = max(1, int(dpi * math.sqrt(cap / pixels)))
    return dpi


def render_page(page: Any, target: Path, settings: Settings) -> None:
    """Save one PyMuPDF page as PNG at the capped dpi."""
    page.get_pixmap(dpi=page_dpi(page.rect.width, page.rect.height, settings)).save(str(target))


def render_pdf(
    data: bytes, out_dir: Path, stem: str, settings: Settings, pages_left: int | None = None
) -> list[str]:
    """Render each PDF page to `<stem>_p<N>.png` (N from 1) with PyMuPDF; returns the file names.

    `pages_left` is what remains of the import's total page budget (`max_pdf_pages_per_import`).
    """
    import fitz  # PyMuPDF

    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 - PyMuPDF raises several types
        raise DatasetImportError(f"Could not read PDF '{stem}.pdf': {exc}") from exc
    names: list[str] = []
    with doc:
        if doc.page_count > settings.limits.max_pdf_pages:
            raise DatasetImportError(
                f"PDF '{stem}.pdf' has {doc.page_count} pages (max {settings.limits.max_pdf_pages})"
            )
        if pages_left is not None and doc.page_count > pages_left:
            raise DatasetImportError(
                f"The PDFs in this import have more than {settings.limits.max_pdf_pages_per_import} pages"
                f" in total (stopped at '{stem}.pdf')"
            )
        for i, page in enumerate(doc, start=1):
            name = f"{stem}_p{i}.png"
            render_page(page, out_dir / name, settings)
            names.append(name)
    return names


def _rows_from_labels(
    text: str | None, available: set[str], pdf_pages: dict[str, list[str]]
) -> tuple[list[PendingRow], list[dict[str, Any]], list[Any]]:
    """Turn labels.jsonl into rows. Images without a label line become unlabeled rows."""
    rows: dict[str, PendingRow] = {}
    bad_lines: list[dict[str, Any]] = []
    label_values: list[Any] = []
    for lineno, line in enumerate((text or "").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError as exc:
            bad_lines.append({"row": lineno, "image": None, "reason": f"invalid JSON: {exc.msg}"})
            continue
        if not isinstance(obj, dict) or not isinstance(obj.get("image"), str) or not obj["image"].strip():
            bad_lines.append({"row": lineno, "image": None, "reason": 'line needs an "image" string'})
            continue
        raw_image = obj["image"].strip()
        image = normalise_label_image(raw_image)
        if image is None:
            bad_lines.append(
                {
                    "row": lineno,
                    "image": raw_image,
                    "reason": "unsafe image path: use a path relative to images/, without '..'",
                }
            )
            continue
        if image in pdf_pages:
            pages = pdf_pages[image]
            if len(pages) != 1:
                bad_lines.append(
                    {
                        "row": lineno,
                        "image": image,
                        "reason": f"label refers to a {len(pages)}-page PDF;"
                        " label each page as <name>_p<N>.png",
                    }
                )
                continue
            image = pages[0]
        if image in rows:
            bad_lines.append({"row": lineno, "image": image, "reason": "duplicate label for this image"})
            continue
        fields = obj.get("fields")
        if "fields" in obj:
            label_values.append(fields)
        rows[image] = PendingRow(
            image=image,
            fields=fields,
            split=normalise_split(obj.get("split")),
            line=lineno,
            image_exists=image in available,
            has_label="fields" in obj,
            error=None if "fields" in obj or image not in available else 'line has no "fields"',
        )
    for image in sorted(available - set(rows)):
        rows[image] = PendingRow(image=image)
    return list(rows.values()), bad_lines, label_values


def normalise_label_image(raw: str) -> str | None:
    """A labels.jsonl image reference as a path relative to images/, or None when it is unsafe.

    `a.png`, `./a.png`, `images/a.png` and `images/./a.png` all name `a.png`. Absolute paths and any `..`
    component are rejected. The same normalised name is used for the PDF lookup, the duplicate check and
    the existence check, so a reference can never point at a different row than the one it labels.
    """
    path = raw.strip().replace("\\", "/")
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return None
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if parts and parts[0] == "images":
        parts = parts[1:]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


# --------------------------------------------------------------------------------------------- read


def _pct(part: int, whole: int) -> float:
    return round(100.0 * part / whole, 1) if whole else 0.0


def dataset_summary(
    settings: Settings, dataset_id: str, conn: sqlite3.Connection | None = None
) -> dict[str, Any] | None:
    """List-view fields for a dataset (counts and % verified per split), or None when it does not exist."""
    conn = conn or registry.connect(settings)
    row = conn.execute(
        "SELECT id, name, created_at, hash, source FROM datasets WHERE id = ?", (dataset_id,)
    ).fetchone()
    if row is None:
        return None
    counts = split_counts(conn, dataset_id)
    stats = {s: {**c, "verified_pct": _pct(c["verified"], c["total"])} for s, c in counts.items()}
    return {
        "id": row["id"],
        "name": row["name"],
        "source": row["source"],
        "created_at": row["created_at"],
        "hash": row["hash"],
        "total": sum(c["total"] for c in counts.values()),
        "splits": {s: c["total"] for s, c in counts.items()},
        "labeled": sum(c["labeled"] for c in counts.values()),
        "unlabeled": sum(c["unlabeled"] for c in counts.values()),
        "invalid": sum(c["invalid"] for c in counts.values()),
        "verified_pct": {s: st["verified_pct"] for s, st in stats.items()},
        "stats": stats,
    }


def list_datasets(settings: Settings) -> list[dict[str, Any]]:
    """Every dataset's summary, newest first."""
    conn = registry.connect(settings)
    ids = [r["id"] for r in conn.execute("SELECT id FROM datasets ORDER BY created_at DESC, rowid DESC")]
    return [s for i in ids if (s := dataset_summary(settings, i, conn)) is not None]


def dataset_exists(settings: Settings, dataset_id: str) -> bool:
    """True when a dataset with this id is in the registry."""
    conn = registry.connect(settings)
    return conn.execute("SELECT 1 FROM datasets WHERE id = ?", (dataset_id,)).fetchone() is not None


def get_template(settings: Settings, dataset_id: str) -> dict[str, Any] | None:
    """The dataset's schema template, or None for an unknown or malformed id."""
    return dataset_template(registry.connect(settings), dataset_id) if valid_id(dataset_id) else None


def dataset_report(settings: Settings, dataset_id: str) -> dict[str, Any]:
    """The stored validation report, or one rebuilt from the registry."""
    return read_report(settings, dataset_id) or build_report(registry.connect(settings), dataset_id)


def training_readiness(settings: Settings, dataset_id: str) -> tuple[int, int]:
    """(unverified valid test rows, valid labelled train rows): training needs (0, >0) (FR-57)."""
    conn = registry.connect(settings)
    unverified = conn.execute(
        "SELECT COUNT(*) FROM rows WHERE dataset_id = ? AND split = 'test' AND verified = 0"
        " AND status != 'invalid'",
        (dataset_id,),
    ).fetchone()[0]
    trainable = conn.execute(
        "SELECT COUNT(*) FROM rows WHERE dataset_id = ? AND split = 'train' AND status = 'labeled'",
        (dataset_id,),
    ).fetchone()[0]
    return int(unverified), int(trainable)


def dataset_template(conn: sqlite3.Connection, dataset_id: str) -> dict[str, Any] | None:
    """The dataset's stored schema template, or None when the dataset does not exist."""
    row = conn.execute("SELECT schema_json FROM datasets WHERE id = ?", (dataset_id,)).fetchone()
    return json.loads(row["schema_json"]) if row else None


def revalidate_rows(settings: Settings, dataset_id: str, template: dict[str, Any]) -> dict[str, Any]:
    """Store a new schema and re-validate every labelled row against it; returns the refreshed report.

    Rows whose image is missing stay invalid and unlabeled rows stay unlabeled. Splits are never touched.
    """
    compiled = compile_schema(template)
    conn = registry.connect(settings)
    root = dataset_dir(settings, dataset_id)
    updates = []
    for r in conn.execute(
        "SELECT id, image_path, fields_json, status FROM rows WHERE dataset_id = ?", (dataset_id,)
    ).fetchall():
        if not (root / r["image_path"]).is_file():
            status, error = "invalid", MISSING_IMAGE
        elif r["fields_json"] is None:
            status, error = "unlabeled", None
        else:
            errors = compiled.validate(json.loads(r["fields_json"]))
            status, error = ("invalid", "; ".join(errors)) if errors else ("labeled", None)
        updates.append((status, error, r["id"]))
    conn.execute("BEGIN")
    try:
        conn.execute(
            "UPDATE datasets SET schema_json = ? WHERE id = ?",
            (json.dumps(template, ensure_ascii=False), dataset_id),
        )
        conn.executemany("UPDATE rows SET status = ?, error = ? WHERE id = ?", updates)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    report = build_report(conn, dataset_id)
    write_report(settings, dataset_id, report)
    return report


def delete_dataset(settings: Settings, dataset_id: str) -> bool:
    """Delete a dataset's registry rows and its folder. Runs and evals that reference it are kept.

    Returns False when the dataset does not exist.
    """
    conn = registry.connect(settings)
    if conn.execute("SELECT 1 FROM datasets WHERE id = ?", (dataset_id,)).fetchone() is None:
        return False
    # runs/evals keep their dataset_id (and hash) after deletion, so the FK is relaxed for this statement.
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN")
        conn.execute("DELETE FROM rows WHERE dataset_id = ?", (dataset_id,))
        conn.execute("DELETE FROM datasets WHERE id = ?", (dataset_id,))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
    shutil.rmtree(dataset_dir(settings, dataset_id), ignore_errors=True)
    return True
