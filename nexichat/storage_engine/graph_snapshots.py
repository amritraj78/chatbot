"""NexiCore v4.0 Storage Engine — UserGraph Bucket & Compact Snapshot Helpers."""

from __future__ import annotations

import math
from typing import Any, Dict, List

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


def import_user_docs(cache: Dict[int, UserGraphRecord], docs: List[Dict[str, Any]]) -> int:
    """Restore user_graph docs from Telegram DB without overwriting newer live RAM records."""
    restored = 0
    for doc in docs or []:
        if not isinstance(doc, dict) or not doc.get("user_id"):
            continue
        try:
            uid = int(doc["user_id"])
            incoming_ts = float(doc.get("updated_at", 0.0) or 0.0)
            if not math.isfinite(incoming_ts):
                incoming_ts = 0.0
            existing = cache.get(uid)
            existing_ts = float(existing.updated_at or 0.0) if existing is not None else -1.0
            if not math.isfinite(existing_ts):
                existing_ts = 0.0
            if existing is not None and existing_ts >= incoming_ts:
                continue
            cache[uid] = UserGraphRecord.from_doc(doc)
            restored += 1
        except (TypeError, ValueError):
            continue
    return restored
