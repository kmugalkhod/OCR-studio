from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from fixtures.zipfactory import ac1_zip, cord_fields, images_only_zip, labels_jsonl, make_zip, png_bytes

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


def _a_png_rows(client: TestClient, lines: list) -> tuple[list[dict], dict]:
    res = _upload(
        client,
        make_zip({"images/a.png": png_bytes(), "labels.jsonl": labels_jsonl(lines)}),
        schema=DEFAULT_CORD_SCHEMA,
    )
    assert res.status_code == 201, res.text
    dsid = res.json()["dataset"]["id"]
    rows = client.get(f"/api/datasets/{dsid}/rows").json()["items"]
    return rows, res.json()["report"]


def test_traversal_label_does_not_drop_the_valid_label(client: TestClient) -> None:
    # QA T-7 bug: line 2 used to overwrite line 1 and mark the present image as missing.
    rows, report = _a_png_rows(
        client,
        [{"image": "a.png", "fields": cord_fields("1")}, {"image": "../a.png", "fields": cord_fields("2")}],
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["image"] == "a.png" and row["status"] == "labeled" and row["fields"]["total"] == "1"
    assert report["invalid"] == [
        {
            "row": 2,
            "image": "../a.png",
            "reason": "unsafe image path: use a path relative to images/, without '..'",
        }
    ]


@pytest.mark.parametrize("ref", ["images/./a.png", "./a.png", "images/a.png", "images\\a.png", "a.png "])
def test_equivalent_label_paths_label_the_present_image(client: TestClient, ref: str) -> None:
    rows, report = _a_png_rows(client, [{"image": ref, "fields": cord_fields("1")}])
    assert [(r["image"], r["status"], r["fields"]["total"]) for r in rows] == [("a.png", "labeled", "1")]
    assert report["invalid"] == []


def test_absolute_label_path_is_reported_not_duplicated(client: TestClient) -> None:
    rows, report = _a_png_rows(client, [{"image": "/images/a.png", "fields": cord_fields("1")}])
    assert [(r["image"], r["status"]) for r in rows] == [("a.png", "unlabeled")]
    assert [(e["row"], e["image"]) for e in report["invalid"]] == [(1, "/images/a.png")]


def test_second_label_for_same_image_via_other_spelling_is_a_duplicate(client: TestClient) -> None:
    rows, report = _a_png_rows(
        client,
        [
            {"image": "a.png", "fields": cord_fields("1")},
            {"image": "images/a.png", "fields": cord_fields("2")},
        ],
    )
    assert [(r["status"], r["fields"]["total"]) for r in rows] == [("labeled", "1")]
    assert report["invalid"] == [{"row": 2, "image": "a.png", "reason": "duplicate label for this image"}]


@pytest.mark.parametrize("name", ["", "   "])
def test_blank_name_is_rejected(client: TestClient, name: str) -> None:
    assert _upload(client, ac1_zip(), name=name).status_code in (400, 422)


def test_name_is_trimmed(client: TestClient) -> None:
    res = _upload(client, ac1_zip(), name="  receipts  ")
    assert res.json()["dataset"]["name"] == "receipts"
