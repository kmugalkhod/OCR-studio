"""Evaluation (FR-30..37): metrics, the eval job, and its report files.

Metrics: field P/R/F1, micro-F1, by-type, latency, cost, deltas and gates. Matching is multiset intersection
per field path over normalised values (see normalize.py). Precision, recall and F1 are 0 when undefined, and
the raw counts are always reported alongside.

Eval job: create_eval() checks the test split (409 on unverified rows or no valid rows), stores the eval and
starts a background job that predicts every valid test row with each model in sequence, streaming
{done, total, model}, then writes metrics.json, predictions.jsonl, report.md and chart.png to
data/reports/<eval_id>/.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core import infer, registry
from app.core.config import PricesConfig, Settings
from app.core.jobs import Job, JobContext, JobManager
from app.core.normalize import flatten, schema_field_types
from app.core.prompting import PROMPT_VERSION, parse_json_output
from app.core.schema import SchemaError, compile_schema

OTHER_TYPE = "other"


@dataclass(frozen=True)
class Score:
    """Counts and derived P/R/F1 for a field, a type group, or all fields."""

    tp: int
    pred: int
    gold: int

    @property
    def precision(self) -> float:
        """TP / predicted, 0 when nothing was predicted."""
        return self.tp / self.pred if self.pred else 0.0

    @property
    def recall(self) -> float:
        """TP / gold, 0 when there is no gold value."""
        return self.tp / self.gold if self.gold else 0.0

    @property
    def f1(self) -> float:
        """Harmonic mean of P and R (= 2TP / (pred + gold)), 0 when undefined."""
        total = self.pred + self.gold
        return 2 * self.tp / total if total else 0.0

    def __add__(self, other: Score) -> Score:
        return Score(self.tp + other.tp, self.pred + other.pred, self.gold + other.gold)

    def to_dict(self) -> dict[str, float | int]:
        """Counts plus precision, recall and F1."""
        return {**asdict(self), "precision": self.precision, "recall": self.recall, "f1": self.f1}


ZERO = Score(0, 0, 0)


def score_document(gold: Any, pred: Any) -> dict[str, Score]:
    """Per-field scores for one document. A None (invalid) prediction predicts nothing."""
    gold_pairs = flatten(gold) if gold is not None else Counter()
    pred_pairs = flatten(pred) if isinstance(pred, dict) else Counter()
    overlap = gold_pairs & pred_pairs
    fields = {path for path, _ in gold_pairs} | {path for path, _ in pred_pairs}
    scores = {}
    for field in fields:
        scores[field] = Score(
            tp=sum(n for (p, _), n in overlap.items() if p == field),
            pred=sum(n for (p, _), n in pred_pairs.items() if p == field),
            gold=sum(n for (p, _), n in gold_pairs.items() if p == field),
        )
    return scores


def score_documents(pairs: Iterable[tuple[Any, Any]], schema_fields: Iterable[str] = ()) -> dict[str, Score]:
    """Per-field scores summed over documents. Every schema field appears, even with zero counts.

    Fields that only occur in predictions (outside the schema) are kept: they are false positives.
    """
    totals: dict[str, Score] = {field: ZERO for field in schema_fields}
    for gold, pred in pairs:
        for field, score in score_document(gold, pred).items():
            totals[field] = totals.get(field, ZERO) + score
    return totals


def micro(per_field: Mapping[str, Score]) -> Score:
    """Pooled counts over all fields (micro-averaging)."""
    return sum(per_field.values(), ZERO)


def by_type(per_field: Mapping[str, Score], field_types: Mapping[str, str]) -> dict[str, Score]:
    """Scores grouped by field type (`text`, `number`, `date`, `list item`); unmapped fields go to `other`."""
    groups: dict[str, Score] = {}
    for field, score in per_field.items():
        kind = field_types.get(field, OTHER_TYPE)
        groups[kind] = groups.get(kind, ZERO) + score
    return groups


def valid_json_rate(valid: Sequence[bool]) -> float:
    """Share of predictions that parsed as JSON objects (0 for no predictions)."""
    return sum(1 for v in valid if v) / len(valid) if valid else 0.0


def percentile(values: Sequence[float], q: float) -> float:
    """Percentile with linear interpolation between closest ranks (numpy's default); 0 for no values."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * q / 100
    low, high = math.floor(rank), math.ceil(rank)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def latency_stats(latencies_ms: Sequence[float]) -> dict[str, float]:
    """Mean and P95 latency in milliseconds."""
    mean = sum(latencies_ms) / len(latencies_ms) if latencies_ms else 0.0
    return {"mean_ms": mean, "p95_ms": percentile(latencies_ms, 95)}


def throughput_per_min(docs: int, seconds: float) -> float:
    """Documents per minute over a wall-clock duration (0 when no time elapsed)."""
    return docs * 60 / seconds if seconds > 0 else 0.0


def local_cost_per_1k(prices: PricesConfig, seconds_per_doc: float) -> float:
    """Local cost per 1,000 docs = Mac $/hour × hours per doc × 1000."""
    return prices.mac_usd_per_hour * (seconds_per_doc / 3600) * 1000


def claude_cost_per_1k(prices: PricesConfig, tokens_in_per_doc: float, tokens_out_per_doc: float) -> float:
    """Claude cost per 1,000 docs = (in tokens × in price + out tokens × out price) per doc × 1000."""
    per_doc = (
        tokens_in_per_doc * prices.claude_usd_per_m_input
        + tokens_out_per_doc * prices.claude_usd_per_m_output
    ) / 1_000_000
    return per_doc * 1000


DELTA_KEYS = ("micro_f1", "latency_ms", "cost_per_1k")


def deltas(model: Mapping[str, float], reference: Mapping[str, float] | None) -> dict[str, float] | None:
    """Model minus reference for micro-F1, latency and cost; None without a reference."""
    if reference is None:
        return None
    return {key: model[key] - reference[key] for key in DELTA_KEYS if key in model and key in reference}


@dataclass(frozen=True)
class GateResult:
    """Outcome of the quality gates (FR-36)."""

    passed: bool
    reasons: list[str]
    checks: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        """JSON view: gates_passed, reasons and each check."""
        return {"gates_passed": self.passed, "reasons": self.reasons, "checks": self.checks}


def quality_gates(
    trained: Mapping[str, Any],
    base: Mapping[str, Any] | None,
    schema_fields: Iterable[str],
    valid_json_min: float,
) -> GateResult:
    """Gates for a trained run: valid JSON ≥ min, micro-F1 > base, every schema field in the per-field table.

    `trained` and `base` hold `valid_json` (0..1), `micro_f1` and `per_field` (field → metrics). A missing
    field or a missing base is a failure, never skipped.
    """
    checks: list[dict[str, Any]] = []

    def check(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": passed, "detail": detail})

    valid = float(trained.get("valid_json", 0.0))
    check("valid_json", valid >= valid_json_min, f"valid JSON {valid:.1%} (minimum {valid_json_min:.0%})")

    if base is None:
        check("beats_base", False, "no base model in this eval to compare against")
    else:
        t, b = float(trained.get("micro_f1", 0.0)), float(base.get("micro_f1", 0.0))
        check("beats_base", t > b, f"micro-F1 {t:.3f} vs base {b:.3f}")

    table = trained.get("per_field") or {}
    missing = [field for field in schema_fields if field not in table]
    detail = (
        f"missing from the per-field table: {', '.join(missing)}" if missing else "all schema fields present"
    )
    check("all_fields_present", not missing, detail)

    reasons = [f"{c['name']}: {c['detail']}" for c in checks if not c["passed"]]
    return GateResult(passed=not reasons, reasons=reasons, checks=checks)


# ============================================================================ eval job and report files

EVAL_FILES = ("metrics.json", "predictions.jsonl", "report.md", "chart.png")
_EVAL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class EvalRefusedError(Exception):
    """The eval cannot start (HTTP 409); `count` is the number of offending rows."""

    def __init__(self, message: str, count: int) -> None:
        super().__init__(message)
        self.count = count


class EvalNotFoundError(KeyError):
    """No eval or dataset with this id (HTTP 404)."""


class EvalInterruptedError(RuntimeError):
    """Local inference was blocked mid-eval (training started); the eval fails instead of scoring zeros."""

    def __init__(self, reason: str, scored: Mapping[str, Mapping[str, Any]], current: str | None) -> None:
        done = ", ".join(f"{m} (micro F1 {s['micro_f1']:.3f})" for m, s in scored.items()) or "none"
        stopped = f" while scoring {current}" if current else ""
        super().__init__(f"Eval stopped{stopped}: {reason} Models already scored: {done}.")
        self.scored = dict(scored)
        self.current = current


def _error_label(exc: BaseException) -> str:
    """Exception type plus HTTP status (if any), never the provider's message text (it may echo secrets)."""
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return f"{type(exc).__name__} ({status})" if status else type(exc).__name__


def get_eval(settings: Settings, eval_id: str) -> sqlite3.Row | None:
    """The evals row, or None for an unknown id."""
    return registry.connect(settings).execute("SELECT * FROM evals WHERE id = ?", (eval_id,)).fetchone()


def list_evals(settings: Settings) -> list[sqlite3.Row]:
    """Every eval, newest first."""
    return registry.connect(settings).execute("SELECT * FROM evals ORDER BY created_at DESC, id").fetchall()


def report_dir(settings: Settings, eval_id: str) -> Path:
    """data/reports/<eval_id>/ (the id is validated first, so the path cannot escape)."""
    if not _EVAL_ID_RE.match(eval_id or ""):
        raise EvalNotFoundError(eval_id)
    return Path(settings.paths.reports) / eval_id


def valid_test_rows(conn: sqlite3.Connection, dataset_id: str, limit: int | None = None) -> list[sqlite3.Row]:
    """Valid (labelled) test rows in a stable order, capped by `limit`."""
    sql = (
        "SELECT id, image_path, fields_json FROM rows"
        " WHERE dataset_id = ? AND split = 'test' AND status = 'labeled' ORDER BY id"
    )
    params: tuple[Any, ...] = (dataset_id,)
    if limit:
        sql += " LIMIT ?"
        params += (limit,)
    return conn.execute(sql, params).fetchall()


def preflight(conn: sqlite3.Connection, dataset_id: str) -> int:
    """Number of valid test rows. Raises EvalRefusedError on unverified test rows or no valid rows (FR-37)."""
    unverified = conn.execute(
        "SELECT COUNT(*) FROM rows WHERE dataset_id = ? AND split = 'test' AND verified = 0"
        " AND status != 'invalid'",
        (dataset_id,),
    ).fetchone()[0]
    if unverified:
        raise EvalRefusedError(
            f"{unverified} test row(s) are not verified yet. Review them before evaluating.", unverified
        )
    valid = conn.execute(
        "SELECT COUNT(*) FROM rows WHERE dataset_id = ? AND split = 'test' AND status = 'labeled'",
        (dataset_id,),
    ).fetchone()[0]
    if not valid:
        raise EvalRefusedError("The test split has no valid labelled rows to evaluate.", 0)
    return int(valid)


def register_eval_runner(manager: JobManager) -> None:
    """Register the eval job body with a job manager, mirroring job status into evals.status (idempotent)."""

    def mirror_status(job: Job, status: str) -> None:
        if job.ref_id:
            registry.connect(manager.settings).execute(
                "UPDATE evals SET status = ? WHERE id = ?", (status, job.ref_id)
            )

    manager.register_runner("eval", run_eval_job, on_status=mirror_status)


def create_eval(
    settings: Settings,
    manager: JobManager,
    dataset_id: str,
    model_ids: Sequence[str],
    limit: int | None = None,
) -> tuple[str, Job]:
    """Validate and start an eval. Raises EvalNotFoundError, ValueError (bad models) or EvalRefusedError."""
    conn = registry.connect(settings)
    if conn.execute("SELECT 1 FROM datasets WHERE id = ?", (dataset_id,)).fetchone() is None:
        raise EvalNotFoundError(dataset_id)
    models = list(dict.fromkeys(m.strip() for m in model_ids if m and m.strip()))
    if not 1 <= len(models) <= settings.eval.max_models:
        raise ValueError(f"Pick between 1 and {settings.eval.max_models} models")
    resolved = [infer.resolve_model(m, settings) for m in models]  # UnknownModelError is a ValueError
    block = infer.local_block_reason()
    if block and any(r.is_local for r in resolved):
        raise EvalRefusedError(f"Local models are unavailable: {block}", 0)
    preflight(conn, dataset_id)

    eval_id = uuid.uuid4().hex[:12]
    out = report_dir(settings, eval_id)
    out.mkdir(parents=True, exist_ok=True)
    (out / "params.json").write_text(json.dumps({"limit": limit, "split": "test"}), encoding="utf-8")
    conn.execute(
        "INSERT INTO evals (id, dataset_id, model_ids, status, created_at, metrics_path)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (eval_id, dataset_id, json.dumps(models), "queued", _now_iso(), str(out / "metrics.json")),
    )
    register_eval_runner(manager)
    job = manager.start("eval", ref_id=eval_id)
    return eval_id, job


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _image_path(settings: Settings, dataset_id: str, image_path: str) -> Path:
    path = Path(image_path)
    return path if path.is_absolute() else Path(settings.paths.datasets) / dataset_id / path


def _summarise_model(
    settings: Settings,
    model_id: str,
    kind: str,
    records: list[dict[str, Any]],
    schema_fields: list[str],
    field_types: Mapping[str, str],
    wall_seconds: float,
) -> dict[str, Any]:
    per_field = score_documents(((r["gold"], r["pred"]) for r in records), schema_fields)
    pooled = micro(per_field)
    latencies = [r["latency_ms"] for r in records]
    stats = latency_stats(latencies)
    n = len(records)
    if kind == "api":
        tokens_in = sum(r["tokens_in"] for r in records) / n if n else 0.0
        tokens_out = sum(r["tokens_out"] for r in records) / n if n else 0.0
        cost = claude_cost_per_1k(settings.prices, tokens_in, tokens_out)
    else:
        cost = local_cost_per_1k(settings.prices, stats["mean_ms"] / 1000)
    return {
        "model": model_id,
        "kind": kind,
        "docs": n,
        "micro": pooled.to_dict(),
        "micro_f1": pooled.f1,
        "per_field": {f: s.to_dict() for f, s in per_field.items()},
        "by_type": {t: s.to_dict() for t, s in by_type(per_field, field_types).items()},
        "valid_json": valid_json_rate([r["valid"] for r in records]),
        "schema_valid": valid_json_rate([r["valid"] and not r["errors"] for r in records]),
        "latency_ms": stats["mean_ms"],
        "latency_p95_ms": stats["p95_ms"],
        "throughput_per_min": throughput_per_min(n, sum(latencies) / 1000 or wall_seconds),
        "cost_per_1k": cost,
        "tokens_in": sum(r["tokens_in"] for r in records),
        "tokens_out": sum(r["tokens_out"] for r in records),
    }


def _reference(models: Mapping[str, dict[str, Any]], resolved: Mapping[str, Any], kind: str) -> str | None:
    """Model id used as the 'base' or 'claude' reference for deltas and gates."""
    if kind == "claude":
        return next((m for m, r in resolved.items() if r.kind == "api"), None)
    if "base" in models:
        return "base"
    return next((m for m, r in resolved.items() if r.kind == "local"), None)


def run_eval_job(ctx: JobContext) -> None:
    """Job body: predict every valid test row per model, then write the four report files."""
    settings = ctx.settings
    eval_id = str(ctx.job.ref_id)
    conn = registry.connect(settings)
    row = conn.execute("SELECT * FROM evals WHERE id = ?", (eval_id,)).fetchone()
    if row is None:
        raise EvalNotFoundError(eval_id)
    dataset_id = row["dataset_id"]
    model_ids: list[str] = json.loads(row["model_ids"])
    out = report_dir(settings, eval_id)
    out.mkdir(parents=True, exist_ok=True)
    params = json.loads((out / "params.json").read_text()) if (out / "params.json").is_file() else {}
    limit = params.get("limit")
    template = json.loads(
        conn.execute("SELECT schema_json FROM datasets WHERE id = ?", (dataset_id,)).fetchone()["schema_json"]
    )
    field_types = schema_field_types(template)
    schema_fields = list(field_types)
    try:
        validator = compile_schema(template)
    except SchemaError:
        validator = None
    rows = valid_test_rows(conn, dataset_id, limit)
    resolved = {m: infer.resolve_model(m, settings) for m in model_ids}
    total = len(rows) * len(model_ids)
    ctx.progress(done=0, total=total, model=model_ids[0])
    models: dict[str, dict[str, Any]] = {}
    try:
        finished = _score_models(
            ctx, settings, model_ids, rows, out, resolved, models,
            dataset_id, template, validator, schema_fields, field_types, total,
        )  # fmt: skip
    except infer.InferenceBusyError as exc:
        current = next((m for m in model_ids if m not in models), None)
        if models:
            partial = json.dumps(models, indent=2, default=str)
            (out / "partial_metrics.json").write_text(partial, encoding="utf-8")
        raise EvalInterruptedError(str(exc), models, current) from exc
    if not finished:
        return
    metrics = build_metrics(
        settings, eval_id, dataset_id, models, resolved, schema_fields, field_types, limit
    )
    (out / "metrics.json").write_text(json.dumps(metrics, indent=2, default=str), encoding="utf-8")
    (out / "report.md").write_text(render_report(metrics), encoding="utf-8")
    write_chart(metrics, out / "chart.png")
    ctx.log(f"Report written to {out}")


def _score_models(
    ctx: JobContext,
    settings: Settings,
    model_ids: list[str],
    rows: list[sqlite3.Row],
    out: Path,
    resolved: Mapping[str, Any],
    models: dict[str, dict[str, Any]],
    dataset_id: str,
    template: dict[str, Any],
    validator: Any,
    schema_fields: list[str],
    field_types: Mapping[str, str],
    total: int,
) -> bool:
    """Predict and score every model in turn, filling `models`. False when the job stopped early."""
    done = 0
    with (out / "predictions.jsonl").open("w", encoding="utf-8") as predictions:
        for model_id in model_ids:
            predictor = infer.get_predictor(model_id, settings)
            records: list[dict[str, Any]] = []
            started = time.perf_counter()
            for r in rows:
                if ctx.should_stop:
                    return False
                gold = json.loads(r["fields_json"])
                record = _predict_one(predictor, settings, dataset_id, r, template, validator, gold, model_id)
                records.append(record)
                predictions.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                done += 1
                ctx.progress(done=done, total=total, model=model_id)
            summary = _summarise_model(
                settings,
                model_id,
                resolved[model_id].kind,
                records,
                schema_fields,
                field_types,
                time.perf_counter() - started,
            )
            models[model_id] = summary
            ctx.metric(model=model_id, micro_f1=summary["micro_f1"], valid_json=summary["valid_json"])
    return True


def _predict_one(
    predictor: Any,
    settings: Settings,
    dataset_id: str,
    row: sqlite3.Row,
    template: dict[str, Any],
    validator: Any,
    gold: Any,
    model_id: str,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "model": model_id,
        "row_id": row["id"],
        "image": row["image_path"],
        "gold": gold,
    }
    try:
        prediction = predictor.predict(_image_path(settings, dataset_id, row["image_path"]), template)
    except infer.InferenceBusyError:
        raise  # the local model was blocked (training started): fail the eval, do not score zeros
    except Exception as exc:  # a failed call is an invalid prediction, not a failed eval
        record.update(
            pred=None,
            raw="",
            valid=False,
            errors=[f"prediction failed: {_error_label(exc)}"],
            latency_ms=0.0,
            tokens_in=0,
            tokens_out=0,
        )
    else:
        parsed = parse_json_output(prediction.text)
        errors = [] if not parsed.ok else (validator.validate(parsed.fields) if validator else [])
        record.update(
            pred=parsed.fields,
            raw=prediction.text,
            valid=parsed.ok,
            errors=errors if parsed.ok else [parsed.error or "invalid JSON"],
            latency_ms=prediction.latency_ms,
            tokens_in=prediction.tokens_in,
            tokens_out=prediction.tokens_out,
        )
    scores = score_document(gold, record["pred"])
    record["fields"] = {f: s.to_dict() for f, s in scores.items()}
    record["f1"] = micro(scores).f1 if scores else 1.0
    return record


def build_metrics(
    settings: Settings,
    eval_id: str,
    dataset_id: str,
    models: dict[str, dict[str, Any]],
    resolved: Mapping[str, Any],
    schema_fields: list[str],
    field_types: Mapping[str, str],
    limit: int | None,
) -> dict[str, Any]:
    """metrics.json content: per-model metrics, leaderboard, deltas vs base and Claude, gates, provenance."""
    base_id = _reference(models, resolved, "base")
    claude_id = _reference(models, resolved, "claude")
    for model_id, summary in models.items():
        summary["delta_vs_base"] = (
            deltas(summary, models[base_id]) if base_id and base_id != model_id else None
        )
        summary["delta_vs_claude"] = (
            deltas(summary, models[claude_id]) if claude_id and claude_id != model_id else None
        )
    run_ids = [m for m, r in resolved.items() if r.kind == "run"]
    gates: dict[str, Any] | None = None
    if run_ids:
        per_run = {
            run: quality_gates(
                models[run],
                models.get(base_id) if base_id else None,
                schema_fields,
                settings.eval.gates.valid_json_min,
            ).to_dict()
            for run in run_ids
        }
        gates = {
            "gates_passed": all(g["gates_passed"] for g in per_run.values()),
            "reasons": [f"{run}: {reason}" for run, g in per_run.items() for reason in g["reasons"]],
            "runs": per_run,
        }
    leaderboard = sorted(models.values(), key=lambda m: m["micro_f1"], reverse=True)
    conn = registry.connect(settings)
    return {
        "eval_id": eval_id,
        "dataset_id": dataset_id,
        "dataset_hash": registry.dataset_hash(dataset_id, conn),
        "seed": settings.seed,
        "prompt_version": PROMPT_VERSION,
        "split": "test",
        "limit": limit,
        "created_at": conn.execute("SELECT created_at FROM evals WHERE id = ?", (eval_id,)).fetchone()[0],
        "finished_at": _now_iso(),
        "schema_fields": schema_fields,
        "field_types": dict(field_types),
        "base_model": base_id,
        "claude_model": claude_id,
        "models": models,
        "leaderboard": [
            {
                k: m[k]
                for k in (
                    "model",
                    "micro_f1",
                    "valid_json",
                    "latency_ms",
                    "latency_p95_ms",
                    "throughput_per_min",
                    "cost_per_1k",
                    "docs",
                )
            }
            for m in leaderboard
        ],
        "gates": gates,
        "gates_passed": None if gates is None else gates["gates_passed"],
    }


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def leaderboard_table(metrics: Mapping[str, Any]) -> list[str]:
    """Markdown table rows of the leaderboard (also printed by the CLI)."""
    lines = [
        "| Model | Micro-F1 | Valid JSON | Latency mean (ms) | Latency P95 (ms) | Docs/min | $ / 1k docs |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for m in metrics["leaderboard"]:
        lines.append(
            f"| {m['model']} | {m['micro_f1']:.3f} | {_pct(m['valid_json'])} | {m['latency_ms']:.0f} | "
            f"{m['latency_p95_ms']:.0f} | {m['throughput_per_min']:.1f} | {m['cost_per_1k']:.2f} |"
        )
    return lines


def render_report(metrics: Mapping[str, Any]) -> str:
    """report.md: leaderboard, per-field table for every schema field, by type, deltas and gates."""
    models = metrics["models"]
    ids = list(models)
    lines = [
        f"# Evaluation {metrics['eval_id']}",
        "",
        f"- Dataset: `{metrics['dataset_id']}` (hash `{metrics['dataset_hash'][:12]}`), split: test, "
        f"documents: {next(iter(models.values()))['docs'] if models else 0}",
        f"- Seed: {metrics['seed']} · Prompt: {metrics['prompt_version']} · "
        f"Finished: {metrics['finished_at']}",
        "",
        "## Leaderboard",
        "",
        *leaderboard_table(metrics),
        "",
        "## Per-field F1",
        "",
        "| Field | Type | " + " | ".join(ids) + " |",
        "|---|---|" + "---:|" * len(ids),
    ]
    fields = list(
        dict.fromkeys([*metrics["schema_fields"], *(f for m in models.values() for f in m["per_field"])])
    )
    for field in fields:
        cells = []
        for model_id in ids:
            s = models[model_id]["per_field"].get(field)
            cells.append(f"{s['f1']:.3f} ({s['tp']}/{s['pred']}/{s['gold']})" if s else "—")
        lines.append(
            f"| {field} | {metrics['field_types'].get(field, OTHER_TYPE)} | " + " | ".join(cells) + " |"
        )
    lines += [
        "",
        "Cells: F1 (TP/predicted/gold).",
        "",
        "## By type",
        "",
        "| Type | " + " | ".join(ids) + " |",
        "|---|" + "---:|" * len(ids),
    ]
    types = list(dict.fromkeys(t for m in models.values() for t in m["by_type"]))
    for kind in types:
        cells = [
            f"{models[m]['by_type'][kind]['f1']:.3f}" if kind in models[m]["by_type"] else "—" for m in ids
        ]
        lines.append(f"| {kind} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Deltas",
        "",
        "| Model | vs | Δ micro-F1 | Δ latency (ms) | Δ $ / 1k |",
        "|---|---|---:|---:|---:|",
    ]
    for model_id, m in models.items():
        for label, key in (("base", "delta_vs_base"), ("Claude", "delta_vs_claude")):
            d = m.get(key)
            if d:
                lines.append(
                    f"| {model_id} | {label} | {d['micro_f1']:+.3f} | {d['latency_ms']:+.0f} | "
                    f"{d['cost_per_1k']:+.2f} |"
                )
    lines += ["", "## Quality gates", ""]
    gates = metrics.get("gates")
    if gates is None:
        lines.append("No trained run in this eval, so the gates were not evaluated.")
    else:
        lines.append(f"**{'PASSED' if gates['gates_passed'] else 'FAILED'}**")
        lines.append("")
        for run, result in gates["runs"].items():
            for check in result["checks"]:
                mark = "pass" if check["passed"] else "FAIL"
                lines.append(f"- {run} · {check['name']}: {mark} — {check['detail']}")
    return "\n".join(lines) + "\n"


def write_chart(metrics: Mapping[str, Any], path: Path) -> None:
    """chart.png: per-field F1 grouped bars, one colour per model (matplotlib, Agg backend)."""
    import matplotlib  # noqa: PLC0415 - heavy, only needed when a report is written

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: PLC0415

    models = metrics["models"]
    fields = metrics["schema_fields"] or sorted({f for m in models.values() for f in m["per_field"]})
    width = 0.8 / max(1, len(models))
    fig, ax = plt.subplots(figsize=(max(6.0, 1.1 * len(fields) + 2), 4.2), dpi=110)
    for i, (model_id, m) in enumerate(models.items()):
        values = [m["per_field"].get(f, {}).get("f1", 0.0) for f in fields]
        ax.bar([x + i * width - 0.4 + width / 2 for x in range(len(fields))], values, width, label=model_id)
    ax.set_xticks(range(len(fields)))
    ax.set_xticklabels(fields, rotation=30, ha="right")
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("F1")
    ax.set_title("Per-field F1")
    ax.grid(axis="y", alpha=0.3)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def read_predictions(settings: Settings, eval_id: str) -> list[dict[str, Any]]:
    """Records of predictions.jsonl (empty while the eval has not written any)."""
    path = report_dir(settings, eval_id) / "predictions.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def samples(
    settings: Settings, eval_id: str, sort: str = "worst", limit: int = 5, model: str | None = None
) -> list[dict[str, Any]]:
    """Per-document predictions sorted by document F1 (worst first by default), optionally for one model."""
    records = [r for r in read_predictions(settings, eval_id) if model is None or r["model"] == model]
    records.sort(key=lambda r: (r["f1"], r["row_id"]), reverse=(sort == "best"))
    return records[: max(0, limit)]
