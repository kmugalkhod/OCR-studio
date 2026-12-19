"""Datasets read and manage API (FR-17). No route here changes a row's split (FR-15)."""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from app.core import data, registry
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


def _row_json(dataset_id: str, r: Any) -> dict[str, Any]:
    def loads(value: str | None) -> Any:
        return json.loads(value) if value else None

    return {
        "id": r["id"],
        "dataset_id": dataset_id,
        "image": Path(r["image_path"]).name,
        "image_url": f"/api/datasets/{dataset_id}/rows/{r['id']}/image",
        "split": r["split"],
        "status": r["status"],
        "error": r["error"],
        "fields": loads(r["fields_json"]),
        "source": r["source"],
        "verified": bool(r["verified"]),
        "low_confidence": loads(r["low_confidence_json"]) or [],
        "claude_fields": loads(r["claude_fields_json"]),
        "model": r["model"],
        "tokens": r["tokens"],
        "cost": r["cost"],
    }


@router.get("/datasets")
def list_datasets(request: Request) -> list[dict[str, Any]]:
    """Every dataset with its counts and % verified per split, newest first."""
    settings = _settings(request)
    conn = registry.connect(settings)
    ids = [r["id"] for r in conn.execute("SELECT id FROM datasets ORDER BY created_at DESC, rowid DESC")]
    return [s for i in ids if (s := data.dataset_summary(settings, i, conn)) is not None]


@router.get("/datasets/{dataset_id}")
def get_dataset(dataset_id: str, request: Request) -> dict[str, Any]:
    """Dataset detail: summary stats, schema template, field paths and the validation report."""
    settings = _settings(request)
    summary = _require_dataset(settings, dataset_id)
    conn = registry.connect(settings)
    template = data.dataset_template(conn, dataset_id) or {}
    try:
        fields = [f.as_dict() for f in compile_schema(template).fields]
    except SchemaError:
        fields = []
    report = data.read_report(settings, dataset_id) or data.build_report(conn, dataset_id)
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
    where, params = ["dataset_id = ?"], [dataset_id]
    if split:
        where.append("split = ?")
        params.append(split)
    if status:
        where.append("status = ?")
        params.append(status)
    clause = " AND ".join(where)
    conn = registry.connect(settings)
    total = conn.execute(f"SELECT COUNT(*) FROM rows WHERE {clause}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM rows WHERE {clause} ORDER BY image_path, id LIMIT ? OFFSET ?",
        [*params, limit, offset],
    ).fetchall()
    return {
        "items": [_row_json(dataset_id, r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/datasets/{dataset_id}/rows/{row_id}/image", response_class=FileResponse)
def row_image(dataset_id: str, row_id: str, request: Request) -> FileResponse:
    """The row's image file. Ids are validated and the file must lie inside the dataset folder."""
    settings = _settings(request)
    if not (data.valid_id(dataset_id) and data.valid_id(row_id)):
        raise HTTPException(status_code=404, detail="Image not found")
    row = (
        registry.connect(settings)
        .execute("SELECT image_path FROM rows WHERE id = ? AND dataset_id = ?", (row_id, dataset_id))
        .fetchone()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Image not found")
    root = data.dataset_dir(settings, dataset_id).resolve()
    path = (root / row["image_path"]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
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
