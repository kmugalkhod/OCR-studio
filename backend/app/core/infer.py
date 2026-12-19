"""Model-id resolution and predictors (FR-21, FR-24, ADR-0005, ADR-0008).

Model ids are: a key from the config catalogue, `base` (the tier's default base model), `claude`, or
`run:<run_id>` for a finished training run.
One local (base, adapter) pair stays resident, guarded by a lock so
only one generation runs at a time. mlx-vlm is imported lazily and only outside mock mode.
"""

from __future__ import annotations

import importlib.util
import platform
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from app.core import registry
from app.core.config import Settings, get_settings, mock_mode

RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
FINISHED_RUN_STATUSES = ("done", "completed", "succeeded")


class UnknownModelError(ValueError):
    """The model id is not in the catalogue, not `base`/`claude`, and not a finished run."""


class ModelUnavailableError(RuntimeError):
    """The model exists but cannot run here (not Apple Silicon, mlx-vlm missing, Claude not configured)."""


class InferenceBusyError(RuntimeError):
    """Local inference is refused right now, for example while training runs on a small tier (HTTP 409)."""


@dataclass(frozen=True)
class Prediction:
    """Raw model output plus usage. `text` is parsed later with prompting.parse_json_output."""

    text: str
    model: str
    latency_ms: float
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass(frozen=True)
class ResolvedModel:
    """What a model id points at."""

    model_id: str
    kind: Literal["local", "api", "run"]
    base_model: str | None = None
    hf_repo: str | None = None
    adapter_path: Path | None = None

    @property
    def is_local(self) -> bool:
        """True when the model runs on this machine (a base model or a run adapter)."""
        return self.kind in ("local", "run")


class Predictor(Protocol):
    """Anything that turns an image plus schema into raw model text."""

    def predict(
        self, image_path: Path, schema: dict[str, Any], *, temperature: float | None = None
    ) -> Prediction:
        """Run OCR on one image and return the raw text with usage."""
        ...


def default_base_model(settings: Settings) -> str:
    """Base model for `base` when no tier is given: the smallest tier's model, safe on any memory size."""
    if not settings.tiers:
        raise UnknownModelError("No tiers configured, so 'base' cannot be resolved")
    return min(settings.tiers, key=lambda t: t.min_gb).base_model


def resolve_model(
    model_id: str, settings: Settings | None = None, base_model: str | None = None
) -> ResolvedModel:
    """Resolve a model id or raise UnknownModelError. `base_model` is the selected tier's base, if known."""
    settings = settings or get_settings()
    model_id = (model_id or "").strip()
    if model_id == "base":
        target = base_model or default_base_model(settings)
        entry = settings.model_by_id(target)
        if entry is None or entry.kind != "local":
            raise UnknownModelError(f"Tier base model {target!r} is not a local model in the catalogue")
        return ResolvedModel(model_id="base", kind="local", base_model=entry.id, hf_repo=entry.hf_repo)
    if model_id.startswith("run:"):
        return _resolve_run(model_id, settings)
    entry = settings.model_by_id(model_id)
    if entry is not None:
        if entry.kind == "api":
            return ResolvedModel(model_id=entry.id, kind="api")
        return ResolvedModel(model_id=entry.id, kind="local", base_model=entry.id, hf_repo=entry.hf_repo)
    if model_id == "claude":
        return ResolvedModel(model_id="claude", kind="api")
    raise UnknownModelError(f"Unknown model id {model_id!r}")


def _resolve_run(model_id: str, settings: Settings) -> ResolvedModel:
    run_id = model_id.removeprefix("run:")
    if not RUN_ID_PATTERN.match(run_id):
        raise UnknownModelError(f"Invalid run id {run_id!r}")
    row = (
        registry.connect(settings)
        .execute("SELECT base_model, status FROM runs WHERE id = ?", (run_id,))
        .fetchone()
    )
    if row is None or row["status"] not in FINISHED_RUN_STATUSES:
        raise UnknownModelError(f"No finished run {run_id!r}")
    entry = settings.model_by_id(row["base_model"])
    if entry is None or entry.kind != "local":
        raise UnknownModelError(f"Run {run_id!r} uses base model {row['base_model']!r}, not in the catalogue")
    adapter = Path(settings.paths.runs) / run_id / "adapters.safetensors"
    return ResolvedModel(
        model_id=model_id, kind="run", base_model=entry.id, hf_repo=entry.hf_repo, adapter_path=adapter
    )


# ---- local MLX predictor: one resident model, one generation at a time (ADR-0008) ----

_generation_lock = threading.Lock()
_state_lock = threading.Lock()
_resident: dict[str, Any] = {"key": None, "model": None, "processor": None}
_local_block_reason: str | None = None


def set_local_block(reason: str | None) -> None:
    """Block (with a reason) or unblock local inference. Blocking also unloads the resident model."""
    global _local_block_reason
    with _state_lock:
        _local_block_reason = reason
    if reason:
        unload()


def local_block_reason() -> str | None:
    """Why local inference is currently refused, or None."""
    return _local_block_reason


def unload() -> None:
    """Drop the resident model so its memory can be reclaimed (before training on small tiers)."""
    with _generation_lock:
        _resident.update(key=None, model=None, processor=None)


def resident_key() -> tuple[str, str | None] | None:
    """(hf_repo, adapter path) of the model in memory, or None."""
    return _resident["key"]


def training_block_reason(memory_gb: float | None, settings: Settings | None = None) -> str | None:
    """The 409 reason for local inference while training runs on this machine, or None (ADR-0008).

    Below `inference.local_during_training_min_gb` the training process needs the memory, so local models
    are paused. Unknown memory is treated as small.
    """
    settings = settings or get_settings()
    threshold = settings.inference.local_during_training_min_gb
    if memory_gb is not None and memory_gb >= threshold:
        return None
    return (
        "Training in progress: local models are paused on machines with less than "
        f"{threshold:g} GB of memory. Claude is still available."
    )


def training_started(memory_gb: float | None, settings: Settings | None = None) -> bool:
    """Call when training starts: blocks (and unloads) local inference on small tiers; True if blocked."""
    reason = training_block_reason(memory_gb, settings)
    if reason:
        set_local_block(reason)
    return reason is not None


def training_finished() -> None:
    """Call when the training run ends (any status): local inference is allowed again."""
    set_local_block(None)


def mlx_installed() -> bool:
    """True when mlx-vlm can be imported. Checks the import spec only, so MLX is never loaded here."""
    try:
        return importlib.util.find_spec("mlx_vlm") is not None
    except (ImportError, ValueError):
        return False


def local_unavailable_reason() -> str | None:
    """Why local models cannot run on this machine at all, or None when they can."""
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        return "Local models need Apple Silicon (MLX). Use Claude, or enable MOCK_MODELS=1 for a demo."
    if not mlx_installed():
        return "mlx-vlm is not installed. Run: .venv/bin/pip install -r backend/requirements-mlx.txt"
    return None


def _import_mlx_vlm() -> Any:
    """Import mlx-vlm on first use only, so tests and non-Mac machines never load MLX."""
    try:
        import mlx_vlm  # noqa: PLC0415 - lazy by design (ADR-0007)
    except ImportError as exc:  # pragma: no cover - depends on the optional extra
        raise ModelUnavailableError(
            "mlx-vlm is not installed. Run: .venv/bin/pip install -r backend/requirements-mlx.txt"
        ) from exc
    return mlx_vlm


class MLXPredictor:
    """Local VLM through mlx-vlm, sharing the single resident model slot."""

    def __init__(self, resolved: ResolvedModel, settings: Settings) -> None:
        self.resolved = resolved
        self.settings = settings

    def _ensure_loaded(self, mlx_vlm: Any) -> tuple[Any, Any]:
        """Load (base, adapter) unless it is already resident; a different pair replaces the old one."""
        adapter = self.resolved.adapter_path
        key = (str(self.resolved.hf_repo), str(adapter) if adapter else None)
        if _resident["key"] != key:
            if adapter is not None and not adapter.is_file():
                raise ModelUnavailableError(
                    f"Adapter for {self.resolved.model_id} is missing ({adapter.name})"
                )
            _resident.update(key=None, model=None, processor=None)
            kwargs = {"adapter_path": str(adapter.parent)} if adapter else {}
            model, processor = mlx_vlm.load(self.resolved.hf_repo, **kwargs)
            _resident.update(key=key, model=model, processor=processor)
        return _resident["model"], _resident["processor"]

    def predict(
        self, image_path: Path, schema: dict[str, Any], *, temperature: float | None = None
    ) -> Prediction:
        """Generate the JSON answer for one image with the resident model."""
        from app.core.prompting import render_prompt  # noqa: PLC0415

        mlx_vlm = _import_mlx_vlm()
        from mlx_vlm.prompt_utils import apply_chat_template  # noqa: PLC0415

        temp = self.settings.inference.temperature if temperature is None else temperature
        with _generation_lock:
            if _local_block_reason:
                raise InferenceBusyError(_local_block_reason)
            model, processor = self._ensure_loaded(mlx_vlm)
            prompt = apply_chat_template(processor, model.config, render_prompt(schema), num_images=1)
            started = time.perf_counter()
            result = mlx_vlm.generate(
                model,
                processor,
                prompt,
                [str(image_path)],
                max_tokens=self.settings.inference.max_new_tokens,
                temperature=temp,
                verbose=False,
            )
            latency = (time.perf_counter() - started) * 1000
        text = getattr(result, "text", result)
        return Prediction(
            text=str(text),
            model=self.resolved.model_id,
            latency_ms=latency,
            tokens_in=int(getattr(result, "prompt_tokens", 0) or 0),
            tokens_out=int(getattr(result, "generation_tokens", 0) or 0),
        )


class ClaudePredictor:
    """Adapts the Claude client (real or mock) to the Predictor protocol."""

    def __init__(self, client: Any, model_id: str = "claude") -> None:
        self.client = client
        self.model_id = model_id

    def predict(
        self, image_path: Path, schema: dict[str, Any], *, temperature: float | None = None
    ) -> Prediction:
        """OCR one image through Claude."""
        prediction = self.client.ocr(image_path, schema, temperature=temperature or 0.0)
        return Prediction(
            text=prediction.text,
            model=self.model_id,
            latency_ms=prediction.latency_ms,
            tokens_in=prediction.tokens_in,
            tokens_out=prediction.tokens_out,
        )


def get_predictor(
    model_id: str, settings: Settings | None = None, base_model: str | None = None
) -> Predictor:
    """Return the predictor for a model id: mocks under MOCK_MODELS=1, else MLX or Claude.

    Raises UnknownModelError, ModelUnavailableError, or InferenceBusyError (local model while blocked).
    """
    settings = settings or get_settings()
    resolved = resolve_model(model_id, settings, base_model=base_model)
    if resolved.is_local and _local_block_reason:
        raise InferenceBusyError(_local_block_reason)
    if mock_mode():
        from app.core import mocks  # noqa: PLC0415 - mock code loads only in mock mode (ADR-0005)

        if resolved.kind == "api":
            return ClaudePredictor(mocks.MockClaude(settings), resolved.model_id)
        return mocks.MockPredictor(resolved.model_id, settings)
    if resolved.kind == "api":
        from app.core.baseline import get_claude_client  # noqa: PLC0415

        return ClaudePredictor(get_claude_client(settings), resolved.model_id)
    reason = local_unavailable_reason()
    if reason:
        raise ModelUnavailableError(reason)
    return MLXPredictor(resolved, settings)
