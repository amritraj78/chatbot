"""Helper functions for InstanceLeaderLease standby diagnostics and Mongo query builders."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Tuple


def log_standby_diag_throttled(
    lease: Any,
    logger: logging.Logger,
    sig: str,
    msg: str,
    *args: Any,
    min_interval_s: float = 300.0,
) -> None:
    now_m = time.monotonic()
    with lease._lock:
        if sig == lease._last_standby_diag_sig and (now_m - lease._last_standby_diag_ts) < max(30.0, min_interval_s):
            return
        lease._last_standby_diag_sig = sig
        lease._last_standby_diag_ts = now_m
    logger.warning(msg, *args)


def record_standby_holder(
    lease: Any,
    logger: logging.Logger,
    *,
    owner: str,
    rem_s: float,
    exp: Any = None,
    upd: Any = None,
    tok: int = 0,
    reason: str = "",
) -> None:
    reason_str = reason or f"held_by={owner[:36]}(rem={rem_s:.0f}s,tok={int(tok or 0)})"
    lease._step_down_local(reason_str)
    with lease._lock:
        if owner:
            lease._holder_id = owner
        if tok:
            lease._fencing_token = max(lease._fencing_token, int(tok))
    log_standby_diag_throttled(
        lease,
        logger,
        f"holder:{owner}:{int(tok or 0)}",
        "InstanceLeaderLease STANDBY: holder=%s rem=%.1fs tok=%d exp=%s upd=%s self=%s",
        owner or "<none>",
        rem_s,
        int(tok or 0),
        exp,
        upd,
        lease.instance_id,
    )


def build_renewal_args(lease_name: str, instance_id: str, ttl_s: float, now: float) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    return (
        {"_id": lease_name, "owner": instance_id, "expires_at": {"$gt": now}},
        {"$set": {"expires_at": now + ttl_s, "updated_at": now}},
    )


def build_acquire_args(
    lease_name: str,
    instance_id: str,
    ttl_s: float,
    max_skew: float,
    now: float,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    max_future_exp = now + max_skew
    stale_upd_cutoff = now - max(ttl_s * 2.0, 180.0)
    return (
        {
            "_id": lease_name,
            "$or": [
                {"owner": ""},
                {"owner": {"$exists": False}},
                {"expires_at": {"$exists": False}},
                {"expires_at": {"$lte": now}},
                {"expires_at": {"$gt": max_future_exp}},
                {"updated_at": {"$lt": stale_upd_cutoff}},
                {"owner": instance_id},
            ],
        },
        {"$set": {"owner": instance_id, "expires_at": now + ttl_s, "updated_at": now}, "$inc": {"fencing_token": 1}},
    )
