"""Helper routines for MongoShardRouter lazy connection, hash ring, I/O tracking & warmup."""

from __future__ import annotations

import asyncio
import bisect
import hashlib
import inspect
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from nexichat.brain.compression import ensure_ttl_indexes
from nexichat.utils.tg_compat import redact_secrets

def ensure_dns_resolver() -> None:
    """Fallback to public DNS resolvers when container lacks /etc/resolv.conf."""
    try:
        import dns.resolver
        if not os.path.exists("/etc/resolv.conf"):
            resolver = dns.resolver.Resolver(configure=False)
            resolver.nameservers = ["8.8.8.8", "1.1.1.1"]
            dns.resolver.default_resolver = resolver
            dns.resolver.reset_default_resolver = lambda: None
            dns.resolver.get_default_resolver = lambda: resolver
    except Exception:
        pass

def close_clients_safely(clients: Any) -> None:
    """Close pymongo/motor client handles without raising."""
    for cli in clients:
        try:
            cli.close()
        except Exception:
            pass

def normalize_cluster_identity(uri: str) -> str:
    """Return credential-free cluster identity (scheme://host[:port]/path) so password rotation never remaps shards."""
    raw = str(uri or "").strip()
    if not raw:
        return ""
    try:
        from urllib.parse import urlsplit
        sp = urlsplit(raw)
        if sp.scheme and sp.netloc:
            hostpart = sp.netloc.rsplit("@", 1)[-1].lower()
            path = (sp.path or "").rstrip("/")
            return f"{sp.scheme.lower()}://{hostpart}{path}"
    except Exception:
        pass
    return raw.rsplit("@", 1)[-1].split("?", 1)[0].strip().lower()

def build_hash_ring(total: int, identities: Optional[List[str]] = None) -> Tuple[List[int], List[int]]:
    """Build consistent-hash ring (64 vnodes/shard) keyed by credential-free cluster identity (S4-17, R5-Reg12)."""
    ids = [normalize_cluster_identity(u) for u in (identities or [])]
    pts = sorted(
        (
            int.from_bytes(
                hashlib.sha256(f"{ids[s] if s < len(ids) and ids[s] else f'shard:{s}'}:v:{v}".encode()).digest()[:8],
                "big",
            ),
            s,
        )
        for s in range(total)
        for v in range(64)
    )
    return [pt[0] for pt in pts], [pt[1] for pt in pts]

def lookup_hash_ring(ring: List[int], shards: List[int], user_id: int) -> int:
    uh = int.from_bytes(hashlib.sha256(f"user:{int(user_id)}".encode()).digest()[:8], "big")
    return shards[bisect.bisect_right(ring, uh) % len(ring)]

def connect_sync_shard(uri: str, pool_opts: Dict[str, Any]) -> Tuple[Any, Any]:
    """Open a sync PyMongo client, ping it, and ensure base indexes."""
    ensure_dns_resolver()
    from pymongo import MongoClient
    client = MongoClient(uri, **pool_opts)
    try:
        client.admin.command("ping")
        shard_db = client.Anonymous
        index_specs = (
            ("user_graph", "user_id"),
            ("user_memory_profiles", "user_id"),
            ("dm_history", [("user_id", 1), ("bot_id", 1)]),
            ("user_vivid_memory", [("user_id", 1), ("bot_id", 1)]),
            ("tg_archive", [("user_id", 1), ("bot_id", 1)]),
        )
        for col_name, spec in index_specs:
            try:
                shard_db[col_name].create_index(spec, background=True)
            except Exception:
                pass
        try:
            ensure_ttl_indexes(shard_db)
        except Exception:
            pass
        return client, shard_db
    except Exception:
        close_clients_safely((client,))
        raise

def connect_async_shard(uri: str, pool_opts: Dict[str, Any]) -> Tuple[Any, Any]:
    """Open a Motor async client and return (client, Anonymous db)."""
    ensure_dns_resolver()
    from motor.motor_asyncio import AsyncIOMotorClient as MongoCli
    async_cli = MongoCli(uri, **pool_opts)
    return async_cli, async_cli.Anonymous

def sync_pool_status(
    router: Any,
    idx: int,
    *,
    ok: bool = True,
    is_write: bool = False,
    used_mb: Optional[float] = None,
    error_text: str = "",
    pool: Any = None,
) -> None:
    if pool is None and not router._is_real_uri(idx):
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

def record_shard_io_impl(
    router: Any,
    user_id: int,
    *,
    is_write: bool = False,
    ok: Optional[bool] = True,
    latency_ms: float = 0.0,
    used_mb: Optional[float] = None,
    error_text: str = "",
    pool: Any = None,
    shard_idx: Optional[int] = None,
) -> None:
    if ok is None:
        # U4-14: Selection-only call must not pre-credit ok=True before the DB op completes.
        return
    total = router._total_shards()
    if shard_idx is not None:
        idx = int(shard_idx)
    else:
        idx = router.shard_index_for_user(user_id) if total else 0
        if ok and total:
            now = time.time()
            idx = next(
                ((idx + o) % total for o in range(total) if router._failed_until.get((idx + o) % total, 0.0) <= now),
                idx,
            )
    sync_pool_status(router, idx, ok=ok, is_write=is_write, used_mb=used_mb, error_text=error_text, pool=pool)
    if not ok:
        router.mark_shard_failed(idx)
    if (latency_ms > 0.0 or not ok) and (pool is not None or router._is_real_uri(idx)):
        try:
            from nexichat.healing.db_evolution import record_db_operation
            record_db_operation(latency_ms or 1.0, ok=ok, error_text=error_text)
        except Exception:
            pass


async def warm_single_shard(
    router: Any,
    idx: int,
    *,
    sem: asyncio.Semaphore,
    pool: Any,
    ensure_indexes: bool,
    errors: Dict[str, str],
) -> bool:
    """Warm one async shard via dbStats and optional index creation."""
    async with sem:
        async_db = router._connect_async_shard_lazy(idx)
        if async_db is None:
            router.mark_shard_failed(idx)
            sync_pool_status(router, idx, ok=False, error_text="async_connect_failed", pool=pool)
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
            router._async_dbs.pop(idx, None)
            bad_ac = router._async_clients.pop(idx, None)
            if bad_ac is not None:
                close_clients_safely((bad_ac,))
            router.mark_shard_failed(idx)
            sync_pool_status(router, idx, ok=False, error_text=err_s, pool=pool)
            return False
        if ensure_indexes:
            try:
                primary_idx = getattr(router, "_primary_idx", 0)
                coros = []
                if idx != primary_idx:
                    coros.extend(
                        async_db[col].create_index([("user_id", 1), ("bot_id", 1)], background=True)
                        for col in ("dm_history", "user_vivid_memory", "tg_archive")
                    )
                try:
                    ug_col = async_db["user_graph"]
                    if hasattr(ug_col, "create_index"):
                        coros.append(ug_col.create_index([("user_id", 1)], unique=True, background=True))
                except Exception:
                    pass
                if coros:
                    await asyncio.wait_for(asyncio.gather(*coros, return_exceptions=True), timeout=8.0)
            except Exception:
                pass
        sync_pool_status(router, idx, ok=True, used_mb=used_mb, pool=pool)
        return True

def has_any_mongo_env_configured() -> bool:
    """Return True if MONGO_URL, MONGO_URLS, or MONGO_URL_1..15 is configured (S4-4)."""
    if (os.getenv("MONGO_URL") or "").strip():
        return True
    if (os.getenv("MONGO_URLS") or "").strip():
        return True
    for i in range(1, 16):
        if (os.getenv(f"MONGO_URL_{i}") or "").strip():
            return True
    return False

def check_and_persist_shard_fingerprint(uris: List[str]) -> str:
    """Compute shard count/order fingerprint and warn loudly if it changed vs stored (U4-24)."""
    import logging as _logging
    fp = hashlib.sha256("\n".join(uris).encode("utf-8", errors="ignore")).hexdigest()[:16]
    cur = {"count": len(uris), "fp": fp}
    try:
        from nexichat.database.cold_store import load_evolution_meta, save_evolution_meta
        prev = load_evolution_meta("mongo_shard_ring_fingerprint")
        if isinstance(prev, dict) and (prev.get("count") != cur["count"] or prev.get("fp") != cur["fp"]):
            _logging.getLogger(__name__).warning(
                "MongoShardRouter shard count/order fingerprint changed (prev=%s -> cur=%s); "
                "user-to-shard routing may shift — verify MONGO_URLS order (U4-24).",
                prev,
                cur,
            )
        save_evolution_meta("mongo_shard_ring_fingerprint", cur)
    except Exception:
        pass
    return fp

def notify_degraded_recovery() -> None:
    try:
        from nexichat.storage_engine.user_graph import user_graph_store
        user_graph_store.drain_pending_deletes()
    except Exception:
        pass

async def warm_shards_sequentially(router: Any, order: list, *, pool: Any = None, ensure_indexes: bool = True, errors: Optional[Dict[str, str]] = None, warm_fn: Any = None) -> int:
    """PERF-5: Warm shards sequentially (primary first) with small gap to prevent boot CPU spikes."""
    sem, warmed, err_map, fn = asyncio.Semaphore(1), 0, (errors if errors is not None else {}), (warm_fn or warm_single_shard)
    gap_s = 0.0 if os.getenv("TESTING", "").strip().lower() in ("1", "true", "yes", "on") else max(0.0, float(os.getenv("SHARD_WARMUP_GAP_S", "0.15") or 0.15))
    for pos, idx in enumerate(order):
        if pos > 0 and gap_s > 0.0:
            await asyncio.sleep(gap_s)
        warmed += 1 if await fn(router, idx, sem=sem, pool=pool, ensure_indexes=ensure_indexes, errors=err_map) is True else 0
    return warmed
