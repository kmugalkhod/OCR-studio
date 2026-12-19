"""QA (T-24): auto-label edge cases found in the live check."""

from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient
from fixtures.zipfactory import images_only_zip
from test_api_autolabel import upload, wait_status

from app.core import registry
from app.core.config import Settings


@pytest.mark.xfail(strict=True, reason="QA bug T-24: concurrent POST autolabel starts several jobs (TOCTOU)")
def test_concurrent_starts_create_exactly_one_job(client: TestClient, settings: Settings) -> None:
    dsid = upload(client, images_only_zip(12))
    barrier = threading.Barrier(5)
    codes: list[int] = []

    def start() -> None:
        barrier.wait()
        codes.append(client.post(f"/api/datasets/{dsid}/autolabel").status_code)

    threads = [threading.Thread(target=start) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    jobs = (
        registry.connect(settings)
        .execute("SELECT id FROM jobs WHERE kind = 'autolabel' AND ref_id = ?", (dsid,))
        .fetchall()
    )
    for j in jobs:
        wait_status(client, j["id"], ("done", "failed", "cancelled"))
    assert sorted(codes) == [202, 409, 409, 409, 409], codes
    assert len(jobs) == 1


def test_bad_bodies_and_unknown_datasets(client: TestClient) -> None:
    dsid = upload(client, images_only_zip(3))
    assert client.post(f"/api/datasets/{dsid}/autolabel/estimate", json={"limit": 0}).status_code == 422
    assert client.post(f"/api/datasets/{dsid}/autolabel/estimate", json={"temperature": 2}).status_code == 422
    assert client.post(f"/api/datasets/{dsid}/autolabel/estimate", json={"scope": "bogus"}).status_code == 422
    for path in ("autolabel/estimate", "autolabel", "schema/suggest"):
        assert client.post(f"/api/datasets/nope/{path}").status_code == 404
    assert client.get("/api/datasets/nope/teacher-accuracy").status_code == 404
    r = client.post(f"/api/datasets/{dsid}/autolabel", headers={"origin": "http://evil.example"})
    assert r.status_code == 403


def test_estimate_math_matches_config(client: TestClient, settings: Settings) -> None:
    dsid = upload(client, images_only_zip(7))
    est = client.post(f"/api/datasets/{dsid}/autolabel/estimate").json()
    p, a = settings.prices, settings.autolabel
    assert est["docs"] == 7 and est["passes"] == 2
    assert est["est_input_tokens"] == 7 * p.est_tokens_per_image_in * 2
    assert est["est_output_tokens"] == 7 * p.est_tokens_per_image_out * 2
    cost = (
        est["est_input_tokens"] * p.claude_usd_per_m_input
        + est["est_output_tokens"] * p.claude_usd_per_m_output
    ) / 1e6
    assert est["est_cost_usd"] == pytest.approx(cost, abs=1e-4)
    assert est["est_minutes"] == pytest.approx(7 * 2 * a.est_seconds_per_call / a.concurrency / 60, abs=0.05)
