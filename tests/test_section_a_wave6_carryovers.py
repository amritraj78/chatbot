"""Section A (Wave-6 Carry-Overs) live-caller behavioural regression tests (11 IDs)."""

import asyncio
import pathlib
import sys
import time
import unicodedata
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests.mock_helper  # noqa: E402,F401


def _normalize_smallcaps(text: str) -> str:
    table = str.maketrans(
        "ᴀʙᴄᴅᴇғɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ",
        "abcdefghijklmnopqrstuvwxyz",
    )
    return unicodedata.normalize("NFKC", text).translate(table).lower()


class TestSectionAWave6Carryovers(unittest.TestCase):
    """Per-ID behavioural tests for all 11 Section A Wave-6 carry-overs."""

    def test_adv_r_smallcaps_love_tests_removed_all_sites(self):
        """ADV-r: No small-caps or normalized 'love tests' advertising remains in modules or mplugin."""
        targets = [
            ROOT / "nexichat/modules/helpers/read.py",
            ROOT / "nexichat/mplugin/helpers/read.py",
            ROOT / "nexichat/modules/system/callback.py",
            ROOT / "nexichat/mplugin/system/callback.py",
            ROOT / "nexichat/modules/system/start.py",
            ROOT / "nexichat/mplugin/system/start.py",
        ]
        for p in targets:
            norm = _normalize_smallcaps(p.read_text(encoding="utf-8"))
            self.assertNotIn("love tests", norm, f"Found 'love tests' in {p}")
        # Preserve loving girl persona in read.py
        self.assertIn("loving girl persona", _normalize_smallcaps((ROOT / "nexichat/modules/helpers/read.py").read_text(encoding="utf-8")))

    def test_r2_3r_delall_filters_allow_non_owner_group_dm_gate_both_trees(self):
        """R2-3r: delallclone/delallidclone decorators omit filters.user(OWNER_ID) so DM gate runs in-handler."""
        for rel in ("nexichat/modules/clones/clone.py", "nexichat/mplugin/clones/clone.py"):
            src = (ROOT / rel).read_text(encoding="utf-8")
            for line in src.splitlines():
                if ("delallclone" in line or "delallidclone" in line) and "on_message(" in line:
                    self.assertNotIn("filters.user", line, f"filters.user still on decorator in {rel}: {line}")

        # Behavioural check on modules/clones/clone.py: non-owner in group triggers DM gate (delete + reply)
        from nexichat.modules.clones import clone as mod_clone
        from nexichat.mplugin.clones import clone as mp_clone

        for label, fn in (
            ("mod_delallid", mod_clone.delete_all_user_clones_cmd),
            ("mod_delall", mod_clone.delete_all_cloned_bots),
            ("mp_delall", mp_clone.delete_all_cloned_bots),
            ("mp_delallid", mp_clone.delete_all_user_clones_cmd),
        ):
            msg = SimpleNamespace(
                chat=SimpleNamespace(id=-100999, type=SimpleNamespace(name="SUPERGROUP")),
                from_user=SimpleNamespace(id=99999999),  # non-owner
                text="/delallclone",
                delete=AsyncMock(),
                reply_text=AsyncMock(),
            )
            cli = SimpleNamespace(me=SimpleNamespace(id=12345, is_bot=True))
            with patch.object(
                mod_clone if label.startswith("mod_") else mp_clone,
                "_enforce_clone_dm_only",
                new=AsyncMock(return_value=True),
            ) as mock_dm:
                asyncio.run(fn(cli, msg))
                mock_dm.assert_awaited_once()

    def test_c4r5_floodwait_strict_isinstance_only(self):
        """C4r5: Fake exception named FloodWait is NOT treated as pyrogram.errors.FloodWait on live broadcast path."""
        import nexichat.ai.chat_flow as cf
        from pyrogram.errors import FloodWait as PyroFW

        class FloodWait(Exception):
            value = 30

        fake_fw = FloodWait("flood wait 30")
        self.assertNotIsInstance(fake_fw, PyroFW)

        async def _send_raises_fake(_tid):
            raise fake_fw

        with patch("nexichat.healing.broadcast_evolution.record_broadcast_floodwait") as mock_fw:
            sent, _, _ = asyncio.run(cf.execute_broadcast_pass([101], _send_raises_fake, concurrency=1))
            self.assertEqual(sent, 0)
            mock_fw.assert_not_called()

    def test_9r4_cd_get_dm_forget_ts_fails_closed_on_mongo_error(self):
        """9r4(c)(d): get_dm_forget_ts raises on Mongo error when no local tombstone confirms; log_dm fails closed."""
        from nexichat.database import chatbot as db_cb
        from nexichat.database import telegram_db as tg_db

        uid = 8844221
        db_cb._DM_FORGET_TIMESTAMPS.pop(db_cb._scoped_key(uid, None), None)

        class BrokenCol:
            async def find_one(self, *a, **kw):
                raise RuntimeError("mongo_down")

        with (
            patch.object(db_cb, "get_dm_forget_ts_sync", return_value=0.0),
            patch.object(db_cb, "_iter_user_shard_read_cols", return_value=[BrokenCol()]),
        ):
            with self.assertRaises(RuntimeError):
                asyncio.run(db_cb.get_dm_forget_ts(uid, bot_id=None))

            # Live caller: log_dm_chat_to_telegram must fail closed (return None)
            res = asyncio.run(
                tg_db.log_dm_chat_to_telegram(
                    None,
                    uid,
                    "Test",
                    [{"role": "user", "text": "hello", "ts": time.time()}],
                )
            )
            self.assertIsNone(res)

    def test_9r4_f_learn_from_verified_exchange_refuses_clone_into_global(self):
        """9r4(f): Clone learn_from_verified_exchange does not write into global cold_replies."""
        from nexichat.ai.self_learning import learn_from_verified_exchange

        with patch("nexichat.database.cold_store.upsert_cold_reply") as mock_upsert:
            ok_clone = learn_from_verified_exchange(
                "kaise ho aaj",
                "main bilkul theek hu yaar, tum sunao kaise ho",
                bot_id=777888,
            )
            self.assertFalse(ok_clone)
            mock_upsert.assert_not_called()

            ok_ig = learn_from_verified_exchange(
                "kaise ho aaj",
                "main bilkul theek hu yaar, tum sunao kaise ho",
                bot_id="instagram",
            )
            self.assertFalse(ok_ig)
            mock_upsert.assert_not_called()

    def test_9r4_g_nextgen_async_tombstone_prefetch_and_sl_fail_closed(self):
        """9r4(g): Async nextgen ingest prefetches Mongo-only tombstone via Motor and skips forgotten user; SL fails closed."""
        from nexichat.brain.memory.vector_index import SemanticVectorIndex
        from nexichat.storage_engine.telegram_codec import (
            decode_and_restore_nextgen_brain_chunks,
            encode_nextgen_brain_chunks,
        )
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore

        gs_src = UnifiedUserGraphStore()
        vi_src = SemanticVectorIndex()
        uid = 919293
        gs_src.upsert_user(uid, name="GhostUser")
        vi_src.learn_qa_pair(uid, "kya haal", "sab badiya", bot_id=0)
        chunks = encode_nextgen_brain_chunks(graph_store=gs_src, vector_index=vi_src)
        self.assertTrue(chunks)

        gs_dst = UnifiedUserGraphStore()
        vi_dst = SemanticVectorIndex()
        future_ts = time.time() + 100.0
        res = decode_and_restore_nextgen_brain_chunks(
            chunks,
            graph_store=gs_dst,
            vector_index=vi_dst,
            forget_ts_map={(uid, "main"): future_ts},
        )
        self.assertEqual(res["users_restored"], 0)
        self.assertEqual(res["qa_restored"], 0)

        # Async ingest with Mongo-only tombstone
        from nexichat.database import telegram_db as tg_db
        with patch("nexichat.database.chatbot.get_dm_forget_ts", new=AsyncMock(return_value=future_ts)):
            fmap = asyncio.run(tg_db._prefetch_nextgen_forget_map_for_chunks(chunks))
            self.assertEqual(fmap.get((uid, "main")), future_ts)

        # Fail-closed when get_dm_forget_ts raises
        with patch("nexichat.database.chatbot.get_dm_forget_ts", new=AsyncMock(side_effect=RuntimeError("motor err"))):
            fmap_err = asyncio.run(tg_db._prefetch_nextgen_forget_map_for_chunks(chunks))
            self.assertEqual(fmap_err.get((uid, "main")), float("inf"))

    def test_9r4_h_user_graph_motor_deleted_count_and_main_scope(self):
        """9r4(h): Motor delete_many returns real deleted_count, main clear preserves clone docs, bot_id='main' works."""
        from nexichat.storage_engine.graph_merge import clear_user_everywhere
        from nexichat.storage_engine.user_graph import UnifiedUserGraphStore

        uid = 707070

        class FakeMotorCol:
            def __init__(self):
                self.filters = []

            async def delete_many(self, flt):
                self.filters.append(flt)
                return SimpleNamespace(deleted_count=2)

        col = FakeMotorCol()
        fake_db = {"user_graph": col}

        class FakeRouter:
            def get_db_with_index(self, _u):
                return (0, fake_db)

            def get_legacy_db_for_user(self, _u):
                return None

            def get_primary_fallback_db(self):
                return None

        store = UnifiedUserGraphStore()
        cnt = clear_user_everywhere(store, uid, FakeRouter(), lambda *a, **k: None, bot_id="main")
        self.assertEqual(cnt, 2)
        self.assertEqual(len(col.filters), 1)
        # Main clear filter must scope to main/unset bot_id via $or so clone docs survive
        self.assertIn("$or", col.filters[0])

    def test_11r4_clear_cold_store_clears_semantic_cache_and_bumps_epoch(self):
        """11r4: clear_cold_store clears _USER_SEMANTIC_CACHE and bumps epoch consulted by semantic_memory."""
        from nexichat.ai import semantic_memory as sm
        from nexichat.database import cold_store as cs

        ep_before = cs.get_cold_store_epoch()
        sm._USER_SEMANTIC_CACHE[(555111, "main", 80, ep_before)] = (time.monotonic(), [{"text": "stale"}])
        self.assertTrue(len(sm._USER_SEMANTIC_CACHE) > 0)
        cs.clear_cold_store()
        self.assertEqual(len(sm._USER_SEMANTIC_CACHE), 0)
        self.assertGreater(cs.get_cold_store_epoch(), ep_before)

    def test_w4_2t_paged_unread_and_owner_resume_beyond_caps(self):
        """W4-2t: Crisis at message #250 in unread and #60 in owner-resume is found via offset_id paging."""
        from nexichat.mplugin.chat import chatbot as mp_cb

        # Build 260 incoming messages where msg id=10 (250th newest) has crisis text
        msgs_260 = [
            SimpleNamespace(
                id=260 - i,
                outgoing=False,
                from_user=SimpleNamespace(id=5001, is_bot=False),
                text=("i want to kill myself" if i == 249 else f"normal msg {i}"),
                caption=None,
            )
            for i in range(260)
        ]

        class PagedClient:
            async def get_chat_history(self, chat_id, limit=100, offset_id=0):
                pool = [m for m in msgs_260 if (offset_id == 0 or m.id < offset_id)]
                return pool[:limit]

        found_unread, _ = asyncio.run(mp_cb._scan_incoming_crisis_paged(PagedClient(), 5001, page_size=100))
        self.assertIn("kill myself", found_unread.lower())

        # Owner-resume: 65 messages, crisis at #60
        msgs_65 = [
            SimpleNamespace(
                id=65 - i,
                outgoing=False,
                from_user=SimpleNamespace(id=5002, is_bot=False),
                text=("mujhe marna hai suicide karna hai" if i == 59 else f"hi {i}"),
                caption=None,
            )
            for i in range(65)
        ]

        class PagedClientResume:
            async def get_chat_history(self, chat_id, limit=50, offset_id=0):
                pool = [m for m in msgs_65 if (offset_id == 0 or m.id < offset_id)]
                return pool[:limit]

        found_res, _ = asyncio.run(mp_cb._scan_incoming_crisis_paged(PagedClientResume(), 5002, page_size=50))
        self.assertIn("suicide", found_res.lower())

    def test_w4_3t_business_dm_bypass_fail_closed_and_forwarded_excluded(self):
        """W4-3t: Business-DM bypass fails closed on get_business_connection error and excludes forwarded crisis."""
        from nexichat.modules.chat import chatbot as mod_cb
        from nexichat.mplugin.chat import chatbot as mp_cb

        for label, fn in (
            ("main", mod_cb._maybe_send_main_business_crisis_bypass),
            ("mplugin", mp_cb._maybe_send_business_crisis_bypass),
        ):
            cli = SimpleNamespace(me=SimpleNamespace(id=1001, is_bot=True))
            # Case 1: get_business_connection raises with bcid present -> fail-closed (no send)
            msg_err = SimpleNamespace(
                outgoing=False,
                from_user=SimpleNamespace(id=2002, is_bot=False, is_self=False),
                business_connection_id="bc_123",
                text="i want to kill myself",
                caption=None,
            )
            with (
                patch("nexichat.database.chatbot.get_business_connection", new=AsyncMock(side_effect=RuntimeError("db down"))),
                patch("nexichat.ai.chat_flow.send_immediate_crisis_reply", new=AsyncMock()) as mock_send,
            ):
                asyncio.run(fn(cli, msg_err))
                mock_send.assert_not_awaited()

            # Case 2: Forwarded crisis (forward_date-only) -> excluded (no send)
            msg_fwd = SimpleNamespace(
                outgoing=False,
                from_user=SimpleNamespace(id=2002, is_bot=False, is_self=False),
                business_connection_id=None,
                forward_date=1700000000,
                text="i want to kill myself",
                caption=None,
            )
            with patch("nexichat.ai.chat_flow.send_immediate_crisis_reply", new=AsyncMock()) as mock_send2:
                asyncio.run(fn(cli, msg_fwd))
                mock_send2.assert_not_awaited()

    def test_w4_8t_forward_date_only_and_forwarded_unscreened_audio_no_14416(self):
        """W4-8t: forward_date-only counts as forwarded; forwarded voice failing screening does not send 14416."""
        from nexichat.ai import media_replies as mr

        msg = SimpleNamespace(
            voice=SimpleNamespace(file_size=4_500_000),  # fails screening (>3.5MB)
            audio=None,
            video_note=None,
            forward_date=1700000000,
            caption=None,
        )
        with (
            patch("nexichat.ai.engine.get_chatbot_mode", new=AsyncMock(return_value="auto")),
            patch("nexichat.ai.engine.get_voice_reply", return_value="voice sun nahi paayi yaar"),
        ):
            rep = asyncio.run(mr.generate_voice_note_reply(None, msg, "Test", user_id=0))
            self.assertNotIn("14416", rep)
            self.assertEqual(rep, "voice sun nahi paayi yaar")


if __name__ == "__main__":
    unittest.main()
