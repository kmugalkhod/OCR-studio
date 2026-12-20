# OCR Studio convenience targets. Every target runs from the repo root.
PY ?= .venv/bin/python
PORT ?= 8000

.PHONY: setup setup-mlx run dev smoke e2e test lint verify

setup:  ## create .venv and install backend + frontend dependencies
	python3 -m venv .venv
	.venv/bin/pip install -r backend/requirements-dev.txt
	npm --prefix frontend install

setup-mlx:  ## optional, Apple Silicon only: MLX + mlx-vlm for real local models and training
	.venv/bin/pip install -U pip  # older pip cannot parse mlx-vlm's extras metadata ("Invalid version: 'music'")
	.venv/bin/pip install -r backend/requirements-mlx.txt

run:  ## build the UI if needed and serve everything on http://127.0.0.1:$(PORT)
	$(PY) run.py --port $(PORT)

dev:  ## API with auto-reload on :8000 plus the Vite dev server on :5173 (proxies /api)
	@trap 'kill 0' INT TERM EXIT; \
	OCR_STUDIO_DEV=1 $(PY) -m uvicorn app.main:create_app --factory --reload --app-dir backend --host 127.0.0.1 --port 8000 & \
	npm --prefix frontend run dev

smoke:  ## 20 CORD test docs: base, Claude and a 1-epoch run (set MOCK_MODELS=1 to use fakes)
	PYTHONPATH=backend $(PY) -m app.cli smoke

e2e:  ## Playwright definition-of-done run against MOCK_MODELS=1 python run.py --port 8611
	npm --prefix frontend run e2e

test:  ## backend tests
	$(PY) -m pytest -q backend/tests

lint:  ## ruff + eslint
	$(PY) -m ruff check backend
	npm --prefix frontend run lint

verify:  ## setup, build, test and lint, exactly as CI and the agents run it
	python3 .sdlc/bin/sdlc.py verify
