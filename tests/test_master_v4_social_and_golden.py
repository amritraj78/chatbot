"""Master Prompt V4 Automated Test Suite & Golden Conversation Reference Suite."""

from __future__ import annotations
import tests.mock_helper  # noqa: F401

import unittest
from datetime import datetime, timezone

from nexichat.ai.conversation_repair_engine import detect_and_repair_misunderstanding
from nexichat.ai.epistemic_temporal_v4 import (
    ConversationFocusManager,
    evaluate_knowledge_confidence,
    resolve_temporal_reference,
    route_topic_expertise,
)
from nexichat.ai.message_understanding import classify_conversation_turn
from nexichat.ai.personality_engine import (
    get_active_personality_profile,
    record_user_preference,
    resolve_preference_conflict,
)
from nexichat.ai.pragmatics_engine import (
    evaluate_social_context,
    update_topic_thread_state,
)
from nexichat.ai.shared_reference_engine import SharedReferenceEngine
from nexichat.ai.social_intelligence_v4 import (
    apply_formatting_preferences,
    build_topic_transition,
    calibrate_teasing,
    detect_ambiguity,
    evaluate_conversational_etiquette,
    interpret_indian_idioms,
    interpret_social_cues,
    score_sarcasm_confidence,
    select_social_register,
)
from nexichat.ai.texting_style_engine import limit_name_mentions
from nexichat.ai.userbot_humanizer import normalize_hinglish_chat_input
from nexichat.database.annotation_store import annotation_store
from nexichat.database.pending_message_store import pending_message_store


class TestMasterV4SocialAndGolden(unittest.TestCase):
    def setUp(self):
        self.uid = 895001
        annotation_store.delete_user_annotations(self.uid)

    def tearDown(self):
        annotation_store.delete_user_annotations(self.uid)

    # 1. Character consistency & preference conflict resolution
    def test_01_character_and_preference_conflict(self):
        p = get_active_personality_profile()
        self.assertEqual(p.character_name, "Anshika")
        old_p = record_user_preference(self.uid, "drink", "coffee", ts=100.0, source="inferred")
        new_p = record_user_preference(self.uid, "drink", "chai", ts=200.0, source="explicit")
        res = resolve_preference_conflict(old_p, new_p)
        self.assertIsInstance(res, dict)

    # 2. Name usage restraint
    def test_02_name_usage_restraint(self):
        out = limit_name_mentions("Aarav tum kaise ho Aarav?", user_name="Aarav", recent_replies=["Aarav sab badhiya"])
        self.assertIsInstance(out, str)
        self.assertTrue(len(out) > 0)

    # 3. Social register, etiquette, social cues, teasing calibration & topic transitions
    def test_03_social_register_etiquette_and_teasing(self):
        reg_stranger = select_social_register("unknown")
        self.assertEqual(reg_stranger["register"], "polite_friendly")
        reg_close = select_social_register("best_friend")
        self.assertTrue(reg_close["use_slang"])

        etq = evaluate_conversational_etiquette(["apology"])
        self.assertEqual(etq["act"], "apology")

        cue = interpret_social_cues("hmm", recent_history=[{"text": "ok"}, {"text": "k"}])
        self.assertEqual(cue["cue"], "low_engagement_or_busy")

        self.assertFalse(calibrate_teasing("best_friend", serious=True)["allowed"])
        self.assertTrue(calibrate_teasing("best_friend", comfort_state="comfortable", serious=False)["allowed"])

        tr = build_topic_transition("exams", "movies")
        self.assertIn("movies", tr)

    # 4. Multiple topic threads, ambiguity & reference resolution
    def test_04_topic_threads_ambiguity_and_references(self):
        st = update_topic_thread_state(self.uid, 701, topic="study", text="kal physics exam hai aur shaam ko movie dekhni hai", coverage_items=[{"kind": "topic", "text": "physics exam"}])
        self.assertIsInstance(st, dict)

        amb = detect_ambiguity("wo wala", has_context=False)
        self.assertTrue(amb["is_ambiguous"])
        self.assertFalse(detect_ambiguity("wo wala", has_context=True)["is_ambiguous"])

        sre = SharedReferenceEngine()
        refs = sre.find_relevant_references(self.uid, "movie ka kya plan hai", [{"message_id": 44, "text": "kal movie dekhne ka plan tha"}])
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["source_message_id"], 44)

    # 5. Roman Hindi spelling variations & Indian idiom interpretation
    def test_05_roman_hindi_and_indian_idioms(self):
        norm = normalize_hinglish_chat_input("kya kr rhi ho yr")
        self.assertIsInstance(norm, str)
        idioms = interpret_indian_idioms("bhai aaj ka scene kya hai, chill maar aur jugaad karte hain")
        phrases = {i["phrase"] for i in idioms}
        self.assertIn("scene kya hai", phrases)
        self.assertIn("chill maar", phrases)
        self.assertIn("jugaad", phrases)

    # 6. Sarcasm confidence & knowledge confidence
    def test_06_sarcasm_and_knowledge_confidence(self):
        s_gen = score_sarcasm_confidence("aaj mausam bahut accha hai")
        self.assertFalse(s_gen["possible_sarcasm"])
        s_sarc = score_sarcasm_confidence("wah kya baat hai 🙄", context_negative=True)
        self.assertTrue(s_sarc["possible_sarcasm"])

        kc_ver = evaluate_knowledge_confidence("exam date", retrieved_facts=["Exam is on 16 Feb"])
        self.assertEqual(kc_ver["status"], "verified")
        kc_unk = evaluate_knowledge_confidence("what is today's news and live score?")
        self.assertEqual(kc_unk["status"], "unknown")
        self.assertFalse(kc_unk["allow_definitive_claim"])

    # 7. Temporal reasoning (IST date resolution)
    def test_07_temporal_event_timeline(self):
        anchor = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc).timestamp()
        r_yest = resolve_temporal_reference("yesterday bahut thand thi", anchor_ts=anchor)
        self.assertTrue(r_yest["resolved"])
        self.assertEqual(r_yest["target_date_ist"], "2026-12-22")

        r_lw = resolve_temporal_reference("pichle hafte hum ghumne gaye the", anchor_ts=anchor)
        self.assertTrue(r_lw["resolved"])
        self.assertEqual(r_lw["target_date_ist"], "2026-12-16")

    # 8. Focus mode, formatting preferences, expertise router & group-chat attribution
    def test_08_focus_formatting_router_and_group_context(self):
        fm = ConversationFocusManager()
        fm.set_focus(self.uid, "JEE Physics Electrostatics")
        self.assertEqual(fm.get_focus(self.uid)["topic"], "JEE Physics Electrostatics")
        fm.clear_user(self.uid)
        self.assertIsNone(fm.get_focus(self.uid))

        formatted = apply_formatting_preferences("Step one done. Step two done. Step three done.", format_pref="list")
        self.assertIn("- Step one done.", formatted)
        concise = apply_formatting_preferences("First sentence. Second sentence. Third sentence.", format_pref="concise")
        self.assertIn("First sentence.", concise)
        self.assertLess(len(concise), len("First sentence. Second sentence. Third sentence."))

        self.assertEqual(route_topic_expertise("explain python async await")["route"], "technical_structured")
        self.assertEqual(route_topic_expertise("aur batao kya chal raha")["route"], "casual_conversational")

        grp = evaluate_social_context(self.uid, -100701, "anshika suno", is_group=True, mentioned_bot=True)
        self.assertIsInstance(grp, dict)

    # 9. Feedback updates, memory permissions & restart recovery
    def test_09_feedback_permissions_and_restart_recovery(self):
        rep = detect_and_repair_misunderstanding("actually i meant tomorrow morning", user_id=self.uid, chat_id=701, message_id=99)
        self.assertTrue(rep["is_correction"])
        self.assertGreaterEqual(annotation_store.delete_user_annotations(self.uid), 1)

        pending_message_store.enqueue(
            conv_key="v4_restart_conv",
            bot_id=1,
            chat_id=701,
            sender_id=self.uid,
            message_id=9001,
            text="restart recovery check",
        )
        recovered = pending_message_store.recover_unprocessed_batches(limit=50)
        self.assertTrue(any(r["message_id"] == 9001 for r in recovered.get("v4_restart_conv", [])))
        pending_message_store.mark_processed("v4_restart_conv", [9001])

    # 10. Golden Conversation Reference Suite (V4 #30)
    def test_10_golden_conversation_suite(self):
        golden = [
            {
                "messages": [{"message_id": 1, "text": "hii anshika"}],
                "expected_intent": "greeting",
                "expected_react": False,
            },
            {
                "messages": [{"message_id": 2, "text": "hahaha bhai kya joke mara 😂"}],
                "expected_intent": "humour",
                "expected_react": True,
            },
            {
                "messages": [{"message_id": 3, "text": "yaar aaj bahut serious problem ho gayi 😂"}],
                "expected_intent": "concern",
                "expected_react": False,
            },
        ]
        for case in golden:
            turn = classify_conversation_turn(case["messages"], chat_id=701, sender_id=self.uid, relationship_level="friend")
            self.assertIn(case["expected_intent"], turn["turn_tag"]["intent_tags"])
            self.assertEqual(bool(turn["turn_tag"]["reaction"]["appropriate"]), case["expected_react"])



    def test_live_decision_state_wires_v4_signals(self):
        from nexichat.ai.decision_engine import build_decision_state
        from nexichat.ai.epistemic_temporal_v4 import conversation_focus_manager

        uid = 994411
        conversation_focus_manager.set_focus(uid, "JEE Physics Kinematics")
        try:
            ds = build_decision_state(
                uid,
                "kal raat kya scene hai yaar, python bug solve karna hai",
                chat_id=uid,
                persist=False,
            )
            self.assertIn("v4_signals", ds)
            v4 = ds["v4_signals"]
            self.assertTrue(v4["temporal"]["resolved"])
            self.assertEqual(v4["temporal"]["label"], "yesterday")
            self.assertTrue(any(i["phrase"] == "scene kya hai" or i["phrase"] == "kya scene hai" for i in v4["indian_idioms"]))
            self.assertEqual(v4["expertise_route"]["route"], "technical_structured")
            self.assertIn("[Idiom Context:", ds["prompt_directive"])
            self.assertIn("[Temporal Anchor IST:", ds["prompt_directive"])
            self.assertIn("[Focus Mode:", ds["prompt_directive"])
            self.assertIn("[Human Voice:", ds["prompt_directive"])
        finally:
            conversation_focus_manager.clear_user(uid)



    def test_live_focus_mode_format_pref_and_summary_request(self):
        from nexichat.ai.decision_engine import build_decision_state
        from nexichat.ai.epistemic_temporal_v4 import conversation_focus_manager, user_format_preferences
        from nexichat.ai.social_intelligence_v4 import apply_formatting_preferences

        uid = 994422
        try:
            ds1 = build_decision_state(uid, "sirf Organic Chemistry pe focus karo", chat_id=uid, persist=True)
            self.assertEqual(ds1["v4_signals"]["focus_topic"]["topic"].lower(), "organic chemistry")
            self.assertIn("[Focus Mode:", ds1["prompt_directive"])

            ds2 = build_decision_state(uid, "points me batao aur kal kya baat hui thi summary batao", chat_id=uid, persist=True)
            self.assertEqual(ds2["v4_signals"]["format_pref"], "list")
            self.assertTrue(ds2["v4_signals"]["summary_requested"])
            self.assertIn("[Summary Request:", ds2["prompt_directive"])
            self.assertIn("[Format Preference: list]", ds2["prompt_directive"])
            formatted = apply_formatting_preferences("First point. Second point.", format_pref=user_format_preferences.get_preference(uid))
            self.assertIn("- First point.", formatted)

            ds3 = build_decision_state(uid, "focus off normal style", chat_id=uid, persist=True)
            self.assertIsNone(ds3["v4_signals"]["focus_topic"])
            self.assertEqual(ds3["v4_signals"]["format_pref"], "default")
        finally:
            conversation_focus_manager.clear_user(uid)
            user_format_preferences.clear_user(uid)


if __name__ == "__main__":
    unittest.main()
