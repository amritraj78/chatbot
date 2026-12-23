"""Completeness Validator, Candidate Ranker, State Integrity Monitor & Quality Benchmarks (V3-V7)."""

from __future__ import annotations

import math
import re
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence

_TECH_META_LEAK_RE = re.compile(
    r"(?:as\s+an?\s+(?:ai\s+)?language\s+model|fictional\s+ai\s+(?:character|persona)|decision\s*state|comfort_state|retrieved_memory_ids|\{['\"]intent['\"]\s*:)",
    re.I,
)
_FAKE_PHYSICAL_RE = re.compile(
    r"\b(?:abhi\s+selfie\s+kheech\s+ke\s+bhejti\s+hu|kal\s+5\s+baje\s+cafe\s+me\s+milte\s+hain|abhi\s+call\s+kar\s+rahi\s+hu)\b",
    re.I,
)


def validate_reply_completeness(
    reply_text: str,
    *,
    decision_state: Optional[Dict[str, Any]] = None,
    coverage_items: Optional[Sequence[Dict[str, str]]] = None,
    recent_replies: Iterable[str] = (),
    strict_realistic_human_girl: bool = True,
) -> Dict[str, Any]:
    """Validate candidate output before sending across coverage, boundaries, safety & realistic girl consistency."""
    txt = " ".join(str(reply_text or "").split()).strip()
    ds = decision_state or {}
    issues: List[str] = []

    if not txt:
        issues.append("empty_reply")
    if _TECH_META_LEAK_RE.search(txt):
        issues.append("meta_or_schema_leak")
    if strict_realistic_human_girl and re.search(r"\b(?:i\s+am\s+an?\s+(?:ai|bot)|main\s+(?:ek\s+)?(?:fictional\s+)?(?:ai|bot))\b", txt, re.I):
        issues.append("ai_persona_leak")

    if not ds.get("allow_followup", True) and txt.endswith("?"):
        issues.append("unwanted_followup_question")

    max_w = int(ds.get("max_words") or 0)
    w_count = len(txt.replace("||", " ").split())
    if max_w > 0 and w_count > (max_w + 18):
        issues.append("exceeds_adaptive_length")

    q_items = [it for it in (coverage_items or ()) if it.get("kind") == "question"]
    if len(q_items) >= 2 and w_count < 6:
        issues.append("multi_question_undercovered")

    recent_low = {str(r or "").strip().lower() for r in recent_replies}
    is_repeat = bool(txt and txt.lower() in recent_low)
    if is_repeat:
        issues.append("exact_recent_repetition")

    score = max(0.0, round(1.0 - (0.22 * len(issues)), 3))
    return {
        "valid": len(issues) == 0,
        "score": score,
        "issues": issues,
        "word_count": w_count,
    }


def score_and_select_candidate_reply(
    candidates: Sequence[str],
    *,
    decision_state: Optional[Dict[str, Any]] = None,
    coverage_items: Optional[Sequence[Dict[str, str]]] = None,
    recent_replies: Iterable[str] = (),
    strict_realistic_human_girl: bool = True,
) -> Dict[str, Any]:
    """Evaluate multiple candidate responses and select the strongest clean alternative (V6 #99)."""
    pool = [str(c).strip() for c in (candidates or ()) if str(c).strip()]
    if not pool:
        return {"selected": "", "score": 0.0, "reports": []}

    best_txt = pool[0]
    best_score = -1.0
    reports: List[Dict[str, Any]] = []
    for idx, cand in enumerate(pool):
        rep = validate_reply_completeness(
            cand,
            decision_state=decision_state,
            coverage_items=coverage_items,
            recent_replies=recent_replies,
            strict_realistic_human_girl=strict_realistic_human_girl,
        )
        # Prefer slight natural conciseness tie-breaker without undercovering questions
        tie_bonus = 0.02 if rep["word_count"] >= 3 else 0.0
        sc = float(rep["score"]) + tie_bonus - (idx * 0.001)
        reports.append({"text": cand, **rep})
        if sc > best_score:
            best_score = sc
            best_txt = cand

    return {"selected": best_txt, "score": round(best_score, 3), "reports": reports}


def check_conversation_state_integrity(
    *,
    user_id: int,
    turns: Sequence[Dict[str, Any]],
    decision_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Verify monotonic timestamps, single-user isolation, and grounded memory IDs (V6 #100)."""
    issues: List[str] = []
    last_ts = -1.0
    for t in turns or ():
        if not isinstance(t, dict):
            continue
        uid_row = t.get("user_id")
        if uid_row is not None:
            try:
                if int(uid_row or 0) not in (0, int(user_id or 0)):
                    issues.append(f"cross_user_leak:{uid_row}!={user_id}")
            except (TypeError, ValueError):
                pass
        try:
            cur_ts = float(t.get("ts") or 0.0)
        except (TypeError, ValueError):
            cur_ts = 0.0
        if not math.isfinite(cur_ts):
            cur_ts = 0.0
        if cur_ts and last_ts > cur_ts + 0.001:
            issues.append("non_monotonic_timestamp")
        last_ts = max(last_ts, cur_ts)

    ds = decision_state or {}
    hist = ds.get("history")
    if ds.get("retrieved_memory_ids") and ds.get("clarification_required") and isinstance(hist, dict) and hist.get("matches"):
        issues.append("contradictory_clarification_flag")

    return {"healthy": len(issues) == 0, "issues": issues}


def evaluate_conversation_benchmark(samples: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compute measured benchmark metrics across synthetic multi-turn scenarios (V3 #14 / V7 #119).
    Each sample dict holds: reply, decision_state, coverage_items, recent_replies, expected_keywords, latency_ms.
    """
    total = len(samples or ())
    if total == 0:
        return {"total": 0, "avg_completeness": 0.0, "keyword_hit_rate": 0.0, "repetition_rate": 0.0, "avg_latency_ms": 0.0}

    comp_scores: List[float] = []
    kw_hits = 0
    repeats = 0
    latencies: List[float] = []

    for s in samples:
        rep_txt = str(s.get("reply") or "")
        comp = validate_reply_completeness(
            rep_txt,
            decision_state=s.get("decision_state"),
            coverage_items=s.get("coverage_items"),
            recent_replies=s.get("recent_replies") or (),
            strict_realistic_human_girl=bool(s.get("strict_realistic_human_girl", True)),
        )
        comp_scores.append(comp["score"])
        if "exact_recent_repetition" in comp["issues"]:
            repeats += 1
        exp_kws = [str(k).lower() for k in (s.get("expected_keywords") or ())]
        if not exp_kws or any(k in rep_txt.lower() for k in exp_kws):
            kw_hits += 1
        latencies.append(float(s.get("latency_ms") or 0.0))

    return {
        "total": total,
        "avg_completeness": round(sum(comp_scores) / total, 3),
        "keyword_hit_rate": round(kw_hits / total, 3),
        "repetition_rate": round(repeats / total, 3),
        "avg_latency_ms": round(sum(latencies) / total, 3),
        "evaluated_at": time.time(),
    }
