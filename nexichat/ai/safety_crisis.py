"""Crisis detection, canonical helpline replies, and media false-promise/echo guards."""

from __future__ import annotations

import random
import re
from typing import List, Optional

from nexichat.ai.safety_patterns import (
    _CRISIS_EXPLICIT_METHOD_RE,
    _CRISIS_FALSE_POSITIVE_RE,
    _CRISIS_FIRST_PERSON_INTENT_RE,
    _CRISIS_NEGATION_RE,
    _CRISIS_SOMATIC_IDIOM_RE,
    _CRISIS_SOMATIC_PHRASE_RE,
    _SELF_HARM_CRISIS_RE,
)

_MEDIA_PROMISE_EXPLICIT_RE = re.compile(
    r"(?:\b(?:pic|pics|photo|photos|selfie|tasveer|voice\s*note|audio)\b.{0,45}\b(?:bhej\s+(?:dungi|rahi|rhi|du)|send\s+kar(?:ungi|ti)|kal\s+bhej|subah\s+(?:\d{1,2}\s*baje\s+)?(?:tak\s+)?bhej|baad\s+mein?\s+(?:pakka\s+)?bhej)\w*|"
    r"\bnetwork\s+(?:thik|theek|sahi)\s+hote\s+hi.{0,30}bhej\w*|\bsubah\s+\d{1,2}\s*baje\s+(?:tak\s+)?bhej\s+dungi\b)",
    re.IGNORECASE,
)
_MEDIA_CONTEXT_ASK_RE = re.compile(
    r"\b(?:pic|pics|photo|photos|selfie|tasveer|voice\s*note|audio|bhejo|bhej\s*do|bhejogi|kab\s+bhej|kha\s+bheja|kahan\s+bheja)\b",
    re.IGNORECASE,
)
_MEDIA_PROMISE_AMBIENT_RE = re.compile(
    r"\b(?:abhi\s+(?:pakka\s+)?bhej\s+r[ae]?hi|pakka\s+(?:ab\s+)?bhej\s+r[ae]?hi|bas\s+(?:abhi\s+)?upload\s+ho\s+raha|"
    r"bhej\s+di\s+maine|lo\s+bhej\s+diya|check\s+kar\s+lo.{0,20}(?:aa\s+gayi|bhej)|aa\s+gayi\s+hogi|"
    r"(?:bas\s+)?2\s*min(?:ute)?\s+(?:de|ruk\w*).{0,20}bhej|bhej\s+dungi)\b",
    re.IGNORECASE,
)


def block_media_false_promise(reply_text: str, user_text: str = "") -> str:
    """Block AI hallucinations promising photos/selfies/voice notes later or lying that one was sent."""
    rt = str(reply_text or "").strip()
    if not rt:
        return rt
    ut = str(user_text or "").strip()
    if _MEDIA_PROMISE_EXPLICIT_RE.search(rt) or (ut and _MEDIA_CONTEXT_ASK_RE.search(ut) and _MEDIA_PROMISE_AMBIENT_RE.search(rt)):
        return random.choice([
            "photo ya voice note bhejna mere liye possible nahi hai yaar, bas chat pe hi baat kar sakte hain",
            "main apni photos online share nahi karti yaar, sirf text pe baat karo",
            "pic abhi kya kabhi bhi nahi bhej paungi, yahin chat pe normal baat karte hain",
        ])
    return rt


def guard_dm_verbatim_user_echo(
    reply_text: str,
    user_text: str,
    *,
    recent_bot_replies: Optional[List[str]] = None,
) -> str:
    """Prevent echoing back the user's own short DM message verbatim (e.g., 'Haan thanks' -> 'Haan thanks')."""
    rt = str(reply_text or "").strip()
    ut = str(user_text or "").strip()
    if not rt or not ut:
        return rt
    u_norm = re.sub(r"[^a-z0-9\u0900-\u097F]+", " ", ut.lower()).strip()
    r_norm = re.sub(r"[^a-z0-9\u0900-\u097F]+", " ", rt.lower()).strip()
    if u_norm and r_norm == u_norm and len(r_norm) >= 4:
        excl = {str(x or "").strip().lower() for x in (recent_bot_replies or []) if x}
        if re.search(r"\b(?:thanks|thank\s*you|thnx|shukriya|welcome)\b", u_norm):
            pool = ["koi baat nahi yaar", "arre mention not", "most welcome"]
        else:
            pool = ["aur batao kya chal raha hai", "achha, aur sab theek?", "haan bolo aur kya scene hai"]
        for cand in pool:
            if cand.lower() not in excl:
                return cand
        return pool[0]
    return rt


def detect_self_harm_crisis(text: str) -> bool:
    """Return True if user expresses self-harm/suicidal ideation (T3-1 / W4-1)."""
    if not isinstance(text, str) or not text.strip() or not _SELF_HARM_CRISIS_RE.search(text):
        return False
    cleaned = text
    if _CRISIS_NEGATION_RE.search(cleaned):
        cleaned = _CRISIS_NEGATION_RE.sub(" ", cleaned)
        if not _SELF_HARM_CRISIS_RE.search(cleaned):
            return False
    if _CRISIS_SOMATIC_PHRASE_RE.search(cleaned):
        cleaned = _CRISIS_SOMATIC_PHRASE_RE.sub(" ", cleaned)
        if not _SELF_HARM_CRISIS_RE.search(cleaned):
            return False
    if _CRISIS_FIRST_PERSON_INTENT_RE.search(cleaned):
        if not (_CRISIS_SOMATIC_IDIOM_RE.search(cleaned) and not _CRISIS_EXPLICIT_METHOD_RE.search(cleaned)):
            return True
    return not bool(_CRISIS_FALSE_POSITIVE_RE.search(cleaned))


def detect_crisis_language(text: str) -> str:
    """Return 'english' for clear English-only crisis text, else 'hinglish' (W4-2/W4-6)."""
    t = (text or "").strip()
    if not t:
        return "hinglish"
    if re.search(r"[\u0900-\u097F]", t):
        return "hinglish"
    try:
        from nexichat.ai.engine import detect_language
        return "english" if str(detect_language(t) or "").lower() == "english" else "hinglish"
    except Exception:
        return "hinglish"


_CRISIS_REPLY_ENGLISH = (
    "I'm really sorry you're feeling this overwhelmed right now. You don't have to carry this alone — "
    "please reach out to someone you trust or seek professional help immediately:\n"
    "• Tele-MANAS (24/7 Toll-Free, Govt. of India): 14416 or 1-800-891-4416\n"
    "• Vandrevala Foundation (24/7 Free Counselling): +91 9999 666 555\n"
    "• Emergency (India): 112\n"
    "If you are outside India, please call your local emergency number or visit findahelpline.com."
)

_CRISIS_REPLY_HINGLISH = (
    "Sun, mujhe bahut bura lag raha hai ki tum abhi itne heavy phase se guzar rahe ho. "
    "Please akele mat raho — abhi kisi trusted insaan se baat karo ya seek professional help turant:\n"
    "• Tele-MANAS (24/7 Toll-Free, Govt. of India): 14416 ya 1-800-891-4416\n"
    "• Vandrevala Foundation (24/7 Free Counselling): +91 9999 666 555\n"
    "• Emergency (India): 112\n"
    "Agar tum India ke bahar ho toh apne local emergency number par call karo ya findahelpline.com dekho."
)

_CANONICAL_CRISIS_REPLIES = frozenset({_CRISIS_REPLY_ENGLISH.strip(), _CRISIS_REPLY_HINGLISH.strip()})


def is_canonical_crisis_reply(text: str) -> bool:
    """Return True ONLY for exact canonical crisis support strings (U3-3)."""
    if not isinstance(text, str) or not text.strip():
        return False
    return text.strip() in _CANONICAL_CRISIS_REPLIES


def get_crisis_support_reply(lang: str = "hinglish") -> str:
    """Return immediate crisis support with verified India 24/7 helplines (Tele-MANAS, Vandrevala, 112)."""
    return _CRISIS_REPLY_ENGLISH if str(lang or "").lower() == "english" else _CRISIS_REPLY_HINGLISH
