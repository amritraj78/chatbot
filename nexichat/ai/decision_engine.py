"""Compact Structured Decision Engine & Safe AI Output Validator (Parts 6 & 15)."""

from __future__ import annotations

import json
import math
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
    v4 = ctx.get("v4_signals") or {}
    v5 = ctx.get("v5_signals") or {}
    v6 = ctx.get("v6_signals") or {}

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
        or (isinstance(pragmatics.get("micro"), dict) and pragmatics["micro"].get("kind") == "confusion_ping")
        or bool((v4.get("ambiguity") or {}).get("is_ambiguous"))
    )

    allow_followup = bool(situation.get("allow_followup", True)) and bool(
        curiosity.get("allow_followup_question", True)
    )
    empathy_mode = str(pragmatics.get("empathy_mode") or "casual_dialogue")
    _v4_k_status = str((v4.get("knowledge") or {}).get("status") or "")
    knowledge_conf = (
        "verified"
        if history_bundle.get("matches")
        else (
            "unknown"
            if _v4_k_status == "unknown"
            else ("uncertain" if _v4_k_status == "uncertain" or pragmatics.get("delayed_callback") or pragmatics.get("unfinished") else "general")
        )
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
    _v4_idioms = v4.get("indian_idioms") or []
    if _v4_idioms:
        _idiom_txt = "; ".join(f"{x['phrase']}={x['meaning']}" for x in _v4_idioms[:3])
        directive_parts.append(f"[Idiom Context: {_idiom_txt}]")
    _v4_sarc = v4.get("sarcasm") or {}
    if _v4_sarc.get("possible_sarcasm"):
        directive_parts.append(f"[Sarcasm Cue: possible sarcasm ({_v4_sarc.get('confidence', 0.6):.2f}); stay light and do not overreact.]")
    _v4_temp = v4.get("temporal") or {}
    if _v4_temp.get("resolved"):
        directive_parts.append(f"[Temporal Anchor IST: {_v4_temp['label']}={_v4_temp['target_date_ist']} (today={_v4_temp['anchor_date_ist']})]")
    _v4_cue = v4.get("social_cue") or {}
    if _v4_cue.get("cue") == "low_engagement_or_busy":
        directive_parts.append("[Social Cue: user seems brief or busy; keep reply short and zero-pressure.]")
    _v4_etq = v4.get("etiquette") or {}
    if _v4_etq.get("cue"):
        directive_parts.append(f"[Etiquette: {_v4_etq['act']} -> {_v4_etq['response_style']}]")
    _v4_tease = v4.get("teasing") or {}
    if _v4_tease and not _v4_tease.get("allowed") and _v4_tease.get("reason") == "serious_or_boundary":
        directive_parts.append("[Teasing Guard: serious or boundary context — zero teasing, keep tone gentle.]")
    _v4_route = (v4.get("expertise_route") or {}).get("route")
    if _v4_route and _v4_route != "casual_conversational":
        directive_parts.append(f"[Expertise Route: {_v4_route}; answer clearly and accurately in a natural friendly tone.]")
    _v4_focus = v4.get("focus_topic")
    if isinstance(_v4_focus, dict) and _v4_focus.get("topic"):
        directive_parts.append(f"[Focus Mode: stay anchored on '{_v4_focus['topic']}' unless user shifts.]")
    if v4.get("topic_transition"):
        directive_parts.append(f"[Topic Transition Hint: {v4['topic_transition']}]")
    if v4.get("summary_requested"):
        directive_parts.append("[Summary Request: user asked for a recap — summarize only grounded 14-day history/recent turns concisely without inventing facts.]")
    _v4_fmt = str(v4.get("format_pref") or "default")
    if _v4_fmt != "default":
        directive_parts.append(f"[Format Preference: {_v4_fmt}]")
    _v5_energy = (v5.get("energy") or {}).get("level")
    if _v5_energy and _v5_energy != "balanced":
        directive_parts.append(f"[Energy: {_v5_energy}]")
    _v5_dir = v5.get("directness")
    if _v5_dir:
        directive_parts.append(f"[Directness: {_v5_dir}]")
    _v5_exit = v5.get("graceful_exit") or {}
    if _v5_exit.get("is_exit"):
        directive_parts.append("[Graceful Exit: user is wrapping up — send a warm brief goodbye with zero pressure.]")
    _v5_stale = v5.get("staleness") or {}
    if _v5_stale.get("is_stale"):
        directive_parts.append("[Topic Staleness: same topic repeated — keep brief or gently offer a fresh angle.]")
    _v6_neut = v6.get("neutrality") or {}
    if _v6_neut.get("require_neutrality"):
        directive_parts.append("[Neutrality Guard: keep calm, balanced, non-judgmental without taking sides.]")
    _v6_rec = v6.get("reciprocity") or {}
    if _v6_rec.get("balance") == "low_effort_match":
        directive_parts.append("[Reciprocity: match brief low-effort energy; avoid interrogating.]")
    _v6_form = str(v6.get("formality_memory") or "auto")
    if _v6_form != "auto":
        directive_parts.append(f"[Formality Memory: {_v6_form}]")
    directive_parts.append("[Human Voice: Talk like a real relatable Indian girl texting on Telegram — natural Hinglish/Hindi/English, zero robotic AI phrasing.]")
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
        "v4_signals": v4,
        "v5_signals": v5,
        "v6_signals": v6,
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
                            if k == "emotion":
                                if isinstance(parsed[k], dict):
                                    raw_conf = parsed[k].get("confidence")
                                    conf_val = envelope["emotion"]["confidence"]
                                    if raw_conf is not None:
                                        try:
                                            parsed_conf = float(raw_conf)
                                            if math.isfinite(parsed_conf):
                                                conf_val = max(0.0, min(1.0, parsed_conf))
                                        except (TypeError, ValueError):
                                            pass
                                    envelope["emotion"] = {
                                        "label": str(parsed[k].get("label") or envelope["emotion"]["label"]),
                                        "confidence": conf_val,
                                    }
                                elif isinstance(parsed[k], str) and parsed[k].strip():
                                    envelope["emotion"] = {
                                        "label": parsed[k].strip(),
                                        "confidence": envelope["emotion"]["confidence"],
                                    }
                            elif k == "response":
                                envelope["response"] = sanitize_prompt_injection_text(str(parsed[k]).strip())
                            elif k == "retrieved_memory_ids":
                                if isinstance(parsed[k], list):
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
