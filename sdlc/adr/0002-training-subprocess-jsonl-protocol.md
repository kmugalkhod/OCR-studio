# ADR-0002: Training as a subprocess with a JSON-lines stdout protocol

Status: accepted
Date: 2026-12-19 · Change: sdlc/changes/2026-12-19-ocr-studio

## Context
LoRA/QLoRA training with `mlx-vlm` takes minutes to hours, uses most of the unified memory, can crash with OOM,
and must be cancellable. It must not block the API (NFR-1), and the UI needs live loss and logs. The Mac must not
sleep while it runs.

## Options considered
1. **Subprocess (`python -m app.train_worker --run-dir ...`) wrapped in `caffeinate -i`, events as one JSON
   object per stdout line.**
   - An OOM or Metal crash kills only the worker.
   - Cancelling means killing the process group, which reliably frees memory.
   - The protocol is easy to test with a fake worker.
   - Costs some process start-up time and a small protocol to keep stable.
2. **Thread in the server process.** Simplest code. But an MLX OOM or segfault takes down the API. Python cannot
   kill a thread for cancel, and memory is not freed until the process exits.
3. **`multiprocessing` with a Queue.** Isolated, but pickling, spawn semantics on macOS and queue lifetime add
   complexity. There is no gain over stdout lines, and it is harder to run the worker by hand.
4. **External job runner (Celery/RQ plus Redis).** Durable, but it is out of scope (no distributed queue) and
   breaks one-command start.

## Decision
Option 1.
- **Inputs are files.** The server prepares `data/runs/<id>/data/{train,val}.jsonl` and `config.json` before
  spawning the worker. The worker never reads SQLite or the dataset folder metadata.
- **Outputs are files.** The worker writes `adapters.safetensors`, the adapter config, `metrics.json` and
  `train.log`, keeping the best checkpoint by val loss.
- **Events go to stdout** (unbuffered, `-u`). Each line is a JSON object with `type` set to `log`, `metric`,
  `progress`, `download`, `status` or `error`. Non-JSON lines are treated as `log`. stderr is captured for error
  classification.
- **Exit codes:** 0 = done, 2 = classified error (preceded by an `error` event with `kind`), anything else =
  failed.
- **Process group.** The worker is started with `start_new_session=True`. Cancel sends SIGTERM to the group, then
  SIGKILL after `training.cancel_grace_s`. `caffeinate -i` is prepended only on macOS.

## Consequences
- Crashes and OOM are contained and reported. The API stays up.
- The worker can be run and debugged by hand on a prepared run folder.
- The test-split guard lives in one place: the server's training-data builder.
- The JSON-lines schema is an internal contract. Its event types are documented in `train_worker.py` and tested
  with the mock worker.
- If the server dies, the worker would be orphaned. Shutdown kills the group, and startup marks stale
  `running` runs as `failed`.

## Revisit when
- Training must survive server restarts (then reattach through a PID file and a tailed log file instead of
  stdout).
- Training moves to a remote or CUDA machine (then the protocol is carried over HTTP or a queue instead of a
  pipe).
