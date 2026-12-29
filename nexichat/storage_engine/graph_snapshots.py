"""NexiCore v4.0 Storage Engine — UserGraph Bucket & Compact Snapshot Helpers."""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional

from nexichat.storage_engine.graph_models import UserGraphRecord


def export_user_bucket(
    cache: Dict[int, UserGraphRecord],
    bucket_id: int,
    *,
    total_buckets: int = 16,
    max_users: int = 200,
) -> List[Dict[str, Any]]:
    """Export distilled user_graph docs belonging to Telegram bucket (user_id % total_buckets)."""
    b = int(bucket_id) % max(1, int(total_buckets))
    matching = [
        rec for uid, rec in cache.items()
        if (abs(int(uid)) % max(1, int(total_buckets))) == b
    ]
    matching.sort(key=lambda r: float(r.updated_at or 0.0), reverse=True)
    out: List[Dict[str, Any]] = []
    for rec in matching[: max(1, int(max_users))]:
        d = rec.to_doc()
        d.pop("archived_blob", None)
        out.append(d)
    return out


def export_recent_users(cache: Dict[int, UserGraphRecord], *, max_users: int = 250) -> List[Dict[str, Any]]:
    """Export most recently active user_graph docs (without heavy cold blobs) for Telegram DB mirror."""
    items = sorted(cache.values(), key=lambda r: float(r.updated_at or 0.0), reverse=True)[: max(1, int(max_users))]
    out: List[Dict[str, Any]] = []
    for rec in items:
        d = rec.to_doc()
        d.pop("archived_blob", None)
        out.append(d)
    return out


def import_user_docs(
    cache: Dict[int, UserGraphRecord],
    docs: List[Dict[str, Any]],
    *,
    forget_ts_map: Optional[Dict[Any, float]] = None,
) -> int:
    """Restore user_graph docs from Telegram DB without overwriting newer live RAM records (S4-6, 9r4(g))."""
    restored = 0
    max_allowed_ts = time.time() + 300.0
    for doc in docs or []:
        if not isinstance(doc, dict) or not doc.get("user_id"):
            continue
        try:
            uid = int(doc["user_id"])
            incoming_ts = float(doc.get("updated_at", 0.0) or 0.0)
            if not math.isfinite(incoming_ts) or incoming_ts < 0.0:
                incoming_ts = 0.0
            if incoming_ts > max_allowed_ts:
                incoming_ts = max_allowed_ts
            # Issue 9a/9r4(g): Never resurrect a forgotten user from Nextgen bucket/brain restore
            _f_ts = 0.0
            try:
                from nexichat.database.cold_store import get_dm_forget_ts_cold
                _f_ts = max(_f_ts, float(get_dm_forget_ts_cold(uid) or 0.0))
            except Exception:
                pass
            try:
                from nexichat.storage_engine.mongo_concurrency import get_forget_tombstone_ts_sync
                _f_ts = max(_f_ts, float(get_forget_tombstone_ts_sync(uid) or 0.0))
            except Exception:
                pass
            if forget_ts_map:
                for _fk in ((uid, "main"), (uid, "*"), uid):
                    if _fk in forget_ts_map:
                        _f_ts = max(_f_ts, float(forget_ts_map[_fk] or 0.0))
            if _f_ts > 0.0 and incoming_ts <= _f_ts:
                continue
            existing = cache.get(uid)
            existing_ts = float(existing.updated_at or 0.0) if existing is not None else -1.0
            if not math.isfinite(existing_ts):
                existing_ts = 0.0
            if existing is not None and existing_ts >= incoming_ts:
                continue
            sanitized = dict(doc)
            sanitized["updated_at"] = incoming_ts
            rec = UserGraphRecord.from_doc(sanitized)
            if existing is not None and not doc.get("archived_blob") and getattr(existing, "archived_blob", ""):
                rec.archived_blob = existing.archived_blob
            if not doc.get("archived_blob"):
                rec._compact_import = True
            cache[uid] = rec
            restored += 1
        except (TypeError, ValueError):
            continue
    return restored


def prepare_flush_doc(rec: UserGraphRecord) -> Dict[str, Any]:
    """Build Mongo $set payload without wiping fuller archived_blob after a compact import (S4-6)."""
    doc = rec.to_doc()
    if getattr(rec, "_compact_import", False) and not doc.get("archived_blob"):
        doc.pop("archived_blob", None)
    return doc


async def _run_user_graph_flush_loop(store, *, interval_seconds: int = 12) -> None:
    """Idle-aware background write-behind flusher: skips empty ticks, adapts interval, yields to live traffic (PERF-3c/LOAD-1c)."""
    import asyncio
    import os
    import random as _rnd
    import time
    from nexichat.brain.config.env_tuning import _env_int
    from nexichat.platform.koyeb_profile import get_active_profile, should_yield_background_job

    _prof = get_active_profile()
    _default_base = _prof.graph_flush_base_s if interval_seconds == 12 else int(interval_seconds)
    base_sleep_s = float(_env_int("NEXI_FLUSH_INTERVAL_SECONDS", max(5, _default_base), low=5, high=120))
    cur_sleep_s = base_sleep_s
    max_idle_sleep_s = max(base_sleep_s, float(_prof.graph_flush_idle_max_s))
    while True:
        try:
            jitter_s = _rnd.uniform(0.0, 2.5) if not os.getenv("TESTING") else 0.0
            await asyncio.sleep(cur_sleep_s + jitter_s)
            dirty_n = len(getattr(store, "_dirty_ids", ())) + len(getattr(store, "_pending_degraded_deletes", ()))
            if dirty_n == 0:
                cur_sleep_s = min(max_idle_sleep_s, cur_sleep_s * 1.5)
                continue
            if dirty_n < 50 and should_yield_background_job():
                cur_sleep_s = min(max_idle_sleep_s, cur_sleep_s * 1.25)
                continue
            cur_sleep_s = base_sleep_s
            _t0 = time.monotonic()
            await store.flush_dirty_async(max_batch=150)
            try:
                from nexichat.healing.watchdog import record_bg_job_run
                record_bg_job_run("user_graph_flush", (time.monotonic() - _t0) * 1000.0)
            except Exception:
                pass
        except asyncio.CancelledError:
            try:
                await asyncio.wait_for(asyncio.to_thread(store.flush_dirty_sync, max_batch=500), timeout=4.0)
            except Exception:
                pass
            raise
        except Exception:
            pass
