# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""Intelligent Question Checklist & Smart 2-3 Day Temporary Memory System.

Tracks routine & dynamic check-in questions per user (khana, breakfast, lunch,
dinner, day_check, activity, busy_check), prevents repetitive questioning,
auto-cleans temporary checklist entries after 48-72 hours, and transfers
important personal details/preferences into long-term memory.
"""

import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_IST_TZ = timezone(timedelta(hours=5, minutes=30))
DEFAULT_CHECKLIST_TTL_HOURS = 72.0  # 3 days (within 2-3 day retention window)
MAX_TRACKED_USERS = 1200

# Predefined routine checklist items:
# (key, ist_start_hour, ist_end_hour, cooldown_hours, prompt_sample, ask_regex)
ROUTINE_CHECKLIST_SPECS: Dict[str, Dict[str, Any]] = {
    "breakfast": {
        "label": "Subah ka nashta",
        "ist_hours": (6, 11),
        "cooldown_h": 18.0,
        "sample": "nashta kar liya?",
        "ask_re": re.compile(r"\b(?:breakfast|nashta|naashta|subah\s+ka\s+khana)\b", re.IGNORECASE),
    },
    "lunch": {
        "label": "Dopahar ka khana",
        "ist_hours": (12, 16),
        "cooldown_h": 18.0,
        "sample": "dopahar ka khana kha liya?",
        "ask_re": re.compile(r"\b(?:lunch|dopahar\s+ka\s+khana|dopahar\s+me\s+kya\s+khaya)\b", re.IGNORECASE),
    },
    "dinner": {
        "label": "Raat ka khana",
        "ist_hours": (19, 23),
        "cooldown_h": 18.0,
        "sample": "raat ka khana kha liya?",
        "ask_re": re.compile(r"\b(?:dinner|raat\s+ka\s+khana|night\s+meal)\b", re.IGNORECASE),
    },
    "khana": {
        "label": "Khana kha liya",
        "ist_hours": (11, 23),
        "cooldown_h": 10.0,
        "sample": "khana kha liya?",
        "ask_re": re.compile(
            r"\b(?:khana\s+kha(?:ya|\s+liya)?|kha\s+liya|kuch\s+khaya|khaya\s+kya|meal\s+ho\s+gaya)\b",
            re.IGNORECASE,
        ),
    },
    "day_check": {
        "label": "Aaj ka din kaisa raha",
        "ist_hours": (16, 23),
        "cooldown_h": 20.0,
        "sample": "aaj ka din kaisa raha?",
        "ask_re": re.compile(
            r"\b(?:aaj\s+ka\s+din\s+kaisa|din\s+kaisa\s+(?:raha|gaya|chal\s+raha)|how\s+was\s+your\s+day)\b",
            re.IGNORECASE,
        ),
    },
    "activity": {
        "label": "Abhi kya kar rahe ho",
        "ist_hours": (8, 23),
        "cooldown_h": 8.0,
        "sample": "abhi kya kar rahe ho?",
        "ask_re": re.compile(
            r"\b(?:abhi\s+kya\s+kar\s+rahe|kya\s+kar\s+rahe\s+ho|kya\s+chal\s+raha\s+hai|what\s+are\s+you\s+doing|wyd)\b",
            re.IGNORECASE,
        ),
    },
    "busy_check": {
        "label": "Busy ho ya free",
        "ist_hours": (9, 22),
        "cooldown_h": 8.0,
        "sample": "busy ho kya abhi?",
        "ask_re": re.compile(
            r"\b(?:busy\s+ho|free\s+ho\s+kya|kaam\s+me\s+busy|are\s+you\s+busy)\b",
            re.IGNORECASE,
        ),
    },
}

_ANSWER_CUES_RE = re.compile(
    r"\b(?:haan|han|ha|yes|nahi|nhi|no|kar\s+liya|kha\s+liya|ho\s+gaya|thak\s+gaya|mast|acha|accha|theek|busy|free|"
    r"kuch\s+n[ahi]+|lunch|dinner|breakfast|nashta|naashta|10th|11th|12th|class\s*1[012]|b\.?tech|bca|bsc|mca|mbbs|"
    r"patna|delhi|mumbai|kolkata|lucknow|jaipur|chamoli|dehradun|bihar|up|"
    r"padhai|office|college|school|coaching|kaam|ghar|khaya|khai|banaya|order|maggi|paneer|roti|sabzi|sabji|"
    r"paratha|pharate|chawal|dal|biryani|chai|coffee|pizza|pasta|chill|so\s+raha|so\s+rahi|dekha|dekh\s+raha|coding|game|gym|travel)\b",
    re.IGNORECASE,
)

_UNSOLICITED_FACT_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("study_class", re.compile(r"\b(?:class\s*(?:10|11|12)|(?:10|11|12)th|b\.?tech|bca|mca|bsc|bcom|ba\b|mbbs|jee|neet|upsc|graduation|diploma|job\s+karta|college\s+me|school\s+me)\b", re.IGNORECASE)),
    ("city_info", re.compile(r"\b(?:patna|delhi|mumbai|kolkata|lucknow|jaipur|chamoli|dehradun|pune|bangalore|hyderabad|chennai|noida|gurgaon|varanasi|kanpur|indore|bhopal|ranchi|bihar|uttarakhand|jharkhand)\b", re.IGNORECASE)),
    ("breakfast", re.compile(r"\b(?:breakfast|nashta|naashta)\b", re.IGNORECASE)),
    ("lunch", re.compile(r"\b(?:lunch|dopahar\s+ka\s+khana)\b", re.IGNORECASE)),
    ("dinner", re.compile(r"\b(?:dinner|raat\s+ka\s+khana)\b", re.IGNORECASE)),
)

_IMPORTANT_PREF_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    (
        "food_pref",
        re.compile(
            r"\b(?:paneer|biryani|pizza|pasta|maggi|momos|chai|coffee|dal\s+chawal|roti\s+sabzi|dosa|idli|paratha|noodles|burger|veg|non[\s-]?veg|vegetarian|favourite\s+food|pasand\s+hai)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "routine",
        re.compile(
            r"\b(?:office|college|school|coaching|jee|neet|exam|padhai|internship|job|shift|night\s+shift|gym|workout|tuition|class)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "hobby",
        re.compile(
            r"\b(?:coding|programming|gaming|bgmi|cricket|football|music|guitar|anime|movie|series|reading|drawing|editing|trading)\b",
            re.IGNORECASE,
        ),
    ),
)

_lock = threading.RLock()
# key: (bot_id_str, user_id_int) -> {question_key: entry_dict}
_checklist_store: Dict[Tuple[str, int], Dict[str, Dict[str, Any]]] = {}
# key: (bot_id_str, user_id_int) -> list of transferred long-term fact strings (deduped)
_transferred_facts: Dict[Tuple[str, int], List[str]] = {}


def _user_key(bot_id: Any, user_id: int) -> Tuple[str, int]:
    return (str(bot_id or "main"), int(user_id))


def _format_ist_timestamp(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=_IST_TZ).strftime("%Y-%m-%d %H:%M IST")


def _evict_if_over_cap() -> None:
    while len(_checklist_store) > MAX_TRACKED_USERS:
        try:
            oldest_key = next(iter(_checklist_store))
            _checklist_store.pop(oldest_key, None)
            _transferred_facts.pop(oldest_key, None)
        except Exception:
            break
    while len(_transferred_facts) > MAX_TRACKED_USERS:
        try:
            _transferred_facts.pop(next(iter(_transferred_facts)), None)
        except Exception:
            break


def add_dynamic_question(
    user_id: int,
    question_key: str,
    question_text: str,
    *,
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
    ttl_hours: float = DEFAULT_CHECKLIST_TTL_HOURS,
) -> Dict[str, Any]:
    """Register a dynamic contextual question in the user's temporary checklist."""
    now = float(now_ts if now_ts is not None else time.time())
    qkey = re.sub(r"[^a-z0-9_]+", "_", str(question_key or "").strip().lower()).strip("_")[:40]
    if not qkey or not user_id:
        return {}
    entry = {
        "question_key": qkey,
        "question_text": str(question_text or qkey).strip()[:160],
        "is_dynamic": True,
        "asked": False,
        "asked_at": 0.0,
        "asked_ist": "",
        "answered": False,
        "answered_at": 0.0,
        "answer_summary": "",
        "created_at": now,
        "expires_at": now + max(48.0, float(ttl_hours)) * 3600.0,
    }
    with _lock:
        uk = _user_key(bot_id, user_id)
        bucket = _checklist_store.setdefault(uk, {})
        bucket[qkey] = entry
        _evict_if_over_cap()
    try:
        from nexichat.ai.realism_guard import record_topic_cooldown as _rg_rec_cd
        _rg_rec_cd(bot_id, user_id, qkey, answered=False, now_ts=now)
    except Exception:
        pass
    return dict(entry)


def record_question_asked(
    user_id: int,
    question_key: str,
    *,
    question_text: str = "",
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
    ttl_hours: float = DEFAULT_CHECKLIST_TTL_HOURS,
) -> Dict[str, Any]:
    """Record that a checklist question was asked to a user with exact date & time."""
    if not user_id or not question_key:
        return {}
    now = float(now_ts if now_ts is not None else time.time())
    qkey = re.sub(r"[^a-z0-9_]+", "_", str(question_key).strip().lower()).strip("_")[:40]
    if not qkey:
        return {}
    spec = ROUTINE_CHECKLIST_SPECS.get(qkey)
    qtxt = str(question_text or (spec["sample"] if spec else qkey)).strip()[:160]
    ttl_s = max(48.0, min(72.0, float(ttl_hours))) * 3600.0
    with _lock:
        uk = _user_key(bot_id, user_id)
        bucket = _checklist_store.setdefault(uk, {})
        prev = bucket.get(qkey) or {}
        entry = {
            "question_key": qkey,
            "question_text": qtxt,
            "is_dynamic": bool(prev.get("is_dynamic", qkey not in ROUTINE_CHECKLIST_SPECS)),
            "asked": True,
            "asked_at": now,
            "asked_ist": _format_ist_timestamp(now),
            "answered": False,
            "answered_at": 0.0,
            "answer_summary": "",
            "created_at": float(prev.get("created_at") or now),
            "expires_at": now + ttl_s,
        }
        bucket[qkey] = entry
        _evict_if_over_cap()
    return dict(entry)


_INTERROGATIVE_CHECKIN_RE = re.compile(
    r"(?:\?|\b(?:kya|kab|kaise|kiya\s+kya|khaya\s+kya|khayi\s+kya|liya\s+kya|hua\s+kya|"
    r"kar\s+liya\s+kya|did\s+you|have\s+you|had\s+your|tumne|apne|aapne)\b)",
    re.I,
)
_FIRST_PERSON_STATEMENT_RE = re.compile(
    r"\b(?:maine|main\s+ne|mai\s+ne|meri|mera|i\s+had|i\s+have|i\s+already|bheji\s+thi|bheja\s+tha)\b",
    re.I,
)


def detect_and_record_asked_questions(
    user_id: int,
    bot_reply_text: str,
    *,
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
) -> List[str]:
    """Scan a delivered bot reply for interrogative routine checklist questions only (T3-7)."""
    if not user_id or not bot_reply_text:
        return []
    text = str(bot_reply_text).strip()
    if not text:
        return []
    # T3-7: Statements about meals/activities (e.g. 'maine nashta kar liya', 'dinner ki photo bheji thi') must not consume slots.
    if not _INTERROGATIVE_CHECKIN_RE.search(text):
        return []
    if "?" not in text and _FIRST_PERSON_STATEMENT_RE.search(text):
        return []
    matched: List[str] = []
    for qkey, spec in ROUTINE_CHECKLIST_SPECS.items():
        if spec["ask_re"].search(text):
            record_question_asked(user_id, qkey, question_text=text[:140], bot_id=bot_id, now_ts=now_ts)
            matched.append(qkey)
    # Meal sub-types also satisfy generic 'khana' so bot won't ask "breakfast?" then "khana?"
    if any(k in matched for k in ("breakfast", "lunch", "dinner")) and "khana" not in matched:
        record_question_asked(user_id, "khana", question_text=text[:140], bot_id=bot_id, now_ts=now_ts)
        matched.append("khana")
    return matched


def extract_important_memory_facts(user_text: str) -> List[str]:
    """Extract durable user preferences/routine facts from a user's checklist answer."""
    clean = " ".join(str(user_text or "").split()).strip()
    if len(clean) < 6:
        return []
    facts: List[str] = []
    _neg_pref = bool(re.search(r"\b(?:bilkul\s+pasand\s+nahi|pasand\s+nahi|pasand\s+nhi|don'?t\s+like|hate|nafrat|nahi\s+khata|nahi\s+khati)\b", clean, re.I))
    for tag, pattern in _IMPORTANT_PREF_PATTERNS:
        if tag == "food_pref" and _neg_pref:
            continue
        m = pattern.search(clean)
        if m:
            fact = f"{tag}: {clean[:110]}"
            if fact not in facts:
                facts.append(fact)
    return facts[:3]


def transfer_important_facts_to_long_term_memory(
    user_id: int,
    facts: List[str],
    *,
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
) -> int:
    """Persist important extracted user details into long-term cold semantic memory & user graph."""
    if not user_id or not facts:
        return 0
    now = float(now_ts if now_ts is not None else time.time())
    saved_count = 0
    uk = _user_key(bot_id, user_id)
    with _lock:
        seen = _transferred_facts.get(uk, [])
        new_facts = [f for f in facts if f and f not in seen]
    if not new_facts:
        return 0

    persisted_facts = []
    for fact in new_facts:
        try:
            from nexichat.database.cold_store import store_semantic_memory_row
            store_semantic_memory_row(
                user_id=int(user_id),
                scope="dm",
                text=fact,
                concepts="checklist_pref",
                importance=1.2,
                ts=now,
                bot_id=bot_id,
            )
            persisted_facts.append(fact)
            saved_count += 1
        except Exception:
            # Do not mark failed writes as transferred so future turns can retry
            continue
    if persisted_facts:
        with _lock:
            seen = _transferred_facts.setdefault(uk, [])
            for fact in persisted_facts:
                if fact not in seen:
                    seen.append(fact)
            if len(seen) > 40:
                del seen[:-40]
            _evict_if_over_cap()
    return saved_count


def record_question_answer(
    user_id: int,
    user_text: str,
    *,
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
    answer_window_sec: float = 3600.0,
) -> List[Dict[str, Any]]:
    """Mark recently asked checklist question(s) as answered and transfer important details to LTM."""
    if not user_id or not user_text:
        return []
    clean = " ".join(str(user_text).split()).strip()
    if not clean:
        return []
    now = float(now_ts if now_ts is not None else time.time())
    answered_entries: List[Dict[str, Any]] = []
    uk = _user_key(bot_id, user_id)

    with _lock:
        bucket = _checklist_store.get(uk)
        if not bucket:
            return []
        # Find unanswered recently asked questions within answer_window_sec
        candidates = [
            (qkey, entry)
            for qkey, entry in bucket.items()
            if entry.get("asked")
            and not entry.get("answered")
            and (now - float(entry.get("asked_at") or 0.0)) <= answer_window_sec
        ]
        if not candidates:
            return []
        # Sort newest asked first
        candidates.sort(key=lambda item: float(item[1].get("asked_at") or 0.0), reverse=True)
        _pure_counter_question = ("?" in clean) and not bool(_ANSWER_CUES_RE.search(clean))
        has_answer_signal = (bool(_ANSWER_CUES_RE.search(clean)) or len(clean.split()) >= 2) and not _pure_counter_question
        if not has_answer_signal:
            return []
        # Mark the most recently asked question (and paired 'khana' if meal-specific) as answered
        top_key, top_entry = candidates[0]
        top_entry["answered"] = True
        top_entry["answered_at"] = now
        top_entry["answer_summary"] = clean[:140]
        answered_entries.append(dict(top_entry))
        if top_key in ("breakfast", "lunch", "dinner") and "khana" in bucket:
            k_ent = bucket["khana"]
            if k_ent.get("asked") and not k_ent.get("answered"):
                k_ent["answered"] = True
                k_ent["answered_at"] = now
                k_ent["answer_summary"] = clean[:140]
                answered_entries.append(dict(k_ent))

    # Transfer durable user details/preferences into long-term memory
    important_facts = extract_important_memory_facts(clean)
    if important_facts:
        transfer_important_facts_to_long_term_memory(user_id, important_facts, bot_id=bot_id, now_ts=now)

    return answered_entries


def record_unsolicited_user_answer(
    user_id: int,
    user_text: str,
    *,
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
) -> List[str]:
    """Capture direct user answers ('11th', 'Patna', 'Lunch', 'Pharate aur sabji') even before checklist saw an explicit ask."""
    if not user_id or not user_text:
        return []
    clean = " ".join(str(user_text).split()).strip()
    if not clean:
        return []
    now = float(now_ts if now_ts is not None else time.time())
    ttl_s = float(DEFAULT_CHECKLIST_TTL_HOURS) * 3600.0
    uk = _user_key(bot_id, user_id)
    updated: List[str] = []

    with _lock:
        bucket = _checklist_store.setdefault(uk, {})
        for fact_key, pat in _UNSOLICITED_FACT_PATTERNS:
            if pat.search(clean):
                prev = bucket.get(fact_key) or {}
                bucket[fact_key] = {
                    "question_key": fact_key,
                    "question_text": str(prev.get("question_text") or fact_key),
                    "is_dynamic": fact_key not in ROUTINE_CHECKLIST_SPECS,
                    "asked": True,
                    "asked_at": float(prev.get("asked_at") or now),
                    "asked_ist": str(prev.get("asked_ist") or _format_ist_timestamp(now)),
                    "answered": True,
                    "answered_at": now,
                    "answer_summary": clean[:140],
                    "created_at": float(prev.get("created_at") or now),
                    "expires_at": now + ttl_s,
                }
                updated.append(fact_key)
                if fact_key in ("breakfast", "lunch", "dinner"):
                    bucket["khana"] = {
                        "question_key": "khana",
                        "question_text": "khana kha liya?",
                        "is_dynamic": False,
                        "asked": True,
                        "asked_at": now,
                        "asked_ist": _format_ist_timestamp(now),
                        "answered": True,
                        "answered_at": now,
                        "answer_summary": clean[:140],
                        "created_at": now,
                        "expires_at": now + ttl_s,
                    }
        _evict_if_over_cap()
    return updated


def sync_checklist_from_history(
    user_id: int,
    user_context: Optional[List[Dict[str, Any]]],
    current_text: str = "",
    *,
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
) -> None:
    """Hydrate & sync asked/answered checklist slots across recent conversation turns (resilient to restarts)."""
    if not user_id:
        return
    now = float(now_ts if now_ts is not None else time.time())
    if user_context:
        for t in list(user_context)[-14:]:
            if not isinstance(t, dict):
                continue
            txt = str(t.get("text") or "").strip()
            if not txt:
                continue
            t_ts = float(t.get("time") or 0.0) or now
            if (now - t_ts) > 14.0 * 3600.0:
                continue
            role = str(t.get("role") or "user").lower()
            if role != "user":
                detect_and_record_asked_questions(user_id, txt, bot_id=bot_id, now_ts=t_ts)
                low_b = txt.lower()
                if re.search(r"\b(?:kahan\s+se|kaha\s+se|city|shehar)\b", low_b):
                    record_question_asked(user_id, "city_info", question_text="kahan se ho?", bot_id=bot_id, now_ts=t_ts)
                if re.search(r"\b(?:konsi\s+class|kaun\s+si\s+class|kya\s+padh|kya\s+karte\s+ho|study)\b", low_b):
                    record_question_asked(user_id, "study_class", question_text="konsi class/kaam?", bot_id=bot_id, now_ts=t_ts)
            else:
                record_question_answer(user_id, txt, bot_id=bot_id, now_ts=t_ts)
                record_unsolicited_user_answer(user_id, txt, bot_id=bot_id, now_ts=t_ts)
    if current_text:
        record_question_answer(user_id, current_text, bot_id=bot_id, now_ts=now)
        record_unsolicited_user_answer(user_id, current_text, bot_id=bot_id, now_ts=now)


def cleanup_expired_checklist_entries(
    *,
    max_age_hours: float = DEFAULT_CHECKLIST_TTL_HOURS,
    now_ts: Optional[float] = None,
) -> int:
    """Auto-clean temporary checklist items older than 2-3 days (default 72h)."""
    now = float(now_ts if now_ts is not None else time.time())
    cutoff = now - (max(48.0, float(max_age_hours)) * 3600.0)
    removed = 0
    with _lock:
        empty_users: List[Tuple[str, int]] = []
        for uk, bucket in _checklist_store.items():
            stale_keys = [
                qk
                for qk, ent in bucket.items()
                if (float(ent.get("expires_at") or 0.0) > 0.0 and float(ent.get("expires_at") or 0.0) <= now)
                or (max(float(ent.get("asked_at") or 0.0), float(ent.get("created_at") or 0.0)) < cutoff)
            ]
            for qk in stale_keys:
                bucket.pop(qk, None)
                removed += 1
            if not bucket:
                empty_users.append(uk)
        for uk in empty_users:
            _checklist_store.pop(uk, None)
        _evict_if_over_cap()
    return removed


def get_user_checklist_snapshot(
    user_id: int,
    *,
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
) -> Dict[str, Dict[str, Any]]:
    """Return non-expired checklist state for a user."""
    if not user_id:
        return {}
    now = float(now_ts if now_ts is not None else time.time())
    uk = _user_key(bot_id, user_id)
    with _lock:
        bucket = _checklist_store.get(uk) or {}
        return {
            qk: dict(ent)
            for qk, ent in bucket.items()
            if float(ent.get("expires_at") or (now + 1.0)) > now
        }


def should_skip_question(
    user_id: int,
    question_key: str,
    *,
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
) -> bool:
    """Return True if this question was already asked/answered within its cooldown window."""
    if not user_id or not question_key:
        return False
    now = float(now_ts if now_ts is not None else time.time())
    try:
        from nexichat.ai.realism_guard import is_topic_on_cooldown as _rg_is_cd
        if _rg_is_cd(bot_id, user_id, question_key, now_ts=now):
            return True
    except Exception:
        pass
    uk = _user_key(bot_id, user_id)
    with _lock:
        bucket = _checklist_store.get(uk) or {}
        ent = bucket.get(question_key)
        if not ent:
            return False
        if float(ent.get("expires_at") or 0.0) <= now:
            return False
        asked_at = float(ent.get("asked_at") or 0.0)
        if not ent.get("asked") or asked_at <= 0.0:
            return False
        spec = ROUTINE_CHECKLIST_SPECS.get(question_key)
        cooldown_s = float(spec["cooldown_h"] if spec else 24.0) * 3600.0
        if ent.get("answered"):
            return (now - asked_at) < max(cooldown_s, 18.0 * 3600.0)
        return (now - asked_at) < cooldown_s


def get_next_smart_question(
    user_id: int,
    *,
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
    conversation_context: str = "",
) -> Optional[Dict[str, str]]:
    """Select the next most relevant unanswered question based on IST time & context."""
    if not user_id:
        return None
    now = float(now_ts if now_ts is not None else time.time())
    ist_hour = datetime.fromtimestamp(now, tz=_IST_TZ).hour
    low_ctx = str(conversation_context or "").lower()

    # 1. Prioritize any pending unasked dynamic contextual question
    uk = _user_key(bot_id, user_id)
    with _lock:
        bucket = _checklist_store.get(uk) or {}
        for qk, ent in bucket.items():
            if ent.get("is_dynamic") and not ent.get("asked") and float(ent.get("expires_at") or 0.0) > now:
                return {"question_key": qk, "suggestion": str(ent.get("question_text") or qk)}

    # 2. Pick IST time-window appropriate routine question that hasn't been asked/answered
    ordered_keys = ["breakfast", "lunch", "dinner", "day_check", "activity", "busy_check", "khana"]
    for qk in ordered_keys:
        spec = ROUTINE_CHECKLIST_SPECS[qk]
        start_h, end_h = spec["ist_hours"]
        if not (start_h <= ist_hour <= end_h):
            continue
        if should_skip_question(user_id, qk, bot_id=bot_id, now_ts=now):
            continue
        # Avoid asking generic khana if a specific meal was already asked/answered
        if qk == "khana" and any(
            should_skip_question(user_id, mk, bot_id=bot_id, now_ts=now)
            for mk in ("breakfast", "lunch", "dinner")
        ):
            continue
        # Skip busy_check if user already said they are free/busy in current context
        if qk == "busy_check" and ("busy" in low_ctx or "free hu" in low_ctx or "free hoon" in low_ctx):
            continue
        return {"question_key": qk, "suggestion": str(spec["sample"])}
    return None


def build_checklist_prompt_hint(
    user_id: int,
    *,
    bot_id: Any = "main",
    now_ts: Optional[float] = None,
    conversation_context: str = "",
) -> str:
    """Build a compact prompt hint so the AI never repeats asked/answered routine questions."""
    if not user_id:
        return ""
    now = float(now_ts if now_ts is not None else time.time())
    snap = get_user_checklist_snapshot(user_id, bot_id=bot_id, now_ts=now)
    avoid_parts: List[str] = []
    for qk, ent in snap.items():
        if not ent.get("asked"):
            continue
        if not should_skip_question(user_id, qk, bot_id=bot_id, now_ts=now):
            continue
        if ent.get("answered") and ent.get("answer_summary"):
            avoid_parts.append(f"{qk} (answered: {ent['answer_summary'][:45]})")
        else:
            avoid_parts.append(f"{qk} (asked {ent.get('asked_ist', '')})")

    nxt = get_next_smart_question(user_id, bot_id=bot_id, now_ts=now, conversation_context=conversation_context)
    parts: List[str] = []
    if avoid_parts:
        parts.append("DO NOT repeat these already-asked/answered questions: " + "; ".join(avoid_parts[:5]))
    if nxt:
        parts.append(f"If natural to ask a casual check-in, prefer: '{nxt['suggestion']}'")
    if not parts:
        return ""
    return "[Smart Question Checklist: " + " | ".join(parts) + "]"


def clear_user_checklist(user_id: int, *, bot_id: Any = "main") -> None:
    """Clear a user's temporary checklist (used for /forget or isolated testing)."""
    with _lock:
        uk = _user_key(bot_id, user_id)
        _checklist_store.pop(uk, None)
        _transferred_facts.pop(uk, None)


def get_checklist_stats() -> Dict[str, int]:
    """Return lightweight telemetry counts for health reports."""
    with _lock:
        total_entries = sum(len(b) for b in _checklist_store.values())
        return {
            "tracked_users": len(_checklist_store),
            "active_checklist_items": total_entries,
        }
