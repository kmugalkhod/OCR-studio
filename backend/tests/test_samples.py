from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from fixtures.zipfactory import png_bytes

from app.core import registry, samples
from app.core.config import Settings
from app.core.schema import DEFAULT_CORD_SCHEMA, compile_schema

GT_LIST_MENU = {
    "menu": [{"nm": "REAL GANACHE", "cnt": "1", "price": "16,500"}, {"nm": "EGG TART", "cnt": "1"}],
    "sub_total": {"subtotal_price": "29,500", "tax_price": "2,950"},
    "total": {"total_price": "32,450", "cashprice": "50,000"},
}
GT_DICT_MENU = {"menu": {"nm": "TEA", "cnt": "2 x", "price": "8,000"}, "total": {"total_price": "8,000"}}


def _gt(parse: dict) -> str:
    return json.dumps({"gt_parse": parse, "meta": {"split": "x"}})


def write_tiny_cord(folder: Path, counts: dict[str, int]) -> None:
    """Parquet files shaped like CORD-v2: image struct<bytes, path> + ground_truth JSON string."""
    folder.mkdir(parents=True, exist_ok=True)
    for prefix, n in counts.items():
        images = [{"bytes": png_bytes((i, 0, 0), (4, 4)), "path": f"{prefix}{i}.png"} for i in range(n)]
        gts = [_gt(GT_DICT_MENU if i % 2 else GT_LIST_MENU) for i in range(n)]
        table = pa.table({"image": images, "ground_truth": gts})
        pq.write_table(table, folder / f"{prefix}-00000-of-00001-abc.parquet")


@pytest.fixture
def cord_dir(settings: Settings, tmp_path: Path) -> Path:
    folder = tmp_path / "cord" / "data"
    write_tiny_cord(folder, {"train": 8, "validation": 3, "test": 4})
    settings.paths.cord_local = folder
    return folder


def test_ac5_flatten_rules() -> None:
    assert samples.flatten_cord(GT_LIST_MENU) == {
        "menu": [
            {"name": "REAL GANACHE", "count": "1", "price": "16,500"},
            {"name": "EGG TART", "count": "1", "price": None},
        ],
        "subtotal": "29,500",
        "tax": "2,950",
        "total": "32,450",
    }
    # dict-valued menu is a one-item list; missing sub_total values become null
    assert samples.flatten_cord(GT_DICT_MENU) == {
        "menu": [{"name": "TEA", "count": "2 x", "price": "8,000"}],
        "subtotal": None,
        "tax": None,
        "total": "8,000",
    }
    assert samples.flatten_cord({}) == {"menu": [], "subtotal": None, "tax": None, "total": None}
    # list-valued sub_total / repeated values take the first entry
    odd = {"sub_total": [{"subtotal_price": ["1,000", "1,000"], "tax_price": None}]}
    assert samples.flatten_cord(odd)["subtotal"] == "1,000"
    compiled = compile_schema(DEFAULT_CORD_SCHEMA)
    assert compiled.validate(samples.flatten_cord(GT_LIST_MENU)) == []
    assert compiled.validate(samples.flatten_cord(GT_DICT_MENU)) == []


def test_import_keeps_official_splits(settings: Settings, cord_dir: Path) -> None:
    result = samples.import_cord(settings)
    assert result.created
    assert result.report["splits"] == {"train": 8, "val": 3, "test": 4}
    assert result.report["invalid_count"] == 0
    conn = registry.connect(settings)
    rows = conn.execute("SELECT * FROM rows WHERE dataset_id = ?", (result.dataset_id,)).fetchall()
    assert {r["status"] for r in rows} == {"labeled"}
    assert all(r["verified"] == 1 and r["source"] == "import" for r in rows)
    test_fields = [json.loads(r["fields_json"]) for r in rows if r["split"] == "test"]
    assert all(set(f) == {"menu", "subtotal", "tax", "total"} for f in test_fields)
    ds = conn.execute("SELECT * FROM datasets WHERE id = ?", (result.dataset_id,)).fetchone()
    assert ds["source"] == "cord" and json.loads(ds["schema_json"]) == DEFAULT_CORD_SCHEMA


def test_limit_is_respected_and_shared_across_splits(settings: Settings, cord_dir: Path) -> None:
    result = samples.import_cord(settings, limit=6)
    assert result.report["splits"] == {"train": 4, "val": 1, "test": 1}
    assert samples.split_quota(20) == {"train": 16, "val": 2, "test": 2}
    assert samples.split_quota(1) == {"train": 0, "val": 0, "test": 1}


def test_reimport_returns_the_same_dataset(settings: Settings, cord_dir: Path) -> None:
    first = samples.import_cord(settings, limit=5)
    second = samples.import_cord(settings)
    assert second.dataset_id == first.dataset_id and not second.created
    conn = registry.connect(settings)
    assert conn.execute("SELECT COUNT(*) FROM datasets WHERE source = 'cord'").fetchone()[0] == 1


def test_hugging_face_fallback_when_folder_missing(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "nowhere" / "data"
    settings.paths.cord_local = target
    calls = {}

    def fake_download(repo_id: str, repo_type: str, local_dir: str, allow_patterns: list[str]) -> str:
        calls.update(repo_id=repo_id, repo_type=repo_type, allow_patterns=allow_patterns)
        write_tiny_cord(Path(local_dir) / "data", {"train": 2, "validation": 1, "test": 1})
        return local_dir

    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "snapshot_download", fake_download)
    result = samples.import_cord(settings)
    assert calls == {
        "repo_id": "naver-clova-ix/cord-v2",
        "repo_type": "dataset",
        "allow_patterns": ["data/*.parquet"],
    }
    assert result.report["splits"] == {"train": 2, "val": 1, "test": 1}
    assert len(list(target.glob("*.parquet"))) == 3


def test_download_failure_is_a_sample_error(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.paths.cord_local = tmp_path / "missing"

    def boom(**_: object) -> str:
        raise OSError("offline")

    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "snapshot_download", boom)
    with pytest.raises(samples.SampleError, match="offline"):
        samples.import_cord(settings)


def test_api_import_twice_returns_same_id(client: TestClient, cord_dir: Path) -> None:
    first = client.post("/api/datasets/sample/cord", params={"limit": 6})
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["created"] is True
    assert body["dataset"]["splits"] == {"train": 4, "val": 1, "test": 1}
    assert body["dataset"]["verified_pct"]["test"] == 100.0

    second = client.post("/api/datasets/sample/cord", params={"limit": 6})
    assert second.status_code == 200
    assert second.json()["dataset"]["id"] == body["dataset"]["id"]

    rows = client.get(f"/api/datasets/{body['dataset']['id']}/rows").json()["items"]
    assert set(rows[0]["fields"]) == {"menu", "subtotal", "tax", "total"}
    assert client.get(rows[0]["image_url"]).status_code == 200


def test_api_missing_sample_is_502(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.app.state.settings.paths.cord_local = tmp_path / "missing"
    import huggingface_hub

    monkeypatch.setattr(
        huggingface_hub, "snapshot_download", lambda **_: (_ for _ in ()).throw(OSError("offline"))
    )
    res = client.post("/api/datasets/sample/cord")
    assert res.status_code == 502
    assert "offline" in res.json()["detail"]
