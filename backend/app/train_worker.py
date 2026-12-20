"""Training worker: `python -m app.train_worker --run-dir <data/runs/ID> [--mock]` (FR-42..45, ADR-0004).

Runs in its own process (the job manager spawns it under `caffeinate -i` on macOS). It reads the run folder's
config.json and data/*.jsonl, trains with the configured Trainer, and writes one JSON object per line to
stdout:
- {"type": "status", "status": "running"|"done"|"failed"|"cancelled", ...}
- {"type": "log", "message": ...}
- {"type": "metric", "step", "total_steps", "epoch", "train_loss", "val_loss"?}
- {"type": "progress", "phase": "download"|"train", "progress", "step"?, "total_steps"?, "eta_s"?}

Failures carry `error_kind` (`oom`, `not_apple_silicon`, `mlx_missing`, `download`, `error`), `error`
and `hint`.
It keeps the best adapter by val loss as adapters.safetensors (+ adapter_config.json) and writes metrics.json
and train.log. It never opens the registry. Exit codes: 0 done, 1 failed, 3 cancelled.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import shutil
import signal
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from app.core.trainer import DownloadError, NotAppleSiliconError, Trainer, TrainingCancelled, get_trainer

EXIT_DONE, EXIT_FAILED, EXIT_CANCELLED = 0, 1, 3

OOM_MARKERS = ("out of memory", "insufficient memory", "outofmemory", "metal::malloc", "failed to allocate")
DOWNLOAD_ERROR_TYPES = {
    "RepositoryNotFoundError",
    "RevisionNotFoundError",
    "GatedRepoError",
    "LocalEntryNotFoundError",
    "HfHubHTTPError",
    "OfflineModeIsEnabled",
    "ConnectionError",
    "ConnectTimeout",
    "ReadTimeout",
}
HINTS = {
    "oom": "Out of memory. Pick a lower tier, or reduce max_pixels, batch size or LoRA rank.",
    "not_apple_silicon": "Training needs an Apple Silicon Mac with native arm64 Python and mlx-vlm.",
    "mlx_missing": "mlx / mlx-vlm are not installed. Run: pip install -r backend/requirements-mlx.txt",
    "download": "The base model could not be downloaded. Check the network and the Hugging Face repo id, "
    "then retry; finished downloads stay in the HF cache.",
    "error": "Training failed. See train.log in the run folder for details.",
}


def _apple_silicon() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def classify_error(exc: BaseException) -> dict[str, str]:
    """Map an exception to {error_kind, error, hint} (FR-45)."""
    names = {cls.__name__ for cls in type(exc).__mro__}
    text = f"{type(exc).__name__}: {exc}"
    lowered = text.lower()
    if isinstance(exc, MemoryError) or any(marker in lowered for marker in OOM_MARKERS):
        kind = "oom"
    elif isinstance(exc, ModuleNotFoundError) and str(getattr(exc, "name", "") or "").startswith("mlx"):
        # A missing mlx module on Apple Silicon is an install problem, not a hardware one. A plain ImportError
        # ("cannot import name ...") means mlx-vlm is installed but its API differs: that stays "error".
        kind = "mlx_missing" if _apple_silicon() else "not_apple_silicon"
    elif isinstance(exc, NotAppleSiliconError):
        kind = "not_apple_silicon"
    elif isinstance(exc, DownloadError) or names & DOWNLOAD_ERROR_TYPES:
        kind = "download"
    else:
        kind = "error"
    return {"error_kind": kind, "error": str(exc) or type(exc).__name__, "hint": HINTS[kind]}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Worker:
    """One training run: event output, best-adapter bookkeeping and the files of FR-44."""

    def __init__(self, run_dir: Path, mock: bool, out: TextIO = sys.stdout) -> None:
        self.run_dir = run_dir
        self.mock = mock
        self.out = out
        self.log_file = (run_dir / "train.log").open("a", encoding="utf-8")
        self.config: dict[str, Any] = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
        self.history: list[dict[str, Any]] = []
        self.best_val_loss: float | None = None
        self.best_step: int | None = None
        self.last_checkpoint: str | None = None
        self.started = time.monotonic()
        self.started_at = _now()
        self.flush_every = 10
        self.trainer: Trainer | None = None

    # ---- output ----

    def emit(self, event: dict[str, Any]) -> None:
        """Write one event as a JSON line to stdout and train.log."""
        line = json.dumps(event, default=str)
        self.out.write(line + "\n")
        self.out.flush()
        self.log_file.write(line + "\n")
        self.log_file.flush()

    def on_event(self, event: dict[str, Any]) -> None:
        """Trainer callback: forward events, track the best checkpoint, add progress and ETA."""
        if event.get("type") != "metric":
            self.emit(event)
            return
        checkpoint = event.pop("checkpoint", None)
        self.emit(event)
        self.history.append(event)
        if checkpoint:
            self.last_checkpoint = checkpoint
            val = event.get("val_loss")
            if (
                isinstance(val, int | float)
                and not math.isnan(val)
                and (self.best_val_loss is None or val < self.best_val_loss)
            ):
                self.best_val_loss, self.best_step = float(val), int(event["step"])
                self._save_adapter(Path(checkpoint))
                self.emit({"type": "log", "message": f"New best val loss {val:.4f} at step {event['step']}"})
        step, total = int(event["step"]), int(event.get("total_steps") or 0)
        if total:
            elapsed = time.monotonic() - self.started
            self.emit(
                {
                    "type": "progress",
                    "phase": "train",
                    "step": step,
                    "total_steps": total,
                    "epoch": event.get("epoch"),
                    "progress": round(step / total, 4),
                    "eta_s": round(elapsed / step * (total - step), 1),
                }
            )
        if step % self.flush_every == 0:
            self.write_metrics("running")

    # ---- files ----

    def _save_adapter(self, checkpoint: Path) -> None:
        shutil.copyfile(checkpoint, self.run_dir / "adapters.safetensors")
        hp = self.config.get("hyperparams") or {}
        # mlx-vlm's LoRA settings (written by MLXTrainer.prepare) come first: mlx_vlm.load(adapter_path=...)
        # reads them to rebuild the adapter layers. Absent for mock runs.
        mlx_config = self.run_dir / "mlx_adapter_config.json"
        adapter_config = json.loads(mlx_config.read_text(encoding="utf-8")) if mlx_config.is_file() else {}
        adapter_config |= {
            "base_model": self.config.get("base_model"),
            "hf_repo": self.config.get("hf_repo"),
            "lora_r": hp.get("lora_r"),
            "lora_alpha": hp.get("lora_alpha"),
            "step": self.best_step,
            "val_loss": self.best_val_loss,
        }
        (self.run_dir / "adapter_config.json").write_text(
            json.dumps(adapter_config, indent=2), encoding="utf-8"
        )

    def write_metrics(self, status: str, error: dict[str, str] | None = None) -> None:
        """metrics.json: loss history, best val loss and step, status, timings."""
        metrics = {
            "status": status,
            "history": self.history,
            "best_val_loss": self.best_val_loss,
            "best_step": self.best_step,
            "steps": self.history[-1]["step"] if self.history else 0,
            "started_at": self.started_at,
            "finished_at": None if status == "running" else _now(),
            "duration_s": round(time.monotonic() - self.started, 2),
            **({"error": error} if error else {}),
        }
        tmp = self.run_dir / "metrics.json.tmp"
        tmp.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
        tmp.replace(self.run_dir / "metrics.json")

    def write_config(self, backend: str) -> None:
        """Record what actually ran next to the server's inputs in config.json."""
        self.config.update(trainer="mock" if self.mock else backend, worker_started_at=self.started_at)
        (self.run_dir / "config.json").write_text(json.dumps(self.config, indent=2), encoding="utf-8")

    # ---- run ----

    def run(self) -> int:
        """Train and report. Returns the process exit code."""
        backend, mock_defaults = self._settings_defaults()
        if self.mock:
            self.config["mock"] = {**mock_defaults, **(self.config.get("mock") or {})}
        self.write_config(backend)
        self.trainer = get_trainer(backend, self.mock)
        self.emit({"type": "status", "status": "running"})
        try:
            self.trainer.prepare(self.run_dir, self.config)
            self.trainer.train(self.on_event)
            if self.best_step is None and self.last_checkpoint and Path(self.last_checkpoint).exists():
                self._save_adapter(Path(self.last_checkpoint))  # no usable val loss: keep the last checkpoint
        except TrainingCancelled:
            self.write_metrics("cancelled")
            self.emit({"type": "status", "status": "cancelled"})
            return EXIT_CANCELLED
        except Exception as exc:  # classified and reported, never a raw traceback on stdout
            error = classify_error(exc)
            self.log_file.write(f"ERROR {type(exc).__name__}: {exc}\n")
            self.write_metrics("failed", error)
            self.emit({"type": "status", "status": "failed", **error})
            return EXIT_FAILED
        finally:
            shutil.rmtree(self.run_dir / "checkpoints", ignore_errors=True)
        self.write_metrics("done")
        self.emit(
            {
                "type": "status",
                "status": "done",
                "best_val_loss": self.best_val_loss,
                "best_step": self.best_step,
            }
        )
        return EXIT_DONE

    def _settings_defaults(self) -> tuple[str, dict[str, Any]]:
        try:
            from app.core.config import get_settings  # noqa: PLC0415

            settings = get_settings()
        except Exception:  # the worker must still run with a bare run folder
            return str(self.config.get("backend") or "mlx"), {}
        self.flush_every = max(1, settings.training.metrics_flush_every)
        backend = str(self.config.get("backend") or settings.training.backend)
        return backend, {"steps": settings.mock.steps, "step_delay_ms": settings.mock.step_delay_ms}

    def cancel(self, *_: Any) -> None:
        """Signal handler: ask the trainer to stop."""
        if self.trainer is not None:
            self.trainer.cancel()

    def close(self) -> None:
        """Close train.log."""
        self.log_file.close()


def main(argv: Sequence[str] | None = None, out: TextIO = sys.stdout) -> int:
    """Entry point. Returns the exit code."""
    parser = argparse.ArgumentParser(description="OCR Studio training worker")
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--mock", action="store_true", help="use MockTrainer (no MLX)")
    args = parser.parse_args(argv)
    run_dir = args.run_dir.resolve()
    if not (run_dir / "config.json").is_file():
        out.write(
            json.dumps(
                {
                    "type": "status",
                    "status": "failed",
                    "error_kind": "error",
                    "error": f"No config.json in {run_dir}",
                    "hint": HINTS["error"],
                }
            )
            + "\n"
        )
        return EXIT_FAILED
    worker = Worker(run_dir, args.mock, out)
    previous = {}
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            previous[sig] = signal.signal(sig, worker.cancel)
        except ValueError:  # not in the main thread (in-process tests)
            pass
    try:
        return worker.run()
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        worker.close()


if __name__ == "__main__":
    sys.exit(main())
