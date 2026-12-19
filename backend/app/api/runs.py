"""Runs API (FR-41..45): queue a training run, list and inspect runs, stream events, cancel."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.jobs import manager_of
from app.api.sse import event_stream_response
from app.core import hardware, registry
from app.core.config import Settings, mock_mode
from app.core.infer import RUN_ID_PATTERN
from app.core.jobs import TRAIN_KIND, JobNotFoundError, JobStateError

router = APIRouter(tags=["runs"])

RUN_FILES = ("adapters.safetensors", "adapter_config.json", "config.json", "metrics.json", "train.log")


class Hyperparams(BaseModel):
    """Overrides of the tier defaults; anything left out comes from the selected tier."""

    epochs: int | None = Field(default=None, ge=1, le=50)
    lr: float | None = Field(default=None, gt=0, lt=1)
    lora_r: int | None = Field(default=None, ge=1, le=256)
    lora_alpha: float | None = Field(default=None, gt=0, le=1024)
    batch_size: int | None = Field(default=None, ge=1, le=64)
    grad_accum: int | None = Field(default=None, ge=1, le=256)
    max_pixels: int | None = Field(default=None, ge=28 * 28, le=4_000_000)


class RunCreate(BaseModel):
    """POST /api/runs body."""

    dataset_id: str
    base_model: str | None = None
    hyperparams: Hyperparams = Field(default_factory=Hyperparams)


class RunOut(BaseModel):
    """A run with its config, status, metrics and queue position."""

    id: str
    dataset_id: str
    base_model: str
    status: str
    created_at: str
    finished_at: str | None = None
    error: str | None = None
    config: dict[str, Any]
    metrics: dict[str, Any] | None = None
    job_id: str | None = None
    queue_position: int | None = None
    files: list[str] = Field(default_factory=list)


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _job_id(settings: Settings, run_id: str) -> str | None:
    row = (
        registry.connect(settings)
        .execute(
            "SELECT id FROM jobs WHERE kind = ? AND ref_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (TRAIN_KIND, run_id),
        )
        .fetchone()
    )
    return row["id"] if row else None


def _out(request: Request, row: Any) -> RunOut:
    settings = _settings(request)
    job_id = _job_id(settings, row["id"])
    position = None
    if job_id and row["status"] == "queued":
        try:
            position = manager_of(request).queue_position(manager_of(request).get(job_id))
        except JobNotFoundError:
            position = None
    run_dir = Path(settings.paths.runs) / row["id"]
    return RunOut(
        id=row["id"],
        dataset_id=row["dataset_id"],
        base_model=row["base_model"],
        status=row["status"],
        created_at=row["created_at"],
        finished_at=row["finished_at"],
        error=row["error"],
        config=json.loads(row["config_json"] or "{}"),
        metrics=json.loads(row["metrics_json"]) if row["metrics_json"] else None,
        job_id=job_id,
        queue_position=position,
        files=[name for name in RUN_FILES if (run_dir / name).is_file()],
    )


def _row(settings: Settings, run_id: str) -> Any:
    row = None
    if RUN_ID_PATTERN.match(run_id or ""):
        row = registry.connect(settings).execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return row


def _refuse(message: str, count: int = 0) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": message, "count": count})


@router.post("/runs", status_code=201, response_model=RunOut)
def create_run(body: RunCreate, request: Request) -> RunOut | JSONResponse:
    """Queue a training run with the tier's defaults plus any overrides.

    409 when this machine cannot train (unless mock mode), when the test split is not 100% verified (FR-57),
    or when there is nothing to train on.
    """
    settings = _settings(request)
    conn = registry.connect(settings)
    if conn.execute("SELECT 1 FROM datasets WHERE id = ?", (body.dataset_id,)).fetchone() is None:
        raise HTTPException(status_code=404, detail=f"Dataset {body.dataset_id} not found")
    hw = hardware.get_hardware()
    block = hardware.training_block_reason(hw)
    if block and not mock_mode():
        return _refuse(block)
    unverified = conn.execute(
        "SELECT COUNT(*) FROM rows WHERE dataset_id = ? AND split = 'test' AND verified = 0"
        " AND status != 'invalid'",
        (body.dataset_id,),
    ).fetchone()[0]
    if unverified:
        return _refuse(
            f"{unverified} test row(s) are not verified. Training needs a 100% verified test split.",
            unverified,
        )
    trainable = conn.execute(
        "SELECT COUNT(*) FROM rows WHERE dataset_id = ? AND split = 'train' AND status = 'labeled'",
        (body.dataset_id,),
    ).fetchone()[0]
    if not trainable:
        return _refuse("The train split has no valid labelled rows.")

    tier = hardware.selected_tier(settings, hw)
    base_model = body.base_model or tier.base_model
    entry = settings.model_by_id(base_model)
    if entry is None or entry.kind != "local":
        raise HTTPException(
            status_code=400, detail=f"{base_model!r} is not a local base model in the catalogue"
        )
    defaults = {k: getattr(tier, k) for k in Hyperparams.model_fields}
    hyperparams = {**defaults, **body.hyperparams.model_dump(exclude_none=True)}
    config = {
        "hyperparams": hyperparams,
        "tier": tier.model_dump(),
        "method": tier.method,
        "grad_checkpointing": tier.grad_checkpointing,
        "memory_gb": hw.memory_gb,
        "chip": hw.chip,
    }
    run_id = uuid.uuid4().hex[:12]
    conn.execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, config_json, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (run_id, body.dataset_id, base_model, "queued", json.dumps(config), _now()),
    )
    manager_of(request).submit_training(run_id)
    return _out(request, _row(settings, run_id))


@router.get("/runs", response_model=list[RunOut])
def list_runs(request: Request, dataset_id: str | None = None) -> list[RunOut]:
    """Every run, newest first (optionally for one dataset)."""
    settings = _settings(request)
    sql, params = "SELECT * FROM runs", ()
    if dataset_id:
        sql, params = sql + " WHERE dataset_id = ?", (dataset_id,)
    rows = (
        registry.connect(settings).execute(sql + " ORDER BY created_at DESC, rowid DESC", params).fetchall()
    )
    return [_out(request, r) for r in rows]


@router.get("/runs/{run_id}", response_model=RunOut)
def get_run(run_id: str, request: Request) -> RunOut:
    """One run with config, status, metrics, files and queue position."""
    return _out(request, _row(_settings(request), run_id))


@router.get("/runs/{run_id}/events")
def run_events(run_id: str, request: Request):  # noqa: ANN201 - SSE response
    """SSE: log lines, metric (step, epoch, train_loss, val_loss), progress (eta, download) and status."""
    settings = _settings(request)
    _row(settings, run_id)
    try:
        job = manager_of(request).get(_job_id(settings, run_id) or "")
    except JobNotFoundError:
        raise HTTPException(status_code=404, detail=f"No job for run {run_id}") from None
    return event_stream_response(request, job.log, settings.jobs.sse_ping_s)


@router.post("/runs/{run_id}/cancel", response_model=RunOut)
def cancel_run(run_id: str, request: Request) -> RunOut:
    """Cancel a queued run at once, or stop a running one by terminating its worker's process group."""
    settings = _settings(request)
    row = _row(settings, run_id)
    try:
        manager_of(request).cancel(_job_id(settings, run_id) or "")
    except JobNotFoundError:
        raise HTTPException(status_code=409, detail=f"Run {run_id} has no active job") from None
    except JobStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return _out(request, _row(settings, row["id"]))
