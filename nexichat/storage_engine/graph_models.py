"""NexiCore v4.0 Storage Engine — UserGraph Data Model & Relationship Stage Calculator."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class UserGraphRecord:
    user_id: int
    name: str = ""
    trust_score: int = 0
    rel_stage: str = "new"
    family_graph: Dict[str, str] = field(default_factory=dict)
    seen_groups: List[str] = field(default_factory=list)
    dm_summary: str = ""
    last_mood: str = "neutral"
    distilled_facts: List[str] = field(default_factory=list)
    asked_topics: Dict[str, float] = field(default_factory=dict)
    known_slots: Dict[str, str] = field(default_factory=dict)
    pending_followups: List[str] = field(default_factory=list)
    user_style: str = ""
    recent_clean_turns: List[str] = field(default_factory=list)
    episode_summaries: List[Dict[str, Any]] = field(default_factory=list)
    master_profile: str = ""
    daily_routine: Dict[str, str] = field(default_factory=dict)
    active_time_counts: Dict[str, int] = field(default_factory=dict)
    archived_blob: Optional[Dict[str, Any]] = None
    updated_at: float = field(default_factory=time.time)

    def to_doc(self) -> Dict[str, Any]:
        return {
            "user_id": int(self.user_id),
            "name": str(self.name or "")[:64],
            "trust_score": max(0, min(100, int(self.trust_score))),
            "rel_stage": str(self.rel_stage or "new"),
            "family_graph": dict(self.family_graph),
            "seen_groups": list(dict.fromkeys(self.seen_groups))[-20:],
            "dm_summary": str(self.dm_summary or "")[:320],
            "last_mood": str(self.last_mood or "neutral")[:32],
            "distilled_facts": list(dict.fromkeys(self.distilled_facts))[-25:],
            "asked_topics": {str(k): float(v) for k, v in self.asked_topics.items()},
            "known_slots": {str(k)[:24]: str(v)[:64] for k, v in self.known_slots.items()},
            "pending_followups": list(dict.fromkeys(self.pending_followups))[-5:],
            "user_style": str(self.user_style or "")[:24],
            "recent_clean_turns": [str(t)[:160] for t in self.recent_clean_turns[-30:]],
            "episode_summaries": list(self.episode_summaries[-12:]),
            "master_profile": str(self.master_profile or "")[:320],
            "daily_routine": {str(k)[:16]: str(v)[:32] for k, v in self.daily_routine.items()},
            "active_time_counts": {str(k)[:16]: int(v) for k, v in self.active_time_counts.items()},
            "archived_blob": self.archived_blob,
            "updated_at": float(self.updated_at),
        }

    @classmethod
    def from_doc(cls, doc: Dict[str, Any]) -> "UserGraphRecord":
        return cls(
            user_id=int(doc.get("user_id", 0)),
            name=str(doc.get("name", "")),
            trust_score=int(doc.get("trust_score", 0)),
            rel_stage=str(doc.get("rel_stage", "new")),
            family_graph=dict(doc.get("family_graph") or {}),
            seen_groups=list(doc.get("seen_groups") or []),
            dm_summary=str(doc.get("dm_summary", "")),
            last_mood=str(doc.get("last_mood", "neutral")),
            distilled_facts=list(doc.get("distilled_facts") or []),
            asked_topics={str(k): float(v) for k, v in (doc.get("asked_topics") or {}).items()},
            known_slots={str(k): str(v) for k, v in (doc.get("known_slots") or {}).items()},
            pending_followups=list(doc.get("pending_followups") or []),
            user_style=str(doc.get("user_style", "")),
            recent_clean_turns=list(doc.get("recent_clean_turns") or []),
            episode_summaries=list(doc.get("episode_summaries") or []),
            master_profile=str(doc.get("master_profile", "")),
            daily_routine={str(k): str(v) for k, v in (doc.get("daily_routine") or {}).items()},
            active_time_counts={str(k): int(v) for k, v in (doc.get("active_time_counts") or {}).items()},
            archived_blob=doc.get("archived_blob"),
            updated_at=float(doc.get("updated_at", time.time())),
        )


def compute_stage_from_trust(trust_score: int) -> str:
    s = max(0, min(100, int(trust_score)))
    if s >= 75:
        return "close_bestie"
    if s >= 45:
        return "friendly"
    if s >= 20:
        return "acquaintance"
    return "new"
