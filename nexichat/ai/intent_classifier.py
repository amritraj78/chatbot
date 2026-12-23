"""Dedicated Multi-Label Intent & Conversational Purpose Classifier (Master V2 Part 1)."""

from __future__ import annotations

import re
from typing import Any, Dict, List

INTENT_TAGS = frozenset({
    "greeting", "farewell", "question", "request", "information_sharing", "personal_update",
    "story_opening", "story_continuation", "story_conclusion", "joke", "humour", "teasing",
    "compliment", "appreciation", "apology", "disagreement", "correction", "clarification",
    "complaint", "concern", "emotional_sharing", "support_seeking", "advice_seeking",
    "achievement", "celebration", "invitation", "topic_change", "acknowledgement",
    "confirmation", "rejection", "multi_question", "conversation_ending", "unknown_intent",
})

_GREETING_RE = re.compile(r"^(?:hii+|hey+|hello|namaste|good\s+(?:morning|afternoon|evening)|yo+|sup)\b", re.I)
_FAREWELL_RE = re.compile(r"\b(?:bye+|good\s*night|goodnight|gn\b|tata|kal\s+milte|baad\s+me\s+baat)\b", re.I)
_STORY_OPEN_RE = re.compile(r"\b(?:ek\s+baat\s+(?:hui|bataun|batao|sun)|aaj\s+(?:kya\s+hua|ek\s+baat|pata\s+hai)|guess\s+what|suno\s+na)\b", re.I)
_STORY_CONT_RE = re.compile(r"^(?:fir|phir|uske\s+baad|aur\s+fir|then|and\s+then)\b", re.I)
_HUMOUR_RE = re.compile(r"(?:😂|🤣|😆|\b(?:haha+|hehe+|lmao|lol|joke|funny|mazaak|has[ia])\b)", re.I)
_ACHIEVE_RE = re.compile(
    r"\b(?:pass\s+ho\s+gay[ai]|top\s+(?:kiya|kar\s+gay[ai])|selected|selection\s+ho\s+gaya|"
    r"got\s+the\s+job|job\s+lag\s+gay[ai]|interview\s+clear|won\b|jeeta|jeeti|placed|"
    r"promoted|scored\s+9|cleared\s+(?:jee|neet|exam))\b",
    re.I,
)
_SERIOUS_RE = re.compile(
    r"\b(?:problem\s+ho\s+gayi|tension|stress|depress|breakup|fail\s+ho|accident|hospital|"
    r"daant\s+diya|bimar|ro\s+raha|cry|scared|anxious|pareshan|issue\s+aa)\b",
    re.I,
)
_APPRECIATE_RE = re.compile(r"\b(?:thank\s*you|thanks|shukriya|dhanyawad|helpful|nice\s+advice|appreciate)\b", re.I)
_APOLOGY_RE = re.compile(r"\b(?:sorry|maaf\s+kar|my\s+bad|galti\s+ho\s+gayi)\b", re.I)
_CORRECTION_RE = re.compile(r"\b(?:nhi\s+maine\s+ye\s+nhi|actually\s+i\s+meant|galat\s+samajh|nahi\s+mera\s+matlab)\b", re.I)
_TOPIC_CHANGE_RE = re.compile(r"\b(?:waise|by\s+the\s+way|btw|chhodo\s+ye|ek\s+aur\s+baat|aur\s+batao)\b", re.I)
_ACK_ONLY_RE = re.compile(r"^(?:ok+|okk+|hm+|hmm+|haan+|hn+|theek\s+hai|thik\s+hai|achha+|sahi\s+hai)[\s.!]*$", re.I)
_ADVICE_RE = re.compile(r"\b(?:kya\s+karu|kya\s+karun|suggest|advice|batao\s+na\s+kya|should\s+i)\b", re.I)
_COMPLIMENT_RE = re.compile(r"\b(?:cute|sweet|smart|pyari|mast\s+baat|accha\s+bolti|bahut\s+acchi)\b", re.I)
_REQUEST_RE = re.compile(r"\b(?:please|plz|bata\s+do|help\s+kar|samjha\s+do|bhej\s+do)\b", re.I)
_INVITE_RE = re.compile(r"\b(?:chalein|chaloge|saath\s+me|join\s+karo|milte\s+hain)\b", re.I)
_Q_START_RE = re.compile(r"^(?:kya|kyu|kyun|kaise|kab|kahan|kaun|who|what|why|how|when|where)\b", re.I)


def classify_intents(text: str, *, has_prior_story_open: bool = False) -> Dict[str, Any]:
    """Identify multi-label intents and conversational purpose metadata for a single message."""
    t = " ".join(str(text or "").split()).strip()
    intents: List[str] = []
    q_count = t.count("?")

    is_serious = bool(_SERIOUS_RE.search(t))
    is_humour = bool(_HUMOUR_RE.search(t))
    is_achieve = bool(_ACHIEVE_RE.search(t))

    if _GREETING_RE.search(t) and len(t.split()) <= 5:
        intents.append("greeting")
    if _FAREWELL_RE.search(t):
        intents.extend(["farewell", "conversation_ending"])
    if _ACK_ONLY_RE.match(t):
        intents.append("acknowledgement")
    if _STORY_OPEN_RE.search(t):
        intents.extend(["story_opening", "personal_update"])
    elif has_prior_story_open and (len(t.split()) <= 5 or _STORY_CONT_RE.match(t)) and not is_serious and not is_humour and not is_achieve:
        intents.append("story_continuation")
    elif has_prior_story_open:
        intents.extend(["story_conclusion", "personal_update"])

    if q_count >= 2:
        intents.extend(["question", "multi_question"])
    elif q_count == 1 or _Q_START_RE.match(t):
        intents.append("question")

    if is_humour:
        intents.append("humour")
    if is_achieve and not is_serious:
        intents.extend(["achievement", "celebration"])
    if is_serious:
        intents.extend(["emotional_sharing", "concern"])
    if _ADVICE_RE.search(t):
        intents.append("advice_seeking")
    if _REQUEST_RE.search(t):
        intents.append("request")
    if _APPRECIATE_RE.search(t):
        intents.append("appreciation")
    if _COMPLIMENT_RE.search(t):
        intents.append("compliment")
    if _APOLOGY_RE.search(t):
        intents.append("apology")
    if _CORRECTION_RE.search(t):
        intents.append("correction")
    if _TOPIC_CHANGE_RE.search(t):
        intents.append("topic_change")
    if _INVITE_RE.search(t):
        intents.append("invitation")

    deduped = []
    for tag in intents:
        if tag in INTENT_TAGS and tag not in deduped:
            deduped.append(tag)
    if not deduped:
        deduped = ["information_sharing"]

    return {
        "intent_tags": deduped,
        "question_count": q_count,
        "is_serious": is_serious,
        "is_humour": is_humour,
        "is_achievement": is_achieve,
        "is_story_open": "story_opening" in deduped,
        "is_story_continuation": "story_continuation" in deduped,
        "is_topic_change": "topic_change" in deduped,
        "requires_answer": "question" in deduped or "request" in deduped or "advice_seeking" in deduped,
        "requires_acknowledgement": "acknowledgement" in deduped or "personal_update" in deduped or "achievement" in deduped,
    }
