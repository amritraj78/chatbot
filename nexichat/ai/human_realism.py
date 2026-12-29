"""
Human-Realism Engine for Anshika Chatbot.
Provides:
1. User Gender Detection & Pronoun Guard (fixes male users being addressed with 'chahegi'/'karti ho').
2. Recent-Reply Anti-Repeat & Natural Boundary Escalation Rotator (stops 3x identical angry/refusal/bye loops).
3. Real-Time IST Time-of-Day Reality Anchor (stops 'itni raat' at 7:30 PM & 'naha dho ke' at 5:05 AM).
4. Owner Manual-Takeover Continuity & Auto-Pause (prevents bot from contradicting manual owner replies).
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

_IST_TZ = timezone(timedelta(hours=5, minutes=30))

# ==============================================================================
# 1. USER GENDER DETECTION & PRONOUN GUARD
# ==============================================================================
_MALE_SELF_RE = re.compile(
    r"\b(?:mai|main|me|i\s*am|im)\s+(?:(?:toh?|bhi|ek|hi)\s+){0,2}(?:ladka|larka|boy|guy|mard|male)\b|"
    r"\b(?:kar\s+raha\s+h[ou]+n?|ja\s+raha\s+h[ou]+n?|dekh\s+raha\s+h[ou]+n?|bol\s+raha\s+h[ou]+n?|so\s+raha\s+h[ou]+n?|"
    r"soch\s+raha\s+h[ou]+n?|baith\s+raha\s+h[ou]+n?|likh\s+raha\s+h[ou]+n?|sun\s+raha\s+h[ou]+n?|bhej\s+raha\s+h[ou]+n?|"
    r"samajh\s+raha\s+h[ou]+n?|padh\s+raha\s+h[ou]+n?|kha\s+raha\s+h[ou]+n?|aa\s+raha\s+h[ou]+n?|khel\s+raha\s+h[ou]+n?|"
    r"rehta\s+h(?:u+n?|oo+n?)|karta\s+h(?:u+n?|oo+n?)|padhta\s+h(?:u+n?|oo+n?)|batata\s+h(?:u+n?|oo+n?)|"
    r"puchta\s+h(?:u+n?|oo+n?)|khelta\s+h(?:u+n?|oo+n?)|gaya\s+h[ou]+n?|thak\s+gaya|"
    r"ladki\s+nhi\s+h[ou]+n?|ladki\s+nahi\s+h[ou]+n?|manunga|karunga|bolunga|jaunga|dekhunga|bhejunga|likhunga|sochunga|aaunga)\b|"
    r"(?<!\bwoh\s)(?<!\bwo\s)(?<!\bhe\s)(?<!\bkoi\s)(?<!\bbhai\s)(?<!\bsir\s)(?<!\bpapa\s)(?<!\bdost\s)"
    r"\b(?:khel|kar|padh|dekh|baith|aa|ja|soch|likh|kha|pi)\s+raha\s+(?:hai|hu|hoon)\b|"
    r"^(?:abhi\s+toh\s+|bas\s+|mobile\s+|notes?\s+|read\s+)*[a-z\s]{0,24}(?:baithe|dekh\s+rahe|padh\s+rahe|khel\s+rahe|kar\s+rahe)\s+h(?:ai|ia)\b",
    re.IGNORECASE,
)

_FEMALE_SELF_RE = re.compile(
    r"\b(?:mai|main|me|i\s*am|im)\s+(?:(?:toh?|bhi|ek|hi)\s+){0,2}(?:ladki|larki|girl|female)\b|"
    r"\b(?:kar\s+rahi\s+hu|ja\s+rahi\s+hu|dekh\s+rahi\s+hu|bol\s+rahi\s+hu|so\s+rahi\s+hu|"
    r"padh\s+rahi\s+hu|kha\s+rahi\s+hu|rehti\s+hu|karti\s+hu|gayi\s+hu|manungi|karungi)\b",
    re.IGNORECASE,
)

_MALE_TITLE_RE = re.compile(r"\b(?:mr|shri|bhai|bro|boy|prince|king)\.?\b", re.IGNORECASE)
_FEMALE_TITLE_RE = re.compile(r"\b(?:mrs|ms|miss|didi|girl|queen|princess)\.?\b", re.IGNORECASE)

_COMMON_MALE_NAMES = {
    "pritam", "abhay", "arjun", "garv", "yash", "ankit", "rocky", "sahil", "mukesh", "lavkush",
    "adidev", "shashwat", "rohit", "rahul", "aman", "raj", "amrit", "amit", "sumit",
    "ankur", "ayush", "harsh", "aryan", "kabir", "rohan", "vikas", "vivek", "deepak",
    "gaurav", "saurabh", "mayank", "nitin", "mohit", "sachin", "vishal", "akash",
    "abhishek", "aditya", "pranav", "krishna", "shiva", "shivam", "kunal", "varun",
    "tarun", "nikhil", "manish", "pankaj", "suraj", "ravi", "sunny", "prince", "dev",
    "kartik", "piyush", "tushar", "utkarsh", "arpit", "anurag", "himanshu", "siddharth",
    "rishab", "rishabh", "aarav", "arav", "vikram", "ajay", "vijay", "sanjay", "manoj",
    "pratik", "prateek", "keshav", "rudra", "lakshya",
}

_COMMON_FEMALE_NAMES = {
    "priya", "neha", "megha", "pooja", "puja", "sneha", "ananya", "riya", "kavya",
    "shreya", "divya", "anjali", "sakshi", "nikita", "simran", "komal", "muskan",
    "khushi", "aarti", "arti", "nisha", "palak", "tanvi", "shruti", "aditi", "kriti",
    "ishita", "mansi", "ritika", "sonali", "swati", "kajal", "payal", "jyoti", "radha",
    "meera", "sanya", "tanya", "vaishnavi", "nandini", "garima", "bhavna", "chahat",
}


from nexichat.healing.watchdog import register_bounded_cache as _reg_hr_cache
from nexichat.utils.cache_utils import BoundedDict as _HrBoundedDict

_USER_GENDER_CACHE: Dict[tuple, str] = _reg_hr_cache(_HrBoundedDict(max_size=2048), "hr_user_gender")


def detect_user_gender(
    user_text: str = "",
    user_name: str = "",
    existing_gender: Optional[str] = None,
) -> Optional[str]:
    """Detect user gender ('male' | 'female' | None) from explicit self-statements, title hints, or first name."""
    txt = (user_text or "").strip()
    if txt:
        if _MALE_SELF_RE.search(txt):
            return "male"
        if _FEMALE_SELF_RE.search(txt):
            return "female"
    if existing_gender in ("male", "female"):
        return existing_gender
    uname_clean = re.sub(r"[^a-zA-Z\s.]", " ", (user_name or "").strip()).strip()
    if uname_clean:
        # Check female titles first so 'Mrs'/'Ms' never match 'Mr'
        if _FEMALE_TITLE_RE.search(uname_clean):
            return "female"
        if _MALE_TITLE_RE.search(uname_clean):
            return "male"
        first_tok = re.sub(r"[^a-z]", "", (uname_clean.split()[:1] or [""])[0].lower())
        if first_tok in _COMMON_MALE_NAMES:
            return "male"
        if first_tok in _COMMON_FEMALE_NAMES:
            return "female"
    return None


def resolve_user_gender(
    bot_id: Any,
    user_id: int,
    *,
    user_text: str = "",
    user_name: str = "",
    history: Optional[List[Dict[str, Any]]] = None,
    existing_gender: Optional[str] = None,
) -> Optional[str]:
    """Resolve & cache user gender across current turn, DM history, and first name."""
    key = (str(bot_id or "main"), int(user_id or 0))
    cached = _USER_GENDER_CACHE.get(key) if user_id else None
    g = detect_user_gender(user_text, user_name=user_name, existing_gender=existing_gender or cached)
    if g is None and history:
        for turn in reversed(history[-10:]):
            if isinstance(turn, dict) and turn.get("role") == "user" and turn.get("text"):
                gh = detect_user_gender(str(turn["text"]), user_name="")
                if gh in ("male", "female"):
                    g = gh
                    break
    if g in ("male", "female") and user_id:
        if len(_USER_GENDER_CACHE) > 2000:
            _USER_GENDER_CACHE.clear()
        _USER_GENDER_CACHE[key] = g
    return g


def fix_user_gender_pronouns(reply: str, user_gender: Optional[str]) -> str:
    """
    Prevent addressing a male, unknown-gender, or female user with mismatched Hindi verbs (R3-2).
    When user_gender is unknown (None), default second-person verbs to neutral 'rahe ho'/'oge' form
    so strangers are never misgendered with 'bol rahi ho' / 'soch rahi ho'.
    """
    if not reply:
        return reply
    t = reply
    if user_gender == "female":
        replacements = (
            (r"\bchahoge\b", "chahegi"),
            (r"\bkaroge\b", "karogi"),
            (r"\bbologe\b", "bologi"),
            (r"\bjaoge\b", "jaogi"),
            (r"\bsunoge\b", "sunogi"),
            (r"\bdekhoge\b", "dekhogi"),
            (r"\bkhaoge\b", "khaogi"),
            (r"\bso\s+gaye\s+ho\b", "so gayi ho"),
            (r"(?<!\bmain\s)(?<!\bmai\s)(?<!\bme\s)\b([a-z]{2,18})\s+rahe\s+ho\b(?!\s*(?:main|mai|me)\b)", r"\1 rahi ho"),
            (r"\b(kar|reh|padh|khel|dekh|bol|sun|soch|likh|ja|aa|kha|pi|samajh|bhej|puch|rakh)te\s+ho\b", r"\1ti ho"),
            (r"\bpagal\s+ladke\b", "pagal ladki"),
        )
    else:
        replacements = (
            (r"\bchahegi\b", "chahoge"),
            (r"\bkarogi\b", "karoge"),
            (r"\bbologi\b", "bologe"),
            (r"\bjaogi\b", "jaoge"),
            (r"\bsunogi\b", "sunoge"),
            (r"\bdekhogi\b", "dekhoge"),
            (r"\bkhaogi\b", "khaoge"),
            (r"\bso\s+gayi\s+ho\b", "so gaye ho"),
            (r"(?<!\bmain\s)(?<!\bmai\s)(?<!\bme\s)\b([a-z]{2,18})\s+rahi\s+ho\b(?!\s*(?:main|mai|me)\b)", r"\1 rahe ho"),
            (r"\b(kar|reh|padh|khel|dekh|bol|sun|soch|likh|ja|aa|kha|pi|samajh|bhej|puch|rakh)ti\s+ho\b", r"\1te ho"),
            (r"\bpagal\s+ladki\b", "pagal ladke"),
        )
    for pat, rep in replacements:
        t = re.sub(pat, rep, t, flags=re.IGNORECASE)
    return t


# ==============================================================================
# 2. REAL-TIME IST TIME-OF-DAY REALITY ANCHOR
# ==============================================================================
def build_ist_time_reality_hint(now_dt: Optional[datetime] = None) -> str:
    """Build a crisp IST clock + natural activity constraint so Anshika never makes time-of-day slips."""
    dt = now_dt.astimezone(_IST_TZ) if now_dt else datetime.now(_IST_TZ)
    hour = dt.hour
    minute = dt.minute
    time_label = dt.strftime("%I:%M %p IST").lstrip("0")
    day_name = dt.strftime("%A")

    if 4 <= hour < 6 or (hour == 6 and minute < 30):
        slot = "early morning (abhi subah-subah hai — neend bhari aankhein, NEVER say 'naha dho ke gaane sun rahi hu' this early)"
    elif (hour == 6 and minute >= 30) or (7 <= hour < 12):
        slot = "morning (breakfast / fresh subah ka time)"
    elif 12 <= hour < 16:
        slot = "afternoon (dopahar / lunch / thoda aaram)"
    elif 16 <= hour < 20 or (hour == 20 and minute < 30):
        slot = "evening (shaam ka time — NEVER call 6-8 PM 'itni raat ko'!)"
    elif (hour == 20 and minute >= 30) or (21 <= hour < 23):
        slot = "night (dinner / family time / casual chat)"
    else:
        slot = "late night (kaafi raat ho gayi hai, neend aa rahi hogi)"

    return f"[Real IST Clock: {day_name}, {time_label} — {slot}. Keep activities realistic (cooking takes 20+ mins, not 2 mins).]"


_DINNER_MISMATCH_RE = re.compile(r"\b(?:dinner|raat\s+ka\s+khana|night\s+meal)\b", re.IGNORECASE)
_LUNCH_MISMATCH_RE = re.compile(r"\b(?:lunch|dopahar\s+ka\s+khana)\b", re.IGNORECASE)
_BREAKFAST_MISMATCH_RE = re.compile(r"\b(?:breakfast|nashta|naashta)\b", re.IGNORECASE)
_MORNING_GREET_RE = re.compile(r"\b(?:good\s*morning|subah\s+ho\s+gayi|gm|suprabhat)\b", re.IGNORECASE)
_NIGHT_GREET_RE = re.compile(r"\b(?:good\s*night|goodnight|sweet\s*dreams|shubh\s*ratri|subh\s*ratri)\b", re.IGNORECASE)


def is_reply_time_appropriate(
    reply_text: str,
    user_text: str = "",
    *,
    now_ist: Optional[datetime] = None,
) -> bool:
    """Reject out-of-hour meal or greeting replies (e.g. 'dinner ho gaya?' at noon or 'good morning' at 11 PM)."""
    rep = (reply_text or "").strip()
    if not rep:
        return True
    u_low = (user_text or "").lower()
    dt = now_ist.astimezone(_IST_TZ) if now_ist else datetime.now(_IST_TZ)
    hr = dt.hour

    if _DINNER_MISMATCH_RE.search(rep) and not _DINNER_MISMATCH_RE.search(u_low):
        if 4 <= hr <= 17:
            return False
    if _LUNCH_MISMATCH_RE.search(rep) and not _LUNCH_MISMATCH_RE.search(u_low):
        if hr < 11 or hr >= 18:
            return False
    if _BREAKFAST_MISMATCH_RE.search(rep) and not _BREAKFAST_MISMATCH_RE.search(u_low):
        if hr < 5 or hr >= 13:
            return False
    if _MORNING_GREET_RE.search(rep) and not _MORNING_GREET_RE.search(u_low):
        if not (4 <= hr <= 12):
            return False
    if _NIGHT_GREET_RE.search(rep) and not re.search(r"\b(?:good\s*night|goodnight|gn|sleep|so\s*jao|sone|bye)\b", u_low):
        if 5 <= hr < 20:
            return False
    return True


def fix_time_mismatched_meal_words(
    reply_text: str,
    user_text: str = "",
    *,
    now_ist: Optional[datetime] = None,
) -> str:
    """Adapt an accidentally out-of-hour meal word (e.g. 'dinner' at noon -> 'lunch'/'khana')."""
    if not reply_text or is_reply_time_appropriate(reply_text, user_text, now_ist=now_ist):
        return reply_text
    u_low = (user_text or "").lower()
    dt = now_ist.astimezone(_IST_TZ) if now_ist else datetime.now(_IST_TZ)
    hr = dt.hour
    out = reply_text
    if _DINNER_MISMATCH_RE.search(out) and not _DINNER_MISMATCH_RE.search(u_low) and 4 <= hr <= 17:
        repl = "nashta" if hr < 11 else ("lunch" if hr < 16 else "chai nashta")
        out = _DINNER_MISMATCH_RE.sub(repl, out)
    elif _LUNCH_MISMATCH_RE.search(out) and not _LUNCH_MISMATCH_RE.search(u_low) and (hr < 11 or hr >= 18):
        repl = "nashta" if 5 <= hr < 11 else "khana"
        out = _LUNCH_MISMATCH_RE.sub(repl, out)
    elif _BREAKFAST_MISMATCH_RE.search(out) and not _BREAKFAST_MISMATCH_RE.search(u_low) and hr >= 13:
        repl = "lunch" if hr < 17 else "khana"
        out = _BREAKFAST_MISMATCH_RE.sub(repl, out)
    return out


# ==============================================================================
# 3. ANTI-REPEAT ANGRY / REFUSAL / GOODBYE ROTATOR
# ==============================================================================
_ANGRY_REPLY_RE = re.compile(
    r"\b(?:tameez\s+se\s+baat|block\s+kar\s+dungi|dimaag\s+kharab|bakwas\s+mat|"
    r"gandi\s+baat|ghatiya\s+baat|limit\s+me\s+raho)\b",
    re.IGNORECASE,
)

_PHOTO_REFUSAL_RE = re.compile(
    r"\b(?:ghar\s+pe\s+(?:sab|mummy|papa)|unknown\s+logon\s+ko|pics?\s+nhi\s+bhej|photo\s+nhi\s+bhej|"
    r"pics?\s+nahi\s+bhej|photo\s+nahi\s+bhej|call\s+nhi\s+kar)\b",
    re.IGNORECASE,
)

_GOODBYE_REPLY_RE = re.compile(
    r"\b(?:bye+|good\s*night|goodnight|baad\s+mein?\s+(?:milte|baat)|take\s+care)\b",
    re.IGNORECASE,
)

_ANGRY_ESCALATION_VARIANTS = [
    "tameez se baat karo na, aisi baatein bilkul pasand nhi mujhe",
    "ek baar pyar se samjhaya na, ab dobara mat bolna warna baat band",
    "bas ab rehne do, mood poora kharab kar diya tumne",
    "",  # Stage 4: true cold silence after 3 warnings
]

_GREETING_LOOP_RE = re.compile(
    r"^(?:h+i+|h+e+y+|h+e+l+o+)(?:\s+(?:kaise\s+ho(?:\s+ap)?|kya\s+haal|kya\s+chal\s+raha|bolo|sab\s+badhiya))?[!.,?\s]*$",
    re.IGNORECASE,
)

_GREETING_LOOP_ROTATIONS = (
    "heyy bolo kya haal hai",
    "hii sab badhiya na",
    "hello aaj kya scene hai",
    "haanji boliye",
)

_REFUSAL_ROTATIONS = [
    "bola na yaar, is topic ko chhodo aur normal baat karte hain",
    "kitni baar bolu, main comfortable nhi hu isme please samjho",
    "rehne do na, baar baar wahi baat kyu kheench rahe ho",
    "bas karo yaar, ab aur nhi bolungi is baare me",
]


def _reply_token_similarity(a: str, b: str) -> float:
    ta = set(re.findall(r"[a-z0-9\u0900-\u097f]+", (a or "").lower()))
    tb = set(re.findall(r"[a-z0-9\u0900-\u097f]+", (b or "").lower()))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(len(ta), len(tb))


def deduplicate_recent_bot_reply(
    candidate: str,
    recent_bot_replies: Optional[List[str]] = None,
    *,
    allow_silence_on_dup: bool = True,
) -> str:
    """
    Prevent sending the exact same angry warning, photo refusal, or goodbye line 2-3 times in a row.
    - Duplicate goodbye -> '' (true silence).
    - Repeated anger warning -> natural human escalation (calm -> firm -> cold -> silent).
    - Repeated photo/call refusal -> natural varied wording.
    """
    cand = (candidate or "").strip()
    if not cand or not recent_bot_replies:
        return cand

    recent_tail = [r.strip() for r in recent_bot_replies[-3:] if r and r.strip()]
    if not recent_tail:
        return cand

    max_sim = max(_reply_token_similarity(cand, prev) for prev in recent_tail)
    is_near_dup = max_sim >= 0.72

    if _GOODBYE_REPLY_RE.search(cand) and any(_GOODBYE_REPLY_RE.search(prev) for prev in recent_tail[-2:]):
        if is_near_dup or len(cand.split()) <= 8:
            return ""

    if _ANGRY_REPLY_RE.search(cand):
        prior_angry_count = sum(1 for prev in recent_tail if _ANGRY_REPLY_RE.search(prev))
        if prior_angry_count >= 1 and (is_near_dup or prior_angry_count >= 2):
            idx = min(prior_angry_count, len(_ANGRY_ESCALATION_VARIANTS) - 1)
            picked = _ANGRY_ESCALATION_VARIANTS[idx]
            if picked and any(_reply_token_similarity(picked, prev) >= 0.72 for prev in recent_tail):
                return ""
            return picked

    if _PHOTO_REFUSAL_RE.search(cand):
        prior_refusals = sum(1 for prev in recent_tail if _PHOTO_REFUSAL_RE.search(prev))
        if prior_refusals >= 1 and is_near_dup:
            for alt in _REFUSAL_ROTATIONS:
                if all(_reply_token_similarity(alt, prev) < 0.65 for prev in recent_tail):
                    return alt

    if _GREETING_LOOP_RE.search(cand) and is_near_dup:
        for alt in _GREETING_LOOP_ROTATIONS:
            if all(_reply_token_similarity(alt, prev) < 0.65 for prev in recent_tail):
                return alt
        return "" if allow_silence_on_dup else _GREETING_LOOP_ROTATIONS[0]

    if len(cand.split()) >= 3 and max_sim >= 0.90:
        if allow_silence_on_dup:
            return ""
        for alt in ("haan bolo kya baat hai", "achha sun rahi hu bolo", "hmm phir kya hua"):
            if all(_reply_token_similarity(alt, prev) < 0.65 for prev in recent_tail):
                return alt
        return cand

    return cand


# ==============================================================================
# 4. OWNER MANUAL-TAKEOVER AUTO-PAUSE & CONTINUITY BRIDGE
# ==============================================================================
# Tracks (bot_id, user_id) -> pause_until_ts when the account owner manually sends a DM reply.
from nexichat.utils.cache_utils import BoundedDict as _HRBoundedDict
from nexichat.healing.watchdog import register_bounded_cache as _reg_hr_cache

_OWNER_TAKEOVER_UNTIL: Dict[Tuple[Any, int], float] = _reg_hr_cache(_HRBoundedDict(max_size=1000), "hr_owner_takeover_until")
_OWNER_TAKEOVER_CONTEXT: Dict[Tuple[Any, int], Tuple[str, float]] = _reg_hr_cache(_HRBoundedDict(max_size=1000), "hr_owner_takeover_ctx")
_OWNER_RESUME_WATCH: Dict[Tuple[Any, int], Dict[str, Any]] = _reg_hr_cache(_HRBoundedDict(max_size=1000), "hr_owner_resume_watch")
_BOT_SENT_SIGS: Dict[Tuple[Any, int], List[Tuple[str, float]]] = _reg_hr_cache(_HRBoundedDict(max_size=1000), "hr_bot_sent_sigs")


def mark_bot_sent_dm(
    bot_id: Any,
    user_id: int,
    text: str,
    *,
    now_ts: Optional[float] = None,
) -> None:
    """Record a text signature sent by the bot itself so outgoing observer distinguishes manual owner messages."""
    if not user_id or not text:
        return
    now = float(now_ts if now_ts is not None else time.time())
    key = (bot_id or "main", int(user_id))
    sig = re.sub(r"\s+", " ", text.strip().lower())[:120]
    buf = _BOT_SENT_SIGS.setdefault(key, [])
    buf.append((sig, now))
    # Prune entries older than 120s and keep bounded
    buf[:] = [(s, ts) for s, ts in buf if (now - ts) <= 120.0][-12:]
    if len(_BOT_SENT_SIGS) > 512:
        try:
            _BOT_SENT_SIGS.pop(next(iter(_BOT_SENT_SIGS)), None)
        except Exception:
            pass


def is_bot_sent_dm(
    bot_id: Any,
    user_id: int,
    text: str,
    *,
    now_ts: Optional[float] = None,
) -> bool:
    """Return True if this outgoing DM message matches one recently sent by the bot itself."""
    if not user_id or not text:
        return False
    now = float(now_ts if now_ts is not None else time.time())
    key = (bot_id or "main", int(user_id))
    sig = re.sub(r"\s+", " ", text.strip().lower())[:120]
    buf = _BOT_SENT_SIGS.get(key) or []
    return any(s == sig and (now - ts) <= 120.0 for s, ts in buf)


def get_owner_manual_pause_seconds() -> float:
    """Return configured temporary auto-pause window (seconds) when Owner manually replies."""
    from nexichat.utils.tg_compat import safe_env_int
    return float(safe_env_int("OWNER_MANUAL_PAUSE_SECONDS", 180, low=30, high=1800))


def record_owner_manual_takeover(
    bot_id: Any,
    user_id: int,
    *,
    pause_sec: Optional[float] = None,
    owner_text: str = "",
    now_ts: Optional[float] = None,
) -> float:
    """Temporarily pause AI auto-reply in THIS user's DM while the owner is manually chatting."""
    if not user_id:
        return 0.0
    now = float(now_ts if now_ts is not None else time.time())
    eff_pause = max(30.0, float(pause_sec if pause_sec is not None else get_owner_manual_pause_seconds()))
    key = (bot_id or "main", int(user_id))
    until = now + eff_pause
    _OWNER_TAKEOVER_UNTIL[key] = until
    prev_watch = _OWNER_RESUME_WATCH.get(key) or {}
    _OWNER_RESUME_WATCH[key] = {
        "owner_ts": now,
        "resume_after": until,
        "user_waiting": False,
        "user_ts": float(prev_watch.get("user_ts") or 0.0),
    }
    if len(_OWNER_RESUME_WATCH) > 512:
        try:
            _OWNER_RESUME_WATCH.pop(next(iter(_OWNER_RESUME_WATCH)), None)
        except Exception:
            pass
    clean_ot = str(owner_text or "").strip()[:300]
    if clean_ot:
        _OWNER_TAKEOVER_CONTEXT[key] = (clean_ot, now, time.monotonic())
    if len(_OWNER_TAKEOVER_UNTIL) > 512:
        try:
            evicted = next(iter(_OWNER_TAKEOVER_UNTIL))
            _OWNER_TAKEOVER_UNTIL.pop(evicted, None)
            _OWNER_TAKEOVER_CONTEXT.pop(evicted, None)
        except Exception:
            pass
    if len(_OWNER_TAKEOVER_CONTEXT) > 512:
        try:
            _OWNER_TAKEOVER_CONTEXT.pop(next(iter(_OWNER_TAKEOVER_CONTEXT)), None)
        except Exception:
            pass
    return until


def is_owner_takeover_active(
    bot_id: Any,
    user_id: int,
    *,
    now_ts: Optional[float] = None,
) -> bool:
    """Return True if the owner manually replied in this DM recently and auto-reply should stay paused."""
    if not user_id:
        return False
    now = float(now_ts if now_ts is not None else time.time())
    key = (bot_id or "main", int(user_id))
    until = _OWNER_TAKEOVER_UNTIL.get(key, 0.0)
    if until > now:
        return True
    if key in _OWNER_TAKEOVER_UNTIL:
        _OWNER_TAKEOVER_UNTIL.pop(key, None)
    return False


def get_owner_takeover_remaining_sec(
    bot_id: Any,
    user_id: int,
    *,
    now_ts: Optional[float] = None,
) -> float:
    """Return remaining seconds of Owner manual pause window (0.0 if expired/inactive)."""
    if not user_id:
        return 0.0
    now = float(now_ts if now_ts is not None else time.time())
    until = _OWNER_TAKEOVER_UNTIL.get((bot_id or "main", int(user_id)), 0.0)
    return max(0.0, round(until - now, 1))


def get_last_owner_manual_message(
    bot_id: Any,
    user_id: int,
    *,
    now_ts: Optional[float] = None,
    max_age_sec: float = 1800.0,
) -> str:
    """Return the most recent non-expired manual message sent by the Owner in this DM for context continuity."""
    if not user_id:
        return ""
    key = (bot_id or "main", int(user_id))
    entry = _OWNER_TAKEOVER_CONTEXT.get(key)
    if not entry:
        return ""
    # N3-29: Expire owner manual context once pause window & max_age_sec have elapsed
    if now_ts is not None:
        now = float(now_ts)
        expired = len(entry) >= 2 and (now - float(entry[1] or 0.0)) > float(max_age_sec) and not is_owner_takeover_active(bot_id, user_id, now_ts=now)
    elif len(entry) >= 3:
        expired = (time.monotonic() - float(entry[2] or 0.0)) > float(max_age_sec) and not is_owner_takeover_active(bot_id, user_id)
    else:
        now = time.time()
        expired = len(entry) >= 2 and (now - float(entry[1] or 0.0)) > float(max_age_sec) and not is_owner_takeover_active(bot_id, user_id, now_ts=now)
    if expired:
        _OWNER_TAKEOVER_CONTEXT.pop(key, None)
        return ""
    return str(entry[0])


def clear_owner_takeover(bot_id: Any, user_id: int) -> None:
    if not user_id:
        return
    key = (bot_id or "main", int(user_id))
    _OWNER_TAKEOVER_UNTIL.pop(key, None)
    _OWNER_TAKEOVER_CONTEXT.pop(key, None)
    _OWNER_RESUME_WATCH.pop(key, None)


def note_user_dm_during_owner_takeover(
    bot_id: Any,
    user_id: int,
    *,
    msg_ts: Optional[float] = None,
) -> None:
    """Record that user texted while Owner pause was active so auto-resume can respond if Owner steps away."""
    if not user_id:
        return
    now = float(msg_ts if msg_ts is not None else time.time())
    key = (bot_id or "main", int(user_id))
    rec = _OWNER_RESUME_WATCH.get(key)
    if rec is not None:
        rec["user_waiting"] = True
        rec["user_ts"] = now


def get_ready_owner_resume_targets(
    bot_id: Any,
    *,
    now_ts: Optional[float] = None,
) -> List[int]:
    """Return user IDs whose Owner pause has elapsed without fresh manual replies."""
    now = float(now_ts if now_ts is not None else time.time())
    scope = bot_id or "main"
    ready: List[int] = []
    for (bid, uid), rec in list(_OWNER_RESUME_WATCH.items()):
        if bid != scope:
            continue
        # N3-29: Only resume chats where the user actually texted while owner was paused
        if bool(rec.get("user_waiting")) and float(rec.get("resume_after") or 0.0) <= now and not is_owner_takeover_active(scope, uid, now_ts=now):
            ready.append(int(uid))
    return ready


def mark_owner_resume_handled(bot_id: Any, user_id: int) -> None:
    if not user_id:
        return
    _OWNER_RESUME_WATCH.pop((bot_id or "main", int(user_id)), None)


def get_human_realism_stats() -> Dict[str, int]:
    """Return live counts of active owner takeovers for /dbhealth diagnostics."""
    now = time.time()
    active_takeovers = sum(1 for ts in _OWNER_TAKEOVER_UNTIL.values() if ts > now)
    return {
        "active_owner_takeovers": active_takeovers,
        "pending_owner_resumes": len(_OWNER_RESUME_WATCH),
        "tracked_bot_dm_sigs": len(_BOT_SENT_SIGS),
        "tracked_group_bot_sent": len(_GROUP_BOT_SENT),
    }


_GROUP_BOT_SENT: Dict[Tuple[Any, int], List[Tuple[str, float]]] = _reg_hr_cache(_HRBoundedDict(max_size=1000), "hr_group_bot_sent")
_GROUP_BOT_SENT_MAX_GROUPS = 300
_GROUP_BOT_SENT_TTL_SEC = 600.0


def record_group_bot_sent(
    bot_id: Any,
    chat_id: Optional[int],
    text: str,
    *,
    now_ts: Optional[float] = None,
) -> None:
    """Remember Anshika's own recent group replies independently of busy group traffic."""
    if not chat_id or not text:
        return
    clean = " ".join(str(text).split()).strip()
    if not clean:
        return
    now = float(now_ts if now_ts is not None else time.time())
    key = (bot_id or "main", int(chat_id))
    bucket = _GROUP_BOT_SENT.setdefault(key, [])
    bucket.append((clean, now))
    cutoff = now - _GROUP_BOT_SENT_TTL_SEC
    bucket[:] = [(t, ts) for (t, ts) in bucket if ts >= cutoff][-12:]
    while len(_GROUP_BOT_SENT) > _GROUP_BOT_SENT_MAX_GROUPS:
        try:
            _GROUP_BOT_SENT.pop(next(iter(_GROUP_BOT_SENT)), None)
        except Exception:
            break


def get_recent_group_bot_replies(
    bot_id: Any,
    chat_id: Optional[int],
    *,
    limit: int = 8,
    now_ts: Optional[float] = None,
) -> List[str]:
    """Return Anshika's own recent replies sent in this group within TTL."""
    if not chat_id:
        return []
    now = float(now_ts if now_ts is not None else time.time())
    key = (bot_id or "main", int(chat_id))
    bucket = _GROUP_BOT_SENT.get(key)
    if not bucket:
        return []
    cutoff = now - _GROUP_BOT_SENT_TTL_SEC
    fresh = [(t, ts) for (t, ts) in bucket if ts >= cutoff]
    if len(fresh) != len(bucket):
        if fresh:
            _GROUP_BOT_SENT[key] = fresh
        else:
            _GROUP_BOT_SENT.pop(key, None)
            return []
    return [t for t, _ in fresh[-max(1, int(limit)):]]


def is_group_member_echo(
    reply_text: str,
    recent_group_context: str,
    *,
    bot_names: Tuple[str, ...] = ("anshika",),
) -> bool:
    """Return True if candidate group reply copies another member's recent group line verbatim/near-verbatim."""
    cand = " ".join(str(reply_text or "").split()).strip()
    if not cand or not recent_group_context:
        return False
    c_tokens = re.findall(r"[a-z0-9\u0900-\u097f]+", cand.lower())
    c_norm = " ".join(c_tokens)
    if len(c_tokens) < 2 and len("".join(c_tokens)) < 6:
        return False
    bot_tags = {b.strip().lower() for b in bot_names if b and b.strip()} | {"anshika"}
    for line in str(recent_group_context).splitlines():
        s = line.strip()
        if not s or s.startswith("[") or ":" not in s:
            continue
        speaker, msg = s.split(":", 1)
        sp_clean = re.sub(r"\(to\s+[^)]*\)", "", speaker, flags=re.IGNORECASE).strip().lower()
        if any(bt in sp_clean for bt in bot_tags):
            continue
        m_clean = " ".join(msg.split()).strip()
        m_tokens = re.findall(r"[a-z0-9\u0900-\u097f]+", m_clean.lower())
        if not m_tokens:
            continue
        if " ".join(m_tokens) == c_norm or _reply_token_similarity(cand, m_clean) >= 0.88:
            return True
    return False
