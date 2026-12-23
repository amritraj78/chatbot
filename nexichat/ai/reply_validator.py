"""Reply Quality, Tag-Leak & Persona Consistency Validator (Master V2 Part 7)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

_LEAKED_TAG_RE = re.compile(
    r"(?:#(?:intent|emotion|situation|comfort|relationship|strategy)_tag\b|"
    r"\b(?:intent_tags|emotion_tags|situation_tags|response_strategy|completeness_tags)\s*:)",
    re.I,
)
_ROBOTIC_CLICHE_RE = re.compile(
    r"\b(?:as an ai language model|how can i assist you today|i am here to help you|"
    r"certainly! here is|feel free to ask me anything)\b",
    re.I,
)
_JOKING_EMOJI_RE = re.compile(r"[😂🤣😆😜🎉]")


def validate_reply_quality(
    reply_text: str,
    *,
    turn_analysis: Optional[Dict[str, Any]] = None,
    recent_bot_replies: Sequence[str] = (),
) -> Dict[str, Any]:
    """Validate a generated reply before delivery; never raises, always returns actionable diagnostics."""
    raw = str(reply_text or "").strip()
    reasons: List[str] = []
    if not raw:
        return {"ok": False, "reasons": ["empty_reply"], "sanitized_reply": ""}

    if _LEAKED_TAG_RE.search(raw):
        reasons.append("leaked_internal_tag")
        raw = _LEAKED_TAG_RE.sub("", raw).strip()

    if _ROBOTIC_CLICHE_RE.search(raw):
        reasons.append("robotic_assistant_tone")

    turn_tag = (turn_analysis or {}).get("turn_tag") or {}
    situations = set(turn_tag.get("situation_tags") or ())
    if situations & {"serious_discussion", "problem_discussion", "emotional_support"}:
        if _JOKING_EMOJI_RE.search(raw):
            reasons.append("inappropriate_joking_emoji_on_serious_turn")
            raw = _JOKING_EMOJI_RE.sub("", raw).strip()

    norm_raw = " ".join(raw.lower().split())
    for prev in recent_bot_replies or ():
        if norm_raw and norm_raw == " ".join(str(prev or "").lower().split()):
            reasons.append("duplicate_recent_reply")
            break

    return {
        "ok": len(reasons) == 0,
        "reasons": reasons,
        "sanitized_reply": raw,
    }
