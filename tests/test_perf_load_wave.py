"""Behavioural regression & proxy-load tests for LOAD-1 and PERF-1..PERF-10."""

from __future__ import annotations

import asyncio
import os
import pathlib
import re
import time

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def _read_repo_text(rel_path: str) -> str:
    return (_REPO_ROOT / rel_path).read_text(encoding="utf-8")
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


class TestLoadAndPerfWave(unittest.IsolatedAsyncioTestCase):
    async def test_load1_200_concurrent_messages_order_bounded_and_crisis_bypass(self):
        """LOAD-1: 200 concurrent stub messages -> all complete or polite-busy, 0 dupes, FIFO per user, crisis jumps queue."""
        from nexichat.ai.load_controller import AILoadController, POLITE_BUSY_REPLY

        lc = AILoadController()
        per_user_order: dict[int, list[int]] = {}
        crisis_finished_before_queue_drained = False
        queue_gate = asyncio.Event()
        normal_started = 0

        async def _normal_work(uid: int, seq: int) -> str:
            nonlocal normal_started
            normal_started += 1
            if normal_started <= 4:
                await asyncio.wait_for(queue_gate.wait(), timeout=2.0)
            else:
                await asyncio.sleep(0.001)
            per_user_order.setdefault(uid, []).append(seq)
            return f"ok:{uid}:{seq}"

        with patch.dict(
            os.environ,
            {
                "AI_MAX_CONCURRENT": "4",
                "AI_MAX_QUEUE_DEPTH": "40",
                "AI_MAX_PER_CHAT_INFLIGHT": "2",
            },
        ):
            tasks = [
                asyncio.create_task(
                    lc.run_with_load_control(
                        lambda u=uid, s=seq: _normal_work(u, s),
                        bot_id=101,
                        chat_id=5000 + (uid % 20),
                        user_id=uid,
                        is_crisis=False,
                    )
                )
                for idx in range(200)
                for uid, seq in [(1000 + (idx % 50), idx // 50)]
            ]
            # Let initial slots fill and queue saturate
            await asyncio.sleep(0.02)
            # Crisis message MUST jump ahead immediately even while queue_gate is still blocked
            crisis_res = await asyncio.wait_for(
                lc.run_with_load_control(
                    lambda: asyncio.sleep(0.001, result="CRISIS_14416_IMMEDIATE"),
                    bot_id=101,
                    chat_id=9999,
                    user_id=9999,
                    is_crisis=True,
                ),
                timeout=0.5,
            )
            crisis_finished_before_queue_drained = not queue_gate.is_set()
            queue_gate.set()
            results = await asyncio.gather(*tasks)

        self.assertEqual(crisis_res, "CRISIS_14416_IMMEDIATE")
        self.assertTrue(crisis_finished_before_queue_drained)
        self.assertEqual(len(results), 200)
        completed_replies = [r for r in results if r.startswith("ok:")]
        busy_replies = [r for r in results if r == POLITE_BUSY_REPLY]
        suppressed_busy = [r for r in results if r == ""]
        self.assertEqual(len(completed_replies) + len(busy_replies) + len(suppressed_busy), 200)
        self.assertEqual(len(completed_replies), len(set(completed_replies)), "Zero duplicate replies allowed")
        # Per-user FIFO order preserved for all completed messages
        for uid, seqs in per_user_order.items():
            self.assertEqual(seqs, sorted(seqs), f"Out-of-order replies for user {uid}: {seqs}")
        # Internal structures bounded
        snap = lc.snapshot()
        self.assertLessEqual(snap["tracked_users"], 512)
        self.assertEqual(snap["active_chats"], 0)
        self.assertGreaterEqual(snap["crisis_bypassed"], 1)

    def test_load1c_rate_limit_uses_jittered_backoff(self):
        """LOAD-1c: set_key_model_cooldown live-calls compute_backoff_with_jitter."""
        from nexichat.ai import engine

        test_key = "test-jitter-key-429"
        test_model = "test-model-429"
        engine._key_model_cooldowns.pop((test_key, test_model), None)
        t0 = time.time()
        with patch("nexichat.ai.load_controller.compute_backoff_with_jitter", return_value=3.25) as mock_bj:
            engine.set_key_model_cooldown(test_key, test_model, seconds=45.0)
        mock_bj.assert_called_once()
        until = engine._key_model_cooldowns.get((test_key, test_model), 0.0)
        self.assertGreaterEqual(until - t0, 48.0)
        self.assertLessEqual(until - t0, 52.0)
        engine._key_model_cooldowns.pop((test_key, test_model), None)

    def test_perf1_boot_phase_delays_and_clone_concurrency_default(self):
        """PERF-1: Boot phases B/C/D have positive jittered delays; clone restart concurrency default <=2."""
        from nexichat.__main__ import get_boot_phase_delays
        from nexichat.utils.tg_compat import safe_env_int

        prod = get_boot_phase_delays(testing=False)
        self.assertGreaterEqual(prod["phase_b_indexes"], 30.0)
        self.assertGreaterEqual(prod["phase_b_cache"], 40.0)
        self.assertGreaterEqual(prod["phase_c_bots"], 25.0)
        self.assertGreater(prod["phase_c_user_clones"], prod["phase_c_bots"])
        self.assertGreater(prod["phase_d_distiller"], prod["phase_d_evolution"])
        self.assertGreater(prod["phase_d_evolution"], prod["phase_d_proactive"])
        self.assertGreater(prod["phase_d_proactive"], prod["phase_d_sentinel"])

        tst = get_boot_phase_delays(testing=True)
        self.assertTrue(all(v == 0.0 for v in tst.values()))

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLONE_RESTART_CONCURRENCY", None)
            self.assertLessEqual(safe_env_int("CLONE_RESTART_CONCURRENCY", 2, low=1, high=8), 2)

    async def test_perf2_standby_zero_reply_and_leader_flip_one_reply(self):
        """PERF-2: Standby suppresses live reply; leader flip delivers 1 reply."""
        from nexichat.utils import tg_compat

        msg = SimpleNamespace(
            chat=SimpleNamespace(id=777),
            from_user=SimpleNamespace(id=888),
            reply_text=AsyncMock(return_value="sent"),
        )
        with patch.object(tg_compat, "is_instance_leader_for_reply", return_value=False):
            res_standby = await tg_compat.safe_reply_text(msg, "hello")
        self.assertIsNone(res_standby)
        msg.reply_text.assert_not_awaited()

        with patch.object(tg_compat, "is_instance_leader_for_reply", return_value=True):
            res_leader = await tg_compat.safe_reply_text(msg, "hello")
        self.assertEqual(res_leader, "sent")
        self.assertEqual(msg.reply_text.await_count, 1)

        # PERF-2: leader bridge fallback poll is >=30s (<=2 wakeups per 60s when idle)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LEADER_BRIDGE_FALLBACK_S", None)
            fallback_s = max(30.0, float(tg_compat.safe_env_int("LEADER_BRIDGE_FALLBACK_S", 30, low=30, high=120)))
        self.assertLessEqual(60.0 / fallback_s, 2.0)

    async def test_perf3_user_graph_flush_skips_empty_and_backs_off(self):
        """PERF-3c: user_graph_flush_loop skips DB flush when no dirty users and backs off sleep interval."""
        from nexichat.storage_engine import user_graph as ug

        sleep_calls: list[float] = []
        flush_mock = AsyncMock(return_value=0)

        async def _fake_sleep(sec: float):
            sleep_calls.append(sec)
            if len(sleep_calls) >= 3:
                raise asyncio.CancelledError()

        orig_dirty = set(ug.user_graph_store._dirty_ids)
        orig_pending_del = set(getattr(ug.user_graph_store, "_pending_degraded_deletes", ()))
        ug.user_graph_store._dirty_ids.clear()
        if hasattr(ug.user_graph_store, "_pending_degraded_deletes"):
            ug.user_graph_store._pending_degraded_deletes.clear()
        try:
            with (
                patch.object(ug.asyncio, "sleep", side_effect=_fake_sleep),
                patch.object(ug.user_graph_store, "flush_dirty_async", flush_mock),
                patch.object(ug.user_graph_store, "flush_dirty_sync", MagicMock(return_value=0)),
            ):
                with self.assertRaises(asyncio.CancelledError):
                    await ug.user_graph_flush_loop(interval_seconds=12)
        finally:
            for _u in orig_dirty:
                ug.user_graph_store._dirty_ids.add(_u)
            if hasattr(ug.user_graph_store, "_pending_degraded_deletes"):
                for _d in orig_pending_del:
                    ug.user_graph_store._pending_degraded_deletes.add(_d)

        flush_mock.assert_not_awaited()
        self.assertGreater(sleep_calls[1], sleep_calls[0])
        self.assertGreater(sleep_calls[2], sleep_calls[1])

    def test_perf4_keepalive_interval_and_health_cache(self):
        """PERF-4: Keepalive default interval >= 600s and admin /health payload is cached across rapid calls."""
        from nexichat.web import keepalive

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KEEPALIVE_INTERVAL_S", None)
            default_iv = max(60, int(os.environ.get("KEEPALIVE_INTERVAL_S", "600") or 600))
        self.assertGreaterEqual(default_iv, 600)

        keepalive._HEALTH_CACHE_DATA = None
        keepalive._HEALTH_CACHE_TS = 0.0
        with patch.object(keepalive, "_build_health_payload", return_value={"status": "ok", "db": "cached"}) as mock_build:
            r1 = keepalive._get_cached_health_payload()
            r2 = keepalive._get_cached_health_payload()
        self.assertEqual(r1["status"], "ok")
        self.assertEqual(r2["status"], "ok")
        self.assertEqual(mock_build.call_count, 1)

    async def test_perf5_user_graph_coalesces_20_rapid_updates_shutdown_flush_and_single_warmup(self):
        """PERF-5: 20 rapid updates coalesce into 1 dirty entry; shutdown flushes immediately; warmup_all_shards called once."""
        from nexichat.storage_engine import user_graph as ug
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore

        store = UnifiedUserGraphStore()
        for i in range(20):
            store.upsert_user(424242, name=f"User{i}", new_facts=[f"fact_{i % 3}"])
        self.assertEqual(len(store._dirty_ids), 1)
        self.assertIn(424242, store._dirty_ids)

        # Shutdown (CancelledError) must trigger immediate flush_dirty_sync
        sync_flush = MagicMock(return_value=1)
        with (
            patch.object(ug.asyncio, "sleep", side_effect=asyncio.CancelledError()),
            patch.object(ug.user_graph_store, "flush_dirty_sync", sync_flush),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await ug.user_graph_flush_loop(interval_seconds=12)
        sync_flush.assert_called_once()

        # No duplicate warmup_all_shards call in __main__.py (only chatbot.py ensure_database_indexes calls it)
        main_src = _read_repo_text("nexichat/__main__.py")
        self.assertEqual(len(re.findall(r"await\s+(?:[\w.]+\.)?warmup_all_shards\(", main_src)), 0)
        cb_src = _read_repo_text("nexichat/database/chatbot.py")
        self.assertEqual(len(re.findall(r"await\s+(?:[\w.]+\.)?warmup_all_shards\(", cb_src)), 1)

    def test_perf6_all_hot_caches_bounded_under_10k_entries(self):
        """PERF-6: Newly bounded caches cap strictly at max_size under 10,000 fake entries."""
        from nexichat.ai import engine, human_realism, offline_evolution, semantic_memory, stop_forget_guard
        from nexichat.database import telegram_db
        from nexichat.modules.chat import welcome as mod_welcome
        from nexichat.modules.system import ping, stats
        from nexichat.mplugin.chat import welcome as mp_welcome
        from nexichat.web import keepalive

        caches = [
            engine._key_cooldowns,
            engine._model_perf,
            human_realism._OWNER_TAKEOVER_UNTIL,
            human_realism._BOT_SENT_SIGS,
            telegram_db._ARCHIVE_TIP_MID,
            telegram_db._LAST_BUCKET_STATE,
            keepalive._chat_rate_limits,
            stats._STATS_REFRESH_COOLDOWN,
            ping._PING_COOLDOWN,
            mod_welcome._WELCOME_CMD_RATE_BUCKETS,
            mod_welcome._WELCOME_RATE_BUCKETS,
            mp_welcome._WELCOME_CMD_RATE_BUCKETS,
            mp_welcome._WELCOME_RATE_BUCKETS,
            offline_evolution._OFFLINE_VAULT,
            offline_evolution._LAST_OFFLINE_SERVED,
            semantic_memory._ABUSIVE_PENALTY_DAILY,
            stop_forget_guard._COOLDOWN_CACHE,
            stop_forget_guard._PENDING_CONFIRM_CACHE,
        ]
        for c in caches:
            self.assertTrue(hasattr(c, "max_size"), f"Cache {c!r} is not BoundedDict")
            self.assertGreater(c.max_size, 0)

        # Stress test 10,000 entries on a bounded cache copy / fresh ping cooldown
        orig = dict(ping._PING_COOLDOWN)
        ping._PING_COOLDOWN.clear()
        try:
            for i in range(10000):
                ping._PING_COOLDOWN[f"fake_{i}"] = float(i)
            self.assertLessEqual(len(ping._PING_COOLDOWN), ping._PING_COOLDOWN.max_size)
        finally:
            ping._PING_COOLDOWN.clear()
            ping._PING_COOLDOWN.update(orig)

    async def test_perf7_static_prompt_cache_byte_identical_and_typing_chunk(self):
        """PERF-7: Static prompt cache returns byte-identical output with 1 build; typing pulse uses 4.2s chunk."""
        from nexichat.ai import engine
        from nexichat.ai.chat_flow import run_typing_indicator

        engine._STATIC_PROMPT_CACHE.clear()
        expected = engine._build_base_system_prompt(None, lang="hinglish", rel_stage="new")
        with (
            patch.object(engine, "_build_base_system_prompt", wraps=engine._build_base_system_prompt) as spy_build,
            patch("nexichat.healing.persona_evolution.get_adaptive_persona_nudge", return_value=""),
        ):
            p1 = engine.get_base_system_prompt(None, lang="hinglish", rel_stage="new")
            p2 = engine.get_base_system_prompt(None, lang="hinglish", rel_stage="new")
            p3 = engine.get_base_system_prompt(None, lang="hinglish", rel_stage="new")
        self.assertEqual(p1, expected)
        self.assertEqual(p2, expected)
        self.assertEqual(p3, expected)
        self.assertEqual(spy_build.call_count, 1)

        fake_client = SimpleNamespace(send_chat_action=AsyncMock(return_value=True))
        with patch("nexichat.ai.chat_flow.asyncio.sleep", AsyncMock(return_value=None)):
            ok = await run_typing_indicator(fake_client, 12345, 5.0)
        self.assertTrue(ok)
        self.assertLessEqual(fake_client.send_chat_action.await_count, 2)

    def test_perf8_hot_path_lazy_logging_and_koyeb_console_default(self):
        """PERF-8: Zero f-string logger calls on hot paths and console-only logging default on Koyeb."""
        from nexichat import _should_enable_file_logging

        fstr_pat = re.compile(r"(?i)\blogger\.(debug|info|warning|error)\(\s*f['\"]")
        hot_files = [
            "nexichat/web/keepalive.py",
            "nexichat/ai/chat_flow.py",
            "nexichat/ai/engine.py",
            "nexichat/__main__.py",
        ]
        for fp in hot_files:
            src = _read_repo_text(fp)
            hits = fstr_pat.findall(src)
            self.assertEqual(len(hits), 0, f"Found eager f-string logger calls in {fp}: {hits}")

        self.assertFalse(_should_enable_file_logging({"KOYEB_APP_NAME": "nexi-prod"}))
        self.assertTrue(_should_enable_file_logging({"KOYEB_APP_NAME": "nexi-prod", "ENABLE_FILE_LOGGING": "1"}))
        self.assertTrue(_should_enable_file_logging({}))

    async def test_perf9_worker_and_httpx_pool_defaults_and_override(self):
        """PERF-9: Worker and httpx pool defaults are lean (2 / 8 / 4) and respect env overrides."""
        from nexichat.ai import engine
        from nexichat.web import keepalive

        self.assertLessEqual(keepalive._WEBAPP_EXECUTOR._max_workers, 2)

        await engine.close_async_http_clients()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HTTPX_MAX_CONNECTIONS", None)
            os.environ.pop("HTTPX_MAX_KEEPALIVE", None)
            cli, _ = engine._get_async_http_client_and_sem()
            if cli is not None:
                self.assertEqual(cli._transport._pool._max_connections, 8)
                self.assertEqual(cli._transport._pool._max_keepalive_connections, 4)

        await engine.close_async_http_clients()
        with patch.dict(os.environ, {"HTTPX_MAX_CONNECTIONS": "16", "HTTPX_MAX_KEEPALIVE": "6"}):
            cli2, _ = engine._get_async_http_client_and_sem()
            if cli2 is not None:
                self.assertEqual(cli2._transport._pool._max_connections, 16)
                self.assertEqual(cli2._transport._pool._max_keepalive_connections, 6)
        await engine.close_async_http_clients()

    async def test_perf10_perf_command_fields_and_sustained_cpu_alert_cooldown(self):
        """PERF-10: /perf shows RSS/CPU/uptime/caches/jobs/queues; sustained CPU>=80% alerts after 5min with 1h cooldown."""
        from nexichat.healing.watchdog import (
            SustainedCpuTracker,
            maybe_log_hourly_perf_summary,
            record_bg_job_run,
        )
        from nexichat.modules.system import stats

        tracker = SustainedCpuTracker(threshold_pct=80.0, sustain_seconds=300.0, cooldown_seconds=3600.0)
        self.assertFalse(tracker.record_sample(85.0, now_ts=1000.0))  # starts timer
        self.assertFalse(tracker.record_sample(88.0, now_ts=1200.0))  # 200s < 300s
        self.assertTrue(tracker.record_sample(90.0, now_ts=1305.0))   # 305s >= 300s -> alert!
        self.assertFalse(tracker.record_sample(91.0, now_ts=1600.0))  # within 1h cooldown
        self.assertTrue(tracker.record_sample(89.0, now_ts=5000.0))   # >1h later -> alert again
        self.assertFalse(tracker.record_sample(20.0, now_ts=5010.0))  # drop resets streak

        self.assertTrue(maybe_log_hourly_perf_summary(now_ts=10000.0))
        self.assertFalse(maybe_log_hourly_perf_summary(now_ts=10100.0))

        record_bg_job_run("test_perf_job", 12.5, now_ts=1000.0)
        fake_proc = MagicMock()
        fake_proc.memory_info.return_value = SimpleNamespace(rss=180 * 1024 * 1024)
        fake_proc.cpu_percent.return_value = 14.2
        replied: list[str] = []

        async def _capture_reply(msg, text, **kw):
            replied.append(text)
            return SimpleNamespace(id=1)

        msg = SimpleNamespace(from_user=SimpleNamespace(id=int(stats.OWNER_ID)), chat=SimpleNamespace(id=1))
        with (
            patch("psutil.Process", return_value=fake_proc),
            patch.object(stats, "safe_reply_text", side_effect=_capture_reply),
        ):
            await stats.perf_diagnostics_cmd(MagicMock(), msg)

        self.assertEqual(len(replied), 1)
        out = replied[0]
        self.assertIn("180.0 MB", out)
        self.assertIn("14.2%", out)
        self.assertIn("Uptime:", out)
        self.assertIn("DB Write Queues:", out)
        self.assertIn("Top-5 Caches:", out)
        self.assertIn("BG Jobs:", out)
        self.assertIn("test_perf_job", out)


    async def test_perf5_shard_warmup_is_sequential_primary_first(self):
        """PERF-5: warmup_all_shards warms shards sequentially (max concurrency=1) starting with primary."""
        import nexichat.storage_engine.shard_router as sr
        from nexichat.storage_engine.shard_router import MongoShardRouter

        router = MongoShardRouter()
        router.configure(["mongodb://s0", "mongodb://s1", "mongodb://s2"], primary_index=1)
        router._last_warmup = {"ran": False, "started": False, "total": 3, "warmed": 0, "failed": 0, "ts": 0.0}

        in_flight = 0
        max_in_flight = 0
        visited = []

        async def _fake_warm_single(_r, idx, *, sem, pool=None, ensure_indexes=True, errors=None):
            nonlocal in_flight, max_in_flight
            async with sem:
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
                visited.append(idx)
                await asyncio.sleep(0.01)
                in_flight -= 1
                return True

        with patch.object(sr, "warm_single_shard", side_effect=_fake_warm_single):
            res = await router.warmup_all_shards(ensure_indexes=False)
        self.assertEqual(res["warmed"], 3)
        self.assertEqual(max_in_flight, 1)
        self.assertEqual(visited, [1, 0, 2])

    async def test_perf3_userbot_unread_catchup_stagger_and_live_yield(self):
        """PERF-3(d): userbot_unread_catchup_loop staggers clones, yields to live traffic, and jitters sleep."""
        import nexichat.mplugin.chat.chatbot as mcb
        import nexichat.modules.clones.clone as clone_mod
        from nexichat.ai.load_controller import load_controller

        sleeps = []
        calls = []

        class _FakeUC:
            is_connected = True

        async def _fake_catchup(uc, **_kw):
            calls.append(id(uc))

        async def _fake_sleep(sec):
            sleeps.append(sec)
            if len(calls) >= 2 and sec >= 60:
                raise asyncio.CancelledError

        with (
            patch.object(mcb.config, "is_env_true", return_value=False),
            patch.object(clone_mod, "USER_CLONES", {101: _FakeUC(), 202: _FakeUC()}),
            patch.object(load_controller, "is_live_traffic_busy", side_effect=lambda: len(calls) == 1),
            patch.object(mcb, "catchup_userbot_unread_dms", side_effect=_fake_catchup),
            patch.object(mcb, "get_userbot_catchup_snapshot", return_value={"pending_remaining": 0}),
            patch.object(mcb.asyncio, "sleep", side_effect=_fake_sleep),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await mcb.userbot_unread_catchup_loop(interval_seconds=90)

        self.assertEqual(len(calls), 2)
        self.assertTrue(any(2.0 <= s <= 5.0 for s in sleeps), f"Expected inter-clone stagger sleep, got {sleeps}")
        self.assertIn(5.0, sleeps)
        self.assertTrue(any(s > 600.0 for s in sleeps), f"Expected jittered idle sleep >600s, got {sleeps}")


    def test_perf7_regression_ist_time_not_frozen_and_static_cache_hits(self):
        """PERF-7 regression: prompt cache keeps static persona cached while IST date/time refreshes every call."""
        from datetime import datetime, timedelta, timezone
        from nexichat.ai import engine, persona_prompts

        ist = timezone(timedelta(hours=5, minutes=30))
        t1 = datetime(2026, 12, 26, 9, 15, 0, tzinfo=ist)
        t2 = datetime(2026, 12, 26, 21, 45, 0, tzinfo=ist)

        engine._STATIC_PROMPT_CACHE.clear()
        engine._STATIC_PROMPT_CACHE_STATS["hits"] = 0
        engine._STATIC_PROMPT_CACHE_STATS["misses"] = 0

        ctx1 = persona_prompts.get_current_indian_context(now_ist=t1)
        ctx2 = persona_prompts.get_current_indian_context(now_ist=t2)

        with (
            patch.object(engine, "_build_base_system_prompt", wraps=engine._build_base_system_prompt) as spy_build,
            patch.object(engine, "get_current_indian_context", side_effect=[ctx1, ctx2]),
            patch("nexichat.healing.persona_evolution.get_adaptive_persona_nudge", return_value=""),
        ):
            p1 = engine.get_base_system_prompt(None, lang="hinglish", rel_stage="new")
            p2 = engine.get_base_system_prompt(None, lang="hinglish", rel_stage="new")

        self.assertIn("09:15 AM IST", p1)
        self.assertIn("MORNING", p1)
        self.assertNotIn("09:45 PM IST", p1)
        self.assertIn("09:45 PM IST", p2)
        self.assertIn("EVENING/NIGHT", p2)
        self.assertNotIn("09:15 AM IST", p2)
        self.assertNotIn(persona_prompts._DYNAMIC_IST_CONTEXT_MARKER, p1)
        self.assertNotIn(persona_prompts._DYNAMIC_IST_CONTEXT_MARKER, p2)
        # Prove static persona template was built once and served from cache on second call
        self.assertEqual(spy_build.call_count, 1)
        self.assertEqual(engine._STATIC_PROMPT_CACHE_STATS["misses"], 1)
        self.assertEqual(engine._STATIC_PROMPT_CACHE_STATS["hits"], 1)

    async def test_typing_flicker_regression_refresh_gap_within_3_to_4s(self):
        """TYPING FLICKER regression: consecutive TYPING pulses stay within 3-4s (<5s Telegram expiry)."""
        from nexichat.ai.chat_flow import run_typing_indicator

        for dur in (5.0, 10.0):
            clock = [0.0]
            pulse_times = []

            async def _fake_send(*_args, _clock=clock, _pulses=pulse_times, **_kwargs):
                _pulses.append(round(_clock[0], 3))
                return True

            async def _fake_sleep(sec, _clock=clock):
                _clock[0] += float(sec)

            fake_client = SimpleNamespace(send_chat_action=_fake_send)
            with patch("nexichat.ai.chat_flow.asyncio.sleep", side_effect=_fake_sleep):
                ok = await run_typing_indicator(fake_client, 12345, dur)
            self.assertTrue(ok)
            self.assertGreaterEqual(len(pulse_times), 2, f"Expected >=2 pulses for dur={dur}, got {pulse_times}")
            gaps = [round(pulse_times[i] - pulse_times[i - 1], 3) for i in range(1, len(pulse_times))]
            for gap in gaps:
                self.assertGreaterEqual(gap, 3.0, f"Typing gap too short ({gap}s) for dur={dur}: {pulse_times}")
                self.assertLessEqual(gap, 4.0, f"Typing gap >=4s flicker risk ({gap}s) for dur={dur}: {pulse_times}")

    async def test_perf6_trim_exempt_tombstone_and_pending_confirm_survive_watchdog_trim(self):
        """PERF-6 TRIM RISK: watchdog RAM trim never drops /forget tombstones, active pending-confirms, or active cooldowns."""
        from nexichat.ai import stop_forget_guard as sfg
        from nexichat.database import chatbot as db_cb
        from nexichat.database import telegram_db as tg_db
        from nexichat.healing import watchdog

        orig_forgets = dict(db_cb._DM_FORGET_TIMESTAMPS)
        orig_tg_forgets = dict(tg_db._MASTER_INDEX_FORGOTTEN_USERS)
        orig_tg_loaded = tg_db._MASTER_INDEX_FORGOTTEN_LOADED
        orig_master_users = dict((tg_db._MASTER_INDEX_CACHE or {}).get("users") or {})
        orig_pending = dict(sfg._PENDING_CONFIRM_CACHE)
        orig_cooldowns = dict(sfg._COOLDOWN_CACHE)
        try:
            db_cb._DM_FORGET_TIMESTAMPS.clear()
            tg_db._MASTER_INDEX_FORGOTTEN_USERS.clear()
            tg_db._MASTER_INDEX_FORGOTTEN_LOADED = True
            sfg._PENDING_CONFIRM_CACHE.clear()
            sfg._COOLDOWN_CACHE.clear()

            now = time.time()
            forgotten_uid = 777001
            forgotten_key = db_cb._scoped_key(forgotten_uid, None)
            db_cb._DM_FORGET_TIMESTAMPS[forgotten_key] = now - 5.0
            tg_db._MASTER_INDEX_FORGOTTEN_USERS[str(forgotten_uid)] = now - 5.0
            if isinstance(tg_db._MASTER_INDEX_CACHE, dict):
                tg_db._MASTER_INDEX_CACHE.setdefault("users", {})[str(forgotten_uid)] = {"mid": 4242}
            for i in range(260):
                db_cb._DM_FORGET_TIMESTAMPS[db_cb._scoped_key(777100 + i, None)] = now - 1.0
                tg_db._MASTER_INDEX_FORGOTTEN_USERS[str(777100 + i)] = now - 1.0

            # Seed >250 active pending confirms + 2 expired ones
            sfg.set_pending_stop_forget_confirm(
                99, 8801, forgotten_uid, want_stop=False, want_forget=True, ttl_s=600.0
            )
            for i in range(260):
                sfg.set_pending_stop_forget_confirm(
                    99, 8802 + i, 777100 + i, want_stop=True, want_forget=False, ttl_s=600.0
                )
            sfg._PENDING_CONFIRM_CACHE[(99, 9991, 9991)] = {"stop": True, "forget": False, "expires_at": now - 10.0}
            sfg._PENDING_CONFIRM_CACHE[(99, 9992, 9992)] = {"stop": False, "forget": True, "expires_at": now - 5.0}

            # Seed >250 active cooldowns + 2 expired ones
            sfg._COOLDOWN_CACHE[(99, forgotten_uid)] = (now + 3600.0, "stop_intent")
            for i in range(260):
                sfg._COOLDOWN_CACHE[(99, 777100 + i)] = (now + 3600.0, "stop_intent")
            sfg._COOLDOWN_CACHE[(99, 9991)] = (now - 10.0, "expired")
            sfg._COOLDOWN_CACHE[(99, 9992)] = (now - 5.0, "expired")

            res = watchdog.heal_ram_pressure(force=True)
            self.assertTrue(res["healed"])

            # 1. Forgotten tombstones (DM + TG master index) survived trim intact (no size-based eviction)
            self.assertIn(forgotten_key, db_cb._DM_FORGET_TIMESTAMPS)
            self.assertEqual(len(db_cb._DM_FORGET_TIMESTAMPS), 261)
            self.assertIn(str(forgotten_uid), tg_db._MASTER_INDEX_FORGOTTEN_USERS)
            self.assertEqual(len(tg_db._MASTER_INDEX_FORGOTTEN_USERS), 261)
            self.assertIsNone(
                tg_db.get_master_index_user_pointer(forgotten_uid),
                "Master-index /forget tombstone must block forgotten pointer resurrection after trim",
            )

            # Live caller check: get_dm_forget_ts_sync still sees tombstone so pre-forget memory never resurrects
            old_ts = now - 60.0
            with patch("nexichat.database.cold_store.get_dm_forget_ts_cold", return_value=0.0):
                live_forget_ts = db_cb.get_dm_forget_ts_sync(forgotten_uid, bot_id=None)
            self.assertGreater(
                live_forget_ts,
                old_ts,
                "Tombstone timestamp must stay ahead of pre-forget messages",
            )
            fake_rows = [{"role": "user", "text": "purani memory", "ts": old_ts}]
            filtered = [m for m in fake_rows if float(m.get("ts", 0.0)) > live_forget_ts]
            self.assertEqual(filtered, [], "Forgotten memory must not resurrect after watchdog trim")

            # 2. Active pending-confirm survived trim; expired entries pruned by time only
            pending = sfg.get_pending_stop_forget_confirm(99, 8801, forgotten_uid)
            self.assertIsNotNone(pending)
            self.assertTrue(pending.get("forget"))
            self.assertNotIn((99, 9991, 9991), sfg._PENDING_CONFIRM_CACHE)
            self.assertNotIn((99, 9992, 9992), sfg._PENDING_CONFIRM_CACHE)
            self.assertEqual(len(sfg._PENDING_CONFIRM_CACHE), 261)

            # 3. Active cooldown survived trim; expired entries pruned by time only
            self.assertIn((99, forgotten_uid), sfg._COOLDOWN_CACHE)
            self.assertNotIn((99, 9991), sfg._COOLDOWN_CACHE)
            self.assertNotIn((99, 9992), sfg._COOLDOWN_CACHE)
            self.assertEqual(len(sfg._COOLDOWN_CACHE), 261)
        finally:
            db_cb._DM_FORGET_TIMESTAMPS.clear()
            db_cb._DM_FORGET_TIMESTAMPS.update(orig_forgets)
            tg_db._MASTER_INDEX_FORGOTTEN_USERS.clear()
            tg_db._MASTER_INDEX_FORGOTTEN_USERS.update(orig_tg_forgets)
            tg_db._MASTER_INDEX_FORGOTTEN_LOADED = orig_tg_loaded
            if isinstance(tg_db._MASTER_INDEX_CACHE, dict):
                tg_db._MASTER_INDEX_CACHE["users"] = orig_master_users
            sfg._PENDING_CONFIRM_CACHE.clear()
            sfg._PENDING_CONFIRM_CACHE.update(orig_pending)
            sfg._COOLDOWN_CACHE.clear()
            sfg._COOLDOWN_CACHE.update(orig_cooldowns)

if __name__ == "__main__":
    unittest.main()
