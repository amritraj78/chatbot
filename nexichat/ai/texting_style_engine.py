"""Natural Texting Style Engine for Hindi/Hinglish/English (Part 10)."""

from __future__ import annotations

import re
from typing import Iterable


_RE_FORCED_QUESTION = re.compile(r"\b(?:aur\s+batao|ap\s+batao|kya\s+chal\s+raha)\s*\??$", re.I)


def strip_unnecessary_followup_question(reply_text: str, *, allow_followup: bool = True) -> str:
    """Remove tacked-on filler questions when situation or busy cue advises not forcing chat."""
    txt = str(reply_text or "").strip()
    if not txt or allow_followup:
        return txt
    return _RE_FORCED_QUESTION.sub("", txt).strip()


def apply_natural_texting_style(
    reply_text: str,
    *,
    language: str = "hinglish",
    relationship_level: str = "friend",
    emoji_budget: str = "light",
    recent_replies: Iterable[str] = (),
    allow_followup: bool = True,
) -> str:
    """Refine cadence, avoid stiff opener repeats, and avoid trailing punctuation spam."""
    out = strip_unnecessary_followup_question(reply_text, allow_followup=allow_followup)
    if not out:
        return out
    # Keep ending clean without robotic exclamation overuse in casual Hinglish
    if language == "hinglish" and out.endswith("."):
        out = out.rstrip(".")
    return out
