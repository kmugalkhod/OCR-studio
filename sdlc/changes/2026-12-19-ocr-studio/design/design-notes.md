# Design notes: OCR Studio MVP (D-1)

Mockup: `design/mockup.html`. Open it in a browser and use the dark bar at the top to pick a Screen, a State, a
Theme and a Frame (desktop, 390px phone, or both). Deep links take the form `#screen/state/theme`, for example
`#evaluate/gates-fail/dark`. The standard lives in `/DESIGN.md` and the product context in `/PRODUCT.md`.

## Round 1 changes (human feedback: "more attractive, improve font and hierarchy, blank white; color is good")

- **Color kept:** the cobalt / graphite / series palette and the status colors are unchanged.
- **No more blank white:**
  - the ground is now cool tinted;
  - a graphite sidebar is used in both themes;
  - each page head sits on a cobalt wash with a faint 24px instrument graticule;
  - cards have a two-layer soft shadow and tinted header strips;
  - dataset cards open with a strip of document thumbnails;
  - dropzones and the image viewer get tinted gradients;
  - the primary button gets an inset highlight.
- **Type and hierarchy:** Archivo (semi-expanded, 650–750) is the display face for page titles (36px), section
  titles, card titles, stat values and leaderboard numbers. Inter stays for body and controls, and the page
  description is larger (15px) with a fixed measure. The full scale is in DESIGN.md → Type.
- **Layout:**
  - the brand moved into the sidebar header;
  - the top bar now states "Local · 127.0.0.1:8000 · data stays on this Mac";
  - mobile keeps the bottom tab bar, with the brand mark in the top bar.
- New tokens: `--card-head`, `--band`, `--graticule`, `--sidebar-*`, `--shadow-card`, `--font-display`,
  `--text-2xl`, `--text-3xl`.
- Detector after this round:
  - Inter is kept (pinned by the spec).
  - A remaining "glow" flag is the neutral navy card/button shadow and is a false positive.
  - The radial halos were replaced with linear washes.

## Direction (two sentences)

OCR Studio is a local instrument bench: a graphite sidebar and cool tinted surfaces with a graticule-washed page head, Archivo display titles over Inter body, one cobalt accent that means
"primary action / your trained model", hairline tables and lanes, tabular numerals, and status always written in
words. A sidebar activity card and the top-bar hardware badge keep training and auto-label jobs visible on every
screen, because those jobs run for minutes to hours.

## Process

- Followed the impeccable skill: context → init (wrote PRODUCT.md, inferred from intent and spec because this run
  has no question channel) → new-work concept seed (key `fb1856e9`, assigned grounded direction 7: "macOS
  pro-tool / Instruments vernacular") inside the pinned spec aesthetic → build → 2 screenshot rounds at 1280 and
  390 → impeccable detector.
- Detector findings: *overused font (Inter)* was kept because the spec pins an "Inter-like" font. *Width
  transition* on progress was removed (build progress with shadcn's transform-based indicator). *Colored glow* on
  the busy dot was removed. The finish-reviewer and documenter subagents were not run (no subagent tool in this
  run). DESIGN.md was written by hand from the built mockup.
- Unpresented challengers from the seed: monochrome product-marketing canon (fuses well, but it is a marketing
  grammar rather than an Operate one), jet-age ticket wallet, and vertical media feed (both fuse poorly with a
  dense data tool).

## Screens and states (mockup State bar)

| Screen | States |
|---|---|
| Shell (in every screen) | sidebar with counts, active item, activity card (busy / no jobs), hardware badge Idle/Training, theme toggle, mobile tab bar |
| Datasets | Filled (+ toast), Empty (first run, Load CORD), Loading skeleton, Error, Loading CORD (progress card), Upload dialog (focused dropzone), Drag over, Importing, 400 bad zip, Schema invalid (live), Import report (invalid rows table + toast) |
| Dataset detail | Filled (thumbnails, split tabs, pagination, validation report, splits, schema), Schema error (live editor, save disabled), Loading, Error |
| Label Review | Running (split viewer + flagged fields + verified % + auto-label progress), Images only (Suggest schema step), Estimate (cost, privacy note, confirm), Paused (+ toast), Accepted (% verified updated + toast), All verified (empty), Loading, Error (401 from proxy, resume) |
| Playground | Valid, Empty, Running (skeleton), Invalid (raw text + reason), Compare 3, Compare with Claude disabled (reason text + disabled card), Error (model download failed) |
| Train | Live run (progress, ETA, loss chart, log, cancel, runs table, tier card, form), No runs, Blocked (test split 62% verified, reason linked to the disabled Start), Not Apple Silicon, Cancelled (+ toast), Failed OOM (classified reason + retry), Loading |
| Evaluate | Results (gates passed, leaderboard with best marks, per-field chart + table, 5 worst diffs, export toast), Gates failed (reasons), By type tab, Running (per-model SSE progress), Empty, 409 unverified, Error |
| Components | color tokens, button states (hover/focus/disabled/loading), inputs (focus/error/disabled), select, switch, segmented tabs, every StatusChip, progress, skeleton, tooltip, dropzone states, banners, toasts, JSON viewer |

## Tokens

All tokens are CSS variables at the top of the mockup `<style>` (shadcn HSL triplets, `.theme-dark` →
`.dark` in the app). The full table is in DESIGN.md. Chart series are fixed: base = `--series-base` (slate),
Claude = `--series-claude` (amber), trained run = `--series-trained` (cobalt). Use these in Recharts, the model
dots and the legends.

## Interactions

- Theme toggle in the top bar persists to `localStorage`. The sidebar and the mobile tab bar navigate.
- Dropzone: click, Enter or Space opens the picker. Drag-over shows the solid accent state. Rejection shows a
  banner that names the expected layout.
- Schema editor validates on input (debounced ~250ms). The error names the line and the fix. Save stays disabled
  while invalid.
- Label Review: `Enter` accepts and moves to the next row, `E` focuses the first field for editing, `←`/`→` go
  prev/next, `Esc` leaves edit. The shortcuts are shown as buttons with `kbd` hints, and on mobile Prev/Next
  buttons replace the hint bar. Accepting updates % verified and toasts.
- Auto-label: Suggest schema → Estimate (with privacy note) → Start → live progress, cost so far,
  Pause/Resume/Cancel.
- Train: Start is disabled with a visible reason linked by `aria-describedby`. The loss chart and log append
  live from SSE, and the log auto-scrolls unless the user has scrolled up. Cancel asks no confirmation (the best
  checkpoint is kept) and toasts.
- Evaluate: you can pick at most 3 models, and a 4th is disabled with a tooltip reason. Progress shows per model.
  Results replace the skeleton. The tabs are By field / By field type. Export downloads report.md.

## Accessibility

AA contrast in both themes (muted text tokens chosen for ≥ 4.5:1 on card and muted). A 2px ring with a 2px
offset on every interactive element. Labelled inputs. `role=status` on the hardware badge, `role=log` on the
console, `role=progressbar` with values, `aria-busy` on skeletons, `role=alert` on errors. Color is never the only
signal: chips carry text, the leaderboard carries a `best` marker, deltas carry a sign, diffs carry gold/pred
tags. Reduced motion turns off the shimmer and the transitions.

## Assumptions (no human available in this run)

1. The spec's "neutral greys + one accent, Inter-like" is binding for body text and color, so the accent is
   cobalt and the body face is Inter. After the round 1 feedback, Archivo was added as the display face for
   headings and numbers (JetBrains Mono for data only).
2. The default theme follows the OS, and the user's toggle overrides it and persists.
3. The mobile breakpoint is ≤ 700px with a bottom tab bar. The app is desktop-first (a local Mac tool), but every
   screen works at 390px.
4. The sidebar activity card (running jobs) is an addition beyond FR-60. It reuses data already streamed by SSE
   and can be dropped if the team prefers.
5. The Label Review section count shows unverified rows in the queue. The Datasets count is the number of datasets.
6. Cancel run and Cancel job need no confirmation dialog, because nothing is lost (best checkpoint / finished
   rows kept). Delete dataset **does** need a confirm dialog (not drawn: standard shadcn AlertDialog, title
   "Delete cord?", body "1,000 rows and their images are removed from data/. Runs and evals stay.").
7. Every number, file name, run id and cost in the mockup is synthetic.
8. Mock receipt thumbnails stand in for the real `/rows/{id}/image` images.

## Which task builds what

| Task | Build | Mockup reference |
|---|---|---|
| **T-4** shadcn primitives set 1 | button (primary/outline/ghost/danger/sm/icon with hover, focus, disabled, loading), input, label, select, switch, tabs (underline + segmented), card, badge→StatusChip base, dialog, table, skeleton, progress, tooltip, toast (sonner), slider. Map the DESIGN.md tokens into `tailwind.config.ts` + `index.css` (`:root` / `.dark`). | Screen **Components** (both themes) |
| **T-5** App shell | AppShell, Sidebar (5 sections + counts + activity card), TopBar, HardwareBadge (`/api/system`: chip, memory, idle/training), ThemeToggle (persisted), mobile tab bar ≤ 700px, page discovery via `import.meta.glob('./pages/*.tsx')` | Every screen's frame; Datasets **Empty** shows the idle badge, others show training |
| **T-10** Datasets pages | Card grid (docs, fields, invalid, split bar + legend, test verified %), Load CORD (progress card + toast), Upload dialog (name, Dropzone, schema JsonEditor, import), import report table, Detail (split tabs, thumbnails, pagination, validation report, splits panel, schema view/edit) | **Datasets**: all states; **Dataset detail**: all states |
| **T-13** Shared components set 2 | Dropzone (keyboard + drag states), StatusChip (icon + text variants), EmptyState, ErrorState, JsonViewer, JsonEditor, JsonDiff, ImageViewer (zoom/pan toolbar), LossChart, FieldF1Chart, LogConsole, Leaderboard, ModelPicker, Banner | **Components** + their in-page use (Datasets upload states, Playground, Train, Evaluate) |
| **T-14** Playground | Schema select, ModelPicker + Compare switch, source Dropzone/preview, result card (JSON, valid/invalid badge, latency, tokens, copy), Compare: source on top + 3 columns, disabled model reason, invalid raw output, running skeleton, download error | **Playground**: Valid, Empty, Running, Invalid, Compare 3, Compare disabled, Error |
| **T-18** Evaluate | Setup (dataset + up to 3 models + Run), per-model SSE progress, gates banner (pass/fail with reasons), Leaderboard with best marks + Δ, By field / By field type tabs with chart + P/R/F1 table, 5 worst samples with image + JsonDiff, Export report.md + chart.png, 409 banner | **Evaluate**: all states |
| **T-22** Train | Tier card from `/api/system` (and the not-Apple-Silicon variant), hyperparameter form with tier defaults, Start with disabled reason, live run (progress, ETA, LossChart, LogConsole, Cancel), runs table with StatusChips + failure reason, failed/cancelled banners and toasts | **Train**: all states |
| **T-26** Label Review | Dataset + split picker with % verified, auto-label panel (3 steps: suggest schema, estimate + privacy note + confirm, progress with cost, pause/resume/cancel), review card (ImageViewer left, field form right, flagged fields with pass 1/2 reason), keyboard Enter/E/←/→/Esc, verified-per-split card, all-verified empty, 401 error with resume | **Label Review**: all states |
