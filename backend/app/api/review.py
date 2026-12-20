"""Row review (FR-54, FR-55): accept or edit a row, and the review queue.

The split is never written here: the PATCH body forbids unknown keys, so a `split` in the payload is a 422.
The logic lives in the Dataset service (`app.core.review`); this router only maps it to HTTP.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.core import data, review
from app.core.config import Settings

router = APIRouter(tags=["review"])


class RowPatch(BaseModel):
    """Accept (`verified`) and/or replace the fields of a row. Any other key, such as `split`, is rejected."""

    model_config = ConfigDict(extra="forbid")
    fields: dict[str, Any] | None = Field(default=None, description="Corrected fields (sets source human)")
    verified: bool | None = Field(default=None, description="true accepts the row as it is")


@router.patch("/datasets/{dataset_id}/rows/{row_id}")
def patch_row(dataset_id: str, row_id: str, body: RowPatch, request: Request) -> dict[str, Any]:
    """Accept or edit a row.

    - `{"verified": true}` accepts the current fields (the row must be valid).
    - `{"fields": {...}}` re-validates and saves them with `verified: true, source: "human"`; fields that fail
      the schema are refused with 422 and the reasons, and nothing is saved. A row whose image is missing
      is refused with 409.
    - `{"verified": false}` marks the row for review again.
    """
    settings: Settings = request.app.state.settings
    try:
        updated = review.patch_row(settings, dataset_id, row_id, body.fields, body.verified)
    except review.ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    if updated is None:
        raise HTTPException(status_code=404, detail="Row not found")
    return updated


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
    return review.review_queue(settings, dataset_id, split, limit, offset)
