"""Jobs API: status, SSE events, and pause/resume/cancel."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.api.sse import event_stream_response
from app.core.jobs import Job, JobManager, JobNotFoundError, JobStateError, get_manager

router = APIRouter(tags=["jobs"])


class JobOut(BaseModel):
    """A job's current state."""

    id: str
    kind: str
    ref_id: str | None
    status: str
    progress: dict[str, Any]
    error: str | None
    created_at: str
    last_seq: int


def manager_of(request: Request) -> JobManager:
    """The app's job manager (set in the lifespan), or the process-wide one."""
    return getattr(request.app.state, "jobs", None) or get_manager(request.app.state.settings)


def _job(request: Request, job_id: str) -> Job:
    try:
        return manager_of(request).get(job_id)
    except JobNotFoundError:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found") from None


def _transition(request: Request, job_id: str, action: str) -> JobOut:
    _job(request, job_id)
    try:
        job = getattr(manager_of(request), action)(job_id)
    except JobStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return JobOut(**job.to_dict())


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, request: Request) -> JobOut:
    """Current status and last progress of a job."""
    return JobOut(**_job(request, job_id).to_dict())


@router.get("/jobs/{job_id}/events")
def job_events(job_id: str, request: Request):  # noqa: ANN201 - SSE response
    """SSE stream of the job's events, replaying after Last-Event-ID, ending on terminal status."""
    job = _job(request, job_id)
    return event_stream_response(request, job.log, request.app.state.settings.jobs.sse_ping_s)


@router.post("/jobs/{job_id}/pause", response_model=JobOut)
def pause_job(job_id: str, request: Request) -> JobOut:
    """Pause a running job after its current item (409 if it is not running or its kind cannot pause)."""
    return _transition(request, job_id, "pause")


@router.post("/jobs/{job_id}/resume", response_model=JobOut)
def resume_job(job_id: str, request: Request) -> JobOut:
    """Resume a paused job (409 if it is not paused or its kind cannot resume)."""
    return _transition(request, job_id, "resume")


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: str, request: Request) -> JobOut:
    """Cancel a job (409 if it already finished)."""
    return _transition(request, job_id, "cancel")
