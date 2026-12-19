"""POST /api/datasets/sample/cord: load the CORD-v2 sample (FR-16)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool

from app.core import data, samples

router = APIRouter(tags=["datasets"])


@router.post("/datasets/sample/cord", status_code=201)
async def load_cord_sample(
    request: Request,
    response: Response,
    limit: Annotated[
        int | None, Query(ge=1, le=10000, description="Cap on total rows, shared 80/10/10 across splits")
    ] = None,
) -> dict[str, Any]:
    """Import CORD-v2 from the local parquet files (Hugging Face fallback), keeping the official splits.

    Returns 201 with the new dataset, or 200 with the existing one when a CORD dataset already exists.
    """
    settings = request.app.state.settings
    try:
        result = await run_in_threadpool(samples.import_cord, settings, limit)
    except samples.SampleError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if not result.created:
        response.status_code = 200
    summary = await run_in_threadpool(data.dataset_summary, settings, result.dataset_id)
    return {"dataset": summary, "report": result.report, "created": result.created}
