"""NexiCore v4.0 Memory Micro-Module — 3-Level Pyramid Memory (Noise Filter, Episode Summaries & Master Profile)."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List

from nexichat.brain.config.patterns import _ROUTINE_TOPIC_PATTERNS, _TINY_NOISE_RE


def _is_tiny_noise_turn(text: str) -> bool:
    t = str(text or "").strip()
    if len(t) < 4:
        return True
    return bool(_TINY_NOISE_RE.match(t))


def synthesize_episode_summary(turns: List[str], *, date_str: str = "") -> Dict[str, Any]:
    """Compress ~15-20 clean conversation turns into 1 compact Level-2 Episode Summary (0ms, zero-API)."""
    clean = [str(t).strip()[:140] for t in turns if str(t).strip() and not _is_tiny_noise_turn(t)]
    if not clean:
        return {"date": date_str or time.strftime("%Y-%m-%d"), "topics": [], "summary": ""}
    # Pick up to 2 highest-information turns (preferring longer, personal/family/plan turns)
    ranked = sorted(
        clean,
        key=lambda s: (
            len(s.split())
            + (4 if re.search(r"\b(mummy|papa|bhai|behen|exam|jee|neet|school|college|ghar|patna|kota|delhi|bukhar|trip|match)\b", s, re.IGNORECASE) else 0)
        ),
        reverse=True,
    )
    highlights = list(dict.fromkeys(ranked[:2]))
    summary_text = " ; ".join(highlights)[:200]
    topics: List[str] = []
    joined = " ".join(clean)
    for tname, pat in _ROUTINE_TOPIC_PATTERNS:
        if pat.search(joined):
            topics.append(tname)
    return {
        "date": date_str or time.strftime("%Y-%m-%d"),
        "topics": topics[:5],
        "summary": summary_text,
    }


def rebuild_master_profile(rec: Any) -> str:
    """Synthesize Level-3 Master Lifetime User Profile from slots, family, facts & episode summaries."""
    chunks: List[str] = []
    if rec.name:
        chunks.append(f"Name:{rec.name}")
    chunks.append(f"Stage:{rec.rel_stage}")
    if rec.known_slots:
        slots = ", ".join(f"{k}={v}" for k, v in list(rec.known_slots.items())[:4])
        chunks.append(slots)
    if rec.family_graph:
        chunks.append("Family:" + ",".join(sorted(rec.family_graph.keys())[:4]))
    if rec.daily_routine:
        r_str = ",".join(f"{b}={a}" for b, a in list(rec.daily_routine.items())[:4])
        chunks.append(f"Routine:{r_str}")
    if rec.user_style:
        chunks.append(f"Style:{rec.user_style}")
    if rec.distilled_facts:
        chunks.append("Facts:" + "; ".join(rec.distilled_facts[-3:]))
    if rec.episode_summaries:
        last_raw = rec.episode_summaries[-1]
        last_ep = last_raw.get("summary", "") if isinstance(last_raw, dict) else str(last_raw or "")
        if last_ep:
            chunks.append("Recent:" + str(last_ep)[:110])
    return " | ".join(chunks)[:320]

