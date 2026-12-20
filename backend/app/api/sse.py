"""Shared SSE stream over a job's event log.

Contract with the frontend (`useEventStream`):
- each event carries `id: <seq>` and JSON `data:` (`{"seq", "type": "progress"|"log"|"metric"|"status"}`);
- a reconnect sends `Last-Event-ID` (header, or `last_event_id` query parameter) and gets only later events;
- the stream ends right after a status event whose status is terminal (done, failed, cancelled).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import Request
from sse_starlette.sse import EventSourceResponse

from app.core.jobs import TERMINAL_STATUSES, EventLog

POLL_INTERVAL_S = 0.2


def last_event_id(request: Request) -> int:
    """The seq the client already has, from the Last-Event-ID header or query parameter (0 if absent)."""
    raw = request.headers.get("last-event-id") or request.query_params.get("last_event_id") or "0"
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def is_terminal(event: dict[str, Any]) -> bool:
    """True for a status event that ends the stream."""
    return event.get("type") == "status" and event.get("status") in TERMINAL_STATUSES


async def event_generator(
    log: EventLog,
    after: int,
    is_disconnected: Callable[[], Any] | None = None,
    poll_interval: float = POLL_INTERVAL_S,
) -> AsyncIterator[dict[str, str]]:
    """Yield SSE messages for events after `after`, tailing the log until a terminal status is sent.

    A Last-Event-ID beyond the log's newest seq (the client saw a log from before a restart that this
    process cannot continue) replays from the start. When the job already ended and the client is at or
    past the newest event, the stream ends at once: with nothing if the client's last event was the
    terminal status, else with the latest status event.
    """
    if after > log.last_seq:
        after = 0
    latest = log.latest_status()
    if latest is not None and is_terminal(latest) and after >= log.last_seq:
        if latest["seq"] != after:
            yield {"id": str(latest["seq"]), "data": json.dumps(latest, default=str)}
        return
    seq = after
    while True:
        events = log.since(seq)
        for event in events:
            seq = event["seq"]
            yield {"id": str(seq), "data": json.dumps(event, default=str)}
            if is_terminal(event):
                return
        if is_disconnected is not None and await is_disconnected():
            return
        await asyncio.sleep(poll_interval)


def event_stream_response(request: Request, log: EventLog, ping_s: float = 15) -> EventSourceResponse:
    """SSE response replaying from Last-Event-ID and ending on terminal status."""
    generator = event_generator(log, last_event_id(request), request.is_disconnected)
    return EventSourceResponse(generator, ping=int(ping_s), headers={"Cache-Control": "no-cache"})
