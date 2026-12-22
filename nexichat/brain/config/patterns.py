"""NexiCore v4.0 Config Micro-Module — Privacy, Mood, Family, Routine & Curiosity Patterns."""

from __future__ import annotations

import re
from typing import Dict, Tuple

from nexichat.brain.config.env_tuning import _env_float

_PRIVATE_STRANGER_LEAK_RE = re.compile(
    r"\b(chamoli|uttarakhand|class\s*12|12th\s+class|18\s*saal|17\s*saal|"
    r"9\d{9}|8\d{9}|7\d{9}|6\d{9})\b",
    re.IGNORECASE,
)

_STAGE_RANK: Dict[str, int] = {
    "new": 0,
    "acquaintance": 1,
    "friendly": 2,
    "close_bestie": 3,
}

_MOOD_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("sad", re.compile(r"\b(sad|udaas|depressed|breakup|rona|dil\s+toot|akela|hurt|low\s+feel)\b", re.IGNORECASE)),
    ("angry", re.compile(r"\b(gussa|angry|irritate|dimag\s+kharab|bakwas|pagal\s+ho)\b", re.IGNORECASE)),
    ("tired", re.compile(r"\b(thak\s+gaya|thak\s+gayi|neend|sleepy|tired|exhausted|bore\s+ho)\b", re.IGNORECASE)),
    ("happy", re.compile(r"\b(khush|happy|maza\s+aa|party|pass\s+ho|jeet\s+gaya|awesome|mast\s+hu)\b", re.IGNORECASE)),
)



_ROUTINE_TOPIC_COOLDOWNS: Dict[str, float] = {
    "meal": _env_float("NEXI_MEAL_COOLDOWN_HOURS", 4.5, low=1.0, high=12.0) * 3600.0,       # 4.5h lock: lunch ke 1h baad dubara "khana khaya?" nahi puchegi
    "chai": 4.0 * 3600.0,       # 4h lock
    "sleep": 6.0 * 3600.0,      # 6h lock
    "study_work": 4.0 * 3600.0, # 4h lock
    "kkrh": 1.5 * 3600.0,       # 1.5h lock: no "kya kar rahe ho?" spam
    "kaise_ho": 3.0 * 3600.0,   # 3h lock
    "city": 30.0 * 86400.0,     # 30d lock: ek baar city pata chal gayi toh dubara nahi puchegi
    "name": 30.0 * 86400.0,     # 30d lock
}

_ROUTINE_TOPIC_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("meal", re.compile(r"\b(khana\s+kha\w*|khana\s+hua|lunch|dinner|breakfast|nasta|nashta|bhojan|roti\s+kha\w*|dal\s+chawal|kha\s+liya|kha\s+li|khaye\s+ho)\b", re.IGNORECASE)),
    ("chai", re.compile(r"\b(chai\s+p[ei]\w*|coffee\s+p[ei]\w*|tea\s+p[ei]\w*|chai\s+hua)\b", re.IGNORECASE)),
    ("sleep", re.compile(r"\b(so\s+rah[aei]\w*|sone\s+ja\w*|neend\s+aa\w*|so\s+gaye|soye\s+nahi|good\s+night|shubh\s+ratri)\b", re.IGNORECASE)),
    ("study_work", re.compile(r"\b(padhai|padh\s+rah\w*|exam\s+ki|coaching|school\s+gay\w*|college\s+gay\w*|office\s+ka)\b", re.IGNORECASE)),
    ("kkrh", re.compile(r"\b(kya\s+kar\s+rah[aei]\w*|kkrh|kya\s+chal\s+raha|kya\s+ho\s+raha)\b", re.IGNORECASE)),
    ("kaise_ho", re.compile(r"\b(kaise\s+ho|kaisi\s+ho|kya\s+haal|sab\s+theek\s+hai\s+na|sab\s+badhiya)\b", re.IGNORECASE)),
    ("city", re.compile(r"\b(kahan\s+se\s+ho|kaha\s+se\s+ho|kidhar\s+se\s+ho|kaun\s+se\s+shehar|kis\s+city|rehne\s+wal\w*)\b", re.IGNORECASE)),
    ("name", re.compile(r"\b(tumhara\s+naam|apna\s+naam|aapka\s+naam|what\s+is\s+your\s+name|naam\s+kya\s+hai)\b", re.IGNORECASE)),
)

_CITY_EXTRACT_RE = re.compile(
    r"\b(?:main|mai|mein|me|i\s+am|i'm)?\s*([a-z]{3,20})\s+(?:se\s+hu|se\s+hoon|se\s+hun|mein\s+rehta|me\s+rehta|mein\s+rehti|me\s+rehti)\b",
    re.IGNORECASE,
)
_BARE_CITY_RE = re.compile(
    r"\b(patna|new\s+delhi|delhi|mumbai|kolkata|lucknow|jaipur|chamoli|dehradun|"
    r"pune|bangalore|bengaluru|hyderabad|chennai|noida|gurgaon|gurugram|varanasi|"
    r"kanpur|indore|bhopal|ranchi|nagpur|surat|ahmedabad|chandigarh|agra|gaya|kota|guwahati|shimla)\b",
    re.IGNORECASE,
)
_CITY_STOPWORDS = {"bahut", "bohot", "kal", "aaj", "yahan", "wahan", "ghar", "school", "college", "office", "tab", "kab", "abhi", "pehle", "baad", "din", "raat", "subah", "shaam"}

_STUDY_EXTRACT_RE = re.compile(
    r"\b(jee|neet|upsc|ssc|b\.?tech|bca|mca|mbbs|bcom|bsc|ba\b|mba|diploma|inter(?:mediate)?|matric|10th|11th|12th|class\s*1[012]|graduation|job|coding)\b",
    re.IGNORECASE,
)

_MEAL_ITEM_RE = re.compile(
    r"\b(dal\s+chawal|roti\s+sab[jz]i|sab[jz]i|pharate|paratha|roti|chawal|paneer|biryani|maggi|pasta|pizza|poha|dosa|idli|momos|khichd?i|chicken|chole|rajma|lunch|dinner|breakfast|nashta)\b",
    re.IGNORECASE,
)

_FOLLOWUP_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("exam", re.compile(r"\b(kal\s+(?:mera\s+)?exam|aaj\s+(?:mera\s+)?exam|test\s+hai|paper\s+hai|result\s+aa)\b", re.IGNORECASE)),
    ("health_check", re.compile(r"\b(bukhar|fever|tabiyat\s+kharab|sar\s+dard|headache|cold\s+ho|doctor\s+ke\s+paas|bimar)\b", re.IGNORECASE)),
    ("match_event", re.compile(r"\b(match\s+dekh|movie\s+dekh|trip\s+pe|shaadi\s+mein|function\s+mein)\b", re.IGNORECASE)),
    ("busy_later", re.compile(r"\b(shaam\s+ko\s+baat|baad\s+mein\s+baat|thodi\s+der\s+mein\s+aata|abhi\s+busy\s+hu)\b", re.IGNORECASE)),
)

_FAMILY_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("mummy", re.compile(r"\b(mummy|maa|mom|ammi)\b", re.IGNORECASE)),
    ("papa", re.compile(r"\b(papa|dad|abbu|pitaji)\b", re.IGNORECASE)),
    ("bhai", re.compile(r"\b(bhai|bhaiya|brother|bro)\b", re.IGNORECASE)),
    ("behen", re.compile(r"\b(behen|bahan|didi|sister|sis)\b", re.IGNORECASE)),
)




from nexichat.brain.routine import (
    ROUTINE_CHECKIN_TEMPLATES as _ROUTINE_CHECKIN_TEMPLATES,
    extract_daily_routine_signals,
    get_ist_time_bucket,
)

_TINY_NOISE_RE = re.compile(
    r"^(?:h+m+|o+k+|okay+|ha+n+|ac+ha+|ach+a+|ya+r+|lo+l+|ha+ha+|he+he+|ye+s+|no+|np|nice|cool|good|bye+|gn|gm|👍|❤️|😂|🙂|😊)[!.,?\s]*$",
    re.IGNORECASE,
)

_TRUSTED_NATURAL_CURIOSITY: Tuple[Tuple[str, str], ...] = (
    ("family_home", "waise tumhare ghar mein sab kya kar rahe hain abhi"),
    ("family_parents", "mummy papa kaise hain aaj sab theek hai na ghar pe"),
    ("daily_plan", "aaj shaam ka ya baaki din ka kya plan hai tumhara"),
    ("family_siblings", "tumhare bhai behen kya kar rahe hain abhi"),
    ("study_work", "padhai ya kaam kaisa chal raha hai aajkal"),
)

