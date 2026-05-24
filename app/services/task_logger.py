"""Task execution log event bus.

Provides per-task publish/subscribe for real-time log streaming via SSE,
with persistence to SQLite for history retrieval.
"""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timezone
from typing import AsyncIterator

logger = logging.getLogger(__name__)

# Per-task subscriber queues: task_id -> list of asyncio.Queue
_subscribers: dict[str, list[asyncio.Queue]] = defaultdict(list)


async def emit(task_id: str, stage: str, message: str) -> None:
    """Emit a log event for a task. Persists to DB and notifies subscribers."""
    from app.services import task_store

    timestamp = datetime.now(timezone.utc).isoformat()
    event = {"task_id": task_id, "timestamp": timestamp, "stage": stage, "message": message}

    # Persist
    try:
        await task_store.insert_task_log(task_id, timestamp, stage, message)
    except Exception as e:
        logger.warning("Failed to persist task log: %s", e)

    # Notify subscribers
    for q in _subscribers.get(task_id, []):
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            pass  # Drop if subscriber is too slow


async def subscribe(task_id: str) -> AsyncIterator[dict]:
    """Subscribe to real-time log events for a task. Yields event dicts."""
    q: asyncio.Queue = asyncio.Queue(maxsize=256)
    _subscribers[task_id].append(q)
    try:
        while True:
            event = await q.get()
            if event is None:
                # Sentinel: task finished
                break
            yield event
    finally:
        _subscribers[task_id].remove(q)
        if not _subscribers[task_id]:
            del _subscribers[task_id]


def notify_task_done(task_id: str) -> None:
    """Send sentinel to all subscribers indicating the task is finished."""
    for q in _subscribers.get(task_id, []):
        try:
            q.put_nowait(None)
        except asyncio.QueueFull:
            pass
