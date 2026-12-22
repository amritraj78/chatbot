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
    unresolved questions, preferences, and source message IDs.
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
        if not txt:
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

    return {
        "day_key": target_day,
        "scope": scope,
        "user_id": int(user_id or 0),
        "main_topics": topics[:5],
        "important_statements": statements[:5],
        "unresolved_questions": unresolved_questions[:3],
        "user_preferences": preferences[:3],
        "source_msg_ids": source_ids[-20:],
        "message_count": len(day_turns),
    }
