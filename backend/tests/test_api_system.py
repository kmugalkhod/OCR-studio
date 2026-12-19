from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import hardware, registry
from app.core.config import Settings
from app.core.hardware import HardwareInfo

ROOT = Path(__file__).resolve().parents[2]
SECRET = "sk-should-never-leak-1234"


@pytest.fixture
def m4_16gb(monkeypatch: pytest.MonkeyPatch) -> HardwareInfo:
    hw = HardwareInfo("Apple M4", 16.0, True, True, "Darwin", "arm64")
    monkeypatch.setattr(hardware, "get_hardware", lambda: hw)
    return hw


def test_system_returns_every_fr5_field(client: TestClient, m4_16gb: HardwareInfo) -> None:
    body = client.get("/api/system").json()
    assert body["chip"] == "Apple M4"
    assert body["memory_gb"] == 16.0
    assert body["apple_silicon"] is True and body["metal"] is True
    assert body["tier"]["base_model"] == "qwen2-vl-2b-4bit" and body["tier"]["batch_size"] == 1
    assert {"epochs", "lr", "lora_r", "lora_alpha", "grad_accum", "max_pixels"} <= set(body["tier"])
    assert body["training"] == {"enabled": True, "reason": None}
    assert body["baseline"]["configured"] is False
    assert body["mock"] is True
    assert body["busy"] == "idle"


def test_system_never_returns_the_api_key(
    settings: Settings, static_dir: Path, m4_16gb: HardwareInfo
) -> None:
    from app.main import create_app

    settings.env.llm_base_url = "http://proxy.local/v1"
    settings.env.llm_api_key = SECRET
    with TestClient(create_app(settings, static_dir=static_dir), base_url="http://127.0.0.1") as c:
        res = c.get("/api/system")
    assert res.status_code == 200
    assert SECRET not in res.text
    assert res.json()["baseline"]["configured"] is True


def test_busy_when_a_run_is_running(client: TestClient, settings: Settings, m4_16gb: HardwareInfo) -> None:
    conn = registry.connect(settings)
    conn.execute("INSERT INTO datasets VALUES ('d1', 'demo', '{}', 'now', NULL, 'import')")
    conn.execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, created_at)"
        " VALUES ('r1', 'd1', 'm', 'running', 'now')"
    )
    assert client.get("/api/system").json()["busy"] == "training"


def test_intel_disables_training_unless_mock(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    intel = HardwareInfo("Intel(R) Core(TM) i7", 32.0, False, False, "Darwin", "x86_64")
    monkeypatch.setattr(hardware, "get_hardware", lambda: intel)
    assert client.get("/api/system").json()["training"]["enabled"] is True  # mock bypass (ADR-0005)
    monkeypatch.setenv("MOCK_MODELS", "0")
    training = client.get("/api/system").json()["training"]
    assert training["enabled"] is False and "Apple Silicon" in training["reason"]


# ---- run.py ----

sys.path.insert(0, str(ROOT))
import run  # noqa: E402


def test_ensure_frontend_builds_only_when_dist_missing(tmp_path: Path) -> None:
    frontend = tmp_path / "frontend"
    frontend.mkdir()
    (frontend / "package.json").write_text("{}")
    calls: list[list[str]] = []

    def fake_run(cmd, cwd):  # noqa: ANN001, ANN202
        calls.append(list(cmd))
        if cmd[1:] == ["run", "build"]:
            (frontend / "dist").mkdir()
            (frontend / "dist" / "index.html").write_text("ok")
        return 0

    assert run.ensure_frontend(frontend, fake_run, npm="npm") is True
    assert calls == [["npm", "install", "--no-audit", "--no-fund"], ["npm", "run", "build"]]
    calls.clear()
    assert run.ensure_frontend(frontend, fake_run, npm="npm") is True
    assert calls == []  # already built


def test_ensure_frontend_survives_build_failure(tmp_path: Path) -> None:
    frontend = tmp_path / "frontend"
    (frontend / "node_modules").mkdir(parents=True)
    (frontend / "package.json").write_text("{}")
    assert run.ensure_frontend(frontend, lambda cmd, cwd: 1, npm="npm") is False


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_run_py_serves_health_and_spa(settings: Settings, static_dir: Path) -> None:
    port = _free_port()
    env = {**os.environ, "OCR_STUDIO_STATIC_DIR": str(static_dir), "MOCK_MODELS": "1"}
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py"), "--port", str(port), "--no-build"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 30
        while True:
            try:
                health = httpx.get(f"{base}/api/health", timeout=1)
                break
            except httpx.TransportError:
                assert proc.poll() is None, "run.py exited early"
                assert time.monotonic() < deadline, "server did not start"
                time.sleep(0.2)
        assert health.status_code == 200 and health.json()["status"] == "ok"
        index = httpx.get(f"{base}/", timeout=5)
        assert index.status_code == 200 and "OCR Studio" in index.text
        assert "OCR Studio" in httpx.get(f"{base}/train", timeout=5).text
    finally:
        proc.terminate()
        proc.wait(10)
