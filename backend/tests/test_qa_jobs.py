"""QA (T-15, T-16): edge cases beyond the developer's tests."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.api.sse import event_generator
from app.core.config import Settings
from app.core.jobs import EventLog, JobContext, JobManager
from app.core.normalize import normalize_value

TIMEOUT = 5.0


@pytest.fixture
def manager(settings: Settings) -> Iterator[JobManager]:
    m = JobManager(settings)
    yield m
    m.shutdown(timeout=1)


def _gated_runner(total: int, gate: threading.Event):
    done: list[int] = []

    def run(ctx: JobContext) -> None:
        while len(done) < total:
            if ctx.should_stop:
                return
            gate.wait(TIMEOUT)
            done.append(1)
            ctx.progress(done=len(done), total=total)

    return run


async def _collect(log: EventLog, after: int) -> list[dict]:
    out = []
    async for msg in event_generator(log, after, poll_interval=0.01):
        out.append(msg)
    return out


def test_status_events_follow_pause_resume_cancel(manager: JobManager) -> None:
    gate = threading.Event()
    manager.register_runner("autolabel", _gated_runner(5, gate))
    job = manager.start("autolabel")
    manager.pause(job.id)
    gate.set()
    manager.wait(job.id, TIMEOUT)
    assert job.status == "paused"
    gate.clear()
    manager.resume(job.id)
    manager.cancel(job.id)
    gate.set()
    manager.wait(job.id, TIMEOUT)
    statuses = [e["status"] for e in job.log.since(0) if e["type"] == "status"]
    assert statuses[-1] == "cancelled"
    assert "paused" in statuses
    assert statuses.index("paused") < len(statuses) - 1 - statuses[::-1].index("running")


def test_reconnect_after_terminal_event_ends_promptly() -> None:
    """A client that already saw the terminal event and reconnects must not hang forever."""
    log = EventLog()
    log.append("status", status="running")
    log.append("status", status="done")
    msgs = asyncio.run(asyncio.wait_for(_collect(log, log.last_seq), TIMEOUT))
    assert msgs == []


def _many_events(ctx: JobContext) -> None:
    for i in range(30):
        ctx.progress(done=i + 1, total=30)
        ctx.log(f"item {i}")


def test_event_seq_survives_restart(settings: Settings) -> None:
    """After a restart the rebuilt log continues the persisted seq, so a reconnecting client is not stuck."""
    first = JobManager(settings)
    job = first.start("eval", _many_events)
    first.wait(job.id, TIMEOUT)
    seen = job.log.last_seq
    assert seen >= 60 and job.status == "done"
    first.shutdown(timeout=1)

    second = JobManager(settings)  # a new process: same registry, empty memory
    rebuilt = second.get(job.id)
    assert rebuilt is not job and rebuilt.log.last_seq > seen
    # A client that saw everything before the restart gets the terminal status and the stream ends.
    msgs = asyncio.run(asyncio.wait_for(_collect(rebuilt.log, seen), TIMEOUT))
    assert len(msgs) == 1 and '"done"' in msgs[0]["data"] and int(msgs[0]["id"]) > seen
    # A Last-Event-ID beyond anything this process knows replays from the start instead of hanging.
    msgs = asyncio.run(asyncio.wait_for(_collect(rebuilt.log, rebuilt.log.last_seq + 100), TIMEOUT))
    assert msgs and '"done"' in msgs[-1]["data"]
    second.shutdown(timeout=1)


def test_crash_after_unpersisted_events_still_delivers_failed(settings: Settings) -> None:
    """Events are sent past the persisted last_seq; after a crash the client still gets `failed`."""
    first = JobManager(settings)
    release = threading.Event()
    emitted = threading.Event()

    def body(ctx: JobContext) -> None:
        ctx.progress(done=1, total=10)
        for i in range(20):  # never persisted one by one
            ctx.log(f"line {i}")
            ctx.metric(step=i, value=1.0)
        emitted.set()
        release.wait(TIMEOUT)

    job = first.start("eval", body)
    try:
        assert emitted.wait(TIMEOUT)
        seen = job.log.last_seq  # the client's highest Last-Event-ID
        persisted = first._conn().execute("SELECT last_seq FROM jobs WHERE id = ?", (job.id,)).fetchone()[0]
        assert persisted < seen  # the events past this were sent but never persisted

        # Crash: no terminal status is written. A new process recovers the registry.
        second = JobManager(settings)
        assert second.recover()["failed"] >= 1
        rebuilt = second.get(job.id)
        assert rebuilt.status == "failed" and rebuilt.log.last_seq > seen
        msgs = asyncio.run(asyncio.wait_for(_collect(rebuilt.log, seen), TIMEOUT))
        assert msgs and '"failed"' in msgs[-1]["data"]
        assert all(int(m["id"]) > seen for m in msgs)
        second.shutdown(timeout=1)
    finally:
        job.cancel_event.set()
        release.set()
        first.wait(job.id, TIMEOUT)


def test_resumed_job_after_restart_emits_newer_seqs(settings: Settings) -> None:
    first = JobManager(settings)
    gate = threading.Event()
    first.register_runner("autolabel", _gated_runner(3, gate))
    job = first.start("autolabel")
    first.pause(job.id)
    gate.set()
    first.wait(job.id, TIMEOUT)
    assert job.status == "paused"
    seen = job.log.last_seq
    first.shutdown(timeout=1)

    second = JobManager(settings)
    second.register_runner("autolabel", _gated_runner(3, threading.Event()))
    rebuilt = second.get(job.id)
    assert rebuilt.log.last_seq > seen
    second.cancel(job.id)
    msgs = asyncio.run(asyncio.wait_for(_collect(rebuilt.log, seen), TIMEOUT))
    assert msgs and all(int(m["id"]) > seen for m in msgs) and '"cancelled"' in msgs[-1]["data"]
    second.shutdown(timeout=1)


def test_reconnect_with_stale_id_on_terminal_job_gets_latest_status() -> None:
    log = EventLog()
    log.append("status", status="running")
    log.append("status", status="failed", error="boom")
    log.append("log", message="late line")  # newest event is not the terminal status
    msgs = asyncio.run(asyncio.wait_for(_collect(log, log.last_seq), TIMEOUT))
    assert len(msgs) == 1 and '"failed"' in msgs[0]["data"]


def test_registry_adds_last_seq_to_old_jobs_table(settings: Settings) -> None:
    import sqlite3
    from pathlib import Path

    from app.core import registry

    db = Path(settings.paths.registry)
    db.parent.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(db)
    old.execute(
        "CREATE TABLE jobs (id TEXT PRIMARY KEY, kind TEXT NOT NULL, ref_id TEXT, status TEXT NOT NULL,"
        " progress_json TEXT, created_at TEXT NOT NULL)"
    )
    old.execute("INSERT INTO jobs VALUES ('old1', 'eval', NULL, 'done', '{}', '2026-01-01')")
    old.commit()
    old.close()
    registry.close_thread_connections()
    registry._initialised.discard(db.resolve())
    conn = registry.connect(settings)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
    assert "last_seq" in cols
    m = JobManager(settings)
    assert m.get("old1").status == "done"


def test_invalid_last_event_id_replays_from_start(client: TestClient) -> None:
    manager: JobManager = client.app.state.jobs
    job = manager.start("eval", lambda ctx: ctx.progress(done=1, total=1))
    manager.wait(job.id, TIMEOUT)
    with client.stream("GET", f"/api/jobs/{job.id}/events", headers={"Last-Event-ID": "abc"}) as res:
        body = "".join(res.iter_text())
    assert "id: 1" in body and '"done"' in body


def test_unknown_job_events_is_404(client: TestClient) -> None:
    assert client.get("/api/jobs/does-not-exist/events").status_code == 404
    assert client.post("/api/jobs/does-not-exist/resume").status_code == 404


@pytest.mark.parametrize("raw", ["1,000.00", "$1,000", "1000", "1000.0"])
def test_thousands_variants_equal_1000(raw: str) -> None:
    assert normalize_value(raw) == normalize_value(1000)
