# Architecture: OCR Studio

Status: approved  
Approved by: Kunal Mugalkhod on the board  
Approved for: 2026-12-19-ocr-studio  
Approved on: 2026-12-19
Change: sdlc/changes/2026-12-19-ocr-studio
Updated: 2026-12-19

## Context

OCR Studio is a local-first web app for one ML/GenAI engineer on an Apple Silicon Mac (M1 to M4). It turns their
own documents (receipts, invoices, forms) into a LoRA-fine-tuned small vision-language model that returns
structured JSON. It also shows, with honest per-field numbers, how that model compares to the base model and to
Claude on accuracy, latency and cost. Users who have documents but no labels can get Claude to draft labels and
then review them. Everything runs in one local process (`python run.py`, port 8000). Data leaves the machine only
for explicit Claude calls and Hugging Face downloads.

## Diagram

```mermaid
flowchart LR
    builder((Builder))

    subgraph browser [Browser]
        spa[React SPA]
    end

    subgraph server [OCR Studio server - uvicorn 127.0.0.1:8000]
        api[FastAPI routers]
        datasets[Dataset service]
        infer[Inference service]
        claude[Claude client]
        jobs[Job manager]
        bus[/Event log per job/]
        evaljob{{Eval job thread}}
        labeljob{{Autolabel job thread}}
    end

    subgraph worker [Training subprocess - caffeinate]
        trainer{{Train worker}}
    end

    subgraph disk [Local disk]
        sqlite[(SQLite registry)]
        files[(Data directory)]
        cord[(CORD parquet)]
        hfcache[(HF model cache)]
    end

    litellm((LiteLLM proxy to Claude))
    hub((Hugging Face Hub))

    builder -- "UI actions" --> spa
    spa == "REST JSON" ==> api
    api -. "SSE progress" .-> spa
    api -- "import, review" --> datasets
    api -- "OCR request" --> infer
    api -- "start, pause, cancel" --> jobs
    bus -. "replay, tail" .-> api
    datasets -- "rows, schema" --> sqlite
    datasets -- "images" --> files
    datasets -- "read sample" --> cord
    infer -- "api model ids" --> claude
    infer -- "load weights" --> hfcache
    claude -- "HTTPS chat completions" --> litellm
    jobs -- "runs, threads" --> evaljob
    jobs -- "runs, threads" --> labeljob
    jobs -- "spawn, SIGTERM" --> trainer
    trainer == "JSON lines on stdout" ==> jobs
    evaljob -. "progress" .-> bus
    labeljob -. "progress, cost" .-> bus
    evaljob -- "predict" --> infer
    labeljob -- "label twice" --> claude
    jobs -- "status" --> sqlite
    labeljob -- "save labels" --> datasets
    evaljob -- "reports" --> files
    trainer -- "train data in, adapter out" --> files
    trainer -- "base weights" --> hfcache
    hub -. "first download" .-> hfcache
```

Exported pictures: `sdlc/architecture.svg`, `sdlc/architecture.png`, `sdlc/architecture.drawio`.

## Components

| Component | Responsibility | Technology | Owns data | Talks to |
|---|---|---|---|---|
| React SPA | Five pages (Datasets, Label Review, Playground, Train, Evaluate), theme, empty/loading/error states | React 18, TS, Vite, Tailwind, shadcn/ui, TanStack Query, Recharts; types generated from OpenAPI | Theme preference (localStorage) | FastAPI routers (REST + `EventSource`) |
| FastAPI routers (`app/api/*`, `main.py`) | HTTP surface at `/api`, static SPA at `/` with `index.html` fallback, request validation, Host/Origin checks, SSE endpoints | FastAPI, Pydantic v2, sse-starlette, uvicorn | None | All core services |
| Dataset service (`core/data.py`, `samples.py`, `schema.py`) | Zip import (sanitised), PDF to PNG, seeded splits, schema compile and validate, validation report, CORD import and flatten, test-split lock, review queue | PyMuPDF, pyarrow (parquet), Pillow | `datasets`, `rows` tables; `data/datasets/<id>/` | Registry, data directory, CORD parquet |
| Prompting (`core/prompting.py`) | The single prompt template built from a schema; JSON repair | Pure Python | None | Used by inference, Claude client, autolabel, training-data builder |
| Inference service (`core/infer.py`) | Resolve a model id (`base`, config key, `claude`, `run:<id>`) to a predictor; local MLX generation with one cached model and a lock; returns raw text, tokens, latency | `mlx-vlm` (lazy import), or mock | In-memory model cache | Claude client, HF cache, run adapters |
| Claude client (`core/baseline.py`) | OCR, schema suggestion and labelling through the OpenAI SDK; retry with backoff on 429/5xx | `openai` SDK pointed at LiteLLM | None | LiteLLM proxy |
| Job manager + event log (`core/jobs.py`) | One FIFO training queue with a single slot; starts eval/autolabel threads; owns pause/cancel flags; keeps an append-only event log per job and mirrors status to SQLite; recovers state at startup | `threading`, `subprocess` | `runs`, `evals`, `jobs` tables; in-memory event logs | Train worker, job threads, registry |
| Eval job (`core/evaluate.py`) | Predict every valid test row per model in sequence, compute metrics, cost, gates, worst samples; write report files | Python, matplotlib (Agg) | `data/reports/<eval_id>/` | Inference service, event log, data directory |
| Autolabel job (`core/autolabel.py`) | Double-pass Claude labelling with a bounded pool, confidence flags, resumable per row | `ThreadPoolExecutor` | Claude columns on `rows` | Claude client, registry, event log |
| Train worker (`app/train_worker.py`) | Separate process: read prepared run folder, run `Trainer`, print JSON-lines events, save best adapter | `mlx-vlm` / `mlx` LoRA, or `MockTrainer` | `data/runs/<run_id>/` (adapter, metrics, log) | Its stdout (to the job manager), data directory, HF cache |
| Hardware probe (`core/hardware.py`) | Chip, unified memory, Apple Silicon/Metal flags; picks a memory tier from config | `sysctl`, `platform` | None | Used by `/api/system`, runs, inference |
| CLI (`app/cli.py`) | `eval` and `smoke` commands using the same core services in-process | argparse | None | Core services |

## Data

**Stores**

| Store | Location (config) | Contents | Writer |
|---|---|---|---|
| SQLite registry | `paths.registry` = `data/registry.db` | `datasets`, `rows`, `runs`, `evals`, `jobs` (schema in spec.md, "Data and interfaces") | Server process only. The train worker never opens it. |
| Data directory | `paths.datasets`, `paths.runs`, `paths.reports` under `data/` | `datasets/<id>/images/*` (copied or PDF-rendered PNGs); `runs/<run_id>/{data/train.jsonl, data/val.jsonl, config.json, adapters.safetensors, adapter_config.json, metrics.json, train.log}`; `reports/<eval_id>/{metrics.json, predictions.jsonl, report.md, chart.png}` | Dataset service (images), job manager (run inputs), train worker (run outputs), eval job (reports) |
| CORD parquet | `paths.cord_local` = `dataset/cord-v2/data` | 6 parquet files, 800/100/100 rows, `image` + `ground_truth` | Read-only. HF download writes it only if the folder is missing. |
| HF model cache | standard `HF_HOME` | `mlx-community` base model weights | `huggingface_hub` (from the worker or the inference service) |

**Main entities.** A dataset has a schema template and rows. A row has an image path, a split
(`train|val|test`, where test is locked at creation), fields, a status, a source (`import|human|claude`),
a verified flag, low-confidence flags, Claude fields and cost. A run belongs to a dataset and has config, status
and metrics. An eval names a dataset, 1 to 3 model ids, status and a metrics path. A job records kind, ref id,
status and last progress, so it can resume.

**Rules that live in the data layer**
- No update statement can change `rows.split` to or from `test`. The split is written once, at insert.
- The training-data builder reads with `split IN ('train','val')` and asserts that no row is in `test`.
- Dataset hash = sha256 of the sorted row ids and labels. It is stored with every run and eval (NFR-2).

**Indexes:** `rows(dataset_id, split)`, `rows(dataset_id, verified)`, `rows(dataset_id, status)`,
`runs(status)`, `jobs(status)`.

**Volume and scaling.** Expect a few datasets of 50 to 5,000 rows. CORD has 1,000 rows, and its images use
roughly 2 GB on disk after extraction. Runs hold tens of MB each (adapters plus logs). Reports are small. SQLite
in WAL mode with one connection per thread, `busy_timeout` set and short transactions is plenty. There is no
partitioning. Images are never stored in SQLite.

**Retention.** Everything is kept until the user deletes it. Deleting a dataset removes its rows and image
folder. Runs and evals that reference it stay, keep their dataset hash, and show as "dataset deleted" in the UI.
`data/` and `dataset/` are git-ignored.

## Key flows

**1. OCR (Playground or `POST /api/ocr`)**
1. The SPA posts the file, a model id and an optional dataset id. The router validates the ids and the size, and
   renders the first page of a PDF to PNG.
2. The schema comes from the dataset, or the default CORD schema. `prompting.build(schema)` produces the
   messages.
3. The inference service resolves the model id:
   - `claude`: the Claude client sends the base64 data URL.
   - Local or `run:<id>`: it takes the inference lock, loads the base model and adapter if the cached pair
     differs, generates, and releases the lock.
4. JSON repair runs, then schema validation. The response is `{fields, raw, valid, errors, latency_ms, tokens,
   model}`.
5. If a training run is active and the tier is below `inference.local_during_training_min_gb`, local model ids
   return 409 "training in progress". Claude still works.

**2. Eval job**
1. `POST /api/evals` checks that the test split has no unverified rows and at least one valid row (otherwise
   409). It creates the `evals` and `jobs` rows, starts a thread and returns `{eval_id}`.
2. For each model in sequence, for each valid test row: predict through the inference service, repair, validate,
   and record the latency and tokens. Every document appends a `progress` event `{done, total, model}`.
   Documents run one at a time, so latency is measured without contention, including for Claude.
3. Metrics are computed: normalise, flatten to a multiset per field path, per-field, by-type and micro P/R/F1,
   valid %, mean/P95 latency, throughput, cost/1k, deltas and gates. The job writes `metrics.json`,
   `predictions.jsonl`, `report.md` and `chart.png`, then marks the eval `done` and appends a `status` event.
4. `GET /api/evals/{id}/events` replays the event log from `Last-Event-ID` (or from the start) and tails it until
   the terminal status.

**3. Training subprocess with SSE**
1. `POST /api/runs` checks Apple Silicon (unless mock mode), that the test split is 100% verified, and the tier
   defaults. It inserts the run as `queued` and enqueues it. One run trains at a time, and later runs wait in
   FIFO order.
2. When the slot is free, the job manager builds `data/runs/<id>/data/{train,val}.jsonl` with the shared prompt
   template (test rows excluded and asserted), and writes `config.json` (hyperparameters, seed, dataset hash,
   base model, tier).
3. If a model is cached in the server process and the tier is below the threshold, the job manager unloads it.
   It then spawns `caffeinate -i python -m app.train_worker --run-dir data/runs/<id>` (plus `--mock` in mock
   mode) in a new process group. The run becomes `running`.
4. The worker calls `Trainer.prepare` and then `Trainer.train(emit)`. It prints one JSON object per line:
   `{"type":"log"|"metric"|"progress"|"download"|"status"|"error", ...}`. It saves the best adapter by val loss,
   `metrics.json` and `train.log` into the run folder.
5. A reader thread in the server parses each line (non-JSON lines become `log` events), appends it to the run's
   event log, and updates `runs.metrics_json` every N metric events. The SSE endpoint streams the log to the
   chart and console.
6. The exit code sets `done` or `failed`, with errors classified as `oom`, `not_apple_silicon`,
   `download_failed` or `unknown` from the last `error` event or stderr. On cancel, the server sends SIGTERM to
   the process group, sends SIGKILL after `training.cancel_grace_s`, and sets `cancelled`. Then the next queued
   run starts. A finished run appears in `/api/models` as `run:<id>`.

**4. Auto-label job**
1. The user can request a schema suggestion (5 images to Claude) and an estimate (from config prices,
   remaining rows only, multiplied by 2), then posts `autolabel`. The server creates the job row and starts a
   thread.
2. The thread selects rows that still need labels (`claude_fields_json IS NULL`). It runs a
   `ThreadPoolExecutor(autolabel.concurrency)`, and each worker calls Claude twice (temperature 0 and 0.7).
   Calls retry with exponential backoff on 429/5xx, with one repair retry on invalid JSON. A row is skipped and
   logged after 3 failures.
3. Each finished row is committed at once: fields, `low_confidence` (normalised values differ between passes),
   `source=claude`, `verified=false`, model, tokens and cost. If the row already has human labels, the Claude
   output goes only into `claude_fields_json`. Each row appends a `progress` event with the running cost.
4. Pause sets a flag. Workers finish their current row, and then the job becomes `paused`. Resume starts a new
   thread over the remaining rows. After a server restart, a `running` autolabel job comes back as `paused`.
   No finished row is relabelled.

## Concurrency model

- **One process, one event loop, worker threads.** Uvicorn runs FastAPI. Blocking work (MLX generation, Claude
  calls, SQLite, PyMuPDF) runs in sync endpoints (the thread pool) or in job threads. It never runs on the
  event loop.
- **Job manager singleton**, created at app startup. It holds:
  - the training queue (FIFO, one active subprocess)
  - a dict of active job threads with `pause` and `cancel` `threading.Event`s
  - per job, an append-only event list with a monotonically increasing `seq` and a `threading.Condition`
- **Event log, not pub/sub.** Producers (job threads and the stdout reader thread) append events. SSE handlers
  are async generators that read from their last `seq`, wait briefly (`asyncio.sleep(0.2)` when nothing is new),
  and send a ping every 15 s. Late or reconnecting clients replay from `Last-Event-ID`. Logs are capped in
  memory (`jobs.event_log_max`, oldest log lines dropped first, metric and status events kept). Durable state is
  always in SQLite and the run/report files.
- **Inference lock.** A single `threading.Lock` serialises local MLX generation, and only one `(base, adapter)`
  pair is resident at a time. Claude calls do not take the lock.
- **Training against local inference.** On tiers below `inference.local_during_training_min_gb` (default 48),
  the server unloads its model when training starts and refuses local inference (409) until training ends. This
  stops two MLX models from competing for 16 to 24 GB of unified memory.
- **Startup recovery.** A `running` training run becomes `failed` ("server restarted"); there is no orphan,
  because shutdown kills the process group. A `running` eval becomes `failed`. A `running` autolabel job becomes
  `paused`. `queued` runs are re-enqueued.

## Quality attributes

| Attribute | Target | How the design meets it |
|---|---|---|
| API responsiveness during jobs (NFR-1) | Non-model endpoints p95 < 100 ms while training, eval and autolabel run | Training is in another process. Eval and autolabel are threads that release the GIL on I/O and inside MLX. Nothing blocking runs on the event loop. |
| Live progress | Event visible in the UI < 1 s after the worker prints it | Line-buffered stdout (`-u`), a reader thread, an in-memory log, and SSE polling at 200 ms |
| Training fits 16 GB (US4) | 2-epoch 2B 4-bit QLoRA on CORD completes on an M4 with 16 GB | Tier config (batch 1, small `max_pixels`, gradient checkpointing), the server unloads its model during training, OOM is classified (FR-45). Verified manually with `smoke`. |
| Honest latency numbers | Eval latency reflects one document at a time | Eval runs documents sequentially per model, and the inference lock means no other local generation competes |
| Auto-label throughput | About 1,000 docs with concurrency 4 and no lost work | Bounded pool, backoff, per-row commits, resumable job |
| Eval volume | 100 test docs × 3 models per eval | Sequential loop, results streamed to `predictions.jsonl`, metrics computed in memory (small) |
| Reproducibility (NFR-2) | Seed, config and dataset hash with every run and eval | Written into `config.json` and `metrics.json` and stored in the registry |
| Testability (NFR-5) | All backend tests and E2E run on Linux without MLX, GPU or network | `MOCK_MODELS=1` seam (ADR-0005). The mock worker is still a real subprocess, so the protocol and cancel path are tested. |
| Availability | Single user, local. A restart loses no committed work. | SQLite plus files are the source of truth, with startup recovery as above |

## Security

- **Trust boundary 1: browser to server.**
  - There is no auth (single local user), so the server binds `127.0.0.1` by default.
  - `TrustedHostMiddleware` allows only `localhost` and `127.0.0.1`, to block DNS rebinding.
  - State-changing requests whose `Origin` header is not the server's own origin (or the Vite dev origin in dev)
    get 403, which blocks CSRF from other sites.
  - CORS is off in production (same origin). In dev, the Vite proxy is used.
- **Trust boundary 2: uploaded zips and PDFs.**
  - Members are extracted only after normalising paths, so absolute paths, `..` and symlinks are rejected
    (zip-slip).
  - Limits from config: total upload size, member count and uncompressed size (zip bomb).
  - Images are decoded with Pillow, and PDFs rendered with PyMuPDF at a capped DPI and page count.
- **File serving.** Image and report endpoints resolve the path and require it to sit inside `paths.data_root`.
  Ids are validated against a strict pattern before any path is built.
- **Trust boundary 3: outbound calls.** The only outbound calls go to `LLM_BASE_URL` (Claude calls the user
  started explicitly) and to Hugging Face (model and CORD download). There is no telemetry.
- **Secrets.** `LLM_API_KEY` is read from the environment or `.env` only. It is never logged, returned by the API
  (`/api/system` reports only "configured: yes/no"), or written to run, eval or report files. `.env` is
  git-ignored.
- **PII.** Documents may contain personal data. It stays on local disk under `data/`. The UI's Claude actions
  state that images are sent to the configured endpoint.
- **Subprocess.** The worker command is built from fixed arguments plus a validated run folder path, never from
  a shell string.

## Configuration

**Environment variables (`.env.example`)**

| Variable | Purpose | Default |
|---|---|---|
| `LLM_BASE_URL` | LiteLLM (OpenAI-compatible) endpoint | unset (Claude disabled, with a reason) |
| `LLM_API_KEY` | Key for the proxy | unset |
| `BASELINE_MODEL` | Claude model id behind the proxy | a Claude Sonnet id |
| `MOCK_MODELS` | `1` = deterministic fakes for local VLM, Claude and trainer | `0` |
| `OCR_STUDIO_CONFIG` | Path to `config.yaml` (tests point it at a temp copy) | `./config.yaml` |
| `HF_HOME` | Hugging Face cache location (standard) | HF default |

**`config.yaml` keys**

| Group | Keys |
|---|---|
| `server` | `host` (127.0.0.1), `port` (8000), `allowed_hosts`, `dev_origin` |
| `paths` | `data_root`, `datasets`, `runs`, `reports`, `registry`, `cord_local`, `cord_hf_repo` |
| `limits` | `max_upload_mb`, `max_zip_members`, `max_uncompressed_mb`, `max_pdf_pages`, `pdf_dpi` |
| `models` | Catalogue of `id`, `label`, `kind` (`local`, `api`), `hf_repo`, `quantisation` |
| `tiers` | List of `{min_gb, max_gb, base_model, method, batch_size, grad_accum, max_pixels, grad_checkpointing, lr, lora_r, lora_alpha, epochs, warning}` |
| `training` | `backend` (`mlx`), `cancel_grace_s`, `metrics_flush_every` |
| `inference` | `local_during_training_min_gb`, `max_new_tokens`, `temperature` |
| `prices` | `mac_usd_per_hour`, `claude_usd_per_m_input`, `claude_usd_per_m_output`, `est_tokens_per_image_in`, `est_tokens_per_image_out` |
| `autolabel` | `concurrency` (4), `max_retries` (3), `backoff_base_s`, `schema_suggest_samples` (5) |
| `eval` | `max_models` (3), `worst_samples` (5), `gates.valid_json_min` (0.95) |
| `jobs` | `event_log_max`, `sse_ping_s` |
| `mock` | `step_delay_ms`, `steps` |
| general | `seed` |

## Decisions

- [ADR-0001: SQLite registry plus filesystem for artefacts](adr/0001-sqlite-and-filesystem-registry.md)
- [ADR-0002: Training as a subprocess with a JSON-lines stdout protocol](adr/0002-training-subprocess-jsonl-protocol.md)
- [ADR-0003: In-process job manager with threads and a replayable event log](adr/0003-in-process-job-manager-and-event-log.md)
- [ADR-0004: `Trainer` interface lives inside the worker](adr/0004-trainer-interface.md)
- [ADR-0005: Mock layer selected by `MOCK_MODELS` at the factory seams](adr/0005-mock-models-layer.md)
- [ADR-0006: One prompt template, rendered once by the server](adr/0006-single-prompt-template.md)
- [ADR-0007: MLX as an optional extra with lazy imports](adr/0007-mlx-optional-extra.md)
- [ADR-0008: Single resident local model, inference lock, no local inference during training on small tiers](adr/0008-local-inference-concurrency.md)

## Open questions

None. Every choice the spec left to architecture is decided in an ADR, and the ADR says when to revisit it.

## Out of scope

- Multi-user, auth, remote access, cloud deployment, HTTPS.
- A distributed or durable job queue (Celery, Redis, RQ). Jobs are in-process.
- More than one concurrent training run, and parallel eval of several models.
- CUDA, Windows or Linux training. Only the `Trainer` seam exists.
- Bounding boxes, layout output and full-model fine-tuning.
- Database migrations beyond "create missing tables" (MVP schema; revisit at the first breaking change).
- Persisting SSE event logs across restarts. Durable state is in SQLite and run files.
