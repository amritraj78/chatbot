"""Comprehensive 24-scenario test suite for Master Prompt V2: Message Understanding, Tagging & Contextual Reactions."""

from __future__ import annotations
import tests.mock_helper  # noqa: F401

import asyncio
import types
import unittest

from nexichat.ai.chat_flow import ChatTurnCoordinator, TIMING_CONFIG
from nexichat.ai.message_understanding import (
    COMFORT_TAGS,
    COMPLETENESS_TAGS,
    EMOTION_TAGS,
    INTENT_TAGS,
    REACTION_TAGS,
    RELATIONSHIP_TAGS,
    RESPONSE_STRATEGY_TAGS,
    SITUATION_TAGS,
    classify_conversation_turn,
    classify_message,
    validate_tag_envelope,
)
from nexichat.ai.telegram_reaction_engine import ContextualReactionEngine
from nexichat.database.annotation_store import annotation_store


class _FakeUser:
    def __init__(self, uid: int, first_name: str = "Aarav"):
        self.id = uid
        self.first_name = first_name
        self.username = f"user_{uid}"
        self.is_bot = False


class _FakeChat:
    def __init__(self, cid: int):
        from pyrogram.enums import ChatType
        self.id = cid
        self.type = ChatType.PRIVATE


class _FakeMessage:
    def __init__(self, mid: int, cid: int, uid: int, text: str):
        self.id = mid
        self.chat = _FakeChat(cid)
        self.from_user = _FakeUser(uid)
        self.text = text
        self.caption = None
        self.reply_to_message = None
        self.reply_to_message_id = None
        self.business_connection_id = None
        self.replies = []

    async def reply_text(self, text: str, **kwargs):
        self.replies.append(text)
        return types.SimpleNamespace(id=self.id + 1000, text=text)


class _FakeClient:
    def __init__(self, *, fail_reaction: bool = False):
        self.fail_reaction = fail_reaction
        self.reactions = []
        self.sent_messages = []

    async def get_me(self):
        return types.SimpleNamespace(id=999001, is_bot=False, first_name="Anshika")

    async def read_chat_history(self, chat_id, max_id=0):
        return True

    async def send_chat_action(self, chat_id, action, **kwargs):
        return True

    async def send_reaction(self, chat_id, message_id, emoji):
        if self.fail_reaction:
            raise RuntimeError("REACTION_INVALID")
        self.reactions.append((chat_id, message_id, emoji))
        return True

    async def send_message(self, chat_id, text, **kwargs):
        self.sent_messages.append((chat_id, text))
        return types.SimpleNamespace(id=5000 + len(self.sent_messages), text=text)


class TestMasterV2UnderstandingAndReactions(unittest.TestCase):
    def setUp(self):
        self.engine = ContextualReactionEngine()
        annotation_store.delete_user_annotations(880001)
        annotation_store.delete_user_annotations(880002)

    def tearDown(self):
        annotation_store.delete_user_annotations(880001)
        annotation_store.delete_user_annotations(880002)

    # 1. Single-message tagging & strict allowlist adherence
    def test_01_single_message_tagging_schema(self):
        tag = classify_message("hi kaise ho", message_id=101, chat_id=501, sender_id=880001)
        self.assertEqual(tag["message_id"], 101)
        self.assertTrue(set(tag["intent_tags"]).issubset(INTENT_TAGS))
        self.assertTrue(set(tag["situation_tags"]).issubset(SITUATION_TAGS))
        self.assertIn(tag["relationship_tag"], RELATIONSHIP_TAGS)
        self.assertIn(tag["comfort_tag"], COMFORT_TAGS)
        self.assertTrue(set(tag["completeness_tags"]).issubset(COMPLETENESS_TAGS))
        self.assertTrue(set(tag["response_strategy"]).issubset(RESPONSE_STRATEGY_TAGS))
        self.assertIn(tag["reaction"]["tag"], REACTION_TAGS)

    # 2. Multi-message burst tagging
    def test_02_multi_message_burst_tagging(self):
        msgs = [
            {"message_id": 201, "text": "suno na"},
            {"message_id": 202, "text": "aaj exam ka result aaya"},
            {"message_id": 203, "text": "main top kar gaya finally!!"},
        ]
        res = classify_conversation_turn(msgs, chat_id=501, sender_id=880001)
        self.assertEqual(len(res["message_tags"]), 3)
        self.assertIn("multi_message_burst", res["turn_tag"]["completeness_tags"])
        self.assertIn("achievement", res["turn_tag"]["intent_tags"])

    # 3. Story opening + continuation + conclusion detection
    def test_03_story_continuation_and_conclusion(self):
        msgs = [
            {"message_id": 301, "text": "ek baat bataun suno"},
            {"message_id": 302, "text": "fir achanak light chali gayi"},
            {"message_id": 303, "text": "akhir mein sab hasne lage haha"},
        ]
        res = classify_conversation_turn(msgs, chat_id=501, sender_id=880001)
        self.assertIn("story_opening", res["message_tags"][0]["intent_tags"])
        self.assertIn("story_continuation", res["message_tags"][1]["intent_tags"])
        self.assertIn("complete_conversation_turn", res["turn_tag"]["completeness_tags"])

    # 4. Incomplete thought detection
    def test_04_incomplete_thought_detection(self):
        tag = classify_message("ruko ek min...", message_id=401, chat_id=501, sender_id=880001)
        self.assertIn("incomplete_thought", tag["completeness_tags"])

    # 5. Intent classification across diverse intents
    def test_05_intent_classification(self):
        self.assertIn("greeting", classify_message("good morning")["intent_tags"])
        self.assertIn("question", classify_message("tum kahan se ho?")["intent_tags"])
        self.assertIn("humour", classify_message("hahaha bhai kya joke mara 😂")["intent_tags"])
        self.assertIn("achievement", classify_message("mera selection ho gaya job lag gayi")["intent_tags"])
        self.assertIn("farewell", classify_message("chalo bye good night")["intent_tags"])

    # 6. Emotion classification with confidence and evidence
    def test_06_emotion_confidence_and_evidence(self):
        tag = classify_message("yaar aaj bahut sad aur tired feel ho raha hai")
        self.assertTrue(len(tag["emotion_tags"]) >= 1)
        em = tag["emotion_tags"][0]
        self.assertIn(em["label"], EMOTION_TAGS)
        self.assertGreaterEqual(em["confidence"], 0.6)
        self.assertTrue(bool(em["evidence"]))

    # 7. Contextual situation tagging
    def test_07_contextual_situation_tagging(self):
        res_study = classify_message("kal physics ka exam hai syllabus bahut bada hai")
        self.assertIn("study_discussion", res_study["situation_tags"])
        res_serious = classify_message("yaar sach mein bahut problem ho gayi depression lag raha")
        self.assertIn("serious_discussion", res_serious["situation_tags"])

    # 8. Relationship and comfort tagging
    def test_08_relationship_and_comfort_tagging(self):
        tag_ok = classify_message("hello", relationship_level="best_friend", comfort_state="comfortable")
        self.assertEqual(tag_ok["relationship_tag"], "best_friend")
        self.assertEqual(tag_ok["comfort_tag"], "comfortable")
        tag_bound = classify_message("stop it leave me alone i am uncomfortable", relationship_level="friend")
        self.assertIn(tag_bound["comfort_tag"], ("uncomfortable", "boundary_requested"))

    # 9. Reaction eligibility (plain greeting/question suppressed)
    def test_09_reaction_eligibility_rules(self):
        t_hi = classify_conversation_turn([{"message_id": 901, "text": "hello"}], chat_id=501, sender_id=880001)
        dec_hi = self.engine.evaluate_turn_reaction(t_hi, user_id=880001, chat_id=501, now_ts=1000.0)
        self.assertFalse(dec_hi["should_react"])

        t_q = classify_conversation_turn([{"message_id": 902, "text": "kal class kab hai?"}], chat_id=501, sender_id=880001)
        dec_q = self.engine.evaluate_turn_reaction(t_q, user_id=880001, chat_id=501, now_ts=1000.0)
        self.assertFalse(dec_q["should_react"])

    # 10. Target message selection inside multi-message burst
    def test_10_target_message_selection_in_burst(self):
        msgs = [
            {"message_id": 1001, "text": "suno"},
            {"message_id": 1002, "text": "mera interview clear ho gaya aur job lag gayi!!"},
            {"message_id": 1003, "text": "ab party deni padegi"},
        ]
        res = classify_conversation_turn(msgs, chat_id=501, sender_id=880001)
        self.assertEqual(res["reaction_target_message_id"], 1002)

    # 11. Cooldown and rolling window frequency limits
    def test_11_cooldown_and_window_limits(self):
        client = _FakeClient()
        t1 = classify_conversation_turn([{"message_id": 1101, "text": "hahaha lmao so funny 😂"}], chat_id=501, sender_id=880001)
        d1 = self.engine.evaluate_turn_reaction(t1, user_id=880001, chat_id=501, now_ts=2000.0)
        self.assertTrue(d1["should_react"])
        ok1 = asyncio.run(self.engine.send_contextual_reaction(client, 501, d1, user_id=880001, now_ts=2000.0))
        self.assertTrue(ok1)

        # Within 45s cooldown -> blocked
        t2 = classify_conversation_turn([{"message_id": 1102, "text": "hahaha another joke 😂"}], chat_id=501, sender_id=880001)
        d2 = self.engine.evaluate_turn_reaction(t2, user_id=880001, chat_id=501, now_ts=2010.0)
        self.assertFalse(d2["should_react"])
        self.assertEqual(d2["reason"], "cooldown_active")

        # After cooldown (2nd and 3rd succeed), 4th within 300s window blocked
        for idx, ts in enumerate((2060.0, 2120.0), start=1103):
            ti = classify_conversation_turn([{"message_id": idx, "text": "hahaha funny 😂"}], chat_id=501, sender_id=880001)
            di = self.engine.evaluate_turn_reaction(ti, user_id=880001, chat_id=501, now_ts=ts)
            self.assertTrue(di["should_react"])
            asyncio.run(self.engine.send_contextual_reaction(client, 501, di, user_id=880001, now_ts=ts))

        t4 = classify_conversation_turn([{"message_id": 1105, "text": "hahaha funny 😂"}], chat_id=501, sender_id=880001)
        d4 = self.engine.evaluate_turn_reaction(t4, user_id=880001, chat_id=501, now_ts=2180.0)
        self.assertFalse(d4["should_react"])
        self.assertEqual(d4["reason"], "window_rate_limited")

    # 12. Duplicate reaction prevention
    def test_12_duplicate_reaction_prevention(self):
        client = _FakeClient()
        t1 = classify_conversation_turn([{"message_id": 1201, "text": "hahaha funny 😂"}], chat_id=501, sender_id=880001)
        d1 = self.engine.evaluate_turn_reaction(t1, user_id=880001, chat_id=501, now_ts=3000.0)
        self.assertTrue(d1["should_react"])
        asyncio.run(self.engine.send_contextual_reaction(client, 501, d1, user_id=880001, now_ts=3000.0))

        d_dup = self.engine.evaluate_turn_reaction(t1, user_id=880001, chat_id=501, now_ts=3100.0)
        self.assertFalse(d_dup["should_react"])
        self.assertEqual(d_dup["reason"], "duplicate_reaction")

    # 13. Unsupported reaction emoji handling
    def test_13_unsupported_reaction_handling(self):
        t1 = classify_conversation_turn([{"message_id": 1301, "text": "hahaha funny 😂"}], chat_id=501, sender_id=880001)
        d1 = self.engine.evaluate_turn_reaction(t1, user_id=880001, chat_id=501, now_ts=4000.0, allowlist={"👍"})
        self.assertFalse(d1["should_react"])
        self.assertEqual(d1["reason"], "unsupported_or_ineligible")

    # 14. Telegram reaction API failure does NOT raise or block text reply
    def test_14_telegram_reaction_api_failure_safe(self):
        client = _FakeClient(fail_reaction=True)
        t1 = classify_conversation_turn([{"message_id": 1401, "text": "hahaha funny 😂"}], chat_id=501, sender_id=880001)
        d1 = self.engine.evaluate_turn_reaction(t1, user_id=880001, chat_id=501, now_ts=4500.0)
        self.assertTrue(d1["should_react"])
        ok = asyncio.run(self.engine.send_contextual_reaction(client, 501, d1, user_id=880001, now_ts=4500.0))
        self.assertFalse(ok)

    # 15. Serious-message reaction suppression (even with joking emoji)
    def test_15_serious_message_suppresses_reaction_even_with_laugh_emoji(self):
        msgs = [{"message_id": 1501, "text": "yaar aaj mera accident ho gaya aur family mein bahut serious problem hai 😂"}]
        res = classify_conversation_turn(msgs, chat_id=501, sender_id=880001)
        dec = self.engine.evaluate_turn_reaction(res, user_id=880001, chat_id=501, now_ts=5000.0)
        self.assertFalse(dec["should_react"])
        self.assertIn(dec["reason"], ("sensitive_situation", "sensitive_emotion", "unsupported_or_ineligible"))

    # 16. Humorous message reaction selection
    def test_16_humorous_message_reaction(self):
        res = classify_conversation_turn([{"message_id": 1601, "text": "bhai tune kya mast joke mara hahahaha 😂"}], chat_id=501, sender_id=880001)
        dec = self.engine.evaluate_turn_reaction(res, user_id=880001, chat_id=501, now_ts=5500.0)
        self.assertTrue(dec["should_react"])
        self.assertEqual(dec["emoji"], "😂")

    # 17. Achievement / good news reaction selection
    def test_17_achievement_reaction_selection(self):
        res = classify_conversation_turn([{"message_id": 1701, "text": "finally exam pass ho gaya aur top kiya!!"}], chat_id=501, sender_id=880001)
        dec = self.engine.evaluate_turn_reaction(res, user_id=880001, chat_id=501, now_ts=6000.0)
        self.assertTrue(dec["should_react"])
        self.assertIn(dec["emoji"], ("🎉", "🙌", "🔥"))

    # 18. Message-level vs turn-level tag consistency
    def test_18_message_vs_turn_consistency(self):
        msgs = [
            {"message_id": 1801, "text": "yaar ek cheez batani thi"},
            {"message_id": 1802, "text": "aaj bahut bura din gaya tension ho rahi hai"},
        ]
        res = classify_conversation_turn(msgs, chat_id=501, sender_id=880001)
        self.assertFalse(res["turn_tag"]["reaction"]["appropriate"])
        self.assertEqual(len(res["message_tags"]), 2)

    # 19. History-informed classification
    def test_19_history_informed_classification(self):
        hist = [{"text": "kal mera maths exam tha bahut tough tha"}]
        tag = classify_message("aaj maths exam ka paper check hua", history_matches=hist)
        self.assertIn("follow_up_discussion", tag["situation_tags"])

    # 20. Mid-generation arrival compatibility with ChatTurnCoordinator + Master V2
    def test_20_coordinator_integration_and_persistence(self):
        coord = ChatTurnCoordinator()
        client = _FakeClient()
        msg = _FakeMessage(2001, 501, 880001, "finally mera exam pass ho gaya!!")
        saved_cfg = dict(TIMING_CONFIG)
        try:
            TIMING_CONFIG.update({
                "debounce_quiet_s": 0.0,
                "debounce_max_wait_s": 0.0,
                "read_delay_min": 0.0,
                "read_delay_max": 0.0,
                "post_read_min": 0.0,
                "post_read_max": 0.0,
                "typing_min": 0.0,
                "typing_max": 0.0,
                "global_cross_chat_gap_s": 0.0,
                "spontaneous_sticker_prob": 0.0,
                "typo_edit_prob": 0.0,
            })

            async def _factory(text, latest):
                return "arey wah congrats yaar! bahut badhiya"

            out = asyncio.run(coord.process_text_turn(client, msg, msg.text, _factory, bot_id=1))
            self.assertTrue(bool(out))
            recent = annotation_store.get_recent_user_annotations(880001, limit=5)
            self.assertGreaterEqual(len(recent), 1)
        finally:
            TIMING_CONFIG.clear()
            TIMING_CONFIG.update(saved_cfg)

    # 21. Multi-user reaction isolation
    def test_21_multi_user_reaction_isolation(self):
        client = _FakeClient()
        t_a = classify_conversation_turn([{"message_id": 2101, "text": "hahaha funny 😂"}], chat_id=501, sender_id=880001)
        d_a = self.engine.evaluate_turn_reaction(t_a, user_id=880001, chat_id=501, now_ts=7000.0)
        asyncio.run(self.engine.send_contextual_reaction(client, 501, d_a, user_id=880001, now_ts=7000.0))

        # User B at the exact same timestamp is NOT affected by User A's cooldown
        t_b = classify_conversation_turn([{"message_id": 2102, "text": "hahaha funny 😂"}], chat_id=502, sender_id=880002)
        d_b = self.engine.evaluate_turn_reaction(t_b, user_id=880002, chat_id=502, now_ts=7001.0)
        self.assertTrue(d_b["should_react"])

    # 22. User opt-out preference persistence
    def test_22_user_reaction_opt_out_persistence(self):
        self.engine.set_user_reactions_enabled(880001, False)
        self.assertFalse(self.engine.is_user_reactions_enabled(880001))
        t1 = classify_conversation_turn([{"message_id": 2201, "text": "hahaha funny 😂"}], chat_id=501, sender_id=880001)
        d1 = self.engine.evaluate_turn_reaction(t1, user_id=880001, chat_id=501, now_ts=8000.0)
        self.assertFalse(d1["should_react"])
        self.assertEqual(d1["reason"], "user_opted_out")

    # 23. Memory and tag deletion
    def test_23_memory_and_tag_deletion(self):
        t1 = classify_conversation_turn([{"message_id": 2301, "text": "exam pass ho gaya!!"}], chat_id=501, sender_id=880001)
        annotation_store.save_turn_analysis(user_id=880001, chat_id=501, analysis=t1)
        self.assertGreaterEqual(len(annotation_store.get_recent_user_annotations(880001)), 1)
        deleted = annotation_store.delete_user_annotations(880001)
        self.assertGreaterEqual(deleted, 1)
        self.assertEqual(annotation_store.get_recent_user_annotations(880001), [])

    # 24. Strict validate_tag_envelope rejects hallucinated tags & clamps confidence
    def test_24_validate_tag_envelope_strict_allowlist(self):
        dirty = {
            "message_id": 2401,
            "intent_tags": ["greeting", "hallucinated_intent"],
            "emotion_tags": [
                {"label": "happy", "confidence": 1.8, "evidence": "yay"},
                {"label": "made_up_emotion", "confidence": 0.9, "evidence": "bad"},
            ],
            "situation_tags": ["casual_chat", "fake_situation"],
            "relationship_tag": "invalid_level",
            "comfort_tag": "invalid_comfort",
            "completeness_tags": ["invalid_comp"],
            "response_strategy": ["invalid_strat"],
            "reaction": {"tag": "invalid_rx", "candidate": "💩", "confidence": 5.0, "appropriate": True},
        }
        clean = validate_tag_envelope(dirty)
        self.assertEqual(clean["intent_tags"], ["greeting"])
        self.assertEqual(len(clean["emotion_tags"]), 1)
        self.assertEqual(clean["emotion_tags"][0]["confidence"], 1.0)
        self.assertEqual(clean["situation_tags"], ["casual_chat"])
        self.assertEqual(clean["relationship_tag"], "unknown")
        self.assertEqual(clean["comfort_tag"], "neutral")
        self.assertEqual(clean["completeness_tags"], ["complete_message"])
        self.assertEqual(clean["response_strategy"], ["short_response"])
        self.assertEqual(clean["reaction"]["tag"], "no_reaction")
        self.assertEqual(clean["reaction"]["confidence"], 1.0)


    # 25. Modular Master V2 components: intent_classifier, message_classifier, reaction_manager, reply_validator, conversation_events
    def test_25_modular_components_and_reply_validator(self):
        from nexichat.ai.intent_classifier import classify_intents
        from nexichat.ai.message_classifier import classify_message_signals
        from nexichat.ai.reaction_manager import detect_reaction_preference_change
        from nexichat.ai.reply_validator import validate_reply_quality

        ic = classify_intents("aaj kya hua? aur exam kaisa tha?")
        self.assertIn("multi_question", ic["intent_tags"])
        self.assertTrue(ic["requires_answer"])

        mc = classify_message_signals("Arey yaar aaj college mein kya hua 😂", relationship_level="friend")
        self.assertIn("humour", mc["intent_tags"])
        self.assertIn("study_discussion", mc["situation_tags"])

        self.assertFalse(detect_reaction_preference_change("please reaction mat do"))
        self.assertTrue(detect_reaction_preference_change("you can react now"))

        serious_turn = classify_conversation_turn(
            [{"message_id": 2501, "text": "yaar aaj bahut serious problem ho gayi hai"}],
            chat_id=501,
            sender_id=880001,
        )
        vq = validate_reply_quality("arre koi baat nahi 😂 #intent_tag", turn_analysis=serious_turn)
        self.assertFalse(vq["ok"])
        self.assertNotIn("😂", vq["sanitized_reply"])
        self.assertNotIn("#intent_tag", vq["sanitized_reply"])

        self.assertTrue(
            annotation_store.record_conversation_event(
                user_id=880001,
                chat_id=501,
                event_type="reply_validated",
                payload={"reasons": vq["reasons"]},
                message_id=2501,
            )
        )
        self.assertTrue(
            annotation_store.update_message_tags(
                user_id=880001,
                chat_id=501,
                message_id=2501,
                updated_tags=serious_turn["turn_tag"],
            )
        )


if __name__ == "__main__":
    unittest.main()
