"""QA (S-2 Datasets): API-level and adversarial checks for T-6..T-9, driven through the real app."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fixtures.zipfactory import ac1_zip, cord_fields, labels_jsonl, make_zip, pdf_bytes, png_bytes

from app.core import registry
from app.core.config import Settings
from app.main import create_app

ORIGIN = {"origin": "http://127.0.0.1:8000"}


def upload(client: TestClient, blob: bytes, name: str = "ds", schema: str | None = None):
    data = {"name": name}
    if schema is not None:
        data["schema"] = schema
    return client.post("/api/datasets", data=data, files={"zip": ("d.zip", blob, "application/zip")})


# ------------------------------------------------------------------ T-7 upload


def test_ac1_report_counts_and_bad_row(client: TestClient) -> None:
    r = upload(client, ac1_zip())
    assert r.status_code == 201, r.text
    rep = r.json()["report"]
    # a.png, b.jpg, doc_p1.png, doc_p2.png + one row for the missing image
    assert rep["total"] == 5
    assert sum(rep["splits"].values()) == 5
    assert rep["invalid_count"] == 1
    bad = rep["invalid"][0]
    assert bad["row"] is not None and bad["image"] and "not found" in bad["reason"]
    ds = r.json()["dataset"]
    rows = client.get(f"/api/datasets/{ds['id']}/rows").json()["items"]
    names = sorted(x["image"] for x in rows)
    assert "doc_p1.png" in names and "doc_p2.png" in names
    b = next(x for x in rows if x["image"] == "b.jpg")
    assert b["split"] == "test"  # explicit split kept


def test_ac2_no_images_folder_names_images(client: TestClient) -> None:
    r = upload(client, make_zip({"pics/a.png": png_bytes(), "labels.jsonl": "{}\n"}))
    assert r.status_code == 400 and "images/" in r.json()["detail"]


@pytest.mark.parametrize("evil", ["../evil.txt", "images/../../evil.png", "/abs/evil.png", "C:/evil.png"])
def test_zip_slip_and_absolute_rejected(client: TestClient, settings: Settings, evil: str) -> None:
    r = upload(client, make_zip({"images/a.png": png_bytes(), evil: b"x"}))
    assert r.status_code == 400, r.text
    assert "Unsafe path" in r.json()["detail"]
    assert client.get("/api/datasets").json() == []
    assert not (Path(settings.paths.data_root).parent / "evil.txt").exists()


def test_oversized_upload_is_413(client: TestClient, settings: Settings) -> None:
    settings.limits.max_upload_mb = 1
    blob = make_zip({"images/a.png": png_bytes(), "pad.bin": b"\0" * 10})  # small zip
    big = blob + b"\0" * (1024 * 1024 + 10)
    r = upload(client, big)
    assert r.status_code == 413


def test_zip_bomb_uncompressed_limit(client: TestClient, settings: Settings) -> None:
    settings.limits.max_uncompressed_mb = 1
    r = upload(client, make_zip({"images/a.png": png_bytes(), "images/big.png": b"\0" * (2 * 1024 * 1024)}))
    assert r.status_code == 413


def test_not_a_zip_and_empty_images(client: TestClient) -> None:
    assert upload(client, b"hello").status_code == 400
    assert upload(client, b"").status_code == 400
    r = upload(client, make_zip({"images/readme.txt": "x"}))
    assert r.status_code == 400 and "supported" in r.json()["detail"]


def test_images_only_60_gives_test_50(client: TestClient) -> None:
    files = {f"images/i{i:03d}.png": png_bytes((i, i, i)) for i in range(60)}
    r = upload(client, make_zip(files))
    assert r.status_code == 201
    rep = r.json()["report"]
    assert rep["splits"]["test"] == 50
    assert rep["splits"]["val"] + rep["splits"]["train"] == 10
    assert rep["unlabeled"] == 60


def test_same_seed_same_splits(client: TestClient) -> None:
    files = {f"images/i{i:03d}.png": png_bytes((i, 0, 0)) for i in range(30)}
    lines = [{"image": f"i{i:03d}.png", "fields": cord_fields()} for i in range(30)]
    blob = make_zip({**files, "labels.jsonl": labels_jsonl(lines)})

    def splits(dsid: str) -> dict[str, str]:
        items = client.get(f"/api/datasets/{dsid}/rows?limit=500").json()["items"]
        return {x["image"]: x["split"] for x in items}

    a = splits(upload(client, blob).json()["dataset"]["id"])
    b = splits(upload(client, blob).json()["dataset"]["id"])
    assert a == b and set(a.values()) == {"train", "val", "test"}


def test_bad_schema_form_field(client: TestClient) -> None:
    assert upload(client, ac1_zip(), schema="{not json").status_code == 400
    r = upload(client, ac1_zip(), schema='{"total": "money"}')
    assert r.status_code == 400 and "money" in r.json()["detail"]


def test_blank_name_rejected(client: TestClient) -> None:
    r = upload(client, ac1_zip(), name="   ")
    assert r.status_code in (400, 422), r.text


@pytest.mark.parametrize(
    "lines",
    [
        [{"image": "a.png", "fields": cord_fields("1")}, {"image": "../a.png", "fields": cord_fields("2")}],
        [{"image": "images/./a.png", "fields": cord_fields("1")}],
    ],
)
def test_label_path_variants_do_not_drop_present_image(client: TestClient, lines: list) -> None:
    r = upload(client, make_zip({"images/a.png": png_bytes(), "labels.jsonl": labels_jsonl(lines)}))
    assert r.status_code == 201
    dsid = r.json()["dataset"]["id"]
    rows = client.get(f"/api/datasets/{dsid}/rows").json()["items"]
    a = [x for x in rows if x["image"] == "a.png"]
    # the image is in the zip, so it must not be reported "image not found", and line 1's label must survive
    assert all("not found" not in (x["error"] or "") for x in a), a
    assert any(x["fields"] and x["fields"]["total"] == "1" for x in a), a


def test_garbage_label_lines_reported(client: TestClient) -> None:
    blob = make_zip(
        {
            "images/a.png": png_bytes(),
            "labels.jsonl": labels_jsonl(
                ["not json", '{"no_image": 1}', {"image": "a.png", "fields": {"x": 1}}]
            ),
        }
    )
    r = upload(client, blob, schema=json.dumps({"total": "number"}))
    assert r.status_code == 201
    rep = r.json()["report"]
    assert [e["row"] for e in rep["invalid"]] == [1, 2, 3]


def test_cross_origin_upload_blocked(client: TestClient) -> None:
    r = client.post(
        "/api/datasets",
        data={"name": "x"},
        files={"zip": ("d.zip", ac1_zip(), "application/zip")},
        headers={"origin": "http://evil.example"},
    )
    assert r.status_code == 403


def test_concurrent_uploads_get_distinct_datasets(client: TestClient) -> None:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda i: upload(client, ac1_zip(), name=f"c{i}"), range(4)))
    assert all(r.status_code == 201 for r in results)
    assert len({r.json()["dataset"]["id"] for r in results}) == 4
    assert len(client.get("/api/datasets").json()) == 4


# ------------------------------------------------------------------ T-8 read/manage


@pytest.fixture
def ds(client: TestClient) -> str:
    return upload(client, ac1_zip()).json()["dataset"]["id"]


def test_list_detail_rows_fields(client: TestClient, ds: str) -> None:
    lst = client.get("/api/datasets").json()
    assert lst[0]["id"] == ds
    for key in ("name", "total", "splits", "verified_pct", "hash", "created_at"):
        assert key in lst[0]
    det = client.get(f"/api/datasets/{ds}").json()
    assert det["schema"] and det["fields"] and det["report"]["total"] == 5
    assert {"menu[].name", "total"} <= {f["path"] for f in det["fields"]}
    all_rows = client.get(f"/api/datasets/{ds}/rows").json()
    assert all_rows["total"] == 5
    inv = client.get(f"/api/datasets/{ds}/rows?status=invalid").json()
    assert inv["total"] == 1 and all(x["status"] == "invalid" for x in inv["items"])
    test = client.get(f"/api/datasets/{ds}/rows?split=test").json()
    assert all(x["split"] == "test" for x in test["items"])
    page = client.get(f"/api/datasets/{ds}/rows?limit=2&offset=4").json()
    assert len(page["items"]) == 1 and page["total"] == 5
    assert client.get(f"/api/datasets/{ds}/rows?split=bogus").status_code == 422
    assert client.get(f"/api/datasets/{ds}/rows?limit=0").status_code == 422
    assert client.get(f"/api/datasets/{ds}/rows?offset=-1").status_code == 422


def test_image_route_and_traversal(client: TestClient, ds: str) -> None:
    items = client.get(f"/api/datasets/{ds}/rows").json()["items"]
    ok = next(x for x in items if x["status"] != "invalid")
    r = client.get(ok["image_url"])
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")
    missing = next(x for x in items if x["status"] == "invalid")
    assert client.get(missing["image_url"]).status_code == 404
    for bad in ["..%2F..%2Fetc%2Fpasswd", "nope", "%2e%2e", "a" * 65]:
        assert client.get(f"/api/datasets/{ds}/rows/{bad}/image").status_code == 404
        assert client.get(f"/api/datasets/{bad}/rows/{ok['id']}/image").status_code == 404
    # literal ../ is normalised by the client to a non-/api path: the SPA shell, never a file from disk
    r = client.get(f"/api/datasets/../../etc/rows/{ok['id']}/image")
    assert not r.headers["content-type"].startswith("image/") and "OCR Studio" in r.text


def test_row_of_other_dataset_not_served(client: TestClient, ds: str) -> None:
    other = upload(client, ac1_zip(), name="other").json()["dataset"]["id"]
    row = client.get(f"/api/datasets/{other}/rows").json()["items"][0]
    assert client.get(f"/api/datasets/{ds}/rows/{row['id']}/image").status_code == 404


def test_put_schema_revalidates_and_keeps_splits(client: TestClient, ds: str) -> None:
    before = {x["id"]: x["split"] for x in client.get(f"/api/datasets/{ds}/rows").json()["items"]}
    r = client.put(f"/api/datasets/{ds}/schema", json={"schema": {"total": "number"}})
    assert r.status_code == 200
    assert r.json()["invalid"] == 5  # menu/subtotal/tax now unexpected + missing image row
    r = client.put(f"/api/datasets/{ds}/schema", json={"schema": {"total": "money"}})
    assert r.status_code == 400 and "money" in r.json()["detail"]
    assert client.get(f"/api/datasets/{ds}").json()["schema"] == {"total": "number"}  # unchanged on 400
    from fixtures.zipfactory import cord_fields as _cf  # noqa: F401

    r = client.put(
        f"/api/datasets/{ds}/schema",
        json={
            "schema": {
                "menu": [{"name": "text", "count": "number", "price": "number"}],
                "subtotal": "number",
                "tax": "number",
                "total": "number",
            }
        },
    )
    assert r.json()["invalid"] == 1
    after = {x["id"]: x["split"] for x in client.get(f"/api/datasets/{ds}/rows").json()["items"]}
    assert before == after
    assert client.put(f"/api/datasets/{ds}/schema", json={}).status_code == 422
    assert client.put(f"/api/datasets/{ds}/schema", json={"schema": {}}).status_code == 400
    assert client.put("/api/datasets/nope/schema", json={"schema": {"a": "text"}}).status_code == 404


def test_delete_removes_rows_and_files(client: TestClient, settings: Settings, ds: str) -> None:
    folder = Path(settings.paths.datasets) / ds
    assert folder.is_dir()
    assert client.delete(f"/api/datasets/{ds}").status_code == 204
    assert not folder.exists()
    assert client.get(f"/api/datasets/{ds}").status_code == 404
    assert client.delete(f"/api/datasets/{ds}").status_code == 404
    n = (
        registry.connect(settings)
        .execute("SELECT COUNT(*) FROM rows WHERE dataset_id=?", (ds,))
        .fetchone()[0]
    )
    assert n == 0
    assert client.delete("/api/datasets/..").status_code in (404, 405)


def test_data_survives_restart(settings: Settings, static_dir: Path) -> None:
    with TestClient(create_app(settings, static_dir=static_dir), base_url="http://127.0.0.1:8000") as c:
        dsid = upload(c, ac1_zip()).json()["dataset"]["id"]
    registry.close_thread_connections()
    with TestClient(create_app(settings, static_dir=static_dir), base_url="http://127.0.0.1:8000") as c:
        det = c.get(f"/api/datasets/{dsid}")
        assert det.status_code == 200 and det.json()["total"] == 5
        item = c.get(f"/api/datasets/{dsid}/rows?status=labeled").json()["items"][0]
        assert c.get(item["image_url"]).status_code == 200


# ------------------------------------------------------------------ T-9 CORD sample


@pytest.fixture
def cord(settings: Settings, tmp_path: Path) -> Path:
    from test_samples import write_tiny_cord

    folder = tmp_path / "cordqa"
    write_tiny_cord(folder, {"train": 20, "validation": 5, "test": 6})
    settings.paths.cord_local = folder
    return folder


def test_cord_limit_and_reimport_same_id(client: TestClient, cord: Path) -> None:
    r1 = client.post("/api/datasets/sample/cord?limit=20")
    assert r1.status_code == 201, r1.text
    d = r1.json()["dataset"]
    assert d["total"] == 20 and d["splits"] == {"train": 16, "val": 2, "test": 2}
    r2 = client.post("/api/datasets/sample/cord?limit=20")
    assert r2.status_code == 200 and r2.json()["dataset"]["id"] == d["id"]
    row = client.get(f"/api/datasets/{d['id']}/rows?split=train&limit=1").json()["items"][0]
    assert set(row["fields"]) == {"menu", "subtotal", "tax", "total"}
    assert client.post("/api/datasets/sample/cord?limit=0").status_code == 422


def test_cord_no_limit_keeps_official_splits(client: TestClient, cord: Path) -> None:
    d = client.post("/api/datasets/sample/cord").json()["dataset"]
    assert d["splits"] == {"train": 20, "val": 5, "test": 6}
    assert d["invalid"] == 0


def test_cord_concurrent_import_single_dataset(client: TestClient, cord: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(3) as pool:
        ids = {
            r.json()["dataset"]["id"]
            for r in pool.map(lambda _: client.post("/api/datasets/sample/cord"), range(3))
        }
    assert len(ids) == 1


def test_cord_missing_and_download_fails_is_502(
    client: TestClient, settings: Settings, tmp_path: Path, monkeypatch
) -> None:
    settings.paths.cord_local = tmp_path / "nope"
    import huggingface_hub

    def boom(**_):  # noqa: ANN003
        raise OSError("offline")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", boom)
    r = client.post("/api/datasets/sample/cord?limit=5")
    assert r.status_code == 502 and "offline" in r.json()["detail"]


# ------------------------------------------------------------------ T-6 schema


def test_schema_cord_paths_and_errors() -> None:
    from app.core.schema import DEFAULT_CORD_SCHEMA, SchemaError, compile_schema

    c = compile_schema(DEFAULT_CORD_SCHEMA)
    assert [(f.path, f.type) for f in c.fields] == [
        ("menu[].name", "list item"),
        ("menu[].count", "list item"),
        ("menu[].price", "list item"),
        ("subtotal", "number"),
        ("tax", "number"),
        ("total", "number"),
    ]
    errs = c.validate(
        {"menu": [{"name": 5, "count": "1", "price": "abc", "x": 1}], "total": True, "extra": 1}
    )
    joined = " | ".join(errs)
    for needle in (
        "menu[0].name",
        "menu[0].price",
        "unexpected field 'menu[0].x'",
        "missing field 'subtotal'",
        "missing field 'tax'",
        "'total'",
        "unexpected field 'extra'",
    ):
        assert needle in joined, (needle, errs)
    for bad in [
        [],
        "x",
        {},
        {"a": []},
        {"a": [{"b": [{"c": "text"}]}]},
        {"a": 1},
        {"../x": "text"},
        {"a": {}},
    ]:
        with pytest.raises(SchemaError):
            compile_schema(bad)
    assert c.validate([]) and c.validate(None)


# ------------------------------------------------------------------ T-7 re-check after 56b31fd


@pytest.mark.parametrize(
    "ref",
    [
        "/images/a.png",
        "/a.png",
        "C:/a.png",
        "..\\a.png",
        "images/../a.png",
        "sub/../../a.png",
        "images",
        "./",
    ],
)
def test_unsafe_label_refs_reported_and_present_image_kept(client: TestClient, ref: str) -> None:
    lines = [{"image": "a.png", "fields": cord_fields("1")}, {"image": ref, "fields": cord_fields("2")}]
    r = upload(client, make_zip({"images/a.png": png_bytes(), "labels.jsonl": labels_jsonl(lines)}))
    assert r.status_code == 201, r.text
    rep = r.json()["report"]
    assert rep["total"] == 1 and rep["labeled"] == 1
    assert [e["row"] for e in rep["invalid"]] == [2]
    rows = client.get(f"/api/datasets/{r.json()['dataset']['id']}/rows").json()["items"]
    assert [(x["image"], x["status"], x["fields"]["total"]) for x in rows] == [("a.png", "labeled", "1")]


@pytest.mark.parametrize(
    "ref", ["./a.png", "images/a.png", "images/./a.png", "images\\a.png", "images//a.png"]
)
def test_equivalent_refs_are_duplicates_not_overwrites(client: TestClient, ref: str) -> None:
    lines = [{"image": "a.png", "fields": cord_fields("1")}, {"image": ref, "fields": cord_fields("2")}]
    r = upload(client, make_zip({"images/a.png": png_bytes(), "labels.jsonl": labels_jsonl(lines)}))
    rep = r.json()["report"]
    assert rep["total"] == 1 and rep["labeled"] == 1
    assert rep["invalid"] == [{"row": 2, "image": "a.png", "reason": "duplicate label for this image"}]


def test_nested_folder_and_pdf_page_refs(client: TestClient) -> None:
    blob = make_zip(
        {
            "images/sub/c.png": png_bytes(),
            "images/doc.pdf": pdf_bytes(2),
            "labels.jsonl": labels_jsonl(
                [
                    {"image": "images/sub/c.png", "fields": cord_fields("1")},
                    {"image": "./doc_p2.png", "fields": cord_fields("2")},
                    {"image": "doc.pdf", "fields": cord_fields("3")},
                ]
            ),
        }
    )
    rep = upload(client, blob).json()["report"]
    assert rep["total"] == 3 and rep["labeled"] == 2 and rep["unlabeled"] == 1
    assert [e["row"] for e in rep["invalid"]] == [3] and "2-page PDF" in rep["invalid"][0]["reason"]


@pytest.mark.parametrize("name", ["", "   ", "\t\n"])
def test_blank_names_400_and_nothing_saved(client: TestClient, settings: Settings, name: str) -> None:
    r = upload(client, ac1_zip(), name=name)
    assert r.status_code in (400, 422)
    assert client.get("/api/datasets").json() == []
    assert (
        not any(Path(settings.paths.datasets).glob("*")) if Path(settings.paths.datasets).exists() else True
    )


def test_name_is_trimmed(client: TestClient) -> None:
    assert upload(client, ac1_zip(), name="  receipts  ").json()["dataset"]["name"] == "receipts"
