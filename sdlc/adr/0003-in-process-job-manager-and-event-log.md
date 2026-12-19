# ADR-0003: In-process job manager with threads and a replayable event log

Status: accepted
Date: 2026-12-19 · Change: sdlc/changes/2026-12-19-ocr-studio

## Context
There are three long-running activities: training (a subprocess), evaluation (sequential predictions) and
auto-labelling (concurrent Claude calls, pausable and resumable). All of them stream progress over SSE. One
training run at a time, the others queue. Single user, single process, no distributed queue (out of scope).
SSE clients can connect late (page reload) or reconnect.

## Options considered
1. **One job manager singleton in the server process.**
   - Eval and autolabel run in `threading.Thread`s. Training uses a FIFO with one slot plus a stdout reader
     thread.
   - Progress goes to a per-job append-only event list with `seq` numbers. SSE handlers replay from
     `Last-Event-ID` and tail by polling every 200 ms.
   - Simple and thread-safe, and late subscribers get history. The cost is polling latency of 200 ms or less.
2. **asyncio tasks plus `asyncio.Queue` pub/sub per subscriber.** Low latency, but MLX generation, PyMuPDF and the
   OpenAI SDK sync client are blocking, so they would need `to_thread` anyway. Fan-out queues drop history for
   late subscribers, and producers in threads need `call_soon_threadsafe` plumbing.
3. **FastAPI `BackgroundTasks`.** Runs after the response with no handle for pause or cancel, no queueing and no
   progress model.
4. **Celery/RQ/Redis or a separate worker service.** Durable and scalable, but out of scope. It adds services and
   breaks `python run.py`.

## Decision
Option 1.
- `core/jobs.py` holds the training queue, active job threads with `pause`/`cancel` `threading.Event`s, and an
  `EventLog` per job: a list of events, `seq` numbers and a `threading.Condition`.
- `jobs.event_log_max` caps memory. Old `log` lines are dropped first, and `metric`/`status` events are kept.
- Every status change is mirrored to SQLite (`runs`, `evals`, `jobs.progress_json`). SQLite and files are the
  durable truth, and the event log is only a live view.
- Autolabel uses a `ThreadPoolExecutor(autolabel.concurrency)` inside its job thread.
- Eval runs documents sequentially so its latency numbers stay honest.
- At startup:
  - stale `running` training runs and evals become `failed`
  - `running` autolabel jobs become `paused` (resumable, because rows are committed one by one)
  - `queued` runs are re-enqueued

## Consequences
- No new infrastructure. Everything is testable with TestClient and the mock layer.
- SSE history is lost on restart (the UI then reads final state from REST). That is acceptable for a local tool.
- Eval and autolabel can run at the same time as training. Contention for local MLX is handled by ADR-0008.
- Threads share the GIL. That is fine, because the heavy work is I/O or native (MLX, PyMuPDF).

## Revisit when
- Jobs must survive restarts with full logs, or several users share one server.
- Polling latency becomes visible (then switch to `asyncio.Event` notified through `call_soon_threadsafe`).
