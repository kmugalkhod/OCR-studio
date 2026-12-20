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
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core import registry
from app.core.config import Settings, get_settings, mock_mode

log = logging.getLogger(__name__)

TERMINAL_STATUSES = frozenset({"done", "failed", "cancelled"})
KEPT_EVENT_TYPES = frozenset({"metric", "status"})
JOB_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
RESUMABLE_KINDS = frozenset({"autolabel"})
TRAIN_KIND = "train"
# A log rebuilt after a restart starts this far past the persisted last_seq. Log, metric and relayed events
# are not persisted one by one, so a client may hold seqs beyond last_seq; the gap avoids reusing them.
REBUILD_SEQ_GAP = 1_000_000
# The training worker never calls Claude, so it does not get the provider credentials.
WORKER_ENV_DENYLIST = frozenset({"LLM_API_KEY", "LLM_BASE_URL"})
BACKEND_DIR = Path(__file__).resolve().parents[2]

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

    def __init__(self, max_events: int = 5000, start_seq: int = 0) -> None:
        self.max_events = max(1, max_events)
        self._events: list[dict[str, Any]] = []
        self._seq = max(0, start_seq)  # a log rebuilt after a restart continues the persisted sequence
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

    def latest_status(self) -> dict[str, Any] | None:
        """The newest `status` event, or None."""
        with self._cond:
            return next((e for e in reversed(self._events) if e["type"] == "status"), None)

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
    final: dict[str, Any] = field(default_factory=dict)  # extra fields for the terminal status event
    completed: bool = False  # the body finished all its work: ends `done` even if cancel arrived late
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
        self.job.log.append("progress", **data)
        self._manager._persist(self.job)  # after the append, so last_seq covers this event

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
        self._train_queue: deque[Job] = deque()
        self._active_train: Job | None = None
        self._processes: dict[str, subprocess.Popen[str]] = {}
        self._shutting_down = False
        self.register_runner(TRAIN_KIND, self._train_body, on_status=self._mirror_run)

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
        progress = json.dumps({**job.progress, **({"error": job.error} if job.error else {})})
        self._conn().execute(
            "INSERT INTO jobs (id, kind, ref_id, status, progress_json, created_at, last_seq)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET status = excluded.status, progress_json = excluded.progress_json,"
            " last_seq = MAX(jobs.last_seq, excluded.last_seq)",
            (job.id, job.kind, job.ref_id, job.status, progress, job.created_at, job.log.last_seq),
        )

    def _persist_seq(self, job: Job) -> None:
        self._conn().execute(
            "UPDATE jobs SET last_seq = MAX(last_seq, ?) WHERE id = ?", (job.log.last_seq, job.id)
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
        extra = {**job.final, **data} if status in TERMINAL_STATUSES else data
        job.log.append("status", status=status, **({"error": job.error} if job.error else {}), **extra)
        self._persist_seq(job)  # so a log rebuilt after a restart continues past this status event

    # ---- lifecycle ----

    def start(self, kind: str, fn: Runner | None = None, ref_id: str | None = None) -> Job:
        """Create a job and start its body in a background thread. `fn` defaults to the registered runner."""
        runner = fn or self._runners.get(kind)
        if runner is None:
            raise ValueError(f"No runner registered for job kind {kind!r}")
        job = self._new_job(kind, ref_id)
        self._launch(job, runner)
        return job

    def _new_job(self, kind: str, ref_id: str | None) -> Job:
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
            if job.cancel_event.is_set() and not job.completed:
                self._set_status(job, "cancelled")
            elif job.pause_event.is_set() and not job.completed:
                self._set_status(job, "paused")
            else:
                self._set_status(job, "done")
        finally:
            if job.kind == TRAIN_KIND:
                with self._lock:
                    if self._active_train is job:
                        self._active_train = None
                self._pump_training()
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
        last_seq = row["last_seq"] if "last_seq" in row.keys() else 0  # noqa: SIM118 - sqlite3.Row
        job = Job(
            id=row["id"],
            kind=row["kind"],
            ref_id=row["ref_id"],
            status=row["status"],
            created_at=row["created_at"],
            log=EventLog(self.settings.jobs.event_log_max, start_seq=(last_seq or 0) + REBUILD_SEQ_GAP),
            progress={k: v for k, v in progress.items() if k != "error"},
            error=progress.get("error"),
        )
        job.log.append("status", status=job.status, **({"error": job.error} if job.error else {}))
        self._persist_seq(job)  # a second restart then starts past this status event too
        return job

    def pause(self, job_id: str) -> Job:
        """Ask a running job to pause; it becomes `paused` after finishing its current item."""
        job = self.get(job_id)
        with self._lock:
            if job.kind not in RESUMABLE_KINDS:
                raise JobStateError(f"Jobs of kind {job.kind!r} cannot be paused; cancel it instead")
            if job.status not in ("running", "queued"):
                raise JobStateError(f"Cannot pause a job that is {job.status}")
            job.pause_event.set()
            job.log.append("log", message="Pause requested")
        return job

    def resume(self, job_id: str) -> Job:
        """Start a paused job again over its remaining work."""
        job = self.get(job_id)
        with self._lock:
            if job.kind not in RESUMABLE_KINDS:
                raise JobStateError(f"Jobs of kind {job.kind!r} cannot be resumed")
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
            if job in self._train_queue:
                self._train_queue.remove(job)
            if job.status == "paused" or job.thread is None or not job.thread.is_alive():
                self._set_status(job, "cancelled")
            else:
                job.log.append("log", message="Cancel requested")
                if job.kind == TRAIN_KIND:
                    self._kill_worker(job)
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
        requeued: list[Job] = []
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('running', 'queued') ORDER BY created_at, rowid"
        ).fetchall()
        for row in rows:
            job = self._from_row(row)
            if job.kind == TRAIN_KIND and job.status == "queued":
                requeued.append(job)
                with self._lock:
                    self._jobs[job.id] = job
                continue
            if job.kind in RESUMABLE_KINDS:
                job.status = "paused"
                counts["paused"] += 1
            else:
                job.status = "failed"
                job.error = "Server restarted while the job was running"
                counts["failed"] += 1
            job.log.append("status", status=job.status, **({"error": job.error} if job.error else {}))
            self._persist(job)
            with self._lock:
                self._jobs[job.id] = job
        evals = conn.execute("UPDATE evals SET status = 'failed' WHERE status = 'running'")
        counts["failed"] += evals.rowcount
        counts["failed"] += conn.execute(
            "UPDATE runs SET status = 'failed', error = 'Server restarted during training', finished_at = ?"
            " WHERE status = 'running'",
            (_now(),),
        ).rowcount
        with self._lock:
            self._train_queue.extend(requeued)
        counts["requeued"] = len(requeued)
        self._pump_training()
        return counts

    def shutdown(self, timeout: float = 5.0) -> None:
        """Ask every live job to stop and wait briefly; kill training workers (queued runs stay queued)."""
        with self._lock:
            self._shutting_down = True
            self._train_queue.clear()
            live = [j for j in self._jobs.values() if j.thread is not None and j.thread.is_alive()]
        for job in live:
            if job.kind == TRAIN_KIND:
                self._kill_worker(job, grace=min(timeout, self.settings.training.cancel_grace_s))
        for job in live:
            # Resumable kinds pause, so they continue after a restart; the rest are cancelled.
            (job.pause_event if job.kind in RESUMABLE_KINDS else job.cancel_event).set()
        for job in live:
            job.thread.join(timeout)

    # ---- training queue (FIFO, one worker at a time; ADR-0002, FR-41, FR-42) ----

    def submit_training(self, run_id: str) -> Job:
        """Queue a training run. It starts when the single training slot is free."""
        job = self._new_job(TRAIN_KIND, run_id)
        with self._lock:
            self._train_queue.append(job)
        self._pump_training()
        return job

    def queue_position(self, job: Job) -> int | None:
        """1-based position of a queued training job, or None when it is not waiting."""
        with self._lock:
            return next((i + 1 for i, j in enumerate(self._train_queue) if j is job), None)

    def _pump_training(self) -> None:
        with self._lock:
            if self._shutting_down:
                return
            active = self._active_train
            if active is not None and not active.terminal:
                return
            self._active_train = None
            while self._train_queue:
                job = self._train_queue.popleft()
                if job.terminal or job.cancel_event.is_set():
                    continue
                self._active_train = job
                self._launch(job, self._train_body)
                return

    def worker_command(self, run_dir: Path, mock: bool) -> list[str]:
        """Fixed argv for the worker (never a shell string), under `caffeinate -i` on macOS."""
        cmd = [sys.executable, "-m", "app.train_worker", "--run-dir", str(run_dir)]
        if mock:
            cmd.append("--mock")
        if platform.system() == "Darwin" and shutil.which("caffeinate"):
            cmd = ["caffeinate", "-i", *cmd]
        return cmd

    def _train_body(self, ctx: JobContext) -> None:
        from app.core import infer  # noqa: PLC0415
        from app.core.hardware import get_hardware  # noqa: PLC0415
        from app.core.training_data import prepare_run_dir  # noqa: PLC0415

        job = ctx.job
        run_id = str(job.ref_id)
        run_dir = Path(self.settings.paths.runs) / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        config = prepare_run_dir(self.settings, run_id, run_dir)
        ctx.log(f"Prepared {config['rows']['train']} train and {config['rows']['val']} val examples")
        infer.training_started(get_hardware().memory_gb, self.settings)  # ADR-0008: blocks small tiers
        final: dict[str, Any] | None = None
        try:
            env = {
                **{k: v for k, v in os.environ.items() if k not in WORKER_ENV_DENYLIST},
                "PYTHONPATH": str(BACKEND_DIR),
                "PYTHONUNBUFFERED": "1",
                "OCR_STUDIO_CONFIG": str(self.settings.config_path),
            }
            proc = subprocess.Popen(
                self.worker_command(run_dir, mock_mode()),
                cwd=BACKEND_DIR,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                start_new_session=True,  # own process group, so cancel can kill caffeinate and the worker
            )
            with self._lock:
                self._processes[job.id] = proc
                if job.cancel_event.is_set() or self._shutting_down:
                    self._kill_worker(job)
            assert proc.stdout is not None
            for line in proc.stdout:
                final = self._relay(ctx, line) or final
            proc.wait()
        finally:
            with self._lock:
                self._processes.pop(job.id, None)
            infer.training_finished()
        finished = bool(final and final.get("status") == "done")
        if self._shutting_down and not finished:
            raise RuntimeError("Server shut down during training")
        if finished:  # the worker saved its adapter: a cancel that arrived after that does not undo it
            job.completed = True
            job.final = {k: final[k] for k in ("best_val_loss", "best_step") if k in final}
            return
        if job.cancel_event.is_set() or (final and final.get("status") == "cancelled"):
            job.cancel_event.set()
            return
        failure = final or {"error": f"Worker exited with code {proc.returncode}", "error_kind": "error"}
        job.final = {k: failure[k] for k in ("error_kind", "hint") if failure.get(k)}
        raise RuntimeError(failure.get("error") or "Training failed")

    def _relay(self, ctx: JobContext, line: str) -> dict[str, Any] | None:
        """Re-broadcast one worker stdout line; returns a terminal status event."""
        text = line.rstrip("\n")
        if not text.strip():
            return None
        try:
            event = json.loads(text)
        except json.JSONDecodeError:
            event = None
        if not isinstance(event, dict) or "type" not in event:
            ctx.log(text)
            return None
        kind = event.pop("type")
        if kind == "status":
            if event.get("status") in TERMINAL_STATUSES:
                if event.get("status") == "failed":
                    ctx.log(
                        f"{event.get('error_kind', 'error')}: {event.get('error')}. "
                        f"{event.get('hint', '')}".strip()
                    )
                return {"type": "status", **event}
            return None
        if kind == "metric":
            ctx.metric(**event)
        elif kind == "progress":
            ctx.progress(**event)
        elif kind == "log":
            ctx.log(str(event.pop("message", "")), **event)
        else:
            ctx.job.log.append(kind, **event)
        return None

    def _kill_worker(self, job: Job, grace: float | None = None) -> None:
        """SIGTERM the worker's process group, then SIGKILL it after the grace period."""
        proc = self._processes.get(job.id)
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            return
        wait = self.settings.training.cancel_grace_s if grace is None else grace

        def force() -> None:
            try:
                proc.wait(wait)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass

        threading.Thread(target=force, name=f"kill-{job.id}", daemon=True).start()

    def _mirror_run(self, job: Job, status: str) -> None:
        """Keep runs.status (and error, metrics, finish time) in sync with the training job."""
        if not job.ref_id:
            return
        conn = self._conn()
        if status not in TERMINAL_STATUSES:
            conn.execute("UPDATE runs SET status = ? WHERE id = ?", (status, job.ref_id))
            return
        metrics_path = Path(self.settings.paths.runs) / job.ref_id / "metrics.json"
        metrics = metrics_path.read_text(encoding="utf-8") if metrics_path.is_file() else None
        error = job.error
        if error and job.final.get("hint"):
            error = f"{error} ({job.final.get('error_kind', 'error')}). {job.final['hint']}"
        conn.execute(
            "UPDATE runs SET status = ?, finished_at = ?, error = ?, metrics_json = COALESCE(?, metrics_json)"
            " WHERE id = ?",
            (status, _now(), error, metrics, job.ref_id),
        )


# ---- runs and job lookups (the Job manager owns the runs table; routers call these, never SQL) ----


def latest_job_id(settings: Settings, kind: str, ref_id: str) -> str | None:
    """Id of the newest job of `kind` for a run or eval id, or None."""
    row = (
        registry.connect(settings)
        .execute(
            "SELECT id FROM jobs WHERE kind = ? AND ref_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (kind, ref_id),
        )
        .fetchone()
    )
    return row["id"] if row else None


def get_run(settings: Settings, run_id: str) -> Any:
    """The runs row, or None for an unknown or malformed id."""
    if not JOB_ID_PATTERN.match(run_id or ""):
        return None
    return registry.connect(settings).execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()


def list_runs(settings: Settings, dataset_id: str | None = None) -> list[Any]:
    """Every run, newest first, optionally for one dataset."""
    sql, params = "SELECT * FROM runs", ()
    if dataset_id:
        sql, params = sql + " WHERE dataset_id = ?", (dataset_id,)
    sql += " ORDER BY created_at DESC, rowid DESC"
    return registry.connect(settings).execute(sql, params).fetchall()


def finished_runs(settings: Settings, statuses: tuple[str, ...]) -> list[Any]:
    """Runs whose status is one of `statuses`, most recently finished first."""
    return (
        registry.connect(settings)
        .execute(
            "SELECT id, dataset_id, base_model, status, metrics_json, created_at, finished_at FROM runs"
            f" WHERE status IN ({','.join('?' * len(statuses))})"
            " ORDER BY COALESCE(finished_at, created_at) DESC, id",
            statuses,
        )
        .fetchall()
    )


def training_running(settings: Settings) -> bool:
    """True when a training run is running according to the registry."""
    row = registry.connect(settings).execute("SELECT 1 FROM runs WHERE status = 'running' LIMIT 1").fetchone()
    return row is not None


def insert_run(settings: Settings, dataset_id: str, base_model: str, config: dict[str, Any]) -> str:
    """Insert a queued run row (not yet in the training queue); returns the run id."""
    run_id = uuid.uuid4().hex[:12]
    registry.connect(settings).execute(
        "INSERT INTO runs (id, dataset_id, base_model, status, config_json, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (run_id, dataset_id, base_model, "queued", json.dumps(config), _now()),
    )
    return run_id


def create_run(manager: JobManager, dataset_id: str, base_model: str, config: dict[str, Any]) -> str:
    """Insert a queued run and hand it to the training queue; returns the run id."""
    run_id = insert_run(manager.settings, dataset_id, base_model, config)
    manager.submit_training(run_id)
    return run_id


def active_job_id(settings: Settings, kind: str, ref_id: str, statuses: tuple[str, ...]) -> str | None:
    """Id of the newest job of `kind` for `ref_id` whose status is one of `statuses`, or None."""
    marks = ",".join("?" * len(statuses))
    row = (
        registry.connect(settings)
        .execute(
            f"SELECT id FROM jobs WHERE kind = ? AND ref_id = ? AND status IN ({marks})"
            " ORDER BY created_at DESC LIMIT 1",
            (kind, ref_id, *statuses),
        )
        .fetchone()
    )
    return row["id"] if row else None


# ---- evals table (owned by the Job manager; the Eval job owns only data/reports/<eval_id>/) ----


def create_eval_record(
    settings: Settings, eval_id: str, dataset_id: str, model_ids: list[str], metrics_path: Path
) -> None:
    """Insert a queued eval."""
    registry.connect(settings).execute(
        "INSERT INTO evals (id, dataset_id, model_ids, status, created_at, metrics_path)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (eval_id, dataset_id, json.dumps(model_ids), "queued", _now(), str(metrics_path)),
    )


def set_eval_status(settings: Settings, eval_id: str, status: str) -> None:
    """Mirror an eval job's status into evals.status."""
    registry.connect(settings).execute("UPDATE evals SET status = ? WHERE id = ?", (status, eval_id))


def get_eval(settings: Settings, eval_id: str) -> Any:
    """The evals row, or None for an unknown id."""
    return registry.connect(settings).execute("SELECT * FROM evals WHERE id = ?", (eval_id,)).fetchone()


def list_evals(settings: Settings) -> list[Any]:
    """Every eval, newest first."""
    return registry.connect(settings).execute("SELECT * FROM evals ORDER BY created_at DESC, id").fetchall()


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
