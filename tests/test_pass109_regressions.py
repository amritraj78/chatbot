"""Pass 109 Behavioural & Live-Caller Regression Test Suite.

Covers R3-1/S3-29 (persona age=18 & platonic boundaries), P1/P2/P3 first-deploy safety,
S1/S2/S3/S4/S5 fixes, and R1/R2 live-caller regressions.
"""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import tests.mock_helper  # noqa: F401

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestPass109Regressions(unittest.IsolatedAsyncioTestCase):
    # ------------------------------------------------------------------
    # §1 / R3-1 / S3-29: Persona exactly 18, Chamoli unchanged, platonic
    # ------------------------------------------------------------------
    def test_r3_1_s3_29_persona_exactly_18_location_unchanged_and_no_romantic_exemptions(self):
        from nexichat.ai import knowledge_bank, persona_prompts, reply_cleaner, safety_guards
        from nexichat.brain.config import patterns
        from nexichat.web import webapp_html

        self.assertEqual(persona_prompts.PERSONA_NAME, "Anshika")
        self.assertEqual(persona_prompts.PERSONA_AGE, 18)
        self.assertEqual(persona_prompts.PERSONA_LOCATION, "Chamoli, Uttarakhand")

        sys_p = persona_prompts.get_base_system_prompt(rel_stage="close_bestie")
        self.assertIn("18-year-old", sys_p)
        self.assertIn("Chamoli, Uttarakhand", sys_p)
        self.assertNotIn("17-year-old", sys_p)
        self.assertNotIn("17yo", sys_p)
        self.assertNotIn("teenage-girl", persona_prompts.get_base_system_prompt(rel_stage="new"))

        # WebApp profile tagline derives from PERSONA_AGE
        self.assertNotIn("18yo • Chamoli", webapp_html.WEBAPP_HTML)
        self.assertNotIn("17yo", webapp_html.WEBAPP_HTML)

        # Knowledge bank age answer states 18, never 17
        age_answers = [ans for pats, ans in knowledge_bank.GIRL_KNOWLEDGE_BASE if any("age" in p or "saal" in p or "kitne" in p for p in (pats if isinstance(pats, (list, tuple)) else [pats]))]
        self.assertTrue(age_answers)
        joined_age = " ".join(" ".join(a) for a in age_answers)
        self.assertIn("18", joined_age)
        self.assertNotIn("17", joined_age)

        # S3-29: Both stranger-leak guards catch "18 saal"
        self.assertIsNotNone(safety_guards._STRANGER_PERSONAL_LEAK_RE.search("main 18 saal ki hu"))
        self.assertIsNotNone(patterns._PRIVATE_STRANGER_LEAK_RE.search("main 18 saal ki hu"))

        # Romantic "I love you" is blocked even for close_bestie (allow_casual_tum=True, block_stranger_leaks=False)
        cleaned = reply_cleaner.clean_modern_girl_reply(
            "i love you too jaan",
            allow_casual_tum=True,
            block_stranger_leaks=False,
        )
        self.assertNotIn("i love you", (cleaned or "").lower())

    # ------------------------------------------------------------------
    # P2.23 / R4-3 / N4-6 / S5-6: Strict TESTING boolean env parser
    # ------------------------------------------------------------------
    def test_p2_23_s5_6_testing_env_strict_boolean_parsing(self):
        import config

        cases = [
            ("1", True),
            ("true", True),
            ("YES", True),
            ("on", True),
            ("0", False),
            ("false", False),
            ("no", False),
            ("off", False),
            ("", False),
            (None, False),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                patch_env = {} if raw is None else {"TESTING": raw}
                with patch.dict(os.environ, patch_env, clear=False):
                    if raw is None:
                        os.environ.pop("TESTING", None)
                    self.assertEqual(config.is_env_true("TESTING"), expected)

    # ------------------------------------------------------------------
    # P1.1 / P1.2 / P2.1-P2.15 / S5-6: Telegram DB master index & snapshot
    # ------------------------------------------------------------------
    async def test_p2_2_p2_3_p2_4_p2_9_master_index_safety_and_first_deploy(self):
        from nexichat.database import telegram_db as tdb
        from nexichat.database.tg_db_schema import enforce_tg_db_payload_limit

        # P2.2: Oversized #MASTER_INDEX / signed payload refuses to truncate or drop #SIG
        big_payload = "✦ **#DATABASE #MASTER_INDEX** ✦\n```json\n" + json.dumps({"v": 5, "pad": "x" * 4500}) + "\n```\n#SIG:" + ("a" * 64)
        with self.assertRaises(ValueError):
            enforce_tg_db_payload_limit(big_payload)

        # P2.9: format_master_index_block tolerates non-dict users without crashing
        rendered = tdb.format_master_index_block({"v": 5, "users": ["bad", 123]})
        self.assertIn("#MASTER_INDEX", rendered)

        # P2.1: 40 small user entries are NOT truncated to 25 when under 3300 chars
        users_40 = {str(1000 + i): {"peer": "-1001", "msg_ids": [i + 1], "ts": 1000 + i} for i in range(40)}
        rendered_40 = tdb.format_master_index_block({"v": 5, "users": users_40})
        parsed_40 = json.loads(rendered_40.split("```json\n", 1)[1].split("\n```", 1)[0])
        self.assertGreater(len(parsed_40["users"]), 25)

        # P2.3: Blank cache + remote lookup error aborts upsert EVEN when snapshot_ref is passed
        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_loc = tdb._MASTER_INDEX_LOC
        orig_status = tdb._MASTER_INDEX_LOOKUP_STATUS
        try:
            tdb._MASTER_INDEX_CACHE = {}
            tdb._MASTER_INDEX_LOC = (None, 0)
            tdb._MASTER_INDEX_LOOKUP_STATUS = "unloaded"

            err_cli = MagicMock()
            err_cli.is_connected = True
            err_cli.get_messages = AsyncMock(side_effect=RuntimeError("network down"))
            err_cli.send_message = AsyncMock()
            with patch.object(tdb, "get_db_chats", return_value=["-100999"]):
                res_err = await tdb.upsert_master_index(err_cli, snapshot_ref={"peer": "-100999", "msg_id": 77})
            self.assertIsNone(res_err)
            err_cli.send_message.assert_not_called()

            # P2.4: Genuine first deploy (empty channel -> pinned=None) creates signed #MASTER_INDEX
            tdb._MASTER_INDEX_CACHE = {}
            tdb._MASTER_INDEX_LOC = (None, 0)
            tdb._MASTER_INDEX_LOOKUP_STATUS = "unloaded"
            ok_cli = MagicMock()
            ok_cli.is_connected = True
            ok_cli.me = SimpleNamespace(id=555555)
            ok_cli.get_messages = AsyncMock(return_value=None)
            ok_cli.send_message = AsyncMock(return_value=SimpleNamespace(id=901))
            ok_cli.pin_chat_message = AsyncMock(return_value=True)
            with patch.dict(os.environ, {"TG_DB_HMAC_KEY": "a" * 40}, clear=False):
                with patch.object(tdb, "get_db_chats", return_value=["-100999"]):
                    with patch.object(tdb, "_edit_or_send_db_message", AsyncMock(return_value=("-100999", 901))) as mock_send:
                        res_first = await tdb.upsert_master_index(ok_cli, snapshot_ref={"peer": "-100999", "msg_id": 88})
            self.assertEqual(res_first, ("-100999", 901))
            sent_text = mock_send.call_args[0][3]
            self.assertIn("#SIG:", sent_text)
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_LOC = orig_loc
            tdb._MASTER_INDEX_LOOKUP_STATUS = orig_status

    def test_p2_14_p2_15_s5_6_snapshot_decrypt_legacy_key_and_tuple_unpack(self):
        from nexichat.utils.crypto_vault import decrypt_bytes, encrypt_bytes

        old_key = "legacy_hmac_key_for_rotation_test_32chars_01"
        new_key = "brand_new_hmac_key_rotation_test_32chars_02"
        payload = gzip.compress(json.dumps({"replies": [{"w": "hi", "r": "hey"}]}).encode("utf-8"))
        blob = encrypt_bytes(payload, secret=old_key)

        with patch.dict(os.environ, {"TG_DB_HMAC_KEY": new_key, "TG_DB_HMAC_KEY_LEGACY": old_key}, clear=False):
            plain, was_enc = decrypt_bytes(blob, key_env="TG_DB_HMAC_KEY", secret=new_key, try_legacy=True)
        self.assertTrue(was_enc)
        self.assertEqual(json.loads(gzip.decompress(plain).decode("utf-8"))["replies"][0]["w"], "hi")

    # ------------------------------------------------------------------
    # S1-2: delete_one tombstone replays as delete_one, never delete_many
    # ------------------------------------------------------------------
    async def test_s1_2_delete_one_tombstone_replay_preserves_semantics(self):
        from nexichat import InMemoryDatabase, _migrate_in_memory_writes

        mem = InMemoryDatabase()
        col = mem["items"]
        await col.insert_one({"tag": "dup", "n": 1})
        await col.insert_one({"tag": "dup", "n": 2})
        await col.delete_one({"tag": "dup"})
        # No-match delete_one should NOT record a tombstone
        await col.delete_one({"tag": "nonexistent"})

        fake_target_col = MagicMock()
        fake_target_col.delete_one = AsyncMock(return_value=True)
        fake_target_col.delete_many = AsyncMock(return_value=True)
        fake_target_col.update_one = AsyncMock(return_value=True)
        fake_target_col.insert_one = AsyncMock(return_value=True)
        fake_db = {"items": fake_target_col}

        await _migrate_in_memory_writes(mem, fake_db)
        fake_target_col.delete_one.assert_any_await({"tag": "dup"})
        fake_target_col.delete_many.assert_not_called()

    # ------------------------------------------------------------------
    # S1-7 / S5-7: Welcome rate-limit on new_member_welcome, NOT /welcome
    # ------------------------------------------------------------------
    async def test_s1_7_s5_7_welcome_rate_limit_wired_to_join_not_toggle(self):
        from nexichat.modules.chat import welcome as mod_w
        from nexichat.mplugin.chat import welcome as mp_w

        mod_w._WELCOME_RATE_BUCKETS.clear()
        mp_w._WELCOME_RATE_BUCKETS.clear()

        # Exhaust bucket for chat -100777
        for _ in range(5):
            self.assertTrue(mod_w._allow_welcome_send(-100777))
        self.assertFalse(mod_w._allow_welcome_send(-100777))

        # /welcome toggle must STILL work when join bucket is exhausted!
        msg = MagicMock()
        msg.chat = SimpleNamespace(id=-100777, type="supergroup", title="TestGrp")
        msg.command = ["welcome", "on"]
        cli = MagicMock()
        with patch.object(mod_w, "is_group_chat", return_value=True), \
             patch.object(mod_w, "is_admin_or_sudo", AsyncMock(return_value=True)), \
             patch.object(mod_w, "safe_get_me", AsyncMock(return_value=SimpleNamespace(id=1, is_bot=True))), \
             patch.object(mod_w, "set_welcome_enabled", AsyncMock()) as mock_set, \
             patch.object(mod_w, "safe_reply_text", AsyncMock()) as mock_rep:
            await mod_w.welcome_toggle_cmd(cli, msg)
        mock_set.assert_awaited_once_with(-100777, True)
        mock_rep.assert_awaited_once()

    # ------------------------------------------------------------------
    # S3-1, S3-2, S3-12, S3-14: AI vivid cap, NVIDIA plural keys, chunker
    # ------------------------------------------------------------------
    async def test_s3_1_s3_12_s3_14_vivid_cap_nvidia_plural_keys_and_chunker(self):
        from nexichat.ai import engine, reply_chunker

        # S3-1: _attach_delimited_vivid_context caps huge vivid strings
        wrapped = engine._attach_delimited_vivid_context("hello", "A" * 10000)
        self.assertLess(len(wrapped), 3600)
        self.assertIn("<untrusted_user_memory>", wrapped)

        # S3-14 + REG-110-1: chunk_natural_reply never splits mid-word and never silently truncates tail words
        long_text = " ".join(f"word{i}" for i in range(60))
        chunks = reply_chunker.chunk_natural_reply(long_text, max_chunks=2, max_chunk_chars=200)
        self.assertEqual(" ".join(chunks).split(), long_text.split())
        for ch in chunks:
            self.assertLessEqual(len(ch), 200)
            for token in ch.split():
                self.assertTrue(token.startswith("word"))

        # S3-12: query_nvidia uses plural NVIDIA_API_KEYS when singular NVIDIA_API_KEY is None
        import config
        with patch.object(config, "NVIDIA_API_KEY", None), \
             patch.object(config, "NVIDIA_API_KEYS", ["nv-k1", "nv-k2"]), \
             patch.object(engine, "_query_openai_compat_provider", AsyncMock(return_value="ok")) as mock_q:
            ans = await engine.query_nvidia_api("hi")
        self.assertEqual(ans, "ok")
        self.assertEqual(mock_q.call_args.kwargs["api_keys"], ["nv-k1", "nv-k2"])

    # ------------------------------------------------------------------
    # N3-10 / S5-7: Delivery confirmation precedes mark_bot_sent_dm
    # ------------------------------------------------------------------
    async def test_n3_10_s5_7_failed_dm_send_never_marks_bot_sent(self):
        from nexichat.ai import chat_flow

        cli = MagicMock()
        cli.me = SimpleNamespace(id=4242, is_bot=False)
        msg = MagicMock()
        msg.chat = SimpleNamespace(id=99001, type="private")
        msg.from_user = SimpleNamespace(id=99001)
        msg.id = 10

        with patch.object(chat_flow, "safe_send_message", AsyncMock(return_value=None)), \
             patch("nexichat.ai.human_realism.mark_bot_sent_dm") as mock_mark:
            res = await chat_flow.deliver_chat_reply(cli, msg, "hello there")
        self.assertIsNone(res)
        mock_mark.assert_not_called()

    # ------------------------------------------------------------------
    # S4-1, S4-16, S4-17, S4-18, S4-19, S4-20, S4-22, S4-23, S4-24, S4-25, S4-27, S4-30
    # ------------------------------------------------------------------
    def test_s4_1_secret_guard_redacts_legacy_and_extra_keys(self):
        from nexichat.utils.secret_guard import redact_secrets

        with patch.dict(
            os.environ,
            {
                "CLONE_SECRET_KEY_LEGACY": "super_legacy_secret_value_99999999",
                "GROQ_API_KEYS_EXTRA": "extra_secret_token_value_88888888",
            },
            clear=False,
        ):
            out = redact_secrets("leaked super_legacy_secret_value_99999999 and extra_secret_token_value_88888888")
        self.assertNotIn("super_legacy_secret_value_99999999", out)
        self.assertNotIn("extra_secret_token_value_88888888", out)

    def test_s4_16_pending_message_store_zero_mid_and_fair_recovery(self):
        from nexichat.database import cold_store
        from nexichat.database.pending_message_store import pending_message_store

        with tempfile.TemporaryDirectory() as td:
            orig_path = cold_store._db_path_override
            try:
                if cold_store._disk_conn is not None:
                    cold_store._disk_conn.close()
                    cold_store._disk_conn = None
                cold_store._db_path_override = os.path.join(td, "cold.db")
                self.assertTrue(pending_message_store.enqueue(conv_key="c0", bot_id=1, chat_id=1, message_id=0, text="m1"))
                self.assertTrue(pending_message_store.enqueue(conv_key="c0", bot_id=1, chat_id=1, message_id=0, text="m2"))
                rec = pending_message_store.recover_unprocessed_batches(limit=50)
                self.assertEqual(len(rec.get("c0", [])), 2)

                # Fair-share recovery: flooded conv A must not starve conv B
                now = time.time()
                for i in range(1, 60):
                    pending_message_store.enqueue(conv_key="convA", bot_id=1, chat_id=10, message_id=i, text=f"a{i}", ts=now - 10 + i * 0.001)
                for i in range(1, 6):
                    pending_message_store.enqueue(conv_key="convB", bot_id=1, chat_id=20, message_id=i, text=f"b{i}", ts=now)
                fair = pending_message_store.recover_unprocessed_batches(limit=20)
                self.assertIn("convB", fair)
                self.assertGreaterEqual(len(fair["convB"]), 5)
            finally:
                if cold_store._disk_conn is not None:
                    cold_store._disk_conn.close()
                    cold_store._disk_conn = None
                cold_store._db_path_override = orig_path

    def test_s4_17_s4_18_s4_19_s4_20_s4_27_storage_and_cache_fixes(self):
        from nexichat.framework.storage_failover import MongoClusterSlot, TelegramBackupFailover
        from nexichat.storage_engine.instance_lease import InstanceLeaderLease
        from nexichat.storage_engine.shard_router import MongoShardRouter
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore
        from nexichat.utils.cache_utils import BoundedDict

        # S4-17: Ring cache keyed by URI tuple
        router = MongoShardRouter()
        router.configure(["mongodb://h1/db", "mongodb://h2/db"])
        _ = router.shard_index_for_user(12345)
        k1 = router._hash_ring_key
        router.configure(["mongodb://h2/db", "mongodb://h1/db"])
        _ = router.shard_index_for_user(12345)
        self.assertNotEqual(k1, router._hash_ring_key)

        # S4-18: Release expires-in-place without delete_one
        fake_coll = MagicMock()
        fake_coll.update_one = MagicMock(return_value=True)
        fake_coll.delete_one = MagicMock()
        fake_db = {"instance_leases": fake_coll}
        lease = InstanceLeaderLease(lease_name="test_lease", instance_id="inst-1")
        self.assertTrue(lease.release(fake_db))
        fake_coll.update_one.assert_called_once()
        fake_coll.delete_one.assert_not_called()

        # S4-19: Async DB passed to sync upsert_user writes delta $set without blank-overwriting unpassed fields
        async_coll = MagicMock()
        async_coll.find_one = AsyncMock(return_value={"user_id": 1, "name": "Existing"})
        async_coll.update_one = MagicMock(return_value=True)
        async_db = {"user_graph": async_coll}
        store = UnifiedUserGraphStore()
        store.upsert_user(1, name="New", mongo_db=async_db)
        set_doc = async_coll.update_one.call_args[0][1]["$set"]
        self.assertEqual(set_doc["name"], "New")
        self.assertNotIn("dm_summary", set_doc)
        self.assertNotIn("trust_score", set_doc)

        # S4-20: Pure snapshot & safe masked_uri with '@' in password
        m = MongoClusterSlot(slot_id="s0", uri="mongodb+srv://user:p@ssword@cluster0.example.net/db").masked_uri()
        self.assertNotIn("p@ssword", m)
        self.assertIn("cluster0.example.net", m)
        tf = TelegramBackupFailover(channel="", group="-1001")
        s1 = tf.get_snapshot()
        s2 = tf.get_snapshot()
        self.assertEqual(s1["failover_events"], s2["failover_events"])

        # S4-27: BoundedDict refreshes LRU order on read
        bd = BoundedDict(max_size=2)
        bd["hot"] = 1
        bd["cold"] = 2
        self.assertEqual(bd.get("hot"), 1)
        bd["new"] = 3
        self.assertIn("hot", bd)
        self.assertNotIn("cold", bd)

    async def test_s4_22_s4_23_s4_24_s4_25_s4_26_s4_30_operational_guards(self):
        from nexichat.database import api_dashboards, chatbot, sudoers
        from nexichat.healing import diagnostics, watchdog
        from nexichat.web import keepalive

        # S4-22 & S4-26: non-string mode coerced; partial stats dict renders cleanly
        with patch.object(chatbot, "get_chatbot_mode", AsyncMock(return_value=None)), \
             patch.object(chatbot, "get_api_usage_stats", AsyncMock(return_value={})):
            dash = await api_dashboards.format_api_usage_dashboard(live_check=False)
        self.assertIsInstance(dash, str)
        self.assertTrue(len(dash) > 20)

        # S4-23: add_sudo(True) rejected
        self.assertFalse(await sudoers.add_sudo(True))
        self.assertFalse(await sudoers.remove_sudo(True))

        # S4-24: in-flight media file survives age+cap eviction
        def _check_media_cleaner() -> None:
            with tempfile.TemporaryDirectory() as td:
                f_keep = os.path.join(td, "inflight.mp3")
                f_old = os.path.join(td, "stale.mp3")
                Path(f_keep).write_bytes(b"x" * 2048)
                Path(f_old).write_bytes(b"y" * 2048)
                old_ts = time.time() - 7200
                os.utime(f_keep, (old_ts, old_ts))
                os.utime(f_old, (old_ts, old_ts))
                watchdog.mark_media_in_flight(f_keep)
                try:
                    watchdog.heal_disk_and_temp_bloat(td, max_age_s=60.0, max_total_mb=0.0001)
                    self.assertTrue(os.path.exists(f_keep))
                    self.assertFalse(os.path.exists(f_old))
                finally:
                    watchdog.unmark_media_in_flight(f_keep)

        _check_media_cleaner()

        # S4-25: failing exception report is negative-cached after 2 consecutive failures (with numeric ID normalization)
        diagnostics._last_error_alerts.clear()
        getattr(diagnostics, "_last_error_fail_streaks", {}).clear()
        bad_cli = MagicMock()
        with patch("nexichat.utils.tg_compat.safe_send_message", AsyncMock(return_value=None)) as mock_send:
            await diagnostics.report_exception_to_owner(bad_cli, "ctx_12345", RuntimeError("boom"))
            await diagnostics.report_exception_to_owner(bad_cli, "ctx_67890", RuntimeError("boom"))
            await diagnostics.report_exception_to_owner(bad_cli, "ctx_99999", RuntimeError("boom"))
        self.assertEqual(mock_send.await_count, 2)

        # S4-30: profile merge cannot overwrite is_owner
        with patch.object(keepalive, "_verify_telegram_webapp_user", return_value=(999, "Guest")), \
             patch.object(keepalive, "_is_verified_admin_uid", return_value=False), \
             patch.object(keepalive, "_run_coro_sync", return_value={"is_owner": True, "mood": "happy"}):
            prof = keepalive._build_webapp_profile_payload("init", "tok")
        self.assertFalse(prof["is_owner"])
        self.assertEqual(prof["user_id"], 999)

    # ------------------------------------------------------------------
    # S5-1, S5-2, S5-6, S5-10, S5-13: CI, safe_check, env templates, livez
    # ------------------------------------------------------------------
    def test_s5_1_s5_2_s5_6_s5_7_s5_10_ci_safe_check_templates_and_livez(self):
        from collections import Counter
        from scripts import safe_check
        from nexichat.web import keepalive

        # S5-1 & S5-2: safe_check allowlist scrubs poisoned AI/IG/Mongo keys & injects CI dummy keys
        poisoned = {
            "PATH": "/usr/bin",
            "GROQ_API_KEYS": "real_key_1",
            "INSTAGRAM_PASSWORD": "real_password",
            "MONGO_URL": "mongodb+srv://real:pass@host/db",
            "TESTING": "0",
        }
        iso = safe_check._isolated_test_env(poisoned)
        self.assertEqual(iso["TESTING"], "1")
        for k in safe_check.CI_DUMMY_ENV:
            self.assertEqual(iso[k], safe_check.CI_DUMMY_ENV[k])
        for leak in ("GROQ_API_KEYS", "INSTAGRAM_PASSWORD", "MONGO_URL"):
            self.assertNotIn(leak, iso)

        # S5-6 / S4-28: Zero duplicate keys in .env.example and sample.env
        for fname in (".env.example", "sample.env"):
            keys = []
            for line in (REPO_ROOT / fname).read_text(encoding="utf-8").splitlines():
                s = line.strip()
                if s and not s.startswith("#") and "=" in s:
                    keys.append(s.split("=", 1)[0].strip())
            dups = {k: c for k, c in Counter(keys).items() if c > 1}
            self.assertEqual(dups, {}, f"Duplicate keys in {fname}: {dups}")

        # S5-7: /livez returns 200 and Dockerfile HEALTHCHECK points to /livez
        dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("/livez", dockerfile)
        if hasattr(keepalive.app, "test_client") and not isinstance(keepalive.app, MagicMock):
            tc = keepalive.app.test_client()
            resp = tc.get("/livez")
            self.assertEqual(resp.status_code, 200)
        else:
            ka_src = (REPO_ROOT / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
            self.assertIn('"/livez"', ka_src)

        # S5-10 & S5-13: Workflow has non-cancelling main, workflow_dispatch, schedule, and dependabot exists
        wf = (REPO_ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8")
        self.assertIn("workflow_dispatch:", wf)
        self.assertIn("schedule:", wf)
        self.assertIn("github.ref != 'refs/heads/main'", wf)
        self.assertTrue((REPO_ROOT / ".github/dependabot.yml").exists())

        # Secret scan negative control: planted dummy secret in scratch dir MUST fail
        with tempfile.TemporaryDirectory() as td:
            scratch = Path(td) / "leaked.py"
            scratch.write_text("".join(['KEY = "', "gsk", "_", "Z9y8X7w6V5u4T3s2R1q0P9", '"\n']), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts/secret_scan.py"), td],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            self.assertNotEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
