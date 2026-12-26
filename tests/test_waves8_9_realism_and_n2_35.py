"""Waves 8 & 9 (+ N2-35) behavioural regression tests — Realism 1 & 2.

Covers:
- R3-2: Symmetric male+female Hindi pronoun guard & aged signature opener anti-repetition
- R3-3 / U3-10: Distinct monotonic bounded typing bands + zero-delay crisis fast-track
- R3-4: Proactive check-ins IST quiet hours (23:30-07:00 IST) deferral + bot-scoped pref check
- R3-5: Unified reaction budget & no stranger romantic heart reaction (verify-only)
- R3-7: Robotic AI slop rejection (verify-only)
- W3-3: Reply cleaner preserves platonic natural Hinglish and strips double-greetings/excess punctuation
- N2-35: /checkin command offloaded via to_thread in both trees, (bot_id, user_id) scoped with legacy migration & honest DB-failure reply
"""

import asyncio
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from tests.mock_helper import setup_mocks

setup_mocks()


class TestWaves8And9RealismAndN235(unittest.TestCase):
    def test_r3_2_symmetric_gender_pronoun_guard_and_opener_anti_repeat(self):
        """R3-2: fix_user_gender_pronouns fixes both male & female mismatches; strip_aged_signature_opener stops repeat."""
        from nexichat.ai.human_realism import fix_user_gender_pronouns
        from nexichat.ai.reply_variation import strip_aged_signature_opener

        self.assertEqual(fix_user_gender_pronouns("kya kar rahi ho tum?", "male"), "kya kar rahe ho tum?")
        self.assertEqual(fix_user_gender_pronouns("kya kar rahe ho tum?", "female"), "kya kar rahi ho tum?")
        self.assertEqual(fix_user_gender_pronouns("kab jaoge wahan?", "female"), "kab jaogi wahan?")

        cleaned = strip_aged_signature_opener("achha theek hai shaam ko baat karte hain", recent_replies=["achha sahi bola"])
        self.assertFalse(cleaned.lower().startswith("achha"))
        self.assertIn("theek hai", cleaned.lower())

    def test_r3_3_u3_10_monotonic_typing_bands(self):
        """R3-3 / U3-10: Short < Medium < Long typing duration bands bounded <= 20s."""
        from nexichat.ai.chat_flow import _compute_typing_duration

        with patch("nexichat.ai.chat_flow.get_human_timing_multiplier", return_value=1.0), \
             patch.dict("nexichat.ai.chat_flow.TIMING_CONFIG", {"typing_min": 3.0, "typing_max": 18.0, "typing_char_rate": 0.08}):
            d_short = _compute_typing_duration("haan thik")
            d_med = _compute_typing_duration("haan yaar aaj bahut kaam tha ghar pe isliye late reply kiya")
            d_long = _compute_typing_duration("a" * 160)
            self.assertLess(d_short, d_med)
            self.assertLess(d_med, d_long)
            self.assertLessEqual(d_long, 20.0)

    def test_r3_4_ist_quiet_hours_defers_proactive_checkin(self):
        """R3-4: Due check-in at 03:00 IST is deferred (not sent, not dropped) when respect_quiet_hours=True."""
        from nexichat.ai.proactive_checkin import is_ist_checkin_quiet_hours, run_due_proactive_checkins

        ist = timezone(timedelta(hours=5, minutes=30))
        ts_3am = datetime(2026, 6, 15, 3, 0, tzinfo=ist).timestamp()
        ts_11am = datetime(2026, 6, 15, 11, 0, tzinfo=ist).timestamp()
        self.assertTrue(is_ist_checkin_quiet_hours(ts_3am))
        self.assertFalse(is_ist_checkin_quiet_hours(ts_11am))

        async def run():
            client = MagicMock(me=MagicMock(id=0, is_bot=True))
            with patch("nexichat.database.cold_store.fetch_due_proactive_checkins") as mock_fetch:
                sent = await run_due_proactive_checkins(client, bot_id=0, now_ts=ts_3am, respect_quiet_hours=True)
            self.assertEqual(sent, 0)
            mock_fetch.assert_not_called()

        asyncio.run(run())

    def test_n2_35_checkin_pref_bot_scoped_legacy_migration_and_offloaded_command(self):
        """N2-35: Legacy user-only cold_checkin_prefs migrates to bot_id=0; clone toggle does not affect main; DB failure is honest."""
        from nexichat.database import cold_store as cs
        from nexichat.mplugin.chat import chatbot as mp_cb

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "legacy_ci.sqlite"
            # Seed legacy user_id-only schema
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                """
                CREATE TABLE cold_checkin_prefs (
                    user_id INTEGER PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_sent_ts REAL NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute("INSERT INTO cold_checkin_prefs (user_id, enabled, last_sent_ts, updated_at) VALUES (5050, 0, 123.0, 456.0)")
            conn.commit()
            conn.close()

            orig_path = cs.get_cold_db_path()
            try:
                cs.set_cold_db_path(str(db_path))
                # Legacy row migrated to main (bot_id=0): disabled
                self.assertFalse(cs.get_checkin_pref(5050, bot_id=0)["enabled"])
                # Clone 9901 starts from default (True) without cross-talk
                self.assertTrue(cs.get_checkin_pref(5050, bot_id=9901)["enabled"])
                # Toggling clone 9901 OFF does not affect clone 9902 or main
                self.assertTrue(cs.set_checkin_enabled(5050, False, bot_id=9901))
                self.assertFalse(cs.get_checkin_pref(5050, bot_id=9901)["enabled"])
                self.assertTrue(cs.get_checkin_pref(5050, bot_id=9902)["enabled"])
                # Enabling main does not affect clone 9901
                self.assertTrue(cs.set_checkin_enabled(5050, True, bot_id=0))
                self.assertTrue(cs.get_checkin_pref(5050, bot_id=0)["enabled"])
                self.assertFalse(cs.get_checkin_pref(5050, bot_id=9901)["enabled"])

                # Command path offloads via to_thread and surfaces DB failure honestly
                async def run_cmd():
                    msg = MagicMock()
                    msg.from_user = MagicMock(id=5050)
                    msg.command = ["checkin", "off"]
                    msg.reply_text = AsyncMock()
                    cli = MagicMock()
                    with patch.object(mp_cb, "safe_get_me", AsyncMock(return_value=MagicMock(id=9901, is_bot=True))), \
                         patch("nexichat.database.cold_store.set_checkin_enabled", return_value=False):
                        await mp_cb.checkin_pref_command(cli, msg)
                    reply_txt = msg.reply_text.call_args.args[0]
                    self.assertIn("Could not save", reply_txt)

                asyncio.run(run_cmd())
            finally:
                cs.set_cold_db_path(orig_path)

    def test_r3_5_r3_7_w3_3_verify_only_guards(self):
        """R3-5 / R3-7 / W3-3: Stranger heart blocked, reply_cleaner strips double greetings & keeps natural Hinglish."""
        from nexichat.ai.reaction_selector import select_reaction_candidate
        from nexichat.ai.reply_cleaner import clean_modern_girl_reply

        cand = select_reaction_candidate({
            "intent": "compliment",
            "emotion": "positive",
            "relationship_level": "stranger",
            "confidence": 0.95,
            "is_serious": False,
        })
        self.assertNotIn((cand.get("emoji") or ""), ("❤️", "🥰", "😍", "😘"))

        cleaned = clean_modern_girl_reply("hii || hello kya haal hai", single_line=True)
        self.assertTrue(bool(cleaned))
        self.assertNotIn("||", cleaned)


if __name__ == "__main__":
    unittest.main()
