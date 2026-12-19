# OCR Studio

<!-- Keep this under a page. When Claude makes the same mistake twice, the correction goes here. -->

## Commands
- Setup (install deps): `python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt && npm --prefix frontend install`
- Build: `npm --prefix frontend run build`
- Test: `.venv/bin/pytest -q backend/tests`
- Lint: `.venv/bin/ruff check backend && npm --prefix frontend run lint`

## Verifying your work
- Run `python .sdlc/bin/sdlc.py verify` (setup → build → test → lint) before reporting any task complete, and paste the output.
- New dependency: add it to the manifest (requirements.txt / pyproject.toml / package.json) with a version constraint, then run verify — the setup step installs it. Never pip/npm install ad hoc.
- If a test fails, fix the code, not the test. Never skip, delete or loosen a failing test.
- For bug fixes: reproduce the bug as a failing test first (`/sdlc:bugfix`).

## Conventions
- Product brief: `spec/build-brief.md` (user stories US1–US5, constitution notes, definition of done).
- Backend: Python 3.11+, FastAPI, Pydantic v2; every public function has a docstring. Tests never import MLX (ML calls mocked; `MOCK_MODELS=1`).
- Frontend: React 18 + TS + Vite + Tailwind + shadcn/ui, TanStack Query, Recharts.
- Config over code: model ids, memory tiers and prices live in `config.yaml`. Never commit weights, datasets or `.env`.
<!-- Language/framework versions, patterns that matter, naming. -->

## Architecture
- See `sdlc/ARCHITECTURE.md`. Run the app: `python run.py` (serves API at `/api` and the React app at `/`, port 8000).
<!-- Top-level folders and what lives where. Generated code you must never edit. -->

## How work flows here (AI-native SDLC)
- Every change lives in `sdlc/changes/<date>-<slug>/`: intent.md -> spec.md -> plan.md -> code + tests -> review.md.
- Nothing is implemented without an accepted plan.md. When the implementation departs from the plan, update plan.md in the same commit.
- Governance files (`.sdlc/config.json`, `.sdlc/state/`, `.sdlc/bin/`) are human-owned; hooks block edits to them.
- The agent never pushes to a protected branch and never runs a production action without a release authorization.
- Settings live in `sdlc.yaml` (YOLO, model per phase, team size, ports, commands). When the user asks to change a setting, edit that file and tell them what changed; never change it on your own initiative.

## Things Claude gets wrong
<!-- One line per repeated mistake. -->
