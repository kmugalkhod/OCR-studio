"""Build tiny dataset zips (PNG, JPG, multi-page PDF, labels.jsonl) in memory for tests."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image


def png_bytes(color: tuple[int, int, int] = (255, 255, 255), size: tuple[int, int] = (8, 8)) -> bytes:
    """A small solid PNG."""
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def jpg_bytes(color: tuple[int, int, int] = (200, 10, 10)) -> bytes:
    """A small solid JPEG."""
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(buf, format="JPEG")
    return buf.getvalue()


def pdf_bytes(pages: int = 2) -> bytes:
    """A PDF with `pages` small pages, each with its page number as text."""
    import fitz

    doc = fitz.open()
    for i in range(pages):
        page = doc.new_page(width=72, height=72)
        page.insert_text((10, 40), f"p{i + 1}")
    data = doc.tobytes()
    doc.close()
    return data


def labels_jsonl(lines: list[dict[str, Any] | str]) -> str:
    """labels.jsonl text; str entries are written verbatim (to inject bad lines)."""
    return "\n".join(line if isinstance(line, str) else json.dumps(line) for line in lines) + "\n"


def make_zip(files: dict[str, bytes | str], path: Path | None = None) -> bytes:
    """Zip `{archive name: content}`; also writes it to `path` when given."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    data = buf.getvalue()
    if path is not None:
        path.write_bytes(data)
    return data


def cord_fields(total: str = "10,000") -> dict[str, Any]:
    """A label that is valid against the default CORD schema."""
    return {
        "menu": [{"name": "TEA", "count": "1", "price": total}],
        "subtotal": None,
        "tax": None,
        "total": total,
    }


def ac1_zip(path: Path | None = None) -> bytes:
    """AC-1 zip: PNG, JPG, a 2-page PDF, labels for each page plus one line for a missing image."""
    return make_zip(
        {
            "images/a.png": png_bytes(),
            "images/b.jpg": jpg_bytes(),
            "images/doc.pdf": pdf_bytes(2),
            "labels.jsonl": labels_jsonl(
                [
                    {"image": "a.png", "fields": cord_fields("1,000")},
                    {"image": "b.jpg", "fields": cord_fields("2,000"), "split": "test"},
                    {"image": "doc_p1.png", "fields": cord_fields("3,000")},
                    {"image": "doc_p2.png", "fields": cord_fields("4,000")},
                    {"image": "missing.png", "fields": cord_fields("5,000")},
                ]
            ),
        },
        path,
    )


def images_only_zip(n: int, path: Path | None = None) -> bytes:
    """A zip with n PNGs and no labels."""
    return make_zip({f"images/img_{i:04d}.png": png_bytes((i % 255, 0, 0), (2, 2)) for i in range(n)}, path)
