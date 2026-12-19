"""POST /api/datasets: multipart upload of a dataset zip (FR-10..14)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool

from app.core import data
from app.core.schema import SchemaError

router = APIRouter(tags=["datasets"])

CHUNK = 1024 * 1024


def _parse_schema(raw: str | None) -> dict[str, Any] | None:
    if raw is None or not raw.strip():
        return None
    try:
        template = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"schema is not valid JSON: {exc}") from exc
    return template


@router.post("/datasets", status_code=201)
async def upload_dataset(
    request: Request,
    name: Annotated[str, Form(min_length=1, max_length=200)],
    zip: Annotated[UploadFile, File(description="Zip with images/ and optional labels.jsonl")],
    schema: Annotated[str | None, Form(description="Optional schema template as JSON")] = None,
) -> dict[str, Any]:
    """Import a dataset zip. Returns the new dataset summary and the validation report.

    400 when the layout or schema is wrong (the message says what was expected), 413 when the upload is
    too big.
    """
    settings = request.app.state.settings
    name = name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="name must not be blank")
    template = _parse_schema(schema)
    limit = settings.limits.max_upload_mb * 1024 * 1024
    with tempfile.TemporaryDirectory(prefix="upload-", dir=Path(settings.paths.data_root)) as tmp:
        target = Path(tmp) / "upload.zip"
        size = 0
        with open(target, "wb") as out:
            while chunk := await zip.read(CHUNK):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(
                        status_code=413, detail=f"Upload is larger than {settings.limits.max_upload_mb} MB"
                    )
                out.write(chunk)
        try:
            result = await run_in_threadpool(data.import_zip, settings, target, name, template)
        except SchemaError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid schema: {exc}") from exc
        except data.DatasetImportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    summary = await run_in_threadpool(data.dataset_summary, settings, result.dataset_id)
    return {"dataset": summary, "report": result.report}
