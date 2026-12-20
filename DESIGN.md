# OCR Studio design standard

Source of truth for every UI task. The reference render is
`sdlc/changes/2026-12-19-ocr-studio/design/mockup.html`; its `<style>` block holds these tokens verbatim, so copy
them into `frontend/src/index.css` as written.

## Direction

OCR Studio is a **local instrument bench**: each screen measures a model running on this Mac, and long jobs stay in
view the whole time. It follows the pinned shadcn/ui look (neutral greys plus one accent, Inter) and borrows its
grammar from macOS pro tools such as Instruments and Activity Monitor: hairline borders, tables and lanes in place
of KPI tiles, tabular numerals, and status written out in words.

- **Mode:** Operate. The task, the state and familiar affordances come before expression.
- **Color strategy:** Restrained. Cobalt is the only accent, and it means two things: *the primary action* and
  *your trained model*. Do not use it for decoration.
- **Depth, not blank white (round 1 feedback):** the ground is cool tinted, never pure white. A graphite sidebar
  is used in both themes. Each page head sits on a cobalt wash with a faint instrument graticule (24px grid) that
  fades out downwards. Cards lift off the ground with a soft two-layer shadow and a tinted header strip, and
  dataset cards open with a strip of real document thumbnails.
- **Theme:** light and dark are both first class. Default to the system setting, persist the user's choice in
  `localStorage` (`ocr-studio-theme`), and apply it as the `dark` class on `<html>` (shadcn convention).

## Tokens

Store tokens as HSL triplets and use them as `hsl(var(--token))` (shadcn / Tailwind `colors` mapping).

### Color

| Token | Light | Dark | Use |
|---|---|---|---|
| `--background` | 223 32% 95% | 224 26% 7% | app ground (tinted, never pure white) |
| `--foreground` | 222 24% 11% | 220 16% 93% | text |
| `--card` / `--popover` | 0 0% 100% | 224 22% 10.5% / 222 16% 13% | surfaces |
| `--card-head` | 223 40% 98.2% | 224 22% 12.5% | tinted card header strip |
| `--band` | 226 70% 92% | 228 50% 16% | page-head wash (linear, fades out by 300px) |
| `--graticule` | 228 60% 50% @ 7% | 228 80% 70% @ 7% | 1px grid lines every 24px in the page head |
| `--muted` | 220 14% 94% | 222 14% 15% | tracks, skeleton, hover |
| `--muted-foreground` | 220 9% 37% | 220 10% 67% | secondary text (AA on card and muted) |
| `--border` | 220 13% 87% | 222 12% 21% | hairlines |
| `--input` | 220 11% 76% | 222 10% 32% | control borders (3:1 non-text) |
| `--primary` | 228 72% 47% | 228 92% 70% | primary button, selected, progress, trained series |
| `--primary-foreground` | 0 0% 100% | 228 50% 10% | text on primary |
| `--accent` / `--accent-foreground` | 228 70% 96% / 228 64% 34% | 228 40% 19% / 228 90% 84% | selected wash, "best" cell |
| `--ring` | 228 76% 50% | 228 92% 70% | focus ring |
| `--success` / `--success-soft` | 152 62% 27% / 150 46% 92% | 150 52% 62% / 152 38% 14% | valid, verified, done |
| `--warning` / `--warning-soft` | 32 88% 30% / 42 92% 90% | 38 92% 64% / 36 60% 14% | flagged, paused, blocked |
| `--danger` / `--danger-soft` | 0 68% 42% / 0 82% 96% | 0 86% 72% / 0 46% 16% | invalid, failed, destructive |
| `--info` / `--info-soft` | 228 64% 40% / 228 70% 95% | 228 90% 78% / 228 40% 17% | running, notes |
| `--flag` | 42 96% 88% | 40 60% 18% | low-confidence field wash |
| `--series-base` | 220 10% 52% | 220 10% 60% | base model in charts and dots |
| `--series-claude` | 28 82% 50% | 30 90% 60% | Claude baseline, val loss |
| `--series-trained` | 228 72% 50% | 228 92% 70% | trained run, train loss |
| `--sidebar` | 225 32% 11% | 225 30% 5% | graphite sidebar (dark in both themes) |
| `--sidebar-foreground` / `--sidebar-muted` | 222 30% 94% / 223 16% 68% | same / 223 14% 64% | sidebar text |
| `--sidebar-border` / `--sidebar-hover` / `--sidebar-active` | 225 22% 19% / 225 26% 16% / 228 52% 24% | 13% / 10% / 228 46% 20% | sidebar structure |
| `--sidebar-accent` | 228 96% 76% | 228 96% 76% | active icon, brand mark, sidebar progress, sidebar focus ring |
| `--code-bg` | 223 40% 97.5% | 224 24% 8.5% | code blocks |

The log console stays dark in both themes (`hsl(222 22% 9%)` ground, `hsl(220 14% 82%)` text).

### Type

- Display: **`Archivo`** (Google Fonts, variable `wdth,wght@62..125,400..800`; npm `@fontsource-variable/archivo`)
  set at `font-stretch: 106–115%`. It is a semi-expanded grotesk with the voice of an instrument label. Use it for
  page titles, card and section titles, the brand, empty-state titles, stat values and leaderboard numbers. Do not
  use it for body text, form controls or tables of text.
- Sans: `Inter` (Google Fonts, or the `@fontsource/inter` package), falling back to `-apple-system, "SF Pro Text"`.
  Inter is pinned by the spec ("Inter-like").
- Mono: `JetBrains Mono`, falling back to `ui-monospace, "SF Mono"`. Use it **only** for JSON, logs, file names,
  field paths and env vars.
- Hierarchy (font · size · weight · stretch):
  - **Page title (h2):** Archivo · 2.25rem (1.875 at ≤ 700px) · 750 · 112% · −0.025em · line-height 1.05
  - **Section title** (e.g. "5 worst samples"): Archivo · 1.25rem · 700 · 110%
  - **Card title (h3):** Archivo · 1.0625rem · 650 · 106% (dataset card names 1.1875rem · 110%)
  - **Stat value:** Archivo · 1.5rem · 700 · 108% · tabular
  - **Page description:** Inter · 0.9375rem · muted · max 58ch
  - **Body:** Inter · .875rem · 400. **Labels / nav:** Inter · .8125–.875rem · 500. **Captions:** Inter · .75rem
- Weights: 400 body, 500 labels and nav, 600–750 display. Sentence case everywhere. Do not put
  eyebrows above headings.
- Every number uses `font-variant-numeric: tabular-nums`, and numeric table columns are right aligned.

### Space, radius, shadow, motion

- 4px base scale: 4, 8, 12, 16, 20, 24, 32, 40. Page padding is 24/28 on desktop and 18/16 at 390px. Cards pad
  18–20 and gaps are 16.
- Radius: `--radius` 8px for controls, 12px (`--radius-lg`) for cards and dialogs, pill shape for chips and the
  hardware badge.
- Shadow: `--shadow-card` (`0 1px 2px` at 5% plus `0 8px 24px -12px` at 18%, neutral navy) for resting cards, `--shadow-md` for card hover, `--shadow-lg` for dialogs, toasts and the
  document in the viewer. No colored glows.
- Motion: 160ms `cubic-bezier(.16,1,.3,1)` on color and shadow, and a 200ms rise for toasts. Everything turns off
  under `prefers-reduced-motion`.

## Layout

- Shell: a full-height 240px graphite sidebar (brand + "Local VLM workbench", the five sections with count pills,
  and an **activity card** pinned at the bottom that shows running jobs with progress). A 52px translucent top bar
  over the main area holds the local-only context on the left and the hardware badge and theme toggle on the right.
  The main area starts with the page-head wash and graticule.
- At ≤ 700px the sidebar is hidden, the brand mark moves into the top bar, and a 5-item bottom tab bar replaces the sidebar. The hardware badge drops the memory
  figure, every grid collapses to one column, and tables scroll horizontally with a sticky first column.
- Page head: title, a one-sentence description, and actions on the right with at most one primary action.
- Main + side column pages (detail, review, train) use `minmax(0,1fr) 340px`.

## Components

| Component | Rules |
|---|---|
| Button | Variants: primary, outline, ghost, danger (outline red), sm, icon. States: hover, focus ring (2px ring, 2px offset), disabled (50% opacity, plus a reason linked with `aria-describedby`), loading (spinner and a gerund label). |
| StatusChip | Pill shape. **Always icon + text**: Running, Queued, Done, Failed, Cancelled, Paused, Valid JSON, Invalid JSON, Verified, Unverified, Test · locked, Low confidence. |
| HardwareBadge | Chip · memory · status dot + the word Idle or Training. `role=status`. |
| Dropzone | Dashed border at rest. Drag-over turns it solid cobalt on the accent wash. It is focusable (`role=button`, Enter or Space opens the picker), and a rejected file gets a red border plus a danger banner that names the expected layout. |
| JsonViewer | Mono font on code-bg. Keys use accent-foreground, strings success, numbers warning, null italic muted. |
| JsonDiff | A gold row on danger-soft and a pred row on success-soft, each with a text tag (`gold` / `pred` / `same`). |
| JsonEditor | Mono textarea that validates live. Shows an inline error with the line number and the fix, or a green "Valid schema · N fields". Save stays disabled while invalid. |
| ModelPicker | Toggle buttons (radio for a single model, checkbox in Compare or Evaluate, max 3). Each shows its series dot. Disabled models are dashed with `aria-disabled` and the reason shown in text. |
| Banner | info, success, warning, danger. Icon, title, reason, optional action. No side stripe. |
| Toast | Bottom right (above the tab bar on mobile). Icon, title, one-line detail. |
| EmptyState / ErrorState | Small line illustration (empty only), title, one sentence that names what to do, actions. Errors name the problem and the recovery. |
| Skeleton | Shimmer blocks that match the final layout, with `aria-busy` on the container. |
| LossChart | Train line uses `--series-trained` (solid 2px). Val uses `--series-claude` (dashed with dots at eval steps). An epoch divider and a live end dot. |
| FieldF1Chart | Grouped bars in base / Claude / trained order using the series tokens, a 0–1 axis, and a legend. Always paired with the P/R/F1 table. |
| Leaderboard | Best value per column gets the accent wash, bold text and a `best` text marker (never color alone). Δ columns are green or red **with a sign**. |
| LogConsole | Dark panel with time stamps muted, warnings amber, metric steps cobalt. `role=log`. |
| ImageViewer | Muted ground, document with `--shadow-lg`, a floating zoom/pan toolbar and a zoom % pill. |
| Review field | Label above the input. Flagged fields get the `--flag` wash, a warning inset ring and a "Pass 1 · Pass 2" reason line. |

## States (every page)

Every page has default/filled, empty (with the next action), loading (skeleton), error (with retry and copy
details), and disabled-with-reason. Every action raises a toast. The mockup's State bar lists each one per screen.

## Accessibility

WCAG AA in both themes (muted text ≥ 4.5:1 on card and muted, control borders ≥ 3:1). A visible focus ring on
every interactive element. Every input has a label. Color is never the only signal (chips, the `best` marker, Δ
signs, the gold/pred tags). Keyboard shortcuts in Label Review are also shown on screen as buttons. Honour reduced
motion.
