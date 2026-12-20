from __future__ import annotations

import io
import json
import os
import signal
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from app import train_worker
from app.core.config import Settings
from app.core.prompting import build_training_example
from app.core.trainer import (
    DownloadError,
    MLXTrainer,
    MockTrainer,
    NotAppleSiliconError,
    get_trainer,
)
from app.train_worker import EXIT_CANCELLED, EXIT_DONE, EXIT_FAILED, classify_error

BACKEND = Path(__file__).resolve().parents[1]
SCHEMA = {"total": "number"}


def make_run(root: Path, mock: dict | None = None, rows: int = 4) -> Path:
    run_dir = root / "runs" / "run1"
    (run_dir / "data").mkdir(parents=True)
    for split, n in (("train", rows), ("val", 2)):
        lines = [
            json.dumps(build_training_example(SCHEMA, f"/img/{split}{i}.png", {"total": i})) for i in range(n)
        ]
        (run_dir / "data" / f"{split}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    config = {
        "base_model": "qwen2-vl-2b-4bit",
        "hf_repo": "mlx-community/Qwen2-VL-2B-Instruct-4bit",
        "hyperparams": {"epochs": 2, "lr": 1e-4, "lora_r": 8, "lora_alpha": 16},
        "seed": 42,
        "dataset_hash": "abc",
        "tier": {"min_gb": 16},
        "mock": {"steps": 20, "step_delay_ms": 0, **(mock or {})},
    }
    (run_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return run_dir


def spawn(run_dir: Path, *extra: str) -> subprocess.Popen:
    env = {**os.environ, "PYTHONPATH": str(BACKEND)}
    return subprocess.Popen(
        [sys.executable, "-m", "app.train_worker", "--run-dir", str(run_dir), *extra],
        cwd=BACKEND,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def parse_lines(stdout: str) -> list[dict]:
    return [json.loads(line) for line in stdout.splitlines() if line.strip()]  # every line must be JSON


def test_mock_worker_subprocess_emits_json_lines_and_writes_files(tmp_path: Path) -> None:
    run_dir = make_run(tmp_path)
    proc = spawn(run_dir, "--mock")
    stdout, stderr = proc.communicate(timeout=60)
    assert proc.returncode == EXIT_DONE, stderr
    events = parse_lines(stdout)

    statuses = [e["status"] for e in events if e["type"] == "status"]
    assert statuses == ["running", "done"]
    assert {e["type"] for e in events} == {"status", "log", "metric", "progress"}

    metrics = [e for e in events if e["type"] == "metric"]
    losses = [e["train_loss"] for e in metrics]
    assert len(losses) == 20 and all(a > b for a, b in zip(losses, losses[1:], strict=False))
    assert all("checkpoint" not in e for e in metrics)  # internal paths stay inside the worker
    assert [e["epoch"] for e in metrics][0] == 1 and metrics[-1]["epoch"] == 2

    progress = [e for e in events if e["type"] == "progress" and e["phase"] == "train"]
    assert progress[-1]["progress"] == 1.0 and progress[-1]["eta_s"] == 0
    assert any(e["type"] == "progress" and e["phase"] == "download" for e in events)

    for name in ("adapters.safetensors", "adapter_config.json", "config.json", "metrics.json", "train.log"):
        assert (run_dir / name).is_file(), name
    assert not (run_dir / "checkpoints").exists()

    saved = json.loads((run_dir / "metrics.json").read_text())
    vals = {e["step"]: e["val_loss"] for e in metrics if "val_loss" in e}
    best_step = min(vals, key=vals.get)
    assert (
        saved["status"] == "done"
        and saved["best_step"] == best_step
        and saved["best_val_loss"] == vals[best_step]
    )
    assert best_step != 20  # the mock overfits slightly at the end, so the best adapter is not the last one
    assert len(saved["history"]) == 20
    assert events[-1] == {
        "type": "status",
        "status": "done",
        "best_val_loss": vals[best_step],
        "best_step": best_step,
    }

    adapter = (run_dir / "adapters.safetensors").read_bytes()
    header_len = struct.unpack("<Q", adapter[:8])[0]
    header = json.loads(adapter[8 : 8 + header_len])
    assert header["__metadata__"]["step"] == str(best_step)
    assert json.loads((run_dir / "adapter_config.json").read_text())["step"] == best_step

    config = json.loads((run_dir / "config.json").read_text())
    assert config["trainer"] == "mock" and config["seed"] == 42 and config["dataset_hash"] == "abc"
    log_lines = (run_dir / "train.log").read_text().splitlines()
    assert len(log_lines) == len(events)


@pytest.mark.parametrize(
    ("fail", "kind"),
    [
        ("oom", "oom"),
        ("download", "download"),
        ("not_apple_silicon", "not_apple_silicon"),
        ("error", "error"),
    ],
)
def test_mock_worker_classifies_errors(tmp_path: Path, fail: str, kind: str) -> None:
    run_dir = make_run(tmp_path, {"fail": fail})
    proc = spawn(run_dir, "--mock")
    stdout, stderr = proc.communicate(timeout=60)
    assert proc.returncode == EXIT_FAILED
    last = parse_lines(stdout)[-1]
    assert last["type"] == "status" and last["status"] == "failed"
    assert last["error_kind"] == kind and last["error"] and last["hint"]
    saved = json.loads((run_dir / "metrics.json").read_text())
    assert saved["status"] == "failed" and saved["error"]["error_kind"] == kind
    assert "Traceback" not in stdout


def test_sigterm_cancels_and_flushes(tmp_path: Path) -> None:
    run_dir = make_run(tmp_path, {"steps": 200, "step_delay_ms": 20})
    proc = spawn(run_dir, "--mock")
    assert proc.stdout is not None
    for line in proc.stdout:
        if json.loads(line)["type"] == "metric":
            break
    proc.send_signal(signal.SIGTERM)
    rest, _ = proc.communicate(timeout=30)
    assert proc.returncode == EXIT_CANCELLED
    assert parse_lines(rest)[-1] == {"type": "status", "status": "cancelled"}
    assert json.loads((run_dir / "metrics.json").read_text())["status"] == "cancelled"


def test_missing_config_fails_cleanly(tmp_path: Path) -> None:
    out = io.StringIO()
    assert train_worker.main(["--run-dir", str(tmp_path), "--mock"], out=out) == EXIT_FAILED
    assert json.loads(out.getvalue())["status"] == "failed"


def test_missing_training_data_fails(tmp_path: Path) -> None:
    run_dir = make_run(tmp_path)
    (run_dir / "data" / "train.jsonl").write_text("")
    out = io.StringIO()
    assert train_worker.main(["--run-dir", str(run_dir), "--mock"], out=out) == EXIT_FAILED
    assert parse_lines(out.getvalue())[-1]["error_kind"] == "error"


def test_in_process_mock_run_never_imports_mlx(tmp_path: Path, settings: Settings) -> None:
    run_dir = make_run(tmp_path, {"steps": 5})
    out = io.StringIO()
    assert train_worker.main(["--run-dir", str(run_dir), "--mock"], out=out) == EXIT_DONE
    assert not any(name == "mlx" or name.startswith(("mlx.", "mlx_vlm")) for name in sys.modules)


class HubError(Exception):
    pass


HubError.__name__ = "RepositoryNotFoundError"


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (MemoryError(), "oom"),
        (RuntimeError("[metal::malloc] Attempting to allocate 9 GB"), "oom"),
        (RuntimeError("Insufficient Memory (00000008:kIOGPUCommandBufferCallbackErrorOutOfMemory)"), "oom"),
        (NotAppleSiliconError("no"), "not_apple_silicon"),
        (DownloadError("offline"), "download"),
        (HubError("404 repo"), "download"),
        (ValueError("bad shape"), "error"),
        (ModuleNotFoundError("No module named 'yaml'", name="yaml"), "error"),
        # mlx-vlm is installed but its API moved: a code/version problem, not "not installed".
        (
            ImportError(
                "cannot import name 'get_peft_model' from 'mlx_vlm.trainer.utils'",
                name="mlx_vlm.trainer.utils",
            ),
            "error",
        ),
    ],
)
def test_classify_error(exc: BaseException, kind: str) -> None:
    result = classify_error(exc)
    assert result["error_kind"] == kind and result["hint"] and result["error"]


@pytest.mark.parametrize(
    ("system", "machine", "kind"),
    [
        ("Darwin", "arm64", "mlx_missing"),
        ("Darwin", "x86_64", "not_apple_silicon"),
        ("Linux", "x86_64", "not_apple_silicon"),
    ],
)
def test_missing_mlx_module_is_classified_by_platform(
    monkeypatch: pytest.MonkeyPatch, system: str, machine: str, kind: str
) -> None:
    monkeypatch.setattr(train_worker.platform, "system", lambda: system)
    monkeypatch.setattr(train_worker.platform, "machine", lambda: machine)
    for missing in ("mlx", "mlx_vlm", "mlx.core"):
        result = classify_error(ModuleNotFoundError(f"No module named '{missing}'", name=missing))
        assert result["error_kind"] == kind
    if kind == "mlx_missing":
        assert "pip install -r backend/requirements-mlx.txt" in result["hint"]


def test_get_trainer() -> None:
    assert isinstance(get_trainer("mlx", mock=True), MockTrainer)
    assert isinstance(get_trainer("mlx", mock=False), MLXTrainer)  # constructing it imports nothing
    with pytest.raises(ValueError):
        get_trainer("cuda", mock=False)
    assert not any(name == "mlx" or name.startswith(("mlx.", "mlx_vlm")) for name in sys.modules)
