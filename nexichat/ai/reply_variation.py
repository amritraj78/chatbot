"""Anti-Repetition & Natural Opener Variation Helper (Part 10)."""

from __future__ import annotations

import random
import re
from typing import Iterable, List, Sequence

_LEADING_OPENER_RE = re.compile(r"^(?:arey|acha|achha|haha|hmm|haan|oye)[,!\s]+", re.IGNORECASE)
_SIGNATURE_OPENERS = ("achha", "acha", "arey", "hmm", "haan", "sachi", "ohhh", "wait")

_NATURAL_EXPRESSIONS: dict[str, tuple[str, ...]] = {
    "acknowledge": ("haan samajh gayi", "accha toh ye baat hai", "achhaaa sahi hai", "ohh ab samajh aaya"),
    "surprise": ("sachi?", "wait kya?", "arey wah"),
    "light_laugh": ("haha", "arey sahi hai", "kuch bhi haha"),
    "repair": ("oh sorry maine galat samjha tha", "acha ab clear hua mujhe"),
}


def get_aged_natural_expression(kind: str, *, recent_replies: Iterable[str] = ()) -> str:
    """Pick an un-overused natural Hindi/Hinglish expression avoiding consecutive repetition (V3 #2 / V6 #89)."""
    pool = _NATURAL_EXPRESSIONS.get(str(kind or "acknowledge"), _NATURAL_EXPRESSIONS["acknowledge"])
    recent_low = " ".join(str(r or "").lower() for r in list(recent_replies or ())[-4:])
    fresh = [expr for expr in pool if expr.split()[0].lower() not in recent_low]
    return random.choice(fresh) if fresh else random.choice(pool)


def strip_aged_signature_opener(text: str, *, recent_replies: Iterable[str] = ()) -> str:
    """Prevent mechanical repetition of signature openers ('achha', 'arey', 'hmm') across turns (V5 #13)."""
    txt = str(text or "").strip()
    if not txt:
        return txt
    words = txt.split()
    if len(words) < 3:
        return txt
    first_w = words[0].strip(",.!?").lower()
    if first_w not in _SIGNATURE_OPENERS:
        return txt
    recent_list = [str(r or "").strip().lower() for r in list(recent_replies or ())[-3:] if r]
    hits = sum(1 for r in recent_list if r.split() and r.split()[0].strip(",.!?") == first_w)
    if hits >= 1:
        trimmed = " ".join(words[1:]).lstrip(" ,:-")
        if len(trimmed.split()) >= 2:
            return trimmed
    return txt


def pick_varied_reply(
    candidates: Sequence[str],
    *,
    recent_replies: Iterable[str] = (),
) -> str:
    """Select a candidate whose normalized body and opening word differ from recent replies."""
    pool = [str(c).strip() for c in (candidates or ()) if str(c).strip()]
    if not pool:
        return ""
    recent = [str(r).strip().lower() for r in (recent_replies or ()) if r]
    recent_openers = {r.split()[0].strip(",.!?") for r in recent[-4:] if r.split()}

    fresh_full: List[str] = [c for c in pool if c.lower() not in recent]
    if fresh_full:
        varied_opener = [
            c for c in fresh_full
            if c.lower().split()[0].strip(",.!?") not in recent_openers
        ]
        if varied_opener:
            return random.choice(varied_opener)
        return random.choice(fresh_full)
    return random.choice(pool)
