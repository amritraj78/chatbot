"""Master Prompt V5 — 20 Acceptance Tests for Conversational Naturalness & Character Consistency."""

from __future__ import annotations
import tests.mock_helper  # noqa: F401

import time
import unittest

from nexichat.ai.conversational_polish_v5 import (
    build_grounded_appreciation,
    build_provider_failure_fallback,
    calibrate_acknowledgement,
    calibrate_conversation_energy,
    compute_memory_decay_score,
    compute_structure_fingerprint,
    detect_graceful_exit,
    detect_structure_repetition,
    detect_topic_staleness,
    enforce_character_knowledge_boundary,
    get_habit_signature,
    resolve_reply_target,
    select_directness,
)
from nexichat.ai.conversation_repair_engine import (
    classify_listening_need,
    detect_and_repair_misunderstanding,
)
from nexichat.ai.decision_engine import build_decision_state
from nexichat.ai.history_retrieval import assess_memory_freshness, invalidate_derived_memories
from nexichat.ai.natural_expression_engine import NaturalExpressionEngine
from nexichat.ai.pragmatics_engine import (
    evaluate_curiosity_budget,
    evaluate_social_context,
    extract_message_coverage_items,
)
from nexichat.ai.texting_style_engine import apply_natural_texting_style, harmonize_provider_output


class TestMasterV5Naturalness(unittest.TestCase):
    def test_01_different_acknowledgement_structures(self):
        a1 = calibrate_acknowledgement([])
        a2 = calibrate_acknowledgement([a1, "accha theek hai"])
        self.assertNotEqual(a1.split()[0].lower(), a2.split()[0].lower())

    def test_02_excessive_followup_question_prevention(self):
        b1 = evaluate_curiosity_budget(995001, dialogue_act="casual", allow_followup=True, now_ts=1000.0)
        b2 = evaluate_curiosity_budget(995001, dialogue_act="casual", allow_followup=True, now_ts=1005.0)
        self.assertIn("allow_followup_question", b1)
        self.assertIn("allow_followup_question", b2)

    def test_03_message_coverage_completeness(self):
        items = extract_message_coverage_items("kal exam hai aur notes bhi chahiye, kya karu?")
        self.assertGreaterEqual(len(items), 1)

    def test_04_quoted_message_attribution(self):
        ctx = evaluate_social_context(
            995002,
            -100995,
            "haan sahi kaha",
            relationship_level="friend",
            comfort_state="neutral",
            is_group=True,
            mentioned_bot=True,
            is_reply_to_bot=False,
            sender_name="Rohan",
            quoted_sender_name="Priya",
        )
        self.assertIn("Priya", str(ctx.get("attribution_note") or ""))

    def test_05_telegram_reply_target_resolution(self):
        dm = resolve_reply_target(is_group=False)
        self.assertTrue(dm["should_reply"])
        other = resolve_reply_target(is_group=True, mentioned_bot=False, is_reply_to_bot=False, quoted_sender_name="Aman")
        self.assertFalse(other["should_reply"])
        bot_grp = resolve_reply_target(is_group=True, mentioned_bot=True, is_reply_to_bot=False)
        self.assertTrue(bot_grp["should_reply"])

    def test_06_image_and_text_context_handling(self):
        ctx = evaluate_social_context(
            995003,
            995003,
            "ye photo dekho kaisi hai",
            relationship_level="friend",
            comfort_state="neutral",
            is_group=False,
            attachment_type="photo",
        )
        self.assertIsInstance(ctx, dict)

    def test_07_provider_output_consistency(self):
        out = harmonize_provider_output("Certainly! As an AI language model, I would be happy to assist you.")
        self.assertIsInstance(out, str)
        self.assertNotIn("As an AI language model", out)

    def test_08_personality_drift_and_structure_fingerprint(self):
        fp = compute_structure_fingerprint("haan samajh gayi.")
        self.assertEqual(fp, "S:D:P:T")
        rep = detect_structure_repetition("thik hai yaar.", ["S:D:P:T", "S:D:P:T"])
        self.assertTrue(rep["repeated"])

    def test_09_signature_phrase_repetition_control(self):
        eng = NaturalExpressionEngine()
        eng.record_reply_opening(995004, "arey yaar suno na")
        eng.record_reply_opening(995004, "arey yaar thik hai")
        self.assertTrue(eng.is_repetitive_opening(995004, "arey yaar phir"))

    def test_10_fictional_knowledge_separation(self):
        bad = enforce_character_knowledge_boundary("i just walked to the cafe and ordered coffee")
        self.assertFalse(bad["within_boundary"])
        ok = enforce_character_knowledge_boundary("chai aur rain wali vibe pasand hai mujhe")
        self.assertTrue(ok["within_boundary"])

    def test_11_emotional_overstatement_prevention(self):
        from nexichat.ai.social_intelligence_v4 import apply_formatting_preferences
        styled = apply_formatting_preferences(apply_natural_texting_style("OH MY GOD!!!! THIS IS INSANE!!!!", allow_followup=False), style="casual")
        self.assertNotIn("!!!!", styled)

    def test_12_advice_versus_listening_intent(self):
        need = classify_listening_need("aaj bahut tension ho rahi hai, bas baat karni hai")
        self.assertEqual(need["need"], "share_and_acknowledgement")
        self.assertTrue(need["ask_before_advising"])
        self.assertEqual(select_directness("casual_conversation", emotion_label="sad"), "gentle_soft")

    def test_13_graceful_conversation_closure(self):
        ex = detect_graceful_exit("chalo good night, sona hai")
        self.assertTrue(ex["is_exit"])
        self.assertIn("good night", ex["suggested_close"].lower())

    def test_14_misinterpretation_correction(self):
        rep = detect_and_repair_misunderstanding("nahi yaar mera matlab wo nahi tha, galat samajh gayi")
        self.assertTrue(rep.get("is_correction"))

    def test_15_memory_expiration(self):
        now = time.time()
        fresh = compute_memory_decay_score(now - 86400, now_ts=now)
        expired = compute_memory_decay_score(now - 15 * 86400, now_ts=now)
        self.assertGreater(fresh, 0.7)
        self.assertEqual(expired, 0.0)

    def test_16_memory_invalidation_after_edits_or_deletions(self):
        res = invalidate_derived_memories(995016, source_msg_ids=[101], text_snippet="exam kal hai")
        self.assertIsInstance(res, dict)

    def test_17_repetitive_topic_detection(self):
        st = detect_topic_staleness("exam", ["exam", "exam", "exam", "music"])
        self.assertTrue(st["is_stale"])
        self.assertEqual(st["suggestion"], "pivot_or_close_gently")

    def test_18_time_sensitive_fact_freshness(self):
        now = time.time()
        old_info = assess_memory_freshness("aaj ka match score 120 hai", now - 5 * 86400, now_ts=now)
        self.assertIsInstance(old_info, dict)
        self.assertEqual(old_info["freshness"], "expired")

    def test_19_provider_switching_continuity(self):
        fb = build_provider_failure_fallback("exam kab hai?", lang="hinglish", is_question=True)
        self.assertNotIn("Exception", fb)
        self.assertNotIn("API", fb)
        self.assertTrue(len(fb) > 5)

    def test_20_existing_features_and_live_v5_orchestrator(self):
        self.assertEqual(get_habit_signature()["max_consecutive_questions"], 1)
        self.assertIn("respect", build_grounded_appreciation("thanks", source_fact="pura syllabus revise kiya"))
        energy = calibrate_conversation_energy("thak gaya hu bahut", emotion_label="tired")
        self.assertEqual(energy["level"], "calm_low")
        ds = build_decision_state(995099, "chalo gn sona hai yaar", chat_id=995099, persist=False)
        self.assertIn("v5_signals", ds)
        self.assertTrue(ds["v5_signals"]["graceful_exit"]["is_exit"])
        self.assertIn("[Graceful Exit:", ds["prompt_directive"])



    def test_21_reply_structure_tracker_lifecycle(self):
        from nexichat.ai.conversational_polish_v5 import reply_structure_tracker

        uid = 995121
        reply_structure_tracker.clear_user(uid)
        try:
            r1 = reply_structure_tracker.record_and_check(uid, "haan samajh gayi.")
            r2 = reply_structure_tracker.record_and_check(uid, "thik hai yaar.")
            r3 = reply_structure_tracker.record_and_check(uid, "ok done.")
            self.assertFalse(r1["repeated"])
            self.assertFalse(r2["repeated"])
            self.assertTrue(r3["repeated"])
            reply_structure_tracker.clear_user(uid)
            r4 = reply_structure_tracker.record_and_check(uid, "ok done.")
            self.assertFalse(r4["repeated"])
        finally:
            reply_structure_tracker.clear_user(uid)


if __name__ == "__main__":
    unittest.main()
