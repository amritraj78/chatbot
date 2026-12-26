"""Helper routines for MongoShardRouter lazy connection, hash ring, I/O tracking, unique indexes & warmup."""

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
    for cli in clients:
        try:
            cli.close()
        except Exception:
            pass


def normalize_cluster_identity(uri: str) -> str:
    raw = str(uri or "").strip()
    if not raw:
        return ""
    try:
        from urllib.parse import urlsplit
        sp = urlsplit(raw)
        if sp.scheme and sp.netloc:
            return f"{sp.scheme.lower()}://{sp.netloc.rsplit('@', 1)[-1].lower()}{(sp.path or '').rstrip('/')}"
    except Exception:
        pass
    return raw.rsplit("@", 1)[-1].split("?", 1)[0].strip().lower()


def _extract_db_name_from_uri(uri: str, default: str = "Anonymous") -> str:
    raw = str(uri or "").strip()
    if not raw:
        return default
    try:
        from urllib.parse import urlsplit
        path = (urlsplit(raw).path or "").strip("/")
        if path:
            db_part = path.split("/", 1)[0].strip()
            if db_part and all(c.isalnum() or c in ("_", "-") for c in db_part):
                return db_part
    except Exception:
        pass
    return default


def build_hash_ring(total: int, identities: Optional[List[str]] = None) -> Tuple[List[int], List[int]]:
    ids = [normalize_cluster_identity(u) for u in (identities or [])]
    pts = sorted(
        (int.from_bytes(hashlib.sha256(f"{ids[s] if s < len(ids) and ids[s] else f'shard:{s}'}:v:{v}".encode()).digest()[:8], "big"), s)
        for s in range(total)
        for v in range(64)
    )
    return [pt[0] for pt in pts], [pt[1] for pt in pts]


def lookup_hash_ring(ring: List[int], shards: List[int], user_id: int) -> int:
    uh = int.from_bytes(hashlib.sha256(f"user:{int(user_id)}".encode()).digest()[:8], "big")
    return shards[bisect.bisect_right(ring, uh) % len(ring)]


def connect_sync_shard(uri: str, pool_opts: Dict[str, Any]) -> Tuple[Any, Any]:
    ensure_dns_resolver()
    from pymongo import MongoClient
    client = MongoClient(uri, **pool_opts)
    try:
        client.admin.command("ping")
        shard_db = client[_extract_db_name_from_uri(uri, default="Anonymous")]
        try:
            ensure_ttl_indexes(shard_db)
        except Exception:
            pass
        return client, shard_db
    except Exception:
        close_clients_safely((client,))
        raise


def connect_async_shard(uri: str, pool_opts: Dict[str, Any]) -> Tuple[Any, Any]:
    ensure_dns_resolver()
    from motor.motor_asyncio import AsyncIOMotorClient as MongoCli
    async_cli = MongoCli(uri, **pool_opts)
    _db_name = _extract_db_name_from_uri(uri, default="Anonymous")
    _db_obj = async_cli[_db_name] if hasattr(async_cli, "__getitem__") else getattr(async_cli, _db_name, getattr(async_cli, "Anonymous", None))
    return async_cli, _db_obj


def sync_pool_status(router: Any, idx: int, *, ok: bool = True, is_write: bool = False, used_mb: Optional[float] = None, error_text: str = "", pool: Any = None) -> None:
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


def record_shard_io_impl(router: Any, user_id: int, *, is_write: bool = False, ok: Optional[bool] = True, latency_ms: float = 0.0, used_mb: Optional[float] = None, error_text: str = "", pool: Any = None, shard_idx: Optional[int] = None) -> None:
    if ok is None:
        return
    total = router._total_shards()
    idx = int(shard_idx) if shard_idx is not None else (next((i for i in ([router.shard_index_for_user(user_id)] + [j for j in range(total) if j != router.shard_index_for_user(user_id)]) if time.time() >= float(getattr(router, '_failed_until', {}).get(i, 0.0))), router.shard_index_for_user(user_id)) if total else 0)
    sync_pool_status(router, idx, ok=ok, is_write=is_write, used_mb=used_mb, error_text=error_text, pool=pool)
    if not ok:
        router.mark_shard_failed(idx)
    if (latency_ms > 0.0 or not ok) and (pool is not None or router._is_real_uri(idx)):
        try:
            from nexichat.healing.db_evolution import record_db_operation
            record_db_operation(latency_ms or 1.0, ok=ok, error_text=error_text)
        except Exception:
            pass


async def ensure_unique_user_indexes_on_db(async_db: Any) -> Tuple[bool, List[str]]:
    from nexichat.database.mongo_concurrency_core import ensure_unique_user_indexes_on_db as _impl
    return await _impl(async_db)


async def warm_single_shard(router: Any, idx: int, *, sem: asyncio.Semaphore, pool: Any, ensure_indexes: bool, errors: Dict[str, str]) -> bool:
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
        if ensure_indexes and idx != getattr(router, '_primary_idx', 0):
            idx_ok, idx_failed = await ensure_unique_user_indexes_on_db(async_db)
            router._cluster_index_status[idx] = {"ok": idx_ok, "failed": idx_failed}
            if not idx_ok:
                errors[f"mongo_{idx + 1}_idx"] = ",".join(idx_failed)
        sync_pool_status(router, idx, ok=True, used_mb=used_mb, pool=pool)
        return True


def has_any_mongo_env_configured() -> bool:
    if (os.getenv("MONGO_URL") or "").strip() or (os.getenv("MONGO_URLS") or "").strip():
        return True
    return any((os.getenv(f"MONGO_URL_{i}") or "").strip() for i in range(1, 16))


def has_multi_cluster_mongo_env() -> bool:
    urls = [u.strip() for u in (os.getenv("MONGO_URLS") or "").split(",") if u.strip()]
    if (os.getenv("MONGO_URL") or "").strip():
        urls.append((os.getenv("MONGO_URL") or "").strip())
    urls.extend((os.getenv(f"MONGO_URL_{i}") or "").strip() for i in range(1, 16) if (os.getenv(f"MONGO_URL_{i}") or "").strip())
    return len({normalize_cluster_identity(u) for u in urls if u}) >= 2


def check_and_persist_shard_fingerprint(uris: List[str]) -> str:
    import logging as _logging
    fp = hashlib.sha256("\n".join(uris).encode("utf-8", errors="ignore")).hexdigest()[:16]
    cur = {"count": len(uris), "fp": fp}
    try:
        from nexichat.database.cold_store import load_evolution_meta, save_evolution_meta
        prev = load_evolution_meta("mongo_shard_ring_fingerprint")
        if isinstance(prev, dict) and (prev.get("count") != cur["count"] or prev.get("fp") != cur["fp"]):
            _logging.getLogger(__name__).warning("MongoShardRouter shard count/order fingerprint changed (prev=%s -> cur=%s) (U4-24).", prev, cur)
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
    sem, warmed, err_map, fn = asyncio.Semaphore(1), 0, (errors if errors is not None else {}), (warm_fn or warm_single_shard)
    gap_s = 0.0 if os.getenv("TESTING", "").strip().lower() in ("1", "true", "yes", "on") else max(0.0, float(os.getenv("SHARD_WARMUP_GAP_S", "0.15") or 0.15))
    for pos, idx in enumerate(order):
        if pos > 0 and gap_s > 0.0:
            await asyncio.sleep(gap_s)
        warmed += 1 if await fn(router, idx, sem=sem, pool=pool, ensure_indexes=ensure_indexes, errors=err_map) is True else 0
    return warmed
