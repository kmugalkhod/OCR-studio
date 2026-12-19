"""Auto-label API (FR-51..53, FR-58): schema suggestion, estimate, start a job, teacher accuracy.

Pause, resume, cancel and the SSE progress stream are the generic job routes (`/api/jobs/{id}/...`).
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from app.api.jobs import manager_of
from app.core import autolabel
from app.core.infer import ModelUnavailableError

log = logging.getLogger(__name__)
router = APIRouter(tags=["autolabel"])


class AutolabelRequest(BaseModel):
    """Which rows to label. Defaults: `unlabeled` when rows still need labels, else `all`; no limit."""

    model_config = ConfigDict(extra="forbid")
    scope: Literal["unlabeled", "all"] | None = Field(
        default=None,
        description="`unlabeled` rows only, or `all` rows without a Claude label (teacher check)",
    )
    limit: int | None = Field(default=None, ge=1, le=100_000, description="Cap on rows for this job")


def _http(exc: autolabel.AutolabelError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("/datasets/{dataset_id}/schema/suggest")
def suggest_schema(dataset_id: str, request: Request) -> dict[str, Any]:
    """Send up to 5 sample images to Claude and return a proposed schema template (save it with PUT schema).

    503 when Claude is not configured, 502 when the call fails.
    """
    settings = request.app.state.settings
    try:
        return autolabel.suggest_schema(settings, dataset_id)
    except autolabel.AutolabelError as exc:
        raise _http(exc) from None
    except ModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except Exception as exc:  # noqa: BLE001 - never echo provider errors (they can carry request details)
        log.warning("Schema suggestion failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=502, detail=f"The Claude call failed ({type(exc).__name__})"
        ) from None


@router.post("/datasets/{dataset_id}/autolabel/estimate")
def autolabel_estimate(
    dataset_id: str, request: Request, body: Annotated[AutolabelRequest | None, Body()] = None
) -> dict[str, Any]:
    """Docs, tokens, cost and minutes for the rows still to label, ×2 for the double pass."""
    body = body or AutolabelRequest()
    try:
        return autolabel.estimate(request.app.state.settings, dataset_id, body.scope, body.limit)
    except autolabel.AutolabelError as exc:
        raise _http(exc) from None


@router.post("/datasets/{dataset_id}/autolabel", status_code=202)
async def start_autolabel(
    dataset_id: str, request: Request, body: Annotated[AutolabelRequest | None, Body()] = None
) -> dict[str, Any]:
    """Start the auto-label job. Follow it at `/api/jobs/{job_id}/events`; pause/resume/cancel there too.

    409 when a job for this dataset is already queued, running or paused, or nothing is left to label.
    503 when Claude is not configured.
    """
    settings = request.app.state.settings
    body = body or AutolabelRequest()
    try:
        await run_in_threadpool(autolabel.get_client, settings)  # fail fast if Claude is not configured
        estimate = await run_in_threadpool(autolabel.estimate, settings, dataset_id, body.scope, body.limit)
        job = await run_in_threadpool(
            autolabel.start_job, manager_of(request), settings, dataset_id, body.scope, body.limit
        )
    except autolabel.AutolabelError as exc:
        raise _http(exc) from None
    except ModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    return {"job_id": job.id, "job": job.to_dict(), "estimate": estimate}


@router.get("/datasets/{dataset_id}/teacher-accuracy")
def teacher_accuracy(dataset_id: str, request: Request) -> dict[str, Any]:
    """Claude vs human labels: per-field and micro P/R/F1 over rows that have both."""
    try:
        return autolabel.teacher_accuracy(request.app.state.settings, dataset_id)
    except autolabel.AutolabelError as exc:
        raise _http(exc) from None
