# Review: OCR Studio MVP

Reviewed: 2026-12-20 · Against: spec.md, plan.md, REVIEW.md, sdlc/ARCHITECTURE.md · Diff: main..c4f18de (team/2026-12-19-ocr-studio)

Three passes (bugs, security, compliance), two fix rounds, then a fresh-context verifier.
Final state: `sdlc.py verify` green (build PASS; 456 backend tests + 13 frontend unit tests PASS; ruff + eslint PASS),
Playwright e2e 36/36 including `dod.spec.ts` (AC-15), and the verifier walked the whole definition of done through the
API with mock models: PASS.

## Tally
Important: 0 · Nit: 5 · Pre-existing: 1

## Important
None open. Fixed in the two review rounds (each re-checked against the code by the round-2 reviewers and covered by a test):
- [bugs] jobs.py / sse.py: SSE seq restarted at 1 after a server restart, so reconnecting clients never got the terminal
  status. Fixed: `last_seq` persisted; rebuilt logs start past every seq a client may hold; terminal reconnect ends the stream
  (QA's strict xfail removed, crash test added).
- [bugs] evaluate.py: a local-inference block during an eval turned every prediction into a fake zero score. Fixed: the
  eval fails with a clear reason and partial metrics; MockPredictor now honours the block too.
- [bugs] normalize.py: Rupiah "60.000" read as 60, which under-scored CORD price fields. Fixed: dot thousands.
- [bugs] jobs.py: pause/resume accepted training jobs, which broke the one-training-at-a-time rule. Fixed: 409 for non-resumable kinds.
- [compliance] Routers wrote and read SQL directly, and evals ownership drifted. Fixed: Dataset service (`core/data.py`,
  `core/review.py`) owns rows/datasets, Job manager (`core/jobs.py`) owns runs/evals/jobs; both rules are enforced by tests.
- [compliance] No single AC-15 Playwright spec. Fixed: `frontend/e2e/dod.spec.ts`.
- [compliance] Unrecorded plan deviations. Fixed: plan.md Deviations, file and test lists synced.

## Nits
1. [compliance] `.env.example` lacks a commented `OCR_STUDIO_DEV=` line (the dev-origin flag used by `make dev`). The agent's
   permissions block `.env*` files, so this needs a one-line edit by hand.
2. [compliance] sdlc/ARCHITECTURE.md is documentation-stale. Its Configuration table lacks `baseline.model`,
   `limits.max_pdf_pages_per_import`, `limits.max_pdf_page_pixels` and `OCR_STUDIO_DEV`, and the Dataset service row lacks
   `core/review.py` and `core/training_data.py`. Behaviour matches; the doc should be updated through an architecture change.
3. [bugs] normalize.py: any string "d.ddd" now reads as thousands ("1.125" → 1125). This is the intended trade-off for receipts
   (recorded as ASSUMED in plan.md); revisit if a dataset has 3-decimal string quantities.
4. [bugs] UI "Load CORD sample" imports the full CORD set (FR-16; ~1,000 images, about 2 GB under `data/`) in one blocking request
   without progress. A limited CLI/E2E import that ran first is returned as "already loaded".
5. [security] Hugging Face downloads are not pinned to a revision, and `mlx-vlm` is a `>=` floor. Pin both after the first real
   `make smoke` on the Mac.

Further nits not listed (cap): about 8 UI polish items from QA, among them the sidebar nav scrolling away on long pages while
its activity card stays pinned, a toast stacking on repeat CORD loads, a wide model select on Train at 1280, and focus
landing about 200 ms after pressing E in Label Review.

Pre-existing (1): some core services still read tables owned by another service in read-only paths (e.g. the Eval job
counting unverified test rows). Writes are now owner-only; a follow-up could route the reads through owner functions.

## Plan conformance
plan.md Deviations now records every departure: namespace packages and router auto-include; `core/normalize.py`,
`core/review.py`, `core/training_data.py`; split dataset routers; `App.tsx` page auto-discovery; per-page e2e specs plus
`dod.spec.ts`; split test files with runtime fixtures; extra frontend components/lib modules and `node --test` units;
PRODUCT.md/DESIGN.md; the inference block living in `infer`; the review-round changes (seq persistence, eval interruption,
dot thousands, dev-origin flag, `baseline.model` in config.yaml, PDF caps, dependency floors); README Results left for the
builder to fill after `make smoke`. No undeclared deviations remain (round-2 compliance check).

Not verified by this loop (by design, see spec flagged concerns): real MLX training/inference and real Claude calls. They
run through mocks here, so all F1 numbers in tests and screenshots are mock outputs. The builder runs `make smoke` on the Mac.

## CLAUDE.md updates
Proposed for "Things Claude gets wrong" (both mistakes happened during this build):
- "When breakdown.json departs from plan.md, the task that introduces the departure appends it to plan.md Deviations in the
  same commit. A plan-listed file that is renamed, split or never created counts as a deviation."
- "Every guard real predictors enforce (InferenceBusyError, the local block) must also be enforced by MockPredictor, and each
  guard needs a test on the production call path, not a test-only helper."
No CLAUDE.md content is outdated by this change.
