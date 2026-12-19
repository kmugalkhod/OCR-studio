# Spec: OCR Studio MVP

From: intent.md (ab7e2e1) · Status: accepted · Record: spec/build-brief.md
Skills applied: impeccable (UI quality, states, accessibility), sdlc-artifacts

## Summary
A local-first web app for Apple Silicon Macs: create a document dataset (or import the local CORD-v2 sample),
run OCR to structured JSON with a base VLM, Claude (via LiteLLM) or a LoRA-trained run, evaluate models with
per-field metrics and export a report, fine-tune with MLX in a background subprocess with live progress, and
auto-label images-only datasets with Claude followed by human review. One process (`python run.py`) serves the
FastAPI API at `/api` and the React app at `/` on port 8000. `spec/build-brief.md` is the detailed source; this
spec makes it testable and records the decisions.

## Functional requirements

### Platform
- **FR-1** `python run.py [--port N]` builds `frontend/dist` if missing (`npm install && npm run build`), then
  starts uvicorn serving `/api/*` and the SPA at `/` (unknown non-API paths return `index.html`). Default port 8000.
- **FR-2** `config.yaml` holds paths (`data/datasets`, `data/runs`, `data/reports`, `data/registry.db`, the CORD
  local path `dataset/cord-v2/data`), the model catalogue (id, label, kind `local|api`, hf repo, quantisation),
  memory tiers, prices (Mac $/hour, Claude $/M input and output tokens), labelling concurrency and the default
  seed. No model id appears in logic; adding a model is a config edit. `.env.example` lists `LLM_BASE_URL`,
  `LLM_API_KEY`, `BASELINE_MODEL`, `MOCK_MODELS`.
- **FR-3** SQLite registry (`registry.py`) stores datasets, rows, runs, evals and jobs; files live on disk under
  `data/`. Startup creates missing tables and folders.
- **FR-4** `MOCK_MODELS=1` replaces the local VLM, the Claude client and the training worker with deterministic
  fakes (the fake OCR returns the gold label of a known image, perturbed per model, so metrics differ between
  models; the fake trainer emits a decreasing loss curve and writes a dummy adapter). All tests and E2E use it.
- **FR-5** `GET /api/system` returns chip name, unified memory GB, Apple Silicon yes/no, Metal available, the
  selected tier and its default config, baseline configured yes/no, mock mode, and busy state (idle/training).

### US1 — Datasets
- **FR-10** `POST /api/datasets` (multipart: `name`, `zip`, optional `schema` JSON) imports a zip with `images/`
  and optional `labels.jsonl`. PNG/JPG kept; each PDF page becomes a PNG row (`<name>_p<N>.png`, via PyMuPDF).
  Paths in the zip are sanitised (no absolute paths, no `..`; zip-slip rejected); max upload size from config.
- **FR-11** A bad layout (no `images/` folder or no supported files) is rejected with HTTP 400 and a message
  naming what was expected.
- **FR-12** `labels.jsonl` lines `{"image", "fields", "split"?}`. Rows without `split` are split 80/10/10 with the
  configured seed (deterministic). A labels file referencing a missing image is reported as an invalid row.
- **FR-13** The schema is a JSON template of fields, e.g. `{"menu":[{"name":"text","count":"number","price":"number"}],
  "subtotal":"number","tax":"number","total":"number"}`. Leaf values name the field type: `text`, `number`,
  `date`. A list of objects is a list field (its leaves have type `list item` for grouping). The schema compiles
  to a validator; the schema editor validates the template itself.
- **FR-14** Every label is validated; the import returns a report: total, per-split counts, invalid rows with
  row number, image and reason. Invalid rows are saved (flagged) and never block saving; invalid rows are
  excluded from training and evaluation.
- **FR-15** The test split is locked at creation: no API changes a row's split to or from `test`, and the
  training data builder never reads test rows (asserted in code and tests).
- **FR-16** `POST /api/datasets/sample/cord` imports CORD-v2 from the local parquet files (columns `image` bytes,
  `ground_truth` JSON with `gt_parse`), keeping official splits (800/100/100); falls back to Hugging Face
  download if the folder is missing. Flattening: `menu[]` items → `{name: nm, count: cnt, price: price}`;
  `sub_total.subtotal_price` → `subtotal`; `sub_total.tax_price` → `tax`; `total.total_price` → `total`; a
  dict-valued `menu` is treated as a one-item list; missing values become `null`. Optional `limit` param (E2E uses
  a small one). Re-importing when a `cord` dataset exists returns the existing one.
- **FR-17** `GET /api/datasets`, `GET /api/datasets/{id}` (stats, schema, report, % verified per split),
  `GET /api/datasets/{id}/rows?split=&status=&limit=&offset=`, `GET /api/datasets/{id}/rows/{row_id}/image`,
  `PUT /api/datasets/{id}/schema` (re-validates all rows), `DELETE /api/datasets/{id}`.

### US2 — OCR
- **FR-20** One prompt template (`prompting.py`) built from the schema is used by inference, Claude, auto-label
  and training data. It instructs the model to return only JSON matching the template.
- **FR-21** `POST /api/ocr` (multipart `file` image/PDF first page, `model_id`, optional `dataset_id` for the
  schema; without one the default CORD schema is used) → `{fields, raw, valid, errors, latency_ms, tokens, model}`.
- **FR-22** JSON repair: parse; on failure strip markdown fences / take the outermost `{…}` and parse again; still
  invalid → `fields: null, raw: <text>, valid: false`. Parsed JSON that fails the schema → `valid: false` with
  `errors`.
- **FR-23** `GET /api/models` lists base models from config, Claude baseline (disabled with reason when
  `LLM_BASE_URL`/`LLM_API_KEY` are missing), and every finished run (`run:<run_id>`).
- **FR-24** Local inference loads the base model (+ optional adapter) through `mlx-vlm`, cached in memory, one
  generation at a time (lock). On a non-Apple-Silicon machine local models are unavailable with a clear reason.

### US3 — Evaluation
- **FR-30** Normalisation: lowercase, trim, collapse whitespace, strip currency symbols (`$ € £ ¥ ₹ Rp`) and
  thousands separators; values that parse as numbers compare numerically (`"1,000.00" == 1000`). `null`/empty
  means "no value" (neither predicted nor gold).
- **FR-31** Matching: each document flattens to a multiset of `(field_path_without_index, normalised value)`
  pairs (`menu.name`, `menu.price`, `total`, …). Per field: TP = multiset intersection size, P = TP/pred count,
  R = TP/gold count, F1 = 2PR/(P+R) (0 when undefined, with counts reported). Micro-F1 pools all fields. Metrics
  are also grouped by field type (`text`, `number`, `date`, `list item`).
- **FR-32** A golden fixture of 10 hand-written gold/pred pairs with hand-computed expected metrics lives in
  `backend/tests/fixtures/`; the metric code reproduces them exactly.
- **FR-33** `POST /api/evals {dataset_id, model_ids[1..3], split:"test", limit?}` → `{eval_id}`; runs as a
  background job; `GET /api/evals/{id}/events` streams SSE `{done, total, model}`; `GET /api/evals/{id}` returns
  metrics.json; `GET /api/evals/{id}/samples?sort=worst&limit=5`; `GET /api/evals/{id}/report` downloads
  report.md; `GET /api/evals/{id}/chart.png`; `GET /api/evals` lists evals.
- **FR-34** Per model: per-field P/R/F1, by-type P/R/F1, micro-F1, valid-JSON %, latency mean/P95, throughput
  docs/min, cost per 1,000 docs (local = Mac $/h × time per doc × 1000; Claude = (in tokens × in price + out
  tokens × out price) per doc × 1000), Δ vs base and Δ vs Claude (micro-F1, latency, cost).
- **FR-35** Outputs in `data/reports/<eval_id>/`: `metrics.json`, `predictions.jsonl` (gold, pred, per-field
  correct), `report.md` (leaderboard, per-field table for every schema field, deltas, quality gates), `chart.png`
  (matplotlib per-field F1 grouped bars).
- **FR-36** Quality gates are evaluated when a trained run is in the eval: trained valid-JSON ≥ 95%, trained
  micro-F1 > base micro-F1, every schema field present in the per-field table. A failed gate marks the eval
  `gates_passed: false` with reasons (shown in UI and report); a missing field is a failure, never skipped.
- **FR-37** Eval refuses to start (HTTP 409 with the count) if the dataset's test split has unverified rows
  (Claude-labelled rows not yet human-verified) or no valid rows.
- **FR-38** CLI: `python -m app.cli eval --dataset <name|id> --models base,claude,<run_id> [--limit N]` prints the
  leaderboard; `python -m app.cli smoke` runs 20 CORD test docs with base + Claude + a 1-epoch run.

### US4 — Training
- **FR-40** Hardware detection (`sysctl machdep.cpu.brand_string`, `hw.memsize`, `platform.machine()`) picks a
  tier from config: ≥48 GB bf16 3B LoRA; 24–48 GB 3B 4-bit QLoRA; 16–24 GB 2B 4-bit QLoRA, batch 1, smaller
  `max_pixels`, gradient checkpointing; <16 GB 2B 4-bit with aggressive downscale + warning; not Apple Silicon →
  training disabled with a clear error (OCR with Claude and eval still work).
- **FR-41** `POST /api/runs {dataset_id, base_model?, hyperparams}` (epochs, lr, lora_r, lora_alpha, batch_size,
  grad_accum, max_pixels; defaults from tier) → run `queued`. One training job runs at a time; others queue.
  `GET /api/runs`, `GET /api/runs/{id}`, `GET /api/runs/{id}/events` (SSE: log lines, step, epoch, train_loss,
  val_loss, progress, eta, status, download progress), `POST /api/runs/{id}/cancel`.
- **FR-42** The worker (`train_worker.py`) runs as a subprocess wrapped in `caffeinate -i` on macOS; it writes
  JSON-lines events to stdout which the job manager parses and re-broadcasts. Status: queued → running →
  done | failed | cancelled. Cancel terminates the process group.
- **FR-43** Training data = train split (valid, labelled rows; unverified Claude labels allowed), validation from
  val split, in the mlx-vlm chat format with the shared prompt template; loss masked to assistant JSON tokens.
  The `Trainer` interface (`prepare`, `train`, `cancel`) has an MLX implementation; a CUDA backend can be added by
  config later.
- **FR-44** `data/runs/<run_id>/` holds `adapters.safetensors` (+ adapter config), `config.json` (hyperparams,
  seed, dataset hash, base model, tier), `metrics.json` (loss history, best val loss/step), `train.log`. The best
  checkpoint by val loss is kept.
- **FR-45** Errors are classified and shown: out-of-memory (suggest lower tier / smaller `max_pixels`), not Apple
  Silicon, model download failure. Base model downloads go to the HF cache, with progress events the first time.

### US5 — Auto-label
- **FR-50** A zip without `labels.jsonl` creates a dataset whose rows are `unlabeled`; schema optional.
- **FR-51** `POST /api/datasets/{id}/schema/suggest` sends 5 sample images to Claude and returns a proposed schema
  template; the user edits it and saves with `PUT …/schema`.
- **FR-52** `POST /api/datasets/{id}/autolabel/estimate` → `{docs, est_input_tokens, est_output_tokens, est_cost_usd,
  est_minutes}` using per-image token estimates and prices from config; counts only rows still needing labels;
  ×2 for the double pass.
- **FR-53** `POST /api/datasets/{id}/autolabel` → job. Concurrency limit (config, default 4); retry with
  exponential backoff on 429/5xx; skip and log a row after 3 failures; schema validation with one repair retry.
  Each row is labelled twice (temperature 0 and 0.7); fields whose normalised values differ are flagged
  `low_confidence`. Saved with `source: "claude"`, `verified: false`, model id, tokens, cost. Finished rows are
  never relabelled; the job is resumable after pause or restart. `POST /api/jobs/{id}/pause|resume|cancel`,
  `GET /api/jobs/{id}/events` (SSE progress, cost so far).
- **FR-54** `PATCH /api/datasets/{id}/rows/{row_id}` `{fields?, verified?}`: accepting sets `verified: true`;
  editing fields sets `verified: true, source: "human"`. Fields are re-validated.
- **FR-55** Review queue `GET /api/datasets/{id}/review-queue?split=` orders unverified rows low-confidence first
  (most flagged fields first), test split first by default.
- **FR-56** For an images-only dataset, the test split is auto-picked: `clamp(round(10%·N), 50, 100)` docs
  (all docs if N < 50), seeded; train/val split the rest 90/10. The UI shows % verified per split.
- **FR-57** Training is allowed once the test split is 100% verified (train/val may stay unverified); eval follows
  FR-37.
- **FR-58** When auto-labelling a dataset that has human labels, the job stores Claude labels alongside and
  reports Claude-vs-human per-field P/R/F1 (`GET /api/datasets/{id}/teacher-accuracy`), without overwriting the
  human labels.

### UI
- **FR-60** React SPA with left sidebar (Datasets, Label Review, Playground, Train, Evaluate) and top bar
  (hardware badge: chip, memory, idle/training; theme toggle). Dark and light mode, persisted.
- **FR-61** Datasets: cards with docs, splits, fields, invalid count, % verified; drag-and-drop zip upload
  (react-dropzone) with name + optional schema; schema JSON editor with live validation; "Load CORD sample";
  detail view with thumbnail grid, validation report table, split stats and schema.
- **FR-62** Label Review: dataset + split picker, auto-label panel (suggest schema, estimate, confirm, progress
  bar with pause/resume/cancel and cost so far), split view with zoom/pan image left and editable field form
  right, flagged fields highlighted; keys `Enter` accept, `E` edit, `→`/`←` next/prev; % verified per split.
- **FR-63** Playground: drop zone left, model picker on top, JSON result right (syntax-highlighted, valid/invalid
  badge), latency and tokens; "Compare" toggle runs 2–3 models side by side on the same file.
- **FR-64** Train: hardware tier card, form with tier defaults and editable hyperparameters, start button
  (disabled with reason when not Apple Silicon or the test split is unverified), live run view (progress bar,
  ETA, train/val loss line chart, streaming log console, cancel), runs table with status chips.
- **FR-65** Evaluate: dataset + up to 3 models picker, run with SSE progress, leaderboard (micro-F1, valid %,
  mean/P95 latency, throughput, cost/1k, Δ columns; best per column highlighted), per-field F1 grouped bar chart,
  "By field type" tab, quality-gate banner, 5 worst samples with image + gold vs prediction diff, "Export
  report" downloading report.md (and chart.png link).
- **FR-66** Every page has empty, loading (skeleton) and error states; actions show toasts.
- **FR-67** The frontend API client uses TypeScript types generated from the OpenAPI schema
  (`openapi-typescript`, script `npm run gen:api`; the generated file is committed).

## Non-functional requirements
- **NFR-1** Training, evaluation and auto-labelling never block the API: subprocess for training, background
  tasks/threads for eval and labelling; SSE endpoints stay responsive.
- **NFR-2** Reproducibility: seed, config and dataset hash (sha256 of sorted row ids + labels) stored with every
  run and eval.
- **NFR-3** Privacy: data leaves the machine only on explicit Claude calls (OCR with Claude, schema suggest,
  auto-label, Claude in eval). No telemetry. API keys never logged or returned by the API.
- **NFR-4** Security (local single user): server binds 127.0.0.1 by default; zip-slip and oversized uploads
  rejected; file paths served only from inside the data directory; user-supplied ids validated.
- **NFR-5** Tests: backend unit + API tests run on CPU, no network, no MLX (`MOCK_MODELS=1`, mocks). Playwright
  E2E runs against `python run.py` with `MOCK_MODELS=1` and a small CORD limit, saving screenshots as artifacts.
- **NFR-6** Frontend `npm run build` (incl. `tsc`) and `npm run lint` pass with no errors.
- **NFR-7** Accessibility: keyboard reachable controls, visible focus, labelled inputs, color not the only signal
  (badges carry text), WCAG AA contrast in both themes.
- **NFR-8** Code: simple, readable, docstrings on every public Python function; no premature abstraction beyond
  the `Trainer` interface.
- **NFR-9** README: setup, memory tiers, 5-minute quickstart with the CORD sample, screenshots placeholder,
  Results section filled from an exported report.

## Design
### Components and changes
Greenfield. Layout follows brief §6: `run.py`, `config.yaml`, `.env.example`, `backend/app/{main.py, api/*,
core/{config, registry, schema, data, samples, hardware, prompting, infer, baseline, evaluate, jobs, autolabel,
trainer, mocks}.py, train_worker.py, cli.py}`, `backend/tests/`, `frontend/src/{pages, components, lib}`,
`e2e/` (Playwright). Architecture details go to `sdlc/ARCHITECTURE.md` (architect stage).

### Data and interfaces
- Registry tables: `datasets(id, name, schema_json, created_at, hash, source)`, `rows(id, dataset_id, image_path,
  split, fields_json, status[labeled|unlabeled|invalid], error, source[human|claude|import], verified,
  low_confidence_json, claude_fields_json, model, tokens, cost)`, `runs(id, dataset_id, base_model, status,
  config_json, metrics_json, created_at, finished_at, error)`, `evals(id, dataset_id, model_ids, status,
  created_at, metrics_path)`, `jobs(id, kind, ref_id, status, progress_json, created_at)`.
- Model ids: config model keys (e.g. `qwen2-vl-2b-4bit`), `base` (alias for the tier's default base), `claude`,
  and `run:<run_id>`.
- SSE event payloads are JSON: `{type: "progress"|"log"|"metric"|"status", ...}`.
- Worker stdout protocol: one JSON object per line (`{"type":"metric","step":..,"train_loss":..}`); non-JSON lines
  are logged as text.

### UX
Modern SaaS look: shadcn/ui on Tailwind tokens, Inter-like system font, neutral greys + one accent, generous
spacing, subtle motion (fade/slide ≤ 200 ms, respecting `prefers-reduced-motion`). The designer produces
`DESIGN.md` and `design/mockup.html` covering the five pages before building (design stage).

## Acceptance criteria
- **AC-1 (FR-10..14, US1)** Given a zip with `images/` (PNG, JPG, a 2-page PDF) and `labels.jsonl` with one bad
  row, when uploaded with a schema, then the dataset appears in the list with total/per-split counts, the PDF
  produced 2 rows, and the bad row is listed with its reason without blocking the save.
- **AC-2 (FR-11)** Given a zip without `images/`, when uploaded, then HTTP 400 explains the expected layout.
- **AC-3 (FR-12)** Given labels without `split`, when imported twice with the same seed, then the splits are
  80/10/10 and identical both times.
- **AC-4 (FR-15)** Given any dataset, when training data is built, then no test-split row is included, and no
  API call can move a row into or out of `test`.
- **AC-5 (FR-16)** Given the local CORD parquet, when "Load CORD sample" is clicked, then a `cord` dataset with
  splits 800/100/100 (or the limit) and flattened fields `{menu:[{name,count,price}], subtotal, tax, total}`
  appears.
- **AC-6 (FR-21, FR-22, US2)** Given the same image, when OCR runs in the Playground and via `POST /api/ocr` for
  `base` and `claude`, then both return `{fields, valid, latency_ms, model}`; fenced JSON is repaired; garbage
  returns `valid: false` with the raw text.
- **AC-7 (FR-30..32)** Given the golden fixture, when metrics are computed, then they equal the hand-calculated
  values exactly, including list order independence and numeric/currency normalisation.
- **AC-8 (FR-33..35, US3)** Given a CORD dataset and no trained run, when an eval of base vs Claude runs, then SSE
  progress streams, the leaderboard, per-field chart and 5 worst samples render, and report.md + chart.png are
  written and downloadable.
- **AC-9 (FR-36)** Given an eval including a trained run below the gates, then `gates_passed: false` with reasons
  is shown and written to the report; every schema field appears in the per-field table.
- **AC-10 (FR-40)** Given chip/memory inputs for each tier boundary (15, 16, 24, 48 GB, Intel), when detected,
  then the configured tier is chosen, and Intel disables training with a clear error.
- **AC-11 (FR-41..44, US4)** Given a dataset, when a run starts, then it is queued/running, SSE streams log lines
  and decreasing loss, the UI chart updates live, cancel stops it, and a finished run has the files of FR-44 and
  appears as a model in Playground and Evaluate. A second run while one is active stays queued.
- **AC-12 (FR-50..53, US5)** Given an images-only zip, when schema is suggested, the estimate confirmed and
  auto-label run, then progress and cost stream, rows get `source: claude, verified: false`, disagreeing fields are
  flagged, pause/resume works and finished rows are not relabelled.
- **AC-13 (FR-54..57)** Given the review queue, then low-confidence rows come first; `Enter` verifies, editing sets
  `source: human`; eval refuses (409) while the test split has unverified rows; training becomes available when
  the test split is 100% verified.
- **AC-14 (FR-60..66)** Given each page, then empty, loading and error states render; dark/light toggle works.
- **AC-15 (Definition of done)** Playwright with `MOCK_MODELS=1`: load CORD sample → Playground OCR shows JSON →
  run eval → leaderboard and chart render → export report downloads; also start a training run and see the loss
  chart update. Screenshots saved.

## Open questions carried from intent.md
- Python ≥ 3.11 (3.13 here): answered — `requires-python >=3.11`, tested on 3.13.
- One change for US1–US5: answered — one change, stories built in order US1 → US5 by the team.
- Real MLX/Claude verification: answered — automated verification is mocked; the manual `smoke` command and the
  DoD walkthrough on the Mac cover real runs. Owner: Kunal Mugalkhod.
- Local CORD data: answered — FR-16.

## Flagged concerns
- [~] ASSUMED: the US4 acceptance "2-epoch run beats base on a 16 GB Mac" is verified by the builder with the
  `smoke` command, not in this loop's automated checks — real training takes too long and needs the 2B model
  download; mocks cover the pipeline.
- [~] ASSUMED: `mlx-vlm`'s own LoRA trainer API is used through a thin wrapper; if its API cannot mask
  prompt tokens, the wrapper computes the masked loss itself with `mlx` — implementation detail, same behaviour.
- [~] ASSUMED: `mlx`/`mlx-vlm` are an optional extra (`backend/requirements-mlx.txt`), not in the test
  requirements, so CI on Linux installs without them (constitution: tests run without MLX).
- [~] ASSUMED: Claude prices and Mac $/hour defaults in `config.yaml` are placeholders the builder edits.
- [~] ASSUMED: the server binds 127.0.0.1 (local-first; no auth exists).

## Risks
- `mlx-vlm` API churn (trainer, Qwen2-VL chat template) — pin a version; isolate behind `Trainer` + `infer.py`.
- 16 GB memory: 2B 4-bit QLoRA with small `max_pixels`, batch 1 — OOM is classified and reported (FR-45).
- Scope is large (5 stories, 5 pages); build in story order so each story is usable before the next starts.
