# ruff: noqa: E701, E702
"""NexiCore v4.0 Storage Engine — Live Multi-Cluster MongoDB Shard Router (user_id % N + Lazy Koyeb Pool)."""

from __future__ import annotations

import asyncio
import inspect
import threading
import time
from typing import Any, Dict, List, Optional

from nexichat.brain.compression import ensure_ttl_indexes
from nexichat.brain.config.env_tuning import _env_int
from nexichat.utils.tg_compat import redact_secrets


class MongoShardRouter:
    """Routes users evenly across N free MongoDB Atlas clusters using user_id % N.

    Koyeb 512MB safe: lazy pool (maxPoolSize=2), circuit-breaker failover & zero-loss lookup."""

    def __init__(self, *, cooldown_seconds: float = 120.0) -> None:
        self._connect_lock = threading.RLock(); self._shard_locks: Dict[int, threading.RLock] = {}; self._uris: List[str] = []
        self._dbs: Dict[int, Any] = {}
        self._async_dbs: Dict[int, Any] = {}
        self._sync_clients: Dict[int, Any] = {}
        self._async_clients: Dict[int, Any] = {}
        self._failed_until: Dict[int, float] = {}
        self._primary_db: Any = None
        self._primary_async_db: Any = None
        self._last_warmup: Dict[str, Any] = {"ran": False, "total": 0, "warmed": 0, "failed": 0}
        self._cooldown_s = max(15.0, float(cooldown_seconds))
        self._pool_opts: Dict[str, Any] = {
            "serverSelectionTimeoutMS": 8000,
            "connectTimeoutMS": 7000,
            "socketTimeoutMS": 10000,
            "maxPoolSize": _env_int("NEXI_SHARD_POOL_SIZE", 2, low=1, high=10),
            "minPoolSize": 0,
            "maxIdleTimeMS": 30000,
            "heartbeatFrequencyMS": 30000,
            "retryWrites": True,
        }

    def configure(
        self,
        uris: Optional[List[str]] = None,
        *,
        primary_db: Any = None,
        primary_async_db: Any = None,
        primary_index: int = 0,
        prebuilt_dbs: Optional[Dict[int, Any]] = None,
        prebuilt_async_dbs: Optional[Dict[int, Any]] = None,
    ) -> None:
        clean_uris = [str(u).strip() for u in (uris or []) if str(u).strip()]
        for _c in (*self._sync_clients.values(), *self._async_clients.values()):
            try:
                _c.close()
            except Exception:
                pass
        self._sync_clients.clear(); self._async_clients.clear()
        self._uris = clean_uris; self._dbs = dict(prebuilt_dbs or {}); self._async_dbs = dict(prebuilt_async_dbs or {})
        self._failed_until.clear()
        self._last_warmup = {"ran": False, "total": len(clean_uris), "warmed": 0, "failed": 0}
        self._primary_db = primary_db
        self._primary_async_db = primary_async_db
        if primary_db is not None and 0 <= primary_index < max(1, len(clean_uris)):
            self._dbs[primary_index] = primary_db
        if primary_async_db is not None and 0 <= primary_index < max(1, len(clean_uris)):
            self._async_dbs[primary_index] = primary_async_db

    @staticmethod
    def _ensure_dns_resolver() -> None:
        import os
        try:
            import dns.resolver
            if not os.path.exists("/etc/resolv.conf"):
                r = dns.resolver.Resolver(configure=False)
                r.nameservers = ["8.8.8.8", "1.1.1.1"]
                dns.resolver.default_resolver = r
                dns.resolver.reset_default_resolver = lambda: None
                dns.resolver.get_default_resolver = lambda: r
        except Exception:
            pass

    def shard_index_for_user(self, user_id: int) -> int:
        total = max(len(self._uris), len(self._dbs), len(self._async_dbs))
        if total <= 1:
            return 0
        return abs(int(user_id)) % total

    def _connect_shard_lazy(self, idx: int) -> Any:
        if idx in self._dbs and self._dbs[idx] is not None: return self._dbs[idx]
        if idx < 0 or idx >= len(self._uris): return None
        with self._connect_lock: _slock = self._shard_locks.setdefault(idx, threading.RLock())
        with _slock:
            if idx in self._dbs and self._dbs[idx] is not None: return self._dbs[idx]
            now = time.time()
            if self._failed_until.get(idx, 0.0) > now: return None
            client = None
            try:
                self._ensure_dns_resolver()
                from pymongo import MongoClient
                client = MongoClient(self._uris[idx], **self._pool_opts)
                client.admin.command("ping")
                shard_db = client.Anonymous
                for _col, _spec in (("user_graph", "user_id"), ("user_memory_profiles", "user_id"), ("dm_history", [("user_id", 1), ("bot_id", 1)]), ("user_vivid_memory", [("user_id", 1), ("bot_id", 1)]), ("tg_archive", [("user_id", 1), ("bot_id", 1)])):
                    try: shard_db[_col].create_index(_spec, background=True)
                    except Exception: pass
                try: ensure_ttl_indexes(shard_db)
                except Exception: pass
                self._sync_clients[idx] = client; self._dbs[idx] = shard_db
                return shard_db
            except Exception:
                if client is not None:
                    try: client.close()
                    except Exception: pass
                self._failed_until[idx] = now + self._cooldown_s
                return None

    def _connect_async_shard_lazy(self, idx: int) -> Any:
        if idx in self._async_dbs and self._async_dbs[idx] is not None: return self._async_dbs[idx]
        if idx < 0 or idx >= len(self._uris): return None
        with self._connect_lock: _slock = self._shard_locks.setdefault(idx, threading.RLock())
        with _slock:
            if idx in self._async_dbs and self._async_dbs[idx] is not None: return self._async_dbs[idx]
            now = time.time()
            if self._failed_until.get(idx, 0.0) > now: return None
            self._ensure_dns_resolver()
            try:
                from motor.motor_asyncio import AsyncIOMotorClient as MongoCli
                async_cli = MongoCli(self._uris[idx], **self._pool_opts)
                self._async_clients[idx] = async_cli; self._async_dbs[idx] = async_cli.Anonymous
                return async_cli.Anonymous
            except Exception:
                self._failed_until[idx] = now + self._cooldown_s
                return None

    def mark_shard_failed(self, idx: int) -> None:
        self._failed_until[idx] = time.time() + self._cooldown_s

    def get_db_with_index(self, user_id: int) -> tuple[int, Any]:
        total = max(len(self._uris), len(self._dbs))
        if total == 0: return (0, self._primary_db)
        primary_idx = self.shard_index_for_user(user_id)
        for offset in range(total):
            cand_idx = (primary_idx + offset) % total
            if self._failed_until.get(cand_idx, 0.0) > time.time(): continue
            cand_db = self._connect_shard_lazy(cand_idx)
            if cand_db is not None: return (cand_idx, cand_db)
        return (0, self._primary_db)

    def get_db_for_user(self, user_id: int) -> Any:
        return self.get_db_with_index(user_id)[1]

    def get_async_db_for_user(self, user_id: int) -> Any:
        total = max(len(self._uris), len(self._async_dbs))
        if total == 0:
            return self._primary_async_db
        primary_idx = self.shard_index_for_user(user_id)
        for offset in range(total):
            cand_idx = (primary_idx + offset) % total
            if self._failed_until.get(cand_idx, 0.0) > time.time():
                continue
            cand_db = self._connect_async_shard_lazy(cand_idx)
            if cand_db is not None:
                return cand_db
        return self._primary_async_db

    def _is_real_uri(self, idx: int) -> bool:
        return 0 <= idx < len(self._uris) and "example.net" not in (self._uris[idx] or "")

    def _sync_pool_status(self, idx: int, *, ok: bool = True, is_write: bool = False, used_mb: Optional[float] = None, error_text: str = "", pool: Any = None) -> None:
        if pool is None and not self._is_real_uri(idx):
            return
        try:
            from nexichat.framework.storage_failover import storage_coordinator
            target_pool = pool if pool is not None else storage_coordinator.mongo_pool
        except Exception:
            return
        slot_id = f"mongo_{idx + 1}"
        if ok:
            target_pool.record_success(slot_id, is_write=is_write, used_mb=used_mb)
        else:
            target_pool.record_failure(slot_id, error=error_text or "shard_error")

    def record_shard_io(self, user_id: int, *, is_write: bool = False, ok: bool = True, latency_ms: float = 0.0, used_mb: Optional[float] = None, error_text: str = "", pool: Any = None) -> None:
        """Update failover pool read/write counters & self-healing DB latency metrics."""
        total = max(len(self._uris), len(self._dbs), len(self._async_dbs))
        idx = self.shard_index_for_user(user_id) if total else 0
        if ok and total:
            now = time.time()
            idx = next(((idx + o) % total for o in range(total) if self._failed_until.get((idx + o) % total, 0.0) <= now), idx)
        self._sync_pool_status(idx, ok=ok, is_write=is_write, used_mb=used_mb, error_text=error_text, pool=pool)
        if not ok:
            self.mark_shard_failed(idx)
        if (latency_ms > 0.0 or not ok) and (pool is not None or self._is_real_uri(idx)):
            try:
                from nexichat.healing.db_evolution import record_db_operation
                record_db_operation(latency_ms or 1.0, ok=ok, error_text=error_text)
            except Exception:
                pass

    async def warmup_all_shards(self, *, pool: Any = None, ensure_indexes: bool = True) -> Dict[str, Any]:
        """Concurrently warm all async shards via Motor dbStats Future, collect MB, and ensure indexes."""
        total = len(self._uris)
        now = time.time()
        if self._last_warmup.get("ran") and self._last_warmup.get("warmed", 0) > 0 and (now - float(self._last_warmup.get("ts", 0.0))) < 30.0:
            return {"total": total, "warmed": int(self._last_warmup["warmed"]), "failed": int(self._last_warmup["failed"])}
        self._last_warmup = {"ran": False, "started": True, "total": total, "warmed": 0, "failed": 0, "ts": now}
        errors: Dict[str, str] = {}
        sem = asyncio.Semaphore(4)

        async def _warm_one(idx: int) -> bool:
            async with sem:
                async_db = self._connect_async_shard_lazy(idx)
                if async_db is None:
                    self.mark_shard_failed(idx)
                    self._sync_pool_status(idx, ok=False, error_text="async_connect_failed", pool=pool)
                    errors[f"mongo_{idx + 1}"] = "async_connect_failed"
                    return False
                try:
                    res = async_db.command("dbStats")
                    stats = await asyncio.wait_for(res, timeout=10.0) if inspect.isawaitable(res) else res
                    used_b = float((stats or {}).get("dataSize", 0.0) or 0.0) + float((stats or {}).get("indexSize", 0.0) or 0.0)
                    used_mb: Optional[float] = round(used_b / (1024.0 * 1024.0), 3)
                except Exception as exc:
                    err_s = f"{type(exc).__name__}: {redact_secrets(str(exc))[:45]}"
                    errors[f"mongo_{idx + 1}"] = err_s
                    self._async_dbs.pop(idx, None)
                    _bad_ac = self._async_clients.pop(idx, None)
                    if _bad_ac is not None:
                        try: _bad_ac.close()
                        except Exception: pass
                    self.mark_shard_failed(idx)
                    self._sync_pool_status(idx, ok=False, error_text=err_s, pool=pool)
                    return False
                if ensure_indexes and idx > 0:
                    try: await asyncio.wait_for(asyncio.gather(*(async_db[c].create_index([("user_id", 1), ("bot_id", 1)], background=True) for c in ("dm_history", "user_vivid_memory", "tg_archive")), return_exceptions=True), timeout=8.0)
                    except Exception: pass
                self._sync_pool_status(idx, ok=True, used_mb=used_mb, pool=pool)
                return True
        results = await asyncio.gather(*(_warm_one(i) for i in range(total)), return_exceptions=True)
        warmed = sum(1 for r in results if r is True)
        self._last_warmup = {"ran": True, "started": True, "total": total, "warmed": warmed, "failed": total - warmed, "ts": time.time(), "errors": errors}
        return {"total": total, "warmed": warmed, "failed": total - warmed}

    def get_primary_fallback_db(self) -> Any:
        return self._primary_db

    def iter_all_live_dbs(self) -> List[Any]:
        dbs: Dict[int, Any] = {}
        for idx in range(max(len(self._uris), len(self._dbs))):
            d = self._connect_shard_lazy(idx)
            if d is not None:
                dbs.setdefault(id(d), d)
        return list(dbs.values()) or ([self._primary_db] if self._primary_db is not None else [])

    def get_snapshot(self) -> Dict[str, Any]:
        now = time.time()
        return {
            "total_shards": max(len(self._uris), len(self._dbs)),
            "live_connected_shards": len(self._dbs),
            "live_async_shards": len(self._async_dbs),
            "cooling_shards": sum(1 for ts in self._failed_until.values() if ts > now),
            "pool_per_shard": self._pool_opts["maxPoolSize"],
            "strategy": "user_id_mod_n_with_zero_loss_fallback",
            "warmup": dict(self._last_warmup),
        }

mongo_shard_router = MongoShardRouter()
