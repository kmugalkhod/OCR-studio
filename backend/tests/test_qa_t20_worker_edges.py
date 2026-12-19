"""QA (T-20): worker edge cases a user would hit outside the mock path."""

from __future__ import annotations

import importlib.util
import json
import platform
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
    # Lead decision (T-21): on Apple Silicon a missing mlx is an install problem, elsewhere a hardware one.
    on_apple_silicon = platform.system() == "Darwin" and platform.machine() == "arm64"
    expected = "mlx_missing" if on_apple_silicon else "not_apple_silicon"
    assert last["error_kind"] == expected and "mlx-vlm" in last["hint"]
    if on_apple_silicon:
        assert "pip install -r backend/requirements-mlx.txt" in last["hint"]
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
