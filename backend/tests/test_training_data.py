from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image

from app.core import registry
from app.core.config import Settings
from app.core.prompting import build_messages
from app.core.training_data import TestRowLeakError, prepare_run_dir, training_rows, write_training_files

SCHEMA = {"menu": [{"name": "text", "price": "number"}], "total": "number"}


def label(i: int) -> dict:
    return {"menu": [{"name": f"Item {i}", "price": f"{i}.50"}], "total": f"{i}.50"}


def make_dataset(
    settings: Settings,
    dataset_id: str = "ds1",
    splits: dict[str, int] | None = None,
    verified_test: bool = True,
) -> str:
    """Insert a dataset with labelled rows and real PNGs; test rows verified unless told otherwise."""
    splits = splits or {"train": 4, "val": 2, "test": 2}
    conn = registry.connect(settings)
    conn.execute(
        "INSERT INTO datasets (id, name, schema_json, created_at, hash, source)"
        " VALUES (?, ?, ?, 'now', NULL, 'import')",
        (dataset_id, f"dataset {dataset_id}", json.dumps(SCHEMA)),
    )
    images = Path(settings.paths.datasets) / dataset_id / "images"
    images.mkdir(parents=True, exist_ok=True)
    n = 0
    for split, count in splits.items():
        for i in range(count):
            n += 1
            Image.new("RGB", (8, 8), (n * 9 % 256, n * 5 % 256, 30)).save(images / f"{split}{i}.png")
            verified = 1 if split != "test" or verified_test else 0
            conn.execute(
                "INSERT INTO rows (id, dataset_id, image_path, split, fields_json, status, source, verified)"
                " VALUES (?, ?, ?, ?, ?, 'labeled', 'import', ?)",
                (
                    f"{dataset_id}-{split}{i}",
                    dataset_id,
                    f"images/{split}{i}.png",
                    split,
                    json.dumps(label(n)),
                    verified,
                ),
            )
    # an invalid and an unlabeled train row must both be skipped
    conn.execute(
        "INSERT INTO rows (id, dataset_id, image_path, split, fields_json, status, error, source, verified)"
        " VALUES (?, ?, 'images/bad.png', 'train', '{}', 'invalid', 'missing field', 'import', 0)",
        (f"{dataset_id}-bad", dataset_id),
    )
    conn.execute(
        "INSERT INTO rows (id, dataset_id, image_path, split, fields_json, status, source, verified)"
        " VALUES (?, ?, 'images/unl.png', 'train', NULL, 'unlabeled', NULL, 0)",
        (f"{dataset_id}-unl", dataset_id),
    )
    return dataset_id


def test_training_rows_select_only_valid_train_and_val(settings: Settings) -> None:
    make_dataset(settings)
    rows = training_rows(registry.connect(settings), "ds1")
    assert {r["split"] for r in rows} == {"train", "val"}
    assert len(rows) == 6
    assert all(r["id"] not in ("ds1-bad", "ds1-unl") for r in rows)


def test_builder_raises_if_a_test_row_is_passed(settings: Settings, tmp_path: Path) -> None:
    make_dataset(settings)
    conn = registry.connect(settings)
    rows = conn.execute(
        "SELECT id, image_path, split, fields_json FROM rows WHERE dataset_id = 'ds1' AND status = 'labeled'"
    ).fetchall()
    with pytest.raises(TestRowLeakError, match="test"):
        write_training_files(settings, "ds1", SCHEMA, rows, tmp_path / "run")


def test_files_use_the_shared_prompt_template(settings: Settings, tmp_path: Path) -> None:
    make_dataset(settings)
    counts = write_training_files(
        settings, "ds1", SCHEMA, training_rows(registry.connect(settings), "ds1"), tmp_path
    )
    assert counts == {"train": 4, "val": 2}
    train = [json.loads(line) for line in (tmp_path / "data" / "train.jsonl").read_text().splitlines()]
    first = train[0]
    image = first["images"][0]
    assert Path(image).is_file()
    assert first["messages"][:-1] == build_messages(SCHEMA, image)  # same prompt as inference
    assert json.loads(first["messages"][-1]["content"][0]["text"]) == label(1)
    assert len((tmp_path / "data" / "val.jsonl").read_text().splitlines()) == 2


def test_prepare_run_dir_writes_config(settings: Settings, tmp_path: Path) -> None:
    make_dataset(settings)
    conn = registry.connect(settings)
    conn.execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, config_json, created_at)"
        " VALUES ('r1', 'ds1', 'qwen2-vl-2b-4bit', 'queued', ?, 'now')",
        (json.dumps({"hyperparams": {"epochs": 1}}),),
    )
    config = prepare_run_dir(settings, "r1", tmp_path)
    saved = json.loads((tmp_path / "config.json").read_text())
    assert saved == config
    assert saved["hyperparams"] == {"epochs": 1} and saved["seed"] == settings.seed
    assert saved["dataset_hash"] == registry.dataset_hash("ds1", conn)
    assert saved["hf_repo"] == "mlx-community/Qwen2-VL-2B-Instruct-4bit"
    assert saved["rows"] == {"train": 4, "val": 2} and saved["prompt_version"]


def test_prepare_refuses_empty_train_split(settings: Settings, tmp_path: Path) -> None:
    make_dataset(settings, splits={"val": 1, "test": 1})
    registry.connect(settings).execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, created_at)"
        " VALUES ('r1', 'ds1', 'm', 'queued', 'now')"
    )
    with pytest.raises(ValueError, match="train split"):
        prepare_run_dir(settings, "r1", tmp_path)
