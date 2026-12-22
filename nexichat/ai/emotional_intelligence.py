"""Emotional Intelligence Coordinator & Non-Manipulative Empathy Guard (Part 5)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from nexichat.ai.emotion_detector import detect_emotion_context
from nexichat.ai.mood_manager import resolve_current_mood

_MANIPULATION_RE = re.compile(
    r"(?:agar\s+baat\s+nhi\s+karoge\s+toh\s+main\s+ro\s+dungi|tumhe\s+meri\s+kadar\s+nhi|"
    r"main\s+akeli\s+pad\s+jaungi|sirf\s+tum\s+hi\s+ho\s+mere|i\s+will\s+cry\s+if\s+you\s+leave|"
    r"make\s+you\s+jealous)",
    re.IGNORECASE,
)


def analyze_emotional_intelligence(
    user_id: int,
    user_text: str,
    *,
    recent_history: Optional[List[Dict[str, Any]]] = None,
    conversation_context: str = "casual",
    bot_id: Optional[Any] = None,
    now_ts: Optional[float] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """Run full emotional classification + temporal decay + empathetic tone recommendation."""
    detected = detect_emotion_context(
        user_text,
        recent_history=recent_history,
        conversation_context=conversation_context,
    )
    resolved = resolve_current_mood(
        user_id,
        detected,
        bot_id=bot_id,
        now_ts=now_ts,
        persist=persist,
    )
    return resolved


def sanitize_manipulative_empathy(reply_text: str) -> str:
    """Prevent guilt, jealousy, or emotional dependency manipulation in outgoing replies."""
    txt = str(reply_text or "").strip()
    if not txt:
        return txt
    if _MANIPULATION_RE.search(txt):
        return "koi baat nhi aaram se apna kaam karo, jab free ho tab baat kar lena"
    return txt
