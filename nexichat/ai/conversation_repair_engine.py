"""Conversation Repair, Listening-vs-Advice & Emotion Expression Calibration Engine (Master V3 #5, #6, #10)."""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

_CORRECTION_CUE_RE = re.compile(
    r"\b(?:nhi\s+maine\s+ye\s+nhi|nahi\s+mera\s+matlab|galat\s+samajh|you\s+misunderstood|"
    r"actually\s+i\s+meant|no\s+i\s+meant|maine\s+wo\s+nahi\s+bola|that'?s\s+not\s+what\s+i\s+said)\b",
    re.I,
)
_ADVICE_ASK_RE = re.compile(
    r"\b(?:kya\s+karu|kya\s+karun|suggest|advice|help\s+me\s+decide|what\s+should\s+i|batao\s+kya\s+karu)\b",
    re.I,
)
_EXPLAIN_ASK_RE = re.compile(r"\b(?:explain|samjhao|samjha\s+do|kaise\s+hota|how\s+does|why\s+does)\b", re.I)
_PRACTICAL_HELP_RE = re.compile(r"\b(?:fix|debug|code|script|step\s+by\s+step|formula|solve|calculate)\b", re.I)
_END_TOPIC_RE = re.compile(r"\b(?:chhodo\s+ye|leave\s+it|drop\s+it|baat\s+khatam|change\s+the\s+topic|rehnedo)\b", re.I)
_VENT_SHARE_RE = re.compile(
    r"\b(?:bas\s+batana\s+tha|just\s+wanted\s+to\s+share|bura\s+din|thak\s+gaya|thak\s+gayi|"
    r"stress\s+ho\s+raha|tension\s+ho\s+rahi|pareshan\s+hu|sad\s+feel)\b",
    re.I,
)


def detect_and_repair_misunderstanding(
    user_text: str,
    *,
    previous_bot_reply: str = "",
    user_id: int = 0,
    chat_id: int = 0,
    message_id: int = 0,
    record_event: bool = True,
) -> Dict[str, Any]:
    """Detect user correction of a misunderstanding and produce a non-defensive repair directive."""
    raw = " ".join(str(user_text or "").split()).strip()
    is_correction = bool(_CORRECTION_CUE_RE.search(raw))
    if not is_correction:
        return {"is_correction": False, "repair_directive": "", "corrected_claim": ""}

    if record_event and user_id > 0:
        try:
            from nexichat.database.annotation_store import annotation_store
            annotation_store.record_conversation_event(
                user_id=int(user_id),
                chat_id=int(chat_id),
                message_id=int(message_id),
                event_type="conversation_repair",
                payload={
                    "user_correction": raw[:180],
                    "previous_reply_excerpt": str(previous_bot_reply or "")[:120],
                },
            )
        except Exception:
            pass

    return {
        "is_correction": True,
        "repair_directive": (
            "Acknowledge the misunderstanding briefly and warmly without being defensive "
            "(e.g., 'ohh my bad, ab samajh gayi'), adopt the user's corrected meaning, and reply directly."
        ),
        "corrected_claim": raw[:200],
    }


def classify_listening_need(user_text: str, *, turn_analysis: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Identify whether the user wants advice, explanation, acknowledgement, venting, or topic closure."""
    raw = " ".join(str(user_text or "").split()).strip()
    turn_tag = (turn_analysis or {}).get("turn_tag") or {}
    situations = set(turn_tag.get("situation_tags") or ())
    intents = set(turn_tag.get("intent_tags") or ())

    if _END_TOPIC_RE.search(raw) or turn_tag.get("comfort_tag") == "topic_change_requested":
        return {"need": "end_topic", "give_unsolicited_advice": False, "ask_before_advising": False}
    if _PRACTICAL_HELP_RE.search(raw):
        return {"need": "practical_assistance", "give_unsolicited_advice": True, "ask_before_advising": False}
    if _ADVICE_ASK_RE.search(raw) or "advice_seeking" in intents:
        return {"need": "advice", "give_unsolicited_advice": True, "ask_before_advising": False}
    if _EXPLAIN_ASK_RE.search(raw):
        return {"need": "explanation", "give_unsolicited_advice": False, "ask_before_advising": False}
    if _VENT_SHARE_RE.search(raw) or bool(situations & {"serious_discussion", "problem_discussion", "emotional_support"}):
        return {
            "need": "share_and_acknowledgement",
            "give_unsolicited_advice": False,
            "ask_before_advising": True,
            "avoid_diagnosis": True,
        }
    if "personal_update" in intents or "achievement" in intents:
        return {"need": "acknowledgement", "give_unsolicited_advice": False, "ask_before_advising": False}
    return {"need": "casual_conversation", "give_unsolicited_advice": False, "ask_before_advising": False}


def calibrate_emotion_expression(
    detected_emotion: str,
    *,
    confidence: float = 0.5,
    relationship_level: str = "unknown",
    comfort_state: str = "neutral",
    serious: bool = False,
) -> Dict[str, Any]:
    """Calibrate expressed emotional intensity separately from detected emotion to prevent exaggeration."""
    conf = max(0.0, min(1.0, float(confidence or 0.0)))
    emo = str(detected_emotion or "neutral").strip().lower()
    rel = str(relationship_level or "unknown").strip().lower()
    comf = str(comfort_state or "neutral").strip().lower()

    if comf in ("uncomfortable", "boundary_requested", "topic_change_requested"):
        return {"tone": "calm_respectful", "intensity": 0.25, "allow_playful": False, "avoid_manipulation": True}
    if serious or emo in ("sad", "worried", "disappointed", "frustrated", "angry"):
        intensity = 0.45 if conf < 0.70 else 0.65
        return {"tone": "grounded_supportive", "intensity": intensity, "allow_playful": False, "avoid_manipulation": True}
    if emo in ("happy", "excited", "playful") and conf >= 0.70:
        rel_cap = 0.55 if rel in ("unknown", "acquaintance") else 0.75
        return {"tone": "warm_engaged", "intensity": rel_cap, "allow_playful": True, "avoid_manipulation": True}
    return {"tone": "natural_relaxed", "intensity": 0.40, "allow_playful": rel not in ("unknown",), "avoid_manipulation": True}
