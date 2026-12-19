# OCR Studio

Turn scanned receipts and documents into structured JSON on your Mac. OCR Studio lets you import a labelled
dataset, run OCR with a local vision-language model (Qwen2-VL / Qwen2.5-VL through MLX) or with Claude,
fine-tune the local model with LoRA on your own labels, and compare every model on a held-out test split.
Everything runs in one local process. Your documents stay on your disk.

> Screenshots: _placeholder. Add `docs/screenshots/{datasets,playground,train,evaluate}.png` from
> `npm --prefix frontend run e2e`, which saves them to `frontend/e2e/artifacts/`._

## Setup

You need Python 3.11+, Node.js 20+ and `make`.

```bash
make setup          # creates .venv, installs backend/requirements-dev.txt and the frontend packages
source .venv/bin/activate
```

**Optional, Apple Silicon only: real local models and training.** MLX is kept out of the default install, so
tests and CI run anywhere. On an M-series Mac, add it with:

```bash
make setup-mlx      # pip install -r backend/requirements-mlx.txt
```

Without it, use `MOCK_MODELS=1` (deterministic fake models), or Claude for OCR.

**Optional: the Claude baseline.** Claude is called through an OpenAI-compatible proxy such as LiteLLM. Copy
`.env.example` to `.env` and set `LLM_BASE_URL`, `LLM_API_KEY` and (optionally) `BASELINE_MODEL`. The key is
read from `.env` only. It is never logged or returned by the API. Without these settings, Claude shows as
disabled with the reason.

**Mock mode.** `MOCK_MODELS=1` replaces the local model, Claude and the trainer with deterministic fakes. The
whole app, including training and evaluation, then works on any machine with no GPU and no network. The UI
shows a "Mock models" badge so its numbers are never mistaken for real results.

## Memory tiers

OCR Studio reads your chip and unified memory (`GET /api/system`) and picks the training defaults from
`config.yaml`. You can override any hyperparameter per run.

| Unified memory | Base model | Method | Batch × accum | max_pixels | Grad. checkpointing | LoRA r / α | Epochs |
|---|---|---|---|---|---|---|---|
| 48 GB or more | Qwen2.5-VL 3B bf16 | LoRA | 2 × 4 | 1,003,520 | no | 16 / 32 | 3 |
| 24–48 GB | Qwen2.5-VL 3B 4-bit | QLoRA | 1 × 8 | 802,816 | yes | 16 / 32 | 3 |
| 16–24 GB | Qwen2-VL 2B 4-bit | QLoRA | 1 × 8 | 401,408 | yes | 8 / 16 | 2 |
| under 16 GB | Qwen2-VL 2B 4-bit | QLoRA | 1 × 8 | 200,704 | yes | 8 / 16 | 2 (with a warning) |

On tiers below 48 GB the server unloads its local model while training runs, so local OCR returns 409 until
training ends. Claude keeps working. On a Mac without Apple Silicon (or on Linux), training is disabled with a
clear reason, while OCR with Claude and evaluation still work. Models, tiers and prices are config, not code:
edit `config.yaml` to add a model or change a tier.

## 5-minute CORD quickstart

[CORD-v2](https://huggingface.co/datasets/naver-clova-ix/cord-v2) is a public receipt dataset with
800/100/100 train/val/test documents. OCR Studio reads it from `dataset/cord-v2/data/*.parquet`. If that
folder is missing, it downloads the files from Hugging Face the first time you load the sample.

**One command** (mock models, works anywhere):

```bash
MOCK_MODELS=1 make smoke
```

This command:
1. imports CORD
2. trains a 1-epoch run
3. evaluates base, Claude and the run on 20 test receipts
4. prints the leaderboard and the quality gates
5. writes `data/reports/<eval_id>/report.md`

Drop `MOCK_MODELS=1` on an Apple Silicon Mac with `make setup-mlx` and a configured `.env` to run it with real
models.

**Step by step**, with the server and the API:

```bash
# terminal 1: build the UI (first time only) and start the server on http://127.0.0.1:8000
MOCK_MODELS=1 python run.py

# terminal 2
API=http://127.0.0.1:8000/api

# 1. load CORD (200 rows: 160 train, 20 val, 20 test) and keep its id
DATASET=$(curl -s -X POST "$API/datasets/sample/cord?limit=200" | python3 -c 'import json,sys; print(json.load(sys.stdin)["dataset"]["id"])')

# 2. baseline eval: base model vs Claude on the test split
EVAL=$(curl -s -X POST $API/evals -H 'content-type: application/json' \
  -d "{\"dataset_id\": \"$DATASET\", \"model_ids\": [\"base\", \"claude\"]}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["eval_id"])')
curl -N $API/evals/$EVAL/events          # live progress; ends when the eval is done

# 3. train a 1-epoch LoRA run (tier defaults for everything else) and watch the loss
RUN=$(curl -s -X POST $API/runs -H 'content-type: application/json' \
  -d "{\"dataset_id\": \"$DATASET\", \"hyperparams\": {\"epochs\": 1}}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -N $API/runs/$RUN/events            # log lines, step, train/val loss, ETA; ends on done

# 4. evaluate the trained run against both baselines, then download the report
EVAL=$(curl -s -X POST $API/evals -H 'content-type: application/json' \
  -d "{\"dataset_id\": \"$DATASET\", \"model_ids\": [\"base\", \"claude\", \"run:$RUN\"]}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["eval_id"])')
curl -N $API/evals/$EVAL/events
curl -s $API/evals/$EVAL | python3 -m json.tool | head -40    # leaderboard, deltas, gates
curl -OJ $API/evals/$EVAL/report                               # report.md
```

Or open http://127.0.0.1:8000 and do the same in the UI: **Datasets**, then **Load CORD sample**, then
**Train**, then **Evaluate**. The **Playground** runs any model on a single image.

The CLI evaluates without the server too:

```bash
PYTHONPATH=backend python -m app.cli eval --dataset cord --models base,claude,$RUN --limit 20
```

## Your own data

Upload a zip with `images/` (PNG, JPG or PDF; each PDF page becomes a row) and an optional `labels.jsonl`
(`{"image": "a.png", "fields": {...}, "split": "train|val|test"}`), plus a schema template such as
`{"menu": [{"name": "text", "count": "number", "price": "number"}], "total": "number"}`. Rows without a split
are split 80/10/10 with the configured seed, and the test split is locked at creation. If the zip has no
labels, Claude can suggest a schema and label the images twice: rows where the two passes disagree are
flagged for review, and you verify the test split before training or evaluation.

## Make targets

| Target | What it does |
|---|---|
| `make setup` / `make setup-mlx` | Install dependencies (MLX is the optional extra) |
| `make run` | `python run.py`: build the UI if needed, serve everything on port 8000 |
| `make dev` | API with auto-reload on :8000 plus the Vite dev server on :5173 (proxying `/api`) |
| `make smoke` | CORD smoke test (base, Claude and a 1-epoch run on 20 test docs) |
| `make e2e` | Playwright definition-of-done run against `MOCK_MODELS=1 python run.py --port 8611` |
| `make test` / `make lint` / `make verify` | Backend tests, linters, and the full setup, build, test and lint check |

## Results

_To be filled in from a real run on the reference Mac (M4, 16 GB) with `make smoke` and real models._

| Model | Micro-F1 | Valid JSON | Latency mean (ms) | Latency P95 (ms) | Docs/min | $ / 1k docs |
|---|---:|---:|---:|---:|---:|---:|
| Qwen2-VL 2B 4-bit (base) | — | — | — | — | — | — |
| Claude (baseline) | — | — | — | — | — | — |
| Qwen2-VL 2B 4-bit + LoRA (1 epoch) | — | — | — | — | — | — |

For reference, `MOCK_MODELS=1 make smoke` prints a table of this shape, with numbers from the fakes. Those
numbers only show that the pipeline works; they say nothing about model quality.
