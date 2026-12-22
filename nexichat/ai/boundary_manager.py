"""Boundary Enforcement Manager Separate from Relationship Familiarity (Part 4)."""

from __future__ import annotations

from typing import Any, Dict, Optional

from nexichat.ai.comfort_engine import classify_topic, evaluate_topic_comfort


def evaluate_boundaries(
    user_id: int,
    user_text: str,
    *,
    relationship_level: str = "unknown",
    topic: Optional[str] = None,
    bot_id: Optional[Any] = None,
    now_ts: Optional[float] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """
    Combine topic comfort tracking and behavioral boundary checks so even close/best friends
    respect opted-out topics, stop requests, and sensitive discussions.
    """
    cur_topic = topic or classify_topic(user_text)
    comfort_info = evaluate_topic_comfort(
        user_id,
        user_text,
        topic=cur_topic,
        relationship_level=relationship_level,
        bot_id=bot_id,
        now_ts=now_ts,
        persist=persist,
    )
    state = comfort_info["comfort_state"]
    opt_out = bool(comfort_info["opt_out"])

    override_reply: Optional[str] = None
    allow_topic_continuation = True

    if state == "conversation_ending_requested":
        allow_topic_continuation = False
        override_reply = "theek hai koi baat nhi, apna dhyan rakhna jab man ho tab baat kar lena"
    elif opt_out:
        allow_topic_continuation = False
        override_reply = "theek hai is topic pe baat nhi karte, koi aur normal baat kar lete hain"
    elif state == "uncomfortable" and comfort_info.get("strikes", 0) >= 1 and cur_topic in ("romance_personal", "personal_location"):
        allow_topic_continuation = False
        override_reply = "nahi ye sab personal baatein main share nhi karti, normal baat karo please"

    return {
        "topic": cur_topic,
        "comfort_state": state,
        "opt_out": opt_out,
        "strikes": int(comfort_info.get("strikes") or 0),
        "allow_topic_continuation": allow_topic_continuation,
        "override_reply": override_reply,
    }


def set_topic_opt_out(user_id: int, topic: str, *, opt_out: bool = True, bot_id: Optional[Any] = None) -> bool:
    """Explicitly mark or clear a topic opt-out boundary for a user."""
    from nexichat.database.cold_store import set_topic_comfort_boundary_db

    return set_topic_comfort_boundary_db(
        user_id,
        topic,
        bot_id=bot_id,
        comfort_state="uncomfortable" if opt_out else "neutral",
        opt_out=opt_out,
        reason="explicit_user_opt_out" if opt_out else "cleared",
    )
