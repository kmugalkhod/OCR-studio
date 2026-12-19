# Intent: OCR Studio MVP

Author: Kunal Mugalkhod · Date: 2026-12-19 · Status: accepted · Record: spec/build-brief.md

<!-- Status: accepted -> accepted | rejected. Only the product owner changes it. -->

## Problem
An ML/GenAI engineer with their own documents (receipts, invoices, forms) has no simple, local way to turn them
into a fine-tuned small vision-language model that returns structured JSON — and to prove, with honest numbers,
how it compares to the base model and to a frontier API (Claude) on accuracy, latency and cost. Today that means
stitching together notebooks, MLX scripts, ad-hoc metrics and screenshots by hand. Users with documents but no
labels are stuck before they start.

## Proposed outcome
A local-first web app, **OCR Studio**, that runs on an Apple Silicon Mac with one command (`python run.py`,
port 8000) and lets the builder, in a polished SaaS-quality React UI:
1. **US1** create a dataset from a zip (`images/` + `labels.jsonl`, PNG/JPG/PDF), define the output schema, see a
   validation report, with a locked test split; or one-click import the CORD-v2 receipts sample. The sample
   loader reads the copy the builder already downloaded at `dataset/cord-v2/data/*.parquet` (HF snapshot of
   `naver-clova-ix/cord-v2`: 800 train / 100 validation / 100 test rows, columns `image` + `ground_truth` JSON,
   official splits kept, test = locked) and downloads from Hugging Face only if that folder is missing. The path
   is set in `config.yaml`.
2. **US2** run OCR with the base model, Claude (via LiteLLM) or a trained run and get schema-validated JSON,
   latency and tokens — in a Playground and via `POST /api/ocr`.
3. **US3** evaluate up to 3 models on the locked test split: per-field P/R/F1 (normalised, multiset lists),
   valid-JSON %, micro-F1, latency mean/P95, throughput, cost/1k docs; leaderboard, per-field chart, worst
   samples, exported markdown + PNG report. Works before any training code exists.
4. **US4** fine-tune with LoRA/QLoRA on MLX (`mlx-vlm`) with hardware-tier auto-detect, a background subprocess,
   live SSE loss/log streaming, cancel, and runs saved under `runs/<run_id>/`.
5. **US5** auto-label an images-only dataset with Claude (schema suggestion, cost estimate, double-pass confidence,
   pause/resume), review low-confidence rows with keyboard shortcuts, verify the test split, then train.

## Affected users and systems
- Builder (primary): an engineer on their own M1–M4 Mac. Viewer: someone watching a demo upload an image.
- Single local user, no auth. External systems: Hugging Face (model + CORD download), a LiteLLM proxy
  (OpenAI-compatible) fronting Claude. Local filesystem + SQLite for storage.

## Constraints
- Local-first: no data leaves the machine except explicit Claude baseline / auto-label calls.
- Stack is fixed by the brief: Python + FastAPI + Pydantic v2 + sse-starlette; React 18 + TS + Vite + Tailwind +
  shadcn/ui + TanStack Query + Recharts; `mlx-vlm` / `mlx` / `pymupdf`; `openai` SDK → LiteLLM.
- One prompt template shared by training and inference. Test split locked, human-verified, never trained on.
- Config over code (`config.yaml`) for models, memory tiers and prices. Trainer behind a `Trainer` interface.
- All backend tests run without MLX/GPU/network (ML mocked; `MOCK_MODELS=1`), so CI can run on Linux.
- UI quality is a feature: dark/light, empty/loading/error states on every page.
- Never commit model weights, datasets or `.env` (`dataset/` — 2.1 GB of CORD parquet — is git-ignored).

## Out of scope
Multi-user, auth, cloud deployment, distributed job queue, bounding boxes / layout output, full-model
fine-tuning, CUDA/Windows/Linux training (interface only).

## Success measure
- Definition of done from the brief: `python run.py` → load CORD → OCR with base + Claude → baseline eval →
  2-epoch training with live loss chart → eval base vs trained vs Claude → export report, all from the UI.
- Backend unit + API tests pass without MLX; Playwright E2E passes with `MOCK_MODELS=1`; frontend builds and lints
  clean; README quickstart works from a clean clone.
- Quality gates in eval: trained model valid-JSON ≥ 95%, trained micro-F1 > base micro-F1, every schema field
  reported.

## Open questions
- ASSUMED: Python 3.11+ (this Mac has 3.13; the code targets ≥ 3.11 and is tested on 3.13).
- ASSUMED: one change delivers US1–US5 in order; the team builds stories in that order on one `team/` branch.
- Decided by Kunal Mugalkhod (intent gate): use the already-downloaded CORD-v2 at `dataset/cord-v2/data/`.
- ASSUMED: CORD's official train/validation/test splits are used as-is (no re-split); the 100-row test split is locked.
- ASSUMED: real MLX training and real Claude calls are verified manually on the Mac (the
  `smoke` path); automated verification in this loop uses mocked models (`MOCK_MODELS=1`), because no LiteLLM
  credentials are configured here and a real training run takes a long time.
- ASSUMED: the dev machine here (Apple M4, 16 GB) is the reference "16 GB tier" for US4.
