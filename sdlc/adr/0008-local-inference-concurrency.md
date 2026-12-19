# ADR-0008: Single resident local model, inference lock, no local inference during training on small tiers

Status: accepted
Date: 2026-12-19 · Change: sdlc/changes/2026-12-19-ocr-studio

## Context
On the reference 16 GB Mac, a 2B 4-bit VLM in the server plus a QLoRA training process in the worker will not
both fit in unified memory. MLX generation is not designed for concurrent calls on one model. The Playground,
eval and CLI can all request local predictions, possibly for different adapters.

## Options considered
1. **One resident `(base, adapter)` pair, a global `threading.Lock` around generation, and swap on a different
   model id. While training runs on tiers below `inference.local_during_training_min_gb` (default 48), unload
   the model and refuse local inference with 409.**
   - Safe on 16 GB and simple.
   - The cost: you cannot OCR locally while training on small machines. Claude still works.
2. **Allow local inference during training on all tiers.** More convenient, but there is a real OOM risk that
   could kill the training run (or the server) on 16 to 24 GB tiers.
3. **An LRU cache of several models with a request queue.** Faster switching between models, but multiplies
   memory use. That is premature for one user.

## Decision
Option 1.
- The threshold is configurable.
- The UI disables local models with the reason "training in progress" (from `/api/system` busy state).
- An eval that includes a local model, started during training on a small tier, is refused with 409 at creation
  rather than failing halfway.

## Consequences
- Predictable memory, and the DoD order (baseline eval, then train, then eval) is unaffected.
- Switching between the base model and a run adapter costs one reload (seconds).
- Eval latency numbers are not polluted by concurrent local generations.

## Revisit when
- Users routinely want to compare models while training, or machines of 48 GB or more are the norm (then lower
  the threshold).
- `mlx-vlm` supports hot-swapping adapters on a loaded base (then keep the base resident and swap only
  adapters).
