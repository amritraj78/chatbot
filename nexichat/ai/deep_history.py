"""500-Turn Power-User Deep History & Lifetime Memory Analyzer.

Designed for heavy chatters who talk day & night (100-500+ messages):
- Keeps the LLM's direct verbatim context window crisp & fast (latest 32 turns)
  so Groq/Gemini APIs never hit 413/429 token limits.
- Scans earlier turns (turns 33..500) in O(N) time using token-overlap relevance
  matching to pull the top 4 exact past exchanges related to what the user is
  saying RIGHT NOW, plus recurring conversation themes.
- Combines cleanly with Permanent Lifetime Summaries (`cold_lifetime_summaries`)
  rolled up before 14-day digests expire.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Tuple

_STOPWORDS = {
    "hai", "hain", "ho", "hu", "hoon", "tha", "thi", "the", "ka", "ki", "ke",
    "ko", "se", "me", "mein", "pe", "par", "ne", "bhi", "toh", "to", "hi",
    "kya", "kyu", "kyun", "kab", "kahan", "kaise", "aur", "ya", "nahi", "nhi",
    "haan", "han", "theek", "thik", "ok", "okk", "acha", "achha", "yaar", "yrr",
    "bro", "bhai", "main", "mai", "tum", "aap", "ap", "mera", "meri", "mere",
    "tera", "teri", "kar", "raha", "rahi", "rahe", "hota", "hoti", "bas",
    "and", "for", "you", "are", "that", "this", "with", "have", "from",
    "your", "just", "not", "but", "what", "about", "like", "know", "dont",
}


_RE_NON_WORD = re.compile(r"[^a-z0-9\u0900-\u097F\s]")


def _extract_keywords(text: str) -> set[str]:
    clean = _RE_NON_WORD.sub(" ", (text or "").lower())
    return {w for w in clean.split() if len(w) >= 3 and w not in _STOPWORDS}


def analyze_power_user_500_turn_history(
    full_turns: List[Dict[str, Any]],
    current_query: str,
    *,
    live_window: int = 32,
    max_recalled_snippets: int = 4,
) -> Tuple[List[Dict[str, Any]], str]:
    """Split up to 500 turns into (live_32_turns, deep_recall_context_block).

    - Always returns at most `live_window` verbatim turns for safe LLM token budgets.
    - When `len(full_turns) > live_window`, searches earlier turns (up to 468 turns back)
      for exact query-relevant exchanges + recurring topics for day-and-night power chatters.
    """
    if not full_turns:
        return [], ""

    safe_window = max(8, min(450, int(live_window)))
    true_total_turns = len(full_turns)
    if true_total_turns <= safe_window:
        return list(full_turns), ""

    live_turns = list(full_turns[-safe_window:])
    max_older = max(0, 500 - safe_window)
    older_turns = full_turns[:-safe_window][-max_older:] if max_older > 0 else []
    scanned_turns = len(live_turns) + len(older_turns)
    total_turns = true_total_turns

    q_kw = _extract_keywords(current_query)
    scored: List[Tuple[float, int, str, str]] = []
    topic_counter: Counter[str] = Counter()

    for idx, turn in enumerate(older_turns):
        if not isinstance(turn, dict):
            continue
        txt = str(turn.get("text") or "").strip()
        if not txt or len(txt) < 4:
            continue
        role = str(turn.get("role") or "user")
        t_kw = _extract_keywords(txt)
        if role == "user":
            topic_counter.update(t_kw)

        if q_kw and t_kw:
            overlap = len(q_kw & t_kw)
            if overlap > 0:
                # Slight recency bonus within the 500-turn archive
                recency_bonus = 0.25 * (idx / max(1, len(older_turns)))
                score = float(overlap) + recency_bonus
                # Pair user turn with immediate assistant reply if available
                pair_reply = ""
                if role == "user" and (idx + 1) < len(older_turns):
                    nxt = older_turns[idx + 1]
                    if isinstance(nxt, dict) and str(nxt.get("role") or "") != "user":
                        pair_reply = " ".join(str(nxt.get("text") or "").split()).replace("[", "(").replace("]", ")")[:90]
                safe_txt = " ".join(txt.split()).replace("[", "(").replace("]", ")")[:110]
                scored.append((score, idx, f"{role}: {safe_txt}", pair_reply))

    lines: List[str] = []
    tier_lbl = "Power Chatter (Active Marathon Chat)" if total_turns >= 60 else "Extended Chat History"
    top_topics = [w for w, cnt in topic_counter.most_common(6) if cnt >= 2]
    header = f"[Deep 500-Turn History Analysis — {tier_lbl} | {scanned_turns} of {true_total_turns} turns scanned]"
    lines.append(header)
    if top_topics:
        lines.append(f"• Recurring User Topics: {', '.join(top_topics)}")

    if scored:
        scored.sort(key=lambda x: (-x[0], -x[1]))
        seen_idx: set[int] = set()
        picked = 0
        for _, idx, main_s, pair_s in scored:
            if idx in seen_idx:
                continue
            seen_idx.add(idx)
            snippet = f"{main_s} -> reply: {pair_s}" if pair_s else main_s
            lines.append(f"• Earlier Match: {snippet}")
            picked += 1
            if picked >= max_recalled_snippets:
                break

    if len(lines) == 1 and total_turns < 60:
        return live_turns, ""
    return live_turns, "\n".join(lines)
