"""Rolling-deploy distributed leader lease (async Motor + sync fallback, fail-closed on DB errors)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import socket
import threading
import time
import uuid
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)
_DEFAULT_LEASE_TTL_S = 90.0


class InstanceLeaderLease:
    """
    Distributed leader election lease backed by MongoDB atomic find_one_and_update.
    - Supports both Motor async collections and PyMongo sync collections.
    - Fails CLOSED on DB errors (never self-elects when MongoDB is configured & failing).
    - Allows local single-instance leadership only when mongo_db is explicitly None or InMemoryDatabase.
    """

    def __init__(
        self,
        lease_name: str = "nexichat_primary_worker",
        *,
        ttl_s: float = _DEFAULT_LEASE_TTL_S,
        instance_id: Optional[str] = None,
    ) -> None:
        self.lease_name = str(lease_name or "nexichat_primary_worker")
        self.ttl_s = max(15.0, float(ttl_s))
        self.instance_id = instance_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._lock = threading.RLock()
        self._is_leader: bool = False
        self._last_renewed_ts: float = 0.0
        self._holder_id: str = ""
        self._last_error: str = ""

    @property
    def is_leader(self) -> bool:
        with self._lock:
            return bool(self._is_leader)

    @property
    def renew_interval_s(self) -> float:
        return max(5.0, self.ttl_s / 3.0)

    @staticmethod
    def _is_in_memory_db(mongo_db: Any) -> bool:
        if mongo_db is None:
            return True
        cls_name = type(mongo_db).__name__.lower()
        return "inmemory" in cls_name

    def _query_and_update_args(self, now: float) -> tuple[dict, dict]:
        expires_at = now + self.ttl_s
        filt = {
            "_id": self.lease_name,
            "$or": [
                {"owner": self.instance_id},
                {"expires_at": {"$lte": now}},
            ],
        }
        upd = {
            "$set": {
                "owner": self.instance_id,
                "expires_at": expires_at,
                "updated_at": now,
            }
        }
        return filt, upd

    def _apply_doc_result(self, doc: Any, now: float) -> bool:
        owner = str((doc or {}).get("owner") or "") if isinstance(doc, dict) else ""
        won = owner == self.instance_id
        with self._lock:
            self._is_leader = won
            self._holder_id = owner or self._holder_id
            self._last_error = ""
            if won:
                self._last_renewed_ts = now
        return won

    def _handle_db_error(self, exc: Exception) -> bool:
        err_low = str(exc).lower()
        with self._lock:
            self._is_leader = False
            self._last_error = f"{type(exc).__name__}: {str(exc)[:120]}"
        if "duplicate" not in err_low and "e11000" not in err_low:
            logger.warning("InstanceLeaderLease fail-closed on DB error: %s", self._last_error)
        return False

    async def try_acquire_or_renew_async(
        self,
        mongo_db: Any = None,
        *,
        now_ts: Optional[float] = None,
        timeout_s: float = 5.0,
    ) -> bool:
        """Async leader acquisition/renewal supporting Motor async DBs and fail-closed error handling."""
        now = time.time() if now_ts is None else float(now_ts)
        if self._is_in_memory_db(mongo_db):
            with self._lock:
                self._is_leader = True
                self._holder_id = self.instance_id
                self._last_renewed_ts = now
                self._last_error = ""
            return True

        filt, upd = self._query_and_update_args(now)
        try:
            coll = mongo_db["instance_leases"]
            if not hasattr(coll, "find_one_and_update"):
                raise RuntimeError("instance_leases collection missing find_one_and_update")
            res = coll.find_one_and_update(filt, upd, upsert=True, return_document=True)
            if inspect.isawaitable(res):
                doc = await asyncio.wait_for(res, timeout=timeout_s)
            else:
                doc = res
            return self._apply_doc_result(doc, now)
        except Exception as exc:
            return self._handle_db_error(exc)

    def try_acquire_or_renew(
        self,
        mongo_db: Any = None,
        *,
        now_ts: Optional[float] = None,
    ) -> bool:
        """Sync leader acquisition/renewal for PyMongo sync DBs; fails closed on DB error or async Motor."""
        now = time.time() if now_ts is None else float(now_ts)
        if self._is_in_memory_db(mongo_db):
            with self._lock:
                self._is_leader = True
                self._holder_id = self.instance_id
                self._last_renewed_ts = now
                self._last_error = ""
            return True

        filt, upd = self._query_and_update_args(now)
        try:
            coll = mongo_db["instance_leases"]
            res = coll.find_one_and_update(filt, upd, upsert=True, return_document=True)
            if inspect.isawaitable(res):
                if hasattr(res, "close"):
                    res.close()
                raise TypeError("Async Motor DB passed to sync try_acquire_or_renew(); use try_acquire_or_renew_async()")
            return self._apply_doc_result(res, now)
        except Exception as exc:
            return self._handle_db_error(exc)

    async def release_async(self, mongo_db: Any = None, *, timeout_s: float = 4.0) -> bool:
        """Release lease asynchronously on graceful shutdown so incoming container takes over immediately."""
        with self._lock:
            self._is_leader = False
        if self._is_in_memory_db(mongo_db):
            return True
        try:
            coll = mongo_db["instance_leases"]
            res = coll.delete_one({"_id": self.lease_name, "owner": self.instance_id})
            if inspect.isawaitable(res):
                await asyncio.wait_for(res, timeout=timeout_s)
            return True
        except Exception:
            return False

    def release(self, mongo_db: Any = None) -> bool:
        """Sync release for PyMongo sync DBs."""
        with self._lock:
            self._is_leader = False
        if self._is_in_memory_db(mongo_db):
            return True
        try:
            coll = mongo_db["instance_leases"]
            res = coll.delete_one({"_id": self.lease_name, "owner": self.instance_id})
            if inspect.isawaitable(res) and hasattr(res, "close"):
                res.close()
                return False
            return True
        except Exception:
            return False

    async def run_renewal_loop(self, mongo_db_getter: Any, stop_event: Optional[asyncio.Event] = None) -> None:
        """Periodically renew lease every TTL/3 until cancelled or stop_event is set."""
        interval = self.renew_interval_s
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            try:
                await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
            if stop_event is not None and stop_event.is_set():
                return
            try:
                db_obj = mongo_db_getter() if callable(mongo_db_getter) else mongo_db_getter
                await self.try_acquire_or_renew_async(db_obj)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._handle_db_error(exc)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "lease_name": self.lease_name,
                "instance_id": self.instance_id,
                "is_leader": self._is_leader,
                "holder_id": self._holder_id,
                "ttl_s": self.ttl_s,
                "last_renewed_ts": round(self._last_renewed_ts, 2),
                "last_error": self._last_error,
            }


instance_leader_lease = InstanceLeaderLease()
