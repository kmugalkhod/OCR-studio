from __future__ import annotations

import io
import json
import zipfile
from collections import Counter
from pathlib import Path

import pytest
from fixtures.zipfactory import (
    ac1_zip,
    cord_fields,
    images_only_zip,
    labels_jsonl,
    make_zip,
    pdf_bytes,
    png_bytes,
)

from app.core import data, registry
from app.core.config import Settings
from app.core.schema import DEFAULT_CORD_SCHEMA, SchemaError


def _rows(settings: Settings, dataset_id: str) -> list[dict]:
    conn = registry.connect(settings)
    return [
        dict(r)
        for r in conn.execute("SELECT * FROM rows WHERE dataset_id = ? ORDER BY image_path", (dataset_id,))
    ]


def test_ac1_report_counts_pdf_pages_and_bad_row(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "ac1.zip"
    ac1_zip(z)
    result = data.import_zip(settings, z, "receipts", DEFAULT_CORD_SCHEMA)
    report = result.report

    assert report["total"] == 5
    assert sum(report["splits"].values()) == 5
    assert report["labeled"] == 4
    assert report["invalid_count"] == 1
    assert report["invalid"] == [{"row": 5, "image": "missing.png", "reason": data.MISSING_IMAGE}]

    rows = {Path(r["image_path"]).name: r for r in _rows(settings, result.dataset_id)}
    assert set(rows) == {"a.png", "b.jpg", "doc_p1.png", "doc_p2.png", "missing.png"}
    assert rows["b.jpg"]["split"] == "test"  # explicit split kept
    assert rows["missing.png"]["status"] == "invalid"
    assert rows["a.png"]["status"] == "labeled" and rows["a.png"]["verified"] == 1
    assert rows["a.png"]["source"] == "import"
    images = data.dataset_dir(settings, result.dataset_id) / "images"
    for name in ("a.png", "b.jpg", "doc_p1.png", "doc_p2.png"):
        assert (images / name).is_file()
    assert (images / "doc_p1.png").read_bytes().startswith(b"\x89PNG")

    conn = registry.connect(settings)
    ds = conn.execute("SELECT * FROM datasets WHERE id = ?", (result.dataset_id,)).fetchone()
    assert ds["hash"] == registry.dataset_hash(result.dataset_id, conn)
    assert json.loads(ds["schema_json"]) == DEFAULT_CORD_SCHEMA
    assert data.read_report(settings, result.dataset_id) == report


def test_schema_errors_make_rows_invalid_with_reason(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    make_zip(
        {
            "images/a.png": png_bytes(),
            "images/b.png": png_bytes(),
            "labels.jsonl": labels_jsonl(
                [
                    {"image": "a.png", "fields": cord_fields()},
                    {"image": "b.png", "fields": {"total": "abc"}},
                    "{not json",
                ]
            ),
        },
        z,
    )
    report = data.import_zip(settings, z, "x", DEFAULT_CORD_SCHEMA).report
    reasons = {e["row"]: e for e in report["invalid"]}
    assert reasons[2]["image"] == "b.png"
    assert "missing field 'menu'" in reasons[2]["reason"]
    assert "'total': expected a number" in reasons[2]["reason"]
    assert reasons[3]["image"] is None and "invalid JSON" in reasons[3]["reason"]


def test_ac2_zip_without_images_folder_is_rejected(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    make_zip({"pics/a.png": png_bytes(), "labels.jsonl": "{}\n"}, z)
    with pytest.raises(data.DatasetImportError, match="images/") as info:
        data.import_zip(settings, z, "x")
    assert info.value.status_code == 400


def test_images_folder_without_supported_files_is_rejected(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    make_zip({"images/readme.txt": "hi"}, z)
    with pytest.raises(data.DatasetImportError, match="no supported files"):
        data.import_zip(settings, z, "x")


def test_wrapping_folder_is_accepted(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    make_zip({"mydata/images/a.png": png_bytes(), "__MACOSX/mydata/._a.png": b"junk"}, z)
    result = data.import_zip(settings, z, "x")
    assert result.report["total"] == 1


@pytest.mark.parametrize("bad", ["../evil.txt", "images/../../evil.png", "/etc/passwd", "C:/evil.png"])
def test_zip_slip_and_absolute_paths_are_rejected(settings: Settings, tmp_path: Path, bad: str) -> None:
    z = tmp_path / "z.zip"
    make_zip({"images/a.png": png_bytes(), bad: b"x"}, z)
    with pytest.raises(data.DatasetImportError, match="Unsafe path"):
        data.import_zip(settings, z, "x")
    assert not (tmp_path / "evil.txt").exists()
    datasets = Path(settings.paths.datasets)
    assert not datasets.exists() or not any(p.name.startswith(".staging") for p in datasets.iterdir())


def test_oversized_upload_and_expansion_are_rejected(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    make_zip({"images/a.png": png_bytes()}, z)
    small = settings.model_copy(deep=True)
    small.limits.max_upload_mb = 0
    with pytest.raises(data.DatasetImportError, match="larger than") as info:
        data.import_zip(small, z, "x")
    assert info.value.status_code == 413

    bomb = tmp_path / "bomb.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("images/a.png", b"\0" * (2 * 1024 * 1024))
    bomb.write_bytes(buf.getvalue())
    tiny = settings.model_copy(deep=True)
    tiny.limits.max_uncompressed_mb = 1
    with pytest.raises(data.DatasetImportError, match="expands to more than"):
        data.import_zip(tiny, bomb, "x")

    many = settings.model_copy(deep=True)
    many.limits.max_zip_members = 2
    images_only_zip(3, tmp_path / "m.zip")
    with pytest.raises(data.DatasetImportError, match="more than 2 files"):
        data.import_zip(many, tmp_path / "m.zip", "x")


def test_pdf_page_limit(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    make_zip({"images/doc.pdf": pdf_bytes(3)}, z)
    few = settings.model_copy(deep=True)
    few.limits.max_pdf_pages = 2
    with pytest.raises(data.DatasetImportError, match="3 pages"):
        data.import_zip(few, z, "x")


def test_pdf_total_pages_per_import_limit(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    make_zip({"images/a.pdf": pdf_bytes(2), "images/b.pdf": pdf_bytes(2)}, z)
    few = settings.model_copy(deep=True)
    few.limits.max_pdf_pages_per_import = 3  # each PDF is under max_pdf_pages, together they are not
    with pytest.raises(data.DatasetImportError, match="more than 3 pages in total"):
        data.import_zip(few, z, "x")


def test_pdf_page_pixel_cap_lowers_dpi(settings: Settings) -> None:
    capped = settings.model_copy(deep=True)
    capped.limits.pdf_dpi = 150
    capped.limits.max_pdf_page_pixels = 1_000_000
    assert data.page_dpi(72, 72, capped) == 150  # 150 x 150 px: under the cap
    dpi = data.page_dpi(14400, 14400, capped)  # a 200-inch page would be 900 MP at 150 dpi
    assert dpi < 150 and (14400 * dpi / 72) ** 2 <= 1_000_000


def test_not_a_zip(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    z.write_bytes(b"nope")
    with pytest.raises(data.DatasetImportError, match="not a valid zip"):
        data.import_zip(settings, z, "x")


def test_invalid_schema_is_rejected_before_import(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    make_zip({"images/a.png": png_bytes()}, z)
    with pytest.raises(SchemaError):
        data.import_zip(settings, z, "x", {"total": "money"})


def test_ac3_same_seed_gives_same_80_10_10_splits(settings: Settings, tmp_path: Path) -> None:
    files: dict[str, bytes | str] = {f"images/r{i:03d}.png": png_bytes((i, 0, 0), (2, 2)) for i in range(50)}
    files["labels.jsonl"] = labels_jsonl(
        [{"image": f"r{i:03d}.png", "fields": cord_fields()} for i in range(50)]
    )
    z = tmp_path / "z.zip"
    make_zip(files, z)

    def splits(dataset_id: str) -> dict[str, str]:
        return {Path(r["image_path"]).name: r["split"] for r in _rows(settings, dataset_id)}

    first = splits(data.import_zip(settings, z, "one").dataset_id)
    second = splits(data.import_zip(settings, z, "two").dataset_id)
    assert first == second
    assert Counter(first.values()) == {"train": 40, "val": 5, "test": 5}

    other = settings.model_copy(update={"seed": 7})
    third = splits(data.import_zip(other, z, "three").dataset_id)
    assert third != first


@pytest.mark.parametrize(
    ("n", "test", "val", "train"),
    [(10, 10, 0, 0), (60, 50, 1, 9), (600, 60, 54, 486), (2000, 100, 190, 1710)],
)
def test_images_only_test_pick_sizes(n: int, test: int, val: int, train: int) -> None:
    counts = Counter(data.assign_splits([f"i{k}" for k in range(n)], 42, images_only=True).values())
    assert (counts["test"], counts["val"], counts["train"]) == (test, val, train)


def test_images_only_zip_creates_unlabeled_rows(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    images_only_zip(60, z)
    result = data.import_zip(settings, z, "scans")
    assert result.report["splits"] == {"train": 9, "val": 1, "test": 50}
    assert result.report["unlabeled"] == 60
    rows = _rows(settings, result.dataset_id)
    assert {r["status"] for r in rows} == {"unlabeled"}
    assert all(r["fields_json"] is None and r["verified"] == 0 for r in rows)


def test_schema_is_inferred_when_not_given(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    make_zip(
        {
            "images/a.png": png_bytes(),
            "labels.jsonl": labels_jsonl([{"image": "a.png", "fields": {"store": "A", "amount": 3}}]),
        },
        z,
    )
    result = data.import_zip(settings, z, "x")
    conn = registry.connect(settings)
    assert data.dataset_template(conn, result.dataset_id) == {"store": "text", "amount": "number"}
    assert result.report["labeled"] == 1


def test_label_for_multipage_pdf_name_is_reported(settings: Settings, tmp_path: Path) -> None:
    z = tmp_path / "z.zip"
    make_zip(
        {
            "images/doc.pdf": pdf_bytes(2),
            "labels.jsonl": labels_jsonl([{"image": "doc.pdf", "fields": cord_fields()}]),
        },
        z,
    )
    report = data.import_zip(settings, z, "x", DEFAULT_CORD_SCHEMA).report
    assert report["total"] == 2 and report["unlabeled"] == 2
    assert "2-page PDF" in report["invalid"][0]["reason"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("a.png", "a.png"),
        ("./a.png", "a.png"),
        ("images/a.png", "a.png"),
        ("images/./a.png", "a.png"),
        ("images\\sub\\b.png", "sub/b.png"),
        ("  a.png ", "a.png"),
        ("../a.png", None),
        ("images/../a.png", None),
        ("sub/../../a.png", None),
        ("/images/a.png", None),
        ("C:/a.png", None),
        ("images/", None),
        ("", None),
    ],
)
def test_normalise_label_image(raw: str, expected: str | None) -> None:
    assert data.normalise_label_image(raw) == expected
