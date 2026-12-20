from __future__ import annotations

import json
from pathlib import Path

import pytest
from eval_fixtures import add_finished_run, make_dataset
from fastapi.testclient import TestClient

from app.core import infer, registry
from app.core.config import Settings
from app.core.evaluate import EVAL_FILES

TIMEOUT = 30.0


def read_sse(client: TestClient, url: str) -> list[dict]:
    events, current = [], {}
    with client.stream("GET", url) as res:
        assert res.status_code == 200
        for line in res.iter_lines():
            if line.startswith("id:"):
                current["id"] = int(line[3:].strip())
            elif line.startswith("data:"):
                current["data"] = json.loads(line[5:].strip())
            elif not line and "data" in current:
                events.append(current["data"] | {"_id": current["id"]})
                current = {}
    return events


def start(client: TestClient, dataset_id: str, models: list[str], **extra: object) -> dict:
    res = client.post("/api/evals", json={"dataset_id": dataset_id, "model_ids": models, **extra})
    assert res.status_code == 201, res.text
    return res.json()


def wait_done(client: TestClient, job_id: str) -> None:
    client.app.state.jobs.wait(job_id, TIMEOUT)


def test_eval_lifecycle(client: TestClient, settings: Settings, tmp_path: Path) -> None:
    dataset_id = make_dataset(settings, tmp_path)
    created = start(client, dataset_id, ["base", "claude"])
    eval_id = created["eval_id"]

    events = read_sse(client, f"/api/evals/{eval_id}/events")  # reads to the terminal status
    progress = [e for e in events if e["type"] == "progress"]
    assert progress[-1] == progress[-1] | {"done": 12, "total": 12, "model": "claude"}
    assert {e["model"] for e in progress} == {"base", "claude"}
    assert events[-1]["type"] == "status" and events[-1]["status"] == "done"

    folder = Path(settings.paths.reports) / eval_id
    for name in EVAL_FILES:
        assert (folder / name).is_file(), name

    body = client.get(f"/api/evals/{eval_id}").json()
    assert body["status"] == "done" and body["job_id"] == created["job_id"]
    metrics = body["metrics"]
    assert metrics["seed"] == settings.seed
    assert metrics["dataset_hash"] == registry.dataset_hash(dataset_id, registry.connect(settings))
    assert [m["model"] for m in metrics["leaderboard"]] == sorted(
        ["base", "claude"], key=lambda m: -metrics["models"][m]["micro_f1"]
    )
    for model in ("base", "claude"):
        m = metrics["models"][model]
        assert set(metrics["schema_fields"]) <= set(m["per_field"])
        assert {"text", "number", "list item"} >= set(m["by_type"]) - {"other"}
        assert 0 <= m["valid_json"] <= 1 and m["latency_p95_ms"] >= m["latency_ms"] * 0.5 and m["docs"] == 6
    assert metrics["models"]["base"]["delta_vs_claude"] is not None
    assert metrics["models"]["claude"]["delta_vs_base"] is not None
    assert metrics["gates"] is None  # no trained run

    listed = client.get("/api/evals").json()
    assert [e["id"] for e in listed] == [eval_id] and listed[0]["metrics"] is None

    report = client.get(f"/api/evals/{eval_id}/report")
    assert report.status_code == 200 and report.headers["content-type"].startswith("text/markdown")
    assert "attachment" in report.headers["content-disposition"]
    text = report.text
    assert "## Leaderboard" in text and "## Quality gates" in text
    for field in metrics["schema_fields"]:
        assert f"| {field} |" in text

    chart = client.get(f"/api/evals/{eval_id}/chart.png")
    assert chart.status_code == 200 and chart.content[:8] == b"\x89PNG\r\n\x1a\n"

    lines = (folder / "predictions.jsonl").read_text().splitlines()
    assert len(lines) == 12
    first = json.loads(lines[0])
    assert {"gold", "pred", "fields", "f1", "valid", "model", "row_id"} <= set(first)


def test_worst_samples_sorted_by_f1(client: TestClient, settings: Settings, tmp_path: Path) -> None:
    dataset_id = make_dataset(settings, tmp_path, n_test=8)
    created = start(client, dataset_id, ["base"])
    wait_done(client, created["job_id"])
    worst = client.get(f"/api/evals/{created['eval_id']}/samples?sort=worst&limit=5").json()
    assert len(worst) == 5
    f1s = [s["f1"] for s in worst]
    assert f1s == sorted(f1s)
    every = client.get(f"/api/evals/{created['eval_id']}/samples?sort=worst&limit=100").json()
    assert f1s == sorted(s["f1"] for s in every)[:5]
    best = client.get(f"/api/evals/{created['eval_id']}/samples?sort=best&limit=3").json()
    assert [s["f1"] for s in best] == sorted((s["f1"] for s in every), reverse=True)[:3]
    assert worst[0]["image_url"].startswith(f"/api/datasets/{dataset_id}/rows/")
    assert client.get(worst[0]["image_url"]).status_code == 200


def test_409_on_unverified_test_rows(client: TestClient, settings: Settings, tmp_path: Path) -> None:
    dataset_id = make_dataset(settings, tmp_path)
    conn = registry.connect(settings)
    conn.execute(
        "UPDATE rows SET verified = 0, source = 'claude' WHERE id IN"
        " (SELECT id FROM rows WHERE dataset_id = ? AND split = 'test' ORDER BY id LIMIT 2)",
        (dataset_id,),
    )
    res = client.post("/api/evals", json={"dataset_id": dataset_id, "model_ids": ["base"]})
    assert res.status_code == 409
    assert res.json()["count"] == 2 and "2 test row" in res.json()["detail"]
    assert client.get("/api/evals").json() == []


def test_409_when_no_valid_test_rows(client: TestClient, settings: Settings, tmp_path: Path) -> None:
    dataset_id = make_dataset(settings, tmp_path, n_test=0, n_train=2)
    res = client.post("/api/evals", json={"dataset_id": dataset_id, "model_ids": ["base"]})
    assert res.status_code == 409 and res.json()["count"] == 0


def test_gates_evaluated_when_a_run_is_included(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    dataset_id = make_dataset(settings, tmp_path)
    run = add_finished_run(settings, dataset_id)
    created = start(client, dataset_id, ["base", "claude", run])
    wait_done(client, created["job_id"])
    body = client.get(f"/api/evals/{created['eval_id']}").json()
    gates = body["metrics"]["gates"]
    assert gates is not None and isinstance(gates["gates_passed"], bool)
    checks = {c["name"] for c in gates["runs"][run]["checks"]}
    assert checks == {"valid_json", "beats_base", "all_fields_present"}
    assert body["gates_passed"] == gates["gates_passed"]
    assert gates["reasons"] == [] if gates["gates_passed"] else gates["reasons"]
    assert "## Quality gates" in client.get(f"/api/evals/{created['eval_id']}/report").text


def test_limit_and_bad_requests(client: TestClient, settings: Settings, tmp_path: Path) -> None:
    dataset_id = make_dataset(settings, tmp_path)
    created = start(client, dataset_id, ["base"], limit=2)
    wait_done(client, created["job_id"])
    assert client.get(f"/api/evals/{created['eval_id']}").json()["metrics"]["models"]["base"]["docs"] == 2

    post = lambda body: client.post("/api/evals", json=body)  # noqa: E731
    assert post({"dataset_id": dataset_id, "model_ids": ["nope"]}).status_code == 400
    assert post({"dataset_id": "missing", "model_ids": ["base"]}).status_code == 404
    assert post({"dataset_id": dataset_id, "model_ids": []}).status_code == 422
    assert post({"dataset_id": dataset_id, "model_ids": ["base", "claude", "base", "x"]}).status_code == 422
    assert client.get("/api/evals/missing").status_code == 404
    assert client.get("/api/evals/..%2Fx/report").status_code == 404


def test_local_block_mid_eval_fails_the_eval_instead_of_scoring_zeros(
    client: TestClient, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Training starts on a small Mac while the eval is scoring: the eval fails with a clear reason."""
    dataset_id = make_dataset(settings, tmp_path)
    real_get_predictor = infer.get_predictor

    def block_when_base_starts(model_id: str, *args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        predictor = real_get_predictor(model_id, *args, **kwargs)
        if model_id == "base":  # the block lands after the predictor exists, mid-eval
            infer.set_local_block("Training in progress: local models are paused.")
        return predictor

    monkeypatch.setattr(infer, "get_predictor", block_when_base_starts)
    try:
        created = start(client, dataset_id, ["claude", "base"])
        events = read_sse(client, f"/api/evals/{created['eval_id']}/events")
    finally:
        infer.set_local_block(None)
    final = events[-1]
    assert final["type"] == "status" and final["status"] == "failed"
    assert "Training in progress" in final["error"] and "claude (micro F1" in final["error"]
    assert client.get(f"/api/evals/{created['eval_id']}").json()["status"] == "failed"
    folder = Path(settings.paths.reports) / created["eval_id"]
    assert not (folder / "metrics.json").exists()
    assert "claude" in json.loads((folder / "partial_metrics.json").read_text())
    base_preds = [
        json.loads(line)
        for line in (folder / "predictions.jsonl").read_text().splitlines()
        if json.loads(line)["model"] == "base"
    ]
    assert base_preds == []  # no fake zero-score predictions were recorded


def test_failed_prediction_stores_error_type_not_provider_text(
    client: TestClient, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core import mocks

    class ProviderError(Exception):
        status_code = 500

    def boom(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        raise ProviderError("upstream said: key sk-secret-123 is invalid")

    monkeypatch.setattr(mocks.MockPredictor, "predict", boom)
    dataset_id = make_dataset(settings, tmp_path)
    created = start(client, dataset_id, ["base"])
    wait_done(client, created["job_id"])
    folder = Path(settings.paths.reports) / created["eval_id"]
    text = (folder / "predictions.jsonl").read_text()
    assert "sk-secret-123" not in text
    assert json.loads(text.splitlines()[0])["errors"] == ["prediction failed: ProviderError (500)"]


def test_error_label_redacts_provider_errors_and_keeps_local_messages() -> None:
    from app.core.evaluate import _error_label

    class ProviderError(Exception):
        status_code = 429

    class ResponseError(Exception):
        response = None

    assert _error_label(ProviderError("key sk-1 rate limited")) == "ProviderError (429)"
    assert _error_label(ResponseError("echo of sk-1")) == "ResponseError"
    local = FileNotFoundError("image r1.png is missing")
    assert _error_label(local) == "FileNotFoundError: image r1.png is missing"
    assert _error_label(RuntimeError()) == "RuntimeError"
