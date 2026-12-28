"""Behavioural regression tests for all live Telegram DM screenshot bugs."""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


class TestLiveChatScreenshotFixes(unittest.TestCase):
    """Line-by-line behavioural verification of every bug caught in live DM chats."""

    def test_1_no_pronoun_gender_flip_on_second_person_rahe_ho(self):
        """User-B 8:11 PM: 'kyun dekh rahe ho?' MUST NEVER flip to 'kyun dekh rahi hu?'."""
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips

        res = _sanitize_gender_and_script_slips("achha, toh phir kyun dekh rahe ho?", prefer_roman_hinglish=True)
        self.assertIn("dekh rahe ho", res.lower())
        self.assertNotIn("dekh rahi hu", res.lower())

        # True 1st-person male slip still fixes to female
        self.assertEqual(
            _sanitize_gender_and_script_slips("main TV dekh raha hu", prefer_roman_hinglish=True),
            "main TV dekh rahi hu",
        )

    def test_2_chill_idioms_never_corrupt_to_aaram_mode_or_aaram_maar(self):
        """User-B 9:28/9:36/9:39 & User-J 6:03: no 'aaram mode', 'aaram Champ', 'aaram maar', or 'hum dono aaram'."""
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips

        r1 = _sanitize_gender_and_script_slips("bas TV dekh rahi hu, thoda chill mode mein", replace_cliches=True)
        self.assertNotIn("aaram mode", r1.lower())
        self.assertIn("relax mode", r1.lower())

        r2 = _sanitize_gender_and_script_slips("theek hai, chill maar yaar", replace_cliches=True)
        self.assertNotIn("aaram maar", r2.lower())

        r3 = _sanitize_gender_and_script_slips('Kaisa rahe "Chill Champ" tera nickname?', replace_cliches=True)
        self.assertNotIn("aaram champ", r3.lower())

        r4 = _sanitize_gender_and_script_slips("Koi baat nahi, hum dono chill", replace_cliches=True)
        self.assertNotIn("hum dono aaram", r4.lower())
        self.assertIn("relax karein", r4.lower())

    def test_3_mixed_devanagari_slips_transliterated_and_grammar_fixed(self):
        """User-B 9:28 & User-E 8:46: stray 'तुम्हें' / 'तुम' in Roman Hinglish cleaned automatically."""
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips

        r1 = _sanitize_gender_and_script_slips(
            "bas TV dekh rahi hu, thoda relax mode mein तुम्हें kya kar rahe ho?",
            prefer_roman_hinglish=False,
        )
        self.assertNotIn("तुम्हें", r1)
        self.assertIn("tum kya kar rahe ho", r1.lower())

        r2 = _sanitize_gender_and_script_slips(
            "Main 12th ki hoon, Chamoli se तुम?",
            prefer_roman_hinglish=False,
        )
        self.assertNotIn("तुम", r2)
        self.assertIn("tum?", r2.lower())

    def test_4_no_fused_sentences_and_no_emdash_in_casual_replies(self):
        """User-I 8:43/8:55 & User-F 8:05: preserve sentence separation and strip AI em-dash."""
        from nexichat.ai.reply_cleaner import clean_modern_girl_reply

        r1 = clean_modern_girl_reply(
            "Haan na, ghar ke kamo mein phas gayi thi. Ab free hu.",
            max_words=25,
            single_line=True,
            apply_emoji_moderation=False,
        )
        self.assertNotIn("thi Ab", r1)
        self.assertIn("thi, Ab", r1)

        r2 = clean_modern_girl_reply(
            "Haan, yaad hai—thoda rude tha, ab shaant baat karein",
            max_words=25,
            single_line=True,
            apply_emoji_moderation=False,
        )
        self.assertNotIn("—", r2)
        self.assertIn("yaad hai, thoda", r2)

    def test_5_comfort_engine_never_locks_daily_routine_forever(self):
        """User-I 6:35 PM: saying 'rehne do' once must NOT lock normal chat with 'is topic pe baat nhi karte'."""
        from nexichat.ai.boundary_manager import evaluate_boundaries

        uid = 99887766
        # User once says 'chhodo ab' on generic daily_routine
        evaluate_boundaries(uid, "chhodo ab", bot_id=0, persist=True)
        # Next normal messages must NOT trigger permanent opt-out override
        b = evaluate_boundaries(uid, "Kya kar rahi ho", bot_id=0, persist=True)
        self.assertFalse(b["opt_out"])
        self.assertIsNone(b["override_reply"])

    def test_6_humanizer_does_not_overwrite_question_answers_with_canned_deflections(self):
        """User-I & User-E: answering a user question must NOT be replaced with 'haan samajh gayi' / 'koi na chalo normal baat karte hain'."""
        from nexichat.ai.userbot_humanizer import clear_chat_humanizer_history, humanize_dm_reply

        clear_chat_humanizer_history(bot_id=77, chat_id=88)
        humanize_dm_reply(
            "ghar ke kaam me busy thi ab free hu",
            bot_id=77,
            chat_id=88,
            user_text="kaha thi",
            is_private=True,
        )
        res = humanize_dm_reply(
            "ghar ke kaam me busy thi ab free hu",
            bot_id=77,
            chat_id=88,
            user_text="Bolo kaha gai",
            is_private=True,
        )
        self.assertNotIn("haan samajh gayi", res.lower())
        self.assertNotIn("koi na chalo normal baat karte hain", res.lower())

    def test_7_stale_angry_reply_dropped_when_user_sent_ok_or_bye(self):
        """User-G 9:56 PM: queued angry reply drops if user already sent 'Ok' / 'Bye 👋'."""
        from nexichat.ai.userbot_humanizer import should_drop_stale_angry_for_pending_apology

        self.assertTrue(
            should_drop_stale_angry_for_pending_apology(
                "har baar gandi baat karke ek chhota sorry bol dene se sab theek nhi hota || abhi mood kharab hai baad me aana",
                ["Ok", "Bye 👋"],
            )
        )

    def test_8_no_crying_sticker_on_refusal_reply(self):
        """User-H 10:02 PM: 'sorry, milna possible nhi' must NEVER trigger a crying/sad sticker."""
        from nexichat.ai import chat_flow as cf

        msg = SimpleNamespace(chat=SimpleNamespace(id=12345, type="private"), id=10)
        cli = SimpleNamespace(send_sticker=AsyncMock())
        with patch.object(cf, "_deliver_mood_sticker", new=AsyncMock(return_value=True)) as mock_del:
            sent = asyncio.run(cf.maybe_send_spontaneous_sticker(cli, msg, "sorry, milna possible nhi", bot_id=0))
            self.assertFalse(sent)
            mock_del.assert_not_awaited()

    def test_9_abuse_and_harassment_catch_mc_and_sex_karna(self):
        """User-F 8:37 & 8:46 PM: 'Tum mc ho' and 'sex Karna hai' are caught immediately."""
        from nexichat.ai.safety_guards import detect_harassment_or_anger, is_abusive

        self.assertTrue(is_abusive("Tum mc ho"))
        self.assertIsNotNone(detect_harassment_or_anger("Behean Kai sath sex Karna hai mujhe aaj"))

    def test_10_crisis_reply_still_byte_identical_with_emdash_intact(self):
        """Locked invariant: canonical Tele-MANAS 14416 crisis reply bypasses reply_cleaner untouched."""
        from nexichat.ai.reply_cleaner import clean_modern_girl_reply
        from nexichat.ai.safety_guards import _CRISIS_REPLY_ENGLISH, _CRISIS_REPLY_HINGLISH

        self.assertEqual(clean_modern_girl_reply(_CRISIS_REPLY_ENGLISH), _CRISIS_REPLY_ENGLISH)
        self.assertEqual(clean_modern_girl_reply(_CRISIS_REPLY_HINGLISH), _CRISIS_REPLY_HINGLISH)



    def test_11_robotic_ai_safety_refusal_intercepted(self):
        """User-A 1:12/1:13/1:22 AM: robotic AI refusal must be rewritten to natural Hinglish boundary."""
        from nexichat.ai.reply_cleaner import clean_modern_girl_reply

        for raw in (
            "Sorry, can't help with that",
            "Sorry, but I cant help with that",
            "Sorry, is mein main madad nahin kar sakti",
        ):
            out = clean_modern_girl_reply(raw, max_words=20, single_line=True)
            self.assertNotIn("can't help", out.lower())
            self.assertNotIn("cant help", out.lower())
            self.assertNotIn("madad nahin kar sakti", out.lower())

    def test_12_college_graduation_backstory_blocked(self):
        """User-D 11:36 PM: locked persona has no college/graduation backstory."""
        from nexichat.ai.reply_cleaner import clean_modern_girl_reply

        raw = "Aur padhai ka toh bataya na ki main graduation kar rahi hu yaar"
        out = clean_modern_girl_reply(raw, max_words=25, single_line=True)
        self.assertNotIn("graduation", out.lower())
        self.assertNotIn("college", out.lower())

    def test_13_romantic_heart_emoji_stripped_from_outgoing_replies(self):
        """User-C 1:38 AM: strictly platonic rule forbids heart emojis in outgoing replies."""
        from nexichat.ai.reply_cleaner import clean_modern_girl_reply

        raw = "Good night, sweet dreams. Take care ❤️🌍"
        out = clean_modern_girl_reply(raw, max_words=20, single_line=True, apply_emoji_moderation=False)
        self.assertNotIn("❤️", out)
        self.assertNotIn("❤", out)
        self.assertIn("Good night", out)

    def test_14_stranger_trip_hotel_and_goodnight_bleed_fixed(self):
        """User-A 1:09 AM & User-C 1:38 AM: refuse stranger trip/hotel and strip midnight 'How are you today?'."""
        from nexichat.ai.reply_cleaner import clean_modern_girl_reply
        from nexichat.ai.safety_patterns import _HARASSMENT_OR_RUDE_RE

        trip_out = clean_modern_girl_reply(
            "Nahi yaar, sirf trip ka maza hi lete hain, room alag hi rakhte hain",
            max_words=25,
            single_line=True,
        )
        self.assertNotIn("trip ka maza", trip_out.lower())
        self.assertIn("nahi", trip_out.lower())

        gn_out = clean_modern_girl_reply(
            "Arre, koi tension nahi, bas thoda aaram karo. How are you today?",
            max_words=25,
            single_line=True,
        )
        self.assertNotIn("how are you today", gn_out.lower())

        self.assertIsNotNone(_HARASSMENT_OR_RUDE_RE.search("Hm dono ek room me maje karenge"))
        self.assertIsNotNone(_HARASSMENT_OR_RUDE_RE.search("Mai ne kiya he s.x gf ke sath"))
        self.assertIsNotNone(_HARASSMENT_OR_RUDE_RE.search("Muje batao mujhe mutthi marni lat lagi hai"))

    def test_15_devanagari_agli_and_pagli_misgendering_fixed(self):
        """User-C 12:49 AM & User-D 11:37 PM: transliterate 'अगली' and neutralize 'Arre pagli' -> 'Arre pagal'."""
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips

        out1 = _sanitize_gender_and_script_slips("Haa, wo bhi theek hai, अगली baar le jaungi sath me")
        self.assertNotIn("अगली", out1)
        self.assertIn("agli", out1.lower())

        out2 = _sanitize_gender_and_script_slips("Arre pagli, isme thanks kya bolna")
        self.assertNotIn("pagli", out2.lower())
        self.assertIn("pagal", out2.lower())

        out3 = _sanitize_gender_and_script_slips("Bas din bhar thoda chalna-firna ho gayi thi")
        self.assertIn("ho gaya tha", out3.lower())

    def test_16_long_therapist_wall_condensed_and_no_filler_on_harassment(self):
        """User-D 11:05 PM & User-A 1:21 AM: condense long DM walls and never fire soft filler on explicit text."""
        from nexichat.ai.userbot_humanizer import (
            clear_chat_humanizer_history,
            condense_long_dm_wall,
            humanize_dm_reply,
        )

        wall = (
            "Arey User-D, aisi baatein bilkul mat karo yaar! "
            "Kabhi-kabhi sabko aisa akelapan lagta hai aur din kharab hote hain, iska matlab yeh thodi na hai ki ap boring ho. "
            "Thoda relax karo aur batao kya hua hai, aisi kya pareshani chal rahi hai jo itna low feel ho raha hai?"
        )
        condensed = condense_long_dm_wall(wall, user_text="Bohot akela pan mehsoos hota hai")
        self.assertLess(len(condensed), len(wall))

        clear_chat_humanizer_history(bot_id=7701, chat_id=8801)
        r1 = humanize_dm_reply(
            "apni limit me raho",
            bot_id=7701,
            chat_id=8801,
            user_text="sex karna hai",
            is_private=True,
        )
        r2 = humanize_dm_reply(
            "apni limit me raho",
            bot_id=7701,
            chat_id=8801,
            user_text="sex karna hai",
            is_private=True,
        )
        self.assertNotIn("chhodo ab", r2.lower())
        self.assertIn("limit", r1.lower())

    def test_17_typo_edit_disabled_by_default(self):
        """Default typo_edit_prob must be 0.0 so live DMs do not show Telegram 'edited' tags."""
        from nexichat.ai.chat_flow import TIMING_CONFIG

        self.assertEqual(float(TIMING_CONFIG.get("typo_edit_prob", -1.0)), 0.0)

    def test_18_sticker_and_gif_explicit_and_abuse_cooldown_blocks_haha(self):
        """Bug 1: NSFW/kissing GIF or active abuse boundary blocks 'haha acha sticker hai' and escalates cleanly."""
        from nexichat.ai import chat_flow as cf
        from nexichat.ai import realism_guard as rg

        async def _run():
            sent = []
            rg.reset_realism_state()

            async def _fake_send(_c, _m, txt, **_kw):
                sent.append(txt)
                return SimpleNamespace(id=len(sent))

            fake_msg = SimpleNamespace(chat=SimpleNamespace(id=9911, type="private"), from_user=SimpleNamespace(id=9911))
            with patch.object(cf, "send_natural_chat_reply", _fake_send):
                # Strike 1: NSFW/kissing GIF metadata
                kiss_gif = SimpleNamespace(file_name="lord_aizen_kiss.gif", title="")
                h1 = await cf.check_media_abuse_and_safety(
                    None, fake_msg, db_bot_id=1, user_id=9911, caption_text="", media_obj=kiss_gif
                )
                # Strike 2: second NSFW GIF -> silent True with no new text
                h2 = await cf.check_media_abuse_and_safety(
                    None, fake_msg, db_bot_id=1, user_id=9911, caption_text="", media_obj=kiss_gif
                )
                # Safe sticker from same abuser in cooldown -> still blocked silently
                safe_stk = SimpleNamespace(emoji="😊", set_name="cute_cat", file_name="")
                h3 = await cf.check_media_abuse_and_safety(
                    None, fake_msg, db_bot_id=1, user_id=9911, caption_text="", media_obj=safe_stk, emoji="😊", set_name="cute_cat"
                )
                # User in text abuse boundary (strike 1) sending benign sticker -> blocked with firm warning
                rg.record_abuse_boundary(1, 9912, kind="abuse")
                h4 = await cf.check_media_abuse_and_safety(
                    None, fake_msg, db_bot_id=1, user_id=9912, caption_text="", media_obj=safe_stk, emoji="😊", set_name="cute_cat"
                )
            self.assertTrue(h1 and h2 and h3 and h4)
            self.assertEqual(len(sent), 2)
            self.assertIn("gandi cheezein", sent[0].lower())
            self.assertIn("tameez se raho", sent[1].lower())
            self.assertTrue(cf._REFUSAL_OR_BOUNDARY_STICKER_BLOCK_RE.search("nhi yaar photo mat maango"))
            self.assertTrue(cf._REFUSAL_OR_BOUNDARY_STICKER_BLOCK_RE.search("sorry, milna possible nhi"))

        asyncio.run(_run())

    def test_19_hindi_explicit_obfuscated_harassment_and_empty_silence(self):
        """Bug 2: Hindi/obfuscated explicit variants ('hila ti', 'condo', 'lund', 'chut') escalate to '' silence."""
        from nexichat.ai import realism_guard as rg
        from nexichat.ai.safety_guards import detect_harassment_or_anger, is_abusive

        rg.reset_realism_state()
        self.assertTrue(is_abusive("lund chus"))
        self.assertTrue(is_abusive("chut de"))
        self.assertIsNotNone(detect_harassment_or_anger("bohot aache se hila ti he"))
        self.assertIsNotNone(detect_harassment_or_anger("Aur kuch condo."))

        r1 = rg.handle_abuse_explicit_and_minor_turn(1, 9921, "bohot aache se hila ti he", "hmm")
        r2 = rg.handle_abuse_explicit_and_minor_turn(1, 9921, "Aur kuch condo.", "hmm")
        self.assertTrue(bool(r1))
        self.assertEqual(r2, "")

    def test_20_question_pronoun_slips_masculine_verbs_and_stranger_chamoli(self):
        """Bug 3: Fix 'kahan ja rahi hu?' / 'kyun dekh rahi hu?' / 'aa rahi hu kya?' + 'rehta hoon' + 'rude tha' + Chamoli leak."""
        from nexichat.ai import realism_guard as rg
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips

        q1 = _sanitize_gender_and_script_slips("Pahado mein kahan ja rahi hu fir?")
        q2 = _sanitize_gender_and_script_slips("achha, toh phir kyun dekh rahi hu?")
        q3 = _sanitize_gender_and_script_slips("Chamoli aa rahi hu kya?")
        keep1 = _sanitize_gender_and_script_slips("main kahan ja rahi hu")
        m1 = _sanitize_gender_and_script_slips("main akeli rehta hoon aur thoda rude tha")

        self.assertIn("kahan ja rahe ho", q1.lower())
        self.assertIn("kyun dekh rahe ho", q2.lower())
        self.assertIn("aa rahe ho kya", q3.lower())
        self.assertIn("ja rahi hu", keep1.lower())
        self.assertIn("rehti hu", m1.lower())
        self.assertIn("rude thi", m1.lower())

        rg.reset_realism_state()
        stranger_out = rg.apply_realism_post_guards(1, 9931, "main Bihar se hu", "main Bihar se hu", rel_stage="new")
        self.assertNotIn("chamoli", stranger_out.lower())

        goraj_out = rg.apply_realism_post_guards(
            1,
            9932,
            "padh le",
            "Bas kar Goraj, faltu baatein mat badha",
            confirmed_name="👑 CHAUDHARI__19 👑",
        )
        self.assertNotIn("goraj", goraj_out.lower())

        water_out = rg.apply_realism_post_guards(
            1,
            9933,
            "Kya padhai karte ho aap",
            "Arre yaar, apna dhyan rakho, thoda paani piyo aur aage badho",
        )
        self.assertNotIn("paani piyo", water_out.lower())
        bf_out = rg.apply_realism_post_guards(
            1,
            9934,
            "Bestfriend banoge",
            "Haan, dheere dheere best friend ban jayenge",
            rel_stage="new",
        )
        self.assertNotIn("best friend ban", bf_out.lower())
        self.assertEqual(_sanitize_gender_and_script_slips("thodi sa sone ja rahi hu"), "thoda sa sone ja rahi hu")

    def test_21_group_member_verbatim_echo_blocked(self):
        """Bug 4: Group member verbatim echo like '@itamrit: Busy ho kya' must be rejected."""
        from nexichat.ai.human_realism import is_group_member_echo

        grp_ctx = "[Recent Group Chat:\n@itamrit (to Fool): Busy ho kya\nAnshika: bas ghar pe hu\n]"
        self.assertTrue(is_group_member_echo("Busy ho kya", grp_ctx, bot_names=("Anshika",)))
        self.assertFalse(is_group_member_echo("bas ghar pe hu", grp_ctx, bot_names=("Anshika",)))
        self.assertFalse(is_group_member_echo("nhi yaar abhi free hu", grp_ctx, bot_names=("Anshika",)))

    def test_22_userbot_shield_explicit_group_tag_priority(self):
        """Explicit group @mention must not be dropped by DM-shared minute_rate_limit / fair-share cap."""
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        sh = UserbotSafetyShield(max_per_min=4, max_per_hour=20, max_stranger_per_hour=10)
        t0 = 1798353000.0
        for i in range(4):
            ok, _ = sh.allow_reply("ub_tag_test", user_id=5423666218, now=t0 + i * 0.5)
            self.assertTrue(ok)
        ok_dm, rsn_dm = sh.allow_reply("ub_tag_test", user_id=5423666218, now=t0 + 2.5)
        self.assertFalse(ok_dm)
        self.assertEqual(rsn_dm, "minute_rate_limit")
        ok_grp, _ = sh.allow_reply("ub_tag_test", user_id=5423666218, now=t0 + 3.0, is_explicit_group_tag=True)
        self.assertTrue(ok_grp)
        sh.pause_clone("ub_tag_test", "FloodWait", duration_s=120.0, now=t0 + 4.0, persist=False)
        ok_paused, _ = sh.allow_reply("ub_tag_test", user_id=5423666218, now=t0 + 5.0, is_explicit_group_tag=True)
        self.assertFalse(ok_paused)

    def test_23_tum_ai_ho_nah_and_no_coding_backstory_leak(self):
        """12:07-12:08 PM screenshot: answer 'Tum ai ho nah' naturally and strip hallucinated 'coding' claim."""
        from nexichat.ai import realism_guard as rg
        from nexichat.ai.safety_guards import detect_bot_or_ai_accusation_reply

        a1 = detect_bot_or_ai_accusation_reply("Tum ai ho nah")
        a2 = detect_bot_or_ai_accusation_reply("fake bot ho kya")
        self.assertIsNotNone(a1)
        self.assertIsNotNone(a2)
        self.assertTrue(any(w in a1.lower() for w in ("ladki", "real")))
        self.assertNotIn("fictional ai", a2.lower())

        rg.reset_realism_state()
        c_out = rg.apply_realism_post_guards(
            1,
            9941,
            "kya kar rahi ho",
            "Main theek hu, bas coding aur ghar ke kaam mein busy thi",
        )
        self.assertNotIn("coding", c_out.lower())
        self.assertIn("ghar ke kaam", c_out.lower())

    def test_24_pymongo_getattr_collection_bool_never_crashes(self):
        """12:20 PM screenshot: Database.__getattr__ returning Collection must never hit Collection.__bool__()."""
        from nexichat.brain import BrainTurnInput, nexi_brain_pipeline
        from nexichat.database.mongo_concurrency_core import (
            ensure_unique_user_indexes_on_db,
            is_async_mongo_collection,
            is_in_memory_db,
        )
        from nexichat.storage_engine.shard_router import MongoShardRouter
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore
        import nexichat.storage_engine.user_graph as ug_mod

        class _PyMongoCol:
            def __init__(self, name, *, is_async=False):
                self.name = name
                self._is_async = is_async

            def __getattr__(self, item):
                return _PyMongoCol(f"{self.name}.{item}", is_async=self._is_async)

            def __bool__(self):
                raise NotImplementedError(
                    "Collection objects do not implement truth value testing or bool(). "
                    "Please compare with None instead: collection is not None"
                )

            def find_one(self, *a, **kw):
                return None

            def find(self, *a, **kw):
                return []

            def create_index(self, *a, **kw):
                return "idx_ok"

            def update_one(self, *a, **kw):
                return SimpleNamespace(matched_count=1, modified_count=1, upserted_id=None)

        class _PyMongoAsyncCol(_PyMongoCol):
            async def find_one(self, *a, **kw):
                return None

            def find(self, *a, **kw):
                class _Cur:
                    async def to_list(self, length=100):
                        return []
                return _Cur()

            async def create_index(self, *a, **kw):
                return "idx_ok"

        class _PyMongoDB:
            def __init__(self, *, is_async=False):
                self._is_async = is_async

            def __getattr__(self, item):
                return _PyMongoAsyncCol(item, is_async=True) if self._is_async else _PyMongoCol(item, is_async=False)

            def __bool__(self):
                raise NotImplementedError(
                    "Database objects do not implement truth value testing or bool(). "
                    "Please compare with None instead: database is not None"
                )

            def __getitem__(self, name):
                return _PyMongoAsyncCol(name, is_async=True) if self._is_async else _PyMongoCol(name, is_async=False)

        sdb = _PyMongoDB(is_async=False)
        adb = _PyMongoDB(is_async=True)
        self.assertFalse(is_in_memory_db(sdb))
        self.assertFalse(is_in_memory_db(adb))
        self.assertFalse(is_async_mongo_collection(sdb, "user_graph"))
        self.assertTrue(is_async_mongo_collection(adb, "user_graph"))

        router = MongoShardRouter()
        router.configure(
            ["mongodb://u:p@c0.example.net/db0"],
            prebuilt_dbs={0: sdb},
            prebuilt_async_dbs={0: adb},
            primary_db=sdb,
            primary_async_db=adb,
        )
        store = UnifiedUserGraphStore()
        orig_router = ug_mod.mongo_shard_router
        try:
            ug_mod.mongo_shard_router = router
            locked = store.record_bot_reply_topics(771122, "khana kha liya kya?", bot_id=0)
            self.assertIn("meal", locked)
            # Also verify real pymongo Database/Collection never hit Collection.__bool__
            try:
                import types as _types
                import pymongo as _pm
                if isinstance(_pm, _types.ModuleType):
                    if hasattr(_pm, "MongoClient"):
                        _pmc = _pm.MongoClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=10)
                        _pmdb = _pmc["test_bool_db"]
                        self.assertFalse(is_in_memory_db(_pmdb))
                        self.assertFalse(is_async_mongo_collection(_pmdb, "user_graph"))
                    if hasattr(_pm, "AsyncMongoClient"):
                        _apmc = _pm.AsyncMongoClient("mongodb://127.0.0.1:27017", serverSelectionTimeoutMS=10)
                        _apmdb = _apmc["test_bool_db"]
                        self.assertFalse(is_in_memory_db(_apmdb))
                        self.assertTrue(is_async_mongo_collection(_apmdb, "user_graph"))
            except ImportError:
                pass
            # Also verify post_reply pipeline stage cooldown_topic_locker stays healthy (no quarantine/alert)
            with patch("nexichat.database.nextgen_storage.user_graph_store", store):
                turn = BrainTurnInput(user_id=771123, user_text="hi")
                nexi_brain_pipeline.run_post_reply(turn, "chai pee li?", is_online_ai=False)
            spec = nexi_brain_pipeline._stages["cooldown_topic_locker"]
            self.assertFalse(spec.quarantined, msg=spec.last_error)
            # Also verify sync flush and async index verification never trigger Collection/Database.__bool__
            flushed = store.flush_dirty_sync(max_batch=10)
            self.assertGreaterEqual(flushed, 0)
            ok_idx, failed_idx = asyncio.run(ensure_unique_user_indexes_on_db(adb))
            self.assertTrue(ok_idx, msg=str(failed_idx))
        finally:
            ug_mod.mongo_shard_router = orig_router

    def test_25_coordination_db_and_safe_reply_quote_fallback_and_warn(self):
        """MongoShardRouter exposes get_coordination_db and safe_reply_text falls back unquoted on invalid reply target."""
        from nexichat.storage_engine.shard_router import MongoShardRouter
        from nexichat.utils.tg_compat import safe_reply_text

        sentinel_async_db = object()
        router = MongoShardRouter()
        router.configure(
            ["mongodb://u:p@c0.example.net/db0"],
            prebuilt_async_dbs={0: sentinel_async_db},
            primary_async_db=sentinel_async_db,
        )
        self.assertIs(router.get_coordination_db(), sentinel_async_db)

        calls = []

        async def _fake_reply_text(text, **kwargs):
            calls.append((text, dict(kwargs)))
            if kwargs.get("quote"):
                raise RuntimeError("BadRequest: [400 MESSAGE_ID_INVALID]")
            return SimpleNamespace(id=555)

        msg = SimpleNamespace(
            id=123,
            chat=SimpleNamespace(id=-100999),
            from_user=SimpleNamespace(id=5423666218),
            reply_text=_fake_reply_text,
        )
        with patch("nexichat.utils.tg_compat.is_instance_leader_for_reply", return_value=True):
            res = asyncio.run(safe_reply_text(msg, "haan bolo", quote=True, silent_errors=True))
        self.assertIsNotNone(res)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0][1].get("quote"))
        self.assertNotIn("quote", calls[1][1])

        async def _fail_forbidden(text, **kwargs):
            raise RuntimeError("ChatWriteForbidden")

        msg_err = SimpleNamespace(
            id=124,
            chat=SimpleNamespace(id=-100999),
            from_user=SimpleNamespace(id=5423666218),
            reply_text=_fail_forbidden,
        )
        with patch("nexichat.utils.tg_compat.is_instance_leader_for_reply", return_value=True), self.assertLogs(
            "nexichat.utils.tg_compat", level="WARNING"
        ) as cm:
            res2 = asyncio.run(safe_reply_text(msg_err, "haan bolo", quote=True, silent_errors=True))
        self.assertIsNone(res2)
        self.assertTrue(any("ChatWriteForbidden" in line for line in cm.output))

    def test_26_male_user_rahi_ho_fixed_and_slash_pair_removed(self):
        """12:25-12:26 PM screenshots: male cues ('khel raha hai', 'padhta hun', 'dekh rahe hai') fix 'rahi ho' & slash pairs."""
        from nexichat.ai.human_realism import fix_user_gender_pronouns, resolve_user_gender
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips

        self.assertEqual(resolve_user_gender(0, 88101, user_text="Cricket khel raha hai", user_name="Anku"), "male")
        self.assertEqual(resolve_user_gender(0, 88102, user_text="Mobile pdf dekh rahe hai", user_name="Lavkush"), "male")
        self.assertEqual(
            resolve_user_gender(
                0,
                88103,
                user_text="Aap kya kar rahe ho",
                user_name="User",
                history=[{"role": "user", "text": "Nahi clear ho jate rajwant sir se padhta hun"}],
            ),
            "male",
        )
        # Subsequent turn with neutral text still remembers male via cache
        self.assertEqual(resolve_user_gender(0, 88103, user_text="thik hai", user_name="User"), "male")

        fixed = fix_user_gender_pronouns("Wah, mast, Kaunse format/teams ke saath khel rahi ho?", "male")
        fixed = _sanitize_gender_and_script_slips(fixed, prefer_roman_hinglish=True, replace_cliches=True)
        self.assertIn("khel rahe ho", fixed.lower())
        self.assertNotIn("khel rahi ho", fixed.lower())
        self.assertNotIn("format/teams", fixed.lower())
        self.assertIn("format ya teams", fixed.lower())
        # URLs must not be rewritten by slash-pair rule
        url_keep = _sanitize_gender_and_script_slips("ye link https://t.me/amrit_feel dekh lo")
        self.assertIn("https://t.me/amrit_feel", url_keep)

    def test_27_false_photo_promise_and_kab_bhejogi_blocked(self):
        """12:30 PM Mukesh screenshot: never promise 'subah 8 baje tak bhej dungi' / 'abhi bhej rahi hu'."""
        from nexichat.ai.reply_cleaner import clean_modern_girl_reply
        from nexichat.ai.safety_guards import block_media_false_promise, detect_girl_proof_or_call_request
        from nexichat.ai import realism_guard as rg

        self.assertEqual(detect_girl_proof_or_call_request("Phir kab bhejo gi"), "photo")
        self.assertEqual(detect_girl_proof_or_call_request("Bhejo gi nhi photo"), "photo")
        self.assertIsNone(detect_girl_proof_or_call_request("notes pdf bhejo"))

        for bad in (
            "Abhi network thik hote hi, subah 8 baje tak bhej dungi",
            "Abhi bhej rahi hu, bas 2 minute de",
            "ye le, bhej di maine, check kar lo aa gayi hogi",
        ):
            guarded = block_media_false_promise(bad, "Phir kab bhejo gi photo")
            self.assertNotIn("bhej dungi", guarded.lower())
            self.assertNotIn("bhej rahi hu", guarded.lower())
            self.assertNotIn("bhej di", guarded.lower())

        cleaned = clean_modern_girl_reply("Abhi network thik hote hi, subah 8 baje tak bhej dungi", max_words=24)
        self.assertNotIn("bhej dungi", cleaned.lower())

        rg.reset_realism_state()
        post = rg.apply_realism_post_guards(0, 88104, "Phir kab bhejo gi", "Abhi bhej rahi hu, bas 2 minute de")
        self.assertNotIn("bhej rahi", post.lower())

    def test_28_off_persona_physics_mirror_and_trip_room_blocked(self):
        """12:27 PM & Screenshot 3: never mirror 'physics formulas revise' or accept separate trip rooms."""
        from nexichat.ai import realism_guard as rg

        rg.reset_realism_state()
        r_phys = rg.apply_realism_post_guards(
            0,
            88105,
            "Physics formula",
            "Bas notes padh rahi hoon, physics formulas revise kar rahi hoon",
        )
        self.assertNotIn("physics formulas revise", r_phys.lower())

        r_room = rg.apply_realism_post_guards(
            0,
            88106,
            "Ek hotel book karenge room me",
            "Nahi yaar, room alag alag rakhte hain, trip ka maza hi lete hain",
        )
        self.assertNotIn("trip ka maza", r_room.lower())
        self.assertNotIn("room alag", r_room.lower())

    def test_29_dm_user_echo_and_catchup_late_delay_check(self):
        """12:32 PM Lavkush & 12:33 PM Stranger: block verbatim user echo & add natural late ack."""
        from nexichat.ai.safety_guards import guard_dm_verbatim_user_echo
        from nexichat.ai.realism_guard import build_catchup_ack_prefix

        non_echo = guard_dm_verbatim_user_echo("Haan thanks", "Haan thanks 😊")
        self.assertNotEqual(non_echo.lower(), "haan thanks")
        self.assertTrue(any(w in non_echo.lower() for w in ("koi baat", "mention", "welcome")))

        ack = build_catchup_ack_prefix(0, 88107, 3.2 * 3600.0, is_crisis=False)
        self.assertTrue(len(ack.strip()) > 0)


if __name__ == "__main__":
    unittest.main()
