"""Wave 2 behavioural acceptance tests (C1–C4 + Issues 5–8) exercising live callers."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import urlencode


class TestWave2MongoPinningFencing(unittest.IsolatedAsyncioTestCase):
    """Live-caller acceptance tests for Wave 2 (C1–C4, N4-3, U4-24, N4-4, W4-4)."""

    async def test_c1_live_forget_removes_spill_and_master_index_pointer(self):
        """C1 (V4-1): Live /forget & /api/forget remove spill + master-index pointers so recall cannot resurrect."""
        from nexichat.ai import chat_flow
        from nexichat.database import cold_store as cs
        from nexichat.database import telegram_db as tdb
        from nexichat.web import keepalive

        uid = 99101
        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_evicted = dict(tdb._MASTER_INDEX_EVICTED_USERS)
        orig_dirty = tdb._MASTER_INDEX_DIRTY
        try:
            tdb._MASTER_INDEX_CACHE = {
                "v": 5,
                "users": {str(uid): {"peer": "-100500", "msg_ids": [777], "ts": 100}},
            }
            tdb._MASTER_INDEX_EVICTED_USERS.clear()
            tdb._MASTER_INDEX_EVICTED_USERS[str(uid)] = {"peer": "-100500", "msg_ids": [777], "ts": 100}
            cs.save_evolution_meta("master_index_spill_users", {str(uid): {"peer": "-100500", "msg_ids": [777], "ts": 100}})

            msg = MagicMock()
            msg.from_user = SimpleNamespace(id=uid, first_name="Test")
            msg.chat = SimpleNamespace(id=uid)
            msg.reply_text = AsyncMock()
            client = MagicMock()

            with patch.object(chat_flow, "safe_reply_text", AsyncMock()), \
                 patch("nexichat.database.chatbot.clear_dm_history", AsyncMock()), \
                 patch("nexichat.database.chatbot.clear_vivid_user_memory", AsyncMock()):
                await chat_flow.handle_forget_command(client, msg)

            # Both RAM index and spill must be cleared
            self.assertNotIn(str(uid), tdb._MASTER_INDEX_CACHE.get("users", {}))
            self.assertNotIn(str(uid), tdb._MASTER_INDEX_EVICTED_USERS)
            # Clear RAM spill cache to prove persisted cold_store spill also removed the user
            tdb._MASTER_INDEX_EVICTED_USERS.clear()
            self.assertIsNone(tdb.get_master_index_user_pointer(uid))

            # WebApp /api/forget parity
            uid2 = 99102
            tdb._MASTER_INDEX_CACHE = {"v": 5, "users": {str(uid2): {"peer": "-100500", "msg_ids": [888], "ts": 100}}}
            tdb._MASTER_INDEX_EVICTED_USERS[str(uid2)] = {"peer": "-100500", "msg_ids": [888], "ts": 100}
            cs.save_evolution_meta("master_index_spill_users", {str(uid2): {"peer": "-100500", "msg_ids": [888], "ts": 100}})

            bot_token = "123456:TEST_TOKEN_FOR_WAVE2"
            user_json = json.dumps({"id": uid2, "first_name": "WebUser"})
            pairs = {"auth_date": str(int(time.time())), "user": user_json}
            dcs = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
            secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
            pairs["hash"] = hmac.new(secret, dcs.encode(), hashlib.sha256).hexdigest()
            init_data = urlencode(pairs)

            with patch("nexichat.database.chatbot.clear_dm_history", AsyncMock()), \
                 patch("nexichat.database.chatbot.clear_vivid_user_memory", AsyncMock()):
                payload, status = keepalive._build_webapp_forget_payload(init_data, bot_token)
            self.assertEqual(status, 200)
            self.assertTrue(payload.get("cleared"))
            tdb._MASTER_INDEX_EVICTED_USERS.clear()
            self.assertIsNone(tdb.get_master_index_user_pointer(uid2))
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_EVICTED_USERS.clear()
            tdb._MASTER_INDEX_EVICTED_USERS.update(orig_evicted)
            tdb._MASTER_INDEX_DIRTY = orig_dirty

    async def test_c2_manifest_flush_before_delete_restore_without_master_and_db_error_retry(self):
        """C2 (W4-1): Flush #MASTER_INDEX mirror before deleting old gen; restore runs without master; DB error retries."""
        from nexichat.database import cold_store as cs
        from nexichat.database import telegram_db as tdb

        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_load_state = tdb._MASTER_INDEX_LOAD_STATE
        orig_manifest = dict(tdb._NEXTGEN_BUCKET_MANIFEST)
        orig_loaded = tdb._NEXTGEN_MANIFEST_LOADED
        orig_sync_ts = tdb._NEXTGEN_LAST_SYNC_TS
        try:
            # (a) cold_store DB error must NOT make _NEXTGEN_MANIFEST_LOADED sticky-empty
            tdb._NEXTGEN_MANIFEST_LOADED = False
            with patch.object(cs, "_connect", side_effect=sqlite3.OperationalError("database is locked")):
                ok_err = tdb._ensure_nextgen_manifest_loaded()
            self.assertFalse(ok_err)
            self.assertFalse(tdb._NEXTGEN_MANIFEST_LOADED)
            # Subsequent retry after DB recovers succeeds
            ok_retry = tdb._ensure_nextgen_manifest_loaded()
            self.assertTrue(ok_retry)
            self.assertTrue(tdb._NEXTGEN_MANIFEST_LOADED)

            # (b) Flush mirror BEFORE deleting old_mids; if mirror flush fails, old_mids NOT deleted
            tdb._MASTER_INDEX_CACHE = {"v": 5, "users": {}, "ng_manifest": {}}
            tdb._MASTER_INDEX_LOAD_STATE = "loaded"
            tdb._NEXTGEN_BUCKET_MANIFEST.clear()
            tdb._NEXTGEN_BUCKET_MANIFEST[3] = {
                "gen": 1,
                "gen_hex": "1",
                "peer": "-100500",
                "msg_ids": [501],
                "hash": "oldhash",
                "updated_at": 100.0,
            }
            tdb._NEXTGEN_MANIFEST_LOADED = True
            tdb._NEXTGEN_LAST_SYNC_TS = 0.0

            events = []

            async def _fake_upsert(cli=None, **kw):
                events.append("upsert_master_index")
                return ("-100500", 1)

            async def _fake_delete(cli, peer, mids):
                events.append(("delete_old", list(mids)))

            fake_ug = MagicMock()
            fake_ug.peek_dirty_buckets.return_value = [3]
            fake_ug.mark_bucket_clean = MagicMock()
            fake_ug.mark_bucket_dirty = MagicMock()

            fake_coord = SimpleNamespace(
                tg_failover=SimpleNamespace(
                    select_active_target=lambda: ("primary", "-100500"),
                    record_success=lambda role: None,
                    record_flood_or_error=lambda *a, **kw: None,
                )
            )
            sample_chunk = "NEXI_NG_B3 G=2 H=abcdef123456 P=1/1\npayload"

            with patch("nexichat.storage_engine.instance_lease.instance_leader_lease.check_fencing_token", return_value=True), \
                 patch("nexichat.database.nextgen_storage.user_graph_store", fake_ug), \
                 patch("nexichat.database.nextgen_storage.encode_nextgen_bucket_chunks", return_value=[sample_chunk]), \
                 patch("nexichat.database.nextgen_storage.encode_nextgen_brain_chunks", return_value=[]), \
                 patch("nexichat.framework.storage_failover.storage_coordinator", fake_coord), \
                 patch.object(tdb, "_edit_or_send_db_message", AsyncMock(return_value=("-100500", 602))), \
                 patch.object(tdb, "_persist_nextgen_manifest", return_value=True), \
                 patch.object(tdb, "upsert_master_index", AsyncMock(side_effect=_fake_upsert)), \
                 patch.object(tdb, "_delete_tg_msg_ids", AsyncMock(side_effect=_fake_delete)):
                res = await tdb.save_nextgen_brain_to_telegram(MagicMock(), force=True)

            self.assertEqual(res["buckets_saved"], 1)
            self.assertEqual(events, ["upsert_master_index", ("delete_old", [501])])

            # If mirror flush fails (returns None), old generation must NOT be deleted!
            events.clear()
            tdb._NEXTGEN_BUCKET_MANIFEST[3]["msg_ids"] = [602]
            tdb._NEXTGEN_LAST_SYNC_TS = 0.0
            with patch("nexichat.storage_engine.instance_lease.instance_leader_lease.check_fencing_token", return_value=True), \
                 patch("nexichat.database.nextgen_storage.user_graph_store", fake_ug), \
                 patch("nexichat.database.nextgen_storage.encode_nextgen_bucket_chunks", return_value=[sample_chunk]), \
                 patch("nexichat.database.nextgen_storage.encode_nextgen_brain_chunks", return_value=[]), \
                 patch("nexichat.framework.storage_failover.storage_coordinator", fake_coord), \
                 patch.object(tdb, "_edit_or_send_db_message", AsyncMock(return_value=("-100500", 703))), \
                 patch.object(tdb, "_persist_nextgen_manifest", return_value=True), \
                 patch.object(tdb, "upsert_master_index", AsyncMock(return_value=None)), \
                 patch.object(tdb, "_delete_tg_msg_ids", AsyncMock(side_effect=_fake_delete)):
                await tdb.save_nextgen_brain_to_telegram(MagicMock(), force=True)
            self.assertEqual(events, [])

            # (c) Master index load forced failure -> restore_nextgen_buckets_from_manifest STILL runs!
            mock_ng_restore = AsyncMock(return_value=2)
            with patch.object(tdb, "load_master_index_from_telegram", AsyncMock(return_value=None)), \
                 patch.object(tdb, "restore_nextgen_buckets_from_manifest", mock_ng_restore):
                r_out = await tdb.restore_from_telegram_master_index(MagicMock())
            mock_ng_restore.assert_awaited_once()
            self.assertTrue(r_out.get("restored"))
            self.assertEqual(r_out.get("nextgen_buckets"), 2)
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_LOAD_STATE = orig_load_state
            tdb._NEXTGEN_BUCKET_MANIFEST.clear()
            tdb._NEXTGEN_BUCKET_MANIFEST.update(orig_manifest)
            tdb._NEXTGEN_MANIFEST_LOADED = orig_loaded
            tdb._NEXTGEN_LAST_SYNC_TS = orig_sync_ts

    async def test_c3_trusted_sender_rejects_blank_type_accepts_channel(self):
        """C3 (N4-2b): Blank sender_chat.type must NOT pass even when numeric ID matches; genuine channel post passes."""
        from nexichat.database import telegram_db as tdb

        with patch.object(tdb.config, "OWNER_ID", 7777), \
             patch.object(tdb, "get_db_chats", return_value=["-100555"]):
            blank_type_msg = SimpleNamespace(
                from_user=None,
                sender_chat=SimpleNamespace(id=-100555, type="", username=""),
                chat=SimpleNamespace(id=-100555, type=""),
            )
            missing_type_msg = SimpleNamespace(
                from_user=None,
                sender_chat=SimpleNamespace(id=-100555, username=""),
                chat=SimpleNamespace(id=-100555),
            )
            genuine_channel_msg = SimpleNamespace(
                from_user=None,
                sender_chat=SimpleNamespace(id=-100555, type="ChatType.CHANNEL", username="dbchan"),
                chat=SimpleNamespace(id=-100555, type="ChatType.CHANNEL"),
            )
            spoofed_type_msg = SimpleNamespace(
                from_user=None,
                sender_chat=SimpleNamespace(id=-100555, type="not_a_channel", username="dbchan"),
                chat=SimpleNamespace(id=-100555, type="channel"),
            )
            self.assertFalse(tdb._is_trusted_db_message_sender(blank_type_msg))
            self.assertFalse(tdb._is_trusted_db_message_sender(missing_type_msg))
            self.assertFalse(tdb._is_trusted_db_message_sender(spoofed_type_msg))
            self.assertTrue(tdb._is_trusted_db_message_sender(genuine_channel_msg))

    async def test_c4_fetch_tries_all_candidates_and_scrub_aborts_on_empty_without_proof(self):
        """C4 (N4-2a): fetch tries all candidate clients when first returns []; scrub removes 0 on [] and only positively-empty."""
        from nexichat.database import telegram_db as tdb

        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_dirty = tdb._MASTER_INDEX_DIRTY
        orig_loc = tdb._MASTER_INDEX_LOC
        orig_cd = tdb._TG_FLOODWAIT_UNTIL
        try:
            # (a) First client returns [], second candidate (main_app) returns live message
            first_cli = MagicMock(is_connected=True)
            first_cli.get_messages = AsyncMock(return_value=[])
            live_msg = SimpleNamespace(id=10, empty=False, from_user=SimpleNamespace(id=7777), sender_chat=None)
            second_cli = MagicMock(is_connected=True)
            second_cli.get_messages = AsyncMock(return_value=[live_msg])

            tdb._TG_FLOODWAIT_UNTIL = 0.0
            with patch("nexichat.nexichat", second_cli):
                fetched = await tdb.fetch_telegram_messages_by_ids("-100555", [10], client=first_cli)
            self.assertEqual(len(fetched), 1)
            self.assertEqual(fetched[0].id, 10)
            second_cli.get_messages.assert_awaited_once()

            # (b) Scrub when fetch returns [] (no positive proof) -> 0 removed, NOT dirty
            tdb._MASTER_INDEX_CACHE = {"v": 5, "users": {"1": {"peer": "-100555", "msg_ids": [10, 20, 30]}}}
            tdb._MASTER_INDEX_LOC = ("-100555", 1)
            tdb._MASTER_INDEX_DIRTY = False
            empty_cli = MagicMock(is_connected=True)
            empty_cli.get_messages = AsyncMock(return_value=[])
            with patch("nexichat.nexichat", empty_cli), \
                 patch.object(tdb, "is_telegram_channel_cooling_down", return_value=False):
                removed_empty = await tdb.scrub_dead_master_index_pointers(empty_cli, max_check=8)
            self.assertEqual(removed_empty, 0)
            self.assertFalse(tdb._MASTER_INDEX_DIRTY)
            self.assertEqual(tdb._MASTER_INDEX_CACHE["users"]["1"]["msg_ids"], [10, 20, 30])

            # (c) Scrub when only msg 20 is positively confirmed empty=True -> ONLY 20 removed
            pos_empty_cli = MagicMock(is_connected=True)
            pos_empty_cli.get_messages = AsyncMock(return_value=[SimpleNamespace(id=20, empty=True)])
            with patch("nexichat.nexichat", pos_empty_cli), \
                 patch.object(tdb, "is_telegram_channel_cooling_down", return_value=False):
                removed_pos = await tdb.scrub_dead_master_index_pointers(pos_empty_cli, max_check=8)
            self.assertEqual(removed_pos, 1)
            self.assertTrue(tdb._MASTER_INDEX_DIRTY)
            self.assertEqual(tdb._MASTER_INDEX_CACHE["users"]["1"]["msg_ids"], [10, 30])
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_DIRTY = orig_dirty
            tdb._MASTER_INDEX_LOC = orig_loc
            tdb._TG_FLOODWAIT_UNTIL = orig_cd

    async def test_issue5_n4_3_pinned_mongo_primary_degraded_rebind_and_autoswitch(self):
        """Issue 5 (N4-3): Pinned down + auto-switch OFF -> degraded mode, zero writes to wrong cluster; rebinds on return; auto-switch ON logs switch."""
        import nexichat as nx_pkg
        from nexichat.web import keepalive

        orig_degraded = nx_pkg.MONGO_PRIMARY_DEGRADED
        orig_status = dict(nx_pkg.MONGO_PRIMARY_STATUS)
        orig_db, orig_mdb, orig_mongo = nx_pkg.db, nx_pkg.mongodb, nx_pkg.mongo
        try:
            uris = [
                "mongodb+srv://u:p@c1.example.net/db1",
                "mongodb+srv://u:p@c2.example.net/db2",
            ]
            c1_up = {"ok": False}
            created_sync = []

            class _FakeSyncMongo:
                def __init__(self, uri, **kw):
                    self.uri = uri
                    created_sync.append(self)
                    self.closed = False
                    if "c1" in uri and not c1_up["ok"]:
                        self.admin = SimpleNamespace(command=MagicMock(side_effect=TimeoutError("c1 down")))
                    else:
                        self.admin = SimpleNamespace(command=lambda cmd: {"ok": 1})
                    self._dbs = {"db1": MagicMock(), "db2": MagicMock()}
                    for d in self._dbs.values():
                        d.command = lambda cmd: {"dataSize": 1024 * 1024, "indexSize": 0}

                def __getitem__(self, name):
                    return self._dbs.setdefault(name, MagicMock())

                def close(self):
                    self.closed = True

            class _FakeMotor:
                def __init__(self, uri, **kw):
                    self.uri = uri
                    self._dbs = {}

                def __getitem__(self, name):
                    if name not in self._dbs:
                        col = MagicMock()
                        col.update_one = AsyncMock(return_value=True)
                        col.insert_one = AsyncMock(return_value=True)
                        col.delete_one = AsyncMock(return_value=True)
                        col.delete_many = AsyncMock(return_value=True)
                        d = MagicMock()
                        d.__getitem__.return_value = col
                        d.uri = self.uri
                        d.db_name = name
                        self._dbs[name] = d
                    return self._dbs[name]

            # (a) Pinned #1 down + MONGO_AUTO_SWITCH_PRIMARY=0 -> degraded mode, NO writes/probes to #2
            with patch.dict(os.environ, {"MONGO_PRIMARY_INDEX": "1", "MONGO_AUTO_SWITCH_PRIMARY": "0"}, clear=False):
                res_down = nx_pkg._probe_primary_mongo_sync(uris, mongo_cls=_FakeSyncMongo, motor_cls=_FakeMotor)
            self.assertIsNone(res_down)
            self.assertTrue(nx_pkg.MONGO_PRIMARY_DEGRADED)
            self.assertTrue(nx_pkg.get_mongo_primary_status()["degraded"])
            self.assertTrue(all(c.closed for c in created_sync))  # Non-pinned #2 closed, never promoted/written!
            health = keepalive._build_health_payload()
            self.assertEqual(health["status"], "degraded")
            self.assertTrue(health["mongo_primary"]["degraded"])

            # (b) Pinned #1 returns -> retry_primary_mongo_boot rebinds to #1 and clears degraded flag
            c1_up["ok"] = True
            nx_pkg.db = nx_pkg.InMemoryDatabase()
            nx_pkg.mongodb = nx_pkg.db
            nx_pkg.mongo = nx_pkg.db
            nx_pkg.db["notes"].insert_one({"user_id": 55, "val": "buffered"})
            with patch.dict(os.environ, {"MONGO_PRIMARY_INDEX": "1", "MONGO_AUTO_SWITCH_PRIMARY": "0"}, clear=False), \
                 patch.object(nx_pkg, "_rebind_live_mongo_handles") as mock_rebind, \
                 patch.object(nx_pkg, "_setup_primary_mongo_indexes_and_shards"):
                ok_rec = await nx_pkg.retry_primary_mongo_boot(uris, mongo_cls=_FakeSyncMongo, motor_cls=_FakeMotor)
            self.assertTrue(ok_rec)
            self.assertFalse(nx_pkg.MONGO_PRIMARY_DEGRADED)
            self.assertEqual(nx_pkg.get_mongo_primary_status()["active_index"], 1)
            mock_rebind.assert_called_once()

            # (c) MONGO_AUTO_SWITCH_PRIMARY=1 -> switches loudly to #2 when #1 is down
            c1_up["ok"] = False
            with patch.dict(os.environ, {"MONGO_PRIMARY_INDEX": "1", "MONGO_AUTO_SWITCH_PRIMARY": "1"}, clear=False):
                res_sw = nx_pkg._probe_primary_mongo_sync(uris, mongo_cls=_FakeSyncMongo, motor_cls=_FakeMotor)
            self.assertIsNotNone(res_sw)
            self.assertEqual(res_sw[0], 2)
            st_sw = nx_pkg.get_mongo_primary_status()
            self.assertFalse(st_sw["degraded"])
            self.assertEqual(st_sw["switched_from"], 1)
            self.assertEqual(st_sw["active_index"], 2)

            # (d) Legacy comma multi-URI splits cleanly while replica-set URI stays intact
            legacy_multi = "mongodb+srv://u:p@c1.example.net/db1,mongodb+srv://u:p@c2.example.net/db2"
            rs_uri = "mongodb://h1.example.com:27017,h2.example.com:27017/mydb?replicaSet=rs0"
            with patch.object(nx_pkg.config, "MONGO_URL", legacy_multi), \
                 patch("nexichat.framework.storage_failover.MongoClusterPool.discover_env_uris", return_value=[]):
                parsed_multi = nx_pkg._collect_mongo_candidate_uris()
            self.assertEqual(parsed_multi, ["mongodb+srv://u:p@c1.example.net/db1", "mongodb+srv://u:p@c2.example.net/db2"])
            self.assertEqual(nx_pkg._extract_mongo_db_name(parsed_multi[0]), "db1")
            self.assertEqual(nx_pkg._extract_mongo_db_name(parsed_multi[1]), "db2")
            with patch.object(nx_pkg.config, "MONGO_URL", rs_uri), \
                 patch("nexichat.framework.storage_failover.MongoClusterPool.discover_env_uris", return_value=[]):
                self.assertEqual(nx_pkg._collect_mongo_candidate_uris(), [rs_uri])
            self.assertEqual(nx_pkg._extract_mongo_db_name(rs_uri), "mydb")
        finally:
            nx_pkg.MONGO_PRIMARY_DEGRADED = orig_degraded
            nx_pkg.MONGO_PRIMARY_STATUS = orig_status
            nx_pkg.db, nx_pkg.mongodb, nx_pkg.mongo = orig_db, orig_mdb, orig_mongo

    async def test_issue6_u4_24_shard_router_primary_index_and_warmup_and_fingerprint(self):
        """Issue 6 (U4-24): configure(primary_index=2) sets _primary_idx=2, primary accessors, warmup target, and fingerprint warning."""
        from nexichat.storage_engine.shard_router import MongoShardRouter

        router = MongoShardRouter()
        db2 = SimpleNamespace(name="sync_shard_2")
        adb2 = MagicMock()
        adb2.command = AsyncMock(return_value={"dataSize": 2048, "indexSize": 0})
        adb0 = MagicMock()
        adb0.command = AsyncMock(return_value={"dataSize": 1024, "indexSize": 0})
        adb1 = MagicMock()
        adb1.command = AsyncMock(return_value={"dataSize": 1024, "indexSize": 0})

        uris = [
            "mongodb+srv://u:p@s0.example.net/",
            "mongodb+srv://u:p@s1.example.net/",
            "mongodb+srv://u:p@s2.example.net/",
        ]
        router.configure(
            uris,
            primary_db=db2,
            primary_async_db=adb2,
            primary_index=2,
            prebuilt_async_dbs={0: adb0, 1: adb1},
        )
        self.assertEqual(router.get_primary_index(), 2)
        self.assertIs(router.get_primary_fallback_db(), db2)
        self.assertIs(router.get_primary_async_db(), adb2)
        self.assertEqual(router.get_snapshot()["primary_index"], 2)

        warmed_order = []
        orig_warm = __import__("nexichat.storage_engine.shard_router", fromlist=["warm_single_shard"]).warm_single_shard

        async def _spy_warm(r, idx, **kw):
            warmed_order.append(idx)
            return await orig_warm(r, idx, **kw)

        with patch("nexichat.storage_engine.shard_router.warm_single_shard", side_effect=_spy_warm):
            wres = await router.warmup_all_shards(ensure_indexes=False)
        self.assertEqual(router._last_warmup["primary_index"], 2)
        self.assertEqual(wres["warmed"], 3)
        self.assertEqual(warmed_order[0], 2)

        # Fingerprint change warns loudly
        with self.assertLogs("nexichat.storage_engine.shard_helpers", level="WARNING") as cm:
            router.configure(list(reversed(uris)), primary_index=2)
        self.assertTrue(any("fingerprint changed" in m for m in cm.output))

    async def test_issue7_n4_4_fencing_fail_closed_midrun_loss_and_single_instance(self):
        """Issue 7 (N4-4): Never-engaged lease fails closed when Mongo configured; mid-run loss stops writes; single-instance allows with banner."""
        from nexichat.database import telegram_db as tdb
        from nexichat.modules.clones import clone as clone_mod
        from nexichat.storage_engine import instance_lease as il_mod

        lease = il_mod.InstanceLeaderLease("test_w2_fence", ttl_s=30.0, instance_id="inst-w2")
        # (a) Never engaged + MONGO_URL configured (even under TESTING=1) -> FAILS CLOSED
        with patch.dict(os.environ, {"MONGO_URL": "mongodb+srv://u:p@c1.example.net/", "TESTING": "1", "ALLOW_IN_MEMORY_LEADER": "", "SINGLE_INSTANCE_MODE": ""}, clear=False):
            self.assertFalse(lease.check_fencing_token())

            # Live callers: master-index upsert, nextgen bucket save, clone start all refuse!
            with patch.object(il_mod, "instance_leader_lease", lease):
                upsert_res = await tdb._upsert_master_index_unlocked(MagicMock())
                self.assertIsNone(upsert_res)
                ng_res = await tdb.save_nextgen_brain_to_telegram(MagicMock(), force=True)
                self.assertTrue(ng_res.get("fenced"))
                self.assertEqual(ng_res.get("buckets_saved"), 0)

                fake_clonebotdb = MagicMock()
                fake_clonebotdb.find = MagicMock(side_effect=AssertionError("clonebotdb.find should not run when fenced"))
                with patch.object(clone_mod, "clonebotdb", fake_clonebotdb):
                    await clone_mod.restart_bots()

        # (b) Lease acquired -> passes; lease lost mid-run -> stops immediately
        fake_col = MagicMock()
        fake_col.find_one_and_update = MagicMock(return_value={"_id": "test_w2_fence", "owner": "inst-w2", "fencing_token": 7})
        fake_db = {"instance_leases": fake_col}
        self.assertTrue(lease.try_acquire_or_renew(fake_db))
        with patch.dict(os.environ, {"MONGO_URL": "mongodb+srv://u:p@c1.example.net/"}, clear=False):
            self.assertTrue(lease.check_fencing_token())
            # Simulate mid-run lease loss (another instance takes over)
            fake_col.find_one_and_update = MagicMock(return_value={"_id": "test_w2_fence", "owner": "inst-other", "fencing_token": 8})
            self.assertFalse(lease.try_acquire_or_renew(fake_db))
            self.assertFalse(lease.check_fencing_token())

        # (c) Explicit single-instance mode -> proceeds with loud banner
        lease_si = il_mod.InstanceLeaderLease("test_w2_si", ttl_s=30.0)
        il_mod._SINGLE_INSTANCE_BANNER_LOGGED = False
        with patch.dict(os.environ, {"MONGO_URL": "mongodb+srv://u:p@c1.example.net/", "SINGLE_INSTANCE_MODE": "1"}, clear=False):
            with self.assertLogs("nexichat.storage_engine.instance_lease", level="WARNING") as cm:
                self.assertTrue(lease_si.check_fencing_token())
        self.assertTrue(any("SINGLE-INSTANCE MODE ACTIVE" in m for m in cm.output))

    async def test_issue8_w4_4_inmemory_tombstones_and_ordered_migration_replay(self):
        """Issue 8 (W4-4): delete_one({}) records tombstone & replays; insert -> delete_many({}) -> insert preserves only last insert."""
        from nexichat import InMemoryDatabase, _migrate_in_memory_writes

        # (a) Offline delete_one({}) + recovery -> doc stays deleted on recovered Mongo
        mem_db1 = InMemoryDatabase()
        mem_db1["items"].insert_one({"user_id": 1, "v": "a"})
        mem_db1["items"].delete_one({})
        self.assertGreaterEqual(len(mem_db1["items"]._tombstones), 1)

        # Replay onto a real stateful target InMemoryDatabase simulating recovered Mongo
        recovered1 = InMemoryDatabase()
        recovered1["items"].insert_one({"user_id": 1, "v": "a"})
        await _migrate_in_memory_writes(mem_db1, recovered1)
        self.assertEqual(len(recovered1["items"]._data), 0)

        # (b) insert -> delete_many({}) -> insert replay -> ONLY last insert survives
        mem_db2 = InMemoryDatabase()
        mem_db2["notes"].insert_one({"user_id": 10, "txt": "first"})
        mem_db2["notes"].delete_many({})
        mem_db2["notes"].insert_one({"user_id": 20, "txt": "last"})

        recovered2 = InMemoryDatabase()
        recovered2["notes"].insert_one({"user_id": 99, "txt": "preexisting"})
        await _migrate_in_memory_writes(mem_db2, recovered2)
        surviving_ids = [d.get("user_id") for d in recovered2["notes"]._data]
        self.assertEqual(surviving_ids, [20])


if __name__ == "__main__":
    unittest.main()
