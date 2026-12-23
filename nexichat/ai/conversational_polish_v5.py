"""Advanced Conversational Naturalness, Calibration & Continuity Engine (Master V5).

Complements existing V1-V4 modules without duplicating:
- Curiosity budget / coverage matrix / quoted attribution / attachment fusion (pragmatics_engine.py)
- Harmonizer / drift / overstatement guards (texting_style_engine.py)
- Signature phrase frequency (natural_expression_engine.py)
- Empathy/listening & misinterpretation repair (conversation_repair_engine.py)
- Memory freshness & derived invalidation (history_retrieval.py)
"""

from __future__ import annotations

import math
import re
import threading
from typing import Any, Dict, List, Optional, Sequence

_EXIT_RE = re.compile(
    r"\b(?:bye+|byee+|good\s*night|gn+|sona\s+hai|sone\s+ja\s+rah[ai]|"
    r"baad\s+me(?:in)?\s+baat|chalta\s+hu|chalti\s+hu|nikalna\s+hai|ttyl|talk\s+later)\b",
    re.I,
)
_ACK_TOKENS_RE = re.compile(
    r"^(?:accha+|achha+|hmm+|hm+|ok+|okay+|got\s+it|samajh\s+gayi|haan+|haa+|oh+|ohh+)\b",
    re.I,
)
_REAL_WORLD_CLAIM_RE = re.compile(
    r"\b(?:i\s+just\s+walked|main\s+abhi\s+(?:bahar|market|cafe|school|college|office)\s+(?:se\s+aayi|mein\s+hu)|"
    r"i\s+ate\s+at|maine\s+abhi\s+(?:hospital|bank|flight)\s+mein)\b",
    re.I,
)
_HIGH_ENERGY_RE = re.compile(r"(?:!{2,}|🔥|🎉|🥳|🤣|😂|\b(?:yay+|omg+|bawaal|crazy|hyped|mast|awesome|woohoo)\b)", re.I)
_LOW_ENERGY_RE = re.compile(r"(?:😴|😔|😞|\b(?:tired|thak\s+gaya|thak\s+gayi|neend|sleepy|boring|low\s+feel)\b)", re.I)

_ACK_POOL: Sequence[str] = (
    "accha",
    "hmm samjhi",
    "fair enough",
    "got you",
    "sahi baat hai",
)


def calibrate_acknowledgement(recent_openings: Sequence[str] = (), *, preferred_lang: str = "hinglish") -> str:
    """Pick a varied, natural acknowledgement that avoids repeating recent turn openings."""
    recent_low = {" ".join(str(x or "").lower().split()) for x in (recent_openings or ())[-4:]}
    pool = (
        ("got you", "fair enough", "makes sense", "heard you")
        if preferred_lang == "english"
        else _ACK_POOL
    )
    for cand in pool:
        first = cand.split()[0].lower()
        if not any(r.startswith(first) for r in recent_low):
            return cand
    return pool[0]


def compute_structure_fingerprint(reply_text: str) -> str:
    """Compact structural signature of a reply (length bucket + punctuation + list/question shape)."""
    raw = str(reply_text or "").strip()
    if not raw:
        return "empty"
    words = len(raw.split())
    bucket = "S" if words <= 8 else ("M" if words <= 24 else "L")
    q = "Q" if "?" in raw else "D"
    ex = "E" if "!" in raw else "P"
    lst = "B" if ("\n-" in raw or "\n1." in raw) else "T"
    return f"{bucket}:{q}:{ex}:{lst}"


def detect_structure_repetition(reply_text: str, recent_fingerprints: Sequence[str] = ()) -> Dict[str, Any]:
    """Flag monotonous response shapes when the last 2+ replies share the exact same fingerprint."""
    fp = compute_structure_fingerprint(reply_text)
    recent = list(recent_fingerprints or ())[-3:]
    repeat_count = sum(1 for r in recent if r == fp)
    return {"fingerprint": fp, "repeated": repeat_count >= 2, "repeat_count": repeat_count}


def calibrate_conversation_energy(
    user_text: str,
    *,
    emotion_label: str = "neutral",
    recent_history: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Calibrate conversational energy (low, calm, balanced, upbeat) to match the user naturally."""
    raw = str(user_text or "").strip()
    emo = str(emotion_label or "neutral").strip().lower()
    if emo in ("sad", "tired", "anxious", "stressed") or _LOW_ENERGY_RE.search(raw):
        return {"level": "calm_low", "emoji_budget": 0, "pace": "gentle"}
    if emo in ("excited", "happy", "playful") or _HIGH_ENERGY_RE.search(raw):
        return {"level": "upbeat", "emoji_budget": 1, "pace": "lively"}
    if raw and len(raw.split()) <= 3:
        return {"level": "calm", "emoji_budget": 0, "pace": "concise"}
    return {"level": "balanced", "emoji_budget": 1, "pace": "natural"}


def get_habit_signature(profile_id: str = "default") -> Dict[str, Any]:
    """Canonical subtle texting habit profile (lowercase casual flow, restrained punctuation)."""
    return {
        "profile_id": str(profile_id or "default"),
        "prefer_lowercase_casual": True,
        "max_exclamations": 1,
        "avoid_trailing_period_on_short": True,
        "max_consecutive_questions": 1,
    }


def resolve_reply_target(
    *,
    is_group: bool = False,
    mentioned_bot: bool = False,
    is_reply_to_bot: bool = False,
    quoted_sender_name: str = "",
) -> Dict[str, Any]:
    """Disambiguate who a message is addressed to, especially inside multi-user Telegram groups."""
    if not is_group:
        return {
            "target": "bot_dm",
            "should_reply": True,
            "use_quoted_context": bool(quoted_sender_name),
            "quoted_sender": str(quoted_sender_name or ""),
        }
    if is_reply_to_bot or mentioned_bot:
        return {
            "target": "bot_group_addressed",
            "should_reply": True,
            "use_quoted_context": bool(quoted_sender_name),
            "quoted_sender": str(quoted_sender_name or ""),
        }
    if quoted_sender_name:
        return {
            "target": "other_user_reply",
            "should_reply": False,
            "use_quoted_context": True,
            "quoted_sender": str(quoted_sender_name),
        }
    return {
        "target": "group_open_context",
        "should_reply": False,
        "use_quoted_context": False,
        "quoted_sender": "",
    }


def enforce_character_knowledge_boundary(reply_text: str) -> Dict[str, Any]:
    """Detect claims of fabricated real-world physical experiences so persona stays honest and grounded."""
    raw = str(reply_text or "").strip()
    hit = bool(_REAL_WORLD_CLAIM_RE.search(raw))
    return {
        "within_boundary": not hit,
        "flagged_physical_claim": hit,
        "action": "reframe_transparently" if hit else "keep",
    }


def select_directness(
    intent: str = "casual_conversation",
    *,
    emotion_label: str = "neutral",
    comfort_state: str = "neutral",
) -> str:
    """Choose communication directness (direct_clear, balanced_warm, gentle_soft)."""
    if emotion_label in ("sad", "anxious", "hurt") or comfort_state in ("cautious", "uncomfortable"):
        return "gentle_soft"
    if intent in ("question", "complex_question", "technical_question"):
        return "direct_clear"
    return "balanced_warm"


def build_grounded_appreciation(text: str, *, source_fact: str = "") -> str:
    """Generate concise, specific, non-sycophantic appreciation grounded in what the user actually did."""
    fact = " ".join(str(source_fact or "").split()).strip()
    if fact:
        return f"nice yaar, {fact[:60]} ke liye respect hai"
    if "help" in str(text or "").lower() or "thank" in str(text or "").lower():
        return "arey anytime yaar"
    return "achha laga sunke"


def detect_graceful_exit(text: str) -> Dict[str, Any]:
    """Detect natural conversation closure cues and provide a warm, zero-pressure exit."""
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return {"is_exit": False, "suggested_close": ""}
    if _EXIT_RE.search(raw):
        if re.search(r"\b(?:gn+|good\s*night|sona\s+hai|sone\s+ja)\b", raw, re.I):
            return {"is_exit": True, "suggested_close": "good night, aaram se so jao"}
        return {"is_exit": True, "suggested_close": "thik hai, milte hain baad mein"}
    return {"is_exit": False, "suggested_close": ""}


def compute_memory_decay_score(
    ts: float,
    *,
    now_ts: float,
    salience: float = 1.0,
    half_life_days: float = 7.0,
    max_days: float = 14.0,
) -> float:
    """Exponential recency x salience decay score; strictly 0.0 once past the 14-day retention window."""
    age_days = max(0.0, (float(now_ts) - float(ts)) / 86400.0)
    if age_days > max_days:
        return 0.0
    hl = max(0.5, float(half_life_days))
    decayed = math.exp(-math.log(2.0) * age_days / hl)
    return round(max(0.0, min(1.0, decayed * max(0.1, float(salience)))), 4)


def detect_topic_staleness(topic: str, recent_topics: Sequence[str] = (), *, threshold: int = 3) -> Dict[str, Any]:
    """Detect repetitive circular discussion on the same topic over recent turns."""
    cur = str(topic or "").strip().lower()
    if not cur:
        return {"is_stale": False, "repeat_count": 0, "suggestion": ""}
    count = sum(1 for t in (recent_topics or ())[-6:] if str(t or "").strip().lower() == cur)
    stale = count >= max(2, int(threshold))
    return {
        "is_stale": stale,
        "repeat_count": count,
        "suggestion": "pivot_or_close_gently" if stale else "",
    }


def build_provider_failure_fallback(
    user_text: str,
    *,
    lang: str = "hinglish",
    is_question: bool = False,
) -> str:
    """Natural, state-preserving continuity reply when upstream LLM providers fail temporarily."""
    if lang == "english":
        if is_question:
            return "connection glitched for a sec, send that again? i'm right here"
        return "network blinked for a second, say that again?"
    if is_question:
        return "thoda network glitch ho gaya tha, ek baar phir puchho na"
    return "ek sec network atk gaya tha, kya bol rahe the?"


class ReplyStructureTracker:
    """Bounded per-user tracker for recent reply structure fingerprints."""

    def __init__(self, *, max_history: int = 4) -> None:
        self._recent: Dict[int, List[str]] = {}
        self._max_history = max(2, int(max_history))

    def record_and_check(self, user_id: int, reply_text: str, *, persist: bool = True) -> Dict[str, Any]:
        uid = int(user_id or 0)
        history = self._recent.get(uid, [])
        res = detect_structure_repetition(reply_text, history)
        if uid > 0:
            if len(self._recent) > 2000:
                for old_k in list(self._recent.keys())[:250]:
                    if old_k != uid:
                        self._recent.pop(old_k, None)
            updated = (history + [res["fingerprint"]])[-self._max_history :]
            self._recent[uid] = updated
        return res

    def clear_user(self, user_id: int) -> None:
        self._recent.pop(int(user_id or 0), None)


reply_structure_tracker = ReplyStructureTracker()
