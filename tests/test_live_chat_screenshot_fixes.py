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


if __name__ == "__main__":
    unittest.main()
