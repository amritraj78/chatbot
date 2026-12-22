"""Natural Hindi, Hinglish & English Language Switch Detector (Part 10)."""

from __future__ import annotations

import re

_DEV_RE = re.compile(r"[\u0900-\u097F]")
_TELUGU_RE = re.compile(r"[\u0C00-\u0C7F]")
_HINGLISH_MARKERS = re.compile(
    r"\b(?:kya|kyu|kyun|kaise|kahan|kaha|kab|kaun|haan|nhi|nahi|acha|achha|theek|thik|"
    r"yaar|yrr|kar|rha|rahi|rahe|hu|hoon|ho|hai|hain|mera|meri|mere|tum|ap|aap|"
    r"kal|parso|wahi|phir|fir|bolo|batao|btao|samjhao|kkrh|khana|padhai|mood)\b",
    re.IGNORECASE,
)


def detect_conversation_language(text: str, *, fallback: str = "hinglish") -> str:
    """Classify input text into 'hindi', 'telugu', 'hinglish', or 'english' cleanly."""
    t = (text or "").strip()
    if not t:
        return fallback
    if _TELUGU_RE.search(t):
        return "telugu"
    dev_cnt = len(_DEV_RE.findall(t))
    if dev_cnt >= 3:
        return "hindi"
    if _HINGLISH_MARKERS.search(t):
        return "hinglish"
    if len(re.findall(r"[A-Za-z]+", t)) >= 2:
        return "english"
    return fallback
