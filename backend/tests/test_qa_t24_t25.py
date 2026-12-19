"""QA (T-24, T-25): human edits during a running auto-label job, cross-dataset access, review."""

from __future__ import annotations

import json
import threading

import pytest
from fastapi.testclient import TestClient
from fixtures.zipfactory import images_only_zip
from test_api_autolabel import upload, wait_status
from test_autolabel import FakeClient

from app.core import autolabel, registry
from app.core.config import Settings

HUMAN = {"menu": [{"name": "HUMAN", "count": "1", "price": "5"}], "subtotal": None, "tax": None, "total": "5"}


def _rows(settings: Settings, ds: str) -> list[dict]:
    conn = registry.connect(settings)
    q = "SELECT * FROM rows WHERE dataset_id = ? ORDER BY CASE split WHEN 'test' THEN 0 WHEN 'val' THEN 1"
    return [dict(r) for r in conn.execute(q + " ELSE 2 END, image_path, id", (ds,))]


@pytest.mark.xfail(
    strict=True, reason="T-24 QA bug: _commit uses the row snapshot from job start; remove this marker with the fix"
)
def test_human_label_saved_while_job_runs_is_not_overwritten(
    client: TestClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A user labels a row by hand (PATCH) while auto-label runs; the job must not overwrite it."""
    settings.autolabel.concurrency = 1
    ds = upload(client, images_only_zip(4))
    gate = threading.Event()
    fake = FakeClient(gate=gate)  # answers VALID (total "1"), never the human fields
    monkeypatch.setattr(autolabel, "get_client", lambda settings: fake)
    job_id = client.post(f"/api/datasets/{ds}/autolabel").json()["job_id"]
    assert fake.started.wait(10)
    pending = _rows(settings, ds)[-1]  # last in job order: selected, not yet sent to Claude
    res = client.patch(f"/api/datasets/{ds}/rows/{pending['id']}", json={"fields": HUMAN})
    assert res.status_code == 200, res.text
    gate.set()
    wait_status(client, job_id, ("done",))
    after = next(r for r in _rows(settings, ds) if r["id"] == pending["id"])
    assert after["source"] == "human", after
    assert json.loads(after["fields_json"]) == HUMAN
    assert after["verified"] == 1


def test_patch_row_of_another_dataset_is_404(client: TestClient, settings: Settings) -> None:
    a = upload(client, images_only_zip(2))
    b = upload(client, images_only_zip(2))
    row_b = _rows(settings, b)[0]
    assert client.patch(f"/api/datasets/{a}/rows/{row_b['id']}", json={"fields": HUMAN}).status_code == 404
    assert _rows(settings, b)[0]["fields_json"] is None


@pytest.mark.parametrize(
    "body",
    [
        {"split": "train", "verified": True},
        {"verified": True, "source": "claude"},
        {"fields": HUMAN, "id": "x"},
        {"verified": "yes"},
        {"fields": "not-an-object"},
        {"fields": None, "verified": None},
    ],
)
def test_patch_rejects_adversarial_bodies(client: TestClient, settings: Settings, body: dict) -> None:
    ds = upload(client, images_only_zip(1))
    row = _rows(settings, ds)[0]
    assert client.patch(f"/api/datasets/{ds}/rows/{row['id']}", json=body).status_code == 422
    assert _rows(settings, ds)[0] == row


def test_repeat_accept_is_idempotent_and_queue_shrinks(client: TestClient, settings: Settings) -> None:
    ds = upload(client, images_only_zip(3))
    job_id = client.post(f"/api/datasets/{ds}/autolabel").json()["job_id"]
    wait_status(client, job_id, ("done",))
    q = client.get(f"/api/datasets/{ds}/review-queue").json()
    assert q["total"] == 3
    rid = q["items"][0]["id"]
    for _ in range(2):
        r = client.patch(f"/api/datasets/{ds}/rows/{rid}", json={"verified": True})
        assert r.status_code == 200 and r.json()["verified"] is True
    assert client.get(f"/api/datasets/{ds}/review-queue").json()["total"] == 2
