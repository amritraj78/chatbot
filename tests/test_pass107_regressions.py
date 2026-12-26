from pathlib import Path
"""Pass 107 live-path behavioral regression tests covering Critical, High, and Medium fixes."""
import asyncio
import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from tests.mock_helper import setup_mocks

setup_mocks()


class TestPass107BehavioralRegressions(unittest.TestCase):
    """Live-path behavioral tests (no source-substring or hasattr-only assertions)."""

    def test_crypto_vault_nxe2_roundtrip_and_tamper_rejection(self):
        from nexichat.utils import crypto_vault as cv

        with patch.dict(os.environ, {"CLONE_SECRET_KEY": "".join(["test-pass107-", "vault-secret-key-32chars!"])}, clear=False):
            ct = cv.encrypt_secret("123456:AAH_test_bot_token_secret")
            self.assertTrue(ct.startswith("enc:v1:"))
            pt, was_enc = cv.decrypt_secret(ct)
            self.assertFalse(was_enc)
            self.assertEqual(pt, "123456:AAH_test_bot_token_secret")

            # Tampering with ciphertext must fail closed
            tampered = ct[:-2] + ("AA" if not ct.endswith("AA") else "BB")
            with self.assertRaises(ValueError):
                cv.decrypt_secret(tampered)

            # Binary snapshot encrypt/decrypt roundtrip (A24)
            raw = b'{"qa": [{"q": "hi", "a": "hello"}]}'
            enc_bytes = cv.encrypt_bytes(raw)
            self.assertTrue(enc_bytes.startswith(b"NXE2"))
            dec_bytes, was_bin_enc = cv.decrypt_bytes(enc_bytes)
            self.assertTrue(was_bin_enc)
            self.assertEqual(dec_bytes, raw)

    def test_testing_mode_blocks_real_prod_credentials(self):
        from nexichat.healing.diagnostics import validate_environment

        # Non-placeholder realistic production token format
        fake_cfg = SimpleNamespace(
            API_ID=29481723,
            API_HASH="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
            BOT_TOKEN="7812345678:AAGx9KpLmNqRsTuVwXyZ1234567890AbCdEf",
            OWNER_ID=987654321,
            MONGO_URL="mongodb+srv://user:pass@cluster.mongodb.net/db",
        )
        with patch.dict(os.environ, {"TESTING": "1"}, clear=False):
            ok, report = validate_environment(fake_cfg)
            self.assertFalse(ok)
            self.assertIn("TESTING", report)

    def test_http_safety_strict_ip_and_validate_outbound_url(self):
        from nexichat.utils.http_safety import is_safe_public_url, validate_outbound_url

        for bad in (
            "http://127.0.0.1/admin",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/secret",
            "http://[::ffff:127.0.0.1]/secret",
            "http://2130706433/decimal-loopback",
            "http://0x7f000001/hex-loopback",
            "file:///etc/passwd",
        ):
            self.assertFalse(is_safe_public_url(bad), f"Must block {bad}")
            with self.assertRaises(ValueError):
                validate_outbound_url(bad)

        self.assertEqual(validate_outbound_url("https://api.telegram.org/bot"), "https://api.telegram.org/bot")

    def test_bounded_dict_setdefault_update_and_loop_lock_acquire(self):
        from nexichat.utils.cache_utils import BoundedDict, LoopLockRegistry

        bd = BoundedDict(max_size=2)
        bd.setdefault("a", 1)
        bd.update({"b": 2, "c": 3})
        self.assertEqual(len(bd), 2)
        self.assertNotIn("a", bd)
        self.assertIn("c", bd)

        reg = LoopLockRegistry(max_per_loop=2)

        async def _run():
            async with reg.acquire("k1"):
                async with reg.acquire("k2"):
                    async with reg.acquire("k3"):
                        return True

        self.assertTrue(asyncio.run(_run()))

    def test_instance_lease_monotonic_and_fail_closed_on_mongo_error(self):
        from nexichat.storage_engine.instance_lease import InstanceLeaderLease

        lease = InstanceLeaderLease(ttl_s=60.0)
        broken_db = MagicMock()
        broken_db.is_in_memory = False
        broken_db.instance_leases.find_one_and_update.side_effect = RuntimeError("mongo down")

        won = lease.try_acquire_or_renew(broken_db)
        self.assertFalse(won)
        self.assertFalse(lease.is_leader)

    def test_keepalive_csp_nonce_future_auth_date_tts_401_and_anon_budget_refund(self):
        from nexichat.web import keepalive as ka

        class _FakeResp:
            def __init__(self):
                self.headers = {}

        r = _FakeResp()
        ka._apply_security_headers_impl(r, "/webapp", csp_nonce="nonce123")
        csp = r.headers.get("Content-Security-Policy", "")
        self.assertIn("'nonce-nonce123'", csp)
        script_part = csp.split("script-src")[1].split(";")[0]
        self.assertNotIn("'unsafe-inline'", script_part)

        # Future auth_date (>30s ahead) must be rejected (N4-26)
        tok = "999999:AAtest_secret_token_value"
        future_ts = str(int(time.time()) + 120)
        user_json = json.dumps({"id": 555111, "first_name": "Tester"})
        pairs = {"auth_date": future_ts, "user": user_json}
        dcs = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        sk = hmac.new(b"WebAppData", tok.encode(), hashlib.sha256).digest()
        h = hmac.new(sk, dcs.encode(), hashlib.sha256).hexdigest()
        init_data = f"auth_date={future_ts}&user={user_json}&hash={h}"
        uid, _ = ka._verify_telegram_webapp_user(init_data, tok)
        self.assertIsNone(uid)

        # TTS enabled requires verified auth (N4-13)
        with patch.object(ka, "WEBAPP_TTS_ENABLED", True):
            audio, err, status = ka._build_webapp_tts_payload("hello", "", tok)
            self.assertIsNone(audio)
            self.assertEqual(status, 401)

        # Anon daily budget refund restores count (N4-26)
        with ka._ANON_DAILY_BUDGET_LOCK:
            ka._ANON_DAILY_BUDGET_STATE["day"] = ""
            ka._ANON_DAILY_BUDGET_STATE["count"] = 0
        with patch.dict(os.environ, {"WEBAPP_ANON_DAILY_BUDGET": "1"}, clear=False):
            self.assertTrue(ka._consume_anon_daily_budget())
            self.assertFalse(ka._consume_anon_daily_budget())
            ka._refund_anon_daily_budget()
            self.assertTrue(ka._consume_anon_daily_budget())

    def test_security_evolution_exact_domain_matching(self):
        from nexichat.healing import security_evolution as se

        se.learn_security_threat("scam", "free crypto https://badphish.example/login")
        se.learn_security_threat("scam", "free crypto https://badphish.example/login2")
        self.assertTrue(se.is_known_learned_threat("check https://sub.badphish.example/win"))
        self.assertFalse(se.is_known_learned_threat("check https://notbadphish.example/safe"))

    def test_nightly_quota_distiller_dst_aware_pt_window(self):
        from nexichat.healing.nightly_quota_distiller import detect_pre_reset_window

        # During PDT (July, UTC-7), 06:35 UTC == 23:35 PDT -> triggers gemini_pt_reset
        july_utc = datetime(2026, 7, 15, 6, 35, tzinfo=timezone.utc)
        self.assertEqual(detect_pre_reset_window(july_utc), "pt_midnight")
        # During PST (January, UTC-8), 07:35 UTC == 23:35 PST -> triggers gemini_pt_reset
        jan_utc = datetime(2026, 1, 15, 7, 35, tzinfo=timezone.utc)
        self.assertEqual(detect_pre_reset_window(jan_utc), "pt_midnight")

    def test_chat_flow_fail_closed_reactions_and_business_messages(self):
        from nexichat.ai import chat_flow as cf

        # Fail-closed business message check when connection is unknown (N3-6)
        fake_client = SimpleNamespace(me=SimpleNamespace(id=100))
        msg = SimpleNamespace(
            business_connection_id="unknown_bc_999",
            from_user=SimpleNamespace(id=12345),
            chat=SimpleNamespace(id=12345),
        )
        ok = asyncio.run(cf.should_process_business_message(fake_client, msg))
        self.assertFalse(ok)

        # Reaction policy fail-closed on exception (A3)
        with patch("nexichat.ai.reaction_policy.load_reaction_policy", side_effect=RuntimeError("boom")):
            fake_msg = SimpleNamespace(chat=SimpleNamespace(id=12345), from_user=SimpleNamespace(id=12345))
            allowed = asyncio.run(cf._reaction_allowed_by_policy(fake_msg, "hi", is_group=False))
            self.assertFalse(allowed)

    def test_vault_fail_closed_caps_and_reply_scrubbing(self):
        from nexichat.clones import vault

        broken_col = MagicMock()
        broken_col.find.side_effect = RuntimeError("db down")
        ok, msg = asyncio.run(vault.check_clone_caps(broken_col, user_id=42, kind="bot"))
        self.assertFalse(ok)
        self.assertTrue(bool(msg))

        reply_msg = SimpleNamespace(delete=AsyncMock())
        cmd_msg = SimpleNamespace(delete=AsyncMock(), reply_to_message=reply_msg)
        asyncio.run(vault.scrub_credential_message(cmd_msg))
        cmd_msg.delete.assert_awaited_once()
        reply_msg.delete.assert_awaited_once()

    def test_auth_key_duplicated_is_not_fatal_clone_deletion(self):
        from nexichat.modules.clones import clone as mod_clone

        self.assertNotIn("AUTH_KEY_DUPLICATED", mod_clone._FATAL_CLONE_SESSION_TOKENS)

    def test_telegram_db_parse_dm_chat_block_strict_userid_and_zero_fallback_ts(self):
        from nexichat.database.telegram_db import parse_dm_chat_block

        bad = "#DATABASE #DM_CHAT\nUserID: not_a_number\nDate: bad_date\nTranscript:\nUser: hi"
        self.assertIsNone(parse_dm_chat_block(bad))

        good = "#DATABASE #DM_CHAT\nUserID: 5551234\nDate: bad_date\nTranscript:\nUser: hello\nAnshika: hi"
        parsed = parse_dm_chat_block(good)
        self.assertIsNotNone(parsed)
        self.assertEqual(int(parsed["user_id"]), 5551234)
        self.assertEqual(parsed["ts"], 0.0)

    def test_instagram_bot_encrypted_session_and_fail_closed_seed(self):
        from nexichat.integrations.instagram_bot import InstagramUserbot

        with tempfile.TemporaryDirectory() as td:
            sess_path = os.path.join(td, "ig_sess.json")
            with patch.dict(os.environ, {"CLONE_SECRET_KEY": "".join(["test-ig-key-", "pass107-32chars-long!"])}, clear=False):
                ub = InstagramUserbot(username="tester", password="pw", poll_interval=0.02)
                ub.session_file = sess_path
                fake_cli = SimpleNamespace(settings={"cookie": "c=1", "uuid": "u1"})
                ub.save_session_callback(fake_cli)
                raw_disk = Path(sess_path).read_text(encoding="utf-8")
                self.assertIn("enc:v1:", raw_disk)
                self.assertNotIn("c=1", raw_disk)
                loaded = ub.load_cached_settings()
                self.assertEqual(loaded["cookie"], "c=1")

                # Fail-closed seed returns False on inbox error
                ub.client = MagicMock()
                ub.client.get_inbox_threads.side_effect = RuntimeError("network")
                self.assertFalse(asyncio.run(ub._seed_existing_messages()))
                self.assertFalse(ub._seeded)

    def test_api_usage_zero_quota_floor(self):
        import config
        from nexichat.database.chatbot import get_api_usage_stats

        with patch.object(config, "GROQ_API_KEYS", [], create=True), patch.object(
            config, "GROQ_API_KEY", "", create=True
        ):
            stats = asyncio.run(get_api_usage_stats())
            self.assertEqual(stats["groq_quota"], 0)
            self.assertEqual(stats["groq_used_pct"], 0.0)

    def test_a17_reply_chunker_cap_and_formatting_no_silent_drop(self):
        from nexichat.ai.reply_chunker import chunk_natural_reply
        from nexichat.ai.social_intelligence_v4 import apply_formatting_preferences

        chunks = chunk_natural_reply("one || two || three || four || five", max_chunks=3)
        self.assertLessEqual(len(chunks), 3)
        self.assertIn("five", " ".join(chunks))

        six_sents = "S1. S2. S3. S4. S5. S6."
        as_list = apply_formatting_preferences(six_sents, format_pref="list")
        self.assertIn("S6.", as_list)
        as_para = apply_formatting_preferences("- line1\n- line2", format_pref="paragraph")
        self.assertEqual(as_para, "line1 line2")

    def test_a20_safe_edit_text_fallback_when_msg_falsy(self):
        from nexichat.utils.tg_compat import safe_edit_text

        fallback = SimpleNamespace(reply_text=AsyncMock(return_value="sent_via_fallback"))
        res = asyncio.run(safe_edit_text(None, "Heads!", fallback_message=fallback))
        self.assertEqual(res, "sent_via_fallback")
        fallback.reply_text.assert_awaited_once()

    def test_a38_and_a45_temporal_formality_and_defensive_ids(self):
        from nexichat.ai.epistemic_temporal_v4 import evaluate_knowledge_confidence, resolve_temporal_reference
        from nexichat.ai.message_understanding import validate_tag_envelope
        from nexichat.ai.social_intelligence_v4 import _FORMAL_ADDR_RE

        # A38: "aaj kal" must not resolve as today; bare "sir" must not force permanent formal mode
        self.assertFalse(resolve_temporal_reference("aaj kal bahut garmi hai").get("resolved"))
        self.assertIsNone(_FORMAL_ADDR_RE.search("thanks sir for the help"))
        self.assertIsNotNone(_FORMAL_ADDR_RE.search("please aap bol ke baat karo"))

        # A45: non-numeric IDs don't crash validate_tag_envelope; empty dict matches don't verify knowledge
        env = validate_tag_envelope({"message_id": "abc", "chat_id": "xyz", "sender_id": "bad"})
        self.assertEqual(env["message_id"], 0)
        self.assertEqual(env["chat_id"], 0)
        self.assertEqual(env["sender_id"], 0)
        conf = evaluate_knowledge_confidence("capital of France", retrieved_facts=[{"score": 0.1}])
        self.assertNotEqual(conf["status"], "verified")


if __name__ == "__main__":
    unittest.main()
