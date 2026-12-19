from __future__ import annotations

import io
from pathlib import Path

import pytest
from eval_fixtures import add_finished_run, make_dataset
from test_samples import write_tiny_cord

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


# ---- T-23: smoke, and the T-17 QA nits ----


def test_cli_rejects_limit_zero(settings: Settings, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    make_dataset(settings, tmp_path)
    with pytest.raises(SystemExit) as exc:
        cli.main(["eval", "--dataset", "receipts", "--models", "base", "--limit", "0"])
    assert exc.value.code == 2 and "must be 1 or more" in capsys.readouterr().err


def test_cli_unknown_model_says_unknown_model_id(settings: Settings, tmp_path: Path) -> None:
    make_dataset(settings, tmp_path)
    code, out = run_cli("eval", "--dataset", "receipts", "--models", "base,gpt-9")
    assert code == 2 and "Unknown model id 'gpt-9'" in out


def test_cli_smoke_mock_prints_leaderboard(settings: Settings, tmp_path: Path) -> None:
    write_tiny_cord(tmp_path / "cord" / "data", {"train": 8, "validation": 3, "test": 4})
    settings.paths.cord_local = tmp_path / "cord" / "data"
    settings.mock.steps = 6
    settings.mock.step_delay_ms = 0
    code, out = run_cli("smoke", "--docs", "3")
    assert code == 0, out
    assert "mock models" in out and "run " in out and " done" in out
    assert "| Model | Micro-F1 |" in out
    for model in ("| base |", "| claude |", "| run:"):
        assert model in out
    assert "Quality gates:" in out and "report.md" in out
    run = registry.connect(settings).execute("SELECT status, config_json FROM runs").fetchone()
    assert run["status"] == "done" and '"epochs": 1' in run["config_json"]


def test_cli_smoke_without_cord_fails_cleanly(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import huggingface_hub

    settings.paths.cord_local = tmp_path / "missing"

    def offline(**_: object) -> str:
        raise OSError("offline")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", offline)
    code, out = run_cli("smoke")
    assert code == 2 and "CORD-v2" in out
