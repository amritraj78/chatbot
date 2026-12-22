"""Natural Texting Style, Cross-Provider Harmonizer & Anti-Drift Engine (V3-V7)."""

from __future__ import annotations

import re
from typing import Iterable

from nexichat.ai.reply_variation import strip_aged_signature_opener

_RE_FORCED_QUESTION = re.compile(r"\b(?:aur\s+batao|ap\s+batao|kya\s+chal\s+raha)\s*\??$", re.I)
_AI_PREFACE_RE = re.compile(
    r"^(?:(?:certainly|sure|of\s+course|as\s+an\s+ai(?:\s+language\s+model)?|"
    r"here(?:'s|\s+is)\s+(?:a|an|the)\s+(?:brief\s+)?(?:response|answer))[!.,:\s]*)+",
    re.I,
)
_AI_SELF_LEAK_RE = re.compile(
    r"\b(?:fictional\s+ai\s+(?:character|persona)|i\s+am\s+an?\s+(?:ai(?:\s+language\s+model)?|bot|virtual\s+assistant)|"
    r"main\s+(?:ek\s+)?(?:fictional\s+)?ai\s+(?:character|bot|persona))\b",
    re.I,
)
_OVERSTATEMENT_RE = re.compile(r"\b(?:i\s+cannot\s+live\s+without|zindagi\s+bhar\s+tumhare\s+bina|always\s+and\s+forever\s+my\s+everything)\b", re.I)


def strip_unnecessary_followup_question(reply_text: str, *, allow_followup: bool = True) -> str:
    """Remove tacked-on filler questions when situation or busy cue advises not forcing chat."""
    txt = str(reply_text or "").strip()
    if not txt or allow_followup:
        return txt
    return _RE_FORCED_QUESTION.sub("", txt).strip()


def limit_name_mentions(reply_text: str, *, user_name: str = "", recent_replies: Iterable[str] = ()) -> str:
    """Prevent repetitive vocative overuse of the user's name across consecutive turns (V4 #7)."""
    txt = str(reply_text or "").strip()
    uname = str(user_name or "").strip()
    low_txt = txt.lower()
    if (
        not txt
        or not uname
        or uname.lower() in ("friend", "user", "unknown")
        or any(k in low_txt for k in ("naam", "name", "hi toh", "bulao"))
    ):
        return txt
    recent_low = [str(r or "").lower() for r in list(recent_replies or ())[-2:]]
    if any(uname.lower() in r for r in recent_low) and len(txt.split()) >= 5:
        esc = re.escape(uname)
        cleaned = re.sub(rf"(?:,\s*|\s+){esc}(?=\s*,|\s*$)", "", txt, count=1, flags=re.I)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,")
        if len(cleaned.split()) >= 3:
            return cleaned
    return txt


def harmonize_provider_output(
    reply_text: str,
    *,
    strict_realistic_human_girl: bool = True,
    formatting_pref: str = "auto",
    answer_first: bool = False,
) -> str:
    """Normalize provider tone/style drift, strip AI boilerplate leaks & enforce natural girl voice."""
    txt = " ".join(str(reply_text or "").split()).strip()
    if not txt:
        return ""
    txt = _AI_PREFACE_RE.sub("", txt).strip()
    txt = _OVERSTATEMENT_RE.sub("sab theek ho jayega", txt)
    if strict_realistic_human_girl:
        txt = _AI_SELF_LEAK_RE.sub("normal ladki hu", txt)
    if formatting_pref == "concise" and len(txt.split()) > 28:
        sents = re.split(r"(?<=[.?!])\s+", txt)
        txt = " ".join(sents[:2]).strip()
    if answer_first and len(txt.split()) >= 8 and txt.lower().startswith(("haan samajh gayi,", "achha,")):
        parts = txt.split(",", 1)
        if len(parts) == 2 and len(parts[1].split()) >= 4:
            txt = parts[1].strip()
    return txt


def apply_natural_texting_style(
    reply_text: str,
    *,
    language: str = "hinglish",
    relationship_level: str = "friend",
    emoji_budget: str = "light",
    recent_replies: Iterable[str] = (),
    allow_followup: bool = True,
    user_name: str = "",
    strict_realistic_human_girl: bool = True,
    phrase_aging: bool = True,
    style_drift_guard: bool = True,
) -> str:
    """Refine cadence, avoid stiff opener repeats, enforce realistic human-girl voice & clean punctuation."""
    out = strip_unnecessary_followup_question(reply_text, allow_followup=allow_followup)
    if style_drift_guard:
        out = harmonize_provider_output(out, strict_realistic_human_girl=strict_realistic_human_girl)
    if phrase_aging:
        out = strip_aged_signature_opener(out, recent_replies=recent_replies)
    if user_name:
        out = limit_name_mentions(out, user_name=user_name, recent_replies=recent_replies)
    if not out:
        return out
    # Keep ending clean without robotic exclamation overuse in casual Hinglish
    if language == "hinglish" and out.endswith("."):
        out = out.rstrip(".")
    return out
