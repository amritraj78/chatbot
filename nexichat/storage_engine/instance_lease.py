"""Rolling-deploy distributed leader lease to prevent split-brain writes across overlapping instances."""

from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from typing import Any, Dict, Optional

_DEFAULT_LEASE_TTL_S = 90.0


class InstanceLeaderLease:
    """
    Lightweight leader election lease backed by MongoDB atomic find_one_and_update,
    with automatic single-instance local fallback when MongoDB is offline.
    Prevents duplicate background syncs and split-brain writes during Koyeb rolling redeploys.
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
        self._is_leader: bool = True
        self._last_renewed_ts: float = 0.0
        self._holder_id: str = self.instance_id

    @property
    def is_leader(self) -> bool:
        with self._lock:
            return bool(self._is_leader)

    def try_acquire_or_renew(
        self,
        mongo_db: Any = None,
        *,
        now_ts: Optional[float] = None,
    ) -> bool:
        """Atomically acquire or renew leadership; falls back to local leader if MongoDB is unavailable."""
        now = time.time() if now_ts is None else float(now_ts)
        expires_at = now + self.ttl_s
        if mongo_db is None:
            with self._lock:
                self._is_leader = True
                self._holder_id = self.instance_id
                self._last_renewed_ts = now
            return True

        try:
            coll = mongo_db["instance_leases"]
            doc = coll.find_one_and_update(
                {
                    "_id": self.lease_name,
                    "$or": [
                        {"owner": self.instance_id},
                        {"expires_at": {"$lte": now}},
                    ],
                },
                {
                    "$set": {
                        "owner": self.instance_id,
                        "expires_at": expires_at,
                        "updated_at": now,
                    }
                },
                upsert=True,
                return_document=True,
            )
            owner = str((doc or {}).get("owner") or "")
            won = owner == self.instance_id
            with self._lock:
                self._is_leader = won
                self._holder_id = owner or self.instance_id
                if won:
                    self._last_renewed_ts = now
            return won
        except Exception as exc:
            # DuplicateKeyError on upsert means another active instance currently holds an unexpired lease
            err_low = str(exc).lower()
            if "duplicate" in err_low or "e11000" in err_low:
                with self._lock:
                    self._is_leader = False
                return False
            # Transient DB failure -> stay safe in single-instance fallback mode
            with self._lock:
                self._is_leader = True
                self._last_renewed_ts = now
            return True

    def release(self, mongo_db: Any = None) -> bool:
        """Release lease cleanly on graceful shutdown so the incoming container takes over immediately."""
        with self._lock:
            self._is_leader = False
        if mongo_db is None:
            return True
        try:
            coll = mongo_db["instance_leases"]
            coll.delete_one({"_id": self.lease_name, "owner": self.instance_id})
            return True
        except Exception:
            return False

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "lease_name": self.lease_name,
                "instance_id": self.instance_id,
                "is_leader": self._is_leader,
                "holder_id": self._holder_id,
                "ttl_s": self.ttl_s,
                "last_renewed_ts": round(self._last_renewed_ts, 2),
            }


instance_leader_lease = InstanceLeaderLease()
