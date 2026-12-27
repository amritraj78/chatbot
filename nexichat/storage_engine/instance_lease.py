"""Rolling-deploy distributed leader lease (async Motor + sync fallback, expiry-aware, DB-verified fencing token)."""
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
from nexichat.database.mongo_concurrency_core import lease_allow_in_memory_self_elect, lease_release_mongo_async, lease_release_mongo_sync, lease_try_acquire_mongo_async, lease_try_acquire_mongo_sync
logger = logging.getLogger(__name__)
_DEFAULT_LEASE_TTL_S = 90.0
_SINGLE_INSTANCE_BANNER_FLAG = [False]


class InstanceLeaderLease:
    """Distributed leader lease backed by MongoDB atomic find_one_and_update (expiry-aware, DB-checked fencing token)."""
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
        self._config_mismatch: bool = False
        self._config_fingerprint: str = ""
        self._remote_config_fingerprint: str = ""
        self._index_guard_failed: bool = False
        self._index_guard_reason: str = ""
        self._last_standby_diag_ts: float = 0.0
        self._last_standby_diag_sig: str = ""
    def set_config_mismatch(self, mismatch: bool, *, local_fp: str = "", remote_fp: str = "") -> None:
        with self._lock:
            self._config_mismatch = bool(mismatch)
            if local_fp:
                self._config_fingerprint = str(local_fp)
            if remote_fp:
                self._remote_config_fingerprint = str(remote_fp)
        if mismatch:
            self.force_step_down(f"config_mismatch(local={local_fp},remote={remote_fp})")
    def set_index_guard_failed(self, failed: bool, reason: str = "") -> None:
        with self._lock:
            self._index_guard_failed = bool(failed)
            self._index_guard_reason = str(reason or "")[:120]
        if failed:
            self.force_step_down(f"unique_index_failed:{self._index_guard_reason}")
    def _is_leadership_blocked(self) -> Optional[str]:
        with self._lock:
            if self._config_mismatch:
                return f"config_mismatch(local={self._config_fingerprint},remote={self._remote_config_fingerprint})"
            if self._index_guard_failed:
                return f"unique_index_failed:{self._index_guard_reason}"
        return None
    def add_state_listener(self, callback: Callable[[bool], None]) -> None:
        if callable(callback):
            with self._lock:
                if callback not in self._state_listeners:
                    self._state_listeners.append(callback)
    def remove_state_listener(self, callback: Callable[[bool], None]) -> None:
        with self._lock:
            if callback in self._state_listeners:
                self._state_listeners.remove(callback)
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
            self._is_leader, self._last_renewed_mono = False, 0.0
            if reason:
                self._last_error = str(reason)[:120]
        if changed:
            self._notify_state_listeners(False)
    def force_step_down(self, reason: str = "lease_lost") -> None:
        self._step_down_local(reason)
    @property
    def is_leader(self) -> bool:
        lost = False
        with self._lock:
            if self._config_mismatch or self._index_guard_failed:
                if self._is_leader:
                    self._is_leader, self._last_renewed_mono, lost = False, 0.0, True
                else:
                    return False
            elif not self._is_leader:
                return False
            elif self._last_renewed_mono <= 0.0 or (time.monotonic() - self._last_renewed_mono) > self.ttl_s:
                self._is_leader, lost = False, True
            else:
                return True
        if lost:
            self._notify_state_listeners(False)
        return False
    @property
    def fencing_token(self) -> int:
        with self._lock:
            return int(self._fencing_token)
    def check_fencing_token(self, expected_token: Optional[int] = None, *, mongo_db: Any = None) -> bool:
        if self._is_leadership_blocked():
            return False
        if mongo_db is not None and not self._is_in_memory_db(mongo_db):
            return self.verify_fencing_from_db_sync(mongo_db, expected_token=expected_token)
        with self._lock:
            if self.is_leader:
                return expected_token is None or int(self._fencing_token) == int(expected_token)
            if not self._holder_id and self._fencing_token == 0:
                return False if (expected_token is not None and int(expected_token) != 0) else self._allow_in_memory_self_elect(None)
            return False
    def verify_fencing_from_db_sync(self, mongo_db: Any, *, expected_token: Optional[int] = None) -> bool:
        if self._is_leadership_blocked():
            return False
        if self._is_in_memory_db(mongo_db):
            return self.check_fencing_token(expected_token=expected_token)
        try:
            doc = mongo_db["instance_leases"].find_one({"_id": self.lease_name})
            if inspect.isawaitable(doc):
                if hasattr(doc, "close"):
                    doc.close()
                return False
            return self._validate_remote_lease_doc(doc, expected_token=expected_token)
        except Exception as exc:
            return self._handle_db_error(exc)
    async def verify_fencing_from_db_async(self, mongo_db: Any, *, expected_token: Optional[int] = None, timeout_s: float = 3.0) -> bool:
        if self._is_leadership_blocked():
            return False
        if self._is_in_memory_db(mongo_db):
            return self.check_fencing_token(expected_token=expected_token)
        try:
            res = mongo_db["instance_leases"].find_one({"_id": self.lease_name})
            doc = await asyncio.wait_for(res, timeout=timeout_s) if inspect.isawaitable(res) else res
            return self._validate_remote_lease_doc(doc, expected_token=expected_token)
        except Exception as exc:
            return self._handle_db_error(exc)
    def _validate_remote_lease_doc(self, doc: Any, *, expected_token: Optional[int] = None) -> bool:
        if not isinstance(doc, dict):
            self.force_step_down("lease_doc_missing")
            return False
        owner, exp, tok = str(doc.get("owner") or ""), float(doc.get("expires_at") or 0.0), int(doc.get("fencing_token") or 0)
        if owner != self.instance_id or exp <= time.time():
            self.force_step_down(f"lease_fenced(owner={owner[:24]})")
            return False
        if expected_token is not None and tok != int(expected_token):
            self.force_step_down(f"token_mismatch(remote={tok},expected={expected_token})")
            return False
        with self._lock:
            self._fencing_token, self._holder_id = tok, owner
        return True
    @property
    def renew_interval_s(self) -> float:
        return max(5.0, self.ttl_s / 3.0)
    @staticmethod
    def _is_in_memory_db(mongo_db: Any) -> bool:
        return mongo_db is None or "inmemory" in type(mongo_db).__name__.lower()
    @staticmethod
    def _allow_in_memory_self_elect(mongo_db: Any) -> bool:
        return lease_allow_in_memory_self_elect(mongo_db, banner_flag=_SINGLE_INSTANCE_BANNER_FLAG, log=logger)
    def _log_standby_diag_throttled(self, sig: str, msg: str, *args: Any, min_interval_s: float = 300.0) -> None:
        now_m = time.monotonic()
        with self._lock:
            if sig == self._last_standby_diag_sig and (now_m - self._last_standby_diag_ts) < max(30.0, min_interval_s):
                return
            self._last_standby_diag_sig = sig
            self._last_standby_diag_ts = now_m
        logger.warning(msg, *args)
    def _record_standby_holder(
        self,
        *,
        owner: str,
        rem_s: float,
        exp: Any = None,
        upd: Any = None,
        tok: int = 0,
        reason: str = "",
    ) -> None:
        reason_str = reason or f"held_by={owner[:36]}(rem={rem_s:.0f}s,tok={int(tok or 0)})"
        self._step_down_local(reason_str)
        with self._lock:
            if owner:
                self._holder_id = owner
            if tok:
                self._fencing_token = max(self._fencing_token, int(tok))
        self._log_standby_diag_throttled(
            f"holder:{owner}:{int(tok or 0)}",
            "InstanceLeaderLease STANDBY: holder=%s rem=%.1fs tok=%d exp=%s upd=%s self=%s",
            owner or "<none>",
            rem_s,
            int(tok or 0),
            exp,
            upd,
            self.instance_id,
        )
    def _acquire_in_memory(self, mongo_db: Any, now: float) -> bool:
        blocked = self._is_leadership_blocked()
        if blocked or not self._allow_in_memory_self_elect(mongo_db):
            reason = blocked or "in-memory fallback fail-closed (MONGO_URL configured)"
            self._step_down_local(reason)
            self._log_standby_diag_throttled(
                f"inmem:{reason}",
                "InstanceLeaderLease STANDBY (in-memory fail-closed): db=%s reason=%s self=%s",
                type(mongo_db).__name__ if mongo_db is not None else "None",
                reason,
                self.instance_id,
            )
            return False
        with self._lock:
            changed = not self._is_leader
            self._is_leader, self._holder_id, self._last_renewed_ts, self._last_renewed_mono, self._last_error = True, self.instance_id, now, time.monotonic(), ""
            if changed:
                self._fencing_token += 1
        if changed:
            self._notify_state_listeners(True)
        return True
    def _max_valid_lease_skew(self) -> float:
        return max(300.0, self.ttl_s * 4.0)
    def _renewal_args(self, now: float) -> tuple[dict, dict]:
        return {"_id": self.lease_name, "owner": self.instance_id, "expires_at": {"$gt": now}}, {"$set": {"expires_at": now + self.ttl_s, "updated_at": now}}
    def _acquire_args(self, now: float) -> tuple[dict, dict]:
        max_future_exp = now + self._max_valid_lease_skew()
        stale_upd_cutoff = now - max(self.ttl_s * 2.0, 180.0)
        return (
            {
                "_id": self.lease_name,
                "$or": [
                    {"owner": ""},
                    {"owner": {"$exists": False}},
                    {"expires_at": {"$exists": False}},
                    {"expires_at": {"$lte": now}},
                    {"expires_at": {"$gt": max_future_exp}},
                    {"updated_at": {"$lt": stale_upd_cutoff}},
                    {"owner": self.instance_id},
                ],
            },
            {"$set": {"owner": self.instance_id, "expires_at": now + self.ttl_s, "updated_at": now}, "$inc": {"fencing_token": 1}},
        )
    def _apply_doc_result(self, doc: Any, now: float) -> bool:
        owner = str((doc or {}).get("owner") or "") if isinstance(doc, dict) else ""
        won, token = owner == self.instance_id, int((doc or {}).get("fencing_token") or 0) if isinstance(doc, dict) else 0
        with self._lock:
            changed = self._is_leader != won
            self._is_leader, self._holder_id, self._last_error = won, owner or self._holder_id, ""
            if won:
                self._last_renewed_ts, self._last_renewed_mono, self._fencing_token = now, time.monotonic(), max(self._fencing_token, token)
            else:
                self._last_renewed_mono = 0.0
        if changed:
            self._notify_state_listeners(won)
        return won
    def _handle_db_error(self, exc: Exception) -> bool:
        self._step_down_local(f"{type(exc).__name__}: {str(exc)[:120]}")
        if "duplicate" not in str(exc).lower() and "e11000" not in str(exc).lower():
            logger.warning("InstanceLeaderLease fail-closed on DB error: %s", self._last_error)
        return False
    async def try_acquire_or_renew_async(self, mongo_db: Any = None, *, now_ts: Optional[float] = None, timeout_s: float = 5.0) -> bool:
        now, blocked = time.time() if now_ts is None else float(now_ts), self._is_leadership_blocked()
        if blocked:
            self._step_down_local(blocked)
            self._log_standby_diag_throttled(f"blocked:{blocked}", "InstanceLeaderLease STANDBY (blocked): %s self=%s", blocked, self.instance_id)
            return False
        return self._acquire_in_memory(mongo_db, now) if self._is_in_memory_db(mongo_db) else await lease_try_acquire_mongo_async(self, mongo_db, now, timeout_s)
    def try_acquire_or_renew(self, mongo_db: Any = None, *, now_ts: Optional[float] = None) -> bool:
        now, blocked = time.time() if now_ts is None else float(now_ts), self._is_leadership_blocked()
        if blocked:
            self._step_down_local(blocked)
            self._log_standby_diag_throttled(f"blocked:{blocked}", "InstanceLeaderLease STANDBY (blocked): %s self=%s", blocked, self.instance_id)
            return False
        return self._acquire_in_memory(mongo_db, now) if self._is_in_memory_db(mongo_db) else lease_try_acquire_mongo_sync(self, mongo_db, now)
    async def release_async(self, mongo_db: Any = None, *, timeout_s: float = 4.0) -> bool:
        self._step_down_local()
        return True if self._is_in_memory_db(mongo_db) else await lease_release_mongo_async(self, mongo_db, timeout_s)
    def release(self, mongo_db: Any = None) -> bool:
        self._step_down_local()
        return True if self._is_in_memory_db(mongo_db) else lease_release_mongo_sync(self, mongo_db)
    async def run_renewal_loop(self, mongo_db_getter: Any, stop_event: Optional[asyncio.Event] = None) -> None:
        while True:
            if stop_event is not None and stop_event.is_set():
                return
            await asyncio.sleep(self.renew_interval_s)
            if stop_event is not None and stop_event.is_set():
                return
            try:
                await self.try_acquire_or_renew_async(mongo_db_getter() if callable(mongo_db_getter) else mongo_db_getter)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._handle_db_error(exc)
    def snapshot(self) -> Dict[str, Any]:
        leader_now = self.is_leader
        with self._lock:
            return {"lease_name": self.lease_name, "instance_id": self.instance_id, "is_leader": leader_now, "holder_id": self._holder_id, "ttl_s": self.ttl_s, "fencing_token": self._fencing_token, "last_renewed_ts": round(self._last_renewed_ts, 2), "last_error": self._last_error, "config_mismatch": self._config_mismatch, "config_fingerprint": self._config_fingerprint, "index_guard_failed": self._index_guard_failed}


instance_leader_lease = InstanceLeaderLease()
from nexichat.database.mongo_concurrency_core import on_leader_acquired_reset_caches as _on_leader_reset
instance_leader_lease.add_state_listener(_on_leader_reset)
