from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fixtures.zipfactory import cord_fields, images_only_zip, labels_jsonl, make_zip, png_bytes

from app.core import autolabel, registry
from app.core.config import Settings
from app.core.schema import DEFAULT_CORD_SCHEMA
from app.main import create_app


def upload(client: TestClient, blob: bytes, schema: dict | None = None) -> str:
    form = {"name": "ds"}
    if schema is not None:
        form["schema"] = json.dumps(schema)
    res = client.post("/api/datasets", data=form, files={"zip": ("d.zip", blob, "application/zip")})
    assert res.status_code == 201, res.text
    return res.json()["dataset"]["id"]


def wait_status(client: TestClient, job_id: str, statuses: tuple[str, ...], timeout: float = 20) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in statuses:
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} never reached {statuses}: {job}")


def test_images_only_flow_suggest_estimate_label(client: TestClient, settings: Settings) -> None:
    ds = upload(client, images_only_zip(12))

    suggested = client.post(f"/api/datasets/{ds}/schema/suggest")
    assert suggested.status_code == 200, suggested.text
    body = suggested.json()
    assert body["valid"] is True and isinstance(body["schema"], dict) and len(body["images"]) == 5
    assert client.put(f"/api/datasets/{ds}/schema", json={"schema": body["schema"]}).status_code == 200

    est = client.post(f"/api/datasets/{ds}/autolabel/estimate").json()
    p = settings.prices
    assert est["docs"] == 12
    assert est["est_input_tokens"] == 12 * p.est_tokens_per_image_in * 2
    assert est["est_output_tokens"] == 12 * p.est_tokens_per_image_out * 2

    started = client.post(f"/api/datasets/{ds}/autolabel")
    assert started.status_code == 202, started.text
    job_id = started.json()["job_id"]
    assert started.json()["estimate"]["docs"] == 12
    job = wait_status(client, job_id, ("done", "failed"))
    assert job["status"] == "done" and job["progress"]["done"] == 12

    events = client.get(f"/api/jobs/{job_id}/events")
    assert events.status_code == 200
    data = [json.loads(line[5:]) for line in events.text.splitlines() if line.startswith("data:")]
    progress = [e for e in data if e["type"] == "progress" and "row_id" in e]
    assert len(progress) == 12 and progress[-1]["cost_usd"] > 0
    assert data[-1] == {**data[-1], "type": "status", "status": "done"}

    rows = client.get(f"/api/datasets/{ds}/rows", params={"limit": 100}).json()["items"]
    assert len(rows) == 12
    assert all(r["source"] == "claude" and r["verified"] is False and r["claude_fields"] for r in rows)
    assert client.post(f"/api/datasets/{ds}/autolabel/estimate").json()["docs"] == 0
    assert client.post(f"/api/datasets/{ds}/autolabel").status_code == 409  # nothing left


def test_pause_and_resume_through_the_jobs_api(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.autolabel.concurrency = 1
    ds = upload(client, images_only_zip(6))
    real = autolabel.label_row

    def slow(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        time.sleep(0.05)
        return real(*args, **kwargs)

    monkeypatch.setattr(autolabel, "label_row", slow)
    job_id = client.post(f"/api/datasets/{ds}/autolabel").json()["job_id"]
    assert client.post(f"/api/jobs/{job_id}/pause").status_code == 200
    paused = wait_status(client, job_id, ("paused",))
    assert paused["progress"]["done"] < 6
    assert client.post(f"/api/datasets/{ds}/autolabel").status_code == 409  # a paused job exists

    assert client.post(f"/api/jobs/{job_id}/resume").status_code == 200
    done = wait_status(client, job_id, ("done",))
    assert done["progress"]["done"] == 6
    conn = registry.connect(settings)
    labelled = conn.execute(
        "SELECT COUNT(*) FROM rows WHERE dataset_id = ? AND claude_fields_json IS NOT NULL", (ds,)
    ).fetchone()[0]
    assert labelled == 6


def test_restart_brings_back_paused_job_that_resumes(
    settings: Settings, static_dir: Path, tmp_path: Path
) -> None:
    with TestClient(create_app(settings, static_dir=static_dir), base_url="http://127.0.0.1:8000") as first:
        ds = upload(first, images_only_zip(3))
    registry.connect(settings).execute(
        "INSERT INTO jobs (id, kind, ref_id, status, progress_json, created_at)"
        " VALUES ('jobr', 'autolabel', ?, 'running', ?, '2026-12-19')",
        (ds, json.dumps({"scope": "unlabeled", "limit": None, "done": 0})),
    )
    with TestClient(create_app(settings, static_dir=static_dir), base_url="http://127.0.0.1:8000") as second:
        assert second.get("/api/jobs/jobr").json()["status"] == "paused"
        assert second.post("/api/jobs/jobr/resume").status_code == 200
        assert wait_status(second, "jobr", ("done",))["progress"]["done"] == 3


def test_cord_style_teacher_accuracy(client: TestClient) -> None:
    files: dict[str, bytes | str] = {f"images/r{i}.png": png_bytes((i, 5, 5), (6, 6)) for i in range(4)}
    files["labels.jsonl"] = labels_jsonl(
        [{"image": f"r{i}.png", "fields": cord_fields(f"{i + 1},500")} for i in range(4)]
    )
    ds = upload(client, make_zip(files), schema=DEFAULT_CORD_SCHEMA)
    before = client.get(f"/api/datasets/{ds}/rows").json()["items"]

    est = client.post(f"/api/datasets/{ds}/autolabel/estimate").json()
    assert est["scope"] == "all" and est["docs"] == 4
    assert (
        client.post(f"/api/datasets/{ds}/autolabel/estimate", json={"scope": "unlabeled"}).json()["docs"] == 0
    )
    job_id = client.post(f"/api/datasets/{ds}/autolabel", json={"limit": 3}).json()["job_id"]
    wait_status(client, job_id, ("done",))

    after = {r["id"]: r for r in client.get(f"/api/datasets/{ds}/rows").json()["items"]}
    for row in before:
        now = after[row["id"]]
        assert (now["fields"], now["source"], now["verified"]) == (row["fields"], "import", True)
    assert sum(1 for r in after.values() if r["claude_fields"]) == 3

    acc = client.get(f"/api/datasets/{ds}/teacher-accuracy").json()
    assert acc["rows"] == 3
    assert "total" in acc["per_field"] and {"precision", "recall", "f1"} <= set(acc["per_field"]["total"])
    assert 0 <= acc["micro"]["f1"] <= 1


def test_errors(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.post("/api/datasets/nope/autolabel/estimate").status_code == 404
    assert client.post("/api/datasets/nope/autolabel").status_code == 404
    assert client.post("/api/datasets/nope/schema/suggest").status_code == 404
    assert client.get("/api/datasets/nope/teacher-accuracy").status_code == 404
    ds = upload(client, images_only_zip(2))
    assert client.post(f"/api/datasets/{ds}/autolabel", json={"split": "test"}).status_code == 422
    assert client.post(f"/api/datasets/{ds}/autolabel", json={"limit": 0}).status_code == 422

    monkeypatch.setenv("MOCK_MODELS", "0")  # Claude not configured
    res = client.post(f"/api/datasets/{ds}/autolabel")
    assert res.status_code == 503 and "LLM_BASE_URL" in res.json()["detail"]
    assert client.post(f"/api/datasets/{ds}/schema/suggest").status_code == 503


def test_provider_errors_do_not_leak_details(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_key = f"fake-{uuid.uuid4().hex}"
    ds = upload(client, images_only_zip(2))

    class Leaky:
        def suggest_schema(self, image_paths: list[Path]) -> None:
            raise RuntimeError(f"upstream said: bad key {fake_key}")

    monkeypatch.setattr(autolabel, "get_client", lambda settings: Leaky())
    res = client.post(f"/api/datasets/{ds}/schema/suggest")
    assert res.status_code == 502 and fake_key not in res.text
