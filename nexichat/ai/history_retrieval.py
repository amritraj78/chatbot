"""14-Day Cross-Date Hybrid History Retrieval Engine (Part 7)."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from nexichat.ai.conversation_history import utc_and_local_day

_STOPWORDS = frozenset({
    "hai", "hain", "ho", "hu", "hoon", "tha", "thi", "the", "ka", "ki", "ke",
    "ko", "se", "me", "mein", "pe", "par", "to", "toh", "aur", "bhi", "ye", "yeh",
    "wo", "woh", "kya", "kyu", "kyun", "kab", "kahan", "kaise", "kaun", "mai",
    "main", "tum", "aap", "ap", "mera", "meri", "mere", "phir", "fir", "gayi",
    "gaya", "wahi", "same", "that", "this", "what", "when", "with", "about", "again",
})

_INDIRECT_REF_RE = re.compile(
    r"\b(?:wahi\s+problem|same\s+(?:problem|issue|baat)|phir\s+se\s+ho|fir\s+se\s+ho|"
    r"us\s+din\s+wala|uss\s+din\s+wali|pehle\s+jo\s+bataya|kal\s+ki\s+baat|"
    r"yaad\s+hai\s+na|remember\s+when|pichli\s+baar)\b",
    re.IGNORECASE,
)

_PROBLEM_ANCHOR_TOKENS = {
    "problem", "issue", "tension", "exam", "paper", "maths", "physics", "chemistry",
    "syllabus", "topic", "difficult", "mushkil", "bug", "error", "stress", "fail",
    "bukhar", "dard", "interview", "assignment", "college", "project",
}


def _extract_query_tokens(text: str) -> Set[str]:
    clean = re.sub(r"[^a-zA-Z0-9\u0900-\u097F\s]", " ", (text or "").lower())
    return {w for w in clean.split() if len(w) >= 3 and w not in _STOPWORDS}


_EPHEMERAL_FACT_RE = re.compile(r"\b(?:abhi|aaj|kal|tonight|today|tomorrow|right\s+now|bukhar|headache|traffic|barish)\b", re.I)
_IMPORTANT_EVENT_RE = re.compile(r"\b(?:exam|interview|result|hospital|birthday|salary|job|admission|fail|passed|selected)\b", re.I)


def assess_memory_freshness(text: str, ts: float, *, now_ts: float) -> Dict[str, Any]:
    """Compute fact freshness & confidence expiration for time-sensitive memories (V5 #21 / #24 / V6 #98)."""
    age_s = max(0.0, float(now_ts) - float(ts or now_ts))
    is_ephemeral = bool(_EPHEMERAL_FACT_RE.search(text or ""))
    ttl_s = (36.0 * 3600.0) if is_ephemeral else (14.0 * 86400.0)
    confidence = max(0.15, round(1.0 - (age_s / ttl_s), 3))
    status = "expired" if (is_ephemeral and age_s > ttl_s) else ("aging" if age_s > (0.65 * ttl_s) else "fresh")
    return {"ephemeral": is_ephemeral, "freshness": status, "confidence": confidence}


def explain_memory_contradiction(
    old_text: str,
    new_text: str,
    *,
    old_ts: float = 0.0,
    new_ts: float = 0.0,
) -> Dict[str, Any]:
    """Explain when a newer turn updates or supersedes an older conflicting statement (V6 #93)."""
    o_toks = _extract_query_tokens(old_text)
    n_toks = _extract_query_tokens(new_text)
    neg_flip = bool(re.search(r"\b(?:nahi|not|never|ab\s+nhi|chhod\s+diya|changed|actually)\b", new_text or "", re.I))
    overlap = len(o_toks & n_toks)
    contradicts = bool(overlap >= 1 and neg_flip and float(new_ts) >= float(old_ts))
    return {
        "contradicts": contradicts,
        "authoritative_text": new_text if float(new_ts) >= float(old_ts) else old_text,
        "explanation": "Updated by newer explicit user statement" if contradicts else "Consistent timeline record",
    }


def invalidate_derived_memories(
    user_id: int,
    *,
    source_msg_ids: Sequence[int] = (),
    text_snippet: str = "",
    bot_id: Optional[Any] = None,
) -> Dict[str, int]:
    """Invalidate derived memories when user edits/deletes an originating message (V5 #22)."""
    from nexichat.database.cold_store import invalidate_cold_memory_by_source

    return invalidate_cold_memory_by_source(
        user_id,
        source_msg_ids=source_msg_ids,
        text_snippet=text_snippet,
        bot_id=bot_id,
    )


def _select_diverse_matches(scored: List[Tuple[float, Dict[str, Any]]], max_matches: int) -> List[Tuple[float, Dict[str, Any]]]:
    """Pick matches promoting diverse days and event importance rather than duplicate bursts (V6 #94-95)."""
    chosen: List[Tuple[float, Dict[str, Any]]] = []
    day_counts: Dict[str, int] = {}
    overflow: List[Tuple[float, Dict[str, Any]]] = []
    for sc, item in scored:
        dk = str(item.get("day_key") or "")
        if day_counts.get(dk, 0) < 2:
            chosen.append((sc, item))
            day_counts[dk] = day_counts.get(dk, 0) + 1
        else:
            overflow.append((sc, item))
        if len(chosen) >= max_matches:
            return chosen
    for pair in overflow:
        if len(chosen) >= max_matches:
            break
        chosen.append(pair)
    return chosen


def retrieve_14day_context(
    user_id: int,
    query_text: str,
    *,
    chat_id: int = 0,
    include_dm: bool = True,
    bot_id: Optional[Any] = None,
    now_ts: Optional[float] = None,
    max_matches: int = 6,
) -> Dict[str, Any]:
    """
    Hybrid 14-day cross-date retrieval over raw timeline rows (with verified IDs),
    daily digests, FTS5 flashbacks, importance/diversity ranking, and semantic vector memory.
    Handles indirect callbacks ('Wahi problem phir se ho gayi') cleanly without hallucinating.
    """
    from nexichat.ai.semantic_memory import recall_semantic_memories
    from nexichat.database.cold_store import (
        get_cold_14d_digests,
        get_lifetime_summary,
        query_timeline_turns_with_ids,
        search_cold_timeline_flashbacks,
    )

    ref_now = float(now_ts if now_ts is not None else time.time())
    today_key = utc_and_local_day(ref_now)["day_key"]
    raw_q = (query_text or "").strip()
    is_indirect = bool(_INDIRECT_REF_RE.search(raw_q))
    tokens = _extract_query_tokens(raw_q)

    # Expand search probes conservatively when user references an earlier problem/topic indirectly
    search_tokens = set(tokens)
    if is_indirect:
        search_tokens.update(_PROBLEM_ANCHOR_TOKENS)

    # 1. Exact/FTS5 flashbacks from 14-day window (strict user & scope isolation)
    flashbacks = (
        search_cold_timeline_flashbacks(
            search_tokens,
            user_id=user_id,
            chat_id=chat_id,
            include_dm=include_dm,
            bot_id=bot_id,
            limit=max_matches,
            now_ts=ref_now,
        )
        if (search_tokens and (user_id or chat_id))
        else []
    )

    # 2. Source-ID verified chronological turns across 14 days
    turns = (
        query_timeline_turns_with_ids(
            "dm" if include_dm and user_id else "group",
            user_id=user_id,
            chat_id=chat_id,
            bot_id=bot_id,
            days=14,
            limit=220,
            now_ts=ref_now,
        )
        if (user_id or chat_id)
        else []
    )

    # Score raw turns by keyword relevance + event importance + freshness + recency
    scored_matches: List[Tuple[float, Dict[str, Any]]] = []
    q_low = raw_q.lower()
    for t in turns:
        txt = str(t.get("text") or "").strip()
        if not txt or txt.lower() == q_low or len(txt.split()) < 3:
            continue
        # N3-12: Fail closed in group mode (include_dm=False) unless turn is explicitly group-scoped
        if not include_dm and str(t.get("scope") or "").strip().lower() != "group":
            continue
        t_toks = _extract_query_tokens(txt)
        overlap = len(tokens & t_toks)
        anchor_overlap = len((_PROBLEM_ANCHOR_TOKENS & t_toks)) if is_indirect else 0
        if overlap == 0 and anchor_overlap == 0:
            continue
        ts_val = float(t.get("ts") or ref_now)
        fresh = assess_memory_freshness(txt, ts_val, now_ts=ref_now)
        if fresh.get("freshness") == "expired":
            continue
        age_days = max(0.0, (ref_now - ts_val) / 86400.0)
        recency = max(0.05, 1.0 - (age_days / 16.0))
        importance_boost = 0.65 if _IMPORTANT_EVENT_RE.search(txt) else 0.0
        fresh_mult = 1.0
        role_boost = 0.25 if t.get("role") == "user" else 0.0
        score = (overlap * 2.0 + anchor_overlap * 1.4 + recency + role_boost + importance_boost) * fresh_mult
        scored_matches.append((score, {**t, "_freshness": fresh}))

    scored_matches.sort(key=lambda item: (item[0], float(item[1].get("ts") or 0.0)), reverse=True)
    diverse_scored = _select_diverse_matches(scored_matches, max_matches)

    verified_matches: List[Dict[str, Any]] = []
    seen_ids: Set[int] = set()
    seen_texts: Set[str] = set()
    for sc, item in diverse_scored:
        mid = int(item.get("id") or 0)
        sig = str(item.get("text") or "").strip().lower()[:80]
        if (mid and mid in seen_ids) or sig in seen_texts:
            continue
        seen_ids.add(mid)
        seen_texts.add(sig)
        f_meta = item.get("_freshness") or {"freshness": "fresh", "confidence": 0.9}
        verified_matches.append({
            "msg_id": mid,
            "day_key": item.get("day_key") or today_key,
            "ts": item.get("ts") or 0.0,
            "role": item.get("role") or "user",
            "text": str(item.get("text") or "")[:180],
            "score": round(sc, 2),
            "freshness": f_meta["freshness"],
            "confidence": f_meta["confidence"],
        })

    # Include any flashback entries not already represented
    for fb in flashbacks:
        sig = str(fb.get("text") or "").strip().lower()[:80]
        if sig and sig not in seen_texts and len(verified_matches) < max_matches:
            seen_texts.add(sig)
            verified_matches.append({
                "msg_id": 0,
                "day_key": fb.get("day_key") or today_key,
                "ts": fb.get("ts") or 0.0,
                "role": fb.get("role") or "user",
                "text": str(fb.get("text") or "")[:180],
                "score": float(fb.get("score") or 1.0),
            })

    # Order selected memories chronologically so LLM & offline engine read timeline forward
    verified_matches.sort(key=lambda m: (float(m.get("ts") or 0.0), int(m.get("msg_id") or 0)))

    digests = (
        get_cold_14d_digests(
            user_id=user_id,
            chat_id=chat_id,
            include_dm=include_dm,
            bot_id=bot_id,
            now_ts=ref_now,
        )
        if (user_id or chat_id)
        else []
    )
    sem_hits = (
        recall_semantic_memories(
            user_id,
            raw_q,
            current_scope="dm" if include_dm else "group",
            top_k=3,
            bot_id=bot_id,
        )
        if (user_id and raw_q)
        else []
    )
    lifetime = get_lifetime_summary("dm" if (include_dm and user_id) else "group", user_id if include_dm else chat_id, bot_id=bot_id) if (user_id or chat_id) else ""

    needs_clarification = bool(is_indirect and not verified_matches and not sem_hits and not digests)

    # Compact prompt-ready context block (strictly bounded tokens)
    ctx_lines: List[str] = []
    if verified_matches:
        ctx_lines.append("[14-Day Verified History Matches (Chronological)]:")
        for vm in verified_matches[-4:]:
            ctx_lines.append(f"- [{vm['day_key']} #{vm['msg_id']}] {vm['role']}: {vm['text'][:120]}")
    if digests:
        d_bits = [f"{d.get('day_key')}: {d.get('highlights') or d.get('keywords')}" for d in digests[:3] if (d.get("highlights") or d.get("keywords"))]
        if d_bits:
            ctx_lines.append("[Recent Daily Summaries]: " + " | ".join(d_bits)[:260])
    if sem_hits:
        ctx_lines.append("[Semantic Recall]: " + " | ".join(str(s.get("text") or "")[:90] for s in sem_hits[:2]))
    if lifetime:
        ctx_lines.append(lifetime[:180])

    return {
        "matches": verified_matches,
        "digests": digests,
        "semantic_matches": sem_hits,
        "lifetime_summary": lifetime,
        "retrieved_memory_ids": [m["msg_id"] for m in verified_matches if m.get("msg_id")],
        "is_historical_reference": is_indirect,
        "needs_clarification": needs_clarification,
        "compact_context": "\n".join(ctx_lines).strip(),
    }
