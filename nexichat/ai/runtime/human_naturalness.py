"""Realistic Indian-girl Hinglish texting polish, opener variation & persona guard.

Designed to be cheap (pre-compiled regexes, zero network/LLM calls) so it runs safely on
Koyeb free-tier resources for both the main chatbot and Telegram/Instagram userbots.
"""

from __future__ import annotations

import re
from typing import Iterable, Tuple

_EXTRA_HINGLISH_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bkhrh\b"), "kya kar rahi ho"),
    (re.compile(r"(?i)\bkya\s+kr\s+rhi(?:\s+h)?\b"), "kya kar rahi ho"),
    (re.compile(r"(?i)\bkya\s+kr\s+rhe(?:\s+h)?\b"), "kya kar rahe ho"),
    (re.compile(r"(?i)\bneend\s+nhi?\s+aa\s+rhi\b"), "neend nahi aa rahi"),
    (re.compile(r"(?i)\bgussa\s+mat\s+h\b"), "gussa mat ho"),
    (re.compile(r"(?i)\bbore\s+ho\s+rha(?:\s+hu)?\b"), "bore ho raha hu"),
    (re.compile(r"(?i)\bacha\s+btao\b"), "achha batao"),
    (re.compile(r"(?i)\bkya\s+h\b"), "kya hai"),
    (re.compile(r"(?i)\btmhara\b"), "tumhara"),
    (re.compile(r"(?i)\btmhri\b"), "tumhari"),
    (re.compile(r"(?i)\bplzz+\b"), "please"),
)

_ROBOTIC_OPENER_RE = re.compile(
    r"(?i)^\s*(?:"
    r"as an ai(?:\s+language\s+model)?[,!.:;\s]+|"
    r"sure[!.,\s]+here(?:'s| is)\s+(?:a|an|the)?\s*|"
    r"certainly[,!.\s]+|"
    r"of course[,!.\s]+|"
    r"great question[,!.\s]+|"
    r"i understand that you(?:\s+are)?\s+"
    r")"
)

_COLLEGE_FIRST_YEAR_RE = re.compile(
    r"(?i)\b(?:college\s+(?:first|1st)\s+year|(?:first|1st)\s+year\s+(?:of\s+)?college|fresher\s+(?:hu|hoon|hun|in\s+college)|b\.?\s*tech\s+1st\s+year|ba\s+1st\s+year)\b"
)

_CHAT_ROMANTIC_HEART_RE = re.compile(r"[❤️❤💕💖💗💓💞💘💝😘💋]+")

_SHORT_OPENERS: Tuple[str, ...] = ("haan", "achha", "acha", "arey", "okay", "hmm")
_OPENER_ALTS: dict[str, Tuple[str, ...]] = {
    "haan": ("wese", "sahi baat hai", "hanji"),
    "achha": ("oh", "acha suno", "waise"),
    "acha": ("oh", "sahi", "waise"),
    "arey": ("ooh", "suno", "dekho"),
    "okay": ("theek hai", "done", "chalo"),
    "hmm": ("waise", "sahi hai", "batao"),
}

_STOP_WORDS: frozenset[str] = frozenset({
    "hai", "hain", "ho", "hu", "hoon", "ka", "ki", "ke", "ko", "se", "me", "mein", "par",
    "pe", "toh", "bhi", "aur", "ya", "kya", "the", "a", "an", "is", "are", "am", "to", "of",
    "in", "it", "you", "i", "my", "your", "this", "that",
})
_TOKEN_RE = re.compile(r"[a-zA-Z0-9\u0900-\u097F]{2,}")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")


def normalize_extra_hinglish(text: str) -> str:
    """Normalize common WhatsApp/Telegram Hinglish shorthand without touching commands or URLs."""
    raw = str(text or "")
    if not raw or raw.lstrip().startswith(("/", "!", ".")) or "http://" in raw or "https://" in raw:
        return raw.strip()
    out = raw
    for pattern, repl in _EXTRA_HINGLISH_PATTERNS:
        out = pattern.sub(repl, out)
    return _MULTI_SPACE_RE.sub(" ", out).strip()


def strip_robotic_openers(reply_text: str, recent_replies: Iterable[str] = ()) -> str:
    """Strip stiff assistant openers and vary repeated leading filler words."""
    text = str(reply_text or "").strip()
    if not text:
        return ""
    cleaned = _ROBOTIC_OPENER_RE.sub("", text).strip()
    if cleaned:
        text = cleaned

    parts = text.split(None, 1)
    if len(parts) < 2:
        return text
    lead_raw, rest = parts[0], parts[1]
    lead_key = lead_raw.strip(",.!?…").lower()
    if lead_key not in _SHORT_OPENERS:
        return text

    recent_list = [str(r or "").strip().lower() for r in recent_replies if str(r or "").strip()][-3:]
    recent_leads = [r.split(None, 1)[0].strip(",.!?…") for r in recent_list if r]
    if recent_leads.count(lead_key) >= 1 and lead_key in _OPENER_ALTS:
        alts = _OPENER_ALTS[lead_key]
        idx = len(recent_list) % len(alts)
        text = f"{alts[idx]} {rest}"
    return _MULTI_SPACE_RE.sub(" ", text).strip()


def sanitize_chat_reply_persona(reply_text: str) -> str:
    """Block retired college-first-year backstory and romantic heart emojis in chat replies."""
    text = str(reply_text or "").strip()
    if not text:
        return ""
    if _COLLEGE_FIRST_YEAR_RE.search(text):
        text = _COLLEGE_FIRST_YEAR_RE.sub("chamoli se hu", text)
    text = _CHAT_ROMANTIC_HEART_RE.sub("😊", text)
    return _MULTI_SPACE_RE.sub(" ", text).strip()


def compute_topic_overlap_score(user_text: str, reply_text: str) -> float:
    """Return lightweight 0.0..1.0 token overlap score between user prompt and reply."""
    u_tokens = {t.lower() for t in _TOKEN_RE.findall(str(user_text or "")) if t.lower() not in _STOP_WORDS}
    r_tokens = {t.lower() for t in _TOKEN_RE.findall(str(reply_text or "")) if t.lower() not in _STOP_WORDS}
    if not u_tokens or not r_tokens:
        return 0.0
    return round(len(u_tokens & r_tokens) / float(min(len(u_tokens), 6)), 3)


def polish_human_girl_reply(
    reply_text: str,
    *,
    user_text: str = "",
    recent_replies: Iterable[str] = (),
) -> str:
    """Apply lightweight realism polish (no LLM/network cost) to outgoing chat/userbot replies."""
    text = str(reply_text or "").strip()
    if not text:
        return ""
    text = strip_robotic_openers(text, recent_replies=recent_replies)
    text = sanitize_chat_reply_persona(text)
    return text
