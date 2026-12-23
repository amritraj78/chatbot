"""NexiCore v4.0 Storage Engine — Offline Pyramid Recall, Trusted Follow-Ups & Context Briefs."""

from __future__ import annotations

import math
import time
from typing import Iterable, List, Optional, Tuple

from nexichat.brain.config.patterns import _STAGE_RANK, _TRUSTED_NATURAL_CURIOSITY
from nexichat.brain.embeddings import compute_lightweight_embedding, cosine_sim
from nexichat.brain.routine import (
    ROUTINE_CHECKIN_TEMPLATES as _ROUTINE_CHECKIN_TEMPLATES,
    get_ist_time_bucket,
)
from nexichat.storage_engine.graph_cooldowns import (
    get_active_locked_topics,
    is_candidate_repeating_locked_topic,
)
from nexichat.storage_engine.graph_models import UserGraphRecord


def pick_trusted_followup(
    rec: Optional[UserGraphRecord],
    *,
    rel_stage: str = "new",
    now_ts: Optional[float] = None,
) -> Tuple[Optional[str], bool]:
    """Pick a warm routine/family follow-up ONLY for trusted users; returns (question, mutated)."""
    stage_rank = _STAGE_RANK.get(str(rel_stage or "new").lower(), 0)
    if stage_rank < _STAGE_RANK["friendly"]:
        return None, False
    ts = time.time() if now_ts is None else float(now_ts)
    locked = set(get_active_locked_topics(rec, now_ts=ts))

    if rec is not None and rec.daily_routine:
        cur_bucket = get_ist_time_bucket(ts)
        cur_act = rec.daily_routine.get(cur_bucket)
        if cur_act and cur_act in _ROUTINE_CHECKIN_TEMPLATES:
            r_key = f"routine_{cur_bucket}_{cur_act}"
            try:
                last_rt = float(rec.asked_topics.get(r_key, 0.0) or 0.0)
                if not math.isfinite(last_rt):
                    last_rt = 0.0
            except (TypeError, ValueError):
                last_rt = 0.0
            if not last_rt or (ts - last_rt) >= 6.0 * 3600.0:
                rec.asked_topics[r_key] = ts
                return _ROUTINE_CHECKIN_TEMPLATES[cur_act], True

    for q_key, q_text in _TRUSTED_NATURAL_CURIOSITY:
        if q_key in locked:
            continue
        if rec is not None:
            try:
                last_t = float(rec.asked_topics.get(q_key, 0.0) or 0.0)
                if not math.isfinite(last_t):
                    last_t = 0.0
            except (TypeError, ValueError):
                last_t = 0.0
            if last_t and (ts - last_t) < 6.0 * 3600.0:
                continue
            rec.asked_topics[q_key] = ts
            return q_text, True
        return q_text, False
    return None, False


def recall_pyramid_reply(
    rec: Optional[UserGraphRecord],
    query: str,
    *,
    rel_stage: str = "new",
    exclude_replies: Optional[Iterable[str]] = None,
    now_ts: Optional[float] = None,
) -> Tuple[Optional[str], bool]:
    """Match Level-2 Episode Summaries for offline mode and optionally append a trusted follow-up."""
    if rec is None or not query or not rec.episode_summaries:
        return None, False
    qvec = compute_lightweight_embedding(query)
    excluded = {str(r or "").strip().lower() for r in (exclude_replies or []) if r}
    best_sim = 0.0
    best_ep_summary = ""
    for ep in rec.episode_summaries[-10:]:
        ep_sum = str((ep.get("summary") if isinstance(ep, dict) else ep) or "").strip()
        if not ep_sum:
            continue
        sim = cosine_sim(qvec, compute_lightweight_embedding(ep_sum))
        if sim > best_sim:
            best_sim = sim
            best_ep_summary = ep_sum

    if best_sim >= 0.42 and best_ep_summary:
        snippet = best_ep_summary.split(";")[0].strip()[:90]
        candidate = f"haan yaad hai mujhe, pehle bhi baat hui thi na — {snippet}"
        followup, mutated = pick_trusted_followup(rec, rel_stage=rel_stage, now_ts=now_ts)
        if followup:
            candidate = f"{candidate} || {followup}?"
        if candidate.lower() not in excluded and not is_candidate_repeating_locked_topic(rec, candidate, now_ts=now_ts):
            return candidate, mutated
        return None, mutated
    return None, False


def build_user_context_hint(
    rec: Optional[UserGraphRecord],
    *,
    is_group: bool = False,
    now_ts: Optional[float] = None,
) -> str:
    """Build a 1-line compact context brief for online/offline brains without leaking DM secrets into groups."""
    if rec is None:
        return ""
    parts: List[str] = [f"stage={rec.rel_stage}({rec.trust_score})"]
    if rec.last_mood and rec.last_mood != "neutral":
        parts.append(f"mood={rec.last_mood}")
    if rec.user_style:
        parts.append(f"style={rec.user_style}")
    if rec.seen_groups:
        parts.append(f"groups={','.join(rec.seen_groups[-3:])}")
    locked = get_active_locked_topics(rec, now_ts=now_ts)
    if locked:
        parts.append(f"do_not_repeat={','.join(locked[:6])}")
    if not is_group:
        if rec.known_slots:
            slot_str = ",".join(f"{k}:{v}" for k, v in list(rec.known_slots.items())[:4])
            parts.append(f"known={slot_str}")
        if rec.daily_routine:
            cur_b = get_ist_time_bucket(now_ts)
            cur_a = rec.daily_routine.get(cur_b)
            if cur_a:
                parts.append(f"routine=now_{cur_b}_usual:{cur_a}")
            else:
                r_brief = ",".join(f"{b}:{a}" for b, a in list(rec.daily_routine.items())[:3])
                parts.append(f"routine={r_brief}")
        if rec.pending_followups:
            parts.append(f"followup={','.join(rec.pending_followups[-3:])}")
        if rec.family_graph:
            fam_keys = ",".join(sorted(rec.family_graph.keys())[:4])
            parts.append(f"family_mentioned={fam_keys}")
        if rec.master_profile:
            parts.append(f"profile={rec.master_profile[:200]}")
        if rec.distilled_facts:
            parts.append(f"facts={'; '.join(rec.distilled_facts[-3:])}")
        if rec.episode_summaries:
            ep_lines = "; ".join(
                str((e.get("summary") if isinstance(e, dict) else e) or "")[:75]
                for e in rec.episode_summaries[-2:]
                if (e.get("summary") if isinstance(e, dict) else e)
            )
            if ep_lines:
                parts.append(f"episodes={ep_lines}")
    return "[UserGraph: " + " | ".join(parts) + "]"
