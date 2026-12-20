from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from fixtures.zipfactory import cord_fields, images_only_zip

from app.core import registry
from app.core.config import Settings
from app.core.schema import DEFAULT_CORD_SCHEMA


@pytest.fixture
def dataset(client: TestClient, settings: Settings) -> dict[str, dict]:
    """An images-only dataset whose rows are turned into Claude-labelled rows with chosen flags."""
    res = client.post(
        "/api/datasets",
        data={"name": "ds", "schema": json.dumps(DEFAULT_CORD_SCHEMA)},
        files={"zip": ("d.zip", images_only_zip(8), "application/zip")},
    )
    assert res.status_code == 201, res.text
    ds = res.json()["dataset"]["id"]
    conn = registry.connect(settings)
    rows = conn.execute(
        "SELECT id, split, image_path FROM rows WHERE dataset_id = ? ORDER BY image_path", (ds,)
    )
    rows = [dict(r) for r in rows]
    # 8 images: all test (N < 50). Give them flags 0..3 and one unlabeled row.
    flags = [[], ["total"], ["total", "tax"], ["menu[0].price", "tax", "total"], ["tax"], [], ["total"], None]
    for row, flagged in zip(rows, flags, strict=True):
        if flagged is None:
            continue  # stays unlabeled: nothing to review
        conn.execute(
            "UPDATE rows SET fields_json = ?, claude_fields_json = ?, status = 'labeled', source = 'claude',"
            " verified = 0, low_confidence_json = ? WHERE id = ?",
            (json.dumps(cord_fields()), json.dumps(cord_fields()), json.dumps(flagged), row["id"]),
        )
        row["flags"] = len(flagged)
    return {"id": ds, "rows": {r["id"]: r for r in rows}}


def _queue(client: TestClient, ds: str, **params: object) -> dict:
    res = client.get(f"/api/datasets/{ds}/review-queue", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def test_queue_orders_most_flagged_first_and_skips_unlabeled(client: TestClient, dataset: dict) -> None:
    q = _queue(client, dataset["id"])
    assert q["total"] == 7
    flagged = [item["flagged"] for item in q["items"]]
    assert flagged == sorted(flagged, reverse=True) == [3, 2, 1, 1, 1, 0, 0]
    assert all(not item["verified"] for item in q["items"])
    assert all(item["fields"] is not None for item in q["items"])


def test_queue_puts_test_split_first_and_filters_by_split(
    client: TestClient, settings: Settings, dataset: dict
) -> None:
    conn = registry.connect(settings)
    # Add a heavily flagged val row: it still comes after every test row by default.
    conn.execute(
        "INSERT INTO rows (id, dataset_id, image_path, split, fields_json, status, source, verified,"
        " low_confidence_json) VALUES ('valrow', ?, 'images/v.png', 'val', ?, 'labeled', 'claude', 0, ?)",
        (dataset["id"], json.dumps(cord_fields()), json.dumps(["a", "b", "c", "d", "e"])),
    )
    q = _queue(client, dataset["id"])
    assert [i["split"] for i in q["items"]] == ["test"] * 7 + ["val"]
    only_val = _queue(client, dataset["id"], split="val")
    assert [i["id"] for i in only_val["items"]] == ["valrow"]
    page = _queue(client, dataset["id"], limit=2, offset=1)
    assert page["total"] == 8 and [i["flagged"] for i in page["items"]] == [2, 1]


def test_invalid_rows_come_before_valid_ones_with_equal_flags(
    client: TestClient, settings: Settings, dataset: dict
) -> None:
    ds = dataset["id"]
    zero_flag = [rid for rid, r in dataset["rows"].items() if r.get("flags") == 0]
    registry.connect(settings).execute(
        "UPDATE rows SET status = 'invalid', error = 'bad' WHERE id = ?", (zero_flag[-1],)
    )
    tail = _queue(client, ds)["items"][-2:]
    assert [i["status"] for i in tail] == ["invalid", "labeled"]


def test_accept_sets_verified_and_leaves_the_queue(client: TestClient, dataset: dict) -> None:
    ds = dataset["id"]
    first = _queue(client, ds)["items"][0]
    res = client.patch(f"/api/datasets/{ds}/rows/{first['id']}", json={"verified": True})
    assert res.status_code == 200, res.text
    row = res.json()
    assert row["verified"] is True and row["source"] == "claude" and row["fields"] == first["fields"]
    assert first["id"] not in [i["id"] for i in _queue(client, ds)["items"]]
    back = client.patch(f"/api/datasets/{ds}/rows/{first['id']}", json={"verified": False})
    assert back.json()["verified"] is False


def test_edit_revalidates_and_sets_source_human(
    client: TestClient, settings: Settings, dataset: dict
) -> None:
    ds = dataset["id"]
    target = _queue(client, ds)["items"][0]
    hash_before = (
        registry.connect(settings).execute("SELECT hash FROM datasets WHERE id = ?", (ds,)).fetchone()[0]
    )
    fixed = cord_fields("12,345")
    res = client.patch(f"/api/datasets/{ds}/rows/{target['id']}", json={"fields": fixed})
    assert res.status_code == 200, res.text
    row = res.json()
    assert row["fields"] == fixed and row["verified"] is True and row["source"] == "human"
    assert row["status"] == "labeled" and row["low_confidence"] == []
    assert row["claude_fields"] == cord_fields()  # the Claude answer is kept for teacher accuracy
    hash_after = (
        registry.connect(settings).execute("SELECT hash FROM datasets WHERE id = ?", (ds,)).fetchone()[0]
    )
    assert hash_after != hash_before


def test_invalid_edit_is_422_with_reasons_and_nothing_saved(client: TestClient, dataset: dict) -> None:
    ds = dataset["id"]
    target = _queue(client, ds)["items"][0]
    res = client.patch(f"/api/datasets/{ds}/rows/{target['id']}", json={"fields": {"total": "abc"}})
    assert res.status_code == 422
    detail = res.json()["detail"]
    assert (
        "missing field 'menu'" in detail["errors"]
        and "'total': expected a number, got 'abc'" in detail["errors"]
    )
    rows = client.get(f"/api/datasets/{ds}/rows", params={"limit": 50}).json()["items"]
    unchanged = next(r for r in rows if r["id"] == target["id"])
    assert unchanged["fields"] == target["fields"] and unchanged["verified"] is False


def test_split_in_payload_is_rejected_and_split_unchanged(client: TestClient, dataset: dict) -> None:
    ds = dataset["id"]
    target = _queue(client, ds)["items"][0]
    assert target["split"] == "test"
    for payload in (
        {"split": "train"},
        {"verified": True, "split": "train"},
        {"fields": cord_fields(), "split": "val"},
    ):
        res = client.patch(f"/api/datasets/{ds}/rows/{target['id']}", json=payload)
        assert res.status_code == 422, payload
    rows = client.get(f"/api/datasets/{ds}/rows", params={"limit": 50}).json()["items"]
    row = next(r for r in rows if r["id"] == target["id"])
    assert row["split"] == "test" and row["verified"] is False


def test_accepting_unlabeled_or_invalid_rows_is_refused(
    client: TestClient, settings: Settings, dataset: dict
) -> None:
    ds = dataset["id"]
    unlabeled = next(rid for rid, r in dataset["rows"].items() if "flags" not in r)
    res = client.patch(f"/api/datasets/{ds}/rows/{unlabeled}", json={"verified": True})
    assert res.status_code == 422 and "unlabeled" in res.json()["detail"]
    # ...but giving it fields labels it as human
    res = client.patch(f"/api/datasets/{ds}/rows/{unlabeled}", json={"fields": cord_fields()})
    assert res.status_code == 200 and res.json()["source"] == "human"


def test_bad_requests(client: TestClient, dataset: dict) -> None:
    ds = dataset["id"]
    rid = next(iter(dataset["rows"]))
    assert client.patch(f"/api/datasets/{ds}/rows/{rid}", json={}).status_code == 422
    assert (
        client.patch(
            f"/api/datasets/{ds}/rows/{rid}", json={"fields": cord_fields(), "verified": False}
        ).status_code
        == 422
    )
    assert client.patch(f"/api/datasets/{ds}/rows/nope", json={"verified": True}).status_code == 404
    assert client.patch(f"/api/datasets/other/rows/{rid}", json={"verified": True}).status_code == 404
    assert client.get("/api/datasets/nope/review-queue").status_code == 404
    assert client.get(f"/api/datasets/{ds}/review-queue", params={"split": "bogus"}).status_code == 422


def test_editing_fields_of_a_missing_image_row_is_409(
    client: TestClient, settings: Settings, dataset: dict
) -> None:
    """A row whose image is gone stays invalid: typing fields for it must not make it a labelled row."""
    from app.core.data import MISSING_IMAGE

    row_id = next(iter(dataset["rows"]))
    conn = registry.connect(settings)
    conn.execute("UPDATE rows SET status = 'invalid', error = ? WHERE id = ?", (MISSING_IMAGE, row_id))
    res = client.patch(f"/api/datasets/{dataset['id']}/rows/{row_id}", json={"fields": cord_fields()})
    assert res.status_code == 409 and "image not found" in res.json()["detail"]
    row = conn.execute("SELECT status, verified, error FROM rows WHERE id = ?", (row_id,)).fetchone()
    assert (row["status"], row["verified"], row["error"]) == ("invalid", 0, MISSING_IMAGE)


def test_routers_own_no_sql() -> None:
    """ARCHITECTURE.md: routers own no data; the Dataset service and Job manager do (no SQL in app/api)."""
    import re
    from pathlib import Path

    api = Path(__file__).resolve().parents[1] / "app" / "api"
    sql = re.compile(r"registry\.connect|\.execute\(|\b(SELECT|INSERT INTO|UPDATE \w+ SET|DELETE FROM)\b")
    offenders = [
        f"{path.name}:{n}"
        for path in sorted(api.glob("*.py"))
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if sql.search(line)
    ]
    assert offenders == []
