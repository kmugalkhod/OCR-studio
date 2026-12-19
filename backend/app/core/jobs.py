"""In-process job manager with a replayable event log per job (ADR-0003).

Eval and auto-label jobs run in background threads. Each job has an append-only `EventLog` (monotonic
`seq`, a `threading.Condition`, capped while keeping metric and status events), `pause`/`cancel` flags,
and its status mirrored to the `jobs` table. SQLite is the durable truth; the event log is a live view.

A job body is a callable `fn(ctx: JobContext) -> None`, registered per kind with `register_runner`, so
a paused job can be resumed, also after a restart. When the body returns, the job ends as `cancelled` if
cancel was requested, `paused` if pause was requested, else `done`. An exception ends it as `failed`.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.core import registry
from app.core.config import Settings, get_settings

log = logging.getLogger(__name__)

TERMINAL_STATUSES = frozenset({"done", "failed", "cancelled"})
KEPT_EVENT_TYPES = frozenset({"metric", "status"})
JOB_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
RESUMABLE_KINDS = frozenset({"autolabel"})

Runner = Callable[["JobContext"], None]
StatusHook = Callable[["Job", str], None]


class JobNotFoundError(KeyError):
    """No job with this id (HTTP 404)."""


class JobStateError(RuntimeError):
    """The requested transition is not allowed from the job's current status (HTTP 409)."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class EventLog:
    """Append-only, capped list of events with monotonically increasing `seq` (starting at 1)."""

    def __init__(self, max_events: int = 5000) -> None:
        self.max_events = max(1, max_events)
        self._events: list[dict[str, Any]] = []
        self._seq = 0
        self._cond = threading.Condition()

    @property
    def last_seq(self) -> int:
        """Seq of the newest event (0 when empty)."""
        return self._seq

    def append(self, type_: str, **data: Any) -> dict[str, Any]:
        """Add an event and wake waiters. Returns the stored event, including its `seq`."""
        with self._cond:
            self._seq += 1
            event = {"seq": self._seq, "type": type_, "ts": time.time(), **data}
            self._events.append(event)
            self._enforce_cap()
            self._cond.notify_all()
            return event

    def _enforce_cap(self) -> None:
        excess = len(self._events) - self.max_events
        if excess <= 0:
            return
        kept: list[dict[str, Any]] = []
        for event in self._events:
            if excess > 0 and event["type"] not in KEPT_EVENT_TYPES:
                excess -= 1
                continue
            kept.append(event)
        self._events = kept  # metric and status events are never dropped, even past the cap

    def since(self, seq: int) -> list[dict[str, Any]]:
        """Events with a seq greater than `seq`, oldest first."""
        with self._cond:
            return [e for e in self._events if e["seq"] > seq]

    def wait(self, seq: int, timeout: float) -> bool:
        """Block until an event newer than `seq` exists or the timeout passes. True if one exists."""
        with self._cond:
            return self._cond.wait_for(lambda: self._seq > seq, timeout=timeout)


@dataclass
class Job:
    """In-memory state of one job."""

    id: str
    kind: str
    ref_id: str | None
    status: str
    created_at: str
    log: EventLog
    progress: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    pause_event: threading.Event = field(default_factory=threading.Event)
    cancel_event: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None

    @property
    def terminal(self) -> bool:
        """True once the job is done, failed or cancelled."""
        return self.status in TERMINAL_STATUSES

    def to_dict(self) -> dict[str, Any]:
        """Public JSON view."""
        return {
            "id": self.id,
            "kind": self.kind,
            "ref_id": self.ref_id,
            "status": self.status,
            "progress": self.progress,
            "error": self.error,
            "created_at": self.created_at,
            "last_seq": self.log.last_seq,
        }


class JobContext:
    """What a job body sees: progress/log/metric reporting and the pause and cancel flags."""

    def __init__(self, manager: JobManager, job: Job) -> None:
        self._manager = manager
        self.job = job

    @property
    def settings(self) -> Settings:
        """Settings of the owning manager."""
        return self._manager.settings

    @property
    def cancelled(self) -> bool:
        """True once cancel was requested. Bodies should stop at the next safe point."""
        return self.job.cancel_event.is_set()

    @property
    def pause_requested(self) -> bool:
        """True once pause was requested. Bodies finish the current item, then return."""
        return self.job.pause_event.is_set()

    @property
    def should_stop(self) -> bool:
        """True when the body should return now (pause or cancel requested)."""
        return self.cancelled or self.pause_requested

    def progress(self, **data: Any) -> None:
        """Record progress (persisted to jobs.progress_json) and emit a `progress` event."""
        self.job.progress = {**self.job.progress, **data}
        self._manager._persist(self.job)
        self.job.log.append("progress", **data)

    def log(self, message: str, **data: Any) -> None:
        """Emit a `log` event (dropped first when the log is capped)."""
        self.job.log.append("log", message=message, **data)

    def metric(self, **data: Any) -> None:
        """Emit a `metric` event (always kept)."""
        self.job.log.append("metric", **data)


class JobManager:
    """Owns all jobs of this process. One instance per app (see main.py lifespan)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._jobs: dict[str, Job] = {}
        self._runners: dict[str, Runner] = {}
        self._hooks: dict[str, StatusHook] = {}
        self._lock = threading.RLock()

    # ---- registration ----

    def register_runner(self, kind: str, runner: Runner, on_status: StatusHook | None = None) -> None:
        """Set the body used for jobs of `kind` (needed to resume) and an optional status-mirroring hook."""
        self._runners[kind] = runner
        if on_status:
            self._hooks[kind] = on_status

    # ---- persistence ----

    def _conn(self):  # noqa: ANN202 - sqlite3.Connection
        return registry.connect(self.settings)

    def _persist(self, job: Job) -> None:
        progress = {**job.progress, **({"error": job.error} if job.error else {})}
        self._conn().execute(
            "INSERT INTO jobs (id, kind, ref_id, status, progress_json, created_at) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET status = excluded.status, progress_json = excluded.progress_json",
            (job.id, job.kind, job.ref_id, job.status, json.dumps(progress), job.created_at),
        )

    def _set_status(self, job: Job, status: str, **data: Any) -> None:
        job.status = status
        self._persist(job)
        hook = self._hooks.get(job.kind)
        if hook:
            try:
                hook(job, status)
            except Exception:  # a broken mirror must not break the job manager
                log.exception("Status hook failed for job %s", job.id)
        job.log.append("status", status=status, **({"error": job.error} if job.error else {}), **data)

    # ---- lifecycle ----

    def start(self, kind: str, fn: Runner | None = None, ref_id: str | None = None) -> Job:
        """Create a job and start its body in a background thread. `fn` defaults to the registered runner."""
        runner = fn or self._runners.get(kind)
        if runner is None:
            raise ValueError(f"No runner registered for job kind {kind!r}")
        job = Job(
            id=uuid.uuid4().hex[:12],
            kind=kind,
            ref_id=ref_id,
            status="queued",
            created_at=_now(),
            log=EventLog(self.settings.jobs.event_log_max),
        )
        with self._lock:
            self._jobs[job.id] = job
        self._set_status(job, "queued")
        self._launch(job, runner)
        return job

    def _launch(self, job: Job, runner: Runner) -> None:
        job.pause_event.clear()
        thread = threading.Thread(target=self._run, args=(job, runner), name=f"job-{job.id}", daemon=True)
        job.thread = thread
        self._set_status(job, "running")
        thread.start()

    def _run(self, job: Job, runner: Runner) -> None:
        try:
            runner(JobContext(self, job))
        except Exception as exc:
            log.exception("Job %s (%s) failed", job.id, job.kind)
            job.error = str(exc) or type(exc).__name__
            self._set_status(job, "failed")
        else:
            if job.cancel_event.is_set():
                self._set_status(job, "cancelled")
            elif job.pause_event.is_set():
                self._set_status(job, "paused")
            else:
                self._set_status(job, "done")
        finally:
            registry.close_thread_connections()

    def get(self, job_id: str) -> Job:
        """In-memory job, or one rebuilt from the jobs table. Raises JobNotFoundError."""
        if not JOB_ID_PATTERN.match(job_id or ""):
            raise JobNotFoundError(job_id)
        with self._lock:
            job = self._jobs.get(job_id)
        if job is not None:
            return job
        row = self._conn().execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise JobNotFoundError(job_id)
        job = self._from_row(row)
        with self._lock:
            return self._jobs.setdefault(job_id, job)

    def _from_row(self, row: Any) -> Job:
        progress = json.loads(row["progress_json"] or "{}")
        job = Job(
            id=row["id"],
            kind=row["kind"],
            ref_id=row["ref_id"],
            status=row["status"],
            created_at=row["created_at"],
            log=EventLog(self.settings.jobs.event_log_max),
            progress={k: v for k, v in progress.items() if k != "error"},
            error=progress.get("error"),
        )
        job.log.append("status", status=job.status, **({"error": job.error} if job.error else {}))
        return job

    def pause(self, job_id: str) -> Job:
        """Ask a running job to pause; it becomes `paused` after finishing its current item."""
        job = self.get(job_id)
        with self._lock:
            if job.status not in ("running", "queued"):
                raise JobStateError(f"Cannot pause a job that is {job.status}")
            job.pause_event.set()
            job.log.append("log", message="Pause requested")
        return job

    def resume(self, job_id: str) -> Job:
        """Start a paused job again over its remaining work."""
        job = self.get(job_id)
        with self._lock:
            if job.status != "paused":
                raise JobStateError(f"Cannot resume a job that is {job.status}")
            runner = self._runners.get(job.kind)
            if runner is None:
                raise JobStateError(f"No runner registered for {job.kind!r}; cannot resume")
            self._launch(job, runner)
        return job

    def cancel(self, job_id: str) -> Job:
        """Cancel a job. A running job stops at its next safe point; a paused one is cancelled at once."""
        job = self.get(job_id)
        with self._lock:
            if job.terminal:
                raise JobStateError(f"Cannot cancel a job that is {job.status}")
            job.cancel_event.set()
            if job.status == "paused" or job.thread is None or not job.thread.is_alive():
                self._set_status(job, "cancelled")
            else:
                job.log.append("log", message="Cancel requested")
        return job

    def wait(self, job_id: str, timeout: float = 10.0) -> Job:
        """Block until the job's thread finishes (tests and shutdown)."""
        job = self.get(job_id)
        if job.thread is not None:
            job.thread.join(timeout)
        return job

    # ---- startup and shutdown ----

    def recover(self) -> dict[str, int]:
        """Startup recovery (ADR-0003): running autolabel → paused; other jobs, evals and runs → failed.

        Queued training runs stay `queued` for the training queue to pick up again.
        """
        conn = self._conn()
        counts = {"paused": 0, "failed": 0}
        for row in conn.execute("SELECT * FROM jobs WHERE status IN ('running', 'queued')").fetchall():
            job = self._from_row(row)
            if job.kind in RESUMABLE_KINDS:
                job.status = "paused"
                counts["paused"] += 1
            else:
                job.status = "failed"
                job.error = "Server restarted while the job was running"
                counts["failed"] += 1
            self._persist(job)
            job.log.append("status", status=job.status, **({"error": job.error} if job.error else {}))
            with self._lock:
                self._jobs[job.id] = job
        evals = conn.execute("UPDATE evals SET status = 'failed' WHERE status = 'running'")
        counts["failed"] += evals.rowcount
        counts["failed"] += conn.execute(
            "UPDATE runs SET status = 'failed', error = 'Server restarted during training', finished_at = ?"
            " WHERE status = 'running'",
            (_now(),),
        ).rowcount
        return counts

    def shutdown(self, timeout: float = 5.0) -> None:
        """Ask every live job to stop and wait briefly for its thread."""
        with self._lock:
            live = [j for j in self._jobs.values() if j.thread is not None and j.thread.is_alive()]
        for job in live:
            # Resumable kinds pause, so they continue after a restart; the rest are cancelled.
            (job.pause_event if job.kind in RESUMABLE_KINDS else job.cancel_event).set()
        for job in live:
            job.thread.join(timeout)


_manager: JobManager | None = None
_manager_lock = threading.Lock()


def get_manager(settings: Settings | None = None) -> JobManager:
    """The process-wide job manager (created on first use)."""
    global _manager
    with _manager_lock:
        if _manager is None or (settings is not None and _manager.settings is not settings):
            _manager = JobManager(settings)
        return _manager


def set_manager(manager: JobManager | None) -> None:
    """Replace the process-wide job manager (the app lifespan and tests)."""
    global _manager
    with _manager_lock:
        _manager = manager
