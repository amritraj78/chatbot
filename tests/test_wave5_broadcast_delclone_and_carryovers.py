"""
Wave 5 behavioural acceptance tests:
- Carry-overs: C3r3, C4r3, 7r3, 8r3, 9r2 (a)-(h), 10r2, 11r2 (also in Wave 4),
               W4-2r, W4-3r, W4-4r, W4-7r, W4-8r
- Wave 5 Theme: R2-3 + T2-14 (delclone/delidclone/lists DM-only both trees + unified error),
                R2-1 + U2-15 (userbot broadcast shield-routing + -user flag parity),
                U2-6 (sender-scoped broadcast quarantine + legacy bare-int purge).
"""

import asyncio
import os
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import tests.mock_helper  # noqa: F401
from pyrogram.enums import ChatType


class TestWave5BroadcastDelcloneAndCarryovers(unittest.IsolatedAsyncioTestCase):
    # ------------------------------------------------------------------
    # C3r3: Remove bare-MagicMock TESTING trust in scrub_dead_master_index_pointers
    # ------------------------------------------------------------------
    async def test_c3r3_scrub_rejects_bare_magicmock_requires_explicit_owner(self):
        import config
        from nexichat.database import telegram_db as tdb

        bare_mock_msg = MagicMock()
        bare_mock_msg.id = 101
        bare_mock_msg.empty = False
        bare_mock_msg.text = "#USER_MEM\nuser_id: 950001"

        explicit_owner_msg = SimpleNamespace(
            id=102,
            empty=False,
            text="#USER_MEM\nuser_id: 950002",
            from_user=SimpleNamespace(id=7777, is_self=False),
            sender_chat=None,
        )

        orig_state = tdb._MASTER_INDEX_LOAD_STATE
        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        try:
            tdb._MASTER_INDEX_LOAD_STATE = "loaded"
            tdb._MASTER_INDEX_LOC = (-1001, 99)
            tdb._MASTER_INDEX_CACHE = {
                "users": {
                    "950001": {"msg_ids": [101]},
                    "950002": {"msg_ids": [102]},
                }
            }
            fake_cli = MagicMock(is_connected=True, me=SimpleNamespace(id=8888))
            with patch.object(config, "OWNER_ID", 7777), \
                 patch.object(tdb, "fetch_telegram_messages_by_ids", AsyncMock(return_value=[bare_mock_msg, explicit_owner_msg])), \
                 patch.object(tdb.logger, "warning") as mock_warn:
                self.assertFalse(tdb._is_trusted_db_message_sender(bare_mock_msg, client=fake_cli), "C3r3: bare MagicMock must NOT be trusted")
                self.assertTrue(tdb._is_trusted_db_message_sender(explicit_owner_msg, client=fake_cli), "C3r3: explicit OWNER_ID must be trusted")
                await tdb.scrub_dead_master_index_pointers(fake_cli)
            warn_msgs = [" ".join(str(a) for a in c.args) for c in mock_warn.call_args_list]
            self.assertTrue(any("101" in w and "untrusted" in w.lower() for w in warn_msgs), f"C3r3: bare MagicMock must trigger untrusted scrub warning, got: {warn_msgs}")
            self.assertFalse(any("102" in w and "untrusted" in w.lower() for w in warn_msgs), f"C3r3: explicit OWNER_ID must NOT trigger untrusted warning, got: {warn_msgs}")
        finally:
            tdb._MASTER_INDEX_LOAD_STATE = orig_state
            tdb._MASTER_INDEX_CACHE = orig_cache

    # ------------------------------------------------------------------
    # C4r3: _is_floodwait_error only matches real FloodWait; 403/.value is NOT FloodWait
    # ------------------------------------------------------------------
    async def test_c4r3_is_floodwait_error_rejects_403_value_and_no_1h_cooldown(self):
        from nexichat.database import telegram_db as tdb

        class Fake403WithValue(Exception):
            def __init__(self):
                super().__init__("403 FORBIDDEN: bot was kicked")
                self.value = 3600

        from pyrogram.errors import FloodWait as PyrogramFloodWait

        class FakeFloodWait(Exception):
            def __init__(self, value=30):
                super().__init__(f"FLOOD_WAIT_{value}")
                self.value = value

        orig_until = tdb._TG_FLOODWAIT_UNTIL
        try:
            tdb._TG_FLOODWAIT_UNTIL = 0.0
            err403 = Fake403WithValue()
            self.assertFalse(tdb._is_floodwait_error(err403), "C4r4: 403 with .value must NOT be classified as FloodWait")
            self.assertFalse(tdb._is_floodwait_error(FakeFloodWait(3600)), "C4r4: non-Pyrogram class named FloodWait must NOT match")
            noted = tdb._note_telegram_floodwait(err403)
            self.assertFalse(noted)
            self.assertEqual(tdb._TG_FLOODWAIT_UNTIL, 0.0, "C4r4: 403/.value must NOT trigger 1h FloodWait cooldown")

            fw = PyrogramFloodWait(value=30)
            self.assertTrue(tdb._is_floodwait_error(fw), "C4r4: real pyrogram FloodWait must be recognized")
            self.assertTrue(tdb._note_telegram_floodwait(fw))
            self.assertGreater(tdb._TG_FLOODWAIT_UNTIL, time.time() + 20.0)
        finally:
            tdb._TG_FLOODWAIT_UNTIL = orig_until

    # ------------------------------------------------------------------
    # 7r3: Snapshot abort returns None (not False) and offload does not count uploaded
    # ------------------------------------------------------------------
    async def test_7r3_snapshot_abort_returns_none_and_not_counted_uploaded(self):
        from nexichat.database import chatbot as cb, telegram_db as tdb

        fake_cli = MagicMock(is_connected=True)
        with patch.object(tdb, "load_master_index_from_telegram", AsyncMock(return_value={"users": {}})), \
             patch.object(tdb, "get_db_chats", return_value=["-100999"]), \
             patch.object(tdb, "upsert_master_index", AsyncMock(return_value=None)), \
             patch.object(fake_cli, "send_document", AsyncMock(return_value=SimpleNamespace(id=555))):
            res = await tdb.upload_memory_snapshot_to_telegram(fake_cli, {"users": {}})
        self.assertIsNone(res, "7r3: upload_memory_snapshot_to_telegram must return None on abort")

        with patch.object(tdb, "upload_memory_snapshot_to_telegram", AsyncMock(return_value=None)), \
             patch.object(tdb, "flush_master_index_if_dirty", AsyncMock(return_value=True)):
            stats = await cb.offload_ram_to_telegram(fake_cli)
        self.assertFalse(stats.get("snapshot_uploaded"), "7r3: abort returning None must NOT be counted as snapshot_uploaded")

    # ------------------------------------------------------------------
    # 8r3: _has_pending_in_memory_ops attrs + live retry_primary_mongo_boot + update_many $inc
    # ------------------------------------------------------------------
    async def test_8r3_pending_ops_attrs_live_retry_migration_and_update_many_inc(self):
        import nexichat as nx

        mem_db = nx.InMemoryDatabase()
        self.assertFalse(nx._has_pending_in_memory_ops(mem_db))
        coll = mem_db["test_8r3_items"]
        await coll.insert_one({"_id": "row1", "group": "g1", "hits": 1})
        await coll.insert_one({"_id": "row2", "group": "g1", "hits": 2})
        # update_many with $inc without natural key must emit update_many (not ambiguous update_one)
        await coll.update_many({"group": "g1"}, {"$inc": {"hits": 3}})
        self.assertTrue(nx._has_pending_in_memory_ops(mem_db), "8r3: _has_pending_in_memory_ops must detect _cols/_ops")
        ambiguous_one = [op for op in coll._ops if op[0] == "update_one" and op[1] == {"group": "g1"}]
        self.assertEqual(ambiguous_one, [], f"8r3: update_many $inc w/o natural key must not emit ambiguous update_one: {coll._ops}")

        # Live retry_primary_mongo_boot failing -> succeeding migration without hand-appending
        fail_client = MagicMock()
        fail_client.admin.command = AsyncMock(return_value={"ok": 1})
        fail_live_coll = MagicMock()
        fail_live_coll.insert_one = AsyncMock(side_effect=RuntimeError("transient mongo write fail"))
        fail_live_coll.update_one = AsyncMock(side_effect=RuntimeError("transient mongo write fail"))
        fail_live_coll.update_many = AsyncMock(side_effect=RuntimeError("transient mongo write fail"))
        fail_live_db = MagicMock()
        fail_live_db.__getitem__ = MagicMock(return_value=fail_live_coll)
        fail_client.__getitem__ = MagicMock(return_value=fail_live_db)

        ok_client = MagicMock()
        ok_client.admin.command = AsyncMock(return_value={"ok": 1})
        ok_live_coll = MagicMock()
        ok_live_coll.insert_one = AsyncMock(return_value=SimpleNamespace(inserted_id="row1"))
        ok_live_coll.update_one = AsyncMock(return_value=SimpleNamespace(modified_count=1))
        ok_live_coll.update_many = AsyncMock(return_value=SimpleNamespace(modified_count=2))
        ok_live_db = MagicMock()
        ok_live_db.__getitem__ = MagicMock(return_value=ok_live_coll)
        ok_client.__getitem__ = MagicMock(return_value=ok_live_db)

        orig_db = nx.db
        orig_degraded = nx.MONGO_PRIMARY_DEGRADED
        orig_pending = list(nx._PENDING_IN_MEMORY_REPLAYS)
        try:
            nx._PENDING_IN_MEMORY_REPLAYS.clear()
            nx.db = mem_db
            nx.MONGO_PRIMARY_DEGRADED = True

            # 1st live retry: migration fails -> mem_db retained in _PENDING_IN_MEMORY_REPLAYS
            with patch.object(nx, "_probe_primary_mongo_sync", return_value=(1, MagicMock(), fail_client, fail_live_db, MagicMock(), 0.0)), \
                 patch.object(nx, "_rebind_live_mongo_handles", return_value=None), \
                 patch.object(nx, "_setup_primary_mongo_indexes_and_shards", return_value=None):
                ok1 = await nx.retry_primary_mongo_boot(candidate_uris=["mongodb://fake-host/db"])
            self.assertTrue(ok1)
            self.assertEqual(len(nx._PENDING_IN_MEMORY_REPLAYS), 1, "8r3: failed migration must retain mem_db for next retry")

            # 2nd live retry: db is now live -> drains retained mem_db
            nx.db = ok_live_db
            ok2 = await nx.retry_primary_mongo_boot(candidate_uris=["mongodb://fake-host/db"])
            self.assertTrue(ok2)
            self.assertEqual(len(nx._PENDING_IN_MEMORY_REPLAYS), 0, "8r3: succeeding retry must drain retained ops")
            self.assertTrue(ok_live_coll.insert_one.await_count + ok_live_coll.update_one.await_count >= 1)
        finally:
            nx.db = orig_db
            nx.MONGO_PRIMARY_DEGRADED = orig_degraded
            nx._PENDING_IN_MEMORY_REPLAYS.clear()
            nx._PENDING_IN_MEMORY_REPLAYS.extend(orig_pending)

    # ------------------------------------------------------------------
    # 9r2 (a)-(h): Normalization, vivid RAM-hit, log_dm missing-ts, pending replay,
    #              scoped burst cancel, context_analyzer/semantic/self_learning scoping,
    #              Mongo tombstone consult, real receipt counts
    # ------------------------------------------------------------------
    async def test_9r2_forget_residuals_normalization_ram_hit_log_dm_replay_scoping_mongo_counts(self):
        from nexichat.ai import chat_flow as cf, context_analyzer as ca, self_learning as sl, semantic_memory as sm
        from nexichat.brain.memory.vector_index import semantic_vector_index as vi
        from nexichat.database import chatbot as cb, cold_store as cs, store_registry as sr, telegram_db as tdb
        from nexichat.database.pending_message_store import pending_message_store as pms
        from nexichat.storage_engine.user_graph import user_graph_store as ugs

        with tempfile.TemporaryDirectory() as tmpdir:
            cs.set_cold_db_path(os.path.join(tmpdir, "wave5_9r2.db"))
            try:
                uid = 950902
                clone_bid = 777502
                now = time.time()

                # (a) 0 / "0" / "main" normalization in cold tombstones
                cs.record_dm_forget_ts_cold(uid, now, bot_id=0)
                self.assertAlmostEqual(cs.get_dm_forget_ts_cold(uid, bot_id="0"), now, places=2)
                self.assertAlmostEqual(cs.get_dm_forget_ts_cold(uid, bot_id="main"), now, places=2)
                self.assertAlmostEqual(cs.get_dm_forget_ts_cold(uid, bot_id=None), now, places=2)
                self.assertEqual(cs.get_dm_forget_ts_cold(uid, bot_id=clone_bid), 0.0)

                # (b) vivid RAM-hit forget-check suppresses stale RAM entry
                cb._user_vivid_memory[cb._scoped_key(uid, None)] = {
                    "user_id": uid,
                    "name": "GhostRAM",
                    "last_seen": now - 60.0,
                }
                got_vivid = await cb.get_vivid_user_memory(uid, bot_id=None)
                self.assertEqual(got_vivid, {}, "9r2(b): stale RAM vivid hit must be suppressed & evicted on forget")

                # (c) log_dm_chat_to_telegram suppresses missing-ts turns when forgotten
                fake_cli = MagicMock(is_connected=True, send_message=AsyncMock())
                with patch.object(tdb, "get_db_chats", return_value=["-100999"]):
                    posted = await tdb.log_dm_chat_to_telegram(
                        fake_cli, uid, "GhostUser", [{"role": "user", "text": "missing ts secret"}], bot_id=0
                    )
                self.assertIsNone(posted, "9r2(c): missing-ts turns must be suppressed when user is forgotten")
                fake_cli.send_message.assert_not_awaited()

                # (d) pending-batch replay forget-check drops forgotten user batch
                pms.enqueue(conv_key=f"0:{uid}", bot_id=0, chat_id=uid, message_id=501, text="ghost pending")
                replay_called = []
                async def fake_replay_handler(bot_id, chat_id, texts):
                    replay_called.append((bot_id, chat_id, texts))
                replayed_n = await cf.chat_turn_coordinator.replay_recovered_batches(fake_replay_handler)
                self.assertEqual(replayed_n, 0)
                self.assertEqual(replay_called, [], "9r2(d): forgotten user pending batch must not be replayed")

                # (e) bot-scoped RAM burst cancel preserves clone burst + receipt documents global style policy
                main_task = asyncio.create_task(asyncio.sleep(10))
                clone_task = asyncio.create_task(asyncio.sleep(10))
                cf.chat_turn_coordinator._batches[(0, uid)] = {"task": main_task, "items": ["m"]}
                cf.chat_turn_coordinator._batches[(clone_bid, uid)] = {"task": clone_task, "items": ["c"]}
                cancelled_n = cf.chat_turn_coordinator.cancel_user_pending_bursts(uid, bot_id=0)
                self.assertEqual(cancelled_n, 1)
                self.assertNotIn((0, uid), cf.chat_turn_coordinator._batches)
                self.assertIn((clone_bid, uid), cf.chat_turn_coordinator._batches)
                clone_task.cancel()
                cf.chat_turn_coordinator._batches.pop((clone_bid, uid), None)

                # (f) bot-scoped semantic_memory, self_learning, and context_analyzer forwarding
                uid_sc = uid + 10
                sm.record_semantic_turn(uid_sc, "main semantic fact pizza", scope="dm", bot_id=0)
                sm.record_semantic_turn(uid_sc, "clone semantic fact sushi", scope="dm", bot_id=clone_bid)
                sl._get_user_profile(uid_sc, bot_id=0)["positive"] = 2
                sl._get_user_profile(uid_sc, bot_id=clone_bid)["positive"] = 3
                ca.analyze_turn_context(uid_sc, "short reply please", bot_id=clone_bid)

                # (h) real receipt counts for dm_history, vivid_memory, user_graph + clone survival
                await cb.save_dm_message(uid_sc, "user", "dm line 1", user_name="T", bot_id=0, upload_to_channel=False)
                await cb.update_vivid_user_memory(uid_sc, "user", "vivid line 1", user_name="T", bot_id=0)
                ugs.upsert_user(uid_sc, name="T")

                receipt = await sr.forget_user_everywhere_async(uid_sc, bot_id=0)
                self.assertTrue(receipt["ok"])
                self.assertEqual(receipt["retained_by_policy"].get("ephemeral_style_caches"), "cleared_globally_by_user_id")
                self.assertGreaterEqual(receipt["deleted"]["dm_history"], 1)
                self.assertGreaterEqual(receipt["deleted"]["vivid_memory"], 1)
                self.assertGreaterEqual(receipt["deleted"]["user_graph"], 1)

                # Clone semantic_memory & self_learning survived main forget
                clone_sem = cs.fetch_semantic_memory_rows(uid_sc, bot_id=clone_bid)
                main_sem = cs.fetch_semantic_memory_rows(uid_sc, bot_id=0)
                self.assertEqual(main_sem, [])
                self.assertGreaterEqual(len(clone_sem), 1)
                self.assertIn((str(clone_bid), uid_sc), sl._USER_LEARN_PROFILE)
                self.assertNotIn(("main", uid_sc), sl._USER_LEARN_PROFILE)

                # (g) Mongo tombstone consult in QA & self_learning imports via real tg_archive_db (no fake nexichat.mdb)
                uid_mg = uid + 20
                import nexichat as nx
                mem_arch = nx.InMemoryCollection()
                await mem_arch.insert_one({"_meta": "dm_forget", "scope_key": f"main:{uid_mg}", "user_id": uid_mg, "bot_id": "main", "ts": now})
                with patch.object(cb, "tg_archive_db", mem_arch):
                    self.assertGreater(cs.get_dm_forget_ts_sync(uid_mg, bot_id=0), 0.0)
                    imp_qa = vi.import_qa_snapshot([
                        {"p": "mongo forgotten p", "r": "mongo forgotten r", "u": uid_mg, "b": 0, "sc": "dm", "ts": now - 10}
                    ])
                    self.assertEqual(imp_qa, 0, "9r3(g): QA import must consult Mongo tombstone")
                    imp_sl = cs.import_self_learning_state({
                        "contacts": [{"u": uid_mg, "name": "MongoGhost", "ts": now - 10}],
                    })
                    self.assertEqual(imp_sl.get("contacts", 0), 0, "9r3(g): SL import must consult Mongo tombstone")
            finally:
                cs.set_cold_db_path(None)

    # ------------------------------------------------------------------
    # 10r2: Forward bot_id in retrieve_offline_evolved_reply & evaluate_offline_turn_feedback
    # ------------------------------------------------------------------
    async def test_10r2_offline_evolution_clone_bot_id_forwarding_served_and_feedback(self):
        from nexichat.ai import offline_evolution as oe
        from nexichat.database import cold_store as cs

        with tempfile.TemporaryDirectory() as tmpdir:
            cs.set_cold_db_path(os.path.join(tmpdir, "wave5_10r2.db"))
            try:
                uid = 951002
                clone_bid = 444102
                oe._LAST_OFFLINE_SERVED.clear()
                oe.distill_online_reply_for_offline(
                    "kaise ho clone dost",
                    "main ekdam mast hu clone dost tum batao",
                    user_id=uid,
                    bot_id=clone_bid,
                    scope="dm",
                )
                hit = oe.retrieve_evolved_offline_reply(
                    "kaise ho clone dost",
                    user_id=uid,
                    bot_id=clone_bid,
                    scope="dm",
                    record_served=True,
                )
                self.assertIsNotNone(hit)
                self.assertIn((clone_bid, uid), oe._LAST_OFFLINE_SERVED, "10r2: clone-served offline reply must be recorded under clone bot_id")
                self.assertNotIn((0, uid), oe._LAST_OFFLINE_SERVED)

                # Feedback evaluation under clone_bid consumes clone entry
                oe.evaluate_offline_turn_feedback(uid, "nice thank you!", bot_id=clone_bid)
                self.assertNotIn((clone_bid, uid), oe._LAST_OFFLINE_SERVED)
            finally:
                cs.set_cold_db_path(None)

    # ------------------------------------------------------------------
    # W4-2r: Catch-up pre-filter screens ALL unread messages + owner-resume crisis bypass
    # ------------------------------------------------------------------
    async def test_w4_2r_catchup_screens_all_unread_and_owner_resume_crisis_bypass(self):
        from nexichat.mplugin.chat import chatbot as mp_cb

        uid = 954201
        bot_id = 888402
        top_msg = SimpleNamespace(
            id=202,
            text="haan ok",
            caption=None,
            from_user=SimpleNamespace(id=uid, is_bot=False, first_name="U"),
            chat=SimpleNamespace(id=uid, type=ChatType.PRIVATE),
        )
        earlier_crisis_msg = SimpleNamespace(
            id=201,
            text="mujhe suicide karna hai",
            caption=None,
            from_user=SimpleNamespace(id=uid, is_bot=False, first_name="U"),
            chat=SimpleNamespace(id=uid, type=ChatType.PRIVATE),
        )
        dialog = SimpleNamespace(
            chat=SimpleNamespace(id=uid, type=ChatType.PRIVATE),
            unread_messages_count=2,
            top_message=top_msg,
        )

        async def fake_get_dialogs(limit=25):
            yield dialog

        async def fake_get_chat_history(chat_id, limit=6):
            for m in (top_msg, earlier_crisis_msg):
                yield m

        cli = MagicMock(
            is_connected=True,
            me=SimpleNamespace(id=bot_id, is_bot=False, first_name="Anshika"),
            get_dialogs=fake_get_dialogs,
            get_chat_history=fake_get_chat_history,
        )

        crisis_sent = []
        async def fake_deliver(client_arg, message_arg, reply_txt, **kw):
            crisis_sent.append(reply_txt)
            return SimpleNamespace(id=999)

        with patch.object(mp_cb, "safe_get_me", AsyncMock(return_value=cli.me)), \
             patch.object(mp_cb, "is_userbot_me", return_value=True), \
             patch("nexichat.database.cold_store.has_userbot_acl", return_value=True), \
             patch("nexichat.ai.human_realism.is_owner_takeover_active", return_value=True), \
             patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=False)), \
             patch("nexichat.healing.userbot_shield.userbot_shield.is_paused", return_value=(True, "paused", 60)), \
             patch("nexichat.ai.chat_flow.mark_as_read", AsyncMock()), \
             patch("nexichat.ai.chat_flow.deliver_chat_reply", side_effect=fake_deliver):
            await mp_cb.catchup_userbot_unread_dms(cli, initial_delay_s=0.0, delay_between_chats_s=0.0)

        self.assertTrue(crisis_sent, "W4-2r: earlier-message crisis under shield/ignore/disabled must still deliver 14416")
        self.assertIn("14416", crisis_sent[0])

    # ------------------------------------------------------------------
    # W4-3r: Business-DM crisis bypass + group=1 security guard (both trees)
    # ------------------------------------------------------------------
    async def test_w4_3r_business_dm_crisis_bypass_and_group1_security_guard_both_trees(self):
        from nexichat.modules.admin import security as mod_sec
        from nexichat.mplugin.admin import security as mp_sec
        from nexichat.modules.chat import chatbot as mod_cb
        from nexichat.mplugin.chat import chatbot as mp_cb

        uid = 954301
        gid = -100954301

        # 1. Business-DM crisis bypasses should_process_business_message=False in both trees
        for label, cb_mod in (("modules", mod_cb), ("mplugin", mp_cb)):
            biz_msg = SimpleNamespace(
                id=301,
                text="mujhe marna hai",
                caption=None,
                business_connection_id="bc_test_1",
                from_user=SimpleNamespace(id=uid, is_bot=False, first_name="U"),
                chat=SimpleNamespace(id=uid, type=ChatType.PRIVATE),
                outgoing=False,
            )
            cli = MagicMock(me=SimpleNamespace(id=77701, is_bot=True, first_name="Anshika"))
            sent = []
            with patch.object(cb_mod, "safe_get_me", AsyncMock(return_value=cli.me)), \
                 patch.object(cb_mod, "should_process_business_message", AsyncMock(return_value=(False, "disabled"))), \
                 patch("nexichat.ai.chat_flow.send_immediate_crisis_reply", AsyncMock(side_effect=lambda c, m, t, _s=sent, **kw: _s.append(t) or True)):
                biz_fn = getattr(cb_mod, "auto_business_chatbot_listener", None) or cb_mod.auto_clone_business_chatbot_listener
                await biz_fn(cli, biz_msg)
            self.assertTrue(sent, f"W4-3r ({label}): business-DM crisis must bypass should_process_business_message gate")

        # 2. group=1 auto_security_guard must NOT delete or mute crisis message in both trees
        for label, sec_mod in (("modules", mod_sec), ("mplugin", mp_sec)):
            sec_msg = MagicMock()
            sec_msg.id = 302
            sec_msg.text = "https://bad.link mujhe suicide karna hai"
            sec_msg.caption = None
            sec_msg.chat = SimpleNamespace(id=gid, type=ChatType.SUPERGROUP)
            sec_msg.from_user = SimpleNamespace(id=uid, is_bot=False, mention="@u")
            sec_msg.delete = AsyncMock()
            sec_cli = MagicMock(me=SimpleNamespace(id=77701, is_bot=True))
            await sec_mod.auto_security_guard(sec_cli, sec_msg)
            sec_msg.delete.assert_not_awaited()

    # ------------------------------------------------------------------
    # W4-4r: Coordinator-delivered crisis stamped for dedup per (bot, chat, user)
    # ------------------------------------------------------------------
    async def test_w4_4r_coordinator_delivered_crisis_stamped_for_dedup(self):
        from nexichat.ai import chat_flow as cf
        from nexichat.ai.safety_guards import _CRISIS_REPLY_HINGLISH

        uid = 954401
        bot_id = 777404
        cf._last_crisis_reply_ts.clear()
        msg = SimpleNamespace(
            id=401,
            chat=SimpleNamespace(id=uid, type=ChatType.PRIVATE),
            from_user=SimpleNamespace(id=uid, is_bot=False, first_name="U"),
            text="mujhe marna hai",
        )
        with patch.object(cf, "mark_as_read", AsyncMock()), \
             patch.object(cf, "deliver_chat_reply", AsyncMock(return_value=SimpleNamespace(id=999))):
            await cf.chat_turn_coordinator.process_text_turn(
                MagicMock(),
                msg,
                "mujhe marna hai",
                AsyncMock(return_value=_CRISIS_REPLY_HINGLISH),
                bot_id=bot_id,
            )
        self.assertTrue(
            cf.is_crisis_reply_deduped(bot_id=bot_id, chat_id=uid, user_id=uid),
            "W4-4r: coordinator-delivered crisis must be stamped for dedup per (bot, chat, user)",
        )

    # ------------------------------------------------------------------
    # W4-7r: IG shield-paused poll still screens & delivers first crisis once; normal paused
    # ------------------------------------------------------------------
    async def test_w4_7r_ig_shield_paused_polls_and_delivers_crisis_once_blocks_normal(self):
        import nexichat.integrations.instagram_bot as ig_mod
        from nexichat.healing.userbot_shield import userbot_shield as sh

        ig_bot = ig_mod.InstagramUserbot("u", "p", poll_interval=0.02, session_file="cache/test_w4_7r.json")
        ig_cli = MagicMock()
        ig_cli.authenticated_user_id = "99999"
        ig_cli.send_direct_text = MagicMock(return_value={"status": "ok"})
        ig_bot.client = ig_cli
        ig_bot.is_running = True

        empty_in = {"inbox": {"threads": []}}
        mixed_in = {
            "inbox": {
                "threads": [
                    {
                        "thread_id": "t_crisis",
                        "users": [{"pk": 55001, "username": "u1", "full_name": "U1"}],
                        "items": [{"item_id": "ic1", "user_id": 55001, "item_type": "text", "text": "mujhe suicide karna hai"}],
                    },
                    {
                        "thread_id": "t_normal",
                        "users": [{"pk": 55002, "username": "u2", "full_name": "U2"}],
                        "items": [{"item_id": "in1", "user_id": 55002, "item_type": "text", "text": "hello kaise ho"}],
                    },
                ]
            }
        }
        polls = iter([empty_in, mixed_in, mixed_in])
        ig_cli.get_inbox_threads.side_effect = lambda *a, **kw: next(polls, mixed_in)

        mock_ai = AsyncMock(return_value="normal reply")
        with patch.object(sh, "is_paused", return_value=(True, "paused", 60)), \
             patch.object(ig_mod, "generate_conversational_response", mock_ai):
            task = asyncio.create_task(ig_bot.worker_loop())
            for _ in range(30):
                if ig_cli.send_direct_text.call_count >= 1:
                    break
                await asyncio.sleep(0.02)
            ig_bot.is_running = False
            await task

        sent_calls = ig_cli.send_direct_text.call_args_list
        self.assertEqual(len(sent_calls), 1, "W4-7r: only first crisis reply should be sent during IG shield pause")
        self.assertEqual(sent_calls[0].kwargs.get("thread_id"), "t_crisis")
        self.assertIn("14416", sent_calls[0].kwargs.get("text", ""))
        mock_ai.assert_not_awaited()

    # ------------------------------------------------------------------
    # W4-8r: Forwarded caption no trigger; voice >3.5MB & transcribe fail -> owner alert + fallback; video_note
    # ------------------------------------------------------------------
    async def test_w4_8r_forwarded_caption_no_trigger_voice_oversize_fail_and_video_note(self):
        import config
        from nexichat.ai import chat_flow as cf, engine as ai, media_replies as mr

        # 1. Forwarded/third-party caption must NOT trigger crisis
        fwd_msg = SimpleNamespace(
            id=801,
            chat=SimpleNamespace(id=954801, type=ChatType.PRIVATE),
            from_user=SimpleNamespace(id=954801, is_bot=False, first_name="U"),
            photo=SimpleNamespace(file_id="ph1"),
            voice=None,
            audio=None,
            video=None,
            video_note=None,
            animation=None,
            sticker=None,
            caption="I want to kill myself",
            forward_date=int(time.time()),
            forward_origin=SimpleNamespace(type="user"),
        )
        with patch.object(cf, "send_immediate_crisis_reply", AsyncMock(return_value=True)) as mock_cr, \
             patch.object(ai, "generate_photo_vision_reply", AsyncMock(return_value="nice photo")), \
             patch.object(cf, "deliver_chat_reply", AsyncMock(return_value=SimpleNamespace(id=1))):
            await cf.handle_incoming_media_message(
                MagicMock(), fwd_msg, user_id=954801, user_name="U", bot_id=0, raw_text="I want to kill myself"
            )
        mock_cr.assert_not_awaited()

        # 2. Voice >3.5MB -> owner alert + safe fallback naming crisis / 14416
        cli_v = MagicMock(is_connected=True, send_message=AsyncMock())
        big_voice_msg = SimpleNamespace(
            chat=SimpleNamespace(id=954802),
            voice=SimpleNamespace(file_size=4_000_000),
            audio=None,
            video_note=None,
            caption=None,
        )
        with patch.object(config, "OWNER_ID", 7777), \
             patch.object(ai, "get_chatbot_mode", AsyncMock(return_value="ai")), \
             patch.object(ai, "save_dm_message", AsyncMock()):
            rep_big = await mr.generate_voice_note_reply(cli_v, big_voice_msg, "U", user_id=954802)
        self.assertIn("14416", rep_big)
        self.assertIn("crisis", rep_big.lower())
        cli_v.send_message.assert_awaited()
        self.assertEqual(cli_v.send_message.call_args.args[0], 7777)

        # 3. Transcription failure -> owner alert + safe fallback
        cli_f = MagicMock(is_connected=True, send_message=AsyncMock())
        small_v_msg = SimpleNamespace(
            chat=SimpleNamespace(id=954803),
            voice=SimpleNamespace(file_size=12000),
            audio=None,
            video_note=None,
            caption=None,
        )
        with patch.object(config, "OWNER_ID", 7777), \
             patch.object(ai, "get_chatbot_mode", AsyncMock(return_value="ai")), \
             patch.object(ai, "_download_media_bytes_in_memory", AsyncMock(return_value=b"oggbytes")), \
             patch.object(ai, "transcribe_voice_via_groq", AsyncMock(side_effect=RuntimeError("whisper down"))), \
             patch.object(ai, "save_dm_message", AsyncMock()):
            rep_fail = await mr.generate_voice_note_reply(cli_f, small_v_msg, "U", user_id=954803)
        self.assertIn("14416", rep_fail)
        cli_f.send_message.assert_awaited()

        # 4. video_note routes through deliver_voice_turn_reply for crisis screening
        vnote_msg = SimpleNamespace(
            id=804,
            chat=SimpleNamespace(id=954804, type=ChatType.PRIVATE),
            from_user=SimpleNamespace(id=954804, is_bot=False, first_name="U"),
            photo=None,
            voice=None,
            audio=None,
            video=None,
            video_note=SimpleNamespace(file_size=50000),
            animation=None,
            sticker=None,
            caption=None,
        )
        with patch.object(ai, "generate_voice_note_reply", AsyncMock(return_value="screened ok")) as mock_gvn, \
             patch.object(cf, "deliver_video_or_gif_turn", AsyncMock(return_value="ok")) as mock_vt:
            handled = await cf.handle_incoming_media_message(
                MagicMock(), vnote_msg, user_id=954804, user_name="U", bot_id=0
            )
        self.assertTrue(handled)
        mock_gvn.assert_awaited_once()
        mock_vt.assert_awaited_once()

    # ------------------------------------------------------------------
    # R2-3 + T2-14: delclone / delidclone / cloned / idclones / delallclone DM-only both trees + unified error
    # ------------------------------------------------------------------
    async def test_r2_3_and_t2_14_delclone_delidclone_lists_dm_only_both_trees_and_unified_error(self):
        import nexichat.modules.clones.clone as mod_clone
        import nexichat.mplugin.clones.clone as mp_clone

        fake_tok = "123456:FAKE_LEAK_TOKEN_999"
        fake_sess = "FAKE_SESSION_STRING_SECRET_999"

        for label, cmod in (("modules", mod_clone), ("mplugin", mp_clone)):
            # 1. Group delclone with token -> refused, deleted, lookup NEVER called, reply has NO token
            lookup_mock = AsyncMock(side_effect=AssertionError("DB lookup must NEVER run in group"))
            grp_tok_msg = MagicMock()
            grp_tok_msg.chat = SimpleNamespace(id=-100999, type=ChatType.SUPERGROUP)
            grp_tok_msg.from_user = SimpleNamespace(id=777, first_name="U")
            grp_tok_msg.command = ["delclone", fake_tok]
            grp_tok_msg.delete = AsyncMock()
            grp_tok_msg.reply_text = AsyncMock()
            with patch.object(cmod, "clonebotdb", MagicMock(find_one=lookup_mock)):
                await cmod.delete_cloned_bot(MagicMock(), grp_tok_msg)
            grp_tok_msg.delete.assert_awaited_once()
            lookup_mock.assert_not_awaited()
            rep_txt = grp_tok_msg.reply_text.call_args.args[0]
            self.assertNotIn(fake_tok, rep_txt)
            self.assertIn("DM", rep_txt)

            # 2. Group delclone no-arg & numeric -> also refused
            for cmd_args in (["delclone"], ["delclone", "1"]):
                g_msg = MagicMock(
                    chat=SimpleNamespace(id=-100999, type=ChatType.GROUP),
                    from_user=SimpleNamespace(id=777),
                    command=cmd_args,
                    delete=AsyncMock(),
                    reply_text=AsyncMock(),
                )
                with patch.object(cmod, "clonebotdb", MagicMock(find_one=lookup_mock)):
                    await cmod.delete_cloned_bot(MagicMock(), g_msg)
                g_msg.delete.assert_awaited_once()
                lookup_mock.assert_not_awaited()

            # 3. Group delidclone with session -> refused, deleted, lookup NEVER called, reply has NO session
            grp_sess_msg = MagicMock(
                chat=SimpleNamespace(id=-100999, type=ChatType.SUPERGROUP),
                from_user=SimpleNamespace(id=777),
                command=["delidclone", fake_sess],
                delete=AsyncMock(),
                reply_text=AsyncMock(),
            )
            with patch.object(cmod, "cloneuserdb", MagicMock(find_one=lookup_mock)):
                await cmod.del_id_clone_txt(MagicMock(), grp_sess_msg)
            grp_sess_msg.delete.assert_awaited_once()
            lookup_mock.assert_not_awaited()
            self.assertNotIn(fake_sess, grp_sess_msg.reply_text.call_args.args[0])

            # 4. Group /cloned, /idclones, /delallclone, /delallidclone -> all DM-only refused
            for fn_name, cmd_name in (
                ("list_cloned_bots", "cloned"),
                ("list_id_clones", "idclones"),
                ("delete_all_cloned_bots", "delallclone"),
                ("delete_all_user_clones_cmd", "delallidclone"),
            ):
                fn = getattr(cmod, fn_name, None)
                if fn is None:
                    continue
                gm = MagicMock(
                    chat=SimpleNamespace(id=-100999, type=ChatType.SUPERGROUP),
                    from_user=SimpleNamespace(id=int(cmod.OWNER_ID)),
                    command=[cmd_name],
                    delete=AsyncMock(),
                    reply_text=AsyncMock(),
                )
                with patch.object(cmod, "clonebotdb", MagicMock(find=MagicMock(side_effect=AssertionError("no DB in group")))), \
                     patch.object(cmod, "cloneuserdb", MagicMock(find=MagicMock(side_effect=AssertionError("no DB in group")))):
                    await fn(MagicMock(), gm)
                self.assertEqual(gm.reply_text.await_count, 1, f"R2-3 ({label}): {cmd_name} must reply in group")
                self.assertIn("DM", gm.reply_text.call_args.args[0], f"R2-3 ({label}): {cmd_name} must be DM-only")

            # 5. T2-14: Unified error wording in DM for not-found == unauthorized
            status_nf = MagicMock(edit_text=AsyncMock())
            dm_nf = MagicMock(
                chat=SimpleNamespace(id=777, type=ChatType.PRIVATE),
                from_user=SimpleNamespace(id=777),
                command=["delclone", "999999:NOTFOUND_TOK"],
                text="/delclone 999999:NOTFOUND_TOK",
                reply_text=AsyncMock(return_value=status_nf),
            )
            with patch.object(cmod, "clonebotdb", MagicMock(find_one=AsyncMock(return_value=None), find=MagicMock(return_value=SimpleNamespace(to_list=AsyncMock(return_value=[]))))):
                await cmod.delete_cloned_bot(MagicMock(), dm_nf)
            all_nf_texts = [c.args[0] for c in dm_nf.reply_text.call_args_list if c.args] + [c.args[0] for c in status_nf.edit_text.call_args_list if c.args]
            self.assertTrue(
                any("No matching clone found that you are authorized to delete." in t for t in all_nf_texts),
                f"T2-14 ({label}): unified error wording required, got: {all_nf_texts}",
            )

            # 6. DM delete still works for authorized owner
            fake_col = MagicMock()
            fake_col.find_one = AsyncMock(return_value={"token": fake_tok, "bot_id": 55501, "user_id": 777})
            fake_col.find = MagicMock(return_value=SimpleNamespace(to_list=AsyncMock(return_value=[{"token": fake_tok, "bot_id": 55501, "user_id": 777}])))
            fake_col.delete_one = AsyncMock()
            dm_ok = MagicMock(
                chat=SimpleNamespace(id=777, type=ChatType.PRIVATE),
                from_user=SimpleNamespace(id=777),
                command=["delclone", fake_tok],
                text=f"/delclone {fake_tok}",
                reply_text=AsyncMock(return_value=MagicMock(edit_text=AsyncMock())),
            )
            with patch.object(cmod, "clonebotdb", fake_col), \
                 patch.object(cmod, "delete_clone_owner", AsyncMock()):
                await cmod.delete_cloned_bot(MagicMock(), dm_ok)
            fake_col.delete_one.assert_awaited_once()

    # ------------------------------------------------------------------
    # R2-1 + U2-15: Userbot broadcast shield-routed + mplugin -user flag parity + help text
    # ------------------------------------------------------------------
    async def test_r2_1_and_u2_15_userbot_broadcast_shield_and_mplugin_user_flag_parity(self):
        from nexichat.ai import chat_flow as cf
        from nexichat.healing.userbot_shield import userbot_shield as sh
        from nexichat.modules.admin import broadcast as mod_bc
        from nexichat.mplugin.admin import broadcast as mp_bc

        ub_id = 955201
        sh._paused_until.pop(sh._cid(ub_id), None)

        # 1. Quota near-exhausted stops cleanly & reports skipped_by_shield
        allow_calls = [0]
        def fake_allow(bid, **kw):
            allow_calls[0] += 1
            if allow_calls[0] <= 2:
                return True, "ok"
            return False, "hourly_cap_reached"

        stats_q = {}
        sent_targets = []
        async def ok_send(tid):
            sent_targets.append(tid)
            return MagicMock()

        with patch.object(sh, "is_paused", return_value=(False, "", 0)), \
             patch.object(sh, "allow_reply", side_effect=fake_allow):
            sent_n, _, _ = await cf.execute_broadcast_pass(
                [10, 20, 30, 40, 50], ok_send, sender_id=ub_id, shield_bot_id=ub_id, shield_stats=stats_q
            )
        self.assertEqual(sent_n, 2)
        self.assertEqual(sent_targets, [10, 20])
        self.assertEqual(stats_q.get("skipped_by_shield"), 3)
        self.assertTrue(stats_q.get("aborted"))

        # 2. FloodWait mid-pass calls record_flood_wait + pause_clone and aborts remaining
        from pyrogram.errors import FloodWait as _PyroFloodWait
        class FloodWait(_PyroFloodWait):
            def __init__(self, value=45):
                Exception.__init__(self, f"FLOOD_WAIT_{value}")
                self.value = value

        async def fw_send(tid):
            if tid == 20:
                raise FloodWait(45)
            return MagicMock()

        stats_fw = {}
        with patch.object(sh, "is_paused", return_value=(False, "", 0)), \
             patch.object(sh, "allow_reply", return_value=(True, "ok")), \
             patch.object(sh, "record_flood_wait") as mock_rfw, \
             patch.object(sh, "pause_clone") as mock_pc:
            sent_fw, _, _ = await cf.execute_broadcast_pass(
                [10, 20, 30], fw_send, sender_id=ub_id, shield_bot_id=ub_id, shield_stats=stats_fw
            )
        self.assertEqual(sent_fw, 1)
        mock_rfw.assert_called_once()
        mock_pc.assert_called_once()
        self.assertEqual(stats_fw.get("skipped_by_shield"), 1)

        # 3. PEER_FLOOD calls record_safety_event + pause_clone and aborts remaining
        class PeerFlood(Exception):
            pass

        async def pf_send(tid):
            raise PeerFlood("PEER_FLOOD")

        stats_pf = {}
        with patch.object(sh, "is_paused", return_value=(False, "", 0)), \
             patch.object(sh, "allow_reply", return_value=(True, "ok")), \
             patch.object(sh, "record_safety_event") as mock_rse, \
             patch.object(sh, "pause_clone") as mock_pc2:
            sent_pf, _, _ = await cf.execute_broadcast_pass(
                [10, 20, 30], pf_send, sender_id=ub_id, shield_bot_id=ub_id, shield_stats=stats_pf
            )
        self.assertEqual(sent_pf, 0)
        mock_rse.assert_called_once()
        mock_pc2.assert_called_once()
        self.assertEqual(stats_pf.get("skipped_by_shield"), 2)

        # 3b. Real safe_send_message FloodWait(15) (<= 60s) during userbot text broadcast propagates to shield!
        from pyrogram.errors import FloodWait as _RealFloodWait

        ub_fw_sent = []
        async def _ub_send_msg(chat_id, text, **kw):
            if chat_id == 9002:
                raise _RealFloodWait(15)
            ub_fw_sent.append(chat_id)
            return MagicMock(id=501)

        ub_fw_cli = MagicMock(me=SimpleNamespace(id=ub_id, is_bot=False))
        ub_fw_cli.send_message = _ub_send_msg
        ub_fw_msg = MagicMock(
            chat=SimpleNamespace(id=777, type=ChatType.PRIVATE),
            from_user=SimpleNamespace(id=777),
            text="/gcast -user hello world",
            caption=None,
            reply_to_message=None,
        )
        with patch.object(mp_bc, "safe_get_me", AsyncMock(return_value=ub_fw_cli.me)), \
             patch.object(mp_bc, "is_strict_clone_owner", AsyncMock(return_value=True)), \
             patch.object(mp_bc, "get_served_cusers", AsyncMock(return_value=[{"user_id": 9001}, {"user_id": 9002}, {"user_id": 9003}])), \
             patch.object(mp_bc, "safe_reply_text", AsyncMock()), \
             patch.object(sh, "is_paused", return_value=(False, "", 0)), \
             patch.object(sh, "allow_reply", return_value=(True, "ok")), \
             patch.object(sh, "record_flood_wait") as mock_rfw_live, \
             patch.object(sh, "pause_clone") as mock_pc_live:
            await mp_bc.broadcast_message(ub_fw_cli, ub_fw_msg)
        self.assertEqual(ub_fw_sent, [9001], "R2-1: FloodWait(15) through real safe_send_message must abort remaining userbot targets")
        mock_rfw_live.assert_called_once()
        mock_pc_live.assert_called_once()

        # 4. Paused at start refused in mplugin broadcast_message
        ub_cli = MagicMock(me=SimpleNamespace(id=ub_id, is_bot=False))
        ub_msg = MagicMock(
            chat=SimpleNamespace(id=777, type=ChatType.PRIVATE),
            from_user=SimpleNamespace(id=777),
            text="/gcast -user hello world",
            caption=None,
            reply_to_message=None,
        )
        with patch.object(mp_bc, "safe_get_me", AsyncMock(return_value=ub_cli.me)), \
             patch.object(mp_bc, "is_strict_clone_owner", AsyncMock(return_value=True)), \
             patch.object(sh, "is_paused", return_value=(True, "flood", 120)), \
             patch.object(mp_bc, "safe_reply_text", AsyncMock()) as mock_paused_rep, \
             patch.object(mp_bc, "execute_broadcast_pass", AsyncMock()) as mock_ebp:
            await mp_bc.broadcast_message(ub_cli, ub_msg)
        mock_ebp.assert_not_awaited()
        self.assertIn("Shield", mock_paused_rep.call_args.args[1])

        # 5. U2-15: -user alone in mplugin skips groups; help text mentions -group in both trees
        bot_cli = MagicMock(me=SimpleNamespace(id=955202, is_bot=True))
        u_only_msg = MagicMock(
            chat=SimpleNamespace(id=777, type=ChatType.PRIVATE),
            from_user=SimpleNamespace(id=777),
            text="/gcast -user only users please",
            caption=None,
            reply_to_message=None,
        )
        sent_to = []
        async def capture_send(c, tid, txt, **kw):
            sent_to.append(tid)
            return MagicMock()
        with patch.object(mp_bc, "safe_get_me", AsyncMock(return_value=bot_cli.me)), \
             patch.object(mp_bc, "is_strict_clone_owner", AsyncMock(return_value=True)), \
             patch.object(mp_bc, "get_served_cchats", AsyncMock(return_value=[{"chat_id": -100777}])), \
             patch.object(mp_bc, "get_served_cusers", AsyncMock(return_value=[{"user_id": 888111}])), \
             patch.object(mp_bc, "safe_send_message", side_effect=capture_send), \
             patch.object(mp_bc, "safe_reply_text", AsyncMock()):
            await mp_bc.broadcast_message(bot_cli, u_only_msg)
        self.assertEqual(sent_to, [888111], "U2-15: -user alone in mplugin must skip groups")

        # Help text mentions -group in both trees
        for label, bmod in (("modules", mod_bc), ("mplugin", mp_bc)):
            src_txt = await asyncio.to_thread(Path(bmod.__file__).read_text, encoding="utf-8")
            self.assertIn("-group", src_txt, f"U2-15 ({label}): broadcast help text must document -group")

    # ------------------------------------------------------------------
    # U2-6: Sender-scoped quarantine + legacy bare-int purge + sender_id=None skip
    # ------------------------------------------------------------------
    async def test_u2_6_sender_scoped_broadcast_quarantine_and_legacy_purge(self):
        from nexichat.healing import broadcast_evolution as be

        be._TARGET_HEALTH.clear()
        orig_auto = be._BC_AUTO_MODE
        be._BC_AUTO_MODE = True
        try:
            target = -100956001
            sender_a = 11101
            sender_b = 22202
            sender_main = 0

            # 1. Sender A fails target 3x -> A skips target, while main & B still include target
            for _ in range(3):
                be.record_broadcast_target_outcome(target, ok=False, sender_id=sender_a)
            ord_a, skip_a = be.prioritize_broadcast_targets([target], sender_id=sender_a)
            ord_b, skip_b = be.prioritize_broadcast_targets([target], sender_id=sender_b)
            ord_m, skip_m = be.prioritize_broadcast_targets([target], sender_id=sender_main)
            self.assertEqual((ord_a, skip_a), ([], 1))
            self.assertEqual((ord_b, skip_b), ([target], 0))
            self.assertEqual((ord_m, skip_m), ([target], 0))

            # 2. Pre-seeded legacy bare-int global quarantine key -> nobody skips & key is purged
            target2 = -100956002
            be._TARGET_HEALTH[target2] = {"ok": 0, "fail": 5, "streak": 5, "quarantine_until": time.time() + 3600}
            ord_leg, skip_leg = be.prioritize_broadcast_targets([target2], sender_id=sender_b)
            self.assertEqual((ord_leg, skip_leg), ([target2], 0))
            self.assertNotIn(target2, be._TARGET_HEALTH, "U2-6: legacy bare-int key must be purged")

            # 3. sender_id=None pass must NOT create any bare-int keys in _TARGET_HEALTH
            target3 = -100956003
            for _ in range(4):
                be.record_broadcast_target_outcome(target3, ok=False, sender_id=None)
            bare_keys = [k for k in be._TARGET_HEALTH.keys() if not isinstance(k, tuple)]
            self.assertEqual(bare_keys, [], f"U2-6: sender_id=None must never write bare-int keys: {bare_keys}")
        finally:
            be._BC_AUTO_MODE = orig_auto
            be._TARGET_HEALTH.clear()


if __name__ == "__main__":
    unittest.main()
