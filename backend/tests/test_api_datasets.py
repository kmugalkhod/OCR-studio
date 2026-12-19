from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from fixtures.zipfactory import ac1_zip

from app.core import data, registry
from app.core.schema import DEFAULT_CORD_SCHEMA


@pytest.fixture
def dataset_id(client: TestClient) -> str:
    res = client.post(
        "/api/datasets",
        data={"name": "receipts", "schema": json.dumps(DEFAULT_CORD_SCHEMA)},
        files={"zip": ("d.zip", ac1_zip(), "application/zip")},
    )
    assert res.status_code == 201, res.text
    return res.json()["dataset"]["id"]


def test_list_and_detail(client: TestClient, dataset_id: str) -> None:
    listed = client.get("/api/datasets").json()
    assert [d["id"] for d in listed] == [dataset_id]
    item = listed[0]
    assert item["total"] == 5 and item["invalid"] == 1
    assert set(item["verified_pct"]) == {"train", "val", "test"}
    assert item["stats"]["test"]["total"] >= 1  # b.jpg is pinned to test

    detail = client.get(f"/api/datasets/{dataset_id}").json()
    assert detail["schema"] == DEFAULT_CORD_SCHEMA
    assert detail["report"]["invalid_count"] == 1
    assert {"path": "menu[].name", "type": "list item", "item_type": "text", "group": "menu"} in detail[
        "fields"
    ]
    test = detail["stats"]["test"]
    assert test["verified_pct"] == round(100 * test["verified"] / test["total"], 1)


def test_unknown_dataset_is_404(client: TestClient) -> None:
    assert client.get("/api/datasets/nope").status_code == 404
    assert client.get("/api/datasets/nope/rows").status_code == 404
    assert client.delete("/api/datasets/nope").status_code == 404


def test_rows_filters_and_paging(client: TestClient, dataset_id: str) -> None:
    all_rows = client.get(f"/api/datasets/{dataset_id}/rows").json()
    assert all_rows["total"] == 5 and len(all_rows["items"]) == 5
    row = all_rows["items"][0]
    for key in ("id", "image", "image_url", "split", "status", "fields", "verified", "source", "error"):
        assert key in row

    invalid = client.get(f"/api/datasets/{dataset_id}/rows", params={"status": "invalid"}).json()
    assert [r["image"] for r in invalid["items"]] == ["missing.png"]
    assert invalid["items"][0]["error"] == data.MISSING_IMAGE

    test_rows = client.get(f"/api/datasets/{dataset_id}/rows", params={"split": "test"}).json()
    assert test_rows["items"] and all(r["split"] == "test" for r in test_rows["items"])

    page = client.get(f"/api/datasets/{dataset_id}/rows", params={"limit": 2, "offset": 4}).json()
    assert page["total"] == 5 and len(page["items"]) == 1
    assert client.get(f"/api/datasets/{dataset_id}/rows", params={"split": "bogus"}).status_code == 422
    assert client.get(f"/api/datasets/{dataset_id}/rows", params={"limit": 0}).status_code == 422


def test_image_route_serves_and_rejects_traversal(client: TestClient, dataset_id: str) -> None:
    rows = client.get(f"/api/datasets/{dataset_id}/rows").json()["items"]
    png = next(r for r in rows if r["image"] == "a.png")
    res = client.get(png["image_url"])
    assert res.status_code == 200
    assert res.headers["content-type"] == "image/png"
    assert res.content.startswith(b"\x89PNG")

    missing = next(r for r in rows if r["image"] == "missing.png")
    assert client.get(missing["image_url"]).status_code == 404
    for bad in (
        f"/api/datasets/{dataset_id}/rows/..%2F..%2Fetc/image",
        f"/api/datasets/{dataset_id}/rows/unknown/image",
        f"/api/datasets/..%2F..%2Fetc/rows/{png['id']}/image",
        f"/api/datasets/other/rows/{png['id']}/image",
    ):
        assert client.get(bad).status_code == 404, bad


def test_image_route_refuses_paths_outside_the_dataset(client: TestClient, dataset_id: str) -> None:
    settings = client.app.state.settings
    secret = data.dataset_dir(settings, dataset_id).parent.parent / "secret.png"
    secret.write_bytes(b"\x89PNGsecret")
    conn = registry.connect(settings)
    row_id = conn.execute("SELECT id FROM rows WHERE dataset_id = ? LIMIT 1", (dataset_id,)).fetchone()[0]
    conn.execute("UPDATE rows SET image_path = '../../secret.png' WHERE id = ?", (row_id,))
    res = client.get(f"/api/datasets/{dataset_id}/rows/{row_id}/image")
    assert res.status_code == 404


def test_put_schema_revalidates_and_updates_invalid_counts(client: TestClient, dataset_id: str) -> None:
    res = client.put(f"/api/datasets/{dataset_id}/schema", json={"schema": {"total": "number"}})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["schema"] == {"total": "number"}
    assert body["invalid"] == 5  # 4 labels now have unexpected fields + the missing image
    assert any("unexpected field 'menu'" in e["reason"] for e in body["report"]["invalid"])

    splits_before = {
        r["id"]: r["split"] for r in client.get(f"/api/datasets/{dataset_id}/rows").json()["items"]
    }
    res = client.put(f"/api/datasets/{dataset_id}/schema", json={"schema": DEFAULT_CORD_SCHEMA})
    assert res.json()["invalid"] == 1 and res.json()["labeled"] == 4
    splits_after = {
        r["id"]: r["split"] for r in client.get(f"/api/datasets/{dataset_id}/rows").json()["items"]
    }
    assert splits_after == splits_before


def test_put_invalid_schema_is_400_with_reason(client: TestClient, dataset_id: str) -> None:
    res = client.put(f"/api/datasets/{dataset_id}/schema", json={"schema": {"total": "money"}})
    assert res.status_code == 400
    assert "unknown type 'money'" in res.json()["detail"]
    assert client.get(f"/api/datasets/{dataset_id}").json()["schema"] == DEFAULT_CORD_SCHEMA


def test_delete_removes_rows_and_files(client: TestClient, dataset_id: str) -> None:
    settings = client.app.state.settings
    folder = data.dataset_dir(settings, dataset_id)
    assert folder.is_dir()
    assert client.delete(f"/api/datasets/{dataset_id}").status_code == 204
    assert not folder.exists()
    conn = registry.connect(settings)
    assert conn.execute("SELECT COUNT(*) FROM rows WHERE dataset_id = ?", (dataset_id,)).fetchone()[0] == 0
    assert client.get(f"/api/datasets/{dataset_id}").status_code == 404
    assert client.delete(f"/api/datasets/{dataset_id}").status_code == 404


def test_delete_keeps_runs_that_reference_the_dataset(client: TestClient, dataset_id: str) -> None:
    conn = registry.connect(client.app.state.settings)
    conn.execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, created_at)"
        " VALUES ('r1', ?, 'base', 'done', 'x')",
        (dataset_id,),
    )
    assert client.delete(f"/api/datasets/{dataset_id}").status_code == 204
    assert conn.execute("SELECT dataset_id FROM runs WHERE id = 'r1'").fetchone()[0] == dataset_id
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
