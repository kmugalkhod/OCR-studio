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


@pytest.mark.xfail(
    strict=True, raises=TimeoutError, reason="QA nit: SSE tails forever when Last-Event-ID >= terminal seq"
)
def test_reconnect_after_terminal_event_ends_promptly() -> None:
    """A client that already saw the terminal event and reconnects must not hang forever."""
    log = EventLog()
    log.append("status", status="running")
    log.append("status", status="done")
    msgs = asyncio.run(asyncio.wait_for(_collect(log, log.last_seq), TIMEOUT))
    assert msgs == []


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
