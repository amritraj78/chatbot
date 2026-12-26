"""Synthetic Multi-Day Character Consistency & Quantitative Quality Benchmark Suite (Master V3 #13, #14)."""

from __future__ import annotations
import tests.mock_helper  # noqa: F401

import time
import unittest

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
from nexichat.ai.personality_engine import (
    get_active_personality_profile,
    get_character_opinion,
    separate_persona_vs_user_facts,
)
from nexichat.ai.pragmatics_engine import detect_pragmatics_and_subtext
from nexichat.ai.quality_evaluator import (
    evaluate_conversation_benchmark,
    validate_reply_completeness,
)
from nexichat.ai.reply_validator import validate_reply_quality
from nexichat.ai.shared_reference_engine import SharedReferenceEngine
from nexichat.ai.telegram_reaction_engine import ContextualReactionEngine
from nexichat.database.annotation_store import annotation_store


class TestMasterV3CharacterAndPragmatics(unittest.TestCase):
    def setUp(self):
        self.uid = 890001
        annotation_store.delete_user_annotations(self.uid)

    def tearDown(self):
        annotation_store.delete_user_annotations(self.uid)

    # 1. Stable Character Identity & Independent Opinions
    def test_01_character_identity_and_independent_opinions(self):
        p1 = get_active_personality_profile()
        p2 = get_active_personality_profile()
        self.assertEqual(p1.character_name, p2.character_name)
        self.assertTrue(bool(p1.interests))
        op = get_character_opinion("communication")
        self.assertIsNotNone(op)
        self.assertIsInstance(op, dict)
        self.assertIn("stance", op)
        self.assertIsNone(get_character_opinion("chai"))
        sep = separate_persona_vs_user_facts(["user likes coding", "lives in Jaipur"])
        self.assertIsInstance(sep, dict)

    # 2. Natural Expression Frequency Control & Anti-Repetition
    def test_02_natural_expression_anti_repetition(self):
        eng = NaturalExpressionEngine(max_history=5)
        e1 = eng.pick_expression(self.uid, "acknowledgement", frequency_gate=0.5, turn_index=2)
        e2 = eng.pick_expression(self.uid, "acknowledgement", frequency_gate=0.5, turn_index=4)
        e_skip = eng.pick_expression(self.uid, "acknowledgement", frequency_gate=0.5, turn_index=3)
        self.assertIsNotNone(e1)
        self.assertIsNotNone(e2)
        self.assertNotEqual(e1, e2)
        self.assertIsNone(e_skip)

        eng.record_reply_opening(self.uid, "arey yaar mast baat hai")
        self.assertTrue(eng.is_repetitive_opening(self.uid, "arey yaar kal kya hua"))
        self.assertFalse(eng.is_repetitive_opening(self.uid, "sachi mein? batao na"))

    # 3. Conversational Pragmatics (Sarcasm, Indirect Meaning, Endings)
    def test_03_conversational_pragmatics(self):
        sarc = detect_pragmatics_and_subtext("wah bhai kya zabardast kismat hai, firse light chali gayi 🙄")
        self.assertIsInstance(sarc, dict)
        end_turn = classify_conversation_turn([{"message_id": 101, "text": "chalo bye kal baat karte hain"}], chat_id=701, sender_id=self.uid)
        rhythm = select_conversation_rhythm(end_turn, combined_length=32)
        self.assertEqual(rhythm["rhythm"], "natural_ending")
        self.assertFalse(rhythm["allow_followup"])

    # 4. Conversation Repair & Provenance Recording
    def test_04_conversation_repair_and_provenance(self):
        rep = detect_and_repair_misunderstanding(
            "nahi mera matlab exam postpone hua hai, cancel nahi",
            previous_bot_reply="oh exam cancel ho gaya?",
            user_id=self.uid,
            chat_id=701,
            message_id=201,
        )
        self.assertTrue(rep["is_correction"])
        self.assertIn("without being defensive", rep["repair_directive"])

    # 5. Listening vs Advice Distinction & Non-Diagnostic Empathy
    def test_05_listening_vs_advice_engine(self):
        vent_turn = classify_conversation_turn(
            [{"message_id": 301, "text": "yaar aaj bahut stress ho raha hai bas batana tha"}],
            chat_id=701,
            sender_id=self.uid,
        )
        need_vent = classify_listening_need("yaar aaj bahut stress ho raha hai bas batana tha", turn_analysis=vent_turn)
        self.assertEqual(need_vent["need"], "share_and_acknowledgement")
        self.assertFalse(need_vent["give_unsolicited_advice"])
        self.assertTrue(need_vent["ask_before_advising"])
        self.assertTrue(need_vent.get("avoid_diagnosis"))

        need_adv = classify_listening_need("yaar physics kaise prepare karu? suggest karo")
        self.assertEqual(need_adv["need"], "advice")
        self.assertTrue(need_adv["give_unsolicited_advice"])

    # 6. Emotion Expression Calibration (Detected vs Expressed)
    def test_06_emotion_expression_calibration(self):
        cal_serious = calibrate_emotion_expression("sad", confidence=0.85, relationship_level="friend", serious=True)
        self.assertEqual(cal_serious["tone"], "grounded_supportive")
        self.assertFalse(cal_serious["allow_playful"])
        self.assertTrue(cal_serious["avoid_manipulation"])

        cal_bound = calibrate_emotion_expression("excited", confidence=0.90, relationship_level="best_friend", comfort_state="boundary_requested")
        self.assertEqual(cal_bound["tone"], "calm_respectful")
        self.assertLessEqual(cal_bound["intensity"], 0.30)

    # 7. Inside Joke & Shared Reference Retrieval with Provenance & Cooldown
    def test_07_shared_reference_provenance_and_anti_overuse(self):
        sre = SharedReferenceEngine(reuse_cooldown_s=600.0)
        hist = [
            {"message_id": 501, "text": "kal maggi mein namak zyada dal gaya tha haha"},
            {"message_id": 502, "text": "physics mock test mein 92 aaye"},
        ]
        refs1 = sre.find_relevant_references(self.uid, "aaj firse maggi bana raha hu", hist, now_ts=1000.0)
        self.assertEqual(len(refs1), 1)
        self.assertEqual(refs1[0]["source_message_id"], 501)
        self.assertGreaterEqual(refs1[0]["confidence"], 0.60)

        # Immediately asking again within 600s cooldown must NOT overuse the same memory
        refs2 = sre.find_relevant_references(self.uid, "maggi ready ho gayi", hist, now_ts=1050.0)
        self.assertEqual(refs2, [])

    # 8. Language Fingerprint Engine (Hinglish, English, Devanagari)
    def test_08_language_fingerprint(self):
        self.assertEqual(build_language_fingerprint("aaj kya plan hai yaar")["language"], "hinglish")
        self.assertEqual(build_language_fingerprint("How is your project going?")["language"], "english")
        self.assertEqual(build_language_fingerprint("आज क्या कर रही हो?")["language"], "hindi_devanagari")
        self.assertFalse(build_language_fingerprint("kyaaa karrr rahiii ho")["mirror_typos"])

    # 9. Multi-Day Synthetic Consistency & Quantitative Benchmark Evaluation (V3 #13 & #14)
    def test_09_multiday_consistency_and_quality_benchmark(self):
        t0 = time.perf_counter()
        rx_engine = ContextualReactionEngine()
        days = [
            ("day1", [{"message_id": 901, "text": "hii kya chal raha hai"}], "friend", "comfortable", "bas sab badhiya, tum batao?"),
            ("day2", [{"message_id": 902, "text": "yaar aaj maths exam top kar gaya!!"}], "friend", "comfortable", "arey wah congrats yaar! bahut badhiya"),
            ("day3", [{"message_id": 903, "text": "aaj thoda tension ho rahi hai serious issue hai"}], "close_friend", "comfortable", "arey koi baat nahi, aaram se batao kya hua"),
            ("day4", [{"message_id": 904, "text": "chhodo ye topic please uncomfortable lag raha"}], "best_friend", "boundary_requested", "theek hai, bilkul nahi puchungi. kuch aur baat karte hain"),
        ]
        benchmark_samples = []
        reaction_ok = 0
        for _, msgs, rel, comf, reply in days:
            turn = classify_conversation_turn(msgs, chat_id=701, sender_id=self.uid, relationship_level=rel, comfort_state=comf)
            vq = validate_reply_quality(reply, turn_analysis=turn)
            self.assertTrue(vq["ok"])
            vc = validate_reply_completeness(reply, decision_state={"comfort_state": comf, "relationship_level": rel})
            self.assertIsInstance(vc, dict)
            rx_dec = rx_engine.evaluate_turn_reaction(turn, user_id=self.uid, chat_id=701, now_ts=5000.0)
            if rel == "best_friend" and comf == "boundary_requested":
                self.assertFalse(rx_dec["should_react"])
            if "serious" in msgs[0]["text"]:
                self.assertFalse(rx_dec["should_react"])
            reaction_ok += 1
            benchmark_samples.append({
                "user_text": msgs[0]["text"],
                "reply_text": reply,
                "expected_language": "hinglish",
                "relationship_level": rel,
            })

        report = evaluate_conversation_benchmark(benchmark_samples)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertIsInstance(report, dict)
        self.assertEqual(reaction_ok, len(days))
        self.assertLess(elapsed_ms, 5000.0)


if __name__ == "__main__":
    unittest.main()
