"""Unit tests for Self-Healing Watchdog, BoundedDict/LoopLockRegistry, SQLite Auto-Recovery, and Persona Analyzer."""

import asyncio
import os
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, MagicMock

import tests.mock_helper  # noqa: F401

from nexichat.core import cache_utils, persona_analyzer, self_heal, tg_compat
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
        from nexichat.core import api_shield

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
        from nexichat.core import api_shield
        from nexichat.database.chatbot import format_api_usage_dashboard
        from nexichat.modules.sentinel import format_storage_text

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
        self.assertIn("Cerebras Keys", api_txt)
        self.assertIn("Zero-Token Saves", api_txt)
        self.assertIn("Surplus Utilization", api_txt)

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
        from nexichat.core import chat_flow
        now_m = time.monotonic()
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
        from nexichat.core import api_shield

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
        from nexichat.core import api_shield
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
        import pathlib
        src = pathlib.Path("nexichat/database/telegram_db.py").read_text(encoding="utf-8")
        self.assertNotIn("datetime.now()", src)
        self.assertIn(".replace(tzinfo=timezone.utc).timestamp()", src)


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

        with patch("nexichat.core.api_shield.get_quota_routing_policy", return_value={"mode": "quality_first"}):
            self.assertEqual(ai._get_dynamic_history_window(), (44, 320))
        with patch("nexichat.core.api_shield.get_quota_routing_policy", return_value={"mode": "last_20_conservation"}):
            self.assertEqual(ai._get_dynamic_history_window(), (18, 220))


class TestAsyncHttpxAndTextOnlyMode(unittest.IsolatedAsyncioTestCase):
    async def test_async_httpx_client_pool_and_close(self):
        import sys
        import types
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.modules.helpers import ai

        fake_httpx = None
        try:
            import httpx  # noqa: F401
        except ImportError:
            class _FakeLimits:
                def __init__(self, **kw):
                    self.kw = kw

            class _FakeAsyncClient:
                def __init__(self, **kw):
                    self.is_closed = False

                async def post(self, *a, **kw):
                    return MagicMock(status_code=200, text="ok")

                async def aclose(self):
                    self.is_closed = True

            fake_httpx = types.SimpleNamespace(AsyncClient=_FakeAsyncClient, Limits=_FakeLimits)

        ctx = patch.dict(sys.modules, {"httpx": fake_httpx}) if fake_httpx is not None else patch.dict(sys.modules, {})
        with ctx:
            cli, sem = ai._get_async_http_client_and_sem()
            self.assertFalse(cli.is_closed)
            fake_resp = MagicMock(status_code=200, text="ok")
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
        from nexichat.core import keepalive as ka, webapp_html as wh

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
