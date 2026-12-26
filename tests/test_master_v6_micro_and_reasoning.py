"""Master Prompt V6 (#71-#100) Verification Suite: Micro-Conversation, Social Awareness & Memory Reasoning."""

from __future__ import annotations
import tests.mock_helper  # noqa: F401

import time
import unittest

from nexichat.ai.conversational_polish_v5 import build_provider_failure_fallback, compute_memory_decay_score, resolve_reply_target
from nexichat.ai.conversation_repair_engine import calibrate_emotion_expression, detect_and_repair_misunderstanding
from nexichat.ai.daily_summarizer import extract_causality_links, validate_summary_fidelity
from nexichat.ai.decision_engine import build_decision_state
from nexichat.ai.history_retrieval import assess_memory_freshness, explain_memory_contradiction
from nexichat.ai.natural_expression_engine import NaturalExpressionEngine, select_conversation_rhythm
from nexichat.ai.pragmatics_engine import (
    detect_pragmatics_and_subtext,
    evaluate_curiosity_budget,
    evaluate_social_context,
    interpret_micro_response,
)
from nexichat.ai.quality_evaluator import check_conversation_state_integrity, score_and_select_candidate_reply
from nexichat.ai.social_intelligence_v4 import (
    evaluate_conversational_neutrality,
    evaluate_conversational_reciprocity,
    user_formality_memory,
)


class TestMasterV6MicroAndReasoning(unittest.TestCase):
    def test_01_micro_response_and_short_form(self):
        m = interpret_micro_response("hmm", last_bot_text="kal exam ke liye ready ho?")
        self.assertIsInstance(m, dict)
        self.assertIn("kind", m)

    def test_02_delayed_context_and_thought_continuity(self):
        p = detect_pragmatics_and_subtext("wo jo kal baat hui thi na... chhodo baad me")
        self.assertIsInstance(p, dict)
        self.assertIn("dialogue_act", p)

    def test_03_pacing_and_rhythm_variation(self):
        r1 = select_conversation_rhythm({"turn_tag": {"intent_tags": ["greeting"]}}, combined_length=10)
        r2 = select_conversation_rhythm({"turn_tag": {"intent_tags": ["multi_question"]}}, combined_length=90)
        self.assertNotEqual(r1["rhythm"], r2["rhythm"])

    def test_04_reciprocity_engine(self):
        low = evaluate_conversational_reciprocity("ok", recent_history=[{"role": "user", "text": "hmm"}])
        self.assertEqual(low["balance"], "low_effort_match")
        self.assertTrue(low["avoid_interrogation"])
        high = evaluate_conversational_reciprocity(
            "aaj pura din organic chemistry aur physics numericals solve kiye aur shaam ko thoda walking pe gaya tha yaar"
        )
        self.assertEqual(high["balance"], "engaged_full")

    def test_05_neutrality_controller(self):
        neut = evaluate_conversational_neutrality("politics me kaun sahi hai?")
        self.assertTrue(neut["require_neutrality"])
        self.assertTrue(neut["avoid_taking_sides"])
        cas = evaluate_conversational_neutrality("chai pasand hai ya coffee?")
        self.assertFalse(cas["require_neutrality"])

    def test_06_formality_memory_and_cleanup(self):
        uid = 996006
        try:
            self.assertEqual(user_formality_memory.detect_and_update(uid, "aap bol ke baat karo"), "formal_aap")
            self.assertEqual(user_formality_memory.get_formality(uid), "formal_aap")
            self.assertEqual(user_formality_memory.detect_and_update(uid, "tum bol sakte ho casual"), "casual_tum")
            user_formality_memory.clear_user(uid)
            self.assertEqual(user_formality_memory.get_formality(uid), "auto")
        finally:
            user_formality_memory.clear_user(uid)

    def test_07_social_group_turn_and_attribution(self):
        t_other = resolve_reply_target(is_group=True, mentioned_bot=False, is_reply_to_bot=False, quoted_sender_name="Karan")
        self.assertFalse(t_other["should_reply"])
        ctx = evaluate_social_context(
            996007, -100996, "theek hai", relationship_level="friend", comfort_state="neutral",
            is_group=True, mentioned_bot=True, sender_name="Riya", quoted_sender_name="Karan",
        )
        self.assertIn("Karan", str(ctx.get("attribution_note") or ""))

    def test_08_misunderstanding_intensity_and_phrase_aging(self):
        rep = detect_and_repair_misunderstanding("nahi mera matlab wo nahi tha", record_event=False)
        self.assertTrue(rep["is_correction"])
        emo = calibrate_emotion_expression("sad", confidence=0.8, relationship_level="friend", serious=True)
        self.assertFalse(emo["allow_playful"])
        eng = NaturalExpressionEngine()
        eng.record_reply_opening(996008, "arey yaar suno")
        self.assertTrue(eng.is_repetitive_opening(996008, "arey yaar bolo"))

    def test_09_contradiction_explanation_and_freshness(self):
        now = time.time()
        c = explain_memory_contradiction(
            "mujhe coffee pasand hai",
            "ab coffee nahi pasand, actually chai pasand hai",
            old_ts=now - 86400,
            new_ts=now,
        )
        self.assertTrue(c["contradicts"])
        self.assertEqual(assess_memory_freshness("aaj ka weather", now - 6 * 86400, now_ts=now)["freshness"], "expired")
        self.assertEqual(compute_memory_decay_score(now - 15 * 86400, now_ts=now), 0.0)

    def test_10_causality_and_compression_validator(self):
        turns = [
            {"text": "kal neend puri nahi hui because exam ka tension tha"},
            {"text": "aaj thoda fresh feel kar raha hu"},
        ]
        links = extract_causality_links(turns)
        self.assertGreaterEqual(len(links), 1)
        summary = {"important_statements": ["exam ka tension tha", "aaj thoda fresh feel"], "source_msg_ids": [1, 2]}
        val = validate_summary_fidelity(summary, turns)
        self.assertTrue(val["valid"])
        self.assertGreaterEqual(val["retention_ratio"], 0.75)

    def test_11_candidate_evaluator_and_state_integrity(self):
        res = score_and_select_candidate_reply(
            [
                "As an AI language model, I cannot experience feelings.",
                "samajh gayi yaar, thoda rest kar lo aur paani piyo",
            ],
            strict_realistic_human_girl=True,
        )
        self.assertIn("samajh gayi", res["selected"])
        ok_state = check_conversation_state_integrity(
            user_id=996011,
            turns=[{"user_id": 996011, "ts": 100.0}, {"user_id": 996011, "ts": 105.0}],
        )
        self.assertTrue(ok_state["healthy"])
        bad_state = check_conversation_state_integrity(
            user_id=996011,
            turns=[{"user_id": 996999, "ts": 200.0}, {"user_id": 996011, "ts": 150.0}],
        )
        self.assertFalse(bad_state["healthy"])

    def test_12_combined_v6_pipeline_and_latency(self):
        uid = 996012
        try:
            t0 = time.perf_counter()
            ds1 = build_decision_state(uid, "politics me kaun sahi hai? aap bol ke baat karo", chat_id=uid, persist=False)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            self.assertIn("v6_signals", ds1)
            self.assertTrue(ds1["v6_signals"]["neutrality"]["require_neutrality"])
            self.assertEqual(ds1["v6_signals"]["formality_memory"], "formal_aap")
            self.assertIn("[Neutrality Guard:", ds1["prompt_directive"])
            self.assertIn("[Formality Memory: formal_aap]", ds1["prompt_directive"])
            self.assertLess(dt_ms, 500.0)
            fb = build_provider_failure_fallback("politics me kaun sahi hai?", lang="hinglish", is_question=True)
            self.assertTrue(len(fb) > 5)
            cur = evaluate_curiosity_budget(uid, dialogue_act="casual", allow_followup=True, now_ts=1000.0)
            self.assertIn("allow_followup_question", cur)
        finally:
            user_formality_memory.clear_user(uid)



    def test_13_restart_persistence_and_concurrent_dedup(self):
        from nexichat.ai.epistemic_temporal_v4 import conversation_focus_manager, user_format_preferences
        from nexichat.database.annotation_store import annotation_store
        from nexichat.database.pending_message_store import pending_message_store

        uid = 996013
        try:
            user_formality_memory.detect_and_update(uid, "aap bol ke baat karo")
            user_format_preferences.detect_and_update(uid, "points me batao")
            conversation_focus_manager.set_focus(uid, "Electrostatics")

            # Simulate container restart by clearing RAM caches only
            user_formality_memory._by_user.pop(uid, None)
            user_format_preferences._prefs.pop(uid, None)
            conversation_focus_manager._focus_by_user.pop(uid, None)

            self.assertEqual(user_formality_memory.get_formality(uid), "formal_aap")
            self.assertEqual(user_format_preferences.get_preference(uid), "list")
            self.assertEqual((conversation_focus_manager.get_focus(uid) or {}).get("topic"), "Electrostatics")

            # Verify /forget_memory wipes persisted prefs cleanly
            annotation_store.delete_user_annotations(uid)
            user_formality_memory._by_user.pop(uid, None)
            user_format_preferences._prefs.pop(uid, None)
            conversation_focus_manager._focus_by_user.pop(uid, None)
            self.assertEqual(user_formality_memory.get_formality(uid), "auto")
            self.assertEqual(user_format_preferences.get_preference(uid), "default")
            self.assertIsNone(conversation_focus_manager.get_focus(uid))

            # Duplicate Telegram message_id prevention in pending batch store
            conv_key = f"0:{uid}"
            self.assertTrue(pending_message_store.enqueue(conv_key=conv_key, bot_id=0, chat_id=uid, sender_id=uid, message_id=77001, text="hello part 1"))
            self.assertFalse(pending_message_store.enqueue(conv_key=conv_key, bot_id=0, chat_id=uid, sender_id=uid, message_id=77001, text="hello part 1"))
            self.assertTrue(pending_message_store.enqueue(conv_key=conv_key, bot_id=0, chat_id=uid, sender_id=uid, message_id=77002, text="hello part 2"))
            recovered = pending_message_store.recover_unprocessed_batches()
            batch = [m for m in recovered.get(conv_key, []) if m.get("message_id") in (77001, 77002)]
            self.assertEqual(len(batch), 2)
            pending_message_store.mark_processed(conv_key, [77001, 77002])
        finally:
            annotation_store.delete_user_annotations(uid)
            user_formality_memory.clear_user(uid)
            user_format_preferences.clear_user(uid)
            conversation_focus_manager.clear_user(uid)


if __name__ == "__main__":
    unittest.main()
