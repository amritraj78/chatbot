"""Pre-Reply Full-Chat Analyzer, Persistent Emotional State (naraz_level/mood), Style Mirroring & Repetition Guard."""

import re
from datetime import datetime, timedelta, timezone
import time
from typing import Any, Dict, List, Optional, Sequence

from nexichat.utils.cache_utils import BoundedDict
from nexichat.healing.watchdog import register_bounded_cache

_EMOTIONAL_STATES: Dict[Any, Dict[str, Any]] = register_bounded_cache(BoundedDict(max_size=2000))

_RE_APOLOGY = re.compile(
    r"\b(sorry|sry|maaf|mafi|maf|galti|galati|forgive|naraz\s+mat|bura\s+mat\s+mano)\b",
    re.IGNORECASE,
)
_RE_SAD = re.compile(
    r"\b(sad|udas|udaas|ro\s+raha|rona|heartbroken|breakup|akela|lonely|depressed|tension|stress|tota|toot\s+gaya|bimar|bukhar|fever)\b",
    re.IGNORECASE,
)
_RE_FLIRT = re.compile(
    r"\b(cute|pretty|beautiful|pyari|pyaari|sundar|love\s+you|crush|date|shaadi|gf|girlfriend|kiss|hug|jaan|baby|babu)\b",
    re.IGNORECASE,
)
_RE_GOODBYE = re.compile(
    r"\b(bye|byee|gn|good\s+night|sone\s+ja|chalta\s+hu|baat\s+karne\s+ka\s+man\s+nhi|chodo|baad\s+me)\b",
    re.IGNORECASE,
)
_RE_TEASING = re.compile(
    r"\b(pagal|buddhu|gadhi|nautanki|drama|chipkali|chudail|bhootni|jhoothi|chal\s+jhoothi)\b",
    re.IGNORECASE,
)
_RE_RESPECTFUL_AAP = re.compile(r"\b(aap|ap|aapka|aapko|apko|aapne|apne)\b", re.IGNORECASE)
_RE_CASUAL_TUM = re.compile(r"\b(tum|tm|tumhara|tumko|tumhe|tu|tera|tujhe)\b", re.IGNORECASE)
_RE_EXCITED = re.compile(
    r"\b(yay|yess|woohoo|jeeta|jeet\s+gaya|pass\s+ho\s+gaya|selected|promotion|party|khush|happy|amazing|mast\s+news|good\s+news|birthday|bday)\b",
    re.IGNORECASE,
)
_RE_DEEP_EMOTION = re.compile(
    r"\b(miss\s+you|yaad\s+aa\s+rahi|yaad\s+aati|dil\s+ki\s+baat|trust\s+you|special\s+ho|care\s+karta|always\s+with\s+you|baat\s+karke\s+accha)\b",
    re.IGNORECASE,
)
_IST_TZ = timezone(timedelta(hours=5, minutes=30))


def get_ist_vibe_hint(now_ts: Optional[float] = None) -> Dict[str, str]:
    """24/7 active natural Indian girl IST time-of-day vibe (never sleeps/pauses — always alive!)."""
    dt = datetime.fromtimestamp(time.time() if now_ts is None else float(now_ts), tz=_IST_TZ)
    hr = dt.hour
    if 5 <= hr < 11:
        return {"slot": "morning", "vibe": "fresh morning chai-time warmth, bright and cheerful"}
    if 11 <= hr < 17:
        return {"slot": "afternoon", "vibe": "relaxed afternoon home chill vibe"}
    if 17 <= hr < 22:
        return {"slot": "evening", "vibe": "lively evening snacks/music/chatty mood"}
    return {"slot": "late_night", "vibe": "cozy 24/7 late-night soft, heartfelt, and candid vibe (awake & attentive)"}


def _norm_tokens(text: str) -> List[str]:
    if not isinstance(text, str) or not text:
        return []
    return re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", text.lower())


def update_emotional_state(
    user_id: Any,
    user_text: str,
    *,
    is_rude: bool = False,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Track persistent mood & naraz_level (0..3) per user so anger persists across providers until apology/cooldown."""
    now = time.time() if now_ts is None else float(now_ts)
    state = dict(
        _EMOTIONAL_STATES.get(user_id)
        or {"mood": "normal", "naraz_level": 0, "naraz_until": 0.0, "updated_at": now}
    )

    # Cooldown decay if naraz timer expired
    if state["naraz_level"] > 0 and state["naraz_until"] > 0 and now >= state["naraz_until"]:
        state["naraz_level"] = max(0, state["naraz_level"] - 1)
        state["mood"] = "normal" if state["naraz_level"] == 0 else "naraz"
        state["naraz_until"] = now + 600.0 if state["naraz_level"] > 0 else 0.0

    text = user_text if isinstance(user_text, str) else ""
    if is_rude:
        state["naraz_level"] = min(3, int(state["naraz_level"]) + 1)
        state["mood"] = "naraz"
        state["naraz_until"] = now + (900.0 * state["naraz_level"])
    elif state["naraz_level"] > 0 and _RE_APOLOGY.search(text):
        state["naraz_level"] = max(0, int(state["naraz_level"]) - 1)
        state["mood"] = "normal" if state["naraz_level"] == 0 else "naraz"
        state["naraz_until"] = now + 300.0 if state["naraz_level"] > 0 else 0.0
    elif state["naraz_level"] == 0:
        if _RE_SAD.search(text):
            state["mood"] = "caring"
        elif _RE_DEEP_EMOTION.search(text):
            state["mood"] = "emotional_deep"
        elif _RE_EXCITED.search(text):
            state["mood"] = "excited"
        elif _RE_FLIRT.search(text):
            state["mood"] = "normal"
        elif _RE_TEASING.search(text):
            state["mood"] = "playful"
        else:
            state["mood"] = "normal"

    state["updated_at"] = now
    _EMOTIONAL_STATES[user_id] = state
    return state


def get_emotional_state(user_id: Any) -> Dict[str, Any]:
    return dict(
        _EMOTIONAL_STATES.get(user_id)
        or {"mood": "normal", "naraz_level": 0, "naraz_until": 0.0, "updated_at": 0.0}
    )


def detect_intent(user_text: str, *, is_rude: bool = False) -> str:
    if is_rude:
        return "rude"
    if not isinstance(user_text, str) or not user_text.strip():
        return "casual"
    if _RE_APOLOGY.search(user_text):
        return "apology"
    if _RE_SAD.search(user_text):
        return "sad_venting"
    if _RE_GOODBYE.search(user_text):
        return "goodbye"
    if _RE_FLIRT.search(user_text):
        return "boundary_platonic"
    if _RE_TEASING.search(user_text):
        return "teasing"
    if "?" in user_text or re.search(r"\b(kya|kyu|kyun|kaise|kab|kaha|kahan|kaun|why|what|how|when|where)\b", user_text, re.I):
        return "question"
    return "casual"


def detect_style_mirror(history_user_texts: Sequence[str]) -> Dict[str, Any]:
    """Mirror user's pronoun preference ('ap' vs 'tum') and typical message length."""
    valid = [t.strip() for t in history_user_texts if isinstance(t, str) and t.strip()]
    if not valid:
        return {"pronoun": "ap", "target_length": "short"}
    joined = " ".join(valid[-6:])
    aap_hits = len(_RE_RESPECTFUL_AAP.findall(joined))
    tum_hits = len(_RE_CASUAL_TUM.findall(joined))
    pronoun = "tum" if tum_hits > aap_hits else "ap"
    avg_words = sum(len(t.split()) for t in valid[-6:]) / max(1, len(valid[-6:]))
    target_length = "medium" if avg_words >= 12 else "short"
    return {"pronoun": pronoun, "target_length": target_length}


def find_open_question(history_user_texts: Sequence[str]) -> Optional[str]:
    """Find the most recent unanswered question from the user's last few messages."""
    for txt in reversed(list(history_user_texts)[-5:]):
        if isinstance(txt, str) and "?" in txt and len(txt.strip()) >= 4:
            return txt.strip()[:100]
    return None


def is_repetitive_reply(candidate: str, recent_bot_replies: Sequence[str], threshold: float = 0.72) -> bool:
    """Return True if candidate reply is too similar to any of the last 5 bot replies."""
    cand_tokens = set(_norm_tokens(candidate))
    if not cand_tokens:
        return False
    for prev in list(recent_bot_replies)[-5:]:
        prev_tokens = set(_norm_tokens(prev))
        if not prev_tokens:
            continue
        union = cand_tokens | prev_tokens
        if not union:
            continue
        jaccard = len(cand_tokens & prev_tokens) / len(union)
        if jaccard >= threshold:
            return True
    return False


def analyze_chat_turn(
    user_id: Any,
    user_text: str,
    *,
    history_user_texts: Sequence[str] = (),
    recent_bot_replies: Sequence[str] = (),
    is_rude: bool = False,
) -> Dict[str, Any]:
    """Full pre-reply chat analysis combining emotional continuity, intent, style mirror & open loop."""
    emo = update_emotional_state(user_id, user_text, is_rude=is_rude)
    intent = detect_intent(user_text, is_rude=is_rude)
    style = detect_style_mirror(list(history_user_texts) + ([user_text] if isinstance(user_text, str) else []))
    open_q = find_open_question(history_user_texts)
    ist_vibe = get_ist_vibe_hint()
    mood_map = {
        "naraz": "genuinely hurt/naraz — short, slightly sulky/firm until they apologize sweetly",
        "caring": "warm, deeply empathetic, comforting like a close Indian friend",
        "emotional_deep": "soft, heartfelt, affectionate, emotionally present",
        "excited": "super happy, enthusiastic, celebrating their good news naturally",
        "shy": "warm, polite, strictly platonic friend with clear boundaries",
        "playful": "witty, light teasing, fun masti energy",
        "normal": "natural, friendly, lively everyday Hinglish girl",
    }
    emo_cue = mood_map.get(emo["mood"], mood_map["normal"])
    return {
        "intent": intent,
        "mood": emo["mood"],
        "naraz_level": emo["naraz_level"],
        "pronoun": style["pronoun"],
        "target_length": style["target_length"],
        "open_question": open_q,
        "recent_bot_count": len(recent_bot_replies),
        "ist_slot": ist_vibe["slot"],
        "ist_vibe": ist_vibe["vibe"],
        "emotion_directive": f"Mood={emo['mood']} ({emo_cue}); IST={ist_vibe['vibe']}.",
    }


_RE_ROBOTIC_LEAK = re.compile(
    r"\b(as an ai|language model|artificial intelligence|i am an? (ai|bot)|openai|chatgpt|gemini|groq|assistant|how can i (assist|help) you today)\b",
    re.IGNORECASE,
)


def check_reply_quality(
    candidate: str,
    *,
    recent_bot_replies: Sequence[str] = (),
) -> Dict[str, Any]:
    """Verify reply accuracy & natural Indian girl quality before sending (blocks AI leaks, empty & repetitive replies)."""
    if not isinstance(candidate, str) or len(candidate.strip()) < 2:
        return {"ok": False, "reason": "empty_or_too_short"}
    clean = candidate.strip()
    if _RE_ROBOTIC_LEAK.search(clean):
        return {"ok": False, "reason": "robotic_ai_leak"}
    if is_repetitive_reply(clean, recent_bot_replies):
        return {"ok": False, "reason": "repetitive_reply"}
    return {"ok": True, "reason": "high_quality"}
