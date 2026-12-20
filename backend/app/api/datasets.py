"""Datasets read and manage API (FR-17). No route here changes a row's split (FR-15)."""

from __future__ import annotations

import mimetypes
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core import data, review
from app.core.config import Settings
from app.core.schema import SchemaError, compile_schema

router = APIRouter(tags=["datasets"])


class SchemaUpdate(BaseModel):
    """Body of PUT /api/datasets/{id}/schema."""

    model_config = ConfigDict(populate_by_name=True)
    template: dict[str, Any] = Field(alias="schema", description='Schema template, e.g. {"total": "number"}')


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _require_dataset(settings: Settings, dataset_id: str) -> dict[str, Any]:
    summary = data.dataset_summary(settings, dataset_id) if data.valid_id(dataset_id) else None
    if summary is None:
        raise HTTPException(status_code=404, detail="Dataset not found")
    return summary


@router.get("/datasets")
def list_datasets(request: Request) -> list[dict[str, Any]]:
    """Every dataset with its counts and % verified per split, newest first."""
    return data.list_datasets(_settings(request))


@router.get("/datasets/{dataset_id}")
def get_dataset(dataset_id: str, request: Request) -> dict[str, Any]:
    """Dataset detail: summary stats, schema template, field paths and the validation report."""
    settings = _settings(request)
    summary = _require_dataset(settings, dataset_id)
    template = data.get_template(settings, dataset_id) or {}
    try:
        fields = [f.as_dict() for f in compile_schema(template).fields]
    except SchemaError:
        fields = []
    report = data.dataset_report(settings, dataset_id)
    return {**summary, "schema": template, "fields": fields, "report": report}


@router.get("/datasets/{dataset_id}/rows")
def list_rows(
    dataset_id: str,
    request: Request,
    split: Literal["train", "val", "test"] | None = None,
    status: Literal["labeled", "unlabeled", "invalid"] | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    """Rows of a dataset, filtered by split and status, ordered by image name."""
    settings = _settings(request)
    _require_dataset(settings, dataset_id)
    return review.list_rows(settings, dataset_id, split, status, limit, offset)


@router.get("/datasets/{dataset_id}/rows/{row_id}/image", response_class=FileResponse)
def row_image(dataset_id: str, row_id: str, request: Request) -> FileResponse:
    """The row's image file. Ids are validated and the file must lie inside the dataset folder."""
    path = review.row_image_path(_settings(request), dataset_id, row_id)
    if path is None:
        raise HTTPException(status_code=404, detail="Image not found")
    media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=3600"})


@router.put("/datasets/{dataset_id}/schema")
def put_schema(dataset_id: str, body: SchemaUpdate, request: Request) -> dict[str, Any]:
    """Replace the schema template and re-validate every row; 400 with the reasons for a bad template."""
    settings = _settings(request)
    _require_dataset(settings, dataset_id)
    try:
        data.revalidate_rows(settings, dataset_id, body.template)
    except SchemaError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid schema: {exc}") from exc
    return get_dataset(dataset_id, request)


@router.delete("/datasets/{dataset_id}", status_code=204)
def delete_dataset(dataset_id: str, request: Request) -> Response:
    """Delete the dataset's registry rows and files. Runs and evals that used it keep their records."""
    settings = _settings(request)
    if not data.valid_id(dataset_id) or not data.delete_dataset(settings, dataset_id):
        raise HTTPException(status_code=404, detail="Dataset not found")
    return Response(status_code=204)
