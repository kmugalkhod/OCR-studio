"""Command line: `python -m app.cli eval --dataset <name|id> --models base,claude,<run> [--limit N]` (FR-38).

Runs the same eval job as the API (in this process), prints the leaderboard and the report folder.
Exit codes: 0 done, 1 failed, 2 refused or bad arguments.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from typing import TextIO

from app.core import evaluate, infer, registry
from app.core.config import Settings, get_settings
from app.core.evaluate import EvalNotFoundError, EvalRefusedError
from app.core.jobs import JobManager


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
    """Split `--models`; a bare run id is accepted for `run:<id>`."""
    ids = []
    for item in (m.strip() for m in raw.split(",")):
        if not item:
            continue
        try:
            infer.resolve_model(item, settings)
            ids.append(item)
        except infer.UnknownModelError:
            ids.append(item if item.startswith("run:") else f"run:{item}")
    return ids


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
    while job.thread is not None and job.thread.is_alive():
        job.thread.join(0.5)
    if job.status != "done":
        out.write(f"eval {eval_id} {job.status}: {job.error or ''}\n")
        return 1
    folder = evaluate.report_dir(settings, eval_id)
    metrics = json.loads((folder / "metrics.json").read_text(encoding="utf-8"))
    out.write("\n".join(evaluate.leaderboard_table(metrics)) + "\n")
    if metrics.get("gates") is not None:
        out.write(f"\nQuality gates: {'passed' if metrics['gates_passed'] else 'FAILED'}\n")
        for reason in metrics["gates"]["reasons"]:
            out.write(f"  - {reason}\n")
    out.write(f"\nReport: {folder / 'report.md'}\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Argument parser with the `eval` subcommand."""
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="OCR Studio command line")
    sub = parser.add_subparsers(dest="command", required=True)
    ev = sub.add_parser("eval", help="evaluate models on a dataset's test split")
    ev.add_argument("--dataset", required=True, help="dataset id, name, or source (e.g. cord)")
    ev.add_argument("--models", required=True, help="comma-separated: base, claude, a catalogue id, a run id")
    ev.add_argument("--limit", type=int, default=None, help="evaluate at most N test documents")
    ev.set_defaults(func=cmd_eval)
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
