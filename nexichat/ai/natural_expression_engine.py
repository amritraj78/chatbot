"""Natural Expression, Anti-Repetition, Language Fingerprint & Rhythm Engine (Master V3 #2, #8, #9)."""

from __future__ import annotations

import re
from collections import deque
from typing import Any, Deque, Dict, Optional, Tuple

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_MARKERS_RE = re.compile(
    r"\b(?:kya|hai|nahi|nhi|yaar|arey|haan|achha|theek|tum|aap|kaise|kahan|batao|samajh|bhai|kal|aaj|"
    r"mera|meri|mere|gaya|gayi|aur|raha|rahi|lag|chhodo|baat|hua|hui|mein|bahut|thoda|toh|bas|sab|koi|matlab)\b",
    re.I,
)

NATURAL_EXPRESSIONS: Dict[str, Tuple[str, ...]] = {
    "acknowledgement": ("achhaaa", "haan samajh gayi", "ohh, ab samajh aaya", "accha toh ye baat hai"),
    "surprise": ("sachi?", "wait, kya?", "arey sachi?"),
    "casual_open": ("arey", "acha", "hmm"),
    "light_humour": ("haha", "hehe", "haha 😂"),
}


class NaturalExpressionEngine:
    """Tracks recent openings/expressions per user to keep Hinglish/Hindi/English phrasing fresh and organic."""

    def __init__(self, *, max_history: int = 8) -> None:
        self._recent_openings: Dict[int, Deque[str]] = {}
        self._recent_expressions: Dict[int, Deque[str]] = {}
        self._max_history = max(3, int(max_history))

    def clear_user(self, user_id: int) -> None:
        uid = int(user_id or 0)
        self._recent_openings.pop(uid, None)
        self._recent_expressions.pop(uid, None)

    def _evict_if_large(self, keep_uid: int) -> None:
        if len(self._recent_openings) > 2000:
            for k in list(self._recent_openings.keys())[:250]:
                if k != keep_uid:
                    self._recent_openings.pop(k, None)
                    self._recent_expressions.pop(k, None)

    def pick_expression(
        self,
        user_id: int,
        category: str,
        *,
        frequency_gate: float = 0.35,
        turn_index: int = 0,
    ) -> Optional[str]:
        """Return a non-repetitive natural expression when frequency gate permits, else None."""
        uid = int(user_id or 0)
        pool = NATURAL_EXPRESSIONS.get(category)
        if not pool or frequency_gate <= 0.0:
            return None
        # Deterministic cadence check so expressions are never forced on every single turn
        step = max(2, int(round(1.0 / min(1.0, max(0.1, frequency_gate)))))
        if turn_index > 0 and (turn_index % step) != 0:
            return None
        used = self._recent_expressions.setdefault(uid, deque(maxlen=self._max_history))
        self._evict_if_large(uid)
        for expr in pool:
            if expr not in used:
                used.append(expr)
                return expr
        return None

    def is_repetitive_opening(self, user_id: int, reply_text: str) -> bool:
        """Check if the first two words repeat any of the user's recent bot reply openings."""
        uid = int(user_id or 0)
        words = " ".join(str(reply_text or "").lower().split()).split()
        if not words:
            return False
        opening = " ".join(words[:2])
        hist = self._recent_openings.get(uid)
        return bool(hist and opening in hist)

    def record_reply_opening(self, user_id: int, reply_text: str) -> None:
        uid = int(user_id or 0)
        words = " ".join(str(reply_text or "").lower().split()).split()
        if not words or not uid:
            return
        hist = self._recent_openings.setdefault(uid, deque(maxlen=self._max_history))
        self._evict_if_large(uid)
        hist.append(" ".join(words[:2]))


def build_language_fingerprint(user_text: str, *, preferred_language: str = "") -> Dict[str, Any]:
    """Detect script & conversational register without mimicking artificial spelling errors."""
    raw = str(user_text or "").strip()
    pref = str(preferred_language or "").strip().lower()
    if pref in ("hindi", "devanagari") or _DEVANAGARI_RE.search(raw):
        lang = "hindi_devanagari"
    elif pref == "english" or (raw and not _HINGLISH_MARKERS_RE.search(raw) and raw.isascii()):
        lang = "english"
    else:
        lang = "hinglish"
    return {
        "language": lang,
        "allow_natural_switching": True,
        "preserve_clean_spelling": True,
        "mirror_typos": False,
    }


def select_conversation_rhythm(turn_analysis: Dict[str, Any], *, combined_length: int = 0) -> Dict[str, Any]:
    """Choose natural reply rhythm from turn tags without artificial typing-split gimmicks."""
    turn_tag = (turn_analysis or {}).get("turn_tag") or {}
    intents = set(turn_tag.get("intent_tags") or ())
    situations = set(turn_tag.get("situation_tags") or ())
    strategies = set(turn_tag.get("response_strategy") or ())

    if "farewell" in intents or "conversation_ending" in intents:
        return {"rhythm": "natural_ending", "target_sentences": 1, "allow_followup": False, "force_split": False}
    if "greeting" in intents and combined_length < 40:
        return {"rhythm": "short_ack", "target_sentences": 1, "allow_followup": True, "force_split": False}
    if "multi_question" in intents or "detailed_explanation" in strategies:
        return {"rhythm": "multi_part_explanation", "target_sentences": 4, "allow_followup": False, "force_split": False}
    if situations & {"serious_discussion", "problem_discussion", "emotional_support"}:
        return {"rhythm": "contextual_paragraph", "target_sentences": 3, "allow_followup": True, "force_split": False}
    if "topic_change" in intents:
        return {"rhythm": "topic_transition", "target_sentences": 2, "allow_followup": True, "force_split": False}
    return {"rhythm": "brief_casual", "target_sentences": 2, "allow_followup": True, "force_split": False}


natural_expression_engine = NaturalExpressionEngine()
