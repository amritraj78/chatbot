"""Bounded LRU cache & event-loop-safe asyncio.Lock helpers for 512MB Koyeb deployments."""

import asyncio
import weakref
from collections import OrderedDict
from typing import Any, Callable, Optional


class BoundedDict(OrderedDict):
    """Memory-bounded LRU dict that automatically evicts oldest entries beyond max_size (N4-22, T4-6)."""

    def __init__(self, max_size: int = 2000, *args: Any, **kwargs: Any):
        self.max_size = max(1, int(max_size))
        self._iter_depth = 0
        super().__init__(*args, **kwargs)
        self._evict_overflow()

    def _evict_overflow(self) -> None:
        while len(self) > self.max_size:
            self.popitem(last=False)

    def __iter__(self):
        self._iter_depth += 1
        try:
            yield from super().__iter__()
        finally:
            self._iter_depth = max(0, self._iter_depth - 1)

    def __getitem__(self, key: Any) -> Any:
        val = super().__getitem__(key)
        if self._iter_depth == 0:
            self.move_to_end(key)
        return val

    def get(self, key: Any, default: Any = None) -> Any:
        if key in self:
            if self._iter_depth == 0:
                self.move_to_end(key)
            return super().__getitem__(key)
        return default

    def copy(self) -> "BoundedDict":
        """Lossless shallow copy preserving order and max_size without mutating LRU order (T4-6)."""
        cloned = BoundedDict(max_size=self.max_size)
        for k, v in super().items():
            OrderedDict.__setitem__(cloned, k, v)
        return cloned

    def __setitem__(self, key: Any, value: Any) -> None:
        if key in self:
            self.move_to_end(key)
        super().__setitem__(key, value)
        self._evict_overflow()

    def setdefault(self, key: Any, default: Any = None) -> Any:
        if key in self:
            self.move_to_end(key)
            return self[key]
        self[key] = default
        return default

    def update(self, *args: Any, **kwargs: Any) -> None:
        if args:
            other = args[0]
            if hasattr(other, "keys"):
                for k in other.keys():
                    self[k] = other[k]
            else:
                for k, v in other:
                    self[k] = v
        for k, v in kwargs.items():
            self[k] = v

    def __ior__(self, other: Any) -> "BoundedDict":
        self.update(other)
        return self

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
    """Event-loop-scoped, refcounted asyncio.Lock registry that NEVER evicts locked or waited locks (A30, N4-22)."""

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

    @staticmethod
    def _has_waiters(lock: asyncio.Lock) -> bool:
        waiters = getattr(lock, "_waiters", None)
        if not waiters:
            return False
        return any(not w.cancelled() for w in waiters)

    def _evict_idle(self, bucket: OrderedDict) -> None:
        if len(bucket) <= self._max_per_loop:
            return
        to_remove = []
        excess = len(bucket) - self._max_per_loop
        for k, entry in bucket.items():
            if len(to_remove) >= excess:
                break
            if entry.refs <= 0 and not entry.lock.locked() and not self._has_waiters(entry.lock):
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
        """Return the raw lock (prefer acquire() for refcounted eviction safety)."""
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


def dispatch_sync_or_async_db_write(
    res,
    *,
    timeout: float = 6.0,
    on_complete: Optional[Callable[[bool], None]] = None,
) -> bool:
    """Handle both sync PyMongo results and async Motor/InMemory coroutines without leaking unawaited coroutines.

    For synchronous writes, calls `on_complete(True)` immediately and returns True.
    For async writes scheduled onto the running loop, calls `on_complete(ok)` ONLY after the
    coroutine finishes (never before), and returns False when `on_complete` is provided so callers
    know the write is still in-flight rather than confirmed (A22).
    """
    import asyncio as _asyncio
    import inspect as _inspect
    if not _inspect.isawaitable(res):
        if on_complete is not None:
            try:
                on_complete(True)
            except Exception:
                pass
        return True
    try:
        loop = _asyncio.get_running_loop()
        task = loop.create_task(_asyncio.wait_for(res, timeout=timeout))

        def _done(t):
            ok = False
            try:
                if not t.cancelled() and t.exception() is None:
                    ok = True
            except Exception:
                ok = False
            if on_complete is not None:
                try:
                    on_complete(ok)
                except Exception:
                    pass

        task.add_done_callback(_done)
        return on_complete is None
    except RuntimeError:
        if hasattr(res, "close"):
            try:
                res.close()
            except Exception:
                pass
        if on_complete is not None:
            try:
                on_complete(False)
            except Exception:
                pass
        return False
