"""Auto-labelling with Claude (FR-51..53, FR-58): schema suggestion, estimate, resumable job, accuracy.

The job labels every target row twice (temperature 0, then 0.7) through a bounded thread pool and flags fields
whose normalised values differ as `low_confidence`. Workers only call Claude; the job thread commits each
finished row at once, so pause, cancel or a restart never loses or repeats finished work: a row is done once
its `claude_fields_json` is set, and done rows are never selected again. Rows that already carry human labels
keep them; the Claude answer goes only into `claude_fields_json` and feeds teacher accuracy.

API keys never reach events, job errors or logs: failures are reported by exception type only.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from app.core import baseline, data, registry
from app.core.config import Settings
from app.core.evaluate import micro, score_documents
from app.core.jobs import JobContext, JobManager
from app.core.normalize import normalize_value, schema_field_types
from app.core.prompting import parse_json_output
from app.core.schema import CompiledSchema, check_template, compile_schema

log = logging.getLogger(__name__)

KIND = "autolabel"
_start_locks: dict[str, threading.Lock] = {}
_start_locks_guard = threading.Lock()
ROW_ATTEMPTS = 3  # a row is skipped after this many failed attempts
TEMPERATURES = (0.0, 0.7)
Scope = Literal["unlabeled", "all"]


class AutolabelError(ValueError):
    """The request cannot be served (bad dataset state); the message says why. HTTP 400/409."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def get_client(settings: Settings) -> Any:
    """The Claude client (MockClaude under MOCK_MODELS=1). Tests replace this function."""
    return baseline.get_claude_client(settings)


# ---------------------------------------------------------------------------------------- targets


def _image_file(settings: Settings, dataset_id: str, image_path: str) -> Path:
    return data.dataset_dir(settings, dataset_id) / image_path


def has_unlabeled(conn: sqlite3.Connection, dataset_id: str) -> bool:
    """True when some row has neither a label nor a Claude label yet."""
    return (
        conn.execute(
            "SELECT 1 FROM rows WHERE dataset_id = ? AND fields_json IS NULL AND claude_fields_json IS NULL"
            " LIMIT 1",
            (dataset_id,),
        ).fetchone()
        is not None
    )


def resolve_scope(conn: sqlite3.Connection, dataset_id: str, scope: Scope | None) -> Scope:
    """Default scope: `unlabeled` when rows still need labels, else `all` (a teacher-accuracy check)."""
    if scope:
        return scope
    return "unlabeled" if has_unlabeled(conn, dataset_id) else "all"


def target_rows(
    settings: Settings,
    dataset_id: str,
    scope: Scope,
    limit: int | None = None,
    exclude: set[str] | frozenset[str] = frozenset(),
) -> list[sqlite3.Row]:
    """Rows the job still has to label, in a stable order (test split first, so review can start early).

    `unlabeled`: rows without any label. `all`: also rows with human/import labels (for teacher accuracy).
    Rows already labelled by Claude, rows whose image file is missing and `exclude` are never selected.
    """
    conn = registry.connect(settings)
    clause = "claude_fields_json IS NULL"
    if scope == "unlabeled":
        clause += " AND fields_json IS NULL"
    rows = conn.execute(
        f"SELECT id, image_path, fields_json, source FROM rows WHERE dataset_id = ? AND {clause}"
        " ORDER BY CASE split WHEN 'test' THEN 0 WHEN 'val' THEN 1 ELSE 2 END, image_path, id",
        (dataset_id,),
    ).fetchall()
    out = [
        r
        for r in rows
        if r["id"] not in exclude and _image_file(settings, dataset_id, r["image_path"]).is_file()
    ]
    return out[:limit] if limit is not None else out


def _require_dataset(settings: Settings, dataset_id: str) -> dict[str, Any]:
    if not data.valid_id(dataset_id):
        raise AutolabelError("Dataset not found", 404)
    template = data.dataset_template(registry.connect(settings), dataset_id)
    if template is None:
        raise AutolabelError("Dataset not found", 404)
    return template


# ---------------------------------------------------------------------------------------- estimate


def estimate(
    settings: Settings, dataset_id: str, scope: Scope | None = None, limit: int | None = None
) -> dict[str, Any]:
    """Docs, tokens, cost and minutes for labelling the rows that still need it, ×2 for the double pass."""
    _require_dataset(settings, dataset_id)
    scope = resolve_scope(registry.connect(settings), dataset_id, scope)
    docs = len(target_rows(settings, dataset_id, scope, limit))
    prices, cfg = settings.prices, settings.autolabel
    passes = len(TEMPERATURES)
    tokens_in = docs * prices.est_tokens_per_image_in * passes
    tokens_out = docs * prices.est_tokens_per_image_out * passes
    minutes = docs * passes * cfg.est_seconds_per_call / max(1, cfg.concurrency) / 60
    return {
        "docs": docs,
        "scope": scope,
        "passes": passes,
        "est_input_tokens": tokens_in,
        "est_output_tokens": tokens_out,
        "est_cost_usd": round(baseline.cost_usd(prices, tokens_in, tokens_out), 4),
        "est_minutes": round(minutes, 1),
    }


# ---------------------------------------------------------------------------------------- schema suggestion


def suggest_schema(settings: Settings, dataset_id: str) -> dict[str, Any]:
    """Ask Claude for a schema template fitting up to `autolabel.schema_suggest_samples` images."""
    _require_dataset(settings, dataset_id)
    rows = (
        registry.connect(settings)
        .execute("SELECT image_path FROM rows WHERE dataset_id = ? ORDER BY image_path, id", (dataset_id,))
        .fetchall()
    )
    images = [p for r in rows if (p := _image_file(settings, dataset_id, r["image_path"])).is_file()][
        : settings.autolabel.schema_suggest_samples
    ]
    if not images:
        raise AutolabelError("The dataset has no images to look at")
    prediction = get_client(settings).suggest_schema(images)
    parsed = parse_json_output(prediction.text)
    errors = check_template(parsed.fields) if parsed.fields is not None else [parsed.error or "No JSON"]
    return {
        "schema": parsed.fields,
        "valid": not errors,
        "errors": errors,
        "raw": prediction.text,
        "images": [p.name for p in images],
        "tokens": {"input": prediction.tokens_in, "output": prediction.tokens_out},
        "cost_usd": round(baseline.cost_usd(settings.prices, prediction.tokens_in, prediction.tokens_out), 6),
    }


# ---------------------------------------------------------------------------------------- labelling one row


def leaf_values(fields: Any, prefix: str = "") -> dict[str, str | None]:
    """Normalised value per leaf path, with list indexes (`menu[0].name`)."""
    out: dict[str, str | None] = {}
    if isinstance(fields, dict):
        for key, value in fields.items():
            out.update(leaf_values(value, f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(fields, list):
        for i, item in enumerate(fields):
            out.update(leaf_values(item, f"{prefix}[{i}]"))
    elif prefix:
        out[prefix] = normalize_value(fields)
    return out


def disagreements(first: Any, second: Any) -> list[str]:
    """Leaf paths whose normalised values differ between two passes (a missing leaf counts as different)."""
    a, b = leaf_values(first), leaf_values(second)
    return sorted(path for path in a.keys() | b.keys() if a.get(path) != b.get(path))


@dataclass
class RowResult:
    """What a worker returns for one row."""

    row_id: str
    fields: dict[str, Any] | None = None
    errors: list[str] = field(default_factory=list)
    low_confidence: list[str] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    failed: str | None = None  # exception type after ROW_ATTEMPTS failures


def _ask(client: Any, image: Path, schema: dict, temperature: float, compiled: CompiledSchema, usage: list):
    """One labelling pass with one repair retry when the answer is not valid JSON for the schema."""
    fields, errors = None, ["no answer"]
    for _ in range(2):
        prediction = client.label(image, schema, temperature=temperature)
        usage[0] += prediction.tokens_in
        usage[1] += prediction.tokens_out
        parsed = parse_json_output(prediction.text)
        fields = parsed.fields
        errors = compiled.validate(fields) if fields is not None else [parsed.error or "Output is not JSON"]
        if not errors:
            break
    return fields, errors


def label_row(client: Any, image: Path, schema: dict, compiled: CompiledSchema, row_id: str) -> RowResult:
    """Label one image twice (temperature 0 and 0.7); retries the whole row up to ROW_ATTEMPTS times."""
    last_error = "Exception"
    for _ in range(ROW_ATTEMPTS):
        usage = [0, 0]
        try:
            fields, errors = _ask(client, image, schema, TEMPERATURES[0], compiled, usage)
            if fields is None:
                raise ValueError("unparseable answer after a repair retry")
            second, second_errors = _ask(client, image, schema, TEMPERATURES[1], compiled, usage)
            flagged = disagreements(fields, second) if second is not None else sorted(leaf_values(fields))
            return RowResult(row_id, fields, errors, flagged, usage[0], usage[1])
        except Exception as exc:  # noqa: BLE001 - any failure counts toward the row's attempts
            last_error = type(exc).__name__
    return RowResult(row_id, failed=last_error)


# ---------------------------------------------------------------------------------------- the job


def _model_name(client: Any) -> str:
    return str(getattr(client, "model", None) or "claude")


def _commit(conn: sqlite3.Connection, row: sqlite3.Row, result: RowResult, model: str, cost: float) -> None:
    """Save one finished row. Human labels are never overwritten (FR-58).

    The decision is made by the UPDATE itself against the row as it is now, not against the job-start
    snapshot: a human may label the row (PATCH) while the job runs. The full Claude write only applies while
    the row has no label or a Claude one; otherwise only the Claude columns are written.
    """
    claude_json = json.dumps(result.fields, ensure_ascii=False)
    low = json.dumps(result.low_confidence)
    tokens = result.tokens_in + result.tokens_out
    status, error = ("invalid", "; ".join(result.errors)) if result.errors else ("labeled", None)
    labelled_by_claude = conn.execute(
        "UPDATE rows SET fields_json = ?, claude_fields_json = ?, status = ?, error = ?, source = 'claude',"
        " verified = 0, low_confidence_json = ?, model = ?, tokens = ?, cost = ?"
        " WHERE id = ? AND (fields_json IS NULL OR source = 'claude')",
        (claude_json, claude_json, status, error, low, model, tokens, cost, row["id"]),
    ).rowcount
    if not labelled_by_claude:  # the row carries human/import labels now: keep them, store Claude's beside
        conn.execute(
            "UPDATE rows SET claude_fields_json = ?, low_confidence_json = ?, model = ?, tokens = ?, cost = ?"
            " WHERE id = ?",
            (claude_json, low, model, tokens, cost, row["id"]),
        )


def run_autolabel(ctx: JobContext) -> None:
    """Job body (registered for kind `autolabel`). Parameters live in the job's progress, so resume works."""
    settings = ctx.settings
    dataset_id = ctx.job.ref_id or ""
    template = _require_dataset(settings, dataset_id)
    compiled = compile_schema(template)
    params = ctx.job.progress
    scope: Scope = params.get("scope") or "unlabeled"
    limit = params.get("limit")
    done = int(params.get("done", 0))
    skipped = list(params.get("skipped", []))
    cost_so_far = float(params.get("cost_usd", 0.0))
    remaining = None if limit is None else max(0, int(limit) - done - len(skipped))
    rows = target_rows(settings, dataset_id, scope, remaining, exclude=set(skipped))
    total = done + len(skipped) + len(rows)
    ctx.progress(scope=scope, limit=limit, done=done, total=total, skipped=skipped, cost_usd=cost_so_far)
    if not rows:
        return

    client = get_client(settings)
    model = _model_name(client)
    conn = registry.connect(settings)
    by_id = {r["id"]: r for r in rows}
    pending = iter(rows)
    in_flight: dict[Future, sqlite3.Row] = {}
    with ThreadPoolExecutor(max_workers=max(1, settings.autolabel.concurrency)) as pool:
        try:
            while True:
                while not ctx.should_stop and len(in_flight) < settings.autolabel.concurrency:
                    row = next(pending, None)
                    if row is None:
                        break
                    image = _image_file(settings, dataset_id, row["image_path"])
                    in_flight[pool.submit(label_row, client, image, template, compiled, row["id"])] = row
                if not in_flight:
                    break
                finished, _ = wait(in_flight, return_when=FIRST_COMPLETED)
                for future in finished:
                    in_flight.pop(future)
                    result = future.result()
                    row = by_id[result.row_id]
                    if result.failed:
                        skipped.append(result.row_id)
                        ctx.log(
                            f"Skipped {Path(row['image_path']).name} after {ROW_ATTEMPTS} failed attempts",
                            row_id=result.row_id,
                            error=result.failed,
                        )
                    else:
                        cost = baseline.cost_usd(settings.prices, result.tokens_in, result.tokens_out)
                        _commit(conn, row, result, model, cost)
                        cost_so_far += cost
                        done += 1
                    ctx.progress(
                        done=done,
                        total=total,
                        skipped=skipped,
                        cost_usd=round(cost_so_far, 6),
                        row_id=result.row_id,
                        flagged=len(result.low_confidence),
                    )
        finally:
            conn.execute(
                "UPDATE datasets SET hash = ? WHERE id = ?",
                (registry.dataset_hash(dataset_id, conn), dataset_id),
            )
            report = data.build_report(conn, dataset_id)
            data.write_report(settings, dataset_id, report)


def active_job_id(settings: Settings, dataset_id: str) -> str | None:
    """Id of this dataset's queued, running or paused autolabel job, if any."""
    row = (
        registry.connect(settings)
        .execute(
            "SELECT id FROM jobs WHERE kind = ? AND ref_id = ? AND status IN ('queued', 'running', 'paused')"
            " ORDER BY created_at DESC LIMIT 1",
            (KIND, dataset_id),
        )
        .fetchone()
    )
    return row["id"] if row else None


def start_job(
    manager: JobManager,
    settings: Settings,
    dataset_id: str,
    scope: Scope | None = None,
    limit: int | None = None,
):  # noqa: ANN201 - returns a jobs.Job
    """Validate and start an autolabel job. Raises AutolabelError (400/404/409).

    The "is a job already active?" check and the job creation run under a per-dataset lock, so concurrent
    starts (a double click, a retry) create exactly one job; the others get 409. `manager.start` writes the
    job row as `queued` before it returns, so the next caller in the lock sees it. The server is a single
    process (ARCHITECTURE.md), so an in-process lock is enough.
    """
    template = _require_dataset(settings, dataset_id)
    errors = check_template(template)
    if errors:
        raise AutolabelError(f"The dataset schema is invalid: {'; '.join(errors)}")
    with _start_lock(dataset_id):
        existing = active_job_id(settings, dataset_id)
        if existing:
            raise AutolabelError(
                f"An auto-label job ({existing}) already exists for this dataset; resume or cancel it", 409
            )
        scope = resolve_scope(registry.connect(settings), dataset_id, scope)
        if not target_rows(settings, dataset_id, scope, limit):
            raise AutolabelError("Nothing to label: every row already has a Claude label", 409)
        params = {"scope": scope, "limit": limit}

        def first_run(ctx: JobContext) -> None:
            ctx.job.progress = {**params, **ctx.job.progress}
            run_autolabel(ctx)

        return manager.start(KIND, first_run, ref_id=dataset_id)


def _start_lock(dataset_id: str) -> threading.Lock:
    """The lock that serialises job starts for one dataset."""
    with _start_locks_guard:
        return _start_locks.setdefault(dataset_id, threading.Lock())


def register(manager: JobManager) -> None:
    """Register the autolabel runner, so paused jobs (also after a restart) can resume."""
    manager.register_runner(KIND, run_autolabel)


# ---------------------------------------------------------------------------------------- teacher accuracy


def teacher_accuracy(settings: Settings, dataset_id: str) -> dict[str, Any]:
    """Claude vs human labels per field (P/R/F1) over rows that have both (FR-58)."""
    template = _require_dataset(settings, dataset_id)
    rows = (
        registry.connect(settings)
        .execute(
            "SELECT fields_json, claude_fields_json FROM rows WHERE dataset_id = ?"
            " AND fields_json IS NOT NULL AND claude_fields_json IS NOT NULL"
            " AND (source IS NULL OR source != 'claude')",
            (dataset_id,),
        )
        .fetchall()
    )
    pairs = [(json.loads(r["fields_json"]), json.loads(r["claude_fields_json"])) for r in rows]
    per_field = score_documents(pairs, schema_field_types(template))
    return {
        "rows": len(pairs),
        "micro": micro(per_field).to_dict(),
        "per_field": {name: score.to_dict() for name, score in sorted(per_field.items())},
    }
