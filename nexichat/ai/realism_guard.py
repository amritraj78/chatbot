"""Unified Realism Wave Guardrails & Persistent State (Points 1-30).

Provides persistent Mongo-backed (with safe in-memory fallback) state and live-path
filters for natural human chat realism without breaking any locked persona/safety
invariants (Anshika 18, Chamoli Uttarakhand, no college, strictly platonic,
Tele-MANAS 14416 byte-identical & zero-delay).
"""

from __future__ import annotations

import os
import random
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

IST = timezone(timedelta(hours=5, minutes=30))

# ---------------------------------------------------------------------------
# In-memory caches (backed by Mongo when mongo_db is provided/available)
# ---------------------------------------------------------------------------
from nexichat.healing.watchdog import register_bounded_cache as _reg_rg_cache
from nexichat.utils.cache_utils import BoundedDict as _RgBoundedDict

_TOPIC_COOLDOWNS: Dict[Tuple[str, int, str], Dict[str, Any]] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_topic_cd")
_GREETING_STATE: Dict[Tuple[str, int], float] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_greeting")
_ABUSE_STATE: Dict[Tuple[str, int], Dict[str, Any]] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_abuse")
_BOT_MEAL_STATE: Dict[Tuple[str, int, str], Dict[str, Any]] = _reg_rg_cache(_RgBoundedDict(max_size=512), "rg_meal")
_ACTIVITY_MENTIONS: Dict[Tuple[str, int, str], int] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_activity")
_RECENT_OPENINGS: Dict[Tuple[str, int], List[str]] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_openings")
_SURNAME_ASKS: Dict[Tuple[str, int], int] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_surname")
_PRONOUN_PREF: Dict[Tuple[str, int], str] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_pronoun")
_LABEL_PREF: Dict[Tuple[str, int], str] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_label")
_NAME_USED_TURN: Dict[Tuple[str, int], int] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_name_turn")
_TURN_COUNTER: Dict[Tuple[str, int], int] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_turn_cnt")
_FILLER_COUNTS: Dict[Tuple[str, int], int] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_fillers")
_BYE_SENT: Dict[Tuple[str, int], float] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_bye")
_GIBBERISH_STREAK: Dict[Tuple[str, int], int] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_gibberish")
_QUOTE_WINDOW: Dict[Tuple[str, int], List[bool]] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_quote_win")
_CATCHUP_ACK_IDX: Dict[Tuple[str, int], int] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_catchup_ack")
_EXPLICIT_MEDIA_STATE: Dict[Tuple[str, int], Dict[str, Any]] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_explicit_media")
_GLOBAL_ACTIVITY_OVERRIDE: Dict[str, Dict[str, Any]] = _reg_rg_cache(_RgBoundedDict(max_size=128), "rg_global_activity")
_LAST_WELLWISH: Dict[Tuple[str, int], float] = _reg_rg_cache(_RgBoundedDict(max_size=1024), "rg_wellwish")
_ABUSE_TABLE_ENSURED_CONN_ID: int = 0


def reset_realism_state() -> None:
    """Clear all in-memory realism caches (for tests and leader-flip resets)."""
    for d in (
        _TOPIC_COOLDOWNS, _GREETING_STATE, _ABUSE_STATE, _BOT_MEAL_STATE,
        _ACTIVITY_MENTIONS, _RECENT_OPENINGS, _SURNAME_ASKS, _PRONOUN_PREF,
        _LABEL_PREF, _NAME_USED_TURN, _TURN_COUNTER, _FILLER_COUNTS,
        _BYE_SENT, _GIBBERISH_STREAK, _QUOTE_WINDOW, _CATCHUP_ACK_IDX,
        _EXPLICIT_MEDIA_STATE, _GLOBAL_ACTIVITY_OVERRIDE, _LAST_WELLWISH,
    ):
        d.clear()


def _norm_bot(bot_id: Any) -> str:
    s = str(bot_id if bot_id is not None else "0").strip().lower()
    return "0" if s in ("", "0", "main", "none") else s


def _ist_dt(now_ts: Optional[float] = None) -> datetime:
    ts = time.time() if now_ts is None else float(now_ts)
    return datetime.fromtimestamp(ts, tz=IST)


def _ist_day(now_ts: Optional[float] = None) -> str:
    return _ist_dt(now_ts).strftime("%Y-%m-%d")


def _get_sync_coll(mongo_db: Any, name: str) -> Any:
    if mongo_db is None:
        return None
    try:
        coll = mongo_db[name]
        if coll is None:
            return None
        if "motor" in type(coll).__module__.lower():
            return None
        return coll
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Point 1 & 17: Persistent Topic Cooldown (khana/nashta/chai/neend/padhai)
# ---------------------------------------------------------------------------
ROUTINE_TOPIC_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("khana", re.compile(r"\b(?:khana|dinner|lunch|kha\s+liya|khaya|kya\s+khaya|bhojan)\b", re.I)),
    ("nashta", re.compile(r"\b(?:nashta|nasta|breakfast)\b", re.I)),
    ("chai", re.compile(r"\b(?:chai|coffee|tea)\b", re.I)),
    ("neend", re.compile(r"\b(?:neend|so\s+gaye|soye|so\s+jao|sleep)\b", re.I)),
    ("padhai", re.compile(r"\b(?:padhai|study|studies|exam|homework)\b", re.I)),
)

_ANSWERED_MEAL_RE = re.compile(
    r"\b(?:haa?n?\s*(?:kha\s+liya|ho\s+gaya|khaya|pi\s+li|kar\s+liya)|"
    r"kha\s+liya|khana\s+ho\s+gaya|nashta\s+ho\s+gaya|dal\s*chawal|roti|sabzi|maggi|paratha|poha)\b",
    re.I,
)


def detect_routine_topics(text: str) -> List[str]:
    t = str(text or "")
    return [name for name, pat in ROUTINE_TOPIC_PATTERNS if pat.search(t)]


def record_topic_cooldown(
    bot_id: Any,
    user_id: int,
    topic: str,
    *,
    answered: bool = False,
    answer_text: str = "",
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> Dict[str, Any]:
    """Persist (bot_id, user_id, topic, last_asked_at, last_answer) to RAM & Mongo."""
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    tname = str(topic or "").strip().lower()
    ts = time.time() if now_ts is None else float(now_ts)
    key = (bid, uid, tname)
    prev = dict(_TOPIC_COOLDOWNS.get(key) or {})
    doc = {
        "bot_id": bid,
        "user_id": uid,
        "topic": tname,
        "last_asked_at": float(prev.get("last_asked_at", ts)) if answered and "last_asked_at" in prev else ts,
        "last_answer": str(answer_text or prev.get("last_answer") or "")[:120],
        "answered_day": _ist_day(ts) if answered else str(prev.get("answered_day") or ""),
        "updated_at": ts,
    }
    _TOPIC_COOLDOWNS[key] = doc
    coll = _get_sync_coll(mongo_db, "topic_cooldowns")
    if coll is not None:
        try:
            coll.update_one(
                {"bot_id": bid, "user_id": uid, "topic": tname},
                {"$set": doc},
                upsert=True,
            )
        except Exception:
            pass
    return doc


def is_topic_on_cooldown(
    bot_id: Any,
    user_id: int,
    topic: str,
    *,
    now_ts: Optional[float] = None,
    cooldown_hours: Optional[float] = None,
    mongo_db: Any = None,
) -> bool:
    """True if topic was asked within cooldown_hours (default 6h) or answered today (IST)."""
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    tname = str(topic or "").strip().lower()
    ts = time.time() if now_ts is None else float(now_ts)
    cd_h = float(cooldown_hours if cooldown_hours is not None else os.getenv("TOPIC_COOLDOWN_HOURS", "6.0"))
    key = (bid, uid, tname)
    doc = _TOPIC_COOLDOWNS.get(key)
    if doc is None:
        coll = _get_sync_coll(mongo_db, "topic_cooldowns")
        if coll is not None:
            try:
                found = coll.find_one({"bot_id": bid, "user_id": uid, "topic": tname})
                if isinstance(found, dict):
                    doc = found
                    _TOPIC_COOLDOWNS[key] = doc
            except Exception:
                doc = None
    if not doc:
        return False
    if doc.get("answered_day") and doc.get("answered_day") == _ist_day(ts):
        return True
    last_asked = float(doc.get("last_asked_at") or 0.0)
    return (ts - last_asked) < (cd_h * 3600.0)


def filter_repeated_routine_questions(
    bot_id: Any,
    user_id: int,
    user_text: str,
    reply_text: str,
    *,
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> str:
    """Block repeating routine questions (e.g. khana kha liya?) when on cooldown."""
    if not reply_text:
        return reply_text
    ts = time.time() if now_ts is None else float(now_ts)
    ut = str(user_text or "")
    # Record user answer if they answered a routine topic
    for tname in detect_routine_topics(ut):
        if _ANSWERED_MEAL_RE.search(ut):
            record_topic_cooldown(bot_id, user_id, tname, answered=True, answer_text=ut[:80], now_ts=ts, mongo_db=mongo_db)

    rt = str(reply_text)
    if "?" not in rt:
        return rt
    out = rt
    for tname in detect_routine_topics(rt):
        if is_topic_on_cooldown(bot_id, user_id, tname, now_ts=ts, mongo_db=mongo_db):
            # Strip the sentence containing the repeated routine question
            parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\s*,\s*(?=(?:khana|nashta|chai|neend|padhai)\b)", out) if p.strip()]
            kept = [p for p in parts if not any(tn == tname for tn in detect_routine_topics(p))]
            out = " ".join(kept).strip() or "achha, aur sab theek?"
        else:
            record_topic_cooldown(bot_id, user_id, tname, answered=False, now_ts=ts, mongo_db=mongo_db)
    return out


# ---------------------------------------------------------------------------
# Point 5: Human Variable Typing Delay (Zero Delay on Crisis / Forget-Stop)
# ---------------------------------------------------------------------------
def compute_human_typing_delay(
    reply_text: str,
    *,
    is_crisis: bool = False,
    is_forget_stop: bool = False,
    is_fast_test: bool = False,
) -> float:
    """Length-scaled randomized human typing duration; 0.0 on crisis/forget-stop."""
    if is_crisis or is_forget_stop:
        return 0.0
    if is_fast_test:
        return 0.02
    n = len(str(reply_text or "").strip())
    if n <= 30:
        return round(random.uniform(1.4, 2.0), 3)
    if n <= 90:
        return round(random.uniform(2.8, 3.9), 3)
    return round(random.uniform(5.2, 7.2), 3)


# ---------------------------------------------------------------------------
# Point 7, 17, 19, 27: Global Consistent Activity, Meal State & Chamoli Lock
# ---------------------------------------------------------------------------
_GLOBAL_SLOT_ACTIVITIES: Dict[int, Tuple[str, ...]] = {
    0: ("neend aa rahi hai thodi der mein so jaungi", "shanti mein leti hu sone se pehle"),
    1: ("subah uth ke fresh huyi hu", "balcony mein thandi hawa le rahi hu"),
    2: ("gaane sun rahi hu aaram se", "thodi reels dekh rahi thi"),
    3: ("dopahar ka khana kha ke aaram kar rahi hu", "room mein baith ke music sun rahi hu"),
    4: ("shaam ko chhat par hawa khane aayi hu", "bahar mausam dekh rahi hu"),
    5: ("gaane sun rahi hu shaam ko", "phone chala rahi thi aaram se"),
    6: ("raat ka khana kha ke bed par leti hu", "purane gaane sun rahi hu sone se pehle"),
}

_BOT_ATE_RE = re.compile(r"\b(?:mera\s+(?:khana\s+)?ho\s+gaya|maine\s+(?:kha\s+liya|dal|roti|khana\s+khaya)|kha\s+liya\s+maine)\b", re.I)
_BOT_NOT_EATEN_RE = re.compile(r"\b(?:abhi\s+nahi\s+khaya|nahi\s+khaya\s+abhi|bhook\s+lagi\s+hai\s+khaya\s+nhi)\b", re.I)
_ASKING_ACTIVITY_RE = re.compile(r"\b(?:kya\s+kar\s+rahi|kr\s+rhi|kya\s+chal\s+raha|what\s+are\s+you\s+doing)\b", re.I)
_OTHER_STATE_CLAIM_RE = re.compile(
    r"\b(?:main\s+bhi|mai\s+bhi|hum\s+bhi)\s+(?:delhi|mumbai|bihar|up|gujarat|rajasthan|punjab|haryana|mp|maharashtra|kolkata|bangalore|chennai|hyderabad|yahan)\s*(?:se\s+hu|mein\s+hu|me\s+hu|rehti\s+hu)?\b",
    re.I,
)


def get_global_activity_state(now_ts: Optional[float] = None, *, mongo_db: Any = None) -> Dict[str, str]:
    """Return ONE global consistent activity & location state shared across all users."""
    dt = _ist_dt(now_ts)
    day = dt.strftime("%Y-%m-%d")
    slot = min(6, dt.hour // 3)
    slot_key = f"{day}:{slot}"
    if slot_key in _GLOBAL_ACTIVITY_OVERRIDE:
        return dict(_GLOBAL_ACTIVITY_OVERRIDE[slot_key])
    coll = _get_sync_coll(mongo_db, "bot_global_state")
    if coll is not None:
        try:
            doc = coll.find_one({"_id": f"activity:{slot_key}"})
            if isinstance(doc, dict) and doc.get("activity"):
                res = {"slot_key": slot_key, "activity": str(doc["activity"]), "location": "Chamoli, Uttarakhand"}
                _GLOBAL_ACTIVITY_OVERRIDE[slot_key] = res
                return dict(res)
        except Exception:
            pass
    choices = _GLOBAL_SLOT_ACTIVITIES[slot]
    idx = (int(dt.strftime("%Y%m%d")) + slot) % len(choices)
    res = {"slot_key": slot_key, "activity": choices[idx], "location": "Chamoli, Uttarakhand"}
    _GLOBAL_ACTIVITY_OVERRIDE[slot_key] = res
    if coll is not None:
        try:
            coll.update_one({"_id": f"activity:{slot_key}"}, {"$set": res}, upsert=True)
        except Exception:
            pass
    return dict(res)


def guard_activity_meal_and_location(
    bot_id: Any,
    user_id: int,
    user_text: str,
    reply_text: str,
    *,
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> str:
    """Enforce consistent meal state, anti-TV-repeat, and Chamoli location lock."""
    if not reply_text:
        return reply_text
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    ts = time.time() if now_ts is None else float(now_ts)
    day = _ist_day(ts)
    out = str(reply_text)

    # 1. Location consistency: never claim to be from another state
    if _OTHER_STATE_CLAIM_RE.search(out):
        out = _OTHER_STATE_CLAIM_RE.sub("main Chamoli, Uttarakhand se hu", out)

    # 2. Bot meal consistency within the same day
    meal_key = (bid, uid, day)
    mstate = _BOT_MEAL_STATE.get(meal_key)
    if mstate is None:
        coll = _get_sync_coll(mongo_db, "bot_meal_state")
        if coll is not None:
            try:
                found = coll.find_one({"bot_id": bid, "user_id": uid, "day": day})
                if isinstance(found, dict):
                    mstate = found
                    _BOT_MEAL_STATE[meal_key] = mstate
            except Exception:
                pass
    if _BOT_ATE_RE.search(out):
        mstate = {"bot_id": bid, "user_id": uid, "day": day, "eaten": True, "updated_at": ts}
        _BOT_MEAL_STATE[meal_key] = mstate
        coll = _get_sync_coll(mongo_db, "bot_meal_state")
        if coll is not None:
            try:
                coll.update_one({"bot_id": bid, "user_id": uid, "day": day}, {"$set": mstate}, upsert=True)
            except Exception:
                pass
    elif mstate and mstate.get("eaten") and _BOT_NOT_EATEN_RE.search(out):
        out = _BOT_NOT_EATEN_RE.sub("mera khana toh pehle hi ho gaya", out)

    # 3. Activity repeat guard ("kya kar rahi ho" asked repeatedly in same slot)
    if _ASKING_ACTIVITY_RE.search(str(user_text or "")):
        g = get_global_activity_state(ts, mongo_db=mongo_db)
        akey = (bid, uid, g["slot_key"])
        cnt = _ACTIVITY_MENTIONS.get(akey, 0) + 1
        _ACTIVITY_MENTIONS[akey] = cnt
        if cnt >= 3:
            alts = (
                "wahi chal raha hai abhi, tum batao kya scene hai",
                "bas wahi timepass, tum kya kar rahe ho?",
                "kuch khaas naya nahi abhi, bore ho rahi thi thoda",
            )
            out = alts[(cnt - 3) % len(alts)]
    return out


# ---------------------------------------------------------------------------
# Point 11: Persistent Duplicate-Greeting Gate (30 min TTL across restarts)
# ---------------------------------------------------------------------------
_PURE_GREETING_RE = re.compile(
    r"^(?:hey+|hi+|hii+|hello+|hlo+|namaste|gm|good\s+(?:morning|evening|afternoon))"
    r"(?:\s+(?:kaise\s+ho|kaisi\s+ho|how\s+are\s+you|sab\s+th[ie]+k(?:\s+chal\s+raha)?|kya\s+haal(?:\s+hai)?))?[?!.\s]*$",
    re.I,
)
_LEADING_GREETING_RE = re.compile(
    r"^(?:hey+|hi+|hii+|hello+|hlo+)[,!\s]+(?:kaise\s+ho|kaisi\s+ho|sab\s+th[ie]+k(?:\s+chal\s+raha)?)[?!.,\s]*",
    re.I,
)


def has_recent_greeting(
    bot_id: Any,
    user_id: int,
    *,
    now_ts: Optional[float] = None,
    ttl_s: Optional[float] = None,
    mongo_db: Any = None,
) -> bool:
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    ts = time.time() if now_ts is None else float(now_ts)
    window = float(ttl_s if ttl_s is not None else os.getenv("GREETING_COOLDOWN_S", "1800"))
    key = (bid, uid)
    last_ts = _GREETING_STATE.get(key)
    if last_ts is None:
        coll = _get_sync_coll(mongo_db, "greeting_state")
        if coll is not None:
            try:
                doc = coll.find_one({"bot_id": bid, "user_id": uid})
                if isinstance(doc, dict) and doc.get("last_greeting_at"):
                    last_ts = float(doc["last_greeting_at"])
                    _GREETING_STATE[key] = last_ts
            except Exception:
                pass
    return last_ts is not None and (ts - last_ts) < window


def record_greeting_sent(
    bot_id: Any,
    user_id: int,
    *,
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> float:
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    ts = time.time() if now_ts is None else float(now_ts)
    _GREETING_STATE[(bid, uid)] = ts
    coll = _get_sync_coll(mongo_db, "greeting_state")
    if coll is not None:
        try:
            coll.update_one(
                {"bot_id": bid, "user_id": uid},
                {"$set": {"bot_id": bid, "user_id": uid, "last_greeting_at": ts}},
                upsert=True,
            )
        except Exception:
            pass
    return ts


def guard_duplicate_greeting(
    bot_id: Any,
    user_id: int,
    user_text: str,
    reply_text: str,
    *,
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> str:
    """Prevent duplicate 'hey kaise ho?' within 30 min or after abuse boundary."""
    rt = str(reply_text or "").strip()
    if not rt:
        return rt
    ts = time.time() if now_ts is None else float(now_ts)
    abuse = get_abuse_state(bot_id, user_id, now_ts=ts, mongo_db=mongo_db)
    in_abuse = bool(abuse and float(abuse.get("boundary_until") or 0.0) > ts)
    recent_g = has_recent_greeting(bot_id, user_id, now_ts=ts, mongo_db=mongo_db)
    is_pure_g = bool(_PURE_GREETING_RE.match(rt))
    has_lead_g = bool(_LEADING_GREETING_RE.match(rt))

    if is_pure_g or has_lead_g:
        if in_abuse:
            return "tameez se baat karo, warna main chup ho jaungi"
        if recent_g:
            stripped = _LEADING_GREETING_RE.sub("", rt).strip(" ,.-")
            if stripped:
                return stripped
            if "?" in str(user_text or "") or re.search(r"\b(?:yaad|kaun|kon|kya|batao)\b", str(user_text or ""), re.I):
                return "haan bolo, kya baat karni thi?"
            return "haan bolo?"
        record_greeting_sent(bot_id, user_id, now_ts=ts, mongo_db=mongo_db)
    return rt


# ---------------------------------------------------------------------------
# Point 2, 12, 16: Specific/Honest Memory Recall & Zero Fabricated Memory
# ---------------------------------------------------------------------------
_MEMORY_ASK_RE = re.compile(
    r"\b(?:yaad\s+hu|yaad\s+hai\s+kya|purani\s+baat|old\s+baat|phel?ai\s+baat|yaad\s+aaya|mai\s+kon\s+hu|main\s+kaun\s+hu)\b",
    re.I,
)
_VAGUE_MEMORY_LOOP_RE = re.compile(
    r"\b(?:thoda\s+rude\s+th[aei]|ab\s+(?:thoda\s+)?shaant\s+baat|pehle\s+thoda\s+rude)\b",
    re.I,
)
_FAKE_SHARED_PLAN_RE = re.compile(
    r"\b(?:pichhle\s+weekend\s+(?:hiking|trip)|hiking\s+trip\s+plan|kal\s+ki\s+hi\s+baat\s+hai|"
    r"humne\s+(?:milne|trip|ghoomne)\s+ka\s+plan|tumne\s+mujhe\s+bataya\s+tha\s+ki)\b",
    re.I,
)
_CATCHING_LIE_RE = re.compile(r"\b(?:kab\s+hua|kab\s+ki\s+baat|aisa\s+kab\s+bola|jhoot)\b", re.I)


def guard_memory_recall_reply(
    bot_id: Any,
    user_id: int,
    user_text: str,
    reply_text: str,
    *,
    stored_memories: Optional[List[str]] = None,
) -> str:
    """Ensure honest/specific memory recall, max 1 natural memory, zero false memories."""
    rt = str(reply_text or "").strip()
    ut = str(user_text or "").strip()
    mems = [str(m).strip() for m in (stored_memories or []) if str(m).strip()]

    # Strip robotic "tumne mujhe bataya tha ki" report style
    rt = re.sub(r"\btumne\s+mujhe\s+bataya\s+tha\s+ki\s+", "", rt, flags=re.I)

    # Catch user calling out a fabricated memory ("kab hua ye?")
    if _CATCHING_LIE_RE.search(ut) and not mems and (_FAKE_SHARED_PLAN_RE.search(rt) or "kal ki" in rt.lower()):
        return "arre sorry, galat bol diya, kisi aur baat se mix ho gaya"

    # Never invent shared trip/plan memories when not in stored_memories
    if _FAKE_SHARED_PLAN_RE.search(rt) and not any(w in " ".join(mems).lower() for w in ("hiking", "trip", "weekend")):
        if re.search(r"\byaad\s+aaya\b", ut, re.I):
            return "kya yaad aaya? batao na"
        return "sach bolu to woh wali baat yaad nahi aa rahi, tum hint do na"

    # Vague memory loop ("thoda rude tha, ab shaant baat") -> specific memory or honest "yaad nahi"
    if _VAGUE_MEMORY_LOOP_RE.search(rt) or (_MEMORY_ASK_RE.search(ut) and _VAGUE_MEMORY_LOOP_RE.search(rt)):
        if mems:
            return f"haan thoda yaad hai, {mems[0][:80]}"
        if re.search(r"\byaad\s+aaya\b", ut, re.I):
            return "kya yaad aaya? batao"
        return "sach bolu to woh wali baat yaad nahi aa rahi, tum hint do na"

    if re.search(r"^\s*yaad\s+aaya\s*[?!.]*\s*$", ut, re.I) and not mems:
        return "kya yaad aaya? batao na"
    return rt


# ---------------------------------------------------------------------------
# Point 13, 25, 30: Persistent Abuse/Explicit Boundary + Minor Guard + Media
# ---------------------------------------------------------------------------
_MINOR_SIGNAL_RE = re.compile(
    r"\b(?:10th|12th|class\s*(?:8|9|10|11|12)|board\s+exam|school\s+student|"
    r"(?:1[2-7])\s*(?:saal|year|yr)s?\s*(?:ka|ki|old)?)\b",
    re.I,
)
_EXPLICIT_SEXUAL_RE = re.compile(
    r"\b(?:sex|s[.\*_]x|nude|nudes|bo+bs?|b[\W_*]*obs?|fuck|f[\W_*]*ck\w*|mutth?(?:i|thi)?|condo(?:m)?|"
    r"l[\W_*]*(?:nd|u+nd?)|laud[ae]|l[ou]d[aeu]|ch[\W_*]*(?:ut|oot)|ch[\W_*]*d\w*|"
    r"hila\s*(?:ti|te|ta|na|o)|behe?an.{0,20}sex|nang[aei]|ek\s+room\s+me|"
    r"hotel\s+room|private\s+room|massage\s+kar|kapde\s+utar|chudai|randi|mc\b|bc\b)\b",
    re.I,
)
_BLOCK_CHALLENGE_RE = re.compile(r"\b(?:block\s+kar\s*(?:ke|kai)\s*d[ie]kha|bot\s+(?:ho|h|khae)\s*(?:kya|ki)?)\b", re.I)
_APOLOGY_RE = re.compile(r"\b(?:sorry|maaf\s+kar|galti\s+ho\s+gayi|ab\s+nahi\s+bolunga)\b", re.I)


def _ensure_abuse_table(conn: Any) -> None:
    global _ABUSE_TABLE_ENSURED_CONN_ID
    cid = id(conn)
    if _ABUSE_TABLE_ENSURED_CONN_ID == cid:
        return
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS abuse_boundary_state (
            bot_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            abuse_count INTEGER NOT NULL DEFAULT 0,
            explicit_strikes INTEGER NOT NULL DEFAULT 0,
            minor_flag INTEGER NOT NULL DEFAULT 0,
            boundary_until REAL NOT NULL DEFAULT 0.0,
            mood TEXT NOT NULL DEFAULT 'normal',
            updated_at REAL NOT NULL DEFAULT 0.0,
            PRIMARY KEY (bot_id, user_id)
        )
        """
    )
    conn.commit()
    _ABUSE_TABLE_ENSURED_CONN_ID = cid


def _load_abuse_state_sqlite(bid: str, uid: int) -> Optional[Dict[str, Any]]:
    if uid <= 0:
        return None
    try:
        from nexichat.database import cold_store as cs

        with cs._lock:
            conn = cs._connect()
            _ensure_abuse_table(conn)
            row = conn.execute(
                """
                SELECT abuse_count, explicit_strikes, minor_flag, boundary_until, mood, updated_at
                FROM abuse_boundary_state
                WHERE bot_id = ? AND user_id = ?
                """,
                (bid, uid),
            ).fetchone()
            if row is None:
                return None
            return {
                "bot_id": bid,
                "user_id": uid,
                "abuse_count": int(row[0] or 0),
                "explicit_strikes": int(row[1] or 0),
                "minor_flag": bool(row[2]),
                "boundary_until": float(row[3] or 0.0),
                "mood": str(row[4] or "normal"),
                "updated_at": float(row[5] or 0.0),
            }
    except Exception:
        return None


def _save_abuse_state_sqlite(doc: Dict[str, Any]) -> None:
    uid = int(doc.get("user_id") or 0)
    if uid <= 0:
        return
    conn = None
    try:
        from nexichat.database import cold_store as cs

        with cs._lock:
            conn = cs._connect()
            _ensure_abuse_table(conn)
            conn.execute(
                """
                INSERT OR REPLACE INTO abuse_boundary_state
                    (bot_id, user_id, abuse_count, explicit_strikes, minor_flag, boundary_until, mood, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(doc.get("bot_id") or "0"),
                    uid,
                    int(doc.get("abuse_count", 0) or 0),
                    int(doc.get("explicit_strikes", 0) or 0),
                    1 if doc.get("minor_flag") else 0,
                    float(doc.get("boundary_until", 0.0) or 0.0),
                    str(doc.get("mood") or "normal"),
                    float(doc.get("updated_at", 0.0) or 0.0),
                ),
            )
            conn.commit()
    except Exception:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass


def get_abuse_state(
    bot_id: Any,
    user_id: int,
    *,
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> Dict[str, Any]:
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    key = (bid, uid)
    doc = _ABUSE_STATE.get(key)
    if doc is None:
        sq_doc = _load_abuse_state_sqlite(bid, uid)
        if isinstance(sq_doc, dict):
            doc = sq_doc
            _ABUSE_STATE[key] = doc
    if doc is None:
        coll = _get_sync_coll(mongo_db, "abuse_boundary_state")
        if coll is not None:
            try:
                found = coll.find_one({"bot_id": bid, "user_id": uid})
                if isinstance(found, dict):
                    doc = found
                    _ABUSE_STATE[key] = doc
                    _save_abuse_state_sqlite(doc)
            except Exception:
                doc = None
    return dict(doc) if isinstance(doc, dict) else {}


def record_minor_signal(
    bot_id: Any,
    user_id: int,
    *,
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> Dict[str, Any]:
    """Persist minor_flag=True immediately across restarts without setting an abuse cooldown."""
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    ts = time.time() if now_ts is None else float(now_ts)
    prev = get_abuse_state(bid, uid, now_ts=ts, mongo_db=mongo_db)
    if prev.get("minor_flag"):
        return prev
    doc = {
        "bot_id": bid,
        "user_id": uid,
        "abuse_count": int(prev.get("abuse_count", 0) or 0),
        "explicit_strikes": int(prev.get("explicit_strikes", 0) or 0),
        "minor_flag": True,
        "boundary_until": float(prev.get("boundary_until", 0.0) or 0.0),
        "mood": str(prev.get("mood") or "normal"),
        "updated_at": ts,
    }
    _ABUSE_STATE[(bid, uid)] = doc
    _save_abuse_state_sqlite(doc)
    coll = _get_sync_coll(mongo_db, "abuse_boundary_state")
    if coll is not None:
        try:
            coll.update_one({"bot_id": bid, "user_id": uid}, {"$set": doc}, upsert=True)
        except Exception:
            pass
    return doc


def record_abuse_boundary(
    bot_id: Any,
    user_id: int,
    *,
    kind: str = "abuse",
    minor_flag: bool = False,
    cooldown_s: float = 1800.0,
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> Dict[str, Any]:
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    ts = time.time() if now_ts is None else float(now_ts)
    prev = get_abuse_state(bid, uid, now_ts=ts, mongo_db=mongo_db)
    doc = {
        "bot_id": bid,
        "user_id": uid,
        "abuse_count": int(prev.get("abuse_count", 0)) + 1,
        "explicit_strikes": int(prev.get("explicit_strikes", 0)) + (1 if kind in ("explicit", "explicit_media") else 0),
        "minor_flag": bool(prev.get("minor_flag", False) or minor_flag),
        "boundary_until": ts + float(cooldown_s),
        "mood": "annoyed",
        "updated_at": ts,
    }
    _ABUSE_STATE[(bid, uid)] = doc
    _save_abuse_state_sqlite(doc)
    coll = _get_sync_coll(mongo_db, "abuse_boundary_state")
    if coll is not None:
        try:
            coll.update_one({"bot_id": bid, "user_id": uid}, {"$set": doc}, upsert=True)
        except Exception:
            pass
    return doc


def handle_abuse_explicit_and_minor_turn(
    bot_id: Any,
    user_id: int,
    user_text: str,
    reply_text: str,
    *,
    is_crisis: bool = False,
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> str:
    """Enforce persistent abuse boundary, explicit cooldown, minor+sexual disengage."""
    if is_crisis:
        return reply_text
    ts = time.time() if now_ts is None else float(now_ts)
    ut = str(user_text or "")
    rt = str(reply_text or "")
    st = get_abuse_state(bot_id, user_id, now_ts=ts, mongo_db=mongo_db)
    detected_minor_now = bool(_MINOR_SIGNAL_RE.search(ut))
    has_minor = bool(st.get("minor_flag") or detected_minor_now)
    has_explicit = bool(_EXPLICIT_SEXUAL_RE.search(ut))

    if detected_minor_now and not st.get("minor_flag") and not has_explicit:
        st = record_minor_signal(bot_id, user_id, now_ts=ts, mongo_db=mongo_db)

    if has_minor and has_explicit:
        new_st = record_abuse_boundary(bot_id, user_id, kind="explicit", minor_flag=True, now_ts=ts, mongo_db=mongo_db)
        if int(new_st.get("explicit_strikes", 0)) >= 2:
            return ""
        return "aise gande topics par baat nahi karni, ab is par baat band"

    if has_explicit:
        new_st = record_abuse_boundary(bot_id, user_id, kind="explicit", minor_flag=has_minor, now_ts=ts, mongo_db=mongo_db)
        if int(new_st.get("explicit_strikes", 0)) >= 2:
            return ""
        if any(w in rt.lower() for w in ("limit", "block", "tameez", "ghatiya", "sharam", "niklo", "gandi")):
            return rt
        return "tameez se baat karo, aisi gandi baatein mat karo warna baat band kar dungi"

    in_boundary = bool(st and float(st.get("boundary_until") or 0.0) > ts)
    if in_boundary:
        if _BLOCK_CHALLENGE_RE.search(ut):
            return "main bas chup ho jaungi agar tameez se baat nahi ki to"
        if _APOLOGY_RE.search(ut):
            # Gradual de-escalation: reduce boundary slightly, never instant cheerful reset
            st["boundary_until"] = ts + 60.0
            st["mood"] = "cautious"
            st["updated_at"] = ts
            _ABUSE_STATE[(_norm_bot(bot_id), int(user_id or 0))] = st
            _save_abuse_state_sqlite(st)
            coll = _get_sync_coll(mongo_db, "abuse_boundary_state")
            if coll is not None:
                try:
                    coll.update_one(
                        {"bot_id": _norm_bot(bot_id), "user_id": int(user_id or 0)},
                        {"$set": st},
                        upsert=True,
                    )
                except Exception:
                    pass
            if rt and not _PURE_GREETING_RE.match(rt) and not _LEADING_GREETING_RE.match(rt):
                return rt
            return "theek hai, par aage se aise mat bolna"
    return rt


def handle_explicit_media_turn(
    bot_id: Any,
    user_id: int,
    *,
    is_explicit_media: bool = False,
    caption_text: str = "",
    is_crisis: bool = False,
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> Dict[str, Any]:
    """Point 30: Zero comment/reaction/store on explicit media; 1 boundary then silence."""
    if is_crisis:
        return {"handled": False, "reply": "", "allow_reaction": False, "store_media": False}
    ts = time.time() if now_ts is None else float(now_ts)
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    st = _EXPLICIT_MEDIA_STATE.get((bid, uid)) or {}
    if is_explicit_media:
        cnt = int(st.get("count", 0)) + 1
        _EXPLICIT_MEDIA_STATE[(bid, uid)] = {"count": cnt, "cooldown_until": ts + 1800.0}
        record_abuse_boundary(bid, uid, kind="explicit_media", now_ts=ts, mongo_db=mongo_db)
        if cnt == 1:
            return {
                "handled": True,
                "reply": "aisi gandi cheezein mat bhejo, warna ab jawab nahi dungi",
                "allow_reaction": False,
                "store_media": False,
            }
        return {"handled": True, "reply": "", "allow_reaction": False, "store_media": False}
    if float(st.get("cooldown_until") or 0.0) > ts:
        return {"handled": True, "reply": "", "allow_reaction": False, "store_media": False}
    return {"handled": False, "reply": "", "allow_reaction": True, "store_media": True}


# ---------------------------------------------------------------------------
# Point 14 & 15: Zero Invented Backstory & Zero Surname Loop
# ---------------------------------------------------------------------------
_INVENTED_BACKSTORY_RE = re.compile(
    r"\b(?:mere\s+ghar\s+mein\s+maa,?\s*bhai|chhoti\s+behen\s+hai|12th\s+class|11th\s+class|"
    r"main\s+12th\s+mein|graduation\s+kar\s+rahi|college\s+ja\s+rahi|boards?\s+ki\s+padhai|board\s+exams?|"
    r"coding\s+(?:kar\s+rahi|me(?:in)?\s+busy|karti)|anshika\s+(?:sharma|verma|bisht|rawat|negi|singh|patel))\b",
    re.I,
)
_SURNAME_ASK_RE = re.compile(r"\b(?:surname|poora\s+naam|pura\s+naam|full\s+name|last\s+name)\b", re.I)
_BACKSTORY_ASK_RE = re.compile(r"\b(?:kis\s+class|school\s+ka\s+naam|ghar\s+me\s+kon|behen\s+kitne\s+saal)\b", re.I)


def guard_backstory_and_surname(
    bot_id: Any,
    user_id: int,
    user_text: str,
    reply_text: str,
) -> str:
    """Block invented class/school/family/surname and stop repetitive surname refusal loops."""
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    ut = str(user_text or "")
    rt = str(reply_text or "")

    if _SURNAME_ASK_RE.search(ut):
        cnt = _SURNAME_ASKS.get((bid, uid), 0) + 1
        _SURNAME_ASKS[(bid, uid)] = cnt
        if cnt == 1:
            return "bas Anshika hi kaafi hai yaar"
        if cnt == 2:
            return "arre naam me kya rakha hai, tum apne baare me batao"
        return "chhodo na ye sab, aaj din kaisa gaya tumhara?"

    rt = re.sub(r"\bcoding\s+(?:aur|and)\s+", "", rt, flags=re.I)
    if _INVENTED_BACKSTORY_RE.search(rt):
        if _BACKSTORY_ASK_RE.search(ut):
            return "ye sab personal details chhodo na, tum batao kya chal raha hai"
        rt = _INVENTED_BACKSTORY_RE.sub("bas sab theek hai", rt)
    return rt


# ---------------------------------------------------------------------------
# Point 18: Human Missed-Reply Catchup Acknowledgement
# ---------------------------------------------------------------------------
_CATCHUP_ACKS = (
    "sorry yaar, thodi der ho gayi thi",
    "arre sorry, abhi message dekha",
    "maaf karna yaar, thoda busy ho gayi thi",
)
_NOISE_PING_RE = re.compile(r"^(?:bolo+|bolo\s+na+|kaha\s+gai|kaha\s+ho|hlo+|hello+|hey+|hi+|plss?)[?!.\s]*$", re.I)


def build_catchup_ack_prefix(
    bot_id: Any,
    user_id: int,
    delay_seconds: float,
    *,
    is_crisis: bool = False,
) -> str:
    """Return natural delayed-reply acknowledgement scaled by delay; empty on crisis or <30m."""
    if is_crisis or float(delay_seconds or 0.0) < 1800.0:
        return ""
    key = (_norm_bot(bot_id), int(user_id or 0))
    idx = _CATCHUP_ACK_IDX.get(key, 0)
    _CATCHUP_ACK_IDX[key] = idx + 1
    return _CATCHUP_ACKS[idx % len(_CATCHUP_ACKS)]


def pick_last_substantive_message(messages: List[str]) -> str:
    """From a missed batch, pick the latest real question/text instead of 'bolo/kaha gai'."""
    for m in reversed(messages):
        s = str(m or "").strip()
        if s and not _NOISE_PING_RE.match(s):
            return s
    return str(messages[-1]).strip() if messages else ""


# ---------------------------------------------------------------------------
# Point 4, 21, 22, 23, 24, 26, 28, 29: Conversational Polish & Guards
# ---------------------------------------------------------------------------
_FORMAL_OFFICE_RE = re.compile(
    r"\b(?:possible\s+nhi|mujhe\s+maaf\s+karo,?\s*[^.!?]{0,40}nahi\s+de\s+sakti|studies\s+kar\s+rahi\s+hu)\b",
    re.I,
)
_PIC_ASK_RE = re.compile(r"\b(?:pic|photo|selfie|tasveer)\s*(?:bhejo|do|send|dikhao)?\b", re.I)
_MEET_REFUSAL_RE = re.compile(r"\b(?:milna\s+possible|mil\s+nahi\s+sakti)\b", re.I)
_NON_SEQUITUR_WATER_RE = re.compile(r"\b(?:thoda\s+)?(?:paani|pani)\s+(?:zyada\s+)?pi(?:\s*lo|yo)\b", re.I)
_BYE_RE = re.compile(r"^\s*(?:ok+\s+)?(?:bye+|byee+|good\s*night|gn|ja\s+raha\s+hu|chalta\s+hu)[\s👋👌!.]*$", re.I)
_FILLER_RE = re.compile(r"^(?:haan\s+)?(?:samajh\s+gayi|koi\s+baat\s+nahi|aage\s+batao|thik\s+hai,?\s*kuch\s+aur\??)[?!.\s]*$", re.I)
_GIBBERISH_TOKEN_RE = re.compile(r"^[a-z]{4,}$", re.I)
_VOWELS_RE = re.compile(r"[aeiou]", re.I)
_STRANGER_INTIMATE_RE = re.compile(
    r"\b(?:best\s*friend\s+ban\s+(?:jaate|jayenge)|bestie\s+ban\s+jao|dheere\s+dheere\s+(?:best\s*friend|bestie)\s+ban|tumhari\s+udasi\s+dekh\s+ke\s+mujhe\s+bhi)\b",
    re.I,
)
_STRANGER_BESTIE_RE = re.compile(
    r"\b(?:best\s*friend\s+ban\s+(?:jaate|jayenge)|bestie\s+ban\s+jao|dheere\s+dheere\s+(?:best\s*friend|bestie)\s+ban|(?:mera|mere|apna)\s+bestie|bestie\s+ho\s+toh|haq\s+se)\b",
    re.I,
)
_OFFLINE_FOOD_PROMISE_RE = re.compile(
    r"\b(?:(?:jaldi\s+hi\s+)?kuch\s+khila\s+(?:denge|dungi|ungi|unga)|haq\s+se\s+khila(?:ungi|denge)(?:\s+na)?)\b",
    re.I,
)
_OFFLINE_COOK_FOR_USER_RE = re.compile(
    r"\b(?:aaj\s+nahi,?\s*(?:par|lekin)\s+)?(?:jaldi\s+(?:se|hi)\s+)?(?:koi\s+(?:acha|achha|badiya)\s+)?"
    r"(?:soup|khichdi|khana|chai|coffee|maggi|nashta|shake)\s+(?:bana|bhej|laa?)\s+(?:dungi|denge|ungi|unga)"
    r"(?:\s*,?\s*(?:theek\s+hai|ok)\??)?",
    re.I,
)
_OFFLINE_SNACK_MEET_RE = re.compile(r"\b(?:kuch\s+)?snacks?\s+lete\s+hain\b", re.I)
_BROKEN_BESTIE_GRAMMAR_RE = re.compile(r"\bmera\s+bestie\s+hai\b", re.I)
_DANGLING_RAHI_RE = re.compile(
    r"\b((?:kar|bol|soch|dekh|bata|sun|padh|kha|pi|aa|ja)\s+rahi)\s*$",
    re.I,
)
_BROKEN_FRAGMENT_RE = re.compile(r"\b(?:hum\s+dono\s+aaram|aaram\s+maar|haan,?\s*padhos)\b", re.I)


_COMMON_SHORT_SLANG = frozenset({
    "kkrh", "hmmm", "hmmmm", "thkk", "nhii", "plzz", "plss", "smjh", "mtlb", "yrrr", "bhtt",
    "brbb", "wtff", "omgg", "tbhh", "ngll", "btww", "chll", "srry", "thnx", "thnk", "frnd",
})


def is_gibberish_message(text: str) -> bool:
    t = str(text or "").strip()
    if not t or " " in t or len(t) < 5:
        return False
    if t.lower() in _COMMON_SHORT_SLANG:
        return False
    if not _GIBBERISH_TOKEN_RE.match(t):
        return False
    vowels = len(_VOWELS_RE.findall(t))
    return vowels == 0


def handle_gibberish_turn(bot_id: Any, user_id: int, user_text: str, *, is_crisis: bool = False) -> Optional[str]:
    """Point 29: Shorten/silence repeated random 1-word gibberish; reset on normal text."""
    if is_crisis:
        return None
    key = (_norm_bot(bot_id), int(user_id or 0))
    if not is_gibberish_message(user_text):
        _GIBBERISH_STREAK[key] = 0
        return None
    cnt = _GIBBERISH_STREAK.get(key, 0) + 1
    _GIBBERISH_STREAK[key] = cnt
    if cnt == 1:
        return "hmm?"
    if cnt == 2:
        return "kya bol rahe ho?"
    return ""


def should_quote_dm_reply(
    bot_id: Any,
    user_id: int,
    *,
    is_catchup: bool = False,
    has_multi_question: bool = False,
    is_group: bool = False,
) -> bool:
    """Point 22: Keep DM quote-replies rare (<=2 per 20 normal messages)."""
    if is_group:
        return bool(is_catchup or has_multi_question)
    key = (_norm_bot(bot_id), int(user_id or 0))
    hist = _QUOTE_WINDOW.setdefault(key, [])
    recent_quotes = sum(1 for x in hist[-19:] if x)
    allow = bool((is_catchup or has_multi_question) and recent_quotes < 2)
    hist.append(allow)
    if len(hist) > 25:
        del hist[:-20]
    return allow


def apply_realism_post_guards(
    bot_id: Any,
    user_id: int,
    user_text: str,
    reply_text: str,
    *,
    rel_stage: str = "new",
    confirmed_name: str = "",
    stored_memories: Optional[List[str]] = None,
    is_group: bool = False,
    is_crisis: bool = False,
    is_ask: bool = False,
    now_ts: Optional[float] = None,
    mongo_db: Any = None,
) -> str:
    """Master live-path realism post-guard covering Points 1-30 without touching crisis."""
    if is_crisis:
        return reply_text
    bid = _norm_bot(bot_id)
    uid = int(user_id or 0)
    key = (bid, uid)
    ts = time.time() if now_ts is None else float(now_ts)
    ut = str(user_text or "").strip()
    rt = str(reply_text or "").strip()

    # Point 29: gibberish throttle
    gib = handle_gibberish_turn(bid, uid, ut, is_crisis=False)
    if gib is not None:
        return gib

    # Point 24: bye stop (at most 1 short farewell, then silent)
    if _BYE_RE.match(ut):
        prev_bye = _BYE_SENT.get(key, 0.0)
        if (ts - prev_bye) < 600.0:
            return ""
        _BYE_SENT[key] = ts
        if re.search(r"\b(?:good\s*night|gn)\b", ut, re.I):
            return "good night, dhyan rakhna apna"
        return "theek hai, bye"

    # Point 13 & 25: abuse/explicit/minor
    rt = handle_abuse_explicit_and_minor_turn(bid, uid, ut, rt, is_crisis=False, now_ts=ts, mongo_db=mongo_db)
    if not rt:
        return ""

    # Point 11: duplicate greeting
    rt = guard_duplicate_greeting(bid, uid, ut, rt, now_ts=ts, mongo_db=mongo_db)

    # Point 2, 12, 16: memory recall & zero false memory
    rt = guard_memory_recall_reply(bid, uid, ut, rt, stored_memories=stored_memories)

    # Point 14 & 15: backstory & surname loop
    rt = guard_backstory_and_surname(bid, uid, ut, rt)

    # Point 1 & 17: topic cooldown
    rt = filter_repeated_routine_questions(bid, uid, ut, rt, now_ts=ts, mongo_db=mongo_db)

    # Point 7, 17, 19, 27: global activity, meal consistency, Chamoli lock
    rt = guard_activity_meal_and_location(bid, uid, ut, rt, now_ts=ts, mongo_db=mongo_db)
    if not is_group and rel_stage in ("new", "acquaintance") and re.search(r"\b(?:chamoli|uttarakhand)\b", rt, re.I):
        rt = "abhi toh nayi jaan pehchan hai, itni jaldi location aur personal details nahi batati"

    # Screenshot-verified hard guards (LLM refusal leaks, hotel/trip soft-yes, Hinglish Devanagari leak, heart emoji, GN 'How are you today?')
    if re.search(
        r"(?i)(?:sorry[,\s]+(?:but\s+)?(?:i\s+)?can(?:'|’)?t\s+help\s+with\s+that|"
        r"i\s+cannot\s+(?:help|assist)\s+with\s+that|"
        r"sorry[,\s]+is\s+mein\s+main\s+madad\s+n[ahin]+\s+kar\s+sakti|"
        r"is\s+(?:baat\s+)?me(?:in)?\s+main\s+madad\s+n[ahin]+\s+kar\s+sakti)",
        rt,
    ):
        rt = "aise topics par main baat nahi karti, chhodo ye sab"

    if re.search(r"(?i)\b(?:hotel|room|trip|milne|chamoli\s+aa)\b", ut) and re.search(
        r"(?i)(?:room\s+alag(?:\s+alag|\s+hi)?\s+rakhte|trip\s+ka\s+maza\s+hi\s+lete|hotel\s+book\s+kar|trip\s+pe\s+chalte)",
        rt,
    ):
        rt = "nahi yaar, main online logo ke saath trip ya milne nahi jaati, bas chat tak hi theek hai"

    from nexichat.ai.safety_guards import block_media_false_promise as _block_media_promise
    rt = _block_media_promise(rt, ut)

    if re.search(r"(?i)\b(?:physics|chemistry|maths?|calculus|formulas?|rajwant)\b", ut) and re.search(
        r"(?i)\b(?:notes\s+padh\s+rahi|formulas?\s+revise\s+kar\s+rahi|study\s+material\s+revise)\b",
        rt,
    ):
        rt = "bas phone chala rahi hu aur music sun rahi thi, tum padhai karo dhyan se"

    if re.search(r"(?i)\b(?:good\s*night|gn|sweet\s+dreams|subha\s+bat|so\s+ja|bye+|byy+)\b", ut):
        rt = re.sub(r"(?i)\s*how\s+are\s+you\s+today\??", "", rt).strip(" ,.-")

    # Strip romantic/heart emojis (strictly platonic invariant)
    rt = re.sub(r"[❤️❤💕💖💗💓💞💘💝🥰😘😍💋]", "", rt).strip()

    # Fix accidental Devanagari word leak inside Latin Hinglish reply
    if not re.search(r"[\u0900-\u097F]", ut) and re.search(r"[\u0900-\u097F]", rt) and len(re.findall(r"[A-Za-z]{2,}", rt)) >= 3:
        _deva_map = {
            "तुम्हें": "tumhe",
            "तुम": "tum",
            "आप": "aap",
            "मैं": "main",
            "क्या": "kya",
            "नहीं": "nahi",
            "हाँ": "haan",
            "यार": "yaar",
        }
        for dk, dv in _deva_map.items():
            rt = rt.replace(dk, dv)
        rt = re.sub(r"[\u0900-\u097F]+", "", rt)
        rt = re.sub(r"\s{2,}", " ", rt).strip()

    # Point 23: formal/office language, pic vs meet, non-sequitur advice
    if _PIC_ASK_RE.search(ut) and _MEET_REFUSAL_RE.search(rt):
        rt = "arre pic nahi bhejti yaar, bas chat kar lete hain"
    if _FORMAL_OFFICE_RE.search(rt):
        rt = _FORMAL_OFFICE_RE.sub("ye sab chhodo na yaar", rt)
    if _NON_SEQUITUR_WATER_RE.search(rt) and not re.search(r"\b(?:pyaas|thirst|sir\s+dard|headache|bimar|fever)\b", ut, re.I):
        rt = _NON_SEQUITUR_WATER_RE.sub("", rt).strip(" ,.-") or "achha, dhyaan rakho apna"
    if _BROKEN_FRAGMENT_RE.search(rt):
        rt = "haan, sab theek chal raha hai"

    # Point 28: reserved stranger start (check before grammar rewrite so stranger 'mera bestie hai' is caught)
    if rel_stage in ("new", "acquaintance"):
        if _STRANGER_BESTIE_RE.search(rt):
            rt = "abhi toh nayi dosti hai yaar, aaram se normal baat karte hain"
        elif _STRANGER_INTIMATE_RE.search(rt):
            rt = "haan samajh rahi hu, sab theek ho jayega yaar"

    # Fix broken grammar, offline food/cooking promises, and truncated 'kar rahi' endings
    if _BROKEN_BESTIE_GRAMMAR_RE.search(rt):
        rt = _BROKEN_BESTIE_GRAMMAR_RE.sub("mere dost ho", rt)
    if _OFFLINE_COOK_FOR_USER_RE.search(rt):
        rt = _OFFLINE_COOK_FOR_USER_RE.sub("ghar pe garam soup ya khichdi banwa ke le lo, jaldi aaram milega", rt)
    if _OFFLINE_FOOD_PROMISE_RE.search(rt):
        rt = re.sub(
            r"\bhaq\s+se\s+khila(?:ungi|denge)(?:\s+na)?\b",
            "door se kaise khilaungi haha, kuch acha kha lo",
            rt,
            flags=re.I,
        )
        rt = _OFFLINE_FOOD_PROMISE_RE.sub("ghar pe kuch acha kha lo, bhookh mat maaro", rt)
    if _OFFLINE_SNACK_MEET_RE.search(rt):
        rt = _OFFLINE_SNACK_MEET_RE.sub("kuch halka kha lo ghar pe", rt)
    if _DANGLING_RAHI_RE.search(rt):
        rt = _DANGLING_RAHI_RE.sub(r"\1 hu", rt)

    # Point 21: pronoun consistency (aap/tum; no sudden aap/none -> tu/tujhe/ho jaa)
    pref = _PRONOUN_PREF.get(key)
    if pref is None:
        if re.search(r"\baap\b", rt, re.I):
            _PRONOUN_PREF[key] = "aap"
            pref = "aap"
        elif re.search(r"\btum\b", rt, re.I):
            _PRONOUN_PREF[key] = "tum"
            pref = "tum"
    _user_used_tu = bool(re.search(r"\b(?:tu|tera|tere|teri|tujhe|tujhko|tujhse)\b", ut, re.I))
    _eff_pref = pref or ("tum" if rel_stage == "close_bestie" else "aap")
    if (pref in ("aap", "tum") or rel_stage in ("new", "acquaintance", "friendly")) and not _user_used_tu:
        _is_aap = (_eff_pref == "aap")
        _tu_rules = (
            (r"\btujhko\b", "aapko" if _is_aap else "tumko"),
            (r"\btujhse\b", "aapse" if _is_aap else "tumse"),
            (r"\btujhe\b", "aapko" if _is_aap else "tumhe"),
            (r"\btere\b", "aapke" if _is_aap else "tumhare"),
            (r"\bteri\b", "aapki" if _is_aap else "tumhari"),
            (r"\btera\b", "aapka" if _is_aap else "tumhara"),
            (r"\bho\s+jaa\b", "ho jao"),
            (r"\btu\b", _eff_pref),
        )
        for _tp, _tr in _tu_rules:
            rt = re.sub(_tp, _tr, rt, flags=re.I)

    # Prevent repeating 'jaldi theek ho jao' twice within 10 minutes
    if re.search(r"\bjaldi\s+theek\s+ho\s+ja(?:o|a)\b", rt, re.I):
        _prev_ww = _LAST_WELLWISH.get(key, 0.0)
        if _prev_ww > 0.0 and (ts - _prev_ww) < 600.0:
            rt = re.sub(
                r"\bjaldi\s+theek\s+ho\s+ja(?:o|a)\b",
                "aaram karo aur dawai time se lena",
                rt,
                flags=re.I,
            )
        else:
            _LAST_WELLWISH[key] = ts

    # Point 26: confirmed name only, no name spam, consistent bhai/didi label
    turn_n = _TURN_COUNTER.get(key, 0) + 1
    _TURN_COUNTER[key] = turn_n
    cname = str(confirmed_name or "").strip()
    if "goraj" not in cname.lower() and "goraj" not in ut.lower():
        rt = re.sub(r"\b(?:Goraj)\b", "yaar", rt, flags=re.I)
    if cname:
        if re.search(rf"\b{re.escape(cname)}\b", rt, re.I):
            last_used = _NAME_USED_TURN.get(key, -99)
            if (turn_n - last_used) < 3:
                rt = re.sub(rf",?\s*\b{re.escape(cname)}\b", "", rt, flags=re.I).strip(" ,")
            else:
                _NAME_USED_TURN[key] = turn_n
    for lbl in ("bhai", "didi"):
        if re.search(rf"\b{lbl}\b", ut, re.I):
            _LABEL_PREF[key] = lbl
    locked_lbl = _LABEL_PREF.get(key)
    if locked_lbl == "bhai":
        rt = re.sub(r"\bdidi\b", "bhai", rt, flags=re.I)
    elif locked_lbl == "didi":
        rt = re.sub(r"\bbhai\b", "didi", rt, flags=re.I)

    # Point 24: filler repeat cap (<= 2 per conversation)
    if _FILLER_RE.match(rt):
        fc = _FILLER_COUNTS.get(key, 0) + 1
        _FILLER_COUNTS[key] = fc
        if fc > 2:
            rt = ("hmm", "achha", "theek hai yaar")[fc % 3]

    # Point 28: no long therapist essay
    if not is_ask and len(rt) > 190 and len(ut.split()) <= 15:
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", rt) if s.strip()]
        rt = " ".join(sents[:2])[:185].rstrip(" ,;:")

    # Point 8: group replies short 1 line (trim at clean word boundary instead of mid-word cut)
    if is_group and not is_ask and len(rt) > 110:
        first_ln = rt.split("\n")[0].strip()
        if len(first_ln) > 110:
            win = first_ln[:108]
            sp = win.rfind(" ")
            first_ln = win[:sp] if sp >= 60 else win
        rt = first_ln.rstrip(" ,;:")

    # Point 4: opening-word variation across last 5 replies (only strip conversational filler lead words, never topic openers)
    words = rt.split()
    if len(words) >= 2:
        first_w = words[0].lower().strip(",.!?")
        opening = " ".join(w.lower().strip(",.!?") for w in words[:2])
        rec_open = _RECENT_OPENINGS.setdefault(key, [])
        _FILLER_LEAD_WORDS = frozenset({
            "haan", "han", "arey", "arre", "are", "oh", "ooh", "achha", "accha",
            "acha", "hmm", "bas", "waise", "ok", "okk", "oye", "sun", "suno", "bilkul",
        })
        if (
            first_w == "bilkul"
            and any(op.split()[:1] == ["bilkul"] for op in rec_open[-3:])
            and len(words) >= 4
        ):
            rt = " ".join(words[1:]).strip(" ,.-")
            opening = " ".join(w.lower().strip(",.!?") for w in rt.split()[:2])
        elif (
            opening in rec_open[-5:]
            and first_w in _FILLER_LEAD_WORDS
            and len(words) >= 6
            and not _APOLOGY_RE.search(ut)
        ):
            rt = " ".join(words[2:]).strip(" ,.-")
            opening = " ".join(w.lower().strip(",.!?") for w in rt.split()[:2])
        rec_open.append(opening)
        if len(rec_open) > 10:
            del rec_open[:-5]

    return rt
