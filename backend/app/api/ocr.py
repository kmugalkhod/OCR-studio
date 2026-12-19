"""POST /api/ocr: run one model on one uploaded image or PDF first page (FR-21, FR-22)."""

from __future__ import annotations

import io
import logging
import tempfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from PIL import Image, UnidentifiedImageError

from app.core import data, infer, registry
from app.core.config import Settings
from app.core.prompting import parse_json_output
from app.core.schema import DEFAULT_CORD_SCHEMA, SchemaError, compile_schema

log = logging.getLogger(__name__)
router = APIRouter(tags=["ocr"])

CHUNK = 1024 * 1024


class UnsupportedFileError(ValueError):
    """The upload is neither a readable image nor a PDF."""


def prepare_image(blob: bytes, filename: str, out_dir: Path, settings: Settings) -> tuple[Path, int | None]:
    """Write the upload as an image file the models can read. PDFs become a PNG of page 1.

    Returns (image path, page number or None for images).
    """
    if blob[:5] == b"%PDF-" or filename.lower().endswith(".pdf"):
        import fitz  # PyMuPDF

        try:
            doc = fitz.open(stream=blob, filetype="pdf")
        except Exception as exc:  # noqa: BLE001 - PyMuPDF raises several types
            raise UnsupportedFileError(f"Could not read the PDF: {exc}") from exc
        with doc:
            if doc.page_count < 1:
                raise UnsupportedFileError("The PDF has no pages")
            target = out_dir / "page_1.png"
            doc[0].get_pixmap(dpi=settings.limits.pdf_dpi).save(str(target))
        return target, 1
    try:
        with Image.open(io.BytesIO(blob)) as img:
            img.verify()
        with Image.open(io.BytesIO(blob)) as img:
            fmt = (img.format or "").upper()
            if fmt in ("PNG", "JPEG"):
                target = out_dir / ("upload.png" if fmt == "PNG" else "upload.jpg")
                target.write_bytes(blob)
            else:
                target = out_dir / "upload.png"
                img.convert("RGB").save(target, format="PNG")
    except (UnidentifiedImageError, OSError, SyntaxError) as exc:
        raise UnsupportedFileError("Unsupported file: upload a PNG/JPG image or a PDF") from exc
    return target, None


def _schema_for(settings: Settings, dataset_id: str | None) -> tuple[dict[str, Any], str]:
    if not dataset_id:
        return dict(DEFAULT_CORD_SCHEMA), "default"
    template = None
    if data.valid_id(dataset_id):
        template = data.dataset_template(registry.connect(settings), dataset_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    return template, "dataset"


def run_ocr(settings: Settings, image_path: Path, model_id: str, schema: dict[str, Any]) -> dict[str, Any]:
    """Predict, repair the JSON and validate it against the schema. Maps model errors to HTTP errors."""
    try:
        predictor = infer.get_predictor(model_id, settings)
    except infer.UnknownModelError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except infer.InferenceBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except infer.ModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    try:
        prediction = predictor.predict(image_path, schema)
    except infer.InferenceBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except infer.ModelUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - model/proxy failures become a readable 502
        log.warning("OCR with %s failed: %s", model_id, type(exc).__name__)
        raise HTTPException(status_code=502, detail=f"The model call failed ({type(exc).__name__})") from exc

    parsed = parse_json_output(prediction.text)
    if parsed.fields is None:
        errors = [parsed.error or "Output is not a JSON object"]
    else:
        errors = compile_schema(schema).validate(parsed.fields)
    result: dict[str, Any] = {
        "fields": parsed.fields,
        "raw": prediction.text,
        "valid": parsed.fields is not None and not errors,
        "errors": errors,
        "repaired": parsed.repaired,
        "latency_ms": round(prediction.latency_ms, 1),
        "tokens": {
            "input": prediction.tokens_in,
            "output": prediction.tokens_out,
            "total": prediction.tokens_in + prediction.tokens_out,
        },
        "model": model_id,
        "cost_usd": None,
    }
    if infer.resolve_model(model_id, settings).kind == "api":
        from app.core.baseline import cost_usd

        result["cost_usd"] = round(cost_usd(settings.prices, prediction.tokens_in, prediction.tokens_out), 6)
    return result


@router.post("/ocr")
async def ocr(
    request: Request,
    file: Annotated[UploadFile, File(description="PNG/JPG image or PDF (page 1 is used)")],
    model_id: Annotated[str, Form(min_length=1, max_length=100)],
    dataset_id: Annotated[str | None, Form(description="Use this dataset's schema")] = None,
) -> dict[str, Any]:
    """OCR one document with one model.

    Returns `{fields, raw, valid, errors, latency_ms, tokens, model}` plus `repaired`, `cost_usd`, `page` and
    `schema_source`. 400 unknown model or bad file, 404 unknown dataset, 409 local models paused for training,
    413 too large, 502 model call failed, 503 model unavailable on this machine.
    """
    settings: Settings = request.app.state.settings
    schema, schema_source = await run_in_threadpool(_schema_for, settings, dataset_id)
    try:
        compile_schema(schema)
    except SchemaError as exc:
        raise HTTPException(status_code=400, detail=f"The dataset schema is invalid: {exc}") from exc

    limit = settings.limits.max_upload_mb * 1024 * 1024
    chunks, size = [], 0
    while chunk := await file.read(CHUNK):
        size += len(chunk)
        if size > limit:
            raise HTTPException(
                status_code=413, detail=f"File is larger than {settings.limits.max_upload_mb} MB"
            )
        chunks.append(chunk)
    blob = b"".join(chunks)
    if not blob:
        raise HTTPException(status_code=400, detail="The uploaded file is empty")

    Path(settings.paths.data_root).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ocr-", dir=settings.paths.data_root) as tmp:
        try:
            image_path, page = await run_in_threadpool(
                prepare_image, blob, file.filename or "", Path(tmp), settings
            )
        except UnsupportedFileError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        result = await run_in_threadpool(run_ocr, settings, image_path, model_id.strip(), schema)
    return {**result, "page": page, "schema_source": schema_source}
