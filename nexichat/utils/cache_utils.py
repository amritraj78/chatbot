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


class _RefLockEntry:
    __slots__ = ("lock", "refs")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.refs = 0


class _AcquireContext:
    __slots__ = ("_registry", "_bucket", "_key", "_entry")

    def __init__(self, registry: "LoopLockRegistry", bucket: OrderedDict, key: Any, entry: _RefLockEntry) -> None:
        self._registry = registry
        self._bucket = bucket
        self._key = key
        self._entry = entry

    async def __aenter__(self) -> asyncio.Lock:
        self._entry.refs += 1
        try:
            await self._entry.lock.acquire()
        except (Exception, asyncio.CancelledError):
            self._entry.refs = max(0, self._entry.refs - 1)
            self._registry._evict_idle(self._bucket)
            raise
        return self._entry.lock

    async def __aexit__(self, exc_type, exc, tb) -> None:
        try:
            if self._entry.lock.locked():
                self._entry.lock.release()
        finally:
            self._entry.refs = max(0, self._entry.refs - 1)
            self._registry._evict_idle(self._bucket)


class LoopLockRegistry:
    """Event-loop-scoped, refcounted asyncio.Lock registry that NEVER evicts locked or waited locks (A30)."""

    def __init__(self, max_per_loop: int = 2000, *, max_entries: int | None = None):
        cap = max_entries if max_entries is not None else max_per_loop
        self._max_per_loop = max(16, int(cap))
        self._by_loop: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, OrderedDict]" = weakref.WeakKeyDictionary()
        self._fallback: OrderedDict = OrderedDict()

    def _get_bucket(self) -> OrderedDict:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return self._fallback
        bucket = self._by_loop.get(loop)
        if bucket is None:
            bucket = OrderedDict()
            self._by_loop[loop] = bucket
        return bucket

    def _evict_idle(self, bucket: OrderedDict) -> None:
        if len(bucket) <= self._max_per_loop:
            return
        to_remove = []
        excess = len(bucket) - self._max_per_loop
        for k, entry in bucket.items():
            if len(to_remove) >= excess:
                break
            if entry.refs <= 0 and not entry.lock.locked():
                to_remove.append(k)
        for k in to_remove:
            bucket.pop(k, None)

    def _get_entry(self, key: Any) -> tuple[OrderedDict, _RefLockEntry]:
        bucket = self._get_bucket()
        entry = bucket.get(key)
        if entry is None:
            entry = _RefLockEntry()
            bucket[key] = entry
            self._evict_idle(bucket)
        else:
            bucket.move_to_end(key)
        return bucket, entry

    def get_lock(self, key: Any) -> asyncio.Lock:
        _bucket, entry = self._get_entry(key)
        return entry.lock

    def acquire(self, key: Any) -> _AcquireContext:
        """Async context manager that refcounts holders & waiters so active locks are never evicted."""
        bucket, entry = self._get_entry(key)
        return _AcquireContext(self, bucket, key, entry)

    def get(self, key: Any, default: Any = None) -> Any:
        bucket = self._get_bucket()
        entry = bucket.get(key)
        return entry.lock if entry is not None else default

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
