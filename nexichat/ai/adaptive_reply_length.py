"""Adaptive Reply Length Engine (Part 9)."""

from __future__ import annotations

import re
from typing import Dict

LENGTH_CATEGORIES: Dict[str, Dict[str, int]] = {
    "very_short": {"min_words": 1, "max_words": 8},
    "short": {"min_words": 5, "max_words": 25},
    "medium": {"min_words": 20, "max_words": 60},
    "long": {"min_words": 50, "max_words": 120},
}

_DETAIL_REQUEST_RE = re.compile(
    r"\b(?:explain|samjhao|detail|details|poora\s+batao|step\s+by\s+step|how\s+to|why\s+does|"
    r"kya\s+hota\s+hai|poori\s+situation|guide\s+me|difference\s+between)\b",
    re.I,
)
_QUICK_PING_RE = re.compile(
    r"^(?:hi+|hii+|hey+|hello+|kkrh|kya\s+hua\??|kaise\s+ho\??|ok+|okk+|hmm+|haan+|theek\s+hai\??|gn|gm|bye+)[.!?\s]*$",
    re.I,
)


def compute_adaptive_reply_length(
    user_text: str,
    *,
    intent: str = "casual_conversation",
    situation: str = "casual_chat",
    emotion_label: str = "neutral",
    relationship_level: str = "unknown",
    user_pref_length: str = "auto",
) -> Dict[str, object]:
    """
    Determine dynamic reply size tier ('very_short', 'short', 'medium', 'long') for each message.
    Balances user preference, question complexity, emotion, and relationship depth.
    """
    t = (user_text or "").strip()
    wc = len(t.split())

    is_complex = bool(
        _DETAIL_REQUEST_RE.search(t)
        or wc >= 24
        or t.count("?") >= 2
        or intent == "complex_question"
    )
    if is_complex:
        spec = LENGTH_CATEGORIES["long"]
        return {"category": "long", **spec, "reason": "detailed_or_complex_query"}

    if situation in ("problem_discussion",) and emotion_label in ("sad", "worried", "disappointed", "confused"):
        spec = LENGTH_CATEGORIES["medium"]
        return {"category": "medium", **spec, "reason": "supportive_emotional_depth"}

    if situation == "study_work_discussion" and ("?" in t or wc >= 10):
        spec = LENGTH_CATEGORIES["medium"]
        return {"category": "medium", **spec, "reason": "study_or_work_explanation"}

    if situation in ("busy_day", "conversation_ending") or _QUICK_PING_RE.match(t) or wc <= 3:
        spec = LENGTH_CATEGORIES["very_short"]
        return {"category": "very_short", **spec, "reason": "brief_acknowledgement_or_greeting"}

    # Respect user historical brevity preference ONLY when detailed help isn't required
    if (user_pref_length or "").lower() == "short" and wc <= 12:
        spec = LENGTH_CATEGORIES["very_short"]
        return {"category": "very_short", **spec, "reason": "user_prefers_concise"}

    if relationship_level in ("close_friend", "best_friend") and wc >= 12:
        spec = LENGTH_CATEGORIES["medium"]
        return {"category": "medium", **spec, "reason": "conversational_friend_exchange"}

    spec = LENGTH_CATEGORIES["short"]
    return {"category": "short", **spec, "reason": "normal_conversational_turn"}
