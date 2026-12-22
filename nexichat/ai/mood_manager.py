"""Temporal Mood Manager with Current-Turn Priority & Decay (Part 5)."""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

_DECAY_SECONDS = 4 * 3600.0  # Older emotions decay cleanly within hours; never linger next day


def resolve_current_mood(
    user_id: int,
    current_emotion: Dict[str, Any],
    *,
    bot_id: Optional[Any] = None,
    now_ts: Optional[float] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """
    Ensure current-turn emotions take strict priority over old emotional summaries,
    and yesterday's mood never remains permanently pinned onto today's conversation.
    """
    from nexichat.database.cold_store import get_emotional_context_db, save_emotional_context_db

    now = float(now_ts if now_ts is not None else time.time())
    cur_label = str(current_emotion.get("detected_emotion") or "neutral")
    cur_conf = float(current_emotion.get("confidence") or 0.5)
    cur_ev = str(current_emotion.get("evidence_type") or "possible_signal")
    cur_ctx = str(current_emotion.get("conversation_context") or "casual")
    cur_tone = str(current_emotion.get("recommended_tone") or "neutral")

    prev = get_emotional_context_db(user_id, bot_id=bot_id) if user_id else None
    prev_age = (now - float(prev.get("updated_ts") or 0.0)) if prev else 1e9

    # Never carry over yesterday's emotion, and let strong explicit current emotion override history
    effective = dict(current_emotion)
    if (
        prev
        and prev_age < _DECAY_SECONDS
        and cur_ev == "ambiguous_text"
        and cur_label == "uncertain"
        and float(prev.get("confidence") or 0.0) >= 0.80
        and str(prev.get("detected_emotion")) in ("sad", "worried")
    ):
        # Soft supportive caution only while same recent emotional episode is fresh (<4h)
        effective["recommended_tone"] = "gentle_neutral"
        effective["previous_recent_emotion"] = str(prev.get("detected_emotion"))
    elif prev and prev_age >= _DECAY_SECONDS:
        effective["stale_history_ignored"] = True

    if persist and user_id and (cur_ev != "ambiguous_text" or cur_label != "uncertain"):
        save_emotional_context_db(
            user_id,
            bot_id=bot_id,
            detected_emotion=cur_label,
            confidence=cur_conf,
            evidence_type=cur_ev,
            conversation_context=cur_ctx,
            recommended_tone=cur_tone,
            updated_ts=now,
        )
    return effective
