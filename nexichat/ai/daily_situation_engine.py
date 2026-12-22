"""Daily Conversational Situation Engine (Part 8)."""

from __future__ import annotations

import re
from typing import Any, Dict, Tuple

_SITUATION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("conversation_ending", re.compile(r"\b(?:bye+|byee+|good\s*night|gn\b|so\s*jao|baat\s+nhi\s+karni|chh?odo|baad\s+me)\b", re.I)),
    ("busy_day", re.compile(r"\b(?:busy\s+hu|kaam\s+bahut|meeting\s+hai|time\s+nhi|jaldi\s+me|baad\s+me\s+baat)\b", re.I)),
    ("exciting_news", re.compile(r"\b(?:selected|pass\s+ho\s+gaya|good\s+news|jeet\s+gaya|rank\s+aayi|party|woohoo|yay+)\b", re.I)),
    ("study_work_discussion", re.compile(r"\b(?:exam|paper|jee|neet|syllabus|python|code|bug|office|project|interview|padhai)\b", re.I)),
    ("problem_discussion", re.compile(r"\b(?:problem|issue|stuck|tension|stress|pareshan|samajh\s+nhi\s+aa|help|failed|haar)\b", re.I)),
)


def detect_daily_situation(
    user_text: str,
    *,
    comfort_state: str = "neutral",
    emotion_label: str = "neutral",
) -> Dict[str, Any]:
    """Classify genuine evidence-backed conversational situation without inventing facts."""
    if comfort_state == "conversation_ending_requested":
        return {"situation": "conversation_ending", "allow_followup": False, "tone_hint": "calm_respectful_goodbye"}

    t = (user_text or "").strip()
    for sit_key, pat in _SITUATION_PATTERNS:
        if pat.search(t):
            allow_q = sit_key not in ("conversation_ending", "busy_day")
            return {"situation": sit_key, "allow_followup": allow_q, "tone_hint": sit_key}

    if emotion_label in ("sad", "worried", "disappointed", "frustrated"):
        return {"situation": "problem_discussion", "allow_followup": True, "tone_hint": "supportive_listening"}

    return {"situation": "casual_chat", "allow_followup": len(t.split()) >= 4, "tone_hint": "natural_casual"}
