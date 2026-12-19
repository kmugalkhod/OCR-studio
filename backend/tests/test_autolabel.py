from __future__ import annotations

import json
import logging
import threading
import uuid
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest
from fixtures.zipfactory import cord_fields, labels_jsonl, make_zip, png_bytes

from app.core import autolabel, data, registry
from app.core.baseline import ClaudeClient, cost_usd
from app.core.config import Settings
from app.core.infer import Prediction
from app.core.jobs import JobManager
from app.core.schema import DEFAULT_CORD_SCHEMA

VALID = {"menu": [], "subtotal": None, "tax": None, "total": "1"}


def make_dataset(settings: Settings, tmp_path: Path, unlabeled: int = 6, labeled: int = 2) -> str:
    """A dataset with `unlabeled` image-only rows and `labeled` human (import) rows."""
    files: dict[str, bytes | str] = {}
    for i in range(unlabeled + labeled):
        files[f"images/img_{i:02d}.png"] = png_bytes((i * 9 % 255, 1, 2), (4, 4))
    files["labels.jsonl"] = labels_jsonl(
        [
            {"image": f"img_{unlabeled + i:02d}.png", "fields": cord_fields(f"{i + 1},000")}
            for i in range(labeled)
        ]
    )
    z = tmp_path / f"d{unlabeled}_{labeled}.zip"
    make_zip(files, z)
    return data.import_zip(settings, z, "ds", DEFAULT_CORD_SCHEMA).dataset_id


def rows_of(settings: Settings, dataset_id: str) -> list[dict]:
    conn = registry.connect(settings)
    return [
        dict(r)
        for r in conn.execute("SELECT * FROM rows WHERE dataset_id = ? ORDER BY image_path", (dataset_id,))
    ]


class FakeClient:
    """Scriptable Claude stand-in: `answers(image_name, temperature, call_no)` returns the reply text."""

    model = "claude-test"

    def __init__(self, answers=None, gate: threading.Event | None = None) -> None:  # noqa: ANN001
        self.answers = answers or (lambda name, t, n: json.dumps(VALID))
        self.gate = gate
        self.calls: Counter[tuple[str, float]] = Counter()
        self.started = threading.Event()
        self._lock = threading.Lock()

    def label(self, image_path: Path, schema: dict, *, temperature: float = 0.0) -> Prediction:
        name = Path(image_path).name
        with self._lock:
            self.calls[(name, temperature)] += 1
            n = self.calls[(name, temperature)]
        self.started.set()
        if self.gate is not None:
            assert self.gate.wait(5)
        return Prediction(self.answers(name, temperature, n), "claude", 10.0, 1000, 100)

    def suggest_schema(self, image_paths: list[Path]) -> Prediction:
        return Prediction(json.dumps({"total": "number"}), "claude", 10.0, 500, 20)


@pytest.fixture
def manager(settings: Settings) -> JobManager:
    m = JobManager(settings)
    autolabel.register(m)
    yield m
    m.shutdown()


def use_client(monkeypatch: pytest.MonkeyPatch, client: object) -> None:
    monkeypatch.setattr(autolabel, "get_client", lambda settings: client)


def run_to_end(manager: JobManager, job_id: str):  # noqa: ANN201
    job = manager.wait(job_id, timeout=20)
    assert job.status in ("done", "paused", "cancelled", "failed"), job.status
    return job


# ---- estimate ----


def test_estimate_uses_config_prices_times_two_and_ignores_labelled_rows(
    settings: Settings, tmp_path: Path
) -> None:
    ds = make_dataset(settings, tmp_path, unlabeled=6, labeled=2)
    est = autolabel.estimate(settings, ds)
    p = settings.prices
    assert est["docs"] == 6 and est["scope"] == "unlabeled" and est["passes"] == 2
    assert est["est_input_tokens"] == 6 * p.est_tokens_per_image_in * 2
    assert est["est_output_tokens"] == 6 * p.est_tokens_per_image_out * 2
    assert est["est_cost_usd"] == pytest.approx(cost_usd(p, 6 * 1600 * 2, 6 * 400 * 2), abs=1e-4)
    expected_minutes = 6 * 2 * settings.autolabel.est_seconds_per_call / settings.autolabel.concurrency / 60
    assert est["est_minutes"] == pytest.approx(round(expected_minutes, 1))
    assert autolabel.estimate(settings, ds, scope="all")["docs"] == 8
    assert autolabel.estimate(settings, ds, limit=3)["docs"] == 3


def test_estimate_skips_rows_already_labelled_by_claude(
    settings: Settings, tmp_path: Path, manager: JobManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = make_dataset(settings, tmp_path, unlabeled=4, labeled=0)
    use_client(monkeypatch, FakeClient())
    run_to_end(manager, autolabel.start_job(manager, settings, ds, limit=3).id)
    assert autolabel.estimate(settings, ds)["docs"] == 1


def test_unknown_dataset(settings: Settings) -> None:
    with pytest.raises(autolabel.AutolabelError) as info:
        autolabel.estimate(settings, "nope")
    assert info.value.status_code == 404


# ---- the job ----


def test_job_labels_unlabeled_rows_as_claude_unverified(
    settings: Settings, tmp_path: Path, manager: JobManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = make_dataset(settings, tmp_path, unlabeled=6, labeled=2)
    client = FakeClient()
    use_client(monkeypatch, client)
    job = run_to_end(manager, autolabel.start_job(manager, settings, ds).id)
    assert job.status == "done"
    assert job.progress["done"] == 6 and job.progress["total"] == 6
    expected_cost = cost_usd(settings.prices, 2000, 200)
    assert job.progress["cost_usd"] == pytest.approx(6 * expected_cost)

    rows = rows_of(settings, ds)
    claude = [r for r in rows if r["source"] == "claude"]
    assert len(claude) == 6
    for r in claude:
        assert r["status"] == "labeled" and r["verified"] == 0 and r["model"] == "claude-test"
        assert json.loads(r["fields_json"]) == VALID == json.loads(r["claude_fields_json"])
        assert r["tokens"] == 2200 and r["cost"] == pytest.approx(expected_cost)
        assert json.loads(r["low_confidence_json"]) == []
    assert all(n == 1 for n in client.calls.values()) and len(client.calls) == 12  # 6 rows x 2 passes

    costs = [e["cost_usd"] for e in job.log.since(0) if e["type"] == "progress" and "row_id" in e]
    assert len(costs) == 6 and costs == sorted(costs)
    conn = registry.connect(settings)
    stored = conn.execute("SELECT hash FROM datasets WHERE id = ?", (ds,)).fetchone()[0]
    assert stored == registry.dataset_hash(ds, conn)


def test_job_flags_fields_that_differ_between_passes(
    settings: Settings, tmp_path: Path, manager: JobManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = make_dataset(settings, tmp_path, unlabeled=2, labeled=0)

    def answers(name: str, t: float, n: int) -> str:
        first = {"menu": [{"name": "tea ", "count": 1, "price": "8,000"}], "subtotal": None, "tax": None}
        second = {"menu": [{"name": "TEA", "count": "1", "price": "9,000"}], "subtotal": None, "tax": None}
        return json.dumps({**(first if t == 0 else second), "total": "Rp 1,000" if t == 0 else "1000"})

    use_client(monkeypatch, FakeClient(answers))
    run_to_end(manager, autolabel.start_job(manager, settings, ds).id)
    for r in rows_of(settings, ds):
        # name/count/total differ only in case, spacing, type or currency, so they are not flagged
        assert json.loads(r["low_confidence_json"]) == ["menu[0].price"]
        assert json.loads(r["fields_json"])["menu"][0]["price"] == "8,000"  # the temperature-0 answer is kept


def test_disagreements_counts_missing_items() -> None:
    first = {"menu": [{"name": "A"}, {"name": "B"}], "total": "1"}
    second = {"menu": [{"name": "a"}], "total": "1.00"}
    assert autolabel.disagreements(first, second) == ["menu[1].name"]


def test_repair_retry_then_invalid_rows_are_saved_flagged(
    settings: Settings, tmp_path: Path, manager: JobManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = make_dataset(settings, tmp_path, unlabeled=2, labeled=0)

    def answers(name: str, t: float, n: int) -> str:
        if name == "img_00.png":  # garbage once, then a valid answer: the repair retry fixes it
            return "sorry, I cannot" if n == 1 else json.dumps(VALID)
        return json.dumps({"total": "abc"})  # parses, but never matches the schema

    client = FakeClient(answers)
    use_client(monkeypatch, client)
    run_to_end(manager, autolabel.start_job(manager, settings, ds).id)
    rows = {Path(r["image_path"]).name: r for r in rows_of(settings, ds)}
    assert rows["img_00.png"]["status"] == "labeled"
    assert client.calls[("img_00.png", 0.0)] == 2
    assert rows["img_01.png"]["status"] == "invalid" and "missing field 'menu'" in rows["img_01.png"]["error"]
    assert client.calls[("img_01.png", 0.0)] == 2  # exactly one repair retry


def test_row_is_skipped_after_three_failures(
    settings: Settings, tmp_path: Path, manager: JobManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = make_dataset(settings, tmp_path, unlabeled=3, labeled=0)

    def answers(name: str, t: float, n: int) -> str:
        if name == "img_01.png":
            raise RuntimeError("boom")
        return json.dumps(VALID)

    client = FakeClient(answers)
    use_client(monkeypatch, client)
    job = run_to_end(manager, autolabel.start_job(manager, settings, ds).id)
    assert job.status == "done"
    assert client.calls[("img_01.png", 0.0)] == 3
    skipped_row = next(r for r in rows_of(settings, ds) if r["image_path"].endswith("img_01.png"))
    assert skipped_row["claude_fields_json"] is None and skipped_row["source"] is None
    assert job.progress["skipped"] == [skipped_row["id"]] and job.progress["done"] == 2
    assert any("Skipped img_01.png" in e.get("message", "") for e in job.log.since(0))


def test_pause_then_resume_never_relabels_finished_rows(
    settings: Settings, tmp_path: Path, manager: JobManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.autolabel.concurrency = 1
    ds = make_dataset(settings, tmp_path, unlabeled=5, labeled=0)
    gate = threading.Event()
    client = FakeClient(gate=gate)
    use_client(monkeypatch, client)
    job = autolabel.start_job(manager, settings, ds)
    assert client.started.wait(5)
    manager.pause(job.id)
    gate.set()  # the in-flight row finishes, then the job pauses
    job = run_to_end(manager, job.id)
    assert job.status == "paused"
    labelled_before = {r["id"] for r in rows_of(settings, ds) if r["claude_fields_json"]}
    assert 1 <= len(labelled_before) < 5

    manager.resume(job.id)
    job = run_to_end(manager, job.id)
    assert job.status == "done" and job.progress["done"] == 5 and job.progress["total"] == 5
    assert all(r["claude_fields_json"] for r in rows_of(settings, ds))
    assert set(client.calls.values()) == {1}  # every (image, temperature) pair called exactly once


def test_restart_resumes_the_job(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ds = make_dataset(settings, tmp_path, unlabeled=4, labeled=0)
    client = FakeClient()
    use_client(monkeypatch, client)
    # A job that was running when the server died, with one row already done.
    first = rows_of(settings, ds)[0]
    conn = registry.connect(settings)
    conn.execute(
        "UPDATE rows SET fields_json = ?, claude_fields_json = ?, source = 'claude' WHERE id = ?",
        (json.dumps(VALID), json.dumps(VALID), first["id"]),
    )
    conn.execute(
        "INSERT INTO jobs (id, kind, ref_id, status, progress_json, created_at)"
        " VALUES ('job1', 'autolabel', ?, 'running', ?, '2026-12-19')",
        (ds, json.dumps({"scope": "unlabeled", "limit": None, "done": 1, "total": 4, "cost_usd": 0.01})),
    )
    manager = JobManager(settings)
    autolabel.register(manager)
    assert manager.recover()["paused"] == 1
    assert manager.get("job1").status == "paused"
    manager.resume("job1")
    job = run_to_end(manager, "job1")
    assert job.status == "done" and job.progress["done"] == 4 and job.progress["total"] == 4
    assert Path(first["image_path"]).name not in {name for name, _ in client.calls}
    assert len(client.calls) == 6  # the 3 remaining rows x 2 passes
    manager.shutdown()


def test_human_labels_are_never_overwritten_and_teacher_accuracy(
    settings: Settings, tmp_path: Path, manager: JobManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = make_dataset(settings, tmp_path, unlabeled=0, labeled=3)
    before = {r["id"]: r for r in rows_of(settings, ds)}

    def answers(name: str, t: float, n: int) -> str:  # Claude gets the total right on 2 of 3 receipts
        total = {0: "1,000", 1: "2,000", 2: "999"}[int(name[4:6])]
        return json.dumps(cord_fields(total))

    use_client(monkeypatch, FakeClient(answers))
    assert autolabel.estimate(settings, ds)["scope"] == "all"  # nothing unlabeled: teacher check
    run_to_end(manager, autolabel.start_job(manager, settings, ds).id)
    for r in rows_of(settings, ds):
        old = before[r["id"]]
        assert (r["fields_json"], r["source"], r["verified"], r["status"]) == (
            old["fields_json"],
            "import",
            1,
            "labeled",
        )
        assert r["claude_fields_json"] is not None

    acc = autolabel.teacher_accuracy(settings, ds)
    assert acc["rows"] == 3
    assert acc["per_field"]["total"]["tp"] == 2 and acc["per_field"]["total"]["gold"] == 3
    assert acc["per_field"]["total"]["f1"] == pytest.approx(2 / 3)
    assert {"menu.name", "menu.count", "menu.price", "subtotal", "tax", "total"} <= set(acc["per_field"])
    assert 0 < acc["micro"]["f1"] < 1


def test_second_job_for_same_dataset_is_refused(
    settings: Settings, tmp_path: Path, manager: JobManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = make_dataset(settings, tmp_path, unlabeled=2, labeled=0)
    gate = threading.Event()
    use_client(monkeypatch, FakeClient(gate=gate))
    job = autolabel.start_job(manager, settings, ds)
    with pytest.raises(autolabel.AutolabelError) as info:
        autolabel.start_job(manager, settings, ds)
    assert info.value.status_code == 409 and job.id in str(info.value)
    gate.set()
    run_to_end(manager, job.id)
    with pytest.raises(autolabel.AutolabelError, match="Nothing to label"):
        autolabel.start_job(manager, settings, ds)


def test_suggest_schema_uses_up_to_five_images(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ds = make_dataset(settings, tmp_path, unlabeled=7, labeled=0)
    seen: list[list[Path]] = []

    class Spy(FakeClient):
        def suggest_schema(self, image_paths: list[Path]) -> Prediction:
            seen.append(list(image_paths))
            return super().suggest_schema(image_paths)

    use_client(monkeypatch, Spy())
    out = autolabel.suggest_schema(settings, ds)
    assert out["schema"] == {"total": "number"} and out["valid"] is True and out["errors"] == []
    assert len(seen[0]) == settings.autolabel.schema_suggest_samples == 5
    assert all(p.is_file() for p in seen[0])


def test_api_key_never_reaches_events_errors_or_logs(
    settings: Settings,
    tmp_path: Path,
    manager: JobManager,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_key = f"fake-{uuid.uuid4().hex}"  # built at runtime, never a real credential
    settings.env.llm_base_url = "http://proxy.local/v1"
    settings.env.llm_api_key = fake_key
    response = httpx.Response(429, request=httpx.Request("POST", "http://proxy.local/v1/chat/completions"))

    class Completions:
        def create(self, **kwargs: object) -> None:
            raise openai.RateLimitError(f"rate limited for {fake_key}", response=response, body=None)

    fake = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    use_client(monkeypatch, ClaudeClient(settings, client=fake, sleep=lambda s: None))
    ds = make_dataset(settings, tmp_path, unlabeled=1, labeled=0)
    with caplog.at_level(logging.DEBUG):
        job = run_to_end(manager, autolabel.start_job(manager, settings, ds).id)
    assert job.progress["skipped"]
    blob = json.dumps([job.to_dict(), job.log.since(0)], default=str)
    assert fake_key not in blob
    assert fake_key not in caplog.text
    assert "RateLimitError" in blob


def test_human_label_written_while_the_job_runs_is_kept(
    settings: Settings, tmp_path: Path, manager: JobManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA T-24: the commit must look at the row as it is now, not at the job-start snapshot."""
    settings.autolabel.concurrency = 1
    ds = make_dataset(settings, tmp_path, unlabeled=3, labeled=0)
    gate = threading.Event()
    client = FakeClient(gate=gate)
    use_client(monkeypatch, client)
    job = autolabel.start_job(manager, settings, ds)
    assert client.started.wait(5)
    human = cord_fields("7,777")
    conn = registry.connect(settings)
    edited = [r["id"] for r in rows_of(settings, ds)]  # every row, including the one in flight
    for row_id in edited:
        conn.execute(
            "UPDATE rows SET fields_json = ?, status = 'labeled', source = 'human', verified = 1"
            " WHERE id = ?",
            (json.dumps(human), row_id),
        )
    gate.set()
    job = run_to_end(manager, job.id)
    assert job.status == "done" and job.progress["done"] == 3
    for r in rows_of(settings, ds):
        assert (json.loads(r["fields_json"]), r["source"], r["verified"]) == (human, "human", 1)
        assert json.loads(r["claude_fields_json"]) == VALID  # Claude's answer kept for teacher accuracy
    assert autolabel.teacher_accuracy(settings, ds)["rows"] == 3


def test_concurrent_start_job_calls_create_exactly_one_job(
    settings: Settings, tmp_path: Path, manager: JobManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA T-24: check-and-create is atomic per dataset, so racing starts never run the job twice."""
    ds = make_dataset(settings, tmp_path, unlabeled=4, labeled=0)
    gate = threading.Event()
    client = FakeClient(gate=gate)
    use_client(monkeypatch, client)
    barrier = threading.Barrier(8)
    started: list[str] = []
    refused: list[int] = []

    def start() -> None:
        barrier.wait()
        try:
            started.append(autolabel.start_job(manager, settings, ds).id)
        except autolabel.AutolabelError as exc:
            refused.append(exc.status_code)

    threads = [threading.Thread(target=start) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    gate.set()
    assert len(started) == 1 and refused == [409] * 7
    run_to_end(manager, started[0])
    jobs = (
        registry.connect(settings)
        .execute("SELECT COUNT(*) FROM jobs WHERE kind = 'autolabel' AND ref_id = ?", (ds,))
        .fetchone()[0]
    )
    assert jobs == 1
    assert set(client.calls.values()) == {1} and len(client.calls) == 8  # 4 rows x 2 passes, once each
