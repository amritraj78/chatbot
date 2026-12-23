"""Social Intelligence, Register, Etiquette, Idioms, Teasing, Transitions & Formatting Engine (Master V4)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

_INDIAN_IDIOMS: Dict[str, Dict[str, str]] = {
    "scene kya hai": {"meaning": "what is the plan or situation", "register": "casual"},
    "kya scene hai": {"meaning": "what is going on or planned", "register": "casual"},
    "jugaad": {"meaning": "clever improvised workaround", "register": "casual"},
    "timepass": {"meaning": "light casual activity to pass time", "register": "casual"},
    "pakka": {"meaning": "definite or confirmed", "register": "casual"},
    "chill maar": {"meaning": "relax, do not stress", "register": "casual"},
    "bawaal": {"meaning": "amazing or chaotic depending on context", "register": "casual"},
    "kya hi bolu": {"meaning": "mild exasperation or disbelief", "register": "expressive"},
    "dimag ka dahi": {"meaning": "feeling mentally overwhelmed or confused", "register": "expressive"},
    "mast": {"meaning": "great or enjoyable", "register": "casual"},
}

_SARCASM_MARKERS_RE = re.compile(
    r"(?:🙄|😒|\b(?:wah\s+kya\s+baat\s+hai|great\s+just\s+great|yeah\s+right|"
    r"bilkul\s+genius|kya\s+zabardast\s+kismat|obviously\s+not|totally\s+love\s+when)\b)",
    re.I,
)
_AMBIGUOUS_ONLY_RE = re.compile(
    r"^(?:wo\s+wala|that\s+thing|iska\s+kya|same\s+thing|uske\s+baare\s+mein|it|that|this)[\s.!?]*$",
    re.I,
)
_DISENGAGE_CUE_RE = re.compile(r"^(?:hm+|k+|ok+|fine|whatever|chhodo|rehne\s+do)[\s.!]*$", re.I)


def select_social_register(
    relationship_level: str = "unknown",
    *,
    situation_tags: Sequence[str] = (),
    is_group: bool = False,
) -> Dict[str, Any]:
    """Adapt communication formality and social register from relationship, situation, and chat type."""
    rel = str(relationship_level or "unknown").strip().lower()
    sits = set(situation_tags or ())
    if sits & {"serious_discussion", "problem_discussion", "emotional_support"}:
        return {"register": "warm_respectful", "formality": "medium", "use_slang": False}
    if rel in ("unknown", "acquaintance") or is_group:
        return {"register": "polite_friendly", "formality": "medium", "use_slang": False}
    if rel in ("close_friend", "best_friend"):
        return {"register": "relaxed_warm", "formality": "low", "use_slang": True}
    return {"register": "casual_friendly", "formality": "low_medium", "use_slang": True}


def evaluate_conversational_etiquette(intent_tags: Sequence[str], text: str = "") -> Dict[str, Any]:
    """Return etiquette guidance aligned with both etiquette tags and message_understanding intents (A15)."""
    intents = set(intent_tags or ())
    low = str(text or "").lower()
    if "apology" in intents or any(w in low for w in ("sorry", "maaf", "my bad", "sry")):
        return {"act": "apology", "response_style": "gracious_accept", "cue": "koi baat nahi, chill karo"}
    if "appreciation" in intents or any(w in low for w in ("thank", "thx", "shukriya", "dhanyawad")):
        return {"act": "gratitude", "response_style": "warm_welcome", "cue": "arey anytime yaar"}
    if "disagreement" in intents or "correction" in intents or "clarification" in intents:
        return {"act": "disagreement", "response_style": "calm_open", "cue": "fair point, samajh gayi"}
    if "greeting" in intents:
        return {"act": "greeting", "response_style": "natural_return_greeting", "cue": "hii, kaise ho?"}
    if "farewell" in intents:
        return {"act": "farewell", "response_style": "warm_goodbye", "cue": "bye, take care!"}
    if "emotional_sharing" in intents or "support_request" in intents:
        return {"act": "support", "response_style": "empathetic_listen", "cue": "main sun rahi hu, batao"}
    if "question" in intents:
        return {"act": "question", "response_style": "clear_direct", "cue": ""}
    if "casual_conversation" in intents or "playful_banter" in intents:
        return {"act": "casual", "response_style": "warm_casual", "cue": ""}
    return {"act": "general", "response_style": "natural", "cue": ""}


def interpret_social_cues(text: str, *, recent_history: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Interpret implicit conversational cues (low engagement, reluctance, warmth) with calibrated confidence."""
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return {"cue": "empty", "confidence": 0.0, "action": "wait"}
    if _DISENGAGE_CUE_RE.match(raw):
        short_streak = sum(
            1 for h in (recent_history or ())[-3:]
            if isinstance(h, dict) and len(str(h.get("text") or "").split()) <= 2
        )
        conf = 0.78 if short_streak >= 2 else 0.55
        return {"cue": "low_engagement_or_busy", "confidence": conf, "action": "keep_reply_brief_no_pressure"}
    if "?" in raw and len(raw.split()) >= 8:
        return {"cue": "high_curiosity", "confidence": 0.75, "action": "give_clear_engaged_answer"}
    return {"cue": "neutral_engaged", "confidence": 0.65, "action": "normal_flow"}


def calibrate_teasing(
    relationship_level: str = "unknown",
    *,
    comfort_state: str = "neutral",
    serious: bool = False,
) -> Dict[str, Any]:
    """Allow light respectful humour/teasing only for established comfortable friendships on non-serious topics."""
    rel = str(relationship_level or "unknown").strip().lower()
    comf = str(comfort_state or "neutral").strip().lower()
    if serious or comf in ("cautious", "uncomfortable", "boundary_requested", "topic_change_requested"):
        return {"allowed": False, "intensity": 0.0, "reason": "serious_or_boundary"}
    if rel in ("unknown", "acquaintance"):
        return {"allowed": False, "intensity": 0.0, "reason": "insufficient_familiarity"}
    if rel in ("close_friend", "best_friend"):
        return {"allowed": True, "intensity": 0.55, "reason": "comfortable_close_friendship"}
    return {"allowed": True, "intensity": 0.30, "reason": "light_friendly_banter"}


def build_topic_transition(previous_topic: str, new_topic: str) -> str:
    """Create a natural, low-friction bridge when transitioning between topics."""
    prev = str(previous_topic or "").strip()
    nxt = str(new_topic or "").strip()
    if not nxt or nxt.lower() == prev.lower():
        return ""
    return f"waise {nxt} ki baat karein toh"


def detect_ambiguity(text: str, *, has_context: bool = False) -> Dict[str, Any]:
    """Identify underspecified references that warrant a brief clarification instead of guessing."""
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return {"is_ambiguous": False, "clarification_prompt": ""}
    if _AMBIGUOUS_ONLY_RE.match(raw) and not has_context:
        return {
            "is_ambiguous": True,
            "clarification_prompt": "kis cheez ke baare mein bol rahe ho? thoda context batao na",
        }
    return {"is_ambiguous": False, "clarification_prompt": ""}


def interpret_indian_idioms(text: str) -> List[Dict[str, str]]:
    """Recognize common Indian Hinglish conversational expressions accurately without stereotyping."""
    low = " ".join(str(text or "").lower().split())
    found: List[Dict[str, str]] = []
    for phrase, meta in _INDIAN_IDIOMS.items():
        if re.search(rf"\b{re.escape(phrase)}\b", low):
            found.append({"phrase": phrase, "meaning": meta["meaning"], "register": meta["register"]})
    return found


def score_sarcasm_confidence(text: str, *, context_negative: bool = False) -> Dict[str, Any]:
    """Estimate sarcasm probability conservatively so genuine statements are not overinterpreted."""
    raw = str(text or "").strip()
    if not raw:
        return {"possible_sarcasm": False, "confidence": 0.0, "interpret_conservatively": True}
    hits = len(_SARCASM_MARKERS_RE.findall(raw))
    if hits == 0:
        return {"possible_sarcasm": False, "confidence": 0.10, "interpret_conservatively": True}
    conf = min(0.85, 0.45 + 0.20 * hits + (0.15 if context_negative else 0.0))
    return {
        "possible_sarcasm": conf >= 0.60,
        "confidence": round(conf, 3),
        "interpret_conservatively": conf < 0.75,
    }


def apply_formatting_preferences(
    reply_text: str,
    *,
    style: str = "casual",
    format_pref: str = "default",
) -> str:
    """Format reply cleanly according to user preference (concise, list, paragraph, default)."""
    raw = str(reply_text or "").strip()
    if not raw:
        return ""
    pref = str(format_pref or "default").strip().lower()
    if pref == "concise":
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw) if s.strip()]
        return " ".join(sents[:2]) if sents else raw
    if pref == "list" and "\n-" not in raw:
        parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", raw) if p.strip()]
        if len(parts) >= 2:
            return "\n".join(f"- {p}" for p in parts[:5])
    if style == "casual":
        return re.sub(r"!{3,}", "!!", raw)
    return raw


_NEUTRAL_TOPIC_RE = re.compile(
    r"\b(?:politics|election|bjp|congress|religion|caste|argument|controversy|debate|who\s+is\s+right|kaun\s+sahi\s+hai)\b",
    re.I,
)
_FORMAL_ADDR_RE = re.compile(r"\b(?:aap\s+bol|respect\s+se|formal\s+tone|keep\s+it\s+formal|sir\b|ma'?am\b)\b", re.I)
_CASUAL_ADDR_RE = re.compile(r"\b(?:tum\s+bol|tu\s+bol|casual\s+baat|friend\s+jaisa|normal\s+yaar)\b", re.I)


def evaluate_conversational_reciprocity(
    user_text: str,
    *,
    recent_history: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Balance conversational give-and-take so replies match user investment without over-questioning (V6 #79)."""
    words = len(str(user_text or "").split())
    user_turns = [
        len(str(h.get("text") or "").split())
        for h in (recent_history or ())[-4:]
        if isinstance(h, dict) and h.get("role") == "user"
    ]
    avg_user = (sum(user_turns) + words) / (len(user_turns) + 1)
    if words <= 2 and avg_user <= 4:
        return {"balance": "low_effort_match", "target_max_words": 10, "avoid_interrogation": True}
    if words >= 18 or avg_user >= 14:
        return {"balance": "engaged_full", "target_max_words": 55, "avoid_interrogation": False}
    return {"balance": "balanced", "target_max_words": 28, "avoid_interrogation": False}


def evaluate_conversational_neutrality(text: str) -> Dict[str, Any]:
    """Keep calm, balanced neutrality on controversial or polarizing topics without lecturing (V6 #85)."""
    raw = str(text or "").strip()
    if raw and _NEUTRAL_TOPIC_RE.search(raw):
        return {
            "require_neutrality": True,
            "tone": "calm_balanced_non_judgmental",
            "avoid_taking_sides": True,
        }
    return {
        "require_neutrality": False,
        "tone": "natural",
        "avoid_taking_sides": False,
    }


class UserFormalityMemory:
    """Remembers per-user preferred formality/addressing style across turns (V6 #91)."""

    def __init__(self) -> None:
        self._by_user: Dict[int, str] = {}

    def detect_and_update(self, user_id: int, text: str) -> str:
        uid = int(user_id or 0)
        raw = str(text or "").strip()
        pref: Optional[str] = None
        if _FORMAL_ADDR_RE.search(raw):
            pref = "formal_aap"
        elif _CASUAL_ADDR_RE.search(raw):
            pref = "casual_tum"
        if uid > 0 and pref is not None:
            if len(self._by_user) > 2000:
                for old_k in list(self._by_user.keys())[:250]:
                    if old_k != uid:
                        self._by_user.pop(old_k, None)
            self._by_user[uid] = pref
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_user_pref(uid, "formality", pref)
            except Exception:
                pass
        return self.get_formality(uid)

    def get_formality(self, user_id: int) -> str:
        uid = int(user_id or 0)
        if uid in self._by_user:
            return self._by_user[uid]
        if uid > 0:
            try:
                from nexichat.database.annotation_store import annotation_store
                stored = annotation_store.get_user_pref(uid, "formality")
                if stored:
                    self._by_user[uid] = stored
                    return stored
            except Exception:
                pass
        return "auto"

    def clear_user(self, user_id: int) -> None:
        uid = int(user_id or 0)
        self._by_user.pop(uid, None)
        if uid > 0:
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_user_pref(uid, "formality", "")
            except Exception:
                pass


user_formality_memory = UserFormalityMemory()
