"""5-Level Relationship Intelligence Engine (Part 3)."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Sequence

_IST_TZ = timezone(timedelta(hours=5, minutes=30))

RELATIONSHIP_LEVELS = (
    "unknown",
    "acquaintance",
    "friend",
    "close_friend",
    "best_friend",
)

_LOW_EFFORT_RE = re.compile(
    r"^(?:hi+|hii+|hey+|hello+|ok+|okk+|kk|hm+|hmm+|haan+|hn+|acha+|achha|k|bye+|gn|gm|👍|❤️|😂|\s|\.)+$",
    re.IGNORECASE,
)


@dataclass
class RelationshipProfile:
    """Structured per-user relationship intelligence record (separate from comfort)."""

    user_id: int
    level: str = "unknown"
    interaction_count: int = 0
    quality_score: float = 0.0
    mutual_familiarity: float = 0.0
    consistency_days: int = 0
    explicit_preference: str = ""


def to_legacy_stage(level: str) -> str:
    """Map 5-level relationship state cleanly to legacy 4-tier stage names."""
    mapping = {
        "unknown": "new",
        "acquaintance": "acquaintance",
        "friend": "friendly",
        "close_friend": "friendly",
        "best_friend": "close_bestie",
    }
    return mapping.get((level or "").strip().lower(), "new")


def from_legacy_stage(stage: str) -> str:
    """Map legacy 4-tier stage label into 5-level relationship vocabulary."""
    mapping = {
        "new": "unknown",
        "acquaintance": "acquaintance",
        "friendly": "friend",
        "close_bestie": "best_friend",
    }
    return mapping.get((stage or "").strip().lower(), "unknown")


def _compute_level(
    *,
    interaction_count: int,
    quality_score: float,
    mutual_familiarity: float,
    consistency_days: int,
    explicit_preference: str = "",
) -> str:
    """
    Determine relationship tier strictly from interaction quality, familiarity, and multi-day
    consistency — message spam alone NEVER promotes someone to close_friend or best_friend.
    """
    pref = (explicit_preference or "").strip().lower()
    if pref in ("keep_formal", "stranger", "distance"):
        return "acquaintance" if quality_score >= 3.0 else "unknown"

    if (
        quality_score >= 32.0
        and mutual_familiarity >= 5.0
        and consistency_days >= 4
        and interaction_count >= 16
    ):
        return "best_friend"
    if (
        quality_score >= 18.0
        and mutual_familiarity >= 3.0
        and consistency_days >= 2
        and interaction_count >= 10
    ):
        return "close_friend"
    if (
        quality_score >= 8.0
        and mutual_familiarity >= 1.5
        and interaction_count >= 5
    ):
        return "friend"
    if quality_score >= 2.5 or (interaction_count >= 3 and mutual_familiarity >= 0.5):
        return "acquaintance"
    return "unknown"


def _ist_day_key(now_ts: float) -> str:
    return datetime.fromtimestamp(now_ts, _IST_TZ).strftime("%Y-%m-%d")


def evaluate_and_update_relationship(
    user_id: int,
    user_text: str = "",
    *,
    bot_id: Optional[Any] = None,
    known_topics: Sequence[str] = (),
    known_facts: Sequence[str] = (),
    explicit_preference: Optional[str] = None,
    now_ts: Optional[float] = None,
    persist: bool = True,
) -> RelationshipProfile:
    """Evaluate and persist per-user relationship level from real interaction quality."""
    if not user_id:
        return RelationshipProfile(user_id=0)

    from nexichat.database.cold_store import (
        get_relationship_profile_db,
        upsert_relationship_profile_db,
    )

    now = float(now_ts if now_ts is not None else time.time())
    existing = get_relationship_profile_db(user_id, bot_id=bot_id) or {}

    cnt = int(existing.get("interaction_count") or 0) + (1 if (user_text or "").strip() else 0)
    qual = float(existing.get("quality_score") or 0.0)
    fam = float(existing.get("mutual_familiarity") or 0.0)
    exp_pref = str(explicit_preference if explicit_preference is not None else (existing.get("explicit_preference") or ""))

    try:
        days_list = json.loads(existing.get("consistency_days_json") or "[]")
        if not isinstance(days_list, list):
            days_list = []
    except Exception:
        days_list = []

    day_k = _ist_day_key(now)
    if day_k not in days_list:
        days_list.append(day_k)
        days_list = days_list[-30:]

    txt = (user_text or "").strip()
    if txt:
        words = txt.split()
        is_filler = bool(_LOW_EFFORT_RE.match(txt))
        if not is_filler and len(words) >= 4:
            qual += min(2.5, 0.8 + 0.15 * len(words))
            fam += 0.35
        elif not is_filler:
            qual += 0.45
            fam += 0.15
        else:
            # Repeated dry filler earns near-zero quality so spam never promotes level
            qual += 0.05

    fam = max(fam, min(8.0, len(list(known_topics)) * 0.8 + len(list(known_facts)) * 1.4))

    level = _compute_level(
        interaction_count=cnt,
        quality_score=qual,
        mutual_familiarity=fam,
        consistency_days=len(days_list),
        explicit_preference=exp_pref,
    )

    if persist:
        upsert_relationship_profile_db(
            user_id,
            bot_id=bot_id,
            level=level,
            interaction_count=cnt,
            quality_score=round(qual, 3),
            mutual_familiarity=round(fam, 3),
            consistency_days_json=json.dumps(days_list, default=str),
            explicit_preference=exp_pref,
            updated_ts=now,
        )

    return RelationshipProfile(
        user_id=int(user_id),
        level=level,
        interaction_count=cnt,
        quality_score=round(qual, 2),
        mutual_familiarity=round(fam, 2),
        consistency_days=len(days_list),
        explicit_preference=exp_pref,
    )


def get_relationship_profile(user_id: int, *, bot_id: Optional[Any] = None) -> RelationshipProfile:
    """Read current persisted RelationshipProfile without mutating state."""
    if not user_id:
        return RelationshipProfile(user_id=0)
    from nexichat.database.cold_store import get_relationship_profile_db

    rec = get_relationship_profile_db(user_id, bot_id=bot_id)
    if not rec:
        return RelationshipProfile(user_id=int(user_id))
    try:
        days_list = json.loads(rec.get("consistency_days_json") or "[]")
    except Exception:
        days_list = []
    return RelationshipProfile(
        user_id=int(user_id),
        level=str(rec.get("level") or "unknown"),
        interaction_count=int(rec.get("interaction_count") or 0),
        quality_score=float(rec.get("quality_score") or 0.0),
        mutual_familiarity=float(rec.get("mutual_familiarity") or 0.0),
        consistency_days=len(days_list) if isinstance(days_list, list) else 0,
        explicit_preference=str(rec.get("explicit_preference") or ""),
    )


def get_relationship_behavior_rules(level: str) -> Dict[str, Any]:
    """Return behavior expectations mapped to each of the 5 relationship tiers."""
    rules: Dict[str, Dict[str, Any]] = {
        "unknown": {
            "formality": "polite",
            "allow_familiarity": False,
            "share_opinions": False,
            "inside_jokes": False,
            "note": "Level 1 Unknown: stay polite, introductory, clear personal boundaries.",
        },
        "acquaintance": {
            "formality": "polite_curious",
            "allow_familiarity": False,
            "share_opinions": True,
            "inside_jokes": False,
            "note": "Level 2 Acquaintance: moderate familiarity, discuss shared interests naturally.",
        },
        "friend": {
            "formality": "casual",
            "allow_familiarity": True,
            "share_opinions": True,
            "inside_jokes": False,
            "note": "Level 3 Friend: casual Hinglish, light jokes, natural opinions, remember history.",
        },
        "close_friend": {
            "formality": "relaxed",
            "allow_familiarity": True,
            "share_opinions": True,
            "inside_jokes": True,
            "note": "Level 4 Close Friend: relaxed, shared context, thoughtful humour without assuming unlimited access.",
        },
        "best_friend": {
            "formality": "warm_honest",
            "allow_familiarity": True,
            "share_opinions": True,
            "inside_jokes": True,
            "note": "Level 5 Best Friend: strong familiarity & honest warmth while strictly respecting per-topic boundaries.",
        },
    }
    return rules.get((level or "unknown").lower(), rules["unknown"])
