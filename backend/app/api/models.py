"""GET /api/models: base models from config, the Claude baseline and finished runs (FR-23)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request

from app.core import infer, registry
from app.core.baseline import claude_status
from app.core.config import Settings, mock_mode

router = APIRouter(tags=["models"])


def _local_status() -> tuple[bool, str | None]:
    if mock_mode():
        reason = infer.local_block_reason()
        return reason is None, reason
    reason = infer.local_unavailable_reason() or infer.local_block_reason()
    return reason is None, reason


def list_models(settings: Settings) -> list[dict[str, Any]]:
    """Every model id the app can use, each with `available` and, when unavailable, a `reason`."""
    local_ok, local_reason = _local_status()
    claude_ok, claude_reason = claude_status(settings)
    try:
        default_base = infer.default_base_model(settings)
    except infer.UnknownModelError:
        default_base = None

    models: list[dict[str, Any]] = []
    for entry in settings.models:
        is_api = entry.kind == "api"
        ok, reason = (claude_ok, claude_reason) if is_api else (local_ok, local_reason)
        models.append(
            {
                "id": entry.id,
                "label": entry.label,
                "kind": entry.kind,
                "available": ok,
                "reason": reason,
                "hf_repo": entry.hf_repo,
                "quantisation": entry.quantisation,
                "base_model": None if is_api else entry.id,
                "default_base": entry.id == default_base,
            }
        )
    if not any(m["id"] == "claude" for m in models):
        models.append(
            {
                "id": "claude",
                "label": "Claude (baseline)",
                "kind": "api",
                "available": claude_ok,
                "reason": claude_reason,
                "hf_repo": None,
                "quantisation": None,
                "base_model": None,
                "default_base": False,
            }
        )

    labels = {m.id: m.label for m in settings.models}
    rows = (
        registry.connect(settings)
        .execute(
            "SELECT id, dataset_id, base_model, status, metrics_json, created_at, finished_at FROM runs"
            f" WHERE status IN ({','.join('?' * len(infer.FINISHED_RUN_STATUSES))})"
            " ORDER BY COALESCE(finished_at, created_at) DESC, id",
            infer.FINISHED_RUN_STATUSES,
        )
        .fetchall()
    )
    for r in rows:
        ok, reason = local_ok, local_reason
        adapter = Path(settings.paths.runs) / r["id"] / "adapters.safetensors"
        if ok and not mock_mode() and not adapter.is_file():
            ok, reason = False, "The run's adapter file is missing"
        try:
            metrics = json.loads(r["metrics_json"]) if r["metrics_json"] else None
        except ValueError:
            metrics = None
        models.append(
            {
                "id": f"run:{r['id']}",
                "label": f"Run {r['id']} ({labels.get(r['base_model'], r['base_model'])})",
                "kind": "run",
                "available": ok,
                "reason": reason,
                "hf_repo": None,
                "quantisation": None,
                "base_model": r["base_model"],
                "default_base": False,
                "dataset_id": r["dataset_id"],
                "created_at": r["created_at"],
                "finished_at": r["finished_at"],
                "metrics": metrics,
            }
        )
    return models


@router.get("/models")
def get_models(request: Request) -> list[dict[str, Any]]:
    """Base models, the Claude baseline (disabled with a reason when LLM_* is not set) and finished runs."""
    return list_models(request.app.state.settings)
