"""QA (T-20): worker edge cases a user would hit outside the mock path."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from test_trainer import make_run, parse_lines, spawn


@pytest.mark.skipif(importlib.util.find_spec("mlx") is not None, reason="mlx installed")
def test_real_path_without_mlx_fails_with_classified_json(tmp_path: Path) -> None:
    run_dir = make_run(tmp_path)
    proc = spawn(run_dir)
    out, _ = proc.communicate(timeout=60)
    events = parse_lines(out)  # every stdout line is JSON
    last = events[-1]
    assert proc.returncode != 0
    assert last["type"] == "status" and last["status"] == "failed"
    assert last["error_kind"] == "not_apple_silicon" and "mlx-vlm" in last["hint"]
    assert "Traceback" not in out


def test_repeat_run_in_same_dir_rewrites_outputs(tmp_path: Path) -> None:
    run_dir = make_run(tmp_path)
    for _ in range(2):
        proc = spawn(run_dir, "--mock")
        out, _ = proc.communicate(timeout=60)
        assert proc.returncode == 0
        assert parse_lines(out)[-1]["status"] == "done"
    metrics = json.loads((run_dir / "metrics.json").read_text())
    assert metrics["status"] == "done"
    assert (run_dir / "adapters.safetensors").stat().st_size > 0
