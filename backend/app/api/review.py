"""Row review (FR-54, FR-55): accept or edit a row, and the review queue.

The split is never written here: the PATCH body forbids unknown keys, so a `split` in the payload is a 422.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.datasets import _row_json
from app.core import data, registry
from app.core.config import Settings
from app.core.schema import SchemaError, compile_schema

router = APIRouter(tags=["review"])

SPLIT_ORDER = "CASE split WHEN 'test' THEN 0 WHEN 'val' THEN 1 ELSE 2 END"
FLAGGED = "COALESCE(json_array_length(low_confidence_json), 0)"


class RowPatch(BaseModel):
    """Accept (`verified`) and/or replace the fields of a row. Any other key, such as `split`, is rejected."""

    model_config = ConfigDict(extra="forbid")
    fields: dict[str, Any] | None = Field(default=None, description="Corrected fields (sets source human)")
    verified: bool | None = Field(default=None, description="true accepts the row as it is")


def _row(settings: Settings, dataset_id: str, row_id: str) -> Any:
    if not (data.valid_id(dataset_id) and data.valid_id(row_id)):
        raise HTTPException(status_code=404, detail="Row not found")
    row = (
        registry.connect(settings)
        .execute("SELECT * FROM rows WHERE id = ? AND dataset_id = ?", (row_id, dataset_id))
        .fetchone()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Row not found")
    return row


@router.patch("/datasets/{dataset_id}/rows/{row_id}")
def patch_row(dataset_id: str, row_id: str, body: RowPatch, request: Request) -> dict[str, Any]:
    """Accept or edit a row.

    - `{"verified": true}` accepts the current fields (the row must be valid).
    - `{"fields": {...}}` re-validates and saves them with `verified: true, source: "human"`; fields that fail
      the schema are refused with 422 and the reasons, and nothing is saved.
    - `{"verified": false}` marks the row for review again.
    """
    settings: Settings = request.app.state.settings
    row = _row(settings, dataset_id, row_id)
    if body.fields is None and body.verified is None:
        raise HTTPException(status_code=422, detail="Send fields and/or verified")
    conn = registry.connect(settings)

    if body.fields is not None:
        if body.verified is False:
            raise HTTPException(
                status_code=422, detail="Edited fields are always verified; omit verified:false"
            )
        template = data.dataset_template(conn, dataset_id) or {}
        try:
            errors = compile_schema(template).validate(body.fields)
        except SchemaError as exc:
            raise HTTPException(status_code=409, detail=f"The dataset schema is invalid: {exc}") from None
        if errors:
            raise HTTPException(
                status_code=422, detail={"message": "Fields do not match the schema", "errors": errors}
            )
        conn.execute(
            "UPDATE rows SET fields_json = ?, status = 'labeled', error = NULL, verified = 1,"
            " source = 'human', low_confidence_json = NULL WHERE id = ?",
            (json.dumps(body.fields, ensure_ascii=False), row_id),
        )
        conn.execute(
            "UPDATE datasets SET hash = ? WHERE id = ?", (registry.dataset_hash(dataset_id, conn), dataset_id)
        )
    elif body.verified:
        if row["status"] != "labeled":
            raise HTTPException(
                status_code=422,
                detail=f"Only valid labelled rows can be accepted; this row is {row['status']}"
                + (f" ({row['error']})" if row["error"] else ""),
            )
        conn.execute("UPDATE rows SET verified = 1 WHERE id = ?", (row_id,))
    else:
        conn.execute("UPDATE rows SET verified = 0 WHERE id = ?", (row_id,))
    return _row_json(dataset_id, _row(settings, dataset_id, row_id))


@router.get("/datasets/{dataset_id}/review-queue")
def review_queue(
    dataset_id: str,
    request: Request,
    split: Literal["train", "val", "test"] | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    """Unverified rows that have fields to review: test split first (unless `split` is given), then the rows
    with the most low-confidence fields, then invalid before valid, then by image name."""
    settings: Settings = request.app.state.settings
    if not data.valid_id(dataset_id) or data.dataset_summary(settings, dataset_id) is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    where, params = ["dataset_id = ?", "verified = 0", "fields_json IS NOT NULL"], [dataset_id]
    if split:
        where.append("split = ?")
        params.append(split)
    clause = " AND ".join(where)
    conn = registry.connect(settings)
    total = conn.execute(f"SELECT COUNT(*) FROM rows WHERE {clause}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM rows WHERE {clause} ORDER BY {SPLIT_ORDER}, {FLAGGED} DESC,"
        " CASE status WHEN 'invalid' THEN 0 ELSE 1 END, image_path, id LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    items = [
        {**_row_json(dataset_id, r), "flagged": len(json.loads(r["low_confidence_json"] or "[]"))}
        for r in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}
