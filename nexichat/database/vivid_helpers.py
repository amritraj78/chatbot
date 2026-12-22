"""Pure user relationship, diary distillation & caring check-in helpers."""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

_IST_TIMEZONE = timezone(timedelta(hours=5, minutes=30))

_FILLER_LINE_RE = re.compile(
    r"^(?:ok+|okk+|hmm+|hm+|haan+|hn+|acha+|achha+|k|kk|theek|thk|hi+|hii+|hey+|hello|👍|❤️|😂)$",
    re.IGNORECASE,
)


def get_relationship_stage(mem: Optional[Dict[str, Any]]) -> str:
    """
    Compute realistic 4-stage human relationship depth from interaction history:
    'new' (shy/guarded) -> 'acquaintance' (warming up) -> 'friendly' -> 'close_bestie'.
    """
    if not mem:
        return "new"
    interactions = int(mem.get("interactions", 0) or 0)
    eng = int(mem.get("engagement_score", 0) or 0)
    topics_cnt = len(mem.get("topics") or [])
    facts_cnt = len(mem.get("facts") or [])
    created_at = float(mem.get("created_at", 0.0) or 0.0)
    age_days = (time.time() - created_at) / 86400.0 if created_at > 0 else 0.0

    if eng < 0:
        return "acquaintance" if interactions >= 6 else "new"

    stored_stage = str(mem.get("relationship_stage") or "new")
    warmth_pts = interactions + eng * 2 + topics_cnt * 2 + facts_cnt * 3 + (4 if age_days >= 1.0 else 0)
    knows_user = facts_cnt >= 1 or topics_cnt >= 2 or (
        stored_stage in ("friendly", "close_bestie") and (topics_cnt >= 1 or interactions >= 12)
    )
    if knows_user and (
        (interactions >= 24 and warmth_pts >= 36 and (eng >= 4 or stored_stage == "close_bestie"))
        or (eng >= 8 and facts_cnt >= 1 and interactions >= 16)
    ):
        return "close_bestie"
    if knows_user and (eng >= 3 or stored_stage in ("friendly", "close_bestie")) and (
        (interactions >= 16 and (facts_cnt >= 2 or topics_cnt >= 2 or age_days >= 0.5))
        or (stored_stage in ("friendly", "close_bestie") and interactions >= 12)
    ):
        return "friendly"
    if interactions >= 6 or (facts_cnt >= 1 and interactions >= 4) or eng >= 2:
        return "acquaintance"
    return "new"


def distill_user_diary_summary(
    mem: Optional[Dict[str, Any]],
    recent_turns: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """Create a compact 2-line evolving 'Diary Card' summarizing personality, facts & highlights."""
    if not mem:
        return ""
    name = str(mem.get("name") or "Friend").strip()
    stage = get_relationship_stage(mem)
    topics = [t for t in (mem.get("topics") or [])[:4] if t]
    facts = [f for f in (mem.get("facts") or [])[:3] if f]
    vibe = mem.get("chat_vibe") or "warm/friendly"

    meaningful_recent = ""
    turns_src = recent_turns if recent_turns is not None else (mem.get("dialogue") or [])
    for t in reversed(turns_src):
        if t.get("role") == "user":
            txt = " ".join(str(t.get("text") or "").split())
            if txt and not _FILLER_LINE_RE.match(txt) and len(txt.split()) >= 3:
                meaningful_recent = txt[:85]
                break

    parts = [f"{name} ({stage})"]
    if topics:
        parts.append(f"likes: {', '.join(topics)}")
    if facts:
        parts.append(f"facts: {'; '.join(facts)}")
    if meaningful_recent:
        parts.append(f"last: {meaningful_recent}")
    elif vibe:
        parts.append(f"vibe: {vibe}")

    card = " | ".join(parts)
    if len(card) > 220:
        card = card[:217].rstrip() + "..."
    return card


def _default_vivid_memory(user_id: int, user_name: str, username: str, now: float) -> Dict[str, Any]:
    return {
        "user_id": user_id,
        "name": user_name or "Friend",
        "username": username or "",
        "interactions": 0,
        "created_at": now,
        "last_seen": now,
        "topics": [],
        "facts": [],
        "group_notes": [],
        "last_group_chat": None,
        "call_names": [],
        "mood": "normal",
        "mood_arc": ["normal"],
        "chat_vibe": "warm/friendly",
        "engagement_score": 0,
        "paused_until": 0.0,
        "angry_until": 0.0,
        "anger_strikes": 0,
        "anger_reason": "",
        "relationship_stage": "new",
        "style_pref": {"lang": "hinglish", "len": "short", "eng_cnt": 0, "hi_cnt": 0, "hg_cnt": 0},
        "ai_life_notes": [],
        "last_distilled_turns": 0,
        "diary_card": "",
        "last_summary": "",
        "scheduled_events": [],
        "dialogue": [],
    }


def _has_due_scheduled_event(mem: Dict[str, Any], *, now_ts: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Return an unwished scheduled event whose IST date matches today."""
    today_s = datetime.fromtimestamp(float(now_ts if now_ts is not None else time.time()), _IST_TIMEZONE).strftime("%Y-%m-%d")
    for evt in (mem.get("scheduled_events") or []):
        if isinstance(evt, dict) and not evt.get("wished") and evt.get("target_date") == today_s:
            return evt
    return None


def pick_caring_followup_message(
    mem: Dict[str, Any],
    *,
    ist_hour: Optional[int] = None,
    now_ts: Optional[float] = None,
) -> Optional[str]:
    """Generate one gentle, natural caring check-in DM for scheduled events, health/mood, or bestie warmth."""
    if not isinstance(mem, dict):
        return None
    name = str(mem.get("name") or "").strip()
    nt = f" {name}" if name and name.lower() != "friend" else ""
    summary = str(mem.get("last_summary") or "").lower()
    mood = str(mem.get("mood") or "").lower()
    topics = [str(t).lower() for t in (mem.get("topics") or [])]

    due_evt = _has_due_scheduled_event(mem, now_ts=now_ts)
    if due_evt:
        etype = due_evt.get("type")
        if etype == "birthday":
            return f"happy birthday{nt} 🎉 aaj enjoy karna aur party kab de rahe ho"
        if etype == "interview":
            return f"good morning{nt} all the best aaj ke interview ke liye tension mat lena"
        if etype == "trip":
            return f"hii{nt} safe journey aaj ke trip ki || ache se enjoy karna"
        return f"good morning{nt} all the best aaj ke exam ke liye ache se likhna"

    if any(k in summary for k in ("exam", "test", "paper", "result", "interview")) or "studies" in topics:
        return f"arey{nt} aaj ka exam/kaam kaisa raha apka"
    if any(k in summary for k in ("bukhar", "bimar", "tabiyat", "headache", "sick", "hospital")):
        return f"arey{nt} ab tabiyat kaisi hai pehle se theek ho na"
    if "sad" in mood or any(k in summary for k in ("udaas", "sad", "mood kharab", "akela", "depressed", "tension")):
        return f"arey{nt} ab pehle se mood better lag raha hai na"

    rel_stage = mem.get("relationship_stage") or get_relationship_stage(mem)
    if rel_stage == "close_bestie":
        now = float(now_ts if now_ts is not None else time.time())
        last_care = float(mem.get("last_care_ping_ts", 0.0) or 0.0)
        if last_care <= 0.0 or (now - last_care) >= 259200.0:
            if ist_hour is None:
                ist_hour = datetime.now(_IST_TIMEZONE).hour
            if 7 <= int(ist_hour) <= 10:
                return f"good morning{nt} uth gaye kya aaj"
            if 21 <= int(ist_hour) <= 23:
                return f"oyee{nt} so gaye kya ya jaag rahe ho abhi"
    return None
