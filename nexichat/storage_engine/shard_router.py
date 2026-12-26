"""NexiCore v4.0 Storage Engine — Live Multi-Cluster MongoDB Shard Router (consistent-hash + Lazy Koyeb Pool)."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, List, Optional

from nexichat.brain.config.env_tuning import _env_int
from nexichat.utils.tg_compat import redact_secrets
from nexichat.storage_engine.shard_helpers import (
    build_hash_ring, check_and_persist_shard_fingerprint, close_clients_safely,
    connect_async_shard, connect_sync_shard, ensure_dns_resolver, lookup_hash_ring,
    normalize_cluster_identity, notify_degraded_recovery, record_shard_io_impl,
    sync_pool_status, warm_single_shard,
    warm_shards_sequentially,
)
class MongoShardRouter:
    """Routes users evenly across N free MongoDB Atlas clusters with lazy pool & circuit-breaker failover."""
    def __init__(self, *, cooldown_seconds: float = 120.0) -> None:
        self._connect_lock = threading.RLock()
        self._shard_locks: Dict[int, threading.RLock] = {}
        self._uris: List[str] = []
        self._dbs: Dict[int, Any] = {}
        self._async_dbs: Dict[int, Any] = {}
        self._sync_clients: Dict[int, Any] = {}
        self._async_clients: Dict[int, Any] = {}
        self._failed_until: Dict[int, float] = {}
        self._primary_db: Any = None
        self._primary_idx: int = 0
        self._primary_async_db: Any = None
        self._hash_ring: Optional[List[int]] = None
        self._hash_ring_shards: List[int] = []
        self._hash_ring_key: Any = None
        self._degraded: bool = False
        self._generation: int = 0
        self._last_warmup: Dict[str, Any] = {"ran": False, "total": 0, "warmed": 0, "failed": 0}
        self._cooldown_s = max(15.0, float(cooldown_seconds))
        self._pool_opts: Dict[str, Any] = {
            "serverSelectionTimeoutMS": 8000, "connectTimeoutMS": 7000, "socketTimeoutMS": 10000,
            "maxPoolSize": _env_int("NEXI_SHARD_POOL_SIZE", 2, low=1, high=10), "minPoolSize": 0,
            "maxIdleTimeMS": 30000, "heartbeatFrequencyMS": 30000, "retryWrites": True,
        }
    def configure(self, uris: Optional[List[str]] = None, *, primary_db: Any = None, primary_async_db: Any = None,
                  primary_index: int = 0, prebuilt_dbs: Optional[Dict[int, Any]] = None,
                  prebuilt_async_dbs: Optional[Dict[int, Any]] = None) -> None:
        clean_uris = [str(u).strip() for u in (uris or []) if str(u).strip()]
        with self._connect_lock:
            self._generation += 1
            prev_n = [normalize_cluster_identity(u) for u in self._uris]
            cur_n = [normalize_cluster_identity(u) for u in clean_uris]
            if prev_n and len(prev_n) == len(cur_n) and prev_n != cur_n and set(prev_n) == set(cur_n):
                logging.getLogger(__name__).warning("MongoShardRouter URI order changed for %d shards (S4-17).", len(clean_uris))
            old_clients = (*self._sync_clients.values(), *self._async_clients.values())
            self._sync_clients.clear()
            self._async_clients.clear()
            self._failed_until.clear()
            self._uris = clean_uris
            self._dbs = dict(prebuilt_dbs or {})
            self._async_dbs = dict(prebuilt_async_dbs or {})
            self._hash_ring = None
            self._hash_ring_key = None
            cap = max(len(clean_uris), (max(self._dbs) + 1) if self._dbs else 0, (max(self._async_dbs) + 1) if self._async_dbs else 0)
            p_idx = max(0, min(int(primary_index), cap - 1)) if cap > 0 else max(0, int(primary_index))
            self._primary_idx = p_idx
            self._last_warmup = {"ran": False, "total": len(clean_uris), "warmed": 0, "failed": 0, "primary_index": p_idx}
            self._primary_db = primary_db if primary_db is not None else self._dbs.get(p_idx)
            self._primary_async_db = primary_async_db if primary_async_db is not None else self._async_dbs.get(p_idx)
            if primary_db is not None:
                self._dbs[p_idx] = primary_db
            if primary_async_db is not None:
                self._async_dbs[p_idx] = primary_async_db
        if clean_uris:
            check_and_persist_shard_fingerprint(clean_uris)
        close_clients_safely(old_clients)
    @staticmethod
    def _ensure_dns_resolver() -> None:
        ensure_dns_resolver()
    @staticmethod
    def _redact_err(exc: Exception) -> str:
        return f"{type(exc).__name__}: {redact_secrets(str(exc))[:45]}"
    def set_degraded_mode(self, degraded: bool) -> None:
        was, self._degraded = self._degraded, bool(degraded)
        if was and not self._degraded:
            notify_degraded_recovery()
    def is_degraded(self) -> bool:
        import sys
        nx = sys.modules.get("nexichat")
        return bool(self._degraded or getattr(nx, "MONGO_PRIMARY_DEGRADED", False))
    def _total_shards(self) -> int:
        return max(len(self._uris), len(self._dbs), len(self._async_dbs))
    def shard_index_for_user(self, user_id: int) -> int:
        with self._connect_lock:
            total = self._total_shards()
            if total <= 1:
                return 0
            ring_key = (total, tuple(self._uris))
            if self._hash_ring is None or self._hash_ring_key != ring_key:
                self._hash_ring, self._hash_ring_shards = build_hash_ring(total, identities=self._uris)
                self._hash_ring_key = ring_key
            ring, shards = self._hash_ring, self._hash_ring_shards
        return lookup_hash_ring(ring, shards, user_id)
    def _connect_shard_lazy(self, idx: int) -> Any:
        if self.is_degraded():
            return None
        with self._connect_lock:
            if idx in self._dbs and self._dbs[idx] is not None:
                return self._dbs[idx]
            if idx < 0 or idx >= len(self._uris):
                return None
            gen, uri, slock = self._generation, self._uris[idx], self._shard_locks.setdefault(idx, threading.RLock())
        with slock:
            with self._connect_lock:
                if self._generation != gen:
                    return None
                if idx in self._dbs and self._dbs[idx] is not None:
                    return self._dbs[idx]
                now = time.time()
                if self._failed_until.get(idx, 0.0) > now:
                    return None
            try:
                client, shard_db = connect_sync_shard(uri, self._pool_opts)
            except Exception:
                with self._connect_lock:
                    if self._generation == gen:
                        self._failed_until[idx] = time.time() + self._cooldown_s
                return None
            with self._connect_lock:
                if self._generation != gen:
                    close_clients_safely((client,))
                    return None
                self._sync_clients[idx], self._dbs[idx] = client, shard_db
                return shard_db
    def _connect_async_shard_lazy(self, idx: int) -> Any:
        if self.is_degraded():
            return None
        with self._connect_lock:
            if idx in self._async_dbs and self._async_dbs[idx] is not None:
                return self._async_dbs[idx]
            if idx < 0 or idx >= len(self._uris):
                return None
            gen, uri, slock = self._generation, self._uris[idx], self._shard_locks.setdefault(idx, threading.RLock())
        with slock:
            with self._connect_lock:
                if self._generation != gen:
                    return None
                if idx in self._async_dbs and self._async_dbs[idx] is not None:
                    return self._async_dbs[idx]
                now = time.time()
                if self._failed_until.get(idx, 0.0) > now:
                    return None
            try:
                async_cli, async_db = connect_async_shard(uri, self._pool_opts)
            except Exception:
                with self._connect_lock:
                    if self._generation == gen:
                        self._failed_until[idx] = time.time() + self._cooldown_s
                return None
            with self._connect_lock:
                if self._generation != gen:
                    close_clients_safely((async_cli,))
                    return None
                self._async_clients[idx], self._async_dbs[idx] = async_cli, async_db
                return async_db
    def mark_shard_failed(self, idx: int) -> None:
        self._failed_until[idx] = time.time() + self._cooldown_s
    def get_db_with_index(self, user_id: int) -> tuple[int, Any]:
        if self.is_degraded():
            return (self._primary_idx, None)
        total = self._total_shards()
        if total == 0:
            return (self._primary_idx, self._primary_db)
        primary_idx = self.shard_index_for_user(user_id)
        for offset in range(total):
            cand_idx = (primary_idx + offset) % total
            if self._failed_until.get(cand_idx, 0.0) > time.time():
                continue
            cand_db = self._connect_shard_lazy(cand_idx)
            if cand_db is not None:
                return (cand_idx, cand_db)
        return (self._primary_idx, self._primary_db)
    def get_db_for_user(self, user_id: int) -> Any:
        return self.get_db_with_index(user_id)[1]
    def get_async_db_with_index(self, user_id: int) -> tuple[int, Any]:
        if self.is_degraded():
            return (self._primary_idx, None)
        total = self._total_shards()
        if total == 0:
            return (self._primary_idx, self._primary_async_db)
        primary_idx = self.shard_index_for_user(user_id)
        for offset in range(total):
            cand_idx = (primary_idx + offset) % total
            if self._failed_until.get(cand_idx, 0.0) > time.time():
                continue
            cand_db = self._connect_async_shard_lazy(cand_idx)
            if cand_db is not None:
                return (cand_idx, cand_db)
        return (self._primary_idx, self._primary_async_db)
    def get_async_db_for_user(self, user_id: int) -> Any:
        return self.get_async_db_with_index(user_id)[1]
    def _is_real_uri(self, idx: int) -> bool:
        return 0 <= idx < len(self._uris) and "example.net" not in (self._uris[idx] or "")
    def _sync_pool_status(self, idx: int, **kwargs: Any) -> None:
        sync_pool_status(self, idx, **kwargs)
    def record_shard_io(self, user_id: int, **kwargs: Any) -> None:
        record_shard_io_impl(self, user_id, **kwargs)

    async def warmup_all_shards(self, *, pool: Any = None, ensure_indexes: bool = True) -> Dict[str, Any]:
        """Concurrently warm all async shards via Motor dbStats Future, collect MB, and ensure indexes."""
        total = len(self._uris)
        now = time.time()
        if self._last_warmup.get("ran") and self._last_warmup.get("warmed", 0) > 0 and (now - float(self._last_warmup.get("ts", 0.0))) < 30.0:
            return {"total": total, "warmed": int(self._last_warmup["warmed"]), "failed": int(self._last_warmup["failed"])}
        self._last_warmup = {"ran": False, "started": True, "total": total, "warmed": 0, "failed": 0, "ts": now}
        errors: Dict[str, str] = {}
        order = ([self._primary_idx] + [i for i in range(total) if i != self._primary_idx]) if 0 <= self._primary_idx < total else list(range(total))
        warmed = await warm_shards_sequentially(self, order, pool=pool, ensure_indexes=ensure_indexes, errors=errors, warm_fn=warm_single_shard)
        self._last_warmup = {"ran": True, "started": True, "total": total, "warmed": warmed, "failed": total - warmed, "primary_index": self._primary_idx, "ts": time.time(), "errors": errors}
        return {"total": total, "warmed": warmed, "failed": total - warmed}
    def legacy_shard_index_for_user(self, user_id: int) -> int:
        total = self._total_shards()
        if total <= 0:
            return 0
        try:
            return abs(int(user_id)) % total
        except (TypeError, ValueError):
            return 0
    def _legacy_idx_if_distinct(self, user_id: int) -> Optional[int]:
        if self._total_shards() <= 1:
            return None
        leg = self.legacy_shard_index_for_user(user_id)
        if leg == self.shard_index_for_user(user_id) or self._failed_until.get(leg, 0.0) > time.time():
            return None
        return leg
    def get_legacy_db_for_user(self, user_id: int) -> Any:
        leg = self._legacy_idx_if_distinct(user_id)
        return self._connect_shard_lazy(leg) if leg is not None else None
    def get_legacy_async_db_for_user(self, user_id: int) -> Any:
        leg = self._legacy_idx_if_distinct(user_id)
        return self._connect_async_shard_lazy(leg) if leg is not None else None
    def get_primary_index(self) -> int:
        return int(self._primary_idx)
    def get_primary_fallback_db(self) -> Any:
        return None if self.is_degraded() else (self._primary_db if self._primary_db is not None else self._dbs.get(self._primary_idx))
    def get_primary_async_db(self) -> Any:
        return None if self.is_degraded() else (self._primary_async_db if self._primary_async_db is not None else self._async_dbs.get(self._primary_idx))
    def iter_all_live_dbs(self) -> List[Any]:
        if self.is_degraded():
            return []
        dbs: Dict[int, Any] = {}
        for idx in range(max(len(self._uris), len(self._dbs))):
            d = self._connect_shard_lazy(idx)
            if d is not None:
                dbs.setdefault(id(d), d)
        return list(dbs.values()) or ([self._primary_db] if self._primary_db is not None else [])
    def get_snapshot(self) -> Dict[str, Any]:
        now = time.time()
        return {
            "primary_index": self._primary_idx, "total_shards": max(len(self._uris), len(self._dbs)),
            "live_connected_shards": len(self._dbs), "live_async_shards": len(self._async_dbs),
            "cooling_shards": sum(1 for ts in self._failed_until.values() if ts > now),
            "pool_per_shard": self._pool_opts["maxPoolSize"],
            "strategy": "user_id_mod_n_with_zero_loss_fallback", "warmup": dict(self._last_warmup),
        }
mongo_shard_router = MongoShardRouter()
