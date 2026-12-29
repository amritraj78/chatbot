"""Lightweight, low-CPU runtime helpers extracted from nexichat.ai.engine."""

from nexichat.ai.runtime.human_naturalness import (
    compute_topic_overlap_score,
    normalize_extra_hinglish,
    polish_human_girl_reply,
    sanitize_chat_reply_persona,
    strip_robotic_openers,
)
from nexichat.ai.runtime.lang_detect import detect_language

__all__ = [
    "compute_topic_overlap_score",
    "detect_language",
    "normalize_extra_hinglish",
    "polish_human_girl_reply",
    "sanitize_chat_reply_persona",
    "strip_robotic_openers",
]
