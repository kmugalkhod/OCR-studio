"""QA (T-12): POST /api/ocr and GET /api/models through the app, with edge cases."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fixtures.zipfactory import ac1_zip, pdf_bytes, png_bytes

from app.core import registry
from app.core.config import Settings

EVIDENCE = os.environ.get("QA_EVIDENCE")


def log(title: str, r) -> None:  # noqa: ANN001
    if EVIDENCE:
        with open(EVIDENCE, "a") as fh:
            fh.write(f"### {title}\nHTTP {r.status_code}\n{r.text[:2000]}\n\n")


def ocr(client: TestClient, blob: bytes, model_id: str, name: str = "r.png", **form: str):
    return client.post("/api/ocr", data={"model_id": model_id, **form}, files={"file": (name, blob)})


def base_id(client: TestClient) -> str:
    return next(m["id"] for m in client.get("/api/models").json() if m["kind"] == "local")


SHAPE = {"fields", "raw", "valid", "errors", "latency_ms", "tokens", "model", "page", "schema_source"}


@pytest.mark.parametrize("which", ["base", "claude"])
def test_ocr_shape_base_and_claude(client: TestClient, which: str) -> None:
    mid = base_id(client) if which == "base" else "claude"
    r = ocr(client, png_bytes((10, 20, 30), (64, 64)), mid)
    log(f"POST /api/ocr model={mid} png", r)
    assert r.status_code == 200, r.text
    body = r.json()
    assert SHAPE <= set(body) and body["model"] == mid and body["page"] is None
    assert body["schema_source"] == "default" and isinstance(body["errors"], list)
    assert ocr(client, png_bytes((10, 20, 30), (64, 64)), mid).json()["raw"] == body["raw"]  # repeat


def test_pdf_page_one(client: TestClient) -> None:
    r = ocr(client, pdf_bytes(3), base_id(client), name="doc.pdf")
    log("POST /api/ocr pdf (3 pages)", r)
    assert r.status_code == 200 and r.json()["page"] == 1


@pytest.mark.parametrize(
    ("blob", "mid", "name", "status"),
    [
        (b"", "BASE", "e.png", 400),
        (b"not an image", "BASE", "x.png", 400),
        (b"%PDF-1.4 broken", "BASE", "x.pdf", 400),
        (b"PNG", "nope-model", "x.png", 400),
        (b"PNG", "run:missing", "x.png", 400),
        (b"PNG", "run:../../etc", "x.png", 400),
    ],
)
def test_ocr_bad_inputs(client: TestClient, blob: bytes, mid: str, name: str, status: int) -> None:
    if blob == b"PNG":
        blob = png_bytes()
    r = ocr(client, blob, base_id(client) if mid == "BASE" else mid, name=name)
    log(f"POST /api/ocr bad input {name} model={mid}", r)
    assert r.status_code == status, r.text
    assert "Traceback" not in r.text


def test_ocr_missing_fields_and_unknown_dataset(client: TestClient) -> None:
    assert client.post("/api/ocr", data={"model_id": "claude"}).status_code == 422
    assert ocr(client, png_bytes(), "").status_code == 422
    r = ocr(client, png_bytes(), "claude", dataset_id="../x")
    assert r.status_code == 404
    assert ocr(client, png_bytes(), "claude", dataset_id="deadbeef").status_code == 404


def test_ocr_dataset_schema(client: TestClient) -> None:
    dsid = client.post(
        "/api/datasets",
        data={"name": "d", "schema": json.dumps({"total": "number"})},
        files={"zip": ("d.zip", ac1_zip())},
    ).json()["dataset"]["id"]
    r = ocr(client, png_bytes(), "claude", dataset_id=dsid)
    log("POST /api/ocr with dataset_id (schema {total:number})", r)
    assert r.status_code == 200 and r.json()["schema_source"] == "dataset"


def test_models_claude_disabled_then_enabled(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOCK_MODELS", "0")
    r = client.get("/api/models")
    log("GET /api/models (MOCK_MODELS=0, no LLM_* env)", r)
    claude = next(m for m in r.json() if m["id"] == "claude")
    assert claude["available"] is False and claude["reason"] and "LLM_" in claude["reason"]
    assert "sk-" not in r.text
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-qa-secret-123")
    from app.core.config import reset_settings, get_settings

    reset_settings()
    client.app.state.settings = get_settings()
    r = client.get("/api/models")
    log("GET /api/models (MOCK_MODELS=0, LLM_* set)", r)
    claude = next(m for m in r.json() if m["id"] == "claude")
    assert claude["available"] is True and "sk-qa-secret-123" not in r.text


def test_finished_run_listed(client: TestClient, settings: Settings) -> None:
    conn = registry.connect(settings)
    conn.execute("INSERT INTO datasets VALUES ('d', 'd', '{}', 'x', NULL, 'upload')")
    conn.execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, metrics_json, created_at, finished_at)"
        " VALUES ('runqa', 'd', ?, 'done', NULL, '2026-12-19', '2026-12-19')",
        (base_id(client),),
    )
    r = client.get("/api/models")
    log("GET /api/models with a finished run", r)
    assert "run:runqa" in {m["id"] for m in r.json()}
    o = ocr(client, png_bytes(), "run:runqa")
    log("POST /api/ocr model=run:runqa", o)
    assert o.status_code == 200 and o.json()["model"] == "run:runqa"
