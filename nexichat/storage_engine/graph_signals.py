"""NexiCore v4.0 Storage Engine — Real-Time Zero-API Interaction Signal Extractor."""

from __future__ import annotations

import re
from typing import Dict, Optional, Tuple

from nexichat.brain.config.patterns import (
    _BARE_CITY_RE,
    _CITY_EXTRACT_RE,
    _CITY_STOPWORDS,
    _FAMILY_PATTERNS,
    _FOLLOWUP_PATTERNS,
    _MEAL_ITEM_RE,
    _MOOD_PATTERNS,
    _ROUTINE_TOPIC_PATTERNS,
    _STUDY_EXTRACT_RE,
)
from nexichat.brain.memory.pyramid import (
    _is_tiny_noise_turn,
    rebuild_master_profile,
    synthesize_episode_summary,
)
from nexichat.brain.routine import extract_daily_routine_signals, get_ist_time_bucket
from nexichat.storage_engine.graph_models import UserGraphRecord


def detect_mood_and_family(txt: str) -> Tuple[Optional[str], Dict[str, str]]:
    """Extract lightweight mood label and family mentions without any AI call."""
    detected_mood: Optional[str] = None
    for mood_label, pat in _MOOD_PATTERNS:
        if pat.search(txt):
            detected_mood = mood_label
            break

    family_hits: Dict[str, str] = {}
    for fam_key, pat in _FAMILY_PATTERNS:
        m = pat.search(txt)
        if m:
            # T4-28: Store matched relation token rather than raw user sentence
            family_hits[fam_key] = m.group(0).strip().lower()[:32]
    return detected_mood, family_hits


def apply_interaction_signals(rec: UserGraphRecord, txt: str, now_ts: float) -> bool:
    """Update IST routine, known slots, cooldown locks, tone style, and 3-level pyramid memory."""
    changed = False

    # Learn user's IST time-of-day active pattern & personal daily routine
    ist_bucket = get_ist_time_bucket(now_ts)
    rec.active_time_counts[ist_bucket] = int(rec.active_time_counts.get(ist_bucket, 0)) + 1
    changed = True
    routine_hits = extract_daily_routine_signals(txt, now_ts=now_ts)
    if routine_hits:
        for bkey, act_val in routine_hits.items():
            rec.daily_routine[bkey] = act_val

    if rec.name and "name" not in rec.asked_topics:
        rec.asked_topics["name"] = now_ts
        changed = True

    city_m = _CITY_EXTRACT_RE.search(txt)
    if not city_m and len(txt.split()) <= 4:
        city_m = _BARE_CITY_RE.search(txt)
    if city_m:
        city_val = city_m.group(1).strip().lower()
        if city_val not in _CITY_STOPWORDS:
            rec.known_slots["city"] = city_val
            rec.asked_topics["city"] = now_ts
            changed = True

    study_m = _STUDY_EXTRACT_RE.search(txt)
    if study_m:
        rec.known_slots["study_work"] = study_m.group(1).strip().lower()
        changed = True

    meal_m = _MEAL_ITEM_RE.search(txt)
    if meal_m:
        rec.known_slots["last_meal"] = meal_m.group(1).strip().lower()
        rec.asked_topics["meal"] = now_ts
        changed = True

    # Lock routine topics already answered by the user
    for topic_key, pat in _ROUTINE_TOPIC_PATTERNS:
        if pat.search(txt):
            rec.asked_topics[topic_key] = now_ts
            changed = True

    # Capture caring follow-up hooks (exam, health_check, match_event, busy_later)
    for fu_key, pat in _FOLLOWUP_PATTERNS:
        if pat.search(txt) and fu_key not in rec.pending_followups:
            rec.pending_followups = [*rec.pending_followups, fu_key][-5:]
            changed = True

    # Mirror user's conversational tone/style
    lower_txt = txt.lower()
    if re.search(r"\b(aap|aapka|aapki|apka|apki|aapko)\b", lower_txt):
        rec.user_style = "formal_aap"
        changed = True
    elif re.search(r"\b(tum|tumhara|tumhari|tu|tera|teri)\b", lower_txt):
        rec.user_style = "casual_tum"
        changed = True
    elif len(txt.split()) >= 14 and not rec.user_style:
        rec.user_style = "talkative"
        changed = True

    # 3-Level Pyramid Memory: Level 1 Clean Window -> Level 2 Episode Summary -> Level 3 Master Profile
    if not _is_tiny_noise_turn(txt):
        rec.recent_clean_turns = [*rec.recent_clean_turns, txt[:160]][-30:]
        changed = True
        if len(rec.recent_clean_turns) >= 28:
            ep = synthesize_episode_summary(rec.recent_clean_turns[:16])
            if ep.get("summary"):
                rec.episode_summaries = [*rec.episode_summaries, ep][-12:]
            rec.recent_clean_turns = rec.recent_clean_turns[16:]

    if changed:
        rec.master_profile = rebuild_master_profile(rec)
        rec.updated_at = now_ts
    return changed
