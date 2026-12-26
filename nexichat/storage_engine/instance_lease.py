"""Rolling-deploy distributed leader lease (async Motor + sync fallback, expiry-aware, fencing token)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import socket
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)
_DEFAULT_LEASE_TTL_S = 90.0
_SINGLE_INSTANCE_BANNER_LOGGED = False


class InstanceLeaderLease:
    """Distributed leader lease backed by MongoDB atomic find_one_and_update (expiry-aware, fencing token)."""

    def __init__(self, lease_name: str = "nexichat_primary_worker", *, ttl_s: float = _DEFAULT_LEASE_TTL_S, instance_id: Optional[str] = None) -> None:
        self.lease_name = str(lease_name or "nexichat_primary_worker")
        self.ttl_s = max(15.0, float(ttl_s))
        self.instance_id = instance_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._lock = threading.RLock()
        self._is_leader: bool = False
        self._last_renewed_ts: float = 0.0
        self._last_renewed_mono: float = 0.0
        self._fencing_token: int = 0
        self._holder_id: str = ""
        self._last_error: str = ""
        self._state_listeners: List[Callable[[bool], None]] = []

    def add_state_listener(self, callback: Callable[[bool], None]) -> None:
        """Register immediate callback invoked whenever leadership flips (0s lease-loss notification)."""
        if not callable(callback):
            return
        with self._lock:
            if callback not in self._state_listeners:
                self._state_listeners.append(callback)

    def remove_state_listener(self, callback: Callable[[bool], None]) -> None:
        with self._lock:
            try:
                self._state_listeners.remove(callback)
            except ValueError:
                pass

    def _notify_state_listeners(self, is_leader: bool) -> None:
        with self._lock:
            listeners = list(self._state_listeners)
        for cb in listeners:
            try:
                cb(bool(is_leader))
            except Exception:
                logger.debug("InstanceLeaderLease state listener error", exc_info=True)

    def _step_down_local(self, reason: str = "") -> None:
        with self._lock:
            changed = bool(self._is_leader)
            self._is_leader = False
            self._last_renewed_mono = 0.0
            if reason:
                self._last_error = str(reason)[:120]
        if changed:
            self._notify_state_listeners(False)

    def force_step_down(self, reason: str = "lease_lost") -> None:
        """Immediately step down from leadership and notify all listeners with zero delay."""
        self._step_down_local(reason)

    @property
    def is_leader(self) -> bool:
        """Return True only when this instance holds an unexpired lease (A2, N4-46)."""
        lost = False
        with self._lock:
            if not self._is_leader:
                return False
            if self._last_renewed_mono <= 0.0 or (time.monotonic() - self._last_renewed_mono) > self.ttl_s:
                self._is_leader = False
                lost = True
            else:
                return True
        if lost:
            self._notify_state_listeners(False)
        return False

    @property
    def fencing_token(self) -> int:
        with self._lock:
            return int(self._fencing_token)

    def check_fencing_token(self, expected_token: Optional[int] = None) -> bool:
        """Verify this instance holds a valid, unfenced leader lease before critical writes (N4-4)."""
        with self._lock:
            if self.is_leader:
                return expected_token is None or int(self._fencing_token) == int(expected_token)
            if not self._holder_id and self._fencing_token == 0:
                if expected_token is not None and int(expected_token) != 0:
                    return False
                return self._allow_in_memory_self_elect(None)
            return False

    @property
    def renew_interval_s(self) -> float:
        return max(5.0, self.ttl_s / 3.0)

    @staticmethod
    def _is_in_memory_db(mongo_db: Any) -> bool:
        return mongo_db is None or "inmemory" in type(mongo_db).__name__.lower()

    @staticmethod
    def _allow_in_memory_self_elect(mongo_db: Any) -> bool:
        """Fail closed if MongoDB is configured unless explicit single-instance mode is enabled (A2, N4-4)."""
        global _SINGLE_INSTANCE_BANNER_LOGGED
        from nexichat.storage_engine.shard_helpers import has_any_mongo_env_configured
        single = (os.getenv("SINGLE_INSTANCE_MODE") or "").strip().lower()
        explicit = (os.getenv("ALLOW_IN_MEMORY_LEADER") or "").strip().lower()
        if single in ("1", "true", "yes") or explicit in ("1", "true", "yes"):
            if not _SINGLE_INSTANCE_BANNER_LOGGED:
                _SINGLE_INSTANCE_BANNER_LOGGED = True
                logger.warning("SINGLE-INSTANCE MODE ACTIVE: leader lease fencing bypassed by explicit configuration (N4-4).")
            return True
        if explicit in ("0", "false", "no") or single in ("0", "false", "no"):
            return False
        return not has_any_mongo_env_configured()

    def _acquire_in_memory(self, mongo_db: Any, now: float) -> bool:
        if not self._allow_in_memory_self_elect(mongo_db):
            self._step_down_local("in-memory fallback fail-closed (MONGO_URL configured)")
            return False
        with self._lock:
            changed = not self._is_leader
            self._is_leader = True
            self._holder_id = self.instance_id
            self._last_renewed_ts = now
            self._last_renewed_mono = time.monotonic()
            self._fencing_token += 1
            self._last_error = ""
        if changed:
            self._notify_state_listeners(True)
        return True

    def _query_and_update_args(self, now: float) -> tuple[dict, dict]:
        filt = {"_id": self.lease_name, "$or": [{"owner": self.instance_id}, {"expires_at": {"$lte": now}}]}
        upd = {"$set": {"owner": self.instance_id, "expires_at": now + self.ttl_s, "updated_at": now}, "$inc": {"fencing_token": 1}}
        return filt, upd

    def _apply_doc_result(self, doc: Any, now: float) -> bool:
        owner = str((doc or {}).get("owner") or "") if isinstance(doc, dict) else ""
        won = owner == self.instance_id
        token = int((doc or {}).get("fencing_token") or 0) if isinstance(doc, dict) else 0
        with self._lock:
            changed = (self._is_leader != won)
            self._is_leader = won
            self._holder_id = owner or self._holder_id
            self._last_error = ""
            if won:
                self._last_renewed_ts = now
                self._last_renewed_mono = time.monotonic()
                self._fencing_token = max(self._fencing_token, token)
            else:
                self._last_renewed_mono = 0.0
        if changed:
            self._notify_state_listeners(won)
        return won

    def _handle_db_error(self, exc: Exception) -> bool:
        err_low = str(exc).lower()
        self._step_down_local(f"{type(exc).__name__}: {str(exc)[:120]}")
        if "duplicate" not in err_low and "e11000" not in err_low:
            logger.warning("InstanceLeaderLease fail-closed on DB error: %s", self._last_error)
        return False

    async def try_acquire_or_renew_async(self, mongo_db: Any = None, *, now_ts: Optional[float] = None, timeout_s: float = 5.0) -> bool:
        """Async leader acquisition/renewal supporting Motor async DBs and fail-closed error handling."""
        now = time.time() if now_ts is None else float(now_ts)
        if self._is_in_memory_db(mongo_db):
            return self._acquire_in_memory(mongo_db, now)
        filt, upd = self._query_and_update_args(now)
        try:
            coll = mongo_db["instance_leases"]
            if not hasattr(coll, "find_one_and_update"):
                raise RuntimeError("instance_leases collection missing find_one_and_update")
            res = coll.find_one_and_update(filt, upd, upsert=True, return_document=True)
            doc = await asyncio.wait_for(res, timeout=timeout_s) if inspect.isawaitable(res) else res
            return self._apply_doc_result(doc, now)
        except Exception as exc:
            return self._handle_db_error(exc)

    def try_acquire_or_renew(self, mongo_db: Any = None, *, now_ts: Optional[float] = None) -> bool:
        """Sync leader acquisition/renewal for PyMongo sync DBs; fails closed on DB error or async Motor."""
        now = time.time() if now_ts is None else float(now_ts)
        if self._is_in_memory_db(mongo_db):
            return self._acquire_in_memory(mongo_db, now)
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
        self._step_down_local()
        if self._is_in_memory_db(mongo_db):
            return True
        try:
            coll = mongo_db["instance_leases"]
            res = coll.update_one({"_id": self.lease_name, "owner": self.instance_id}, {"$set": {"expires_at": 0.0, "owner": "", "released_at": time.time()}}) if hasattr(coll, "update_one") else coll.delete_one({"_id": self.lease_name, "owner": self.instance_id})
            if inspect.isawaitable(res):
                await asyncio.wait_for(res, timeout=timeout_s)
            return True
        except Exception:
            return False

    def release(self, mongo_db: Any = None) -> bool:
        """Sync release for PyMongo sync DBs."""
        self._step_down_local()
        if self._is_in_memory_db(mongo_db):
            return True
        try:
            coll = mongo_db["instance_leases"]
            res = coll.update_one({"_id": self.lease_name, "owner": self.instance_id}, {"$set": {"expires_at": 0.0, "owner": "", "released_at": time.time()}}) if hasattr(coll, "update_one") else coll.delete_one({"_id": self.lease_name, "owner": self.instance_id})
            if inspect.isawaitable(res) and hasattr(res, "close"):
                res.close()
                return False
            return True
        except Exception:
            return False

    async def run_renewal_loop(self, mongo_db_getter: Any, stop_event: Optional[asyncio.Event] = None) -> None:
        """Periodically renew lease every TTL/3 using a live DB getter until cancelled or stopped (N4-4)."""
        interval = self.renew_interval_s
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            await asyncio.sleep(interval)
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
        leader_now = self.is_leader
        with self._lock:
            return {"lease_name": self.lease_name, "instance_id": self.instance_id, "is_leader": leader_now, "holder_id": self._holder_id, "ttl_s": self.ttl_s, "fencing_token": self._fencing_token, "last_renewed_ts": round(self._last_renewed_ts, 2), "last_error": self._last_error}


instance_leader_lease = InstanceLeaderLease()
