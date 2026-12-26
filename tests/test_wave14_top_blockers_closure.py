"""Behavioral regression tests for Wave 7-14 Top Blockers closure."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("TESTING", "1")


class TestWave14TopBlockersClosure(unittest.TestCase):
    def test_t2_1_must_join_negative_cache_bounds_rpc_on_flood(self):
        from pyrogram.errors import UserNotParticipant
        from nexichat.modules.admin import must_join as mj

        mj.clear_must_join_cache()
        fake_app = MagicMock()
        fake_app.me = SimpleNamespace(is_bot=True)
        fake_app.get_chat_member = AsyncMock(side_effect=UserNotParticipant())
        fake_app.get_chat = AsyncMock(return_value=SimpleNamespace(username="test_chan", invite_link=None))

        prompts_sent = 0

        async def _fake_reply_photo(**kwargs):
            nonlocal prompts_sent
            prompts_sent += 1
            return MagicMock()

        async def _run():
            with patch.object(mj, "MUST_JOIN", "test_chan"), \
                 patch.object(mj, "OWNER_ID", 99999999), \
                 patch.object(mj, "SUDOERS", set()):
                for i in range(20):
                    msg = MagicMock()
                    msg.from_user = SimpleNamespace(id=424242, is_bot=False, mention="User")
                    msg.reply_photo = AsyncMock(side_effect=_fake_reply_photo)
                    await mj.must_join_channel(fake_app, msg)
                    msg.stop_propagation.assert_called_once()

        asyncio.run(_run())
        self.assertEqual(fake_app.get_chat_member.await_count, 1)
        self.assertEqual(prompts_sent, 1)
        mj.clear_must_join_cache()

    def test_w2_1_r2_20_v2_9_cowner_fail_closed_and_namespace_isolation(self):
        from nexichat.mplugin.helpers import cowner
        from nexichat.modules.clones import clone as mod_clone
        from nexichat.database import sudoers as sudo_mod
        from nexichat.healing.userbot_shield import userbot_shield
        from nexichat import InMemoryCollection

        async def _run():
            cowner.invalidate_clone_owner_cache()
            # Untyped kind fails closed
            self.assertIsNone(await cowner.get_clone_owner(777001))
            self.assertFalse(await cowner.is_owner(777001, 555001))
            self.assertFalse(await cowner.is_strict_clone_owner(777001, 555001))

            # R2-20: ID clone doc without cloned_by must NOT treat user_id as owner
            fake_ownerdb = InMemoryCollection()
            fake_userdb = InMemoryCollection()
            await fake_userdb.insert_one({"user_id": 777002})
            with patch.object(cowner, "cloneownerdb", fake_ownerdb), \
                 patch.object(cowner, "cloneuserdb", fake_userdb):
                self.assertIsNone(await cowner.get_clone_owner(777002, kind="id"))

            # V2-9: Invalidation clears both bot and id cache entries
            cowner._CLONE_OWNER_CACHE[("bot", 777003)] = (111, 9999999999.0)
            cowner._CLONE_OWNER_CACHE[("id", 777003)] = (222, 9999999999.0)
            cowner.invalidate_clone_owner_cache(777003)
            self.assertNotIn(("bot", 777003), cowner._CLONE_OWNER_CACHE)
            self.assertNotIn(("id", 777003), cowner._CLONE_OWNER_CACHE)

            # W2-1: Refuses protected IDs (0, OWNER_ID)
            ref0 = await mod_clone.purge_clone_runtime_and_data("bot", 0)
            self.assertTrue(ref0["refused"])
            ref_own = await mod_clone.purge_clone_runtime_and_data("bot", int(mod_clone.OWNER_ID))
            self.assertTrue(ref_own["refused"])

            # W2-1: purge("id", X) preserves bot X sudoers and clears userbot_shield._afk_notes
            fake_sudodb = InMemoryCollection()
            await fake_sudodb.insert_one({"bot_id": 888901, "sudoers": [123]})
            userbot_shield._afk_notes[888901] = {"reason": "busy"}
            with patch.object(sudo_mod, "sudoersdb", fake_sudodb), \
                 patch.object(mod_clone, "cloneuserdb", SimpleNamespace(delete_many=AsyncMock(return_value=SimpleNamespace(deleted_count=0)))), \
                 patch.object(mod_clone, "delete_clone_owner", AsyncMock()):
                res = await mod_clone.purge_clone_runtime_and_data("id", 888901, stop_client=False)
            self.assertFalse(res["db_deleted"])  # deleted_count == 0 -> honest False (W2-2)
            self.assertIsNotNone(await fake_sudodb.find_one({"bot_id": 888901}))
            self.assertNotIn(888901, userbot_shield._afk_notes)

        asyncio.run(_run())

    def test_w1_1_lease_loss_keeps_failed_stop_client_registered(self):
        from nexichat.modules.clones import clone as mod_clone

        ok_cli = MagicMock()
        ok_cli.stop = AsyncMock(return_value=None)
        stuck_cli = MagicMock()
        stuck_cli.stop = AsyncMock(side_effect=RuntimeError("stuck_socket"))

        orig_bots = dict(mod_clone.CLONE_CLIENTS)
        orig_stopping = set(mod_clone._STOPPING_CLONES)
        try:
            mod_clone.CLONE_CLIENTS.clear()
            mod_clone._STOPPING_CLONES.clear()
            mod_clone.CLONE_CLIENTS[9001] = ok_cli
            mod_clone.CLONE_CLIENTS[9002] = stuck_cli

            res = asyncio.run(mod_clone.stop_all_clones_on_lease_loss("bot"))
            self.assertEqual(res["stopped_bots"], 1)
            self.assertEqual(res["failed_bots"], 1)
            self.assertNotIn(9001, mod_clone.CLONE_CLIENTS)
            self.assertIn(9002, mod_clone.CLONE_CLIENTS)
            self.assertIn(("bot", 9002), mod_clone._STOPPING_CLONES)
        finally:
            mod_clone.CLONE_CLIENTS.clear()
            mod_clone.CLONE_CLIENTS.update(orig_bots)
            mod_clone._STOPPING_CLONES.clear()
            mod_clone._STOPPING_CLONES.update(orig_stopping)

    def test_s2_1_global_command_guard_group_addressing_and_dedupe(self):
        from pyrogram.enums import ChatType
        from nexichat.utils import tg_compat as tc

        tc._GLOBAL_CMD_DEDUPE.clear()
        cli_a = SimpleNamespace(me=SimpleNamespace(id=101, username="clone_a_bot", is_bot=True))
        cli_b = SimpleNamespace(me=SimpleNamespace(id=102, username="clone_b_bot", is_bot=True))

        grp_unaddressed = SimpleNamespace(chat=SimpleNamespace(id=-1001, type=ChatType.SUPERGROUP), id=50, text="/storage")
        grp_addressed = SimpleNamespace(chat=SimpleNamespace(id=-1001, type=ChatType.SUPERGROUP), id=51, text="/storage@clone_a_bot")

        async def _run():
            self.assertFalse(await tc.should_clone_handle_global_command(cli_a, grp_unaddressed, "storage"))
            self.assertTrue(await tc.should_clone_handle_global_command(cli_a, grp_addressed, "storage"))
            # Second call for same (chat_id, msg_id, cmd) is deduped
            self.assertFalse(await tc.should_clone_handle_global_command(cli_a, grp_addressed, "storage"))
            self.assertFalse(await tc.should_clone_handle_global_command(cli_b, grp_addressed, "storage"))

        asyncio.run(_run())
        tc._GLOBAL_CMD_DEDUPE.clear()

    def test_w3_3_r3_5_reaction_engine_bot_id_isolation(self):
        from nexichat.ai.telegram_reaction_engine import ContextualReactionEngine

        eng = ContextualReactionEngine()
        eng.set_user_reactions_enabled(50501, False, bot_id=1001)
        self.assertFalse(eng.is_user_reactions_enabled(50501, bot_id=1001))
        self.assertTrue(eng.is_user_reactions_enabled(50501, bot_id=2002))

        # Recording a reaction on bot 1001 must not rate-limit bot 2002
        eng.manager.record_sent(50501, 50501, 10, "👍", now=1000.0, bot_id=1001)
        self.assertIsNotNone(eng.manager.check_rate_limit(50501, 1005.0, eng.policy, bot_id=1001))
        self.assertIsNone(eng.manager.check_rate_limit(50501, 1005.0, eng.policy, bot_id=2002))

    def test_wave10_privacy_v3_7_v3_8_w3_7_s3_11(self):
        from nexichat.web import webapp_html
        from nexichat.ai import knowledge_bank, engine

        # V3-7: Public webapp tagline must not expose age + city
        self.assertNotIn("18yo • Chamoli", webapp_html.WEBAPP_HTML)
        # V3-8: No study-stage claim in knowledge_bank
        self.assertNotIn("padhti hu", Path(knowledge_bank.__file__).read_text(encoding="utf-8").lower())
        # W3-7 / U3-9: PII redaction for third-party Pollinations
        scrubbed = engine._redact_pii_for_third_party("call +91 9876543210 or mail foo@bar.com @myhandle https://secret.io/a")
        self.assertNotIn("9876543210", scrubbed)
        self.assertNotIn("foo@bar.com", scrubbed)
        self.assertNotIn("@myhandle", scrubbed)
        self.assertNotIn("secret.io", scrubbed)
        # S3-11: finish_reason and string-only content enforcement
        self.assertIsNone(engine._extract_valid_choice_content({"finish_reason": "content_filter", "message": {"content": "hi"}}))
        self.assertIsNone(engine._extract_valid_choice_content({"finish_reason": "length", "message": {"content": "half cut sentence"}}))
        self.assertIsNone(engine._extract_valid_choice_content({"finish_reason": "stop", "message": {"content": ["not", "a", "string"]}}))
        self.assertEqual(
            engine._extract_valid_choice_content({"finish_reason": "stop", "message": {"content": "haan theek hai"}}),
            "haan theek hai",
        )

    def test_w4_5_served_list_max_items_rejects_zero_and_negative(self):
        from nexichat.database import users, chats, clonestats

        async def _run():
            for bad in (0, -1, -50):
                with self.assertRaises(ValueError):
                    await users.get_served_users(max_items=bad)
                with self.assertRaises(ValueError):
                    await chats.get_served_chats(max_items=bad)
                with self.assertRaises(ValueError):
                    await clonestats.get_served_cusers(123, max_items=bad)
                with self.assertRaises(ValueError):
                    await clonestats.get_served_cchats(123, max_items=bad)

        asyncio.run(_run())

    def test_s4_12_cold_store_never_caches_half_init_connection(self):
        from nexichat.database import cold_store

        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "cold_half_init.db")
            cold_store.close_cold_store()
            with patch.object(cold_store, "get_cold_db_path", return_value=db_path), \
                 patch.object(cold_store, "_init_schema", side_effect=sqlite3.OperationalError("database is locked")):
                with self.assertRaises(sqlite3.OperationalError):
                    cold_store._connect()
                self.assertIsNone(cold_store._disk_conn)
            cold_store.close_cold_store()

    def test_u5_secret_scan_clean_and_bypass_probes(self):
        import subprocess
        import sys

        repo_root = Path(__file__).resolve().parents[1]
        scanner = str(repo_root / "scripts/secret_scan.py")

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            (tdp / "a.env").write_text("GROQ_API_KEYS=" + "".join(["gsk_", "Zx9Kp4Qw7Mn2Rt8Vb5Yc3Hj6Lf1Gd0Ws"]) + "\n")
            (tdp / "b.json").write_text('{"API_HASH": "' + "".join(["9f8e7d6c", "5b4a39281726354453627180"]) + '"}\n')
            (tdp / "c.py").write_text('x = os.getenv("BOT_TOKEN", "' + "".join(["123456789:", "Zx9Kp4Qw7Mn2Rt8Vb5Yc3Hj6Lf1Gd0Ws"]) + '")\n')
            (tdp / "d.png").write_text("Bearer " + "".join(["Zx9Kp4Qw7Mn2", "Rt8Vb5Yc3Hj6Lf1Gd0Ws"]) + "\n")
            (tdp / "cache").mkdir()
            (tdp / "cache/.gitkeep").write_text("BOT_TOKEN=" + "".join(["123456789:", "Zx9Kp4Qw7Mn2Rt8Vb5Yc3Hj6Lf1Gd0WsAb1"]) + "\n")
            proc = subprocess.run([sys.executable, scanner, str(tdp)], check=False, capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 1, f"Expected secret_scan to fail on bypass probes: {proc.stdout} {proc.stderr}")
            out = proc.stdout + proc.stderr
            for rel in ("a.env", "b.json", "c.py", "d.png", "cache/.gitkeep"):
                self.assertIn(rel, out, f"Expected secret_scan output to report {rel}")


if __name__ == "__main__":
    unittest.main()
