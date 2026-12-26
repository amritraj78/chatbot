"""NexiCore v4.0 Storage Engine — UserGraph Data Model & Relationship Stage Calculator."""

from __future__ import annotations

import json
import logging
import math
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)
GRAPH_BLOB_MAX_BYTES = 32768
GRAPH_DOC_MAX_BYTES = 65536
GRAPH_BLOB_COMPACTIONS = 0


def _compact_archived_blob(
    blob: Any,
    *,
    max_bytes: int = GRAPH_BLOB_MAX_BYTES,
    user_id: int = 0,
) -> Any:
    """Symmetrically cap/compact archived_blob (dict or str) with loud metric; never silent-drop (V4-11)."""
    global GRAPH_BLOB_COMPACTIONS
    if isinstance(blob, str):
        raw_bytes = len(blob.encode("utf-8"))
        if raw_bytes <= max_bytes:
            return blob
        GRAPH_BLOB_COMPACTIONS += 1
        logger.warning(
            "UserGraph archived_blob compacted for user_id=%s (%d bytes > %d budget; total_compactions=%d) (V4-11).",
            user_id,
            raw_bytes,
            max_bytes,
            GRAPH_BLOB_COMPACTIONS,
        )
        return blob.encode("utf-8")[: max(256, max_bytes - 32)].decode("utf-8", errors="ignore")
    if not isinstance(blob, dict):
        return None
    raw_bytes = len(json.dumps(blob, ensure_ascii=False, default=str).encode("utf-8"))
    if raw_bytes <= max_bytes:
        return dict(blob)
    GRAPH_BLOB_COMPACTIONS += 1
    logger.warning(
        "UserGraph archived_blob compacted for user_id=%s (%d bytes > %d budget; total_compactions=%d) (V4-11).",
        user_id,
        raw_bytes,
        max_bytes,
        GRAPH_BLOB_COMPACTIONS,
    )
    compacted: Dict[str, Any] = {
        "_compacted": True,
        "_original_bytes": raw_bytes,
    }
    # Preserve bounded head of keys/values within budget instead of silently dropping to None
    budget = max(512, max_bytes - 256)
    used = len(json.dumps(compacted, ensure_ascii=False, default=str).encode("utf-8"))
    for k, v in list(blob.items())[:32]:
        sk = str(k)[:48]
        if sk in compacted:
            continue
        sv = str(v)[:240]
        item_cost = len(json.dumps({sk: sv}, ensure_ascii=False, default=str).encode("utf-8"))
        if used + item_cost > budget:
            break
        compacted[sk] = sv
        used += item_cost
    return compacted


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
        doc = {
            "user_id": int(self.user_id),
            "bot_id": 0,
            "name": str(self.name or "")[:64],
            "trust_score": max(0, min(100, int(self.trust_score))),
            "rel_stage": str(self.rel_stage or "new")[:24],
            "family_graph": {str(k)[:32]: str(v)[:64] for k, v in list(self.family_graph.items())[-40:]},
            "seen_groups": [str(g)[:64] for g in list(dict.fromkeys(self.seen_groups))[-20:]],
            "dm_summary": str(self.dm_summary or "")[:320],
            "last_mood": str(self.last_mood or "neutral")[:32],
            "distilled_facts": [str(f)[:160] for f in list(dict.fromkeys(self.distilled_facts))[-25:]],
            "asked_topics": {str(k)[:48]: float(v) for k, v in list(self.asked_topics.items())[-50:]},
            "known_slots": {str(k)[:24]: str(v)[:64] for k, v in list(self.known_slots.items())[-40:]},
            "pending_followups": [str(p)[:120] for p in list(dict.fromkeys(self.pending_followups))[-5:]],
            "user_style": str(self.user_style or "")[:24],
            "recent_clean_turns": [str(t)[:160] for t in self.recent_clean_turns[-30:]],
            "episode_summaries": [
                (str(e)[:240] if not isinstance(e, dict) else {str(ek)[:24]: str(ev)[:160] for ek, ev in list(e.items())[:8]})
                for e in self.episode_summaries[-12:]
            ],
            "master_profile": str(self.master_profile or "")[:320],
            "daily_routine": {str(k)[:16]: str(v)[:32] for k, v in list(self.daily_routine.items())[-24:]},
            "active_time_counts": {str(k)[:16]: int(v) for k, v in list(self.active_time_counts.items())[-24:]},
            "archived_blob": _compact_archived_blob(self.archived_blob, user_id=int(self.user_id)),
            "updated_at": float(self.updated_at),
        }
        # U4-16 + V4-11: Total serialized doc byte-budget guard (<= 64 KB) with loud compaction (never silent None drop)
        if len(json.dumps(doc, ensure_ascii=False, default=str).encode("utf-8")) > GRAPH_DOC_MAX_BYTES:
            doc["recent_clean_turns"] = doc["recent_clean_turns"][-10:]
            if isinstance(doc.get("archived_blob"), dict):
                doc["archived_blob"] = _compact_archived_blob(
                    doc["archived_blob"], max_bytes=4096, user_id=int(self.user_id)
                )
        return doc

    @classmethod
    def from_doc(cls, doc: Dict[str, Any]) -> "UserGraphRecord":
        def _s_int(val: Any, default: int = 0) -> int:
            try:
                return int(val)
            except (TypeError, ValueError):
                return default

        def _s_float(val: Any, default: float = 0.0) -> float:
            try:
                f = float(val)
                return f if math.isfinite(f) else default
            except (TypeError, ValueError):
                return default

        def _s_dict(val: Any) -> Dict[str, Any]:
            return dict(val) if isinstance(val, dict) else {}

        def _s_list(val: Any) -> List[Any]:
            return list(val) if isinstance(val, (list, tuple)) else []

        return cls(
            user_id=_s_int(doc.get("user_id", 0), 0),
            name=str(doc.get("name") or "")[:64],
            trust_score=max(0, min(100, _s_int(doc.get("trust_score", 0), 0))),
            rel_stage=str(doc.get("rel_stage") or "new")[:24],
            family_graph={str(k)[:32]: str(v)[:64] for k, v in list(_s_dict(doc.get("family_graph")).items())[-40:]},
            seen_groups=[str(g)[:64] for g in _s_list(doc.get("seen_groups"))[-20:]],
            dm_summary=str(doc.get("dm_summary") or "")[:320],
            last_mood=str(doc.get("last_mood") or "neutral")[:32],
            distilled_facts=[str(f)[:160] for f in _s_list(doc.get("distilled_facts"))[-25:]],
            asked_topics={str(k)[:48]: _s_float(v, 0.0) for k, v in list(_s_dict(doc.get("asked_topics")).items())[-50:]},
            known_slots={str(k)[:24]: str(v)[:64] for k, v in list(_s_dict(doc.get("known_slots")).items())[-40:]},
            pending_followups=[str(p)[:120] for p in _s_list(doc.get("pending_followups"))[-5:]],
            user_style=str(doc.get("user_style") or "")[:24],
            recent_clean_turns=[str(t)[:160] for t in _s_list(doc.get("recent_clean_turns"))[-30:]],
            episode_summaries=[
                (str(e)[:240] if not isinstance(e, dict) else {str(ek)[:24]: str(ev)[:160] for ek, ev in list(e.items())[:8]})
                for e in _s_list(doc.get("episode_summaries"))[-12:]
            ],
            master_profile=str(doc.get("master_profile") or "")[:320],
            daily_routine={str(k)[:16]: str(v)[:32] for k, v in list(_s_dict(doc.get("daily_routine")).items())[-24:]},
            active_time_counts={str(k)[:16]: _s_int(v, 0) for k, v in list(_s_dict(doc.get("active_time_counts")).items())[-24:]},
            archived_blob=_compact_archived_blob(doc.get("archived_blob"), user_id=_s_int(doc.get("user_id", 0), 0)),
            updated_at=_s_float(doc.get("updated_at"), time.time()),
        )


class OrderedIdSet(dict):
    """Insertion-ordered set of user IDs supporting rotate_back for fair dirty-queue flushing (U4-15)."""

    def add(self, item: int) -> None:
        self[item] = None

    def discard(self, item: int) -> None:
        self.pop(item, None)

    def rotate_back(self, item: int) -> None:
        if item in self:
            self.pop(item, None)
            self[item] = None


def compute_stage_from_trust(trust_score: int) -> str:
    s = max(0, min(100, int(trust_score)))
    if s >= 75:
        return "close_bestie"
    if s >= 45:
        return "friendly"
    if s >= 20:
        return "acquaintance"
    return "new"
