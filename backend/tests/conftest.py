"""Every test gets its own config copy and data folder, with MOCK_MODELS=1."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import registry
from app.core.config import DEFAULT_CONFIG, Settings, get_settings, reset_settings
from app.main import create_app


@pytest.fixture(autouse=True)
def _fresh_sse_exit_event() -> Iterator[None]:
    """sse-starlette keeps one process-wide exit Event bound to the first event loop that streamed.

    Every TestClient runs its own loop, so without this reset the second SSE test in a session fails with
    "bound to a different event loop". Production has one loop, so this only matters in tests.
    """
    from sse_starlette.sse import AppStatus

    AppStatus.should_exit_event = None
    yield
    AppStatus.should_exit_event = None


@pytest.fixture(autouse=True)
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    config = tmp_path / "config.yaml"
    shutil.copy(DEFAULT_CONFIG, config)  # relative paths resolve inside tmp_path
    monkeypatch.setenv("OCR_STUDIO_CONFIG", str(config))
    monkeypatch.setenv("MOCK_MODELS", "1")
    for var in ("LLM_BASE_URL", "LLM_API_KEY", "BASELINE_MODEL"):
        monkeypatch.delenv(var, raising=False)
    reset_settings()
    yield get_settings()
    registry.close_thread_connections()
    reset_settings()


@pytest.fixture
def static_dir(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id=root>OCR Studio</div>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")
    return dist


@pytest.fixture
def client(settings: Settings, static_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app(settings, static_dir=static_dir), base_url="http://127.0.0.1:8000") as c:
        yield c


@pytest.fixture(autouse=True)
def _fresh_sse_exit_event() -> Iterator[None]:
    """sse-starlette caches one exit Event bound to the first event loop; each TestClient has its own loop."""
    from sse_starlette.sse import AppStatus

    AppStatus.should_exit_event = None
    yield
    AppStatus.should_exit_event = None
