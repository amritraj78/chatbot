"""Comprehensive Acceptance & Benchmark Suite for V3-V7 Capabilities (Features 1-120)."""

import asyncio
import os
import resource
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

try:
    from tests.mock_helper import setup_mocks

    setup_mocks()
except ImportError:
    import mock_helper

    mock_helper.setup_mocks()


class TestV3ToV7IntelligenceSuite(unittest.TestCase):
    def setUp(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        from nexichat.ai.feature_flags import reset_feature_flags
        from nexichat.database import cold_store as cs

        reset_feature_flags()
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._db_file = os.path.join(self._tmp_dir.name, "test_v3_v7.sqlite")
        cs.set_cold_db_path(self._db_file)

    def tearDown(self):
        from nexichat.ai.feature_flags import reset_feature_flags
        from nexichat.database import cold_store as cs

        reset_feature_flags()
        cs.set_cold_db_path(None)
        self._tmp_dir.cleanup()
        self.loop.close()

    def test_01_feature_flags_transparency_bubbles_and_typos(self):
        from nexichat.ai.chat_flow import TIMING_CONFIG, deliver_chat_reply
        from nexichat.ai.feature_flags import feature_flag_override, get_feature_flags, is_feature_enabled
        from nexichat.ai.texting_style_engine import apply_natural_texting_style

        flags = get_feature_flags()
        self.assertTrue(flags["strict_realistic_human_girl"])
        self.assertTrue(flags["allow_typo_quirks"])
        self.assertTrue(flags["allow_bubble_split"])

        scrubbed = apply_natural_texting_style(
            "Certainly! As an AI language model, main ek fictional AI character hu par real ladki hu!",
            strict_realistic_human_girl=True,
            style_drift_guard=True,
        )
        self.assertNotIn("fictional ai character", scrubbed.lower())
        self.assertNotIn("as an ai", scrubbed.lower())
        self.assertIn("ladki", scrubbed.lower())

        with feature_flag_override(allow_typo_quirks=False):
            self.assertFalse(is_feature_enabled("allow_typo_quirks"))
            cli = MagicMock(is_connected=True, me=MagicMock(id=99, is_bot=False))
            cli.send_message = AsyncMock(return_value=MagicMock(id=4201))
            cli.edit_message_text = AsyncMock(return_value=True)
            dm_msg = MagicMock(id=77, chat=MagicMock(id=88001), from_user=MagicMock(id=88001))
            with patch.dict(TIMING_CONFIG, {"typo_edit_prob": 0.05}):
                self.loop.run_until_complete(deliver_chat_reply(cli, dm_msg, "haan sab theek chal raha hai", allow_typo_edit=True))
            cli.edit_message_text.assert_not_called()

    def test_02_personality_preferences_humour_exclusions_and_fact_separation(self):
        from nexichat.ai.personality_engine import (
            get_character_opinion,
            is_humour_allowed_for_context,
            record_user_preference,
            resolve_preference_conflict,
            separate_persona_vs_user_facts,
        )

        self.assertFalse(is_humour_allowed_for_context(topic="health_distress", emotion="sad"))
        self.assertTrue(is_humour_allowed_for_context(topic="general", emotion="happy", comfort_state="comfortable"))

        op = get_character_opinion("communication")
        self.assertIsNotNone(op)
        self.assertTrue(op["open_to_correction"])

        t0 = time.time() - 500
        old_p = record_user_preference(72001, "reply_length", "long", ts=t0, source="inferred")
        new_p = record_user_preference(72001, "reply_length", "short", ts=t0 + 200, source="explicit")
        resolved = resolve_preference_conflict(old_p, new_p)
        self.assertEqual(resolved["value"], "short")
        self.assertTrue(resolved["had_conflict"])

        sep = separate_persona_vs_user_facts(["prefers short messages", "JEE 2027"])
        self.assertEqual(sep["persona_profile"]["persona_style"], "strict_realistic_human_girl")
        self.assertIn("JEE 2027", sep["user_verified_facts"])

    def test_03_pragmatics_subtext_coverage_curiosity_and_group_attribution(self):
        from nexichat.ai.pragmatics_engine import (
            detect_pragmatics_and_subtext,
            evaluate_curiosity_budget,
            evaluate_social_context,
            extract_message_coverage_items,
            interpret_micro_response,
            update_topic_thread_state,
        )

        self.assertEqual(interpret_micro_response("hm")["kind"], "low_energy_ack")
        self.assertEqual(interpret_micro_response("?")["kind"], "confusion_ping")

        vent = detect_pragmatics_and_subtext("aaj bas thak gaya hu mood off hai share karna tha")
        self.assertEqual(vent["empathy_mode"], "listen_first")
        self.assertTrue(vent["ask_before_advice"])

        unf = detect_pragmatics_and_subtext("wo actually... chodo rehne do")
        self.assertTrue(unf["unfinished"])

        corr = detect_pragmatics_and_subtext("nahi mera matlab exam next month nahi abhi hai")
        self.assertTrue(corr["correction_detected"])

        cov = extract_message_coverage_items("Kal exam hai kya? Aur notes kaise revise karu?")
        self.assertEqual(len(cov), 2)

        now = time.time()
        update_topic_thread_state(72002, 72002, topic="studies_work", text="exam focus on this", coverage_items=cov, now_ts=now - 25200)
        th2 = update_topic_thread_state(72002, 72002, topic="daily_routine", text="back after long silence", coverage_items=[], now_ts=now)
        self.assertTrue(th2["recovery_after_silence"])
        self.assertTrue(th2["topic_switched"])

        # Curiosity budget allows 2 quick followups, blocks 3rd back-to-back nagging question
        self.assertTrue(evaluate_curiosity_budget(72009, dialogue_act="share_update", allow_followup=True, now_ts=now)["allow_followup_question"])
        self.assertTrue(evaluate_curiosity_budget(72009, dialogue_act="share_update", allow_followup=True, now_ts=now + 5)["allow_followup_question"])
        self.assertFalse(evaluate_curiosity_budget(72009, dialogue_act="share_update", allow_followup=True, now_ts=now + 10)["allow_followup_question"])

        # Group participation + quoted speaker attribution + attachment fusion
        grp_quiet = evaluate_social_context(72002, -10055, "bhai chai peene chale", is_group=True, mentioned_bot=False, is_reply_to_bot=False, sender_name="Rahul")
        self.assertFalse(grp_quiet["should_participate"])

        grp_att = evaluate_social_context(
            72002, -10055, "@Anshika look at this screenshot",
            is_group=True, mentioned_bot=True, sender_name="Aman", quoted_sender_name="Riya", attachment_type="image",
        )
        self.assertTrue(grp_att["should_participate"])
        self.assertIn("Aman replied to Riya", grp_att["attribution_note"])
        self.assertIn("image attachment", grp_att["attribution_note"])

    def test_04_memory_freshness_invalidation_contradiction_and_compression(self):
        from nexichat.ai.daily_summarizer import summarize_user_day
        from nexichat.ai.history_retrieval import (
            assess_memory_freshness,
            explain_memory_contradiction,
            invalidate_derived_memories,
            retrieve_14day_context,
        )
        from nexichat.database import cold_store as cs

        uid = 72004
        now = time.time()
        self.assertEqual(assess_memory_freshness("aaj mujhe bukhar hai", now - 48 * 3600, now_ts=now)["freshness"], "expired")
        self.assertEqual(assess_memory_freshness("mera JEE exam next week hai", now - 48 * 3600, now_ts=now)["freshness"], "fresh")

        contra = explain_memory_contradiction("I prefer coffee daily", "actually ab nahi coffee band kar di", old_ts=now - 500, new_ts=now)
        self.assertTrue(contra["contradicts"])

        cs.append_cold_timeline_turn("dm", user_id=uid, role="user", text="kal exam ki tension because syllabus pending hai", ts=now - 600)
        cs.append_cold_timeline_turn("dm", user_id=uid, role="user", text="mujhe secret deleted sentence yaad rakhna", ts=now - 300)

        turns = cs.query_timeline_turns_with_ids("dm", user_id=uid, days=14, now_ts=now)
        day_sum = summarize_user_day(uid, turns=turns)
        self.assertTrue(day_sum["compression_check"]["valid"])
        self.assertGreaterEqual(len(day_sum["causality_links"]), 1)

        rem = invalidate_derived_memories(uid, text_snippet="secret deleted sentence")
        self.assertGreaterEqual(rem["timeline_removed"], 1)
        ctx = retrieve_14day_context(uid, "secret deleted sentence", now_ts=now)
        self.assertFalse(any("secret deleted sentence" in m["text"] for m in ctx["matches"]))

    def test_05_candidate_ranking_delivery_confirmation_and_concurrency_benchmark(self):
        from nexichat.ai.chat_flow import deliver_chat_reply, was_delivery_confirmed
        from nexichat.ai.engine import generate_conversational_response
        from nexichat.ai.feature_flags import feature_flag_override
        from nexichat.ai.provider_manager import AIProvider, ProviderManager
        from nexichat.ai.quality_evaluator import (
            check_conversation_state_integrity,
            evaluate_conversation_benchmark,
            score_and_select_candidate_reply,
        )

        # Response candidate comparison & strict realistic girl voice preference
        ranked = score_and_select_candidate_reply(
            [
                "As an AI language model main ek ai hu",
                "haan samajh gayi, aapke dono questions clear kar deti hu",
            ],
            coverage_items=[{"clause": "q1?", "kind": "question"}, {"clause": "q2?", "kind": "question"}],
            recent_replies=["kuch bhi"],
            strict_realistic_human_girl=True,
        )
        self.assertIn("questions clear", ranked["selected"])

        # Delivery confirmation must NOT claim delivered when Telegram returns None
        cli_fail = MagicMock(is_connected=True, me=MagicMock(id=1, is_bot=False), send_message=AsyncMock(return_value=None))
        msg_obj = MagicMock(id=501, chat=MagicMock(id=72005), from_user=MagicMock(id=72005))
        res_none = self.loop.run_until_complete(deliver_chat_reply(cli_fail, msg_obj, "hello test"))
        self.assertIsNone(res_none)
        self.assertFalse(was_delivery_confirmed(72005, 501))

        # Provider failure continuity across simulated providers
        class BrokenProv(AIProvider):
            name = "broken"
            async def generate_reply(self, messages, context=None):
                raise RuntimeError("timeout")
            async def generate_summary(self, messages):
                return ""
            async def health_check(self):
                return {"ok": False}

        class BackupProv(AIProvider):
            name = "backup"
            async def generate_reply(self, messages, context=None):
                return "haan context safe hai, bolo aage"
            async def generate_summary(self, messages):
                return "ok"
            async def health_check(self):
                return {"ok": True}

        pm = ProviderManager([BrokenProv(), BackupProv()])
        out_p = self.loop.run_until_complete(pm.generate_with_fallback([{"role": "user", "content": "hi"}], max_retries_per_provider=0))
        self.assertEqual(out_p["provider"], "backup")

        # Concurrent multi-user isolation + strict realistic human-girl verification
        import nexichat.ai.engine as ai_eng
        import nexichat.database.chatbot as cb_mod
        cb_mod._replies_cache.clear()
        cb_mod._qa_cache.clear()
        with patch.object(ai_eng, "get_chatbot_mode", AsyncMock(return_value="database")):
            strict_girl_reply = self.loop.run_until_complete(generate_conversational_response("fake bot ho kya", "Aman", user_id=72012))
        self.assertTrue(any(w in strict_girl_reply.lower() for w in ("ladki", "real")))
        self.assertNotIn("fictional ai", strict_girl_reply.lower())

        async def run_concurrent():
            t_start = time.perf_counter()
            r_a, r_b = await asyncio.gather(
                generate_conversational_response("owner kaun hai", "Aman", user_id=72010),
                generate_conversational_response("aaj mood off hai bas sun lo", "Riya", user_id=72011),
                return_exceptions=True,
            )
            elapsed_ms = (time.perf_counter() - t_start) * 1000.0
            return r_a, r_b, elapsed_ms

        ra, rb, ms = self.loop.run_until_complete(run_concurrent())
        self.assertIsInstance(ra, str)
        self.assertIsInstance(rb, str)
        self.assertNotIn("fictional ai", ra.lower())
        self.assertTrue(any(k in ra.lower() for k in ("owner", "malik", "ladki", "marzi")))

        integrity = check_conversation_state_integrity(
            user_id=72010,
            turns=[{"user_id": 72010, "ts": 100.0}, {"user_id": 72010, "ts": 110.0}],
        )
        self.assertTrue(integrity["healthy"])

        bench = evaluate_conversation_benchmark([
            {"reply": ra, "expected_keywords": ["owner", "malik", "marzi"], "latency_ms": ms / 2.0},
            {"reply": rb, "expected_keywords": ["sun", "stress", "theek", "batao"], "latency_ms": ms / 2.0},
        ])
        rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        self.assertGreaterEqual(bench["avg_completeness"], 0.75)
        self.assertEqual(bench["repetition_rate"], 0.0)
        self.assertGreater(rss_kb, 0)
