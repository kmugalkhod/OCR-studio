"""Evals API (FR-33..37): create, list, results, SSE progress, worst samples, report and chart downloads."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.api.jobs import manager_of
from app.api.sse import event_stream_response
from app.core import evaluate, registry
from app.core.config import Settings
from app.core.evaluate import EvalNotFoundError, EvalRefusedError
from app.core.jobs import JobNotFoundError

router = APIRouter(tags=["evals"])


class EvalCreate(BaseModel):
    """POST /api/evals body."""

    dataset_id: str
    model_ids: list[str] = Field(min_length=1, max_length=3)
    split: Literal["test"] = "test"
    limit: int | None = Field(default=None, ge=1)


class EvalCreated(BaseModel):
    """Ids of the new eval and its job."""

    eval_id: str
    job_id: str


class EvalOut(BaseModel):
    """An eval with its status, and metrics once finished."""

    id: str
    dataset_id: str
    model_ids: list[str]
    status: str
    created_at: str
    job_id: str | None = None
    gates_passed: bool | None = None
    metrics: dict[str, Any] | None = None


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _row(settings: Settings, eval_id: str) -> Any:
    try:
        evaluate.report_dir(settings, eval_id)
    except EvalNotFoundError:
        raise HTTPException(status_code=404, detail=f"Eval {eval_id} not found") from None
    row = registry.connect(settings).execute("SELECT * FROM evals WHERE id = ?", (eval_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Eval {eval_id} not found")
    return row


def _job_id(settings: Settings, eval_id: str) -> str | None:
    found = (
        registry.connect(settings)
        .execute(
            "SELECT id FROM jobs WHERE kind = 'eval' AND ref_id = ? ORDER BY created_at DESC LIMIT 1",
            (eval_id,),
        )
        .fetchone()
    )
    return found["id"] if found else None


def _metrics(settings: Settings, eval_id: str) -> dict[str, Any] | None:
    path = evaluate.report_dir(settings, eval_id) / "metrics.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _out(settings: Settings, row: Any, with_metrics: bool) -> EvalOut:
    metrics = _metrics(settings, row["id"])
    return EvalOut(
        id=row["id"],
        dataset_id=row["dataset_id"],
        model_ids=json.loads(row["model_ids"]),
        status=row["status"],
        created_at=row["created_at"],
        job_id=_job_id(settings, row["id"]),
        gates_passed=metrics.get("gates_passed") if metrics else None,
        metrics=metrics if with_metrics else None,
    )


@router.post("/evals", status_code=201, response_model=EvalCreated)
def create_eval(body: EvalCreate, request: Request) -> EvalCreated | JSONResponse:
    """Start an eval job. 409 with `count` when test rows are unverified or there is nothing to evaluate."""
    settings = _settings(request)
    try:
        eval_id, job = evaluate.create_eval(
            settings, manager_of(request), body.dataset_id, body.model_ids, body.limit
        )
    except EvalNotFoundError:
        raise HTTPException(status_code=404, detail=f"Dataset {body.dataset_id} not found") from None
    except EvalRefusedError as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "count": exc.count})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return EvalCreated(eval_id=eval_id, job_id=job.id)


@router.get("/evals", response_model=list[EvalOut])
def list_evals(request: Request) -> list[EvalOut]:
    """Every eval, newest first (without the full metrics)."""
    settings = _settings(request)
    rows = registry.connect(settings).execute("SELECT * FROM evals ORDER BY created_at DESC, id").fetchall()
    return [_out(settings, r, with_metrics=False) for r in rows]


@router.get("/evals/{eval_id}", response_model=EvalOut)
def get_eval(eval_id: str, request: Request) -> EvalOut:
    """Status and, once done, the contents of metrics.json."""
    settings = _settings(request)
    return _out(settings, _row(settings, eval_id), with_metrics=True)


@router.get("/evals/{eval_id}/events")
def eval_events(eval_id: str, request: Request):  # noqa: ANN201 - SSE response
    """SSE progress `{done, total, model}`, replaying after Last-Event-ID, ending on terminal status."""
    settings = _settings(request)
    _row(settings, eval_id)
    job_id = _job_id(settings, eval_id)
    try:
        job = manager_of(request).get(job_id or "")
    except JobNotFoundError:
        raise HTTPException(status_code=404, detail=f"No job for eval {eval_id}") from None
    return event_stream_response(request, job.log, settings.jobs.sse_ping_s)


@router.get("/evals/{eval_id}/samples")
def eval_samples(
    eval_id: str,
    request: Request,
    sort: Literal["worst", "best"] = "worst",
    limit: int = Query(5, ge=1, le=200),
    model: str | None = None,
) -> list[dict[str, Any]]:
    """Documents sorted by document F1 (worst first), with gold, prediction and per-field counts."""
    settings = _settings(request)
    row = _row(settings, eval_id)
    items = evaluate.samples(settings, eval_id, sort=sort, limit=limit, model=model)
    for item in items:
        item["image_url"] = f"/api/datasets/{row['dataset_id']}/rows/{item['row_id']}/image"
    return items


def _file(settings: Settings, eval_id: str, name: str, media_type: str, download: bool) -> FileResponse:
    path = evaluate.report_dir(settings, eval_id) / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"{name} is not ready yet")
    return FileResponse(path, media_type=media_type, filename=f"eval-{eval_id}-{name}" if download else None)


@router.get("/evals/{eval_id}/report", response_class=FileResponse)
def eval_report(eval_id: str, request: Request) -> FileResponse:
    """Download report.md."""
    settings = _settings(request)
    _row(settings, eval_id)
    return _file(settings, eval_id, "report.md", "text/markdown; charset=utf-8", download=True)


@router.get("/evals/{eval_id}/chart.png", response_class=FileResponse)
def eval_chart(eval_id: str, request: Request) -> FileResponse:
    """Per-field F1 chart."""
    settings = _settings(request)
    _row(settings, eval_id)
    return _file(settings, eval_id, "chart.png", "image/png", download=False)
