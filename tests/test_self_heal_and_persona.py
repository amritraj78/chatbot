"""Unit tests for Self-Healing Watchdog, BoundedDict/LoopLockRegistry, SQLite Auto-Recovery, and Persona Analyzer."""

import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

from pathlib import Path as _AnchorPath
_REPO_ROOT_ANCHOR = _AnchorPath(__file__).resolve().parents[1]
import tests.mock_helper  # noqa: F401

from nexichat.ai import persona_analyzer
from nexichat.healing import watchdog as self_heal
from nexichat.utils import cache_utils, tg_compat
from nexichat.database import cold_store
from nexichat.modules.helpers import ai, fonts


class TestSelfHealAndPersona(unittest.TestCase):
    def test_bounded_dict_eviction_and_trim(self):
        bd = cache_utils.BoundedDict(max_size=20)
        for i in range(50):
            bd[f"k{i}"] = i
        self.assertEqual(len(bd), 20)
        self.assertNotIn("k0", bd)
        self.assertIn("k49", bd)
        removed = bd.trim_to(5)
        self.assertEqual(removed, 15)
        self.assertEqual(len(bd), 5)

    def test_loop_lock_registry_isolates_event_loops(self):
        reg = cache_utils.LoopLockRegistry(max_per_loop=32)

        async def grab():
            lk1 = reg.get_lock("chat_1")
            lk2 = reg.get_lock("chat_1")
            self.assertIs(lk1, lk2)
            return lk1

        loop1 = asyncio.new_event_loop()
        loop2 = asyncio.new_event_loop()
        try:
            lock_a = loop1.run_until_complete(grab())
            lock_b = loop2.run_until_complete(grab())
            self.assertIsNot(lock_a, lock_b)
        finally:
            loop1.close()
            loop2.close()

    def test_self_heal_watchdog_lifecycle_and_ram_trim(self):
        cache = self_heal.register_bounded_cache(cache_utils.BoundedDict(max_size=500))
        for i in range(300):
            cache[i] = i
        res = self_heal.heal_ram_pressure(force=True)
        self.assertTrue(res["healed"])
        self.assertLessEqual(len(cache), 150)

        async def run_wd():
            wd = self_heal.SelfHealWatchdog(interval_s=5.0)
            cycle = await wd.run_once()
            self.assertIn("status", cycle)
            t = wd.start()
            self.assertIsNotNone(t)
            await wd.stop()

        asyncio.run(run_wd())

    def test_heal_corrupted_session_journals(self):
        with tempfile.TemporaryDirectory() as td:
            j1 = os.path.join(td, "nexichat.session-journal")
            safe = os.path.join(td, "nexichat.session")
            with open(j1, "w", encoding="utf-8") as fh:
                fh.write("stale")
            with open(safe, "w", encoding="utf-8") as fh:
                fh.write("keep")
            removed = self_heal.heal_corrupted_session_journals(td)
            self.assertEqual(removed, ["nexichat.session-journal"])
            self.assertFalse(os.path.exists(j1))
            self.assertTrue(os.path.exists(safe))

    def test_heal_ai_provider_circuits(self):
        now = time.time()
        ai._key_cooldowns["expired_key"] = now - 10.0
        ai._key_cooldowns["active_key"] = now + 300.0
        ai._auto_api_circuit_open_until = now - 5.0
        ai._pollinations_cooldown_until = now - 5.0
        try:
            res = self_heal.heal_ai_provider_circuits(now_ts=now)
            self.assertGreaterEqual(res["recovered_keys"], 1)
            self.assertGreaterEqual(res["circuits_reset"], 2)
            self.assertNotIn("expired_key", ai._key_cooldowns)
            self.assertIn("active_key", ai._key_cooldowns)
            self.assertEqual(ai._pollinations_cooldown_until, 0.0)
        finally:
            ai._key_cooldowns.pop("active_key", None)

    def test_heal_disconnected_clones_reconnect_and_isolate(self):
        ok_clone = MagicMock(is_connected=True)
        drop_clone = MagicMock(is_connected=False, start=AsyncMock())
        dead_clone = MagicMock(is_connected=False, start=AsyncMock(side_effect=RuntimeError("AUTH_KEY_UNREGISTERED")))
        fleet = {1: ok_clone, 2: drop_clone, 3: dead_clone}

        res = asyncio.run(self_heal.heal_disconnected_clones(fleet, retry_delay_s=0.0))
        self.assertEqual(res["healthy"], [1])
        self.assertEqual(res["reconnected"], [2])
        self.assertEqual(res["isolated"], [3])
        self.assertNotIn(3, fleet)
        drop_clone.start.assert_awaited_once()
        status = self_heal.get_self_heal_status()
        self.assertGreaterEqual(status["clones_reconnected"], 1)
        self.assertGreaterEqual(status["clones_isolated"], 1)

    def test_sqlite_corruption_auto_recovery(self):
        old_path = cold_store.get_cold_db_path()
        try:
            with tempfile.TemporaryDirectory() as td:
                corrupt_db = os.path.join(td, "cold_corrupt.sqlite")
                with open(corrupt_db, "wb") as fh:
                    fh.write(b"CORRUPTED_BINARY_GARBAGE_NOT_SQLITE!!!")
                cold_store.set_cold_db_path(corrupt_db)
                conn = cold_store._connect()
                chk = conn.execute("PRAGMA quick_check").fetchone()
                self.assertEqual(chk[0], "ok")
                self.assertTrue(os.path.exists(corrupt_db + ".corrupt"))
                self.assertTrue(cold_store.checkpoint_and_verify_cold_store())
                cold_store.close_cold_store()
        finally:
            cold_store.set_cold_db_path(old_path)

    def test_offline_food_weather_and_non_string_guards(self):
        r_food = ai._generate_smart_offline_reply("momos khane chale?", "Amrit")
        r_weather = ai._generate_smart_offline_reply("aaj barish ho rahi hai", "Amrit")
        self.assertIsInstance(r_food, str)
        self.assertIsInstance(r_weather, str)
        self.assertFalse(ai.is_abusive(123))
        self.assertIsNone(ai.detect_bot_trap_deflection(123))
        self.assertEqual(fonts.to_small_caps(123), "")

    def test_tg_compat_supports_param_var_keyword_and_uninspectable(self):
        def custom_fn(a, **kw):
            return a, kw

        self.assertTrue(tg_compat._supports_param(custom_fn, "business_connection_id"))
        self.assertTrue(tg_compat._supports_param(custom_fn, "reply_to_message_id"))

    def test_persona_analyzer_emotional_continuity_and_repetition(self):
        uid = 99887766
        a1 = persona_analyzer.analyze_chat_turn(uid, "bakwas mat kar", is_rude=True)
        self.assertEqual(a1["mood"], "naraz")
        self.assertEqual(a1["naraz_level"], 1)

        a2 = persona_analyzer.analyze_chat_turn(uid, "hii kya kar rahi ho")
        self.assertEqual(a2["mood"], "naraz")
        self.assertEqual(a2["naraz_level"], 1)

        a3 = persona_analyzer.analyze_chat_turn(uid, "sorry yaar galti ho gayi maaf kar do")
        self.assertEqual(a3["naraz_level"], 0)
        self.assertEqual(a3["mood"], "normal")

        a4 = persona_analyzer.analyze_chat_turn(
            uid,
            "tum kya kar rahi ho?",
            history_user_texts=["tum kaisi ho?", "tumne khana khaya?"],
        )
        self.assertEqual(a4["pronoun"], "tum")
        self.assertIn("khana", a4["open_question"])
        self.assertTrue(
            persona_analyzer.is_repetitive_reply(
                "haan mai theek hu ap batao",
                ["haan mai theek hu ap batao"],
            )
        )
        self.assertFalse(
            persona_analyzer.is_repetitive_reply(
                "arey momos khane chale kya",
                ["haan mai theek hu ap batao"],
            )
        )


    def test_api_shield_pacing_budget_zero_token_and_compact_prompt(self):
        from nexichat.healing import api_shield

        # 1. LRU slot pacing spreads traffic evenly across keys instead of hammering 1 key
        slots = [("k1", "m1"), ("k2", "m1"), ("k3", "m1")]
        picked = [api_shield.pick_best_api_slot(slots, now_ts=1000.0 + i * 0.1) for i in range(3)]
        self.assertEqual(set(picked), set(slots))

        # 2. Per-user sliding budget blocks spammers cleanly
        spam_uid = 77665544
        for i in range(18):
            self.assertTrue(api_shield.check_user_api_budget(spam_uid, now_ts=2000.0 + i))
        self.assertFalse(api_shield.check_user_api_budget(spam_uid, now_ts=2020.0))

        # 3. Zero-token local fast reply saves quota on trivial acks/laughs, skips questions & naraz mode
        self.assertIsNotNone(api_shield.try_zero_token_fast_reply("hmm"))
        self.assertIsNotNone(api_shield.try_zero_token_fast_reply("hahaha"))
        self.assertIsNone(api_shield.try_zero_token_fast_reply("kya kar rahi ho?"))
        self.assertIsNone(api_shield.try_zero_token_fast_reply("hmm", naraz_level=1))

        # 4. Compact system prompt is at least 60% smaller than full prompt (saves massive TPM)
        full_p = ai.get_base_system_prompt()
        compact_p = api_shield.build_compact_system_prompt(rel_stage="friendly", mood="normal", pronoun="tum")
        self.assertLess(len(compact_p), len(full_p) * 0.4)
        self.assertGreaterEqual(api_shield.get_api_shield_stats()["zero_token_saves"], 2)

    def test_rpm_limit_no_longer_kills_key_for_30_minutes(self):
        # Simulate a 60 RPM header hitting 0 remaining — should cool for ~62s, NOT 1800s!
        resp = MagicMock(headers={"x-ratelimit-remaining-requests": "0", "x-ratelimit-limit-requests": "60"})
        ai._record_rate_limit_headers("rpm_test_key", "llama-3.1-8b", resp)
        exp = ai._key_model_cooldowns.get(("rpm_test_key", "llama-3.1-8b"), 0.0)
        delta = exp - time.time()
        try:
            self.assertGreater(delta, 40.0)
            self.assertLess(delta, 120.0)
        finally:
            ai._key_model_cooldowns.pop(("rpm_test_key", "llama-3.1-8b"), None)
            ai._key_model_quota.pop(("rpm_test_key", "llama-3.1-8b"), None)


    def test_surplus_quota_worker_and_live_api_storage_dashboards(self):
        from nexichat.healing import api_shield
        from nexichat.database.chatbot import format_api_usage_dashboard
        from nexichat.modules.admin.sentinel import format_storage_text

        # Surplus allowed when >=35% left and no live burst
        ev_ok = api_shield.evaluate_surplus_quota(72.5, active_burst_users=0, now_ts=5000.0)
        self.assertTrue(ev_ok["allowed"])
        self.assertGreaterEqual(ev_ok["budget_jobs"], 3)

        # Surplus paused during live burst or low reserve
        self.assertFalse(api_shield.evaluate_surplus_quota(72.5, active_burst_users=2, now_ts=5000.0)["allowed"])
        self.assertFalse(api_shield.evaluate_surplus_quota(20.0, active_burst_users=0, now_ts=5000.0)["allowed"])

        jobs = api_shield.build_surplus_enrichment_jobs(
            unanswered_queries=["chamoli me barish kaisi hoti hai", "maggi recipe batao"],
            active_user_ids=[101, 202],
            max_jobs=3,
        )
        self.assertEqual(len(jobs), 3)
        self.assertEqual(jobs[0]["type"], "offline_brain_enrich")
        api_shield.record_surplus_job_completed("offline_brain_enrich", now_ts=5001.0)
        api_shield.record_surplus_job_completed("memory_digest_distill", now_ts=5002.0)

        # Live /api dashboard includes extra pools, API Survival Shield & Surplus Quota
        api_txt = asyncio.run(format_api_usage_dashboard(live_check=False))
        self.assertIn("ᴄᴇʀᴇʙʀᴀs ᴋᴇʏs", api_txt)
        self.assertIn("ᴢᴇʀᴏ-ᴛᴏᴋᴇɴ sᴀᴠᴇs", api_txt)
        self.assertIn("sᴜʀᴘʟᴜs ᴜᴛɪʟɪᴢᴀᴛɪᴏɴ", api_txt)

        # Live /storage dashboard includes SQLite MB/FTS5, 14-day timeline, RAM caches & Self-Heal stats
        storage_txt = asyncio.run(format_storage_text(client=None))
        self.assertIn("FTS5:", storage_txt)
        self.assertIn("14-ᴅᴀʏ ᴛɪᴍᴇʟɪɴᴇ", storage_txt)
        self.assertIn("sᴇʟғ-ʜᴇᴀʟ", storage_txt)


    def test_heal_disk_and_temp_bloat(self):
        with tempfile.TemporaryDirectory() as td:
            old_mp3 = os.path.join(td, "old_voice.mp3")
            fresh_jpg = os.path.join(td, "fresh.jpg")
            keep_py = os.path.join(td, "important.py")
            for p in (old_mp3, fresh_jpg, keep_py):
                with open(p, "wb") as fh:
                    fh.write(b"x" * 2048)
            now = time.time()
            os.utime(old_mp3, (now - 3600, now - 3600))
            os.utime(fresh_jpg, (now - 10, now - 10))
            res = self_heal.heal_disk_and_temp_bloat(td, max_age_s=1800.0, max_total_mb=50.0, now_ts=now)
            self.assertEqual(res["deleted"], 1)
            self.assertFalse(os.path.exists(old_mp3))
            self.assertTrue(os.path.exists(fresh_jpg))
            self.assertTrue(os.path.exists(keep_py))

    def test_heal_stuck_chat_batches(self):
        from nexichat.ai import chat_flow
        now_m = max(time.monotonic(), 500.0)
        chat_flow.chat_turn_coordinator._batches[(0, 777111)] = {"started_at": now_m - 300.0, "items": []}
        chat_flow.chat_turn_coordinator._batches[(0, 777222)] = {"started_at": now_m - 5.0, "items": []}
        try:
            cleared = self_heal.heal_stuck_chat_locks_and_batches(max_batch_age_s=120.0, now_mono=now_m)
            self.assertGreaterEqual(cleared, 1)
            self.assertNotIn((0, 777111), chat_flow.chat_turn_coordinator._batches)
            self.assertIn((0, 777222), chat_flow.chat_turn_coordinator._batches)
        finally:
            chat_flow.chat_turn_coordinator._batches.pop((0, 777222), None)

    def test_heal_mongodb_degraded_and_recovery(self):
        bad_cli = MagicMock()
        bad_cli.admin.command = AsyncMock(side_effect=RuntimeError("timeout"))
        r1 = asyncio.run(self_heal.heal_mongodb_connection(bad_cli, timeout_s=1.0))
        self.assertFalse(r1["online"])

        good_cli = MagicMock()
        good_cli.admin.command = AsyncMock(return_value={"ok": 1})
        r2 = asyncio.run(self_heal.heal_mongodb_connection(good_cli, timeout_s=1.0))
        self.assertTrue(r2["online"])
        self.assertTrue(r2["recovered"])

    def test_heal_keepalive_web_server(self):
        restarted = AsyncMock()
        res_bad = asyncio.run(self_heal.heal_keepalive_web_server(probe_fn=lambda: False, restart_fn=restarted))
        self.assertTrue(res_bad["restarted"])
        restarted.assert_awaited_once()

        res_ok = asyncio.run(self_heal.heal_keepalive_web_server(probe_fn=lambda: True, restart_fn=restarted))
        self.assertTrue(res_ok["healthy"])
        self.assertFalse(res_ok["restarted"])

    def test_heal_instagram_worker_respects_challenge_and_restarts_crashed(self):
        paused_ig = MagicMock(is_running=True, challenge_paused=True, restart_worker=AsyncMock())
        r_pause = asyncio.run(self_heal.heal_instagram_worker(paused_ig))
        self.assertEqual(r_pause["status"], "paused_for_challenge")
        paused_ig.restart_worker.assert_not_awaited()

        done_task = MagicMock()
        done_task.done.return_value = True
        crashed_ig = MagicMock(is_running=True, challenge_paused=False, _worker_task=done_task, restart_worker=AsyncMock())
        r_fix = asyncio.run(self_heal.heal_instagram_worker(crashed_ig))
        self.assertTrue(r_fix["restarted"])
        crashed_ig.restart_worker.assert_awaited_once()

    def test_heal_floodwait_and_dead_models(self):
        ai._dead_models["temp-outage-model"] = time.time() - 5.0
        self_heal._DEAD_MODEL_LAST_RESET_TS = 0.0
        res = self_heal.heal_floodwait_and_dead_models(reset_interval_s=60.0, now_ts=time.time())
        self.assertGreaterEqual(res["dead_models_cleared"], 1)
        self.assertNotIn("temp-outage-model", ai._dead_models)


    def test_last_20_percent_policy_and_owner_low_api_alert(self):
        from nexichat.healing import api_shield

        # Above 20%: quality-first full prompt mode
        p_hi = api_shield.get_quota_routing_policy(65.0)
        self.assertEqual(p_hi["mode"], "quality_first")
        self.assertTrue(p_hi["use_full_prompt"])
        self.assertTrue(p_hi["allow_surplus_jobs"])
        self.assertIsNone(p_hi["alert_level"])

        # At 18%: last-20% smart conservation mode + warning_20 alert
        p_20 = api_shield.get_quota_routing_policy(18.0)
        self.assertEqual(p_20["mode"], "last_20_conservation")
        self.assertFalse(p_20["use_full_prompt"])
        self.assertTrue(p_20["enable_zero_token_trivial"])
        self.assertFalse(p_20["allow_surplus_jobs"])
        self.assertEqual(p_20["alert_level"], "warning_20")

        # Owner DM alert sent once, suppressed during cooldown, auto-reset when keys added (>25%)
        api_shield._LOW_API_ALERT_LAST_TS["warning_20"] = 0.0
        mock_cli = MagicMock(send_message=AsyncMock())
        r1 = asyncio.run(
            api_shield.maybe_send_low_api_quota_alert(
                mock_cli, 18.0, owner_id=123456, provider_summary="Groq: 15% | Gemini: 20%", now_ts=10000.0
            )
        )
        self.assertTrue(r1["sent"])
        self.assertIn("20%", r1["text"])
        mock_cli.send_message.assert_awaited_once()

        # Second call within cooldown is suppressed (no spam)
        r2 = asyncio.run(
            api_shield.maybe_send_low_api_quota_alert(mock_cli, 16.0, owner_id=123456, now_ts=10050.0)
        )
        self.assertFalse(r2["sent"])
        self.assertEqual(r2["reason"], "cooldown_active")

        # Owner adds new keys -> quota jumps to 80% -> alert resets cleanly
        r3 = asyncio.run(
            api_shield.maybe_send_low_api_quota_alert(mock_cli, 80.0, owner_id=123456, now_ts=10100.0)
        )
        self.assertEqual(r3["reason"], "healthy_above_25")
        self.assertEqual(api_shield._LOW_API_ALERT_LAST_TS["warning_20"], 0.0)

    def test_reply_quality_gate_blocks_robotic_and_repetitive_replies(self):
        self.assertFalse(persona_analyzer.check_reply_quality("As an AI language model, I can help you.")["ok"])
        self.assertFalse(persona_analyzer.check_reply_quality("   ")["ok"])
        self.assertFalse(
            persona_analyzer.check_reply_quality(
                "haan mai theek hu ap batao",
                recent_bot_replies=["haan mai theek hu ap batao"],
            )["ok"]
        )
        self.assertTrue(
            persona_analyzer.check_reply_quality(
                "arey aaj mausam mast hai tumne kya khaya",
                recent_bot_replies=["haan mai theek hu ap batao"],
            )["ok"]
        )


    def test_live_api_alert_uses_real_live_snapshot_and_ist_timestamp(self):
        from unittest.mock import patch
        from nexichat.healing import api_shield
        from nexichat.database import chatbot as db_cb

        fake_live_stats = {
            "gemini_quota": 1000,
            "gemini_calls": 850,
            "gemini_left_pct": 15.0,
            "groq_quota": 1000,
            "groq_calls": 820,
            "groq_left_pct": 18.0,
        }
        api_shield._LOW_API_ALERT_LAST_TS["warning_20"] = 0.0
        mock_cli = MagicMock(send_message=AsyncMock())
        with patch.object(db_cb, "get_api_usage_stats", AsyncMock(return_value=fake_live_stats)):
            res = asyncio.run(
                api_shield.maybe_send_live_low_api_alert(mock_cli, owner_id=123456, live_ping=False, now_ts=20000.0)
            )
        self.assertTrue(res["sent"])
        self.assertAlmostEqual(res["snapshot"]["combined_left_pct"], 16.5, places=1)
        self.assertIn("IST", res["text"])
        self.assertIn("150/1000", res["text"])
        self.assertIn("180/1000", res["text"])
        mock_cli.send_message.assert_awaited_once()


    def test_telegram_db_utc_timestamps_have_no_naive_datetime_now(self):
        from datetime import datetime, timedelta
        import nexichat.database.telegram_db as tdb
        src = (_REPO_ROOT_ANCHOR / "nexichat/database/telegram_db.py").read_text(encoding="utf-8")
        self.assertNotIn("datetime.now()", src)
        self.assertIn(".replace(tzinfo=_IST_TIMEZONE).timestamp()", src)
        self.assertEqual(tdb._IST_TIMEZONE.utcoffset(datetime(2026, 1, 1, tzinfo=tdb._IST_TIMEZONE)), timedelta(hours=5, minutes=30))


    def test_all_base_dir_paths_resolve_to_repo_root(self):
        """Ensure every __file__-based BASE_DIR resolves to exact repo root after folder reorganization."""
        import os
        from pathlib import Path
        from nexichat.database import chatbot as cb_db, cold_store
        from nexichat.modules.admin import sentinel as m_sentinel
        from nexichat.mplugin.admin import sentinel as p_sentinel
        from nexichat.utils import media_gen

        expected_root = str(Path(__file__).resolve().parents[1])
        self.assertEqual(os.path.abspath(m_sentinel.BASE_DIR), expected_root)
        self.assertEqual(os.path.abspath(p_sentinel.BASE_DIR), expected_root)
        self.assertEqual(os.path.abspath(media_gen.BASE_DIR), expected_root)
        self.assertEqual(os.path.abspath(cold_store._BASE_DIR), expected_root)
        self.assertEqual(
            os.path.abspath(cb_db.MODE_PERSIST_FILE),
            os.path.join(expected_root, "cache", "chatbot_mode.txt"),
        )


    def test_secret_guard_redacts_all_api_keys_tokens_and_mongo_uris(self):
        """Verify secret_guard scrubs Groq, Gemini, OpenRouter, HF, TG tokens, MongoDB URIs & Bearer headers."""
        import logging
        from nexichat.utils.secret_guard import SecretRedactingFilter, redact_secrets

        sample = (
            "Groq=" + "".join(["gsk_", "1234567890abcdefghij "])
            + "Gemini=" + "".join(["AIza", "SyAbCdEfGhIjKlMnOpQrStUvWxYz12345 "])
            + "OR=" + "".join(["sk-or-v1-", "1234567890abcdef1234567890abcdef "])
            + "HF=" + "".join(["hf_", "1234567890abcdefghij "])
            + "TG=https://api.telegram.org/bot" + "".join(["123456789:", "AAH_super_secret_token_value_123456/sendMessage "])
            + "".join(["Mongo=mongodb+srv", "://", "admin", ":", "SuperSecretPass99", "@cluster0.mongodb.net/db "])
            + "Authorization: Bearer tok_secret_99887766 "
            + "https://example.com/v1?key=MySecretQueryKey123"
        )
        cleaned = redact_secrets(sample)
        for forbidden in (
            "gsk_1234567890",
            "AIzaSyAbCdEf",
            "sk-or-v1-123456",
            "hf_1234567890",
            "AAH_super_secret_token_value",
            "SuperSecretPass99",
            "tok_secret_99887766",
            "MySecretQueryKey123",
        ):
            self.assertNotIn(forbidden, cleaned)
        self.assertIn("[REDACTED]", cleaned)

        # Verify logging filter scrubs live LogRecords
        flt = SecretRedactingFilter()
        rec = logging.LogRecord("test", logging.ERROR, __file__, 1, "Failed with key %s", (("gsk_" + "abcdefghijklmnopqrstuv"),), None)
        self.assertTrue(flt.filter(rec))
        self.assertNotIn("gsk_abcdef", rec.getMessage())
        self.assertIn("[REDACTED_GROQ_KEY]", rec.getMessage())

    def test_webapp_security_headers_and_payload_limit(self):
        """Verify KeepAlive Flask server enforces MAX_CONTENT_LENGTH and HTTP security headers."""
        from pathlib import Path
        from types import SimpleNamespace
        from nexichat.web import keepalive as ka

        src = Path(__file__).resolve().parents[1].joinpath("nexichat/web/keepalive.py").read_text(encoding="utf-8")
        self.assertIn('app.config["MAX_CONTENT_LENGTH"] = 256 * 1024', src)
        self.assertNotIn('os.environ.get("HOSTNAME"', src)

        fake_resp = SimpleNamespace(headers={})
        out = ka._apply_security_headers_impl(fake_resp, "/api/chat")
        self.assertEqual(out.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(out.headers.get("Referrer-Policy"), "no-referrer")
        self.assertEqual(out.headers.get("Cache-Control"), "no-store")
        self.assertIn("camera=()", out.headers.get("Permissions-Policy", ""))


    def test_cross_chat_bridge_group_to_dm_and_dm_to_group(self):
        """Verify bidirectional Group <-> DM recognition & privacy-safe DM -> Group bridge."""
        import asyncio
        from nexichat.database.chatbot import format_vivid_user_context, record_timeline_event
        from nexichat.database.cold_store import clear_user_cold_timeline

        uid = 77889911
        clear_user_cold_timeline(uid)
        try:
            # 1) Simulate a Group chat with Rohan in 'Chamoli Friends'
            record_timeline_event(
                "group",
                user_id=uid,
                chat_id=-100555666,
                bot_id="main",
                role="user",
                sender_name="Rohan",
                chat_title="Chamoli Friends",
                text="aaj cricket match dekh rahi ho kya India ka",
            )
            record_timeline_event(
                "group",
                user_id=uid,
                chat_id=-100555666,
                bot_id="main",
                role="assistant",
                sender_name="Anshika",
                chat_title="Chamoli Friends",
                text="haan last over chal raha hai mast match hai",
            )

            # Now Rohan comes to DM (include_dm_secrets=True) -> must recognize from Group!
            dm_ctx = asyncio.run(
                format_vivid_user_context(uid, "Rohan", bot_id="main", include_dm_secrets=True)
            )
            self.assertIn("[Cross-Chat Recognition: Group -> DM]", dm_ctx)
            self.assertIn("Chamoli Friends", dm_ctx)
            self.assertIn("cricket match", dm_ctx)

            # 2) Simulate Private DM turns (one casual, one containing a private secret/password)
            record_timeline_event(
                "dm",
                user_id=uid,
                chat_id=0,
                bot_id="main",
                role="user",
                sender_name="Rohan",
                text="kal coffee peene chalte hain evening me",
            )
            record_timeline_event(
                "dm",
                user_id=uid,
                chat_id=0,
                bot_id="main",
                role="user",
                sender_name="Rohan",
                text="mera wifi password secret999 hai kisi ko mat batana",
            )

            # Now Rohan meets the bot/userbot in a Group (include_dm_secrets=False) -> must recognize DM bond WITHOUT leaking password!
            grp_ctx = asyncio.run(
                format_vivid_user_context(uid, "Rohan", bot_id="main", chat_id=-100555666, include_dm_secrets=False)
            )
            self.assertIn("[Cross-Chat Recognition: DM -> Group]", grp_ctx)
            self.assertIn("coffee peene", grp_ctx)
            self.assertNotIn("secret999", grp_ctx)
        finally:
            clear_user_cold_timeline(uid)


    def test_inline_buttons_and_db_hardening_coverage(self):
        """Verify new inline buttons (reactions, stats, id, speedtest) and DB hardening fixes."""
        import re
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]

        # 1. Verify sudoers.py uses upsert=False on $pull (no phantom docs)
        sudo_src = (root / "nexichat/database/sudoers.py").read_text(encoding="utf-8")
        self.assertIn('"$pull": {"sudoers": user_id}', sudo_src)
        self.assertIn("upsert=False", sudo_src)

        # 2. Verify reactions.py enforces strict boolean coercion at runtime
        from nexichat.database.reactions import parse_stored_bool
        self.assertFalse(parse_stored_bool("false", default=True))
        self.assertFalse(parse_stored_bool("0", default=True))
        self.assertTrue(parse_stored_bool("true", default=False))
        self.assertTrue(parse_stored_bool(None, default=True))
        rxn_db_src = (root / "nexichat/database/reactions.py").read_text(encoding="utf-8")
        self.assertIn("return True if val is None else bool(parse_stored_bool(val, default=False))", rxn_db_src)
        self.assertIn("return False if val is None else bool(parse_stored_bool(val, default=False))", rxn_db_src)

        # 3. Verify interactive inline buttons & callbacks exist in both modules/ and mplugin/
        for tree in ("nexichat/modules", "nexichat/mplugin"):
            rxn_src = (root / tree / "chat/reaction.py").read_text(encoding="utf-8")
            self.assertIn("rxn_on", rxn_src)
            self.assertIn("rxn_off", rxn_src)
            self.assertIn("rxn_reset", rxn_src)
            self.assertIn('filters.regex(r"^rxn_(on|off|reset|auto)$")', rxn_src)

            stats_src = (root / tree / "system/stats.py").read_text(encoding="utf-8")
            self.assertIn("stats_refresh", stats_src)
            self.assertIn('filters.regex(r"^stats_refresh$")', stats_src)
            self.assertIn('callback_data="CLOSE"', stats_src)

            spd_src = (root / tree / "system/speedtest.py").read_text(encoding="utf-8")
            self.assertIn('callback_data="CLOSE"', spd_src)
            self.assertIn('float(result.get("download", 0) or 0)', spd_src)

        # 4. Verify zero unhandled static callback_data strings across modules/ and mplugin/
        dedicated = ("sec_toggle_", "sentinel_", "panel_", "prop_", "rxn_", "stats_", "wlc_")
        for tree in ("nexichat/modules", "nexichat/mplugin"):
            cb_src = (root / tree / "system/callback.py").read_text(encoding="utf-8")
            handled = set(re.findall(r'["\']([A-Za-z0-9_]+)["\']', cb_src))
            emitted = set()
            for pyf in (root / tree).rglob("*.py"):
                for m in re.finditer(r'callback_data\s*=\s*["\']([^"\']+)["\']', pyf.read_text(encoding="utf-8")):
                    emitted.add(m.group(1))
            self.assertGreater(len(emitted), 0, f"Vacuous callback scan in {tree}")
            unhandled = [c for c in sorted(emitted) if c not in handled and not c.startswith(dedicated)]
            self.assertEqual(unhandled, [], f"Unhandled callback_data in {tree}: {unhandled}")

    def test_auto_modes_and_inline_callbacks_runtime_execution(self):
        """Execute welcome, reaction, security, stats & chatbot auto-modes and inline callbacks end-to-end."""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from config import OWNER_ID
        from nexichat.database.reactions import (
            get_welcome_mode,
            is_antilink_enabled,
            is_antispam_enabled,
            is_reactions_enabled,
        )
        from nexichat.database.chatbot import is_chatbot_enabled, get_chatbot_mode
        from nexichat.modules.chat import welcome as mod_wlc
        from nexichat.modules.chat import reaction as mod_rxn
        from nexichat.modules.admin import security as mod_sec
        from nexichat.modules.system import stats as mod_stats
        from nexichat.modules.chat import chatbot as mod_cb

        async def _run():
            chat_id = -1009988776655
            owner = SimpleNamespace(id=int(OWNER_ID), first_name="Owner", username="Villanns", mention="Owner")
            chat = SimpleNamespace(id=chat_id, title="Test Group", type="supergroup", username=None)
            bot_me = SimpleNamespace(id=777001, first_name="Anshika", username="AnshikaBot", is_bot=True)
            cli = SimpleNamespace(get_me=AsyncMock(return_value=bot_me))

            def _mk_msg(cmd_list):
                m = SimpleNamespace(
                    chat=chat,
                    from_user=owner,
                    command=cmd_list,
                    id=101,
                    reply_to_message=None,
                    reply_text=AsyncMock(),
                    edit_text=AsyncMock(),
                )
                return m

            def _mk_query(data_str):
                msg = _mk_msg(["panel"])
                return SimpleNamespace(
                    data=data_str,
                    from_user=owner,
                    message=msg,
                    answer=AsyncMock(),
                )

            # 1. Welcome Auto Mode + Inline Callback
            await mod_wlc.welcome_toggle_cmd(cli, _mk_msg(["welcome", "auto"]))
            self.assertEqual(await get_welcome_mode(chat_id), "auto")
            q_wlc = _mk_query("wlc_off")
            await mod_wlc.welcome_panel_callback(cli, q_wlc)
            self.assertEqual(await get_welcome_mode(chat_id), "off")
            q_wlc2 = _mk_query("wlc_auto")
            await mod_wlc.welcome_panel_callback(cli, q_wlc2)
            self.assertEqual(await get_welcome_mode(chat_id), "auto")

            # 2. Reactions Auto Mode + Inline Callback
            q_rxn_off = _mk_query("rxn_off")
            await mod_rxn.reaction_panel_callback(cli, q_rxn_off)
            self.assertFalse(await is_reactions_enabled(chat_id))
            q_rxn_auto = _mk_query("rxn_auto")
            await mod_rxn.reaction_panel_callback(cli, q_rxn_auto)
            self.assertTrue(await is_reactions_enabled(chat_id))

            # 3. Security Auto Shield + Inline Callback
            q_sec_auto = _mk_query("sec_toggle_auto")
            await mod_sec.security_callback_handler(cli, q_sec_auto)
            self.assertTrue(await is_antispam_enabled(chat_id))
            self.assertTrue(await is_antilink_enabled(chat_id))

            # 4. Stats Refresh Callback
            q_stats = _mk_query("stats_refresh")
            await mod_stats.stats_refresh_cb(cli, q_stats)
            q_stats.answer.assert_awaited()


            # 6. Welcome Auto Mode silently skips bulk/raid joins (>3 members)
            raid_members = [SimpleNamespace(id=5000 + i, first_name=f"User{i}", mention=f"User{i}") for i in range(5)]
            raid_msg = SimpleNamespace(
                chat=chat,
                new_chat_members=raid_members,
                reply_text=AsyncMock(),
                reply_photo=AsyncMock(),
            )
            await mod_wlc.new_member_welcome(cli, raid_msg)
            raid_msg.reply_text.assert_not_awaited()
            raid_msg.reply_photo.assert_not_awaited()

            # 5. Chatbot Auto Mode
            await mod_cb.chatbot_toggle_cmd(cli, _mk_msg(["chatbot", "auto"]))
            self.assertTrue(await is_chatbot_enabled(chat_id))
            self.assertEqual(await get_chatbot_mode(), "auto")

        asyncio.run(_run())

if __name__ == "__main__":
    unittest.main()


class TestDeepChatHistoryAndDatabaseUpgrades(unittest.IsolatedAsyncioTestCase):
    def test_cold_store_new_indexes_and_deep_history_brief(self):
        import time
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        now = time.time()
        uid = 99887766
        cs.append_cold_timeline_turn("dm", user_id=uid, role="user", sender_name="Rahul", text="mera naam Rahul hai aur main Kota se hu college me padhta hu", ts=now - 86400 * 5)
        cs.append_cold_timeline_turn("dm", user_id=uid, role="anshika", sender_name="Anshika", text="oh nice Rahul Kota toh coaching hub hai", ts=now - 86400 * 5 + 30)
        cs.append_cold_timeline_turn("dm", user_id=uid, role="user", sender_name="Rahul", text="mera exam agle hafte hai thoda tension ho raha hai", ts=now - 86400 * 2)
        cs.append_cold_timeline_turn("dm", user_id=uid, role="user", sender_name="Rahul", text="kal tumne kya khaya tha?", ts=now - 60)

        conn = cs._connect()
        idx_names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
        self.assertIn("idx_cold_tl_dedup", idx_names)
        self.assertIn("idx_cold_digests_updated", idx_names)
        self.assertIn("idx_quarantine_updated", idx_names)
        self.assertTrue(cs.checkpoint_and_verify_cold_store())

        brief = cs.get_deep_chat_history_brief(user_id=uid, include_dm=True)
        self.assertGreaterEqual(brief.get("total_turns_analyzed", 0), 4)
        self.assertTrue(any("Kota" in f or "exam" in f for f in brief.get("extracted_facts", [])))
        self.assertTrue(any("?" in q for q in brief.get("unanswered_questions", [])))

    async def test_dm_history_hydrates_old_turns_even_when_ram_cache_partial(self):
        import time
        from nexichat.database import chatbot as cb
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        uid = 55443322
        now = time.time()
        for i in range(10):
            cs.append_cold_timeline_turn(
                "dm",
                user_id=uid,
                role="user" if i % 2 == 0 else "anshika",
                sender_name="Aman" if i % 2 == 0 else "Anshika",
                text=f"old message number {i} about python project",
                ts=now - 3600 + i * 20,
            )

        ckey = cb._scoped_key(uid, None)
        cb._dm_history_cache[ckey] = [{"role": "user", "text": "brand new turn after reboot", "time": now}]
        cb._dm_history_hydrated.pop(ckey, None)

        merged = await cb.get_dm_history(uid, limit=25)
        texts = [m.get("text") for m in merged]
        self.assertIn("old message number 0 about python project", texts)
        self.assertIn("brand new turn after reboot", texts)
        self.assertGreaterEqual(len(merged), 11)

    def test_dynamic_history_window_scales_with_quota_policy(self):
        from unittest.mock import patch
        from nexichat.modules.helpers import ai

        with patch("nexichat.healing.api_shield.get_quota_routing_policy", return_value={"mode": "quality_first"}):
            self.assertEqual(ai._get_dynamic_history_window(), (44, 320))
        with patch("nexichat.healing.api_shield.get_quota_routing_policy", return_value={"mode": "last_20_conservation"}):
            self.assertEqual(ai._get_dynamic_history_window(), (18, 220))


class TestAsyncHttpxAndTextOnlyMode(unittest.IsolatedAsyncioTestCase):
    async def test_async_httpx_client_pool_and_close(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.modules.helpers import ai

        cli, sem = ai._get_async_http_client_and_sem()
        self.assertIsNotNone(sem)
        fake_resp = MagicMock(status_code=200, text="ok")
        if cli is None:
            # Optional httpx missing locally: verify thread-executor fallback works cleanly
            with patch.object(ai, "_exec_post_guarded", return_value=fake_resp) as m_post:
                res = await ai._async_post_guarded("https://example.test/v1", {"a": 1}, {}, 3.0)
                self.assertEqual(res.status_code, 200)
                m_post.assert_called_once()
            await ai.close_async_http_clients()
            return

        self.assertFalse(cli.is_closed)
        orig_post = cli.post
        try:
            cli.post = AsyncMock(return_value=fake_resp)
            res = await ai._async_post_guarded("https://example.test/v1", {"a": 1}, {}, 3.0)
            self.assertEqual(res.status_code, 200)
            cli.post.assert_awaited_once()
        finally:
            cli.post = orig_post
            await ai.close_async_http_clients()
        self.assertTrue(cli.is_closed)

    async def test_strict_text_only_disables_voice_notes_and_webapp_tts(self):
        from unittest.mock import MagicMock
        from nexichat.modules.helpers import ai
        from nexichat.web import keepalive as ka, webapp_html as wh

        sent = await ai.maybe_send_explicit_voice_reply(
            MagicMock(), MagicMock(), "voice note bhejo", "hii kaise ho", force=True
        )
        self.assertFalse(sent)
        self.assertFalse(ka.WEBAPP_TTS_ENABLED)
        aud, err, code = ka._build_webapp_tts_payload("hello", "", "tok", req_obj=MagicMock(headers={}))
        self.assertEqual(code, 410)
        self.assertIsNone(aud)
        self.assertEqual(err["error"], "tts_disabled_text_only")
        self.assertNotIn("fetch('/api/tts'", wh.WEBAPP_HTML)


class TestSelfLearningAnd12PillarHeal(unittest.IsolatedAsyncioTestCase):
    def test_implicit_feedback_and_style_calibration(self):
        from nexichat.ai import self_learning as sl
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        uid = 77112233
        cs.upsert_cold_reply("chai piyogi", "chai piyogi", "haan abhi banayi hai", source="self_learned_ai", priority=2, score=1)
        sl.record_served_exchange(uid, "chai piyogi", "haan abhi banayi hai")

        pos = sl.evaluate_user_reaction_feedback(uid, "haha sahi bola mast hai")
        self.assertEqual(pos["signal"], "positive")
        self.assertEqual(pos["delta"], 2)

        neg_len = sl.evaluate_user_reaction_feedback(uid, "itna lamba mat likho short me bolo")
        self.assertEqual(neg_len["signal"], "negative_length")
        hint = sl.get_self_improvement_hints(uid)
        self.assertIn("short replies", hint.lower())

    def test_auto_learn_blocks_personal_data_and_learns_clean_replies(self):
        from nexichat.ai import self_learning as sl
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        self.assertFalse(sl.learn_from_verified_exchange("mera number 9876543210 hai", "save kar liya"))
        self.assertFalse(sl.learn_from_verified_exchange("hi", "As an AI language model I can help you"))
        self.assertFalse(sl.learn_from_verified_exchange("kaise ho", "hi Rahul main theek hu", user_name="Rahul"))
        self.assertTrue(sl.learn_from_verified_exchange("neend aa rahi hai", "toh so jao na thoda aaram kar lo"))

    def test_pillar_11_and_12_self_heal_purges_bad_replies_and_verifies_sqlite(self):
        from nexichat.healing import watchdog as sh
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        cs.upsert_cold_reply("bad trigger", "bad trigger", "bad reply", source="self_learned_ai", priority=1, score=-4)
        cs.upsert_cold_reply("ai leak", "ai leak", "As an AI language model I cannot do that", source="self_learned_ai", priority=1, score=1)
        cs.upsert_cold_reply("good trigger", "good trigger", "haan bilkul sahi kaha", source="self_learned_ai", priority=2, score=3)

        p11 = sh.heal_sqlite_fts_and_bloat()
        self.assertTrue(p11["sqlite_ok"])
        p12 = sh.heal_unhealthy_reply_cache()
        self.assertGreaterEqual(p12["purged_bad_replies"], 2)


class TestPersistentSelfLearningAndPillar13(unittest.IsolatedAsyncioTestCase):
    def test_user_learning_profile_persists_in_sqlite_across_ram_clear(self):
        from nexichat.ai import self_learning as sl
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        uid = 66554433
        sl._USER_LEARN_PROFILE.pop(uid, None)
        sl.evaluate_user_reaction_feedback(uid, "itna lamba mat likho short me bolo")
        # Simulate full RAM wipe / Koyeb container restart
        sl._USER_LEARN_PROFILE.clear()
        hint_after_reboot = sl.get_self_improvement_hints(uid)
        self.assertIn("short replies", hint_after_reboot.lower())

    def test_quarantine_auto_promotion_and_pillar_13(self):
        from nexichat.healing import watchdog as sh
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        import time
        conn = cs._connect()
        now = time.time()
        conn.execute(
            "INSERT INTO quarantine_replies (word_norm, content, word, source, hits, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("chai piyogi", "haan bilkul garma garam", "chai piyogi", "group", 3, now),
        )
        conn.execute(
            "INSERT INTO quarantine_replies (word_norm, content, word, source, hits, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("leak test", "As an AI language model I help", "leak test", "group", 3, now),
        )
        conn.commit()

        res = sh.heal_database_tables_and_quarantine()
        self.assertGreaterEqual(res["promoted"], 1)
        self.assertGreaterEqual(res["dropped"], 1)
        hit = cs.lookup_cold_reply("chai piyogi", "chai piyogi")
        self.assertIsNotNone(hit)
        self.assertIn("garma garam", hit["content"])
        self.assertIsNone(cs.lookup_cold_reply("leak test", "leak test"))


class TestTelegramCloudDbSelfLearningVaultAndPillar14(unittest.IsolatedAsyncioTestCase):
    async def test_telegram_db_self_learning_vault_roundtrip_and_checksum_verification(self):
        import config as _cfg
        from unittest.mock import patch as _patch
        with _patch.object(_cfg, "OWNER_ID", 1):
            return await self._impl_test_telegram_db_self_learning_vault_roundtrip_and_checksum_verification()

    async def _impl_test_telegram_db_self_learning_vault_roundtrip_and_checksum_verification(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import cold_store as cs, telegram_db as tdb

        cs.clear_cold_store()
        cs.save_user_learning_profile(881122, {
            "pos_count": 5, "neg_count": 0, "prefer_length": "short",
            "preferred_tone": "playful", "last_issue": "", "issue_until": 0.0, "updated_at": 1700000100.0,
        })
        cs.incr_learning_metric("learned_pairs", 7)

        stored_texts = {}

        async def fake_edit_or_send(client, peer, mid, text):
            stored_texts[9001] = text
            return (peer, 9001)

        tdb._MASTER_INDEX_CACHE.clear()
        tdb._TG_SL_LAST_HASH = ""
        with patch.object(tdb, "get_db_chats", return_value=["-1001234567890"]),              patch.object(tdb, "_edit_or_send_db_message", side_effect=fake_edit_or_send),              patch.object(tdb, "flush_master_index_if_dirty", AsyncMock(return_value=("-1001234567890", 1))),              patch.object(tdb, "load_master_index_from_telegram", AsyncMock(return_value=tdb._MASTER_INDEX_CACHE)):
            ref = await tdb.save_self_learning_vault_to_telegram(MagicMock(), force=True)
            self.assertEqual(ref[1], 9001)
            self.assertIn("#SELF_LEARNING_VAULT", stored_texts[9001])
            self.assertIn("sha256=", stored_texts[9001])

            # Wipe SQLite completely (simulating Koyeb redeploy) and restore from Telegram Cloud DB
            cs.clear_cold_store()
            self.assertIsNone(cs.load_user_learning_profile(881122))

            fake_msg = MagicMock(text=stored_texts[9001], from_user=MagicMock(id=1, is_self=True))
            with patch.object(tdb, "fetch_telegram_messages_by_ids", AsyncMock(return_value=[fake_msg])):
                res = await tdb.restore_self_learning_vault_from_telegram(MagicMock())
            self.assertTrue(res["restored"])
            self.assertEqual(res["users"], 1)
            prof = cs.load_user_learning_profile(881122)
            self.assertEqual(prof["prefer_length"], "short")
            self.assertEqual(prof["preferred_tone"], "playful")

            # Verify tampered SHA-256 payload is rejected cleanly
            tampered_msg = MagicMock(text=stored_texts[9001].replace("sha256=", "sha256=deadbeef0000"), from_user=MagicMock(id=1, is_self=True))
            with patch.object(tdb, "fetch_telegram_messages_by_ids", AsyncMock(return_value=[tampered_msg])):
                bad_res = await tdb.restore_self_learning_vault_from_telegram(MagicMock())
            self.assertFalse(bad_res["restored"])
            self.assertTrue(bad_res.get("corrupt"))

    async def test_pillar_14_telegram_db_health_and_heal(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.healing import watchdog as sh
        from nexichat.database import telegram_db as tdb

        with patch.object(tdb, "flush_master_index_if_dirty", AsyncMock(return_value=("-1001", 10))),              patch.object(tdb, "save_self_learning_vault_to_telegram", AsyncMock(return_value=("-1001", 11))):
            out = await sh.heal_telegram_db_channel(MagicMock())
        self.assertTrue(out["flushed_index"])
        self.assertTrue(out["synced_sl_vault"])
        self.assertIn("floodwait_active", out["health"])


class TestTelegramCloudDbAll6Upgrades(unittest.IsolatedAsyncioTestCase):
    async def test_tg_db_permission_precheck_and_exponential_retry_backoff(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import cold_store as cs, telegram_db as tdb

        async def fake_member(peer, who):
            m = MagicMock()
            if str(peer) == "-100111":
                m.status = "administrator"
                m.privileges = MagicMock(can_post_messages=True, can_manage_chat=True)
            else:
                m.status = "restricted"
                m.privileges = MagicMock(can_post_messages=False, can_manage_chat=False)
            return m

        client = MagicMock()
        client.get_chat_member = AsyncMock(side_effect=fake_member)
        with patch.object(tdb, "get_db_chats", return_value=["-100111", "-100222"]):
            perm = await tdb.check_telegram_db_permissions(client, force=True)
        self.assertEqual(perm["healthy"], ["-100111"])
        self.assertEqual(perm["degraded"], ["-100222"])
        health = tdb.get_telegram_db_health()
        self.assertNotIn("encryption_enabled", health)
        self.assertEqual(health["degraded_db_chats"], ["-100222"])
        self.assertTrue(health["local_fts5_ready"])

        cs.clear_cold_store()
        cs.enqueue_tg_retry("sl_vault_sync", {"force": True})
        batch1 = cs.fetch_tg_retry_batch(limit=5)
        self.assertEqual(len(batch1), 1)
        cs.bump_tg_retry_attempt(batch1[0]["id"], max_attempts=5)
        self.assertEqual(len(cs.fetch_tg_retry_batch(limit=5)), 0)
        self.assertEqual(cs.count_tg_retry_queue(), 1)

    async def test_tg_db_retry_queue_enqueue_and_drain(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import cold_store as cs, telegram_db as tdb

        cs.clear_cold_store()
        cs.enqueue_tg_retry("raw_text", {"text": "queued backup msg"})
        self.assertEqual(cs.count_tg_retry_queue(), 1)

        with patch.object(tdb, "is_telegram_channel_cooling_down", return_value=False),              patch.object(tdb, "send_to_telegram_db", AsyncMock(return_value=True)):
            dr = await tdb.drain_telegram_retry_queue(MagicMock(), max_items=5)
        self.assertEqual(dr["replayed"], 1)
        self.assertEqual(cs.count_tg_retry_queue(), 0)

    async def test_tg_db_doc_mode_mirror_failover_and_orphan_cleanup(self):
        import config as _cfg
        from unittest.mock import patch as _patch
        with _patch.object(_cfg, "OWNER_ID", 1):
            return await self._impl_test_tg_db_doc_mode_mirror_failover_and_orphan_cleanup()

    async def _impl_test_tg_db_doc_mode_mirror_failover_and_orphan_cleanup(self):
        import io
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import cold_store as cs, telegram_db as tdb

        cs.clear_cold_store()
        # Seed enough distinct users so compressed base64 exceeds 3200 chars -> auto doc mode
        for i in range(1, 220):
            cs.save_user_learning_profile(100000 + i, {
                "pos_count": i, "neg_count": 1, "prefer_length": "short" if i % 2 else "medium",
                "preferred_tone": "playful", "last_issue": f"calibration_issue_token_{i}_xyz", "issue_until": 1800000000.0 + i, "updated_at": 1700000000.0 + i,
            })

        uploaded_docs = {}
        deleted_calls = []
        next_mid = [500]

        async def fake_send_doc(peer, document, caption=""):
            next_mid[0] += 1
            mid = next_mid[0]
            uploaded_docs[(str(peer), mid)] = (document.getvalue(), caption)
            return MagicMock(id=mid)

        async def fake_del(client, peer, mids):
            deleted_calls.append((str(peer), list(mids)))

        cli = MagicMock()
        cli.send_document = AsyncMock(side_effect=fake_send_doc)

        async def fake_dl(msg, in_memory=True):
            return io.BytesIO(msg._doc_bytes)

        cli.download_media = AsyncMock(side_effect=fake_dl)

        tdb._MASTER_INDEX_CACHE.clear()
        tdb._MASTER_INDEX_CACHE["sl_vault"] = {"peer": "-1001", "msg_id": 401, "prev_doc_ids": [301]}
        tdb._TG_SL_LAST_HASH = ""

        with patch.object(tdb, "is_telegram_channel_cooling_down", return_value=False),              patch.object(tdb, "get_db_chats", return_value=["-1001", "-1002"]),              patch.object(tdb, "delete_telegram_messages_safe", side_effect=fake_del),              patch.object(tdb, "flush_master_index_if_dirty", AsyncMock(return_value=("-1001", 1))),              patch.object(tdb, "load_master_index_from_telegram", AsyncMock(return_value=tdb._MASTER_INDEX_CACHE)):
            ref = await tdb.save_self_learning_vault_to_telegram(cli, force=True)
            self.assertIsNotNone(ref)
            self.assertEqual(tdb._MASTER_INDEX_CACHE["sl_vault"]["mode"], "doc")
            self.assertIn("mirror", tdb._MASTER_INDEX_CACHE["sl_vault"])
            # Old orphan doc 301 should be deleted while keeping 401 as latest-1 backup
            self.assertTrue(any(301 in mids for _, mids in deleted_calls))

            # Test secondary mirror failover when primary fetch returns empty
            cs.clear_cold_store()
            m_peer = tdb._MASTER_INDEX_CACHE["sl_vault"]["mirror"]["peer"]
            m_mid = tdb._MASTER_INDEX_CACHE["sl_vault"]["mirror"]["msg_id"]
            doc_bytes, doc_cap = uploaded_docs[(str(m_peer), m_mid)]
            mirror_msg = MagicMock(text=None, caption=doc_cap, document=MagicMock(), _doc_bytes=doc_bytes, from_user=MagicMock(id=1, is_self=True))

            async def fake_fetch(peer, mids, client=None):
                if str(peer) == str(m_peer):
                    return [mirror_msg]
                return []

            with patch.object(tdb, "fetch_telegram_messages_by_ids", side_effect=fake_fetch):
                res = await tdb.restore_self_learning_vault_from_telegram(cli)
            self.assertTrue(res["restored"])
            self.assertTrue(res.get("failover_used"))
            self.assertGreaterEqual(res["users"], 200)

    async def test_tg_retry_queue_dedup_and_dm_chat_upload_replay(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import cold_store as cs, telegram_db as tdb

        cs.clear_cold_store()
        # Singleton dedup: repeated sl_vault_sync enqueues must coalesce to 1 row
        cs.enqueue_tg_retry("sl_vault_sync", {"force": False})
        cs.enqueue_tg_retry("sl_vault_sync", {"force": True})
        self.assertEqual(cs.count_tg_retry_queue(), 1)

        # Enqueue a persistent dm_chat_upload (as happens on FloodWait) and replay via drain
        cs.enqueue_tg_retry(
            "dm_chat_upload",
            {"user_id": 778899, "user_name": "Aman", "turns": [{"role": "user", "text": "hello"}]},
        )
        self.assertEqual(cs.count_tg_retry_queue(), 2)

        tdb._DM_UPLOAD_BUFFERS[(None, 778899)] = {"turns": [{"role": "user", "text": "hi"}]}
        health = tdb.get_telegram_db_health()
        self.assertGreaterEqual(health["pending_dm_uploads"], 1)
        tdb._DM_UPLOAD_BUFFERS.pop((None, 778899), None)

        with patch.object(tdb, "is_telegram_channel_cooling_down", return_value=False), \
             patch.object(tdb, "save_self_learning_vault_to_telegram", AsyncMock(return_value=("-1001", 55))), \
             patch.object(tdb, "log_dm_chat_to_telegram", AsyncMock(return_value=("-1001", 56))):
            dr = await tdb.drain_telegram_retry_queue(MagicMock(), max_items=10)
        self.assertEqual(dr["replayed"], 2)
        self.assertEqual(dr["failed"], 0)
        self.assertEqual(cs.count_tg_retry_queue(), 0)

    async def test_500_user_doc_mode_mirror_failover_and_orphan_cleanup(self):
        import config as _cfg
        from unittest.mock import patch as _patch
        with _patch.object(_cfg, "OWNER_ID", 1):
            return await self._impl_test_500_user_doc_mode_mirror_failover_and_orphan_cleanup()

    async def _impl_test_500_user_doc_mode_mirror_failover_and_orphan_cleanup(self):
        import io
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import cold_store as cs, telegram_db as tdb

        cs.clear_cold_store()
        for uid in range(1, 501):
            cs.save_user_learning_profile(uid, {
                "pos_count": uid % 5, "neg_count": 0,
                "prefer_length": "short", "preferred_tone": "playful",
                "last_issue": f"u_{uid}", "issue_until": 0.0, "updated_at": 1700000000.0 + uid,
            })

        sent_docs = {}
        deleted_mids = []
        mid_counter = [200]

        async def fake_send_doc(chat_id, document, caption="", **kwargs):
            mid_counter[0] += 1
            mid = mid_counter[0]
            raw = document.getvalue() if hasattr(document, "getvalue") else bytes(document)
            sent_docs[(str(chat_id), mid)] = (raw, caption)
            m = MagicMock()
            m.id = mid
            return m

        async def fake_delete(client, peer, mids):
            deleted_mids.append((str(peer), list(mids)))
            return len(mids)

        client = MagicMock()
        client.send_document = AsyncMock(side_effect=fake_send_doc)

        tdb._MASTER_INDEX_CACHE.clear()
        tdb._MASTER_INDEX_LOC = (None, 0)
        tdb._TG_FLOODWAIT_UNTIL = 0.0
        tdb._TG_SL_LAST_HASH = ""
        with patch.object(tdb, "get_db_chats", return_value=["-100111", "-100222"]), \
             patch.object(tdb, "flush_master_index_if_dirty", AsyncMock(return_value=("-100111", 1))), \
             patch.object(tdb, "load_master_index_from_telegram", AsyncMock(return_value=tdb._MASTER_INDEX_CACHE)), \
             patch.object(tdb, "delete_telegram_messages_safe", side_effect=fake_delete):
            await tdb.save_self_learning_vault_to_telegram(client, force=True)
            cs.incr_learning_metric("learned_pairs", 1)
            await tdb.save_self_learning_vault_to_telegram(client, force=True)
            cs.incr_learning_metric("learned_pairs", 1)
            await tdb.save_self_learning_vault_to_telegram(client, force=True)

            sl_ref = tdb._MASTER_INDEX_CACHE.get("sl_vault") or {}
            self.assertEqual(sl_ref.get("mode"), "doc")
            self.assertEqual(len(deleted_mids), 2)

            cs.clear_cold_store()
            mirror_peer = sl_ref["mirror"]["peer"]
            mirror_mid = sl_ref["mirror"]["msg_id"]
            raw_doc, cap = sent_docs[(str(mirror_peer), mirror_mid)]

            async def fake_fetch(peer, mids, client=None):
                if str(peer) == "-100111":
                    return []
                m = MagicMock(from_user=MagicMock(id=1, is_self=True))
                m.text = None
                m.caption = cap
                m.document = MagicMock()
                return [m]

            client.download_media = AsyncMock(return_value=io.BytesIO(raw_doc))
            with patch.object(tdb, "fetch_telegram_messages_by_ids", side_effect=fake_fetch):
                res = await tdb.restore_self_learning_vault_from_telegram(client)
            self.assertTrue(res["restored"])
            self.assertTrue(res.get("failover_used"))
            self.assertEqual(res["users"], 500)


class TestUserbotUpgradesAndOwnerContinuity(unittest.IsolatedAsyncioTestCase):
    def test_userbot_safety_shield_rate_limit_and_autopause(self):
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        shield = UserbotSafetyShield(max_per_min=3, max_per_hour=20, max_stranger_per_hour=5)
        t0 = 1700000000.0
        for i in range(3):
            ok, reason = shield.allow_reply("ub_1", now=t0 + i)
            self.assertTrue(ok, reason)
        ok4, reason4 = shield.allow_reply("ub_1", now=t0 + 4)
        self.assertFalse(ok4)
        self.assertEqual(reason4, "minute_rate_limit")

        # VIP gets relaxed minute cap
        ok_vip, _ = shield.allow_reply("ub_1", is_vip=True, now=t0 + 5)
        self.assertTrue(ok_vip)

        # PeerFlood / Instagram challenge triggers auto-pause
        ev = shield.record_safety_event("ub_2", "Telegram says: [400 PEER_FLOOD]", now=t0)
        self.assertTrue(ev["paused"])
        self.assertGreaterEqual(ev["duration_s"], 1800)
        ok_p, reason_p = shield.allow_reply("ub_2", now=t0 + 10)
        self.assertFalse(ok_p)
        self.assertIn("paused:", reason_p)
        self.assertTrue(shield.resume_clone("ub_2"))

    def test_persistent_userbot_ignore_vip_acl_and_afk_notes(self):
        from nexichat.healing.userbot_shield import UserbotSafetyShield
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        self.assertTrue(cs.set_userbot_acl(99001, 112233, "ignore"))
        self.assertTrue(cs.set_userbot_acl(99001, 445566, "vip"))
        self.assertTrue(cs.has_userbot_acl(99001, 112233, "ignore"))
        self.assertFalse(cs.has_userbot_acl(99001, 445566, "ignore"))
        self.assertTrue(cs.has_userbot_acl(99001, 445566, "vip"))
        self.assertEqual(cs.list_userbot_acl(99001, "ignore"), [112233])
        self.assertEqual(cs.list_userbot_acl(99001, "vip"), [445566])
        self.assertTrue(cs.remove_userbot_acl(99001, 112233, "ignore"))
        self.assertFalse(cs.has_userbot_acl(99001, 112233, "ignore"))

        shield = UserbotSafetyShield()
        shield.record_afk_note(99001, 445566, "Rohan", "bhai shaam ko call karna")
        notes = shield.pop_afk_summary(99001)
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["sender_name"], "Rohan")
        self.assertEqual(shield.pop_afk_summary(99001), [])

    def test_owner_manual_reply_continuity_dedup_and_non_muting(self):
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        shield = UserbotSafetyShield()
        # Bot-sent message is recognized and skipped by manual capture
        shield.mark_bot_sent("ub_1", 555, "haan bilkul kar lenge")
        self.assertTrue(shield.was_bot_sent("ub_1", 555, "haan bilkul kar lenge"))
        # Owner's own manual reply is NOT marked as bot-sent -> captured for AI continuity!
        self.assertFalse(shield.was_bot_sent("ub_1", 555, "kal 5 baje milte hain market me"))
        # Userbot is NEVER muted/paused when owner chats manually
        paused, _, _ = shield.is_paused("ub_1")
        self.assertFalse(paused)

    def test_24x7_indian_girl_emotions_ist_vibe_and_typing_never_reduced(self):
        from nexichat.ai.persona_analyzer import analyze_chat_turn, get_ist_vibe_hint
        from nexichat.healing.userbot_shield import enhance_typing_delay

        # 24/7 IST vibe works at all hours including late night without ever pausing
        late_night = get_ist_vibe_hint(now_ts=1700000000.0)
        self.assertIn(late_night["slot"], ("morning", "afternoon", "evening", "late_night"))
        self.assertTrue(len(late_night["vibe"]) > 10)

        # Rich emotions: excited & emotional_deep
        res_exc = analyze_chat_turn(7001, "yay mera exam pass ho gaya good news!")
        self.assertEqual(res_exc["mood"], "excited")
        self.assertIn("Mood=excited", res_exc["emotion_directive"])

        res_deep = analyze_chat_turn(7002, "sach bolu to miss you bahut yaad aa rahi hai")
        self.assertEqual(res_deep["mood"], "emotional_deep")
        self.assertIn("Mood=emotional_deep", res_deep["emotion_directive"])

        # enhance_typing_delay NEVER reduces existing typing/seen delay
        for base in (0.5, 1.5, 3.0, 5.0):
            enhanced = enhance_typing_delay(base, "haan yaar aaj bahut mast din tha, tum batao kaisa chal raha sab kuch")
            self.assertGreaterEqual(enhanced, base)

    def test_userbot_self_learning_from_owner_manual_reply(self):
        from nexichat.ai.self_learning import learn_from_owner_manual_reply
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        ok = learn_from_owner_manual_reply("aaj kya plan hai shaam ka", "bas chai piyungi aur thoda music sunungi")
        self.assertTrue(ok)
        hit = cs.lookup_cold_reply("aaj kya plan hai shaam ka", "aaj kya plan hai shaam ka")
        self.assertIsNotNone(hit)
        self.assertIn("music", hit["content"])

        # Private/personal info in owner manual reply must NOT be stored globally
        blocked = learn_from_owner_manual_reply("tera number de", "mera number 9876543210 hai")
        self.assertFalse(blocked)

    async def test_pillar_15_userbot_fleet_self_heal_auto_resumes_expired_shield(self):
        from nexichat.healing.watchdog import SelfHealWatchdog, heal_userbots_fleet
        from nexichat.healing.userbot_shield import userbot_shield

        # Force an expired pause entry and verify Pillar 15 auto-heals & resumes it
        userbot_shield._paused_until["ub_expired_99"] = (1.0, "old PeerFlood")
        res = heal_userbots_fleet()
        self.assertGreaterEqual(res["resumed_shields"], 1)
        paused, _, _ = userbot_shield.is_paused("ub_expired_99")
        self.assertFalse(paused)

        wd = SelfHealWatchdog(interval_s=60.0)
        cycle = await wd.run_once()
        self.assertIn("userbot_heal", cycle)
        self.assertIn("active_userbots", cycle["userbot_heal"])

    def test_contact_relationship_evolution_and_topic_learning(self):
        from nexichat.ai.self_learning import get_self_improvement_hints, evaluate_user_reaction_feedback
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        for msg in (
            "aaj mast music sun raha hu spotify pe",
            "college ka exam khatam hua",
            "chai piyogi shaam ko?",
            "haha tum bahut funny ho",
        ):
            res = evaluate_user_reaction_feedback(812345, msg)
        cm = res["contact_memory"]
        self.assertEqual(cm["stage"], "friendly")
        self.assertIn("music", cm["topics"])
        self.assertIn("college", cm["topics"])
        hints = get_self_improvement_hints(812345)
        self.assertIn("Bond stage=friendly", hints)
        self.assertIn("Likes=", hints)

    def test_self_critique_auto_trims_for_short_preference_and_blocks_ai_leak(self):
        from nexichat.ai.self_learning import evaluate_user_reaction_feedback, self_critique_and_improve_reply
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        evaluate_user_reaction_feedback(812346, "itna lamba mat likho short me bolo")
        long_reply = (
            "Haan yaar aaj bahut accha din tha! Maine subah chai pi aur phir college gayi thi, "
            "wahan friends ke saath kaafi masti ki aur shaam ko ghar aake gaane sun rahi thi."
        )
        crit = self_critique_and_improve_reply(long_reply, user_id=812346)
        self.assertTrue(crit["ok"])
        self.assertTrue(crit["corrected"])
        self.assertLess(len(crit["reply"].split()), len(long_reply.split()))

        leak = self_critique_and_improve_reply("As an AI language model I cannot feel emotions", user_id=812346)
        self.assertFalse(leak["ok"])
        self.assertTrue(leak["needs_regen"])

    def test_pillar_15_prunes_stale_bot_sent_fingerprints_and_reports_stale_userbots(self):
        from nexichat.healing.watchdog import heal_userbots_fleet
        from nexichat.healing.userbot_shield import userbot_shield

        userbot_shield._bot_sent_fps[("ub_1", "123:old msg")] = 1.0
        res = heal_userbots_fleet()
        self.assertNotIn(("ub_1", "123:old msg"), userbot_shield._bot_sent_fps)
        self.assertIn("stale_userbots", res)

    def test_script_emoji_mirroring_and_life_event_followup_memory(self):
        from nexichat.ai.self_learning import evaluate_user_reaction_feedback, get_self_improvement_hints
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        res = evaluate_user_reaction_feedback(823456, "kal mera interview hai bhai bahut tension ho rahi hai 😭🙏")
        cm = res["contact_memory"]
        self.assertEqual(cm["script_pref"], "hinglish")
        self.assertEqual(cm["emoji_pref"], "expressive")
        self.assertEqual(cm["last_event"], "interview")
        hints = get_self_improvement_hints(823456)
        self.assertIn("Recent life event=interview", hints)
        self.assertIn("expressive emojis", hints)

    def test_contact_memory_survives_telegram_cloud_vault_export_import(self):
        from nexichat.ai.self_learning import evaluate_user_reaction_feedback
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        evaluate_user_reaction_feedback(823457, "aaj cricket match dekh raha hu aur kal mera exam hai")
        exported = cs.export_self_learning_state()
        self.assertEqual(len(exported.get("contacts") or []), 1)

        cs.clear_cold_store()
        self.assertEqual(cs.load_contact_memory(823457)["last_event"], "")
        imp = cs.import_self_learning_state(exported)
        self.assertEqual(imp.get("contacts"), 1)
        restored = cs.load_contact_memory(823457)
        self.assertEqual(restored["last_event"], "exam")
        self.assertIn("cricket", restored["topics"])

    def test_userbot_error_streak_circuit_breaker_and_auto_recovery(self):
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        sh = UserbotSafetyShield()
        t0 = 1700000000.0
        self.assertFalse(sh.record_reply_outcome("ub_cb", ok=False, now=t0)["degraded"])
        self.assertFalse(sh.record_reply_outcome("ub_cb", ok=False, now=t0 + 1)["degraded"])
        self.assertTrue(sh.record_reply_outcome("ub_cb", ok=False, now=t0 + 2)["degraded"])
        self.assertTrue(sh.is_degraded("ub_cb", now=t0 + 10))
        self.assertFalse(sh.is_degraded("ub_cb", now=t0 + 400))
        sh.record_reply_outcome("ub_cb", ok=True, now=t0 + 401)
        self.assertFalse(sh.is_degraded("ub_cb", now=t0 + 402))

    def test_english_and_hindi_devanagari_script_detection(self):
        from nexichat.ai.self_learning import detect_script_and_emoji_pref

        self.assertEqual(detect_script_and_emoji_pref("Hello how was your weekend today"), ("english", "none"))
        self.assertEqual(detect_script_and_emoji_pref("नमस्ते आज मौसम बहुत अच्छा है"), ("hindi", "none"))

    def test_telegram_db_adaptive_sync_interval_tuner(self):
        from nexichat.database import telegram_db as tdb

        tdb._TG_SL_MIN_SYNC_INTERVAL = 180.0
        tdb._TG_DB_CLEAN_CYCLES = 0
        # FloodWait relaxes interval to prevent repeated rate limits
        iv1 = tdb.tune_telegram_sync_interval(hit_floodwait=True)
        self.assertGreater(iv1, 180.0)
        # 3 clean cycles tighten interval back down smoothly
        for _ in range(3):
            iv2 = tdb.tune_telegram_sync_interval(hit_floodwait=False)
        self.assertLess(iv2, iv1)
        self.assertIn("adaptive_sync_interval_s", tdb.get_telegram_db_health())

    async def test_telegram_db_dead_link_pointer_scrubber(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import telegram_db as tdb

        tdb._MASTER_INDEX_CACHE.clear()
        tdb._MASTER_INDEX_CACHE["users"] = {"1001": {"msg_ids": [10, 20, 30]}}
        tdb._MASTER_INDEX_LOC = ("-100111", 1)

        dead_10 = MagicMock(id=10, empty=True)
        alive_msg = MagicMock(id=20, empty=False)
        dead_30 = MagicMock(id=30, empty=True)
        with patch.object(tdb, "is_telegram_channel_cooling_down", return_value=False), \
             patch.object(tdb, "fetch_telegram_messages_by_ids", AsyncMock(return_value=[dead_10, alive_msg, dead_30])):
            removed = await tdb.scrub_dead_master_index_pointers(MagicMock(), max_check=8)
        self.assertEqual(removed, 2)
        self.assertEqual(tdb._MASTER_INDEX_CACHE["users"]["1001"]["msg_ids"], [20])

    def test_top_self_learned_replies_survive_cloud_vault_export_import(self):
        from nexichat.ai.self_learning import learn_from_owner_manual_reply
        from nexichat.database import cold_store as cs

        cs.clear_cold_store()
        self.assertTrue(learn_from_owner_manual_reply("aaj dinner me kya khaya", "aaj dal chawal aur papad khaya"))
        exported = cs.export_self_learning_state()
        self.assertGreaterEqual(len(exported.get("top_replies") or []), 1)

        cs.clear_cold_store()
        self.assertIsNone(cs.lookup_cold_reply("aaj dinner me kya khaya", "aaj dinner me kya khaya"))
        imp = cs.import_self_learning_state(exported)
        self.assertGreaterEqual(imp.get("top_replies", 0), 1)
        hit = cs.lookup_cold_reply("aaj dinner me kya khaya", "aaj dinner me kya khaya")
        self.assertIsNotNone(hit)
        self.assertIn("dal chawal", hit["content"])

    async def test_mirror_failover_auto_repairs_primary_channel(self):
        import config as _cfg
        from unittest.mock import patch as _patch
        with _patch.object(_cfg, "OWNER_ID", 1):
            return await self._impl_test_mirror_failover_auto_repairs_primary_channel()

    async def _impl_test_mirror_failover_auto_repairs_primary_channel(self):
        import base64, gzip, hashlib, json
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import cold_store as cs, telegram_db as tdb

        cs.clear_cold_store()
        payload = {"v": 1, "users": [{"u": 9191, "p": 3, "n": 0, "l": "short", "t": "playful", "i": "", "iu": 0.0, "ts": 1700000000.0}], "metrics": {}}
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        sha12 = hashlib.sha256(raw).hexdigest()[:12]
        b64 = base64.b64encode(gzip.compress(raw)).decode("ascii")
        mirror_text = f"✦ **#DATABASE #SELF_LEARNING_VAULT** ✦\n🧠 `users=1` | `mode=text` | `sha256={sha12}`\n```b64\n{b64}\n```"

        tdb._MASTER_INDEX_CACHE.clear()
        tdb._MASTER_INDEX_CACHE["sl_vault"] = {
            "peer": "-100111", "msg_id": 500, "sha256": sha12, "mode": "text",
            "mirror": {"peer": "-100222", "msg_id": 600},
        }

        async def fake_fetch(peer, mids, client=None):
            if str(peer) == "-100111":
                return []  # primary missing!
            return [MagicMock(text=mirror_text, document=None, from_user=MagicMock(id=1, is_self=True))]

        repair_mock = AsyncMock(return_value=("-100111", 501))
        with patch.object(tdb, "load_master_index_from_telegram", AsyncMock(return_value=tdb._MASTER_INDEX_CACHE)), \
             patch.object(tdb, "fetch_telegram_messages_by_ids", side_effect=fake_fetch), \
             patch.object(tdb, "save_self_learning_vault_to_telegram", repair_mock):
            res = await tdb.restore_self_learning_vault_from_telegram(MagicMock())
        self.assertTrue(res["restored"])
        self.assertTrue(res.get("failover_used"))
        self.assertTrue(res.get("primary_repaired"))
        repair_mock.assert_awaited_once()


class TestCloneFleetSelfHealAndLearning(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from nexichat.healing.clone_brain import clone_brain
        clone_brain.reset()

    async def test_clone_zombie_probe_auto_restarts_hung_clone(self):
        from nexichat.healing.clone_brain import clone_brain

        class HungClone:
            is_connected = True
            def __init__(self):
                self.stops = 0
                self.starts = 0
            async def get_me(self):
                await asyncio.sleep(2.0)
            async def stop(self):
                self.stops += 1
            async def start(self):
                self.starts += 1

        z = HungClone()
        clones = {9001: z}
        # Strike 1: warning only
        r1 = await clone_brain.probe_and_heal_clones(clones, kind="bot", ping_timeout_s=0.05, force_probe=True)
        self.assertEqual(r1["zombies_healed"], [])
        self.assertEqual(z.starts, 0)
        # Strike 2: confirmed zombie -> auto stop & start
        r2 = await clone_brain.probe_and_heal_clones(clones, kind="bot", ping_timeout_s=0.05, force_probe=True)
        self.assertEqual(r2["zombies_healed"], [9001])
        self.assertEqual(z.stops, 1)
        self.assertEqual(z.starts, 1)

    async def test_clone_exponential_backoff_prevents_flood_hammering(self):
        from nexichat.healing.clone_brain import clone_brain

        class FlappingClone:
            is_connected = False
            def __init__(self):
                self.attempts = 0
                self.should_succeed = False
            async def start(self):
                self.attempts += 1
                if not self.should_succeed:
                    raise RuntimeError("transient network drop")
                self.is_connected = True

        fc = FlappingClone()
        clones = {9002: fc}
        # First disconnect attempt fails -> sets 30s backoff
        r1 = await clone_brain.probe_and_heal_clones(clones, kind="id", retry_delay_s=0.0, now_ts=1000.0)
        self.assertEqual(fc.attempts, 1)
        self.assertEqual(r1["reconnected"], [])
        # Immediate retry 5s later is skipped due to exponential backoff
        r2 = await clone_brain.probe_and_heal_clones(clones, kind="id", retry_delay_s=0.0, now_ts=1005.0)
        self.assertEqual(fc.attempts, 1)
        self.assertEqual(r2["backoff_skipped"], [9002])
        # After backoff window expires (1035s), reconnect succeeds and resets backoff
        fc.should_succeed = True
        r3 = await clone_brain.probe_and_heal_clones(clones, kind="id", retry_delay_s=0.0, now_ts=1035.0)
        self.assertEqual(r3["reconnected"], [9002])
        self.assertEqual(fc.attempts, 2)

    def test_clone_circuit_breaker_isolates_failing_clone_only(self):
        from nexichat.healing.clone_brain import clone_brain

        for i in range(4):
            clone_brain.record_exchange(7001, "bot", ok=False, latency_ms=500.0, now_ts=2000.0 + i)
        in_cd, reason = clone_brain.is_in_cooldown(7001, "bot", now_ts=2010.0)
        self.assertTrue(in_cd)
        self.assertEqual(reason, "error_streak")
        # Healthy sibling clone is completely unaffected
        sib_cd, _ = clone_brain.is_in_cooldown(7002, "bot", now_ts=2010.0)
        self.assertFalse(sib_cd)
        # Auto-recovers once cooldown expires
        still_cd, _ = clone_brain.is_in_cooldown(7001, "bot", now_ts=2500.0)
        self.assertFalse(still_cd)

    def test_clone_adaptive_self_learning_vibe_and_quality_score(self):
        from nexichat.healing.clone_brain import clone_brain

        for _ in range(4):
            clone_brain.record_exchange(8001, "bot", ok=True, latency_ms=420.0, tone="short_crisp", feedback=1)
        hint = clone_brain.get_adaptive_hint(8001, "bot")
        self.assertIn("short_crisp", hint)
        badge = clone_brain.get_clone_quality_badge(8001, "bot")
        self.assertIn("⭐", badge)
        rep = clone_brain.get_fleet_report()
        self.assertEqual(rep["tracked_clones"], 1)
        self.assertEqual(rep["clones"][0]["learned_vibe"], "short_crisp")
        self.assertGreaterEqual(rep["clones"][0]["quality_score"], 90.0)


class TestRepoImportExportIntegrity(unittest.TestCase):
    def test_fixed_lazy_imports_and_exports_exist(self):
        from nexichat.database.cold_store import get_cold_store_stats
        from nexichat.database.chatbot import save_dm_message
        from nexichat.integrations.instagram_bot import get_instagram_userbot

        st = get_cold_store_stats()
        self.assertIn("replies", st)
        self.assertIn("timeline", st)
        self.assertTrue(callable(save_dm_message))
        self.assertTrue(callable(get_instagram_userbot))

    def test_zero_broken_internal_symbol_imports_across_entire_repo(self):
        import ast
        from pathlib import Path
        from collections import defaultdict

        root = Path(__file__).resolve().parent.parent
        py_files = sorted((root / "nexichat").rglob("*.py")) + [root / "config.py"]
        self.assertGreater(len(py_files), 50, "AST import scan must cover nexichat/ files")
        mod_to_path = {}
        for fp in py_files:
            rel = fp.relative_to(root).with_suffix("").as_posix().replace("/", ".")
            if rel.endswith(".__init__"):
                rel = rel[:-9]
            mod_to_path[rel] = fp

        mod_defs = {}
        mod_stars = defaultdict(list)
        for mod, fp in mod_to_path.items():
            tree = ast.parse(fp.read_text(encoding="utf-8", errors="replace"), filename=str(fp))
            names = set()
            for node in tree.body:
                for sub in ([node] if not isinstance(node, (ast.If, ast.Try)) else list(ast.walk(node))):
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        names.add(sub.name)
                    elif isinstance(sub, ast.Assign):
                        for t in sub.targets:
                            if isinstance(t, ast.Name):
                                names.add(t.id)
                                if t.id == "__all__" and isinstance(sub.value, (ast.List, ast.Tuple)):
                                    for elt in sub.value.elts:
                                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                                            names.add(elt.value)
                    elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                        names.add(sub.target.id)
                    elif isinstance(sub, ast.Import):
                        for a in sub.names:
                            names.add(a.asname or a.name.split(".")[0])
                    elif isinstance(sub, ast.ImportFrom):
                        tmod = sub.module or ""
                        if sub.level > 0:
                            parts = mod.split(".")
                            if fp.name != "__init__.py":
                                parts = parts[:-1]
                            base = parts[:len(parts) - (sub.level - 1)]
                            tmod = ".".join(base + ([tmod] if tmod else []))
                        for a in sub.names:
                            if a.name == "*":
                                mod_stars[mod].append(tmod)
                            else:
                                names.add(a.asname or a.name)
            mod_defs[mod] = names

        for _ in range(3):
            for mod, stars in mod_stars.items():
                for sm in stars:
                    if sm in mod_defs:
                        mod_defs[mod] |= mod_defs[sm]

        broken = []
        for mod, fp in sorted(mod_to_path.items()):
            tree = ast.parse(fp.read_text(encoding="utf-8", errors="replace"), filename=str(fp))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    target = node.module
                    if node.level > 0:
                        parts = mod.split(".")
                        if fp.name != "__init__.py":
                            parts = parts[:-1]
                        base = parts[:len(parts) - (node.level - 1)]
                        target = ".".join(base + ([node.module] if node.module else []))
                    if target in mod_defs:
                        for alias in node.names:
                            if alias.name == "*":
                                continue
                            if alias.name not in mod_defs[target] and f"{target}.{alias.name}" not in mod_to_path:
                                broken.append(f"{fp.relative_to(root)}:{node.lineno} from {target} import {alias.name}")
                    elif target.startswith("nexichat") or target == "config":
                        broken.append(f"{fp.relative_to(root)}:{node.lineno} missing module {target}")

        self.assertEqual(broken, [], f"Broken internal imports found: {broken}")


class TestHiddenSignatureAndRuntimeBugFixes(unittest.IsolatedAsyncioTestCase):
    def test_cached_or_live_quota_policy_sync_zero_typeerror(self):
        from nexichat.healing import api_shield

        orig = dict(api_shield._LAST_LIVE_QUOTA_SNAPSHOT)
        try:
            api_shield._LAST_LIVE_QUOTA_SNAPSHOT.clear()
            p_def = api_shield.get_cached_or_live_quota_policy_sync()
            self.assertEqual(p_def["mode"], "quality_first")
            api_shield._LAST_LIVE_QUOTA_SNAPSHOT["combined_left_pct"] = 12.0
            p_low = api_shield.get_cached_or_live_quota_policy_sync()
            self.assertEqual(p_low["mode"], "last_20_conservation")
            p_zero_arg = api_shield.get_quota_routing_policy()
            self.assertEqual(p_zero_arg["mode"], "last_20_conservation")
        finally:
            api_shield._LAST_LIVE_QUOTA_SNAPSHOT.clear()
            api_shield._LAST_LIVE_QUOTA_SNAPSHOT.update(orig)

    async def test_ensure_master_index_healthy_rebuilds_without_typeerror(self):
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import telegram_db as tg_db

        fake_cli = MagicMock()
        with patch.object(tg_db, "is_telegram_channel_cooling_down", return_value=False),              patch.object(tg_db, "load_master_index_from_telegram", AsyncMock(return_value=None)),              patch.object(tg_db, "upsert_master_index", AsyncMock(return_value=("ch", 99))) as mock_up:
            ok = await tg_db.ensure_master_index_healthy(fake_cli)
            self.assertTrue(ok)
            mock_up.assert_awaited_once_with(fake_cli)

    def test_zero_signature_mismatch_bugs_across_entire_repo(self):
        import ast
        from pathlib import Path
        from collections import defaultdict

        root = Path(__file__).resolve().parent.parent
        py_files = sorted((root / "nexichat").rglob("*.py")) + [root / "config.py"]
        self.assertGreater(len(py_files), 50, "AST signature scan must cover nexichat/ files")
        func_sigs = defaultdict(list)
        for fp in py_files:
            tree = ast.parse(fp.read_text(encoding="utf-8", errors="replace"), filename=str(fp))
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    a = node.args
                    pos = [arg.arg for arg in (a.posonlyargs + a.args)]
                    kwonly = [arg.arg for arg in a.kwonlyargs]
                    func_sigs[node.name].append((str(fp.relative_to(root)), set(pos), set(kwonly), a.vararg is not None, a.kwarg is not None, len(pos)))

        unique_sigs = {k: v[0] for k, v in func_sigs.items() if len(v) == 1}
        bad = []
        for fp in py_files:
            tree = ast.parse(fp.read_text(encoding="utf-8", errors="replace"), filename=str(fp))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    fn = node.func.id
                    if fn in unique_sigs:
                        fdef, pos_s, kwo_s, has_va, has_kw, max_pos = unique_sigs[fn]
                        if not has_kw:
                            allowed = pos_s | kwo_s
                            for kw in node.keywords:
                                if kw.arg is not None and kw.arg not in allowed:
                                    bad.append(f"{fp.relative_to(root)}:{node.lineno} {fn}({kw.arg}=) not in {fdef}")
                        if not has_va and not any(isinstance(a, ast.Starred) for a in node.args) and len(node.args) > max_pos:
                            bad.append(f"{fp.relative_to(root)}:{node.lineno} {fn} too many args ({len(node.args)}>{max_pos})")
        self.assertEqual(bad, [], f"Signature mismatches found: {bad}")


    def test_all_cold_store_sql_queries_pass_sqlite_explain(self):
        import ast, re, sqlite3
        from pathlib import Path
        from nexichat.database import cold_store as cs

        cs_path = Path(__file__).resolve().parent.parent / "nexichat" / "database" / "cold_store.py"
        cs_tree = ast.parse(cs_path.read_text(encoding="utf-8"))
        conn = cs._connect()
        try:
            errs = []
            checked_sql = 0
            for node in ast.walk(cs_tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("execute", "executemany"):
                    if not node.args:
                        continue
                    arg0 = node.args[0]
                    sql_str = None
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        sql_str = arg0.value
                    elif isinstance(arg0, ast.JoinedStr):
                        sql_str = "".join(str(v.value) if isinstance(v, ast.Constant) else "1=1" for v in arg0.values)
                        sql_str = re.sub(r"\bIN\s*\(\s*1=1\s*\)", "IN (?)", sql_str, flags=re.I)
                    if sql_str and sql_str.strip().upper().startswith(("SELECT", "INSERT", "UPDATE", "DELETE")):
                        if "fts" in sql_str.lower():
                            continue
                        checked_sql += 1
                        try:
                            conn.execute("EXPLAIN " + sql_str, tuple(["x"] * sql_str.count("?")))
                        except sqlite3.Error as se:
                            errs.append(f"line {node.lineno}: {se}")
            self.assertGreater(checked_sql, 20, "SQL EXPLAIN scan must check >20 queries")
            self.assertEqual(errs, [], f"SQLite EXPLAIN errors: {errs}")
        finally:
            cs._maybe_close(conn)
