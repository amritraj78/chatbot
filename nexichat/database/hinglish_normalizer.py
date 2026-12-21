"""Canonical Hinglish SMS normalization & synonym alias expander for DB/Cold recall."""

from __future__ import annotations

import re
from typing import Dict, List

_SOURCE_PRIORITY = {"manual": 3, "owner": 2, "ai": 2, "group": 1}

_HINGLISH_CANON_MAP = {
    "kase": "kaise",
    "kese": "kaise",
    "kaisa": "kaisa",
    "kaise": "kaise",
    "kr": "kar",
    "kro": "karo",
    "krna": "karna",
    "krte": "karte",
    "krti": "karti",
    "krta": "karta",
    "rha": "raha",
    "rhi": "rahi",
    "rhe": "rahe",
    "nhi": "nahi",
    "nai": "nahi",
    "hn": "haan",
    "hnn": "haan",
    "haa": "haan",
    "ha": "haan",
    "h": "hai",
    "ho": "ho",
    "hu": "hu",
    "hoon": "hu",
    "btao": "batao",
    "bta": "bata",
    "btaiye": "batao",
    "smjh": "samajh",
    "smjhi": "samjhi",
    "yrr": "yaar",
    "yar": "yaar",
    "yr": "yaar",
    "u": "ap",
    "r": "ho",
    "aap": "ap",
    "aapko": "apko",
    "aapka": "apka",
    "aapne": "apne",
    "aapse": "apse",
    "tum": "ap",
    "tumhe": "apko",
    "tumko": "apko",
    "tumhara": "apka",
    "tumhari": "apki",
    "tumne": "apne",
    "kyu": "kyun",
    "ky": "kya",
    "q": "kyun",
    "okk": "ok",
    "oky": "ok",
    "okie": "ok",
    "thx": "thanks",
    "tnx": "thanks",
    "ty": "thanks",
    "pls": "please",
    "plz": "please",
    "gm": "good morning",
    "gn": "good night",
    "tc": "take care",
    "clg": "college",
    "schl": "school",
    "clss": "class",
    "msg": "message",
    "rply": "reply",
    "frnd": "friend",
    "frndz": "friend",
    "tym": "time",
    "khna": "khana",
    "kaha": "kahan",
    "khaan": "kahan",
    "mrng": "morning",
    "nght": "night",
    "bdy": "birthday",
    "bday": "birthday",
    "sachi": "sach",
    "thk": "theek",
    "thik": "theek",
    "bdhiya": "badhiya",
    "badiya": "badhiya",
    "mza": "maza",
    "aj": "aaj",
    "kl": "kal",
    "kch": "kuch",
    "mjhe": "mujhe",
    "muze": "mujhe",
    "bht": "bohot",
    "bhut": "bohot",
    "bahut": "bohot",
    "sb": "sab",
    "abi": "abhi",
    "wht": "what",
    "wt": "what",
    "hw": "how",
    "whr": "where",
    "kn": "kaun",
    "kon": "kaun",
}

_RE_REPEAT3 = re.compile(r"(.)\1{2,}")
_RE_REPEAT2 = re.compile(r"(.)\1+")
_RE_NON_WORD = re.compile(r"[^\w\s]")


def _canon_token(tok: str) -> str:
    if tok in _HINGLISH_CANON_MAP:
        return _HINGLISH_CANON_MAP[tok]
    s2 = _RE_REPEAT3.sub(r"\1\1", tok)
    if s2 in _HINGLISH_CANON_MAP:
        return _HINGLISH_CANON_MAP[s2]
    s1 = _RE_REPEAT2.sub(r"\1", tok)
    if s1 in _HINGLISH_CANON_MAP:
        return _HINGLISH_CANON_MAP[s1]
    return s2


def normalize_hinglish(text: str) -> str:
    """Canonicalize common Hinglish spelling variants & SMS abbreviations for smarter DB recall."""
    if not text:
        return ""
    clean = _RE_NON_WORD.sub(" ", str(text).strip().lower())
    out: List[str] = []
    for raw_tok in clean.split():
        mapped = _canon_token(raw_tok)
        out.extend(mapped.split())
    return " ".join(out)


_HINGLISH_SYNONYM_GROUPS = (
    ("chai", "coffee", "tea"),
    ("khana", "dinner", "lunch", "breakfast"),
    ("padhai", "study", "exam", "paper"),
    ("gaana", "song", "music"),
    ("udaas", "sad", "depressed", "lonely"),
    ("khush", "happy", "excited"),
    ("neend", "sleep", "sleepy", "sona"),
    ("dost", "friend", "bestie"),
)
_TOKEN_SYNONYMS: Dict[str, List[str]] = {}
for _grp in _HINGLISH_SYNONYM_GROUPS:
    for _tok in _grp:
        _TOKEN_SYNONYMS[_tok] = [w for w in _grp if w != _tok]


def expand_prompt_aliases(prompt_norm: str, *, max_variants: int = 4) -> List[str]:
    """Generate clean colloquial Hinglish/English meaning aliases without bloating DB."""
    if not prompt_norm:
        return []
    words = prompt_norm.split()
    variants: List[str] = []
    for i, w in enumerate(words):
        syns = _TOKEN_SYNONYMS.get(w)
        if not syns:
            continue
        for syn in syns:
            alt = words[:i] + [syn] + words[i + 1 :]
            cand = " ".join(alt)
            if cand and cand != prompt_norm and cand not in variants:
                variants.append(cand)
                if len(variants) >= max_variants:
                    return variants
    return variants
