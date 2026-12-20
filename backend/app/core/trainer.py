"""Training backends behind one small interface (ADR-0004, FR-43).

The worker process (app.train_worker) picks a Trainer with get_trainer(backend, mock), calls prepare(run_dir,
config), then train(emit). `emit` takes one event dict, which the worker writes as a JSON line.
cancel() sets a flag that the training loop checks between steps (SIGTERM calls it).

Event contract for trainers (the worker adds status events and keeps the best adapter):
- {"type": "log", "message": ...}
- {"type": "progress", "phase": "download"|"train", "progress": 0..1, ...}
- {"type": "metric", "step", "total_steps", "epoch", "train_loss"} and, at validation steps, also
  "val_loss" and "checkpoint" (path of the adapter saved at that step).

Run folder inputs: config.json (base_model, hf_repo, hyperparams, seed, ...) and data/train.jsonl and
data/val.jsonl, rendered by the server with prompting.build_training_example.
"""

from __future__ import annotations

import json
import math
import platform
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

Emit = Callable[[dict[str, Any]], None]


class TrainingCancelled(Exception):  # noqa: N818 - a signal, not an error
    """Raised inside a trainer when cancel() was requested."""


class NotAppleSiliconError(RuntimeError):
    """MLX training needs an Apple Silicon Mac."""


class DownloadError(RuntimeError):
    """The base model could not be downloaded."""


@dataclass
class TrainResult:
    """What a finished training loop reports."""

    steps: int
    history: list[dict[str, Any]] = field(default_factory=list)


class Trainer(Protocol):
    """A training backend."""

    def prepare(self, run_dir: Path, config: dict[str, Any]) -> None:
        """Load data and the base model; may emit nothing (it has no emit yet) and may raise."""
        ...

    def train(self, emit: Emit) -> TrainResult:
        """Run the loop, emitting events; raise TrainingCancelled when cancel() was called."""
        ...

    def cancel(self) -> None:
        """Ask the loop to stop at the next step (best effort)."""
        ...


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Records of a JSON-lines file (blank lines skipped)."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_dummy_safetensors(path: Path, step: int, values: list[float]) -> None:
    """Write a tiny valid safetensors file (one F32 tensor) without needing the safetensors package."""
    data = struct.pack(f"<{len(values)}f", *values)
    header = {
        "__metadata__": {"format": "mock", "step": str(step)},
        "lora_a.weight": {"dtype": "F32", "shape": [len(values)], "data_offsets": [0, len(data)]},
    }
    raw = json.dumps(header, separators=(",", ":")).encode("utf-8")
    raw += b" " * (-len(raw) % 8)  # header padded to 8 bytes, as the format recommends
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + data)


def hyperparam(config: dict[str, Any], key: str, default: Any) -> Any:
    """A hyperparameter from config["hyperparams"], falling back to a default."""
    return (config.get("hyperparams") or {}).get(key, default)


class MockTrainer:
    """Deterministic fake: a smoothly decreasing train loss, val loss with a late uptick, dummy adapters.

    `config["mock"]` may set `steps`, `step_delay_ms` and `fail` (`oom`, `download`,
    `not_apple_silicon`, `error`) so tests can exercise every error class through the real worker process.
    """

    def __init__(self) -> None:
        self._cancel = threading.Event()
        self.run_dir: Path | None = None
        self.config: dict[str, Any] = {}

    def prepare(self, run_dir: Path, config: dict[str, Any]) -> None:
        """Check the rendered training data exists and read the mock settings."""
        self.run_dir = run_dir
        self.config = config
        train = run_dir / "data" / "train.jsonl"
        if not train.is_file() or not read_jsonl(train):
            raise ValueError(f"No training data at {train}")
        fail = (config.get("mock") or {}).get("fail")
        if fail == "not_apple_silicon":
            raise NotAppleSiliconError("MLX requires Apple Silicon (simulated)")
        if fail == "download":
            raise DownloadError(f"Could not download {config.get('hf_repo')} (simulated)")

    def train(self, emit: Emit) -> TrainResult:
        """Emit a decreasing loss curve; save a checkpoint at each validation step."""
        assert self.run_dir is not None, "prepare() first"
        mock = self.config.get("mock") or {}
        steps = int(mock.get("steps", 20))
        delay = float(mock.get("step_delay_ms", 50)) / 1000
        epochs = int(hyperparam(self.config, "epochs", 2))
        val_every = max(1, steps // 5)
        ckpt_dir = self.run_dir / "checkpoints"
        ckpt_dir.mkdir(exist_ok=True)
        emit(
            {"type": "progress", "phase": "download", "progress": 1.0, "message": "base model cached (mock)"}
        )
        history: list[dict[str, Any]] = []
        for step in range(1, steps + 1):
            if self._cancel.is_set():
                raise TrainingCancelled()
            if delay:
                time.sleep(delay)
            if mock.get("fail") == "oom" and step == max(1, steps // 2):
                raise RuntimeError("[metal::malloc] Attempting to allocate 8589934592 bytes: out of memory")
            if mock.get("fail") == "error" and step == max(1, steps // 2):
                raise ValueError("simulated failure")
            frac = step / steps
            train_loss = round(0.15 + 2.0 * math.exp(-4 * frac), 6)
            event: dict[str, Any] = {
                "type": "metric",
                "step": step,
                "total_steps": steps,
                "epoch": min(epochs, 1 + int((step - 1) * epochs / steps)),
                "train_loss": train_loss,
            }
            if step % val_every == 0 or step == steps:
                # Val loss falls, then rises a little at the end (mild overfit), so "best" is not always last.
                val_loss = round(0.25 + 2.0 * math.exp(-4 * frac) + 0.3 * max(0.0, frac - 0.8) ** 2 * 10, 6)
                ckpt = ckpt_dir / f"step-{step}.safetensors"
                write_dummy_safetensors(ckpt, step, [val_loss, train_loss, float(step), 0.0])
                event.update(val_loss=val_loss, checkpoint=str(ckpt))
            history.append(event)
            emit(event)
        return TrainResult(steps=steps, history=history)

    def cancel(self) -> None:
        """Stop before the next step."""
        self._cancel.set()


class MLXTrainer:  # pragma: no cover - needs Apple Silicon, mlx and mlx-vlm; covered by the manual smoke run
    """LoRA/QLoRA fine-tuning with mlx-vlm, loss masked to the assistant (JSON answer) tokens.

    mlx and mlx_vlm are imported in prepare(), never at module import, so tests and mock runs never load MLX.
    The mlx-vlm API churns; everything version-specific stays in this class (pinned in requirements-mlx.txt).
    """

    def __init__(self) -> None:
        self._cancel = threading.Event()
        self.run_dir: Path | None = None
        self.config: dict[str, Any] = {}

    def prepare(self, run_dir: Path, config: dict[str, Any]) -> None:
        """Check the platform, import MLX, download/load the base model and apply LoRA layers."""
        if platform.system() != "Darwin" or platform.machine() != "arm64":
            raise NotAppleSiliconError("MLX training needs an Apple Silicon Mac with native arm64 Python")
        import mlx.core as mx  # noqa: PLC0415
        import mlx.optimizers as optim  # noqa: PLC0415
        from huggingface_hub import snapshot_download  # noqa: PLC0415
        from mlx_vlm import load  # noqa: PLC0415
        from mlx_vlm.trainer.peft.utils import get_peft_model  # noqa: PLC0415  (mlx-vlm 0.8.x)

        self.run_dir, self.config = run_dir, config
        self._mx, self._optim = mx, optim
        try:
            local_path = snapshot_download(config["hf_repo"])
        except Exception as exc:
            raise DownloadError(f"Could not download {config['hf_repo']}: {exc}") from exc
        self.model, self.processor = load(local_path)
        modules = ["q_proj", "k_proj", "v_proj", "o_proj"]
        self.model = get_peft_model(
            self.model,
            modules,
            rank=int(hyperparam(config, "lora_r", 8)),
            alpha=float(hyperparam(config, "lora_alpha", 16)),
            dropout=0.05,
            verbose=False,
        )
        # mlx-vlm's own LoRA settings (keys, rank, scale, base quantization). The worker merges them into
        # adapter_config.json; mlx_vlm.load(adapter_path=...) needs them to rebuild the adapter for inference.
        (run_dir / "mlx_adapter_config.json").write_text(
            json.dumps(self.model._vlm_adapter_config, indent=2), encoding="utf-8"
        )
        self.train_rows = read_jsonl(run_dir / "data" / "train.jsonl")
        val = run_dir / "data" / "val.jsonl"
        self.val_rows = read_jsonl(val) if val.is_file() else []

    def _encode(self, record: dict[str, Any]) -> tuple[Any, Any]:
        """Tokens of the full chat and a mask that is 1 only on the assistant answer tokens."""
        from mlx_vlm.prompt_utils import apply_chat_template  # noqa: PLC0415
        from mlx_vlm.utils import prepare_inputs  # noqa: PLC0415

        messages = record["messages"]
        prompt_text = apply_chat_template(self.processor, self.model.config, messages[:-1], num_images=1)
        answer = messages[-1]["content"][0]["text"]
        max_pixels = int(hyperparam(self.config, "max_pixels", 401408))
        inputs = prepare_inputs(
            self.processor, images=record["images"], prompts=prompt_text + answer, max_pixels=max_pixels
        )
        # The answer is the tail of the sequence. Counting prompt tokens from the text would be wrong: the
        # processor expands the one image placeholder into hundreds of image tokens.
        answer_len = len(self.processor.tokenizer.encode(answer, add_special_tokens=False))
        ids = inputs["input_ids"]
        mask = self._mx.arange(ids.shape[1]) >= ids.shape[1] - answer_len
        return inputs, mask

    def _loss(self, model: Any, inputs: dict[str, Any], mask: Any) -> Any:
        """Next-token cross-entropy averaged over assistant tokens only (prompt and image tokens masked)."""
        import mlx.nn as nn  # noqa: PLC0415

        mx = self._mx
        ids = inputs["input_ids"]
        extra = {k: v for k, v in inputs.items() if k not in ("input_ids", "pixel_values", "attention_mask")}
        logits = model(ids[:, :-1], inputs.get("pixel_values"), **extra).logits
        weights = mask[1:].astype(mx.float32)
        ce = nn.losses.cross_entropy(logits, ids[:, 1:], reduction="none")
        return (ce * weights).sum() / mx.maximum(weights.sum(), 1)

    def train(self, emit: Emit) -> TrainResult:
        """Masked-loss training loop with periodic validation and adapter checkpoints."""
        import mlx.nn as nn  # noqa: PLC0415
        from mlx.utils import tree_flatten  # noqa: PLC0415

        mx, optim = self._mx, self._optim
        assert self.run_dir is not None
        epochs = int(hyperparam(self.config, "epochs", 2))
        grad_accum = int(hyperparam(self.config, "grad_accum", 8))
        optimizer = optim.AdamW(learning_rate=float(hyperparam(self.config, "lr", 1e-4)))
        loss_and_grad = nn.value_and_grad(self.model, self._loss)
        total = max(1, epochs * len(self.train_rows) // grad_accum)
        val_every = max(1, total // 10)
        ckpt_dir = self.run_dir / "checkpoints"
        ckpt_dir.mkdir(exist_ok=True)
        history: list[dict[str, Any]] = []
        step, accum, grads_sum, loss_sum = 0, 0, None, 0.0
        self.model.train()
        for epoch in range(1, epochs + 1):
            for record in self.train_rows:
                if self._cancel.is_set():
                    raise TrainingCancelled()
                inputs, mask = self._encode(record)
                loss, grads = loss_and_grad(self.model, inputs, mask)
                grads_sum = grads if grads_sum is None else _tree_add(grads_sum, grads)
                loss_sum += float(loss)
                accum += 1
                if accum < grad_accum:
                    continue
                optimizer.update(self.model, _tree_scale(grads_sum, 1 / accum))
                mx.eval(self.model.parameters(), optimizer.state)
                step += 1
                event: dict[str, Any] = {
                    "type": "metric",
                    "step": step,
                    "total_steps": total,
                    "epoch": epoch,
                    "train_loss": loss_sum / accum,
                }
                accum, grads_sum, loss_sum = 0, None, 0.0
                if step % val_every == 0 or step == total:
                    event["val_loss"] = self._validate()
                    ckpt = ckpt_dir / f"step-{step}.safetensors"
                    adapters = dict(tree_flatten(self.model.trainable_parameters()))
                    mx.save_safetensors(str(ckpt), adapters)
                    event["checkpoint"] = str(ckpt)
                history.append(event)
                emit(event)
        return TrainResult(steps=step, history=history)

    def _validate(self) -> float:
        self.model.eval()
        losses = [float(self._loss(self.model, *self._encode(r))) for r in self.val_rows[:50]]
        self.model.train()
        return sum(losses) / len(losses) if losses else float("nan")

    def cancel(self) -> None:
        """Stop before the next step."""
        self._cancel.set()


def _tree_add(a: Any, b: Any) -> Any:  # pragma: no cover - MLX path
    from mlx.utils import tree_map  # noqa: PLC0415

    return tree_map(lambda x, y: x + y, a, b)


def _tree_scale(a: Any, factor: float) -> Any:  # pragma: no cover - MLX path
    from mlx.utils import tree_map  # noqa: PLC0415

    return tree_map(lambda x: x * factor, a)


def get_trainer(backend: str, mock: bool) -> Trainer:
    """MockTrainer when mock, else the backend named in config (`mlx`)."""
    if mock:
        return MockTrainer()
    if backend == "mlx":
        return MLXTrainer()
    raise ValueError(f"Unknown training backend {backend!r}")
