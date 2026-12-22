"""Compact Structured Decision Engine & Safe AI Output Validator (Parts 6 & 15)."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

from nexichat.ai.context_analyzer import analyze_turn_context, sanitize_prompt_injection_text
from nexichat.ai.personality_engine import build_personality_directive, get_active_personality_profile
from nexichat.ai.relationship_engine import get_relationship_behavior_rules

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")
_REQUIRED_ENVELOPE_FIELDS = (
    "intent",
    "topic",
    "emotion",
    "relationship",
    "comfort_state",
    "language",
    "reply_style",
    "reply_length",
    "retrieved_memory_ids",
    "needs_clarification",
    "response",
)


def build_decision_state(
    user_id: int,
    user_text: str,
    *,
    chat_id: int = 0,
    include_dm: bool = True,
    bot_id: Optional[Any] = None,
    recent_history: Optional[Any] = None,
    known_topics: Optional[Any] = None,
    known_facts: Optional[Any] = None,
    user_pref_length: str = "auto",
    is_question_mode: bool = False,
    now_ts: Optional[float] = None,
    persist: bool = True,
    is_group: bool = False,
    sender_name: str = "User",
    quoted_sender_name: str = "",
    attachment_type: str = "",
    mentioned_bot: bool = True,
    is_reply_to_bot: bool = False,
) -> Dict[str, Any]:
    """Produce a compact structured decision object without exposing hidden chain-of-thought."""
    ctx = analyze_turn_context(
        user_id,
        user_text,
        chat_id=chat_id,
        include_dm=include_dm,
        bot_id=bot_id,
        recent_history=recent_history,
        known_topics=known_topics,
        known_facts=known_facts,
        user_pref_length=user_pref_length,
        is_question_mode=is_question_mode,
        now_ts=now_ts,
        persist=persist,
        is_group=is_group,
        sender_name=sender_name,
        quoted_sender_name=quoted_sender_name,
        attachment_type=attachment_type,
        mentioned_bot=mentioned_bot,
        is_reply_to_bot=is_reply_to_bot,
    )
    rel_level = ctx["relationship"]
    rel_rules = get_relationship_behavior_rules(rel_level)
    boundaries = ctx["boundaries"]
    emotion = ctx["emotion"]
    length_spec = ctx["length_spec"]
    history_bundle = ctx["history"]
    situation = ctx["situation"]
    profile = get_active_personality_profile()

    pragmatics = ctx.get("pragmatics") or {}
    social_ctx = ctx.get("social_context") or {}
    threads = ctx.get("topic_threads") or {}
    curiosity = ctx.get("curiosity_budget") or {}
    coverage_items = ctx.get("coverage_items") or []

    history_required = bool(
        history_bundle.get("matches")
        or history_bundle.get("semantic_matches")
        or history_bundle.get("is_historical_reference")
        or pragmatics.get("delayed_callback")
    )
    clarification_required = bool(
        history_bundle.get("needs_clarification")
        or (
            emotion.get("confidence", 1.0) < 0.40
            and len((ctx["clean_text"] or "").split()) >= 4
            and "?" in ctx["clean_text"]
        )
        or (pragmatics.get("micro", {}).get("kind") == "confusion_ping")
    )

    allow_followup = bool(situation.get("allow_followup", True)) and bool(
        curiosity.get("allow_followup_question", True)
    )
    empathy_mode = str(pragmatics.get("empathy_mode") or "casual_dialogue")
    knowledge_conf = (
        "verified"
        if history_bundle.get("matches")
        else ("uncertain" if pragmatics.get("delayed_callback") or pragmatics.get("unfinished") else "general")
    )

    directive_parts = [
        build_personality_directive(profile, situation=situation["situation"]),
        f"[Decision State: relationship={rel_level} | {rel_rules['note']} | comfort={boundaries['comfort_state']} "
        f"| register={social_ctx.get('register', rel_rules['formality'])} "
        f"| emotion={emotion['detected_emotion']} ({emotion['confidence']:.2f}, {emotion['evidence_type']}) "
        f"| dialogue_act={pragmatics.get('dialogue_act', 'casual')} | subtext={pragmatics.get('subtext', 'normal')} "
        f"| empathy_mode={empathy_mode} | knowledge_conf={knowledge_conf} "
        f"| target_length={length_spec['category']} ({length_spec['min_words']}-{length_spec['max_words']} words)]",
    ]
    if social_ctx.get("attribution_note"):
        directive_parts.append(f"[Attribution: {social_ctx['attribution_note']}]")
    if pragmatics.get("ask_before_advice"):
        directive_parts.append("[Listening Policy: Listen warmly first; ask before giving unsolicited advice.]")
    if pragmatics.get("answer_first"):
        directive_parts.append("[Answer-First Policy: Address the user's direct question clearly before adding anything else.]")
    if pragmatics.get("correction_detected"):
        directive_parts.append("[Conversation Repair: User corrected an earlier assumption — acknowledge calmly without defensiveness.]")
    if threads.get("pending_questions"):
        directive_parts.append(f"[Coverage Checklist: Ensure user's questions are addressed: {threads['pending_questions'][:2]}]")
    if not allow_followup:
        directive_parts.append("[Rule: Do NOT tack on follow-up questions; keep response concise and respectful.]")
    if boundaries.get("comfort_state") in ("cautious", "uncomfortable"):
        directive_parts.append(f"[Boundary Guard: topic '{boundaries['topic']}' is '{boundaries['comfort_state']}' — stay polite/neutral and never press.]")
    if history_bundle.get("compact_context"):
        directive_parts.append(sanitize_prompt_injection_text(history_bundle["compact_context"]))

    return {
        "intent": ctx["intent"],
        "topic": ctx["topic"],
        "relationship": rel_level,
        "comfort": boundaries["comfort_state"],
        "comfort_state": boundaries["comfort_state"],
        "emotion": emotion["detected_emotion"],
        "emotion_confidence": emotion["confidence"],
        "emotion_object": emotion,
        "language": ctx["language"],
        "reply_style": social_ctx.get("register") or rel_rules["formality"],
        "reply_length": length_spec["category"],
        "max_words": int(length_spec["max_words"]),
        "history_required": history_required,
        "clarification_required": clarification_required,
        "retrieved_memory_ids": list(history_bundle.get("retrieved_memory_ids") or []),
        "situation": situation["situation"],
        "allow_followup": allow_followup,
        "pragmatics": pragmatics,
        "social_context": social_ctx,
        "coverage_items": coverage_items,
        "topic_threads": threads,
        "knowledge_confidence": knowledge_conf,
        "override_reply": boundaries.get("override_reply"),
        "injection_detected": bool(ctx.get("injection_detected")),
        "history": history_bundle,
        "prompt_directive": "\n".join(directive_parts).strip(),
    }


def validate_structured_ai_output(
    raw_output: str,
    *,
    decision_state: Optional[Dict[str, Any]] = None,
    fallback_response: str = "haan bolo kya baat hai",
) -> Dict[str, Any]:
    """
    Validate and unwrap structured JSON AI responses cleanly, recovering gracefully on
    malformed outputs or plain text replies so internal fields never leak to Telegram users.
    """
    ds = decision_state or {}
    envelope: Dict[str, Any] = {
        "intent": str(ds.get("intent") or "casual_conversation"),
        "topic": str(ds.get("topic") or "daily_routine"),
        "emotion": {
            "label": str(ds.get("emotion") or "neutral"),
            "confidence": float(ds.get("emotion_confidence") or 0.70),
        },
        "relationship": str(ds.get("relationship") or "unknown"),
        "comfort_state": str(ds.get("comfort_state") or "neutral"),
        "language": str(ds.get("language") or "hinglish"),
        "reply_style": str(ds.get("reply_style") or "casual"),
        "reply_length": str(ds.get("reply_length") or "short"),
        "retrieved_memory_ids": list(ds.get("retrieved_memory_ids") or []),
        "needs_clarification": bool(ds.get("clarification_required", False)),
        "response": fallback_response,
    }

    txt = str(raw_output or "").strip()
    if not txt:
        return envelope

    # If model output is valid JSON matching structured output schema, validate cleanly
    if txt.startswith("{") or ("\"response\"" in txt and _JSON_BLOCK_RE.search(txt)):
        m = _JSON_BLOCK_RE.search(txt)
        if m:
            try:
                parsed = json.loads(m.group(0))
                if isinstance(parsed, dict) and str(parsed.get("response") or "").strip():
                    for k in _REQUIRED_ENVELOPE_FIELDS:
                        if k in parsed and parsed[k] is not None:
                            if k == "emotion" and isinstance(parsed[k], dict):
                                envelope["emotion"] = {
                                    "label": str(parsed[k].get("label") or envelope["emotion"]["label"]),
                                    "confidence": float(parsed[k].get("confidence") or envelope["emotion"]["confidence"]),
                                }
                            elif k == "response":
                                envelope["response"] = sanitize_prompt_injection_text(str(parsed[k]).strip())
                            elif k == "retrieved_memory_ids" and isinstance(parsed[k], list):
                                envelope["retrieved_memory_ids"] = list(parsed[k])
                            else:
                                envelope[k] = parsed[k]
                    return envelope
            except Exception:
                # Fall through safely if JSON was malformed
                pass
        return envelope

    envelope["response"] = sanitize_prompt_injection_text(txt)
    return envelope
