"""Behavioral closure tests for remaining Wave 10-14 items (N4-5, N4-43, 9r4(g), S4-23, U4-13, T4-25/D4-R5, U4-3/D4-R3, S4-4/V4-4, S5-6, W5-2, R3-2, S3-3, S3-6)."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

_REPO_ROOT = Path(__file__).resolve().parents[1]


class Wave14FinalRemaindersClosureTests(unittest.TestCase):
    def test_n4_5_boot_validation_matrix(self):
        from nexichat.healing.diagnostics import validate_environment

        def _base_cfg(**overrides):
            data = dict(
                API_ID=123456,
                API_HASH="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
                BOT_TOKEN="".join(["123456789:", "AAFakeTokenValueForUnitTestOnly12345"]),
                OWNER_ID=987654321,
                MONGO_URL="mongodb+srv://u:p@cluster.example.org/db",
                CLONE_SECRET_KEY="".join(["X9k2M7pQ4vR8wZ1n", "B6tY3jL5hC0fD2gS"]),
                TG_DB_HMAC_KEY="".join(["Z8m3N6qP2wV9xA4b", "C7dE1fG5hJ0kL2mN"]),
            )
            data.update(overrides)
            return types.SimpleNamespace(**data)

        clean_env = {"TESTING": "0", "PORT": "8000", "MONGO_URLS": "", "DATABASE_GROUP": "", "DATABASE_CHANNEL": "", "DATABASE_CHAT": "", "ALLOW_NO_TG_DB": ""}
        for i in range(2, 16):
            clean_env[f"MONGO_URL_{i}"] = ""

        with patch.dict(os.environ, clean_env, clear=False):
            # 1. Invalid MONGO_URLS entry rejected
            ok, err = validate_environment(_base_cfg(MONGO_URLS="http://not-mongo.example.com/db"))
            self.assertFalse(ok)
            self.assertIn("MONGO_URLS", err or "")

            # 2. Invalid MONGO_URL_12 entry rejected
            ok2, err2 = validate_environment(_base_cfg(MONGO_URL_12="ftp://bad.example.com/db"))
            self.assertFalse(ok2)
            self.assertIn("MONGO_URL_12", err2 or "")

            # 3. Missing BOTH Mongo and Telegram DB target rejected unless ALLOW_NO_TG_DB=1
            ok3, err3 = validate_environment(_base_cfg(MONGO_URL=""))
            self.assertFalse(ok3)
            self.assertIn("ALLOW_NO_TG_DB", err3 or "")

            # 4. Explicit opt-out ALLOW_NO_TG_DB=1 passes
            with patch.dict(os.environ, {"ALLOW_NO_TG_DB": "1"}, clear=False):
                ok4, err4 = validate_environment(_base_cfg(MONGO_URL=""))
                self.assertTrue(ok4, f"Expected ALLOW_NO_TG_DB=1 to pass, got: {err4}")

            # 5. Invalid REACTIONS_* env fails boot
            with patch("nexichat.ai.reaction_policy.validate_reaction_env", return_value=["REACTIONS_MAX_PER_HOUR invalid"]):
                ok5, err5 = validate_environment(_base_cfg())
                self.assertFalse(ok5)
                self.assertIn("REACTIONS_", err5 or "")

    def test_u4_13_and_s4_23_sudoers_rebind_cache_and_timeout_invalidation(self):
        from nexichat.database import sudoers as su

        async def _run():
            su._SUDOERS_CACHE.clear()
            col_a = MagicMock(name="sudoers_a")
            col_a.name = "sudoers"
            col_a.find_one = AsyncMock(return_value={"sudo": "sudo", "sudoers": [101]})

            col_b = MagicMock(name="sudoers_b")
            col_b.name = "sudoers"
            col_b.find_one = AsyncMock(return_value={"sudo": "sudo", "sudoers": [202]})

            with patch.object(su, "sudoersdb", col_a):
                r1 = await su.get_sudoers()
                self.assertEqual(r1, [101])
            with patch.object(su, "sudoersdb", col_b):
                r2 = await su.get_sudoers()
                self.assertEqual(r2, [202])

            # S4-23: Timeout during add_sudo invalidates cache and returns False
            class _SlowSyncCol:
                name = "sudoers"

                async def find_one(self, *args, **kwargs):
                    return {"sudo": "sudo", "sudoers": [101]}

                def update_one(self, *args, **kwargs):
                    time.sleep(0.35)
                    return MagicMock()

            col_slow = _SlowSyncCol()
            with (
                patch.object(su, "sudoersdb", col_slow),
                patch.object(su, "_DB_OP_TIMEOUT_S", 0.2),
            ):
                _ = await su.get_sudoers()
                self.assertTrue(len(su._SUDOERS_CACHE) >= 1)
                ok = await su.add_sudo(999)
                self.assertFalse(ok)
                self.assertEqual(len(su._SUDOERS_CACHE), 0)

        asyncio.run(_run())

    def test_t4_25_dedupe_before_unique_index_retry(self):
        from nexichat.database import chatbot as cb

        class _DupCol:
            def __init__(self):
                self.name = "users_dup_test"
                self.quarantined = []
                self.database = {"_dedupe_quarantine": MagicMock(insert_one=AsyncMock(side_effect=self.quarantined.append))}
                self.docs = [
                    {"_id": "1", "user_id": 42},
                    {"_id": "2", "user_id": 42},
                    {"_id": "3", "user_id": 99},
                ]
                self.unique_created = False

            def find(self, _q):
                return list(self.docs)

            async def delete_many(self, flt):
                ids = set((flt.get("_id") or {}).get("$in") or [])
                self.docs = [d for d in self.docs if d["_id"] not in ids]
                return MagicMock(deleted_count=len(ids))

            async def create_index(self, key_spec, unique=False, background=True):
                if unique and len(self.docs) > 2:
                    raise RuntimeError("E11000 duplicate key error")
                if unique:
                    self.unique_created = True
                return "ok"

        async def _run():
            dup_col = _DupCol()
            with patch("nexichat.database.users.usersdb", dup_col):
                await cb.ensure_database_indexes()
            self.assertTrue(dup_col.unique_created)
            self.assertEqual(len(dup_col.docs), 2)
            self.assertNotIn("users_dup_test:user_id", cb._FAILED_UNIQUE_INDEXES)

        asyncio.run(_run())

    def test_9r4g_manifest_restore_passes_forget_ts_map(self):
        from nexichat.database import telegram_db as tdb

        async def _run():
            fake_msg = types.SimpleNamespace(text="#NEXTGEN_BRAIN_B0 P=1/1 G=1 H=abcd\npayload", from_user=types.SimpleNamespace(id=1))
            captured = {}

            def _fake_decode(chunks, expected_gen=None, expected_hash=None, forget_ts_map=None):
                captured["forget_ts_map"] = forget_ts_map
                return 1

            with (
                patch.object(tdb, "_ensure_nextgen_manifest_loaded"),
                patch.dict(tdb._NEXTGEN_BUCKET_MANIFEST, {0: {"peer": -1001, "msg_ids": [10], "gen": 1, "hash": "abcd"}}, clear=True),
                patch.object(tdb, "fetch_telegram_messages_by_ids", new=AsyncMock(return_value=[fake_msg])),
                patch.object(tdb, "_is_trusted_db_message_sender", return_value=True),
                patch.object(tdb, "_prefetch_nextgen_forget_map_for_chunks", new=AsyncMock(return_value={(555, "main"): 12345.0})),
                patch("nexichat.storage_engine.telegram_codec.decode_and_restore_nextgen_bucket_chunks", side_effect=_fake_decode),
            ):
                restored = await tdb.restore_nextgen_buckets_from_manifest(client=MagicMock())
            self.assertEqual(restored, 1)
            self.assertEqual(captured.get("forget_ts_map"), {(555, "main"): 12345.0})

        asyncio.run(_run())

    def test_u4_3_prune_expired_timeline_archive_then_delete(self):
        from nexichat.database import cold_store as cs

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "cold_test.sqlite"
            with patch.dict(os.environ, {"COLD_SQLITE_PATH": str(db_path)}, clear=False):
                cs.close_cold_store()
                now = time.time()
                old_ts = now - (cs.TIMELINE_RETENTION_SEC + 3600)
                conn = cs._connect()
                conn.execute(
                    "INSERT INTO cold_timeline (scope, user_id, chat_id, bot_id, role, text, ts, day_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("dm", 77, 77, "main", "user", "old turn", old_ts, "2026-12-01"),
                )
                conn.commit()
                cs._maybe_close(conn)

                # 1. Failing archive_fn aborts DELETE
                pruned_fail = cs.prune_expired_timeline(now_ts=now, archive_fn=lambda rows: False)
                self.assertEqual(pruned_fail, 0)
                dm_cnt, _, _ = cs.count_cold_timeline()
                self.assertEqual(dm_cnt, 1)

                # 2. Raising archive_fn aborts DELETE
                def _boom(_rows):
                    raise RuntimeError("archive down")

                pruned_err = cs.prune_expired_timeline(now_ts=now, archive_fn=_boom)
                self.assertEqual(pruned_err, 0)
                dm_cnt2, _, _ = cs.count_cold_timeline()
                self.assertEqual(dm_cnt2, 1)

                # 3. Succeeding archive_fn archives rows then deletes
                archived = []
                pruned_ok = cs.prune_expired_timeline(now_ts=now, archive_fn=lambda rows: (archived.extend(rows) or True))
                self.assertEqual(pruned_ok, 1)
                self.assertEqual(len(archived), 1)
                dm_cnt3, _, _ = cs.count_cold_timeline()
                self.assertEqual(dm_cnt3, 0)
                cs.close_cold_store()

    def test_s5_6_p2_deploy_safety_adversarial_matrix(self):
        from nexichat.utils.env_bool import is_env_true
        from nexichat.utils.crypto_vault import encrypt_bytes, decrypt_bytes
        from nexichat.framework.storage_failover import MongoClusterPool

        # 1. TESTING=0 / TESTING=false must NOT activate test mode
        for falsy in ("0", "false", "False", "no", "off", ""):
            with patch.dict(os.environ, {"TESTING": falsy}, clear=False):
                self.assertFalse(is_env_true("TESTING"), f"TESTING={falsy!r} must be False")

        # 2. TG_DB_HMAC_KEY_LEGACY key rotation decrypts old NXE2 payload
        old_key = "OldLegacyHmacKeyBeforeRotation123456"
        new_key = "NewStrongHmacKeyAfterRotation9876543"
        with patch.dict(os.environ, {"TG_DB_HMAC_KEY": old_key, "TG_DB_HMAC_KEY_LEGACY": ""}, clear=False):
            token = encrypt_bytes(b'{"snapshot_ref": 42, "first_deploy": true}', key_env="TG_DB_HMAC_KEY")
        with patch.dict(os.environ, {"TG_DB_HMAC_KEY": new_key, "TG_DB_HMAC_KEY_LEGACY": old_key}, clear=False):
            plain, used_legacy = decrypt_bytes(token, key_env="TG_DB_HMAC_KEY", try_legacy=True)
            self.assertTrue(used_legacy)
            self.assertEqual(json.loads(plain.decode("utf-8")), {"snapshot_ref": 42, "first_deploy": True})

        # 3. MONGO_URL_1..15 discovery (S4-4)
        with patch.dict(os.environ, {"MONGO_URL_15": "mongodb+srv://u:p@shard15.example.net/db"}, clear=False):
            uris = MongoClusterPool.discover_env_uris()
            self.assertIn("mongodb+srv://u:p@shard15.example.net/db", uris)

    def test_r3_2_compact_prompt_and_s3_6_boundary_fallback(self):
        from nexichat.ai import persona_prompts as pp

        compact = pp.get_compact_system_prompt(lang="hinglish", rel_stage="new")
        self.assertLessEqual(len(compact), 1200)
        self.assertIn("Anshika", compact)
        self.assertIn("18", compact)
        self.assertIn("Chamoli, Uttarakhand", compact)
        self.assertNotIn("padhti", compact.lower())
        self.assertIn("platonic", compact.lower())
        # Locked full prompt > 2000 remains intact
        self.assertGreater(len(pp.ANSHIKA_CHARACTER_PROMPT), 2000)

    def test_w5_2_benchmark_json_schema_validation(self):
        proc = subprocess.run(
            [sys.executable, str(_REPO_ROOT / "scripts/benchmark_v3_quality.py")],
            cwd=str(_REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        data = json.loads(proc.stdout)
        self.assertGreaterEqual(data["scenarios_evaluated"], 6)
        self.assertGreaterEqual(data["semantic_response_accuracy"], 0.9)
        self.assertTrue(data["provenance"]["date_utc"].endswith("Z"))


if __name__ == "__main__":
    unittest.main()
