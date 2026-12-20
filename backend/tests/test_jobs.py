from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.api.sse import event_generator
from app.core import jobs, registry
from app.core.config import Settings
from app.core.jobs import EventLog, JobContext, JobManager, JobStateError

TIMEOUT = 5.0


def _items_runner(total: int, gate: threading.Event | None = None):
    """A job body over `total` items that resumes where it left off, like autolabel."""
    done: list[int] = []
    waiting = threading.Event()

    def run(ctx: JobContext) -> None:
        while len(done) < total:
            if ctx.should_stop:
                return
            if gate is not None:
                waiting.set()
                gate.wait(TIMEOUT)
            done.append(len(done))
            ctx.progress(done=len(done), total=total)
            ctx.metric(step=len(done), value=1.0 / len(done))

    run.done = done  # type: ignore[attr-defined]
    run.waiting = waiting  # type: ignore[attr-defined]
    return run


def _statuses(log: EventLog) -> list[str]:
    return [e["status"] for e in log.since(0) if e["type"] == "status"]


@pytest.fixture
def manager(settings: Settings) -> Iterator[JobManager]:
    m = JobManager(settings)
    yield m
    m.shutdown(timeout=1)


# ---- event log ----


def test_replay_from_seq_returns_only_later_events() -> None:
    log = EventLog(100)
    for i in range(5):
        log.append("log", message=str(i))
    later = log.since(3)
    assert [e["seq"] for e in later] == [4, 5]
    assert log.since(5) == []
    assert log.last_seq == 5


def test_cap_drops_old_logs_but_keeps_status_and_metric() -> None:
    log = EventLog(5)
    log.append("status", status="running")
    for i in range(10):
        log.append("log", message=str(i))
        log.append("metric", step=i)
    events = log.since(0)
    assert sum(e["type"] == "metric" for e in events) == 10
    assert [e["status"] for e in events if e["type"] == "status"] == ["running"]
    assert all(e["type"] != "log" for e in events)  # logs went first
    assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)


def test_wait_wakes_on_append() -> None:
    log = EventLog()
    threading.Timer(0.05, lambda: log.append("log", message="hi")).start()
    assert log.wait(0, timeout=TIMEOUT)
    assert not log.wait(log.last_seq, timeout=0.01)


# ---- lifecycle ----


def test_job_runs_to_done_and_is_persisted(manager: JobManager, settings: Settings) -> None:
    job = manager.start("eval", _items_runner(3), ref_id="e1")
    manager.wait(job.id, TIMEOUT)
    assert job.status == "done"
    assert _statuses(job.log) == ["queued", "running", "done"]
    row = registry.connect(settings).execute("SELECT * FROM jobs WHERE id = ?", (job.id,)).fetchone()
    assert row["status"] == "done" and row["ref_id"] == "e1"
    assert json.loads(row["progress_json"]) == {"done": 3, "total": 3}


def test_failing_job_is_failed_with_error(manager: JobManager) -> None:
    def boom(ctx: JobContext) -> None:
        raise RuntimeError("model exploded")

    job = manager.start("eval", boom)
    manager.wait(job.id, TIMEOUT)
    assert job.status == "failed" and job.error == "model exploded"
    assert job.log.since(0)[-1] == {**job.log.since(0)[-1], "status": "failed", "error": "model exploded"}


def test_pause_resume_cancel_change_state(manager: JobManager) -> None:
    gate = threading.Event()
    runner = _items_runner(5, gate)
    manager.register_runner("autolabel", runner)
    job = manager.start("autolabel")
    assert runner.waiting.wait(TIMEOUT)  # the body is mid-item
    manager.pause(job.id)
    gate.set()
    manager.wait(job.id, TIMEOUT)
    assert job.status == "paused"
    paused_at = len(runner.done)
    assert 0 < paused_at < 5

    with pytest.raises(JobStateError):
        manager.pause(job.id)
    gate.clear()
    manager.resume(job.id)
    assert job.status == "running"
    manager.cancel(job.id)
    gate.set()
    manager.wait(job.id, TIMEOUT)
    assert job.status == "cancelled"
    assert len(runner.done) < 5  # cancel stopped it before the end
    assert _statuses(job.log) == ["queued", "running", "paused", "running", "cancelled"]
    with pytest.raises(JobStateError):
        manager.resume(job.id)
    with pytest.raises(JobStateError):
        manager.cancel(job.id)


def test_cancel_paused_job_is_immediate(manager: JobManager) -> None:
    gate = threading.Event()
    manager.register_runner("autolabel", _items_runner(3, gate))
    job = manager.start("autolabel")
    manager.pause(job.id)
    gate.set()
    manager.wait(job.id, TIMEOUT)
    assert manager.cancel(job.id).status == "cancelled"


def test_unknown_job(manager: JobManager) -> None:
    with pytest.raises(jobs.JobNotFoundError):
        manager.get("missing")
    with pytest.raises(jobs.JobNotFoundError):
        manager.get("../etc")


# ---- startup recovery ----


def test_startup_recovery_rules(settings: Settings) -> None:
    conn = registry.connect(settings)
    conn.execute("INSERT INTO datasets VALUES ('d1', 'demo', '{}', 'now', NULL, 'import')")
    for job_id, kind, status in [
        ("a1", "autolabel", "running"),
        ("e1", "eval", "running"),
        ("t1", "train", "running"),
        ("ok", "eval", "done"),
    ]:
        conn.execute(
            "INSERT INTO jobs (id, kind, ref_id, status, progress_json, created_at)"
            " VALUES (?, ?, NULL, ?, ?, 'now')",
            (job_id, kind, status, json.dumps({"done": 2})),
        )
    conn.execute("INSERT INTO evals VALUES ('ev', 'd1', '[\"base\"]', 'running', 'now', NULL)")
    for run_id, status in [("r1", "running"), ("r2", "queued"), ("r3", "done")]:
        conn.execute(
            "INSERT INTO runs (id, dataset_id, base_model, status, created_at)"
            " VALUES (?, 'd1', 'm', ?, 'now')",
            (run_id, status),
        )

    manager = JobManager(settings)
    manager.recover()

    def status(table: str, id_: str) -> str:
        return conn.execute(f"SELECT status FROM {table} WHERE id = ?", (id_,)).fetchone()[0]

    assert status("jobs", "a1") == "paused"  # resumable
    assert status("jobs", "e1") == "failed" and status("jobs", "t1") == "failed"
    assert status("jobs", "ok") == "done"
    assert status("evals", "ev") == "failed"
    assert (
        status("runs", "r1") == "failed"
        and status("runs", "r2") == "queued"
        and status("runs", "r3") == "done"
    )
    assert conn.execute("SELECT error FROM runs WHERE id = 'r1'").fetchone()[0]
    assert manager.get("a1").progress == {"done": 2}
    assert manager.get("e1").error

    # the recovered autolabel job resumes once its runner is registered
    runner = _items_runner(2)
    manager.register_runner("autolabel", runner)
    manager.resume("a1")
    manager.wait("a1", TIMEOUT)
    assert manager.get("a1").status == "done"


# ---- SSE ----


def test_sse_generator_tails_live_events_and_ends_on_terminal() -> None:
    log = EventLog()
    log.append("status", status="running")

    def produce() -> None:
        for i in range(3):
            log.append("progress", done=i + 1, total=3)
        log.append("status", status="paused")  # not terminal: the stream stays open
        log.append("status", status="done")
        log.append("log", message="after the end")

    async def collect() -> list[dict]:
        threading.Timer(0.05, produce).start()
        return [
            json.loads(m["data"]) | {"_id": m["id"]}
            async for m in event_generator(log, 0, poll_interval=0.01)
        ]

    events = asyncio.run(asyncio.wait_for(collect(), TIMEOUT))
    assert [e["seq"] for e in events] == [1, 2, 3, 4, 5, 6]
    assert all(e["_id"] == str(e["seq"]) for e in events)
    assert events[-1]["status"] == "done"


def _read_sse(client: TestClient, url: str, headers: dict[str, str] | None = None) -> list[dict]:
    events = []
    with client.stream("GET", url, headers=headers or {}) as res:
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")
        current: dict[str, str] = {}
        for line in res.iter_lines():
            if line.startswith("id:"):
                current["id"] = line[3:].strip()
            elif line.startswith("data:"):
                current["data"] = line[5:].strip()
            elif not line and "data" in current:
                events.append({"id": int(current["id"]), **json.loads(current["data"])})
                current = {}
    return events


def test_jobs_api_status_events_and_replay(client: TestClient) -> None:
    manager: JobManager = client.app.state.jobs
    job = manager.start("eval", _items_runner(3))
    manager.wait(job.id, TIMEOUT)

    res = client.get(f"/api/jobs/{job.id}")
    assert res.status_code == 200 and res.json()["status"] == "done"

    events = _read_sse(client, f"/api/jobs/{job.id}/events")
    assert [e["id"] for e in events] == list(range(1, job.log.last_seq + 1))
    assert events[-1]["type"] == "status" and events[-1]["status"] == "done"

    replay = _read_sse(client, f"/api/jobs/{job.id}/events", headers={"Last-Event-ID": "4"})
    assert [e["id"] for e in replay] == list(range(5, job.log.last_seq + 1))


def test_jobs_api_transitions(client: TestClient) -> None:
    manager: JobManager = client.app.state.jobs
    gate = threading.Event()
    manager.register_runner("autolabel", _items_runner(3, gate))
    job = manager.start("autolabel")

    assert client.post(f"/api/jobs/{job.id}/resume").status_code == 409
    assert client.post(f"/api/jobs/{job.id}/pause").status_code == 200
    gate.set()
    manager.wait(job.id, TIMEOUT)
    assert client.get(f"/api/jobs/{job.id}").json()["status"] == "paused"
    gate.clear()
    assert client.post(f"/api/jobs/{job.id}/resume").json()["status"] == "running"
    assert client.post(f"/api/jobs/{job.id}/cancel").status_code == 200
    gate.set()
    manager.wait(job.id, TIMEOUT)
    assert client.get(f"/api/jobs/{job.id}").json()["status"] == "cancelled"
    assert client.post(f"/api/jobs/{job.id}/cancel").status_code == 409
    assert client.get("/api/jobs/nope").status_code == 404
    assert client.post("/api/jobs/nope/pause").status_code == 404


@pytest.mark.parametrize("kind", ["train", "eval"])
def test_pause_and_resume_refuse_non_resumable_kinds(client: TestClient, kind: str) -> None:
    """Only autolabel can pause; a training run or eval would otherwise end up `paused` with no way back."""
    manager: JobManager = client.app.state.jobs
    gate = threading.Event()
    job = manager.start(kind, _items_runner(3, gate))
    try:
        with pytest.raises(JobStateError):
            manager.pause(job.id)
        res = client.post(f"/api/jobs/{job.id}/pause")
        assert res.status_code == 409 and "cannot be paused" in res.json()["detail"]
        assert client.post(f"/api/jobs/{job.id}/resume").status_code == 409
        assert job.status == "running" and not job.pause_event.is_set()
    finally:
        manager.cancel(job.id)
        gate.set()
        manager.wait(job.id, TIMEOUT)
    job.status = "paused"  # even a stray paused row of another kind cannot be resumed
    with pytest.raises(JobStateError):
        manager.resume(job.id)


def test_only_the_job_manager_touches_runs_evals_and_jobs_tables() -> None:
    """ARCHITECTURE.md: the Job manager owns the runs, evals and jobs tables."""
    import re
    from pathlib import Path

    app = Path(__file__).resolve().parents[1] / "app"
    sql = re.compile(r"\b(FROM|INTO|UPDATE)\s+(runs|evals|jobs)\b")
    allowed = {"core/jobs.py", "core/registry.py"}
    offenders = [
        f"{rel}:{n}"
        for path in sorted(app.rglob("*.py"))
        if (rel := path.relative_to(app).as_posix()) not in allowed
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if sql.search(line)
    ]
    assert offenders == []
