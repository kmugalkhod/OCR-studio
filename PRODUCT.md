# Product

<!-- impeccable:product-schema 1 -->

> Written by the designer agent from `sdlc/changes/2026-12-19-ocr-studio/intent.md` and `spec.md`. No interview
> was possible in this run; every line is inferred from those accepted documents and marked ASSUMED where it goes
> beyond them.

## Platform

web

## Stack

Fixed by the brief: React 18 + TypeScript + Vite + Tailwind + shadcn/ui + TanStack Query + Recharts, served by
FastAPI on `127.0.0.1:8000` via `python run.py`.

## Users

- **Builder (primary):** an ML / GenAI engineer on their own Apple Silicon Mac (M1–M4, 16 GB reference) with a
  pile of receipts, invoices or forms. They want a fine-tuned small vision-language model that returns structured
  JSON, and honest numbers comparing it to the base model and to Claude.
- **Viewer (secondary):** someone watching a demo: an image is dropped, JSON appears, a leaderboard proves the claim.

## Product Purpose

OCR Studio turns a folder of documents into a measured, fine-tuned local OCR model, end to end, in one local web
app: dataset → schema → (auto-label + review) → playground → evaluate → LoRA train → evaluate again → export
report. Success: the definition-of-done walkthrough runs entirely from the UI, and the exported report shows the
trained model beating base on micro-F1 with ≥ 95% valid JSON.

## Positioning

Local-first and evidence-first. The data never leaves the Mac except on explicit Claude calls, the test split is
locked and human-verified, and every claim is backed by per-field P/R/F1, latency and cost per 1,000 docs against
the base model and a frontier API. It replaces notebooks, MLX scripts and screenshots stitched together by hand.

## Operating Context

- Long-running local jobs: training (minutes to hours, `caffeinate`), evaluation, auto-labelling with spend.
- The builder watches live streams (loss, logs, progress, cost) and flips between sections while jobs run.
- Hardware matters and is always visible: chip, unified memory, tier, idle/training.
- Documents: CORD-v2 receipts sample (800/100/100), user zips of PNG/JPG/PDF with `labels.jsonl`.
- Keyboard-heavy review sessions (Enter / E / arrows) over hundreds of rows.

## Capabilities and Constraints

- Five sections: Datasets, Label Review, Playground, Train, Evaluate. Single local user, no auth.
- Field types: `text`, `number`, `date`, `list item`. Model ids: base, `claude`, `run:<id>`.
- Claude baseline can be disabled (no LiteLLM credentials); training disabled off Apple Silicon or while the test
  split is unverified. Disabled controls always say why.
- Dark and light themes, persisted. Empty, loading and error states on every page; actions toast.

## Brand Commitments

Name: **OCR Studio**. No logo or palette exists. The spec asks for a modern SaaS look on shadcn/ui with neutral
greys plus one accent, an Inter-like sans, generous spacing, motion ≤ 200 ms respecting reduced motion.

## Evidence on Hand

CORD-v2 sample data locally (`dataset/cord-v2/data/*.parquet`). No real eval results, benchmarks or screenshots
exist yet: every number in the mockup is synthetic and labelled as such in the design notes.

## Product Principles

1. Numbers over adjectives: every model claim is a measured column with its delta.
2. Never hide why: disabled, failed, flagged and invalid always carry a text reason.
3. The test split is sacred: locked, verified, visibly separate.
4. Long jobs stay legible: progress, ETA, cost and logs are always one glance away.
5. Local and private by default; any outbound call is explicit.

## Accessibility & Inclusion

WCAG AA contrast in both themes, every control keyboard reachable with a visible focus ring, labelled inputs,
color never the only signal (status chips and badges carry text), `prefers-reduced-motion` honoured.
