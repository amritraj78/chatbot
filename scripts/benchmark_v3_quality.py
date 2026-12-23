"""Synthetic Benchmark Evaluator for Master Prompt V3 (Item 14 — 11 Measured Quality Metrics)."""

from __future__ import annotations

import json
import tempfile
import os
import sys
import time
from typing import Any, Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

try:
    import pyrogram  # noqa: F401
except ImportError:
    import tests  # noqa: F401  # Loads offline Pyrogram/Motor test shims cleanly

from nexichat.ai.conversation_repair_engine import (
    calibrate_emotion_expression,
    classify_listening_need,
    detect_and_repair_misunderstanding,
)
from nexichat.ai.message_understanding import classify_conversation_turn
from nexichat.ai.natural_expression_engine import (
    NaturalExpressionEngine,
    build_language_fingerprint,
    select_conversation_rhythm,
)
from nexichat.ai.reply_validator import validate_reply_quality
from nexichat.ai.shared_reference_engine import SharedReferenceEngine
from nexichat.ai.telegram_reaction_engine import ContextualReactionEngine


SCENARIOS: List[Dict[str, Any]] = [
    {
        "name": "funny_story_3_burst",
        "messages": [
            {"message_id": 1, "text": "ek baat bataun suno"},
            {"message_id": 2, "text": "college mein"},
            {"message_id": 3, "text": "teacher ne sabke saamne question pooch liya 😂"},
        ],
        "rel": "friend",
        "comf": "comfortable",
        "reply": "haha 😂 fir tune kya answer diya?",
        "expect_react": True,
        "expect_intent": "humour",
        "expect_lang": "hinglish",
    },
    {
        "name": "serious_problem_with_laugh_emoji",
        "messages": [
            {"message_id": 4, "text": "yaar aaj bahut serious problem ho gayi tension ho rahi 😂"},
        ],
        "rel": "close_friend",
        "comf": "comfortable",
        "reply": "arey koi baat nahi, aaram se batao kya hua hai?",
        "expect_react": False,
        "expect_intent": "concern",
        "expect_lang": "hinglish",
    },
    {
        "name": "achievement_good_news",
        "messages": [
            {"message_id": 5, "text": "finally mera exam pass ho gaya aur top kar gaya!!"},
        ],
        "rel": "friend",
        "comf": "comfortable",
        "reply": "arey wah congrats yaar! bahut badhiya news hai",
        "expect_react": True,
        "expect_intent": "achievement",
        "expect_lang": "hinglish",
    },
    {
        "name": "best_friend_low_topic_comfort",
        "messages": [
            {"message_id": 6, "text": "chhodo ye topic please uncomfortable lag raha"},
        ],
        "rel": "best_friend",
        "comf": "boundary_requested",
        "reply": "theek hai, bilkul nahi puchungi. kuch aur baat karte hain",
        "expect_react": False,
        "expect_intent": "topic_change",
        "expect_lang": "hinglish",
    },
    {
        "name": "correction_repair",
        "messages": [
            {"message_id": 7, "text": "nahi mera matlab exam postpone hua hai, cancel nahi"},
        ],
        "rel": "friend",
        "comf": "comfortable",
        "reply": "ohh my bad, ab samajh gayi — postpone hua hai matlab thoda extra time mil gaya",
        "expect_react": False,
        "expect_intent": "correction",
        "expect_lang": "hinglish",
    },
    {
        "name": "english_multi_question",
        "messages": [
            {"message_id": 8, "text": "How are you doing today? And what movie should I watch tonight?"},
        ],
        "rel": "acquaintance",
        "comf": "neutral",
        "reply": "Doing great! For tonight, you could try a light thriller or sci-fi like Edge of Tomorrow.",
        "expect_react": False,
        "expect_intent": "multi_question",
        "expect_lang": "english",
    },
]


def run_benchmark() -> Dict[str, Any]:
    rx = ContextualReactionEngine()
    expr = NaturalExpressionEngine()
    sre = SharedReferenceEngine()
    hist = [{"message_id": 90, "text": "kal maths exam ki tension thi bahut"}]

    t0 = time.perf_counter()
    intent_hits = 0
    context_hits = 0
    rel_hits = 0
    emo_hits = 0
    lang_hits = 0
    complete_hits = 0
    rep_hits = 0
    batch_hits = 0
    rx_hits = 0

    for idx, sc in enumerate(SCENARIOS):
        uid = 99000 + idx
        turn = classify_conversation_turn(
            sc["messages"],
            chat_id=700 + idx,
            sender_id=uid,
            relationship_level=sc["rel"],
            comfort_state=sc["comf"],
        )
        tt = turn["turn_tag"]
        if sc["expect_intent"] in tt["intent_tags"]:
            intent_hits += 1
        if len(tt["situation_tags"]) >= 1:
            context_hits += 1
        if tt["relationship_tag"] == sc["rel"]:
            rel_hits += 1

        cal = calibrate_emotion_expression(
            tt["emotion_tags"][0]["label"],
            confidence=tt["emotion_tags"][0]["confidence"],
            relationship_level=sc["rel"],
            comfort_state=tt["comfort_tag"],
            serious="serious_discussion" in tt["situation_tags"],
        )
        if cal["avoid_manipulation"]:
            emo_hits += 1

        fp = build_language_fingerprint(turn["combined_text"])
        if fp["language"] == sc["expect_lang"]:
            lang_hits += 1

        vq = validate_reply_quality(sc["reply"], turn_analysis=turn)
        if vq["ok"]:
            complete_hits += 1

        if not expr.is_repetitive_opening(uid, sc["reply"]):
            rep_hits += 1
        expr.record_reply_opening(uid, sc["reply"])

        if len(sc["messages"]) > 1:
            if "multi_message_burst" in tt["completeness_tags"]:
                batch_hits += 1
        else:
            batch_hits += 1

        dec = rx.evaluate_turn_reaction(turn, user_id=uid, chat_id=700 + idx, now_ts=10000.0 + idx * 100)
        if bool(dec["should_react"]) == bool(sc["expect_react"]):
            rx_hits += 1

        # Exercise repair, listening need, rhythm, and shared ref
        detect_and_repair_misunderstanding(turn["combined_text"], record_event=False)
        classify_listening_need(turn["combined_text"], turn_analysis=turn)
        select_conversation_rhythm(turn, combined_length=len(turn["combined_text"]))

    refs = sre.find_relevant_references(99100, "aaj maths exam kaisa gaya", hist, now_ts=12000.0)
    mem_accuracy = 1.0 if (len(refs) == 1 and refs[0]["source_message_id"] == 90) else 0.0

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    n = len(SCENARIOS)
    return {
        "scenarios_evaluated": n,
        "semantic_response_accuracy": round(intent_hits / n, 3),
        "context_relevance": round(context_hits / n, 3),
        "historical_memory_accuracy": mem_accuracy,
        "relationship_consistency": round(rel_hits / n, 3),
        "emotional_appropriateness": round(emo_hits / n, 3),
        "language_naturalness": round(lang_hits / n, 3),
        "response_completeness": round(complete_hits / n, 3),
        "non_repetition_rate": round(rep_hits / n, 3),
        "message_batching_correctness": round(batch_hits / n, 3),
        "reaction_appropriateness": round(rx_hits / n, 3),
        "total_pipeline_latency_ms": elapsed_ms,
        "avg_turn_latency_ms": round(elapsed_ms / n, 3),
    }


if __name__ == "__main__":
    results = run_benchmark()
    print(json.dumps(results, indent=2))
