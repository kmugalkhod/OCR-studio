# ADR-0004: `Trainer` interface lives inside the worker

Status: accepted
Date: 2026-12-19 · Change: sdlc/changes/2026-12-19-ocr-studio

## Context
The brief requires training behind a `Trainer` interface (`prepare`, `train`, `cancel`) so a CUDA backend
(transformers plus peft) can be added by config later. NFR-8 forbids abstractions beyond this one. `mlx-vlm`'s
trainer API churns, and if it cannot mask prompt tokens, a thin wrapper computes the masked loss.

## Options considered
1. **Interface in the worker process.** The worker loads the `Trainer` named by `training.backend` (or `mock`).
   The server knows only the process and the stdout protocol. Backends are swappable without touching the
   server, but the interface is invisible to server-side tests (they see the protocol instead).
2. **Interface in the server, with the backend choosing in-process or subprocess.** More flexible, but it mixes
   process management into each backend and duplicates the cancel logic.
3. **No interface: `train_worker.py` calls mlx-vlm directly.** Least code, but it violates the brief, and every
   mock path would need monkeypatching inside MLX code.

## Decision
Option 1. `core/trainer.py` defines a small `Protocol` or ABC:
- `prepare(run_dir, config) -> None`
- `train(emit: Callable[[dict], None]) -> TrainResult`
- `cancel() -> None` (best-effort: sets a flag that the train loop checks between steps; SIGTERM is the backstop)

The implementations are `MlxTrainer` (lazy-imports `mlx`/`mlx_vlm` and masks loss to assistant tokens) and
`MockTrainer` (a deterministic decreasing loss that writes a dummy adapter). The worker installs a SIGTERM
handler that calls `cancel()`, so a cancelled run can flush `metrics.json` and `train.log`.

## Consequences
- A CUDA backend means one new class plus a config value. Nothing changes in the server or protocol.
- `mlx-vlm` API changes are contained in `MlxTrainer`, with the version pinned in `requirements-mlx.txt`.
- The `emit` callback maps one-to-one onto stdout JSON lines, so a backend cannot bypass the protocol.

## Revisit when
- A second real backend is added and the three methods prove too narrow (for example, resume from checkpoint).
