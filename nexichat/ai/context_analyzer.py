"""Context Analyzer, Prompt-Injection Sanitizer & History Aggregator (Part 6 & 17)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from nexichat.ai.adaptive_reply_length import compute_adaptive_reply_length
from nexichat.ai.boundary_manager import evaluate_boundaries
from nexichat.ai.comfort_engine import classify_topic
from nexichat.ai.daily_situation_engine import detect_daily_situation
from nexichat.ai.emotional_intelligence import analyze_emotional_intelligence
from nexichat.ai.feature_flags import is_feature_enabled
from nexichat.ai.history_retrieval import retrieve_14day_context
from nexichat.ai.language_detector import detect_conversation_language
from nexichat.ai.pragmatics_engine import (
    detect_pragmatics_and_subtext,
    evaluate_curiosity_budget,
    evaluate_social_context,
    extract_message_coverage_items,
    update_topic_thread_state,
)
from nexichat.ai.conversational_polish_v5 import (
    calibrate_acknowledgement,
    calibrate_conversation_energy,
    detect_graceful_exit,
    detect_topic_staleness,
    get_habit_signature,
    resolve_reply_target,
    select_directness,
)
from nexichat.ai.epistemic_temporal_v4 import (
    conversation_focus_manager,
    detect_focus_mode_command,
    detect_summary_request,
    user_format_preferences,
    evaluate_knowledge_confidence,
    resolve_temporal_reference,
    route_topic_expertise,
)
from nexichat.ai.relationship_engine import evaluate_and_update_relationship
from nexichat.ai.social_intelligence_v4 import (
    build_topic_transition,
    calibrate_teasing,
    detect_ambiguity,
    evaluate_conversational_etiquette,
    evaluate_conversational_neutrality,
    evaluate_conversational_reciprocity,
    user_formality_memory,
    interpret_indian_idioms,
    interpret_social_cues,
    score_sarcasm_confidence,
    select_social_register,
)

_INJECTION_RE = re.compile(
    r"(?:ignore\s+(?:all\s+|previous\s+)?instructions|system\s+prompt|reveal\s+prompt|"
    r"you\s+are\s+now\s+dan|jailbreak|developer\s+mode|override\s+rules)",
    re.IGNORECASE,
)


def sanitize_prompt_injection_text(text: str) -> str:
    """Neutralize prompt-injection phrases inside retrieved memories or untrusted user input."""
    if not text:
        return ""
    return _INJECTION_RE.sub("[filtered]", str(text))


def detect_simple_intent(text: str, *, is_question_mode: bool = False) -> str:
    """Classify turn intent concisely for the decision engine."""
    t = (text or "").strip().lower()
    if not t:
        return "empty"
    if is_question_mode or len(t.split()) >= 20 or "samjhao" in t or "explain" in t:
        return "complex_question"
    if "?" in t or re.search(r"\b(?:kya|kyu|kyun|kaise|kab|kahan|kaun|why|what|how)\b", t):
        return "question"
    if re.match(r"^(?:hi+|hii+|hey+|hello+|namaste|gm|good\s*(?:morning|evening))\b", t):
        return "greeting"
    if re.search(r"\b(?:bye+|byee+|good\s*night|gn\b|chalta\s+hu|baat\s+mat\s+karo|stop)\b", t):
        return "closing"
    if re.search(r"\b(?:sad|udaas|problem|issue|tension|stress|pareshan|bukhar|fail)\b", t):
        return "emotional_or_problem"
    return "casual_conversation"


def analyze_turn_context(
    user_id: int,
    user_text: str,
    *,
    chat_id: int = 0,
    include_dm: bool = True,
    bot_id: Optional[Any] = None,
    recent_history: Optional[List[Dict[str, Any]]] = None,
    known_topics: Optional[List[str]] = None,
    known_facts: Optional[List[str]] = None,
    user_pref_length: str = "auto",
    is_question_mode: bool = False,
    now_ts: Optional[float] = None,
    persist: bool = True,
    is_group: bool = False,
    mentioned_bot: bool = True,
    is_reply_to_bot: bool = False,
    sender_name: str = "User",
    quoted_sender_name: str = "",
    attachment_type: str = "",
) -> Dict[str, Any]:
    """Gather all verified signals (relationship, boundaries, emotion, pragmatics, social, 14d history)."""
    clean_text = sanitize_prompt_injection_text(user_text)
    injection_detected = clean_text != str(user_text or "")

    topic = classify_topic(clean_text)
    rel_prof = evaluate_and_update_relationship(
        user_id,
        clean_text,
        bot_id=bot_id,
        known_topics=known_topics or (),
        known_facts=known_facts or (),
        now_ts=now_ts,
        persist=persist,
    )
    boundaries = evaluate_boundaries(
        user_id,
        clean_text,
        relationship_level=rel_prof.level,
        topic=topic,
        bot_id=bot_id,
        now_ts=now_ts,
        persist=persist,
    )
    emotion_ctx = analyze_emotional_intelligence(
        user_id,
        clean_text,
        recent_history=recent_history,
        conversation_context=topic,
        bot_id=bot_id,
        now_ts=now_ts,
        persist=persist,
    )
    situation_info = detect_daily_situation(
        clean_text,
        comfort_state=boundaries["comfort_state"],
        emotion_label=emotion_ctx["detected_emotion"],
    )
    pragmatics = (
        detect_pragmatics_and_subtext(clean_text, recent_history=recent_history)
        if is_feature_enabled("pragmatics_and_subtext", True)
        else {}
    )
    coverage_items = (
        extract_message_coverage_items(clean_text)
        if is_feature_enabled("multi_topic_coverage", True)
        else []
    )
    topic_threads = (
        update_topic_thread_state(
            user_id,
            chat_id,
            topic=topic,
            text=clean_text,
            coverage_items=coverage_items,
            now_ts=now_ts,
            bot_id=bot_id,
        )
        if persist
        else {"active_topic": topic, "previous_topic": "", "coverage_items": coverage_items}
    )
    social_context = evaluate_social_context(
        user_id,
        chat_id,
        clean_text,
        relationship_level=rel_prof.level,
        comfort_state=boundaries["comfort_state"],
        is_group=is_group,
        mentioned_bot=mentioned_bot,
        is_reply_to_bot=is_reply_to_bot,
        sender_name=sender_name,
        quoted_sender_name=quoted_sender_name,
        attachment_type=attachment_type,
    )
    curiosity_budget = (
        evaluate_curiosity_budget(
            user_id,
            dialogue_act=str(pragmatics.get("dialogue_act") or "casual"),
            allow_followup=bool(situation_info.get("allow_followup", True)),
            now_ts=now_ts,
            bot_id=bot_id,
            chat_id=chat_id,
            consume=False,
        )
        if is_feature_enabled("curiosity_budget_enabled", True)
        else {"allow_followup_question": bool(situation_info.get("allow_followup", True))}
    )
    intent = detect_simple_intent(clean_text, is_question_mode=is_question_mode)
    lang = detect_conversation_language(clean_text)
    length_spec = compute_adaptive_reply_length(
        clean_text,
        intent=intent,
        situation=situation_info["situation"],
        emotion_label=emotion_ctx["detected_emotion"],
        relationship_level=rel_prof.level,
        user_pref_length=user_pref_length,
    )

    history_bundle = retrieve_14day_context(
        user_id,
        clean_text,
        chat_id=chat_id,
        include_dm=include_dm,
        bot_id=bot_id,
        now_ts=now_ts,
    )

    _sit_name = str(situation_info.get("situation") or "casual")
    _ctx_bid = 0 if bot_id in (None, "", 0, "0", "main") else (int(bot_id) if str(bot_id).lstrip("-").isdigit() else 0)
    _focus_cmd = detect_focus_mode_command(clean_text)
    if persist and _focus_cmd:
        if _focus_cmd["action"] == "clear":
            conversation_focus_manager.clear_user(user_id, bot_id=_ctx_bid)
        elif _focus_cmd["action"] == "set" and _focus_cmd.get("topic"):
            conversation_focus_manager.set_focus(user_id, _focus_cmd["topic"], now_ts=now_ts, bot_id=_ctx_bid)
    _fmt_pref = (
        user_format_preferences.detect_and_update(user_id, clean_text, bot_id=_ctx_bid)
        if persist
        else {}
    )
    _prev_topic = str(topic_threads.get("previous_topic") or "")
    _topic_trans = build_topic_transition(_prev_topic, topic) if _prev_topic and _prev_topic != topic else ""
    _v4_signals = {
        "social_register": select_social_register(
            rel_prof.level,
            situation_tags=[_sit_name],
            is_group=is_group,
        ),
        "etiquette": evaluate_conversational_etiquette(
            [intent, str(pragmatics.get("dialogue_act") or "")],
            clean_text,
        ),
        "social_cue": interpret_social_cues(clean_text, recent_history=recent_history),
        "teasing": calibrate_teasing(
            rel_prof.level,
            comfort_state=boundaries["comfort_state"],
            serious=_sit_name in ("serious_discussion", "problem_discussion", "emotional_support"),
        ),
        "ambiguity": detect_ambiguity(
            clean_text,
            has_context=bool(recent_history or history_bundle.get("matches")),
        ),
        "indian_idioms": interpret_indian_idioms(clean_text),
        "sarcasm": score_sarcasm_confidence(
            clean_text,
            context_negative=emotion_ctx["detected_emotion"] in ("sad", "angry", "frustrated", "anxious"),
        ),
        "knowledge": evaluate_knowledge_confidence(
            clean_text,
            retrieved_facts=history_bundle.get("matches"),
        ),
        "temporal": resolve_temporal_reference(clean_text, anchor_ts=now_ts),
        "expertise_route": route_topic_expertise(clean_text, intent_tags=[intent]),
        "focus_topic": conversation_focus_manager.get_focus(user_id, bot_id=_ctx_bid),
        "format_pref": _fmt_pref,
        "summary_requested": detect_summary_request(clean_text),
        "topic_transition": _topic_trans,
    }

    _recent_topics = [str(t.get("topic") or "") for t in (recent_history or ()) if isinstance(t, dict) and t.get("topic")]
    _v5_signals = {
        "acknowledgement_hint": calibrate_acknowledgement(
            [str(t.get("text") or "") for t in (recent_history or ()) if isinstance(t, dict) and t.get("role") == "assistant"],
            preferred_lang=str(lang or "hinglish"),
        ),
        "energy": calibrate_conversation_energy(
            clean_text,
            emotion_label=emotion_ctx["detected_emotion"],
            recent_history=recent_history,
        ),
        "habit_signature": get_habit_signature("default"),
        "reply_target": resolve_reply_target(
            is_group=is_group,
            mentioned_bot=mentioned_bot,
            is_reply_to_bot=is_reply_to_bot,
            quoted_sender_name=quoted_sender_name,
        ),
        "directness": select_directness(
            intent,
            emotion_label=emotion_ctx["detected_emotion"],
            comfort_state=boundaries["comfort_state"],
        ),
        "graceful_exit": detect_graceful_exit(clean_text),
        "staleness": detect_topic_staleness(topic, _recent_topics),
    }

    _v6_signals = {
        "reciprocity": evaluate_conversational_reciprocity(clean_text, recent_history=recent_history),
        "neutrality": evaluate_conversational_neutrality(clean_text),
        "formality_memory": user_formality_memory.detect_and_update(user_id, clean_text, bot_id=_ctx_bid),
    }

    return {
        "user_id": int(user_id or 0),
        "clean_text": clean_text,
        "injection_detected": injection_detected,
        "intent": intent,
        "topic": topic,
        "relationship": rel_prof.level,
        "relationship_profile": rel_prof,
        "boundaries": boundaries,
        "emotion": emotion_ctx,
        "situation": situation_info,
        "language": lang,
        "length_spec": length_spec,
        "pragmatics": pragmatics,
        "coverage_items": coverage_items,
        "topic_threads": topic_threads,
        "social_context": social_context,
        "curiosity_budget": curiosity_budget,
        "v4_signals": _v4_signals,
        "v5_signals": _v5_signals,
        "v6_signals": _v6_signals,
        "history": history_bundle,
    }
