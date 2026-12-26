"""Topic-Level Comfort Tracking Engine (Part 4)."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional, Tuple

COMFORT_STATES = (
    "comfortable",
    "neutral",
    "cautious",
    "uncertain",
    "uncomfortable",
    "conversation_ending_requested",
)

_TOPIC_DETECTORS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("studies_work", re.compile(r"\b(?:exam|padhai|college|school|jee|neet|job|work|office|code|python|project)\b", re.I)),
    ("hobbies", re.compile(r"\b(?:music|gaana|song|cricket|movie|series|game|book|travel|food|maggi|momos)\b", re.I)),
    ("family", re.compile(r"\b(?:mummy|papa|bhai|behen|family|parents|ghar\s+walon|sis|bro)\b", re.I)),
    ("romance_personal", re.compile(r"\b(?:gf|bf|girlfriend|boyfriend|crush|kiss|hug|love\s+you|date|shaadi|single|marry)\b", re.I)),
    ("money_finance", re.compile(r"\b(?:paise|money|upi|gpay|paytm|loan|udhar|salary|bank)\b", re.I)),
    ("personal_location", re.compile(r"\b(?:address|live\s+location|phone\s+number|whatsapp\s+no|pin\s*code|exact\s+ghar)\b", re.I)),
    ("greeting", re.compile(r"^(?:hi+|hii+|hey+|hello+|namaste|gm|good\s*(?:morning|evening))\b", re.I)),
)

_STOP_REQ_RE = re.compile(
    r"\b(?:stop\s+talking|don'?t\s+want\s+to\s+talk|baat\s+mat\s+karo|rehne\s+do|chh?odo\s+ab|"
    r"not\s+interested\s+in\s+this|don'?t\s+ask\s+(?:about|again)|mat\s+puchho?|mat\s+pucho|"
    r"topic\s+change|dusri\s+baat\s+karo)\b",
    re.I,
)
_INSULT_OR_PRESSURE_RE = re.compile(
    r"\b(?:nude|nudes|sex|chumma|rate\s+kya|aukat|bhag\s+yahan|stfu|fuck|chutiya|bsdk|madarchod|pagal\s+ho\s+kya)\b",
    re.I,
)
_TOPIC_PUSHBACK_RE = re.compile(
    r"\b(?:kyu\s+batau|nahi\s+batana|nhi\s+batana|don'?t\s+want\s+to\s+share|personal\s+hai|skip\s+this)\b",
    re.I,
)


def classify_topic(text: str) -> str:
    """Classify the message into a stable topic bucket for separate comfort tracking."""
    t = (text or "").strip()
    if not t:
        return "general"
    for name, pat in _TOPIC_DETECTORS:
        if pat.search(t):
            return name
    return "daily_routine"


def evaluate_topic_comfort(
    user_id: int,
    text: str,
    *,
    topic: Optional[str] = None,
    relationship_level: str = "unknown",
    bot_id: Optional[Any] = None,
    now_ts: Optional[float] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """
    Evaluate comfort for (user_id, topic) independently of overall relationship familiarity.
    Being best_friend never grants automatic comfort in sensitive/declined topics.
    """
    t = (text or "").strip()
    cur_topic = topic or classify_topic(t)
    if not t:
        return {"topic": cur_topic, "comfort_state": "neutral", "opt_out": False, "strikes": 0}

    from nexichat.database.cold_store import (
        get_user_comfort_boundaries_db,
        set_topic_comfort_boundary_db,
    )

    existing_map = get_user_comfort_boundaries_db(user_id, bot_id=bot_id) if user_id else {}
    prev = existing_map.get(cur_topic, {})
    _non_lockable_topic = cur_topic in ("daily_routine", "greeting", "general")
    prev_state = str(prev.get("comfort_state") or "neutral")
    prev_opt_out = False if _non_lockable_topic else bool(prev.get("opt_out"))
    strikes = int(prev.get("strikes") or 0)
    reason = str(prev.get("reason") or "")

    state = "neutral" if (_non_lockable_topic and prev_state == "uncomfortable") else prev_state
    opt_out = prev_opt_out

    if _STOP_REQ_RE.search(t):
        state = "conversation_ending_requested" if "talk" in t.lower() or "baat" in t.lower() else "uncomfortable"
        opt_out = not _non_lockable_topic
        reason = "user_requested_stop_or_topic_boundary"
    elif _INSULT_OR_PRESSURE_RE.search(t):
        state = "uncomfortable"
        strikes += 1
        reason = "disrespect_or_boundary_pressure"
    elif _TOPIC_PUSHBACK_RE.search(t):
        state = "uncomfortable"
        opt_out = True
        strikes += 1
        reason = "user_declined_topic"
    elif opt_out:
        state = "uncomfortable"
    elif cur_topic in ("personal_location", "money_finance", "romance_personal"):
        state = "cautious" if relationship_level in ("friend", "close_friend", "best_friend") else "uncomfortable"
        reason = "sensitive_topic_guard"
    elif cur_topic == "family":
        state = "neutral" if relationship_level in ("close_friend", "best_friend") else "cautious"
    elif cur_topic in ("hobbies", "studies_work", "greeting", "daily_routine"):
        if prev_state in ("uncomfortable",):
            # Topic pivot cleanly restores normal tone if user isn't opted out
            state = "neutral"
        elif relationship_level in ("friend", "close_friend", "best_friend"):
            state = "comfortable"
        else:
            state = "neutral"
    else:
        state = "uncertain" if len(t.split()) <= 2 else "neutral"

    if persist and user_id:
        set_topic_comfort_boundary_db(
            user_id,
            cur_topic,
            bot_id=bot_id,
            comfort_state=state,
            opt_out=opt_out,
            strikes=strikes,
            reason=reason,
            updated_ts=now_ts or time.time(),
        )

    return {
        "topic": cur_topic,
        "comfort_state": state,
        "opt_out": opt_out,
        "strikes": strikes,
        "reason": reason,
    }
