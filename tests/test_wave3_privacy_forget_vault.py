"""Wave 3 live-caller behavioural acceptance tests (C1r–C4r, 5r, 7r, 8r, Issues 9–11).

Every test drives the live entry point / caller and explicitly exercises unhappy
preconditions (unloaded cache, load raising, partial fetch, degraded mode,
failed replay, mid-flight fencing token change, cross-bot clone forget, restart).
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _read_repo_text(rel: str) -> str:
    return (_REPO_ROOT / rel).read_text(encoding="utf-8")
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("TESTING", "1")


def _install_pyrogram_stub_if_needed():
    import tests.test_bugfixes  # noqa: F401 — installs canonical test stubs


_install_pyrogram_stub_if_needed()


class TestWave3CarryOversAndPrivacy(unittest.IsolatedAsyncioTestCase):
    """Wave 3 behavioural acceptance tests through live callers."""

    # ------------------------------------------------------------------
    # C1r: /forget spill pointer durability regardless of cache state + failure surfacing
    # ------------------------------------------------------------------
    async def test_c1r_forget_unloaded_cache_persists_tombstone_and_surfaces_failure(self):
        from nexichat.ai.chat_flow import handle_forget_command
        from nexichat.database import cold_store as cs, telegram_db as tdb

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "c1r.db")
            cs.set_cold_db_path(db_path)
            orig_cache = dict(tdb._MASTER_INDEX_CACHE)
            orig_state = tdb._MASTER_INDEX_LOAD_STATE
            orig_dirty = tdb._MASTER_INDEX_DIRTY
            orig_loc = tdb._MASTER_INDEX_LOC
            try:
                uid = 710101
                # Precondition: master index cache is UNLOADED
                tdb._MASTER_INDEX_CACHE.clear()
                tdb._MASTER_INDEX_LOAD_STATE = "unloaded"
                tdb._MASTER_INDEX_DIRTY = False
                tdb._MASTER_INDEX_LOC = (None, 0)

                # Live /forget handler while cache is unloaded
                replies = []
                msg = SimpleNamespace(
                    from_user=SimpleNamespace(id=uid),
                    chat=SimpleNamespace(id=uid, type="private"),
                )
                with patch("nexichat.ai.chat_flow.safe_reply_text", AsyncMock(side_effect=lambda m, txt, **kw: replies.append(txt))):
                    await handle_forget_command(MagicMock(), msg, bot_id=None)

                self.assertTrue(replies)
                self.assertIn("bhool gayi", replies[-1].lower())

                # Simulate reload of a Telegram #MASTER_INDEX that still contained uid's old pointer
                tdb._MASTER_INDEX_CACHE.clear()
                tdb._MASTER_INDEX_LOAD_STATE = "unloaded"
                idx_payload = tdb.format_master_index_block({
                    "v": 5,
                    "users": {str(uid): {"peer": "-100999", "msg_ids": [501, 502], "ts": time.time()}},
                })
                fake_idx_msg = MagicMock(
                    id=900,
                    empty=False,
                    text=idx_payload,
                    caption=None,
                    from_user=MagicMock(id=1, is_self=True),
                    sender_chat=None,
                )

                async def _fake_hist(chat_id, limit=60):
                    yield fake_idx_msg

                cli = MagicMock(is_connected=True)
                cli.get_chat_history = _fake_hist
                cli.get_messages = AsyncMock(return_value=fake_idx_msg)
                cli.get_chat = AsyncMock(return_value=SimpleNamespace(pinned_message=fake_idx_msg))
                tdb._TG_FLOODWAIT_UNTIL = 0.0
                tdb._LAST_INDEX_LOOKUP_FAIL = 0.0
                with patch.object(tdb.config, "OWNER_ID", 1), patch.object(tdb, "get_db_chats", return_value=["-100999"]):
                    loaded = await tdb.load_master_index_from_telegram(cli, force=True)

                # Tombstone must suppress old pointer on reload!
                self.assertIsInstance(loaded, dict)
                self.assertNotIn(str(uid), loaded.get("users", {}))
                self.assertIsNone(tdb.get_master_index_user_pointer(uid))

                # Unhappy precondition: persist failure must surface warning to user (never silent success)
                replies2 = []
                with (
                    patch.object(tdb, "remove_user_pointer_from_master_index_async", AsyncMock(return_value=False)),
                    patch("nexichat.ai.chat_flow.safe_reply_text", AsyncMock(side_effect=lambda m, txt, **kw: replies2.append(txt))),
                ):
                    await handle_forget_command(MagicMock(), msg, bot_id=None)
                self.assertTrue(replies2)
                self.assertIn("dobara", replies2[-1].lower())
            finally:
                tdb._MASTER_INDEX_CACHE.clear()
                tdb._MASTER_INDEX_CACHE.update(orig_cache)
                tdb._MASTER_INDEX_LOAD_STATE = orig_state
                tdb._MASTER_INDEX_DIRTY = orig_dirty
                tdb._MASTER_INDEX_LOC = orig_loc
                cs.set_cold_db_path(None)

    # ------------------------------------------------------------------
    # C2r: Manifest old-gen guard on unloaded cache + restore on master load raise + TypeError not sticky
    # ------------------------------------------------------------------
    async def test_c2r_manifest_unloaded_preserves_old_gen_restore_runs_on_raise_and_typeerror_not_sticky(self):
        from nexichat.database import cold_store as cs, nextgen_storage as ngs, telegram_db as tdb
        from nexichat.framework.storage_failover import storage_coordinator

        orig_manifest = dict(tdb._NEXTGEN_BUCKET_MANIFEST)
        orig_refs = dict(tdb._NEXTGEN_BUCKET_MSG_REFS)
        orig_loaded = tdb._NEXTGEN_MANIFEST_LOADED
        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_state = tdb._MASTER_INDEX_LOAD_STATE
        try:
            # (a) Unloaded master index -> mirror skipped -> old gen MUST NOT be deleted
            tdb._NEXTGEN_BUCKET_MANIFEST.clear()
            tdb._NEXTGEN_BUCKET_MSG_REFS.clear()
            tdb._NEXTGEN_BUCKET_MANIFEST[2] = {
                "gen": 1, "gen_hex": "1", "peer": "-100555", "msg_ids": [11, 12], "hash": "abc", "updated_at": 1.0,
            }
            tdb._NEXTGEN_MANIFEST_LOADED = True
            tdb._MASTER_INDEX_CACHE.clear()
            tdb._MASTER_INDEX_LOAD_STATE = "unloaded"

            deleted_batches = []
            send_seq = [20]

            async def _fake_send(cli, peer, mid, text):
                send_seq[0] += 1
                return (peer, send_seq[0])

            fake_cli = MagicMock()
            fake_cli.delete_messages = AsyncMock(side_effect=lambda peer, ids: deleted_batches.append((peer, list(ids))))
            fake_graph = MagicMock()
            fake_graph.peek_dirty_buckets.return_value = [2]

            with (
                patch.object(storage_coordinator.tg_failover, "select_active_target", return_value=("primary", -100555)),
                patch.object(tdb, "_edit_or_send_db_message", side_effect=_fake_send),
                patch.object(ngs, "user_graph_store", fake_graph),
                patch.object(ngs, "encode_nextgen_bucket_chunks", return_value=["#NEXTGEN_BRAIN_B2 P1/1 G=2 H=deadbeef0001\nx"]),
                patch.object(ngs, "encode_nextgen_brain_chunks", return_value=[]),
                patch.object(cs, "save_evolution_meta", return_value=True),
            ):
                res = await tdb.save_nextgen_brain_to_telegram(fake_cli, force=True)
            self.assertEqual(res["buckets_saved"], 1)
            self.assertEqual(deleted_batches, [], "Old generation must NOT be deleted when master index is unloaded!")

            # (b) load_master_index_from_telegram RAISING -> restore_nextgen_buckets_from_manifest STILL runs
            manifest_restore_called = AsyncMock(return_value=3)
            with (
                patch.object(tdb, "load_master_index_from_telegram", AsyncMock(side_effect=RuntimeError("tg down"))),
                patch.object(tdb, "restore_nextgen_buckets_from_manifest", manifest_restore_called),
            ):
                out = await tdb.restore_from_telegram_master_index(MagicMock())
            manifest_restore_called.assert_awaited_once()
            self.assertEqual(out.get("nextgen_buckets"), 3)

            # (c) cold_store TypeError must NOT mark _NEXTGEN_MANIFEST_LOADED = True (no sticky-empty)
            tdb._NEXTGEN_MANIFEST_LOADED = False
            with patch.object(cs, "load_evolution_meta", side_effect=TypeError("corrupt meta call")):
                ok_load = tdb._ensure_nextgen_manifest_loaded()
            self.assertFalse(ok_load)
            self.assertFalse(tdb._NEXTGEN_MANIFEST_LOADED)
        finally:
            tdb._NEXTGEN_BUCKET_MANIFEST.clear()
            tdb._NEXTGEN_BUCKET_MANIFEST.update(orig_manifest)
            tdb._NEXTGEN_BUCKET_MSG_REFS.clear()
            tdb._NEXTGEN_BUCKET_MSG_REFS.update(orig_refs)
            tdb._NEXTGEN_MANIFEST_LOADED = orig_loaded
            tdb._MASTER_INDEX_CACHE.clear()
            tdb._MASTER_INDEX_CACHE.update(orig_cache)
            tdb._MASTER_INDEX_LOAD_STATE = orig_state

    # ------------------------------------------------------------------
    # C3r: TESTING=1 uid==1 is_self=True rejected for non-mock / real-like user objects
    # ------------------------------------------------------------------
    async def test_c3r_testing_uid1_is_self_rejected_for_real_user_object(self):
        from nexichat.database import telegram_db as tdb

        with patch.object(tdb.config, "OWNER_ID", 100000001):
            # A real-like SimpleNamespace user with id=1, is_self=True must be rejected even under TESTING=1
            spoofed = SimpleNamespace(
                id=55,
                empty=False,
                text="✦ #MASTER_INDEX ✦",
                from_user=SimpleNamespace(id=1, is_self=True),
                sender_chat=None,
            )
            self.assertFalse(tdb._is_trusted_db_message_sender(spoofed))

            # Genuine configured OWNER_ID passes
            real_owner = SimpleNamespace(
                id=56,
                empty=False,
                text="✦ #MASTER_INDEX ✦",
                from_user=SimpleNamespace(id=100000001, is_self=True),
                sender_chat=None,
            )
            self.assertTrue(tdb._is_trusted_db_message_sender(real_owner))

    # ------------------------------------------------------------------
    # C4r: Partial fetch merges across clients; scrub deletes ONLY confirmed empty=True
    # ------------------------------------------------------------------
    async def test_c4r_partial_fetch_merges_candidates_and_scrub_preserves_omitted_and_untrusted(self):
        from nexichat.database import telegram_db as tdb

        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_dirty = tdb._MASTER_INDEX_DIRTY
        orig_loc = tdb._MASTER_INDEX_LOC
        orig_cd = tdb._TG_FLOODWAIT_UNTIL
        try:
            tdb._TG_FLOODWAIT_UNTIL = 0.0
            m10 = SimpleNamespace(id=10, empty=False, from_user=SimpleNamespace(id=100000001), sender_chat=None)
            m20 = SimpleNamespace(id=20, empty=False, from_user=SimpleNamespace(id=100000001), sender_chat=None)

            # (a) Candidate 1 returns partial [10], main_app returns missing [20] -> merged [10, 20]
            cli1 = MagicMock(is_connected=True)
            cli1.get_messages = AsyncMock(return_value=[m10])
            cli2 = MagicMock(is_connected=True)
            cli2.get_messages = AsyncMock(return_value=[m20])
            with patch("nexichat.nexichat", cli2):
                merged = await tdb.fetch_telegram_messages_by_ids("-100555", [10, 20], client=cli1)
            self.assertEqual([m.id for m in merged], [10, 20])

            # (b) Partial fetch returns only [10] for [10, 20, 30] -> 0 removed (20 & 30 omitted, NOT proven empty)
            tdb._MASTER_INDEX_CACHE = {
                "v": 5,
                "users": {
                    "1": {"peer": "-100555", "msg_ids": [10]},
                    "2": {"peer": "-100555", "msg_ids": [20]},
                    "3": {"peer": "-100555", "msg_ids": [30]},
                },
            }
            tdb._MASTER_INDEX_LOC = ("-100555", 1)
            tdb._MASTER_INDEX_DIRTY = False
            partial_cli = MagicMock(is_connected=True)
            partial_cli.get_messages = AsyncMock(return_value=[m10])
            with patch("nexichat.nexichat", None):
                removed_partial = await tdb.scrub_dead_master_index_pointers(partial_cli, max_check=8)
            self.assertEqual(removed_partial, 0)
            self.assertEqual(tdb._MASTER_INDEX_CACHE["users"]["2"]["msg_ids"], [20])
            self.assertEqual(tdb._MASTER_INDEX_CACHE["users"]["3"]["msg_ids"], [30])

            # (c) Present-but-untrusted (30) preserved; confirmed empty=True (20) removed
            m20_empty = SimpleNamespace(id=20, empty=True, from_user=None, sender_chat=None)
            m30_untrusted = SimpleNamespace(id=30, empty=False, from_user=SimpleNamespace(id=999999), sender_chat=None)
            full_cli = MagicMock(is_connected=True)
            full_cli.get_messages = AsyncMock(return_value=[m10, m20_empty, m30_untrusted])
            with patch("nexichat.nexichat", None):
                removed_exact = await tdb.scrub_dead_master_index_pointers(full_cli, max_check=8)
            self.assertEqual(removed_exact, 1)
            self.assertEqual(tdb._MASTER_INDEX_CACHE["users"]["2"]["msg_ids"], [])
            self.assertEqual(tdb._MASTER_INDEX_CACHE["users"]["3"]["msg_ids"], [30])
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_DIRTY = orig_dirty
            tdb._MASTER_INDEX_LOC = orig_loc
            tdb._TG_FLOODWAIT_UNTIL = orig_cd

    # ------------------------------------------------------------------
    # 5r: Degraded mode blocks shard_router lazy connects & writes; auto_switch respects pinned_idx
    # ------------------------------------------------------------------
    async def test_5r_degraded_mode_blocks_shard_router_and_autoswitch_checks_pinned_first(self):
        import nexichat
        from nexichat.storage_engine.shard_router import MongoShardRouter

        # (a) Degraded mode blocks lazy client creation and shard writes
        router = MongoShardRouter()
        router.configure(
            primary_db=None,
            primary_async_db=None,
            uris=["mongodb://shard1:27017", "mongodb://shard2:27017"],
        )
        router.set_degraded_mode(True)
        self.assertTrue(router.is_degraded)
        self.assertIsNone(router._connect_shard_lazy(0))
        self.assertIsNone(router._connect_async_shard_lazy(0))
        self.assertIsNone(router.get_db_for_user(12345))
        self.assertIsNone(router.get_async_db_for_user(12345))

        # (b) auto_switch=1 checks pinned_idx=2 FIRST and stays on healthy pinned_idx
        probed_urls = []

        class _HealthyMongo:
            def __init__(self, uri, **kw):
                probed_urls.append(uri)
                self.uri = uri
                self.admin = MagicMock()
                self.admin.command = MagicMock(return_value={"ok": 1})
            def close(self):
                pass

        with patch.dict(os.environ, {"MONGO_PRIMARY_INDEX": "2", "MONGO_AUTO_SWITCH_PRIMARY": "1"}):
            res_ok = nexichat._probe_primary_mongo_sync(
                ["mongodb://m1:27017", "mongodb://m2:27017"],
                mongo_cls=_HealthyMongo,
                motor_cls=MagicMock(),
            )
        self.assertIsNotNone(res_ok)
        self.assertEqual(probed_urls[0], "mongodb://m2:27017")
        self.assertEqual(res_ok[0], 2)
        self.assertFalse(nexichat.MONGO_PRIMARY_DEGRADED)

        # (c) All-down + auto_switch=1 -> returns None and sets MONGO_PRIMARY_DEGRADED=True
        class _DeadMongo:
            def __init__(self, uri, **kw):
                self.admin = MagicMock()
                self.admin.command = MagicMock(side_effect=RuntimeError("down"))
            def close(self):
                pass

        with patch.dict(os.environ, {"MONGO_PRIMARY_INDEX": "1", "MONGO_AUTO_SWITCH_PRIMARY": "1"}):
            res_dead = nexichat._probe_primary_mongo_sync(
                ["mongodb://m1:27017", "mongodb://m2:27017"],
                mongo_cls=_DeadMongo,
                motor_cls=MagicMock(),
            )
        self.assertIsNone(res_dead)
        self.assertTrue(nexichat.MONGO_PRIMARY_DEGRADED)

    # ------------------------------------------------------------------
    # 7r: Mid-flight fencing token change aborts TG writes + clone start paths fenced
    # ------------------------------------------------------------------
    async def test_7r_midflight_fencing_aborts_tg_writes_and_clones_fenced(self):
        from nexichat.database import telegram_db as tdb
        from nexichat.storage_engine.instance_lease import instance_leader_lease

        # (a) _upsert_master_index_unlocked aborts if fencing token changes mid-flight
        orig_cache = dict(tdb._MASTER_INDEX_CACHE)
        orig_state = tdb._MASTER_INDEX_LOAD_STATE
        orig_loc = tdb._MASTER_INDEX_LOC
        orig_dirty = tdb._MASTER_INDEX_DIRTY
        try:
            tdb._MASTER_INDEX_CACHE = {"v": 5, "users": {"1": {"peer": "-1001", "msg_ids": [10], "ts": 1.0}}}
            tdb._MASTER_INDEX_LOAD_STATE = "loaded"
            tdb._MASTER_INDEX_LOOKUP_STATUS = "loaded"
            tdb._MASTER_INDEX_LOC = ("-1001", 50)
            tdb._MASTER_INDEX_DIRTY = True

            # Real mid-flight fencing token bump: entry check passes with token=5, then token bumps to 6 before Telegram write!
            orig_tok = instance_leader_lease._fencing_token
            orig_lead = instance_leader_lease._is_leader
            orig_mono = instance_leader_lease._last_renewed_mono
            orig_has_fn = instance_leader_lease.check_fencing_token
            check_calls = [0]

            def _real_check_and_bump(expected_token=None):
                check_calls[0] += 1
                ok = orig_has_fn(expected_token=expected_token)
                if check_calls[0] == 1:
                    instance_leader_lease._fencing_token = 6
                return ok

            send_mock = AsyncMock(return_value=("-1001", 50))
            try:
                instance_leader_lease._is_leader = True
                instance_leader_lease._fencing_token = 5
                instance_leader_lease._last_renewed_mono = time.monotonic()
                with (
                    patch.object(instance_leader_lease, "check_fencing_token", side_effect=_real_check_and_bump),
                    patch.object(tdb, "get_db_chats", return_value=["-1001"]),
                    patch.object(tdb, "_edit_or_send_db_message", send_mock),
                ):
                    ref = await tdb.upsert_master_index(MagicMock())
                self.assertGreaterEqual(check_calls[0], 2, "Mid-flight pre-write fencing check must execute")
                self.assertIsNone(ref)
                send_mock.assert_not_awaited()
                self.assertTrue(tdb._MASTER_INDEX_DIRTY)
            finally:
                instance_leader_lease._fencing_token = orig_tok
                instance_leader_lease._is_leader = orig_lead
                instance_leader_lease._last_renewed_mono = orig_mono
        finally:
            tdb._MASTER_INDEX_CACHE = orig_cache
            tdb._MASTER_INDEX_LOAD_STATE = orig_state
            tdb._MASTER_INDEX_LOC = orig_loc
            tdb._MASTER_INDEX_DIRTY = orig_dirty

        # (b) Both main and clone trees fence all clone startup paths
        for rel, min_cnt in (("nexichat/modules/clones/clone.py", 4), ("nexichat/mplugin/clones/clone.py", 2)):
            src = _read_repo_text(rel)
            self.assertGreaterEqual(
                src.count("instance_leader_lease.check_fencing_token("),
                min_cnt,
                f"Expected all {min_cnt}+ clone startup paths fenced in {rel}",
            )

    # ------------------------------------------------------------------
    # 8r: InMemoryCollection replay retains failed+subsequent ops, preserves delete_many({}), idempotent $inc
    # ------------------------------------------------------------------
    async def test_8r_in_memory_replay_failure_retention_delete_all_and_idempotent_inc(self):
        import nexichat
        from nexichat import InMemoryCollection

        # (a) 20k truncation preserves leading delete_many({})
        col = InMemoryCollection()
        await col.delete_many({})
        col._ops.extend([(i + 10, "insert_one", {"_id": i}) for i in range(20050)])
        col._record_op("insert_one", {"_id": 99999})
        self.assertEqual(col._ops[0][1], "delete_many")
        self.assertEqual(col._ops[0][2], {})

        # (b) $inc update is recorded idempotently as post-update $set (no double-increment on replay)
        col_inc = InMemoryCollection()
        await col_inc.insert_one({"_id": "u1", "count": 5})
        await col_inc.update_one({"_id": "u1"}, {"$inc": {"count": 2}})
        last_op = col_inc._ops[-1]
        self.assertEqual(last_op[1], "update_one")
        self.assertNotIn("$inc", last_op[2][1])
        self.assertEqual(last_op[2][1].get("$set", {}).get("count"), 7)

        # (c) Failed op during migration retains failed + subsequent ops & tombstones
        old_db = nexichat.InMemoryDatabase()
        col_fail = old_db["test_8r_fail"]
        await col_fail.insert_one({"_id": "a", "v": 1})
        await col_fail.update_one({"_id": "a"}, {"$set": {"v": 2}})
        await col_fail.delete_one({"_id": "b"})

        fake_target = MagicMock()
        fake_target.insert_one = AsyncMock(return_value=None)
        fake_target.replace_one = AsyncMock(return_value=None)
        fake_target.update_one = AsyncMock(side_effect=[None, RuntimeError("transient mongo blip")])
        fake_target.delete_one = AsyncMock(return_value=None)
        fake_db = MagicMock()
        fake_db.__getitem__.return_value = fake_target
        await nexichat._migrate_in_memory_writes(old_db, fake_db)
        # Op 0 succeeded, op 1 failed -> ops 1 & 2 MUST be retained!
        self.assertEqual(len(col_fail._ops), 2)
        self.assertEqual(col_fail._ops[0][1], "update_one")
        self.assertEqual(col_fail._ops[1][1], "delete_one")
        self.assertTrue(any((isinstance(t, tuple) and len(t) >= 2 and t[1] == {"_id": "b"}) or (isinstance(t, dict) and t.get("_id") == "b") for t in col_fail._tombstones))

    # ------------------------------------------------------------------
    # Issue 9: /forget across EVERY tier, no resurrection, cross-bot isolation, >2005 forgets, table coverage
    # ------------------------------------------------------------------
    async def test_issue9_forget_every_tier_no_resurrection_cross_bot_and_unlimited_forgets(self):
        from nexichat.ai.chat_flow import handle_forget_command
        from nexichat.database import chatbot as cb, cold_store as cs, store_registry as sr
        from nexichat.storage_engine.graph_snapshots import import_user_docs
        from nexichat.storage_engine.user_graph import user_graph_store

        with tempfile.TemporaryDirectory() as tmpdir:
            cs.set_cold_db_path(os.path.join(tmpdir, "issue9.db"))
            try:
                uid = 820101
                clone_bid = 555001

                # Seed main + clone rows + group row
                cs.append_cold_timeline_turn("dm", user_id=uid, bot_id="main", role="user", sender_name="A", text="main dm secret")
                cs.append_cold_timeline_turn("dm", user_id=uid, bot_id=str(clone_bid), role="user", sender_name="A", text="clone dm secret")
                cs.append_cold_timeline_turn("group", user_id=uid, chat_id=-100777, role="user", sender_name="A", text="shared group msg")
                cs.save_user_learning_profile(uid, {"pos_count": 3, "neg_count": 0, "prefer_length": "short", "preferred_tone": "warm", "last_issue": "", "issue_until": 0.0, "updated_at": time.time()})

                # (f) Clone forget MUST NOT wipe main rows or main global tables!
                receipt_clone = await sr.forget_user_everywhere_async(uid, bot_id=clone_bid)
                self.assertTrue(receipt_clone["ok"])
                self.assertEqual(cs.query_cold_timeline("dm", user_id=uid, bot_id=str(clone_bid)), [])
                self.assertEqual(len(cs.query_cold_timeline("dm", user_id=uid, bot_id="main")), 1)
                self.assertIsNotNone(cs.load_user_learning_profile(uid))

                # (h) Main live /forget wipes main DM + learning profile, retains shared group row by policy
                replies = []
                msg = SimpleNamespace(from_user=SimpleNamespace(id=uid), chat=SimpleNamespace(id=uid, type="private"))
                with patch("nexichat.ai.chat_flow.safe_reply_text", AsyncMock(side_effect=lambda m, txt, **kw: replies.append(txt))):
                    await handle_forget_command(MagicMock(), msg, bot_id=None)
                self.assertEqual(cs.query_cold_timeline("dm", user_id=uid, bot_id="main"), [])
                self.assertIsNone(cs.load_user_learning_profile(uid))
                self.assertEqual(len(cs.query_cold_timeline("group", chat_id=-100777)), 1)

                # (a) Nextgen bucket import_user_docs MUST NOT resurrect forgotten user
                user_graph_store.clear_user(uid)
                restored_ng = import_user_docs(user_graph_store._cache, [{"uid": uid, "name": "Ghost", "ep": [{"t": "old", "ts": time.time() - 60}]}])
                self.assertEqual(restored_ng, 0)
                self.assertIsNone(user_graph_store.get_user(uid))

                # (b) hydrate_from_telegram_snapshot MUST NOT resurrect forgotten user (real "profiles" list schema + positive control)
                control_uid = 820199
                cb._user_vivid_memory.pop(cb._scoped_key(uid, None), None)
                cb._user_vivid_memory.pop(cb._scoped_key(control_uid, None), None)
                hydrated = await cb.hydrate_from_telegram_snapshot({
                    "profiles": [
                        {"user_id": uid, "name": "Ghost", "facts": ["old"], "last_seen": time.time() - 60},
                        {"user_id": control_uid, "name": "ActiveUser", "facts": ["ok"], "last_seen": time.time() - 60},
                    ]
                })
                self.assertNotIn(cb._scoped_key(uid, None), cb._user_vivid_memory)
                self.assertIn(cb._scoped_key(control_uid, None), cb._user_vivid_memory)
                self.assertEqual(hydrated.get("profiles"), 1)

                # (c) import_self_learning_state MUST NOT resurrect forgotten user (real list-of-dicts schema + positive control)
                sl_res = cs.import_self_learning_state({
                    "users": [
                        {"u": uid, "pos": 9, "neg": 0, "len": "long", "tone": "warm", "ts": time.time() - 30},
                        {"u": control_uid, "pos": 5, "neg": 0, "len": "short", "tone": "warm", "ts": time.time() - 30},
                    ],
                    "metrics": {},
                })
                self.assertEqual(sl_res["users"], 1)
                self.assertIsNone(cs.load_user_learning_profile(uid))
                self.assertIsNotNone(cs.load_user_learning_profile(control_uid))

                # (d) import_14d_timeline_bucket_rows without forget_ts_map MUST NOT resurrect forgotten user
                tl_res = cs.import_14d_timeline_bucket_rows([
                    {"s": "dm", "u": uid, "b": "main", "r": "u", "n": "A", "tx": "ghost dm", "ts": time.time() - 60},
                ])
                self.assertEqual(tl_res, 0)

                # (e) Every real cold_store SQLite table is explicitly classified in USER_KEYED or NON_USER_KEYED
                with cs._lock:
                    conn = cs._connect()
                    all_tables = {
                        str(r[0])
                        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
                        if r and r[0] and not any(str(r[0]).startswith(p) for p in ("cold_timeline_fts", "cold_knowledge_fts", "cold_entities_fts", "cold_replies_fts", "cold_qa_fts"))
                    }
                    cs._maybe_close(conn)
                classified = {t[0] for t in cs.USER_KEYED_COLD_TABLES} | set(cs.NON_USER_KEYED_COLD_TABLES) | set(cs.SEPARATE_STORE_USER_TABLES)
                unclassified = all_tables - classified
                self.assertEqual(unclassified, set(), f"Unclassified cold_store tables: {unclassified}")

                # (g) >2005 forgets survive RAM clear / restart without 2000-entry eviction
                base_ts = time.time()
                for i in range(2006):
                    cs.record_dm_forget_ts_cold(900000 + i, base_ts)
                # Simulate restart: clear RAM cache
                cs.clear_dm_forget_cache()
                self.assertGreater(cs.get_dm_forget_ts_cold(900000), 0.0)
                self.assertGreater(cs.get_dm_forget_ts_cold(902005), 0.0)
            finally:
                cs.set_cold_db_path(None)

    # ------------------------------------------------------------------
    # Issue 10 (N3-2): Offline vault (bot_id, user_id, scope) persists across restart,
    # legacy unowned rows quarantined, fail-closed retrieval, forget wipes RAM+SQLite
    # ------------------------------------------------------------------
    async def test_n3_2_offline_vault_scope_survives_restart(self):
        from nexichat.ai import offline_evolution as oe
        from nexichat.database import cold_store as cs
        from nexichat.offline.providers import EvolvedVaultOfflineProvider

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "n3_2.db")
            cs.set_cold_db_path(db_path)
            try:
                oe._OFFLINE_VAULT.clear()
                oe._VAULT_LOADED = False
                # 1. Insert a legacy unowned row BEFORE migration (simulating pre-N3-2 DB)
                conn = sqlite3.connect(db_path)
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS cold_offline_vault (
                        entry_id TEXT PRIMARY KEY,
                        intent TEXT NOT NULL,
                        lang TEXT NOT NULL,
                        trigger_text TEXT NOT NULL,
                        reply_text TEXT NOT NULL,
                        score REAL NOT NULL DEFAULT 1.0,
                        uses INTEGER NOT NULL DEFAULT 0,
                        pos INTEGER NOT NULL DEFAULT 0,
                        neg INTEGER NOT NULL DEFAULT 0,
                        updated_at REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO cold_offline_vault
                    (entry_id, intent, lang, trigger_text, reply_text, score, uses, pos, neg, updated_at)
                    VALUES ('legacy_1', 'general', 'hinglish', 'tera secret password kya hai', 'legacy private reply 4499', 2.0, 2, 2, 0, ?)
                    """,
                    (time.time(),),
                )
                conn.commit()
                conn.close()

                # 2. Persist scoped DM entries for user A (bot 0) and user B (bot 0) and user A (clone bot 777)
                oe.distill_online_reply_for_offline(
                    "mera favorite colour kya hai",
                    "tumhara favorite colour neela hai yaad hai mujhe",
                    user_id=1001,
                    bot_id=0,
                    scope="dm",
                )
                oe.distill_online_reply_for_offline(
                    "mera favorite colour kya hai",
                    "clone bot pe tumhara colour lal hai",
                    user_id=1001,
                    bot_id=777,
                    scope="dm",
                )

                # 3. Simulate full restart (wipe RAM cache, reload from SQLite)
                oe._OFFLINE_VAULT.clear()
                oe._VAULT_LOADED = False
                oe._ensure_vault_loaded()

                # 4. Legacy unowned row MUST be quarantined and NEVER served to any user
                from nexichat.offline.providers import OfflineContext
                provider = EvolvedVaultOfflineProvider()
                leg_hit = provider.resolve(OfflineContext(user_text="tera secret password kya hai", user_id=1001, bot_id=0, is_group=False))
                self.assertIsNone(leg_hit)

                # 5. Live provider serves user 1001's own bot-0 DM entry, NOT bot-777 or other user 2002
                hit_u1_b0 = provider.resolve(OfflineContext(user_text="mera favorite colour kya hai", user_id=1001, bot_id=0, is_group=False))
                self.assertIsNotNone(hit_u1_b0)
                self.assertIn("neela", hit_u1_b0)

                hit_u1_b777 = provider.resolve(OfflineContext(user_text="mera favorite colour kya hai", user_id=1001, bot_id=777, is_group=False))
                self.assertIsNotNone(hit_u1_b777)
                self.assertIn("lal", hit_u1_b777)

                # Fail-closed: different user 2002 or group scope gets None
                self.assertIsNone(provider.resolve(OfflineContext(user_text="mera favorite colour kya hai", user_id=2002, bot_id=0, is_group=False)))
                self.assertIsNone(provider.resolve(OfflineContext(user_text="mera favorite colour kya hai", user_id=1001, bot_id=0, is_group=True)))

                # 6. Bot-scoped forget wipes bot-777 from RAM + SQLite while preserving bot-0
                deleted = oe.delete_user_offline_vault_entries(1001, bot_id=777)
                self.assertGreaterEqual(deleted, 1)
                oe._OFFLINE_VAULT.clear()
                oe._VAULT_LOADED = False
                self.assertIsNone(provider.resolve(OfflineContext(user_text="mera favorite colour kya hai", user_id=1001, bot_id=777, is_group=False)))
                still_b0 = provider.resolve(OfflineContext(user_text="mera favorite colour kya hai", user_id=1001, bot_id=0, is_group=False))
                self.assertIsNotNone(still_b0)
                self.assertIn("neela", still_b0)
            finally:
                oe._OFFLINE_VAULT.clear()
                oe._VAULT_LOADED = False
                cs.set_cold_db_path(None)

    # ------------------------------------------------------------------
    # Issue 11 (V4-5): clear_cold_store preserves schema_migrations, spill/manifest/forget meta,
    # annotation_store, pending_message_store, cold_offline_vault, and rebuilds FTS5
    # ------------------------------------------------------------------
    async def test_v4_5_clear_cold_store_preserves_metadata_stores_and_rebuilds_fts5(self):
        from nexichat.ai import offline_evolution as oe
        from nexichat.database import cold_store as cs

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "v4_5.db")
            cs.set_cold_db_path(db_path)
            try:
                oe._OFFLINE_VAULT.clear()
                oe._VAULT_LOADED = False
                # Seed clearable timeline + FTS text
                cs.append_cold_timeline_turn("dm", user_id=4444, role="user", sender_name="Riya", text="unique_fts_token_zephyr99")
                # Seed preserved evolution meta keys + non-preserved key
                cs.save_evolution_meta("master_index_spill_users", {"1": {"peer": "-1001", "msg_ids": [9]}})
                cs.save_evolution_meta("nextgen_bucket_manifest", {"0": {"gen": 1, "msg_ids": [5]}})
                cs.save_evolution_meta("dm_forget_timestamps", {"main:4444": 1700000000.0})
                cs.save_evolution_meta("master_index_forgotten_users", {"4444": 1700000000.0})
                cs.save_evolution_meta("ephemeral_cache_key", {"x": 1})
                # Seed preserved separate-store tables
                with cs._lock:
                    conn = cs._connect()
                    mig_before = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
                    self.assertGreaterEqual(mig_before, 1)
                    conn.execute("CREATE TABLE IF NOT EXISTS annotation_store (id INTEGER PRIMARY KEY, note TEXT)")
                    conn.execute("INSERT OR REPLACE INTO annotation_store (id, note) VALUES (1, 'keep_me')")
                    conn.execute("CREATE TABLE IF NOT EXISTS pending_message_store (id INTEGER PRIMARY KEY, body TEXT)")
                    conn.execute("INSERT OR REPLACE INTO pending_message_store (id, body) VALUES (1, 'keep_pending')")
                    conn.commit()
                    cs._maybe_close(conn)
                oe.distill_online_reply_for_offline("hello zephyr test", "hi zephyr reply ok", user_id=4444, bot_id=0, scope="dm")

                # Execute clear_cold_store()
                cs.clear_cold_store()

                # 1. Timeline cleared AND FTS5 shadow index immediately returns 0 hits!
                self.assertEqual(cs.query_cold_timeline("dm", user_id=4444), [])
                with cs._lock:
                    conn = cs._connect()
                    fts_hits = conn.execute(
                        "SELECT COUNT(*) FROM cold_timeline_fts WHERE cold_timeline_fts MATCH 'unique_fts_token_zephyr99'"
                    ).fetchone()[0]
                    mig_cnt = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
                    ann_cnt = conn.execute("SELECT COUNT(*) FROM annotation_store").fetchone()[0]
                    pend_cnt = conn.execute("SELECT COUNT(*) FROM pending_message_store").fetchone()[0]
                    vault_cnt = conn.execute("SELECT COUNT(*) FROM cold_offline_vault").fetchone()[0]
                    cs._maybe_close(conn)
                self.assertEqual(fts_hits, 0)
                self.assertGreaterEqual(mig_cnt, 1)
                self.assertEqual(ann_cnt, 1)
                self.assertEqual(pend_cnt, 1)
                self.assertGreaterEqual(vault_cnt, 1)

                # 2. Preserved cold_evolution_meta keys intact; ephemeral key cleared
                self.assertEqual(cs.load_evolution_meta("master_index_spill_users"), {"1": {"peer": "-1001", "msg_ids": [9]}})
                self.assertEqual(cs.load_evolution_meta("nextgen_bucket_manifest"), {"0": {"gen": 1, "msg_ids": [5]}})
                self.assertIn("main:4444", cs.load_evolution_meta("dm_forget_timestamps", default={}))
                self.assertIn("4444", cs.load_evolution_meta("master_index_forgotten_users", default={}))
                self.assertIsNone(cs.load_evolution_meta("ephemeral_cache_key"))
            finally:
                oe._OFFLINE_VAULT.clear()
                oe._VAULT_LOADED = False
                cs.set_cold_db_path(None)


if __name__ == "__main__":
    unittest.main()
