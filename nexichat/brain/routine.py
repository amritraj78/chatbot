"""NexiCore v4.0 Micro-Module — IST Daily Routine Learner & Time-of-Day Habit Extractor."""

from __future__ import annotations

import math
import re
import time
from typing import Dict, Optional, Tuple

_IST_OFFSET_SECONDS = 5 * 3600 + 30 * 60

_TIME_BUCKET_EXPLICIT_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("morning", re.compile(r"\b(subah|savere|morning|breakfast|nasta|nashta|6\s*baje|7\s*baje|8\s*baje|9\s*baje|10\s*baje|11\s*baje)\b", re.IGNORECASE)),
    ("afternoon", re.compile(r"\b(dopahar|afternoon|lunch|12\s*baje|1\s*baje|2\s*baje|3\s*baje|4\s*baje)\b", re.IGNORECASE)),
    ("evening", re.compile(r"\b(shaam|sham|evening|5\s*baje|6\s*pm|7\s*pm|8\s*pm)\b", re.IGNORECASE)),
    ("night", re.compile(r"\b(raat|night|dinner|sone|9\s*pm|10\s*pm|11\s*pm|12\s*am|late\s+night)\b", re.IGNORECASE)),
)

_DAILY_ACTIVITY_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("school", re.compile(r"\b(school\s+ja|school\s+mein|school\s+se)\b", re.IGNORECASE)),
    ("college", re.compile(r"\b(college\s+ja|college\s+mein|college\s+se|lecture)\b", re.IGNORECASE)),
    ("coaching", re.compile(r"\b(coaching|tuition|tution|class\s+ja|class\s+mein)\b", re.IGNORECASE)),
    ("office", re.compile(r"\b(office|job\s+pe|work\s+from|shift\s+hai|meeting\s+hai)\b", re.IGNORECASE)),
    ("gym", re.compile(r"\b(gym|workout|exercise|running\s+pe)\b", re.IGNORECASE)),
    ("cricket", re.compile(r"\b(cricket|football|khelne\s+ja|ground\s+pe)\b", re.IGNORECASE)),
    ("study", re.compile(r"\b(padhai|padh\s+rah|revise|notes\s+bana|mock\s+test|homework)\b", re.IGNORECASE)),
    ("sleep", re.compile(r"\b(sone\s+ja|so\s+jata|so\s+jati|uth\s+gaya|uthta\s+hu)\b", re.IGNORECASE)),
)

ROUTINE_CHECKIN_TEMPLATES: Dict[str, str] = {
    "school": "school se wapas aa gaye kya aaj kaisa raha din",
    "college": "college ki classes khatam ho gayi kya aaj",
    "coaching": "coaching se free ho gaye kya aaj kya padhaya",
    "office": "office ka kaam khatam hua kya aaj zyada load tha",
    "gym": "gym ho aaye kya aaj workout kaisa raha",
    "cricket": "khel ke aa gaye kya aaj maza aaya ground pe",
    "study": "padhai kaisi chal rahi hai abhi thoda break liya kya",
    "sleep": "aaj abhi tak jage hue ho sone ka time ho gaya na",
}


def get_ist_time_bucket(ts: Optional[float] = None) -> str:
    """Return IST time-of-day bucket: morning (5-11), afternoon (12-16), evening (17-20), night (21-4)."""
    try:
        t = time.time() if ts is None else float(ts)
        if not math.isfinite(t):
            t = time.time()
        ist_hour = time.gmtime(t + _IST_OFFSET_SECONDS).tm_hour
    except (OverflowError, OSError, TypeError, ValueError):
        ist_hour = time.gmtime(time.time() + _IST_OFFSET_SECONDS).tm_hour
    if 5 <= ist_hour <= 11:
        return "morning"
    if 12 <= ist_hour <= 16:
        return "afternoon"
    if 17 <= ist_hour <= 20:
        return "evening"
    return "night"


_NEG_ROUTINE_RE = re.compile(
    r"\b(nahi|nhi|naa|mat|not|never|don'?t|didn'?t|won'?t|band|chhod|skip|skipped|miss|missed)\b",
    re.IGNORECASE,
)


def extract_daily_routine_signals(text: str, *, now_ts: Optional[float] = None) -> Dict[str, str]:
    """Detect what activity the user does at which IST time bucket from natural Hinglish/English chat."""
    txt = str(text or "").strip()
    if not txt:
        return {}
    found: Dict[str, str] = {}
    default_bucket = get_ist_time_bucket(now_ts)
    clauses = re.split(r"\b(?:aur|and|phir|fir|lekin)\b|[,;.]", txt, flags=re.IGNORECASE)
    for clause in clauses:
        cl = clause.strip()
        if not cl or _NEG_ROUTINE_RE.search(cl):
            continue
        bucket = default_bucket
        for bname, bpat in _TIME_BUCKET_EXPLICIT_PATTERNS:
            if bpat.search(cl):
                bucket = bname
                break
        for act_name, apat in _DAILY_ACTIVITY_PATTERNS:
            if apat.search(cl):
                found[bucket] = act_name
                break
    return found
