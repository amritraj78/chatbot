import base64
import hashlib
import json
import os
import sys
import time
import unittest
import zlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

os.environ["TESTING"] = "1"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Ensure pyrogram test stubs are loaded consistently with existing suites
import tests.test_self_heal_and_persona  # noqa: F401, E402


class TestWave1TelegramDbIndexIntegrity(unittest.IsolatedAsyncioTestCase):
    """Live-caller behavioural acceptance tests for Wave 1 (Issues 1–6)."""

    async def test_issue1_n4_1_partial_cache_never_overwrites_pinned_index_and_merges_on_recovery(self):
        import nexichat.database.telegram_db as tdb

        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_loc = tdb._MASTER_INDEX_LOC
        orig_dirty = tdb._MASTER_INDEX_DIRTY
        orig_state = tdb._MASTER_INDEX_LOAD_STATE
        orig_status = tdb._MASTER_INDEX_LOOKUP_STATUS
        orig_fail = tdb._LAST_INDEX_LOOKUP_FAIL
        orig_flush = tdb._LAST_INDEX_FLUSH_TS
        tdb._load_master_index_forgotten()
        tdb._MASTER_INDEX_FORGOTTEN_USERS.pop('9001', None)
        tdb._persist_master_index_forgotten()
        try:
            # Simulate boot with known pinned location but not-yet-loaded remote index
            tdb._MASTER_INDEX_CACHE = {}
            tdb._MASTER_INDEX_LOC = ("-100777", 42)
            tdb._MASTER_INDEX_DIRTY = False
            tdb._MASTER_INDEX_LOAD_STATE = "not_loaded"
            tdb._MASTER_INDEX_LOOKUP_STATUS = "unloaded"
            tdb._LAST_INDEX_LOOKUP_FAIL = 0.0
            tdb._LAST_INDEX_FLUSH_TS = 0.0

            # Live partial write before full load: populates only {"users": {"9001": ...}}
            tdb.record_user_pointer_in_index(9001, "-100777", 501)
            self.assertIn("9001", tdb._MASTER_INDEX_CACHE.get("users", {}))
            self.assertNotEqual(tdb._MASTER_INDEX_LOAD_STATE, "loaded")
            self.assertTrue(tdb._MASTER_INDEX_DIRTY)

            # Remote load fails (network error)
            err_cli = MagicMock(is_connected=True)
            err_cli.get_messages = AsyncMock(side_effect=RuntimeError("tg timeout"))
            edit_mock = AsyncMock(return_value=("-100777", 42))

            with patch.object(tdb, "get_db_chats", return_value=["-100777"]), \
                 patch.object(tdb, "_edit_or_send_db_message", edit_mock):
                res_fail = await tdb.flush_master_index_if_dirty(err_cli, force=True)

            # Must NOT overwrite pinned msg 42; must retain dirty state
            self.assertIsNone(res_fail)
            edit_mock.assert_not_awaited()
            self.assertTrue(tdb._MASTER_INDEX_DIRTY)

            # Now remote load recovers with full signed pinned index
            remote_full = {
                "v": 5,
                "snap": {"peer": "-100777", "msg_id": 100},
                "buckets": {"0": {"peer": "-100777", "msg_id": 200}},
                "sl_vault": {"peer": "-100777", "msg_id": 300, "sha256": "abc123456789"},
                "shards": {"general": {"peer": "-100777", "msg_id": 400}},
                "users": {"1001": {"peer": "-100777", "msg_ids": [11], "ts": 1700000000}},
            }
            signed_block = tdb.format_master_index_block(remote_full)
            pinned_msg = SimpleNamespace(
                id=42,
                empty=False,
                text=signed_block,
                caption=None,
                from_user=SimpleNamespace(id=100000001, is_self=True),
                sender_chat=None,
            )
            ok_cli = MagicMock(is_connected=True)
            ok_cli.get_messages = AsyncMock(return_value=pinned_msg)
            written_texts = []

            async def capture_edit(client, peer, mid, text):
                written_texts.append((peer, mid, text))
                return (peer, mid or 42)

            tdb._LAST_INDEX_LOOKUP_FAIL = 0.0
            with patch.object(tdb, "get_db_chats", return_value=["-100777"]), \
                 patch.object(tdb, "_edit_or_send_db_message", side_effect=capture_edit):
                res_ok = await tdb.flush_master_index_if_dirty(ok_cli, force=True)

            self.assertEqual(res_ok, (-100777, 42))
            self.assertTrue(written_texts)
            parsed_written = tdb.parse_master_index_block(written_texts[-1][2], trusted_sender=True)
            self.assertIsNotNone(parsed_written)
            # All existing sections preserved AND pre-load buffered user 9001 merged
            self.assertEqual(parsed_written["snap"]["msg_id"], 100)
            self.assertEqual(parsed_written["buckets"]["0"]["msg_id"], 200)
            self.assertEqual(parsed_written["sl_vault"]["msg_id"], 300)
            self.assertEqual(parsed_written["shards"]["general"]["msg_id"], 400)
            self.assertIn("1001", parsed_written["users"])
            self.assertIn("9001", parsed_written["users"])
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_LOC = orig_loc
            tdb._MASTER_INDEX_DIRTY = orig_dirty
            tdb._MASTER_INDEX_LOAD_STATE = orig_state
            tdb._MASTER_INDEX_LOOKUP_STATUS = orig_status
            tdb._LAST_INDEX_LOOKUP_FAIL = orig_fail
            tdb._LAST_INDEX_FLUSH_TS = orig_flush

    async def test_issue2_n4_2a_scrub_aborts_on_error_cooldown_and_filters_untrusted(self):
        import nexichat.database.telegram_db as tdb

        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_dirty = tdb._MASTER_INDEX_DIRTY
        orig_cooldown = tdb._TG_FLOODWAIT_UNTIL
        try:
            tdb._MASTER_INDEX_CACHE = {
                "v": 5,
                "users": {
                    "101": {"peer": "-100500", "msg_ids": [10], "ts": 100},
                    "102": {"peer": "-100500", "msg_ids": [20], "ts": 100},
                    "103": {"peer": "-100500", "msg_ids": [30], "ts": 100},
                },
            }
            tdb._MASTER_INDEX_DIRTY = False
            tdb._TG_FLOODWAIT_UNTIL = 0.0

            # (a) Fetch error -> return_none_on_error=True returns None -> 0 removed, not dirty
            err_cli = MagicMock(is_connected=True)
            err_cli.get_messages = AsyncMock(side_effect=RuntimeError("rpc error"))
            removed_err = await tdb.scrub_dead_master_index_pointers(err_cli, max_check=8)
            self.assertEqual(removed_err, 0)
            self.assertFalse(tdb._MASTER_INDEX_DIRTY)
            self.assertEqual(set(tdb._MASTER_INDEX_CACHE["users"].keys()), {"101", "102", "103"})

            # (b) Cooldown active -> 0 removed, not dirty
            tdb._TG_FLOODWAIT_UNTIL = time.time() + 120.0
            removed_cd = await tdb.scrub_dead_master_index_pointers(err_cli, max_check=8)
            self.assertEqual(removed_cd, 0)
            self.assertFalse(tdb._MASTER_INDEX_DIRTY)
            self.assertEqual(set(tdb._MASTER_INDEX_CACHE["users"].keys()), {"101", "102", "103"})

            # (c) Genuine missing (20) + untrusted sender (30) + trusted owner (10)
            tdb._TG_FLOODWAIT_UNTIL = 0.0
            msg_trusted = SimpleNamespace(
                id=10,
                empty=False,
                from_user=SimpleNamespace(id=100000001, is_self=True),
                sender_chat=None,
            )
            msg_empty = SimpleNamespace(id=20, empty=True, from_user=None, sender_chat=None)
            msg_untrusted = SimpleNamespace(
                id=30,
                empty=False,
                from_user=SimpleNamespace(id=999888777, is_self=False),
                sender_chat=None,
            )
            ok_cli = MagicMock(is_connected=True)
            ok_cli.get_messages = AsyncMock(return_value=[msg_trusted, msg_empty, msg_untrusted])
            removed_real = await tdb.scrub_dead_master_index_pointers(ok_cli, max_check=8)
            self.assertEqual(removed_real, 1)
            self.assertTrue(tdb._MASTER_INDEX_DIRTY)
            self.assertEqual(tdb._MASTER_INDEX_CACHE["users"]["101"]["msg_ids"], [10])
            self.assertEqual(tdb._MASTER_INDEX_CACHE["users"]["102"]["msg_ids"], [])
            self.assertEqual(tdb._MASTER_INDEX_CACHE["users"]["103"]["msg_ids"], [30])
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_DIRTY = orig_dirty
            tdb._TG_FLOODWAIT_UNTIL = orig_cooldown

    async def test_issue3_n4_2b_trusted_sender_blocks_bypasses_in_live_restore(self):
        import config
        import nexichat.database.telegram_db as tdb

        orig_owner = getattr(config, "OWNER_ID", 0)
        orig_token = getattr(config, "BOT_TOKEN", None)
        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_loc = tdb._MASTER_INDEX_LOC
        orig_state = tdb._MASTER_INDEX_LOAD_STATE
        orig_status = tdb._MASTER_INDEX_LOOKUP_STATUS
        try:
            orig_env_tok = os.environ.get("BOT_TOKEN")
            os.environ["BOT_TOKEN"] = "5550001:AAFakeTestTokenForWave1"
            config.OWNER_ID = 7770001
            config.BOT_TOKEN = "5550001:AAFakeTestTokenForWave1"
            valid_block = tdb.format_master_index_block({"v": 5, "snap": {"peer": "-100888999", "msg_id": 55}})

            async def run_load_with_pinned(pinned_msg, cli):
                tdb._MASTER_INDEX_CACHE = {}
                tdb._MASTER_INDEX_LOC = (None, 0)
                tdb._MASTER_INDEX_LOAD_STATE = "not_loaded"
                tdb._MASTER_INDEX_LOOKUP_STATUS = "unloaded"
                tdb._LAST_INDEX_LOOKUP_FAIL = 0.0
                cli.is_connected = True
                cli.get_messages = AsyncMock(return_value=pinned_msg)
                with patch.object(tdb, "get_db_chats", return_value=["-100888999", "@dbchan"]), \
                     patch.object(tdb, "upsert_master_index", AsyncMock(return_value=None)):
                    return await tdb.load_master_index_from_telegram(cli, force=True)

            # 1. Username-only sender_chat (mismatched numeric ID) -> REJECTED
            spoof_username = SimpleNamespace(
                id=10, empty=False, text=valid_block, caption=None, from_user=None,
                sender_chat=SimpleNamespace(id=-100999111, username="dbchan", type="channel"),
                chat=SimpleNamespace(id=-100999111, type="channel"),
            )
            self.assertIsNone(await run_load_with_pinned(spoof_username, MagicMock()))

            # 2. Supergroup sender_chat even with matching numeric ID -> REJECTED
            spoof_supergroup = SimpleNamespace(
                id=11, empty=False, text=valid_block, caption=None, from_user=None,
                sender_chat=SimpleNamespace(id=-100888999, username="dbchan", type="supergroup"),
                chat=SimpleNamespace(id=-100888999, type="supergroup"),
            )
            self.assertIsNone(await run_load_with_pinned(spoof_supergroup, MagicMock()))

            # 3. Clone sender + clone client.me.id -> REJECTED
            clone_cli = MagicMock(me=SimpleNamespace(id=6660002))
            clone_msg = SimpleNamespace(
                id=12, empty=False, text=valid_block, caption=None,
                from_user=SimpleNamespace(id=6660002, is_self=True),
                sender_chat=None,
            )
            self.assertIsNone(await run_load_with_pinned(clone_msg, clone_cli))

            # 4. Arbitrary userbot is_self=True -> REJECTED
            arb_cli = MagicMock(me=SimpleNamespace(id=8880003))
            arb_msg = SimpleNamespace(
                id=13, empty=False, text=valid_block, caption=None,
                from_user=SimpleNamespace(id=8880003, is_self=True),
                sender_chat=None,
            )
            self.assertIsNone(await run_load_with_pinned(arb_msg, arb_cli))

            # 5. Main bot-authored message fetched via owner userbot -> ACCEPTED
            owner_cli = MagicMock(me=SimpleNamespace(id=7770001))
            main_bot_msg = SimpleNamespace(
                id=14, empty=False, text=valid_block, caption=None,
                from_user=SimpleNamespace(id=5550001, is_self=False),
                sender_chat=None,
            )
            loaded_bot = await run_load_with_pinned(main_bot_msg, owner_cli)
            self.assertIsNotNone(loaded_bot)
            self.assertEqual(loaded_bot["snap"]["msg_id"], 55)

            # 6. Genuine configured DB channel post (matching numeric ID + channel type) -> ACCEPTED
            chan_msg = SimpleNamespace(
                id=15, empty=False, text=valid_block, caption=None, from_user=None,
                sender_chat=SimpleNamespace(id=-100888999, username="dbchan", type="channel"),
                chat=SimpleNamespace(id=-100888999, type="channel"),
            )
            loaded_chan = await run_load_with_pinned(chan_msg, owner_cli)
            self.assertIsNotNone(loaded_chan)
            self.assertEqual(loaded_chan["snap"]["msg_id"], 55)
        finally:
            if orig_env_tok is None:
                os.environ.pop("BOT_TOKEN", None)
            else:
                os.environ["BOT_TOKEN"] = orig_env_tok
            config.OWNER_ID = orig_owner
            config.BOT_TOKEN = orig_token
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_LOC = orig_loc
            tdb._MASTER_INDEX_LOAD_STATE = orig_state
            tdb._MASTER_INDEX_LOOKUP_STATUS = orig_status

    async def test_issue4_reg110_3_spill_pointer_live_dm_recall_forget_and_cold_store_safety(self):
        from nexichat.database import chatbot as cb_db
        from nexichat.database import cold_store as cs
        from nexichat.database import store_registry as sr
        from nexichat.database import telegram_db as tdb

        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_spill = dict(tdb._MASTER_INDEX_EVICTED_USERS)
        orig_spill_dirty = tdb._MASTER_INDEX_SPILL_DIRTY
        try:
            cs.clear_cold_store(preserve_tg_index_meta=False, confirm="CONFIRM_DESTROY_TG_INDEX_META")
            tdb._MASTER_INDEX_EVICTED_USERS.clear()
            tdb._MASTER_INDEX_SPILL_DIRTY = False

            # Build >250 users so oldest user 424242 evicts to spill on format_master_index_block
            users_map = {
                "424242": {"peer": "-100321", "msg_ids": [777], "ts": 1000},
            }
            for i in range(260):
                users_map[str(500000 + i)] = {"peer": "-100321", "msg_ids": [800 + i], "ts": 2000 + i}
            tdb._MASTER_INDEX_CACHE = {"v": 5, "users": users_map}
            _ = tdb.format_master_index_block(tdb._MASTER_INDEX_CACHE)

            # User 424242 must be in spill and persisted to cold_store
            self.assertIn("424242", tdb._MASTER_INDEX_EVICTED_USERS)
            self.assertFalse(tdb._MASTER_INDEX_SPILL_DIRTY)

            # clear_cold_store() default preserves master_index_spill_users & nextgen_bucket_manifest
            cs.save_evolution_meta("nextgen_bucket_manifest", {"v": 2, "tb": 16, "buckets": {}})
            cs.clear_cold_store()
            self.assertIsNotNone(cs.load_evolution_meta("master_index_spill_users"))
            self.assertIsNotNone(cs.load_evolution_meta("nextgen_bucket_manifest"))

            # Simulate restart: clear RAM cache & RAM spill
            tdb._MASTER_INDEX_CACHE = {"v": 5, "users": {}}
            tdb._MASTER_INDEX_EVICTED_USERS.clear()

            # Live DM recall in chatbot.py must find user 424242 via spill pointer
            dm_msg = SimpleNamespace(
                id=777,
                empty=False,
                text=(
                    "✦ #DATABASE #DM_CHAT ✦\n"
                    "UserID: 424242\n"
                    "Transcript:\n"
                    "User: hello from spill\n"
                    "Bot: recalled cleanly"
                ),
                caption=None,
                from_user=SimpleNamespace(id=100000001, is_self=True),
                sender_chat=None,
            )
            fake_cli = MagicMock(is_connected=True)
            fake_cli.get_messages = AsyncMock(return_value=[dm_msg])

            with patch.object(tdb, "load_master_index_from_telegram", AsyncMock(return_value=tdb._MASTER_INDEX_CACHE)), \
                 patch.object(tdb, "fetch_telegram_messages_by_ids", AsyncMock(return_value=[dm_msg])):
                recalled = await cb_db.recall_dm_from_telegram_channel(424242, limit=5, client=fake_cli)

            self.assertTrue(any("hello from spill" in str(m) for m in recalled))

            # Persist failure must keep _MASTER_INDEX_SPILL_DIRTY=True
            with patch.object(cs, "save_evolution_meta", return_value=False):
                tdb._record_master_index_spill_entries({"999999": {"peer": "-100321", "msg_ids": [999], "ts": 5000}})
            self.assertTrue(tdb._MASTER_INDEX_SPILL_DIRTY)

            # Live /forget path (forget_user_everywhere) removes spill pointer cleanly
            await sr.forget_user_everywhere_async(424242)
            self.assertIsNone(tdb.get_master_index_user_pointer(424242))
            self.assertNotIn("424242", tdb._MASTER_INDEX_EVICTED_USERS)
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_EVICTED_USERS.clear()
            tdb._MASTER_INDEX_EVICTED_USERS.update(orig_spill)
            tdb._MASTER_INDEX_SPILL_DIRTY = orig_spill_dirty

    async def test_issue5_u4_4_manifest_crash_safety_rollback_and_live_restore(self):
        from nexichat.database import cold_store as cs
        from nexichat.database import nextgen_storage as ngs
        from nexichat.database import telegram_db as tdb
        from nexichat.framework.storage_failover import storage_coordinator

        orig_manifest = dict(tdb._NEXTGEN_BUCKET_MANIFEST)
        orig_loaded = tdb._NEXTGEN_MANIFEST_LOADED
        uid = 12345
        target_bucket = uid % 16
        try:
            cs.clear_cold_store(preserve_tg_index_meta=False, confirm="CONFIRM_DESTROY_TG_INDEX_META")
            tdb._NEXTGEN_BUCKET_MANIFEST = {}
            tdb._NEXTGEN_MANIFEST_LOADED = True
            ngs.user_graph_store.clear_user(uid)
            ngs.user_graph_store.record_interaction_signal(
                uid, user_text="chai piyo aaj shaam ko", user_name="Amrit"
            )

            sent_messages = {}
            mid_seq = [100]

            async def fake_edit_or_send(client, peer, mid, text):
                mid_seq[0] += 1
                new_mid = mid_seq[0]
                sent_messages[(str(peer), new_mid)] = text
                return (peer, new_mid)

            delete_mock = AsyncMock(return_value=0)
            cli = MagicMock(is_connected=True)

            # Generation 1 save succeeds
            with patch.object(storage_coordinator.tg_failover, "select_active_target", return_value=("primary", "-100666")), \
                 patch.object(tdb, "_edit_or_send_db_message", side_effect=fake_edit_or_send), \
                 patch.object(tdb, "delete_telegram_messages_safe", delete_mock), \
                 patch.object(tdb, "upsert_master_index", AsyncMock(return_value=("-100666", 1))):
                res1 = await tdb.save_nextgen_brain_to_telegram(cli, force=True)

            self.assertGreaterEqual(res1["buckets_saved"], 1)
            self.assertIn(target_bucket, tdb._NEXTGEN_BUCKET_MANIFEST)
            gen1_entry = dict(tdb._NEXTGEN_BUCKET_MANIFEST[target_bucket])
            gen1_mids = list(gen1_entry["msg_ids"])
            self.assertTrue(gen1_mids)
            # Manifest gen_hex and hash must match chunk header G= and H=
            chunk0_hdr = sent_messages[("-100666", gen1_mids[0])].splitlines()[0]
            self.assertIn(f"G={gen1_entry['gen_hex']}", chunk0_hdr)
            self.assertIn(f"H={gen1_entry['hash']}", chunk0_hdr)

            # Generation 2: force manifest persist failure -> old Gen 1 MUST NOT be deleted,
            # RAM manifest MUST roll back to Gen 1, and bucket MUST stay dirty
            ngs.user_graph_store.record_interaction_signal(
                uid, user_text="second turn update", user_name="Amrit"
            )
            delete_mock.reset_mock()
            with patch.object(storage_coordinator.tg_failover, "select_active_target", return_value=("primary", "-100666")), \
                 patch.object(tdb, "_edit_or_send_db_message", side_effect=fake_edit_or_send), \
                 patch.object(tdb, "delete_telegram_messages_safe", delete_mock), \
                 patch.object(cs, "save_evolution_meta", return_value=False), \
                 patch.object(tdb, "upsert_master_index", AsyncMock(return_value=("-100666", 1))):
                res2 = await tdb.save_nextgen_brain_to_telegram(cli, force=True)

            self.assertEqual(res2["buckets_saved"], 0)
            delete_mock.assert_not_awaited()
            self.assertEqual(tdb._NEXTGEN_BUCKET_MANIFEST[target_bucket]["gen_hex"], gen1_entry["gen_hex"])
            self.assertIn(target_bucket, ngs.user_graph_store.peek_dirty_buckets(max_buckets=16))

            # Crash/restart simulation: clear RAM user_graph_store & manifest, then call live restore_from_telegram_master_index
            ngs.user_graph_store.clear_user(uid)
            tdb._NEXTGEN_MANIFEST_LOADED = False
            tdb._NEXTGEN_BUCKET_MANIFEST = {}

            async def fake_fetch_by_ids(peer, mids, client=None, return_none_on_error=False):
                out = []
                for mid in mids:
                    txt = sent_messages.get((str(peer), int(mid)))
                    if txt:
                        out.append(SimpleNamespace(
                            id=int(mid), empty=False, text=txt, caption=None,
                            from_user=SimpleNamespace(id=100000001, is_self=True),
                            sender_chat=None,
                        ))
                return out

            with patch.object(tdb, "load_master_index_from_telegram", AsyncMock(return_value={"v": 5, "users": {}})), \
                 patch.object(tdb, "fetch_telegram_messages_by_ids", side_effect=fake_fetch_by_ids), \
                 patch.object(tdb, "restore_self_learning_vault_from_telegram", AsyncMock(return_value={"restored": False})):
                restored_summary = await tdb.restore_from_telegram_master_index(cli)

            self.assertGreaterEqual(restored_summary.get("nextgen_bucket_users", 0), 1)
            self.assertIsNotNone(ngs.user_graph_store.get_user(uid))
        finally:
            tdb._NEXTGEN_BUCKET_MANIFEST = orig_manifest
            tdb._NEXTGEN_MANIFEST_LOADED = orig_loaded
            ngs.user_graph_store.clear_user(uid)

    async def test_issue6_u4_17_18_generation_isolation_ttl_and_bucket_spoof_rejection(self):
        from nexichat.database import nextgen_storage as ngs
        from nexichat.database import telegram_db as tdb
        from nexichat.storage_engine import telegram_codec as tc
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore

        # (a) Monotonic generation IDs even on clock rollback + future-skew guard
        with patch.object(tc.time, "time", return_value=1700000500.0):
            g1_int, g1_hex = tc.next_monotonic_generation_id()
        with patch.object(tc.time, "time", return_value=1700000100.0):  # clock stepped backwards!
            g2_int, g2_hex = tc.next_monotonic_generation_id()
        self.assertGreater(g2_int, g1_int)
        self.assertGreater(tc.parse_generation_rank(g2_hex), tc.parse_generation_rank(g1_hex))
        forged_future = f"{(int(time.time()) + 999999) * 1000:x}"
        self.assertEqual(tc.parse_generation_rank(forged_future)[0], 0)
        self.assertGreater(tc.parse_generation_rank(g2_hex), tc.parse_generation_rank(forged_future))

        # (b) V1 mixed-generation: complete older gen A + incomplete newer gen B -> restores A
        store_a = UnifiedUserGraphStore()
        store_a.record_interaction_signal(7001, user_text="alpha msg", user_name="Alpha")
        chunks_a = tc.encode_nextgen_brain_chunks(graph_store=store_a, max_chunk_chars=240, gen_id="650000100001")

        store_b = UnifiedUserGraphStore()
        for k in range(5):
            store_b.record_interaction_signal(7002 + k, user_text="beta message text " * 20, user_name=f"Beta{k}")
        chunks_b = tc.encode_nextgen_brain_chunks(graph_store=store_b, max_chunk_chars=240, gen_id="650000200001")
        self.assertGreaterEqual(len(chunks_b), 2)

        target_v1 = UnifiedUserGraphStore()
        restored_v1 = tc.decode_and_restore_nextgen_brain_chunks(chunks_a + [chunks_b[0]], graph_store=target_v1)
        self.assertGreaterEqual(restored_v1.get("users_restored", 0), 1)
        self.assertIsNotNone(target_v1.get_user(7001))
        self.assertIsNone(target_v1.get_user(7002))

        # (c) Live ingest isolates pending slots by (bucket, gen) and expires stale entries after 600s
        orig_pending_b = dict(tdb._NEXTGEN_BUCKET_PENDING)
        orig_pending_v1 = dict(tdb._NEXTGEN_BRAIN_PENDING_CHUNKS)
        uid_a = 8000
        b_idx = uid_a % 16
        try:
            tdb._NEXTGEN_BUCKET_PENDING.clear()
            tdb._NEXTGEN_BRAIN_PENDING_CHUNKS.clear()

            ba = UnifiedUserGraphStore()
            for k in range(4):
                ba.record_interaction_signal(uid_a + (16 * k), user_text="part one payload " * 20, user_name=f"UserA{k}")
            ba_chunks = tc.encode_nextgen_bucket_chunks(b_idx, graph_store=ba, max_chunk_chars=240, gen_id="650000300001")

            bb = UnifiedUserGraphStore()
            for k in range(4):
                bb.record_interaction_signal(uid_a + (16 * (10 + k)), user_text="interleaved payload " * 20, user_name=f"UserB{k}")
            bb_chunks = tc.encode_nextgen_bucket_chunks(b_idx, graph_store=bb, max_chunk_chars=240, gen_id="650000400001")
            self.assertGreaterEqual(len(ba_chunks), 2)

            ngs.user_graph_store.clear_user(uid_a)
            # Ingest part 1 of Gen A, then part 1 of Gen B (interleaved), then remaining parts of Gen A
            tdb.ingest_nextgen_brain_message_text(ba_chunks[0])
            tdb.ingest_nextgen_brain_message_text(bb_chunks[0])
            for c in ba_chunks[1:]:
                tdb.ingest_nextgen_brain_message_text(c)
            self.assertIsNotNone(ngs.user_graph_store.get_user(uid_a))
            # Gen B's partial slot still isolated until TTL expires
            gen_b_keys = [k for k in tdb._NEXTGEN_BUCKET_PENDING if k[:2] == (b_idx, "650000400001")]
            self.assertEqual(len(gen_b_keys), 1)
            tdb._NEXTGEN_BUCKET_PENDING[gen_b_keys[0]]["ts"] = time.time() - 700.0
            # Trigger TTL cleanup via next ingest
            tdb.ingest_nextgen_brain_message_text("#NEXTGEN_BRAIN_B1 P1/2 U=1 G=650000400099 H=000000000000\nAAAA")
            self.assertNotIn(gen_b_keys[0], tdb._NEXTGEN_BUCKET_PENDING)
        finally:
            tdb._NEXTGEN_BUCKET_PENDING.clear()
            tdb._NEXTGEN_BUCKET_PENDING.update(orig_pending_b)
            tdb._NEXTGEN_BRAIN_PENDING_CHUNKS.clear()
            tdb._NEXTGEN_BRAIN_PENDING_CHUNKS.update(orig_pending_v1)
            ngs.user_graph_store.clear_user(uid_a)

        # (d) Bucket spoof rejection: payload tb=1 or wrong b or mismatched uid%tb -> REJECTED
        spoof_store = UnifiedUserGraphStore()
        spoof_payload = {
            "v": 2,
            "b": 2,
            "tb": 1,  # Spoofed total_buckets!
            "docs": [{"u": 999, "n": "attacker"}],
        }
        raw = zlib.compress(json.dumps(spoof_payload).encode("utf-8"))
        b64 = base64.b64encode(raw).decode("ascii")
        h12 = hashlib.sha256(b64.encode("ascii")).hexdigest()[:12]
        spoof_chunk = f"#NEXTGEN_BRAIN_B2 P1/1 G=650000500001 H={h12}\n{b64}"
        res_spoof = tc.decode_and_restore_nextgen_bucket_chunks(
            [spoof_chunk], graph_store=spoof_store, total_buckets=16
        )
        self.assertEqual(res_spoof, 0)
        self.assertIsNone(spoof_store.get_user(999))

        # Valid tb=16, valid b=2, but contains user whose uid % 16 != 2 -> REJECTED
        wrong_uid = 3  # 3 % 16 == 3 != 2
        spoof_uid_payload = {
            "v": 2,
            "b": 2,
            "tb": 16,
            "docs": [{"u": wrong_uid, "n": "wrongbucket"}],
        }
        raw2 = zlib.compress(json.dumps(spoof_uid_payload).encode("utf-8"))
        b64_2 = base64.b64encode(raw2).decode("ascii")
        h12_2 = hashlib.sha256(b64_2.encode("ascii")).hexdigest()[:12]
        spoof_uid_chunk = f"#NEXTGEN_BRAIN_B2 P1/1 G=650000500002 H={h12_2}\n{b64_2}"
        res_spoof_uid = tc.decode_and_restore_nextgen_bucket_chunks(
            [spoof_uid_chunk], graph_store=spoof_store, total_buckets=16
        )
        self.assertEqual(res_spoof_uid, 0)
        self.assertIsNone(spoof_store.get_user(wrong_uid))

    async def test_message_ids_empty_pinned_lookup_is_not_found(self):
        """Empty pinned lookup (400 MESSAGE_IDS_EMPTY) marks index provably absent instead of load_failed."""
        import nexichat.database.telegram_db as tdb

        class MessageIdsEmpty(Exception):
            pass

        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_loc = tdb._MASTER_INDEX_LOC
        orig_state = tdb._MASTER_INDEX_LOAD_STATE
        orig_status = tdb._MASTER_INDEX_LOOKUP_STATUS
        orig_fail = tdb._LAST_INDEX_LOOKUP_FAIL
        try:
            tdb._MASTER_INDEX_CACHE = {}
            tdb._MASTER_INDEX_LOC = (None, 0)
            tdb._MASTER_INDEX_LOAD_STATE = "not_loaded"
            tdb._MASTER_INDEX_LOOKUP_STATUS = "unloaded"
            tdb._LAST_INDEX_LOOKUP_FAIL = 0.0

            cli = MagicMock(is_connected=True)
            cli.get_messages = AsyncMock(side_effect=MessageIdsEmpty("[400 MESSAGE_IDS_EMPTY]"))
            with patch.object(tdb, "get_db_chats", return_value=["-1005657786734"]):
                res = await tdb.load_master_index_from_telegram(cli, force=True)
            self.assertIsNone(res)
            self.assertEqual(tdb._MASTER_INDEX_LOAD_STATE, "not_found")
            self.assertEqual(tdb._MASTER_INDEX_LOOKUP_STATUS, "not_found")

            # Real transport errors must still fail closed as load_failed/error
            tdb._LAST_INDEX_LOOKUP_FAIL = 0.0
            cli.get_messages = AsyncMock(side_effect=RuntimeError("network timeout"))
            with patch.object(tdb, "get_db_chats", return_value=["-1005657786734"]):
                res2 = await tdb.load_master_index_from_telegram(cli, force=True)
            self.assertIsNone(res2)
            self.assertEqual(tdb._MASTER_INDEX_LOAD_STATE, "load_failed")
            self.assertEqual(tdb._MASTER_INDEX_LOOKUP_STATUS, "error")
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_LOC = orig_loc
            tdb._MASTER_INDEX_LOAD_STATE = orig_state
            tdb._MASTER_INDEX_LOOKUP_STATUS = orig_status
            tdb._LAST_INDEX_LOOKUP_FAIL = orig_fail


if __name__ == "__main__":
    unittest.main()
