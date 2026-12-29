"""Regression tests for zero-based redesign architecture, Koyeb free-tier tuning,
shared handler deduplication, SQLite backup compatibility, AI naturalness, and userbot catchup.
Uses strictly fake users/IDs and temporary SQLite databases.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests.mock_helper  # noqa: F401,E402


class TestRedesignArchitectureAndKoyeb(unittest.TestCase):
    def test_koyeb_free_tier_profile_and_yield_logic(self):
        from nexichat.platform import koyeb_profile as kp

        with patch.dict(os.environ, {"FREE_TIER_MODE": "1"}, clear=False):
            self.assertTrue(kp.is_free_tier_mode())
            prof = kp.get_active_profile()
            self.assertEqual(prof.web_threads, 2)
            self.assertEqual(prof.sqlite_cache_size_kb, 2000)
            self.assertEqual(prof.sqlite_mmap_size, 0)
            self.assertEqual(prof.mongo_max_pool_size, 2)
            self.assertGreaterEqual(prof.userbot_catchup_idle_s, 900)
            self.assertTrue(kp.should_yield_background_job(rss_mb=350.0, live_busy=False))
            self.assertTrue(kp.should_yield_background_job(rss_mb=120.0, live_busy=True))
            self.assertFalse(kp.should_yield_background_job(rss_mb=120.0, live_busy=False))

        with patch.dict(os.environ, {"FREE_TIER_MODE": "0"}, clear=False):
            self.assertFalse(kp.is_free_tier_mode())
            std = kp.get_active_profile()
            self.assertGreaterEqual(std.web_threads, 4)
            self.assertGreaterEqual(std.mongo_max_pool_size, 4)

    def test_sqlite_pragmas_and_legacy_backup_compat(self):
        from nexichat.database.sql.backup_compat import (
            LEGACY_CORE_TABLES,
            inspect_sqlite_backup_compatibility,
        )
        from nexichat.database.sql.pragmas import apply_koyeb_sqlite_pragmas, build_standard_pragmas

        with patch.dict(os.environ, {"FREE_TIER_MODE": "1"}, clear=False):
            pragmas = build_standard_pragmas()
            self.assertIn("PRAGMA journal_mode=WAL", pragmas)
            self.assertIn("PRAGMA cache_size=-2000", pragmas)
            self.assertIn("PRAGMA mmap_size=0", pragmas)
            self.assertIn("PRAGMA busy_timeout=5000", pragmas)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fake_legacy_backup.sqlite3"
            conn = sqlite3.connect(str(db_path))
            try:
                apply_koyeb_sqlite_pragmas(conn)
                cache_size = conn.execute("PRAGMA cache_size;").fetchone()[0]
                mmap_size = conn.execute("PRAGMA mmap_size;").fetchone()[0]
                self.assertIn(cache_size, (-2000, -4000))
                self.assertEqual(mmap_size, 0)
                for tbl in sorted(LEGACY_CORE_TABLES)[:3]:
                    conn.execute(f"CREATE TABLE {tbl} (id INTEGER PRIMARY KEY, fake_val TEXT)")
                    conn.execute(f"INSERT INTO {tbl} (id, fake_val) VALUES (1, 'User-A')")
                conn.commit()
                report = inspect_sqlite_backup_compatibility(conn)
            finally:
                conn.close()

            self.assertTrue(report["ok"])
            self.assertGreaterEqual(len(report["legacy_tables_present"]), 3)
            self.assertTrue(report["table_count"] >= 3)

    def test_shared_handlers_dedup_and_single_reaction_session(self):
        from nexichat.handlers_shared.ping_shared import (
            PING_IMAGES,
            format_ping_caption,
            make_ping_cooldown_cache,
        )
        from nexichat.handlers_shared.reaction_shared import (
            format_reaction_panel,
            get_shared_reaction_session,
            reaction_panel_markup,
        )
        from nexichat.handlers_shared.welcome_shared import (
            allow_welcome_cmd,
            format_welcome_panel,
            welcome_panel_markup,
        )
        from nexichat.modules.chat import reaction as mod_rxn
        from nexichat.modules.chat import welcome as mod_wlc
        from nexichat.modules.helpers import inline as mod_inline
        from nexichat.modules.helpers import read as mod_read
        from nexichat.modules.system import ping as mod_ping
        from nexichat.mplugin.chat import reaction as mp_rxn
        from nexichat.mplugin.chat import welcome as mp_wlc
        from nexichat.mplugin.helpers import inline as mp_inline
        from nexichat.mplugin.helpers import read as mp_read
        from nexichat.mplugin.system import ping as mp_ping

        self.assertIs(mod_rxn._http_session, mp_rxn._http_session)
        self.assertIs(mod_rxn._http_session, get_shared_reaction_session())
        self.assertIs(mod_rxn._format_reaction_panel, format_reaction_panel)
        self.assertIs(mp_rxn._shared_reaction_panel_markup, reaction_panel_markup)
        self.assertIs(mod_rxn._shared_reaction_panel_markup, reaction_panel_markup)
        self.assertIs(mod_wlc._format_welcome_panel, format_welcome_panel)
        self.assertIs(mp_wlc._welcome_panel_markup, welcome_panel_markup)
        self.assertIs(mod_wlc._allow_welcome_cmd, allow_welcome_cmd)
        self.assertIs(mp_wlc._allow_welcome_cmd, allow_welcome_cmd)
        self.assertIs(mod_ping.IMG, PING_IMAGES)
        self.assertIs(mp_ping.IMG, PING_IMAGES)
        self.assertEqual(mod_ping._PING_COOLDOWN.max_size, 1000)
        self.assertEqual(mp_ping._PING_COOLDOWN.max_size, 1000)
        self.assertEqual(mod_inline.PNG_BTN, mp_inline.PNG_BTN)
        self.assertEqual(mod_read.HELP_READ, mp_read.HELP_READ)

        cap_user = format_ping_caption(12.3, "fake_owner", is_privileged=False)
        cap_owner = format_ping_caption(12.3, "fake_owner", is_privileged=True, cpu="Online", ram="40%", disk="20%", uptime="1h")
        self.assertNotIn("ʀᴀᴍ", cap_user)
        self.assertIn("ʀᴀᴍ", cap_owner)
        tmp_cache = make_ping_cooldown_cache("test_tmp_ping_cache", max_size=4)
        self.assertEqual(tmp_cache.max_size, 4)

    def test_ai_runtime_lang_detect_and_human_naturalness(self):
        from nexichat.ai.engine import detect_language as engine_detect_lang
        from nexichat.ai.runtime import (
            compute_topic_overlap_score,
            detect_language,
            normalize_extra_hinglish,
            polish_human_girl_reply,
            sanitize_chat_reply_persona,
        )

        for sample, expected in (
            ("नमस्ते आप कैसे हैं?", "hindi"),
            ("Hello friend how are you", "english"),
            ("kaise ho bhai sab badhiya?", "hinglish"),
            ("బాగున్నారా?", "telugu"),
            ("haan yaar आज mausam bahut acha hai na", "hinglish"),
        ):
            self.assertEqual(detect_language(sample), expected)
            self.assertEqual(engine_detect_lang(sample), expected)

        self.assertEqual(normalize_extra_hinglish("khrh aaj?"), "kya kar rahi ho aaj?")
        self.assertEqual(normalize_extra_hinglish("neend nh aa rhi"), "neend nahi aa rahi")
        self.assertEqual(normalize_extra_hinglish("/ping"), "/ping")

        polished = polish_human_girl_reply(
            "As an AI language model, haan main theek hu ❤️",
            user_text="kya haal hai",
            recent_replies=["haan acha hai", "haan bolo"],
        )
        self.assertNotIn("as an ai", polished.lower())
        self.assertNotIn("❤️", polished)
        self.assertFalse(polished.lower().startswith("haan "))

        scrubbed = sanitize_chat_reply_persona("main college first year me hu 💕")
        self.assertNotIn("college first year", scrubbed.lower())
        self.assertNotIn("💕", scrubbed)

        self.assertGreater(compute_topic_overlap_score("chai mausam chamoli", "chamoli me chai mast lagti"), 0.3)
        self.assertEqual(compute_topic_overlap_score("cricket match", "rajma chawal"), 0.0)

    def test_userbot_catchup_policy_and_pipeline_integration(self):
        from nexichat.userbot import UserbotCatchupPolicy, userbot_pipeline

        pol = UserbotCatchupPolicy(max_idle_cap_s=1800)
        with patch.dict(os.environ, {"FREE_TIER_MODE": "1"}, clear=False):
            pol.record_sweep_result(3)
            self.assertEqual(pol.compute_sleep_seconds(), 180.0)
            pol.record_sweep_result(0)
            first_idle = pol.compute_sleep_seconds()
            pol.record_sweep_result(0)
            pol.record_sweep_result(0)
            later_idle = pol.compute_sleep_seconds()
            self.assertGreaterEqual(later_idle, first_idle)
            self.assertLessEqual(later_idle, 1800.0)

        pol.record_flood_wait("fake_ub_1", 120.0, now=100.0)
        self.assertTrue(pol.is_uid_cooling_down("fake_ub_1", now=150.0))
        self.assertFalse(pol.is_uid_cooling_down("fake_ub_1", now=250.0))
        self.assertTrue(pol.should_yield(rss_mb=355.0, live_busy=False))

        norm = userbot_pipeline.normalize_input("acha btao gussa mat h")
        self.assertIn("gussa mat ho", norm.lower())
        out = userbot_pipeline.humanize_output(
            "Certainly, college first year se hu ❤️",
            user_text="kaha se ho",
            recent_texts=["hello"],
        )
        self.assertNotIn("certainly", out.lower())
        self.assertNotIn("college first year", out.lower())
        self.assertNotIn("❤️", out)


if __name__ == "__main__":
    unittest.main()
