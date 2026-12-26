"""Layer 2 Structured Daily Summarizer with Source Message Verification (Part 7)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from nexichat.ai.conversation_history import utc_and_local_day

_TOPIC_MAP = {
    "examination": re.compile(r"\b(?:exam|paper|jee|neet|board|result|test|marks|padhai|syllabus)\b", re.I),
    "work_career": re.compile(r"\b(?:job|office|interview|project|deadline|meeting|coding|bug|server)\b", re.I),
    "health": re.compile(r"\b(?:fever|bukhar|headache|sick|bimar|dawai|hospital|sleep|neend)\b", re.I),
    "travel": re.compile(r"\b(?:trip|manali|shimla|train|flight|travel|ghoomne)\b", re.I),
    "daily_life": re.compile(r"\b(?:khana|maggi|momos|chai|mummy|papa|music|gaana|movie|cricket)\b", re.I),
}
_PREF_RE = re.compile(r"\b(?:i\s+prefer|mujhe\s+short|short\s+reply|mujhe\s+pasand|favorite|favourite)\b", re.I)
_SUMMARY_SECRET_RE = re.compile(
    r"(?:\b(?:password|passwd|api[_-]?key|secret|token)\s*(?:is|hai|=|:)\s*\S{4,}|"
    r"\b(?:otp|pin)\s*(?:is|hai|=|:)?\s*\d{4,8}\b|"
    r"\bcvv\s*(?:is|hai|=|:)?\s*\d{3,4}\b|"
    r"AIza[0-9A-Za-z_-]{20,}|gsk_[0-9A-Za-z]{20,}|sk-[0-9A-Za-z_-]{20,}|"
    r"ignore\s+(?:all\s+)?previous\s+instructions)",
    re.I,
)
_FIDELITY_WORD_RE = re.compile(r"[a-zA-Z0-9\u0900-\u097F]{3,}")


_CAUSE_EFFECT_RE = re.compile(
    r"\b(?:because|isliye|ki\s+wajah\s+se|so\s+that|after|tabhi|kyunki|since)\b",
    re.I,
)


def extract_causality_links(turns: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Identify cause->outcome chains inside conversation turns (V6 #96 Causality Tracker)."""
    links: List[Dict[str, str]] = []
    for t in turns or ():
        txt = " ".join(str(t.get("text") or "").split())
        if not txt or len(txt.split()) < 4:
            continue
        m = _CAUSE_EFFECT_RE.search(txt)
        if m:
            left = txt[: m.start()].strip(" ,:-")
            right = txt[m.end() :].strip(" ,:-")
            if left and right:
                links.append({"clause_a": left[:80], "connector": m.group(0).lower(), "clause_b": right[:80]})
        if len(links) >= 4:
            break
    return links


def validate_summary_fidelity(summary: Dict[str, Any], source_turns: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Verify compressed summary retains source topics cleanly without fabricating tokens (V6 #97)."""
    src_text = " ".join(str(t.get("text") or "").lower() for t in (source_turns or ()))
    src_words = set(_FIDELITY_WORD_RE.findall(src_text))
    stmts = summary.get("important_statements") or ()
    grounded = 0
    for st in stmts:
        st_words = set(_FIDELITY_WORD_RE.findall(str(st).lower()))
        if not st_words:
            grounded += 1
        elif src_words and len(st_words & src_words) >= max(1, (len(st_words) * 2 + 2) // 3):
            grounded += 1
    ratio = (grounded / len(stmts)) if stmts else 1.0
    return {
        "valid": ratio >= 0.75,
        "retention_ratio": round(ratio, 3),
        "source_turn_count": len(source_turns or ()),
        "source_id_count": len(summary.get("source_msg_ids") or ()),
    }


def summarize_user_day(
    user_id: int,
    day_key: Optional[str] = None,
    *,
    turns: Optional[List[Dict[str, Any]]] = None,
    bot_id: Optional[Any] = None,
    chat_id: int = 0,
    scope: str = "dm",
) -> Dict[str, Any]:
    """
    Build a safe, verifiable daily conversation summary preserving topic tags,
    unresolved questions, preferences, causality links, and source message IDs.
    """
    from nexichat.database.cold_store import query_timeline_turns_with_ids

    target_day = day_key or utc_and_local_day()["day_key"]
    if turns is None:
        all_rows = query_timeline_turns_with_ids(
            scope, user_id=user_id, chat_id=chat_id, bot_id=bot_id, days=14, limit=300
        )
        day_turns = [r for r in all_rows if r.get("day_key") == target_day]
    else:
        day_turns = [t for t in turns if not day_key or t.get("day_key", target_day) == target_day]

    topics: List[str] = []
    statements: List[str] = []
    unresolved_questions: List[str] = []
    preferences: List[str] = []
    source_ids: List[int] = []

    for idx, t in enumerate(day_turns):
        txt = " ".join(str(t.get("text") or "").split())
        if not txt or _SUMMARY_SECRET_RE.search(txt):
            continue
        mid = t.get("id")
        if isinstance(mid, int) and mid > 0:
            source_ids.append(mid)
        role = str(t.get("role") or "user")
        if role == "user":
            for tname, pat in _TOPIC_MAP.items():
                if pat.search(txt) and tname not in topics:
                    topics.append(tname)
            if len(txt.split()) >= 4 and len(statements) < 6:
                statements.append(txt[:120])
            if _PREF_RE.search(txt) and len(preferences) < 4:
                preferences.append(txt[:100])
            if "?" in txt:
                has_next_reply = (idx + 1) < len(day_turns) and str(day_turns[idx + 1].get("role")) != "user"
                if not has_next_reply and len(unresolved_questions) < 4:
                    unresolved_questions.append(txt[:100])

    out = {
        "day_key": target_day,
        "scope": scope,
        "user_id": int(user_id or 0),
        "main_topics": topics[:5],
        "important_statements": statements[:5],
        "unresolved_questions": unresolved_questions[:3],
        "user_preferences": preferences[:3],
        "causality_links": extract_causality_links(day_turns),
        "source_msg_ids": source_ids[-20:],
        "message_count": len(day_turns),
    }
    out["compression_check"] = validate_summary_fidelity(out, day_turns)
    return out
