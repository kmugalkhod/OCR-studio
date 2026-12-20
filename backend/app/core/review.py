"""Rows and the review queue (Dataset service; FR-17, FR-54, FR-55).

Reading rows, accepting or editing a row, and ordering the review queue. Routers call these helpers and own
no SQL. The split is never written here (ADR-0001).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from app.core import data, registry
from app.core.config import Settings
from app.core.schema import SchemaError, compile_schema

SPLIT_ORDER = "CASE split WHEN 'test' THEN 0 WHEN 'val' THEN 1 ELSE 2 END"
FLAGGED = "COALESCE(json_array_length(low_confidence_json), 0)"


class ReviewError(ValueError):
    """A row change is refused. `status_code` is the HTTP status; `detail` the response body detail."""

    def __init__(self, status_code: int, detail: Any) -> None:
        super().__init__(detail if isinstance(detail, str) else json.dumps(detail))
        self.status_code = status_code
        self.detail = detail


def row_json(dataset_id: str, r: sqlite3.Row) -> dict[str, Any]:
    """Public JSON view of a row."""

    def loads(value: str | None) -> Any:
        return json.loads(value) if value else None

    return {
        "id": r["id"],
        "dataset_id": dataset_id,
        "image": Path(r["image_path"]).name,
        "image_url": f"/api/datasets/{dataset_id}/rows/{r['id']}/image",
        "split": r["split"],
        "status": r["status"],
        "error": r["error"],
        "fields": loads(r["fields_json"]),
        "source": r["source"],
        "verified": bool(r["verified"]),
        "low_confidence": loads(r["low_confidence_json"]) or [],
        "claude_fields": loads(r["claude_fields_json"]),
        "model": r["model"],
        "tokens": r["tokens"],
        "cost": r["cost"],
    }


def get_row(settings: Settings, dataset_id: str, row_id: str) -> sqlite3.Row | None:
    """A row of a dataset, or None (also for malformed ids)."""
    if not (data.valid_id(dataset_id) and data.valid_id(row_id)):
        return None
    return (
        registry.connect(settings)
        .execute("SELECT * FROM rows WHERE id = ? AND dataset_id = ?", (row_id, dataset_id))
        .fetchone()
    )


def _page(
    settings: Settings, where: list[str], params: list[Any], order: str, limit: int, offset: int
) -> tuple[list[sqlite3.Row], int]:
    clause = " AND ".join(where)
    conn = registry.connect(settings)
    total = conn.execute(f"SELECT COUNT(*) FROM rows WHERE {clause}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM rows WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?", [*params, limit, offset]
    ).fetchall()
    return rows, total


def list_rows(
    settings: Settings,
    dataset_id: str,
    split: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """A page of a dataset's rows, filtered by split and status, ordered by image name."""
    where, params = ["dataset_id = ?"], [dataset_id]
    if split:
        where.append("split = ?")
        params.append(split)
    if status:
        where.append("status = ?")
        params.append(status)
    rows, total = _page(settings, where, params, "image_path, id", limit, offset)
    items = [row_json(dataset_id, r) for r in rows]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def review_queue(
    settings: Settings, dataset_id: str, split: str | None = None, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    """Unverified rows that have fields: test split first (unless `split` is given), then the rows with the
    most low-confidence fields, then invalid before valid, then by image name."""
    where, params = ["dataset_id = ?", "verified = 0", "fields_json IS NOT NULL"], [dataset_id]
    if split:
        where.append("split = ?")
        params.append(split)
    order = f"{SPLIT_ORDER}, {FLAGGED} DESC, CASE status WHEN 'invalid' THEN 0 ELSE 1 END, image_path, id"
    rows, total = _page(settings, where, params, order, limit, offset)
    items = [
        {**row_json(dataset_id, r), "flagged": len(json.loads(r["low_confidence_json"] or "[]"))}
        for r in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def row_image_path(settings: Settings, dataset_id: str, row_id: str) -> Path | None:
    """The row's image file, only when it exists and lies inside the dataset folder."""
    row = get_row(settings, dataset_id, row_id)
    if row is None:
        return None
    root = data.dataset_dir(settings, dataset_id).resolve()
    path = (root / row["image_path"]).resolve()
    return path if path.is_relative_to(root) and path.is_file() else None


def patch_row(
    settings: Settings, dataset_id: str, row_id: str, fields: dict[str, Any] | None, verified: bool | None
) -> dict[str, Any] | None:
    """Accept or edit a row; returns the updated row JSON, or None when the row does not exist.

    - `fields` re-validates and saves them with `verified, source human`; schema failures are a 422 with the
      reasons and nothing is saved. A row whose image is missing cannot be fixed by editing fields (409).
    - `verified=True` accepts the current fields (the row must be valid); `verified=False` re-queues it.
    Raises ReviewError for refused changes.
    """
    row = get_row(settings, dataset_id, row_id)
    if row is None:
        return None
    if fields is None and verified is None:
        raise ReviewError(422, "Send fields and/or verified")
    conn = registry.connect(settings)
    if fields is not None:
        if verified is False:
            raise ReviewError(422, "Edited fields are always verified; omit verified:false")
        if row["status"] == "invalid" and row["error"] == data.MISSING_IMAGE:
            raise ReviewError(409, f"This row cannot be labelled: {data.MISSING_IMAGE}")
        template = data.dataset_template(conn, dataset_id) or {}
        try:
            errors = compile_schema(template).validate(fields)
        except SchemaError as exc:
            raise ReviewError(409, f"The dataset schema is invalid: {exc}") from None
        if errors:
            raise ReviewError(422, {"message": "Fields do not match the schema", "errors": errors})
        conn.execute(
            "UPDATE rows SET fields_json = ?, status = 'labeled', error = NULL, verified = 1,"
            " source = 'human', low_confidence_json = NULL WHERE id = ?",
            (json.dumps(fields, ensure_ascii=False), row_id),
        )
        conn.execute(
            "UPDATE datasets SET hash = ? WHERE id = ?", (registry.dataset_hash(dataset_id, conn), dataset_id)
        )
    elif verified:
        if row["status"] != "labeled":
            raise ReviewError(
                422,
                f"Only valid labelled rows can be accepted; this row is {row['status']}"
                + (f" ({row['error']})" if row["error"] else ""),
            )
        conn.execute("UPDATE rows SET verified = 1 WHERE id = ?", (row_id,))
    else:
        conn.execute("UPDATE rows SET verified = 0 WHERE id = ?", (row_id,))
    return row_json(dataset_id, get_row(settings, dataset_id, row_id))
