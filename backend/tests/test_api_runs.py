from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_training_data import make_dataset

from app.core import hardware, infer, registry
from app.core.config import Settings
from app.core.hardware import HardwareInfo
from app.core.jobs import JobManager
from app.main import create_app

TIMEOUT = 60.0
RUN_FILES = {"adapters.safetensors", "adapter_config.json", "config.json", "metrics.json", "train.log"}


@pytest.fixture(autouse=True)
def fast_mock(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    settings.mock.steps = 8
    settings.mock.step_delay_ms = 5
    big_mac = HardwareInfo("Apple M4 Max", 64.0, True, True, "Darwin", "arm64")
    monkeypatch.setattr(hardware, "get_hardware", lambda: big_mac)


def read_sse(client: TestClient, url: str) -> list[dict]:
    events, current = [], {}
    with client.stream("GET", url) as res:
        assert res.status_code == 200
        for line in res.iter_lines():
            if line.startswith("data:"):
                current = json.loads(line[5:].strip())
            elif not line and current:
                events.append(current)
                current = {}
    return events


def manager(client: TestClient) -> JobManager:
    return client.app.state.jobs


def wait_run(client: TestClient, run: dict) -> dict:
    manager(client).wait(run["job_id"], TIMEOUT)
    return client.get(f"/api/runs/{run['id']}").json()


def wait_until(predicate, timeout: float = TIMEOUT) -> None:  # noqa: ANN001
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.02)


def test_run_lifecycle_sse_files_and_model(client: TestClient, settings: Settings) -> None:
    make_dataset(settings)
    res = client.post("/api/runs", json={"dataset_id": "ds1", "hyperparams": {"epochs": 1}})
    assert res.status_code == 201, res.text
    run = res.json()
    assert run["status"] in ("queued", "running")
    assert run["base_model"] == "qwen2.5-vl-3b-bf16"  # tier default for 64 GB
    assert run["config"]["hyperparams"]["epochs"] == 1 and run["config"]["hyperparams"]["lora_r"] == 16

    events = read_sse(client, f"/api/runs/{run['id']}/events")
    metrics = [e for e in events if e["type"] == "metric"]
    losses = [m["train_loss"] for m in metrics]
    assert len(losses) == 8 and all(a > b for a, b in zip(losses, losses[1:], strict=False))
    assert any("val_loss" in m for m in metrics)
    assert any(e["type"] == "progress" and "eta_s" in e for e in events)
    assert any(e["type"] == "log" for e in events)
    assert events[-1]["type"] == "status" and events[-1]["status"] == "done"
    assert events[-1]["best_step"] is not None

    done = wait_run(client, run)
    assert done["status"] == "done" and done["finished_at"] and done["error"] is None
    assert set(done["files"]) == RUN_FILES
    assert done["metrics"]["best_val_loss"] is not None
    assert RUN_FILES <= {p.name for p in (Path(settings.paths.runs) / run["id"]).iterdir()}
    resolved = infer.resolve_model(f"run:{run['id']}", settings)  # now usable as a model
    assert resolved.kind == "run" and resolved.adapter_path.is_file()
    assert [r["id"] for r in client.get("/api/runs").json()] == [run["id"]]


def test_second_run_stays_queued_until_first_finishes(client: TestClient, settings: Settings) -> None:
    settings.mock.steps = 30
    settings.mock.step_delay_ms = 20
    make_dataset(settings)
    first = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
    second = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
    assert second["status"] == "queued" and second["queue_position"] == 1
    wait_until(lambda: client.get(f"/api/runs/{first['id']}").json()["status"] == "running")
    assert client.get(f"/api/runs/{second['id']}").json()["status"] == "queued"

    assert wait_run(client, first)["status"] == "done"
    wait_until(lambda: client.get(f"/api/runs/{second['id']}").json()["status"] != "queued")
    assert wait_run(client, second)["status"] == "done"


def test_cancel_kills_the_worker_and_cancels(client: TestClient, settings: Settings) -> None:
    settings.mock.steps = 500
    settings.mock.step_delay_ms = 20
    make_dataset(settings)
    running = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
    queued = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
    job = manager(client).get(running["job_id"])
    wait_until(lambda: any(e["type"] == "metric" for e in job.log.since(0)))
    pid = manager(client)._processes[job.id].pid

    cancelled_queued = client.post(f"/api/runs/{queued['id']}/cancel").json()
    assert cancelled_queued["status"] == "cancelled"  # never started

    assert client.post(f"/api/runs/{running['id']}/cancel").status_code == 200
    after = wait_run(client, running)
    assert after["status"] == "cancelled"
    assert (
        json.loads((Path(settings.paths.runs) / running["id"] / "metrics.json").read_text())["status"]
        == "cancelled"
    )
    with pytest.raises(ProcessLookupError):
        os.killpg(pid, 0)  # the whole process group is gone
    assert client.post(f"/api/runs/{running['id']}/cancel").status_code == 409
    assert client.get(f"/api/runs/{queued['id']}").json()["status"] == "cancelled"


def test_failed_worker_marks_run_failed_with_classified_error(client: TestClient, settings: Settings) -> None:
    make_dataset(settings)
    registry.connect(settings).execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, config_json, created_at)"
        " VALUES ('oom1', 'ds1', 'qwen2-vl-2b-4bit', 'queued', ?, 'now')",
        (json.dumps({"mock": {"fail": "oom"}}),),
    )
    job = manager(client).submit_training("oom1")
    manager(client).wait(job.id, TIMEOUT)
    run = client.get("/api/runs/oom1").json()
    assert run["status"] == "failed" and "(oom)" in run["error"] and "lower tier" in run["error"]
    last = job.log.since(0)[-1]
    assert last["status"] == "failed" and last["error_kind"] == "oom" and last["hint"]


def test_restart_marks_orphaned_run_failed_and_requeues_queued(settings: Settings, static_dir: Path) -> None:
    make_dataset(settings)
    conn = registry.connect(settings)
    for run_id, status in (("orphan", "running"), ("waiting", "queued")):
        conn.execute(
            "INSERT INTO runs (id, dataset_id, base_model, status, config_json, created_at)"
            " VALUES (?, 'ds1', 'qwen2-vl-2b-4bit', ?, '{}', 'now')",
            (run_id, status),
        )
        conn.execute(
            "INSERT INTO jobs (id, kind, ref_id, status, progress_json, created_at)"
            " VALUES (?, 'train', ?, ?, '{}', 'now')",
            (f"job-{run_id}", run_id, status),
        )
    with TestClient(create_app(settings, static_dir=static_dir), base_url="http://127.0.0.1") as c:
        orphan = c.get("/api/runs/orphan").json()
        assert orphan["status"] == "failed" and "restarted" in orphan["error"]
        c.app.state.jobs.wait("job-waiting", TIMEOUT)
        assert c.get("/api/runs/waiting").json()["status"] == "done"


def test_unverified_test_split_gives_409(client: TestClient, settings: Settings) -> None:
    make_dataset(settings, verified_test=False)
    res = client.post("/api/runs", json={"dataset_id": "ds1"})
    assert res.status_code == 409
    assert res.json()["count"] == 2 and "verified" in res.json()["detail"]
    assert client.get("/api/runs").json() == []


def test_not_apple_silicon_refused_unless_mock(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_dataset(settings)
    intel = HardwareInfo("Intel(R) Core(TM) i9", 32.0, False, False, "Darwin", "x86_64")
    monkeypatch.setattr(hardware, "get_hardware", lambda: intel)
    monkeypatch.setenv("MOCK_MODELS", "0")
    res = client.post("/api/runs", json={"dataset_id": "ds1"})
    assert res.status_code == 409 and "Apple Silicon" in res.json()["detail"]
    monkeypatch.setenv("MOCK_MODELS", "1")
    run = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
    assert run["base_model"] == "qwen2.5-vl-3b-4bit"  # 32 GB tier
    assert wait_run(client, run)["status"] == "done"


def test_bad_requests(client: TestClient, settings: Settings) -> None:
    make_dataset(settings)
    assert client.post("/api/runs", json={"dataset_id": "nope"}).status_code == 404
    assert client.post("/api/runs", json={"dataset_id": "ds1", "base_model": "claude"}).status_code == 400
    assert (
        client.post("/api/runs", json={"dataset_id": "ds1", "hyperparams": {"epochs": 0}}).status_code == 422
    )
    assert client.get("/api/runs/missing").status_code == 404
    assert client.get("/api/runs/..%2Fx").status_code == 404


def test_worker_command_uses_caffeinate_on_macos(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import jobs

    m = JobManager(settings)
    monkeypatch.setattr(jobs.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(jobs.shutil, "which", lambda name: "/usr/bin/caffeinate")
    cmd = m.worker_command(Path("/runs/r1"), mock=True)
    assert cmd[:2] == ["caffeinate", "-i"] and cmd[-3:] == ["--run-dir", "/runs/r1", "--mock"]
    monkeypatch.setattr(jobs.platform, "system", lambda: "Linux")
    assert m.worker_command(Path("/runs/r1"), mock=False)[1:3] == ["-m", "app.train_worker"]


def test_running_training_on_small_mac_blocks_local_ocr(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0008 end to end: the job manager blocks local inference through infer.training_started."""
    import io

    from PIL import Image

    small_mac = HardwareInfo("Apple M2", 16.0, True, True, "Darwin", "arm64")
    monkeypatch.setattr(hardware, "get_hardware", lambda: small_mac)
    settings.mock.steps = 500
    settings.mock.step_delay_ms = 20
    make_dataset(settings)
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), (1, 2, 3)).save(buf, format="PNG")

    def ocr(model_id: str):  # noqa: ANN202
        files = {"file": ("r.png", buf.getvalue(), "image/png")}
        return client.post("/api/ocr", data={"model_id": model_id}, files=files)

    try:
        run = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
        job = manager(client).get(run["job_id"])
        wait_until(lambda: any(e["type"] == "metric" for e in job.log.since(0)))
        res = ocr("base")
        assert res.status_code == 409 and "Training in progress" in res.json()["detail"]
        assert ocr("claude").status_code == 200
        client.post(f"/api/runs/{run['id']}/cancel")
        wait_run(client, run)
        assert infer.local_block_reason() is None
        assert ocr("base").status_code == 200
    finally:
        infer.set_local_block(None)


def test_worker_env_has_no_llm_credentials(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from app.core import jobs as jobs_module

    monkeypatch.setenv("LLM_API_KEY", "sk-secret")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")
    seen: dict[str, str] = {}
    real_popen = subprocess.Popen

    def spy(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        seen.update(kwargs["env"])
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(jobs_module.subprocess, "Popen", spy)
    make_dataset(settings)
    run = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
    assert wait_run(client, run)["status"] == "done"
    assert "LLM_API_KEY" not in seen and "LLM_BASE_URL" not in seen and seen["PYTHONPATH"]


def test_cancel_after_worker_reported_done_keeps_run_done(client: TestClient, settings: Settings) -> None:
    make_dataset(settings)
    run = client.post("/api/runs", json={"dataset_id": "ds1"}).json()
    job = manager(client).get(run["job_id"])
    real_relay = manager(client)._relay

    def relay_then_cancel(ctx, line):  # noqa: ANN001, ANN202
        final = real_relay(ctx, line)
        if final and final.get("status") == "done":
            job.cancel_event.set()  # a cancel that lands after the worker saved its adapter
        return final

    manager(client)._relay = relay_then_cancel  # type: ignore[method-assign]
    wait_until(lambda: job.terminal)
    assert job.status == "done"
    assert wait_run(client, run)["status"] == "done"
