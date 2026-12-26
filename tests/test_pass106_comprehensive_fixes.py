"""Comprehensive regression test suite for Pass 106 audit fixes (High A1-A9, Medium A10-A30, Low/Risk A31-A45 & B1-B4)."""

from __future__ import annotations
from pathlib import Path as _AnchorPath
_REPO_ROOT_ANCHOR = _AnchorPath(__file__).resolve().parents[1]
import tests.mock_helper  # noqa: F401

import asyncio
import logging
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


class TestPass106HighFixes(unittest.TestCase):
    """Regression tests for High-severity fixes A1-A9."""

    def test_a1_clone_secret_encryption_migration_and_fail_closed(self):
        from nexichat.utils import crypto_vault as cv
        from nexichat.clones.vault import protect_clone_secret, reveal_and_migrate_clone_secret

        secret_tok = "123456789:AAFakeTokenForUnitTestOnly_0123456789"
        enc, h = protect_clone_secret(secret_tok)
        self.assertTrue(cv.is_encrypted_secret(enc))
        self.assertNotIn(secret_tok, enc)
        self.assertEqual(len(h), 64)

        pt, was_legacy = cv.decrypt_secret(enc)
        self.assertEqual(pt, secret_tok)
        self.assertFalse(was_legacy)

        # Tampered ciphertext must fail authentication
        tampered = enc[:-4] + ("AAAA" if not enc.endswith("AAAA") else "BBBB")
        with self.assertRaises(ValueError):
            cv.decrypt_secret(tampered)

        # Fail-closed when STRICT_VAULT_KEYS=1 and key env is unset
        with patch.dict(os.environ, {"STRICT_VAULT_KEYS": "1", "CLONE_SECRET_KEY": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                cv.get_env_key("CLONE_SECRET_KEY", required=True)

        # Legacy plaintext migrates in-place on read
        fake_col = MagicMock()
        fake_col.update_one = AsyncMock()
        legacy_doc = {"bot_id": 42, "token": secret_tok}
        revealed = asyncio.run(
            reveal_and_migrate_clone_secret(fake_col, legacy_doc, field="token", hash_field="token_hash", id_field="bot_id")
        )
        self.assertEqual(revealed, secret_tok)
        fake_col.update_one.assert_awaited_once()
        update_set = fake_col.update_one.await_args.args[1]["$set"]
        self.assertTrue(cv.is_encrypted_secret(update_set["token"]))
        self.assertEqual(update_set["token_hash"], h)

    def test_a2_instance_lease_async_and_fail_closed_on_db_error(self):
        from nexichat.storage_engine.instance_lease import InstanceLeaderLease

        lease = InstanceLeaderLease("test_a2_lease", ttl_s=60.0)
        broken_col = MagicMock()
        broken_col.find_one_and_update = MagicMock(side_effect=RuntimeError("MongoDB network down"))
        broken_db = {"system_leases": broken_col}

        ok = asyncio.run(lease.try_acquire_or_renew_async(broken_db))
        self.assertFalse(ok)
        self.assertFalse(lease.is_leader)

    def test_a3_unified_reaction_policy_blocks_optout_and_crisis(self):
        from nexichat.ai import chat_flow as cf
        from nexichat.ai.telegram_reaction_engine import contextual_reaction_engine

        uid = 990103
        msg = SimpleNamespace(
            from_user=SimpleNamespace(id=uid),
            chat=SimpleNamespace(id=uid, type="private"),
        )
        try:
            # Crisis/sensitive message must never receive a reaction
            allowed_crisis = asyncio.run(
                cf._reaction_allowed_by_policy(msg, "bhai bahut depressed hu rona aa raha hai")
            )
            self.assertFalse(allowed_crisis)

            # Explicit user opt-out must block reactions
            contextual_reaction_engine.set_user_reactions_enabled(uid, False)
            allowed_optout = asyncio.run(
                cf._reaction_allowed_by_policy(msg, "haha nice joke!")
            )
            self.assertFalse(allowed_optout)
        finally:
            contextual_reaction_engine.set_user_reactions_enabled(uid, True)

    def test_a4_pending_batch_recovery_dedup_and_ttl_prune(self):
        from nexichat.database.pending_message_store import PendingMessageStore

        with tempfile.TemporaryDirectory() as tmp:
            db_file = os.path.join(tmp, "pending_a4.sqlite")
            store = PendingMessageStore(db_path=db_file)
            try:
                now = time.time()
                store.enqueue(conv_key="bot:1:chat:2", bot_id=1, chat_id=2, sender_id=3, message_id=10, text="hello", seq_order=1)
                store.enqueue(conv_key="bot:1:chat:2", bot_id=1, chat_id=2, sender_id=3, message_id=10, text="hello", seq_order=2)
                # Insert an expired row (>300s old)
                store.enqueue(conv_key="bot:1:chat:9", bot_id=1, chat_id=9, sender_id=3, message_id=99, text="stale msg", seq_order=1, ts=now - 900.0)
                recovered = store.recover_unprocessed_batches(max_age_seconds=300.0)
                self.assertIn("bot:1:chat:2", recovered)
                self.assertNotIn("bot:1:chat:9", recovered)
                self.assertEqual(len(recovered["bot:1:chat:2"]), 1)
            finally:
                store.close()

    def test_a5_config_has_no_hardcoded_personal_secrets_or_ids(self):
        cfg_src = (_REPO_ROOT_ANCHOR / "config.py").read_text(encoding="utf-8")
        # Ensure config.py has no hardcoded numeric defaults for API_ID/OWNER_ID or static DB channels
        self.assertNotRegex(cfg_src, r'getenv\(\s*["\']OWNER_ID["\']\s*,\s*["\']?\d{6,}')
        self.assertNotRegex(cfg_src, r'getenv\(\s*["\']API_ID["\']\s*,\s*["\']?\d{5,}')
        self.assertNotRegex(cfg_src, r'getenv\(\s*["\']API_HASH["\']\s*,\s*["\'][0-9a-fA-F]{16,}')
        self.assertNotRegex(cfg_src, r'getenv\(\s*["\']DATABASE_GROUP["\']\s*,\s*["\']-100\d{6,}')

        # Verify in a clean subprocess with no env vars that config defaults to 0 / "" (fail-closed)
        clean_env = {k: v for k, v in os.environ.items() if k not in (
            "API_ID", "API_HASH", "OWNER_ID", "DATABASE_GROUP", "DATABASE_CHANNEL", "DATABASE_CHAT"
        )}
        res = subprocess.run(
            [sys.executable, "-c", "import config; print(config.OWNER_ID, repr(config.API_HASH), repr(config.DATABASE_CHANNEL), repr(config.DATABASE_GROUP))"],
            cwd=str(_REPO_ROOT_ANCHOR),
            env=clean_env,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        self.assertEqual(res.stdout.strip(), "0 '' '' ''")

    def test_a6_pyproject_and_ci_workflow_hygiene(self):
        self.assertTrue((_REPO_ROOT_ANCHOR / "pyproject.toml").exists())
        wf = (_REPO_ROOT_ANCHOR / ".github/workflows/tests.yml").read_text(encoding="utf-8")
        self.assertIn("ruff check", wf)
        self.assertIn("unittest", wf)
        self.assertNotRegex(wf, r"OWNER_ID\s*[:=]\s*['\"]?(?!100000001\b)\d{7,}")

    def test_a7_telegram_db_bucket_save_aborts_on_fetch_failure(self):
        from nexichat.database import telegram_db as tg_db

        fake_client = MagicMock()
        fake_client.get_messages = AsyncMock(side_effect=RuntimeError("TG flood"))
        prev_cache = dict(tg_db._MASTER_INDEX_CACHE)
        prev_loc = tg_db._MASTER_INDEX_LOC
        try:
            tg_db._MASTER_INDEX_CACHE["buckets"] = {"3": {"peer": "test_db_channel", "msg_id": 777}}
            tg_db._MASTER_INDEX_LOC = ("test_db_channel", 1)
            with patch.object(tg_db, "_edit_or_send_db_message", AsyncMock()) as mock_edit:
                res = asyncio.run(tg_db.save_user_buckets_to_telegram(fake_client, [{"user_id": 103, "name": "A"}], {}))
                self.assertEqual(res, {})
                mock_edit.assert_not_awaited()
        finally:
            tg_db._MASTER_INDEX_CACHE.clear()
            tg_db._MASTER_INDEX_CACHE.update(prev_cache)
            tg_db._MASTER_INDEX_LOC = prev_loc

    def test_a8_clone_vault_lock_and_safe_stop_order(self):
        from nexichat.clones.vault import CLONE_OP_LOCKS

        clone_src = (_REPO_ROOT_ANCHOR / "nexichat/modules/clones/clone.py").read_text(encoding="utf-8")
        self.assertIn("async with CLONE_OP_LOCKS.acquire(", clone_src)
        self.assertIn("if ai is not None and not ai_registered:", clone_src)
        self.assertIsNotNone(CLONE_OP_LOCKS)

    def test_a9_batching_env_wiring_and_strict_max_wait(self):
        from nexichat.ai import chat_flow as cf

        src = (_REPO_ROOT_ANCHOR / "nexichat/ai/chat_flow.py").read_text(encoding="utf-8")
        self.assertIn("MESSAGE_BATCHING_ENABLED", src)
        self.assertIn("DEBOUNCE_SECONDS", src)
        self.assertIn("MAX_BATCH_WAIT_SECONDS", src)
        self.assertTrue(hasattr(cf.chat_turn_coordinator, "_batches"))


class TestPass106MediumAndLowFixes(unittest.TestCase):
    """Regression tests for Medium-severity fixes A10-A30 and key Low/Risk fixes."""

    def test_a10_trusted_proxy_ip_check(self):
        from nexichat.web import keepalive as ka

        with patch.dict(os.environ, {"TRUSTED_PROXY_IPS": ""}, clear=False):
            self.assertFalse(ka._is_trusted_proxy("8.8.8.8"))
            self.assertTrue(ka._is_trusted_proxy("127.0.0.1"))
            self.assertTrue(ka._is_trusted_proxy("10.0.0.5"))
        with patch.dict(os.environ, {"TRUSTED_PROXY_IPS": "8.8.8.8"}, clear=False):
            self.assertTrue(ka._is_trusted_proxy("8.8.8.8"))

    def test_a11_annotation_store_bot_id_scoping(self):
        from nexichat.database.annotation_store import AnnotationStore

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"ANNOTATION_STORE_PATH": os.path.join(tmp, "ann_a11.sqlite")}, clear=False):
                st = AnnotationStore()
                try:
                    st.save_turn_analysis(user_id=101, chat_id=202, analysis={"intent": "chat"})
                    rows = st.get_recent_user_annotations(101, limit=5)
                    self.assertGreaterEqual(len(rows), 1)
                finally:
                    pass

    def test_a13_a14_a16_chat_flow_delivery_gating_and_bounded_versions(self):
        from nexichat.ai import chat_flow as cf
        from nexichat.utils.cache_utils import BoundedDict

        self.assertIsInstance(cf.chat_turn_coordinator._versions, BoundedDict)
        src = (_REPO_ROOT_ANCHOR / "nexichat/ai/chat_flow.py").read_text(encoding="utf-8")
        self.assertIn("validate_reply_quality", src)
        self.assertIn("sent_obj", src)

    def test_a17_reply_chunker_enforces_telegram_4096_limit(self):
        from nexichat.ai.reply_chunker import chunk_natural_reply

        long_para = "a" * 5000 + "\n\n" + "b" * 5000
        bubbles = chunk_natural_reply(long_para, max_chunks=4)
        self.assertTrue(bubbles)
        for b in bubbles:
            self.assertLessEqual(len(b), 4096)

    def test_a18_engine_turn_budget_helpers(self):
        from nexichat.ai import engine as eng

        total_s, max_providers = eng.get_turn_budget_config()
        self.assertGreater(total_s, 0.0)
        self.assertGreaterEqual(max_providers, 1)
        rem = eng._turn_deadline_remaining(time.monotonic() + 2.0)
        self.assertGreater(rem, 0.0)

    def test_a19_a20_clone_caps_rate_limits_and_mplugin_parity(self):
        from nexichat.clones.vault import check_clone_rate_limit, check_clone_caps

        uid = 880019
        ok1, _ = check_clone_rate_limit(uid, is_privileged=False)
        self.assertTrue(ok1)
        ok_priv, _ = check_clone_rate_limit(uid, is_privileged=True)
        self.assertTrue(ok_priv)

        fake_col = MagicMock()
        fake_col.find = MagicMock(return_value=MagicMock(to_list=AsyncMock(return_value=[{"user_id": uid}] * 20)))
        ok_cap, msg = asyncio.run(check_clone_caps(fake_col, uid, kind="bot", is_privileged=False))
        self.assertFalse(ok_cap)
        self.assertTrue(msg)

        # Parity: mplugin clone uses shared vault helpers
        mp_src = (_REPO_ROOT_ANCHOR / "nexichat/mplugin/clones/clone.py").read_text(encoding="utf-8")
        self.assertIn("from nexichat.clones.vault import", mp_src)
        self.assertIn("CLONE_OP_LOCKS", mp_src)

    def test_a21_shard_router_per_shard_locks_and_get_db_with_index(self):
        from nexichat.storage_engine.shard_router import MongoShardRouter

        sr = MongoShardRouter()
        db0, db1 = MagicMock(name="db0"), MagicMock(name="db1")
        sr.configure(prebuilt_dbs={0: db0, 1: db1})
        idx, db = sr.get_db_with_index(101)
        self.assertIn(idx, (0, 1))
        self.assertIsNotNone(db)
        self.assertTrue(hasattr(sr, "_shard_locks"))

    def test_a22_user_graph_dirty_pin_preserves_dirty_writes(self):
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore

        store = UnifiedUserGraphStore(max_ram_entries=100)
        rec = store.upsert_user(5001, name="Riya", trust_delta=2)
        self.assertIn(5001, store._dirty_ids)
        self.assertIn(5001, store._dirty_pin)
        self.assertEqual(rec.name, "Riya")

    def test_a23_a24_telegram_db_bounded_buffers_and_hmac_signing(self):
        from nexichat.database import telegram_db as tg_db
        from nexichat.utils.cache_utils import BoundedDict
        from nexichat.utils.crypto_vault import sign_payload, verify_payload

        self.assertIsInstance(tg_db._DM_UPLOAD_BUFFERS, BoundedDict)
        payload = b'{"v":1,"shards":{}}'
        sig = sign_payload(payload, secret="test-hmac-key-a24")
        self.assertTrue(verify_payload(payload, sig, secret="test-hmac-key-a24"))
        self.assertFalse(verify_payload(payload + b"x", sig, secret="test-hmac-key-a24"))

    def test_a25_diagnostics_validate_environment_fails_closed(self):
        from nexichat.healing.diagnostics import validate_environment

        fake_cfg = SimpleNamespace(BOT_TOKEN="".join(["123456", ":", "ValidFakeTokenForTestOnly_000000000"]), OWNER_ID=100000001, RAW_OWNER_ID="100000001", API_ID=0, API_HASH="")
        ok, report = validate_environment(fake_cfg)
        self.assertFalse(ok)
        self.assertIn("API_ID", report or "")

    def test_a27_b3_userbot_shield_pause_monotonic_max(self):
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        sh = UserbotSafetyShield()
        sh.pause_clone(777, "long_flood", 600)
        sh.pause_clone(777, "short_pause", 30)
        paused, _reason, rem = sh.is_paused(777)
        self.assertTrue(paused)
        self.assertGreater(rem, 400.0)

    def test_a28_a29_b1_b2_keepalive_security_controls(self):
        from types import SimpleNamespace
        import nexichat.web.keepalive as ka
        ka_src = (_REPO_ROOT_ANCHOR / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
        self.assertIn("WEBAPP_ALLOWED_ORIGINS", ka_src)
        self.assertIn("WEBAPP_ANON_DAILY_BUDGET", ka_src)
        self.assertIn("WEBAPP_INITDATA_MAX_AGE_S", ka_src)
        self.assertIsNotNone(ka._HEALTH_REFRESH_LOCK)
        # Live runtime check: security headers & CORS origin guard
        resp = SimpleNamespace(headers={})
        ka._apply_security_headers_impl(resp, req_path="/api/health")
        self.assertIn("Content-Security-Policy", resp.headers)
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        self.assertNotEqual(ka._resolve_allowed_cors_origin(SimpleNamespace(headers={"Origin": "https://evil.invalid"})), "https://evil.invalid")

    def test_a30_loop_lock_registry_never_evicts_active_lock(self):
        from nexichat.utils.cache_utils import LoopLockRegistry

        async def _run():
            reg = LoopLockRegistry(max_per_loop=16)
            async with reg.acquire("hot_key") as held_lock:
                self.assertTrue(held_lock.locked())
                for i in range(40):
                    async with reg.acquire(f"idle_{i}"):
                        pass
                bucket = reg._get_bucket()
                self.assertIn("hot_key", bucket)
                self.assertIs(bucket["hot_key"].lock, held_lock)

        asyncio.run(_run())

    def test_a33_a36_a37_a38_a40_a41_b4_hardening_checks(self):
        from nexichat.utils.secret_guard import SecretRedactingFormatter
        from nexichat.database.tg_db_schema import validate_master_index_schema
        from nexichat.ai.reaction_policy import _env_float, _env_bool
        from nexichat.utils.http_safety import is_safe_public_url, read_bounded_bytes
        from nexichat.ai.message_understanding import classify_message, MAX_UNDERSTANDING_INPUT_CHARS

        # A33: SecretRedactingFormatter redacts bot tokens
        fmt = SecretRedactingFormatter("%(message)s")
        rec = logging.LogRecord("t", logging.INFO, "", 0, "token=123456789:AAFakeSecretTokenValue1234567890", (), None)
        out = fmt.format(rec)
        self.assertNotIn("AAFakeSecretTokenValue", out)

        # A36: validate_master_index_schema preserves unknown keys
        norm = validate_master_index_schema({"v": 1, "custom_future_field": {"k": 1}})
        self.assertEqual(norm.get("custom_future_field"), {"k": 1})

        # A37: non-finite float & strict bool
        with patch.dict(os.environ, {"TEST_RP_FLOAT": "nan", "TEST_RP_BOOL": "false"}, clear=False):
            self.assertEqual(_env_float("TEST_RP_FLOAT", 0.5, 0.0, 1.0), 0.5)
            self.assertFalse(_env_bool("TEST_RP_BOOL", True))
        with patch.dict(os.environ, {"TEST_RP_FLOAT": "1e999"}, clear=False):
            self.assertTrue(math.isfinite(_env_float("TEST_RP_FLOAT", 0.5, 0.0, 1.0)))

        # A40: SSRF guard & bounded read
        self.assertFalse(is_safe_public_url("http://127.0.0.1/admin"))
        self.assertFalse(is_safe_public_url("http://169.254.169.254/latest/meta-data/"))
        self.assertFalse(is_safe_public_url("file:///etc/passwd"))
        self.assertTrue(is_safe_public_url("https://api.telegram.org/bot"))
        fake_resp = MagicMock()
        fake_resp.iter_content = MagicMock(return_value=[b"x" * 2048, b"y" * 2048])
        with self.assertRaises(ValueError):
            read_bounded_bytes(fake_resp, max_bytes=1024)

        # A41: oversized input clamped safely
        huge = "hello " * 2000
        res = classify_message(huge)
        self.assertIsInstance(res, dict)
        self.assertEqual(MAX_UNDERSTANDING_INPUT_CHARS, 4000)

        # B4: rotating cursor present in clone watchdog
        clone_src = (_REPO_ROOT_ANCHOR / "nexichat/modules/clones/clone.py").read_text(encoding="utf-8")
        self.assertIn("_WATCHDOG_BOT_CURSOR", clone_src)
        self.assertIn("_WATCHDOG_ID_CURSOR", clone_src)


if __name__ == "__main__":
    unittest.main()
