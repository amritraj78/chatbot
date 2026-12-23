"""Bounded LRU cache & event-loop-safe asyncio.Lock helpers for 512MB Koyeb deployments."""

import asyncio
import weakref
from collections import OrderedDict
from typing import Any


class BoundedDict(OrderedDict):
    """Memory-bounded LRU dict that automatically evicts oldest entries beyond max_size."""

    def __init__(self, max_size: int = 2000, *args: Any, **kwargs: Any):
        self.max_size = max(16, int(max_size))
        super().__init__(*args, **kwargs)
        self._evict_overflow()

    def _evict_overflow(self) -> None:
        while len(self) > self.max_size:
            self.popitem(last=False)

    def __setitem__(self, key: Any, value: Any) -> None:
        if key in self:
            self.move_to_end(key)
        super().__setitem__(key, value)
        self._evict_overflow()

    def trim_to(self, target_size: int) -> int:
        """Trim oldest entries down to target_size; returns count removed."""
        removed = 0
        target = max(0, int(target_size))
        while len(self) > target:
            self.popitem(last=False)
            removed += 1
        return removed


class LoopLockRegistry:
    """Event-loop-scoped asyncio.Lock registry that auto-releases locks when loops close."""

    def __init__(self, max_per_loop: int = 2000):
        self._by_loop: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, BoundedDict]" = weakref.WeakKeyDictionary()
        self._fallback: BoundedDict = BoundedDict(max_size=max_per_loop)
        self._max_per_loop = max_per_loop

    def get_lock(self, key: Any) -> asyncio.Lock:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            lock = self._fallback.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._fallback[key] = lock
            return lock

        bucket = self._by_loop.get(loop)
        if bucket is None:
            bucket = BoundedDict(max_size=self._max_per_loop)
            self._by_loop[loop] = bucket
        lock = bucket.get(key)
        if lock is None:
            lock = asyncio.Lock()
            bucket[key] = lock
        return lock

    def get(self, key: Any, default: Any = None) -> Any:
        try:
            loop = asyncio.get_running_loop()
            bucket = self._by_loop.get(loop)
            return bucket.get(key, default) if bucket is not None else default
        except RuntimeError:
            return self._fallback.get(key, default)

    def clear(self) -> None:
        self._by_loop.clear()
        self._fallback.clear()


def stable_method_id(obj, attr: str = "find_one") -> int:
    """Return a stable, GC-safe identity for a method/attribute without allocating a temporary bound method."""
    inst_dict = getattr(obj, "__dict__", None)
    if isinstance(inst_dict, dict) and attr in inst_dict:
        return id(inst_dict[attr])
    return id(getattr(type(obj), attr, None))


def close_if_awaitable(res):
    """If a sync caller accidentally received a coroutine/awaitable from an async DB, close it cleanly."""
    import inspect as _inspect
    if _inspect.isawaitable(res):
        if hasattr(res, "close"):
            try:
                res.close()
            except Exception:
                pass
        return None
    return res


def dispatch_sync_or_async_db_write(res, *, timeout: float = 6.0) -> bool:
    """Handle both sync PyMongo results and async Motor/InMemory coroutines without leaking unawaited coroutines."""
    import asyncio as _asyncio
    import inspect as _inspect
    if not _inspect.isawaitable(res):
        return True
    try:
        loop = _asyncio.get_running_loop()
        task = loop.create_task(_asyncio.wait_for(res, timeout=timeout))
        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
        return True
    except RuntimeError:
        if hasattr(res, "close"):
            try:
                res.close()
            except Exception:
                pass
        return False
