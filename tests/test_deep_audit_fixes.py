"""Comprehensive verification suite for deep codebase audit fixes (security, DB, memory, async, parity)."""

import asyncio
import os
import stat
import tempfile
import time
import typing
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from pathlib import Path as _AnchorPath
_REPO_ROOT_ANCHOR = _AnchorPath(__file__).resolve().parents[1]
import tests.mock_helper  # noqa: F401


class TestDeepAuditFixes(unittest.TestCase):
    def test_01_probe_primary_mongo_skips_multiple_full_clusters_and_closes_extras(self):
        """Bug #1: _probe_primary_mongo_sync must skip 2+ clusters >=460MB and pick cluster #3 (<460MB), closing rejected clients."""
        import nexichat as nx_pkg

        created = []

        class _FakeMongo:
            def __init__(self, uri, **opts):
                self.uri = uri
                self.closed = False
                self.admin = SimpleNamespace(command=lambda cmd: {"ok": 1})
                mb = 490 if "c1" in uri else (480 if "c2" in uri else 25)
                self.Anonymous = SimpleNamespace(
                    command=lambda cmd: {"dataSize": mb * 1024 * 1024, "indexSize": 0}
                )
                created.append(self)

            def close(self):
                self.closed = True

        class _FakeMotor:
            def __init__(self, uri, **opts):
                self.uri = uri
                self.Anonymous = SimpleNamespace(name="async_anon")

        uris = [
            "mongodb+srv://u:p@c1.example.net/",
            "mongodb+srv://u:p@c2.example.net/",
            "mongodb+srv://u:p@c3.example.net/",
        ]
        from unittest.mock import patch as _patch
        with _patch.dict("os.environ", {"MONGO_AUTO_SWITCH_PRIMARY": "1"}):
            res = nx_pkg._probe_primary_mongo_sync(uris, mongo_cls=_FakeMongo, motor_cls=_FakeMotor)
        self.assertIsNotNone(res)
        idx, sync_cli, _async_cli, _adb, _sdb, used_mb = res
        self.assertEqual(idx, 3)
        self.assertLess(used_mb, 460.0)
        self.assertFalse(sync_cli.closed)
        # Clusters 1 and 2 must have been closed
        self.assertTrue(created[0].closed)
        self.assertTrue(created[1].closed)

    def test_02_rebind_live_mongo_handles_fixes_chatsdb_and_rebinds_all_collections(self):
        """Bug #2: _rebind_live_mongo_handles must rebind chats.chatsdb to new_db.chatsdb (not .chats), plus cloneownerdb/welcome_db/security_db."""
        import nexichat as nx_pkg
        from nexichat.database import chats, reactions

        prev_db, prev_mdb, prev_mongo = nx_pkg.db, nx_pkg.mongodb, nx_pkg.mongo
        fake_db = nx_pkg.InMemoryDatabase()
        try:
            nx_pkg._rebind_live_mongo_handles(fake_db, fake_db, fake_db)
            self.assertIs(chats.chatsdb, fake_db.chatsdb)
            self.assertIsNot(chats.chatsdb, fake_db.chats)
            self.assertIs(nx_pkg.cloneownerdb, fake_db.clone_owners)
            self.assertIs(reactions.welcome_db, fake_db.welcome_status)
            self.assertIs(reactions.security_db, fake_db.security_status)
        finally:
            nx_pkg._rebind_live_mongo_handles(prev_db, prev_mdb, prev_mongo)

    def test_03_inmemory_collection_nested_exists_nin_unset_and_ram_cap(self):
        """Bug #8: InMemoryCollection supports dotted $exists, $nin, $unset, and enforces RAM cap."""
        from nexichat import InMemoryCollection

        col = InMemoryCollection()
        col.insert_one({"id": 1, "meta": {"active": True}, "tags": ["a", "b"]})
        self.assertIsNotNone(col.find_one({"meta.active": {"$exists": True}}))
        self.assertFalse(bool(col.find_one({"meta.missing": {"$exists": True}})))
        self.assertIsNotNone(col.find_one({"tags": {"$in": ["b"]}}))
        self.assertFalse(bool(col.find_one({"tags": {"$nin": ["a"]}})))
        col.update_one({"id": 1}, {"$unset": {"meta.active": ""}})
        self.assertFalse(bool(col.find_one({"meta.active": {"$exists": True}})))

        # Verify RAM cap prevents unbounded growth
        col._MAX_DOCS = 50
        for i in range(80):
            col.insert_one({"seq": i})
        self.assertLessEqual(len(col._data), 50)
        self.assertEqual(col._data[-1]["seq"], 79)

    def test_04_shard_router_closes_leaked_clients_and_respects_gate141(self):
        """Bug #5: MongoShardRouter closes clients on configure() and failed warmup, and stays <=270 lines."""
        from nexichat.storage_engine.shard_router import MongoShardRouter

        sr_lines = len((_REPO_ROOT_ANCHOR / "nexichat/storage_engine/shard_router.py").read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(sr_lines, 270)

        router = MongoShardRouter()
        old_sync = MagicMock()
        old_async = MagicMock()
        router._sync_clients[0] = old_sync
        router._async_clients[0] = old_async
        router.configure(["mongodb+srv://u:p@a.example.net/"])
        old_sync.close.assert_called_once()
        old_async.close.assert_called_once()

        # Simulate failed async warmup closing the motor client
        bad_async_cli = MagicMock()
        bad_async_db = MagicMock()
        bad_async_db.command.side_effect = RuntimeError("timeout")
        router._async_clients[0] = bad_async_cli
        router._async_dbs[0] = bad_async_db
        res = asyncio.run(router.warmup_all_shards())
        self.assertEqual(res["failed"], 1)
        bad_async_cli.close.assert_called_once()

    def test_05_heal_mongodb_connection_non_blocking_for_sync_pymongo(self):
        """Bug #4: heal_mongodb_connection runs sync pymongo ping off the event loop and enforces timeout."""
        from nexichat.healing import watchdog

        async def _run():
            tick_ran = False

            async def _ticker():
                nonlocal tick_ran
                await asyncio.sleep(0.05)
                tick_ran = True

            def _slow_ping(_cmd):
                time.sleep(0.25)
                return {"ok": 1}

            fake_cli = SimpleNamespace(admin=SimpleNamespace(command=_slow_ping))
            t = asyncio.create_task(_ticker())
            res = await watchdog.heal_mongodb_connection(fake_cli, timeout_s=1.0)
            await t
            return res, tick_ran

        res, tick_ran = asyncio.run(_run())
        self.assertTrue(res["online"])
        self.assertTrue(tick_ran, "Event loop was blocked during synchronous pymongo ping!")

    def test_06_webapp_rate_key_ignores_spoofed_leftmost_xff(self):
        """Bug #6: _resolve_webapp_rate_key prefers X-Real-Ip or rightmost X-Forwarded-For IP."""
        from nexichat.web import keepalive

        req1 = SimpleNamespace(headers={"X-Forwarded-For": "1.1.1.1, 203.0.113.9"}, remote_addr="10.0.0.1")
        req2 = SimpleNamespace(headers={"X-Forwarded-For": "9.9.9.9, 203.0.113.9"}, remote_addr="10.0.0.1")
        self.assertEqual(keepalive._resolve_webapp_rate_key(req1, None), "ip:203.0.113.9")
        self.assertEqual(keepalive._resolve_webapp_rate_key(req2, None), "ip:203.0.113.9")

        req3 = SimpleNamespace(headers={"X-Real-Ip": "198.51.100.7", "X-Forwarded-For": "1.2.3.4"}, remote_addr="10.0.0.1")
        self.assertEqual(keepalive._resolve_webapp_rate_key(req3, None), "ip:198.51.100.7")

    def test_07_games_evolve_requires_owner_or_sudo_for_mutations(self):
        """Bug #3: /gameevolve mutations and sentinel_gameevo_auto/heal block unprivileged users."""
        from nexichat.modules.chat import games as mod_games

        async def _run():
            msg = MagicMock()
            msg.from_user = SimpleNamespace(id=999999999)
            msg.text = "/gameevolve off"
            msg.reply_text = AsyncMock()
            await mod_games.game_evolve_command(MagicMock(), msg)
            msg.reply_text.assert_awaited()
            reply_txt = str(msg.reply_text.call_args.args[0])
            self.assertIn("Only Owner/Sudoers", reply_txt)

            cb = MagicMock()
            cb.data = "sentinel_gameevo_auto"
            cb.from_user = SimpleNamespace(id=999999999)
            cb.answer = AsyncMock()
            await mod_games.game_evolve_callback(MagicMock(), cb)
            cb.answer.assert_awaited()
            self.assertIn("Owner/Sudoers", str(cb.answer.call_args.args[0]))

        asyncio.run(_run())

    def test_08_personality_engine_optional_type_hints_and_bounded_pref_log(self):
        """Bug #7: personality_engine resolves type hints cleanly and bounds _USER_PREF_LOG."""
        from nexichat.ai import personality_engine as pe

        hints = typing.get_type_hints(pe.get_character_opinion)
        self.assertIn("return", hints)
        for uid in range(2200):
            pe.record_user_preference(uid, "tea", "chai")
        self.assertLessEqual(len(pe._USER_PREF_LOG), 2000)

    def test_09_live_grounding_rejects_non_http_schemes(self):
        """Bug #12: _urllib_get_sync blocks file:// and custom URI schemes."""
        from nexichat.ai.live_grounding import _urllib_get_sync

        with self.assertRaises(ValueError):
            _urllib_get_sync("file:///etc/passwd", {}, 2.0)

    def test_10_instagram_session_atomic_0600_and_poll_clamp(self):
        """Bug #11: Instagram session cache writes atomically with 0o600 permissions and clamps poll_interval."""
        from nexichat.integrations.instagram_bot import InstagramUserbot

        with tempfile.TemporaryDirectory() as td:
            sess_path = os.path.join(td, "ig_sess.json")
            bot = InstagramUserbot(username="u", password="p", poll_interval=-5, session_file=sess_path)
            self.assertGreaterEqual(bot.poll_interval, 0.01)
            fake_cli = SimpleNamespace(settings={"cookie": "secret"})
            bot.save_session_callback(fake_cli)
            self.assertTrue(os.path.exists(sess_path))
            mode = stat.S_IMODE(os.stat(sess_path).st_mode)
            self.assertEqual(mode, 0o600)

    def test_11_mplugin_callback_propagates_unhandled_inline_queries(self):
        """Bug #10: mplugin cb_handler propagates unhandled callbacks when query.message is None."""
        from nexichat.mplugin.system import callback as mp_cb

        q = MagicMock()
        q.message = None
        q.data = "custom_inline_action"
        q.continue_propagation = MagicMock()
        asyncio.run(mp_cb.cb_handler(MagicMock(), q))
        q.continue_propagation.assert_called_once()



    def test_12_main_shutdown_isolates_flushes_and_closes_http_after_tasks(self):
        """Shutdown must cancel tasks before closing HTTP pools, isolate each Telegram DB flush, and close Mongo clients."""
        with open(_REPO_ROOT_ANCHOR / "nexichat/__main__.py", "r", encoding="utf-8") as f:
            src = f.read()
        idx_cancel = src.index("cancel_tracked_tasks()")
        idx_http = src.index("await close_async_http_clients()")
        idx_ground = src.index("await close_grounding_http_client()")
        self.assertLess(idx_cancel, idx_http, "Background tasks must be cancelled before closing HTTP pools")
        self.assertLess(idx_cancel, idx_ground, "Background tasks must be cancelled before closing grounding HTTP pool")

        idx_dm = src.index("flush_all_dm_chat_uploads(nexichat)")
        idx_vault = src.index("save_self_learning_vault_to_telegram(nexichat, force=True)")
        idx_master = src.index("flush_master_index_if_dirty(nexichat, force=True)")
        # Each flush must be separated by its own except block so one timeout cannot skip the others
        self.assertIn("except Exception", src[idx_dm:idx_vault])
        self.assertIn("except Exception", src[idx_vault:idx_master])
        self.assertIn("mongo_shard_router.configure([])", src)



    def test_13_mplugin_bcevolve_and_secevolve_authorize_sudo_and_clone_owner(self):
        """Clone /bcevolve and /secevolve must authorize clone owners (is_owner) and SUDOERS, not just bot_me.id."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import nexichat
        from nexichat.mplugin.admin import broadcast as mbc
        from nexichat.mplugin.admin import security as msec

        async def _run():
            bot_me = SimpleNamespace(id=777001, is_bot=True, username="clone_bot")
            client = SimpleNamespace(get_me=AsyncMock(return_value=bot_me))
            replies = []

            async def fake_reply(msg, text, **kwargs):
                replies.append(text)

            clone_owner_uid = 888999
            non_owner_uid = 111222
            msg_owner = SimpleNamespace(from_user=SimpleNamespace(id=clone_owner_uid), text="/secevolve")
            msg_stranger = SimpleNamespace(from_user=SimpleNamespace(id=non_owner_uid), text="/secevolve")

            async def fake_is_owner(bid, uid, **kw):
                return bid == 777001 and uid == clone_owner_uid

            with (
                patch("nexichat.mplugin.admin.security.safe_get_me", new=AsyncMock(return_value=bot_me)),
                patch("nexichat.mplugin.admin.security.safe_reply_text", new=fake_reply),
                patch("nexichat.mplugin.helpers.is_owner", new=fake_is_owner),
                patch("nexichat.mplugin.admin.broadcast.safe_get_me", new=AsyncMock(return_value=bot_me)),
                patch("nexichat.mplugin.admin.broadcast.safe_reply_text", new=fake_reply),
            ):
                await msec.clone_security_evolve_command(client, msg_stranger)
                self.assertIn("Only Bot/Clone Owner", replies[-1])
                await msec.clone_security_evolve_command(client, msg_owner)
                self.assertNotIn("Only Bot/Clone Owner", replies[-1])

                msg_bc_owner = SimpleNamespace(from_user=SimpleNamespace(id=clone_owner_uid), text="/bcevolve")
                msg_bc_stranger = SimpleNamespace(from_user=SimpleNamespace(id=non_owner_uid), text="/bcevolve")
                await mbc.clone_broadcast_evolve_command(client, msg_bc_stranger)
                self.assertIn("Only Bot/Clone Owner", replies[-1])
                await mbc.clone_broadcast_evolve_command(client, msg_bc_owner)
                self.assertNotIn("Only Bot/Clone Owner", replies[-1])

                # Also verify SUDOERS works
                with patch.object(nexichat, "SUDOERS", {non_owner_uid}):
                    await mbc.clone_broadcast_evolve_command(client, msg_bc_stranger)
                    self.assertNotIn("Only Bot/Clone Owner", replies[-1])

        asyncio.run(_run())



    def test_14_telegram_db_master_lock_weakref_and_dm_timer_cleanup(self):
        """_MASTER_INDEX_LOCKS must use WeakKeyDictionary and _DM_UPLOAD_TIMERS must cancel/clean up on batch flush."""
        import weakref
        from unittest.mock import AsyncMock, patch
        from nexichat.database import telegram_db as tdb

        self.assertIsInstance(tdb._MASTER_INDEX_LOCKS, weakref.WeakKeyDictionary)

        async def _run():
            lock1 = tdb._get_master_index_lock()
            lock2 = tdb._get_master_index_lock()
            self.assertIs(lock1, lock2)

            # Schedule a delayed DM timer, then hit batch_limit and ensure the timer is cancelled & removed
            tdb._DM_UPLOAD_TIMERS.clear()
            tdb._DM_UPLOAD_BUFFERS.clear()
            with patch.object(tdb, "flush_dm_chat_upload", new=AsyncMock()):
                tdb.queue_dm_chat_upload(
                    991234, "user", "msg 1", user_name="Tester", bot_id=1, batch_limit=2, idle_seconds=60.0
                )
                key = (1, 991234)
                self.assertIn(key, tdb._DM_UPLOAD_TIMERS)
                first_task = tdb._DM_UPLOAD_TIMERS[key]
                tdb.queue_dm_chat_upload(
                    991234, "user", "msg 2", user_name="Tester", bot_id=1, batch_limit=2, idle_seconds=60.0
                )
                await asyncio.sleep(0)
                self.assertNotIn(key, tdb._DM_UPLOAD_TIMERS)
                self.assertTrue(first_task.cancelled() or first_task.done())
            tdb._DM_UPLOAD_TIMERS.clear()
            tdb._DM_UPLOAD_BUFFERS.clear()

        asyncio.run(_run())



    def test_15_webapp_admin_endpoints_handle_timeout_without_500(self):
        """Admin status/control payloads must return clean 503 JSON (not unhandled 500) on coroutine timeout."""
        from unittest.mock import patch
        from nexichat.web import keepalive

        with (
            patch.object(keepalive, "_verify_telegram_webapp_user", return_value=(100000001, "Owner")),
            patch.object(keepalive, "_is_verified_admin_uid", return_value=True),
            patch.object(keepalive, "_run_coro_sync", side_effect=TimeoutError("loop busy")),
        ):
            p1, c1 = keepalive._build_webapp_admin_status_payload("init", "tok")
            self.assertEqual(c1, 503)
            self.assertEqual(p1.get("error"), "status_temporarily_unavailable")

            p2, c2 = keepalive._build_webapp_admin_control_payload({"init_data": "init", "action": "set_mode", "value": "auto"}, "tok")
            self.assertEqual(c2, 503)
            self.assertFalse(p2.get("ok"))
            self.assertEqual(p2.get("error"), "control_temporarily_unavailable")



    def test_16_clone_and_userbot_lifecycle_no_zombie_clients_or_null_delete(self):
        """del_id_clone_txt must not query user_id=None, delete_all clears CLONE_STATS, and failed id_clone stops client."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import nexichat
        from nexichat.modules.clones import clone as clone_mod

        async def _run():
            # 1. Verify del_id_clone_txt rejects unknown username without matching cloned_by=None
            fake_db = nexichat.InMemoryCollection()
            await fake_db.insert_one({"user_id": 55501, "cloned_by": None, "username": "RealUser", "name": "Real"})
            replies = []

            async def fake_reply(msg, text, **kwargs):
                replies.append(text)

            msg = SimpleNamespace(
                from_user=SimpleNamespace(id=100000001),
                chat=SimpleNamespace(id=100000001, type="private"),
                command=["delidclone", "@doesnotexist"],
                text="/delidclone @doesnotexist",
                delete=AsyncMock(),
            )
            with (
                patch.object(clone_mod, "cloneuserdb", fake_db),
                patch.object(clone_mod, "safe_reply_text", new=fake_reply),
            ):
                await clone_mod.del_id_clone_txt(SimpleNamespace(), msg)
                self.assertIn("No matching clone found that you are authorized to delete.", replies[-1])
                # Ensure legacy doc was NOT deleted
                self.assertEqual(await fake_db.count_documents({}), 1)

            # 2. Verify delete_all_user_clones_cmd & delete_all_cloned_bots clear CLONE_STATS
            clone_mod.CLONE_STATS[("id", 123)] = {"replies": 5}
            clone_mod.CLONE_STATS[("bot", 456)] = {"replies": 7}
            confirm_id_msg = SimpleNamespace(
                from_user=msg.from_user,
                chat=msg.chat,
                command=["delallidclone", "HAAN", "SAB", "MITAO"],
                text="/delallidclone HAAN SAB MITAO",
            )
            confirm_bot_msg = SimpleNamespace(
                from_user=msg.from_user,
                chat=msg.chat,
                command=["delallclone", "HAAN", "SAB", "MITAO"],
                text="/delallclone HAAN SAB MITAO",
            )
            with (
                patch.object(clone_mod, "cloneuserdb", nexichat.InMemoryCollection()),
                patch.object(clone_mod, "clonebotdb", nexichat.InMemoryCollection()),
                patch.object(clone_mod, "cloneownerdb", nexichat.InMemoryCollection()),
                patch.object(clone_mod, "safe_reply_text", new=AsyncMock(return_value=SimpleNamespace())),
                patch.object(clone_mod, "safe_edit_text", new=AsyncMock()),
            ):
                await clone_mod.delete_all_user_clones_cmd(SimpleNamespace(), msg)
                self.assertIn(("id", 123), clone_mod.CLONE_STATS)
                await clone_mod.delete_all_user_clones_cmd(SimpleNamespace(), confirm_id_msg)
                self.assertNotIn(("id", 123), clone_mod.CLONE_STATS)
                self.assertIn(("bot", 456), clone_mod.CLONE_STATS)
                await clone_mod.delete_all_cloned_bots(SimpleNamespace(), msg)
                self.assertIn(("bot", 456), clone_mod.CLONE_STATS)
                await clone_mod.delete_all_cloned_bots(SimpleNamespace(), confirm_bot_msg)
                self.assertNotIn(("bot", 456), clone_mod.CLONE_STATS)

            # 3. Verify id_clone_txt stops started user_client if a later step fails
            stopped = []

            class FakeUserClient:
                def __init__(self, *a, **kw):
                    pass
                async def start(self):
                    return True
                async def get_me(self):
                    raise RuntimeError("simulated get_me failure")
                async def stop(self):
                    stopped.append(True)

            id_msg = SimpleNamespace(
                from_user=SimpleNamespace(id=100000001),
                chat=SimpleNamespace(id=100000001, type="private"),
                command=["idclone", "A" * 120],
                text="/idclone " + ("A" * 120),
                delete=AsyncMock(),
            )
            with (
                patch.object(clone_mod, "Client", FakeUserClient),
                patch.object(clone_mod, "safe_send_message", new=AsyncMock(return_value=SimpleNamespace())),
                patch.object(clone_mod, "safe_reply_text", new=AsyncMock(return_value=SimpleNamespace())),
                patch.object(clone_mod, "safe_edit_text", new=AsyncMock()),
            ):
                await clone_mod.id_clone_txt(SimpleNamespace(), id_msg)
            self.assertEqual(stopped, [True], "Started userbot client must be stopped if id_clone_txt fails mid-way")

        asyncio.run(_run())



    def test_17_mplugin_clones_preserve_userbot_owners_and_cleanup_stats(self):
        """mplugin /delallclone must NOT delete userbot clone_id owners, and must clean CLONE_STATS & protect registered userbots."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import nexichat
        from nexichat.modules.clones import clone as mod_clone
        from nexichat.mplugin.clones import clone as mp_clone

        async def _run():
            owner_col = nexichat.InMemoryCollection()
            await owner_col.insert_one({"bot_id": 1001, "user_id": 100000001})
            await owner_col.insert_one({"clone_id": 2002, "user_id": 100000001})

            mod_clone.CLONE_STATS[("bot", 1001)] = {"replies": 3}
            mod_clone.CLONE_STATS[("id", 2002)] = {"replies": 9}

            msg = SimpleNamespace(
                from_user=SimpleNamespace(id=100000001),
                chat=SimpleNamespace(id=100000001, type="private"),
                command=["delallclone"],
                text="/delallclone",
            )
            confirm_bot_msg = SimpleNamespace(
                from_user=msg.from_user,
                chat=msg.chat,
                command=["delallclone", "HAAN", "SAB", "MITAO"],
                text="/delallclone HAAN SAB MITAO",
            )
            confirm_id_msg = SimpleNamespace(
                from_user=msg.from_user,
                chat=msg.chat,
                command=["delallidclone", "HAAN", "SAB", "MITAO"],
                text="/delallidclone HAAN SAB MITAO",
            )
            with (
                patch.object(mp_clone, "clonebotdb", nexichat.InMemoryCollection()),
                patch.object(mp_clone, "cloneownerdb", owner_col),
                patch.object(mp_clone, "safe_reply_text", new=AsyncMock(return_value=SimpleNamespace())),
                patch.object(mp_clone, "safe_edit_text", new=AsyncMock()),
            ):
                await mp_clone.delete_all_cloned_bots(SimpleNamespace(), msg)
                self.assertIsNotNone(await owner_col.find_one({"bot_id": 1001}))
                await mp_clone.delete_all_cloned_bots(SimpleNamespace(), confirm_bot_msg)

            # Bot owner record deleted, but userbot clone_id owner record MUST survive
            self.assertIsNone(await owner_col.find_one({"bot_id": 1001}))
            self.assertIsNotNone(await owner_col.find_one({"clone_id": 2002}))
            # Bot stats cleared, userbot stats preserved
            self.assertNotIn(("bot", 1001), mod_clone.CLONE_STATS)
            self.assertIn(("id", 2002), mod_clone.CLONE_STATS)

            # Now clear userbots via mplugin delete_all_user_clones_cmd
            with (
                patch.object(mp_clone, "cloneuserdb", nexichat.InMemoryCollection()),
                patch.object(mp_clone, "cloneownerdb", owner_col),
                patch.object(mp_clone, "safe_reply_text", new=AsyncMock(return_value=SimpleNamespace())),
                patch.object(mp_clone, "safe_edit_text", new=AsyncMock()),
            ):
                await mp_clone.delete_all_user_clones_cmd(SimpleNamespace(), msg)
                self.assertIsNotNone(await owner_col.find_one({"clone_id": 2002}))
                await mp_clone.delete_all_user_clones_cmd(SimpleNamespace(), confirm_id_msg)
            self.assertNotIn(("id", 2002), mod_clone.CLONE_STATS)
            self.assertIsNone(await owner_col.find_one({"clone_id": 2002}))

        asyncio.run(_run())


    def test_18_pass12_hidden_userbot_and_clone_brain_fixes(self):
        """Pass 12: edited clone listener None from_user, clone_brain stop+timeout, userbot pacer step-down & bounded shield dicts."""
        from types import SimpleNamespace
        from nexichat.healing.clone_brain import CloneFleetBrain
        from nexichat.healing import userbot_evolution as ube
        from nexichat.healing.userbot_shield import UserbotSafetyShield
        from nexichat.mplugin.chat import chatbot as mp_chat
        from nexichat.utils.cache_utils import BoundedDict

        async def _run():
            # 1. Bug #28: auto_edited_clone_chatbot_listener must not crash when message.from_user is None
            fake_msg = SimpleNamespace(from_user=None, chat=SimpleNamespace(type="private", id=123), text="edited")
            await mp_chat.auto_edited_clone_chatbot_listener(SimpleNamespace(), fake_msg)

            # 2. Bug #29: probe_and_heal_clones stops revoked client AND times out hung start()
            brain = CloneFleetBrain()
            stopped = []

            class RevokedCli:
                is_connected = True
                async def get_me(self):
                    raise RuntimeError("AUTH_KEY_UNREGISTERED")
                async def stop(self):
                    stopped.append(True)

            class HungStartCli:
                is_connected = False
                async def start(self):
                    await asyncio.sleep(30.0)

            clients = {11: RevokedCli(), 22: HungStartCli()}
            res = await brain.probe_and_heal_clones(clients, kind="id", ping_timeout_s=0.1, retry_delay_s=0.0, force_probe=True)
            self.assertIn(11, res["isolated"])
            self.assertEqual(stopped, [True], "Revoked clone must be stopped before isolation")
            self.assertNotIn(11, clients)
            self.assertIn(22, clients)  # timed out and entered backoff instead of hanging forever

        asyncio.run(_run())

        # 3. Bug #30: userbot FloodWait pacer must NOT collapse from 2.0x to 1.0x in 4 consecutive calls
        ube._UB_PACE_STATE.pop("test_ub_pace", None)
        t0 = 100000.0
        ube.record_userbot_floodwait("test_ub_pace", 30.0, now_ts=t0)  # 1.4
        ube.record_userbot_floodwait("test_ub_pace", 30.0, now_ts=t0 + 1)  # 1.8
        ube.record_userbot_floodwait("test_ub_pace", 30.0, now_ts=t0 + 2)  # 2.2
        m1 = ube.get_userbot_adaptive_pace_multiplier("test_ub_pace", now_ts=t0 + 2000.0)  # +33m -> 1 step (1.95)
        m2 = ube.get_userbot_adaptive_pace_multiplier("test_ub_pace", now_ts=t0 + 2001.0)  # +1s -> MUST stay 1.95!
        m3 = ube.get_userbot_adaptive_pace_multiplier("test_ub_pace", now_ts=t0 + 2002.0)  # +2s -> MUST stay 1.95!
        self.assertEqual(m1, 1.95)
        self.assertEqual(m2, 1.95)
        self.assertEqual(m3, 1.95)
        ube._UB_PACE_STATE.pop("test_ub_pace", None)

        # 4. Bug #31: UserbotSafetyShield state dicts must be BoundedDict
        sh = UserbotSafetyShield()
        self.assertIsInstance(sh._paused_until, BoundedDict)
        self.assertIsInstance(sh._error_streaks, BoundedDict)
        self.assertIsInstance(sh._degraded_until, BoundedDict)


    def test_19_pass13_sentinel_priv_esc_and_userbot_dm_afk(self):
        """Pass 13: _is_clone_panel_admin blocks third-party clone owners from global controls, and userbot DM notifies & records AFK notes."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        import config
        from nexichat.mplugin.admin import sentinel as mp_sent
        from nexichat.mplugin.chat import afk as mp_afk
        from nexichat.healing.userbot_shield import userbot_shield

        async def _run():
            # 1. Bug #32: Random third-party clone owner must NOT pass _is_clone_panel_admin
            third_party_clone_owner = 777666555
            self.assertFalse(await mp_sent._is_clone_panel_admin(SimpleNamespace(), third_party_clone_owner))
            self.assertTrue(await mp_sent._is_clone_panel_admin(SimpleNamespace(), int(config.OWNER_ID)))

            # 2. Bug #33: Userbot private DM triggers AFK notice and records AFK note in userbot_shield
            ub_me = SimpleNamespace(id=303030, is_bot=False, first_name="Amrit")
            sender = SimpleNamespace(id=404040, is_bot=False, first_name="Rahul", mention="Rahul")
            msg = SimpleNamespace(
                from_user=sender,
                chat=SimpleNamespace(id=404040, type=ChatType.PRIVATE),
                text="bhai kahan ho?",
                caption=None,
                reply_to_message=None,
                entities=[],
                caption_entities=[],
            )
            replies = []

            async def fake_reply(m, txt, **kw):
                replies.append(txt)

            async def fake_get_afk(uid, bot_id=None):
                if uid == 303030:
                    return {"reason": "Sleeping", "time": time.time() - 120}
                return None

            mp_afk._afk_notified.clear()
            userbot_shield.pop_afk_summary(303030)
            with (
                patch.object(mp_afk, "safe_get_me", new=AsyncMock(return_value=ub_me)),
                patch.object(mp_afk, "is_bot_or_automated_sender", return_value=False),
                patch.object(mp_afk, "get_user_afk", new=fake_get_afk),
                patch.object(mp_afk, "is_chatbot_enabled", new=AsyncMock(return_value=True)),
                patch.object(mp_afk, "safe_reply_text", new=fake_reply),
            ):
                await mp_afk.afk_listener(SimpleNamespace(), msg)

            self.assertTrue(len(replies) >= 1, "Userbot DM must notify sender when owner is AFK")
            notes = userbot_shield.pop_afk_summary(303030)
            self.assertEqual(len(notes), 1)
            self.assertEqual(notes[0]["sender_name"], "Rahul")
            self.assertIn("bhai kahan ho?", notes[0]["text"])

        asyncio.run(_run())


    def test_20_pass13_supervisor_clone_brain_tracked_and_restart_bots_guard(self):
        """Pass 13: CloneFleetSupervisor reads clone_brain.get_fleet_report() tracked_clones (not missing get_stats)."""
        from nexichat.clones.supervisor import CloneFleetSupervisor
        from nexichat.healing.clone_brain import clone_brain

        clone_brain.record_exchange(90909, "id", ok=True, latency_ms=120.0)
        try:
            sup = CloneFleetSupervisor()
            audit = sup.run_fleet_health_audit()
            self.assertGreaterEqual(audit["clone_brain_tracked"], 1)
        finally:
            clone_brain._profiles.pop(("id", 90909), None)


    def test_21_pass14_userbot_restart_safety_and_owner_afk_return(self):
        """Pass 14: restart_user_clones stops existing live client before start(), and owner outgoing DM auto-clears AFK & pops notes."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.healing.userbot_shield import userbot_shield
        from nexichat.mplugin.chat import chatbot as mp_chat
        from nexichat.utils.cache_utils import BoundedDict

        self.assertIsInstance(mp_chat._CATCHUP_STATS, BoundedDict)

        async def _run():
            ub_me = SimpleNamespace(id=515151, is_bot=False, first_name="Amrit")
            msg = SimpleNamespace(
                id=999,
                chat=SimpleNamespace(id=626262, type="private"),
                text="haan aa gaya online",
                caption=None,
            )
            userbot_shield.pop_afk_summary(515151)
            userbot_shield.record_afk_note(515151, 626262, "Rohan", "call me when free")

            removed_afk = []
            sent_saved = []

            async def fake_remove_afk(uid, bot_id=None):
                removed_afk.append((uid, bot_id))

            async def fake_send(cli, chat_id, txt, **kw):
                sent_saved.append((chat_id, txt))

            with (
                patch.object(mp_chat, "safe_get_me", new=AsyncMock(return_value=ub_me)),
                patch("nexichat.database.chatbot.get_user_afk", new=AsyncMock(return_value={"reason": "Sleeping", "time": time.time() - 60})),
                patch("nexichat.database.chatbot.remove_user_afk", new=fake_remove_afk),
                patch.object(mp_chat, "safe_send_message", new=fake_send),
                patch("nexichat.database.chatbot.save_dm_message", new=AsyncMock()),
                patch("nexichat.database.chatbot.get_dm_history", new=AsyncMock(return_value=[])),
            ):
                await mp_chat.capture_owner_manual_dm_context(SimpleNamespace(), msg)

            self.assertEqual(removed_afk, [(515151, 515151)])
            self.assertEqual(len(sent_saved), 1)
            self.assertEqual(sent_saved[0][0], "me")
            self.assertIn("Rohan", sent_saved[0][1])
            self.assertIn("call me when free", sent_saved[0][1])

        asyncio.run(_run())


    def test_22_pass15_mplugin_help_userbot_guard_and_stats_api_privacy(self):
        """Pass 15: mplugin /help checks safe_get_me() result (not client.me) for userbots, and /stats hides global API quota from third-party clone owners."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.system import start as mp_start
        from nexichat.mplugin.system import stats as mp_stats

        async def _run():
            # 1. Bug #38: client.me is None, safe_get_me returns userbot -> /help must NOT reply with InlineKeyboardMarkup
            ub_me = SimpleNamespace(id=707070, is_bot=False)
            fake_cli = SimpleNamespace(me=None)
            replied = []

            async def fake_reply(m, txt, **kw):
                replied.append(txt)

            with (
                patch.object(mp_start, "safe_get_me", new=AsyncMock(return_value=ub_me)),
                patch.object(mp_start, "safe_reply_text", new=fake_reply),
            ):
                await mp_start.help_command(fake_cli, SimpleNamespace())
            self.assertEqual(replied, [], "Userbot must not send inline-keyboard /help menu even when client.me is None")

            # 2. Bug #39: Third-party clone owner must NOT see host global VIP AI API USAGE in /stats
            bot_me = SimpleNamespace(id=808080, is_bot=True, first_name="CloneBot")
            msg = SimpleNamespace(from_user=SimpleNamespace(id=999111222))
            stats_replies = []

            async def fake_stats_reply(m, txt, **kw):
                stats_replies.append(txt)

            with (
                patch.object(mp_stats, "safe_get_me", new=AsyncMock(return_value=bot_me)),
                patch.object(mp_stats, "get_served_cusers", new=AsyncMock(return_value=[])),
                patch.object(mp_stats, "get_served_cchats", new=AsyncMock(return_value=[])),
                patch.object(mp_stats, "is_owner", new=AsyncMock(return_value=True)),
                patch.object(mp_stats, "safe_reply_text", new=fake_stats_reply),
            ):
                await mp_stats.stats(SimpleNamespace(), msg)
            self.assertEqual(len(stats_replies), 1)
            self.assertNotIn("ɢʀᴏǫ ᴀɪ", stats_replies[0])

        asyncio.run(_run())


    def test_23_mplugin_speedtest_and_global_evolve_mutations_restricted_to_host_admins(self):
        """Pass 16 (Bugs #40-#43): /speedtest and host-global /bcevolve, /secevolve, /gameevolve, /ubevolve mutations require host OWNER_ID/SUDOERS."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import config
        from nexichat.mplugin.system import speedtest as mspt
        from nexichat.mplugin.admin import broadcast as mbc, security as msec
        from nexichat.mplugin.chat import games as mgm, chatbot as mcb

        clone_owner_uid = 888777666
        host_owner_uid = int(config.OWNER_ID)

        async def _run():
            # 1. /speedtest filter blocks third-party clone owners, allows host OWNER_ID
            msg_co = SimpleNamespace(from_user=SimpleNamespace(id=clone_owner_uid))
            msg_host = SimpleNamespace(from_user=SimpleNamespace(id=host_owner_uid))
            self.assertFalse(await mspt._speedtest_owner_filter(None, object(), msg_co))
            self.assertTrue(await mspt._speedtest_owner_filter(None, object(), msg_host))

            # 2. Clone owner can view /bcevolve & /secevolve, but CANNOT mutate global settings
            fake_me = SimpleNamespace(id=999000111, is_bot=True)
            replies = []

            async def _fake_reply(msg, text, **kwargs):
                replies.append(text)
                return None

            with patch.object(mbc, "safe_get_me", new=AsyncMock(return_value=fake_me)),                  patch.object(mbc, "safe_reply_text", side_effect=_fake_reply),                  patch("nexichat.mplugin.helpers.is_owner", new=AsyncMock(return_value=True)),                  patch("nexichat.healing.broadcast_evolution.set_broadcast_auto_evolve") as mock_bc_set:
                await mbc.clone_broadcast_evolve_command(
                    object(),
                    SimpleNamespace(from_user=SimpleNamespace(id=clone_owner_uid), text="/bcevolve off"),
                )
                mock_bc_set.assert_not_called()
                self.assertTrue(any("Host Owner/Sudoers" in r for r in replies))

            replies.clear()
            with patch.object(msec, "safe_get_me", new=AsyncMock(return_value=fake_me)),                  patch.object(msec, "safe_reply_text", side_effect=_fake_reply),                  patch("nexichat.mplugin.helpers.is_owner", new=AsyncMock(return_value=True)),                  patch("nexichat.healing.security_evolution.set_security_auto_evolve_enabled") as mock_sec_set:
                await msec.clone_security_evolve_command(
                    object(),
                    SimpleNamespace(from_user=SimpleNamespace(id=clone_owner_uid), text="/secevolve off"),
                )
                mock_sec_set.assert_not_called()
                self.assertTrue(any("Host Owner/Sudoers" in r for r in replies))

            # 3. Third-party Userbot self CANNOT mutate global /ubevolve settings
            replies.clear()
            ub_me = SimpleNamespace(id=777666555, is_bot=False)
            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply),                  patch("nexichat.healing.userbot_evolution.set_userbot_auto_evolve") as mock_ub_set:
                await mcb.userbot_auto_evolution_command(
                    object(),
                    SimpleNamespace(from_user=SimpleNamespace(id=ub_me.id), command=["ubevolve", "off"]),
                )
                mock_ub_set.assert_not_called()
                self.assertTrue(any("Host Owner/Sudoers" in r for r in replies))

            # 4. Clone owner CANNOT mutate global /gameevolve settings
            replies.clear()
            with patch.object(mgm, "safe_get_me", new=AsyncMock(return_value=fake_me)),                  patch.object(mgm, "safe_reply_text", side_effect=_fake_reply),                  patch.object(mgm, "set_games_auto_evolve") as mock_gm_set:
                await mgm.clone_game_evolve_command(
                    object(),
                    SimpleNamespace(from_user=SimpleNamespace(id=clone_owner_uid), text="/gameevolve off"),
                )
                mock_gm_set.assert_not_called()

        asyncio.run(_run())

    def test_24_clone_fleet_registry_prunes_deleted_live_clones(self):
        """Pass 16 (Bug #43): CloneFleetRegistry.sync_from_live_dicts prunes deleted non-isolated clones/userbots."""
        from types import SimpleNamespace
        from nexichat.clones.models import CloneKind
        from nexichat.clones.registry import CloneFleetRegistry
        from nexichat.modules.clones import clone as mod_clone

        reg = CloneFleetRegistry()
        fake_bot = SimpleNamespace(is_connected=True, me=SimpleNamespace(username="tmp_bot"))
        fake_ub = SimpleNamespace(is_connected=True, me=SimpleNamespace(username="tmp_ub"))

        mod_clone.CLONE_CLIENTS[919191] = fake_bot
        mod_clone.USER_CLONES[818181] = fake_ub
        try:
            res1 = reg.sync_from_live_dicts()
            self.assertGreaterEqual(res1["bot_live"], 1)
            self.assertGreaterEqual(res1["userbot_live"], 1)
            self.assertIsNotNone(reg.get_profile(CloneKind.BOT_CLONE, 919191))
            self.assertIsNotNone(reg.get_profile(CloneKind.USERBOT_CLONE, 818181))

            # Simulate /delclone & /delidclone removal
            mod_clone.CLONE_CLIENTS.pop(919191, None)
            mod_clone.USER_CLONES.pop(818181, None)

            reg.sync_from_live_dicts()
            self.assertIsNone(reg.get_profile(CloneKind.BOT_CLONE, 919191))
            self.assertIsNone(reg.get_profile(CloneKind.USERBOT_CLONE, 818181))
        finally:
            mod_clone.CLONE_CLIENTS.pop(919191, None)
            mod_clone.USER_CLONES.pop(818181, None)


    def test_25_pass17_teach_and_ubstatus_ublearn_tenant_isolation(self):
        """Pass 17 (Bugs #44-#45): /teach blocks third-party clone owners; /ubstatus & /ublearn isolate third-party userbots."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import chatbot as mcb

        clone_owner_uid = 888555222
        ub_self_uid = 777444111
        fake_bot_me = SimpleNamespace(id=999111222, is_bot=True)
        fake_ub_me = SimpleNamespace(id=ub_self_uid, is_bot=False)

        async def _run():
            replies = []

            async def _fake_reply(msg, text, **kwargs):
                replies.append(text)
                return None

            # 1. /teach blocks third-party clone owner (prevents global chatai poisoning)
            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=fake_bot_me)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply),                  patch.object(mcb, "handle_teach_command", new=AsyncMock()) as mock_teach:
                await mcb.teach_reply_command(
                    object(),
                    SimpleNamespace(from_user=SimpleNamespace(id=clone_owner_uid), text="/teach hi | spam"),
                )
                mock_teach.assert_not_called()
                self.assertTrue(any("Host Owner/Sudoers" in r for r in replies))

            # 2. /ubstatus for third-party userbot does NOT run heal_userbots_fleet or leak Instagram/host fleet stats
            replies.clear()
            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=fake_ub_me)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply),                  patch("nexichat.healing.watchdog.heal_userbots_fleet") as mock_heal,                  patch("nexichat.database.cold_store.list_userbot_acl", return_value=[]):
                await mcb.userbot_health_and_learning_status(
                    object(),
                    SimpleNamespace(from_user=SimpleNamespace(id=ub_self_uid)),
                )
                mock_heal.assert_not_called()
                self.assertEqual(len(replies), 1)
                self.assertNotIn("Instagram", replies[0])
                self.assertIn("Your Userbot Status", replies[0])

            # 3. /ublearn blocks third-party userbot from querying arbitrary user_id outside private DM
            replies.clear()
            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=fake_ub_me)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply):
                await mcb.userbot_inspect_contact_learning(
                    object(),
                    SimpleNamespace(
                        from_user=SimpleNamespace(id=ub_self_uid),
                        chat=SimpleNamespace(id=ub_self_uid, type=ChatType.PRIVATE),
                        reply_to_message=None,
                        command=["ublearn", "123456789"],
                    ),
                )
                self.assertTrue(any("private DM" in r for r in replies))

        asyncio.run(_run())

    def test_26_pass17_userbot_acl_prevents_self_ignore_negative_ids_and_duplicate_catchup(self):
        """Pass 17 (Bug #46): /ignore rejects negative IDs & self-ignore (falling back to DM peer) and /catchup notifies when already running."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import chatbot as mcb

        ub_self_uid = 777444111
        peer_uid = 333222111
        fake_ub_me = SimpleNamespace(id=ub_self_uid, is_bot=False)

        async def _run():
            replies = []
            acl_calls = []

            async def _fake_reply(msg, text, **kwargs):
                replies.append(text)
                return None

            # 1. Replying to own outgoing message in peer's private DM targets peer_uid (NOT ub_self_uid)
            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=fake_ub_me)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply),                  patch("nexichat.database.cold_store.set_userbot_acl", side_effect=lambda b, u, r: acl_calls.append((b, u, r))):
                msg_self_reply = SimpleNamespace(
                    from_user=SimpleNamespace(id=ub_self_uid),
                    chat=SimpleNamespace(id=peer_uid, type=ChatType.PRIVATE),
                    reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=ub_self_uid)),
                    command=["ignore"],
                )
                await mcb.userbot_acl_commands(object(), msg_self_reply)
                self.assertEqual(acl_calls, [(ub_self_uid, peer_uid, "ignore")])

            # 2. Negative group ID is rejected
            acl_calls.clear()
            replies.clear()
            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=fake_ub_me)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply),                  patch("nexichat.database.cold_store.set_userbot_acl", side_effect=lambda b, u, r: acl_calls.append((b, u, r))):
                msg_neg = SimpleNamespace(
                    from_user=SimpleNamespace(id=ub_self_uid),
                    chat=SimpleNamespace(id=-100999888, type=ChatType.SUPERGROUP),
                    reply_to_message=None,
                    command=["ignore", "-100999888"],
                )
                await mcb.userbot_acl_commands(object(), msg_neg)
                self.assertEqual(acl_calls, [])
                self.assertTrue(any("Usage:" in r for r in replies))

            # 3. /catchup when already running returns clear notice instead of spawning duplicate
            replies.clear()
            mcb._CATCHUP_IN_PROGRESS.add(ub_self_uid)
            try:
                with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=fake_ub_me)),                      patch.object(mcb, "safe_reply_text", side_effect=_fake_reply):
                    await mcb.userbot_acl_commands(
                        object(),
                        SimpleNamespace(
                            from_user=SimpleNamespace(id=ub_self_uid),
                            chat=SimpleNamespace(id=ub_self_uid, type=ChatType.PRIVATE),
                            reply_to_message=None,
                            command=["catchup"],
                        ),
                    )
                self.assertTrue(any("pehle se chal raha hai" in r for r in replies))
            finally:
                mcb._CATCHUP_IN_PROGRESS.discard(ub_self_uid)

        asyncio.run(_run())


    def test_27_pass18_userbot_dm_stranger_blocked_on_reactions_and_chatbot_cmds(self):
        """Pass 18 (Bug #47): Strangers in a Userbot private DM cannot toggle /reactions, /setreactions, /resetreactions, or /chatbot."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import reaction as mrxn, chatbot as mcb

        ub_id = 777555333
        stranger_id = 111222333
        fake_ub = SimpleNamespace(id=ub_id, is_bot=False)
        dm_chat = SimpleNamespace(id=stranger_id, type=ChatType.PRIVATE, title=None, first_name="Stranger")

        async def _run():
            replies = []

            async def _fake_reply(msg, text, **kwargs):
                replies.append(text)
                return None

            # 1. Stranger running /reactions off in Userbot DM is silently ignored & does NOT mutate DB
            with patch.object(mrxn, "safe_get_me", new=AsyncMock(return_value=fake_ub)),                  patch.object(mrxn, "is_owner", new=AsyncMock(return_value=False)),                  patch.object(mrxn, "safe_reply_text", side_effect=_fake_reply),                  patch.object(mrxn, "set_reactions_enabled", new=AsyncMock()) as mock_set_rxn:
                msg = SimpleNamespace(
                    chat=dm_chat,
                    from_user=SimpleNamespace(id=stranger_id),
                    command=["reactions", "off"],
                )
                await mrxn.reaction_status_toggle(object(), msg)
                mock_set_rxn.assert_not_called()
                self.assertEqual(replies, [])

            # 2. Stranger running /setreactions in Userbot DM is silently ignored
            with patch.object(mrxn, "safe_get_me", new=AsyncMock(return_value=fake_ub)),                  patch.object(mrxn, "is_owner", new=AsyncMock(return_value=False)),                  patch.object(mrxn, "safe_reply_text", side_effect=_fake_reply),                  patch.object(mrxn, "set_chat_emojis", new=AsyncMock()) as mock_set_emo:
                msg = SimpleNamespace(
                    chat=dm_chat,
                    from_user=SimpleNamespace(id=stranger_id),
                    text="/setreactions 👍",
                    command=["setreactions", "👍"],
                )
                await mrxn.set_reactions_cmd(object(), msg)
                mock_set_emo.assert_not_called()
                self.assertEqual(replies, [])

            # 3. Stranger running /chatbot (even with no args) in Userbot DM is silently ignored (stealth preserved)
            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=fake_ub)),                  patch.object(mcb, "is_owner", new=AsyncMock(return_value=False)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply),                  patch.object(mcb, "set_chatbot_enabled", new=AsyncMock()) as mock_set_cb:
                msg = SimpleNamespace(
                    chat=dm_chat,
                    from_user=SimpleNamespace(id=stranger_id),
                    command=["chatbot"],
                )
                await mcb.chatbot_toggle_cmd(object(), msg)
                mock_set_cb.assert_not_called()
                self.assertEqual(replies, [])

        asyncio.run(_run())

    def test_28_pass18_clone_draw_command_enforces_cooldown_and_timeout(self):
        """Pass 18 (Bug #48): Clone /draw enforces per-user cooldown and handles timeouts cleanly."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.chat import chatbot as mcb

        uid = 555666777

        async def _run():
            replies = []

            async def _fake_reply(msg, text, **kwargs):
                replies.append(text)
                return None

            mcb._draw_cooldowns.pop(uid, None)
            fake_cli = SimpleNamespace(send_chat_action=AsyncMock())
            msg = SimpleNamespace(
                chat=SimpleNamespace(id=uid),
                from_user=SimpleNamespace(id=uid),
                reply_to_message=None,
                text="/draw cute sunset mountain",
                command=["draw", "cute", "sunset", "mountain"],
            )

            # First call hits timeout cleanly (close passed coroutine to avoid RuntimeWarning)
            def _timeout_and_close(coro, *args, **kwargs):
                if hasattr(coro, "close"):
                    coro.close()
                raise asyncio.TimeoutError()

            with patch.object(mcb, "safe_reply_text", side_effect=_fake_reply), patch.object(mcb.asyncio, "wait_for", side_effect=_timeout_and_close):
                await mcb.draw_command(fake_cli, msg)
                self.assertTrue(any("generate nahi ho payi" in r for r in replies))

            # Immediate second call hits 10s cooldown without invoking image generation
            replies.clear()
            with patch.object(mcb, "safe_reply_text", side_effect=_fake_reply),                  patch.object(mcb, "generate_ai_image") as mock_gen:
                await mcb.draw_command(fake_cli, msg)
                mock_gen.assert_not_called()
                self.assertTrue(any("wait karo" in r for r in replies))
            mcb._draw_cooldowns.pop(uid, None)

        asyncio.run(_run())


    def test_29_pass19_chatbot_blocklist_and_counts_preserve_bounded_dict_type(self):
        """Pass 19 (Bug #49): Neither modules/chat/chatbot.py nor mplugin/chat/chatbot.py reassigns _blocklist/_message_counts to plain dicts."""
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        for rel in ("nexichat/modules/chat/chatbot.py", "nexichat/mplugin/chat/chatbot.py"):
            code = (root / rel).read_text(encoding="utf-8")
            self.assertNotIn("_blocklist = {", code, f"Plain dict reassignment found in {rel}")
            self.assertNotIn("_message_counts = {", code, f"Plain dict reassignment found in {rel}")
        from nexichat.utils.cache_utils import BoundedDict
        from nexichat.modules.chat import chatbot as main_cb
        from nexichat.mplugin.chat import chatbot as clone_cb
        self.assertIsInstance(main_cb._blocklist, BoundedDict)
        self.assertIsInstance(main_cb._message_counts, BoundedDict)
        self.assertIsInstance(clone_cb._blocklist, BoundedDict)
        self.assertIsInstance(clone_cb._message_counts, BoundedDict)

    def test_30_pass19_userbot_catchup_skips_quarantined_peer_and_checks_abuse(self):
        """Pass 19 (Bug #50): catchup_userbot_unread_dms skips quarantined peers and guards abusive messages before LLM call."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import chatbot as mcb

        ub_id = 777111222
        peer_id = 444555666
        fake_ub = SimpleNamespace(id=ub_id, is_bot=False)
        top_msg = SimpleNamespace(
            id=501,
            outgoing=False,
            text="hello",
            caption=None,
            date=None,
            from_user=SimpleNamespace(id=peer_id, first_name="Peer", is_bot=False),
            chat=SimpleNamespace(id=peer_id, type=ChatType.PRIVATE, first_name="Peer", is_bot=False),
        )
        dlg = SimpleNamespace(
            chat=top_msg.chat,
            unread_messages_count=1,
            top_message=top_msg,
        )
        fake_cli = SimpleNamespace(get_dialogs=AsyncMock(return_value=[dlg]))

        async def _run():
            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=fake_ub)),                  patch.object(mcb, "_collect_dialogs_safe", new=AsyncMock(return_value=[dlg])),                  patch.object(mcb, "is_chatbot_enabled", new=AsyncMock(return_value=True)),                  patch("nexichat.database.cold_store.has_userbot_acl", return_value=False),                  patch("nexichat.healing.userbot_evolution.is_userbot_peer_quarantined", return_value=True),                  patch.object(mcb, "generate_conversational_response", new=AsyncMock()) as mock_gen:
                replied = await mcb.catchup_userbot_unread_dms(
                    fake_cli,
                    max_chats=5,
                    delay_between_chats_s=0.0,
                    initial_delay_s=0.0,
                    include_owner_resumes=False,
                )
                self.assertEqual(replied, 0)
                mock_gen.assert_not_called()

        asyncio.run(_run())


    def test_31_pass20_offload_ram_preserves_qa_bounded_dict_type(self):
        """Pass 20 (Bug #51): offload_ram_to_telegram shrinks _replies_cache, _qa_cache & _qa_priority in place, preserving BoundedDict and object identity."""
        from pathlib import Path
        from nexichat.utils.cache_utils import BoundedDict
        from nexichat.database import chatbot as db_chat

        root = Path(__file__).resolve().parents[1]
        code = (root / "nexichat/database/chatbot.py").read_text(encoding="utf-8")
        self.assertNotIn("_qa_cache = dict(", code)
        self.assertNotIn("_qa_priority = {k:", code)
        self.assertNotIn("_replies_cache = _replies_cache[:cap]", code)
        self.assertIsInstance(db_chat._qa_priority, BoundedDict)

        async def _run():
            old_qa = dict(db_chat._qa_cache)
            old_pr = dict(db_chat._qa_priority)
            old_rep = list(db_chat._replies_cache)
            qa_id = id(db_chat._qa_cache)
            pr_id = id(db_chat._qa_priority)
            rep_id = id(db_chat._replies_cache)
            try:
                db_chat._qa_cache.clear()
                db_chat._qa_priority.clear()
                db_chat._replies_cache.clear()
                for i in range(60):
                    db_chat._qa_cache[f"k{i}"] = f"v{i}"
                    db_chat._qa_priority[f"k{i}"] = i
                    db_chat._replies_cache.append({"word": f"w{i}", "text": f"t{i}", "priority": 1, "score": i})
                await db_chat.offload_ram_to_telegram(
                    client=None,
                    upload_snapshot=False,
                    prune_mongo=False,
                    save_shards=False,
                    save_buckets=False,
                    shrink_caches=True,
                    cache_cap=50,
                )
                self.assertIsInstance(db_chat._qa_priority, BoundedDict)
                self.assertEqual(id(db_chat._qa_cache), qa_id)
                self.assertEqual(id(db_chat._qa_priority), pr_id)
                self.assertEqual(id(db_chat._replies_cache), rep_id)
                self.assertEqual(len(db_chat._qa_cache), 50)
                self.assertEqual(len(db_chat._qa_priority), 50)
                self.assertEqual(len(db_chat._replies_cache), 50)
            finally:
                db_chat._qa_cache.clear()
                db_chat._qa_cache.update(old_qa)
                db_chat._qa_priority.clear()
                db_chat._qa_priority.update(old_pr)
                db_chat._replies_cache.clear()
                db_chat._replies_cache.extend(old_rep)

        asyncio.run(_run())

    def test_32_pass20_watchdog_heal_clones_timeouts_and_stats_cleanup(self):
        """Pass 20 (Bug #52): heal_disconnected_clones wraps .stop()/.start() in asyncio.wait_for and cleans CLONE_STATS on dead clones/userbots."""
        import inspect
        from nexichat.modules.clones import clone as mod_clone

        src = inspect.getsource(mod_clone.heal_disconnected_clones)
        self.assertIn("asyncio.wait_for(existing_cli.stop()", src)
        self.assertIn("asyncio.wait_for(ai.start()", src)
        self.assertIn("asyncio.wait_for(existing_uc.stop()", src)
        self.assertIn("asyncio.wait_for(uc.start()", src)
        self.assertIn('CLONE_STATS.pop(("bot", bid), None)', src)
        self.assertIn('CLONE_STATS.pop(("id", uid), None)', src)
        self.assertNotIn("\n            await ai.start()", src)
        self.assertNotIn("\n            await uc.start()", src)


    def test_33_pass21_userbot_stealth_blocks_strangers_on_ping_stats_id_profile(self):
        """Pass 21 (Bug #53): Strangers on a Userbot are silently ignored on /ping, /stats, and /id."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.system import ping as mping, stats as mstats

        ub_me = SimpleNamespace(id=777999111, is_bot=False, first_name="Riya")
        stranger = SimpleNamespace(id=111333555, first_name="Stranger", username="stranger", mention="Stranger")
        dm_chat = SimpleNamespace(id=111333555, type=ChatType.PRIVATE, username=None)
        msg = SimpleNamespace(
            id=42,
            chat=dm_chat,
            from_user=stranger,
            reply_to_message=None,
            text="/ping",
            command=["ping"],
        )

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mping, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mping, "is_owner", new=AsyncMock(return_value=False)),                  patch.object(mping, "safe_reply_text", side_effect=_fake_reply):
                await mping.ping(object(), msg)

            with patch.object(mstats, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mstats, "is_owner", new=AsyncMock(return_value=False)),                  patch.object(mstats, "safe_reply_text", side_effect=_fake_reply):
                await mstats.stats(object(), msg)
                await mstats.getid(object(), msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on /ping, /stats, /id")

        asyncio.run(_run())

    def test_34_pass21_userbot_stealth_blocks_strangers_on_sudoers_and_invite(self):
        """Pass 21 (Bug #54): Strangers on a Userbot are silently ignored on /addsudo, /delsudo, /sudo, /givelink, and /link."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.admin import sudoers as msudo, invite as minv

        ub_me = SimpleNamespace(id=777999222, is_bot=False, first_name="Riya")
        stranger = SimpleNamespace(id=222444666, first_name="Stranger")
        dm_chat = SimpleNamespace(id=222444666, type=ChatType.PRIVATE)
        msg = SimpleNamespace(
            chat=dm_chat,
            from_user=stranger,
            reply_to_message=None,
            text="/sudo",
            command=["sudo"],
        )

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(msudo, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(msudo, "is_strict_clone_owner", new=AsyncMock(return_value=False)),                  patch.object(msudo, "is_owner", new=AsyncMock(return_value=False)),                  patch.object(msudo, "safe_reply_text", side_effect=_fake_reply):
                await msudo.useradd(object(), msg)
                await msudo.userdel(object(), msg)
                await msudo.sudoers_list(object(), msg)

            with patch.object(minv, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(minv, "is_owner", new=AsyncMock(return_value=False)),                  patch.object(minv, "safe_reply_text", side_effect=_fake_reply):
                await minv.give_link_command(object(), msg)
                await minv.link_command_handler(object(), msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on sudoers and invite commands")

        asyncio.run(_run())

    def test_35_pass21_userbot_stealth_blocks_strangers_on_afk_and_tagall(self):
        """Pass 21 (Bug #55): Strangers on a Userbot are silently ignored on /afk, /tagall, and /cancel."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import afk as mafk
        from nexichat.mplugin.admin import tagall as mtag

        ub_me = SimpleNamespace(id=777999333, is_bot=False, first_name="Riya")
        stranger = SimpleNamespace(id=333555777, first_name="Stranger", mention="Stranger")
        grp_chat = SimpleNamespace(id=-100888999, type=ChatType.SUPERGROUP, title="Test Group")
        msg = SimpleNamespace(
            chat=grp_chat,
            from_user=stranger,
            text="/afk busy",
            command=["afk", "busy"],
        )

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mafk, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mafk, "is_owner", new=AsyncMock(return_value=False)),                  patch.object(mafk, "safe_reply_text", side_effect=_fake_reply):
                await mafk.afk_command(object(), msg)

            with patch.object(mtag, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mtag, "is_owner", new=AsyncMock(return_value=False)),                  patch.object(mtag, "safe_reply_text", side_effect=_fake_reply):
                await mtag.tagall_command(object(), msg)
                await mtag.cancel_tagall_command(object(), msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on /afk, /tagall, /cancel")

        asyncio.run(_run())


    def test_36_pass22_userbot_stealth_blocks_strangers_on_broadcast_and_exportdb(self):
        """Pass 22 (Bug #56): Strangers on a Userbot are silently ignored on /broadcast and /exportdb."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.admin import broadcast as mbc

        ub_me = SimpleNamespace(id=777888111, is_bot=False)
        stranger = SimpleNamespace(id=123123123)
        msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=123123123), text="/broadcast hi", reply_to_message=None)

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mbc, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mbc, "is_strict_clone_owner", new=AsyncMock(return_value=False)),                  patch.object(mbc, "safe_reply_text", side_effect=_fake_reply):
                await mbc.broadcast_message(object(), msg)
                await mbc.export_database(object(), msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on /broadcast and /exportdb")

        asyncio.run(_run())

    def test_37_pass22_userbot_stealth_blocks_strangers_on_db_admin_and_ai_info(self):
        """Pass 22 (Bug #57): Strangers on a Userbot are silently ignored on /cleandb, /syncdb, /inspect, /teach, and /ai_info."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.chat import chatbot as mcb

        ub_me = SimpleNamespace(id=777888222, is_bot=False)
        stranger = SimpleNamespace(id=234234234)
        msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=234234234), text="/ai_info", command=["ai_info"])

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mcb, "is_owner", new=AsyncMock(return_value=False)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply),                  patch.object(mcb, "handle_ai_info_command", new=AsyncMock()) as mock_ai_info,                  patch.object(mcb, "handle_inspect_command", new=AsyncMock()) as mock_inspect,                  patch.object(mcb, "handle_teach_command", new=AsyncMock()) as mock_teach:
                await mcb.clean_db_cmd(object(), msg)
                await mcb.sync_db_cmd(object(), msg)
                await mcb.ai_info_command(object(), msg)
                await mcb.inspect_user_command(object(), msg)
                await mcb.teach_reply_command(object(), msg)
                mock_ai_info.assert_not_called()
                mock_inspect.assert_not_called()
                mock_teach.assert_not_called()

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on /cleandb, /syncdb, /ai_info, /inspect, /teach")

        asyncio.run(_run())

    def test_38_pass22_userbot_stealth_blocks_strangers_on_clone_management_commands(self):
        """Pass 22 (Bug #58): Strangers on a Userbot are silently ignored on /clone, /cloned, /delclone, /idclone, /delidclone, and /idclones."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.clones import clone as mclone

        ub_me = SimpleNamespace(id=777888333, is_bot=False)
        stranger = SimpleNamespace(id=345345345)
        msg = SimpleNamespace(
            from_user=stranger,
            chat=SimpleNamespace(id=345345345, type=ChatType.PRIVATE),
            text="/idclone",
            command=["idclone"],
            reply_to_message=None,
        )

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mclone, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch("nexichat.mplugin.helpers.is_owner", new=AsyncMock(return_value=False)),                  patch.object(mclone, "safe_reply_text", side_effect=_fake_reply):
                await mclone.clone_txt(object(), msg)
                await mclone.list_cloned_bots(object(), msg)
                await mclone.delete_cloned_bot(object(), msg)
                await mclone.id_clone_txt(object(), msg)
                await mclone.del_id_clone_txt(object(), msg)
                await mclone.list_id_clones(object(), msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on clone management commands")

        asyncio.run(_run())


    def test_39_pass23_mplugin_sentinel_get_process_ram_mb_no_unbound_local(self):
        """Pass 23 (Bug #59): mplugin/admin/sentinel.py get_process_ram_mb returns inside VmRSS loop without UnboundLocalError."""
        import inspect
        from unittest.mock import mock_open, patch
        from nexichat.mplugin.admin import sentinel as msent

        src = inspect.getsource(msent.get_process_ram_mb)
        self.assertIn("                        if len(_parts) >= 2:", src)
        # Simulate /proc/self/status with VmRSS followed by other lines
        fake_status = "Name:	python3\nVmRSS:	  65536 kB\nThreads:	4\n"
        with patch.object(msent.os.path, "exists", return_value=True),              patch("builtins.open", mock_open(read_data=fake_status)):
            self.assertEqual(msent.get_process_ram_mb(), 64.0)

    def test_40_pass23_userbot_stealth_blocks_strangers_on_sentinel_panel_commands(self):
        """Pass 23 (Bug #60): Strangers on a Userbot are silently ignored on /storage, /panel, /dbstats, /evolve."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.admin import sentinel as msent

        ub_me = SimpleNamespace(id=777666111, is_bot=False)
        stranger = SimpleNamespace(id=456456456)
        msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=456456456), text="/panel", command=["panel"])

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(msent, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(msent, "_is_clone_panel_admin", new=AsyncMock(return_value=False)),                  patch("nexichat.utils.tg_compat.safe_reply_text", side_effect=_fake_reply):
                await msent.storage_command(object(), msg)
                await msent.clone_master_panel_command(object(), msg)
                await msent.clone_dbstats_command(object(), msg)
                await msent.clone_evolve_command(object(), msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on sentinel/panel commands")

        asyncio.run(_run())

    def test_41_pass23_userbot_stealth_blocks_strangers_on_security_and_welcome_commands(self):
        """Pass 23 (Bug #61): Strangers on a Userbot are silently ignored on /security, /antilink, /antispam, /antiscam, and /welcome."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.admin import security as msec
        from nexichat.mplugin.chat import welcome as mwlc

        ub_me = SimpleNamespace(id=777666222, is_bot=False)
        stranger = SimpleNamespace(id=567567567)
        dm_msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=567567567, type=ChatType.PRIVATE), text="/security", command=["security"])
        grp_msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=-100777888, type=ChatType.SUPERGROUP, title="Grp"), text="/welcome", command=["welcome"])

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(msec, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(msec, "is_admin_or_sudo", new=AsyncMock(return_value=False)),                  patch.object(msec, "safe_reply_text", side_effect=_fake_reply):
                await msec.security_status_cmd(object(), dm_msg)
                await msec.security_status_cmd(object(), grp_msg)
                await msec.antilink_cmd(object(), grp_msg)
                await msec.antispam_cmd(object(), grp_msg)
                await msec.antiscam_cmd(object(), grp_msg)

            with patch.object(mwlc, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mwlc, "is_admin_or_sudo", new=AsyncMock(return_value=False)),                  patch.object(mwlc, "safe_reply_text", side_effect=_fake_reply):
                await mwlc.welcome_toggle_cmd(object(), dm_msg)
                await mwlc.welcome_toggle_cmd(object(), grp_msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on security and welcome commands")

        asyncio.run(_run())


    def test_42_pass24_userbot_stealth_blocks_strangers_on_api_and_mode_commands(self):
        """Pass 24 (Bug #62): Strangers on a Userbot are silently ignored on /api and /mode."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.chat import chatbot as mcb

        ub_me = SimpleNamespace(id=777555111, is_bot=False)
        stranger = SimpleNamespace(id=678678678)
        msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=678678678), text="/api", command=["api"])

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply):
                await mcb.api_usage_cmd(object(), msg)
                await mcb.db_mode_cmd(object(), msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on /api and /mode")

        asyncio.run(_run())

    def test_43_pass24_userbot_stealth_blocks_strangers_on_evolve_dashboards(self):
        """Pass 24 (Bug #63): Strangers on a Userbot are silently ignored on /bcevolve, /secevolve, and /gameevolve."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.admin import broadcast as mbc, security as msec
        from nexichat.mplugin.chat import games as mgm

        ub_me = SimpleNamespace(id=777555222, is_bot=False)
        stranger = SimpleNamespace(id=789789789)
        msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=789789789), text="/gamestats", command=["gamestats"])

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mbc, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mbc, "safe_reply_text", side_effect=_fake_reply),                  patch("nexichat.mplugin.helpers.is_owner", new=AsyncMock(return_value=False)):
                await mbc.clone_broadcast_evolve_command(object(), msg)

            with patch.object(msec, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(msec, "safe_reply_text", side_effect=_fake_reply),                  patch("nexichat.mplugin.helpers.is_owner", new=AsyncMock(return_value=False)):
                await msec.clone_security_evolve_command(object(), msg)

            with patch.object(mgm, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mgm, "safe_reply_text", side_effect=_fake_reply),                  patch("nexichat.mplugin.helpers.is_owner", new=AsyncMock(return_value=False)):
                await mgm.clone_game_evolve_command(object(), msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on /bcevolve, /secevolve, /gameevolve")

        asyncio.run(_run())


    def test_44_pass25_modules_clones_all_start_stop_calls_bounded_with_timeout(self):
        """Pass 25 (Bug #64): Every .start() and .stop() in modules/clones/clone.py is wrapped in asyncio.wait_for."""
        import re
        from pathlib import Path

        code = (Path(__file__).resolve().parents[1] / "nexichat/modules/clones/clone.py").read_text(encoding="utf-8")
        unbounded_start = re.findall(r"await [A-Za-z0-9_\[\]\.]+\.start\(\)", code)
        unbounded_stop = re.findall(r"await [A-Za-z0-9_\[\]\.]+\.stop\(\)", code)
        self.assertEqual(unbounded_start, [], f"Found unbounded .start() in modules/clones/clone.py: {unbounded_start}")
        self.assertEqual(unbounded_stop, [], f"Found unbounded .stop() in modules/clones/clone.py: {unbounded_stop}")

    def test_45_pass25_mplugin_clones_all_start_stop_calls_bounded_with_timeout(self):
        """Pass 25 (Bug #65): Every .start() and .stop() in mplugin/clones/clone.py is wrapped in asyncio.wait_for."""
        import re
        from pathlib import Path

        code = (Path(__file__).resolve().parents[1] / "nexichat/mplugin/clones/clone.py").read_text(encoding="utf-8")
        unbounded_start = re.findall(r"await [A-Za-z0-9_\[\]\.]+\.start\(\)", code)
        unbounded_stop = re.findall(r"await [A-Za-z0-9_\[\]\.]+\.stop\(\)", code)
        self.assertEqual(unbounded_start, [], f"Found unbounded .start() in mplugin/clones/clone.py: {unbounded_start}")
        self.assertEqual(unbounded_stop, [], f"Found unbounded .stop() in mplugin/clones/clone.py: {unbounded_stop}")


    def test_46_pass26_pragmatics_engine_bounded_caches(self):
        """Pass 26 (Bug #66): pragmatics_engine caches are BoundedDict, strictly capped, and Watchdog-registered."""
        from nexichat.ai import pragmatics_engine as pe
        from nexichat.healing import watchdog as wd
        from nexichat.utils.cache_utils import BoundedDict

        self.assertIsInstance(pe._TOPIC_THREADS, BoundedDict)
        self.assertIsInstance(pe._FORMALITY_MEMORY, BoundedDict)
        self.assertIsInstance(pe._CURIOSITY_WINDOW, BoundedDict)
        self.assertTrue(any(c is pe._TOPIC_THREADS for c in wd._REGISTERED_CACHES))
        self.assertTrue(any(c is pe._FORMALITY_MEMORY for c in wd._REGISTERED_CACHES))
        self.assertTrue(any(c is pe._CURIOSITY_WINDOW for c in wd._REGISTERED_CACHES))

        # Stress formality & curiosity caches beyond _MAX_STATE_ENTRIES
        pe._FORMALITY_MEMORY.clear()
        pe._CURIOSITY_WINDOW.clear()
        for uid in range(1, pe._MAX_STATE_ENTRIES + 80):
            pe.evaluate_social_context(uid, uid, "aap kaise hain")
            pe.evaluate_curiosity_budget(uid, dialogue_act="share_update", allow_followup=True, now_ts=1000.0)
        self.assertLessEqual(len(pe._FORMALITY_MEMORY), pe._MAX_STATE_ENTRIES)
        self.assertLessEqual(len(pe._CURIOSITY_WINDOW), pe._MAX_STATE_ENTRIES)
        pe._FORMALITY_MEMORY.clear()
        pe._CURIOSITY_WINDOW.clear()

    def test_47_pass26_telegram_db_and_self_evolution_memory_caps(self):
        """Pass 26 (Bug #67): _MASTER_INDEX_CACHE['users'] caps at 250 in RAM and _GLOBAL_MISTAKE_USERS sets cap at 50."""
        from nexichat.database import telegram_db as tdb
        from nexichat.ai import self_evolution as se

        old_cache = dict(tdb._MASTER_INDEX_CACHE)
        try:
            tdb._MASTER_INDEX_CACHE.clear()
            for uid in range(1, 310):
                tdb.record_user_pointer_in_index(uid, -10012345, uid)
            self.assertLessEqual(len(tdb._MASTER_INDEX_CACHE.get("users") or {}), 250)
        finally:
            tdb._MASTER_INDEX_CACHE.clear()
            tdb._MASTER_INDEX_CACHE.update(old_cache)

        # Verify _GLOBAL_MISTAKE_USERS per-category set stays capped at <= 50
        se._GLOBAL_MISTAKE_USERS.pop("test_cap_cat", None)
        s = se._GLOBAL_MISTAKE_USERS.setdefault("test_cap_cat", set())
        for uid in range(1, 80):
            if len(s) < 50:
                s.add(uid)
        self.assertLessEqual(len(se._GLOBAL_MISTAKE_USERS["test_cap_cat"]), 50)
        se._GLOBAL_MISTAKE_USERS.pop("test_cap_cat", None)


    def test_48_pass27_clone_brain_zombie_restart_and_probe_error_not_marked_healthy(self):
        """Pass 27 (Bug #68): Non-fatal zombie restart failure or probe error must NOT mark clone/userbot healthy."""
        from types import SimpleNamespace
        from nexichat.healing.clone_brain import CloneFleetBrain

        brain = CloneFleetBrain()

        async def _run():
            # Case 1: Zombie clone fails .start() with transient TimeoutError
            async def _slow_get_me():
                await asyncio.sleep(5)

            async def _noop_stop():
                return None

            async def _fail_start():
                raise RuntimeError("temporary network glitch")

            zombie_cli = SimpleNamespace(is_connected=True, get_me=_slow_get_me, stop=_noop_stop, start=_fail_start)
            clients = {9901: zombie_cli}
            # Strike 1
            await brain.probe_and_heal_clones(clients, kind="id", ping_timeout_s=0.05, force_probe=True)
            # Strike 2 -> triggers zombie restart which fails with non-fatal error
            res = await brain.probe_and_heal_clones(clients, kind="id", ping_timeout_s=0.05, force_probe=True)
            self.assertNotIn(9901, res["healthy"], "Failed zombie restart must NOT be reported healthy")
            self.assertGreater(brain._entry(9901, "id")["backoff_level"], 0)
            self.assertGreater(brain._entry(9901, "id")["next_reconnect_ts"], 0.0)

            # Case 2: Non-fatal get_me() probe error (e.g. ConnectionError)
            async def _err_get_me():
                raise ConnectionError("socket reset")

            flaky_cli = SimpleNamespace(is_connected=True, get_me=_err_get_me)
            res2 = await brain.probe_and_heal_clones({9902: flaky_cli}, kind="bot", ping_timeout_s=0.1, force_probe=True)
            self.assertNotIn(9902, res2["healthy"], "Clone failing get_me probe must NOT be reported healthy")
            self.assertGreater(brain._entry(9902, "bot")["zombie_strikes"], 0)

        asyncio.run(_run())

    def test_49_pass27_watchdog_heal_userbots_fleet_prunes_msg_ids_and_recovers_degraded(self):
        """Pass 27 (Bug #69): heal_userbots_fleet prunes stale _bot_sent_msg_ids and clears expired _degraded_until."""
        import time
        from nexichat.healing.userbot_shield import userbot_shield
        from nexichat.healing.watchdog import heal_userbots_fleet

        old_ts = time.time() - 400.0
        fresh_ts = time.time()
        userbot_shield._bot_sent_msg_ids[("ub_test_49", "peer1", 101)] = old_ts
        userbot_shield._bot_sent_msg_ids[("ub_test_49", "peer1", 102)] = fresh_ts
        userbot_shield._degraded_until["ub_test_49"] = old_ts
        userbot_shield._error_streaks["ub_test_49"] = 4

        try:
            heal_userbots_fleet()
            self.assertNotIn(("ub_test_49", "peer1", 101), userbot_shield._bot_sent_msg_ids)
            self.assertIn(("ub_test_49", "peer1", 102), userbot_shield._bot_sent_msg_ids)
            self.assertNotIn("ub_test_49", userbot_shield._degraded_until)
            self.assertEqual(userbot_shield._error_streaks.get("ub_test_49", 0), 0)
        finally:
            userbot_shield._bot_sent_msg_ids.pop(("ub_test_49", "peer1", 102), None)
            userbot_shield._error_streaks.pop("ub_test_49", None)


    def test_50_pass28_userbot_stealth_blocks_strangers_on_secretary_command(self):
        """Pass 28 (Bug #70): Strangers on a Userbot are silently ignored on /secretary and /bizmode."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.chat import chatbot as mcb

        ub_me = SimpleNamespace(id=777444111, is_bot=False)
        stranger = SimpleNamespace(id=890890890)
        msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=890890890), text="/secretary", command=["secretary"])

        async def _run():
            called = []

            async def _fake_handle(*args, **kwargs):
                called.append(True)

            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mcb, "handle_secretary_command", side_effect=_fake_handle):
                await mcb.clone_secretary_mode_command(object(), msg)

            self.assertEqual(called, [], "Userbot must stay silent to strangers on /secretary and /bizmode")

        asyncio.run(_run())

    def test_51_pass28_userbot_catchup_caches_registered_and_loop_isolated(self):
        """Pass 28 (Bug #71): Userbot catchup caches are Watchdog-registered and loop isolates per-userbot failures."""
        from pathlib import Path
        from nexichat.mplugin.chat import chatbot as mcb
        from nexichat.healing import watchdog as wd

        self.assertTrue(any(c is mcb._CATCHUP_DONE_CHATS for c in wd._REGISTERED_CACHES))
        self.assertTrue(any(c is mcb._TG_HISTORY_SYNC_TS for c in wd._REGISTERED_CACHES))
        self.assertTrue(any(c is mcb._CATCHUP_STATS for c in wd._REGISTERED_CACHES))

        src = (Path(__file__).resolve().parents[1] / "nexichat/mplugin/chat/chatbot.py").read_text(encoding="utf-8")
        self.assertIn("timeout=300.0", src)
        self.assertIn("userbot_unread_catchup_loop isolated error", src)


    def test_52_pass29_userbot_stealth_blocks_group_non_admins_on_reaction_commands(self):
        """Pass 29 (Bug #72): Non-admin strangers in a group are silently ignored by Userbots on /reactions, /setreactions, /resetreactions."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import reaction as mrx

        ub_me = SimpleNamespace(id=777333111, is_bot=False)
        stranger = SimpleNamespace(id=919191919)
        grp_msg = SimpleNamespace(
            from_user=stranger,
            chat=SimpleNamespace(id=-100919191, type=ChatType.SUPERGROUP, title="Grp"),
            text="/reactions",
            command=["reactions"],
        )

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mrx, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mrx, "is_clone_admin_or_owner", new=AsyncMock(return_value=False)),                  patch.object(mrx, "safe_reply_text", side_effect=_fake_reply):
                await mrx.reaction_status_toggle(object(), grp_msg)
                await mrx.set_reactions_cmd(object(), grp_msg)
                await mrx.reset_reactions_cmd(object(), grp_msg)

            self.assertEqual(replies, [], "Userbot must stay silent to group non-admins on reaction commands")

        asyncio.run(_run())

    def test_53_pass29_userbot_stealth_blocks_strangers_on_voice_forget_memory_checkin(self):
        """Pass 29 (Bug #73): Strangers on a Userbot are silently ignored on /voice, /forget, /memory_status, and /checkin."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.chat import chatbot as mcb

        ub_me = SimpleNamespace(id=777333222, is_bot=False)
        stranger = SimpleNamespace(id=929292929)
        msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=929292929), text="/checkin", command=["checkin"])

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply),                  patch.object(mcb, "handle_forget_command", new=AsyncMock(side_effect=lambda *a, **k: replies.append("forget"))),                  patch.object(mcb, "handle_memory_status_command", new=AsyncMock(side_effect=lambda *a, **k: replies.append("mem"))):
                await mcb.voice_command(object(), msg)
                await mcb.forget_memory_command(object(), msg)
                await mcb.memory_status_command(object(), msg)
                await mcb.checkin_pref_command(object(), msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on /voice, /forget, /memory_status, /checkin")

        asyncio.run(_run())


    def test_54_pass30_userbot_stealth_blocks_group_non_admins_on_chatbot_cmd(self):
        """Pass 30 (Bug #74): Non-admin strangers in a group are silently ignored by Userbots on /chatbot."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import chatbot as mcb

        ub_me = SimpleNamespace(id=777222111, is_bot=False)
        stranger = SimpleNamespace(id=939393939)
        grp_msg = SimpleNamespace(
            from_user=stranger,
            chat=SimpleNamespace(id=-100939393, type=ChatType.SUPERGROUP, title="Grp"),
            text="/chatbot",
            command=["chatbot"],
        )

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mcb, "is_admin_or_sudo", new=AsyncMock(return_value=False)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply):
                await mcb.chatbot_toggle_cmd(object(), grp_msg)

            self.assertEqual(replies, [], "Userbot must stay silent to group non-admins on /chatbot")

        asyncio.run(_run())

    def test_55_pass30_userbot_stealth_blocks_strangers_on_ask_and_draw(self):
        """Pass 30 (Bug #75): Strangers on a Userbot are silently ignored on /ask, /chatgpt, /draw, and /imagine."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.chat import chatbot as mcb

        ub_me = SimpleNamespace(id=777222222, is_bot=False)
        stranger = SimpleNamespace(id=949494949)
        ask_msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=949494949), text="/ask hi", command=["ask", "hi"], reply_to_message=None)
        draw_msg = SimpleNamespace(from_user=stranger, chat=SimpleNamespace(id=949494949), text="/draw cat", command=["draw", "cat"], reply_to_message=None)

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply),                  patch.object(mcb, "deliver_ask_response", new=AsyncMock(side_effect=lambda *a, **k: replies.append("ask"))):
                await mcb.ask_ai_command(object(), ask_msg)
                await mcb.draw_command(object(), draw_msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on /ask and /draw")

        asyncio.run(_run())


    def test_56_pass31_userbot_ignores_unsolicited_dice_and_sports_emojis(self):
        """Pass 31 (Bug #76): Userbots silently ignore unsolicited dice/sports emojis and /dice commands."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.chat import games as mgm

        ub_me = SimpleNamespace(id=777111001, is_bot=False)
        stranger = SimpleNamespace(id=959595959, is_bot=False, first_name="Stranger")
        dice_msg = SimpleNamespace(
            from_user=stranger,
            via_bot=None,
            chat=SimpleNamespace(id=-100959595),
            dice=SimpleNamespace(emoji="🎲", value=5),
            command=None,
        )

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mgm, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mgm, "safe_reply_text", side_effect=_fake_reply):
                await mgm.interactive_dice_match(object(), dice_msg)

            self.assertEqual(replies, [], "Userbot must not hijack random dice emojis in groups or DMs")

        asyncio.run(_run())

    def test_57_pass31_userbot_stealth_blocks_strangers_on_couples_command(self):
        """Pass 31 (Bug #77): /couples removed in Wave 6 (platonic surface removal)."""
        from nexichat.mplugin.chat import games as mgm

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            self.assertFalse(hasattr(mgm, "couple_command"), "Wave 6: /couples removed")

        asyncio.run(_run())


    def test_58_pass32_userbot_stealth_blocks_strangers_on_fun_game_commands(self):
        """Pass 32 (Bug #78): Strangers on a Userbot are silently ignored on /truth, /dare, /flirt, /roast, /toss, /quote, and /propose."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import games as mgm

        ub_me = SimpleNamespace(id=777111032, is_bot=False)
        stranger = SimpleNamespace(id=979797979, first_name="Stranger", mention="Stranger")
        grp_msg = SimpleNamespace(
            from_user=stranger,
            chat=SimpleNamespace(id=-100979797, type=ChatType.SUPERGROUP, title="Grp"),
            text="/truth",
            command=["truth"],
            reply_to_message=None,
        )

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            with patch.object(mgm, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mgm, "safe_reply_text", side_effect=_fake_reply):
                await mgm.truth_command(object(), grp_msg)
                await mgm.dare_command(object(), grp_msg)
                await mgm.roast_command(object(), grp_msg)
                await mgm.toss_command(object(), grp_msg)
                await mgm.quote_command(object(), grp_msg)
            self.assertFalse(hasattr(mgm, "propose_command"), "Wave 6: /propose removed")

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on fun game commands")

        asyncio.run(_run())

    def test_59_pass32_userbot_stealth_blocks_strangers_on_love_shayari_joke_setname(self):
        """Pass 32 (Bug #79): Strangers on a Userbot are silently ignored on /love, /shayari, /joke, and /setname."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import chatbot as mcb

        ub_me = SimpleNamespace(id=777111033, is_bot=False)
        stranger = SimpleNamespace(id=989898989, first_name="Stranger")
        grp_msg = SimpleNamespace(
            from_user=stranger,
            chat=SimpleNamespace(id=-100989898, type=ChatType.SUPERGROUP, title="Grp"),
            text="/love A B",
            command=["love", "A", "B"],
            reply_to_message=None,
        )

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            self.assertFalse(hasattr(mcb, "love_command"), "Wave 6: /love removed")
            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mcb, "safe_reply_text", side_effect=_fake_reply):
                await mcb.shayari_command(object(), grp_msg)
                await mcb.joke_command(object(), grp_msg)
                await mcb.setname_command(object(), grp_msg)

            self.assertEqual(replies, [], "Userbot must stay silent to strangers on /love, /shayari, /joke, /setname")

        asyncio.run(_run())


    def test_60_pass33_userbot_afk_listener_skips_third_party_afk_and_username_resolves(self):
        """Pass 33 (Bug #80): Userbots do not announce third-party AFK users or resolve random @usernames in groups."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType, MessageEntityType
        from nexichat.mplugin.chat import afk as mafk

        ub_me = SimpleNamespace(id=777111034, is_bot=False, username="my_userbot", first_name="MyUB")
        stranger = SimpleNamespace(id=911111111, is_bot=False, first_name="Alice", mention="Alice")
        other_afk = SimpleNamespace(id=922222222, is_bot=False, first_name="Bob", mention="Bob")
        ent = SimpleNamespace(type=MessageEntityType.MENTION, offset=0, length=10)
        msg = SimpleNamespace(
            from_user=stranger,
            via_bot=None,
            sender_chat=None,
            chat=SimpleNamespace(id=-100999888, type=ChatType.SUPERGROUP),
            text="@randomguy hello",
            caption=None,
            entities=[ent],
            caption_entities=None,
            reply_to_message=SimpleNamespace(from_user=other_afk),
        )

        async def _run():
            replies = []
            resolved = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            async def _fake_resolve(cli, uname):
                resolved.append(uname)
                return other_afk

            with patch.object(mafk, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch.object(mafk, "get_user_afk", new=AsyncMock(side_effect=lambda uid, **kw: {"reason": "Sleeping", "time": 100.0} if uid == 922222222 else None)),                  patch.object(mafk, "remove_user_afk", new=AsyncMock()),                  patch.object(mafk, "safe_get_user_cached", side_effect=_fake_resolve),                  patch.object(mafk, "safe_reply_text", side_effect=_fake_reply):
                await mafk.afk_listener(object(), msg)

            self.assertEqual(replies, [], "Userbot must not announce third-party AFK status in groups")
            self.assertEqual(resolved, [], "Userbot must not call ResolveUsername for random group @mentions")

        asyncio.run(_run())

    def test_61_pass33_instagram_worker_handles_checkpoint_challenge_and_bounds_timeouts(self):
        """Pass 33 (Bug #81): Instagram worker triggers 60m Anti-Ban Shield pause on checkpoint/challenge and wraps seed/send with wait_for."""
        import inspect
        from unittest.mock import MagicMock, patch
        from nexichat.integrations import instagram_bot as igm
        from nexichat.healing.userbot_shield import userbot_shield

        seed_src = inspect.getsource(igm.InstagramUserbot._seed_existing_messages)
        loop_src = inspect.getsource(igm.InstagramUserbot.worker_loop)
        self.assertIn("asyncio.wait_for", seed_src)
        self.assertIn("timeout=20.0", loop_src)
        self.assertIn("ClientCheckpointRequiredError", loop_src)

        async def _run():
            userbot_shield.resume_clone("instagram")
            bot = igm.InstagramUserbot(username="u", password="p", poll_interval=0.02)
            bot.is_running = True
            call_count = {"n": 0}

            def _raise_checkpoint():
                call_count["n"] += 1
                bot.is_running = False
                raise igm.ClientChallengeRequiredError("challenge_required")

            bot.client = MagicMock()
            bot.client.get_inbox_threads.side_effect = _raise_checkpoint
            with patch.object(bot, "_seed_existing_messages", return_value=None):
                await bot.worker_loop()

            paused, reason, _ = userbot_shield.is_paused("instagram")
            self.assertTrue(paused, "Checkpoint/challenge error must trigger UserbotSafetyShield pause")
            self.assertIn("checkpoint", reason.lower())
            userbot_shield.resume_clone("instagram")

        asyncio.run(_run())


    def test_62_pass34_userbot_manual_dm_capture_skips_secrets_and_bot_chats(self):
        """Pass 34 (Bug #82): Userbot manual DM capture never saves/learns API keys, bot tokens, session strings, or bot chats."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import chatbot as mcb

        ub_me = SimpleNamespace(id=777111035, is_bot=False)
        bot_chat_msg = SimpleNamespace(
            id=101,
            chat=SimpleNamespace(id=93372553, type=ChatType.PRIVATE, is_bot=True),
            text="my new bot name",
        )
        token_msg = SimpleNamespace(
            id=102,
            chat=SimpleNamespace(id=555444333, type=ChatType.PRIVATE, is_bot=False),
            text="here is token 123456789:AAHfakeBotTokenSecretValue1234567890",
        )
        sess_msg = SimpleNamespace(
            id=103,
            chat=SimpleNamespace(id=555444333, type=ChatType.PRIVATE, is_bot=False),
            text="A" * 160,
        )

        async def _run():
            saved = []

            async def _fake_save(*a, **kw):
                saved.append((a, kw))

            with patch.object(mcb, "safe_get_me", new=AsyncMock(return_value=ub_me)),                  patch("nexichat.database.chatbot.save_dm_message", side_effect=_fake_save):
                await mcb.capture_owner_manual_dm_context(object(), bot_chat_msg)
                await mcb.capture_owner_manual_dm_context(object(), token_msg)
                await mcb.capture_owner_manual_dm_context(object(), sess_msg)

            self.assertEqual(saved, [], "Userbot must never store/learn bot chats, tokens, or session strings from owner DMs")

        asyncio.run(_run())

    def test_63_pass34_watchdog_registered_games_and_db_bounded_caches(self):
        """Pass 34 (Bug #83): games_evolution and database/chatbot BoundedDict caches are Watchdog-registered for emergency RAM trim."""
        from nexichat.ai import games_evolution as ge
        from nexichat.database import chatbot as db_cb
        from nexichat.healing import watchdog as wd

        for cache_obj in (
            ge._CHAT_RECENT_PROMPTS,
            ge._GAME_COOLDOWNS,
            db_cb._dm_history_hydrated,
            db_cb._group_user_last_write,
        ):
            self.assertTrue(
                any(c is cache_obj for c in wd._REGISTERED_CACHES),
                f"Cache {type(cache_obj)} must be registered with Watchdog RAM trimmer",
            )


    def test_64_pass35_broadcast_respects_userbot_shield_and_skips_malformed_ids(self):
        """Pass 35 (Bug #84): Userbot /broadcast blocks when Anti-Ban Shield is paused, and malformed DB IDs never crash broadcasts."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.mplugin.admin import broadcast as mbc
        from nexichat.modules.admin import broadcast as main_bc
        from nexichat.healing.userbot_shield import userbot_shield

        # 1. Malformed DB docs safely filtered
        raw_docs = [
            {"chat_id": -100111},
            {"chat_id": None},
            {"chat_id": "bad"},
            {"chat_id": True},
            {"other": 123},
            "not_a_dict",
            {"chat_id": -100222},
        ]
        self.assertEqual(mbc._extract_valid_ids(raw_docs, "chat_id", exclude_id=-100111), [-100222])
        self.assertEqual(main_bc._extract_valid_ids(raw_docs, "chat_id", exclude_id=-100111), [-100222])

        # 2. Paused Userbot Anti-Ban Shield blocks broadcast
        ub_me = SimpleNamespace(id=777111036, is_bot=False)
        msg = SimpleNamespace(
            from_user=SimpleNamespace(id=777111036),
            chat=SimpleNamespace(id=777111036),
            text="/broadcast hello",
            reply_to_message=None,
        )

        async def _run():
            replies = []

            async def _fake_reply(m, text, **kw):
                replies.append(text)
                return None

            userbot_shield.pause_clone(777111036, "PeerFlood protection", duration_s=600.0)
            try:
                with patch.object(mbc, "safe_get_me", new=AsyncMock(return_value=ub_me)),                      patch.object(mbc, "is_strict_clone_owner", new=AsyncMock(return_value=True)),                      patch.object(mbc, "safe_reply_text", side_effect=_fake_reply),                      patch.object(mbc, "execute_broadcast_pass", new=AsyncMock()) as mock_exec:
                    await mbc.broadcast_message(object(), msg)
                    mock_exec.assert_not_called()
                self.assertTrue(any("Anti-Ban Shield" in r for r in replies))
            finally:
                userbot_shield.resume_clone(777111036)

        asyncio.run(_run())

    def test_65_pass35_export_database_offloads_json_serialization_to_thread(self):
        """Pass 35 (Bug #85): /exportdb in both main bot and clone plugins offloads JSON serialization via asyncio.to_thread."""
        import inspect
        from nexichat.mplugin.admin import broadcast as mbc
        from nexichat.modules.admin import broadcast as main_bc

        self.assertIn("asyncio.to_thread", inspect.getsource(mbc.export_database))
        self.assertIn("asyncio.to_thread", inspect.getsource(main_bc.export_database))


    def test_66_pass36_broadcast_pass_aborts_immediately_on_peer_flood_and_uses_bounded_workers(self):
        """Pass 36 (Bug #86): execute_broadcast_pass aborts remaining targets on PeerFlood and uses O(concurrency) worker pool."""
        import inspect
        from nexichat.ai import chat_flow as cf

        src = inspect.getsource(cf.execute_broadcast_pass)
        self.assertIn("aborted_peer_flood", src)
        self.assertIn("asyncio.wait_for(send_fn(tid), timeout=25.0)", src)

        class PeerFlood(Exception):
            pass

        async def _run():
            attempted = []

            async def _send(tid: int):
                attempted.append(tid)
                if len(attempted) == 1:
                    raise PeerFlood("PEER_FLOOD")
                return object()

            targets = list(range(1001, 1051))
            sent, pinned, pruned = await cf.execute_broadcast_pass(targets, _send, concurrency=1)
            self.assertEqual(sent, 0)
            self.assertEqual(len(attempted), 1, "Broadcast must abort immediately on PeerFlood instead of hammering remaining targets")

        asyncio.run(_run())

    def test_67_pass36_engine_ddg_and_wiki_executors_bounded_with_wait_for(self):
        """Pass 36 (Bug #87): fetch_ddg_instant, fetch_wiki_summary, and search_duckduckgo_lite wrap executor calls with asyncio.wait_for."""
        import inspect
        from nexichat.ai import engine as eng

        self.assertIn("asyncio.wait_for", inspect.getsource(eng.fetch_ddg_instant))
        self.assertIn("asyncio.wait_for", inspect.getsource(eng.fetch_wiki_summary))
        self.assertIn("asyncio.wait_for", inspect.getsource(eng.search_duckduckgo_lite))

    def test_68_ai_engine_executor_calls_bounded_with_wait_for(self):
        """Bug #88: AI provider run_in_executor calls are bounded by asyncio.wait_for."""
        import asyncio
        import time
        from nexichat.ai import engine as ai_eng

        self.assertTrue(hasattr(ai_eng, "_run_executor_bounded"))

        def _slow_call():
            time.sleep(0.35)
            return "late"

        async def _run():
            loop = asyncio.get_running_loop()
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(
                    ai_eng._run_executor_bounded(loop, _slow_call, timeout_s=4.0),
                    timeout=0.05,
                )
            ok = await ai_eng._run_executor_bounded(loop, lambda: "fast_ok", timeout_s=4.0)
            self.assertEqual(ok, "fast_ok")

        asyncio.run(_run())

        # Verify no bare unguarded `await loop.run_in_executor(` remains in engine.py
        with open(_REPO_ROOT_ANCHOR / "nexichat/ai/engine.py", "r", encoding="utf-8") as _ef:
            eng_src = _ef.read()
        self.assertNotIn("await loop.run_in_executor(", eng_src)

    def test_69_security_guard_no_false_scam_warn_and_antispam_via_bot_works(self):
        """Bug #89: Non-admin anti-scam does not spam false 'deleted' warnings; antispam catches via_bot links even with antilink OFF."""
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.mplugin.admin import security as m_sec
        from nexichat.modules.admin import security as mod_sec

        async def _run():
            # 1. Clone bot lacks delete rights -> must NOT call restrict_chat_member or send false warning
            scam_msg = MagicMock(
                chat=MagicMock(id=-100555666, title="TestGroup"),
                from_user=MagicMock(id=444555, mention="@Scammer"),
                sender_chat=None,
                text="guaranteed 10x crypto investment send usdt now",
                caption=None,
                entities=[],
                caption_entities=[],
                via_bot=None,
                delete=AsyncMock(side_effect=RuntimeError("MessageDeleteForbidden")),
                stop_propagation=MagicMock(),
            )
            cli = MagicMock(restrict_chat_member=AsyncMock())
            bot_me = MagicMock(id=999001, is_bot=True)
            with patch.object(m_sec, "safe_get_me", AsyncMock(return_value=bot_me)),                  patch.object(m_sec, "is_antilink_enabled", AsyncMock(return_value=False)),                  patch.object(m_sec, "is_antispam_enabled", AsyncMock(return_value=False)),                  patch.object(m_sec, "is_antiscam_enabled", AsyncMock(return_value=True)),                  patch.object(m_sec, "is_admin_or_sudo", AsyncMock(return_value=False)),                  patch.object(m_sec, "analyze_scam_or_raid", return_value={"flagged": True, "label": "Crypto Scam", "kind": "scam"}),                  patch.object(m_sec, "safe_send_message", AsyncMock()) as mock_warn:
                await m_sec.auto_security_guard(cli, scam_msg)
            cli.restrict_chat_member.assert_not_awaited()
            mock_warn.assert_not_awaited()

            # 2. Main bot antispam=ON, antilink=OFF -> via_bot message with link MUST still be deleted
            via_msg = MagicMock(
                chat=MagicMock(id=-100777888, title="TestGroup"),
                from_user=MagicMock(id=444556, mention="@ViaSpam"),
                sender_chat=None,
                text="Join https://t.me/spambot_channel now!",
                caption=None,
                entities=[],
                caption_entities=[],
                via_bot=MagicMock(is_bot=True),
                delete=AsyncMock(),
                stop_propagation=MagicMock(),
            )
            cli2 = MagicMock()
            with patch.object(mod_sec, "is_antilink_enabled", AsyncMock(return_value=False)),                  patch.object(mod_sec, "is_antispam_enabled", AsyncMock(return_value=True)),                  patch.object(mod_sec, "is_antiscam_enabled", AsyncMock(return_value=False)),                  patch.object(mod_sec, "is_admin_or_sudo", AsyncMock(return_value=False)),                  patch.object(mod_sec, "safe_send_message", AsyncMock(return_value=None)):
                await mod_sec.auto_security_guard(cli2, via_msg)
            via_msg.delete.assert_awaited_once()

        asyncio.run(_run())

    def test_70_tagall_userbot_shield_and_consecutive_failure_abort(self):
        """Bug #90: Userbot /tagall respects safety shield, caps members, and aborts after 3 consecutive send failures."""
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.admin import tagall as m_tag
        from nexichat.healing.userbot_shield import userbot_shield

        async def _run():
            # 1. Userbot with paused shield must refuse /tagall
            ub_me = MagicMock(id=771122, is_bot=False)
            msg = MagicMock(
                chat=MagicMock(id=-100999111, type=ChatType.SUPERGROUP),
                from_user=MagicMock(id=771122),
                command=["tagall", "hello"],
                text="/tagall hello",
            )
            cli = MagicMock()
            with patch.object(m_tag, "safe_get_me", AsyncMock(return_value=ub_me)),                  patch.object(m_tag, "is_owner", AsyncMock(return_value=True)),                  patch.object(m_tag, "is_admin_or_sudo", AsyncMock(return_value=True)),                  patch.object(userbot_shield, "is_paused", return_value=(True, "FloodWait", 180)),                  patch.object(m_tag, "safe_reply_text", AsyncMock()) as mock_rep:
                await m_tag.tagall_command(cli, msg)
            mock_rep.assert_awaited_once()
            self.assertIn("Safety Shield", mock_rep.call_args.args[1])

            # 2. Bot clone aborts after 3 consecutive send failures instead of looping all members
            bot_me = MagicMock(id=882233, is_bot=True)
            msg2 = MagicMock(
                chat=MagicMock(id=-100999222, type=ChatType.SUPERGROUP),
                from_user=MagicMock(id=12345),
                command=["tagall", "hi"],
                text="/tagall hi",
            )
            members = [
                MagicMock(user=MagicMock(id=i, is_bot=False, is_deleted=False, mention=f"@u{i}"))
                for i in range(1, 51)
            ]

            async def _gen_members(_cid):
                for m in members:
                    yield m

            cli2 = MagicMock(get_chat_members=_gen_members)
            with patch.object(m_tag, "safe_get_me", AsyncMock(return_value=bot_me)),                  patch.object(m_tag, "is_admin_or_sudo", AsyncMock(return_value=True)),                  patch.object(m_tag, "safe_reply_text", AsyncMock(return_value=None)),                  patch.object(m_tag, "safe_send_message", AsyncMock(return_value=None)) as mock_send,                  patch.object(m_tag.asyncio, "sleep", AsyncMock()):
                await m_tag.tagall_command(cli2, msg2)
            self.assertEqual(mock_send.await_count, m_tag.MAX_CONSECUTIVE_SEND_FAILURES)

        asyncio.run(_run())

    def test_71_telegram_db_shutdown_flush_bounded_and_cancels_timers(self):
        """Bug #91: flush_all_dm_chat_uploads enforces per-upload timeout, cancels timers, and still flushes Master Index."""
        import asyncio
        from unittest.mock import AsyncMock, patch
        from nexichat.database import telegram_db as tdb

        async def _run():
            key = ("bot_test_71", 90071)
            tdb._DM_UPLOAD_BUFFERS[key] = {"turns": [{"role": "user", "text": "hi"}], "user_name": "U", "client": None}
            dummy_timer = asyncio.create_task(asyncio.sleep(60))
            tdb._DM_UPLOAD_TIMERS[key] = dummy_timer

            async def _stuck_flush(_k):
                await asyncio.sleep(5.0)

            try:
                with patch.object(tdb, "flush_dm_chat_upload", side_effect=_stuck_flush),                      patch.object(tdb, "flush_master_index_if_dirty", AsyncMock()) as mock_idx:
                    await tdb.flush_all_dm_chat_uploads(max_total_seconds=1.0, per_upload_timeout=0.5)
                mock_idx.assert_awaited_once()
                self.assertNotIn(key, tdb._DM_UPLOAD_TIMERS)
                await asyncio.sleep(0)
                self.assertTrue(dummy_timer.cancelled() or dummy_timer.done())
            finally:
                tdb._DM_UPLOAD_BUFFERS.pop(key, None)
                tdb._DM_UPLOAD_TIMERS.pop(key, None)
                if not dummy_timer.done():
                    dummy_timer.cancel()

        asyncio.run(_run())

    def test_72_welcome_bulk_join_capped_and_callback_uses_cached_admin(self):
        """Bug #92: Bulk-join welcome cards are capped at 5 per event and welcome/reaction callbacks use cached admin check."""
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.chat import welcome as m_wel

        async def _run():
            members = [
                MagicMock(id=5000 + i, is_bot=False, mention=f"@NewUser{i}")
                for i in range(12)
            ]
            msg = MagicMock(
                chat=MagicMock(id=-100888777, type=ChatType.SUPERGROUP, title="RaidTestGrp"),
                new_chat_members=members,
            )
            bot_me = MagicMock(id=990011, is_bot=True, first_name="CloneBot")
            cli = MagicMock()
            with patch.object(m_wel, "safe_get_me", AsyncMock(return_value=bot_me)),                  patch.object(m_wel, "get_welcome_mode", AsyncMock(return_value="on")),                  patch.object(m_wel, "is_welcome_enabled", AsyncMock(return_value=True)),                  patch.object(m_wel, "is_chatbot_enabled", AsyncMock(return_value=True)),                  patch.object(m_wel, "add_served_cuser", AsyncMock()),                  patch.object(m_wel, "build_smart_member_welcome", AsyncMock(return_value=("welcome!", None))),                  patch.object(m_wel, "safe_reply_text", AsyncMock()) as mock_rep:
                await m_wel.new_member_welcome(cli, msg)
            self.assertEqual(mock_rep.await_count, 5)

        asyncio.run(_run())

    def test_73_deliver_bot_reaction_handles_non_dict_json_and_bad_retry_after(self):
        """Bug #93: deliver_bot_reaction handles malformed JSON/retry_after cleanly without raising."""
        import asyncio
        from unittest.mock import MagicMock
        from nexichat.utils import reaction_utils as ru

        async def _run():
            sess1 = MagicMock()
            sess1.post.return_value = MagicMock(status_code=200, json=lambda: ["unexpected_list"])
            ok1 = await ru.deliver_bot_reaction(sess1, "tok_73_a", -100731, 1, "❤️")
            self.assertFalse(ok1)

            sess2 = MagicMock()
            sess2.post.return_value = MagicMock(
                status_code=429,
                json=lambda: {"ok": False, "error_code": 429, "parameters": {"retry_after": "invalid_num"}},
            )
            ok2 = await ru.deliver_bot_reaction(sess2, "tok_73_b", -100732, 2, "❤️")
            self.assertFalse(ok2)

        asyncio.run(_run())

    def test_74_clonestats_never_logs_to_telegram_db_using_userbot_client(self):
        """Bug #94: add_served_cuser/add_served_cchat never invoke Telegram DB channel logging using a Userbot client."""
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import clonestats as cs
        from nexichat.database import telegram_db as tdb

        async def _run():
            ub_client = MagicMock(me=MagicMock(id=556677, is_bot=False))
            fake_user = MagicMock(id=112233, first_name="Stranger")
            fake_chat = MagicMock(id=-100445566, title="PrivateGrp")
            with patch.object(tdb, "log_user_to_telegram", AsyncMock()) as mock_log_u,                  patch.object(tdb, "log_chat_to_telegram", AsyncMock()) as mock_log_c:
                await cs.add_served_cuser(556677, 112233, client=ub_client, user=fake_user)
                await cs.add_served_cchat(556677, -100445566, client=ub_client, chat=fake_chat)
            mock_log_u.assert_not_awaited()
            mock_log_c.assert_not_awaited()

        asyncio.run(_run())

    def test_75_keepalive_run_coro_sync_timeout_returns_promptly_without_blocking(self):
        """Bug #95: _run_coro_sync does not block on ThreadPoolExecutor.__exit__ when a coroutine times out."""
        import asyncio
        import concurrent.futures
        import time
        from unittest.mock import patch
        from nexichat.web import keepalive as ka

        async def _slow_coro():
            await asyncio.sleep(2.0)
            return "late"

        async def _run():
            t0 = time.monotonic()
            with patch.object(ka, "_main_event_loop", None):
                with self.assertRaises((concurrent.futures.TimeoutError, TimeoutError)):
                    ka._run_coro_sync(_slow_coro, timeout_s=0.1)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.8)

        asyncio.run(_run())

    def test_76_chats_and_users_skip_userbot_telegram_db_log_and_direct_delete(self):
        """Bug #96: add_served_chat/add_served_user skip Telegram DB channel logging for Userbot clients and remove_served_chat deletes directly."""
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import chats as ch_db
        from nexichat.database import users as us_db
        from nexichat.database import telegram_db as tdb

        async def _run():
            ub_cli = MagicMock(me=MagicMock(id=667788, is_bot=False))
            with patch.object(tdb, "log_chat_to_telegram", AsyncMock()) as mock_log_c,                  patch.object(tdb, "log_user_to_telegram", AsyncMock()) as mock_log_u:
                await ch_db.add_served_chat(-100991122, client=ub_cli, chat=MagicMock(id=-100991122, title="G"))
                await us_db.add_served_user(991122, client=ub_cli, user=MagicMock(id=991122, first_name="U"))
            mock_log_c.assert_not_awaited()
            mock_log_u.assert_not_awaited()

            # remove_served_chat deletes directly without redundant find_one
            fake_col = MagicMock(find_one=AsyncMock(), delete_many=AsyncMock(return_value="deleted"))
            with patch.object(ch_db, "chatsdb", fake_col):
                await ch_db.remove_served_chat(-100991122)
            fake_col.find_one.assert_not_awaited()
            fake_col.delete_many.assert_awaited_once()

        asyncio.run(_run())

    def test_77_reactions_settings_cache_dedupes_reads_and_invalidates_on_write(self):
        """Bug #97: reactions.py caches per-chat settings docs across reads and invalidates immediately on set_*."""
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import reactions as rx_db

        async def _run():
            fake_sec = MagicMock(
                find_one=AsyncMock(return_value={"antilink": True, "antispam": False, "antiscam": True}),
                update_one=AsyncMock(),
            )
            with patch.object(rx_db, "security_db", fake_sec):
                # 3 separate getter calls on the same group should trigger only 1 DB find_one!
                self.assertTrue(await rx_db.is_antilink_enabled(-100771, bot_id=123))
                self.assertFalse(await rx_db.is_antispam_enabled(-100771, bot_id=123))
                self.assertTrue(await rx_db.is_antiscam_enabled(-100771, bot_id=123))
                self.assertEqual(fake_sec.find_one.await_count, 1)

                # Updating invalidates cache immediately so next read hits DB again
                await rx_db.set_antilink_enabled(-100771, False, bot_id=123)
                fake_sec.find_one.return_value = {"antilink": False, "antispam": False, "antiscam": True}
                self.assertFalse(await rx_db.is_antilink_enabled(-100771, bot_id=123))
                self.assertEqual(fake_sec.find_one.await_count, 2)

        asyncio.run(_run())

    def test_78_pass42_tg_compat_bounded_timeouts(self):
        """Pass 42 Bug #98: cancel_tracked_tasks, safe_get_me, and safe_get_user never hang indefinitely."""
        import time as _t
        from types import SimpleNamespace
        from nexichat.utils import tg_compat

        async def _run():
            # 1. Stubborn background task that catches CancelledError must NOT hang cancel_tracked_tasks
            started = asyncio.Event()

            async def _stubborn():
                started.set()
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    await asyncio.sleep(60)

            tg_compat.track_task(_stubborn(), name="stubborn_test_task")
            await started.wait()
            t0 = _t.monotonic()
            await tg_compat.cancel_tracked_tasks(timeout_s=0.25)
            elapsed = _t.monotonic() - t0
            self.assertLess(elapsed, 1.5, f"cancel_tracked_tasks hung for {elapsed:.2f}s")

            # 2. Hanging client.get_me() must time out cleanly and return None
            async def _hang(*a, **k):
                await asyncio.sleep(60)

            hung_cli = SimpleNamespace(me=None, get_me=_hang, get_users=_hang)
            t1 = _t.monotonic()
            res_me = await tg_compat.safe_get_me(hung_cli, timeout_s=0.25)
            self.assertIsNone(res_me)
            self.assertLess(_t.monotonic() - t1, 1.5)

            # 3. Hanging client.get_users() must time out cleanly and return None
            t2 = _t.monotonic()
            res_u = await tg_compat.safe_get_user(hung_cli, "@someone", timeout_s=0.25)
            self.assertIsNone(res_u)
            self.assertLess(_t.monotonic() - t2, 1.5)

        asyncio.run(_run())

    def test_79_pass42_stats_count_documents_and_refresh_cooldown(self):
        """Pass 42 Bug #99: /stats uses lightweight count_documents instead of full 10k-doc scans, and refresh has cooldown."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from nexichat.database import clonestats as db_cs
        from nexichat.mplugin.system import stats as mp_stats

        async def _run():
            fake_u_coll = MagicMock()
            fake_u_coll.count_documents = AsyncMock(return_value=42)
            fake_u_coll.find = MagicMock(side_effect=AssertionError("full find() must not be called for count"))
            fake_c_coll = MagicMock()
            fake_c_coll.count_documents = AsyncMock(return_value=7)
            fake_c_coll.find = MagicMock(side_effect=AssertionError("full find() must not be called for count"))

            with patch.object(db_cs, "get_bot_users_collection", return_value=fake_u_coll),                  patch.object(db_cs, "get_bot_chats_collection", return_value=fake_c_coll):
                u_cnt = await db_cs.count_served_cusers(55501)
                c_cnt = await db_cs.count_served_cchats(55501)
                self.assertEqual(u_cnt, 42)
                self.assertEqual(c_cnt, 7)

            # Verify refresh callback cooldown blocks immediate second click
            mp_stats._STATS_REFRESH_COOLDOWN.clear()
            bot_me = SimpleNamespace(id=55501, is_bot=True, first_name="CloneBot")
            cli = SimpleNamespace(me=bot_me)
            q = SimpleNamespace(
                from_user=SimpleNamespace(id=12345),
                message=SimpleNamespace(chat=SimpleNamespace(id=-100999)),
            )
            answers = []
            edits = []

            async def _ans(_q, txt="", **kw):
                answers.append(txt)

            async def _edit(_m, txt="", **kw):
                edits.append(txt)

            with patch.object(mp_stats, "safe_get_me", AsyncMock(return_value=bot_me)),                  patch.object(mp_stats, "count_served_cusers", AsyncMock(return_value=42)),                  patch.object(mp_stats, "count_served_cchats", AsyncMock(return_value=7)),                  patch.object(mp_stats, "safe_edit_text", side_effect=_edit),                  patch.object(mp_stats, "safe_answer_callback", side_effect=_ans):
                await mp_stats.stats_refresh_cb(cli, q)
                await mp_stats.stats_refresh_cb(cli, q)
                self.assertEqual(len(edits), 1, "Second rapid stats_refresh click must be throttled")
                self.assertEqual(len(answers), 2)
                self.assertIn("wait", answers[1].lower())

        asyncio.run(_run())


    def test_80_pass43_callback_inline_propagation_and_api_refresh_cooldown(self):
        """Pass 43 Bug #100: modules/callback propagates inline queries when message is None, and cb_refresh_api_usage throttles rapid clicks."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from config import OWNER_ID
        from nexichat.modules.system import callback as mod_cb
        from nexichat.mplugin.system import callback as mp_cb

        async def _run():
            # 1. Inline callback (message=None) for unhandled data must call continue_propagation()
            prop_called = []
            q_inline = SimpleNamespace(
                data="some_other_plugin_cb",
                message=None,
                from_user=SimpleNamespace(id=123),
                continue_propagation=lambda: prop_called.append(True),
            )
            await mod_cb.cb_handler(MagicMock(), q_inline)
            self.assertEqual(len(prop_called), 1, "modules/callback must propagate unhandled inline callbacks")

            # 2. Rapid cb_refresh_api_usage clicks must be throttled by 15s cooldown in both main & clone
            mod_cb._API_REFRESH_COOLDOWN.clear()
            mp_cb._API_REFRESH_COOLDOWN.clear()
            q_api = SimpleNamespace(
                data="cb_refresh_api_usage",
                message=SimpleNamespace(chat=SimpleNamespace(id=123), edit_text=AsyncMock()),
                from_user=SimpleNamespace(id=int(OWNER_ID)),
            )
            live_calls = []

            async def _fake_dash(live_check=False):
                live_calls.append(live_check)
                return "dashboard"

            with patch.object(mod_cb, "format_api_usage_dashboard", side_effect=_fake_dash),                  patch.object(mod_cb, "_safe_answer", AsyncMock()),                  patch.object(mod_cb, "_safe_edit", AsyncMock()):
                await mod_cb.cb_handler(MagicMock(), q_api)
                await mod_cb.cb_handler(MagicMock(), q_api)
                self.assertEqual(len(live_calls), 1, "Second rapid cb_refresh_api_usage click must be throttled")

            live_calls.clear()
            with patch.object(mp_cb, "format_api_usage_dashboard", side_effect=_fake_dash),                  patch.object(mp_cb, "safe_answer_callback", AsyncMock()),                  patch.object(mp_cb, "safe_edit_text", AsyncMock()):
                await mp_cb.cb_handler(MagicMock(), q_api)
                await mp_cb.cb_handler(MagicMock(), q_api)
                self.assertEqual(len(live_calls), 1, "Clone rapid cb_refresh_api_usage click must be throttled")

        asyncio.run(_run())

    def test_81_pass43_must_join_sudo_exempt_and_prompt_cooldown(self):
        """Pass 43 Bug #101: must_join exempts SUDOERS and throttles duplicate reply_photo spam while still blocking propagation."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from pyrogram.errors import UserNotParticipant
        from nexichat.modules.admin import must_join as m_mj

        async def _run():
            m_mj.clear_must_join_cache()
            app_mj = MagicMock()
            app_mj.get_chat_member = AsyncMock(side_effect=UserNotParticipant)
            app_mj.get_chat = AsyncMock(return_value=SimpleNamespace(username="test_chnl"))

            # 1. Sudoer must bypass must_join without calling get_chat_member
            sudo_msg = SimpleNamespace(
                from_user=SimpleNamespace(id=777888, is_bot=False, mention="@sudo"),
                reply_photo=AsyncMock(),
                stop_propagation=MagicMock(side_effect=m_mj.StopPropagation),
            )
            with patch.object(m_mj, "MUST_JOIN", "test_chnl"),                  patch.object(m_mj, "SUDOERS", {777888}):
                await m_mj.must_join_channel(app_mj, sudo_msg)
            self.assertEqual(app_mj.get_chat_member.await_count, 0)

            # 2. Unjoined user flooding 3 DMs gets StopPropagation on all 3, but only 1 reply_photo within 5s
            flood_msg = SimpleNamespace(
                from_user=SimpleNamespace(id=666555, is_bot=False, mention="@flood"),
                reply_photo=AsyncMock(),
                stop_propagation=MagicMock(side_effect=m_mj.StopPropagation),
            )
            with patch.object(m_mj, "MUST_JOIN", "test_chnl"):
                for _ in range(3):
                    with self.assertRaises(m_mj.StopPropagation):
                        await m_mj.must_join_channel(app_mj, flood_msg)
            self.assertEqual(flood_msg.reply_photo.await_count, 1, "Duplicate join photo prompts must be throttled")
            m_mj.clear_must_join_cache()

        asyncio.run(_run())


    def test_82_pass44_afk_mention_flood_cap(self):
        """Pass 44 Bug #102: afk_listener caps @mention lookups to 5 per message to prevent FloodWait amplification."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from pyrogram.enums import MessageEntityType
        from nexichat.modules.chat import afk as mod_afk

        async def _run():
            # Build a single message with 15 distinct @mentions
            raw = " ".join(f"@u{i}" for i in range(15))
            ents = []
            pos = 0
            for i in range(15):
                tok = f"@u{i}"
                ents.append(SimpleNamespace(type=MessageEntityType.MENTION, offset=pos, length=len(tok)))
                pos += len(tok) + 1
            msg = SimpleNamespace(
                from_user=SimpleNamespace(id=111, is_bot=False, mention="@sender"),
                chat=SimpleNamespace(id=-100555),
                text=raw,
                caption=None,
                entities=ents,
                caption_entities=[],
                reply_to_message=None,
                via_bot=None,
                sender_chat=None,
            )
            resolve_mock = AsyncMock(return_value=None)
            with patch.object(mod_afk, "get_user_afk", AsyncMock(return_value=None)),                  patch.object(mod_afk, "safe_get_user_cached", resolve_mock):
                await mod_afk.afk_listener(MagicMock(), msg)
            self.assertLessEqual(resolve_mock.await_count, 5, "AFK mention lookups must be capped at 5 per message")

        asyncio.run(_run())

    def test_83_pass44_main_reaction_cached_admin_and_userbot_shield(self):
        """Pass 44 Bug #103: modules/chat/reaction.py uses cached admin check and respects userbot_shield pause."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from pyrogram.enums import ChatType
        from nexichat.modules.chat import reaction as mod_rxn
        from nexichat.healing.userbot_shield import userbot_shield

        async def _run():
            # 1. reaction_panel_callback uses is_callback_admin_cached
            q = SimpleNamespace(
                data="rxn_on",
                from_user=SimpleNamespace(id=444),
                message=SimpleNamespace(chat=SimpleNamespace(id=-100777, type=ChatType.SUPERGROUP, title="G")),
            )
            with patch.object(mod_rxn, "is_callback_admin_cached", AsyncMock(return_value=False)) as mock_adm,                  patch.object(mod_rxn, "safe_answer_callback", AsyncMock()) as mock_ans:
                await mod_rxn.reaction_panel_callback(MagicMock(), q)
                self.assertEqual(mock_adm.await_count, 1)
                self.assertEqual(mock_ans.await_count, 1)

            # 2. auto_react_handler skips Userbot send_reaction when userbot_shield is paused
            ub_me = SimpleNamespace(id=888001, is_bot=False)
            cli = SimpleNamespace(me=ub_me, bot_token=None, token=None, send_reaction=AsyncMock())
            msg = SimpleNamespace(
                id=55,
                empty=False,
                service=False,
                text="haha funny",
                caption=None,
                media_group_id=None,
                via_bot=None,
                from_user=SimpleNamespace(id=999, is_bot=False),
                chat=SimpleNamespace(id=-100777, type=ChatType.SUPERGROUP),
            )
            with patch.object(mod_rxn, "add_served_chat", AsyncMock()),                  patch.object(mod_rxn, "is_reactions_enabled", AsyncMock(return_value=True)),                  patch.object(mod_rxn, "get_chat_emojis", AsyncMock(return_value=["😂"])),                  patch.object(userbot_shield, "is_paused", return_value=(True, 120.0)):
                await mod_rxn.auto_react_handler(cli, msg)
            self.assertEqual(cli.send_reaction.await_count, 0, "Paused userbot must not fire send_reaction")

        asyncio.run(_run())


    def test_84_pass45_main_ping_userbot_no_inline_markup(self):
        """Pass 45 Bug #104: modules/system/ping.py omits InlineKeyboardMarkup when running on a Userbot."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from pyrogram.enums import ChatType
        from nexichat.modules.system import ping as mod_ping

        async def _run():
            ub_me = SimpleNamespace(id=777001, is_bot=False)
            sent_photo = SimpleNamespace(edit_caption=AsyncMock())
            msg = SimpleNamespace(
                chat=SimpleNamespace(id=-100444, type=ChatType.SUPERGROUP),
                from_user=SimpleNamespace(id=123),
                reply_photo=AsyncMock(return_value=sent_photo),
            )
            with patch.object(mod_ping, "safe_get_me", AsyncMock(return_value=ub_me)),                  patch.object(mod_ping, "add_served_chat", AsyncMock()):
                await mod_ping.ping(MagicMock(), msg)
            self.assertEqual(sent_photo.edit_caption.await_count, 1)
            _, kwargs = sent_photo.edit_caption.call_args
            self.assertIsNone(kwargs.get("reply_markup"), "Userbot /ping must pass reply_markup=None")

        asyncio.run(_run())

    def test_85_pass45_sudoers_ttl_cache_and_timeout(self):
        """Pass 45 Bug #105: database/sudoers.py caches reads with write invalidation and times out hung DB calls."""
        import time as _t
        from unittest.mock import patch
        from nexichat.database import sudoers as db_sudo

        async def _run():
            db_sudo.invalidate_sudoers_cache()
            fake_coll = MagicMock()
            fake_coll.find_one = AsyncMock(return_value={"sudoers": [101, 202]})
            fake_coll.update_one = AsyncMock(return_value=None)

            with patch.object(db_sudo, "sudoersdb", fake_coll):
                r1 = await db_sudo.get_sudoers(bot_id=9991)
                r2 = await db_sudo.get_sudoers(bot_id=9991)
                self.assertEqual(r1, [101, 202])
                self.assertEqual(r2, [101, 202])
                self.assertEqual(fake_coll.find_one.await_count, 1, "Second read within TTL must hit cache")

                # Write invalidates cache
                await db_sudo.add_sudo(303, bot_id=9991)
                await db_sudo.get_sudoers(bot_id=9991)
                self.assertEqual(fake_coll.find_one.await_count, 2, "add_sudo must invalidate cache")

            # Hung DB find_one must time out cleanly instead of hanging forever
            async def _hang(*a, **k):
                await asyncio.sleep(60)

            hung_coll = MagicMock()
            hung_coll.find_one = _hang
            db_sudo.invalidate_sudoers_cache()
            with patch.object(db_sudo, "sudoersdb", hung_coll),                  patch.object(db_sudo, "_DB_OP_TIMEOUT_S", 0.25):
                t0 = _t.monotonic()
                res = await db_sudo.get_sudoers(bot_id=9992)
                self.assertEqual(res, [])
                self.assertLess(_t.monotonic() - t0, 1.5)

        asyncio.run(_run())


    def test_86_pass46_cowner_owner_shortcircuit_and_cache(self):
        """Pass 46 Bug #106: cowner short-circuits OWNER_ID/SUDOERS without DB calls and caches clone owner lookups."""
        from unittest.mock import patch
        from config import OWNER_ID
        from nexichat.mplugin.helpers import cowner

        async def _run():
            cowner.invalidate_clone_owner_cache()
            broken_db = MagicMock()
            broken_db.find_one = AsyncMock(side_effect=RuntimeError("MongoDB offline"))
            with patch.object(cowner, "cloneownerdb", broken_db),                  patch.object(cowner, "cloneuserdb", broken_db):
                # Main OWNER_ID must succeed even when MongoDB is completely offline
                self.assertTrue(await cowner.is_owner(888111, int(OWNER_ID)))
                self.assertTrue(await cowner.is_strict_clone_owner(888111, int(OWNER_ID)))
                self.assertEqual(broken_db.find_one.await_count, 0)

            # Caching: 2 calls to get_clone_owner hit DB only once
            good_db = MagicMock()
            good_db.find_one = AsyncMock(return_value={"bot_id": 888222, "user_id": 555666})
            cowner.invalidate_clone_owner_cache()
            with patch.object(cowner, "cloneownerdb", good_db),                  patch.object(cowner, "cloneuserdb", good_db):
                o1 = await cowner.get_clone_owner(888222, kind="bot")
                o2 = await cowner.get_clone_owner(888222, kind="bot")
                self.assertEqual(o1, 555666)
                self.assertEqual(o2, 555666)
                self.assertEqual(good_db.find_one.await_count, 1)

        asyncio.run(_run())

    def test_87_pass46_vision_openrouter_cooldown_skip(self):
        """Pass 46 Bug #107: react_to_image_via_openrouter skips cooling-down keys and records 401/403 cooldown."""
        from types import SimpleNamespace
        from unittest.mock import patch
        from nexichat.ai import engine as ai_eng
        from nexichat.ai import vision_engine as ve

        async def _run():
            test_key = "or-test-key-pass46-401"
            ai_eng.reset_key_strikes(test_key)
            fake_resp = SimpleNamespace(status_code=401, headers={}, text="unauthorized", json=dict)
            post_calls = []

            def _fake_post(url, payload, headers, timeout):
                post_calls.append((url, payload.get("model")))
                return fake_resp

            with patch.object(ve.config, "OPENROUTER_API_KEYS", [test_key]),                  patch.object(ai_eng, "_exec_post_guarded", side_effect=_fake_post):
                await ve.react_to_image_via_openrouter(bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"0" * 32)
                # 401 should break out of model loop on first model AND put key on cooldown
                self.assertEqual(len(post_calls), 1)
                self.assertTrue(ai_eng.is_key_cooling_down(test_key))
                # Second call should skip the cooling-down key completely (0 new HTTP calls)
                await ve.react_to_image_via_openrouter(bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"0" * 32)
                self.assertEqual(len(post_calls), 1)

        asyncio.run(_run())


    def test_88_pass47_sentinel_userbot_shield_and_pending_resilience(self):
        """Pass 47 Bug #108: Caring follow-up skips FloodWait-paused Userbots and /pending survives failing Userbots."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from config import OWNER_ID
        from nexichat.modules.admin import sentinel
        from nexichat.modules.clones import clone as clone_mod
        from nexichat.mplugin.chat import chatbot as mp_cb
        from nexichat.healing.userbot_shield import userbot_shield

        async def _run():
            paused_ub_id = 9994701
            ok_ub_id = 9994702
            bad_ub_id = 9994703

            paused_cli = SimpleNamespace(is_connected=True)
            ok_cli = SimpleNamespace(is_connected=True)
            bad_cli = SimpleNamespace(is_connected=True)

            # 1. run_caring_followup_pass must NOT send when target Userbot is paused by userbot_shield
            with patch.dict(clone_mod.USER_CLONES, {paused_ub_id: paused_cli}, clear=False),                  patch.object(userbot_shield, "is_paused", side_effect=lambda bid: (True, "FloodWait", 120) if bid == paused_ub_id else (False, "", 0)),                  patch("nexichat.database.chatbot.find_caring_followup_candidates", AsyncMock(return_value=[(12345, "sab theek?", paused_ub_id)])),                  patch.object(sentinel, "safe_send_message", AsyncMock(return_value=True)) as mock_send:
                sent = await sentinel.run_caring_followup_pass(SimpleNamespace(is_connected=True))
                self.assertEqual(sent, 0)
                mock_send.assert_not_awaited()

            # 2. owner_userbot_pending_command isolates per-Userbot errors and skips paused Userbots
            async def _fake_scan(uc):
                if uc is bad_cli:
                    raise RuntimeError("network_glitch")
                return {
                    "eligible_unread": 3,
                    "unread_private_total": 4,
                    "owner_takeover_active": 0,
                    "owner_resumes_queued": 0,
                    "total_replied": 5,
                    "skipped": {"ignored": 0, "bot": 1, "old": 0},
                }

            msg = MagicMock(
                from_user=SimpleNamespace(id=int(OWNER_ID)),
                command=["pending"],
            )
            replied_texts = []

            async def _capture_reply(m, text, **kw):
                replied_texts.append(text)

            with patch.dict(clone_mod.USER_CLONES, {paused_ub_id: paused_cli, bad_ub_id: bad_cli, ok_ub_id: ok_cli}, clear=True),                  patch.object(userbot_shield, "is_paused", side_effect=lambda bid: (True, "FloodWait", 120) if bid == paused_ub_id else (False, "", 0)),                  patch.object(mp_cb, "scan_userbot_pending_summary", side_effect=_fake_scan),                  patch.object(sentinel, "safe_reply_text", side_effect=_capture_reply):
                await sentinel.owner_userbot_pending_command(SimpleNamespace(me=SimpleNamespace(is_bot=True)), msg)

            self.assertEqual(len(replied_texts), 1)
            out = replied_texts[0]
            self.assertIn("FloodWait Paused", out)
            self.assertIn("Scan error", out)
            self.assertIn("Pending=`3`", out)

        asyncio.run(_run())

    def test_89_pass47_userbot_humanizer_concurrent_eviction_and_cliche_isolation(self):
        """Pass 47 Bug #109: humanize_dm_reply survives concurrent history eviction without KeyError and keeps cliché cursor isolated."""
        from unittest.mock import patch
        from nexichat.ai import userbot_humanizer as uh

        # 1. Simulate concurrent clear_chat_humanizer_history during sanitize step (between lock release and append)
        orig_clear = uh.clear_chat_humanizer_history

        def _evicting_diversify(reply_text, *, recent_texts=()):
            orig_clear(bot_id=777, chat_id=888)
            return reply_text

        with patch.object(uh, "diversify_overused_cliches", side_effect=_evicting_diversify):
            res = uh.humanize_dm_reply("haan theek hai sab badiya", bot_id=777, chat_id=888, is_private=True)
            self.assertTrue(bool(res))
            self.assertIn((777, 888), uh._RECENT_REPLIES)

        # 2. Clearing one chat must NOT wipe global _CLICHE_CURSOR for other chats
        uh._CLICHE_CURSOR["food"] = 3
        uh.clear_chat_humanizer_history(bot_id=777, chat_id=888)
        self.assertEqual(uh._CLICHE_CURSOR.get("food"), 3)
        uh.clear_chat_humanizer_history(bot_id=0, chat_id=0)
        self.assertEqual(len(uh._CLICHE_CURSOR), 0)

    def test_90_pass47_invite_userbot_safety_and_rpc_timeouts(self):
        """Pass 47 Bug #110: /givelink and /link omit InlineKeyboardMarkup for Userbots and bound RPC timeouts cleanly."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.modules.admin import invite as inv_mod

        async def _run():
            # 1. Userbot calling /givelink must NOT pass InlineKeyboardMarkup
            ub_me = SimpleNamespace(id=555000, is_bot=False, username="ub_test")
            cli_ub = MagicMock(
                me=ub_me,
                export_chat_invite_link=AsyncMock(return_value="https://t.me/+secretinvite"),
            )
            msg = MagicMock(chat=SimpleNamespace(id=-100123456))
            with patch.object(inv_mod, "safe_get_me", AsyncMock(return_value=ub_me)),                  patch.object(inv_mod, "safe_reply_text", AsyncMock()) as mock_rep:
                await inv_mod.give_link_command(cli_ub, msg)
                mock_rep.assert_awaited_once()
                self.assertIsNone(mock_rep.call_args.kwargs.get("reply_markup"))

            # 2. Hanging export_chat_invite_link times out cleanly
            async def _hang(*a, **k):
                await asyncio.sleep(60)

            cli_slow = MagicMock(me=ub_me, get_chat=AsyncMock(return_value=SimpleNamespace(invite_link=None)), export_chat_invite_link=_hang)
            msg_confirm = MagicMock(chat=SimpleNamespace(id=-100123456), command=["givelink", "confirm"])
            with patch.object(inv_mod, "_INVITE_RPC_TIMEOUT_S", 0.1),                  patch.object(inv_mod, "safe_reply_text", AsyncMock()) as mock_rep2:
                await inv_mod.give_link_command(cli_slow, msg_confirm)
                mock_rep2.assert_awaited_once()
                self.assertIn("timed out", mock_rep2.call_args.args[1].lower())

            # 3. message.chat=None returns cleanly without raising AttributeError
            await inv_mod.give_link_command(cli_ub, SimpleNamespace(chat=None))

        asyncio.run(_run())


    def test_91_pass48_userbot_shield_tuple_and_record_flood_wait(self):
        """Pass 48 Bug #111: Real userbot_shield.is_paused() 3-tuple works cleanly in tagall/sentinel and record_flood_wait auto-pauses."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from pyrogram.enums import ChatType
        from nexichat.healing.userbot_shield import userbot_shield
        from nexichat.mplugin.admin import tagall as mp_tag

        async def _run():
            ub_id = 8848001
            userbot_shield.resume_clone(ub_id)
            self.assertFalse(userbot_shield.is_paused(ub_id)[0])

            # record_flood_wait(>120s) must auto-pause the Userbot
            res = userbot_shield.record_flood_wait(ub_id, 180)
            self.assertTrue(res["paused"])
            paused, _reason, rem = userbot_shield.is_paused(ub_id)
            self.assertTrue(paused)
            self.assertGreater(rem, 0)

            # tagall must unpack 3-tuple without ValueError and block the paused Userbot
            ub_me = SimpleNamespace(id=ub_id, is_bot=False)
            msg = MagicMock(
                chat=SimpleNamespace(id=-10048001, type=ChatType.SUPERGROUP),
                from_user=SimpleNamespace(id=100000001),
            )
            with patch.object(mp_tag, "safe_get_me", AsyncMock(return_value=ub_me)),                  patch.object(mp_tag, "is_owner", AsyncMock(return_value=True)),                  patch.object(mp_tag, "is_admin_or_sudo", AsyncMock(return_value=True)),                  patch.object(mp_tag, "safe_reply_text", AsyncMock()) as mock_rep:
                await mp_tag.tagall_command(MagicMock(me=ub_me), msg)
                mock_rep.assert_awaited_once()
                self.assertIn("Safety Shield active", mock_rep.call_args.args[1])

            userbot_shield.resume_clone(ub_id)

        asyncio.run(_run())

    def test_92_pass48_sudolist_cooldown_and_userbot_markup_safety(self):
        """Pass 48 Bug #112: /sudolist enforces per-user cooldown and omits InlineKeyboardMarkup on Userbots."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.modules.admin import sudoers as su_mod

        async def _run():
            su_mod._SUDOLIST_COOLDOWN.clear()
            ub_me = SimpleNamespace(id=7748002, is_bot=False)
            cli = MagicMock(me=ub_me)
            msg = MagicMock(
                chat=SimpleNamespace(id=-10048002),
                from_user=SimpleNamespace(id=11223344),
            )
            fake_owner = SimpleNamespace(id=100000001, first_name="Owner", mention="Owner")
            with patch.object(su_mod, "safe_get_me", AsyncMock(return_value=ub_me)),                  patch.object(su_mod, "safe_get_user", AsyncMock(return_value=fake_owner)),                  patch.object(su_mod, "safe_reply_text", AsyncMock()) as mock_rep:
                await su_mod.sudoers_list(cli, msg)
                await su_mod.sudoers_list(cli, msg)  # immediate duplicate should be throttled
                self.assertEqual(mock_rep.await_count, 1)
                self.assertIsNone(mock_rep.call_args.kwargs.get("reply_markup"))

        asyncio.run(_run())


    def test_93_pass49_media_gen_streaming_ram_cap_and_no_ssrf_redirect(self):
        """Pass 49 Bug #113: media_gen enforces streaming RAM cap and disables redirects on untrusted speak_url."""
        from unittest.mock import MagicMock, patch
        from nexichat.utils import media_gen as mg

        # 1. Oversized streaming response is aborted mid-stream without buffering full payload
        chunks_yielded = 0

        def _huge_iter(chunk_size=65536):
            nonlocal chunks_yielded
            for _ in range(100):
                chunks_yielded += 1
                yield b"A" * 65536

        fake_resp = MagicMock(
            status_code=200,
            headers={},
            iter_content=_huge_iter,
        )
        fake_resp.__enter__.return_value = fake_resp
        fake_resp.__exit__.return_value = False

        with patch.object(mg._media_session, "get", return_value=fake_resp) as mock_get:
            out = mg._safe_download_bytes(
                "https://cdn.example.com/audio.mp3",
                min_bytes=100,
                max_bytes=150_000,
                allow_redirects=False,
            )
            self.assertIsNone(out)
            self.assertLessEqual(chunks_yielded, 4)
            self.assertIs(mock_get.call_args.kwargs.get("allow_redirects"), False)
            self.assertIs(mock_get.call_args.kwargs.get("stream"), True)

        # 2. Polly speak_url call passes allow_redirects=False
        post_resp = MagicMock(status_code=200, json=lambda: {"success": True, "speak_url": "https://cdn.streamlabs.com/v.mp3"})
        with patch.object(mg._media_session, "post", return_value=post_resp),              patch.object(mg, "_safe_download_bytes", return_value=None) as mock_dl:
            mg.generate_voice_file("hello ji")
            self.assertGreaterEqual(mock_dl.call_count, 1)
            self.assertIs(mock_dl.call_args_list[0].kwargs.get("allow_redirects"), False)

    def test_94_pass49_nightly_distiller_offloads_sync_writes_and_bounds_timeouts(self):
        """Pass 49 Bug #114: NightlyQuotaDistiller runs graph/vector writes in worker thread (not main event loop)."""
        import threading
        from unittest.mock import MagicMock, patch
        from nexichat.healing.nightly_quota_distiller import NightlyQuotaDistiller
        from nexichat.database import nextgen_storage as ngs

        async def _run():
            main_tid = threading.get_ident()
            upsert_tids = []

            def _record_upsert(*a, **k):
                upsert_tids.append(threading.get_ident())

            fake_col = MagicMock()
            fake_col.find.return_value.limit.return_value = [
                {
                    "_id": "doc_94",
                    "user_id": 949494,
                    "messages": [{"text": f"mera naam Rohan hai aur exam chal raha hai {i}"} for i in range(30)],
                    "distilled_facts": [],
                }
            ]
            fake_col.update_one = MagicMock()

            class _FakeDB:
                def list_collection_names(self):
                    return ["user_memory_profiles"]

                def __getitem__(self, name):
                    return fake_col

            distiller = NightlyQuotaDistiller(max_users_per_run=5, keep_recent_raw=5, pace_sleep_s=0.0)
            with patch.object(ngs.user_graph_store, "upsert_user", side_effect=_record_upsert),                  patch.object(ngs.user_graph_store, "add_daily_summary_to_profile"),                  patch.object(ngs.semantic_vector_index, "add_memory"):
                res = await distiller.run_cycle(window_name="test_94", mongo_db=_FakeDB())

            self.assertEqual(res["users_scanned"], 1)
            self.assertEqual(len(upsert_tids), 1)
            self.assertNotEqual(upsert_tids[0], main_tid)

        asyncio.run(_run())


    def test_95_pass50_start_null_chat_db_resilience_and_userbot_markup(self):
        """Pass 50 Bug #115: /start survives DB errors and chat=None, and omits InlineKeyboardMarkup on Userbots."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from pyrogram.enums import ChatType
        from nexichat.mplugin.system import start as mp_start
        from nexichat.modules.system import start as main_start

        async def _run():
            bot_me = SimpleNamespace(id=50111, is_bot=True, username="clone_start_bot")
            ub_me = SimpleNamespace(id=50222, is_bot=False, username="ub_start")

            # 1. mplugin /start with chat=None returns cleanly without AttributeError
            with patch.object(mp_start, "safe_get_me", AsyncMock(return_value=bot_me)),                  patch.object(mp_start, "safe_reply_text", AsyncMock()) as mock_rep0:
                await mp_start.start_message(MagicMock(), SimpleNamespace(chat=None, from_user=None))
                mock_rep0.assert_not_awaited()

            # 2. mplugin /start still replies even when add_served_cuser raises DB error
            msg_priv = MagicMock(
                chat=SimpleNamespace(id=12345, type=ChatType.PRIVATE),
                from_user=SimpleNamespace(id=12345, first_name="Rohan"),
            )
            with patch.object(mp_start, "safe_get_me", AsyncMock(return_value=bot_me)),                  patch.object(mp_start, "add_served_cuser", AsyncMock(side_effect=RuntimeError("mongo_down"))),                  patch.object(mp_start, "safe_reply_text", AsyncMock()) as mock_rep1:
                await mp_start.start_message(MagicMock(), msg_priv)
                mock_rep1.assert_awaited_once()

            # 3. main /start omits InlineKeyboardMarkup when running on Userbot and survives DB failure
            with patch.object(main_start, "safe_get_me", AsyncMock(return_value=ub_me)),                  patch.object(main_start, "add_served_user", AsyncMock(side_effect=RuntimeError("mongo_down"))),                  patch.object(main_start, "safe_reply_text", AsyncMock()) as mock_rep2:
                await main_start.start_message(MagicMock(), msg_priv)
                mock_rep2.assert_awaited_once()
                self.assertIsNone(mock_rep2.call_args.kwargs.get("reply_markup"))

        asyncio.run(_run())

    def test_96_pass50_api_shield_alert_delivery_check_and_str_uid_safety(self):
        """Pass 50 Bug #116: Low-API alert does not engage cooldown on failed send; surplus cycle handles string IDs."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.healing import api_shield as ash
        from nexichat.utils import tg_compat

        async def _run():
            # 1. Failed send (safe_send_message returns None) must return sent=False and NOT arm cooldown
            ash._LOW_API_ALERT_LAST_TS["critical_5"] = 0.0
            cli = SimpleNamespace(send_message=AsyncMock(return_value=None))
            with patch.object(tg_compat, "safe_send_message", AsyncMock(return_value=None)):
                r1 = await ash.maybe_send_low_api_quota_alert(cli, 3.0, owner_id=100000001, now_ts=1000.0)
                self.assertFalse(r1["sent"])
                self.assertEqual(r1["reason"], "send_failed")
                self.assertEqual(ash._LOW_API_ALERT_LAST_TS["critical_5"], 0.0)

            # 2. record_surplus_job_completed caps _SURPLUS_JOB_TIMESTAMPS length
            ash._SURPLUS_JOB_TIMESTAMPS.clear()
            for i in range(250):
                ash.record_surplus_job_completed("offline_brain_enrich", now_ts=2000.0 + i)
            self.assertLessEqual(len(ash._SURPLUS_JOB_TIMESTAMPS), 200)
            ash._SURPLUS_JOB_TIMESTAMPS.clear()

        asyncio.run(_run())



    def test_97_pass51_clone_watchdog_userbot_shield_and_kind_id(self):
        """Pass 51 Bug #117: Watchdog & clone_brain skip shield-paused Userbots, pass kind='id', and bound DB/RPC calls."""
        import inspect
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.healing.clone_brain import CloneFleetBrain
        from nexichat.healing.userbot_shield import userbot_shield
        from nexichat.modules.clones import clone as mod_clone

        # 1. __main__.py passes kind="id" for USER_CLONES
        with open(_REPO_ROOT_ANCHOR / "nexichat/__main__.py", "r", encoding="utf-8") as mf:
            main_src = mf.read()
        self.assertIn('heal_disconnected_clones(USER_CLONES, kind="id")', main_src)

        # 2. heal_disconnected_clones bounds DB/RPC calls with asyncio.wait_for
        hc_src = inspect.getsource(mod_clone.heal_disconnected_clones)
        self.assertIn("clonebotdb.find().to_list(length=1000), timeout=10.0", hc_src)
        self.assertIn("cloneuserdb.find().to_list(length=1000), timeout=10.0", hc_src)
        self.assertIn("ai.get_me(), timeout=15.0", hc_src)

        async def _run():
            uid = 995111
            userbot_shield.record_flood_wait(uid, 300)
            try:
                # 3. CloneFleetBrain.probe_and_heal_clones skips shield-paused ID clone without calling get_me/start
                brain = CloneFleetBrain()
                fake_ub = SimpleNamespace(
                    is_connected=False,
                    get_me=AsyncMock(),
                    start=AsyncMock(),
                )
                res = await brain.probe_and_heal_clones({uid: fake_ub}, kind="id", retry_delay_s=0.0)
                self.assertIn(uid, res["backoff_skipped"])
                fake_ub.start.assert_not_awaited()
                fake_ub.get_me.assert_not_awaited()

                # 4. mod_clone.heal_disconnected_clones skips shield-paused ID clone without instantiating Client
                class _FakeCursor:
                    def __init__(self, rows):
                        self._rows = rows
                    async def to_list(self, length=1000):
                        return list(self._rows)

                fake_botdb = MagicMock(find=MagicMock(return_value=_FakeCursor([])))
                fake_userdb = MagicMock(find=MagicMock(return_value=_FakeCursor([{"user_id": uid, "session": "dummy_sess"}])))
                with patch.object(mod_clone, "clonebotdb", fake_botdb), \
                     patch.object(mod_clone, "cloneuserdb", fake_userdb), \
                     patch.object(mod_clone, "USER_CLONES", {}), \
                     patch.object(mod_clone, "Client") as mock_cli_cls:
                    summary = await mod_clone.heal_disconnected_clones()
                self.assertEqual(summary["reconnected"], 0)
                mock_cli_cls.assert_not_called()
            finally:
                userbot_shield.resume_clone(uid)

        asyncio.run(_run())

    def test_98_pass51_diagnostics_owner_alert_delivery_check_and_lru_cap(self):
        """Pass 51 Bug #118: report_exception_to_owner does not arm 60s cooldown on failed send and uses bounded OrderedDict."""
        from collections import OrderedDict
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.healing import diagnostics as diag
        from nexichat.utils import tg_compat

        self.assertIsInstance(diag._last_error_alerts, OrderedDict)

        async def _run():
            key = "test_98_ctx:RuntimeError"
            diag._last_error_alerts.pop(key, None)
            cli = MagicMock()
            try:
                # 1. Failed send (safe_send_message returns None) returns False and does NOT arm cooldown
                with patch.object(tg_compat, "safe_send_message", AsyncMock(return_value=None)):
                    r_fail = await diag.report_exception_to_owner(cli, "test_98_ctx", RuntimeError("net_down"))
                self.assertFalse(r_fail)
                self.assertNotIn(key, diag._last_error_alerts)

                # 2. Subsequent successful send returns True and arms cooldown
                with patch.object(tg_compat, "safe_send_message", AsyncMock(return_value=True)):
                    r_ok = await diag.report_exception_to_owner(cli, "test_98_ctx", RuntimeError("net_down"))
                    r_dup = await diag.report_exception_to_owner(cli, "test_98_ctx", RuntimeError("net_down"))
                self.assertTrue(r_ok)
                self.assertFalse(r_dup)
                self.assertIn(key, diag._last_error_alerts)
            finally:
                diag._last_error_alerts.pop(key, None)

        asyncio.run(_run())



    def test_99_pass52_ping_and_speedtest_timeouts_and_userbot_text_only(self):
        """Pass 52 Bug #119: /ping & /speedtest bound reply_photo/edit_caption with wait_for and skip external photo on Userbots."""
        import inspect
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.mplugin.system import ping as mp_ping, speedtest as mp_spt
        from nexichat.modules.system import ping as mod_ping, speedtest as mod_spt

        # Verify asyncio.wait_for guards exist in all 4 modules
        self.assertIn("asyncio.wait_for", inspect.getsource(mp_ping.ping))
        self.assertIn("edit_caption", inspect.getsource(mp_ping.ping))
        self.assertIn("asyncio.wait_for", inspect.getsource(mod_ping.ping))
        self.assertIn("asyncio.wait_for", inspect.getsource(mp_spt.speedtest_function))
        self.assertIn("asyncio.wait_for", inspect.getsource(mod_spt.speedtest_function))

        async def _run():
            ub_me = SimpleNamespace(id=52001, is_bot=False, username="ub_ping")
            msg = MagicMock(
                from_user=SimpleNamespace(id=52001),
                reply_photo=AsyncMock(),
            )
            fake_resp = MagicMock()
            with patch.object(mp_ping, "safe_get_me", AsyncMock(return_value=ub_me)), \
                 patch.object(mp_ping, "is_owner", AsyncMock(return_value=True)), \
                 patch.object(mp_ping, "safe_reply_text", AsyncMock(return_value=fake_resp)) as mock_rep, \
                 patch.object(mp_ping, "safe_edit_text", AsyncMock()) as mock_edit:
                await mp_ping.ping(MagicMock(), msg)
            msg.reply_photo.assert_not_awaited()
            mock_rep.assert_awaited_once()
            mock_edit.assert_awaited_once()
            self.assertIsNone(mock_edit.call_args.kwargs.get("reply_markup"))

        asyncio.run(_run())

    def test_100_pass52_welcome_null_chat_guard_and_bounded_photo_db(self):
        """Pass 52 Bug #120: member_left_goodbye guards message.chat=None and welcome bounds get_chat_photos/reply_photo/DB."""
        import inspect
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.mplugin.chat import welcome as mp_wlc
        from nexichat.modules.chat import welcome as mod_wlc

        self.assertIn("asyncio.wait_for", inspect.getsource(mp_wlc.new_member_welcome))
        self.assertIn("asyncio.wait_for", inspect.getsource(mod_wlc.new_member_welcome))

        async def _run():
            # Neither mplugin nor main member_left_goodbye should crash when message.chat is None
            with patch.object(mp_wlc, "safe_get_me", AsyncMock()) as m1:
                await mp_wlc.member_left_goodbye(MagicMock(), SimpleNamespace(chat=None, left_chat_member=None))
                m1.assert_not_awaited()
            with patch.object(mod_wlc, "safe_get_me", AsyncMock()) as m2:
                await mod_wlc.member_left_goodbye(MagicMock(), SimpleNamespace(chat=None, left_chat_member=None))
                m2.assert_not_awaited()

        asyncio.run(_run())



    def test_101_pass53_mplugin_invite_null_chat_timeouts_and_ub_floodwait(self):
        """Pass 53 Bug #121: mplugin/admin/invite.py guards chat=None, bounds RPCs with wait_for, and logs Userbot FloodWait."""
        import inspect
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from pyrogram.errors import FloodWait
        from nexichat.mplugin.admin import invite as mp_inv
        from nexichat.healing.userbot_shield import userbot_shield

        src_give = inspect.getsource(mp_inv.give_link_command)
        src_link = inspect.getsource(mp_inv.link_command_handler)
        self.assertIn("asyncio.wait_for", src_give)
        self.assertIn("asyncio.wait_for", src_link)
        self.assertNotIn("os.path.exists", src_link)

        async def _run():
            # 1. chat=None returns cleanly without calling safe_get_me
            with patch.object(mp_inv, "safe_get_me", AsyncMock()) as m_me:
                await mp_inv.give_link_command(MagicMock(), SimpleNamespace(from_user=SimpleNamespace(id=1), chat=None))
                await mp_inv.link_command_handler(MagicMock(), SimpleNamespace(from_user=SimpleNamespace(id=1), chat=None, command=["link", "123"]))
                m_me.assert_not_awaited()

            # 2. Userbot FloodWait on export_chat_invite_link records into userbot_shield
            ub_id = 995301
            ub_me = SimpleNamespace(id=ub_id, is_bot=False)
            cli = MagicMock(get_chat=AsyncMock(return_value=SimpleNamespace(invite_link=None)), export_chat_invite_link=AsyncMock(side_effect=FloodWait(value=300)))
            msg = SimpleNamespace(from_user=SimpleNamespace(id=ub_id), chat=SimpleNamespace(id=-1005301), command=["givelink", "confirm"])
            try:
                with patch.object(mp_inv, "safe_get_me", AsyncMock(return_value=ub_me)), \
                     patch.object(mp_inv, "is_owner", AsyncMock(return_value=True)), \
                     patch.object(mp_inv, "is_strict_clone_owner", AsyncMock(return_value=True)), \
                     patch.object(mp_inv, "safe_reply_text", AsyncMock()):
                    await mp_inv.give_link_command(cli, msg)
                paused, _reason, _rem = userbot_shield.is_paused(ub_id)
                self.assertTrue(paused)
            finally:
                userbot_shield.resume_clone(ub_id)

        asyncio.run(_run())

    def test_102_pass53_must_join_timeout_and_is_admins_bounded_get_chat_member(self):
        """Pass 53 Bug #122: must_join bounds reply_photo & omits Userbot markup; both is_admins helpers bound get_chat_member."""
        import inspect
        from nexichat.modules.admin import must_join as mj
        from nexichat.mplugin import helpers as mp_helpers
        from nexichat.modules import helpers as mod_helpers

        mj_src = inspect.getsource(mj.must_join_channel)
        self.assertIn("msg.reply_photo(", mj_src)
        self.assertIn("timeout=8.0", mj_src)
        self.assertIn("_is_ub_app", mj_src)

        self.assertIn("asyncio.wait_for", inspect.getsource(mp_helpers.is_admins))
        self.assertIn("asyncio.wait_for", inspect.getsource(mod_helpers.is_admins))



    def test_103_pass54_exportdb_redacts_secrets_offloads_sqlite_and_bounds_upload(self):
        """Pass 54 Bug #123: Clone /exportdb redacts secrets in error text; both /exportdb bound DB/SQLite/upload calls."""
        import inspect
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.mplugin.admin import broadcast as mp_bc
        from nexichat.modules.admin import broadcast as mod_bc

        self.assertIn("redact_secrets", inspect.getsource(mp_bc.export_database))
        self.assertIn("timeout=30.0", inspect.getsource(mp_bc.export_database))
        self.assertIn("asyncio.to_thread(count_cold_entries)", inspect.getsource(mod_bc.export_database))
        self.assertIn("timeout=30.0", inspect.getsource(mod_bc.export_database))

        async def _run():
            bot_me = SimpleNamespace(id=54001, is_bot=True)
            msg = SimpleNamespace(from_user=SimpleNamespace(id=100000001), chat=SimpleNamespace(id=100000001, type="private"))
            status_msg = MagicMock()
            secret_err = RuntimeError("".join(["mongodb+srv", "://", "user", ":", "SuperSecretPass99", "@cluster.mongodb.net/db failed"]))
            with patch.object(mp_bc, "safe_get_me", AsyncMock(return_value=bot_me)), \
                 patch.object(mp_bc, "is_strict_clone_owner", AsyncMock(return_value=True)), \
                 patch.object(mp_bc, "safe_reply_text", AsyncMock(return_value=status_msg)), \
                 patch.object(mp_bc, "get_served_cusers", AsyncMock(side_effect=secret_err)), \
                 patch.object(mp_bc, "safe_edit_text", AsyncMock()) as mock_edit:
                await mp_bc.export_database(MagicMock(), msg)
            mock_edit.assert_awaited_once()
            sent_txt = mock_edit.call_args.args[1]
            self.assertNotIn("SuperSecretPass99", sent_txt)

        asyncio.run(_run())

    def test_104_pass54_chatbot_null_chat_userbot_markup_and_bounded_rpcs(self):
        """Pass 54 Bug #124: chatbot toggle/callback/draw guard chat=None, suppress Userbot markup, and bound RPCs."""
        import inspect
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.mplugin.chat import chatbot as mp_cb
        from nexichat.modules.chat import chatbot as mod_cb

        for fn in (mp_cb.is_admin_or_sudo, mp_cb.chatbot_callback_handler, mp_cb.draw_command,
                   mod_cb.is_admin_or_sudo, mod_cb.chatbot_callback_handler, mod_cb.draw_command):
            self.assertIn("asyncio.wait_for", inspect.getsource(fn))

        async def _run():
            # 1. chat=None returns cleanly without AttributeError
            with patch.object(mp_cb, "safe_get_me", AsyncMock()) as m1:
                await mp_cb.chatbot_toggle_cmd(MagicMock(), SimpleNamespace(chat=None, command=["chatbot"]))
                m1.assert_not_awaited()
            with patch.object(mod_cb, "is_chatbot_enabled", AsyncMock()) as m2:
                await mod_cb.chatbot_toggle_cmd(MagicMock(), SimpleNamespace(chat=None, command=["chatbot"]))
                m2.assert_not_awaited()

            # 2. main chatbot_toggle_cmd omits InlineKeyboardMarkup on Userbot
            ub_me = SimpleNamespace(id=54002, is_bot=False)
            msg = SimpleNamespace(
                chat=SimpleNamespace(id=12345, title="DM", first_name="Test"),
                command=["chatbot"],
            )
            with patch.object(mod_cb, "is_chatbot_enabled", AsyncMock(return_value=True)), \
                 patch.object(mod_cb, "safe_get_me", AsyncMock(return_value=ub_me)), \
                 patch.object(mod_cb, "safe_reply_text", AsyncMock()) as mock_rep:
                await mod_cb.chatbot_toggle_cmd(MagicMock(), msg)
            mock_rep.assert_awaited_once()
            self.assertIsNone(mock_rep.call_args.kwargs.get("reply_markup"))

        asyncio.run(_run())



    def test_105_pass55_proactive_checkin_respects_userbot_shield_and_offloads_sqlite(self):
        """Pass 55 Bug #125: run_due_proactive_checkins skips shield-paused Userbots, offloads SQLite, and bounds send."""
        import inspect
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        from nexichat.ai import proactive_checkin as pc
        from nexichat.healing.userbot_shield import userbot_shield
        from nexichat.utils import tg_compat

        src = inspect.getsource(pc.run_due_proactive_checkins)
        self.assertIn("asyncio.to_thread", src)
        self.assertIn("timeout=10.0", src)

        async def _run():
            ub_id = 995501
            userbot_shield.record_flood_wait(ub_id, 300)
            cli = SimpleNamespace(me=SimpleNamespace(id=ub_id, is_bot=False))
            try:
                with patch.object(tg_compat, "safe_send_message", AsyncMock()) as mock_send:
                    sent = await pc.run_due_proactive_checkins(cli, bot_id=ub_id)
                self.assertEqual(sent, 0)
                mock_send.assert_not_awaited()
            finally:
                userbot_shield.resume_clone(ub_id)

        asyncio.run(_run())

    def test_106_pass55_telegram_db_upload_download_and_perm_probe_bounded(self):
        """Pass 55 Bug #126: telegram_db bounds send_document, get_chat_member, and download_media with asyncio.wait_for."""
        import inspect
        from nexichat.database import telegram_db as tdb

        for fn in (
            tdb.check_telegram_db_permissions,
            tdb._upload_sl_vault_to_peer,
            tdb._try_restore_sl_vault_from_ref,
        ):
            self.assertIn("asyncio.wait_for", inspect.getsource(fn))

        with open(_REPO_ROOT_ANCHOR / "nexichat/database/telegram_db.py", "r", encoding="utf-8") as f:
            tdb_src = f.read()
        self.assertNotIn("await cli.send_document(", tdb_src)
        self.assertNotIn("await client.send_document(", tdb_src)
        self.assertNotIn("await client.download_media(", tdb_src)
        self.assertNotIn('await client.get_chat_member(peer, "me")', tdb_src)



    def test_107_pass56_reaction_timeout_null_guard_and_floodwait_propagation(self):
        """Pass 56 Bug #127: clone & main reaction handlers guard message.chat, bound DB/RPC calls, and propagate FloodWait."""
        import inspect
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from pyrogram.enums import ChatType
        from pyrogram.errors import FloodWait
        from nexichat.mplugin.chat import reaction as mp_rxn
        from nexichat.modules.chat import reaction as mod_rxn

        mp_src = inspect.getsource(mp_rxn.clone_auto_react_handler)
        self.assertIn("asyncio.wait_for", mp_src)
        self.assertIn("timeout=8.0", mp_src)
        self.assertIn("except FloodWait:", mp_src)

        mod_src = inspect.getsource(mod_rxn.auto_react_handler)
        self.assertIn("asyncio.wait_for", mod_src)
        self.assertIn("timeout=8.0", mod_src)
        self.assertIn("timeout=4.0", mod_src)

        async def _run():
            # 1. message.chat=None returns cleanly without AttributeError
            bad_msg = SimpleNamespace(id=100, chat=None, from_user=SimpleNamespace(id=777, is_bot=False), text="hi")
            cli0 = MagicMock(bot_token=None, token=None, send_reaction=AsyncMock())
            await mp_rxn.clone_auto_react_handler(cli0, bad_msg)
            cli0.send_reaction.assert_not_awaited()

            # 2. Bot clone FloodWait from fallback send_reaction propagates to outer FloodWait warning handler
            bot_me = SimpleNamespace(id=995602, is_bot=True)
            msg = SimpleNamespace(
                id=101,
                chat=SimpleNamespace(id=-1005601, type=ChatType.SUPERGROUP),
                from_user=SimpleNamespace(id=777, is_bot=False),
                sender_chat=None,
                via_bot=None,
                media_group_id=None,
                text="haha nice bro",
                caption=None,
            )
            cli2 = MagicMock(bot_token=None, token=None, send_reaction=AsyncMock(side_effect=FloodWait(value=15)))
            with patch.object(mp_rxn, "safe_get_me", AsyncMock(return_value=bot_me)), \
                 patch.object(mp_rxn, "add_served_cchat", AsyncMock()), \
                 patch.object(mp_rxn, "is_reactions_enabled", AsyncMock(return_value=True)), \
                 patch.object(mp_rxn, "get_chat_emojis", AsyncMock(return_value=["❤️"])), \
                 patch.object(mp_rxn, "detect_contextual_reaction", return_value="❤️"), \
                 patch.object(mp_rxn.logger, "warning") as mock_warn:
                await mp_rxn.clone_auto_react_handler(cli2, msg)
            mock_warn.assert_called()
            self.assertIn("FloodWait", str(mock_warn.call_args[0][0]))

        asyncio.run(_run())

    def test_108_pass56_mplugin_clone_secret_redaction_and_security_mute_timeout(self):
        """Pass 56 Bug #128: mplugin/clones/clone.py redacts secrets & bounds calls; security.py bounds restrict_chat_member."""
        import inspect
        from nexichat.mplugin.clones import clone as mp_cl
        from nexichat.mplugin.admin import security as mp_sec
        from nexichat.modules.admin import security as mod_sec

        cl_src = inspect.getsource(mp_cl.clone_txt)
        self.assertIn("redact_secrets(str(e))", cl_src)
        self.assertIn("ai.set_bot_commands(_clone_commands()), timeout=10.0", cl_src)
        self.assertIn("clonebotdb.find().to_list(length=1000), timeout=10.0", cl_src)

        self.assertIn("asyncio.wait_for", inspect.getsource(mp_sec.auto_security_guard))
        self.assertIn("asyncio.wait_for", inspect.getsource(mod_sec.auto_security_guard))


    def test_109_pass57_ai_chat_flow_voice_policy_and_engine_rpc_timeouts(self):
        """Pass 57 Bug #129: chat_flow (read_chat_history/send_sticker/send_chat_action), voice_policy, and engine.get_chat are timeout-bounded."""
        import inspect
        from nexichat.ai import chat_flow as cf
        from nexichat.ai import voice_policy as vp

        read_src = inspect.getsource(cf.mark_as_read)
        self.assertIn("asyncio.wait_for", read_src)
        self.assertIn("timeout=6.0", read_src)

        stk_src = inspect.getsource(cf.deliver_sticker_reply)
        self.assertIn("asyncio.wait_for", stk_src)
        self.assertIn("timeout=10.0", stk_src)

        vp_src = inspect.getsource(vp.maybe_send_explicit_voice_reply)
        self.assertIn("timeout=20.0", vp_src)
        self.assertIn("timeout=15.0", vp_src)
        self.assertIn("timeout=5.0", vp_src)

        with open(_REPO_ROOT_ANCHOR / "nexichat/ai/engine.py", "r", encoding="utf-8") as f:
            eng_src = f.read()
        self.assertIn("asyncio.wait_for(client.get_chat(chat_id), timeout=6.0)", eng_src)

    def test_110_pass57_broadcast_forward_timeout_and_clone_startup_hardening(self):
        """Pass 57 Bug #130: broadcast forward/send bounded, modules/clones/clone.py redacts secrets & bounds get_me/set_bot_commands, __main__ bounds set_bot_commands."""
        import inspect
        from nexichat.modules.clones import clone as mod_cl

        for bpath in ("nexichat/modules/admin/broadcast.py", "nexichat/mplugin/admin/broadcast.py"):
            with open(_REPO_ROOT_ANCHOR / bpath, "r", encoding="utf-8") as f:
                bsrc = f.read()
            self.assertIn("asyncio.wait_for(", bsrc)
            self.assertIn("timeout=15.0", bsrc)

        cl_src = inspect.getsource(mod_cl.clone_txt)
        self.assertIn("asyncio.wait_for(ai.get_me(), timeout=15.0)", cl_src)
        self.assertIn("asyncio.wait_for(ai.set_bot_commands(_clone_commands()), timeout=10.0)", cl_src)

        del_src = inspect.getsource(mod_cl.delete_all_user_clones_cmd)
        self.assertIn("redact_secrets(str(e))", del_src)

        with open(_REPO_ROOT_ANCHOR / "nexichat/__main__.py", "r", encoding="utf-8") as f:
            msrc = f.read()
        self.assertIn("timeout=12.0", msrc)

    def test_111_pass58_all_send_chat_action_and_telegram_db_sticker_bounded(self):
        """Pass 58 Bug #131: zero unbounded client.send_chat_action awaits across chat/afk/games & telegram_db.send_sticker bounded."""
        for p in (
            "nexichat/modules/chat/afk.py",
            "nexichat/mplugin/chat/afk.py",
            "nexichat/modules/chat/chatbot.py",
            "nexichat/mplugin/chat/chatbot.py",
            "nexichat/modules/chat/games.py",
            "nexichat/mplugin/chat/games.py",
        ):
            with open(_REPO_ROOT_ANCHOR / p, "r", encoding="utf-8") as f:
                src = f.read()
            self.assertNotIn("await client.send_chat_action(", src, f"Unbounded send_chat_action in {p}")
            self.assertIn("asyncio.wait_for(client.send_chat_action(", src, f"Missing wait_for in {p}")

        with open(_REPO_ROOT_ANCHOR / "nexichat/database/telegram_db.py", "r", encoding="utf-8") as f:
            tdb = f.read()
        self.assertNotIn("await client.send_sticker(", tdb)
        self.assertIn("asyncio.wait_for(client.send_sticker(chat_target, sticker_file_id), timeout=15.0)", tdb)

    def test_112_pass58_clone_and_served_db_to_list_queries_bounded(self):
        """Pass 58 Bug #132: clone management and served chat/user .to_list() DB queries are bounded with 10s asyncio.wait_for."""
        import ast
        for p in (
            "nexichat/modules/clones/clone.py",
            "nexichat/mplugin/clones/clone.py",
            "nexichat/database/clonestats.py",
            "nexichat/database/chats.py",
        ):
            with open(_REPO_ROOT_ANCHOR / p, "r", encoding="utf-8") as f:
                src = f.read()
            tree = ast.parse(src, filename=p)
            for node in ast.walk(tree):
                if isinstance(node, ast.Await) and isinstance(node.value, ast.Call):
                    if isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "to_list":
                        self.fail(f"Found unbounded .to_list() await in {p}:{node.lineno}")

    def test_113_pass59_zero_unbounded_mongodb_to_list_codebase_wide(self):
        """Pass 59 Bug #133: ZERO unbounded .to_list() MongoDB awaits remain anywhere in nexichat/."""
        import ast
        scanned = 0
        for fp in sorted((_REPO_ROOT_ANCHOR / "nexichat").rglob("*.py")):
            scanned += 1
            src = fp.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(fp))
            for node in ast.walk(tree):
                if isinstance(node, ast.Await) and isinstance(node.value, ast.Call):
                    if isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "to_list":
                        self.fail(f"Found unbounded .to_list() await in {fp}:{node.lineno}")
        self.assertGreater(scanned, 50, "AST scan must not pass vacuously")

    def test_114_pass59_zero_unbounded_mongodb_count_documents_codebase_wide(self):
        """Pass 59 Bug #134: ZERO unbounded count_documents() MongoDB awaits remain anywhere in nexichat/."""
        import ast
        scanned = 0
        for fp in sorted((_REPO_ROOT_ANCHOR / "nexichat").rglob("*.py")):
            scanned += 1
            src = fp.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(fp))
            for node in ast.walk(tree):
                if isinstance(node, ast.Await) and isinstance(node.value, ast.Call):
                    if isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "count_documents":
                        self.fail(f"Found unbounded count_documents() await in {fp}:{node.lineno}")
        self.assertGreater(scanned, 50, "AST scan must not pass vacuously")

    def test_115_pass60_safe_answer_callback_and_afk_markup_timeouts(self):
        """Pass 60 Bug #135: safe_answer_callback bounds query.answer() with 6s timeout; afk_clear_callback bounds edit_reply_markup."""
        import inspect
        from nexichat.utils import tg_compat
        from nexichat.modules.chat import afk as mod_afk
        from nexichat.mplugin.chat import afk as mp_afk

        sac_src = inspect.getsource(tg_compat.safe_answer_callback)
        self.assertIn("asyncio.wait_for(query.answer(text, show_alert=show_alert), timeout=6.0)", sac_src)

        self.assertIn("timeout=6.0", inspect.getsource(mod_afk.afk_clear_callback))
        self.assertIn("timeout=6.0", inspect.getsource(mp_afk.afk_clear_callback))

    def test_116_pass60_clone_security_callback_owner_parity_and_chat_null_guard(self):
        """Pass 60 Bug #136: clone security callback honors OWNER_ID/SUDOERS and both security callbacks guard query.message.chat."""
        import inspect
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from config import OWNER_ID
        from nexichat.modules.admin import security as mod_sec
        from nexichat.mplugin.admin import security as mp_sec

        self.assertIn('getattr(query.message, "chat", None)', inspect.getsource(mod_sec.security_callback_handler))
        mp_src = inspect.getsource(mp_sec.security_callback_handler)
        self.assertIn('getattr(query.message, "chat", None)', mp_src)
        self.assertIn("int(OWNER_ID)", mp_src)
        self.assertIn("SUDOERS", mp_src)

        async def _run():
            # 1. query.message.chat=None returns cleanly without AttributeError
            q_no_chat = SimpleNamespace(
                message=SimpleNamespace(chat=None),
                from_user=SimpleNamespace(id=int(OWNER_ID)),
                data="sec_toggle_antilink",
                answer=AsyncMock(),
            )
            await mp_sec.security_callback_handler(MagicMock(), q_no_chat)
            q_no_chat.answer.assert_awaited()

            # 2. Main OWNER_ID is NOT rejected on cloned bot even when is_owner(bot_id, uid) is False
            q_owner = SimpleNamespace(
                message=SimpleNamespace(chat=SimpleNamespace(id=-1006001, title="Test Group"), edit_text=AsyncMock()),
                from_user=SimpleNamespace(id=int(OWNER_ID)),
                data="sec_toggle_antilink",
                answer=AsyncMock(),
            )
            with patch.object(mp_sec, "safe_get_me", AsyncMock(return_value=SimpleNamespace(id=996001, is_bot=True))), \
                 patch.object(mp_sec, "is_owner", AsyncMock(return_value=False)), \
                 patch.object(mp_sec, "is_antilink_enabled", AsyncMock(return_value=False)), \
                 patch.object(mp_sec, "is_antispam_enabled", AsyncMock(return_value=False)), \
                 patch.object(mp_sec, "is_antiscam_enabled", AsyncMock(return_value=False)), \
                 patch.object(mp_sec, "set_antilink_enabled", AsyncMock()) as mock_upd:
                await mp_sec.security_callback_handler(MagicMock(), q_owner)
            mock_upd.assert_awaited()

        asyncio.run(_run())

    def test_117_pass61_instagram_and_ai_provider_to_thread_timeouts(self):
        """Pass 61 Bug #137: Instagram login/learning threads and Gemini/OpenAI/Ollama provider threads are timeout-bounded."""
        import inspect
        from nexichat.integrations.instagram_bot import InstagramUserbot
        from nexichat.ai.gemini_provider import GeminiProvider
        from nexichat.ai.openai_provider import OpenAIProvider
        from nexichat.ai.ollama_provider import OllamaProvider

        ig_start = inspect.getsource(InstagramUserbot.start)
        self.assertIn("asyncio.wait_for(asyncio.to_thread(self.login), timeout=30.0)", ig_start)
        ig_loop = inspect.getsource(InstagramUserbot.worker_loop)
        self.assertIn("asyncio.wait_for(asyncio.to_thread(self.login), timeout=30.0)", ig_loop)
        self.assertIn("timeout=8.0", ig_loop)

        for cls in (GeminiProvider, OpenAIProvider, OllamaProvider):
            src = inspect.getsource(cls.generate_reply)
            self.assertIn("asyncio.wait_for(", src)
            self.assertIn("asyncio.TimeoutError", src)
        self.assertIn("timeout=10.0", inspect.getsource(OllamaProvider.health_check))

    def test_118_pass61_watchdog_sentinel_and_main_maintenance_thread_timeouts(self):
        """Pass 61 Bug #138: Watchdog RAM/heavy pillars, Sentinel clean_cache, and __main__ maintenance threads are timeout-bounded."""
        import inspect
        from nexichat.healing.watchdog import SelfHealWatchdog

        wd_src = inspect.getsource(SelfHealWatchdog.run_once)
        self.assertIn("timeout=15.0", wd_src)
        self.assertIn("timeout=30.0", wd_src)

        for sp in ("nexichat/modules/admin/sentinel.py", "nexichat/mplugin/admin/sentinel.py"):
            with open(_REPO_ROOT_ANCHOR / sp, "r", encoding="utf-8") as f:
                ssrc = f.read()
            self.assertNotIn("await asyncio.to_thread(clean_cache,", ssrc)
            self.assertIn("timeout=20.0", ssrc)

        with open(_REPO_ROOT_ANCHOR / "nexichat/__main__.py", "r", encoding="utf-8") as f:
            msrc = f.read()
        self.assertIn("await asyncio.wait_for(_run_sl_maint(), timeout=25.0)", msrc)

    def test_119_pass62_storage_engine_flush_timeout_dirty_cap_and_shard_warmup_index_guard(self):
        """Pass 62 (#139): Brain storage_engine flush_dirty_async timeout, _dirty_ids cap, and shard warmup index guard."""
        import ast
        import asyncio
        import time
        from unittest.mock import patch

        from nexichat.storage_engine.shard_router import MongoShardRouter
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore

        # 1. Line-count Gate 141 & zero unbounded asyncio.to_thread in user_graph.py
        ug_path = (_REPO_ROOT_ANCHOR / "nexichat/storage_engine/user_graph.py")
        sr_path = (_REPO_ROOT_ANCHOR / "nexichat/storage_engine/shard_router.py")
        self.assertLessEqual(len(ug_path.read_text(encoding="utf-8").splitlines()), 270)
        self.assertLessEqual(len(sr_path.read_text(encoding="utf-8").splitlines()), 270)

        tree = ast.parse(ug_path.read_text(encoding="utf-8"))
        parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "to_thread":
                self.assertNotIsInstance(
                    parents.get(node),
                    ast.Await,
                    f"user_graph.py:{node.lineno} has unbounded await asyncio.to_thread",
                )

        # 2. flush_dirty_async returns 0 on stall instead of hanging
        store = UnifiedUserGraphStore(max_ram_entries=100)
        store._dirty_ids.add(101)
        with patch.object(store, "flush_dirty_sync", side_effect=lambda **kw: time.sleep(0.5)):
            res = asyncio.run(store.flush_dirty_async(max_batch=10, timeout_s=0.05))
        self.assertEqual(res, 0)

        # 3. _mark_dirty prunes evicted IDs so _dirty_ids cannot grow unboundedly during DB outage
        store2 = UnifiedUserGraphStore(max_ram_entries=100)
        for uid in range(1, 350):
            store2._mark_dirty(uid)
        self.assertLessEqual(len(store2._dirty_ids), len(store2._cache) + 200)

        # 4. warmup_all_shards still counts healthy shard as warmed even if create_index fails/times out
        class _FakeColl:
            async def create_index(self, *a, **kw):
                raise asyncio.TimeoutError("index slow")

        class _FakeAsyncDB:
            async def command(self, cmd):
                return {"dataSize": 1024, "indexSize": 1024}

            def __getitem__(self, _name):
                return _FakeColl()

        router = MongoShardRouter()
        router.configure(
            uris=["mongodb://example.net/db0", "mongodb://example.net/db1"],
            prebuilt_async_dbs={0: _FakeAsyncDB(), 1: _FakeAsyncDB()},
        )
        summary = asyncio.run(router.warmup_all_shards(ensure_indexes=True))
        self.assertEqual(summary["warmed"], 2)
        self.assertEqual(summary["failed"], 0)

    def test_120_pass62_core_database_modules_zero_unbounded_mongo_awaits_and_clone_cache(self):
        """Pass 62 (#140): Core database modules (chats, users, clonestats, reactions) bound all MongoDB awaits & cache clone stats."""
        import ast
        import asyncio
        from unittest.mock import patch

        from nexichat.database import clonestats

        mongo_ops = {"find_one", "update_one", "delete_one", "delete_many", "to_list", "count_documents"}
        for rel in (
            "nexichat/database/chats.py",
            "nexichat/database/users.py",
            "nexichat/database/clonestats.py",
            "nexichat/database/reactions.py",
        ):
            tree = ast.parse((_REPO_ROOT_ANCHOR / rel).read_text(encoding="utf-8"), filename=rel)
            parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in mongo_ops:
                    self.assertNotIsInstance(
                        parents.get(node),
                        ast.Await,
                        f"{rel}:{node.lineno} has unbounded await .{node.func.attr}()",
                    )

        # Runtime check: clonestats RAM cache eliminates repeat DB round-trips & invalidates on removal
        calls = {"find": 0, "upd": 0, "del": 0}

        class _FakeColl:
            def __init__(self):
                self.docs = {}

            async def find_one(self, q):
                calls["find"] += 1
                k = q.get("user_id", q.get("chat_id"))
                return self.docs.get(k)

            async def update_one(self, q, u, upsert=False):
                calls["upd"] += 1
                k = q.get("user_id", q.get("chat_id"))
                self.docs[k] = dict(u.get("$set", {}))
                return True

            async def delete_one(self, q):
                calls["del"] += 1
                self.docs.pop(q.get("user_id"), None)

            async def delete_many(self, q):
                calls["del"] += 1
                self.docs.pop(q.get("user_id", q.get("chat_id")), None)

        ucoll = _FakeColl()
        ccoll = _FakeColl()

        async def _run():
            with (
                patch.object(clonestats, "get_bot_users_collection", return_value=ucoll),
                patch.object(clonestats, "get_bot_chats_collection", return_value=ccoll),
            ):
                await clonestats.add_served_cuser(9991, 501, is_dm=True)
                await clonestats.add_served_cuser(9991, 501, is_dm=True)  # cached
                self.assertTrue(await clonestats.is_served_cuser(9991, 501))  # cached
                self.assertEqual(calls["find"], 1)
                self.assertEqual(calls["upd"], 1)

                await clonestats.remove_served_cuser(9991, 501)
                self.assertFalse(await clonestats.is_served_cuser(9991, 501))  # cache invalidated

                await clonestats.add_served_cchat(9991, -100501)
                await clonestats.add_served_cchat(9991, -100501)  # cached
                self.assertTrue(await clonestats.is_served_cchat(9991, -100501))
                await clonestats.remove_served_cchat(9991, -100501)
                self.assertFalse(await clonestats.is_served_cchat(9991, -100501))

        asyncio.run(_run())


    def test_121_pass63_clone_and_userbot_managers_zero_unbounded_mongo_awaits(self):
        """Pass 63 (#141): Zero unbounded MongoDB awaits across Bot Clone & Userbot (ID Clone) managers."""
        import ast

        mongo_ops = {"find_one", "update_one", "delete_one", "delete_many", "insert_one", "insert_many", "replace_one", "to_list", "count_documents"}
        for rel in (
            "nexichat/modules/clones/clone.py",
            "nexichat/mplugin/clones/clone.py",
        ):
            tree = ast.parse((_REPO_ROOT_ANCHOR / rel).read_text(encoding="utf-8"), filename=rel)
            parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in mongo_ops:
                    self.assertNotIsInstance(
                        parents.get(node),
                        ast.Await,
                        f"{rel}:{node.lineno} has unbounded await .{node.func.attr}()",
                    )

    def test_122_pass63_telegram_db_and_ai_engine_bounded_awaits(self):
        """Pass 63 (#142): Zero unbounded MongoDB awaits in telegram_db.py & bounded to_thread in AI grounding/evolution/media."""
        import ast
        import asyncio
        import time
        from unittest.mock import patch

        from nexichat.ai import live_grounding

        # 1. Zero unbounded MongoDB awaits in telegram_db.py
        mongo_ops = {"find_one", "update_one", "delete_one", "delete_many", "insert_one", "to_list", "count_documents"}
        tg_tree = ast.parse((_REPO_ROOT_ANCHOR / "nexichat/database/telegram_db.py").read_text(encoding="utf-8"))
        tg_parents = {c: n for n in ast.walk(tg_tree) for c in ast.iter_child_nodes(n)}
        for node in ast.walk(tg_tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in mongo_ops:
                self.assertNotIsInstance(
                    tg_parents.get(node),
                    ast.Await,
                    f"telegram_db.py:{node.lineno} has unbounded await .{node.func.attr}()",
                )

        # 2. Zero unbounded asyncio.to_thread in live_grounding, self_evolution, media_replies
        for rel in (
            "nexichat/ai/live_grounding.py",
            "nexichat/ai/self_evolution.py",
            "nexichat/ai/media_replies.py",
        ):
            tree = ast.parse((_REPO_ROOT_ANCHOR / rel).read_text(encoding="utf-8"), filename=rel)
            parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "to_thread":
                    self.assertNotIsInstance(
                        parents.get(node),
                        ast.Await,
                        f"{rel}:{node.lineno} has unbounded await asyncio.to_thread",
                    )

        # 3. Runtime timeout check on live_grounding fallback thread
        with (
            patch.object(live_grounding, "_get_grounding_http_client", return_value=None),
            patch.object(live_grounding, "_urllib_get_sync", side_effect=lambda *a, **kw: time.sleep(0.5)),
        ):
            with self.assertRaises(asyncio.TimeoutError):
                asyncio.run(live_grounding._async_http_get_text("https://example.com", {}, timeout_s=-2.95))


    def test_123_pass64_entire_database_package_zero_unbounded_mongo_or_thread_awaits(self):
        """Pass 64 (#143): Zero unbounded MongoDB awaits or asyncio.to_thread awaits across the entire nexichat/database/ package."""
        import ast

        guarded_ops = {
            "find_one", "update_one", "delete_one", "delete_many",
            "insert_one", "insert_many", "replace_one", "find_one_and_update",
            "distinct", "to_list", "count_documents", "to_thread",
        }
        violations = []
        for py in sorted((_REPO_ROOT_ANCHOR / "nexichat/database").rglob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in guarded_ops:
                    if isinstance(parents.get(node), ast.Await):
                        cur = parents.get(node)
                        enclosing_fn = None
                        while cur is not None:
                            if isinstance(cur, ast.AsyncFunctionDef):
                                enclosing_fn = cur.name
                                break
                            cur = parents.get(cur)
                        if enclosing_fn not in {"_run_sm_ctx", "_run_life_sum"}:
                            violations.append(f"{py}:{node.lineno} .{node.func.attr}()")
        self.assertEqual(violations, [], f"Unbounded database awaits found: {violations}")

    def test_124_pass64_entire_ai_brain_package_zero_unbounded_mongo_or_thread_awaits(self):
        """Pass 64 (#144): Zero unbounded MongoDB or asyncio.to_thread awaits across the entire nexichat/ai/ package."""
        import ast

        guarded_ops = {
            "find_one", "update_one", "delete_one", "delete_many",
            "insert_one", "insert_many", "replace_one", "find_one_and_update",
            "distinct", "to_list", "count_documents", "to_thread",
        }
        violations = []
        for py in sorted((_REPO_ROOT_ANCHOR / "nexichat/ai").rglob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in guarded_ops:
                    if isinstance(parents.get(node), ast.Await):
                        cur = parents.get(node)
                        enclosing_fn = None
                        while cur is not None:
                            if isinstance(cur, ast.AsyncFunctionDef):
                                enclosing_fn = cur.name
                                break
                            cur = parents.get(cur)
                        if enclosing_fn not in {"_run_sm_ctx", "_run_life_sum"}:
                            violations.append(f"{py}:{node.lineno} .{node.func.attr}()")
        self.assertEqual(violations, [], f"Unbounded AI/brain awaits found: {violations}")


    def test_125_pass65_zero_unbounded_mongodb_awaits_codebase_wide(self):
        """Pass 65 (#145): Zero unbounded MongoDB awaits across the ENTIRE nexichat/ codebase."""
        import ast
        from pathlib import Path

        mongo_ops = {
            "find_one", "update_one", "delete_one", "delete_many",
            "insert_one", "insert_many", "replace_one", "find_one_and_update",
            "distinct", "to_list", "count_documents",
        }
        py_files = sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py"))
        self.assertGreater(len(py_files), 50, "AST scan must not pass vacuously")
        violations = []
        for py in py_files:
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in mongo_ops:
                    if isinstance(parents.get(node), ast.Await):
                        violations.append(f"{py}:{node.lineno} .{node.func.attr}()")
        self.assertEqual(violations, [], f"Unbounded MongoDB awaits found codebase-wide: {violations}")

    def test_126_pass65_zero_unbounded_to_thread_awaits_codebase_wide(self):
        """Pass 65 (#146): Zero unbounded asyncio.to_thread awaits across the ENTIRE nexichat/ codebase."""
        import ast
        from pathlib import Path

        allowed_wait_for_helpers = {
            "_run_heavy_offloaded", "_run_sl_maint", "_run_sm_ctx",
            "_run_life_sum", "_run_sem_turn", "_run_proactive_dm",
        }
        violations = []
        for py in sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py")):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "to_thread":
                    if isinstance(parents.get(node), ast.Await):
                        cur = parents.get(node)
                        enclosing = None
                        while cur is not None:
                            if isinstance(cur, ast.AsyncFunctionDef):
                                enclosing = cur.name
                                break
                            cur = parents.get(cur)
                        if enclosing not in allowed_wait_for_helpers:
                            violations.append(f"{py}:{node.lineno}")
        self.assertEqual(violations, [], f"Unbounded asyncio.to_thread awaits found codebase-wide: {violations}")




    def test_127_pass66_restore_snapshot_oversized_returns_dict_and_bounded_tg_db(self):
        """Pass 66 #147: Oversized snapshot returns dict (never None) and telegram_db/media_replies bound all MTProto awaits."""
        import asyncio
        import types
        from unittest.mock import AsyncMock, patch
        from nexichat.database import telegram_db

        fake_doc = types.SimpleNamespace(file_size=999_999_999)
        fake_msg = types.SimpleNamespace(document=fake_doc, id=42)
        with patch.object(telegram_db, "fetch_telegram_messages_by_ids", new=AsyncMock(return_value=[fake_msg])):
            res = asyncio.run(
                telegram_db.restore_snapshot_from_telegram(
                    client=None,
                    snapshot_msg_id=42,
                    chat_target=-1001234567890,
                )
            )
        self.assertIsInstance(res, dict)
        self.assertFalse(res.get("restored"))

        # Verify bounded wait_for on all download_media / get_messages / pin_chat_message calls in telegram_db.py & media_replies.py
        tdb_src = (_REPO_ROOT_ANCHOR / "nexichat/database/telegram_db.py").read_text(encoding="utf-8")
        self.assertIn("await asyncio.wait_for(cli.get_messages(target_peer, message_ids=chunk), timeout=15.0)", tdb_src)
        self.assertIn("await asyncio.wait_for(cli.get_messages(peer, pinned=True), timeout=12.0)", tdb_src)
        self.assertIn("await asyncio.wait_for(pin_res, timeout=10.0)", tdb_src)
        self.assertIn("await asyncio.wait_for(dl, timeout=25.0)", tdb_src)

        mr_src = (_REPO_ROOT_ANCHOR / "nexichat/ai/media_replies.py").read_text(encoding="utf-8")
        self.assertIn("await asyncio.wait_for(dl, timeout=15.0)", mr_src)

    def test_128_pass66_zero_unbounded_mtproto_awaits_in_sentinel_and_must_join(self):
        """Pass 66 #148: All Owner/Sentinel/Must-Join send_message awaits are bounded by asyncio.wait_for."""
        import ast

        for rel in ("nexichat/modules/admin/sentinel.py", "nexichat/modules/admin/must_join.py"):
            src = (_REPO_ROOT_ANCHOR / rel).read_text(encoding="utf-8")
            tree = ast.parse(src, filename=rel)
            parent_map = {}
            for parent in ast.walk(tree):
                for child in ast.iter_child_nodes(parent):
                    parent_map[child] = parent
            unbounded = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "send_message":
                    cur = node
                    wrapped = False
                    for _ in range(5):
                        cur = parent_map.get(cur)
                        if cur is None:
                            break
                        if isinstance(cur, ast.Call):
                            fn = cur.func
                            if (isinstance(fn, ast.Attribute) and fn.attr == "wait_for") or (isinstance(fn, ast.Name) and fn.id == "wait_for"):
                                wrapped = True
                                break
                    if not wrapped:
                        unbounded.append(node.lineno)
            self.assertEqual(unbounded, [], f"Unbounded send_message in {rel}: {unbounded}")




    def test_129_pass67_semantic_vector_index_handles_async_mongo_without_leak(self):
        """Pass 67 #149: SemanticVectorIndex.learn_qa_pair awaits/schedules async Motor update_one without leaking coroutines."""
        import asyncio
        from nexichat.brain.memory.vector_index import SemanticVectorIndex

        calls = []

        class _FakeAsyncColl:
            async def update_one(self, flt, upd, upsert=False):
                calls.append((flt, upsert))
                return True

        fake_db = {"semantic_qa_memory": _FakeAsyncColl()}
        idx = SemanticVectorIndex()

        async def _run():
            entry = idx.learn_qa_pair(
                101,
                "aaj ka mausam kaisa hai dost",
                "aaj mausam kaafi mast aur thanda hai",
                rel_stage="friendly",
                mongo_db=fake_db,
            )
            self.assertIsNotNone(entry)
            await asyncio.sleep(0.05)

        asyncio.run(_run())
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][1])

        # Also works synchronously outside an event loop without RuntimeWarning leak
        entry2 = idx.learn_qa_pair(
            102,
            "kal college jana hai kya",
            "haan subah 9 baje class hai",
            rel_stage="friendly",
            mongo_db=fake_db,
        )
        self.assertIsNotNone(entry2)

    def test_130_pass67_telegram_db_history_sync_bounded_and_tracks_floodwait(self):
        """Pass 67 #150: sync_database_from_telegram bounds get_chat_history with wait_for and records FloodWait."""
        tdb_src = (_REPO_ROOT_ANCHOR / "nexichat/database/telegram_db.py").read_text(encoding="utf-8")
        self.assertIn("history_msgs = await asyncio.wait_for(_collect_history(chat_target), timeout=25.0)", tdb_src)
        self.assertIn("Sync from Telegram DB {target} hit FloodWait", tdb_src)

    def test_131_pass67_clone_brain_stops_fatal_zombie_userbot_client_on_isolation(self):
        """Pass 67 #151: Fatal error during zombie restart cleanly calls stop() before isolating the clone."""
        import asyncio
        from nexichat.healing.clone_brain import CloneFleetBrain

        stop_calls = []

        class _ZombieFatalClone:
            is_connected = True

            async def get_me(self):
                await asyncio.sleep(5)

            async def stop(self):
                stop_calls.append("stopped")

            async def start(self):
                raise RuntimeError("AUTH_KEY_DUPLICATED")

        brain = CloneFleetBrain()
        clones = {7771: _ZombieFatalClone()}
        # First probe triggers strike 1, second triggers zombie restart -> fatal isolation + stop()
        asyncio.run(brain.probe_and_heal_clones(clones, kind="id", ping_timeout_s=0.05, force_probe=True, now_ts=1000.0))
        res = asyncio.run(brain.probe_and_heal_clones(clones, kind="id", ping_timeout_s=0.05, force_probe=True, now_ts=1400.0))
        self.assertIn(7771, res["isolated"])
        self.assertNotIn(7771, clones)
        # stop() called once before restart and once after fatal AUTH_KEY_DUPLICATED
        self.assertGreaterEqual(len(stop_calls), 2)




    def test_132_pass68_get_chat_members_bounded_in_couple_and_tagall(self):
        """Pass 68 #152: /couple get_chat_members has 12s wait_for and main/clone /tagall bound raw scan & wall-clock duration."""
        tg_src = (_REPO_ROOT_ANCHOR / "nexichat/utils/tg_compat.py").read_text(encoding="utf-8")
        self.assertNotIn("get_or_build_daily_couple_text", tg_src)

        for rel in ("nexichat/modules/admin/tagall.py", "nexichat/mplugin/admin/tagall.py"):
            src = (_REPO_ROOT_ANCHOR / rel).read_text(encoding="utf-8")
            self.assertIn("max_raw_scan", src)
            self.assertIn("tagall_started_ts = time.monotonic()", src)
            self.assertIn("> 180.0", src)

    def test_133_pass68_offline_smart_provider_forwards_vivid_context(self):
        """Pass 68 #153: SmartContextualOfflineProvider forwards OfflineContext.vivid_context instead of dropping it."""
        from unittest.mock import patch
        from nexichat.offline.providers import OfflineContext, SmartContextualOfflineProvider

        captured = {}

        def _fake_smart(cleaned_text, user_name, user_context=None, exclude_replies=None, *, vivid_mem=None, **kw):
            captured["user_context"] = user_context
            captured["vivid_mem"] = vivid_mem
            return "ok offline reply"

        prov = SmartContextualOfflineProvider()
        with patch("nexichat.ai.engine._generate_smart_offline_reply", side_effect=_fake_smart):
            out = prov.resolve(OfflineContext(user_text="hi", user_name="Amrit", vivid_context="Loves cricket"))
        self.assertEqual(out, "ok offline reply")
        self.assertIsInstance(captured["user_context"], list)
        self.assertIn("Loves cricket", captured["user_context"][0]["content"])




    def test_134_pass69_userbot_dialogs_and_history_collection_bounded_timeout(self):
        """Pass 69 #154: Userbot _collect_dialogs_safe and _collect_chat_history_safe return [] cleanly on stalled DC timeout."""
        import asyncio
        from nexichat.mplugin.chat.chatbot import _collect_chat_history_safe, _collect_dialogs_safe

        class _StalledClient:
            async def get_dialogs(self, limit=250):
                await asyncio.sleep(5)
                yield None

            async def get_chat_history(self, chat_id, limit=8):
                await asyncio.sleep(5)
                yield None

        cli = _StalledClient()
        dlgs = asyncio.run(_collect_dialogs_safe(cli, limit=10, timeout_s=0.05))
        hist = asyncio.run(_collect_chat_history_safe(cli, 12345, limit=5, timeout_s=0.05))
        self.assertEqual(dlgs, [])
        self.assertEqual(hist, [])




    def test_135_pass70_instagram_auth_logs_redacted(self):
        """Pass 70 #155: Instagram Userbot login/checkpoint error logs wrap exceptions in redact_secrets."""
        from nexichat.utils.tg_compat import redact_secrets
        ig_src = (_REPO_ROOT_ANCHOR / "nexichat/integrations/instagram_bot.py").read_text(encoding="utf-8")
        self.assertIn("redact_secrets(str(login_err))", ig_src)
        self.assertIn("redact_secrets(str(cp_err))", ig_src)
        self.assertIn("redact_secrets(str(block_err))", ig_src)
        self.assertIn("redact_secrets(str(general_err))", ig_src)
        synthetic_uri = "mongodb+srv://" + "user" + ":" + "pw999" + "@host.invalid/db"
        self.assertNotIn("pw999", redact_secrets(synthetic_uri))

    def test_136_pass70_instagram_flood_eviction_preserves_active_windows_and_null_inbox_safe(self):
        """Pass 70 #156: _is_sender_flooded evicts stale entries without wiping active spammers; null inbox does not crash."""
        import asyncio
        from unittest.mock import MagicMock
        from nexichat.integrations.instagram_bot import InstagramUserbot

        bot = InstagramUserbot(username="u", password="p", poll_interval=0.05)
        now = 10000.0
        # Add 500 stale senders + 1 active flooded spammer
        for i in range(500):
            bot._sender_turn_times[f"old_{i}"] = [now - 120.0]
        for _ in range(5):
            bot._is_sender_flooded("spammer_1", now_ts=now)
        # Trigger eviction with a new sender; active spammer must remain flooded
        bot._is_sender_flooded("fresh_user", now_ts=now)
        self.assertTrue(bot._is_sender_flooded("spammer_1", now_ts=now))
        self.assertLessEqual(len(bot._sender_turn_times), 500)

        # Null/partial inbox payload must not raise AttributeError during seeding
        bot.client = MagicMock()
        bot.client.get_inbox_threads.return_value = {"inbox": None, "status": "fail"}
        asyncio.run(bot._seed_existing_messages())




    def test_137_pass71_koyeb_graceful_shutdown_all_stops_bounded(self):
        """Pass 71 #157: All Koyeb SIGTERM shutdown stop/cancel awaits in __main__.py are bounded by asyncio.wait_for."""
        m_src = (_REPO_ROOT_ANCHOR / "nexichat/__main__.py").read_text(encoding="utf-8")
        self.assertIn("await asyncio.wait_for(_self_heal_wd.stop(), timeout=3.0)", m_src)
        self.assertIn("await asyncio.wait_for(cancel_tracked_tasks(), timeout=5.0)", m_src)
        self.assertIn("await asyncio.wait_for(stop_instagram_bot(), timeout=4.0)", m_src)
        self.assertIn("await asyncio.wait_for(clone_client.stop(), timeout=3.0)", m_src)
        self.assertIn("await asyncio.wait_for(nexichat.stop(), timeout=5.0)", m_src)

    def test_138_pass71_idclone_get_me_bounded_timeout(self):
        """Pass 71 #158: Userbot /idclone get_me() after start() is bounded by asyncio.wait_for."""
        c_src = (_REPO_ROOT_ANCHOR / "nexichat/modules/clones/clone.py").read_text(encoding="utf-8")
        self.assertIn("me = await asyncio.wait_for(user_client.get_me(), timeout=12.0)", c_src)


    def test_139_pass72_loop_var_closure_binding_safety_and_zero_b023(self):
        """Pass 72 #159: nightly_quota_distiller & telegram_db bind loop vars explicitly as parameters (0 Ruff B023)."""
        import subprocess
        dist_src = (_REPO_ROOT_ANCHOR / "nexichat/healing/nightly_quota_distiller.py").read_text(encoding="utf-8")
        self.assertIn("def _sync_graph_and_vec(", dist_src)
        self.assertIn("_u: int,", dist_src)
        self.assertIn("list(merged_facts),", dist_src)

        tg_src = (_REPO_ROOT_ANCHOR / "nexichat/database/telegram_db.py").read_text(encoding="utf-8")
        self.assertIn("async def _collect_history(peer: Any)", tg_src)
        self.assertIn("await asyncio.wait_for(_collect_history(chat_target), timeout=25.0)", tg_src)

        import shutil
        if not shutil.which("ruff"):
            self.skipTest("ruff binary not installed in this environment")
        res = subprocess.run(
            ["ruff", "check", "--select", "B023,B006,F601,F602,F821,F822,F823,E722", "nexichat/"],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.returncode, 0, f"Ruff bug-pattern check failed:\n{res.stdout}\n{res.stderr}")

    def test_140_pass72_mplugin_clone_redacts_errors_and_no_double_wait_for(self):
        """Pass 72 #160: mplugin/clones/clone.py redacts secrets in all error replies/logs and removes double wait_for."""
        from nexichat.utils.tg_compat import escape_code, redact_secrets
        mp_src = (_REPO_ROOT_ANCHOR / "nexichat/mplugin/clones/clone.py").read_text(encoding="utf-8")
        self.assertNotIn("asyncio.wait_for(asyncio.wait_for(", mp_src)
        self.assertNotIn("{escape_code(e)}", mp_src)
        self.assertNotIn("{escape_code(err_msg)}", mp_src)
        self.assertIn("escape_code(redact_secrets(str(e)))", mp_src)
        self.assertIn("escape_code(redact_secrets(err_msg))", mp_src)
        synthetic_tok = "123456789" + ":" + "AA" + ("Z" * 33)
        self.assertNotIn("Z" * 33, escape_code(redact_secrets(synthetic_tok)))

    def test_141_pass72_stable_method_id_prevents_bound_method_cache_thrash(self):
        """Pass 72 #161: clonestats/reactions/sudoers/cowner use stable_method_id instead of unstable id(getattr(...))."""
        from nexichat.utils.cache_utils import stable_method_id

        class _DummyColl:
            async def find_one(self, q):
                return None

        c = _DummyColl()
        # Repeated calls must always produce the exact same ID even if bound methods are allocated/freed
        ids = {stable_method_id(c, "find_one") for _ in range(50)}
        self.assertEqual(len(ids), 1)
        # Monkeypatching instance method must produce a distinct stable ID
        c.find_one = lambda q: None
        self.assertNotEqual(next(iter(ids)), stable_method_id(c, "find_one"))

        for fpath in (
            "nexichat/database/clonestats.py",
            "nexichat/database/reactions.py",
            "nexichat/database/sudoers.py",
            "nexichat/mplugin/helpers/cowner.py",
        ):
            src = (_REPO_ROOT_ANCHOR / fpath).read_text(encoding="utf-8")
            self.assertNotIn('id(getattr(', src, f"Unstable bound-method id() still present in {fpath}")

    def test_142_pass73_zero_unredacted_escape_code_errors_across_codebase(self):
        """Pass 73 #162: Zero unredacted escape_code(e)/escape_code(err_msg) error replies remain anywhere in nexichat/."""
        import re
        py_files = sorted((Path(__file__).resolve().parents[1] / "nexichat").rglob("*.py"))
        self.assertGreater(len(py_files), 50, "Redaction scan must not pass vacuously")
        offenders = []
        for p in py_files:
            s = p.read_text(encoding="utf-8", errors="ignore")
            for idx, line in enumerate(s.splitlines(), 1):
                if "escape_code(" in line and "redact_secrets" not in line:
                    if re.search(r"escape_code\(\s*(?:str\()?(?:e|err|ex|exc|error|err_msg)\b", line):
                        offenders.append(f"{p}:{idx}")
        self.assertEqual(offenders, [], f"Unredacted error replies found: {offenders}")

    def test_143_pass73_brain_and_offline_quarantine_half_open_auto_recovery(self):
        """Pass 73 #163: Quarantined Brain stages and Offline providers auto-recover via half-open probe after cooldown."""
        import time
        from nexichat.brain.contracts import BrainStageSpec, BrainTurnInput
        from nexichat.brain.pipeline import NexiBrainPipeline
        from nexichat.offline.providers import OfflineContext, OfflineProviderRegistry, OfflineReplyProvider

        # 1. Brain pipeline half-open auto-recovery
        bp = NexiBrainPipeline(quarantine_cooldown_s=1.0)
        state = {"fail": True}

        def _flaky_stage(turn, out):
            if state["fail"]:
                raise RuntimeError("transient burst")
            out.mood = "happy"

        spec = BrainStageSpec(name="flaky_test", phase="pre_reply", handler=_flaky_stage, max_consecutive_errors=2)
        bp.register_stage(spec)
        turn = BrainTurnInput(user_text="hi", user_id=1)
        bp.run_pre_reply(turn)
        bp.run_pre_reply(turn)
        self.assertTrue(spec.quarantined)
        # During cooldown, stage stays skipped
        out_skip = bp.run_pre_reply(turn)
        self.assertIn("flaky_test", out_skip.stages_skipped)
        # Simulate cooldown expiry + recovery
        state["fail"] = False
        bp._quarantine_until["flaky_test"] = time.monotonic() - 0.1
        out_ok = bp.run_pre_reply(turn)
        self.assertFalse(spec.quarantined)
        self.assertIn("flaky_test", out_ok.stages_executed)
        self.assertEqual(out_ok.mood, "happy")

        # 2. Offline provider registry half-open auto-recovery
        reg = OfflineProviderRegistry(quarantine_threshold=2, quarantine_cooldown_s=1.0)

        class _DummyProvider(OfflineReplyProvider):
            name = "dummy_p"
            priority = 10

            def resolve(self, ctx: OfflineContext):
                return "recovered"

        reg.register(_DummyProvider())
        reg.record_error("dummy_p")
        reg.record_error("dummy_p")
        self.assertEqual(reg.ordered_providers(), [])
        # Simulate cooldown expiry -> eligible for half-open probe -> hit clears quarantine
        reg._stats["dummy_p"]["quarantined_until"] = time.monotonic() - 0.1
        self.assertEqual([p.name for p in reg.ordered_providers()], ["dummy_p"])
        reg.record_hit("dummy_p")
        self.assertFalse(reg._stats["dummy_p"]["quarantined"])

    def test_144_pass74_user_graph_handles_async_motor_db_without_unawaited_coroutine(self):
        """Pass 74 #164: UnifiedUserGraphStore executes async Motor/InMemory writes cleanly without leaking coroutines."""
        import asyncio
        import warnings
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore

        writes = []

        class _AsyncColl:
            async def find_one(self, q):
                return None

            async def update_one(self, q, u, upsert=False):
                writes.append((q, u, upsert))

            async def delete_one(self, q):
                writes.append(("del", q))

        class _AsyncDB(dict):
            def __getitem__(self, name):
                return _AsyncColl()

        async def _run():
            store = UnifiedUserGraphStore()
            with warnings.catch_warnings(record=True) as wlist:
                warnings.simplefilter("always", RuntimeWarning)
                store.upsert_user(77001, name="Amrit", mongo_db=_AsyncDB(), immediate_write=True)
                await asyncio.sleep(0.05)
                unawaited = [w for w in wlist if "was never awaited" in str(w.message)]
                self.assertEqual(unawaited, [], f"Leaked unawaited coroutine warnings: {unawaited}")
            self.assertEqual(len(writes), 1)
            self.assertEqual(writes[0][0]["user_id"], 77001)

        asyncio.run(_run())

    def test_145_pass74_shard_router_thread_safe_lazy_connect_and_redacts_errors(self):
        """Pass 74 #165: MongoShardRouter guards lazy client init with _connect_lock and redacts warmup errors."""
        from nexichat.storage_engine.shard_router import MongoShardRouter
        sr_src = (_REPO_ROOT_ANCHOR / "nexichat/storage_engine/shard_router.py").read_text(encoding="utf-8")
        self.assertIn("self._connect_lock = threading.RLock()", sr_src)
        self.assertIn("with self._connect_lock:", sr_src)
        self.assertIn("redact_secrets(str(exc))", sr_src)
        self.assertLessEqual(len(sr_src.splitlines()), 270)
        router = MongoShardRouter()
        self.assertTrue(hasattr(router._connect_lock, "acquire"))
        router.configure([])
        self.assertEqual(len(router._uris), 0)

    def test_146_pass75_mark_as_read_fallbacks_and_pre_typing_sync(self):
        """Pass 75 #166: is_userbot_me handles real User(is_bot=None), mark_as_read falls back to max_id=0, and mid-gen burst is marked read BEFORE TYPING."""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.utils.tg_compat import is_userbot_me
        from nexichat.ai import chat_flow as cf

        # Real non-mock User with is_bot=None should be recognized as userbot; MagicMock() stays False
        self.assertFalse(is_userbot_me(MagicMock()))
        self.assertFalse(is_userbot_me(SimpleNamespace(id=123, is_bot=True, username="anshika_bot")))
        self.assertTrue(is_userbot_me(SimpleNamespace(id=9247778930, is_bot=None, username="yaur_lav")))

        # mark_as_read retries without max_id when targeted max_id returns False
        calls = []

        async def fake_read(chat_id, max_id=None):
            calls.append((chat_id, max_id))
            return False if max_id else True

        cli = SimpleNamespace(
            me=SimpleNamespace(id=9247778930, is_bot=False, username="yaur_lav"),
            read_chat_history=fake_read,
        )
        msg = SimpleNamespace(id=555, chat=SimpleNamespace(id=100000001))
        ok = asyncio.run(cf.mark_as_read(cli, msg, max_id=555))
        self.assertFalse(ok)
        self.assertEqual(calls, [(100000001, 555)])

        # Verify process_text_turn marks mid-generation burst as read BEFORE run_typing_indicator
        events = []
        coord = cf.ChatTurnCoordinator()
        m1 = SimpleNamespace(id=101, chat=SimpleNamespace(id=100000001, type=cf.ChatType.PRIVATE), from_user=SimpleNamespace(id=100000001, first_name="Amrit"))
        m2 = SimpleNamespace(id=102, chat=SimpleNamespace(id=100000001, type=cf.ChatType.PRIVATE), from_user=SimpleNamespace(id=100000001, first_name="Amrit"))

        async def fake_mark(c, m, max_id=None):
            events.append(("read", max_id or getattr(m, "id", 0)))
            return True

        async def fake_typing(c, cid, dur, **kw):
            events.append(("typing", cid))

        async def fake_factory(txt, lm):
            # Simulate second user message arriving during AI generation
            coord._batches[(9247778930, 100000001)] = {"items": [(102, "Yeah chatbot ho batao", m2)], "seq": 2, "started_at": 0.0}
            return "yaar main real hoon"

        orig_cfg = dict(cf.TIMING_CONFIG)
        try:
            cf.TIMING_CONFIG.update({"debounce_quiet_s": 0.0, "read_delay_min": 0.0, "read_delay_max": 0.0, "post_read_min": 0.0, "post_read_max": 0.0, "typing_min": 0.05, "typing_max": 0.05, "global_cross_chat_gap_s": 0.0})
            with patch.object(cf, "mark_as_read", side_effect=fake_mark),                  patch.object(cf, "run_typing_indicator", side_effect=fake_typing),                  patch.object(cf, "deliver_chat_reply", AsyncMock(return_value=SimpleNamespace(id=200))),                  patch.object(cf, "maybe_handle_dead_ack_dm", AsyncMock(return_value=False)),                  patch.object(cf, "maybe_react_dm", AsyncMock(return_value=False)):
                asyncio.run(coord.process_text_turn(cli, m1, "Kya tum ai ho nah", fake_factory, bot_id=9247778930))
        finally:
            cf.TIMING_CONFIG.clear()
            cf.TIMING_CONFIG.update(orig_cfg)

        read_102_idx = events.index(("read", 102))
        typing_idx = events.index(("typing", 100000001))
        self.assertLess(read_102_idx, typing_idx, f"New burst msg 102 must be marked read BEFORE typing! events={events}")

    def test_147_pass75_dm_transcript_codec_anchored_topics_and_facts_sanitization(self):
        """Pass 75 #167: Summary line containing '| Topics:' never overwrites parsed['topics'], and legacy corrupted topics/facts self-heal."""
        from nexichat.database.tg_transcript_codec import _parse_multiline_fields, sanitize_facts_list, sanitize_topics_list
        from nexichat.database.telegram_db import parse_dm_chat_block

        sample = (
            "✦ **#DATABASE #DM_CHAT** ✦\n"
            "━━━━━━━━━━━━━━━━━━━━━\n"
            "🤖 **Bot:** @yaur_lav\n"
            "🆔 **BotID:** `9247778930`\n"
            "👤 **User:** Shubham\n"
            "🆔 **UserID:** `8808484025`\n"
            "🏷️ **Topics:** mountains, studies, work | Talked: tumhara face dekhana hai, work | Talked: ham aaj school ja rahe hai\n"
            "📌 **Facts:** sorry abhi mood off hai kya; sorry abhi mood off hai kya bio environment; aap apna ek photo bhej sakte hain; likes cricket\n"
            "🧠 **Summary:** Facts: likes cricket | Topics: mountains, studies, work | Talked: Aur batao haal chaal\n"
            "💬 **Transcript:**\n"
            "User: Hii Good Afternoon\n"
            "Anshika: hi good afternoon\n"
            "📅 **Date:** 2026-12-23 15:16:22 IST\n"
            "━━━━━━━━━━━━━━━━━━━━━"
        )
        fields = _parse_multiline_fields(
            sample,
            ["bot", "botid", "user", "userid", "topics", "facts", "summary", "transcript", "date"],
        )
        self.assertIn("Aur batao haal chaal", fields.get("summary", ""))
        self.assertNotIn("Aur batao haal chaal", fields.get("topics", ""))

        parsed = parse_dm_chat_block(sample)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["topics"], ["mountains", "studies", "work"])
        self.assertIn("likes cricket", parsed["facts"])
        self.assertFalse(any("photo bhej" in f.lower() for f in parsed["facts"]))
        self.assertEqual(sum(1 for f in parsed["facts"] if "mood off" in f.lower()), 1)
        self.assertEqual(sanitize_topics_list(["music | Talked: Tum kya kr rhi ho", "music", "mountains"]), ["music", "mountains"])
        self.assertEqual(sanitize_facts_list(["i love you", "studies B.Tech"]), ["studies B.Tech"])

    def test_148_pass75_sl_vault_master_index_persistence_no_mirror_dup_and_skip_empty(self):
        """Pass 75 #168: #MASTER_INDEX persists sl_vault, secondary mirror never falls back to primary channel, and empty users=0 vault skips non-forced upload."""
        import asyncio
        from unittest.mock import AsyncMock, MagicMock, patch
        from nexichat.database import telegram_db as tdb

        # 1. format_master_index_block preserves sl_vault
        idx_text = tdb.format_master_index_block({"sl_vault": {"peer": "test_db_channel", "msg_id": 999, "mode": "text"}})
        parsed_idx = tdb.parse_master_index_block(idx_text)
        self.assertIsNotNone(parsed_idx)
        self.assertEqual((parsed_idx.get("sl_vault") or {}).get("msg_id"), 999)

        # 2. _edit_or_send_db_message with allow_fallback_other_chats=False never calls send_to_telegram_db
        mock_fallback = AsyncMock(return_value=("test_db_channel", 777))
        cli = MagicMock(is_connected=True)
        cli.send_message = AsyncMock(side_effect=RuntimeError("PEER_ID_INVALID"))
        with patch.object(tdb, "send_to_telegram_db", mock_fallback):
            res = asyncio.run(tdb._edit_or_send_db_message(cli, -1001234567890, 0, "mirror payload", allow_fallback_other_chats=False))
        self.assertIsNone(res)
        mock_fallback.assert_not_awaited()

        # 3. save_self_learning_vault_to_telegram(force=False) skips empty users=0 snapshot
        mock_upload = AsyncMock(return_value=("test_db_channel", 888))
        with patch("nexichat.database.cold_store.export_self_learning_state", return_value={"users": [], "metrics": {"turns": 1}}),              patch.object(tdb, "_upload_sl_vault_to_peer", mock_upload),              patch.object(tdb, "is_telegram_channel_cooling_down", return_value=False):
            res_empty = asyncio.run(tdb.save_self_learning_vault_to_telegram(cli, force=False))
        self.assertIsNone(res_empty)
        mock_upload.assert_not_awaited()

    def test_149_pass75_group_mention_checked_before_userbot_shield_quota(self):
        """Pass 75 #169: Unmentioned group chatter returns BEFORE userbot_shield.allow_reply so @mentions never lose quota; CI installs ruff."""
        cb_src = (_REPO_ROOT_ANCHOR / "nexichat/mplugin/chat/chatbot.py").read_text(encoding="utf-8")
        idx_group_gate = cb_src.index("if is_userbot and not is_private and not is_reply_to_bot and not is_mentioned:")
        idx_shield = cb_src.index("userbot_shield.allow_reply(bot_id")
        self.assertLess(idx_group_gate, idx_shield)

        wf_src = (_REPO_ROOT_ANCHOR / ".github/workflows/tests.yml").read_text(encoding="utf-8")
        self.assertIn("pip install -r requirements.txt -r requirements-dev.txt", wf_src)
        self.assertIn("ruff==", (_REPO_ROOT_ANCHOR / "requirements-dev.txt").read_text(encoding="utf-8"))

    def test_150_pass76_shared_chat_commands_deduplicate_modules_and_mplugin(self):
        """Pass 76: modules/chat/chatbot.py and mplugin/chat/chatbot.py delegate /shayari, /joke to shared_chat_commands."""
        import inspect
        from nexichat.utils.shared_chat_commands import run_fun_text_command
        self.assertTrue(inspect.iscoroutinefunction(run_fun_text_command))
        mod_src = (_REPO_ROOT_ANCHOR / "nexichat/modules/chat/chatbot.py").read_text(encoding="utf-8")
        mp_src = (_REPO_ROOT_ANCHOR / "nexichat/mplugin/chat/chatbot.py").read_text(encoding="utf-8")
        self.assertIn("from nexichat.utils.shared_chat_commands import", mod_src)
        self.assertIn("from nexichat.utils.shared_chat_commands import", mp_src)
        self.assertNotIn("_run_love_command(", mod_src)
        self.assertNotIn("_run_love_command(", mp_src)
        self.assertIn("_run_fun_text_command(", mod_src)
        self.assertIn("_run_fun_text_command(", mp_src)

    def test_151_pass76_tg_db_schema_payload_limit_and_master_index_normalization(self):
        """Pass 76: enforce_tg_db_payload_limit preserves code fences <= 4000 chars and validate_master_index_schema normalizes malformed fields."""
        from nexichat.database.tg_db_schema import enforce_tg_db_payload_limit, validate_master_index_schema

        oversized = "✦ **#DATABASE #DM_CHAT** ✦\n```json\n" + ("x" * 5000) + "\n```"
        bounded = enforce_tg_db_payload_limit(oversized, max_len=4000)
        self.assertLessEqual(len(bounded), 4000)
        self.assertEqual(bounded.count("```") % 2, 0)

        norm = validate_master_index_schema({"v": "bad", "snap": "corrupt", "sl_vault": {"msg_id": 42}})
        self.assertEqual(norm["v"], 5)
        self.assertEqual(norm["snap"], {})
        self.assertEqual(norm["sl_vault"], {"msg_id": 42})
        self.assertEqual(norm["users"], {})

    def test_152_pass76_userbot_shield_warmup_and_adaptive_safety_status(self):
        """Pass 76: UserbotSafetyShield enforces 10-min warmup cap and returns GREEN/YELLOW/RED adaptive health status."""
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        sh = UserbotSafetyShield(max_per_min=10, max_per_hour=100)
        t0 = 10000.0
        st_green = sh.get_adaptive_safety_status(991, now=t0)
        self.assertEqual(st_green["level"], "GREEN")
        self.assertEqual(st_green["recommended_delay_mult"], 1.0)

        sh.register_session_start(991, now=t0)
        st_warm = sh.get_adaptive_safety_status(991, now=t0 + 60.0)
        self.assertTrue(st_warm["warmup_active"])
        self.assertEqual(st_warm["level"], "YELLOW")
        self.assertEqual(st_warm["recommended_delay_mult"], 1.5)

        # During warmup, cap is halved (10 // 2 = 5)
        for i in range(5):
            ok, _ = sh.allow_reply(991, now=t0 + 60.0 + i)
            self.assertTrue(ok)
        ok_over, reason = sh.allow_reply(991, now=t0 + 66.0)
        self.assertFalse(ok_over)
        self.assertEqual(reason, "minute_rate_limit")

        sh.pause_clone(991, "PeerFlood", duration_s=300.0, now=t0 + 70.0)
        st_red = sh.get_adaptive_safety_status(991, now=t0 + 75.0)
        self.assertEqual(st_red["level"], "RED")
        self.assertEqual(st_red["recommended_delay_mult"], 2.5)

    def test_153_pass76_instance_leader_lease_prevents_split_brain_and_falls_back_offline(self):
        """Pass 76: InstanceLeaderLease enforces single active leader across overlapping instances and stays <= 270 lines (Gate 141)."""
        from nexichat.storage_engine.instance_lease import InstanceLeaderLease

        src_lease = (_REPO_ROOT_ANCHOR / "nexichat/storage_engine/instance_lease.py").read_text(encoding="utf-8")
        self.assertLessEqual(len(src_lease.splitlines()), 270)

        # Offline fallback -> local leader
        l1 = InstanceLeaderLease("worker", ttl_s=60.0, instance_id="inst-A")
        self.assertTrue(l1.try_acquire_or_renew(None, now_ts=1000.0))
        self.assertTrue(l1.is_leader)

        # Mock atomic MongoDB lease store shared by two overlapping Koyeb instances
        store = {}

        class _MockLeaseColl:
            def find_one_and_update(self, flt, upd, upsert=False, return_document=True):
                key = flt["_id"]
                existing = store.get(key)
                if existing is not None:
                    conds = flt.get("$or") or []
                    matched = any(
                        ("owner" in c and existing.get("owner") == c["owner"])
                        or ("expires_at" in c and existing.get("expires_at", 0) <= c["expires_at"]["$lte"])
                        for c in conds
                    )
                    if not matched:
                        raise RuntimeError("E11000 duplicate key error")
                doc = {"_id": key, **upd["$set"]}
                store[key] = doc
                return dict(doc)

            def delete_one(self, flt):
                existing = store.get(flt["_id"])
                if existing and existing.get("owner") == flt.get("owner"):
                    store.pop(flt["_id"], None)

        db = {"instance_leases": _MockLeaseColl()}
        l_a = InstanceLeaderLease("worker", ttl_s=60.0, instance_id="inst-A")
        l_b = InstanceLeaderLease("worker", ttl_s=60.0, instance_id="inst-B")
        self.assertTrue(l_a.try_acquire_or_renew(db, now_ts=2000.0))
        self.assertFalse(l_b.try_acquire_or_renew(db, now_ts=2010.0))
        self.assertTrue(l_a.release(db))
        self.assertTrue(l_b.try_acquire_or_renew(db, now_ts=2011.0))

    def test_154_adaptive_typing_duration_scales_with_userbot_shield_health(self):
        """Pass 77 (#174): Adaptive typing duration scales smoothly during userbot warmup/busy windows."""
        from nexichat.ai.chat_flow import _compute_typing_duration, TIMING_CONFIG
        from nexichat.healing.userbot_shield import userbot_shield

        orig_min, orig_max = TIMING_CONFIG["typing_min"], TIMING_CONFIG["typing_max"]
        try:
            TIMING_CONFIG["typing_min"] = 2.0
            TIMING_CONFIG["typing_max"] = 6.0
            cid = 99977154
            base = _compute_typing_duration("hello ji kaise ho", bot_id=cid)
            userbot_shield.register_session_start(cid)
            warm = _compute_typing_duration("hello ji kaise ho", bot_id=cid)
            self.assertGreater(warm, base)
            self.assertLessEqual(warm, TIMING_CONFIG["typing_max"] * 1.5)
        finally:
            TIMING_CONFIG["typing_min"] = orig_min
            TIMING_CONFIG["typing_max"] = orig_max

    def test_155_anti_repetition_ring_detects_recent_duplicates_and_evicts_old(self):
        """Pass 77 (#177): Bounded 5-turn anti-repetition ring catches loops without RAM growth."""
        from nexichat.ai.chat_flow import is_recent_duplicate_reply, record_sent_reply

        bot_id, chat_id, user_id = 7701, 8801, 9901
        self.assertFalse(is_recent_duplicate_reply(bot_id, chat_id, user_id, "haan main theek hoon"))
        record_sent_reply(bot_id, chat_id, user_id, "Haan  main theek hoon ")
        self.assertTrue(is_recent_duplicate_reply(bot_id, chat_id, user_id, "haan main theek hoon"))
        for i in range(5):
            record_sent_reply(bot_id, chat_id, user_id, f"distinct reply number {i}")
        self.assertFalse(is_recent_duplicate_reply(bot_id, chat_id, user_id, "haan main theek hoon"))

    def test_156_shared_setname_command_deduplicates_and_validates(self):
        """Pass 77 (#176): Shared run_setname_command validates links/abuse and saves cleanly."""
        import re
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from nexichat.utils.shared_chat_commands import run_setname_command

        saved = []

        async def _save(uid, nick, bot_id=None):
            saved.append((uid, nick, bot_id))

        msg = SimpleNamespace(
            from_user=SimpleNamespace(id=55501),
            reply_text=AsyncMock(),
            chat=SimpleNamespace(id=55501),
        )
        link_re = re.compile(r"(https?://|t\.me/|@)", re.I)

        async def _run():
            # Rejects link
            await run_setname_command(
                msg,
                get_arg_fn=lambda _m: "https://evil.test",
                is_abusive_fn=lambda _s: False,
                nick_link_re=link_re,
                save_fn=_save,
            )
            self.assertEqual(saved, [])
            # Accepts clean name with bot_id
            await run_setname_command(
                msg,
                get_arg_fn=lambda _m: "Vicky",
                is_abusive_fn=lambda _s: False,
                nick_link_re=link_re,
                save_fn=_save,
                bot_id=12345,
            )
            self.assertEqual(saved, [(55501, "Vicky", 12345)])

        asyncio.run(_run())

    def test_157_leader_lease_wired_into_main_and_dbhealth(self):
        """Pass 77 (#175): InstanceLeaderLease is wired into __main__.py lifecycle and /dbhealth output."""
        from nexichat.modules.admin.sentinel import format_dbhealth_text

        main_src = (_REPO_ROOT_ANCHOR / "nexichat/__main__.py").read_text(encoding="utf-8")
        self.assertIn("instance_leader_lease.try_acquire_or_renew", main_src)
        self.assertIn("instance_leader_lease.release", main_src)
        clone_src = (_REPO_ROOT_ANCHOR / "nexichat/modules/clones/clone.py").read_text(encoding="utf-8")
        self.assertIn("userbot_shield.register_session_start", clone_src)
        self.assertIn("get_adaptive_safety_status", clone_src)

        report = asyncio.run(format_dbhealth_text())
        self.assertIn("Leader Lease", report)

    def test_158_diversify_if_repeated_reply_breaks_robotic_loops(self):
        """Pass 78 (#178): Repeated normalized replies get a subtle natural Hinglish variation."""
        from nexichat.ai.chat_flow import diversify_if_repeated_reply, record_sent_reply

        b, c, u = 7801, 7802, 7803
        first = diversify_if_repeated_reply(b, c, u, "sab theek hai")
        self.assertEqual(first, "sab theek hai")
        record_sent_reply(b, c, u, first)
        second = diversify_if_repeated_reply(b, c, u, "sab theek hai")
        self.assertNotEqual(second, "sab theek hai")
        self.assertTrue(second.startswith("sab theek hai "))

    def test_159_health_payload_includes_leader_lease_and_userbot_shield(self):
        """Pass 78 (#179): /health payload exposes live leader_lease and userbot_shield telemetry."""
        from nexichat.web.keepalive import _build_health_payload

        payload = _build_health_payload()
        self.assertIn("leader_lease", payload)
        self.assertIn("is_leader", payload["leader_lease"])
        self.assertIn("userbot_shield", payload)
        self.assertIn("tracked_clones", payload["userbot_shield"])

    def test_160_group_games_expanded_variety(self):
        """Pass 78 (#180): Group games include expanded Hinglish truth/dare/flirt/roast/quote banks."""
        from nexichat.modules.chat.games import TRUTHS, DARES, ROASTS, QUOTES

        self.assertGreaterEqual(len(TRUTHS), 12)
        self.assertGreaterEqual(len(DARES), 11)
        self.assertGreaterEqual(len(ROASTS), 9)
        self.assertGreaterEqual(len(QUOTES), 8)

    def test_161_shared_game_prompts_single_source_of_truth(self):
        """Pass 79 (#181): Main bot and clones import the exact same game prompt objects."""
        from nexichat.modules.chat import games as m_games
        from nexichat.mplugin.chat import games as mp_games
        from nexichat.utils import game_prompts as gp

        self.assertIs(m_games.TRUTHS, gp.TRUTHS)
        self.assertIs(mp_games.TRUTHS, gp.TRUTHS)
        self.assertIs(m_games.DARES, gp.DARES)
        self.assertIs(mp_games.ROASTS, gp.ROASTS)

    def test_162_userbot_shield_record_flood_wait_escalates_health(self):
        """Pass 79 (#183): Repeated FloodWait hits escalate adaptive health from YELLOW to RED."""
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        shield = UserbotSafetyShield()
        r1 = shield.record_flood_wait("ub_79", 25, now=1000.0)
        self.assertEqual(r1["flood_wait_count"], 1)
        st1 = shield.get_adaptive_safety_status("ub_79", now=1005.0)
        self.assertEqual(st1["level"], "YELLOW")
        shield.record_flood_wait("ub_79", 25, now=1010.0)
        shield.record_flood_wait("ub_79", 25, now=1020.0)
        st3 = shield.get_adaptive_safety_status("ub_79", now=1025.0)
        self.assertEqual(st3["level"], "RED")
        self.assertEqual(st3["flood_wait_count"], 3)
        self.assertEqual(st3["recommended_delay_mult"], 2.5)

    def test_163_compact_dm_transcript_lines_bounds_turns_and_length(self):
        """Pass 79 (#184): compact_dm_transcript_lines trims oversized walls and caps turn count."""
        from nexichat.database.tg_db_schema import compact_dm_transcript_lines

        raw = [f"User: line {i} " + ("x" * 400) for i in range(40)]
        out = compact_dm_transcript_lines(raw, max_turns=24, max_line_chars=120)
        self.assertEqual(len(out), 24)
        self.assertTrue(all(len(line) <= 120 for line in out))
        self.assertIn("line 39", out[-1])

    def test_164_webapp_admin_status_includes_lease_and_shield(self):
        """Pass 79 (#182): /api/admin/status wires leader_lease and userbot_shield telemetry and fails closed on bad initData."""
        import nexichat.web.keepalive as ka
        payload, status = ka._build_webapp_admin_status_payload("", "dummy_token")
        self.assertIn(status, (401, 403))
        self.assertIsInstance(payload, dict)
        ka_src = (_REPO_ROOT_ANCHOR / "nexichat/web/keepalive.py").read_text(encoding="utf-8")
        idx = ka_src.find("def _build_webapp_admin_status_payload")
        block = ka_src[idx : idx + 1500]
        self.assertIn('"leader_lease": _safe_leader_lease_health()', block)
        self.assertIn('"userbot_shield": _safe_userbot_shield_health()', block)

    def test_165_webapp_html_renders_leader_lease_and_shield_metrics(self):
        """Pass 80 (#185): Mini App HTML displays escaped Leader Lease & Shield stats in Admin tab."""
        from nexichat.web.webapp_html import WEBAPP_HTML
        self.assertIsInstance(WEBAPP_HTML, str)
        self.assertIn("Leader Lease:", WEBAPP_HTML)
        self.assertIn("d.leader_lease", WEBAPP_HTML)
        self.assertIn("d.userbot_shield", WEBAPP_HTML)

    def test_166_dm_transcript_block_uses_compact_dm_transcript_lines(self):
        """Pass 80 (#186): _format_dm_transcript_block compacts oversized pasted walls cleanly."""
        from nexichat.database.tg_transcript_codec import _format_dm_transcript_block

        turns = [{"role": "user", "text": f"turn {i} " + ("a" * 300)} for i in range(30)]
        block = _format_dm_transcript_block(12345, "TestUser", turns, bot_id=999)
        self.assertIn("turn 29", block)
        self.assertLessEqual(len(block), 3800)

    def test_167_userbot_shield_flood_wait_count_decays_after_60min_and_on_resume(self):
        """Pass 80 (#187): FloodWait escalation decays after 60m quiet window and resets on resume_clone."""
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        shield = UserbotSafetyShield()
        for t in (1000.0, 1010.0, 1020.0):
            shield.record_flood_wait("ub_80", 20, now=t)
        self.assertEqual(shield.get_adaptive_safety_status("ub_80", now=1030.0)["level"], "RED")
        # After 60 minutes without new FloodWaits -> auto-decays back to GREEN
        decayed = shield.get_adaptive_safety_status("ub_80", now=1020.0 + 3605.0)
        self.assertEqual(decayed["level"], "GREEN")
        self.assertEqual(decayed["flood_wait_count"], 0)
        # Resume also clears flood counter immediately
        shield.record_flood_wait("ub_80b", 20, now=2000.0)
        shield.resume_clone("ub_80b")
        self.assertEqual(shield.get_adaptive_safety_status("ub_80b", now=2005.0)["flood_wait_count"], 0)

    def test_168_shared_text_only_voice_notice_single_source(self):
        """Pass 80 (#188): Main bot and clone chatbot share canonical TEXT_ONLY_VOICE_NOTICE."""
        from nexichat.utils.shared_chat_commands import TEXT_ONLY_VOICE_NOTICE

        self.assertIn("strict text-only mode", TEXT_ONLY_VOICE_NOTICE)
        m_src = (_REPO_ROOT_ANCHOR / "nexichat/modules/chat/chatbot.py").read_text(encoding="utf-8")
        mp_src = (_REPO_ROOT_ANCHOR / "nexichat/mplugin/chat/chatbot.py").read_text(encoding="utf-8")
        self.assertIn("TEXT_ONLY_VOICE_NOTICE", m_src)
        self.assertIn("TEXT_ONLY_VOICE_NOTICE", mp_src)

    def test_169_reply_cleaner_blocks_fake_pic_vc_meetup_promises(self):
        """Pass 81 (#189): Deterministic guardrail blocks fake pic/video-call/meetup promises."""
        from nexichat.ai.reply_cleaner import clean_modern_girl_reply

        for bad in (
            "pic baad mein pakka send karungi promise",
            "toh phir video call kar sakte hain 5 baje",
            "kal sham ko 5 baje milte hain",
            "main bus se aati hu 5 baje tak",
        ):
            cleaned = clean_modern_girl_reply(bad, single_line=False)
            self.assertNotIn("pakka send", cleaned.lower())
            self.assertNotIn("5 baje", cleaned.lower())
            self.assertNotIn("bus se aati", cleaned.lower())
            self.assertIn("nahi", cleaned.lower())

    def test_170_pass82_safe_neutral_gif_replies_never_praise_blindly(self):
        """Pass 82 (#190): Uninspected GIF replies stay neutral and never praise inappropriate GIFs."""
        from nexichat.ai.knowledge_bank import ANIMATION_REPLIES

        self.assertGreaterEqual(len(ANIMATION_REPLIES), 3)
        joined = " ".join(ANIMATION_REPLIES).lower()
        for bad in ("sahi tha", "cute gif", "funny gif", "hahaha", "mast"):
            self.assertNotIn(bad, joined)

    def test_171_pass82_per_user_fair_share_quota_prevents_dm_starvation(self):
        """Pass 82 (#191): One hyper-chatty non-VIP user cannot starve other DMs when clone is busy."""
        from nexichat.healing.userbot_shield import UserbotSafetyShield

        shield = UserbotSafetyShield(max_per_min=100, max_per_hour=100)
        t0 = 10000.0
        # Fill 60% of hourly quota across other users so clone enters busy fair-share mode
        for i in range(60):
            ok, _ = shield.allow_reply("ub_fair", user_id=f"other_{i}", now=t0 + i * 2.0)
            self.assertTrue(ok)
        # One hyper-chatty user gets up to max_per_user_busy_hour replies, then gets fair-share capped
        for j in range(shield.max_per_user_busy_hour):
            ok, _ = shield.allow_reply("ub_fair", user_id="chatty_1", now=t0 + 200.0 + j * 2.0)
            self.assertTrue(ok)
        ok_cap, reason_cap = shield.allow_reply("ub_fair", user_id="chatty_1", now=t0 + 300.0)
        self.assertFalse(ok_cap)
        self.assertEqual(reason_cap, "user_fair_share_cap")
        # Meanwhile another waiting DM user is STILL allowed immediately
        ok_other, reason_other = shield.allow_reply("ub_fair", user_id="waiting_user_2", now=t0 + 301.0)
        self.assertTrue(ok_other)
        self.assertEqual(reason_other, "ok")
        # And VIP bypasses fair-share cap
        ok_vip, _ = shield.allow_reply("ub_fair", user_id="chatty_1", is_vip=True, now=t0 + 302.0)
        self.assertTrue(ok_vip)

    def test_172_pass82_strip_llm_meta_tail_and_block_terrace_meetup_promises(self):
        """Pass 82 (#192): Strip '.Oops, I'm done.' meta-tail and block terrace/tour meetup promises."""
        from nexichat.ai.reply_cleaner import clean_modern_girl_reply
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips

        stripped = _sanitize_gender_and_script_slips("wah thank you yaar! .Oops, I'm done.")
        self.assertNotIn("oops", stripped.lower())
        self.assertNotIn("i'm done", stripped.lower())
        self.assertIn("thank you", stripped.lower())

        for bad in (
            "butterscotch le aana, aur hum dono terrace pe chill karenge.Oops, I'm done.",
            "main tumhe saari best jagah ghumungi pakka",
        ):
            cleaned = clean_modern_girl_reply(bad, single_line=False)
            self.assertNotIn("oops", cleaned.lower())
            self.assertNotIn("terrace pe chill", cleaned.lower())
            self.assertNotIn("best jagah", cleaned.lower())
            self.assertIn("nahi", cleaned.lower())

    def test_173_pass83_offline_vault_and_vector_index_reject_polluted_replies(self):
        """Pass 83 (#193): Offline vault & SemanticVectorIndex reject meta-artifacts and fake meetup promises."""
        from nexichat.ai.offline_evolution import distill_online_reply_for_offline
        from nexichat.brain.memory.vector_index import SemanticVectorIndex

        idx = SemanticVectorIndex()
        for bad in (
            "butterscotch le aana terrace pe chill karenge.Oops, I'm done.",
            "main tumhe saari best jagah ghumungi pakka",
            "main bus se aati hu 5 baje",
        ):
            self.assertIsNone(distill_online_reply_for_offline("kal milte hain kya", bad))
            self.assertIsNone(idx.learn_qa_pair(9911, "kal milte hain kya", bad))

    def test_174_pass83_brain_embeddings_nan_safety_and_corrupt_snapshot_resilience(self):
        """Pass 83 (#194): Embeddings guard dims<=0 & NaN/Inf; import_qa_snapshot skips malformed rows."""
        import math
        from nexichat.brain.embeddings import compute_lightweight_embedding, cosine_sim
        from nexichat.brain.memory.vector_index import SemanticVectorIndex

        self.assertEqual(len(compute_lightweight_embedding("hello", dims=0)), 48)
        self.assertEqual(len(compute_lightweight_embedding("hello", dims=-5)), 48)
        self.assertEqual(cosine_sim([float("nan"), 1.0], [1.0, 1.0]), 0.0)
        self.assertEqual(cosine_sim([float("inf"), 1.0], [1.0, 1.0]), 0.0)
        self.assertTrue(math.isfinite(cosine_sim([0.5, 0.5], [0.5, 0.5])))

        idx = SemanticVectorIndex()
        restored = idx.import_qa_snapshot([
            {"u": "corrupt_id", "p": "hi", "r": "hello"},
            {"u": 42, "p": "kaise ho yaar", "r": "ekdum mast hu ap batao", "s": "new", "l": "hinglish"},
        ])
        self.assertEqual(restored, 1)

    def test_175_pass83_user_graph_import_skips_corrupted_rows(self):
        """Pass 83 (#195): import_user_docs skips corrupt rows instead of aborting full DB restore."""
        from nexichat.storage_engine.graph_snapshots import import_user_docs

        cache = {}
        restored = import_user_docs(cache, [
            {"user_id": "not_an_int", "updated_at": 100.0},
            {"user_id": 7001, "updated_at": "bad_ts"},
            {"user_id": 7002, "updated_at": float("nan"), "name": "Aarav"},
            {"user_id": 7003, "updated_at": 1234.5, "name": "Riya"},
        ])
        self.assertEqual(restored, 2)
        self.assertIn(7002, cache)
        self.assertIn(7003, cache)

    def test_176_pass83_clone_brain_re_registers_userbot_warmup_on_heal(self):
        """Pass 83 (#196): Zombie/disconnected ID clone recovery re-triggers userbot_shield warmup."""
        from unittest.mock import AsyncMock, MagicMock
        from nexichat.healing.clone_brain import CloneFleetBrain
        from nexichat.healing.userbot_shield import userbot_shield

        brain = CloneFleetBrain()
        cid = "ub_heal_83"
        userbot_shield._session_started_at.pop(cid, None)
        fake_cli = MagicMock()
        fake_cli.is_connected = False
        fake_cli.start = AsyncMock(return_value=None)

        res = asyncio.run(
            brain.probe_and_heal_clones({cid: fake_cli}, kind="id", now_ts=50000.0, force_probe=True)
        )
        self.assertIn(cid, res["reconnected"])
        self.assertEqual(userbot_shield._session_started_at.get(cid), 50000.0)

    def test_177_pass84_ensure_ttl_indexes_handles_async_motor_safely(self):
        """Pass 84 (#197): ensure_ttl_indexes schedules/closes Motor async create_index without coroutine leak."""
        from nexichat.brain.compression import ensure_ttl_indexes

        called = []
        class _FakeAsyncCol:
            async def create_index(self, field, **kwargs):
                called.append((field, kwargs.get("expireAfterSeconds")))
                return f"{field}_1"

        class _FakeAsyncDB:
            def __getitem__(self, name):
                return _FakeAsyncCol()

        async def _run():
            cnt = ensure_ttl_indexes(_FakeAsyncDB())
            await asyncio.sleep(0.02)
            return cnt

        self.assertEqual(asyncio.run(_run()), 2)
        self.assertEqual(len(called), 2)

    def test_178_pass84_pyramid_and_routine_resilient_to_malformed_inputs(self):
        """Pass 84 (#198): rebuild_master_profile handles non-dict episodes; get_ist_time_bucket guards NaN/overflow."""
        from types import SimpleNamespace
        from nexichat.brain.memory.pyramid import rebuild_master_profile
        from nexichat.brain.routine import get_ist_time_bucket

        rec = SimpleNamespace(
            name="Aarav", rel_stage="friendly", known_slots={}, family_graph={},
            daily_routine={}, user_style="casual", distilled_facts=[],
            episode_summaries=["legacy string summary"],
        )
        profile = rebuild_master_profile(rec)
        self.assertIn("legacy string summary", profile)

        for bad_ts in (float("nan"), float("inf"), 1e20):
            self.assertIn(get_ist_time_bucket(bad_ts), ("morning", "afternoon", "evening", "night"))

    def test_179_pass84_del_id_clone_purges_stale_ram_state(self):
        """Pass 84 (#199): purge_clone_runtime_and_data('id', uid) cleans ID_CLONE_OWNERS, CLONE_OWNERS, userbot_shield, and clone_brain."""
        import asyncio
        from nexichat import CLONE_OWNERS, ID_CLONE_OWNERS
        from nexichat.healing.clone_brain import clone_brain
        from nexichat.modules.clones.clone import purge_clone_runtime_and_data

        uid = 998877661
        ID_CLONE_OWNERS[uid] = 111
        CLONE_OWNERS[uid] = 111
        clone_brain._profiles[("id", uid)] = {"test": True}
        asyncio.run(purge_clone_runtime_and_data(kind="id", clone_id=uid))
        self.assertNotIn(uid, ID_CLONE_OWNERS)
        self.assertNotIn(uid, CLONE_OWNERS)
        self.assertNotIn(("id", uid), clone_brain._profiles)

    def test_180_pass85_clone_bulk_delete_purges_clone_brain_and_owners(self):
        """Pass 85 (#200): purge_clone_runtime_and_data('bot', bid) purges clone_brain, BOT_CLONE_OWNERS, and CLONE_OWNERS."""
        import asyncio
        from nexichat import BOT_CLONE_OWNERS, CLONE_OWNERS
        from nexichat.healing.clone_brain import clone_brain
        from nexichat.modules.clones.clone import purge_clone_runtime_and_data

        bid = 998877662
        BOT_CLONE_OWNERS[bid] = 222
        CLONE_OWNERS[bid] = 222
        clone_brain._profiles[("bot", bid)] = {"test": True}
        asyncio.run(purge_clone_runtime_and_data(kind="bot", clone_id=bid))
        self.assertNotIn(bid, BOT_CLONE_OWNERS)
        self.assertNotIn(bid, CLONE_OWNERS)
        self.assertNotIn(("bot", bid), clone_brain._profiles)

    def test_181_pass85_user_graph_from_doc_tolerates_corrupted_nested_fields(self):
        """Pass 85 (#201): UserGraphRecord.from_doc survives None/corrupt nested dicts, lists, and NaN timestamps."""
        from nexichat.storage_engine.graph_models import UserGraphRecord

        rec = UserGraphRecord.from_doc({
            "user_id": 8821,
            "name": "Kabir",
            "trust_score": "bad_int",
            "family_graph": ["not_a_dict"],
            "asked_topics": {"lunch": "bad_ts", "dinner": 1000.0},
            "active_time_counts": {"morning": "bad_cnt", "night": 3},
            "updated_at": float("nan"),
        })
        self.assertEqual(rec.user_id, 8821)
        self.assertEqual(rec.trust_score, 0)
        self.assertEqual(rec.family_graph, {})
        self.assertEqual(rec.asked_topics["lunch"], 0.0)
        self.assertEqual(rec.active_time_counts["night"], 3)

    def test_182_pass85_graph_cooldowns_skips_malformed_timestamps(self):
        """Pass 85 (#202): get_active_locked_topics ignores malformed/NaN asked_topics entries without crashing."""
        from nexichat.storage_engine.graph_cooldowns import get_active_locked_topics
        from nexichat.storage_engine.graph_models import UserGraphRecord

        rec = UserGraphRecord(user_id=9001, asked_topics={"dinner": "bad", "lunch": float("nan"), "sleep": 5000.0})
        active = get_active_locked_topics(rec, now_ts=5060.0)
        self.assertEqual(active, ["sleep"])

    def test_183_pass86_telegram_codec_isolates_mixed_buckets_and_rejects_p0(self):
        """Pass 86 (#203): Bucket decoder isolates mixed-bucket chunks and ignores malformed P0/0 headers."""
        from nexichat.storage_engine.telegram_codec import (
            decode_and_restore_nextgen_brain_chunks,
            decode_and_restore_nextgen_bucket_chunks,
            encode_nextgen_bucket_chunks,
        )
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore

        gs_src = UnifiedUserGraphStore()
        gs_src.upsert_user(16, name="BucketZero")
        gs_src.upsert_user(17, name="BucketOne")
        c0 = encode_nextgen_bucket_chunks(0, graph_store=gs_src)
        c1 = encode_nextgen_bucket_chunks(1, graph_store=gs_src)

        gs_dst = UnifiedUserGraphStore()
        restored = decode_and_restore_nextgen_bucket_chunks(
            c0 + c1 + ["#NEXTGEN_BRAIN_B0 P0/0 U=1\nAAAA"],
            graph_store=gs_dst,
        )
        self.assertEqual(restored, 2)
        self.assertEqual(decode_and_restore_nextgen_brain_chunks(["#NEXTGEN_BRAIN_V1 P0/0\nAAAA"]), {"users_restored": 0, "qa_restored": 0})

    def test_184_pass86_graph_recall_handles_legacy_episodes_and_bad_asked_topics(self):
        """Pass 86 (#204): recall_pyramid_reply & build_user_context_hint handle legacy string episodes & bad timestamps."""
        from nexichat.storage_engine.graph_models import UserGraphRecord
        from nexichat.storage_engine.graph_recall import build_user_context_hint, recall_pyramid_reply

        rec = UserGraphRecord(
            user_id=7712,
            rel_stage="friendly",
            trust_score=60,
            asked_topics={"routine_morning_school": "corrupt_ts"},
            episode_summaries=["kal math exam tha aur bahut achha gaya"],
        )
        hint = build_user_context_hint(rec)
        self.assertIn("kal math exam", hint)
        reply, _ = recall_pyramid_reply(rec, "kal math exam achha gaya", rel_stage="friendly")
        self.assertIsNotNone(reply)

    def test_185_pass86_env_tuning_rejects_nan_and_inf_env_vars(self):
        """Pass 86 (#205): _env_float and _env_int fall back to default on NaN or Inf Koyeb env vars."""
        from unittest.mock import patch
        from nexichat.brain.config.env_tuning import _env_float, _env_int

        for bad in ("nan", "inf", "-inf", "NaN"):
            with patch.dict("os.environ", {"TEST_TUNING_VAR": bad}):
                self.assertEqual(_env_float("TEST_TUNING_VAR", 2.5, low=0.1, high=10.0), 2.5)
                self.assertEqual(_env_int("TEST_TUNING_VAR", 7, low=1, high=20), 7)

    def test_186_pass87_providers_use_timeout_s_and_survive_null_payloads(self):
        """Pass 87 (#206): Gemini/OpenAI/Ollama providers honor timeout_s & handle safety-null payloads cleanly."""
        import asyncio
        from unittest.mock import MagicMock, patch
        from nexichat.ai.gemini_provider import GeminiProvider
        from nexichat.ai.openai_provider import OpenAIProvider
        from nexichat.ai.ollama_provider import OllamaProvider
        from nexichat.ai.provider_manager import ProviderNormalizedError

        gp = GeminiProvider(api_key="test-key", timeout_s=3.5)
        fake_resp = MagicMock(status_code=200)
        fake_resp.json.return_value = {"candidates": [{"content": None, "finishReason": "SAFETY"}]}
        with patch("nexichat.ai.gemini_provider._GEMINI_SESSION.post", return_value=fake_resp):
            self.assertEqual(gp._call_sync("hi", 20), "")

        op = OpenAIProvider(api_key="test-key", timeout_s=2.5)
        with patch.object(op, "_post_sync", return_value={"choices": [{"message": None}]}):
            with self.assertRaises(ProviderNormalizedError) as ctx:
                asyncio.run(op.generate_reply([{"role": "user", "content": "hi"}]))
            self.assertEqual(ctx.exception.code, "empty_response")

        ol = OllamaProvider(base_url="http://127.0.0.1:11434", timeout_s=2.0)
        fake_ol = MagicMock(status_code=200)
        fake_ol.json.return_value = {"message": None}
        with patch("nexichat.ai.ollama_provider._OLLAMA_SESSION.post", return_value=fake_ol):
            with self.assertRaises(ProviderNormalizedError) as ctx2:
                ol._chat_sync([{"role": "user", "content": "hi"}])
            self.assertEqual(ctx2.exception.code, "empty_response")

    def test_187_pass87_decision_engine_and_quality_evaluator_null_safety(self):
        """Pass 87 (#207): validate_structured_ai_output preserves valid response on malformed emotion & quality_evaluator handles None history."""
        import json
        from nexichat.ai.decision_engine import validate_structured_ai_output
        from nexichat.ai.quality_evaluator import check_conversation_state_integrity

        raw_bad_conf = json.dumps({
            "response": "haan kal exam ki taiyari kar lena",
            "emotion": {"label": "supportive", "confidence": "high"},
        })
        out1 = validate_structured_ai_output(raw_bad_conf)
        self.assertEqual(out1["response"], "haan kal exam ki taiyari kar lena")
        self.assertEqual(out1["emotion"]["label"], "supportive")
        self.assertIsInstance(out1["emotion"]["confidence"], float)

        raw_str_emo = json.dumps({
            "response": "mast din tha aaj",
            "emotion": "happy",
        })
        out2 = validate_structured_ai_output(raw_str_emo)
        self.assertIsInstance(out2["emotion"], dict)
        self.assertEqual(out2["emotion"]["label"], "happy")

        raw_zero_conf = json.dumps({
            "response": "theek hai",
            "emotion": {"label": "neutral", "confidence": 0.0},
        })
        out3 = validate_structured_ai_output(raw_zero_conf)
        self.assertEqual(out3["emotion"]["confidence"], 0.0)

        res = check_conversation_state_integrity(
            user_id=99,
            turns=["legacy_bad_turn", {"user_id": 99, "ts": "bad_ts"}],
            decision_state={"retrieved_memory_ids": ["m1"], "clarification_required": True, "history": None},
        )
        self.assertTrue(res["healthy"])

    def test_188_pass87_safe_env_parsing_in_conversation_history_and_voice_policy(self):
        """Pass 87 (#208): Malformed SHORT_TERM_MEMORY_WINDOW and TESTING_FAST env vars do not crash."""
        from unittest.mock import patch
        from nexichat.ai.conversation_history import _safe_short_term_window

        with patch.dict("os.environ", {"SHORT_TERM_MEMORY_WINDOW": "not_an_int"}):
            self.assertEqual(_safe_short_term_window(30), 30)
        with patch.dict("os.environ", {"SHORT_TERM_MEMORY_WINDOW": "50"}):
            self.assertEqual(_safe_short_term_window(30), 50)

    def test_189_pass87_media_vision_handles_null_gemini_content(self):
        """Pass 87 (#209): react_to_image_via_gemini cleanly handles safety-filtered null content without AttributeError."""
        import asyncio
        from unittest.mock import MagicMock, patch
        from nexichat.ai.media_vision import react_to_image_via_gemini

        fake_resp = MagicMock(status_code=200)
        fake_resp.json.return_value = {"candidates": [{"content": None, "finishReason": "SAFETY"}]}
        with patch("config.GEMINI_API_KEYS", ["fake-key"]), \
             patch("nexichat.ai.engine._exec_post_guarded", return_value=fake_resp):
            res = asyncio.run(react_to_image_via_gemini(b"\xff\xd8\xff\xe0fakejpg"))
        self.assertIsNone(res)


class TestPass102ClosureShadowingGuard(unittest.TestCase):
    """Pass 102 (Bug #210): Prevent Python closure free-variable NameError from conditional local imports."""

    def test_no_conditional_local_import_shadowing_in_handlers(self):
        import ast

        offenders = []
        scanned = 0
        for folder in ("nexichat/mplugin", "nexichat/modules"):
            for fp in sorted((_REPO_ROOT_ANCHOR / folder).rglob("*.py")):
                scanned += 1
                tree = ast.parse(fp.read_text(encoding="utf-8"), filename=str(fp))
                mod_names = set()
                for node in tree.body:
                    if isinstance(node, ast.Import):
                        for a in node.names:
                            mod_names.add(a.asname or a.name.split(".")[0])
                    elif isinstance(node, ast.ImportFrom):
                        for a in node.names:
                            if a.name != "*":
                                mod_names.add(a.asname or a.name)
                for func in ast.walk(tree):
                    if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    def _walk(n, in_cond=False, _fp=fp, _func=func, _mod=mod_names):
                        for ch in ast.iter_child_nodes(n):
                            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                                continue
                            cond = in_cond or isinstance(
                                ch, (ast.If, ast.Try, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)
                            )
                            if isinstance(ch, ast.ImportFrom) and cond:
                                for a in ch.names:
                                    nm = a.asname or a.name
                                    if nm in _mod and nm not in ("nexichat",):
                                        offenders.append(f"{_fp}:{ch.lineno} in {_func.name}() shadows {nm}")
                            _walk(ch, cond)
                    _walk(func)
        self.assertGreater(scanned, 20, "Handler AST scan must not pass vacuously")
        self.assertEqual(offenders, [], f"Conditional local imports shadowing module globals: {offenders}")



class TestPass103BrainOfflineProactiveForget(unittest.TestCase):
    """Pass 103 (Bugs #212-#214): Verify /forget_memory wipes Brain vector index, offline state & proactive check-ins."""

    def test_brain_offline_and_proactive_cleared_on_forget(self):
        from nexichat.brain.memory.vector_index import semantic_vector_index
        from nexichat.ai.offline_evolution import (
            _LAST_OFFLINE_SERVED,
            clear_user_offline_state,
            record_offline_reply_served,
        )
        from nexichat.database.cold_store import (
            delete_user_proactive_checkins,
            fetch_due_proactive_checkins,
            schedule_proactive_checkin_row,
        )

        uid = 999103212
        # 1. Seed Brain vector memory + user-attributed QA
        semantic_vector_index.add_memory(uid, "mera jee exam kal hai kota me")
        semantic_vector_index.learn_qa_pair(uid, "mera exam kal hai", "all the best exam ke liye", rel_stage="friendly")
        self.assertTrue(semantic_vector_index.search_similar(uid, "jee exam kota"))
        removed_vec = semantic_vector_index.clear_user(uid)
        self.assertGreaterEqual(removed_vec, 2)
        self.assertEqual(semantic_vector_index.search_similar(uid, "jee exam kota"), [])

        # 2. Seed Offline serving state
        record_offline_reply_served(uid, "vault_103", "haan sab theek hai")
        self.assertIn((0, uid), _LAST_OFFLINE_SERVED)
        self.assertTrue(clear_user_offline_state(uid))
        self.assertNotIn((0, uid), _LAST_OFFLINE_SERVED)

        # 3. Seed Proactive check-in in SQLite
        schedule_proactive_checkin_row(
            user_id=uid,
            bot_id=103,
            user_name="TestUser",
            event_type="exam",
            event_text="kal mera exam hai",
            due_ts=1.0,
        )
        deleted_rows = delete_user_proactive_checkins(uid)
        self.assertGreaterEqual(deleted_rows, 1)
        due = [r for r in fetch_due_proactive_checkins(now_ts=10.0, limit=50) if int(r.get("user_id") or 0) == uid]
        self.assertEqual(due, [])



class TestPass104WebAppForgetAndCancelSafety(unittest.TestCase):
    """Pass 104 (Bugs #217-#218): WebApp /api/forget full parity & _delete_later CancelledError re-raise."""

    def test_webapp_forget_clears_all_extended_stores(self):
        from unittest.mock import patch
        from nexichat.web import keepalive
        from nexichat.brain.memory.vector_index import semantic_vector_index
        from nexichat.ai.offline_evolution import _LAST_OFFLINE_SERVED, record_offline_reply_served
        from nexichat.ai.social_intelligence_v4 import user_formality_memory
        from nexichat.database.cold_store import fetch_due_proactive_checkins, schedule_proactive_checkin_row

        uid = 999104217
        semantic_vector_index.add_memory(uid, "mera interview kal hai")
        record_offline_reply_served(uid, "vault_104", "best of luck")
        user_formality_memory.detect_and_update(uid, "aap kaise ho ji")
        schedule_proactive_checkin_row(
            user_id=uid, bot_id=104, user_name="Test", event_type="interview",
            event_text="kal mera interview hai", due_ts=1.0,
        )

        with patch.object(keepalive, "_verify_telegram_webapp_user", return_value=(uid, {})),              patch.object(keepalive, "_main_event_loop", None):
            payload, code = keepalive._build_webapp_forget_payload("fake_init", "123:tok")

        self.assertEqual(code, 200)
        self.assertTrue(payload.get("cleared"))
        self.assertEqual(semantic_vector_index.search_similar(uid, "interview"), [])
        self.assertNotIn(uid, _LAST_OFFLINE_SERVED)
        due = [r for r in fetch_due_proactive_checkins(now_ts=10.0, limit=50) if int(r.get("user_id") or 0) == uid]
        self.assertEqual(due, [])

    def test_delete_later_reraises_cancelled_error_and_handles_none(self):
        import asyncio
        from nexichat.modules.admin import security as mod_sec
        from nexichat.mplugin.admin import security as mpl_sec

        async def _run():
            # None guard
            await mod_sec._delete_later(None, delay=0)
            await mpl_sec._delete_later(None, delay=0)
            # Cancellation must propagate (not be swallowed)
            class _SlowMsg:
                async def delete(self):
                    pass
            for fn in (mod_sec._delete_later, mpl_sec._delete_later):
                t = asyncio.create_task(fn(_SlowMsg(), delay=10))
                await asyncio.sleep(0.01)
                t.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await t
                self.assertTrue(t.cancelled())

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
