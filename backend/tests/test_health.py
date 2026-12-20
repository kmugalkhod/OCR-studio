from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core import registry
from app.core.config import Settings, mock_mode
from app.main import create_app


def test_health_ok(client: TestClient) -> None:
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "mock": True}


def test_unknown_path_falls_back_to_index(client: TestClient) -> None:
    res = client.get("/datasets/abc/review")
    assert res.status_code == 200
    assert "OCR Studio" in res.text
    assert client.get("/assets/app.js").text == "console.log('ok')"


def test_unknown_api_path_is_404_not_index(client: TestClient) -> None:
    assert client.get("/api/nope").status_code == 404


def test_static_path_traversal_serves_index(client: TestClient, tmp_path: Path) -> None:
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    res = client.get("/..%2Fsecret.txt")
    assert "secret" not in res.text


def test_without_dist_only_api_is_served(settings: Settings, tmp_path: Path) -> None:
    app = create_app(settings, static_dir=tmp_path / "missing")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get("/api/health").status_code == 200
        assert c.get("/datasets").status_code == 404


def test_openapi_is_under_api(client: TestClient) -> None:
    assert client.get("/api/openapi.json").status_code == 200


def test_bad_host_rejected(client: TestClient) -> None:
    res = client.get("/api/health", headers={"host": "evil.example.com"})
    assert res.status_code == 400


def test_foreign_origin_rejected_on_post(client: TestClient) -> None:
    res = client.post("/api/health", headers={"origin": "https://evil.example.com"})
    assert res.status_code == 403


def test_own_origin_passes_the_origin_check(client: TestClient) -> None:
    # /api/health is GET-only, so passing the origin check means FastAPI answers 405, not 403.
    assert client.post("/api/health", headers={"origin": "http://127.0.0.1:8000"}).status_code == 405


def test_dev_origin_passes_only_in_dev_mode(
    settings: Settings, static_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.config import get_settings, reset_settings

    dev = {"origin": "http://localhost:5173"}
    assert settings.server.dev_origin is None
    with TestClient(create_app(settings, static_dir=static_dir), base_url="http://127.0.0.1:8000") as c:
        assert c.post("/api/health", headers=dev).status_code == 403
    monkeypatch.setenv("OCR_STUDIO_DEV", "1")
    reset_settings()
    dev_settings = get_settings()
    assert dev_settings.server.dev_origin == "http://localhost:5173"
    with TestClient(create_app(dev_settings, static_dir=static_dir), base_url="http://127.0.0.1:8000") as c:
        assert c.post("/api/health", headers=dev).status_code == 405
        assert c.post("/api/health", headers={"origin": "https://evil.example.com"}).status_code == 403


def test_baseline_model_comes_from_config_and_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    import yaml

    from app.core.config import DEFAULT_CONFIG, config_path, load_settings

    configured = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))["baseline"]["model"]
    assert load_settings(config_path()).env.baseline_model == configured
    monkeypatch.setenv("BASELINE_MODEL", "claude-other")
    assert load_settings(config_path()).env.baseline_model == "claude-other"


def test_mock_mode_from_env(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    assert mock_mode() is True
    monkeypatch.setenv("MOCK_MODELS", "0")
    assert mock_mode() is False


def test_settings_use_temp_paths(settings: Settings, tmp_path: Path) -> None:
    assert settings.paths.registry == tmp_path / "data" / "registry.db"
    assert settings.server.port == 8000
    assert settings.autolabel.concurrency == 4
    assert settings.model_by_id("claude") is not None


def test_registry_creates_tables_indexes_and_folders(settings: Settings) -> None:
    conn = registry.connect(settings)
    names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(registry.TABLES) <= names
    indexes = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"idx_rows_dataset_split", "idx_runs_status", "idx_jobs_status"} <= indexes
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    for folder in (settings.paths.datasets, settings.paths.runs, settings.paths.reports):
        assert folder.is_dir()
    assert registry.connect(settings) is conn  # one connection per thread


def _seed(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO datasets VALUES ('d1', 'demo', '{}', '2026-12-19', NULL, 'import')")
    conn.execute(
        "INSERT INTO rows (id, dataset_id, image_path, split, fields_json, status, source)"
        " VALUES ('r1', 'd1', 'a.png', 'test', '{\"total\": \"1\"}', 'labeled', 'import')"
    )


def test_split_cannot_change_after_insert(settings: Settings) -> None:
    conn = registry.connect(settings)
    _seed(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE rows SET split = 'train' WHERE id = 'r1'")
    conn.execute("UPDATE rows SET verified = 1 WHERE id = 'r1'")  # other columns stay editable
    assert conn.execute("SELECT split FROM rows WHERE id = 'r1'").fetchone()[0] == "test"


def test_dataset_hash_tracks_labels(settings: Settings) -> None:
    conn = registry.connect(settings)
    _seed(conn)
    first = registry.dataset_hash("d1", conn)
    assert first == registry.dataset_hash("d1", conn)
    conn.execute("UPDATE rows SET fields_json = '{\"total\": \"2\"}' WHERE id = 'r1'")
    assert registry.dataset_hash("d1", conn) != first


def test_config_without_baseline_section_starts_and_reports_claude_unavailable(
    tmp_path: Path, static_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import re

    from app.core.baseline import claude_status
    from app.core.config import DEFAULT_CONFIG, get_settings, reset_settings

    text = DEFAULT_CONFIG.read_text(encoding="utf-8")
    stripped = re.sub(r"^baseline:\n(?:[ \t]+.*\n)+", "", text, flags=re.MULTILINE)
    assert "baseline:" not in stripped
    config = tmp_path / "no-baseline.yaml"
    config.write_text(stripped, encoding="utf-8")
    monkeypatch.setenv("OCR_STUDIO_CONFIG", str(config))
    monkeypatch.setenv("MOCK_MODELS", "0")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    reset_settings()
    settings = get_settings()
    assert settings.env.baseline_model is None
    available, reason = claude_status(settings)
    assert available is False and "baseline.model" in reason and "BASELINE_MODEL" in reason
    with TestClient(create_app(settings, static_dir=static_dir), base_url="http://127.0.0.1:8000") as c:
        body = c.get("/api/system").json()["baseline"]
        assert body["available"] is False and body["model"] is None and "baseline.model" in body["reason"]
    monkeypatch.setenv("BASELINE_MODEL", "claude-from-env")
    reset_settings()
    assert get_settings().env.baseline_model == "claude-from-env"
    assert claude_status(get_settings()) == (True, None)
