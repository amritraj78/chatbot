"""Automated Test Suite for Smart Message Batching, Crash Recovery, Chunking & Master Config (Part 18)."""

from __future__ import annotations
import tests.mock_helper  # noqa: F401

import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from nexichat.ai.chat_flow import ChatTurnCoordinator, TIMING_CONFIG
from nexichat.ai.master_config import get_master_config, validate_master_config
from nexichat.ai.reply_chunker import chunk_natural_reply
from nexichat.database.pending_message_store import PendingMessageStore, pending_message_store


def _make_dm_msg(chat_id: int, user_id: int, msg_id: int, text: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=msg_id,
        text=text,
        caption="",
        reply_to_message_id=0,
        chat=SimpleNamespace(id=chat_id, type="private"),
        from_user=SimpleNamespace(id=user_id, first_name="TestUser", is_bot=False),
    )


def _fast_timing() -> dict:
    return {
        **TIMING_CONFIG,
        "debounce_quiet_s": 0.04,
        "debounce_max_wait_s": 0.25,
        "read_delay_min": 0.0,
        "read_delay_max": 0.0,
        "idle_read_delay_min": 0.0,
        "idle_read_delay_max": 0.0,
        "post_read_min": 0.0,
        "post_read_max": 0.0,
        "typing_min": 0.0,
        "typing_max": 0.0,
        "global_cross_chat_gap_s": 0.0,
    }


class TestMessageBatchingAndMasterUpgrade(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_file = os.path.join(self._tmpdir.name, "pending_test.sqlite")
        pending_message_store.set_path(self._db_file)

    def tearDown(self) -> None:
        pending_message_store.set_path(":memory:")
        self._tmpdir.cleanup()

    def test_01_three_consecutive_messages_merged_into_one_turn(self) -> None:
        async def _run() -> None:
            coord = ChatTurnCoordinator()
            client = AsyncMock()
            seen_prompts = []

            async def _factory(text: str, msg: object) -> str:
                seen_prompts.append(text)
                return "arey batao kya hua college me"

            m1 = _make_dm_msg(1001, 501, 10, "Aaj ek baat hui")
            m2 = _make_dm_msg(1001, 501, 11, "College mein")
            m3 = _make_dm_msg(1001, 501, 12, "Tumhe batata hu")

            with patch.dict(TIMING_CONFIG, _fast_timing()), \
                 patch("nexichat.ai.chat_flow.mark_as_read", new=AsyncMock(return_value=True)), \
                 patch("nexichat.ai.chat_flow.maybe_react_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.maybe_handle_dead_ack_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.deliver_chat_reply", new=AsyncMock(return_value=SimpleNamespace(id=900))):
                t1 = asyncio.create_task(coord.process_text_turn(client, m1, m1.text, _factory, bot_id=1))
                await asyncio.sleep(0.01)
                t2 = asyncio.create_task(coord.process_text_turn(client, m2, m2.text, _factory, bot_id=1))
                await asyncio.sleep(0.01)
                t3 = asyncio.create_task(coord.process_text_turn(client, m3, m3.text, _factory, bot_id=1))
                await asyncio.gather(t1, t2, t3)

            self.assertEqual(len(seen_prompts), 1)
            self.assertIn("aaj ek baat hui", seen_prompts[0].lower())
            self.assertIn("college", seen_prompts[0].lower())
            self.assertIn("batata", seen_prompts[0].lower())
            # All 3 message IDs marked processed & removed from pending store
            self.assertTrue(pending_message_store.is_processed("1:1001", 10))
            self.assertTrue(pending_message_store.is_processed("1:1001", 12))
            self.assertEqual(pending_message_store.recover_unprocessed_batches(), {})

        asyncio.run(_run())

    def test_02_mid_generation_message_triggers_versioned_regeneration(self) -> None:
        async def _run() -> None:
            coord = ChatTurnCoordinator()
            client = AsyncMock()
            calls = []
            gen_started = asyncio.Event()
            release_first = asyncio.Event()

            async def _factory(text: str, msg: object) -> str:
                calls.append(text)
                if len(calls) == 1:
                    gen_started.set()
                    await release_first.wait()
                    return "stale first reply"
                return "updated unified reply"

            m1 = _make_dm_msg(2002, 601, 20, "Aaj mood off hai")
            m2 = _make_dm_msg(2002, 601, 21, "Teacher ne daant diya")
            delivered = []

            async def _deliver(_c, _m, text, **_kw):
                delivered.append(text)
                return SimpleNamespace(id=901)

            with patch.dict(TIMING_CONFIG, _fast_timing()), \
                 patch("nexichat.ai.chat_flow.mark_as_read", new=AsyncMock(return_value=True)), \
                 patch("nexichat.ai.chat_flow.maybe_react_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.maybe_handle_dead_ack_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.deliver_chat_reply", side_effect=_deliver):
                t1 = asyncio.create_task(coord.process_text_turn(client, m1, m1.text, _factory, bot_id=2))
                await asyncio.wait_for(gen_started.wait(), timeout=2.0)
                t2 = asyncio.create_task(coord.process_text_turn(client, m2, m2.text, _factory, bot_id=2))
                await asyncio.sleep(0.01)
                release_first.set()
                await asyncio.gather(t1, t2)

            self.assertEqual(len(calls), 2)
            self.assertIn("teacher", calls[1].lower())
            self.assertEqual(len(delivered), 1)
            self.assertIn("updated unified reply", delivered[0].lower())

        asyncio.run(_run())

    def test_03_duplicate_telegram_update_is_ignored(self) -> None:
        async def _run() -> None:
            coord = ChatTurnCoordinator()
            client = AsyncMock()
            calls = []

            async def _factory(text: str, msg: object) -> str:
                calls.append(text)
                return "hello ji"

            m1 = _make_dm_msg(3003, 701, 30, "hello")
            with patch.dict(TIMING_CONFIG, _fast_timing()), \
                 patch("nexichat.ai.chat_flow.mark_as_read", new=AsyncMock(return_value=True)), \
                 patch("nexichat.ai.chat_flow.maybe_react_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.maybe_handle_dead_ack_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.deliver_chat_reply", new=AsyncMock(return_value=SimpleNamespace(id=902))):
                await coord.process_text_turn(client, m1, m1.text, _factory, bot_id=3)
                # Replay exact same Telegram message ID
                res_dup = await coord.process_text_turn(client, m1, m1.text, _factory, bot_id=3)

            self.assertIsNone(res_dup)
            self.assertEqual(len(calls), 1)

        asyncio.run(_run())

    def test_04_different_users_isolated_concurrently(self) -> None:
        async def _run() -> None:
            coord = ChatTurnCoordinator()
            client = AsyncMock()
            per_chat = {}

            async def _factory(text: str, msg: object) -> str:
                cid = msg.chat.id
                per_chat[cid] = text
                return f"reply-{cid}"

            u1 = _make_dm_msg(4001, 801, 41, "User one secret note")
            u2 = _make_dm_msg(4002, 802, 42, "User two football score")
            with patch.dict(TIMING_CONFIG, _fast_timing()), \
                 patch("nexichat.ai.chat_flow.mark_as_read", new=AsyncMock(return_value=True)), \
                 patch("nexichat.ai.chat_flow.maybe_react_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.maybe_handle_dead_ack_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.deliver_chat_reply", new=AsyncMock(return_value=SimpleNamespace(id=903))):
                await asyncio.gather(
                    coord.process_text_turn(client, u1, u1.text, _factory, bot_id=4),
                    coord.process_text_turn(client, u2, u2.text, _factory, bot_id=4),
                )

            self.assertIn("user one", per_chat[4001].lower())
            self.assertNotIn("football", per_chat[4001].lower())
            self.assertIn("football", per_chat[4002].lower())
            self.assertNotIn("secret", per_chat[4002].lower())

        asyncio.run(_run())

    def test_05_pending_message_store_crash_recovery_after_restart(self) -> None:
        store_before = PendingMessageStore(self._db_file)
        store_before.enqueue(conv_key="7:5005", bot_id=7, chat_id=5005, sender_id=901, message_id=101, text="Part 1", seq_order=1)
        store_before.enqueue(conv_key="7:5005", bot_id=7, chat_id=5005, sender_id=901, message_id=102, text="Part 2", seq_order=2)
        store_before.update_text("7:5005", 102, "Part 2 edited")
        store_before.close()

        # Simulate process restart with a fresh store instance pointing at same SQLite DB
        store_after = PendingMessageStore(self._db_file)
        recovered = store_after.recover_unprocessed_batches()
        self.assertIn("7:5005", recovered)
        self.assertEqual([r["text"] for r in recovered["7:5005"]], ["Part 1", "Part 2 edited"])
        store_after.mark_processed("7:5005", [101, 102])
        self.assertEqual(store_after.recover_unprocessed_batches(), {})
        self.assertTrue(store_after.is_processed("7:5005", 101))
        store_after.close()

    def test_06_semantic_reply_chunker_respects_limits_and_dedupes_openers(self) -> None:
        self.assertEqual(chunk_natural_reply("haan theek hai"), ["haan theek hai"])
        explicit = chunk_natural_reply("haan samajh gayi || hii kal baat karte hain || bye take care", max_chunks=3)
        self.assertEqual(len(explicit), 3)
        self.assertFalse(explicit[1].lower().startswith("hii"))

        long_reply = (
            "Pehli baat yeh hai ki exam ke liye roz 2 ghante consistent revision sabse zyada help karta hai. "
            "Doosri baat yeh hai ki weak chapters ko pehle short notes me likh kar solve karo taaki confusion na rahe. "
            "Teesri baat yeh hai ki neend aur paani bilkul skip mat karna warna dimag thak jayega aur recall slow ho jayega."
        )
        chunks = chunk_natural_reply(long_reply, max_chunks=3)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertLessEqual(len(chunks), 3)

    def test_07_master_config_validation_and_env_guards(self) -> None:
        with patch.dict("os.environ", {"DEBOUNCE_SECONDS": "nan", "MAX_BATCH_MESSAGES": "15", "MEMORY_ROLLING_DAYS": "14"}):
            cfg = get_master_config()
            self.assertEqual(cfg["message_batching"]["debounce_seconds"], 2.0)
            self.assertEqual(cfg["message_batching"]["max_batch_messages"], 15)
            report = validate_master_config(cfg)
            self.assertTrue(report["valid"])
            self.assertEqual(report["issues"], [])


    def test_08_max_batch_messages_flushes_ten_message_burst(self) -> None:
        async def _run() -> None:
            coord = ChatTurnCoordinator()
            client = AsyncMock()
            seen = []

            async def _factory(text: str, msg: object) -> str:
                seen.append(text)
                return "sab padh liya batao"

            msgs = [_make_dm_msg(6001, 901, 200 + i, f"line {i}") for i in range(10)]
            with patch.dict("os.environ", {"MAX_BATCH_MESSAGES": "10"}), \
                 patch.dict(TIMING_CONFIG, _fast_timing()), \
                 patch("nexichat.ai.chat_flow.mark_as_read", new=AsyncMock(return_value=True)), \
                 patch("nexichat.ai.chat_flow.maybe_react_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.maybe_handle_dead_ack_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.deliver_chat_reply", new=AsyncMock(return_value=SimpleNamespace(id=910))):
                tasks = [asyncio.create_task(coord.process_text_turn(client, m, m.text, _factory, bot_id=8)) for m in msgs]
                await asyncio.gather(*tasks)

            self.assertGreaterEqual(len(seen), 1)
            self.assertIn("line 0", seen[0].lower())
            self.assertIn("line 9", " ".join(seen).lower())

        asyncio.run(_run())

    def test_09_edited_message_updates_pending_batch_and_sqlite_before_flush(self) -> None:
        async def _run() -> None:
            coord = ChatTurnCoordinator()
            client = AsyncMock()
            seen = []

            async def _factory(text: str, msg: object) -> str:
                seen.append(text)
                return "achha sahi hai"

            m1 = _make_dm_msg(6002, 902, 301, "kal movie jayenge")
            m1_edited = _make_dm_msg(6002, 902, 301, "kal library jayenge")
            with patch.dict(TIMING_CONFIG, {**_fast_timing(), "debounce_quiet_s": 0.35}), \
                 patch("nexichat.ai.chat_flow.mark_as_read", new=AsyncMock(return_value=True)), \
                 patch("nexichat.ai.chat_flow.maybe_react_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.maybe_handle_dead_ack_dm", new=AsyncMock(return_value=False)), \
                 patch("nexichat.ai.chat_flow.deliver_chat_reply", new=AsyncMock(return_value=SimpleNamespace(id=911))):
                t1 = asyncio.create_task(coord.process_text_turn(client, m1, m1.text, _factory, bot_id=9))
                await asyncio.sleep(0.02)
                updated = coord.update_pending_dm_edit(client, m1_edited, m1_edited.text, bot_id=9)
                await t1

            self.assertTrue(updated)
            self.assertEqual(len(seen), 1)
            self.assertIn("library", seen[0].lower())

        asyncio.run(_run())

    def test_10_split_human_bubbles_chunks_long_wall_of_text(self) -> None:
        from nexichat.ai.chat_flow import split_human_bubbles

        long_txt = (
            "Pehli baat yeh hai ki exam ke liye roz 2 ghante consistent revision sabse zyada help karta hai. "
            "Doosri baat yeh hai ki weak chapters ko pehle short notes me likh kar solve karo taaki confusion na rahe. "
            "Teesri baat yeh hai ki neend aur paani bilkul skip mat karna warna dimag thak jayega aur recall slow ho jayega."
        )
        bubbles = split_human_bubbles(long_txt)
        self.assertGreaterEqual(len(bubbles), 2)
        self.assertLessEqual(len(bubbles), 3)

    def test_11_robotic_ai_boilerplate_rewritten_to_natural_hinglish(self) -> None:
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips

        out = _sanitize_gender_and_script_slips(
            "Certainly! I understand your concern, how can I assist you today? Feel free to ask anything else!"
        )
        self.assertNotIn("assist you", out.lower())
        self.assertNotIn("feel free to ask", out.lower())
        self.assertIn("batao kya baat hai", out.lower())

if __name__ == "__main__":
    unittest.main()
