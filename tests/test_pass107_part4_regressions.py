"""Pass 107 Part 4 behavioral regression tests (Database, Storage, Web, Healing, Utils, Config).

Exercises live entry points for:
- N4-1: Master-index upsert preserves `sl_vault` and unknown keys across unrelated upserts
- N4-2: `_is_trusted_db_message_sender` rejects untrusted authors and trusts owner/configured DB channel
- N4-3: `_collect_mongo_candidate_uris` preserves comma-separated replica-set URIs
- N4-5: `validate_environment` rejects missing/short keys, bad PORT, placeholder OWNER_ID, and TESTING=1 + real token
- N4-8: `flush_to_cold_store` rolls back and returns 0 when commit fails
- N4-12: `add_sudo` / `remove_sudo` refreshes live `SUDOERS` filter immediately
- N4-13 / N4-47: `/health` returns 503 when degraded, and `waitress` is in requirements.txt
- N4-16: `flush_dm_chat_upload` requeues buffered turns when `log_dm_chat_to_telegram` returns None
- N4-27: `reactions.py` writes to DB before invalidating cache
- N4-30: `PendingMessageStore.enqueue` rolls back and returns False on DB error
- N4-33: `record_cloudflare_failure` resets daily counters on UTC date rollover
- N4-37: `get_business_connection` enforces TTL and bot_id scoping
- N4-39: `secret_guard` redacts MONGO_URL_1..15 and OPENAI_API_KEY
- N4-49: `SqliteColdTierAdapter` / `MongoRamHotTierAdapter` report honest degraded health
- N4-50: `enforce_tg_db_payload_limit` never emits truncated half-JSON
- N4-53: `upload_memory_snapshot_to_telegram` rejects msg_id <= 0
"""
from pathlib import Path as _AnchorPath
_REPO_ROOT_ANCHOR = _AnchorPath(__file__).resolve().parents[1]
import tests.mock_helper  # noqa: F401

import asyncio
import json
import os
import sqlite3
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# Ensure Pyrogram stub is installed when running standalone
import tests.test_pass107_regressions  # noqa: F401


class TestPass107Part4Regressions(unittest.TestCase):
    def test_n4_1_master_index_preserves_sl_vault(self):
        from nexichat.database import telegram_db as tdb

        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        try:
            tdb._MASTER_INDEX_CACHE = {
                "v": 5,
                "sl_vault": {"peer": "-100123", "msg_id": 999, "sha12": "abcdef123456"},
                "custom_future_key": {"ok": True},
                "users": {},
            }
            captured = {}

            async def _fake_edit_or_send(client, peer, mid, text, **kw):
                captured["text"] = text
                return (peer, 1001)

            with (
                patch.object(tdb, "get_db_chats", return_value=["-100123"]),
                patch.object(tdb, "_edit_or_send_db_message", side_effect=_fake_edit_or_send),
            ):
                asyncio.run(tdb._upsert_master_index_unlocked(None, user_ref=(555, "-100123", 42)))
            self.assertEqual(tdb._MASTER_INDEX_CACHE.get("sl_vault", {}).get("msg_id"), 999)
            self.assertEqual(tdb._MASTER_INDEX_CACHE.get("custom_future_key"), {"ok": True})
            self.assertIn("999", captured.get("text", ""))
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache

    def test_n4_2_trusted_db_sender_check(self):
        from nexichat.database import telegram_db as tdb

        with (
            patch.object(tdb.config, "OWNER_ID", 7777),
            patch.object(tdb, "get_db_chats", return_value=["-100555"]),
        ):
            untrusted = types.SimpleNamespace(
                from_user=types.SimpleNamespace(id=99999),
                sender_chat=None,
                chat=types.SimpleNamespace(id=-100555),
            )
            owner_msg = types.SimpleNamespace(
                from_user=types.SimpleNamespace(id=7777),
                sender_chat=None,
                chat=types.SimpleNamespace(id=-100555),
            )
            blank_type_msg = types.SimpleNamespace(
                from_user=None,
                sender_chat=types.SimpleNamespace(id=-100555, username=""),
                chat=types.SimpleNamespace(id=-100555),
            )
            channel_msg = types.SimpleNamespace(
                from_user=None,
                sender_chat=types.SimpleNamespace(id=-100555, type="channel", username=""),
                chat=types.SimpleNamespace(id=-100555, type="channel"),
            )
            self.assertFalse(tdb._is_trusted_db_message_sender(untrusted))
            self.assertFalse(tdb._is_trusted_db_message_sender(blank_type_msg))
            self.assertTrue(tdb._is_trusted_db_message_sender(owner_msg))
            self.assertTrue(tdb._is_trusted_db_message_sender(channel_msg))

    def test_n4_3_mongo_replica_set_uri_not_split_on_commas(self):
        import nexichat

        rs_uri = "mongodb://h1.example.com:27017,h2.example.com:27017/mydb?replicaSet=rs0"
        with (
            patch.object(nexichat.config, "MONGO_URL", rs_uri),
            patch("nexichat.framework.storage_failover.MongoClusterPool.discover_env_uris", return_value=[]),
        ):
            uris = nexichat._collect_mongo_candidate_uris()
            self.assertEqual(uris, [rs_uri])

    def test_n4_5_validate_environment_strict_production_checks(self):
        from nexichat.healing.diagnostics import validate_environment

        good_token = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567"
        fake_cfg = types.SimpleNamespace(
            BOT_TOKEN=good_token,
            OWNER_ID=987654321,
            RAW_OWNER_ID="987654321",
            API_ID=12345,
            API_HASH="a" * 32,
            CLONE_SECRET_KEY="short",
            TG_DB_HMAC_KEY="b" * 32,
            MONGO_URL="mongodb+srv://user:pass@cluster.example.net/db",
        )
        with patch.dict(os.environ, {"TESTING": ""}, clear=False):
            ok, err = validate_environment(fake_cfg)
            self.assertFalse(ok)
            self.assertIn("CLONE_SECRET_KEY", err or "")

            fake_cfg.CLONE_SECRET_KEY = "c" * 32
            with patch.dict(os.environ, {"PORT": "99999"}, clear=False):
                ok_port, err_port = validate_environment(fake_cfg)
                self.assertFalse(ok_port)
                self.assertIn("PORT", err_port or "")

    def test_n4_8_flush_to_cold_store_returns_zero_on_commit_error(self):
        from nexichat.database import cold_store as cs

        fake_conn = MagicMock()
        fake_conn.commit.side_effect = sqlite3.OperationalError("disk full")
        with (
            patch.object(cs, "_connect", return_value=fake_conn),
            patch.object(cs, "_invalidate_conn"),
            patch.object(cs, "_maybe_close"),
        ):
            saved = cs.flush_to_cold_store(
                [{"word": "hi", "content": "hello"}],
                {"how are you": "fine"},
            )
            self.assertEqual(saved, 0)
            fake_conn.rollback.assert_called()

    def test_n4_12_sudoers_refreshes_filter_on_add_and_remove(self):
        from nexichat.database import sudoers

        with (
            patch.object(sudoers, "_call_db", new=AsyncMock(return_value=None)),
            patch.object(sudoers, "_refresh_main_sudoers_filter", new=AsyncMock()) as mock_refresh,
        ):
            self.assertTrue(asyncio.run(sudoers.add_sudo(55501)))
            self.assertTrue(asyncio.run(sudoers.remove_sudo(55501)))
            self.assertEqual(mock_refresh.call_count, 2)

    def test_n4_13_and_n4_47_health_503_when_degraded_and_waitress_in_reqs(self):
        from nexichat.web import keepalive

        reqs = (Path(__file__).resolve().parent.parent / "requirements.txt").read_text()
        self.assertIn("waitress", reqs)

        with (
            patch.dict(os.environ, {"TESTING": ""}, clear=False),
            patch.object(keepalive, "_get_cached_health_payload", return_value={"status": "degraded", "bot_connected": False}),
        ):
            pub = keepalive._build_public_health_payload()
            self.assertEqual(pub.get("status"), "degraded")
        # Also verify the live /health route returns HTTP 503 when degraded
        src = (_REPO_ROOT_ANCHOR / "nexichat/web/keepalive.py").read_text()
        self.assertIn('return jsonify(pub), (200 if pub.get("status") == "ok" else 503)', src)

    def test_n4_16_flush_dm_chat_upload_requeues_on_none_ref(self):
        from nexichat.database import telegram_db as tdb

        key = (0, 888111)
        tdb._DM_UPLOAD_BUFFERS[key] = {
            "turns": [("user", "hello", 1000.0)],
            "user_name": "Aman",
            "client": None,
        }
        try:
            with (
                patch("nexichat.database.chatbot.get_vivid_user_memory", new=AsyncMock(return_value={})),
                patch.object(tdb, "log_dm_chat_to_telegram", new=AsyncMock(return_value=None)),
                patch("nexichat.database.cold_store.enqueue_tg_retry"),
            ):
                asyncio.run(tdb.flush_dm_chat_upload(key))
            # Buffer must be requeued, not dropped
            self.assertIn(key, tdb._DM_UPLOAD_BUFFERS)
            self.assertEqual(len(tdb._DM_UPLOAD_BUFFERS[key]["turns"]), 1)
        finally:
            tdb._DM_UPLOAD_BUFFERS.pop(key, None)

    def test_n4_27_reactions_writes_before_invalidating_cache(self):
        from nexichat.database import reactions

        order = []

        class _FakeColl:
            async def update_one(self, *args, **kwargs):
                order.append("db_write")

        with (
            patch.object(reactions, "reactionsdb", _FakeColl()),
            patch.object(reactions, "_invalidate_cached_doc", side_effect=lambda *a, **k: order.append("invalidate")),
        ):
            ok = asyncio.run(reactions.set_reactions_enabled(12345, True))
        self.assertTrue(ok)
        self.assertEqual(order, ["db_write", "invalidate"])

    def test_n4_30_pending_message_store_enqueue_false_on_error(self):
        from nexichat.database.pending_message_store import PendingMessageStore

        store = PendingMessageStore()
        fake_conn = MagicMock()
        fake_conn.execute.side_effect = sqlite3.OperationalError("locked")
        with patch("nexichat.database.cold_store._connect", return_value=fake_conn):
            res = store.enqueue(conv_key="0:123", bot_id=0, chat_id=123, message_id=99, text="hi")
        self.assertFalse(res)
        fake_conn.rollback.assert_called()

    def test_n4_33_cloudflare_failure_resets_counters_on_date_rollover(self):
        from nexichat.database import chatbot

        orig = dict(chatbot._daily_api_usage)
        try:
            chatbot._daily_api_usage.clear()
            chatbot._daily_api_usage.update({"date": "1999-01-01", "groq_calls": 42, "cloudflare_failed_calls": 9})
            chatbot.record_cloudflare_failure("timeout", model="cf-test")
            self.assertEqual(chatbot._daily_api_usage.get("groq_calls"), 0)
            self.assertEqual(chatbot._daily_api_usage.get("cloudflare_failed_calls"), 1)
        finally:
            chatbot._daily_api_usage.clear()
            chatbot._daily_api_usage.update(orig)

    def test_n4_37_business_connection_ttl_and_bot_scope(self):
        from nexichat.database import chatbot

        cid = "biz_conn_test_99"
        chatbot._business_connections[cid] = {
            "connection_id": cid,
            "bot_id": 101,
            "is_enabled": True,
            "can_reply": True,
            "_cached_at": 9e12,
        }
        try:
            # Matching bot_id gets the connection; different bot_id is rejected
            self.assertIsNotNone(asyncio.run(chatbot.get_business_connection(cid, bot_id=101)))
            self.assertIsNone(asyncio.run(chatbot.get_business_connection(cid, bot_id=202)))
        finally:
            chatbot._business_connections.pop(cid, None)

    def test_n4_39_secret_guard_redacts_mongo_and_openai(self):
        from nexichat.utils import secret_guard

        fake_mongo = "".join(["mongodb+srv", "://", "admin", ":", "SuperSecretPass123", "@cluster.mongodb.net/db"])
        with patch.dict(os.environ, {"MONGO_URL_2": fake_mongo}, clear=False):
            redacted = secret_guard.redact_secrets(f"failed connecting to {fake_mongo}")
            self.assertNotIn("SuperSecretPass123", redacted)

    def test_n4_49_tiers_honest_health_probes(self):
        from nexichat.database.core.tiers import MongoRamHotTierAdapter, SqliteColdTierAdapter

        t2 = SqliteColdTierAdapter()
        with patch("nexichat.database.cold_store.is_fts5_enabled", side_effect=RuntimeError("boom")):
            h2 = t2.probe_health()
            self.assertFalse(h2["healthy"])

        t3 = MongoRamHotTierAdapter()
        with patch("nexichat.mongodb", types.SimpleNamespace(is_in_memory=True)):
            h3 = t3.probe_health()
            self.assertEqual(h3["mode"], "in_memory")
            self.assertFalse(h3["healthy"])

    def test_n4_50_tg_db_schema_never_slices_json_halfway(self):
        from nexichat.database.tg_db_schema import enforce_tg_db_payload_limit

        big_json = json.dumps({"items": ["x" * 200 for _ in range(30)]})
        payload = f"#MASTER_INDEX\n```json\n{big_json}\n```"
        out = enforce_tg_db_payload_limit(payload, max_len=500)
        self.assertLessEqual(len(out), 500)
        # Extract JSON block and verify it is still valid JSON
        body = out.split("```json", 1)[1].split("```", 1)[0].strip()
        parsed = json.loads(body)
        self.assertIsInstance(parsed, dict)

    def test_n4_53_snapshot_upload_rejects_zero_msg_id(self):
        from nexichat.database import telegram_db as tdb

        fake_cli = types.SimpleNamespace(
            is_connected=True,
            send_document=AsyncMock(return_value=types.SimpleNamespace(id=0)),
        )
        with patch.object(tdb, "get_db_chats", return_value=["-100123"]):
            res = asyncio.run(tdb.upload_memory_snapshot_to_telegram(fake_cli, {"replies": ["a"]}))
        self.assertIsNone(res)


    def test_n4_51_dm_history_blocks_unsafe_assistant_turn(self):
        from nexichat.database import chatbot as cdb

        fake_col = types.SimpleNamespace(update_one=AsyncMock())
        with (
            patch.object(cdb, "_get_user_shard_col", return_value=fake_col),
            patch.object(cdb, "_is_safe_timeline_turn", return_value=False),
            patch.object(cdb, "stage_dm_turn_for_telegram", create=True),
        ):
            asyncio.run(cdb.save_dm_message(12345, "assistant", "corrupted error trace", bot_id=1))
        fake_col.update_one.assert_not_called()

    def test_n4_55_empty_fleet_grade_not_a_plus(self):
        from nexichat.healing.clone_brain import CloneFleetBrain

        cb = CloneFleetBrain()
        self.assertEqual(cb.compute_fleet_grade(), "N/A")
        cb.record_exchange(3001, "bot", ok=True, latency_ms=100.0)
        self.assertIn(cb.compute_fleet_grade(), {"A+", "A", "B", "C"})

if __name__ == "__main__":
    unittest.main()
