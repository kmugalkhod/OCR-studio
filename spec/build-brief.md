# OCR Studio — Build Brief for sdlc-hq

> Paste this whole file as the feature input (e.g. `/speckit.specify`). Put the "Constitution notes" section into `/speckit.constitution` first.

---

## 1. Product summary

Build **OCR Studio**, a local-first web app where a user can:

1. Upload their own document dataset (images or PDFs plus the JSON fields they want extracted)
2. Fine-tune a small open-weight vision-language model on that data with LoRA/QLoRA **locally on an Apple Silicon Mac (MLX)**
3. Use the trained model for OCR, getting **structured JSON** back from any new document
4. Evaluate the trained model against the base model and a frontier API baseline (Claude via LiteLLM), with per-field metrics

The goal is a working MVP with a **polished, product-quality UI** that can be shown in a LinkedIn/X post: "I fine-tuned a 3B model on my own documents, and here's how it compares to Claude on accuracy, latency and cost."

---

## 2. Users

- **Builder (primary):** an ML/GenAI engineer running it on their own **Apple Silicon Mac (M1–M4)**
- **Viewer:** someone watching the demo who uploads an image and sees JSON come back

There is a single local user. No auth.

---

## 3. User stories (build in this order)

### US1: Create a dataset
As a builder, I can create a named dataset by uploading a zip that contains `images/` and `labels.jsonl`, and by defining the output schema (a JSON template of the fields to extract).
- Supported: PNG, JPG, and PDF (each PDF page is converted to an image)
- `labels.jsonl` line format: `{"image": "images/inv_001.png", "fields": {...}, "split": "train|val|test"}`. If `split` is missing, split automatically 80/10/10 with a fixed seed.
- The app validates every label against the schema and shows a report: total count, count per split, invalid rows with the reason
- The **test split is locked** once the dataset is created and is never used for training
- One-click **"Load sample dataset"** imports CORD-v2 receipts (`naver-clova-ix/cord-v2` from Hugging Face), flattened to `{menu:[{name,count,price}], subtotal, tax, total}`

**Acceptance:** after upload, the dataset appears in the list with stats, and invalid rows are listed but do not block saving.

### US2: Run OCR (base model + Claude)
As a user, I can pick a model (the base model, Claude baseline, or any trained run), upload an image or PDF, and get JSON back.
- Output is validated against the dataset schema. On invalid JSON: repair once (strip markdown fences, retry the parse), and if it is still invalid, return the raw text with `valid: false`.
- Show latency in ms and tokens generated
- REST: `POST /api/ocr` (multipart file + `model_id`) → `{fields, valid, latency_ms, model}`

**Acceptance:** the same image gives JSON in the UI and through the API, for both the base model and Claude.

### US3: Evaluate and compare
As a builder, I can run an evaluation of up to 3 models on a dataset's locked test split: base model, trained run(s), and Claude baseline (optional).
- Metrics:
  - **Per field:** precision, recall, F1 (normalized exact match: lowercase, trim, strip currency symbols and thousands separators; numbers compared numerically)
  - Lists are matched as multisets of `(field_path_without_index, value)`, so item order does not matter
  - JSON validity rate, overall micro-F1, mean and P95 latency
  - Estimated cost per 1,000 docs (local = configurable Mac $/hour × time; Claude = token usage × configurable price)
- Results: a leaderboard table, a per-field F1 grouped bar chart, and the 5 worst-predicted samples (image + gold vs prediction diff)
- **Export report** to `reports/<eval_id>.md` plus PNG chart, ready to screenshot for a social post

**Acceptance:** base vs Claude evaluation works **before any training code exists**, giving a baseline.

### US4: Train a model
As a builder, I can start a fine-tuning run on a dataset from the UI.
- **Hardware auto-detect** on the Train page: show the chip (e.g. M3 Pro) and **unified memory**, and pick a default config (from `config.yaml`):
  - ≥ 48 GB → `mlx-community/Qwen2.5-VL-3B-Instruct-bf16`, LoRA
  - 24–48 GB → `mlx-community/Qwen2.5-VL-3B-Instruct-4bit`, QLoRA
  - 16–24 GB → `mlx-community/Qwen2-VL-2B-Instruct-4bit`, QLoRA, batch 1, smaller `max_pixels`, gradient checkpointing
  - < 16 GB → 2B 4-bit with an aggressive image downscale, plus a warning that it may be slow or OOM
  - Not Apple Silicon (Intel Mac / no Metal) → clear error; training is disabled, but Claude OCR/eval still works
- Editable hyperparameters: epochs, learning rate, LoRA r/alpha, batch size, gradient accumulation, max image pixels
- Loss is computed **only on the assistant JSON tokens** (prompt and image tokens are masked)
- Training runs as a **background subprocess**. The backend streams logs, train/val loss and progress to the UI over **Server-Sent Events**. Status: queued/running/done/failed. Can cancel.
- Each run is saved to `runs/<run_id>/` with the adapter, `config.json`, `metrics.json` and `train.log`. The best checkpoint is kept by val loss.
- Base model downloads are cached. Show download progress the first time.

**Acceptance:** a 2-epoch run on the CORD sample completes on a 16 GB Apple Silicon Mac, produces a loadable adapter, and beats the base model in US3.

### US5: Auto-label with Claude (for users with no labels)
As a builder who has **only documents and no labels**, I can have Claude (through an OpenAI-compatible LiteLLM endpoint) create the labels, review them, and then train on them. This is the "distillation" story: Claude labels, and a small local model learns from it.

**Flow**
1. **Upload images only** (zip of images/PDFs, no `labels.jsonl`). The dataset is created with all rows `unlabeled`.
2. **Schema:** if the user has no schema, the **"Suggest schema"** button sends 5 sample images to Claude, which proposes fields + types. The user edits and accepts the schema in the schema editor.
3. **Cost estimate before running:** show doc count × estimated tokens × price from `config.yaml` (e.g. "~1,000 docs ≈ $X, ~Y min"). The user confirms.
4. **Labelling job** (background, SSE progress, resumable):
   - Same shared prompt template + schema as training/inference
   - Concurrency limit (default 4), retry with backoff on 429/5xx, skip and log after 3 failures
   - Each output is schema-validated; on invalid JSON, one repair retry
   - **Confidence:** each document is labelled **twice** (temperature 0 and 0.7). Fields where the two runs disagree are flagged `low_confidence`. Optionally Claude also returns a per-field confidence 0–1.
   - Saved as `source: "claude"`, `verified: false`, plus model id, tokens and cost
   - Can pause/resume/cancel; finished rows are not relabelled
5. **Review (Label Review page):** the queue is sorted **low-confidence first**. Image on the left, editable fields on the right, flagged fields highlighted. Keys: `Enter` = accept, `E` = edit, `→` = next. Accepting or editing sets `verified: true` (and `source: "human"` if edited).
6. **Split rules:**
   - **Test split must be 100% human-verified.** Eval refuses to run (or shows a big warning) if unverified test rows exist.
   - Train/val may use unverified Claude labels. The UI shows the % verified for each split.
   - Default: auto-pick a **test set of 50–100 docs** for the user to verify first (the smallest effort that still gives trustworthy metrics)
7. **Ready to train** once the test split is verified.

**Extra metric (great for a post):** when auto-labelling a dataset that already has human labels (e.g. CORD), report **Claude label accuracy vs human labels** (per-field P/R/F1). This shows how good the "teacher" is.

**Acceptance:** an images-only zip of 50 receipts → schema suggested → labelled with progress and cost shown → low-confidence rows reviewed → test set verified → training starts on these labels.

---

## 4. UI (React — no Gradio, no Streamlit)

Make it look like a modern SaaS product: clean, dark/light mode, generous spacing, subtle animations. It should be screenshot-worthy.

**Layout:** left sidebar navigation + top bar (hardware badge: chip, unified memory, idle/training).

**Pages:**
1. **Datasets:** cards with stats (docs, splits, fields, invalid count). Drag-and-drop zip upload. Schema editor (JSON editor with validation). "Load CORD sample" button. Dataset detail shows a thumbnail grid and a validation report table.
2. **Label Review (US5):** split view with the document image (zoom/pan) on the left and an editable field form on the right. Keyboard shortcuts for next/prev/verify. Progress bar for auto-labelling.
3. **Playground (US2):** drop an image on the left, pick a model on top, and see the JSON result on the right (syntax-highlighted, with a valid/invalid badge), plus latency and tokens. A "Compare" toggle runs 2–3 models side by side on the same image.
4. **Train (US4):** form with the auto-selected tier and editable hyperparameters. Live run view: progress bar, ETA, **live train/val loss line chart**, streaming log console, and a cancel button. Runs table with status chips.
5. **Evaluate (US3):** pick dataset + models and run. **Leaderboard** (F1, valid %, P95 latency, cost/1k, with the best value per column highlighted). Per-field F1 grouped bar chart. Worst samples with image + JSON diff (gold vs pred). "Export report" button.

**States:** every page has empty, loading (skeletons) and error states. Toasts for actions.

---

## 5. Tech constraints
- **Backend:** Python 3.11, **FastAPI**, Pydantic v2, SSE (`sse-starlette`) for training/eval/auto-label progress, background subprocess for training (one training job at a time; extra jobs queued)
- **Frontend:** **React 18 + TypeScript + Vite**, **Tailwind CSS + shadcn/ui**, **TanStack Query** for API state, **Recharts** for charts, `react-dropzone` for uploads, a JSON editor/viewer component, `lucide-react` icons
- **ML (Apple Silicon):** **`mlx-vlm`** for VLM inference and LoRA/QLoRA fine-tuning (its LoRA trainer, or a thin wrapper around it), `mlx`, `pymupdf` for PDF → image. Models come from the `mlx-community` Hugging Face org (pre-quantized 4-bit/bf16). Training data is converted to the chat/messages format mlx-vlm expects, with the shared prompt template. Loss on assistant tokens only. Adapters are saved as `adapters.safetensors` + config. Target OS: **macOS on Apple Silicon**. Keep the trainer behind a `Trainer` interface so a CUDA backend (transformers + peft) can be added later by config.
- **Frontier baseline / auto-label:** `openai` SDK pointed at a LiteLLM proxy. Config comes from env vars: `LLM_BASE_URL`, `LLM_API_KEY`, `BASELINE_MODEL` (default a Claude Sonnet model id). Images are sent as base64 data URLs.
- **Storage:** local filesystem (`data/datasets/`, `data/runs/`, `data/reports/`) plus SQLite for the dataset/run/eval registry
- **Config:** `config.yaml` for defaults (paths, unified-memory tiers, models, prices) and `.env.example`. No hard-coded model IDs in logic: adding a model is config-only.
- **Run:**
  - **Single command for users:** `python run.py` builds the frontend if `frontend/dist` is missing, then starts FastAPI, which serves the API at `/api` and the React app at `/` on one port (default 8000)
  - Dev: `npm run dev` in `frontend/` (Vite proxy to `/api`) + `uvicorn --reload`
- OpenAPI schema → generated TypeScript types for the frontend API client
- Auto-label API: `POST /api/datasets/{id}/schema/suggest`, `POST /api/datasets/{id}/autolabel/estimate`, `POST /api/datasets/{id}/autolabel` → job, `GET /api/jobs/{job_id}/events` (SSE), `POST /api/jobs/{job_id}/pause|resume|cancel`, `PATCH /api/datasets/{id}/rows/{row_id}` (edit/verify)

---

## 6. Project structure (suggested)
```
ocr-studio/
  run.py                    # single entry: build FE if needed + start API
  config.yaml
  .env.example
  backend/
    requirements.txt
    app/
      main.py               # FastAPI app, static serving of frontend/dist
      api/                  # datasets.py, ocr.py, train.py, eval.py, autolabel.py, system.py
      core/
        registry.py         # SQLite: datasets, runs, evals
        schema.py           # schema template -> validator, normalisation
        data.py             # zip import, PDF->image, splits, validation report
        samples.py          # CORD-v2 import + flatten
        hardware.py         # Apple Silicon chip + unified memory detect -> tier config
        prompting.py        # single prompt template used by train + infer
        infer.py            # load base(+adapter), generate, JSON repair
        baseline.py         # Claude via LiteLLM (OCR + auto-label)
        evaluate.py         # metrics, cost, worst samples, report export
        jobs.py             # job queue, subprocess mgmt, SSE event bus
      train_worker.py       # CLI entry for the training subprocess (mlx-vlm LoRA)
    tests/
      test_schema.py test_metrics.py test_data.py test_prompting.py test_api.py
  frontend/
    package.json  vite.config.ts  tailwind.config.ts
    src/
      pages/      Datasets.tsx LabelReview.tsx Playground.tsx Train.tsx Evaluate.tsx
      components/ (shadcn ui, JsonViewer, ImageViewer, LossChart, Leaderboard, ...)
      lib/        api.ts (generated types), sse.ts
  README.md
```

---

## 7. Out of scope (MVP)
Multi-user, auth, cloud deployment, distributed job queue, bounding-box labelling, layout/coordinates output, full-model fine-tuning, CUDA/Windows/Linux training (interface only).

---

## 8. Non-functional
- Training never blocks the API or UI
- Everything is reproducible: seed, config and dataset hash are stored with every run
- Clear errors for: not Apple Silicon, out of memory (suggest a lower tier or smaller `max_pixels`), Mac going to sleep during training (keep it awake with `caffeinate` while a job runs), missing env for the baseline, and a bad zip layout
- Backend unit tests for schema validation, normalisation, multiset metric math, the prompt template, zip import and API routes, all running **without MLX** (ML calls mocked)
- Frontend: `npm run build` and `npm run lint` pass with no type errors
- README: setup, Mac memory tiers, 5-minute quickstart with the CORD sample, screenshots placeholder, and a "Results" section filled from the exported report

---

## 8b. Metrics & testing

### Metrics (same as the source video: Project 1 + Project 4)
| Metric | How it's calculated | Shown where |
|---|---|---|
| **Precision per field** | correct predicted values / all predicted values for that field | Evaluate → per-field table |
| **Recall per field** | correct predicted values / all gold values for that field | Evaluate → per-field table |
| **F1 per field** | 2PR/(P+R) | Evaluate → bar chart |
| **Metrics by field type** | P/R/F1 grouped by type: `text`, `number/amount`, `date`, `list item` (each field's type is set in the schema) | Evaluate → "By field type" tab |
| **Micro-F1 (overall)** | over all fields pooled together | Leaderboard headline |
| **Valid JSON %** | outputs that parse and pass schema validation | Leaderboard |
| **Latency mean / P95** | wall-clock per document | Leaderboard |
| **Throughput** | documents per minute | Leaderboard |
| **Cost per 1,000 docs** | local: Mac $/hr × time; Claude: tokens × price (from `config.yaml`) | Leaderboard |
| **Train / val loss** | per logging step | Train → live chart |
| **Δ vs base, Δ vs Claude** | difference in micro-F1, latency and cost | Leaderboard + exported report |

Evaluation results are saved to `data/reports/<eval_id>/` as `metrics.json` (everything above), `predictions.jsonl` (per sample: gold, pred, per-field correct/incorrect), `report.md` and `chart.png`.

### Eval API (testable without the UI)
- `POST /api/evals` `{dataset_id, model_ids[], split:"test", limit?}` → `{eval_id}` (runs as a background job)
- `GET /api/evals/{eval_id}/events` → SSE progress (`done/total`, current model)
- `GET /api/evals/{eval_id}` → full `metrics.json`
- `GET /api/evals/{eval_id}/samples?sort=worst&limit=5` → worst samples
- `GET /api/evals/{eval_id}/report` → markdown report download
- CLI equivalent for scripting/CI: `python -m app.cli eval --dataset cord --models base,claude,<run_id>`

### Test layers
1. **Unit (pytest, CPU, no network):** normalisation, multiset matching, P/R/F1 math, field-type grouping, latency percentiles, cost formula. Includes a **golden fixture**: 10 hand-written gold/pred pairs with **hand-calculated expected metrics**. The metric code must reproduce those exactly.
2. **API (pytest + FastAPI TestClient, model calls mocked):** dataset upload/validation, `/api/ocr`, the full `/api/evals` lifecycle (create → SSE events → results → report), training job create/cancel with a fake worker
3. **Frontend E2E (Playwright, against `python run.py` with a `MOCK_MODELS=1` env flag):** load CORD sample → Playground OCR shows JSON → run eval → leaderboard and per-field chart render → export report downloads. Screenshots are saved as test artifacts.
4. **Real smoke run (manual, on the Mac, `make smoke` or `python -m app.cli smoke`):** 20 CORD test docs, base + Claude + a 1-epoch run. Prints the leaderboard to the terminal.

### Quality gates (fail the eval run if not met)
- Valid JSON % of the trained model ≥ 95%
- Trained model micro-F1 > base model micro-F1
- The report must list per-field P/R/F1 for every schema field. A missing field counts as a failure, never a silent skip.

---

## 9. Definition of done
1. `python run.py` → open `http://localhost:8000` → load CORD sample → OCR a receipt with base + Claude → evaluate (baseline) → train 2 epochs with a live loss chart → evaluate base vs trained vs Claude → export report: all of it works end to end from the UI
2. All backend unit + API tests pass without MLX; the Playwright E2E suite passes with `MOCK_MODELS=1`; the frontend builds and lints clean
3. The README quickstart works from a clean clone on macOS (Apple Silicon)

---

## 10. Constitution notes (for `/speckit.constitution`)
- Local-first; no data leaves the machine except explicit Claude baseline/auto-label calls
- One prompt template shared by training and inference (no drift)
- The test split is locked and human-verified; never train on it
- Config over code for models, tiers and prices
- Every backend feature ships with tests that run without MLX/GPU (ML calls mocked), so CI can run on Linux
- UI quality is a feature: consistent design system (shadcn/ui + Tailwind tokens), and empty/loading/error states on every page
- Simple, readable code with docstrings on every public function; no premature abstractions
- Never commit model weights, datasets or `.env`
