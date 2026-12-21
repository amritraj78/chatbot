"""NexiCore Framework — Lightweight Async Event Bus for decoupled pub/sub telemetry."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional

logger = logging.getLogger("nexichat.framework.events")


class AsyncEventBus:
    """Error-isolated async/sync pub-sub bus with wildcard listeners & bounded history."""

    def __init__(self, *, history_limit: int = 100):
        self._subscribers: Dict[str, List[Callable[..., Any]]] = {}
        self._history: Deque[Dict[str, Any]] = deque(maxlen=max(10, int(history_limit)))
        self._emitted_total: int = 0
        self._errors_total: int = 0

    def subscribe(self, topic: str, handler: Callable[..., Any]) -> Callable[..., Any]:
        """Register a sync or async subscriber for `topic` (or '*' for all events)."""
        key = str(topic or "*").strip()
        bucket = self._subscribers.setdefault(key, [])
        if handler not in bucket:
            bucket.append(handler)
        return handler

    def unsubscribe(self, topic: str, handler: Callable[..., Any]) -> bool:
        """Remove a previously registered subscriber."""
        key = str(topic or "*").strip()
        bucket = self._subscribers.get(key)
        if not bucket or handler not in bucket:
            return False
        bucket.remove(handler)
        return True

    async def emit(self, topic: str, payload: Optional[Dict[str, Any]] = None) -> int:
        """Emit an event to exact + wildcard subscribers without letting one failure break others."""
        key = str(topic or "unknown").strip()
        data = dict(payload or {})
        self._emitted_total += 1
        self._history.append({"topic": key, "ts": time.time(), "keys": list(data.keys())[:8]})

        targets = list(self._subscribers.get(key, []))
        if key != "*":
            targets.extend(self._subscribers.get("*", []))

        delivered = 0
        for fn in targets:
            try:
                res = fn(key, data)
                if asyncio.iscoroutine(res):
                    await res
                delivered += 1
            except Exception as ex:
                self._errors_total += 1
                logger.debug("EventBus subscriber error on '%s': %s", key, ex)
        return delivered

    def emit_sync_record(self, topic: str, payload: Optional[Dict[str, Any]] = None) -> None:
        """Record a lightweight event synchronously (for sync hooks like watchdog/health)."""
        key = str(topic or "unknown").strip()
        data = dict(payload or {})
        self._emitted_total += 1
        self._history.append({"topic": key, "ts": time.time(), "keys": list(data.keys())[:8]})

    def get_stats(self) -> Dict[str, Any]:
        """Return compact bus stats for diagnostics and /framework."""
        sub_count = sum(len(v) for v in self._subscribers.values())
        return {
            "topics": len(self._subscribers),
            "subscribers": sub_count,
            "emitted_total": self._emitted_total,
            "subscriber_errors": self._errors_total,
            "recent_events": list(self._history)[-5:],
        }


event_bus = AsyncEventBus(history_limit=100)
