# ADR-0007: MLX as an optional extra with lazy imports

Status: accepted
Date: 2026-12-19 · Change: sdlc/changes/2026-12-19-ocr-studio

## Context
`mlx` and `mlx-vlm` install only on macOS on Apple Silicon. CI runs on Linux, and tests must not need them.
Intel Macs must still run the app, with Claude OCR and eval only.

## Options considered
1. **`backend/requirements.txt` (core, test-safe) plus `backend/requirements-mlx.txt` (pinned `mlx`, `mlx-vlm`),
   or a `pyproject` extra `[mlx]`.**
   - MLX is imported only inside `MlxPredictor` and `MlxTrainer`.
   - `hardware.py` reports availability, and `/api/models` and `/api/system` show the reason when local models
     are unavailable.
   - Install works everywhere, but there are two install lines to document.
2. **A single requirements file with environment markers (`; sys_platform == "darwin" and platform_machine ==
   "arm64"`).** One file, but CI on a Mac runner would pull MLX into tests. Markers also cannot express "the user
   chose not to install it".
3. **A hard dependency on MLX.** The simplest file, but it breaks CI and non-Apple machines.

## Decision
Option 1.
- `run.py` setup installs the MLX file only on darwin/arm64 and warns if it is missing.
- Local model ids are listed but disabled, with a reason, when the import fails or the hardware is unsupported.
- Versions are pinned exactly, because the `mlx-vlm` API churns.

## Consequences
- Tests never import MLX. A test asserts that `import app.main` works with `mlx` absent.
- Two dependency sets to keep in sync. The README documents both.

## Revisit when
- A CUDA backend arrives (add a parallel `requirements-cuda.txt`), or `mlx-vlm` becomes stable enough to relax
  the pins.
