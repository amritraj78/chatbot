"""NexiCore v4.0 Storage Engine — Routine Topic Cooldown Lock Helpers."""

from __future__ import annotations

import math
import time
from typing import List, Optional

from nexichat.brain.config.patterns import (
    _ROUTINE_TOPIC_COOLDOWNS,
    _ROUTINE_TOPIC_PATTERNS,
)
from nexichat.storage_engine.graph_models import UserGraphRecord


def lock_reply_topics(rec: UserGraphRecord, bot_reply: str, *, now_ts: Optional[float] = None) -> List[str]:
    """Record any routine topic asked in bot_reply so it is not repeated within its cooldown."""
    if not bot_reply:
        return []
    ts = time.time() if now_ts is None else float(now_ts)
    txt = str(bot_reply)
    locked_now: List[str] = []
    for topic_key, pat in _ROUTINE_TOPIC_PATTERNS:
        if pat.search(txt):
            rec.asked_topics[topic_key] = ts
            locked_now.append(topic_key)
    if locked_now:
        rec.updated_at = ts
    return locked_now


def get_active_locked_topics(rec: Optional[UserGraphRecord], *, now_ts: Optional[float] = None) -> List[str]:
    """Return currently active (on-cooldown) routine topic keys for this record."""
    if rec is None or not rec.asked_topics:
        return []
    ts = time.time() if now_ts is None else float(now_ts)
    active: List[str] = []
    for topic_key, last_asked in rec.asked_topics.items():
        cooldown = _ROUTINE_TOPIC_COOLDOWNS.get(topic_key, 3.0 * 3600.0)
        try:
            last_f = float(last_asked)
        except (TypeError, ValueError):
            continue
        if math.isfinite(last_f) and 0.0 <= (ts - last_f) < cooldown:
            active.append(topic_key)
    return sorted(active)


def is_candidate_repeating_locked_topic(
    rec: Optional[UserGraphRecord],
    candidate_reply: str,
    *,
    now_ts: Optional[float] = None,
) -> bool:
    """True if a candidate reply asks a routine topic currently on cooldown."""
    if rec is None or not candidate_reply:
        return False
    locked = set(get_active_locked_topics(rec, now_ts=now_ts))
    if not locked:
        return False
    txt = str(candidate_reply)
    for topic_key, pat in _ROUTINE_TOPIC_PATTERNS:
        if topic_key in locked and pat.search(txt):
            return True
    return False
