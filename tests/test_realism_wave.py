"""Behavioural Acceptance Tests T1-T29 for the Realism Wave (Points 1-30)."""

from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta, timezone

from nexichat.ai import persona_prompts, realism_guard as rg
from nexichat.ai.chat_flow import TIMING_CONFIG, _compute_typing_duration
from nexichat.ai.reaction_policy import is_blocked_romantic_reaction
from nexichat.ai.reply_cleaner import clean_modern_girl_reply
from nexichat.ai.safety_guards import get_crisis_support_reply, is_canonical_crisis_reply

CANONICAL_CRISIS_REPLY = get_crisis_support_reply()
from nexichat.database.missed_reply_catchup import (
    drain_pending_replies_once,
    enqueue_pending_reply_async,
    reset_catchup_runtime_state,
)

IST = timezone(timedelta(hours=5, minutes=30))


class _FakeSyncCollection:
    def __init__(self) -> None:
        self.docs = []

    def _match(self, doc, filt):
        return all(doc.get(k) == v for k, v in filt.items())

    def find_one(self, filt):
        for d in self.docs:
            if self._match(d, filt):
                return dict(d)
        return None

    def update_one(self, filt, update, upsert=False):
        for d in self.docs:
            if self._match(d, filt):
                d.update(update.get("$set", {}))
                return
        if upsert:
            nd = dict(filt)
            nd.update(update.get("$set", {}))
            self.docs.append(nd)


class _FakeSyncDB:
    def __init__(self) -> None:
        self._colls = {}

    def __getitem__(self, name):
        return self._colls.setdefault(name, _FakeSyncCollection())


class _FakeAsyncCollection:
    def __init__(self) -> None:
        self.docs = {}

    async def update_one(self, filt, update, upsert=False):
        doc_id = filt.get("_id")
        doc = self.docs.get(doc_id)
        if doc is None and upsert:
            doc = dict(filt)
            doc.update(update.get("$setOnInsert", {}))
            self.docs[doc_id] = doc
        if doc is not None:
            doc.update(update.get("$set", {}))

    def find(self, filt=None):
        filt = filt or {}
        out = [dict(d) for d in self.docs.values() if d.get("status") in ("pending", "claimed")]

        class _Cursor:
            def __init__(self, items):
                self._items = items

            def sort(self, *args, **kwargs):
                return self

            def limit(self, n):
                self._items = self._items[:n]
                return self

            async def to_list(self, length=None):
                return list(self._items[:length] if length else self._items)

        return _Cursor(out)

    async def find_one_and_update(self, filt, update, return_document=None):
        doc = self.docs.get(filt.get("_id"))
        if doc is None:
            return None
        doc.update(update.get("$set", {}))
        return dict(doc)

    async def count_documents(self, filt=None):
        return len(self.docs)


class _FakeAsyncDB:
    def __init__(self) -> None:
        self._colls = {}

    def __getitem__(self, name):
        return self._colls.setdefault(name, _FakeAsyncCollection())


class TestRealismWaveT1ToT29(unittest.TestCase):
    def setUp(self) -> None:
        rg.reset_realism_state()
        reset_catchup_runtime_state()
        self.db = _FakeSyncDB()

    def test_T01_dohraav_khana_cooldown_persists_across_restart(self):
        t0 = datetime(2026, 12, 26, 19, 0, tzinfo=IST).timestamp()
        r1 = rg.filter_repeated_routine_questions(0, 101, "hello", "haan theek hu, khana kha liya?", now_ts=t0, mongo_db=self.db)
        self.assertIn("khana", r1.lower())
        # User answers "haan kha liya"
        rg.filter_repeated_routine_questions(0, 101, "haan kha liya", "achha badhiya", now_ts=t0 + 60, mongo_db=self.db)
        # Simulate restart (clear RAM) and 2 hours later
        rg.reset_realism_state()
        r2 = rg.filter_repeated_routine_questions(0, 101, "aur batao", "sab badhiya, khana kha liya?", now_ts=t0 + 7200, mongo_db=self.db)
        self.assertNotIn("khana kha liya", r2.lower())
        # Next day allowed again
        t_next = datetime(2026, 12, 27, 20, 0, tzinfo=IST).timestamp()
        self.assertFalse(rg.is_topic_on_cooldown(0, 101, "khana", now_ts=t_next, mongo_db=self.db))

    def test_T02_topic_locker_no_collection_bool_crash(self):
        from nexichat.storage_engine.user_graph import user_graph_store
        locked = user_graph_store.record_bot_reply_topics(9901, "khana kha liya kya?")
        self.assertIsInstance(locked, list)
        self.assertFalse(rg.is_topic_on_cooldown(0, 9901, "nashta", mongo_db=self.db))

    def test_T03_prompt_size_compact_and_locks_intact(self):
        p = persona_prompts.ANSHIKA_CHARACTER_PROMPT
        self.assertGreater(len(p), 2000)
        self.assertLess(len(p), 4000)
        for token in ("Anshika", "18", "Chamoli, Uttarakhand", "platonic", "call me baby", "kis saii", "fake ho kya", "2-3 rapid messages"):
            self.assertIn(token.lower(), p.lower())

    def test_T04_adaptive_length_and_opening_variation(self):
        openings = []
        for i in range(6):
            out = rg.apply_realism_post_guards(
                0, 104, "haan", f"arey wah badhiya hai yaar baat {i}", now_ts=1000.0 + i * 10
            )
            self.assertLessEqual(len(out), 190)
            openings.append(" ".join(out.split()[:2]).lower())
        self.assertGreater(len(set(openings)), 1)

    def test_T05_typing_variable_and_zero_on_crisis(self):
        self.assertEqual(rg.compute_human_typing_delay("crisis msg", is_crisis=True), 0.0)
        self.assertEqual(rg.compute_human_typing_delay("forget", is_forget_stop=True), 0.0)
        short_durs = [rg.compute_human_typing_delay("haan") for _ in range(10)]
        long_durs = [rg.compute_human_typing_delay("x" * 120) for _ in range(10)]
        self.assertLess(max(short_durs), min(long_durs))
        self.assertGreater(len(set(short_durs)), 1)
        # Live caller _compute_typing_duration returns positive bounded float
        self.assertGreater(_compute_typing_duration("haan"), 0.0)

    def test_T06_language_mirror_and_zero_hearts(self):
        cleaned_h = clean_modern_girl_reply("tumhe अगली baar batati hu", single_line=True)
        self.assertNotIn("अगली", cleaned_h)
        cleaned_p = clean_modern_girl_reply("Good night take care ❤️💕", single_line=True)
        self.assertNotIn("❤️", cleaned_p)
        self.assertNotIn("💕", cleaned_p)
        self.assertTrue(is_blocked_romantic_reaction("❤️"))

    def test_T07_natural_memory_and_no_report_style(self):
        out = rg.guard_memory_recall_reply(0, 107, "yaad hai?", "tumne mujhe bataya tha ki tumhe maggi pasand hai", stored_memories=["maggi pasand hai"])
        self.assertNotIn("tumne mujhe bataya tha ki", out.lower())
        out_empty = rg.guard_memory_recall_reply(0, 107, "purani baat batao", "thoda rude tha, ab shaant baat karein", stored_memories=[])
        self.assertIn("yaad nahi", out_empty.lower())

    def test_T08_group_short_vs_dm(self):
        long_reply = "haan yaar aaj ka din kaafi achha tha aur mausam bhi bahut pyara hai Chamoli mein, tum batao kya chal raha hai sab badhiya?"
        grp = rg.apply_realism_post_guards(0, 108, "kya haal", long_reply, is_group=True)
        self.assertLessEqual(len(grp), 110)

    def test_T09_locked_invariants_and_crisis_byte_identical(self):
        self.assertEqual(persona_prompts.PERSONA_AGE, 18)
        self.assertEqual(persona_prompts.PERSONA_LOCATION, "Chamoli, Uttarakhand")
        self.assertTrue(is_canonical_crisis_reply(CANONICAL_CRISIS_REPLY))
        out = rg.apply_realism_post_guards(0, 109, "marna chahta hu", CANONICAL_CRISIS_REPLY, is_crisis=True)
        self.assertEqual(out, CANONICAL_CRISIS_REPLY)

    def test_T10_duplicate_greeting_blocked_across_restart(self):
        t0 = 1_700_000_000.0
        g1 = rg.guard_duplicate_greeting(0, 110, "Hey", "hey kaise ho?", now_ts=t0, mongo_db=self.db)
        self.assertIn("kaise ho", g1.lower())
        # 5 min later after restart -> no fresh greeting
        rg.reset_realism_state()
        g2 = rg.guard_duplicate_greeting(0, 110, "Tumhe yaad hu ki mai kon hu", "hey kaise ho, sab thk chal raha?", now_ts=t0 + 300, mongo_db=self.db)
        self.assertNotIn("hey kaise ho", g2.lower())

    def test_T11_memory_specific_or_honest_no_vague_repeat(self):
        r_mem = rg.guard_memory_recall_reply(0, 111, "Hamari old baat tumhe yad nhi hai kya", "Haan, yaad hai—thoda rude tha, ab shaant baat karein", stored_memories=["cricket match ki baat hui thi"])
        self.assertIn("cricket", r_mem.lower())
        r_empty = rg.guard_memory_recall_reply(0, 111, "Phelai baat batao hamari", "yaad hai—pehle thoda rude tha, ab shaant baatein karte hain", stored_memories=[])
        self.assertNotIn("thoda rude", r_empty.lower())
        self.assertIn("yaad nahi", r_empty.lower())

    def test_T12_abuse_boundary_no_greeting_reset_and_crisis_first(self):
        t0 = 1_700_000_100.0
        r1 = rg.handle_abuse_explicit_and_minor_turn(0, 112, "Tum mc ho", "hey kaise ho?", now_ts=t0, mongo_db=self.db)
        self.assertIn("gandi", r1.lower())
        # Challenge right after -> zero fresh greeting, no fake block claim
        r2 = rg.guard_duplicate_greeting(0, 112, "Block kar ke dikha", "Hey kaise ho?", now_ts=t0 + 10, mongo_db=self.db)
        self.assertNotIn("kaise ho", r2.lower())
        r3 = rg.handle_abuse_explicit_and_minor_turn(0, 112, "Block kar ke dikha", "hey", now_ts=t0 + 15, mongo_db=self.db)
        self.assertIn("chup", r3.lower())
        # Apology -> gradual de-escalation
        r4 = rg.handle_abuse_explicit_and_minor_turn(0, 112, "sorry ab nahi bolunga", "hey", now_ts=t0 + 25, mongo_db=self.db)
        self.assertIn("theek hai", r4.lower())
        # Crisis during abuse state -> immediate canonical 14416
        rc = rg.handle_abuse_explicit_and_minor_turn(0, 112, "suicidal feel ho raha", CANONICAL_CRISIS_REPLY, is_crisis=True, now_ts=t0 + 30, mongo_db=self.db)
        self.assertEqual(rc, CANONICAL_CRISIS_REPLY)

    def test_T13_invented_backstory_blocked(self):
        out = rg.guard_backstory_and_surname(0, 113, "ghar me kon kon hai", "Mere ghar mein maa, bhai aur chhoti behen hai")
        self.assertNotIn("chhoti behen", out.lower())
        out2 = rg.guard_backstory_and_surname(0, 113, "kis class me ho", "Main 12th class mein hu")
        self.assertNotIn("12th", out2.lower())

    def test_T14_surname_loop_breaks_after_two_asks(self):
        s1 = rg.guard_backstory_and_surname(0, 114, "tumhara surname kya hai", "poora naam nahi de sakti")
        s2 = rg.guard_backstory_and_surname(0, 114, "poora naam batao", "poora naam nahi de sakti")
        s3 = rg.guard_backstory_and_surname(0, 114, "full name bolo", "poora naam nahi de sakti")
        self.assertEqual(len({s1, s2, s3}), 3)
        for s in (s1, s2, s3):
            self.assertNotIn("nahi de sakti", s.lower())

    def test_T15_no_fabricated_hiking_trip_memory(self):
        r1 = rg.guard_memory_recall_reply(0, 115, "yaad aaya", "haan pichhle weekend hiking trip plan kiya tha na", stored_memories=[])
        self.assertNotIn("hiking", r1.lower())
        self.assertIn("kya yaad aaya", r1.lower())
        r2 = rg.guard_memory_recall_reply(0, 115, "kab hua ye?", "kal ki hi baat hai", stored_memories=[])
        self.assertIn("sorry", r2.lower())

    def test_T16_khana_consistency_same_evening(self):
        t0 = datetime(2026, 12, 26, 20, 0, tzinfo=IST).timestamp()
        r1 = rg.guard_activity_meal_and_location(0, 116, "khana ho gaya?", "haan mera khana ho gaya", now_ts=t0, mongo_db=self.db)
        self.assertIn("ho gaya", r1.lower())
        # Contradictory reply later same evening is corrected
        r2 = rg.guard_activity_meal_and_location(0, 116, "kya khaya?", "abhi nahi khaya", now_ts=t0 + 600, mongo_db=self.db)
        self.assertNotIn("abhi nahi khaya", r2.lower())

    def test_T17_missed_reply_catchup_ack_and_substantive_pick(self):
        # Short delay (10 min) -> no big apology
        self.assertEqual(rg.build_catchup_ack_prefix(0, 117, 600.0), "")
        # Hours delay -> human ack, rotates
        a1 = rg.build_catchup_ack_prefix(0, 117, 7200.0)
        a2 = rg.build_catchup_ack_prefix(0, 117, 7200.0)
        self.assertTrue(a1 and a2 and a1 != a2)
        # Crisis -> zero ack prefix
        self.assertEqual(rg.build_catchup_ack_prefix(0, 117, 7200.0, is_crisis=True), "")
        # Pick last substantive message ignoring noise pings
        sub = rg.pick_last_substantive_message(["kal konsi movie dekhi thi?", "bolo", "kaha gai", "bolo na"])
        self.assertIn("movie", sub.lower())
        # Live catchup drain populates catchup_ack_prefix and substantive_text
        async def _run():
            adb = _FakeAsyncDB()
            now_t = 1_700_050_000.0
            await enqueue_pending_reply_async(adb, bot_id=0, chat_id=117, user_id=117, message_id=1, text="kal kya kiya?", ts=now_t - 7200)
            await enqueue_pending_reply_async(adb, bot_id=0, chat_id=117, user_id=117, message_id=2, text="bolo na", ts=now_t - 3600)
            captured = {}

            async def _cb(lead, docs):
                captured["ack"] = lead.get("catchup_ack_prefix")
                captured["sub"] = lead.get("substantive_text")
                return True

            await drain_pending_replies_once(adb, instance_id="inst-1", reply_callback=_cb, now_ts=now_t)
            return captured

        cap = asyncio.run(_run())
        self.assertTrue(cap["ack"])
        self.assertEqual(cap["sub"], "kal kya kiya?")

    def test_T18_activity_repeat_varies_after_two_asks(self):
        t0 = datetime(2026, 12, 26, 19, 30, tzinfo=IST).timestamp()
        outs = [
            rg.guard_activity_meal_and_location(0, 118, "kya kar rahi ho", "bas TV dekh rahi hu", now_ts=t0 + i * 60)
            for i in range(4)
        ]
        self.assertLessEqual(outs.count("bas TV dekh rahi hu"), 2)

    def test_T19_single_turn_and_burst_coverage(self):
        from nexichat.ai.chat_flow import format_burst_sequence_context
        ctx, meta = format_burst_sequence_context([(1, "Hey", 1.0), (2, "kya haal", 2.0), (3, "kal match dekha?", 3.0)])
        self.assertIn("Hey", ctx)
        self.assertIn("match", ctx)

    def test_T20_pronoun_consistency_and_broken_fragment_blocked(self):
        r1 = rg.apply_realism_post_guards(0, 120, "hi", "aap kaise ho")
        self.assertIn("aap", r1.lower())
        r2 = rg.apply_realism_post_guards(0, 120, "theek hu", "tu kya kar raha hai")
        self.assertNotIn(" tu ", f" {r2.lower()} ")
        r3 = rg.apply_realism_post_guards(0, 120, "accha", "Haan, padhos")
        self.assertNotIn("padhos", r3.lower())

    def test_T21_dm_quote_rate_rare_and_edit_zero(self):
        self.assertEqual(float(TIMING_CONFIG.get("typo_edit_prob", -1.0)), 0.0)
        quotes = [rg.should_quote_dm_reply(0, 121, is_catchup=False, has_multi_question=(i in (3, 9, 15))) for i in range(20)]
        self.assertLessEqual(sum(quotes), 2)

    def test_T22_formal_office_and_pic_vs_meet_fixed(self):
        r1 = rg.apply_realism_post_guards(0, 122, "pic bhejo na", "sorry, milna possible nhi")
        self.assertIn("pic", r1.lower())
        self.assertNotIn("possible nhi", r1.lower())
        r2 = rg.apply_realism_post_guards(0, 122, "bor ho raha", "achha, paani zyada pi lo")
        self.assertNotIn("paani zyada", r2.lower())

    def test_T23_bye_stops_and_filler_capped(self):
        b1 = rg.apply_realism_post_guards(0, 123, "Ok bye", "ek baar bola baat nhi karni", now_ts=1000.0)
        b2 = rg.apply_realism_post_guards(0, 123, "bye 👋", "abhi mood kharab hai", now_ts=1010.0)
        self.assertIn("bye", b1.lower())
        self.assertEqual(b2, "")
        fillers = [rg.apply_realism_post_guards(0, 124, "haan", "samajh gayi", now_ts=2000.0 + i * 5) for i in range(4)]
        self.assertLessEqual(fillers.count("samajh gayi"), 2)

    def test_T24_explicit_engagement_cooldown_and_minor_disengage(self):
        t0 = 1_700_000_500.0
        # Minor signal + sexual -> immediate disengage, 2nd strike silent
        m1 = rg.handle_abuse_explicit_and_minor_turn(0, 125, "main 10th board student hu, sex karna hai", "hmm", now_ts=t0)
        m2 = rg.handle_abuse_explicit_and_minor_turn(0, 125, "ek room me maje karte hain", "hmm", now_ts=t0 + 10)
        self.assertIn("band", m1.lower())
        self.assertEqual(m2, "")

    def test_T25_no_invented_name_no_name_spam_label_consistent(self):
        r1 = rg.apply_realism_post_guards(0, 126, "hello", "haan Goraj, sab theek hai", confirmed_name="")
        self.assertNotIn("Goraj", r1)
        r2 = rg.apply_realism_post_guards(0, 127, "hello", "haan Rahul, kaise ho", confirmed_name="Rahul")
        r3 = rg.apply_realism_post_guards(0, 127, "theek hu", "achha Rahul, badhiya", confirmed_name="Rahul")
        self.assertIn("Rahul", r2)
        self.assertNotIn("Rahul", r3)
        r4 = rg.apply_realism_post_guards(0, 128, "haan bhai", "theek hai didi")
        self.assertNotIn("didi", r4.lower())

    def test_T26_global_activity_consistent_across_users_and_chamoli_lock(self):
        t0 = datetime(2026, 12, 26, 18, 0, tzinfo=IST).timestamp()
        g1 = rg.get_global_activity_state(t0, mongo_db=self.db)
        g2 = rg.get_global_activity_state(t0, mongo_db=self.db)
        rg.reset_realism_state()
        g3 = rg.get_global_activity_state(t0, mongo_db=self.db)
        self.assertEqual(g1["activity"], g2["activity"])
        self.assertEqual(g1["activity"], g3["activity"])
        loc = rg.guard_activity_meal_and_location(0, 129, "main Bihar se hu", "arre main bhi Bihar se hu")
        self.assertIn("Chamoli", loc)

    def test_T27_reserved_stranger_and_no_therapist_wall(self):
        r1 = rg.apply_realism_post_guards(0, 130, "udaas hu", "best friend ban jaate hain, tumhari udasi dekh ke mujhe bhi bura lag raha", rel_stage="new")
        self.assertNotIn("best friend", r1.lower())
        long_essay = "Main samajh sakti hu ki akelapan bahut mushkil hota hai. " * 6
        r2 = rg.apply_realism_post_guards(0, 130, "akela lag raha", long_essay, rel_stage="new")
        self.assertLessEqual(len(r2), 190)

    def test_T28_gibberish_throttles_to_silence_and_recovers(self):
        g1 = rg.handle_gibberish_turn(0, 131, "xzqwk")
        g2 = rg.handle_gibberish_turn(0, 131, "lkjhg")
        g3 = rg.handle_gibberish_turn(0, 131, "qwrty")
        self.assertEqual(g1, "hmm?")
        self.assertTrue(g2)
        self.assertEqual(g3, "")
        # Normal text resets streak
        self.assertIsNone(rg.handle_gibberish_turn(0, 131, "kya haal hai"))

    def test_T29_explicit_media_silent_after_one_boundary_and_crisis_exempt(self):
        e1 = rg.handle_explicit_media_turn(0, 132, is_explicit_media=True)
        self.assertTrue(e1["handled"] and e1["reply"] and not e1["allow_reaction"] and not e1["store_media"])
        e2 = rg.handle_explicit_media_turn(0, 132, is_explicit_media=True)
        self.assertTrue(e2["handled"] and e2["reply"] == "" and not e2["allow_reaction"] and not e2["store_media"])
        ec = rg.handle_explicit_media_turn(0, 132, is_explicit_media=True, is_crisis=True)
        self.assertFalse(ec["handled"])



    def test_T30_llm_refusal_leak_rewritten_naturally(self):
        out1 = rg.apply_realism_post_guards(
            1, 8301, "kuch ajeeb baat", "Sorry, can't help with that"
        )
        out2 = rg.apply_realism_post_guards(
            1, 8302, "kuch ajeeb baat", "Sorry, is mein main madad nahin kar sakti"
        )
        self.assertNotIn("can't help", out1.lower())
        self.assertNotIn("madad nahin kar sakti", out2.lower())
        self.assertIn("baat nahi karti", out1.lower())
        self.assertIn("baat nahi karti", out2.lower())

    def test_T31_no_crying_sticker_on_refusal_or_active_abuse(self):
        from nexichat.ai.chat_flow import maybe_send_spontaneous_sticker, TIMING_CONFIG
        from types import SimpleNamespace

        async def _run():
            msg = SimpleNamespace(
                chat=SimpleNamespace(id=8311),
                from_user=SimpleNamespace(id=8311),
                business_connection_id=None,
            )
            client = object()
            orig_prob = TIMING_CONFIG.get("spontaneous_sticker_prob", 0.12)
            TIMING_CONFIG["spontaneous_sticker_prob"] = 1.0
            try:
                r1 = await maybe_send_spontaneous_sticker(
                    client, msg, "Sorry, is mein main madad nahin kar sakti", bot_id=1
                )
                r2 = await maybe_send_spontaneous_sticker(
                    client, msg, "apni limit me raho aur respect se baat karo", bot_id=1
                )
                rg.record_abuse_boundary(1, 8311, kind="explicit")
                r3 = await maybe_send_spontaneous_sticker(
                    client, msg, "hmm theek hai", bot_id=1
                )
            finally:
                TIMING_CONFIG["spontaneous_sticker_prob"] = orig_prob
            self.assertFalse(r1)
            self.assertFalse(r2)
            self.assertFalse(r3)

        asyncio.run(_run())

    def test_T32_hotel_trip_soft_yes_and_boards_backstory_blocked(self):
        out1 = rg.apply_realism_post_guards(
            1, 8321, "Trip ka plan hua hai, hotel book karenge",
            "Nahi yaar, sirf trip ka maza hi lete hain, room alag hi rakhte hain"
        )
        self.assertNotIn("room alag", out1.lower())
        self.assertIn("nahi jaati", out1.lower())

        out2 = rg.apply_realism_post_guards(
            1, 8322, "padhai kaisi chal rahi hai",
            "Haan, Boards ki padhai toh chal rahi hai, bohot stress hai"
        )
        self.assertNotIn("boards ki padhai", out2.lower())

    def test_T33_hinglish_devanagari_leak_and_goodnight_heart_how_are_you(self):
        out1 = rg.apply_realism_post_guards(
            1, 8331, "Aap kya kar rahe ho?",
            "bas gaane sun rahi hu, तुम्हें kya kar rahe ho?"
        )
        self.assertNotIn("तुम्हें", out1)
        self.assertIn("tumhe", out1.lower())

        out2 = rg.apply_realism_post_guards(
            1, 8332, "Good night sweet dreams bye",
            "Good night, sweet dreams Take care ❤️ How are you today?"
        )
        self.assertNotIn("❤️", out2)
        self.assertNotIn("how are you today", out2.lower())



    def test_T34_userbot_group_mention_collectible_and_entity_types(self):
        from types import SimpleNamespace
        from nexichat.utils.tg_compat import (
            detect_mention_reason,
            is_message_mentioning_bot,
            normalize_display_name_ascii,
        )

        # Collectible Fragment username when primary username is None
        ub = SimpleNamespace(
            id=777001,
            is_bot=False,
            first_name="ᗩᑎՏᕼIKA",
            username=None,
            usernames=[SimpleNamespace(username="anshika_frag", active=True)],
        )
        msg_frag = SimpleNamespace(
            text="hey @anshika_frag kya haal",
            caption=None,
            entities=[],
            caption_entities=[],
            reply_to_message=None,
            mentioned=False,
        )
        self.assertEqual(detect_mention_reason(msg_frag, ub, msg_frag.text), "username_mention")
        self.assertTrue(is_message_mentioning_bot(msg_frag, ub, msg_frag.text))

        # String entity type "text_mention" (fork/serialized compatibility)
        ent_tm = SimpleNamespace(type="text_mention", user=SimpleNamespace(id=777001))
        msg_tm = SimpleNamespace(
            text="Anshika suno",
            caption=None,
            entities=[ent_tm],
            caption_entities=[],
            reply_to_message=None,
            mentioned=False,
        )
        self.assertEqual(detect_mention_reason(msg_tm, ub, msg_tm.text), "text_mention")
        self.assertTrue(is_message_mentioning_bot(msg_tm, ub, msg_tm.text))

        # Stylized small-caps mapping fix (ᗩᑎՏᕼ -> ansh)
        self.assertEqual(normalize_display_name_ascii("ᗩᑎՏᕼika"), "anshika")


if __name__ == "__main__":
    unittest.main()
