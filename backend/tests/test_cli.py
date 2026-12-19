from __future__ import annotations

import io
from pathlib import Path

from eval_fixtures import add_finished_run, make_dataset

from app import cli
from app.core import registry
from app.core.config import Settings


def run_cli(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    code = cli.main(list(argv), out=out)
    return code, out.getvalue()


def test_cli_eval_prints_leaderboard(settings: Settings, tmp_path: Path) -> None:
    make_dataset(settings, tmp_path, name="CORD-v2 sample")
    code, out = run_cli("eval", "--dataset", "cord-v2 SAMPLE", "--models", "base,claude", "--limit", "3")
    assert code == 0, out
    assert "| Model | Micro-F1 | Valid JSON |" in out
    assert "| base |" in out and "| claude |" in out
    assert "report.md" in out


def test_cli_accepts_source_and_bare_run_id(settings: Settings, tmp_path: Path) -> None:
    dataset_id = make_dataset(settings, tmp_path)
    registry.connect(settings).execute("UPDATE datasets SET source = 'cord' WHERE id = ?", (dataset_id,))
    add_finished_run(settings, dataset_id, "r7")
    code, out = run_cli("eval", "--dataset", "cord", "--models", "base,r7")
    assert code == 0, out
    assert "| run:r7 |" in out and "Quality gates:" in out


def test_cli_refuses_and_reports_errors(settings: Settings, tmp_path: Path) -> None:
    dataset_id = make_dataset(settings, tmp_path)
    assert run_cli("eval", "--dataset", "nope", "--models", "base")[0] == 2
    registry.connect(settings).execute(
        "UPDATE rows SET verified = 0 WHERE dataset_id = ? AND split = 'test'", (dataset_id,)
    )
    code, out = run_cli("eval", "--dataset", dataset_id, "--models", "base")
    assert code == 2 and "refused" in out and "6 test row" in out
