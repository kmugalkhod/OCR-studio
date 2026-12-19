"""GET /api/system: hardware, tier, baseline and mock status, busy state (FR-5). Never returns secrets."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.core import hardware, registry
from app.core.baseline import claude_status
from app.core.config import Tier, mock_mode

router = APIRouter(tags=["system"])


class TrainingStatus(BaseModel):
    """Whether training can start here, and why not."""

    enabled: bool
    reason: str | None = None


class BaselineStatus(BaseModel):
    """Claude baseline: configured in .env, usable now, and the model id. Never the key."""

    configured: bool
    available: bool
    model: str
    reason: str | None = None


class SystemOut(BaseModel):
    """Everything the UI shows about this machine and server."""

    chip: str
    memory_gb: float
    apple_silicon: bool
    metal: bool
    tier: Tier
    training: TrainingStatus
    baseline: BaselineStatus
    mock: bool
    busy: Literal["idle", "training"]


def training_busy(request: Request) -> bool:
    """True when a training run is running according to the registry."""
    row = (
        registry.connect(request.app.state.settings)
        .execute("SELECT 1 FROM runs WHERE status = 'running' LIMIT 1")
        .fetchone()
    )
    return row is not None


@router.get("/system", response_model=SystemOut)
def get_system(request: Request) -> SystemOut:
    """Hardware, selected tier with its defaults, baseline and mock status, and busy state."""
    settings = request.app.state.settings
    hw = hardware.get_hardware()
    mock = mock_mode()
    block = hardware.training_block_reason(hw)
    available, reason = claude_status(settings)
    return SystemOut(
        chip=hw.chip,
        memory_gb=hw.memory_gb,
        apple_silicon=hw.apple_silicon,
        metal=hw.metal,
        tier=hardware.selected_tier(settings, hw),
        # Mock mode bypasses the hardware check so CI and demos can exercise training (ADR-0005).
        training=TrainingStatus(enabled=mock or block is None, reason=None if mock else block),
        baseline=BaselineStatus(
            configured=bool(settings.env.llm_base_url and settings.env.llm_api_key),
            available=available,
            model=settings.env.baseline_model,
            reason=reason,
        ),
        mock=mock,
        busy="training" if training_busy(request) else "idle",
    )
