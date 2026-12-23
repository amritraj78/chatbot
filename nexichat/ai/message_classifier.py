"""Dedicated Multi-Label Message Classifier (Master V2 Part 1 & Part 2)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from nexichat.ai.intent_classifier import classify_intents

_SURPRISE_RE = re.compile(r"\b(?:shocked|unbelievable|sachi\s+mein|seriously\??|no\s+way|kya\s+bol\s+rahe|OMG|wtf)\b", re.I)
_BOUNDARY_RE = re.compile(
    r"\b(?:stop\s+(?:asking|reacting|this)|chhodo\s+ye\s+topic|change\s+the\s+topic|"
    r"mat\s+pucho|uncomfortable|personal\s+hai|reaction\s+mat\s+do)\b",
    re.I,
)
_STUDY_RE = re.compile(r"\b(?:college|school|exam|teacher|maths|physics|chemistry|jee|neet|assignment|syllabus|padhai|class)\b", re.I)
_WORK_RE = re.compile(r"\b(?:office|boss|meeting|salary|client|project|deadline|interview|job)\b", re.I)
_INCOMPLETE_RE = re.compile(
    r"^(?:ek\s+baat\s+bataun|suno\s+na|aaj\s+ek\s+baat\s+hui|college\s+mein|office\s+mein|"
    r"pata\s+hai|wait(?:\s+a\s+sec|\s+ek\s+min)?|ruko(?:\s+ek\s+min|\s+thoda|\s+jara)?)[\s.!?]*$",
    re.I,
)


def classify_message_signals(
    text: str,
    *,
    relationship_level: str = "unknown",
    comfort_state: str = "neutral",
    has_prior_story_open: bool = False,
    history_matches: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Classify intents, emotions, situations, completeness, comfort, strategy, and reaction candidate."""
    t = " ".join(str(text or "").split()).strip()
    intent_info = classify_intents(t, has_prior_story_open=has_prior_story_open)
    intents: List[str] = list(intent_info["intent_tags"])
    is_serious = bool(intent_info["is_serious"])
    is_humour = bool(intent_info["is_humour"])
    is_achieve = bool(intent_info["is_achievement"])
    is_boundary = bool(_BOUNDARY_RE.search(t))

    situations: List[str] = []
    completeness: List[str] = []
    strategies: List[str] = []
    emotions: List[Dict[str, Any]] = []

    if "greeting" in intents:
        strategies.append("short_response")
    if "farewell" in intents:
        situations.append("conversation_closing")
        strategies.append("conversation_ending")
    if "acknowledgement" in intents:
        emotions.append({"label": "uncertain", "confidence": 0.55, "evidence": "possible_signal"})
        strategies.append("short_response")
    if "story_opening" in intents:
        completeness.extend(["incomplete_thought", "continuation_expected"])
        situations.append("daily_routine")
    elif "story_continuation" in intents:
        completeness.extend(["incomplete_thought", "story_in_progress"])
    elif "story_conclusion" in intents:
        completeness.append("complete_message")

    if "multi_question" in intents:
        strategies.append("detailed_explanation")
    elif "question" in intents:
        strategies.append("direct_answer")

    if is_humour and not is_serious:
        situations.append("humourous_exchange")
        emotions.append({"label": "playful", "confidence": 0.82, "evidence": "explicit_expression"})
        strategies.append("humorous_response")
    if is_achieve and not is_serious:
        situations.append("achievement_discussion")
        emotions.append({"label": "excited", "confidence": 0.86, "evidence": "explicit_expression"})
        strategies.append("friendly_acknowledgement")
    if is_serious:
        situations.extend(["serious_discussion", "problem_discussion", "emotional_support"])
        emotions.append({"label": "worried", "confidence": 0.84, "evidence": "explicit_expression"})
        strategies.append("supportive_response")
    if "appreciation" in intents:
        emotions.append({"label": "appreciative", "confidence": 0.85, "evidence": "explicit_expression"})
    if "correction" in intents:
        strategies.append("clarification")
    if "topic_change" in intents:
        situations.append("new_topic")
    if _STUDY_RE.search(t):
        situations.append("study_discussion")
    if _WORK_RE.search(t):
        situations.append("work_discussion")
    if history_matches:
        situations.append("follow_up_discussion")
    if _INCOMPLETE_RE.match(t) and "incomplete_thought" not in completeness:
        completeness.extend(["incomplete_thought", "continuation_expected"])
        situations.append("incomplete_conversation")
        strategies.append("clarification")
    if not completeness:
        completeness.append("complete_message")

    effective_comfort = "boundary_requested" if is_boundary else comfort_state
    if is_boundary:
        strategies = ["polite_boundary"]

    rx = {"tag": "no_reaction", "candidate": "", "confidence": 0.0, "appropriate": False}
    if not is_serious and not is_boundary and "greeting" not in intents:
        if is_achieve:
            rx = {"tag": "celebration_reaction", "candidate": "🎉", "confidence": 0.86, "appropriate": True}
        elif is_humour:
            rx = {"tag": "laugh_reaction", "candidate": "😂", "confidence": 0.82, "appropriate": True}
        elif _SURPRISE_RE.search(t):
            rx = {"tag": "surprise_reaction", "candidate": "😮", "confidence": 0.72, "appropriate": True}
        elif "appreciation" in intents:
            rx = {"tag": "appreciation_reaction", "candidate": "👍", "confidence": 0.75, "appropriate": True}

    return {
        "intent_tags": intents,
        "emotion_tags": emotions,
        "situation_tags": situations or ["casual_chat"],
        "relationship_tag": relationship_level,
        "comfort_tag": effective_comfort,
        "completeness_tags": completeness,
        "response_strategy": strategies or ["friendly_acknowledgement"],
        "reaction": rx,
        "purpose": intent_info,
    }
