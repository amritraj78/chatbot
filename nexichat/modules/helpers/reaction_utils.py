"""Shared emoji parsing and contextual reaction helpers."""

import re
import random
from typing import List, Optional

EMOJI_TOKEN_RE = re.compile(
    r"(?:[\U0001F1E6-\U0001F1FF]{2}|"
    r"[\U0001F300-\U0001FAFF\u2600-\u27bf\u231A-\u23FA\u2B50-\u2B55][\ufe0f\U0001F3FB-\U0001F3FF]*"
    r"(?:\u200d[\U0001F300-\U0001FAFF\u2600-\u27bf\u231A-\u23FA\u2B50-\u2B55][\ufe0f\U0001F3FB-\U0001F3FF]*)*)"
)

_RE_GREETING = re.compile(r"\b(good\s+morning|gm|suprabhat|subah|hello|hi|namaste)\b", re.IGNORECASE)
_RE_LOVE = re.compile(r"\b(pyar|love|jaan|sweetheart)\b", re.IGNORECASE)
_RE_LAUGH = re.compile(r"\b(haha+|hehe+|lol+|lmao+|xd+|rofl+|haso|joke|funny)\b", re.IGNORECASE)
_RE_QUESTION = re.compile(r"\b(kaun|kya|kaha|kyu|kaisa|why|how|what|who)\b", re.IGNORECASE)
_RE_FIRE = re.compile(r"\b(fire|op|bawal|super|mast|king|pro|best)\b", re.IGNORECASE)
_RE_SAD = re.compile(r"\b(sad|dukhi|cry|bye|alvida|miss)\b", re.IGNORECASE)


def parse_reaction_emojis(raw_args: str) -> List[str]:
    """Extract individual Unicode emojis from space-separated or concatenated input, ignoring plain text."""
    if not raw_args:
        return []
    found = EMOJI_TOKEN_RE.findall(raw_args)
    seen = set()
    result = []
    for em in found:
        em = em.strip()
        if em and em not in seen:
            seen.add(em)
            result.append(em)
    return result


def detect_contextual_reaction(text: Optional[str]) -> Optional[str]:
    """Pick a contextual emoji reaction using whole-word boundaries (no false substring matches)."""
    if not text:
        return None
    txt = text.strip()
    if _RE_LOVE.search(txt):
        return random.choice(["❤️", "🥰", "😍", "😘"])
    if _RE_GREETING.search(txt):
        return random.choice(["❤️", "🥰"])
    if _RE_LAUGH.search(txt):
        return random.choice(["😂", "🤣", "😁"])
    if _RE_QUESTION.search(txt) or (txt.endswith("?") and "http" not in txt.lower()):
        return random.choice(["🤔", "🤨", "👀"])
    if _RE_FIRE.search(txt):
        return random.choice(["🔥", "⚡", "🎉", "👏", "🫡", "💯"])
    if _RE_SAD.search(txt):
        return random.choice(["🥺", "😢", "💔", "😭"])
    return None
