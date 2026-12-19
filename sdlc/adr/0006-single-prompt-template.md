# ADR-0006: One prompt template, rendered once by the server

Status: accepted
Date: 2026-12-19 · Change: sdlc/changes/2026-12-19-ocr-studio

## Context
The constitution requires one prompt template shared by training and inference, so there is no drift. It is used
by local inference, Claude OCR, auto-label, the Claude columns in eval, and the training data.

## Options considered
1. **`core/prompting.py` exposes `build_messages(schema, image) -> messages` and `build_training_example(schema,
   image, fields)`.** The server renders training examples into `train.jsonl` and `val.jsonl` before spawning the
   worker. There is a single source of truth, and the worker cannot drift. It costs some disk space for the
   rendered JSONL (small, text only, images referenced by path).
2. **The worker imports `prompting.py` and renders at train time.** Same module, but the rendered prompt is never
   stored, so a later template change cannot be audited against a past run.
3. **Per-model templates in config.** Flexible, but it invites exactly the drift the constitution forbids.

## Decision
Option 1.
- The template text and a `PROMPT_VERSION` constant live in `prompting.py`.
- Each run's `config.json` records `prompt_version` and a hash of the template.
- Model-specific chat formatting (for example the Qwen2-VL image tokens) is applied by the `mlx-vlm` processor,
  not by the template.
- JSON repair (strip fences, take the outermost `{...}`) lives next to the template.

## Consequences
- A run's adapter is tied to a prompt version. If the template changes, older runs still work, but the UI can
  warn "trained with prompt vN".
- Golden tests snapshot the rendered prompt for the CORD schema.

## Revisit when
- Different base model families need materially different instructions to reach the quality gates.
