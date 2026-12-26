"""Contextual Reaction Candidate & Burst Target Message Selector (Master V2 Part 5)."""

from __future__ import annotations

from typing import Any, Dict, Optional, Set

from nexichat.ai.reaction_policy import (
    BLOCKED_COMFORTS,
    SENSITIVE_EMOTIONS,
    SENSITIVE_SITUATIONS,
    get_allowed_reactions,
)


def select_reaction_candidate(
    turn_analysis: Dict[str, Any],
    *,
    min_confidence: float = 0.70,
    allowlist: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """Select the single best reaction emoji & target message ID for a logical conversation turn."""
    turn_tag = (turn_analysis or {}).get("turn_tag") or {}
    target_mid = int((turn_analysis or {}).get("reaction_target_message_id") or turn_tag.get("message_id") or 0)
    if target_mid <= 0:
        return {"eligible": False, "emoji": "", "target_message_id": 0, "confidence": 0.0, "reason": "no_target_message"}

    situations = set(turn_tag.get("situation_tags") or ())
    if situations & SENSITIVE_SITUATIONS:
        return {"eligible": False, "emoji": "", "target_message_id": target_mid, "confidence": 0.0, "reason": "sensitive_situation"}

    if str(turn_tag.get("comfort_tag") or "neutral") in BLOCKED_COMFORTS:
        return {"eligible": False, "emoji": "", "target_message_id": target_mid, "confidence": 0.0, "reason": "comfort_boundary"}

    intents = set(turn_tag.get("intent_tags") or ())
    if "greeting" in intents or ("question" in intents and "humour" not in intents and "achievement" not in intents):
        return {"eligible": False, "emoji": "", "target_message_id": target_mid, "confidence": 0.0, "reason": "plain_greeting_or_question"}

    for em in (turn_tag.get("emotion_tags") or ()):
        if isinstance(em, dict) and em.get("label") in SENSITIVE_EMOTIONS and float(em.get("confidence", 0.0)) >= 0.60:
            return {"eligible": False, "emoji": "", "target_message_id": target_mid, "confidence": 0.0, "reason": "sensitive_emotion"}

    rx = turn_tag.get("reaction") or {}
    emoji = str(rx.get("candidate") or "").strip()
    conf = float(rx.get("confidence") or 0.0)
    allowed = get_allowed_reactions(allowlist)

    if not rx.get("appropriate") or not emoji or emoji not in allowed:
        return {"eligible": False, "emoji": "", "target_message_id": target_mid, "confidence": conf, "reason": "unsupported_or_ineligible"}

    if conf < float(min_confidence):
        return {"eligible": False, "emoji": "", "target_message_id": target_mid, "confidence": conf, "reason": "low_confidence"}

    # R3-5: Stranger compliments must never receive a romantic heart reaction
    rel_stage = str((turn_analysis or {}).get("rel_stage") or turn_tag.get("rel_stage") or "").strip().lower()
    is_stranger = bool((turn_analysis or {}).get("is_stranger")) or rel_stage in ("new", "stranger")
    if is_stranger and emoji == "❤️":
        emoji = "👍" if "👍" in allowed else ("😊" if "😊" in allowed else "")
        if not emoji:
            return {"eligible": False, "emoji": "", "target_message_id": target_mid, "confidence": conf, "reason": "stranger_heart_blocked"}

    return {
        "eligible": True,
        "emoji": emoji,
        "target_message_id": target_mid,
        "confidence": conf,
        "reason": "approved",
    }
