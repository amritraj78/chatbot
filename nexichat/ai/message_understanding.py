"""Advanced Two-Level Message Understanding & Strict Structured Tagging Engine (Master V2 Parts 1-4)."""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence

from nexichat.ai.intent_classifier import INTENT_TAGS
from nexichat.ai.message_classifier import classify_message_signals

EMOTION_TAGS = frozenset({
    "neutral", "happy", "excited", "sad", "frustrated", "angry", "curious", "confused",
    "worried", "disappointed", "embarrassed", "bored", "uncertain", "playful", "appreciative",
})
SITUATION_TAGS = frozenset({
    "casual_chat", "serious_discussion", "study_discussion", "work_discussion", "daily_routine",
    "personal_discussion", "entertainment", "humourous_exchange", "problem_discussion",
    "achievement_discussion", "emotional_support", "follow_up_discussion", "incomplete_conversation",
    "conversation_closing", "new_topic", "urgent_request",
})
RELATIONSHIP_TAGS = frozenset({"unknown", "acquaintance", "new_friend", "friend", "close_friend", "best_friend"})
COMFORT_TAGS = frozenset({
    "comfortable", "neutral", "cautious", "uncertain", "uncomfortable",
    "boundary_requested", "topic_change_requested",
})
COMPLETENESS_TAGS = frozenset({
    "complete_message", "incomplete_thought", "continuation_expected", "story_in_progress",
    "question_incomplete", "multi_message_burst", "complete_conversation_turn",
})
RESPONSE_STRATEGY_TAGS = frozenset({
    "direct_answer", "friendly_acknowledgement", "supportive_response", "clarification",
    "detailed_explanation", "humorous_response", "short_response", "topic_continuation",
    "polite_boundary", "conversation_ending", "no_response_required",
})
REACTION_TAGS = frozenset({
    "laugh_reaction", "celebration_reaction", "surprise_reaction", "thoughtful_reaction",
    "appreciation_reaction", "empathetic_acknowledgement", "no_reaction",
})


def _filter_allowed(values: Iterable[str], allowed: frozenset[str], default: Optional[str] = None) -> List[str]:
    out: List[str] = []
    for v in values:
        s = str(v or "").strip().lower()
        if s in allowed and s not in out:
            out.append(s)
    if not out and default:
        out.append(default)
    return out


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val) if val is not None and not isinstance(val, bool) else default
    except (TypeError, ValueError):
        return default


def validate_tag_envelope(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Strictly validate a message or turn tag envelope against allowlisted vocabularies."""
    raw = payload if isinstance(payload, dict) else {}
    emotions_clean: List[Dict[str, Any]] = []
    for em in (raw.get("emotion_tags") or []):
        if not isinstance(em, dict):
            continue
        lbl = str(em.get("label") or "").strip().lower()
        if lbl not in EMOTION_TAGS:
            continue
        try:
            conf = float(em.get("confidence", 0.5))
        except (TypeError, ValueError):
            conf = 0.5
        if not math.isfinite(conf):
            conf = 0.5
        ev = str(em.get("evidence") or "inferred_context").strip().lower()
        if ev not in ("explicit_expression", "possible_signal", "inferred_context"):
            ev = "inferred_context"
        emotions_clean.append({"label": lbl, "confidence": round(max(0.0, min(1.0, conf)), 3), "evidence": ev})
    if not emotions_clean:
        emotions_clean = [{"label": "neutral", "confidence": 0.65, "evidence": "inferred_context"}]

    rel = str(raw.get("relationship_tag") or "unknown").strip().lower()
    if rel not in RELATIONSHIP_TAGS:
        rel = "unknown"
    comf = str(raw.get("comfort_tag") or "neutral").strip().lower()
    if comf not in COMFORT_TAGS:
        comf = "neutral"

    rx = raw.get("reaction") if isinstance(raw.get("reaction"), dict) else {}
    try:
        rx_conf = float(rx.get("confidence", 0.0))
    except (TypeError, ValueError):
        rx_conf = 0.0
    if not math.isfinite(rx_conf):
        rx_conf = 0.0
    rx_tag = str(rx.get("tag") or "no_reaction").strip().lower()
    if rx_tag not in REACTION_TAGS:
        rx_tag = "no_reaction"

    return {
        "message_id": _safe_int(raw.get("message_id")),
        "chat_id": _safe_int(raw.get("chat_id")),
        "sender_id": _safe_int(raw.get("sender_id")),
        "intent_tags": _filter_allowed(raw.get("intent_tags") or (), INTENT_TAGS, "unknown_intent"),
        "emotion_tags": emotions_clean,
        "situation_tags": _filter_allowed(raw.get("situation_tags") or (), SITUATION_TAGS, "casual_chat"),
        "relationship_tag": rel,
        "comfort_tag": comf,
        "completeness_tags": _filter_allowed(raw.get("completeness_tags") or (), COMPLETENESS_TAGS, "complete_message"),
        "response_strategy": _filter_allowed(raw.get("response_strategy") or (), RESPONSE_STRATEGY_TAGS, "short_response"),
        "reaction": {
            "tag": rx_tag,
            "candidate": str(rx.get("candidate") or ""),
            "confidence": round(max(0.0, min(1.0, rx_conf)), 3),
            "appropriate": bool(rx.get("appropriate", False)),
        },
        "language": str(raw.get("language") or "hinglish").strip().lower(),
        "message_timestamp": raw.get("message_timestamp"),
    }


MAX_UNDERSTANDING_INPUT_CHARS = 4000


def classify_message(
    text: str,
    *,
    message_id: int = 0,
    chat_id: int = 0,
    sender_id: int = 0,
    relationship_level: str = "unknown",
    comfort_state: str = "neutral",
    language: str = "hinglish",
    timestamp: Optional[float] = None,
    has_prior_story_open: bool = False,
    history_matches: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Produce strictly validated message-level understanding & metadata tags for one Telegram message."""
    signals = classify_message_signals(
        text,
        relationship_level=relationship_level,
        comfort_state=comfort_state,
        has_prior_story_open=has_prior_story_open,
        history_matches=history_matches,
    )
    return validate_tag_envelope({
        "message_id": message_id,
        "chat_id": chat_id,
        "sender_id": sender_id,
        "intent_tags": signals["intent_tags"],
        "emotion_tags": signals["emotion_tags"],
        "situation_tags": signals["situation_tags"],
        "relationship_tag": signals["relationship_tag"],
        "comfort_tag": signals["comfort_tag"],
        "completeness_tags": signals["completeness_tags"],
        "response_strategy": signals["response_strategy"],
        "reaction": signals["reaction"],
        "language": language,
        "message_timestamp": timestamp,
    })


def classify_conversation_turn(
    messages: Sequence[Dict[str, Any]],
    *,
    chat_id: int = 0,
    sender_id: int = 0,
    relationship_level: str = "unknown",
    comfort_state: str = "neutral",
    language: str = "hinglish",
    history_matches: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Perform two-level classification: per-message tags + aggregated conversation-turn tags & reaction target."""
    msg_tags: List[Dict[str, Any]] = []
    story_opened = False
    for m in messages or ():
        txt = str(m.get("text") or "")
        mt = classify_message(
            txt,
            message_id=int(m.get("message_id") or 0),
            chat_id=int(m.get("chat_id") or chat_id),
            sender_id=int(m.get("sender_id") or sender_id),
            relationship_level=relationship_level,
            comfort_state=comfort_state,
            language=language,
            timestamp=m.get("ts"),
            has_prior_story_open=story_opened,
            history_matches=history_matches,
        )
        if "story_opening" in mt["intent_tags"]:
            story_opened = True
        msg_tags.append(mt)

    combined = ". ".join(str(m.get("text") or "").strip() for m in (messages or ()) if str(m.get("text") or "").strip())
    latest_mid = int(msg_tags[-1]["message_id"]) if msg_tags else 0
    turn_tag = classify_message(
        combined,
        message_id=latest_mid,
        chat_id=chat_id,
        sender_id=sender_id,
        relationship_level=relationship_level,
        comfort_state=comfort_state,
        language=language,
        timestamp=messages[-1].get("ts") if messages else None,
        has_prior_story_open=story_opened and len(msg_tags) > 1,
        history_matches=history_matches,
    )
    if len(msg_tags) > 1:
        comp = list(turn_tag["completeness_tags"])
        if "multi_message_burst" not in comp:
            comp.append("multi_message_burst")
        if "incomplete_thought" in comp and any("story_conclusion" in mt["intent_tags"] or "humour" in mt["intent_tags"] for mt in msg_tags):
            comp = [c for c in comp if c != "incomplete_thought"]
            comp.append("complete_conversation_turn")
        turn_tag["completeness_tags"] = _filter_allowed(comp, COMPLETENESS_TAGS, "complete_conversation_turn")

    serious_turn = any(
        s in turn_tag["situation_tags"] for s in ("serious_discussion", "problem_discussion", "emotional_support")
    ) or turn_tag["comfort_tag"] in ("uncomfortable", "boundary_requested", "topic_change_requested")
    target_mid = latest_mid
    best_rx = {"tag": "no_reaction", "candidate": "", "confidence": 0.0, "appropriate": False}
    if not serious_turn:
        for mt in msg_tags:
            rx = mt["reaction"]
            if rx["appropriate"] and rx["confidence"] >= best_rx["confidence"]:
                best_rx = dict(rx)
                target_mid = mt["message_id"] or latest_mid
    turn_tag["reaction"] = best_rx
    return {
        "combined_text": combined,
        "message_tags": msg_tags,
        "turn_tag": turn_tag,
        "reaction_target_message_id": target_mid,
    }
