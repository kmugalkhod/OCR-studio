from __future__ import annotations

import json

from fastapi.testclient import TestClient
from fixtures.zipfactory import ac1_zip, images_only_zip, make_zip, png_bytes

from app.core.schema import DEFAULT_CORD_SCHEMA


def _upload(client: TestClient, zip_bytes: bytes, name: str = "receipts", schema: object | None = None):
    form = {"name": name}
    if schema is not None:
        form["schema"] = schema if isinstance(schema, str) else json.dumps(schema)
    return client.post("/api/datasets", data=form, files={"zip": ("d.zip", zip_bytes, "application/zip")})


def test_ac1_upload_returns_summary_and_report(client: TestClient) -> None:
    res = _upload(client, ac1_zip(), schema=DEFAULT_CORD_SCHEMA)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["report"]["total"] == 5
    assert body["report"]["invalid"] == [
        {"row": 5, "image": "missing.png", "reason": "image not found in images/"}
    ]
    ds = body["dataset"]
    assert ds["name"] == "receipts" and ds["source"] == "upload"
    assert ds["total"] == 5 and ds["invalid"] == 1 and ds["labeled"] == 4
    assert sum(ds["splits"].values()) == 5


def test_ac2_no_images_folder_is_400_naming_images(client: TestClient) -> None:
    res = _upload(client, make_zip({"a.png": png_bytes()}))
    assert res.status_code == 400
    assert "images/" in res.json()["detail"]


def test_zip_slip_is_400(client: TestClient) -> None:
    res = _upload(client, make_zip({"images/a.png": png_bytes(), "../evil.txt": "x"}))
    assert res.status_code == 400
    assert "Unsafe path" in res.json()["detail"]


def test_images_only_upload_picks_50_test_rows(client: TestClient) -> None:
    res = _upload(client, images_only_zip(60))
    assert res.status_code == 201, res.text
    assert res.json()["dataset"]["splits"] == {"train": 9, "val": 1, "test": 50}
    assert res.json()["dataset"]["unlabeled"] == 60


def test_bad_schema_is_400_with_reason(client: TestClient) -> None:
    res = _upload(client, ac1_zip(), schema={"total": "money"})
    assert res.status_code == 400
    assert "unknown type 'money'" in res.json()["detail"]
    res = _upload(client, ac1_zip(), schema="{oops")
    assert res.status_code == 400
    assert "not valid JSON" in res.json()["detail"]


def test_oversized_upload_is_413(client: TestClient) -> None:
    client.app.state.settings.limits.max_upload_mb = 0
    res = _upload(client, ac1_zip())
    assert res.status_code == 413


def test_missing_fields_are_422(client: TestClient) -> None:
    assert client.post("/api/datasets", data={"name": "x"}).status_code == 422
