"""Confidence-Scored Conversational Emotion Detector (Part 5)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

EMOTION_LABELS = (
    "happy",
    "sad",
    "excited",
    "frustrated",
    "angry",
    "confused",
    "curious",
    "worried",
    "embarrassed",
    "bored",
    "disappointed",
    "neutral",
    "uncertain",
)

_AMBIGUOUS_SHORT_RE = re.compile(
    r"^(?:haan\s+theek\s+hai|haan\s+thik\s+hai|theek\s+hai|thik\s+hai|haan+|ok+|okk+|kk|hm+|hmm+|acha+|achha|sahi\s+hai)[.!,\s]*$",
    re.IGNORECASE,
)

_EXPLICIT_RULES: Tuple[Tuple[str, re.Pattern[str], float, str], ...] = (
    ("angry", re.compile(r"\b(?:gussa|angry|furious|irritated|dimag\s+kharab|bakwas\s+band|hate)\b|😡|🤬", re.I), 0.90, "calm_assertive"),
    ("sad", re.compile(r"\b(?:i\s+am\s+sad|bahut\s+udaas|udaas\s+hu|sad\s+hu|dil\s+toot|depressed|rona\s+aa|heartbroken|dukh)\b|😭|😢|💔", re.I), 0.90, "warm_supportive"),
    ("excited", re.compile(r"\b(?:so\s+excited|yay+|woohoo|pass\s+ho\s+gaya|selected|jeet\s+gaye|maza\s+aa\s+gaya)\b|🥳|🎉|🤩", re.I), 0.88, "enthusiastic"),
    ("worried", re.compile(r"\b(?:worried|tension\s+ho\s+rahi|dar\s+lag|nervous|anxious|scared|pareshan)\b|😰|😟", re.I), 0.86, "reassuring"),
    ("frustrated", re.compile(r"\b(?:frustrated|thak\s+gaya\s+hu|thak\s+gayi\s+hu|tang\s+aa\s+gaya|kuch\s+nhi\s+ho\s+raha)\b|😤|😩", re.I), 0.84, "patient_supportive"),
    ("confused", re.compile(r"\b(?:confused|samajh\s+nahi\s+aa|kya\s+karu\s+samajh|pata\s+nhi\s+kya)\b|😕|🤔", re.I), 0.82, "clear_helpful"),
    ("disappointed", re.compile(r"\b(?:disappointed|bura\s+laga|expect\s+nhi\s+tha|haar\s+gaya|fail\s+ho)\b|😞|😔", re.I), 0.82, "gentle_supportive"),
    ("embarrassed", re.compile(r"\b(?:embarrassed|sharam\s+aa|awkward\s+lag|sharma\s+gaya)\b|🙈|😳", re.I), 0.80, "light_warm"),
    ("bored", re.compile(r"\b(?:bored|bore\s+ho\s+raha|bore\s+ho\s+rahi|kuch\s+karne\s+ko\s+nhi|timepass)\b|🥱", re.I), 0.82, "playful"),
    ("happy", re.compile(r"\b(?:happy|khush|mast\s+din|achha\s+lag\s+raha|bahut\s+badiya)\b|😊|😄|✨", re.I), 0.84, "warm_friendly"),
)

_CURIOUS_RE = re.compile(r"\?|^\s*(?:kaise|kyun|kyu|kya|kab|kahan|kaun|why|how|what|where|when)\b", re.I)


def detect_emotion_context(
    text: str,
    *,
    recent_history: Optional[List[Dict[str, Any]]] = None,
    conversation_context: str = "casual",
) -> Dict[str, Any]:
    """
    Detect conversational emotion with confidence & evidence classification.
    Short ambiguous phrases like 'Haan theek hai.' stay 'uncertain' instead of guessing sadness/anger.
    """
    raw = (text or "").strip()
    if not raw:
        return {
            "detected_emotion": "neutral",
            "confidence": 0.50,
            "evidence_type": "ambiguous_text",
            "conversation_context": conversation_context,
            "recommended_tone": "neutral",
        }

    if _AMBIGUOUS_SHORT_RE.match(raw):
        return {
            "detected_emotion": "uncertain",
            "confidence": 0.45,
            "evidence_type": "ambiguous_text",
            "conversation_context": conversation_context,
            "recommended_tone": "neutral",
        }

    for label, pat, conf, tone in _EXPLICIT_RULES:
        if pat.search(raw):
            return {
                "detected_emotion": label,
                "confidence": conf,
                "evidence_type": "explicit_expression",
                "conversation_context": conversation_context,
                "recommended_tone": tone,
            }

    if _CURIOUS_RE.search(raw):
        return {
            "detected_emotion": "curious",
            "confidence": 0.72,
            "evidence_type": "possible_signal",
            "conversation_context": conversation_context,
            "recommended_tone": "clear_engaged",
        }

    # Lightly infer from immediate previous turn ONLY if recent turn is right before now
    if recent_history:
        for prev in reversed(recent_history[-2:]):
            if prev.get("role") == "user" and prev.get("text"):
                pt = str(prev.get("text") or "")
                for label, pat, _, tone in _EXPLICIT_RULES[:5]:
                    if pat.search(pt):
                        return {
                            "detected_emotion": label,
                            "confidence": 0.55,
                            "evidence_type": "context_inferred",
                            "conversation_context": conversation_context,
                            "recommended_tone": tone,
                        }
                break

    return {
        "detected_emotion": "neutral",
        "confidence": 0.70,
        "evidence_type": "possible_signal",
        "conversation_context": conversation_context,
        "recommended_tone": "neutral",
    }
