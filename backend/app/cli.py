"""Command line (FR-38).

- `python -m app.cli eval --dataset <name|id> --models base,claude,<run> [--limit N]` runs the same eval job
  as the API (in this process) and prints the leaderboard and the report folder.
- `python -m app.cli smoke [--docs 20]` loads CORD, trains a 1-epoch run, then evaluates base, Claude
  and the run on 20 test documents. With MOCK_MODELS=1 every model is a deterministic fake.

Exit codes: 0 done, 1 failed, 2 refused or bad arguments.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TextIO

from app.core import evaluate, hardware, infer, registry
from app.core.baseline import claude_status
from app.core.config import Settings, get_settings, mock_mode
from app.core.evaluate import EvalNotFoundError, EvalRefusedError
from app.core.jobs import Job, JobManager


def find_dataset(settings: Settings, ref: str) -> str | None:
    """Dataset id from an id, a name (case-insensitive) or a source such as `cord`."""
    conn = registry.connect(settings)
    for sql in (
        "SELECT id FROM datasets WHERE id = ?",
        "SELECT id FROM datasets WHERE lower(name) = lower(?) ORDER BY created_at DESC",
        "SELECT id FROM datasets WHERE lower(source) = lower(?) ORDER BY created_at DESC",
    ):
        row = conn.execute(sql, (ref,)).fetchone()
        if row:
            return row["id"]
    return None


def model_ids(settings: Settings, raw: str) -> list[str]:
    """Split `--models`. A bare id of an existing run means `run:<id>`; anything else stays as typed, so an
    unknown id is reported as "Unknown model id"."""
    conn = registry.connect(settings)
    ids = []
    for item in (m.strip() for m in raw.split(",")):
        if not item:
            continue
        try:
            infer.resolve_model(item, settings)
            ids.append(item)
        except infer.UnknownModelError:
            is_run = conn.execute("SELECT 1 FROM runs WHERE id = ?", (item,)).fetchone() is not None
            ids.append(f"run:{item}" if is_run else item)
    return ids


def positive_int(value: str) -> int:
    """argparse type: an integer of at least 1 (the API rejects 0 too)."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from None
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def _wait(job: Job) -> None:
    while job.thread is not None and job.thread.is_alive():
        job.thread.join(0.5)


def print_results(settings: Settings, eval_id: str, out: TextIO) -> None:
    """Leaderboard, gates and report path of a finished eval."""
    folder = evaluate.report_dir(settings, eval_id)
    metrics = json.loads((folder / "metrics.json").read_text(encoding="utf-8"))
    out.write("\n".join(evaluate.leaderboard_table(metrics)) + "\n")
    if metrics.get("gates") is not None:
        out.write(f"\nQuality gates: {'passed' if metrics['gates_passed'] else 'FAILED'}\n")
        for reason in metrics["gates"]["reasons"]:
            out.write(f"  - {reason}\n")
    out.write(f"\nReport: {folder / 'report.md'}\n")


def cmd_eval(args: argparse.Namespace, out: TextIO) -> int:
    """Run an eval to completion and print the leaderboard."""
    settings = get_settings()
    dataset_id = find_dataset(settings, args.dataset)
    if dataset_id is None:
        out.write(f"error: no dataset matches {args.dataset!r}\n")
        return 2
    manager = JobManager(settings)
    try:
        eval_id, job = evaluate.create_eval(
            settings, manager, dataset_id, model_ids(settings, args.models), args.limit
        )
    except EvalRefusedError as exc:
        out.write(f"refused: {exc}\n")
        return 2
    except (EvalNotFoundError, ValueError) as exc:
        out.write(f"error: {exc}\n")
        return 2
    out.write(f"eval {eval_id} on dataset {dataset_id}: running...\n")
    out.flush()
    _wait(job)
    if job.status != "done":
        out.write(f"eval {eval_id} {job.status}: {job.error or ''}\n")
        return 1
    print_results(settings, eval_id, out)
    return 0


def _start_smoke_run(settings: Settings, manager: JobManager, dataset_id: str) -> Job:
    """Queue a 1-epoch run with the tier's defaults (same config shape as POST /api/runs)."""
    hw = hardware.get_hardware()
    tier = hardware.selected_tier(settings, hw)
    hyperparams = {
        k: getattr(tier, k)
        for k in ("epochs", "lr", "lora_r", "lora_alpha", "batch_size", "grad_accum", "max_pixels")
    }
    hyperparams["epochs"] = 1
    config = {"hyperparams": hyperparams, "tier": tier.model_dump(), "method": tier.method, "smoke": True}
    run_id = uuid.uuid4().hex[:12]
    registry.connect(settings).execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, config_json, created_at)"
        " VALUES (?, ?, ?, 'queued', ?, ?)",
        (
            run_id,
            dataset_id,
            tier.base_model,
            json.dumps(config),
            datetime.now(UTC).isoformat(timespec="seconds"),
        ),
    )
    return manager.submit_training(run_id)


def cmd_smoke(args: argparse.Namespace, out: TextIO) -> int:
    """CORD smoke test: import, 1-epoch run, eval of base + Claude + the run on N test documents."""
    from app.core import samples  # noqa: PLC0415 - pulls in pyarrow only for this command

    settings = get_settings()
    mock = mock_mode()
    out.write(
        f"OCR Studio smoke test ({'mock models' if mock else 'real models'}), {args.docs} test documents\n"
    )
    try:
        cord = samples.import_cord(settings, limit=args.docs * 10)
    except samples.SampleError as exc:
        out.write(f"error: {exc}\n")
        return 2
    dataset_id = cord.dataset_id
    out.write(f"dataset {dataset_id} ({'imported' if cord.created else 'already loaded'})\n")
    manager = JobManager(settings)

    models = ["base"]
    available, reason = claude_status(settings)
    if available:
        models.append("claude")
    else:
        out.write(f"skipping Claude: {reason}\n")

    block = hardware.training_block_reason(hardware.get_hardware())
    if block and not mock:
        out.write(f"skipping training: {block}\n")
    else:
        out.write("training a 1-epoch run...\n")
        out.flush()
        run_job = _start_smoke_run(settings, manager, dataset_id)
        _wait(run_job)
        if run_job.status != "done":
            out.write(f"training {run_job.status}: {run_job.error or ''}\n")
            return 1
        models.append(f"run:{run_job.ref_id}")
        out.write(f"run {run_job.ref_id} done\n")

    try:
        eval_id, job = evaluate.create_eval(settings, manager, dataset_id, models, args.docs)
    except EvalRefusedError as exc:
        out.write(f"refused: {exc}\n")
        return 2
    out.write(f"evaluating {', '.join(models)}...\n")
    out.flush()
    _wait(job)
    if job.status != "done":
        out.write(f"eval {eval_id} {job.status}: {job.error or ''}\n")
        return 1
    print_results(settings, eval_id, out)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Argument parser with the `eval` and `smoke` subcommands."""
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="OCR Studio command line")
    sub = parser.add_subparsers(dest="command", required=True)
    ev = sub.add_parser("eval", help="evaluate models on a dataset's test split")
    ev.add_argument("--dataset", required=True, help="dataset id, name, or source (e.g. cord)")
    ev.add_argument("--models", required=True, help="comma-separated: base, claude, a catalogue id, a run id")
    ev.add_argument("--limit", type=positive_int, default=None, help="evaluate at most N test documents")
    ev.set_defaults(func=cmd_eval)
    sm = sub.add_parser("smoke", help="CORD smoke test: 1-epoch run, then eval of base, Claude and the run")
    sm.add_argument(
        "--docs", type=positive_int, default=20, help="number of CORD test documents (default 20)"
    )
    sm.set_defaults(func=cmd_smoke)
    return parser


def main(argv: Sequence[str] | None = None, out: TextIO = sys.stdout) -> int:
    """Entry point. Returns the exit code."""
    args = build_parser().parse_args(argv)
    try:
        return args.func(args, out)
    finally:
        registry.close_thread_connections()


if __name__ == "__main__":
    sys.exit(main())
