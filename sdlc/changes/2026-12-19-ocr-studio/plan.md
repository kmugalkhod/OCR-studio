# Plan: OCR Studio MVP

From: spec.md (d728601) · Status: accepted · Accepted by: Kunal Mugalkhod
Architecture: sdlc/ARCHITECTURE.md (approved, 0280488) — the plan builds inside it; ADR numbers below refer to sdlc/adr/.

<!-- Status: draft -> accepted (engineer; tech lead for higher-risk) -> implemented.
     Keep this file in sync with the code: a deviation updates plan.md in the same commit. -->

## Files that change
All new (greenfield). Grouped by component from ARCHITECTURE.md.

**Root**
- `run.py` — new — single entry: build `frontend/dist` if missing, start uvicorn on `config.server.host:port` (FR-1).
- `config.yaml` — new — every key group in ARCHITECTURE.md "Configuration" (FR-2).
- `.env.example` — new — `LLM_BASE_URL`, `LLM_API_KEY`, `BASELINE_MODEL`, `MOCK_MODELS`, `OCR_STUDIO_CONFIG`.
- `.gitignore` — new — virtualenvs, `node_modules/`, Python caches, `sdlc.yaml`, `.env`, `data/`, `frontend/dist/`, `*.safetensors`, `.sdlc/worktrees/`, `dataset/`.
- `pyproject.toml` — new — ruff config (line length 110, py311 target) and pytest config (`testpaths`, `pythonpath=backend`).
- `README.md` — new — setup, memory tiers, 5-minute CORD quickstart, screenshots placeholder, Results section (NFR-9).
- `Makefile` — new — `smoke`, `e2e`, `dev` convenience targets.

**Backend (`backend/`)**
- `requirements.txt`, `requirements-dev.txt`, `requirements-mlx.txt` — new — see Dependencies (ADR-0007).
- `app/main.py` — new — app factory `create_app()`, lifespan (registry init, job manager start/recovery, shutdown kills worker group), TrustedHost + Origin check middleware, routers under `/api`, SPA static + `index.html` fallback.
- `app/core/config.py` — new — load `config.yaml` (+ `OCR_STUDIO_CONFIG`), `.env`, typed Pydantic settings, `mock_mode()`.
- `app/core/registry.py` — new — sqlite3, WAL, per-thread connections, tables + indexes, CRUD helpers; no UPDATE path touches `split` (ADR-0001).
- `app/core/schema.py` — new — schema template → validator, field paths + types (FR-13).
- `app/core/normalize.py` — new — value normalisation (currency, comma/space/dot thousands, numeric equality) and flatten to a `(path, value)` multiset (FR-30).
- `app/core/data.py` — new — Dataset service: zip import (sanitised, limits), PDF → PNG (per-file, per-import and per-page pixel caps), seeded splits (80/10/10 or images-only test pick FR-56), validation report, dataset hash, dataset reads (`list_datasets`, `get_template`, `dataset_report`, `training_readiness`) (FR-10..15).
- `app/core/review.py` — new — Dataset service: row reads, row PATCH (accept/edit, refuses a missing-image row), review queue order, row image path (FR-17, FR-54, FR-55).
- `app/core/training_data.py` — new — training-data builder that asserts no test rows, writes the run dir inputs (FR-43).
- `app/core/samples.py` — new — CORD import from local parquet (pyarrow), flatten, HF fallback (FR-16).
- `app/core/hardware.py` — new — chip/memory/Apple Silicon/Metal probe; tier pick from config (FR-40).
- `app/core/prompting.py` — new — the single prompt template + `PROMPT_VERSION`; JSON repair (FR-20, FR-22, ADR-0006).
- `app/core/infer.py` — new — model-id resolver, MLX predictor (lazy import), cache + lock, 409 during training on small tiers (FR-21, FR-24, ADR-0008).
- `app/core/baseline.py` — new — Claude client via `openai` SDK: OCR, schema suggest, label; backoff on 429/5xx.
- `app/core/mocks.py` — new — `MockPredictor` (gold lookup by image content hash, per-model perturbation), `MockClaude` (ADR-0005).
- `app/core/evaluate.py` — new — Eval job (owns `data/reports/<eval_id>/`; evals rows go through `core/jobs.py`): metrics, latency P95, throughput, cost, deltas, gates, worst samples, report.md + chart.png (FR-30..36).
- `app/core/jobs.py` — new — job manager singleton: training FIFO single slot, subprocess spawn in new process group under `caffeinate -i`, stdout reader, event log with `seq` (persisted as `jobs.last_seq`) + Condition, pause/cancel flags (pause/resume only for resumable kinds), startup recovery (ADR-0002, ADR-0003); owns the `runs`, `evals` and `jobs` tables (`insert_run`, `create_run`, `get_run`, `list_runs`, `finished_runs`, `training_running`, `latest_job_id`, `active_job_id`, `create_eval_record`, `set_eval_status`, `get_eval`, `list_evals`).
- `app/core/autolabel.py` — new — estimate, double-pass labelling with bounded pool, confidence flags, resumable, teacher accuracy (FR-51..58).
  Estimate and job take an optional body `{scope: unlabeled|all, limit}`: `unlabeled` (default when rows still need labels) labels rows without any label; `all` (default otherwise, e.g. CORD) also runs Claude on human-labelled rows for teacher accuracy, writing only `claude_fields_json`. `est_minutes` uses the new `autolabel.est_seconds_per_call` config key. The runner is registered in the app lifespan before startup recovery.
- `app/core/trainer.py` — new — `Trainer` protocol, `MLXTrainer` (mlx-vlm LoRA wrapper with assistant-only loss mask), `MockTrainer`, `get_trainer(backend, mock)` (ADR-0004).
- `app/train_worker.py` — new — `python -m app.train_worker --run-dir … [--mock]`; JSON-lines events; best adapter by val loss; error classification (FR-42..45).
- `app/cli.py` — new — `eval` and `smoke` commands (FR-38).
- `app/api/{system,datasets,dataset_upload,samples,review,ocr,models,evals,runs,autolabel,jobs}.py` + `app/api/sse.py` (shared SSE generator over the event log) — new. `app/`, `app/api/` and `app/core/` are namespace packages (no `__init__.py`); `main.py` includes the `router` of every `app.api` module. Routers own no SQL: they call the Dataset service, Job manager and Eval service.
- `tests/` — new — see Tests that prove it; `tests/fixtures/` holds the golden metric fixture and `zipfactory.py` (zips, PNG/JPG/PDF bytes); images, zips and parquet files are generated at runtime; `tests/eval_fixtures.py` builds eval datasets.

**Frontend (`frontend/`)**
- `package.json`, `vite.config.ts` (proxy `/api` → 8000), `tsconfig*.json`, `tailwind.config.ts`, `postcss.config.js`, `eslint.config.js`, `index.html`, `components.json` (shadcn) — new.
- `src/main.tsx`, `src/App.tsx` (router + layout; pages discovered with `import.meta.glob('./pages/*.tsx')`, each page exports its `route`), `src/index.css` (Tailwind + design tokens from DESIGN.md, dark/light).
- `src/lib/api.ts` (typed fetch client), `src/lib/api-types.ts` (generated by `npm run gen:api` from `/api/openapi.json`, committed), `src/lib/sse.ts` (EventSource hook with Last-Event-ID), `src/lib/{pages,runs,sections,system,theme,utils}.ts`; unit tests `src/lib/{api,pages,runs,sse}.test.ts` run with `node --test` (`npm test`).
- `src/components/ui/*` (shadcn: badge, button, card, dialog, input, label, progress, select, skeleton, slider, sonner, switch, table, tabs, tooltip), `src/components/{AppShell, Sidebar, TopBar, HardwareBadge, ThemeToggle, EmptyState, ErrorState, JsonViewer, JsonEditor, ImageViewer, Dropzone, LossChart, LogConsole, Leaderboard, FieldF1Chart, JsonDiff, StatusChip, ModelPicker, AutoLabelPanel, FieldForm, GatesBanner, HyperparamForm, OcrResultCard, RunsTable, ThumbnailGrid, TierCard, UploadDialog, ValidationReportTable}.tsx`.
- `src/pages/{Datasets, DatasetDetail, LabelReview, Playground, Train, Evaluate}.tsx`.
- `e2e/` — `playwright.config.ts` (webServer: `MOCK_MODELS=1 python run.py --port 8611` with a temp data dir), `e2e/dod.spec.ts` (AC-15, the whole flow in one test), per-page specs `e2e/{datasets,evaluate,label-review,playground,shell,train,qa-datasets-mobile,qa-playground-mobile}.spec.ts`, `e2e/helpers.ts`; screenshots to `e2e/artifacts/`.

**Design** — `DESIGN.md`, `PRODUCT.md`, `sdlc/changes/2026-12-19-ocr-studio/design/{mockup.html, design-notes.md}` (designer task D-1, team mode).

## Dependencies
Manifests: `backend/requirements*.txt`, `frontend/package.json`. Installed only by `python3 .sdlc/bin/sdlc.py verify` (setup step).
- `backend/requirements.txt`: `fastapi>=0.115.3,<1`, `uvicorn[standard]>=0.30,<1`, `pydantic>=2.7,<3`, `sse-starlette>=2.1,<3`,
  `python-multipart>=0.0.18`, `pyyaml>=6,<7`, `python-dotenv>=1.0,<2`, `pillow>=10.4`, `pymupdf>=1.24,<2`, `pyarrow>=16`,
  `openai>=1.40,<3`, `matplotlib>=3.8,<4`, `huggingface_hub>=0.24,<2` (CORD fallback + model cache).
- `backend/requirements-dev.txt`: `-r requirements.txt`, `pytest>=8,<9`, `httpx>=0.27,<1`, `ruff>=0.6,<1`.
- `backend/requirements-mlx.txt` (optional, Apple Silicon only, never in CI): `mlx>=0.18`, `mlx-vlm>=0.1.26` (pinned to an
  exact version once installed and verified on the Mac).
- `frontend/package.json` deps: `react@^18.3`, `react-dom@^18.3`, `react-router-dom@^6.26`, `@tanstack/react-query@^5`,
  `recharts@^2.12`, `react-dropzone@^14`, `lucide-react`, `sonner@^1` (toasts), `@uiw/react-codemirror@^4` +
  `@codemirror/lang-json@^6` (JSON editor), `class-variance-authority`, `clsx`, `tailwind-merge`, `@radix-ui/react-*`
  (shadcn primitives used), `tailwindcss-animate`.
- devDeps: `vite@^5`, `@vitejs/plugin-react@^4`, `typescript@~5.6` (5.6 lets `tsc -b` build the Vite template's non-composite project references), `tailwindcss@^3.4`, `postcss`, `autoprefixer`,
  `eslint@^9`, `typescript-eslint@^8`, `eslint-plugin-react-hooks@^5`, `eslint-plugin-react-refresh`,
  `openapi-typescript@^7`, `@playwright/test@^1.47`, `@types/react`, `@types/react-dom`, `@types/node`.

## Order of work
Stories follow the brief's order. Each step ends with `python3 .sdlc/bin/sdlc.py verify` green.
Backend and frontend steps of a story can run in parallel once the API contract (route + response model) of
that story is in place.

**S0 — Foundation**
1. Scaffold: manifests, `pyproject.toml`, `config.yaml`, `.env.example`, `app/core/config.py`, `registry.py`,
   `main.py` (`/api/health`, SPA serving, middleware), `run.py`; a smoke API test. Frontend Vite + Tailwind +
   shadcn scaffold that builds and lints; Playwright config. Verify goes green for all four steps.
2. `hardware.py` + `GET /api/system` (FR-5, FR-40); `mocks.py` skeleton; `jobs.py` event log + SSE helper with a
   unit test.
3. Frontend app shell: sidebar, top bar with hardware badge, theme toggle, routing, empty/error/skeleton
   components, API client + `gen:api`, SSE hook — following the approved mockup (D-1).

**S1 — US1 Datasets**
4. `schema.py` (compile, validate, flatten, normalise) + tests.
5. `data.py` zip import / PDF / splits / report / lock / hash + `samples.py` CORD (local parquet, HF fallback) +
   `api/datasets.py` (FR-10..17) + tests.
6. Datasets page, upload dialog, schema editor, Load CORD button, dataset detail (thumbnails, report table).

**S2 — US2 OCR**
7. `prompting.py` + repair; `baseline.py` (Claude); `infer.py` (resolver, MLX lazy predictor, lock, cache);
   `api/ocr.py`, `api/models.py` (FR-20..24) + tests with mocks.
8. Playground page (drop zone, model picker, JSON viewer, badges, latency/tokens, Compare mode).

**S3 — US3 Evaluate**
9. `evaluate.py` metrics + golden fixture (FR-30..32) — fixture written first, by hand.
10. Eval job, reports, gates, worst samples, `api/evals.py`, `cli.py eval` (FR-33..38) + API lifecycle test.
11. Evaluate page (picker, SSE progress, leaderboard with best-per-column, per-field chart, by-type tab, gates
    banner, worst samples with diff, export).

**S4 — US4 Train**
12. `trainer.py` (`Trainer`, `MockTrainer`, `MLXTrainer`), `train_worker.py` JSON-lines protocol, training-data
    builder (assert no test rows), job manager training queue/spawn/cancel/recovery, `api/runs.py` (FR-40..45) +
    tests with the mock worker as a real subprocess.
13. Train page (tier card, hyperparameter form, live run view with loss chart, log console, cancel, runs table).
14. `cli.py smoke`, `Makefile`.

**S5 — US5 Auto-label**
15. `autolabel.py` (suggest, estimate, double-pass job, confidence, pause/resume/cancel, resumable, teacher
    accuracy), images-only import + test pick, row PATCH, review queue, `api/autolabel.py`, `api/jobs.py`
    (FR-50..58) + tests.
16. Label Review page (auto-label panel, split view with zoom/pan, field form with flags, keyboard shortcuts,
    % verified per split).

**S6 — Finish**
17. Playwright DoD spec (AC-15) green against `MOCK_MODELS=1 python run.py`; README with quickstart; regenerate
    `api-types.ts`; final verify.

## Tests that prove it
All backend tests: `MOCK_MODELS=1`, temp `OCR_STUDIO_CONFIG` + data dir per test (fixture in `tests/conftest.py`), no network, no MLX import.
- `tests/test_schema.py` — compile/validate templates, list fields, types, inference from labels. → FR-13.
- `tests/test_normalize.py` (and the thousands cases in `tests/test_qa_jobs.py`) — normalisation (currency, comma/space/dot thousands incl. `60.000` / `Rp 60.000`, decimals, whitespace, null), flatten paths. → FR-30.
- `tests/test_metrics.py` — golden fixture (10 hand-computed pairs) reproduced exactly; list order independence; by-type grouping; P95; cost formula; deltas; gates incl. missing field = failure. → AC-7, AC-9.
- `tests/test_data.py`, `tests/test_qa_s2_datasets.py`, `tests/test_training_data.py` — zip with PNG/JPG/2-page PDF + bad row → report (AC-1); no `images/` → error (AC-2); seeded 80/10/10 deterministic (AC-3); zip-slip, size, PDF page (per file, per import) and pixel limits; training builder excludes test + split cannot change (AC-4); images-only test pick sizes (FR-56).
- `tests/test_samples.py` — CORD flatten from a parquet file generated at runtime (AC-5).
- `tests/test_prompting.py`, `tests/test_qa_t11_repair_edges.py` — template is identical for train and infer for the same schema; repair of fenced JSON, prose + JSON, garbage → invalid (AC-6).
- `tests/test_hardware.py` — tier choice at 15/16/24/48 GB and Intel (AC-10).
- `tests/test_jobs.py`, `tests/test_qa_jobs.py` — event log replay from seq, cap keeps metric/status events, seq survives a restart and SSE reconnects end promptly, pause/resume refused for non-resumable kinds, startup recovery rules. → AC-11.
- `tests/test_trainer.py`, `tests/test_qa_t20_worker_edges.py` — trainer seam, mock worker events, error classification.
- `tests/test_infer.py` — model-id resolution, MLX/mocked predictors, local block. `tests/test_autolabel.py`, `tests/test_qa_t24_*.py` — double pass, flags, resume, teacher accuracy.
- `tests/test_health.py`, `tests/test_api_{system,datasets,upload,ocr,evals,runs,autolabel,review}.py`, `tests/test_qa_t12_ocr.py`, `tests/test_qa_t21_runs.py`, `tests/test_cli.py` — health/system; Host/Origin checks (dev origin only with `OCR_STUDIO_DEV=1`); datasets upload/list/detail/rows/image/schema PUT; `/api/ocr` for `base` and `claude` incl. invalid JSON and PDF pixel cap; `/api/models`; `/api/evals` lifecycle create → SSE → results → samples → report → chart, 409 on unverified test rows, a local block mid-eval fails the eval; runs create → SSE metrics → done → files → listed as model, cancel, late cancel keeps done, running training blocks local OCR with 409, worker env has no LLM credentials; autolabel estimate → job → SSE → pause/resume; PATCH row verify/edit (missing-image row 409); review queue order; routers own no SQL. → AC-1..AC-13.
- `frontend/src/lib/*.test.ts` (`npm test`) — API client errors, page discovery, run helpers, SSE reconnect.
- `frontend/e2e/dod.spec.ts` (Playwright, `npm --prefix frontend run e2e`) — load CORD sample (limit 20) → Playground OCR shows JSON → eval base + Claude → leaderboard + per-field chart → export report downloads → start a run, loss chart updates → screenshots `e2e/artifacts/dod-*.png`. → AC-14, AC-15. Per-page specs cover each page's states.

## Risks
- **Riskiest step: S4 step 12 — real MLX LoRA training with assistant-only loss on Qwen2-VL.** `mlx-vlm`'s trainer API
  changes between versions and may not expose label masking. Mitigation: the `Trainer` seam isolates it; the
  wrapper builds the loss mask itself if needed; the version is pinned after a manual run; mocks keep CI green.
  Real behaviour is verified with `make smoke` on the Mac (not by this loop).
- **16 GB memory** — OOM during training or when inference and training overlap. Mitigation: tier config, ADR-0008
  unload + 409, OOM classified with a suggestion.
- **CORD import time/disk** — 2 GB of images extracted to `data/`. Mitigation: `limit` param; images written once;
  E2E uses a small limit. Disk on this machine has ~9 GB free; worktrees share no `data/`.
- **SSE + threads** — deadlocks or stuck streams. Mitigation: append-only event log with Condition, 200 ms polling,
  terminal status ends the stream, tests read SSE to completion with a timeout.
- **Scope** — 5 stories, 6 pages. Mitigation: build in story order; each story usable before the next.
- **What this could break** — nothing existing (greenfield). Secrets: the API never returns the key; `.env`
  ignored.

## Alternatives considered
- Celery/RQ job queue — rejected (ADR-0003): single local user, in-process is enough.
- ORM (SQLAlchemy) — rejected (ADR-0001): five tables, plain sqlite3 is simpler.
- Running MLX training in-process — rejected (ADR-0002): memory isolation, cancel, and API responsiveness.
- Hand-written TS API types — rejected: spec requires OpenAPI-generated types.
- Monaco editor — rejected for CodeMirror (smaller bundle, enough for JSON).
- Playwright in the `test` verify step — not added: it needs browser downloads; it runs as `npm run e2e` in QA and
  in the DoD check instead.

## Verification target
- `python3 .sdlc/bin/sdlc.py verify` green: setup, `npm run build` (tsc + vite), `pytest -q backend/tests` (all
  pass, no MLX installed), `ruff check backend` + `npm run lint` clean.
- `npm --prefix frontend run e2e` green with `MOCK_MODELS=1`, screenshots in `frontend/e2e/artifacts/`.
- `MOCK_MODELS=1 python run.py` → `GET /api/health` 200; `POST /api/ocr` returns `{fields, valid, latency_ms, model}`;
  eval lifecycle produces `data/reports/<id>/{metrics.json,predictions.jsonl,report.md,chart.png}`.
- Pages match the approved mockup (QA compares screenshots).
- Manual on the Mac (builder): `make smoke` with real models and Claude.

## Deviations
<!-- Appended during build: date — what changed vs the plan — why. -->
- 2026-12-19 — The 409-during-training block lives in `infer.set_local_block(reason)` (unloads the resident model; local ids then raise `InferenceBusyError`); `jobs.py` calls it based on the tier — keeps tier policy in the job manager and the guard in one place (T-11/T-15).
- 2026-12-19 — Normalisation and flattening live in `core/normalize.py` (not `schema.py`), shared by metrics and later by `schema.py` — per the task breakdown (T-16).
- 2026-12-20 — `app/`, `app/api/` and `app/core/` are namespace packages (no `__init__.py`) and `main.py` auto-includes the `router` of every `app.api` module, so feature tasks add routers without touching `main.py`.
- 2026-12-20 — During the build each feature module wrote its own SQL in its router. Final state (review fix round): routers own no data. The Dataset service owns rows and datasets (`core/data.py` reads, new `core/review.py` for row reads, row PATCH and the review queue); the Job manager owns the `runs`, `evals` and `jobs` tables as ARCHITECTURE.md says (`core/jobs.py`: `insert_run`, `create_run`, `get_run`, `list_runs`, `finished_runs`, `training_running`, `latest_job_id`, `active_job_id`, `create_eval_record`, `set_eval_status`, `get_eval`, `list_evals`); the Eval job (`core/evaluate.py`) owns only `data/reports/<eval_id>/` and calls those helpers, as do `cli.py`, `infer.py`, `training_data.py` and `autolabel.py`. `tests/test_api_review.py::test_routers_own_no_sql` keeps SQL out of `app/api`; `tests/test_jobs.py::test_only_the_job_manager_touches_runs_evals_and_jobs_tables` keeps runs/evals/jobs SQL in `core/jobs.py`.
- 2026-12-20 — The training-data builder lives in `core/training_data.py` (not `core/data.py`), keeping the import module focused.
- 2026-12-20 — Dataset routes are split into `api/datasets.py` (read/manage), `api/dataset_upload.py` (zip upload), `api/samples.py` (CORD sample) and `api/review.py` (row PATCH, review queue).
- 2026-12-20 — `App.tsx` discovers pages with `import.meta.glob('./pages/*.tsx')`; each page exports its route, so page tasks do not edit `App.tsx`.
- 2026-12-20 — E2E: per-page specs (`datasets`, `evaluate`, `label-review`, `playground`, `shell`, `train`, two QA mobile specs) plus `dod.spec.ts` (AC-15, one test for the whole definition-of-done flow).
- 2026-12-20 — Backend tests are split into `test_api_*.py` per router plus extra files (`test_normalize`, `test_training_data`, `test_samples`, `test_trainer`, `test_infer`, `test_autolabel`, `test_cli`, `test_health`, QA `test_qa_*`) instead of one `test_api.py`; zips, images, PDFs and parquet fixtures are generated at runtime (`fixtures/zipfactory.py`, `eval_fixtures.py`) rather than committed binaries.
- 2026-12-20 — Extra frontend modules beyond the plan: components `AutoLabelPanel, FieldForm, GatesBanner, HyperparamForm, OcrResultCard, RunsTable, ThumbnailGrid, TierCard, UploadDialog, ValidationReportTable`; lib `pages, runs, sections, system, theme`; `node --test` unit tests in `src/lib/*.test.ts` (`npm test`); `PRODUCT.md` and `DESIGN.md` at the repo root.
- 2026-12-20 — README "Results" stays a placeholder table: it is filled in by the builder after `make smoke` with real models on the Mac (this loop has no MLX or Claude access).
- 2026-12-20 — Review fix round: `jobs.last_seq` column (added on connect when missing) so a rebuilt event log continues its seq after a restart; SSE resets a Last-Event-ID beyond the log and ends at once for a finished job (nothing if the client already has the terminal event, else the latest status).
- 2026-12-20 — Review fix round: pause/resume raise `JobStateError` (409) for kinds outside `RESUMABLE_KINDS` (only autolabel).
- 2026-12-20 — Review fix round: an `InferenceBusyError` mid-eval fails the eval with the reason and the models already scored (also `partial_metrics.json`); `MockPredictor` honours the local block per call like `MLXPredictor`. Failed predictions store the exception type and HTTP status only.
- 2026-12-20 — Review fix round: normalisation reads a single dot-thousands group (`60.000`, `Rp 60.000`, `5.455`) as thousands, consistent with `1.000.000` and `60,000`; a leading-zero (`0.500`) or two-decimal (`12.50`) value stays a decimal. Golden fixture unchanged.
- 2026-12-20 — Review fix round: training calls `infer.training_started/training_finished` (duplicate block logic removed from `jobs.py`); the worker env drops `LLM_API_KEY` and `LLM_BASE_URL`; a run whose worker reported done stays done when a cancel lands late.
- 2026-12-20 — Review fix round: `server.dev_origin` defaults to None and is honoured only with `OCR_STUDIO_DEV=1` (`make dev` sets it). `test_health.py`'s combined origin test is split into "own origin passes" and "dev origin passes only in dev mode". ASSUMED: config.yaml keeps the Vite URL as the dev value; it is dropped at load time unless dev mode is on.
- 2026-12-20 — Review fix round: the default Claude model id moved from `config.py` to `config.yaml` (`baseline.model`); env `BASELINE_MODEL` still overrides. Round 2: `baseline.model` is optional, so a config without a `baseline:` section still starts; the model id resolves as env `BASELINE_MODEL` → `baseline.model` → none, and with none Claude is reported unavailable with that reason (`claude_status`, `/api/system` `baseline.model: null`, `api-types.ts` updated). No model id is hard-coded.
- 2026-12-20 — Review fix round: PDF limits `limits.max_pdf_pages_per_import` (500) and `limits.max_pdf_page_pixels` (16 MP; larger pages render at a lower dpi) in dataset imports and Playground uploads.
- 2026-12-20 — Review fix round: editing fields of a row whose image is missing is a 409 and the row stays invalid.
- 2026-12-20 — Review fix round: the dataset detail page opens on the first split that has rows (images-only imports are all test), which also keeps `qa-datasets-mobile.spec.ts` independent of which dataset another spec created last. `playground.spec.ts` selects the exact model label (run labels contain "Qwen2-VL 2B").
- 2026-12-20 — Dependency floors raised: `fastapi>=0.115.3`, `python-multipart>=0.0.18`.
- 2026-12-20 — Review round 2: a log rebuilt after a restart starts `REBUILD_SEQ_GAP` (1,000,000) past the persisted `jobs.last_seq`, because log, metric and relayed events are not persisted one by one and a client may hold higher seqs; `ctx.progress` persists after its append and the status a rebuild appends is persisted. Test: events sent past the persisted seq, crash without a terminal status, reconnect with the highest seen id → `failed` arrives and the stream ends.
- 2026-12-20 — Review round 2: failed predictions keep the message for local exceptions; provider/HTTP errors (status code, response, or raised by openai/httpx) keep only the type and status.
- 2026-12-20 — ASSUMED: normalisation's single-group dot-thousands rule (`5.455` → 5455, `1.500` → 1500) is the intended trade-off for receipts (CORD/IDR amounts), even though a three-decimal value written with a dot is read as thousands.
- 2026-12-20 — Not done: adding a commented `OCR_STUDIO_DEV=` line to `.env.example`, because this agent's permission settings deny access to `.env*` files. The builder adds it by hand.
