"""QA (T-21): restart during a run, shutdown kills the worker, concurrency, cancelled runs as models."""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_api_runs import fast_mock, manager, wait_run, wait_until  # noqa: F401
from test_training_data import make_dataset

from app.core import infer, registry
from app.core.config import Settings
from app.main import create_app

BASE = "http://127.0.0.1"


def _status(c: TestClient, run_id: str) -> dict:
    return c.get(f"/api/runs/{run_id}").json()


def test_graceful_restart_during_run_kills_worker_and_shows_reason(
    settings: Settings, static_dir: Path
) -> None:
    settings.mock.steps = 1000
    settings.mock.step_delay_ms = 20
    make_dataset(settings)
    with TestClient(create_app(settings, static_dir=static_dir), base_url=BASE) as c:
        run = c.post("/api/runs", json={"dataset_id": "ds1"}).json()
        queued = c.post("/api/runs", json={"dataset_id": "ds1"}).json()
        job = manager(c).get(run["job_id"])
        wait_until(lambda: any(e["type"] == "metric" for e in job.log.since(0)))
        pid = manager(c)._processes[job.id].pid
    # shutdown: the worker process group must be gone
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("training worker survived server shutdown")
    registry.close_thread_connections()
    settings.mock.steps = 4
    settings.mock.step_delay_ms = 1
    with TestClient(create_app(settings, static_dir=static_dir), base_url=BASE) as c:
        after = _status(c, run["id"])
        assert after["status"] == "failed" and after["error"], after  # "Server shut down during training"
        # the queued run survives the restart and is trained afterwards
        q = _status(c, queued["id"])
        assert q["status"] in ("queued", "running", "done")
        wait_until(lambda: _status(c, queued["id"])["status"] in ("done", "failed", "cancelled"))
        assert _status(c, queued["id"])["status"] == "done"


def test_concurrent_posts_never_run_two_workers(client: TestClient, settings: Settings) -> None:
    settings.mock.steps = 10
    settings.mock.step_delay_ms = 10
    make_dataset(settings)
    with ThreadPoolExecutor(5) as pool:
        runs = [
            r.json()
            for r in pool.map(lambda _: client.post("/api/runs", json={"dataset_id": "ds1"}), range(5))
        ]
    assert len({r["id"] for r in runs}) == 5
    max_running = 0
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        statuses = [r["status"] for r in client.get("/api/runs").json()]
        max_running = max(max_running, statuses.count("running"))
        if all(s == "done" for s in statuses):
            break
        time.sleep(0.01)
    assert max_running <= 1
    assert all(r["status"] == "done" for r in client.get("/api/runs").json())


def test_cancelled_run_is_not_a_model(client: TestClient, settings: Settings) -> None:
    settings.mock.steps = 500
    settings.mock.step_delay_ms = 10
    make_dataset(settings)
    run = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
    job = manager(client).get(run["job_id"])
    wait_until(lambda: any("val_loss" in e for e in job.log.since(0)))
    client.post(f"/api/runs/{run['id']}/cancel")
    assert wait_run(client, run)["status"] == "cancelled"
    with pytest.raises(infer.UnknownModelError):
        infer.resolve_model(f"run:{run['id']}", settings)


def test_run_ids_and_cancel_edges(client: TestClient, settings: Settings) -> None:
    make_dataset(settings)
    for bad in ["nope", "..%2F..%2Fetc", "a" * 100]:
        assert client.get(f"/api/runs/{bad}").status_code == 404
        assert client.post(f"/api/runs/{bad}/cancel").status_code in (404, 405)  # %2F decodes to a path split
        assert client.get(f"/api/runs/{bad}/events").status_code in (404, 405)
    run = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
    assert wait_run(client, run)["status"] == "done"
    assert client.post(f"/api/runs/{run['id']}/cancel").status_code == 409
    r = client.post("/api/runs", json={"dataset_id": "ds1"}, headers={"origin": "http://evil.example"})
    assert r.status_code == 403
    assert client.post("/api/runs", json={"dataset_id": "ds1", "hyperparams": {"lr": 5}}).status_code == 422
    assert client.post("/api/runs", json={"dataset_id": "ds1", "base_model": "claude"}).status_code == 400


def test_training_files_never_contain_test_rows(client: TestClient, settings: Settings) -> None:
    make_dataset(settings, splits={"train": 3, "val": 1, "test": 3})
    run = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
    wait_run(client, run)
    data_dir = Path(settings.paths.runs) / run["id"] / "data"
    text = "".join(p.read_text() for p in data_dir.glob("*.jsonl"))
    assert "test0.png" not in text and "test1.png" not in text and "test2.png" not in text
    assert text.count("\n") == 4


def test_unverified_test_split_409_counts_and_verifying_unblocks(
    client: TestClient, settings: Settings
) -> None:
    make_dataset(settings, verified_test=False)
    r = client.post("/api/runs", json={"dataset_id": "ds1"})
    assert r.status_code == 409 and r.json()["count"] == 2 and "verified" in r.json()["detail"]
    registry.connect(settings).execute("UPDATE rows SET verified = 1 WHERE dataset_id = 'ds1'")
    assert client.post("/api/runs", json={"dataset_id": "ds1"}).status_code == 201
