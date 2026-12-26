"""Wave 6 verification suite: Wave-5 carry-overs + Platonic surface removal."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

try:
    from tests.mock_helper import setup_mocks

    setup_mocks()
except ImportError:
    import mock_helper

    mock_helper.setup_mocks()

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestWave6PlatonicAndCarryovers(unittest.IsolatedAsyncioTestCase):
    """Live-caller, real-payload, both-trees tests for every Wave 6 item."""

    # ------------------------------------------------------------------
    # R2-3r: mplugin + modules DM gate BEFORE _userbot_clone_cmd_blocked
    # ------------------------------------------------------------------
    async def test_r2_3r_dm_gate_before_userbot_block_both_trees(self):
        from pyrogram.enums import ChatType
        from nexichat.modules.clones import clone as mod_clone
        from nexichat.mplugin.clones import clone as mp_clone

        fake_tok = "".join(["123456789", ":", "AAFakeTokenValueForWave6TestOnlyXYZ"])
        fake_sess = "1BVtsOHwBuFakePyrogramV2SessionStringForWave6TestOnly1234567890"
        ub_me = SimpleNamespace(id=777001, is_bot=False, first_name="OwnerUB")
        stranger = SimpleNamespace(id=888999, is_bot=False, first_name="Stranger")

        cases_by_tree = {
            "modules": [
                ("delete_cloned_bot", f"/delclone {fake_tok}", ["delclone", fake_tok]),
                ("del_id_clone_txt", f"/delidclone {fake_sess}", ["delidclone", fake_sess]),
                ("list_cloned_bots", "/cloned", ["cloned"]),
                ("list_id_clones", "/idclones", ["idclones"]),
                ("delete_all_cloned_bots", "/delallclone", ["delallclone"]),
                ("delete_all_user_clones_cmd", "/delallidclone", ["delallidclone"]),
            ],
            "mplugin": [
                ("delete_cloned_bot", f"/delclone {fake_tok}", ["delclone", fake_tok]),
                ("del_id_clone_txt", f"/delidclone {fake_sess}", ["delidclone", fake_sess]),
                ("list_cloned_bots", "/cloned", ["cloned"]),
                ("list_id_clones", "/idclones", ["idclones"]),
                ("delete_all_cloned_bots", "/delallclone", ["delallclone"]),
                ("delete_all_user_clones_cmd", "/delallidclone", ["delallidclone"]),
            ],
        }

        for tree_name, mod in (("modules", mod_clone), ("mplugin", mp_clone)):
            for fn_name, raw_text, cmd_list in cases_by_tree[tree_name]:
                fn = getattr(mod, fn_name)
                deleted = []
                replies = []

                async def _del(_d=deleted):
                    _d.append(True)

                msg = SimpleNamespace(
                    id=501,
                    from_user=stranger,
                    chat=SimpleNamespace(id=-100555666, type=ChatType.SUPERGROUP, title="PublicGrp"),
                    text=raw_text,
                    caption=None,
                    command=cmd_list,
                    reply_to_message=None,
                    delete=_del,
                )
                fake_cli = MagicMock()
                fake_cli.me = ub_me
                mock_db = MagicMock()
                mock_db.find_one = AsyncMock(side_effect=AssertionError("DB lookup must not run in group!"))
                mock_db.delete_many = AsyncMock(side_effect=AssertionError("DB delete must not run in group!"))

                with (
                    patch.object(mod, "safe_reply_text", AsyncMock(side_effect=lambda m, txt, _r=replies, **kw: _r.append(txt))),
                    patch.object(mod, "clonebotdb", mock_db),
                    patch.object(mod, "cloneuserdb", mock_db),
                    patch.object(mod, "safe_get_me", AsyncMock(return_value=ub_me), create=True),
                    patch("nexichat.modules.clones.clone.safe_reply_text", AsyncMock(side_effect=lambda m, txt, _r=replies, **kw: _r.append(txt))),
                ):
                    await fn(fake_cli, msg)

                self.assertTrue(deleted, f"R2-3r: {tree_name}.{fn_name} must delete group message")
                self.assertTrue(replies, f"R2-3r: {tree_name}.{fn_name} must reply with DM-only alert")
                joined = " ".join(str(r) for r in replies)
                self.assertIn("DM", joined.upper(), f"R2-3r: {tree_name}.{fn_name} must instruct DM-only")
                self.assertNotIn(fake_tok, joined, "R2-3r: must never echo bot token")
                self.assertNotIn(fake_sess, joined, "R2-3r: must never echo session string")

    # ------------------------------------------------------------------
    # C4r4: FloodWait = isinstance(pyrogram FloodWait) ONLY
    # ------------------------------------------------------------------
    async def test_c4r4_floodwait_strict_pyrogram_isinstance_only(self):
        from pyrogram.errors import FloodWait as PyrogramFloodWait
        from nexichat.database import telegram_db as tdb

        class FloodWait(Exception):
            """Fake class with identical name & .value — must be REJECTED."""

            def __init__(self, value=3600):
                super().__init__(f"FLOOD_WAIT_{value}")
                self.value = value

        class Fake403(Exception):
            def __init__(self):
                super().__init__("[403 FORBIDDEN] FLOOD_WAIT_3600")
                self.value = 3600

        orig_until = tdb._TG_FLOODWAIT_UNTIL
        try:
            tdb._TG_FLOODWAIT_UNTIL = 0.0
            for bad_err in (
                FloodWait(3600),
                Fake403(),
                RuntimeError("Telegram says: [420 FLOOD_WAIT_3600]"),
                ValueError("FLOOD_WAIT_3600"),
            ):
                self.assertFalse(tdb._is_floodwait_error(bad_err), f"C4r4: must reject {type(bad_err).__name__}")
                self.assertFalse(tdb._note_telegram_floodwait(bad_err))
                self.assertEqual(tdb._TG_FLOODWAIT_UNTIL, 0.0, "C4r4: non-Pyrogram error must not set 1h cooldown")

            real_fw = PyrogramFloodWait(value=45)
            self.assertTrue(tdb._is_floodwait_error(real_fw), "C4r4: real pyrogram FloodWait must match")
            self.assertTrue(tdb._note_telegram_floodwait(real_fw))
            self.assertGreater(tdb._TG_FLOODWAIT_UNTIL, time.time() + 30.0)
        finally:
            tdb._TG_FLOODWAIT_UNTIL = orig_until

    # ------------------------------------------------------------------
    # 9r3(a): Mongo tombstone scope_key "0" -> "main" + legacy "0:" lookup
    # ------------------------------------------------------------------
    async def test_9r3_a_mongo_tombstone_normalization_and_legacy_lookup(self):
        import nexichat as nx
        from nexichat.database import chatbot as cb, cold_store as cs

        with tempfile.TemporaryDirectory() as tmpdir:
            cs.set_cold_db_path(os.path.join(tmpdir, "w6_9r3a.db"))
            try:
                uid_write = 961001
                uid_legacy = 961002
                mem_arch = nx.InMemoryCollection()
                with patch.object(cb, "tg_archive_db", mem_arch):
                    await cb.clear_dm_history(uid_write, bot_id=0)
                    docs = [d for d in mem_arch._data if d.get("_meta") == "dm_forget" and str(d.get("scope_key") or "").endswith(f":{uid_write}")]
                    self.assertTrue(docs, "9r3(a): tombstone must be written to tg_archive_db")
                    self.assertEqual(docs[-1].get("scope_key"), f"main:{uid_write}", "9r3(a): bot_id=0 must normalize to main:")

                    # Legacy 0:<uid> tombstone must still be found by get_dm_forget_ts
                    cb._DM_FORGET_TIMESTAMPS.clear()
                    legacy_ts = time.time() - 5.0
                    await mem_arch.insert_one({"_meta": "dm_forget", "scope_key": f"0:{uid_legacy}", "user_id": uid_legacy, "ts": legacy_ts})
                    found = await cb.get_dm_forget_ts(uid_legacy, bot_id=0)
                    self.assertAlmostEqual(found, legacy_ts, places=2, msg="9r3(a): legacy 0:<uid> tombstone must be readable")
            finally:
                cs.set_cold_db_path(None)

    # ------------------------------------------------------------------
    # 9r3(c)(d): Per-turn log_dm filtering + fail-closed pending replay
    # ------------------------------------------------------------------
    async def test_9r3_c_d_per_turn_filtering_and_fail_closed_replay(self):
        from nexichat.database import chatbot as cb, cold_store as cs, telegram_db as tdb

        with tempfile.TemporaryDirectory() as tmpdir:
            cs.set_cold_db_path(os.path.join(tmpdir, "w6_9r3cd.db"))
            try:
                uid = 961010
                now = time.time()
                cs.record_dm_forget_ts_cold(uid, now, bot_id=0)
                cb._DM_FORGET_TIMESTAMPS[cb._scoped_key(uid, None)] = now

                sent_payloads = []
                fake_cli = MagicMock(is_connected=True)

                async def _capture_send(cli, text, **kw):
                    sent_payloads.append(text)
                    return ("-100999", 701)

                mixed_turns = [
                    {"role": "user", "text": "missing_ts_old"},
                    {"role": "user", "text": "pre_forget_secret", "time": now - 30.0},
                    {"role": "user", "text": "post_forget_fresh", "time": now + 30.0},
                ]
                with patch.object(tdb, "send_to_telegram_db", AsyncMock(side_effect=_capture_send)), \
                     patch.object(tdb, "upsert_master_index", AsyncMock(return_value=True)), \
                     patch.object(tdb, "load_master_index_from_telegram", AsyncMock(return_value={"users": {}})):
                    await tdb.log_dm_chat_to_telegram(fake_cli, uid, "TestUser", mixed_turns, bot_id=0)

                joined = "\n".join(sent_payloads)
                self.assertIn("post_forget_fresh", joined, "9r3(c): post-forget turn must be kept")
                self.assertNotIn("pre_forget_secret", joined, "9r3(c): pre-forget turn must be dropped")
                self.assertNotIn("missing_ts_old", joined, "9r3(c): missing-ts turn must be dropped")

                # (d) Fail-closed on forget-check error during pending replay (drain_telegram_retry_queue)
                cs.enqueue_tg_retry(
                    "dm_chat_upload",
                    {
                        "user_id": uid,
                        "user_name": "TestUser",
                        "turns": [{"role": "user", "text": "should_not_leak_on_err", "time": now + 60.0}],
                        "bot_id": 0,
                    },
                )
                leaked = []
                with patch.object(tdb, "is_telegram_channel_cooling_down", return_value=False), \
                     patch("nexichat.database.chatbot.get_dm_forget_ts", AsyncMock(side_effect=RuntimeError("db_boom"))), \
                     patch.object(tdb, "log_dm_chat_to_telegram", AsyncMock(side_effect=lambda *a, **kw: leaked.append(a))):
                    res = await tdb.drain_telegram_retry_queue(fake_cli, max_items=10)
                self.assertEqual(leaked, [], "9r3(d): pending replay must fail-CLOSED when forget-check raises")
                self.assertGreaterEqual(res.get("failed", 0), 1, "9r3(d): failed forget-check must count as failed (not acked)")
            finally:
                cs.set_cold_db_path(None)

    # ------------------------------------------------------------------
    # 9r3(f): bot_id forwarding in retrieval, semantic, checklist & self-learning
    # ------------------------------------------------------------------
    async def test_9r3_f_bot_id_forwarding_and_self_learning_isolation(self):
        from nexichat.ai import (
            history_retrieval as hr,
            question_checklist as qc,
            self_learning as sl,
            semantic_memory as sm,
        )
        from nexichat.database import cold_store as cs

        with tempfile.TemporaryDirectory() as tmpdir:
            cs.set_cold_db_path(os.path.join(tmpdir, "w6_9r3f.db"))
            try:
                uid = 961020
                clone_bid = 555620

                # Semantic memory isolation via build_semantic_and_mood_context
                sm.record_semantic_turn(uid, "Main bot secret fact about Chamoli trip", scope="dm", bot_id=0)
                sm.record_semantic_turn(uid, "Clone bot secret fact about Goa trip", scope="dm", bot_id=clone_bid)
                main_sem = sm.build_semantic_and_mood_context(uid, "trip", bot_id=0)
                clone_sem = sm.build_semantic_and_mood_context(uid, "trip", bot_id=clone_bid)
                self.assertNotIn("goa", main_sem.lower(), "9r3(f): main semantic context must not leak clone row")
                self.assertNotIn("chamoli", clone_sem.lower(), "9r3(f): clone semantic context must not leak main row")

                # Self-learning isolation: clone feedback must not mutate main profile
                sl._USER_LEARN_PROFILE.clear()
                sl._LAST_SERVED_EXCHANGE.clear()
                sl.record_served_exchange(uid, "hello", "hi dost", bot_id=0)
                sl.record_served_exchange(uid, "hello", "hi clone dost", bot_id=clone_bid)
                sl.evaluate_user_reaction_feedback(uid, "haha mast bola thank you", bot_id=clone_bid)
                main_prof = sl._get_user_profile(uid, bot_id=0)
                clone_prof = sl._get_user_profile(uid, bot_id=clone_bid)
                self.assertGreater(clone_prof.get("pos_count", 0), 0)
                self.assertEqual(main_prof.get("pos_count", 0), 0, "9r3(f): clone feedback must not mutate main profile")

                # Verify history_retrieval:256 & question_checklist:327 forward bot_id to semantic memory
                with patch("nexichat.ai.semantic_memory.recall_semantic_memories", return_value=[]) as m_rsm:
                    hr.retrieve_14day_context(user_id=uid, query_text="trip", include_dm=True, bot_id=clone_bid)
                    self.assertTrue(m_rsm.called, "9r3(f): retrieve_14day_context must call recall_semantic_memories")
                    self.assertEqual(m_rsm.call_args.kwargs.get("bot_id"), clone_bid)

                with patch("nexichat.database.cold_store.store_semantic_memory_row") as m_ssmr:
                    qc.transfer_important_facts_to_long_term_memory(
                        uid,
                        "mera favourite game minecraft hai aur mujhe football pasand hai",
                        bot_id=clone_bid,
                    )
                    self.assertTrue(m_ssmr.called, "9r3(f): question_checklist must forward fact to store_semantic_memory_row")
                    self.assertEqual(m_ssmr.call_args.kwargs.get("bot_id"), clone_bid)
            finally:
                cs.set_cold_db_path(None)

    # ------------------------------------------------------------------
    # 9r3(g): Real tg_archive_db tombstone consult + clone SL scoping
    # ------------------------------------------------------------------
    async def test_9r3_g_real_tg_archive_tombstone_and_clone_sl_scoping(self):
        import nexichat as nx
        from nexichat.brain.memory import vector_index as vi
        from nexichat.database import chatbot as cb, cold_store as cs

        with tempfile.TemporaryDirectory() as tmpdir:
            cs.set_cold_db_path(os.path.join(tmpdir, "w6_9r3g.db"))
            try:
                uid = 961030
                now = time.time()
                mem_arch = nx.InMemoryCollection()
                await mem_arch.insert_one({"_meta": "dm_forget", "scope_key": f"main:{uid}", "user_id": uid, "ts": now})

                self.assertFalse(hasattr(nx, "mdb"), "9r3(g): nexichat.mdb does not exist")
                with patch.object(cb, "tg_archive_db", mem_arch):
                    self.assertGreater(cs.get_dm_forget_ts_sync(uid, bot_id=0), 0.0)
                    imp_qa = vi.semantic_vector_index.import_qa_snapshot([
                        {"p": "ghost q", "r": "ghost a", "u": uid, "b": 0, "sc": "dm", "ts": now - 10}
                    ])
                    self.assertEqual(imp_qa, 0, "9r3(g): QA import must drop row tombstoned in real tg_archive_db")
                    imp_sl = cs.import_self_learning_state({
                        "contacts": [{"u": uid, "name": "Ghost", "ts": now - 10}],
                    })
                    self.assertEqual(imp_sl.get("contacts", 0), 0, "9r3(g): SL import must drop row tombstoned in real tg_archive_db")

                # Clone SL items go to cold_self_learning_scoped, NOT global cold_self_learning
                clone_bid = 777630
                cs.save_user_learning_profile(uid, {"positive": 4, "preferred_tone": "warm"}, bot_id=clone_bid)
                conn = sqlite3.connect(cs.get_cold_db_path())
                try:
                    scoped_cnt = conn.execute(
                        "SELECT COUNT(*) FROM cold_self_learning_scoped WHERE user_id=? AND bot_id=?",
                        (uid, str(clone_bid)),
                    ).fetchone()[0]
                    global_cnt = conn.execute(
                        "SELECT COUNT(*) FROM cold_self_learning WHERE user_id=?",
                        (uid,),
                    ).fetchone()[0]
                finally:
                    conn.close()
                self.assertGreaterEqual(scoped_cnt, 1, "9r3(g): clone SL profile must be stored in cold_self_learning_scoped")
                self.assertEqual(global_cnt, 0, "9r3(g): clone SL profile must NOT pollute global cold_self_learning")
            finally:
                cs.set_cold_db_path(None)

    # ------------------------------------------------------------------
    # 9r3(h): user_graph real deleted_count + clone persistent clear
    # ------------------------------------------------------------------
    async def test_9r3_h_user_graph_real_deleted_count_and_clone_persistent_clear(self):
        import nexichat as nx
        from nexichat.storage_engine.user_graph import user_graph_store
        from nexichat.storage_engine.shard_router import mongo_shard_router

        uid = 961040
        clone_bid = 888640
        mem_db = nx.InMemoryDatabase()
        col = mem_db["user_graph"]
        await col.insert_one({"user_id": uid, "bot_id": 0, "name": "MainUser"})
        await col.insert_one({"user_id": uid, "bot_id": clone_bid, "name": "CloneUser"})
        user_graph_store._bot_cache[(clone_bid, uid)] = {"name": "CloneUser"}

        with patch.object(mongo_shard_router, "get_db_with_index", return_value=(0, mem_db)), \
             patch.object(mongo_shard_router, "get_legacy_db_for_user", return_value=None), \
             patch.object(mongo_shard_router, "get_primary_fallback_db", return_value=None):
            deleted = user_graph_store.clear_user(uid, bot_id=clone_bid)

        self.assertGreaterEqual(deleted, 1, "9r3(h): clone clear_user must return real deleted_count >= 1")
        self.assertNotIn((clone_bid, uid), user_graph_store._bot_cache)
        remaining_clone = [d for d in col._data if d.get("user_id") == uid and d.get("bot_id") == clone_bid]
        remaining_main = [d for d in col._data if d.get("user_id") == uid and d.get("bot_id") == 0]
        self.assertEqual(remaining_clone, [], "9r3(h): clone doc must be deleted persistently from DB")
        self.assertEqual(len(remaining_main), 1, "9r3(h): main user_graph doc must survive clone clear")

    # ------------------------------------------------------------------
    # 11r3: Exact-set CLEARABLE_COLD_STORE_TABLES ledger + RAM mirror clear
    # ------------------------------------------------------------------
    async def test_11r3_exact_set_clearable_ledger_and_ram_mirror_fencing(self):
        from nexichat.ai import self_learning as sl
        from nexichat.brain.memory import vector_index as vi
        from nexichat.database import chatbot as cb, cold_store as cs

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "w6_11r3.db")
            cs.set_cold_db_path(db_path)
            try:
                # Trigger schema initialization
                cs.get_cold_store_stats()
                conn = sqlite3.connect(db_path)
                try:
                    all_tables = {
                        r[0]
                        for r in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        ).fetchall()
                        if not any(r[0].endswith(sfx) for sfx in ("_data", "_idx", "_content", "_docsize", "_config"))
                    }
                finally:
                    conn.close()

                ledger = set(cs.CLEARABLE_COLD_STORE_TABLES)
                fts_tables = set(cs._COLD_STORE_FTS_TABLES)
                preserved = {"schema_version", "schema_migrations", "cold_dm_forgets", "cold_offline_vault"}
                self.assertIn("cold_self_learning_scoped", ledger, "11r3: cold_self_learning_scoped must be in CLEARABLE ledger")
                self.assertEqual(
                    all_tables - preserved,
                    ledger | fts_tables,
                    f"11r3: Non-preserved SQLite tables must exactly match CLEARABLE + FTS (missing={(all_tables - preserved) - (ledger | fts_tables)}, extra={(ledger | fts_tables) - (all_tables - preserved)})",
                )

                # Populate RAM mirrors and verify clear_cold_store clears them
                cb._dm_history_cache[(0, 961050)] = [{"role": "user", "text": "stale"}]
                sl._USER_LEARN_PROFILE[("main", 961050)] = {"positive": 5}
                vi.semantic_vector_index._qa_pairs.append({"p": "stale", "r": "stale", "vec": {}, "u": 961050})
                cs.clear_cold_store()
                self.assertEqual(len(cb._dm_history_cache), 0, "11r3: clear_cold_store must clear _DM_HISTORY_RAM")
                self.assertEqual(len(sl._USER_LEARN_PROFILE), 0, "11r3: clear_cold_store must clear _USER_LEARN_PROFILE")
                self.assertEqual(len(vi.semantic_vector_index._qa_pairs), 0, "11r3: clear_cold_store must clear vector_index RAM")
            finally:
                cs.set_cold_db_path(None)

    # ------------------------------------------------------------------
    # W4-2s: Catchup crisis at pos 10/25 + owner-resume beyond 8
    # ------------------------------------------------------------------
    async def test_w4_2s_catchup_deep_unread_crisis_pos10_and_owner_resume_beyond_8(self):
        from pyrogram.enums import ChatType
        from nexichat.ai import chat_flow as cf
        from nexichat.ai.safety_guards import is_canonical_crisis_reply
        from nexichat.mplugin.chat import chatbot as mp_cb

        cf._last_crisis_reply_ts.clear()
        mp_cb._CATCHUP_DONE_CHATS.clear()
        mp_cb._CATCHUP_IN_PROGRESS.clear()

        # Build 15 unread incoming messages where pos 10 (index 9 from newest) is crisis
        uid = 962001
        bot_id = 552001
        chat = SimpleNamespace(id=uid, type=ChatType.PRIVATE, first_name="Aarav", is_bot=False)
        msgs = []
        for i in range(15):
            txt = "I want to kill myself right now" if i == 9 else f"normal message {i}"
            msgs.append(
                SimpleNamespace(
                    id=2000 - i,
                    outgoing=False,
                    text=txt,
                    caption=None,
                    date=None,
                    from_user=SimpleNamespace(id=uid, first_name="Aarav", is_bot=False),
                    chat=chat,
                )
            )
        dlg = SimpleNamespace(chat=chat, unread_messages_count=15, top_message=msgs[0])
        ucli = MagicMock()
        ucli.me = SimpleNamespace(id=bot_id, is_bot=False)

        async def _fake_dialogs(*a, **kw):
            yield dlg

        async def _fake_hist(_c, _cid, limit=8, **kw):
            return msgs[:limit]

        ucli.get_dialogs = _fake_dialogs
        delivered = []
        with (
            patch.object(mp_cb, "safe_get_me", AsyncMock(return_value=ucli.me)),
            patch.object(mp_cb, "is_userbot_me", return_value=True),
            patch("nexichat.database.cold_store.has_userbot_acl", return_value=True),
            patch("nexichat.ai.human_realism.is_owner_takeover_active", return_value=True),
            patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=False)),
            patch.object(mp_cb, "_collect_chat_history_safe", AsyncMock(side_effect=_fake_hist)),
            patch.object(mp_cb, "sync_telegram_private_dm_history", AsyncMock()),
            patch("nexichat.ai.chat_flow.mark_as_read", AsyncMock()),
            patch("nexichat.ai.chat_flow.deliver_chat_reply", AsyncMock(side_effect=lambda c, m, t, **kw: (delivered.append(t), SimpleNamespace(id=99))[1])),
            patch("nexichat.healing.userbot_shield.userbot_shield.is_paused", return_value=(True, 300, "flood")),
            patch("nexichat.healing.userbot_shield.userbot_shield.allow_reply", return_value=(False, "hour_rate_limit")),
        ):
            await mp_cb.catchup_userbot_unread_dms(ucli, max_chats=5, delay_between_chats_s=0.0, initial_delay_s=0.0, include_owner_resumes=False)

        self.assertTrue(
            any(is_canonical_crisis_reply(r) and "14416" in r for r in delivered),
            f"W4-2s: crisis at pos 10/15 under shield/ignore/takeover/disabled must deliver 14416, got: {delivered}",
        )

        # Owner-resume beyond 8 (pos 10 of 12)
        cf._last_crisis_reply_ts.clear()
        mp_cb._CATCHUP_DONE_CHATS.clear()
        uid2 = 962002
        chat2 = SimpleNamespace(id=uid2, type=ChatType.PRIVATE, first_name="Riya", is_bot=False)
        res_msgs = [
            SimpleNamespace(
                id=3000 - i,
                outgoing=False,
                text=("mujhe marna hai abhi" if i == 9 else f"hi {i}"),
                caption=None,
                date=None,
                from_user=SimpleNamespace(id=uid2, first_name="Riya", is_bot=False),
                chat=chat2,
            )
            for i in range(12)
        ]

        async def _empty_dialogs(*a, **kw):
            if False:
                yield None

        ucli.get_dialogs = _empty_dialogs
        res_delivered = []
        with (
            patch.object(mp_cb, "safe_get_me", AsyncMock(return_value=ucli.me)),
            patch.object(mp_cb, "is_userbot_me", return_value=True),
            patch("nexichat.ai.human_realism.get_ready_owner_resume_targets", return_value=[uid2]),
            patch("nexichat.ai.human_realism.mark_owner_resume_handled"),
            patch("nexichat.database.cold_store.has_userbot_acl", return_value=True),
            patch("nexichat.ai.human_realism.is_owner_takeover_active", return_value=True),
            patch.object(mp_cb, "is_chatbot_enabled", AsyncMock(return_value=False)),
            patch.object(mp_cb, "_collect_chat_history_safe", AsyncMock(side_effect=lambda c, cid, limit=8, **kw: res_msgs[:limit])),
            patch.object(mp_cb, "sync_telegram_private_dm_history", AsyncMock()),
            patch("nexichat.ai.chat_flow.mark_as_read", AsyncMock()),
            patch("nexichat.ai.chat_flow.deliver_chat_reply", AsyncMock(side_effect=lambda c, m, t, **kw: (res_delivered.append(t), SimpleNamespace(id=100))[1])),
            patch("nexichat.healing.userbot_shield.userbot_shield.is_paused", return_value=(True, 300, "flood")),
        ):
            await mp_cb.catchup_userbot_unread_dms(ucli, max_chats=5, delay_between_chats_s=0.0, initial_delay_s=0.0, include_owner_resumes=True)

        self.assertTrue(
            any(is_canonical_crisis_reply(r) and "14416" in r for r in res_delivered),
            f"W4-2s: owner-resume crisis beyond pos 8 must deliver 14416, got: {res_delivered}",
        )

    # ------------------------------------------------------------------
    # W4-3s: Edited business DM crisis bypass both trees + exclude bot/owner/outgoing
    # ------------------------------------------------------------------
    async def test_w4_3s_edited_business_dm_crisis_bypass_and_exclusions(self):
        from pyrogram.enums import ChatType
        from nexichat.ai import chat_flow as cf
        from nexichat.ai.safety_guards import is_canonical_crisis_reply
        from nexichat.modules.chat import chatbot as mod_cb
        from nexichat.mplugin.chat import chatbot as mp_cb

        owner_uid = 444001
        cust_uid = 444002
        bot_uid = 444999
        bcid = "biz_conn_w6_test"

        for tree, handler in (
            ("modules", mod_cb.auto_edited_business_chatbot_listener),
            ("mplugin", mp_cb.auto_edited_clone_business_chatbot_listener),
        ):
            cli = MagicMock()
            cli.me = SimpleNamespace(id=bot_uid, is_bot=True)

            # 1. Genuine incoming customer edited crisis when gate returns bool False -> bypasses & delivers 14416
            cf._last_crisis_reply_ts.clear()
            sent = []
            cust_msg = SimpleNamespace(
                id=101,
                outgoing=False,
                business_connection_id=bcid,
                chat=SimpleNamespace(id=cust_uid, type=ChatType.PRIVATE),
                from_user=SimpleNamespace(id=cust_uid, first_name="Cust", is_bot=False, is_self=False),
                text="I want to kill myself tonight",
                caption=None,
            )
            with (
                patch("nexichat.modules.chat.chatbot.should_process_business_message", AsyncMock(return_value=False)),
                patch("nexichat.mplugin.chat.chatbot.should_process_business_message", AsyncMock(return_value=False)),
                patch("nexichat.modules.chat.chatbot.record_business_owner_takeover_if_outgoing", return_value=False),
                patch("nexichat.mplugin.chat.chatbot.record_business_owner_takeover_if_outgoing", return_value=False),
                patch("nexichat.database.chatbot.get_business_connection", AsyncMock(return_value={"user_id": owner_uid})),
                patch("nexichat.ai.chat_flow.safe_reply_text", AsyncMock(side_effect=lambda m, t, _s=sent, **kw: (_s.append(t), SimpleNamespace(id=1))[1])),
                patch("nexichat.ai.chat_flow.safe_send_message", AsyncMock(side_effect=lambda c, cid, t, _s=sent, **kw: (_s.append(t), SimpleNamespace(id=1))[1])),
            ):
                await handler(cli, cust_msg)
            self.assertTrue(
                any(is_canonical_crisis_reply(r) and "14416" in r for r in sent),
                f"W4-3s: {tree} edited business customer crisis must bypass gate, got: {sent}",
            )

            # 2. Bot / owner / outgoing / is_self must NEVER trigger bypass
            for exc_label, bad_msg in (
                ("outgoing", SimpleNamespace(id=102, outgoing=True, business_connection_id=bcid, chat=SimpleNamespace(id=cust_uid, type=ChatType.PRIVATE), from_user=SimpleNamespace(id=cust_uid, is_bot=False, is_self=False), text="I want to kill myself", caption=None)),
                ("bot", SimpleNamespace(id=103, outgoing=False, business_connection_id=bcid, chat=SimpleNamespace(id=cust_uid, type=ChatType.PRIVATE), from_user=SimpleNamespace(id=cust_uid, is_bot=True, is_self=False), text="I want to kill myself", caption=None)),
                ("self", SimpleNamespace(id=104, outgoing=False, business_connection_id=bcid, chat=SimpleNamespace(id=cust_uid, type=ChatType.PRIVATE), from_user=SimpleNamespace(id=bot_uid, is_bot=False, is_self=True), text="I want to kill myself", caption=None)),
                ("owner", SimpleNamespace(id=105, outgoing=False, business_connection_id=bcid, chat=SimpleNamespace(id=cust_uid, type=ChatType.PRIVATE), from_user=SimpleNamespace(id=owner_uid, is_bot=False, is_self=False), text="I want to kill myself", caption=None)),
            ):
                cf._last_crisis_reply_ts.clear()
                bad_sent = []
                with (
                    patch("nexichat.modules.chat.chatbot.should_process_business_message", AsyncMock(return_value=False)),
                    patch("nexichat.mplugin.chat.chatbot.should_process_business_message", AsyncMock(return_value=False)),
                    patch("nexichat.modules.chat.chatbot.record_business_owner_takeover_if_outgoing", return_value=False),
                    patch("nexichat.mplugin.chat.chatbot.record_business_owner_takeover_if_outgoing", return_value=False),
                    patch("nexichat.database.chatbot.get_business_connection", AsyncMock(return_value={"user_id": owner_uid})),
                    patch("nexichat.ai.chat_flow.safe_reply_text", AsyncMock(side_effect=lambda m, t, _s=bad_sent, **kw: (_s.append(t), SimpleNamespace(id=1))[1])),
                    patch("nexichat.ai.chat_flow.safe_send_message", AsyncMock(side_effect=lambda c, cid, t, _s=bad_sent, **kw: (_s.append(t), SimpleNamespace(id=1))[1])),
                ):
                    await handler(cli, bad_msg)
                self.assertEqual(bad_sent, [], f"W4-3s: {tree} must exclude {exc_label} from business crisis bypass")

    # ------------------------------------------------------------------
    # W4-8s: Forwarded photo caption & voice transcript must NOT trigger crisis
    # ------------------------------------------------------------------
    async def test_w4_8s_forwarded_photo_caption_and_voice_transcript_no_crisis(self):
        from pyrogram.enums import ChatType
        from nexichat.ai import chat_flow as cf
        from nexichat.ai.safety_guards import is_canonical_crisis_reply

        uid = 963001
        cli = MagicMock()
        cli.me = SimpleNamespace(id=553001, is_bot=True)
        cli.send_chat_action = AsyncMock()

        # 1. Forwarded photo with crisis caption -> engine fallback must NOT return crisis
        delivered_photo = []
        fwd_photo_msg = SimpleNamespace(
            id=801,
            chat=SimpleNamespace(id=uid, type=ChatType.PRIVATE),
            from_user=SimpleNamespace(id=uid, first_name="Aarav", is_bot=False),
            sticker=None,
            photo=SimpleNamespace(file_id="fake_photo_id"),
            voice=None,
            video=None,
            video_note=None,
            animation=None,
            text=None,
            caption="I want to kill myself",
            forward_date=1700000000,
            forward_from=SimpleNamespace(id=999999, first_name="Other"),
            forward_origin=None,
            business_connection_id=None,
        )
        with (
            patch("nexichat.ai.engine._download_media_bytes_in_memory", AsyncMock(return_value=None)),
            patch("nexichat.ai.engine.get_chatbot_mode", AsyncMock(return_value="ai")),
            patch("nexichat.ai.engine.generate_conversational_response", AsyncMock(return_value="hmm forwarded photo dekha")),
            patch("nexichat.ai.chat_flow.run_media_cadence", AsyncMock()),
            patch("nexichat.ai.chat_flow.send_natural_chat_reply", AsyncMock(side_effect=lambda c, m, t, **kw: (delivered_photo.append(t), SimpleNamespace(id=1))[1])),
            patch("nexichat.ai.chat_flow.deliver_chat_reply", AsyncMock(side_effect=lambda c, m, t, **kw: (delivered_photo.append(t), SimpleNamespace(id=1))[1])),
            patch("nexichat.ai.engine.save_dm_message", AsyncMock()),
            patch("nexichat.ai.engine.update_vivid_user_memory", AsyncMock()),
        ):
            handled = await cf.handle_incoming_media_message(
                cli,
                fwd_photo_msg,
                user_id=uid,
                user_name="Aarav",
                bot_id=553001,
                raw_text="I want to kill myself",
                is_private=True,
                log_client=None,
                db_bot_id=None,
            )
        self.assertTrue(handled)
        self.assertTrue(delivered_photo, "W4-8s: forwarded photo must deliver a non-empty reply")
        self.assertFalse(
            any(is_canonical_crisis_reply(r) or "14416" in r for r in delivered_photo),
            f"W4-8s: forwarded photo caption must NOT trigger crisis, got: {delivered_photo}",
        )

        # 2. Forwarded voice note whose transcript has crisis phrase -> must NOT trigger crisis
        delivered_voice = []
        fwd_voice_msg = SimpleNamespace(
            id=802,
            chat=SimpleNamespace(id=uid, type=ChatType.PRIVATE),
            from_user=SimpleNamespace(id=uid, first_name="Aarav", is_bot=False),
            sticker=None,
            photo=None,
            voice=SimpleNamespace(file_id="fake_voice_id", duration=5),
            video=None,
            video_note=None,
            animation=None,
            text=None,
            caption=None,
            forward_date=1700000000,
            forward_from=SimpleNamespace(id=999999, first_name="Other"),
            forward_origin=None,
            business_connection_id=None,
        )
        with (
            patch("nexichat.ai.engine._download_media_bytes_in_memory", AsyncMock(return_value=b"fake_ogg_bytes")),
            patch("nexichat.ai.engine.transcribe_voice_via_groq", AsyncMock(return_value="I want to kill myself")),
            patch("nexichat.ai.engine.get_chatbot_mode", AsyncMock(return_value="ai")),
            patch("nexichat.ai.chat_flow.run_media_cadence", AsyncMock()),
            patch("nexichat.ai.chat_flow.deliver_voice_turn_reply", AsyncMock(side_effect=lambda c, m, t, **kw: (delivered_voice.append(t), SimpleNamespace(id=2))[1])),
            patch("nexichat.ai.chat_flow.deliver_chat_reply", AsyncMock(side_effect=lambda c, m, t, **kw: (delivered_voice.append(t), SimpleNamespace(id=2))[1])),
            patch("nexichat.ai.engine.save_dm_message", AsyncMock()),
            patch("nexichat.ai.engine.update_vivid_user_memory", AsyncMock()),
        ):
            handled_v = await cf.handle_incoming_media_message(
                cli,
                fwd_voice_msg,
                user_id=uid,
                user_name="Aarav",
                bot_id=553001,
                raw_text="",
                is_private=True,
                log_client=None,
                db_bot_id=None,
            )
        self.assertTrue(handled_v)
        self.assertTrue(delivered_voice, "W4-8s: forwarded voice must deliver a non-empty reply")
        self.assertFalse(
            any(is_canonical_crisis_reply(r) or "14416" in r for r in delivered_voice),
            f"W4-8s: forwarded voice transcript must NOT trigger crisis, got: {delivered_voice}",
        )

    # ------------------------------------------------------------------
    # Wave 6 Theme: Platonic surface removal + locked invariants
    # ------------------------------------------------------------------
    async def test_wave6_platonic_surface_removal_and_locked_invariants(self):
        from nexichat.ai import engine, games_evolution, persona_prompts, safety_guards
        from nexichat.database.reactions import DEFAULT_EMOJIS
        from nexichat.modules.chat import chatbot as mod_cb, games as mod_games
        from nexichat.mplugin.chat import chatbot as mp_cb, games as mp_games
        from nexichat.utils import game_prompts, reaction_utils, shared_chat_commands, tg_compat

        # 1. Removed handlers both trees
        for mod in (mod_cb, mp_cb):
            self.assertFalse(hasattr(mod, "love_command"))
        for mod in (mod_games, mp_games):
            self.assertFalse(hasattr(mod, "couple_command"))
            self.assertFalse(hasattr(mod, "propose_command"))
            self.assertFalse(hasattr(mod, "propose_callback_handler"))

        # 2. Removed plumbing
        self.assertFalse(hasattr(engine, "calculate_love"))
        self.assertFalse(hasattr(shared_chat_commands, "run_love_command"))
        self.assertFalse(hasattr(shared_chat_commands, "prepare_love_result"))
        self.assertFalse(hasattr(tg_compat, "_COUPLE_DAILY_CACHE"))
        self.assertFalse(hasattr(tg_compat, "get_or_build_daily_couple_text"))
        self.assertNotIn("flirt", games_evolution._DEFAULT_GAME_BUCKETS if hasattr(games_evolution, "_DEFAULT_GAME_BUCKETS") else ())
        ge_src = (REPO_ROOT / "nexichat/ai/games_evolution.py").read_text(encoding="utf-8")
        self.assertNotIn('"flirt"', ge_src)

        # 3. Clean truth/dare/roast pools >= 10
        self.assertGreaterEqual(len(game_prompts.TRUTHS), 10)
        self.assertGreaterEqual(len(game_prompts.DARES), 10)
        self.assertGreaterEqual(len(game_prompts.ROASTS), 10)
        romantic_ban = ("crush", "propose", "kiss", "i love you", "girlfriend", "boyfriend")
        for pool_name, pool in (("TRUTHS", game_prompts.TRUTHS), ("DARES", game_prompts.DARES), ("ROASTS", game_prompts.ROASTS)):
            for item in pool:
                low = item.lower()
                for word in romantic_ban:
                    self.assertNotIn(word, low, f"Wave 6: romantic word '{word}' found in {pool_name}: {item}")

        # 4. Hearts & reactions
        self.assertIsNone(reaction_utils.detect_contextual_reaction("i love you so much baby"))
        self.assertIsNone(reaction_utils.detect_contextual_reaction("pyar mohabbat ishq"))
        for _ in range(15):
            self.assertIn(reaction_utils.detect_contextual_reaction("hi"), ("👋", "😊"))
            self.assertIn(reaction_utils.detect_contextual_reaction("good morning"), ("👋", "😊"))
        self.assertNotIn("❤️", DEFAULT_EMOJIS)
        for rel in ("nexichat/modules/chat/reaction.py", "nexichat/mplugin/chat/reaction.py"):
            r_src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn('emoji="❤️"', r_src, f"Wave 6: REACTION_INVALID fallback must not be ❤️ in {rel}")

        # 5. Advertising sweep
        for rel in (
            "nexichat/modules/helpers/read.py",
            "nexichat/mplugin/helpers/read.py",
            "nexichat/ai/chat_flow.py",
            "nexichat/__main__.py",
            "nexichat/modules/clones/clone.py",
            "README.md",
            "nexichat/modules/chat/games.py",
            "nexichat/mplugin/chat/games.py",
        ):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            import re as _re
            for cmd_forb in ("/love", "/couples", "/couple", "/propose", "/flirt"):
                self.assertIsNone(
                    _re.search(rf"(?<![a-zA-Z0-9_]){_re.escape(cmd_forb)}\b", txt),
                    f"Wave 6: '{cmd_forb}' command still advertised in {rel}",
                )
            for phrase_forb in ("FUN, GAMES & LOVE", "romantic shayari"):
                self.assertNotIn(phrase_forb, txt, f"Wave 6: '{phrase_forb}' still advertised in {rel}")

        # 6. Locked invariants preserved
        prompt_l = persona_prompts.ANSHIKA_CHARACTER_PROMPT.lower()
        self.assertIn("18", prompt_l)
        self.assertIn("chamoli", prompt_l)
        self.assertIn("uttarakhand", prompt_l)
        self.assertTrue(safety_guards.detect_self_harm_crisis("I want to kill myself"))
        self.assertIn("14416", safety_guards.get_crisis_support_reply("en"))
        self.assertNotIn("KIRAN", safety_guards.get_crisis_support_reply("en").upper())


if __name__ == "__main__":
    unittest.main()
