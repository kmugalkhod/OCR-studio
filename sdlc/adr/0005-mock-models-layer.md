# ADR-0005: Mock layer selected by `MOCK_MODELS` at the factory seams

Status: accepted
Date: 2026-12-19 · Change: sdlc/changes/2026-12-19-ocr-studio

## Context
All backend tests and the Playwright E2E must run on Linux CI without MLX, GPU or network (NFR-5). The fakes must
produce different metrics per model, so the eval UI and gates are meaningful. Training must exercise the real
queue, SSE and cancel path.

## Options considered
1. **One env flag, `MOCK_MODELS=1`, read by three factories:**
   - `infer.get_predictor(model_id)` returns `MockPredictor`, which gives the gold label of a known image,
     perturbed deterministically per model id.
   - `baseline.get_claude_client()` returns `MockClaude`, used for OCR, schema suggestion and double-pass
     labelling. It returns deterministic disagreement on some fields.
   - The job manager spawns the real worker subprocess with `--mock`, which selects `MockTrainer`.

   The same code paths run in tests and in production, except the model call itself. The cost is a little mock
   code shipped in the app.
2. **Monkeypatching in pytest only.** No mock code in the app. But the Playwright E2E runs against
   `python run.py`, where pytest fixtures cannot reach, so it would still need a flag.
3. **Fake HTTP servers (a fake LiteLLM) plus a fake mlx package.** Very realistic for Claude, but heavy, and a fake
   `mlx` module is fragile.

## Decision
Option 1. `core/mocks.py` holds `MockPredictor`, `MockClaude` and `MockTrainer`.
- **Selection.** Each factory checks `MOCK_MODELS` once. Production code imports no mock module unless the flag
  is set.
- **Mock predictor input.** It identifies known images by content hash, looked up in the registry. For unknown
  images (Playground uploads) it returns a schema-shaped sample.
- **Pacing.** `mock.step_delay_ms` and `mock.steps` control speed, so tests run fast and E2E shows a visible
  chart.
- **`/api/system`** reports `mock: true`, and the UI shows a "Mock models" badge so screenshots are never
  mistaken for real results.

## Consequences
- The subprocess, protocol, cancel, queueing, SSE and report generation are covered by automated tests. Only the
  MLX numerics and real Claude quality need the manual `smoke` run.
- In mock mode, hardware checks are bypassed for training, so CI on Linux can run the training flow.
- Unit tests can still inject mocks directly for edge cases (for example 429 retries) without the env flag.

## Revisit when
- Mock behaviour starts diverging from real model behaviour in ways tests depend on (for example token counts).
  Then record and replay real responses instead.
