"""Pre-compiled, low-allocation language detector for Hinglish, Hindi, Telugu, and English."""

from __future__ import annotations

import re

_TELUGU_SCRIPT_RE = re.compile(r"[\u0C00-\u0C7F]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_WORD_RE = re.compile(r"\b[a-zA-Z]+\b")

_TELUGU_MARKERS: frozenset[str] = frozenset({
    "ela", "unnav", "unnaru", "cheppu", "cheppandi", "enti", "baagunnara",
    "bagunnara", "bagundi", "emiti", "chesav", "namaskaram", "meeru", "nenu",
})

_PURE_HINGLISH_MARKERS: frozenset[str] = frozenset({
    "hai", "hain", "kya", "kaise", "kaisa", "kaisi", "ho", "nahi", "nh", "nhi", "aap", "tum",
    "mera", "meri", "mere", "hum", "hume", "yaar", "yrr", "ji", "karo", "kare", "karna",
    "batao", "bata", "bhai", "kaha", "kahan", "bolo", "achha", "achhi", "shona", "babu",
    "kitna", "kitne", "kitni", "milta", "milti", "milte", "hn", "haan", "bhi", "toh",
    "yeh", "woh", "kab", "tab", "sab", "kuch", "kuchh", "dekh", "dekho", "sun", "suno",
    "padh", "padhai", "raha", "rahe", "rahi", "hu", "hoon", "hun", "tha", "thi", "gaya", "gaye",
    "gayi", "aaya", "aaye", "aayi", "chal", "chala", "chalo", "chale", "kaun", "kon", "kyu", "kyun",
    "mein", "apna", "apne", "apni", "baat", "baatein", "sach",
    "sahi", "galat", "lagta", "lagti", "lagte", "raho", "chup", "mat", "pta", "pata",
    "apka", "apki", "apke", "tumhara", "tumhari", "sunao",
})

_ENGLISH_WORDS: frozenset[str] = frozenset({
    "what", "how", "why", "when", "where", "who", "which", "whose", "whom",
    "is", "are", "am", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "can", "could", "would", "should", "will", "shall", "may", "might", "must",
    "you", "your", "yours", "yourself", "he", "she", "it", "they", "we", "i", "me", "my", "mine", "us", "our", "to",
    "the", "a", "an", "this", "that", "these", "those",
    "hello", "hi", "hey", "good", "morning", "night", "afternoon", "evening",
    "please", "thanks", "thank", "welcome", "sorry", "excuse",
    "love", "like", "hate", "friend", "girl", "boy", "beautiful", "cute",
    "doing", "going", "talking", "eating", "sleeping", "reading", "working",
    "tell", "know", "think", "feel", "look", "see", "hear", "want", "need",
    "fine", "okay", "yes", "no", "not", "never", "always", "sometimes",
    "today", "tomorrow", "yesterday", "now", "later", "time", "day", "explain", "make",
})


def detect_language(text: str) -> str:
    """Detect whether user text is pure Hindi (Devanagari), Telugu, English, or Hinglish.

    Uses module-level compiled patterns and frozensets to avoid per-message allocations
    on Koyeb free-tier CPUs.
    """
    if not text:
        return "hinglish"
    if _TELUGU_SCRIPT_RE.search(text):
        return "telugu"
    dev_cnt = len(_DEVANAGARI_RE.findall(text))
    lat_cnt = len(_LATIN_RE.findall(text))
    # Proportion-based Devanagari detection so a single Devanagari word in Hinglish stays Hinglish.
    if dev_cnt > 0 and (lat_cnt == 0 or (dev_cnt / (dev_cnt + lat_cnt)) >= 0.45):
        return "hindi"

    tokens = frozenset(_WORD_RE.findall(text.lower()))
    if tokens & _TELUGU_MARKERS:
        return "telugu"

    hinglish_matches = tokens & _PURE_HINGLISH_MARKERS
    eng_matches = tokens & _ENGLISH_WORDS
    if hinglish_matches and len(hinglish_matches) >= len(eng_matches):
        return "hinglish"
    if len(eng_matches) >= 2 or (len(eng_matches) >= 1 and len(tokens) <= 3 and not hinglish_matches):
        return "english"
    if hinglish_matches:
        return "hinglish"
    return "hinglish"
